"""回复流水线测试：情绪提取、纠错提示、Message 组装（模型用假实现）。"""

import pytest
from nonebot.adapters.onebot.v11 import Message

import bot_config as cfg
from bot_plugins.ai_chat import pipeline, prompts
from bot_plugins.ai_chat.memory import Record
from bot_plugins.ai_chat.model import LLMError

BOT_ID = 10000  # 测试里代表机器人自己的 QQ 号


def _fake_chat(monkeypatch: pytest.MonkeyPatch, reply: str) -> None:
    async def fake(messages, *, model=None):
        return reply

    monkeypatch.setattr(pipeline.llm, "chat", fake)
    monkeypatch.setattr(pipeline, "pick_emotion_image", lambda emotion: None)
    # 不引用回复、不发表情包，保证结果可预期
    monkeypatch.setattr(pipeline.random, "random", lambda: 1.0)


async def test_generate_reply_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_chat(monkeypatch, "你好喵--*happy*--")
    group_id = "test-ok"
    pipeline.reset_group(group_id)

    messages = await pipeline.generate_reply(group_id, BOT_ID, reply_id=1)
    assert messages[0].extract_plain_text() == "你好喵"
    records = pipeline.store.records(group_id)
    assert [r.role for r in records] == ["assistant"]
    assert "--*happy*--" in records[0].content


