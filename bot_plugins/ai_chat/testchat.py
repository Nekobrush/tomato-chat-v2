"""网页里的「测试群聊」。

一条虚拟群：可以自己建几个成员（名字随便起，QQ 号随机且不重复），
挑一个身份发言，走和真实群聊一样的记忆/人设/分条链路，但不会发到 QQ。
数据存在 `data/testchat.json`，重启后还在。
"""

from __future__ import annotations

import json
import random
import time
from pathlib import Path
from typing import Any

from loguru import logger

from bot_config import BASE_DIR, WEBUI_SESSION_BOT_ID

DEFAULT_NAME = "测试群聊"
GROUP_ID = "test-chat"
MAX_MESSAGES = 200
MAX_MEMBERS = 20
STORE: Path = BASE_DIR / "data" / "testchat.json"

DEFAULT_MEMBER_NAMES = ("番茄", "烧饼", "路人甲")


DEFAULT_WATER_ENABLED = False
DEFAULT_WATER_PROBABILITY = 0.03


def _empty() -> dict[str, Any]:
    return {
        "name": DEFAULT_NAME,
        "members": [],
        "messages": [],
        "water_enabled": DEFAULT_WATER_ENABLED,
        "water_probability": DEFAULT_WATER_PROBABILITY,
        "decision": {},
    }


def new_user_id(existing: set[int]) -> int:
    """随机 6~9 位 QQ 号，避开已有成员与机器人自己。"""
    while True:
        user_id = random.randint(100000, 999999999)
        if user_id == int(WEBUI_SESSION_BOT_ID) or user_id in existing:
            continue
        return user_id


def load() -> dict[str, Any]:
    try:
        raw = json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ensure(_empty())
    if not isinstance(raw, dict):
        return ensure(_empty())

    state = _empty()
    state["name"] = str(raw.get("name") or DEFAULT_NAME).strip() or DEFAULT_NAME
    state["water_enabled"] = bool(raw.get("water_enabled", DEFAULT_WATER_ENABLED))
    try:
        probability = float(raw.get("water_probability", DEFAULT_WATER_PROBABILITY))
    except (TypeError, ValueError):
        probability = DEFAULT_WATER_PROBABILITY
    state["water_probability"] = min(max(probability, 0.0), 1.0)

    members: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in raw.get("members") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        try:
            user_id = int(item.get("user_id") or 0)
        except (TypeError, ValueError):
            continue
        if not name or user_id <= 0 or user_id in seen:
            continue
        seen.add(user_id)
        members.append({"name": name, "user_id": user_id})
    state["members"] = members[:MAX_MEMBERS]

    messages: list[dict[str, Any]] = []
    for item in raw.get("messages") or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "")
        if role not in {"user", "bot"}:
            continue
        text = str(item.get("text") or "")
        if not text:
            continue
        messages.append(
            {
                "role": role,
                "name": str(item.get("name") or ""),
                "user_id": int(item.get("user_id") or 0),
                "text": text,
                "ts": int(item.get("ts") or 0),
            }
        )
    state["messages"] = messages[-MAX_MESSAGES:]
    return ensure(state)


def ensure(state: dict[str, Any]) -> dict[str, Any]:
    """没有成员时自动补一个默认成员，保证页面可用。"""
    data = state
    if not data.get("members"):
        existing: set[int] = set()
        user_id = new_user_id(existing)
        data["members"] = [{"name": DEFAULT_MEMBER_NAMES[0], "user_id": user_id}]
        save(data)
    return data


def save(state: dict[str, Any]) -> None:
    state["messages"] = list(state.get("messages") or [])[-MAX_MESSAGES:]
    state["members"] = list(state.get("members") or [])[:MAX_MEMBERS]
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STORE.with_name(STORE.name + ".tmp")
        tmp.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(STORE)
    except OSError as exc:
        logger.warning(f"保存测试群聊失败：{exc}")


def update_settings(
    state: dict[str, Any],
    *,
    water_enabled: bool | None = None,
    water_probability: float | None = None,
) -> dict[str, Any]:
    """改测试群聊的「水群」设置，模拟真实群的自动聊天开关。"""
    if water_enabled is not None:
        state["water_enabled"] = bool(water_enabled)
    if water_probability is not None:
        state["water_probability"] = min(max(float(water_probability), 0.0), 1.0)
    return save(state)


def rename(state: dict[str, Any], name: str) -> dict[str, Any]:
    clean = name.strip()
    if clean:
        state["name"] = clean[:40]
    save(state)
    return state


def add_member(state: dict[str, Any], name: str) -> dict[str, Any]:
    clean = name.strip()[:20]
    if not clean:
        raise ValueError("名字不能为空")
    if len(state.get("members") or []) >= MAX_MEMBERS:
        raise ValueError(f"最多 {MAX_MEMBERS} 个成员")
    existing = {int(item["user_id"]) for item in state["members"]}
    member = {"name": clean, "user_id": new_user_id(existing)}
    state["members"].append(member)
    save(state)
    return member


def remove_member(state: dict[str, Any], user_id: int) -> dict[str, Any]:
    members = [item for item in state["members"] if int(item["user_id"]) != user_id]
    if len(members) == len(state["members"]):
        raise KeyError(user_id)
    state["members"] = members
    ensure(state)
    save(state)
    return state


def find_member(state: dict[str, Any], user_id: int) -> dict[str, Any]:
    for item in state["members"]:
        if int(item["user_id"]) == user_id:
            return item
    raise KeyError(user_id)


def append(
    state: dict[str, Any],
    role: str,
    name: str,
    user_id: int,
    text: str,
    *,
    ts: int | None = None,
) -> dict[str, Any]:
    entry = {
        "role": role,
        "name": name,
        "user_id": user_id,
        "text": text,
        "ts": int(ts if ts is not None else time.time() * 1000),
    }
    state.setdefault("messages", []).append(entry)
    save(state)
    return entry


def clear_messages(state: dict[str, Any]) -> dict[str, Any]:
    state["messages"] = []
    state["decision"] = {}
    save(state)
    return state
