"""控制台与文件日志配置。

目标：
- 文件日志保留全部细节（含 nonebot 调度、完整 traceback），按天轮转；
- 控制台只留业务摘要，屏蔽 uvicorn 健康检查轮询与 Matcher 进出噪音；
- `CONSOLE_VERBOSE=true` 时恢复详细视图，方便排查。
"""

from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path

from nonebot.log import logger

ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "logs"

# uvicorn 访问日志里只有健康检查被浏览器/探活频繁轮询，其余访问仍然保留
_HEALTH_RE = re.compile(r'"GET /api/health[^"]*"\s+200')
# WebUI 自己每几秒轮询一次，也不该刷控制台
_POLL_RE = re.compile(r'"GET /api/(?:status|logs)[^"]*"\s+200')

# nonebot 框架层的调度噪音，详细模式才展示
_NOISE = (
    "Event will be handled by",
    "running complete",
    "Matcher(",
    "Event will be ignored",
)

_CONSOLE_FORMAT = "<green>{time:HH:mm:ss}</green> | <level>{level: <7}</level> | <level>{message}</level>"
_FILE_FORMAT = (
    "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <7} | "
    "{name}:{function}:{line} | {message}"
)


def verbose() -> bool:
    """是否输出详细日志（环境变量优先，便于临时排查）。"""
    raw = os.getenv("CONSOLE_VERBOSE", "")
    return raw.strip().lower() in {"1", "true", "yes", "on", "debug"}


def console_filter(record: dict) -> bool:
    """控制台过滤器：挡掉健康检查与框架调度噪音。"""
    message = record.get("message") or ""
    if _HEALTH_RE.search(message) or _POLL_RE.search(message):
        return False
    if not verbose() and any(token in message for token in _NOISE):
        return False
    return True


class HealthAccessFilter(logging.Filter):
    """挡掉 uvicorn 自己 StreamHandler 里的健康检查访问日志。"""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - 极端坏 record
            return True
        return not (_HEALTH_RE.search(message) or _POLL_RE.search(message))


def health_filter_factory() -> logging.Filter:
    """给 uvicorn 的 dictConfig 用：filters.health.() 指向这里。"""
    return HealthAccessFilter()


def _patch_uvicorn_logging() -> None:
    """uvicorn 会用自己的 dictConfig 装 handler，绕过 loguru 的过滤器。

    这里把健康检查过滤器挂到它的 access handler 上；其余访问日志照常输出。
    """
    try:
        from uvicorn.config import LOGGING_CONFIG
    except Exception:  # pragma: no cover - 没有 uvicorn 时不影响启动
        return
    LOGGING_CONFIG.setdefault("filters", {})["health"] = {
        "()": "logsetup.health_filter_factory"
    }
    handler = LOGGING_CONFIG.get("handlers", {}).get("access")
    if isinstance(handler, dict):
        handler["filters"] = ["health"]


def setup_logging(file_level: str = "DEBUG") -> None:
    """替换 nonebot 的默认 sink，装上「文件全量 + 控制台精简」两个 sink。"""
    LOG_DIR.mkdir(exist_ok=True)
    logger.remove()
    _patch_uvicorn_logging()

    logger.add(
        sys.stderr,
        level="DEBUG" if verbose() else "INFO",
        filter=console_filter,
        format=_CONSOLE_FORMAT,
        colorize=sys.stderr.isatty(),
    )
    logger.add(
        LOG_DIR / "app.log",
        level=file_level,
        format=_FILE_FORMAT,
        rotation="00:00",
        retention="14 days",
        encoding="utf-8",
        enqueue=True,
        backtrace=True,
        diagnose=False,
    )
    logger.info(
        "日志已就绪：控制台 {}，文件 {}",
        "详细" if verbose() else "精简",
        LOG_DIR / "app.log",
    )
