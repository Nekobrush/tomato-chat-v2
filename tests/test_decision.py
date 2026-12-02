"""决策层单测：滑窗、优先级短路链与消息裁剪。"""

from __future__ import annotations

import time

import pytest

from bot_plugins.ai_chat.decision import (
    DecisionConfig,
    DecisionEngine,
    normalize,
)
from bot_plugins.ai_chat.memory import Record


def make(
    msg_id: str,
    text: str,
    *,
    uid: str = "1",
    kind: str = "human",
    mtype: str = "text",
    at: bool = False,
    ts: float | None = None,
    name: str = "群友",
) -> Record:
    return Record(
        role="user",
        content=text,
        meta={
            "id": msg_id,
            "uid": uid,
            "name": name,
            "kind": kind,
            "mtype": mtype,
            "at": at,
            "ts": ts if ts is not None else time.time(),
        },
    )


def engine(**kwargs) -> DecisionEngine:
    cfg = DecisionConfig(**kwargs)
    return DecisionEngine(cfg)


def test_normalize_strips_punctuation() -> None:
    assert normalize("哈哈！！ ") == "哈哈"
    assert normalize("好，的.") == "好的"


def test_at_mention_short_circuits() -> None:
    now = time.time()
    records = [
        make("1", "在吗", ts=now - 5),
        make("2", "@tomato 出来", at=True, ts=now),
    ]
    plan = engine().evaluate(records, bot_id="9", now=now, roll=0.99)
    assert plan.action == "reply"
    assert plan.state == "at_mention"
    assert "2" in plan.selected_ids
    assert plan.log["hit"] == "P0"


def test_repeat_does_not_need_model() -> None:
    now = time.time()
    records = [
        make("1", "哈哈哈", uid="1", ts=now - 3),
        make("2", "哈哈哈！", uid="2", ts=now - 1),
    ]
    plan = engine().evaluate(records, bot_id="9", now=now, roll=0.99)
    assert plan.action == "repeat"
    assert plan.repeat_text
    assert plan.log["hit"] == "P1"


def test_media_binds_to_same_sender_text() -> None:
    now = time.time()
    records = [
        make("1", "[图片]", uid="1", mtype="image_only", ts=now - 8),
        make("2", "这只猫好像在骂我", uid="1", ts=now - 5),
    ]
    plan = engine(p_max=0.0).evaluate(records, bot_id="9", now=now, roll=0.99)
    assert plan.human_count == 1
    assert plan.state == "idle"  # p_max=0 → 不回复
    assert plan.log["state"] == "monologue"
    assert records[1].meta["override"]["merged_media"] is True


def test_cold_group_clears_history() -> None:
    now = time.time()
    records = [make("1", "晚安", ts=now - 3600)]
    plan = engine().evaluate(records, bot_id="9", now=now, roll=0.99)
    assert plan.action == "reply"
    assert plan.state == "cold_start"
    assert plan.selected_ids == []
    assert plan.log["hit"] == "P2"


def test_paste_flood_is_folded() -> None:
    now = time.time()
    flood = "这是一段超长复制文案" * 60
    records = [make("1", flood, mtype="paste_flood", ts=now - 3)]
    plan = engine(p_max=0.0).evaluate(records, bot_id="9", now=now, roll=0.99)
    assert plan.overrides["1"]["folded"] is True


def test_crowded_slices_only_keyword_neighborhood() -> None:
    now = time.time()
    records = [
        make("1", "今天吃什么", uid="1", ts=now - 40),
        make("2", "随便", uid="2", ts=now - 30),
        make("3", "番茄炒蛋", uid="3", ts=now - 20),
        make("4", "好吃", uid="4", ts=now - 10),
        make("5", "我也想吃", uid="5", ts=now - 5),
    ]

    class FakeEntry:
        uid = 7
        enabled = True
        extra: dict = {}

        def matches(self, texts):
            return any("番茄" in text for text in texts)

    class FakeBook:
        def sorted_entries(self):
            return [FakeEntry()]

    plan = engine(p_max=1.0).evaluate(
        records, bot_id="9", now=now, roll=0.0, books=[FakeBook()]
    )
    assert plan.state == "crowded"
    assert plan.log["matched"] == ["3"]
    assert plan.selected_ids == ["2", "3", "4"]


def test_gap_cuts_window() -> None:
    now = time.time()
    records = [
        make("1", "刚才那段", ts=now - 400),
        make("2", "现在这句", ts=now - 20),
    ]
    plan = engine(max_gap=180).evaluate(records, bot_id="9", now=now, roll=0.99)
    assert plan.log["window"] == 1
    assert plan.log["gap"] == "gap"


def test_skip_updates_nothing_selected() -> None:
    now = time.time()
    records = [make("1", "自言自语", ts=now - 1)]
    plan = engine(p_max=0.0).evaluate(records, bot_id="9", now=now, roll=0.9)
    assert plan.action == "skip"
    assert plan.selected_ids == []


def test_push_bot_excluded_from_window() -> None:
    now = time.time()
    records = [
        make("1", "推送：今日新闻", uid="3", kind="push_bot", ts=now - 5),
        make("2", "你好", uid="1", ts=now - 2),
    ]
    plan = engine(p_max=0.0).evaluate(records, bot_id="9", now=now, roll=0.99)
    assert plan.human_count == 1
    assert plan.log["window"] == 1


@pytest.mark.parametrize(
    ("humans", "expected"),
    [(1, "monologue"), (2, "discussion"), (3, "discussion"), (4, "crowded")],
)
def test_state_by_human_count(humans: int, expected: str) -> None:
    now = time.time()
    records = [make(str(i), f"消息{i}", uid=str(i), ts=now - (10 - i)) for i in range(humans)]
    plan = engine(p_max=0.0).evaluate(records, bot_id="9", now=now, roll=0.99)
    assert plan.log["state"] == expected


def test_plan_summary_is_single_line():
    from bot_plugins.ai_chat.decision import DecisionPlan

    plan = DecisionPlan(
        action="reply",
        state="discussion",
        probability=0.32,
        log={"base": 0.25, "interest": 0.20, "cooldown": 0.13, "cap": 12},
        selected_ids=["1", "2", "3"],
        human_count=2,
    )
    line = plan.summary
    assert "\n" not in line
    assert "P3:概率" in line and "谈论" in line and "mem=3/12" in line
    assert "p=0.32" in line and "base+0.25" in line and "int+0.20" in line