async def test_generate_reply_adds_tip_when_no_emotion(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_chat(monkeypatch, "你好喵")
    group_id = "test-noemotion"
    pipeline.reset_group(group_id)

    messages = await pipeline.generate_reply(group_id, BOT_ID)
    assert messages[0].extract_plain_text() == "你好喵"
    records = pipeline.store.records(group_id)
    assert [r.role for r in records] == ["assistant", "system"]
    assert "情绪" in records[1].content


async def test_generate_reply_adds_tip_when_too_long(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_chat(monkeypatch, "喵" * (cfg.RESP_LEN_LIMIT + 1) + "--*happy*--")
    group_id = "test-long"
    pipeline.reset_group(group_id)

    await pipeline.generate_reply(group_id, BOT_ID)
    records = pipeline.store.records(group_id)
    assert "太长" in records[-1].content


async def test_generate_reply_propagates_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(messages, *, model=None):
        raise LLMError("模型炸了")

    monkeypatch.setattr(pipeline.llm, "chat", boom)
    group_id = "test-error"
    pipeline.reset_group(group_id)

    with pytest.raises(LLMError):
        await pipeline.generate_reply(group_id, BOT_ID)
    assert pipeline.store.count(group_id) == 0


def test_collect_tips() -> None:
    assert pipeline.collect_tips("你好", ["happy"]) == ""
    assert "情绪" in pipeline.collect_tips("你好", [])
    assert "太长" in pipeline.collect_tips("喵" * (cfg.RESP_LEN_LIMIT + 1), ["happy"])


def test_compose_with_image(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline, "pick_emotion_image", lambda emotion: b"fake-image")
    monkeypatch.setattr(pipeline.random, "random", lambda: 0.0)
    message = pipeline.compose_message("你好", ["happy"], reply_id=7)
    types = [segment.type for segment in message]
    assert "reply" in types
    assert "image" in types
    assert "text" in types
    assert message.extract_plain_text() == "你好"


def test_compose_without_image(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline, "pick_emotion_image", lambda emotion: None)
    monkeypatch.setattr(pipeline.random, "random", lambda: 0.99)
    message = pipeline.compose_message("", [], reply_id=None)
    assert [segment.type for segment in message] == ["text"]
    assert message.extract_plain_text() == "嗯？"


def test_compose_applies_prefix_and_suffix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline, "pick_emotion_image", lambda emotion: None)
    monkeypatch.setattr(pipeline.random, "random", lambda: 0.99)
    monkeypatch.setattr(prompts, "MESSAGE_PREFIX", "【tomato】")
    monkeypatch.setattr(prompts, "MESSAGE_SUFFIX", "（喵）")
    message = pipeline.compose_message("你好", ["happy"], reply_id=None)
    assert message.extract_plain_text() == "【tomato】你好（喵）"


def test_bot_accounts_ignore_and_placeholder(monkeypatch: pytest.MonkeyPatch) -> None:
    pipeline.store.clear("bot-policy")
    monkeypatch.setattr(cfg, "BOT_ACCOUNTS", {"111": "ignore", "222": "placeholder"})

    pipeline.remember_user("bot-policy", "推送bot", 111, "今天的新闻……")
    assert pipeline.store.count("bot-policy") == 0

    pipeline.remember_user("bot-policy", "傻妞", 222, "我来聊两句")
    records = pipeline.store.records("bot-policy")
    assert len(records) == 1
    assert "傻妞(222)" in records[0].content
    assert pipeline.BOT_PLACEHOLDER in records[0].content
    assert "我来聊两句" not in records[0].content

    pipeline.remember_user("bot-policy", "普通人", 333, "正常内容")
    assert "正常内容" in pipeline.store.records("bot-policy")[-1].content
    pipeline.store.clear("bot-policy")


def test_format_user_message() -> None:
    text = pipeline.format_user_message("小明", 123, "你好")
    head, _, body = text.partition("\n")
    assert head.startswith("[") and head.endswith("]小明(123):")
    assert len(head) == len("[") + 13 + len("]小明(123):")
    assert body == "你好"


def test_build_messages_single_system() -> None:
    group_id = "test-build"
    pipeline.reset_group(group_id)
    pipeline.remember_system(group_id, "你是猫娘", persist=True)
    pipeline.remember_system(group_id, "上一轮太长了")
    pipeline.remember_user(group_id, "小明", 123, "你好")

    messages = pipeline.build_messages(group_id, BOT_ID)
    assert messages[0]["role"] == "system"
    assert [m["role"] for m in messages].count("system") == 1
    # 持久化设定属于稳定前缀
    assert "你是猫娘" in messages[0]["content"]
    # 时间与纠错提示属于易变内容，放在最后一条 user 消息尾部，前缀才可缓存
    assert "当前毫秒级时间戳:" not in messages[0]["content"]
    assert messages[-1]["role"] == "user"
    assert "当前毫秒级时间戳:" in messages[-1]["content"]
    assert "上一轮太长了" in messages[-1]["content"]


def test_build_messages_prefix_is_stable() -> None:
    """连续两轮之间，除了新追加的那条，前缀必须逐字节一致。"""
    group_id = "test-stable"
    pipeline.reset_group(group_id)
    pipeline.remember_user(group_id, "小明", 123, "第一句")
    first = pipeline.build_messages(group_id, BOT_ID)

    pipeline.remember_user(group_id, "小明", 123, "第二句")
    second = pipeline.build_messages(group_id, BOT_ID)

    prefix = len(first) - 1  # 去掉上一轮末尾那条带时间戳的 user 消息
    assert second[:prefix] == first[:prefix]


def test_build_messages_strips_old_timestamps() -> None:
    group_id = "test-old"
    pipeline.reset_group(group_id)
    for index in range(4):
        pipeline.remember_user(group_id, "小明", 123, f"第{index}句", 1763000000000)

    messages = pipeline.build_messages(group_id, BOT_ID)
    dialog = [m for m in messages if m["role"] in {"user", "assistant"}][-4:]
    assert dialog[0]["content"].startswith("小明(123):")
    assert dialog[-1]["content"].startswith("[1763000000000]")


def test_build_messages_strips_nested_timestamps() -> None:
    """旧版合并记录里塞着多个 [时间戳] 头，渲染时只留昵称、不留时间戳。"""
    group_id = "test-nested"
    pipeline.reset_group(group_id)
    # 旧版合并留下的记录：一条里塞了两个头
    pipeline.store.append(
        group_id,
        "user",
        "[1763000000000]喵(123):\n第一句\n[1763000005000]豆沙烧饼(456):\n第二句",
    )
    for index in range(4):
        pipeline.remember_user(group_id, "小明", 123, f"第{index}句", 1763000000000)
    messages = pipeline.build_messages(group_id, BOT_ID)
    dialog = [m for m in messages if m["role"] in {"user", "assistant"}]
    merged = next(m for m in dialog if "第二句" in m["content"])
    assert "[1763000000" not in merged["content"]
    assert "喵(123):" in merged["content"]
    assert "豆沙烧饼(456):" in merged["content"]


def test_worldbook_hits_are_injected_at_the_tail(tmp_path, monkeypatch) -> None:
    from bot_plugins.ai_chat import worldbook

    book = worldbook.book_from_st(
        {"name": "b", "entries": [{"key": ["龙"], "content": "这个世界的龙会说人话。", "uid": 0}]},
        fallback_name="b",
    )
    path = tmp_path / "books.json"
    worldbook.save_books(path, [book])
    monkeypatch.setattr(pipeline.cfg, "WORLDBOOK_FILE", path)
    monkeypatch.setattr(pipeline.cfg, "WORLDBOOK_ENABLED", True)
    monkeypatch.setattr(pipeline, "_books_cache", None)
    monkeypatch.setattr(pipeline, "_books_mtime", None)

    group_id = "test-books"
    pipeline.reset_group(group_id)
    pipeline.remember_user(group_id, "小明", 123, "我今天看到一条龙", 1763000000000)

    messages = pipeline.build_messages(group_id, BOT_ID)
    last_user = [m for m in messages if m["role"] == "user"][-1]
    assert "【设定书】" in last_user["content"]
    assert "龙会说人话" in last_user["content"]
    # 设定书只进尾部，不能污染稳定的第一条 system
    assert "龙会说人话" not in messages[0]["content"]


def test_system_context_uses_ms() -> None:
    context = pipeline.system_context(BOT_ID)
    assert context["role"] == "system"
    assert "毫秒级时间戳" in context["content"]
    assert str(BOT_ID) in context["content"]


def test_focus_hint_names_the_target() -> None:
    hint = pipeline.focus_hint("小明", 123, "今天吃什么", 2)
    assert "小明(123)" in hint
    assert "这 2 条消息" in hint
    assert "今天吃什么" in hint
    assert "不要重复回应" in hint


def test_build_messages_appends_focus_at_the_end() -> None:
    """聚焦指令要压在最后：离生成越近，越不会被前面的历史带跑。"""
    group_id = "test-focus"
    pipeline.reset_group(group_id)
    pipeline.remember_user(group_id, "小明", 123, "在吗")

    messages = pipeline.build_messages(group_id, BOT_ID, focus="FOCUS-指令-123")
    assert messages[-1]["role"] == "user"
    assert messages[-1]["content"].rstrip().endswith("FOCUS-指令-123")
    # 前缀（system）不受影响，缓存仍然有效
    assert "FOCUS" not in messages[0]["content"]


def test_focus_does_not_change_prefix() -> None:
    group_id = "test-focus-prefix"
    pipeline.reset_group(group_id)
    pipeline.remember_user(group_id, "小明", 123, "在吗")
    plain = pipeline.build_messages(group_id, BOT_ID)
    focused = pipeline.build_messages(group_id, BOT_ID, focus="FOCUS")
    assert plain[:-1] == focused[:-1]


def test_split_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg, "SPLIT_PATTERN", "")
    monkeypatch.setattr(cfg, "SPLIT_MAX_CHARS", 0)
    assert pipeline.split_reply("第一句。第二句！第三句？") == ["第一句。第二句！第三句？"]


