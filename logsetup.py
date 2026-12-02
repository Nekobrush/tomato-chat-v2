"""日志配置：控制台精简、文件分层、Web 可读。

设计（通用，不针对具体业务写死）：
- `logs/app.log`   业务与框架日志，按天轮转，含 DEBUG（不含 HTTP 访问日志）；
- `logs/access.log` HTTP 访问日志（uvicorn.access），按天轮转，完整保留；
- 控制台只输出 app 日志的 INFO 及以上，并隐藏框架调度噪音；
- `CONSOLE_VERBOSE=true` 时控制台回到 DEBUG 详细视图；
- WebUI 的日志页读取这两个文件，由调用方选 `file=app|access`，不做字符串过滤。

换行/编码：全部 UTF-8；文件用 enqueue 保证多线程安全。
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from nonebot.log import logger

ROOT = Path(__file__).resolve().parent
LOG_DIR = Path(os.getenv("LOG_DIR", ROOT / "logs"))
APP_LOG = LOG_DIR / "app.log"
ACCESS_LOG = LOG_DIR / "access.log"

_CONSOLE_FORMAT = (
    "<green>{time:HH:mm:ss}</green> | <level>{level: <7}</level> | <level>{message}</level>"
)
_FILE_FORMAT = (
    "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <7} | "
    "{name}:{function}:{line} | {message}"
)

# nonebot 框架层高频调度日志：控制台隐藏，文件保留
_FRAMEWORK_NOISE = (
    "Event will be handled by",
    "Event will be ignored",
    "running complete",
    "Matcher(",
)


def verbose() -> bool:
    """是否输出详细日志（环境变量优先，便于临时排查）。"""
    raw = os.getenv("CONSOLE_VERBOSE", "")
    return raw.strip().lower() in {"1", "true", "yes", "on", "debug"}


def is_access_record(record: dict) -> bool:
    """判断一条日志是否来自 HTTP 访问日志。

    uvicorn 的访问日志经 std logging 转发到 loguru 后，`name` 会被深度修正成
    调用模块名，靠名字判断不稳定；这里改用消息特征（请求行 + 状态码）。
    """
    message = record.get("message") or ""
    return bool(re.search(r'"[A-Z]+ \S+ HTTP/\d\.\d" \d{3}', message))


def console_filter(record: dict) -> bool:
    """控制台过滤器：挡掉访问日志与框架调度噪音。"""
    if is_access_record(record):
        return False
    if not verbose() and any(token in (record.get("message") or "") for token in _FRAMEWORK_NOISE):
        return False
    return True


def app_file_filter(record: dict) -> bool:
    """业务文件只收 app 日志，访问日志单独进 access.log。"""
    return not is_access_record(record)


def setup_logging(file_level: str = "DEBUG") -> None:
    """安装「文件分层 + 控制台精简」的 sink 组合。重复调用安全。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.remove()
    # nonebot 的 driver 会把自己的 LOGGING_CONFIG 传给 uvicorn，
    # 所有标准库日志统一经 LoguruHandler 进 loguru；因此这里只按「访问行」特征分流。

    logger.add(
        sys.stderr,
        level="DEBUG" if verbose() else "INFO",
        filter=console_filter,
        format=_CONSOLE_FORMAT,
        colorize=sys.stderr.isatty(),
    )
    logger.add(
        ACCESS_LOG,
        level="INFO",
        filter=is_access_record,
        format="{message}",
        rotation="00:00",
        retention="14 days",
        encoding="utf-8",
        enqueue=True,
        backtrace=False,
        diagnose=False,
    )
    logger.add(
        APP_LOG,
        level=file_level,
        filter=app_file_filter,
        format=_FILE_FORMAT,
        rotation="00:00",
        retention="14 days",
        encoding="utf-8",
        enqueue=True,
        backtrace=True,
        diagnose=False,
    )
    logger.info(
        "日志已就绪：控制台 {}，业务 {}，访问 {}",
        "详细" if verbose() else "精简",
        APP_LOG,
        ACCESS_LOG,
    )
