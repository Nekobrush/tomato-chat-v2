"""WebUI 的 HTTP API。

路由分两组：

- ``public_router``：``/api/health``，一键启动程序用来判断服务是否就绪；
- ``router``：其余接口，默认只允许本机访问；需要远程访问时设置环境变量
  ``WEBUI_TOKEN``，并在请求头带 ``X-WebUI-Token``。
"""

from __future__ import annotations

import base64
import copy
import json
import os
import pathlib
import re
import secrets
import threading
import time
from datetime import datetime
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import bot_config as cfg
from bot_plugins.ai_chat import _version
from bot_plugins.ai_chat.errors import LLMError

from . import config_store

VERSION = _version.__version__
# 试聊走一个虚拟会话，键与"机器人 QQ 号"都可在 bot_config.py 里改
WEBUI_TEST_GROUP = cfg.WEBUI_SESSION_GROUP
WEBUI_SESSION_BOT_ID = cfg.WEBUI_SESSION_BOT_ID

STARTED_AT = time.time()
_RESTART_PENDING: set[str] = set()

_LOCAL_HOSTS = {
    "127.0.0.1",
    "::1",
    "::ffff:127.0.0.1",
    "localhost",
    "testclient",  # FastAPI TestClient
}

_GROUP_ID = re.compile(r"^\d{3,12}$")


# ---------------------------------------------------------------------------
# 访问控制
# ---------------------------------------------------------------------------


def _webui_token() -> str:
    return os.getenv("WEBUI_TOKEN", "").strip()


def _token_matches(request: Request) -> bool:
    expected = _webui_token()
    if not expected:
        return False
    supplied = (
        request.headers.get("x-webui-token")
        or request.query_params.get("token")
        or ""
    )
    return bool(supplied) and secrets.compare_digest(expected, supplied)


