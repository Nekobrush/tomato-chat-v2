"""测试群聊：随机且不重复的模拟成员、落盘、分条兜底。"""

from __future__ import annotations

import json

import pytest

import bot_config as cfg
from bot_plugins.ai_chat import pipeline, testchat


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    """把成员/消息文件指到临时目录，别污染仓库里的 data/testchat.json。"""
    monkeypatch.setattr(testchat, "STORE", tmp_path / "testchat.json")
    yield tmp_path


def test_water_settings_default_and_update(tmp_path):
    state = testchat.load()
    assert state["water_enabled"] is False
    assert state["water_probability"] == pytest.approx(testchat.DEFAULT_WATER_PROBABILITY)

    testchat.update_settings(state, water_enabled=True, water_probability=0.42)
    saved = json.loads((tmp_path / "testchat.json").read_text(encoding="utf-8"))
    assert saved["water_enabled"] is True
    assert saved["water_probability"] == pytest.approx(0.42)

    reloaded = testchat.load()
    assert reloaded["water_enabled"] is True
    assert reloaded["water_probability"] == pytest.approx(0.42)


def test_new_user_id_is_unique_and_not_bot():
    existing = {10000}
    ids = set()
    for _ in range(30):
        user_id = testchat.new_user_id(existing | ids)
        assert user_id != int(cfg.WEBUI_SESSION_BOT_ID)
        assert user_id not in existing
        assert user_id not in ids
        ids.add(user_id)


def test_load_bootstraps_one_member(tmp_path):
    state = testchat.load()
    assert state["name"] == testchat.DEFAULT_NAME
    assert len(state["members"]) == 1
    assert (tmp_path / "testchat.json").exists()


def test_load_recovers_from_broken_json(tmp_path):
    (tmp_path / "testchat.json").write_text("{not json", encoding="utf-8")
    state = testchat.load()
    assert state["members"], "坏文件也要给出一个可用成员"


def test_add_and_remove_member(tmp_path):
    state = testchat.load()
    member = testchat.add_member(state, "烧饼")
    assert member["name"] == "烧饼"
    assert member["user_id"] != state["members"][0]["user_id"]

    saved = json.loads((tmp_path / "testchat.json").read_text(encoding="utf-8"))
    assert [item["name"] for item in saved["members"]] == ["番茄", "烧饼"]

    testchat.remove_member(state, member["user_id"])
    assert [item["name"] for item in state["members"]] == ["番茄"]
    with pytest.raises(KeyError):
        testchat.find_member(state, member["user_id"])


def test_add_member_rejects_empty_and_overflow():
    state = testchat.load()
    with pytest.raises(ValueError):
        testchat.add_member(state, "   ")
    for index in range(testchat.MAX_MEMBERS - 1):
        testchat.add_member(state, f"成员{index}")
    with pytest.raises(ValueError):
        testchat.add_member(state, "多出来的")


def test_append_keeps_only_recent_messages():
    state = testchat.load()
    for index in range(testchat.MAX_MESSAGES + 5):
        testchat.append(state, "user", "番茄", state["members"][0]["user_id"], f"第 {index} 条")
    assert len(state["messages"]) == testchat.MAX_MESSAGES
    assert state["messages"][-1]["text"] == f"第 {testchat.MAX_MESSAGES + 4} 条"


def test_clear_messages_keeps_members():
    state = testchat.load()
    testchat.append(state, "user", "番茄", state["members"][0]["user_id"], "你好")
    testchat.clear_messages(state)
    assert state["messages"] == []
    assert state["members"]


def test_split_reply_fallback_splits_long_text():
    text = "第一句话说完了。" + "第二句话没有句号但特别特别长" * 3
    default = pipeline.split_reply(text)
    assert len(default) == 1, "默认不分条"

    chunks = pipeline.split_reply(text, fallback=True)
    assert len(chunks) > 1
    assert all(len(chunk) <= pipeline.FALLBACK_SPLIT_CHARS for chunk in chunks)


def test_split_reply_fallback_respects_user_config(monkeypatch):
    monkeypatch.setattr(cfg, "SPLIT_MAX_CHARS", 20)
    chunks = pipeline.split_reply("啊" * 50, fallback=True)
    assert chunks and all(len(chunk) <= 20 for chunk in chunks)
