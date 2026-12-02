"""WebUI 的 HTTP 接口（FastAPI TestClient，不启动真实服务器）。"""

from __future__ import annotations

import copy
import json
import types

import nonebot
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import bot_config as cfg

# 接口在调用时才会去 import 插件模块，这里先把 NoneBot 初始化好。
nonebot.init(
    driver="~fastapi",
    host="127.0.0.1",
    port=2,
    superusers={"1919810"},
    command_start={"/"},
    log_level="WARNING",
    _env_file=None,
)

from webui import api as webui_api  # noqa: E402
from webui import config_store  # noqa: E402

KEYS = [field["key"] for field in config_store.FIELDS]


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    saved = {key: copy.deepcopy(getattr(cfg, key)) for key in KEYS}
    monkeypatch.setattr(cfg, "BASE_DIR", tmp_path)
    monkeypatch.setattr(cfg, "_WEBUI_OVERLAY", tmp_path / config_store.OVERLAY_NAME)
    webui_api._RESTART_PENDING.clear()
    try:
        yield tmp_path
    finally:
        for key, value in saved.items():
            setattr(cfg, key, value)
        webui_api._RESTART_PENDING.clear()


@pytest.fixture
def client(sandbox):
    app = FastAPI()
    app.include_router(webui_api.public_router, prefix="/api")
    app.include_router(webui_api.router, prefix="/api")
    with TestClient(app) as test_client:
        yield test_client


def test_health_needs_no_auth(client):
    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["name"] == "tomato-webui"
    assert payload["version"] == webui_api.VERSION


def test_access_control_blocks_remote_without_token(monkeypatch):
    remote = types.SimpleNamespace(
        client=types.SimpleNamespace(host="8.8.8.8"),
        headers={},
        query_params={},
    )
    with pytest.raises(HTTPException) as error:
        webui_api.require_access(remote)
    assert error.value.status_code == 403

    monkeypatch.setenv("WEBUI_TOKEN", "s3cret")
    allowed = types.SimpleNamespace(
        client=types.SimpleNamespace(host="8.8.8.8"),
        headers={"x-webui-token": "s3cret"},
        query_params={},
    )
    assert webui_api.require_access(allowed) is None

    local = types.SimpleNamespace(
        client=types.SimpleNamespace(host="127.0.0.1"),
        headers={},
        query_params={},
    )
    assert webui_api.require_access(local) is None


def test_status_shape(client):
    response = client.get("/api/status")

    assert response.status_code == 200
    payload = response.json()
    assert {segment["group_id"] for segment in payload["groups"]} == set(cfg.ALLOW_GROUPS)
    assert payload["stats"]["group_count"] == len(cfg.ALLOW_GROUPS)
    assert payload["model"]["sources"]
    assert "ALLOW_GROUPS" in payload["config"]["values"]
    assert len(payload["config"]["fields"]) == len(KEYS)
    assert set(payload["emotions"]["counts"]) == set(cfg.EMOTIONS)


def test_get_config(client):
    payload = client.get("/api/config").json()

    assert set(payload["values"]) == set(KEYS)
    assert payload["fields"] == config_store.FIELDS


def test_save_config_applies_and_persists(client, sandbox):
    response = client.post("/api/config", json={"values": {"TEMPERATURE": 0.42, "MAX_MEMORY": 9}})

    assert response.status_code == 200
    payload = response.json()
    assert payload["values"]["TEMPERATURE"] == 0.42
    assert cfg.TEMPERATURE == 0.42
    overlay = json.loads((sandbox / config_store.OVERLAY_NAME).read_text(encoding="utf-8"))
    assert overlay["MAX_MEMORY"] == 9


def test_save_config_rejects_bad_value(client):
    response = client.post("/api/config", json={"values": {"TEMPERATURE": 5}})

    assert response.status_code == 400
    assert "温度" in response.json()["detail"]