def require_access(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host in _LOCAL_HOSTS or _token_matches(request):
        return
    raise HTTPException(
        status_code=403,
        detail=(
            "WebUI 只允许本机访问喵。远程访问请设置环境变量 WEBUI_TOKEN，"
            "并在请求头 X-WebUI-Token 里带上它。"
        ),
    )


public_router = APIRouter()
router = APIRouter(dependencies=[Depends(require_access)])


# ---------------------------------------------------------------------------
# 内部取模块（延迟 import，避免测试时提前触发插件初始化）
# ---------------------------------------------------------------------------


def _pipeline():
    from bot_plugins.ai_chat import pipeline

    return pipeline


def _runtime():
    from bot_plugins.ai_chat import runtime

    return runtime


def _llm():
    from bot_plugins.ai_chat.model import llm

    return llm


def _group_names():
    from . import group_names

    return group_names


def _testchat():
    from bot_plugins.ai_chat import testchat

    return testchat


def _online_bots() -> dict[str, Any]:
    try:
        import nonebot

        return {str(self_id): bot for self_id, bot in nonebot.get_bots().items()}
    except Exception:  # noqa: BLE001 - 没初始化时当作离线
        return {}


# ---------------------------------------------------------------------------
# 数据组装
# ---------------------------------------------------------------------------


def _model_info() -> dict[str, Any]:
    from bot_plugins.ai_chat.errors import LLMError

    llm = _llm()
    info: dict[str, Any] = {
        "source": llm.source,
        "label": llm.source,
        "kind": "ollama",
        "model": None,
        "models": [],
        "describe": "",
        "vision": False,
        "sources": [],
    }
    try:
        info["label"] = llm.label
        info["kind"] = llm.kind
        info["models"] = llm.models
        info["model"] = llm.models[llm.index] if llm.models else None
        info["describe"] = llm.describe()
        info["vision"] = llm.supports_vision
    except LLMError as exc:
        info["describe"] = str(exc)

    for name, spec in llm.sources.items():
        info["sources"].append(
            {
                "name": name,
                "label": str(spec.get("label") or name),
                "kind": str(spec.get("type") or "ollama"),
                "url": str(spec.get("url") or ""),
                "models": [str(item) for item in spec.get("model") or []],
                "active": name == llm.source,
            }
        )
    return info


_RECORD_HEAD = re.compile(r"^\[(\d{10,})\]([^\r\n]*)\r?\n?(.*)$", re.S)


def _brief_record(record: Any) -> dict[str, Any]:
    """把一条记忆压成摘要，给群概览的「最近记忆」用。"""
    at: int | None = None
    header = ""
    body = record.content
    match = _RECORD_HEAD.match(record.content)
    if match:
        at = int(match.group(1))
        header = match.group(2).strip()
        if header.endswith(":"):
            header = header[:-1]
        if ")" in header:  # 合并消息里可能挤了多个「昵称(QQ)」，只留第一个
            header = header[: header.index(")") + 1]
        header = header[:28]
        body = match.group(3)
    text = " ".join(body.split())
    # 合并过的消息里可能还带着上一轮的「[时间戳]昵称(QQ):」头，展示时去掉
    text = re.sub(r"\[\d{10,}\]", "", text)
    text = re.sub(r"[^\s:]{1,40}\(\d{5,12}\):", "", text)
    text = " ".join(text.split())
    return {
        "role": record.role,
        "at": at,
        "header": header,
        "text": text[:120],
        "chars": len(record.content),
    }


def _group_payload(group_id: str) -> dict[str, Any]:
    runtime = _runtime()
    pipeline = _pipeline()
    state = runtime.state(group_id)
    records = pipeline.store.records(group_id)
    recent = [_brief_record(record) for record in records[-5:]][::-1]
    return {
        "group_id": group_id,
        "name": _group_names().name_for(group_id),
        "enabled": state.enabled,
        "water_enabled": state.water_enabled,
        "water_probability": state.water_probability,
        "records": pipeline.store.count(group_id),
        "max_records": pipeline.store.max_record,
        "tokens": pipeline.store.tokens(group_id),
        "token_budget": pipeline.memory_budget(),
        "last_at": recent[0]["at"] if recent else None,
        "recent": recent,
    }


@lru_cache(maxsize=1)
def _emotion_counts() -> dict[str, int]:
    counts: dict[str, int] = {}
    for emotion in cfg.EMOTIONS:
        folder = cfg.EMOTION_PIC_PATH / emotion
        try:
            counts[emotion] = sum(
                1
                for path in folder.iterdir()
                if path.is_file() and path.suffix.lower() in cfg.IMAGE_SUFFIXES
            )
        except OSError:
            counts[emotion] = 0
    return counts


# ---------------------------------------------------------------------------
# 健康检查与状态
# ---------------------------------------------------------------------------


@public_router.get("/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "name": "tomato-webui", "version": VERSION}


@router.get("/status")
async def status() -> dict[str, Any]:
    pipeline = _pipeline()
    bots = _online_bots()
    if bots:
        try:
            await _group_names().refresh(cfg.ALLOW_GROUPS)
        except Exception:  # noqa: BLE001 - 群名只是锦上添花
            pass
    groups = [_group_payload(group_id) for group_id in sorted(cfg.ALLOW_GROUPS)]
    counts = _emotion_counts()
    return {
        "ok": True,
        "version": VERSION,
        "uptime_seconds": int(time.time() - STARTED_AT),
        "started_at": datetime.fromtimestamp(STARTED_AT).isoformat(timespec="seconds"),
        "online": bool(bots),
        "self_ids": sorted(bots),
        "model": _model_info(),
        "groups": groups,
        "stats": {
            "group_count": len(cfg.ALLOW_GROUPS),
            "water_enabled": sum(1 for group in groups if group["water_enabled"]),
            "record_total": sum(group["records"] for group in groups),
            "max_memory": pipeline.store.max_record,
            "emotion_total": sum(counts.values()),
        },
        "emotions": {"counts": counts, "total": sum(counts.values())},
        "config": {
            "values": config_store.effective(),
            "fields": config_store.FIELDS,
        },
        "restart_required": sorted(_RESTART_PENDING),
    }


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------


class ConfigIn(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


@router.get("/config")
async def get_config() -> dict[str, Any]:
    return {
        "values": config_store.effective(),
        "fields": config_store.FIELDS,
        "restart_required": sorted(_RESTART_PENDING),
    }


@router.post("/config")
async def save_config(body: ConfigIn) -> dict[str, Any]:
    try:
        _, restart = config_store.save(body.values)
    except config_store.ConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    config_store.sync_runtime_state()
    await config_store.reload_model()
    _RESTART_PENDING.update(restart)
    return {
        "values": config_store.effective(),
        "restart_required": sorted(_RESTART_PENDING),
    }


# ---------------------------------------------------------------------------
# 人格与提示词
# ---------------------------------------------------------------------------


def _prompts():
    """延迟导入，避免 WebUI 在没有 nonebot 初始化时 import 整个插件包。"""
    from bot_plugins.ai_chat import prompts

    return prompts


class PromptsIn(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


@router.get("/prompts")
async def get_prompts() -> dict[str, Any]:
    prompts = _prompts()
    return {
        "values": prompts.current(),
        "defaults": prompts.defaults(),
        "fields": prompts.FIELDS,
        "file": prompts.PROMPTS_FILE.name,
    }


@router.post("/prompts")
async def save_prompts(body: PromptsIn) -> dict[str, Any]:
    prompts = _prompts()
    try:
        values = prompts.save(body.values)
    except prompts.PromptError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"values": values, "defaults": prompts.defaults(), "fields": prompts.FIELDS}


@router.post("/prompts/reset")
async def reset_prompts() -> dict[str, Any]:
    prompts = _prompts()
    return {"values": prompts.reset(), "defaults": prompts.defaults(), "fields": prompts.FIELDS}


# ---------------------------------------------------------------------------
# 设定书（世界书 / 角色书）
# ---------------------------------------------------------------------------


def _worldbook():
    from bot_plugins.ai_chat import worldbook

    return worldbook


def _books_path():
    return pathlib.Path(cfg.WORLDBOOK_FILE)


def _book_summary(book) -> dict[str, Any]:
    return {
        "id": book.id,
        "name": book.name,
        "kind": book.kind,
        "entries": [
            {
                "uid": entry.uid,
                "title": entry.title,
                "keys": entry.keys,
                "keys_secondary": entry.keys_secondary,
                "content": entry.content,
                "enabled": entry.enabled,
                "constant": entry.constant,
                "order": entry.order,
                "probability": entry.probability,
                "position": entry.position,
                "logic": entry.logic,
            }
            for entry in book.sorted_entries()
        ],
    }


class BookImport(BaseModel):
    book: Any = Field(default=None)
    json_text: str = ""
    kind: str = "world"


class EntryIn(BaseModel):
    book_id: str
    uid: int
    title: str | None = None
    content: str | None = None
    keys: list[str] | None = None
    enabled: bool | None = None
    constant: bool | None = None
    probability: int | None = None


@router.get("/books")
async def list_books() -> dict[str, Any]:
    worldbook = _worldbook()
    books = worldbook.load_books(_books_path())
    return {
        "books": [_book_summary(book) for book in books],
        "file": _books_path().name,
        "enabled": bool(getattr(cfg, "WORLDBOOK_ENABLED", True)),
        "max_chars": int(getattr(cfg, "WORLDBOOK_MAX_CHARS", 1200)),
    }


@router.post("/books/import")
async def import_book(body: BookImport) -> dict[str, Any]:
    worldbook = _worldbook()
    raw = body.book
    if raw is None:
        try:
            raw = json.loads(body.json_text or "{}")
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"JSON 解析失败：{exc}") from exc
    try:
        book = worldbook.book_from_st(raw, fallback_name="导入的世界书", kind=body.kind)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    books = worldbook.load_books(_books_path())
    books.append(book)
    worldbook.save_books(_books_path(), books)
    return {"book": _book_summary(book), "books": [_book_summary(item) for item in books]}


@router.delete("/books/{book_id}")
async def delete_book(book_id: str) -> dict[str, Any]:
    worldbook = _worldbook()
    books = [book for book in worldbook.load_books(_books_path()) if book.id != book_id]
    worldbook.save_books(_books_path(), books)
    return {"books": [_book_summary(book) for book in books]}


@router.put("/books/entry")
async def update_entry(body: EntryIn) -> dict[str, Any]:
    worldbook = _worldbook()
    books = worldbook.load_books(_books_path())
    for book in books:
        if book.id != body.book_id:
            continue
        for entry in book.entries:
            if entry.uid != body.uid:
                continue
            if body.title is not None:
                entry.title = body.title
            if body.content is not None:
                entry.content = body.content
            if body.keys is not None:
                entry.keys = [key.strip() for key in body.keys if key.strip()]
            if body.enabled is not None:
                entry.enabled = body.enabled
            if body.constant is not None:
                entry.constant = body.constant
            if body.probability is not None:
                entry.probability = max(0, min(100, body.probability))
            worldbook.save_books(_books_path(), books)
            return {"book": _book_summary(book)}
    raise HTTPException(status_code=404, detail="没找到这条设定书条目。")


@router.get("/books/{book_id}/export")
async def export_book(book_id: str) -> dict[str, Any]:
    worldbook = _worldbook()
    for book in worldbook.load_books(_books_path()):
        if book.id == book_id:
            return {"book": worldbook.book_to_st(book)}
    raise HTTPException(status_code=404, detail="没找到这本设定书。")


# ---------------------------------------------------------------------------
# 酒馆角色卡（JSON / PNG）
# ---------------------------------------------------------------------------


def _cards():
    from bot_plugins.ai_chat import cards

    return cards


def _card_profile(raw: dict[str, Any]) -> dict[str, Any]:
    cards = _cards()
    return cards.card_profile(cards.normalize_card(raw))


def _read_card(body: CardIn) -> dict[str, Any]:
    cards = _cards()
    if body.png_base64:
        try:
            data = base64.b64decode(body.png_base64.split(",", 1)[-1], validate=True)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=f"PNG 数据不合法：{exc}") from exc
        try:
            raw = cards.card_json_from_png(data)
        except cards.CardError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return cards.normalize_card(raw)
    try:
        raw = json.loads(body.json_text or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"JSON 解析失败：{exc}") from exc
    try:
        return cards.normalize_card(raw)
    except cards.CardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class CardIn(BaseModel):
    json_text: str = ""
    png_base64: str = ""
    apply: bool = False


@router.post("/cards/import")
async def import_card(body: CardIn) -> dict[str, Any]:
    prompts = _prompts()
    card = _read_card(body)
    profile = _cards().card_profile(card)
    book = profile["book"]
    summary = {
        "name": profile["name"],
        "persona_preview": profile["persona"][:400],
        "persona_chars": len(profile["persona"]),
        "example_user": profile["example_user"][:200],
        "example_assistant": profile["example_assistant"][:200],
        "book": (
            {"name": book.name, "entries": len(book.entries)} if book is not None else None
        ),
        "applied": False,
    }
    if not body.apply:
        return summary

    values = prompts.current()
    if profile["name"]:
        values["ai_name"] = profile["name"]
    if profile["persona"]:
        values["persona"] = profile["persona"]
    if profile["example_user"]:
        values["example_user"] = profile["example_user"]
    if profile["example_assistant"]:
        values["example_assistant"] = profile["example_assistant"]
    try:
        prompts.save(values)
    except prompts.PromptError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if book is not None:
        worldbook = _worldbook()
        books = [item for item in worldbook.load_books(_books_path()) if item.id != book.id]
        books.append(book)
        worldbook.save_books(_books_path(), books)
        summary["book"] = {"name": book.name, "entries": len(book.entries), "imported": True}
    summary["applied"] = True
    return summary


class PreviewIn(BaseModel):
    text: str = Field(default="", max_length=500)


@router.post("/preview")
async def preview_messages(body: PreviewIn) -> dict[str, Any]:
    from bot_plugins.ai_chat.memory import estimate_tokens

    pipeline = _pipeline()
    group = "webui-preview"
    text = body.text.strip() or "你好呀"
    pipeline.reset_group(group)
    pipeline.remember_user(group, "预览用户", cfg.WEBUI_SESSION_BOT_ID, text)
    messages = pipeline.build_messages(group, cfg.WEBUI_SESSION_BOT_ID)
    pipeline.reset_group(group)
    rendered = []
    total_chars = 0
    for message in messages:
        content = str(message.get("content") or "")
        total_chars += len(content)
        rendered.append(
            {
                "role": message.get("role", ""),
                "content": content,
                "images": len(message.get("images") or []),
                "chars": len(content),
            }
        )
    return {
        "messages": rendered,
        "chars": total_chars,
        "approx_tokens": estimate_tokens("名" * total_chars) if total_chars else 0,
    }


# ---------------------------------------------------------------------------
# 群聊
# ---------------------------------------------------------------------------


class GroupIn(BaseModel):
    group_id: str = Field(min_length=3, max_length=12)


class GroupPatch(BaseModel):
    enabled: bool | None = None
    water_enabled: bool | None = None
    water_probability: float | None = Field(default=None, ge=0, le=1)


@router.post("/groups")
async def add_group(body: GroupIn) -> dict[str, Any]:
    group_id = body.group_id.strip()
    if not _GROUP_ID.match(group_id):
        raise HTTPException(status_code=400, detail="群号必须是 3-12 位数字喵")
    try:
        config_store.save({"ALLOW_GROUPS": sorted({*cfg.ALLOW_GROUPS, group_id})})
    except config_store.ConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    config_store.sync_runtime_state()
    return _group_payload(group_id)


@router.delete("/groups/{group_id}")
async def remove_group(group_id: str) -> dict[str, Any]:
    if group_id not in cfg.ALLOW_GROUPS:
        raise HTTPException(status_code=404, detail="这个群不在白名单里喵")
    try:
        config_store.save({"ALLOW_GROUPS": sorted(cfg.ALLOW_GROUPS - {group_id})})
    except config_store.ConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    config_store.sync_runtime_state()
    return {"ok": True, "removed": group_id}


@router.patch("/groups/{group_id}")
async def patch_group(group_id: str, body: GroupPatch) -> dict[str, Any]:
    if group_id not in cfg.ALLOW_GROUPS:
        raise HTTPException(status_code=404, detail="这个群不在白名单里喵")
    state = _runtime().state(group_id)
    if body.enabled is not None:
        state.enabled = body.enabled
    if body.water_enabled is not None:
        state.water_enabled = body.water_enabled
    if body.water_probability is not None:
        state.water_probability = body.water_probability
    return _group_payload(group_id)


@router.get("/groups/{group_id}/memory")
async def get_memory(group_id: str) -> dict[str, Any]:
    pipeline = _pipeline()
    records = pipeline.store.records(group_id)
    return {
        "group_id": group_id,
        "max_records": pipeline.store.max_record,
        "records": [
            {
                "role": record.role,
                "content": record.content,
                "mark": record.mark,
                "chars": len(record.content),
            }
            for record in records
        ],
    }


@router.delete("/groups/{group_id}/memory")
async def clear_memory(group_id: str) -> dict[str, Any]:
    removed = _pipeline().reset_group(group_id)
    return {"ok": True, "removed": removed}


# ---------------------------------------------------------------------------
# 群名
# ---------------------------------------------------------------------------


class GroupNameIn(BaseModel):
    name: str = Field(default="", max_length=40)


@router.get("/group-names")
def list_group_names() -> dict[str, Any]:
    return {"ok": True, "names": _group_names().all_names()}


@router.put("/group-names/{group_id}")
async def set_group_name(group_id: str, body: GroupNameIn) -> dict[str, Any]:
    if not _GROUP_ID.match(group_id):
        raise HTTPException(status_code=400, detail="群号必须是 3-12 位数字喵")
    name = _group_names().rename(group_id, body.name)
    return {"ok": True, "group_id": group_id, "name": name}


# ---------------------------------------------------------------------------
# 测试群聊：模拟多个成员，走真实管线但不发到 QQ
# ---------------------------------------------------------------------------


def _testchat_payload(state: dict[str, Any]) -> dict[str, Any]:
    module = _testchat()
    return {
        "ok": True,
        "group_id": module.GROUP_ID,
        "name": state.get("name") or module.DEFAULT_NAME,
        "bot_id": WEBUI_SESSION_BOT_ID,
        "members": state.get("members") or [],
        "messages": state.get("messages") or [],
        "max_members": module.MAX_MEMBERS,
        "max_messages": module.MAX_MESSAGES,
        "water_enabled": bool(state.get("water_enabled", module.DEFAULT_WATER_ENABLED)),
        "water_probability": float(
            state.get("water_probability", module.DEFAULT_WATER_PROBABILITY)
        ),
    }


class TestChatIn(BaseModel):
    name: str = Field(default="", max_length=40)
    water_enabled: bool | None = None
    water_probability: float | None = Field(default=None, ge=0.0, le=1.0)


class TestChatMemberIn(BaseModel):
    name: str = Field(default="", max_length=20)


class TestChatMessageIn(BaseModel):
    user_id: int
    text: str = Field(default="", max_length=500)
    mention: bool = False


@router.get("/testchat")
def get_testchat() -> dict[str, Any]:
    return _testchat_payload(_testchat().load())


@router.post("/testchat")
def update_testchat(body: TestChatIn) -> dict[str, Any]:
    module = _testchat()
    state = module.load()
    module.rename(state, body.name)
    if body.water_enabled is not None or body.water_probability is not None:
        module.update_settings(
            state,
            water_enabled=body.water_enabled,
            water_probability=body.water_probability,
        )
    return _testchat_payload(state)


@router.post("/testchat/members")
def add_testchat_member(body: TestChatMemberIn) -> dict[str, Any]:
    module = _testchat()
    state = module.load()
    try:
        member = module.add_member(state, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    payload = _testchat_payload(state)
    payload["member"] = member
    return payload


@router.delete("/testchat/members/{user_id}")
def remove_testchat_member(user_id: int) -> dict[str, Any]:
    module = _testchat()
    state = module.load()
    try:
        module.remove_member(state, user_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="没有这个成员喵") from exc
    return _testchat_payload(state)


@router.post("/testchat/messages")
async def send_testchat_message(body: TestChatMessageIn) -> dict[str, Any]:
    module = _testchat()
    pipeline = _pipeline()
    state = module.load()
    try:
        member = module.find_member(state, body.user_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="没有这个成员喵") from exc
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="先说点什么喵")

    # 和真实群聊一样先落用户消息与记忆（ignore 策略不记），再决定要不要回复
    policy = pipeline.bot_reply_policy(member["user_id"])
    occurred_at = int(time.time() * 1000)
    module.append(state, "user", member["name"], member["user_id"], text, ts=occurred_at)
    if policy != "ignore":
        pipeline.remember_user(module.GROUP_ID, member["name"], member["user_id"], text)

    water_enabled = bool(state.get("water_enabled", module.DEFAULT_WATER_ENABLED))
    water_probability = float(
        state.get("water_probability", module.DEFAULT_WATER_PROBABILITY)
    )
    # 和真实群聊同一条决策链：状态、概率、短路链统一由 pipeline.decide 判定
    decision = state.setdefault("decision", {})
    ctx = pipeline.ReplyContext(
        bot_id=int(WEBUI_SESSION_BOT_ID),
        last_msg_id=str(decision.get("last_msg_id") or ""),
        last_reply=float(decision.get("last_reply") or 0.0),
        bot_replies=[float(item) for item in decision.get("bot_replies") or []],
    )
    plan = pipeline.decide(
        module.GROUP_ID,
        ctx,
        is_tome=body.mention,
        water_enabled=water_enabled,
        water_probability=water_probability,
    )
    state["decision"] = {
        "last_msg_id": ctx.last_msg_id,
        "last_reply": ctx.last_reply,
        "bot_replies": list(ctx.bot_replies),
    }
    if plan.action != "reply":
        module.save(state)
        payload = _testchat_payload(state)
        payload["replied"] = False
        payload["reason"] = "；".join(plan.reasons) if plan.reasons else plan.summary
        return payload

    focus = pipeline.focus_hint(member["name"], member["user_id"], text, 1)
    try:
        async with pipeline.group_lock(module.GROUP_ID):
            messages = await pipeline.generate_reply(
                module.GROUP_ID,
                WEBUI_SESSION_BOT_ID,
                focus=focus,
                split_fallback=True,
                plan=plan,
            )
    except LLMError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    for message in messages:
        module.append(
            state,
            "bot",
            cfg.AI_NAME,
            int(WEBUI_SESSION_BOT_ID),
            message.extract_plain_text(),
        )

    pipeline.note_reply(ctx)
    state["decision"] = {
        "last_msg_id": ctx.last_msg_id,
        "last_reply": ctx.last_reply,
        "bot_replies": list(ctx.bot_replies),
    }
    module.save(state)
    payload = _testchat_payload(state)
    payload["bubbles"] = pipeline.bubbles(messages)
    payload["replied"] = True
    payload["reason"] = ""
    return payload


@router.post("/testchat/reset")
def reset_testchat() -> dict[str, Any]:
    module = _testchat()
    state = module.load()
    module.clear_messages(state)
    _pipeline().reset_group(module.GROUP_ID)
    return _testchat_payload(state)


# ---------------------------------------------------------------------------
# 试聊
# ---------------------------------------------------------------------------


class ChatIn(BaseModel):
    text: str = Field(default="", max_length=500)
    images: list[dict[str, str]] = Field(default_factory=list)


_IMAGE_MIME = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"}


def _validate_chat_images(images: list[dict[str, str]]) -> list[dict[str, str]]:
    """校验网页拖进来的图片，返回规范化后的列表。"""
    if not images:
        return []
    from bot_config import VISION_MAX_BYTES, VISION_MAX_IMAGES

    if len(images) > VISION_MAX_IMAGES:
        raise HTTPException(status_code=400, detail=f"一条消息最多 {VISION_MAX_IMAGES} 张图")
    limit = max(VISION_MAX_BYTES, 1)
    cleaned: list[dict[str, str]] = []
    for index, item in enumerate(images, start=1):
        payload = str(item.get("base64") or "").strip()
        mime = str(item.get("mime") or "").strip().lower()
        if not payload:
            raise HTTPException(status_code=400, detail=f"第 {index} 张图没有数据")
        if mime == "image/jpg":
            mime = "image/jpeg"
        if mime not in _IMAGE_MIME:
            raise HTTPException(status_code=400, detail=f"第 {index} 张图格式不支持：{mime or '未知'}")
        # base64 每 4 个字符还原 3 字节，留一点余量再比较
        if len(payload) * 3 // 4 > limit:
            raise HTTPException(status_code=400, detail=f"第 {index} 张图太大（上限 {limit // 1024} KB）")
        cleaned.append({"base64": payload, "mime": mime})
    return cleaned


@router.post("/chat")
async def webui_chat(body: ChatIn) -> dict[str, Any]:
    from bot_plugins.ai_chat.errors import LLMError
    from bot_plugins.ai_chat.text import extract_emotions

    pipeline = _pipeline()
    images = _validate_chat_images(body.images)
    text = body.text.strip()
    if not text and not images:
        raise HTTPException(status_code=400, detail="说点什么，或者拖一张图进来")
    if images and not _llm().supports_vision:
        raise HTTPException(
            status_code=400,
            detail="当前模型不支持看图：换一个多模态模型，或在「模型与设置 › 模型源」里把它的名字加进「能看图的模型」",
        )

    group_id = WEBUI_TEST_GROUP
    async with pipeline.group_lock(group_id):
        pipeline.remember_user(group_id, "网页访客", "webui", text or "[图片]")
        try:
            messages = await pipeline.generate_reply(
                group_id, WEBUI_SESSION_BOT_ID, images=images or None
            )
        except LLMError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    records = pipeline.store.records(group_id)
    assistant = next((item for item in reversed(records) if item.role == "assistant"), None)
    emotions: list[str] = []
    if assistant is not None:
        emotions, _ = extract_emotions(assistant.content)

    return {
        "reply": "".join(message.extract_plain_text() for message in messages),
        "has_image": any(segment.type == "image" for message in messages for segment in message),
        "emotions": emotions,
        "records": len(records),
    }


@router.post("/chat/reset")
async def reset_chat() -> dict[str, Any]:
    removed = _pipeline().reset_group(WEBUI_TEST_GROUP)
    return {"ok": True, "removed": removed}


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------


def _schedule_exit(delay: float = 0.8) -> None:
    """给响应留出返回时间，然后结束整个进程。"""
    timer = threading.Timer(delay, lambda: os._exit(0))
    timer.daemon = True
    timer.start()


@router.post("/shutdown")
async def shutdown(request: Request) -> dict[str, object]:
    """只允许本机停止服务；远端必须显式拒绝，避免误操作。"""
    host = (request.client.host if request.client else "") or ""
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise HTTPException(status_code=403, detail="只允许本机停止服务")
    _schedule_exit()
    return {"ok": True, "message": "服务将在 1 秒内停止"}


@router.get("/logs")
async def get_logs(
    lines: int = Query(default=200, ge=10, le=2000),
    file: str = Query(default="app", pattern="^(app|access)$"),
) -> dict[str, Any]:
    """返回最近的日志：`file=app` 业务日志，`file=access` HTTP 访问日志。"""
    from logsetup import ACCESS_LOG, APP_LOG

    path = ACCESS_LOG if file == "access" else APP_LOG
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return {"lines": [], "path": str(path), "hint": "还没有日志文件，启动后会自动创建"}
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"读取日志失败：{exc}") from exc
    return {"lines": text.splitlines()[-lines:], "path": str(path), "file": file}


