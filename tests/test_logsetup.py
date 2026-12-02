"""日志过滤与业务摘要的单测（不启动服务器）。"""

from __future__ import annotations

import logsetup


def _record(message: str, level: str = "INFO") -> dict:
    from loguru import logger

    for level_obj in logger._core.levels.values():  # noqa: SLF001
        if level_obj.name == level:
            return {"message": message, "level": level_obj}
    raise AssertionError("unknown level")


def test_polling_access_logs_are_filtered(monkeypatch):
    monkeypatch.delenv("CONSOLE_VERBOSE", raising=False)
    assert not logsetup.console_filter(
        _record('127.0.0.1:5000 - "GET /api/health HTTP/1.1" 200')
    )
    assert not logsetup.console_filter(
        _record('127.0.0.1:5000 - "GET /api/status HTTP/1.1" 200')
    )
    assert not logsetup.console_filter(
        _record('127.0.0.1:5000 - "GET /api/logs?lines=400 HTTP/1.1" 200')
    )
    assert logsetup.console_filter(
        _record('127.0.0.1:5000 - "GET /api/config HTTP/1.1" 200')
    )


def test_matcher_noise_hidden_unless_verbose(monkeypatch):
    record = _record("Event will be handled by Matcher(type='message')")
    monkeypatch.delenv("CONSOLE_VERBOSE", raising=False)
    assert not logsetup.console_filter(record)
    monkeypatch.setenv("CONSOLE_VERBOSE", "true")
    assert logsetup.console_filter(record)


def test_business_lines_stay(monkeypatch):
    monkeypatch.delenv("CONSOLE_VERBOSE", raising=False)
    assert logsetup.console_filter(_record("[群:893] 决策 P3:概率 谈论 human=2 mem=6/12"))


def test_uvicorn_access_filter_drops_health():
    import logging

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '127.0.0.1:5000 - "GET /api/health HTTP/1.1" 200',
        None,
        None,
    )
    assert not logsetup.HealthAccessFilter().filter(record)

    ok = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '127.0.0.1:5000 - "GET /api/config HTTP/1.1" 200',
        None,
        None,
    )
    assert logsetup.HealthAccessFilter().filter(ok)


def test_uvicorn_logging_patched():
    from uvicorn.config import LOGGING_CONFIG

    logsetup._patch_uvicorn_logging()  # noqa: SLF001
    assert LOGGING_CONFIG["filters"]["health"]["()"] == "logsetup.health_filter_factory"
    assert LOGGING_CONFIG["handlers"]["access"]["filters"] == ["health"]