def test_restart_required_is_empty_for_hot_fields(client):
    response = client.post("/api/config", json={"values": {"AI_NAME": "mikan"}})

    assert response.status_code == 200
    assert response.json()["restart_required"] == []
    assert client.get("/api/status").json()["restart_required"] == []


def test_group_crud(client):
    created = client.post("/api/groups", json={"group_id": "654321"})
    assert created.status_code == 200
    assert "654321" in cfg.ALLOW_GROUPS

    patched = client.patch(
        "/api/groups/654321",
        json={"enabled": False, "water_enabled": True, "water_probability": 0.5},
    )
    assert patched.status_code == 200
    payload = patched.json()
    assert payload["enabled"] is False
    assert payload["water_enabled"] is True
    assert payload["water_probability"] == 0.5

    removed = client.delete("/api/groups/654321")
    assert removed.status_code == 200
    assert "654321" not in cfg.ALLOW_GROUPS

    assert client.delete("/api/groups/654321").status_code == 404
    assert client.post("/api/groups", json={"group_id": "abc"}).status_code == 400


def test_testchat_members_and_rename(client, sandbox, monkeypatch):
    from bot_plugins.ai_chat import testchat

    monkeypatch.setattr(testchat, "STORE", sandbox / "testchat.json")

    first = client.get("/api/testchat")
    assert first.status_code == 200
    payload = first.json()
    assert payload["group_id"] == testchat.GROUP_ID
    assert len(payload["members"]) == 1

    added = client.post("/api/testchat/members", json={"name": "烧饼"}).json()
    assert [item["name"] for item in added["members"]] == ["番茄", "烧饼"]
    user_ids = {item["user_id"] for item in added["members"]}
    assert len(user_ids) == 2, "QQ 号要互不重复"

    removed = client.delete(f"/api/testchat/members/{added['member']['user_id']}")
    assert removed.status_code == 200
    assert [item["name"] for item in removed.json()["members"]] == ["番茄"]
    assert client.delete(f"/api/testchat/members/{added['member']['user_id']}").status_code == 404

    renamed = client.post("/api/testchat", json={"name": "深夜食堂"}).json()
    assert renamed["name"] == "深夜食堂"
    assert client.post("/api/testchat/members", json={"name": "  "}).status_code == 400


def test_group_names_endpoint(client, sandbox, monkeypatch):
    from webui import group_names

    monkeypatch.setattr(group_names, "STORE", sandbox / "group_names.json")
    group_names.rename("123456", "测试群")
    payload = client.get("/api/group-names").json()
    assert payload["names"]["123456"] == "测试群"

    patched = client.put("/api/group-names/123456", json={"name": "改过的群名"})
    assert patched.status_code == 200
    assert patched.json()["name"] == "改过的群名"
    assert client.put("/api/group-names/abc", json={"name": "x"}).status_code == 400


def test_group_overview_briefs_recent_memory(client):
    """群概览卡片需要的摘要字段：token 预算、最近一条、最近 5 条预览。"""
    from bot_plugins.ai_chat import pipeline

    group_id = "888888"
    pipeline.reset_group(group_id)
    pipeline.remember_user(group_id, "兔子", "10002", "今天也要开心喵")
    pipeline.remember_user(group_id, "兔子", "10002", "第二条消息")

    client.post("/api/groups", json={"group_id": group_id})
    try:
        payload = client.get("/api/status").json()
        group = next(item for item in payload["groups"] if item["group_id"] == group_id)

        assert group["name"] == ""
        assert group["records"] == 2
        assert group["tokens"] > 0
        assert group["token_budget"] > 0
        assert isinstance(group["last_at"], int)
        assert len(group["recent"]) == 2
        newest = group["recent"][0]
        assert newest["role"] == "user"
        assert newest["header"] == "兔子(10002)"
        assert newest["text"] == "第二条消息"
        assert newest["at"] == group["last_at"]
    finally:
        client.delete(f"/api/groups/{group_id}")
        pipeline.reset_group(group_id)