# ---------------------------------------------------------------------------
# 模型
# ---------------------------------------------------------------------------


class SyncIn(BaseModel):
    source: str | None = None


class SwitchIn(BaseModel):
    source: str | None = None
    index: int | None = None


@router.post("/models/sync")
async def sync_models(body: SyncIn | None = None) -> dict[str, Any]:
    from bot_plugins.ai_chat.errors import LLMError

    llm = _llm()
    try:
        models = await llm.sync_models(body.source if body else None)
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    # 把同步结果写进覆盖配置，重启后不用再同步
    config_store.save({"MODELS": copy.deepcopy(cfg.MODELS)})
    await config_store.reload_model()
    return {"models": models, "model": _model_info()}


class DiscoverIn(BaseModel):
    type: str = "ollama"
    url: str
    api_key: str | None = None


@router.post("/models/discover")
async def discover_models(body: DiscoverIn) -> dict[str, Any]:
    """按临时配置探测某个源现在有哪些模型，给「添加模型源」弹窗用。"""
    from bot_plugins.ai_chat.errors import LLMError
    from bot_plugins.ai_chat.providers import create_provider
    from bot_plugins.ai_chat.providers.base import GenerationParams

    spec: dict[str, Any] = {"type": body.type or "ollama", "url": body.url.strip()}
    if body.api_key:
        spec["api_key"] = body.api_key.strip()
    provider = None
    try:
        provider = create_provider(
            "probe", spec, params=GenerationParams.from_config(), timeout=cfg.REQUEST_TIMEOUT
        )
        models = await provider.list_models()
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    finally:
        if provider is not None:
            await provider.aclose()
    return {"models": models}


@router.post("/models/switch")
async def switch_model(body: SwitchIn) -> dict[str, Any]:
    from bot_plugins.ai_chat.errors import LLMError

    llm = _llm()
    try:
        if body.source:
            llm.switch_source(body.source)
        if body.index is not None:
            llm.switch_model(body.index)
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    try:
        config_store.save(
            {"DEFAULT_SOURCE": llm.source, "DEFAULT_MODEL_INDEX": llm.index}
        )
    except config_store.ConfigError as exc:  # pragma: no cover - 理论上不会发生
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"model": _model_info()}


# ---------------------------------------------------------------------------
# 表情包预览
# ---------------------------------------------------------------------------


@router.get("/emotions/{emotion}")
async def emotion_preview(emotion: str) -> FileResponse:
    import random

    if emotion not in cfg.EMOTIONS:
        raise HTTPException(status_code=404, detail="没有这个情绪喵")
    candidates = _pipeline().emotion_candidates(emotion)
    if not candidates:
        raise HTTPException(status_code=404, detail="这个情绪还没有表情包喵")
    path = random.choice(candidates)
    return FileResponse(path)