def test_split_by_pattern(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg, "SPLIT_PATTERN", r"[。！？]")
    monkeypatch.setattr(cfg, "SPLIT_MAX_CHARS", 0)
    assert pipeline.split_reply("第一句。第二句！第三句？") == ["第一句", "第二句", "第三句"]


def test_split_by_chars_prefers_punctuation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg, "SPLIT_PATTERN", "")
    monkeypatch.setattr(cfg, "SPLIT_MAX_CHARS", 6)
    chunks = pipeline.split_reply("你好呀。今天天气不错。出去走走吧")
    assert all(len(chunk) <= 6 for chunk in chunks)
    assert "".join(chunks) == "你好呀。今天天气不错。出去走走吧"
    assert chunks[0] == "你好呀。"


def test_split_ignores_broken_regex(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg, "SPLIT_PATTERN", "([")
    monkeypatch.setattr(cfg, "SPLIT_MAX_CHARS", 0)
    assert pipeline.split_reply("完整一条") == ["完整一条"]


def test_compose_messages_split_sends_multiple(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg, "SPLIT_PATTERN", r"[。]")
    monkeypatch.setattr(cfg, "SPLIT_MAX_CHARS", 0)
    monkeypatch.setattr(pipeline, "pick_emotion_image", lambda emotion: None)
    monkeypatch.setattr(pipeline.random, "random", lambda: 0.99)

    messages = pipeline.compose_messages("第一句。第二句。", ["happy"], reply_id=7)
    # 正则切分会吃掉匹配到的字符；想保留就用捕获组或零宽前瞻
    assert [m.extract_plain_text() for m in messages] == ["第一句", "第二句"]
    assert all([segment.type for segment in m] == ["text"] for m in messages)