def test_memory_endpoints(client):
    from bot_plugins.ai_chat import pipeline

    group_id = "777777"
    pipeline.reset_group(group_id)
    pipeline.remember_user(group_id, "测试", "10001", "记住这句话喵")

    payload = client.get(f"/api/groups/{group_id}/memory").json()
    assert payload["records"]
    assert payload["records"][-1]["content"].endswith("喵")
    assert payload["records"][-1]["role"] == "user"

    cleared = client.delete(f"/api/groups/{group_id}/memory").json()
    assert cleared["removed"] >= 1
    assert client.get(f"/api/groups/{group_id}/memory").json()["records"] == []


def test_chat_roundtrip(client, monkeypatch):
    from bot_plugins.ai_chat import pipeline

    async def fake_chat(messages, **_kwargs):
        return "好耶喵！--*happy*--"

    monkeypatch.setattr(pipeline.llm, "chat", fake_chat)
    pipeline.reset_group(webui_api.WEBUI_TEST_GROUP)

    response = client.post("/api/chat", json={"text": "你好呀"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["reply"].startswith("好耶")
    assert "happy" in payload["emotions"]
    assert payload["records"] >= 2

    reset = client.post("/api/chat/reset").json()
    assert reset["ok"] is True


def test_chat_reports_llm_errors(client, monkeypatch):
    from bot_plugins.ai_chat import pipeline
    from bot_plugins.ai_chat.errors import LLMError

    async def broken_chat(messages, **_kwargs):
        raise LLMError("模型挂了喵")

    monkeypatch.setattr(pipeline.llm, "chat", broken_chat)

    response = client.post("/api/chat", json={"text": "在吗"})

    assert response.status_code == 502
    assert "模型挂了喵" in response.json()["detail"]


def test_logs_endpoint(client, sandbox):
    log_dir = sandbox / "logs"
    log_dir.mkdir()
    content = "\n".join(f"第{index}行" for index in range(1, 13)) + "\n"
    (log_dir / "bot.log").write_text(content, encoding="utf-8")

    payload = client.get("/api/logs?lines=10").json()

    assert payload["lines"][-1] == "第12行"
    assert len(payload["lines"]) == 10
    assert payload["path"].endswith("bot.log")


def test_models_switch(client):
    response = client.post("/api/models/switch", json={"source": "local", "index": 0})

    assert response.status_code == 200
    assert response.json()["model"]["source"] == "local"


def test_model_sync_persists_list(client, monkeypatch, sandbox):
    from bot_plugins.ai_chat.model import llm

    target_source = llm.source

    async def fake_sync(source=None):
        llm.sources[target_source]["model"] = ["synced-model"]
        return ["synced-model"]

    monkeypatch.setattr(llm, "sync_models", fake_sync)

    response = client.post("/api/models/sync", json={})

    assert response.status_code == 200
    assert response.json()["models"] == ["synced-model"]
    overlay = json.loads((sandbox / config_store.OVERLAY_NAME).read_text(encoding="utf-8"))
    assert overlay["MODELS"][target_source]["model"] == ["synced-model"]


def test_emotion_preview_serves_image(client):
    response = client.get("/api/emotions/happy")

    assert response.status_code in {200, 404}
    if response.status_code == 200:
        assert response.headers["content-type"].startswith("image/")


def test_prompts_roundtrip_and_validation(client, sandbox, monkeypatch):
    from bot_plugins.ai_chat import prompts

    monkeypatch.setattr(prompts, "PROMPTS_FILE", sandbox / "webui_prompts.json")

    data = client.get("/api/prompts").json()
    assert data["fields"] and "persona" in data["values"] and "prefix" in data["values"]
    assert data["file"] == "webui_prompts.json"
    assert data["values"]["ai_name"] == "tomato"
    assert data["defaults"]["ai_name"] == "tomato"

    values = dict(data["values"])
    values["persona"] = values["persona"] + "\n额外设定喵。"
    values["ai_name"] = "mikan"
    saved = client.post("/api/prompts", json={"values": values})

    assert saved.status_code == 200
    assert "额外设定喵" in saved.json()["values"]["persona"]
    assert "额外设定喵" in prompts.SYSTEM_PROMPT
    assert "mikan" in prompts.SYSTEM_PROMPT
    assert (sandbox / "webui_prompts.json").exists()
    stored = json.loads((sandbox / "webui_prompts.json").read_text(encoding="utf-8"))
    assert stored["ai_name"] == "mikan"
    assert prompts.SYSTEM_PROMPT.count("mikan") >= 1

    bad = dict(values)
    bad["persona"] = ""
    assert client.post("/api/prompts", json={"values": bad}).status_code == 400

    bad_name = dict(values)
    bad_name["ai_name"] = "   "
    assert client.post("/api/prompts", json={"values": bad_name}).status_code == 400

    reset = client.post("/api/prompts/reset")
    assert reset.status_code == 200
    assert not (sandbox / "webui_prompts.json").exists()
    assert "额外设定喵" not in prompts.SYSTEM_PROMPT
    assert reset.json()["values"]["ai_name"] == "tomato"


def test_chat_accepts_dragged_images(client, monkeypatch):
    from bot_plugins.ai_chat import pipeline

    captured: dict = {}

    async def fake_chat(messages, **_kwargs):
        captured["messages"] = messages
        return "看到了喵--*happy*--"

    monkeypatch.setattr(pipeline.llm, "chat", fake_chat)
    monkeypatch.setattr(type(pipeline.llm), "supports_vision", property(lambda self: True))
    pipeline.reset_group(webui_api.WEBUI_TEST_GROUP)

    image = {"base64": "QUJD", "mime": "image/png"}
    response = client.post("/api/chat", json={"text": "", "images": [image]})

    assert response.status_code == 200
    assert captured["messages"][-1]["images"] == [image]
    records = client.get(f"/api/groups/{webui_api.WEBUI_TEST_GROUP}/memory").json()["records"]
    assert records[0]["content"].endswith("[图片]")
    client.post("/api/chat/reset")


def test_chat_rejects_images_without_vision_model(client, monkeypatch):
    from bot_plugins.ai_chat import pipeline

    monkeypatch.setattr(type(pipeline.llm), "supports_vision", property(lambda self: False))
    response = client.post("/api/chat", json={"images": [{"base64": "QUJD", "mime": "image/png"}]})

    assert response.status_code == 400
    assert "多模态" in response.json()["detail"]


def test_chat_rejects_bad_images(client):
    from bot_plugins.ai_chat import pipeline

    pipeline.reset_group(webui_api.WEBUI_TEST_GROUP)

    empty = client.post("/api/chat", json={"text": ""})
    assert empty.status_code == 400

    bad_mime = client.post(
        "/api/chat", json={"images": [{"base64": "QUJD", "mime": "application/pdf"}]}
    )
    assert bad_mime.status_code == 400

    blank = client.post("/api/chat", json={"images": [{"base64": "", "mime": "image/png"}]})
    assert blank.status_code == 400

def test_webui_session_uses_config() -> None:
    assert webui_api.WEBUI_TEST_GROUP == cfg.WEBUI_SESSION_GROUP
    assert webui_api.WEBUI_SESSION_BOT_ID == cfg.WEBUI_SESSION_BOT_ID



def test_books_import_edit_export_delete(client, sandbox, monkeypatch):
    import bot_config as cfg

    monkeypatch.setattr(cfg, "WORLDBOOK_FILE", sandbox / "webui_books.json")
    monkeypatch.setattr(cfg, "WORLDBOOK_ENABLED", True)

    world = {
        "name": "测试世界书",
        "entries": {
            "0": {
                "uid": 0,
                "key": ["龙"],
                "keysecondary": [],
                "comment": "龙族",
                "content": "龙会说人话。",
                "constant": False,
                "selective": True,
                "selectiveLogic": 0,
                "order": 100,
                "position": 0,
                "disable": False,
                "probability": 100,
                "useProbability": True,
                "depth": 4,
                "role": 0,
                "displayIndex": 0,
            }
        },
    }

    imported = client.post("/api/books/import", json={"book": world})
    assert imported.status_code == 200
    body = imported.json()
    book = body["book"]
    assert book["name"] == "测试世界书"
    assert book["entries"][0]["title"] == "龙族"

    listed = client.get("/api/books").json()
    assert len(listed["books"]) == 1
    assert listed["file"] == "webui_books.json"

    updated = client.put(
        "/api/books/entry",
        json={"book_id": book["id"], "uid": 0, "content": "龙喜欢金币。", "enabled": False},
    )
    assert updated.status_code == 200
    entry = updated.json()["book"]["entries"][0]
    assert entry["content"] == "龙喜欢金币。"
    assert entry["enabled"] is False

    exported = client.get(f"/api/books/{book['id']}/export").json()["book"]
    assert exported["entries"]["0"]["content"] == "龙喜欢金币。"
    assert exported["entries"]["0"]["disable"] is True

    deleted = client.delete(f"/api/books/{book['id']}").json()
    assert deleted["books"] == []

    assert client.post("/api/books/import", json={"json_text": "not json"}).status_code == 400
    assert client.put("/api/books/entry", json={"book_id": "missing", "uid": 0}).status_code == 404


CARD_V2 = {
    "spec": "chara_card_v2",
    "spec_version": "2.0",
    "data": {
        "name": "小满",
        "description": "小满是一个爱睡觉的猫娘。",
        "personality": "懒散、粘人。",
        "scenario": "深夜的便利店。",
        "first_mes": "哈啊……现在几点了喵？",
        "mes_example": "<START>\n{{user}}: 你好呀\n{{char}}: 你好喵～",
        "system_prompt": "",
        "post_history_instructions": "",
        "character_book": {
            "name": "小满的世界",
            "entries": [
                {
                    "uid": 0,
                    "key": ["小满"],
                    "content": "小满最喜欢金枪鱼罐头。",
                    "comment": "喜好",
                    "disable": False,
                }
            ],
        },
    },
}


def test_card_import_preview_and_apply(client, sandbox, monkeypatch):
    from bot_plugins.ai_chat import prompts

    monkeypatch.setattr(prompts, "PROMPTS_FILE", sandbox / "webui_prompts.json")
    monkeypatch.setattr(cfg, "WORLDBOOK_FILE", sandbox / "webui_books.json")

    preview = client.post("/api/cards/import", json={"json_text": json.dumps(CARD_V2)})
    assert preview.status_code == 200
    body = preview.json()
    assert body["name"] == "小满"
    assert body["persona_chars"] > 0
    assert body["book"]["entries"] == 1
    assert body["applied"] is False
    assert not (sandbox / "webui_books.json").exists()

    applied = client.post(
        "/api/cards/import", json={"json_text": json.dumps(CARD_V2), "apply": True}
    )
    assert applied.status_code == 200
    assert applied.json()["applied"] is True

    values = client.get("/api/prompts").json()["values"]
    assert values["ai_name"] == "小满"
    assert "爱睡觉的猫娘" in values["persona"]
    assert values["example_assistant"].startswith("你好喵")

    books = client.get("/api/books").json()["books"]
    assert len(books) == 1
    assert books[0]["kind"] == "character"
    assert books[0]["entries"][0]["content"] == "小满最喜欢金枪鱼罐头。"

    assert client.post("/api/cards/import", json={"json_text": "{}"}).status_code == 400
    assert client.post("/api/cards/import", json={"png_base64": "not-base64"}).status_code == 400


def _png_with_card(payload: dict) -> bytes:
    import base64
    import struct
    import zlib

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    text = b"chara\x00" + base64.b64encode(json.dumps(payload).encode("utf-8"))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + chunk(b"tEXt", text)
        + chunk(b"IEND", b"")
    )


def test_card_import_from_png(client, sandbox, monkeypatch):
    from bot_plugins.ai_chat import cards, prompts

    monkeypatch.setattr(prompts, "PROMPTS_FILE", sandbox / "webui_prompts.json")
    monkeypatch.setattr(cfg, "WORLDBOOK_FILE", sandbox / "webui_books.json")

    png = _png_with_card(CARD_V2)
    assert cards.card_json_from_png(png)["data"]["name"] == "小满"

    import base64

    encoded = base64.b64encode(png).decode("ascii")
    response = client.post("/api/cards/import", json={"png_base64": encoded})
    assert response.status_code == 200
    assert response.json()["name"] == "小满"


def test_preview_shows_worldbook_hint(client, sandbox, monkeypatch):
    from bot_plugins.ai_chat import pipeline, worldbook

    monkeypatch.setattr(cfg, "WORLDBOOK_FILE", sandbox / "webui_books.json")
    monkeypatch.setattr(cfg, "WORLDBOOK_ENABLED", True)
    book = worldbook.book_from_st(
        {
            "name": "预览用",
            "entries": [
                {
                    "uid": 0,
                    "key": ["小满"],
                    "content": "小满最喜欢金枪鱼罐头。",
                    "comment": "喜好",
                    "disable": False,
                }
            ],
        }
    )
    worldbook.save_books(sandbox / "webui_books.json", [book])
    monkeypatch.setattr(pipeline, "_books_cache", None)

    response = client.post("/api/preview", json={"text": "小满喜欢吃什么？"})

    assert response.status_code == 200
    data = response.json()
    assert data["messages"][0]["role"] == "system"
    assert data["messages"][-1]["role"] == "user"
    assert any("【设定书】" in item["content"] for item in data["messages"])
    assert data["approx_tokens"] > 0
    assert pipeline.store.count("webui-preview") == 0

def test_testchat_message_reports_missing_model(client, sandbox, monkeypatch):
    """模型源没有可用模型时，生成失败要变成 400 + 可读提示，而不是 500。"""
    from bot_plugins.ai_chat import pipeline, testchat
    from bot_plugins.ai_chat.errors import LLMError

    monkeypatch.setattr(testchat, "STORE", sandbox / "testchat.json")

    payload = client.get("/api/testchat").json()
    member = payload["members"][0]

    async def boom(*_args, **_kwargs):
        raise LLMError("模型源 'deepseek' 还没有可用模型，先执行 chatset ss 同步一下喵")

    monkeypatch.setattr(pipeline, "generate_reply", boom)

    response = client.post(
        "/api/testchat/messages",
        json={"user_id": member["user_id"], "text": "@tomato 在吗", "mention": True},
    )
    assert response.status_code == 400
    assert "没有可用模型" in response.json()["detail"]



def test_shutdown_blocks_remote(client):
    resp = client.post("/api/shutdown")
    # TestClient 的 client.host 是 "testclient"，不在本机白名单里
    assert resp.status_code == 403


def test_shutdown_local_schedules_exit(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from webui import api as webui_api

    called: list[float] = []
    monkeypatch.setattr(webui_api, "_schedule_exit", lambda delay=0.8: called.append(delay))

    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    result = asyncio.run(webui_api.shutdown(request))
    assert result["ok"] is True
    assert called


def test_logs_hide_polling_access_lines(client, tmp_path, monkeypatch):
    import webui.api as webui_api

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "app.log").write_text(
        "01:00:00 | INFO | [群:893] 决策 P3:概率 谈论 human=2\n"
        '01:00:01 | INFO | 127.0.0.1:1 - "GET /api/status HTTP/1.1" 200\n'
        '01:00:02 | INFO | 127.0.0.1:2 - "GET /api/logs?lines=400 HTTP/1.1" 200\n'
        "01:00:03 | INFO | 模型 x in=1 out=1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(webui_api.cfg, "BASE_DIR", tmp_path)

    body = client.get("/api/logs?lines=50").json()
    assert any("决策" in line for line in body["lines"])
    assert not any("/api/status" in line for line in body["lines"])

    raw = client.get("/api/logs?lines=50&raw=true").json()
    assert any("/api/status" in line for line in raw["lines"])
