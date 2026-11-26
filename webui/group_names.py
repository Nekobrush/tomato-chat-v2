"""群号 → 群名 的缓存。

QQ 群号对人不友好，WebUI 里显示群名更好认。群名来自协议端
（`get_group_info`），拿不到时退回手动改名，两边都存到
`data/group_names.json`，重启后仍然记得。
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import nonebot
from loguru import logger

from bot_config import BASE_DIR

STORE: Path = BASE_DIR / "data" / "group_names.json"
TTL = 3600.0

_cache: dict[str, dict[str, Any]] = {}
_loaded = False


def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        raw = json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(raw, dict):
        return
    for group_id, item in raw.items():
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if name:
            _cache[str(group_id)] = {
                "name": name,
                "updated": float(item.get("updated") or 0.0),
            }


def _save() -> None:
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STORE.with_name(STORE.name + ".tmp")
        tmp.write_text(
            json.dumps(_cache, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(STORE)
    except OSError as exc:
        logger.warning(f"保存群名缓存失败：{exc}")


def name_for(group_id: int | str) -> str:
    _load()
    entry = _cache.get(str(group_id)) or {}
    return str(entry.get("name") or "")


def all_names() -> dict[str, str]:
    _load()
    return {
        group_id: str(entry.get("name") or "")
        for group_id, entry in _cache.items()
        if entry.get("name")
    }


def rename(group_id: int | str, name: str) -> str:
    """手动改名；传空字符串表示删掉这条缓存。"""
    _load()
    key = str(group_id)
    clean = name.strip()
    if clean:
        _cache[key] = {"name": clean, "updated": time.time()}
    else:
        _cache.pop(key, None)
    _save()
    return clean


def stale(group_ids: list[str] | set[str]) -> list[str]:
    _load()
    now = time.time()
    result: list[str] = []
    for group_id in group_ids:
        entry = _cache.get(str(group_id))
        if not entry or now - float(entry.get("updated") or 0.0) > TTL:
            result.append(str(group_id))
    return result


async def refresh(group_ids: list[str] | set[str], *, timeout: float = 2.0) -> None:
    """尽力从协议端拉群名；拿不到就保持原样。"""
    targets = stale(group_ids)
    if not targets:
        return
    try:
        bots = nonebot.get_bots()
    except Exception:  # 没初始化 / 没有连接
        return
    if not bots:
        return
    bot = next(iter(bots.values()))
    changed = False
    for group_id in targets:
        try:
            info = await asyncio.wait_for(
                bot.get_group_info(group_id=int(group_id)),
                timeout=timeout,
            )
        except Exception:
            continue
        if not isinstance(info, dict):
            continue
        name = str(info.get("group_name") or "").strip()
        if name:
            _cache[group_id] = {"name": name, "updated": time.time()}
            changed = True
    if changed:
        _save()