def test_split_delay_grows_with_length(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg, "SPLIT_DELAY_BASE", 0.6)
    monkeypatch.setattr(cfg, "SPLIT_DELAY_PER_CHAR", 0.02)
    monkeypatch.setattr(cfg, "SPLIT_DELAY_JITTER", 0)

    short = pipeline.split_delay("你好")
    long = pipeline.split_delay("你好" * 10)
    assert short == pytest.approx(0.6 + 0.02 * 2)
    assert long > short
    assert long == pytest.approx(0.6 + 0.02 * 20)


def test_split_delay_jitter_stays_in_range(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg, "SPLIT_DELAY_BASE", 1.0)
    monkeypatch.setattr(cfg, "SPLIT_DELAY_PER_CHAR", 0)
    monkeypatch.setattr(cfg, "SPLIT_DELAY_JITTER", 0.4)

    delays = [pipeline.split_delay("随便一句") for _ in range(50)]
    assert all(0.6 <= delay <= 1.4 for delay in delays)
    assert len(set(round(delay, 3) for delay in delays)) > 1, "应该带随机浮动"


def test_split_delay_never_negative(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg, "SPLIT_DELAY_BASE", 0.1)
    monkeypatch.setattr(cfg, "SPLIT_DELAY_PER_CHAR", 0.02)
    monkeypatch.setattr(cfg, "SPLIT_DELAY_JITTER", 5)

    assert pipeline.split_delay("") >= 0.0


def test_split_keeps_punctuation_with_capture_group(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg, "SPLIT_PATTERN", r"([。！？])")
    monkeypatch.setattr(cfg, "SPLIT_MAX_CHARS", 0)
    chunks = pipeline.split_reply("第一句。第二句！")
    assert "".join(chunks) == "第一句。第二句！"


def test_build_messages_attaches_images_to_last_user() -> None:
    group_id = "test-vision"
    pipeline.reset_group(group_id)
    pipeline.remember_user(group_id, "tester", 1, "[图片]")
    images = [{"base64": "QUJD", "mime": "image/png"}]

    messages = pipeline.build_messages(group_id, BOT_ID, images=images)
    assert messages[-1]["role"] == "user"
    assert messages[-1]["images"] == images
    assert "附带了 1 张图片" in messages[-1]["content"]
    # 历史里不能出现第二份 base64，否则 prompt 会被反复撑大
    assert all("images" not in message for message in messages[:-1])
    pipeline.reset_group(group_id)


def test_build_messages_without_images_has_no_image_key() -> None:
    group_id = "test-noimage"
    pipeline.reset_group(group_id)
    pipeline.remember_user(group_id, "tester", 1, "你好")

    messages = pipeline.build_messages(group_id, BOT_ID)
    assert all("images" not in message for message in messages)
    pipeline.reset_group(group_id)


# ---------------------------------------------------------------------------
# 记忆 token 预算
# ---------------------------------------------------------------------------


def test_memory_budget_defaults_to_context_share(monkeypatch) -> None:
    monkeypatch.setattr(cfg, "MEMORY_TOKEN_BUDGET", 0)
    monkeypatch.setattr(cfg, "GLOBAL_CTX", 8192)
    assert pipeline.memory_budget() == int(8192 * 0.35)


def test_memory_budget_uses_configured_value(monkeypatch) -> None:
    monkeypatch.setattr(cfg, "MEMORY_TOKEN_BUDGET", 700)
    assert pipeline.memory_budget() == 700


def test_build_messages_trims_memory_to_budget(monkeypatch) -> None:
    monkeypatch.setattr(cfg, "MEMORY_TOKEN_BUDGET", 90)
    group = "budget-check"
    pipeline.store.clear(group)
    for index in range(8):
        pipeline.store.append(group, "user", f"[{index}]a(1):\n" + "很长的内容" * 10)
    messages = pipeline.build_messages(group, BOT_ID)
    assert pipeline.store.tokens(group) <= 90
    assert messages[0]["role"] == "system"
    pipeline.store.clear(group)

