"""日志分层与过滤的单测（不启动服务器）。"""

from __future__ import annotations

import logging

from loguru import logger

import logsetup


def _record(message: str, name: str = "uvicorn.access", level: str = "INFO") -> dict:
    return {"message": message, "name": name, "level": logger.level(level)}


def test_console_hides_access_and_framework_noise(monkeypatch):
    monkeypatch.delenv("CONSOLE_VERBOSE", raising=False)
    assert not logsetup.console_filter(
        _record('127.0.0.1:1 - "GET /api/health HTTP/1.1" 200')
    )
    assert not logsetup.console_filter(
        _record("Event will be handled by Matcher(type='message')", name="nonebot")
    )
    assert logsetup.console_filter(_record("[群:893] 决策 P3:概率 谈论", name="ai_chat"))


def test_verbose_shows_framework_noise(monkeypatch):
    record = _record("Matcher(type='message') running complete", name="nonebot")
    monkeypatch.delenv("CONSOLE_VERBOSE", raising=False)
    assert not logsetup.console_filter(record)
    monkeypatch.setenv("CONSOLE_VERBOSE", "true")
    assert logsetup.console_filter(record)


def test_app_file_excludes_access_records():
    assert not logsetup.app_file_filter(_record('"GET /api/status HTTP/1.1" 200'))
    assert logsetup.app_file_filter(_record("业务日志", name="ai_chat"))


def test_access_record_detection():
    assert logsetup.is_access_record(_record('1.2.3.4:5 - "GET /api/health HTTP/1.1" 200'))
    assert not logsetup.is_access_record(_record("业务日志：模型 out=64", name="nonebot"))
    assert isinstance(logging.NullHandler(), logging.Handler)