def test_now_ms_is_milliseconds() -> None:
    import time

    current = pipeline.now_ms()
    assert abs(current - int(time.time() * 1000)) < 2000



def test_bot_policy_reads_nested_rules(monkeypatch):
    monkeypatch.setattr(
        cfg,
        "BOT_ACCOUNTS",
        {
            "3001": {"memory": "ignore", "reply": "ignore"},
            "3002": {"memory": "placeholder", "reply": "mention"},
        },
    )

    assert pipeline.bot_policy("3001") == {"memory": "ignore", "reply": "ignore"}
    assert pipeline.bot_memory_policy("3002") == "placeholder"
    assert pipeline.bot_reply_policy("3002") == "mention"
    assert pipeline.bot_policy("9999") == {"memory": "full", "reply": "normal"}


def test_bot_policy_falls_back_on_unknown_values(monkeypatch):
    monkeypatch.setattr(cfg, "BOT_ACCOUNTS", {"3003": {"memory": "bogus", "reply": "bogus"}})

    assert pipeline.bot_policy("3003") == {"memory": "full", "reply": "normal"}


@pytest.mark.parametrize(
    "policy, is_tome, roll, expected",
    [
        ("ignore", True, 0.0, False),
        ("ignore", False, 0.0, False),
        ("mention", True, 0.9, True),
        ("mention", False, 0.0, False),
        ("mention_low", True, 0.10, True),
        ("mention_low", True, 0.90, False),
        ("mention_low", False, 0.00, False),
        ("normal", False, 0.90, True),
    ],
)
def test_should_reply(policy, is_tome, roll, expected):
    assert (
        pipeline.should_reply(policy, is_tome=is_tome, roll=roll, low_chance=0.55) is expected
    )

def test_decide_skips_quiet_group(monkeypatch):
    """没 @ 且关了水群：不调模型，直接给 skip 与原因。"""
    ctx = pipeline.ReplyContext(bot_id=1)
    plan = pipeline.decide(
        "g1",
        ctx,
        is_tome=False,
        water_enabled=False,
        water_probability=0.03,
    )
    assert plan.action == "skip"
    assert plan.reasons and "水群概率" in plan.reasons[0]


def test_decide_advances_last_msg_id(monkeypatch):
    """决策后把游标推进到最新一条记忆的消息 ID。"""
    record = Record(role="user", content="[1]a(2):\nhi", meta={"id": "42"})
    monkeypatch.setattr(pipeline.store, "records", lambda _gid: [record])
    monkeypatch.setattr(
        pipeline,
        "books",
        lambda: [],
    )
    ctx = pipeline.ReplyContext(bot_id=1)
    plan = pipeline.decide(
        "g1",
        ctx,
        is_tome=True,
        water_enabled=True,
        water_probability=0.5,
        roll=0.0,
    )
    assert ctx.last_msg_id == "42"
    assert plan.action in {"reply", "skip", "repeat"}


def test_note_reply_records_timestamp():
    ctx = pipeline.ReplyContext()
    pipeline.note_reply(ctx, at=123.0)
    assert ctx.bot_replies == [123.0]
    assert ctx.last_reply == 123.0


def test_bubbles_adds_delay_after_first():
    messages = [Message("一"), Message("二")]
    rows = pipeline.bubbles(messages)
    assert [row["text"] for row in rows] == ["一", "二"]
    assert rows[0]["delay"] == 0
    assert rows[1]["delay"] >= 0

def test_fit_length_keeps_complete_sentences() -> None:
    """超长时只在句末标点处收尾，绝不把半句话发出去。"""
    limit = cfg.RESP_LEN_LIMIT
    text = "第一句话在这里结束。" + "第二句也很长" * (limit // 3) + "。"
    fitted = pipeline._fit_length(text)
    assert fitted
    assert fitted[-1] in pipeline._SENTENCE_ENDINGS
    assert len(fitted) <= limit * 2

    # 阈值内没有句末标点、但后面不远处有：整句保留，不硬切
    long_first = "啊" * (limit + 5) + "。尾巴"
    assert pipeline._fit_length(long_first) == "啊" * (limit + 5) + "。"

    # 全篇没有句末标点：返回空串，交给上层兜底
    assert pipeline._fit_length("啊" * (limit * 3)) == ""

    # 短文本原样返回
    assert pipeline._fit_length("你好喵") == "你好喵"
