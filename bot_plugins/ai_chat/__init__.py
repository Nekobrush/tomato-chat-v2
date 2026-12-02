"""番茄猫娘 —— NoneBot2 / OneBot v11 插件。

模块划分：

- ``text``       CQ 码 / emoji / 情绪标记 / 指令解析（无副作用）
- ``memory``     每群记忆的裁剪、合并
- ``providers``  模型后端（ollama 原生协议、OpenAI 兼容 API）
- ``model``      模型源与模型的切换、统一调用入口
- ``pipeline``   记忆 + 生成 + 表情包 + 消息组装
- ``runtime``    群状态与权限判断
- ``messaging``  发送辅助
- ``queue``      群内排队与按人合并
- ``commands``   指令处理
- ``private``    私聊（一对一，不加载群聊机制）

指令前缀与旧版保持一致：`y`、`!`、`！`、`tomato`、`/`，
例如 `ychat`、`y chat`、`!chatset p 3%`、`tomato chatcls`。
"""

from __future__ import annotations

import random
import time

from nonebot import get_driver, on_message
from nonebot.adapters import Event
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.log import logger
from nonebot.plugin import PluginMetadata

import bot_config as cfg

from . import pipeline
from .commands import USAGE_TEXT, handle_command
from .decision import DecisionConfig, DecisionEngine
from .model import llm
from .runtime import STATES, GroupState, nickname
from .runtime import state as _state
from .text import parse_command, segments_to_text
from .vision import image_sources

__plugin_meta__ = PluginMetadata(
    name="番茄猫娘",
    description="群聊猫娘 AI，带情绪表情包",
    usage=USAGE_TEXT,
    type="application",
    supported_adapters={"~onebot.v11"},
)

# ---------------------------------------------------------------------------
# 规则与 matcher
# ---------------------------------------------------------------------------


def _allowed(event: Event) -> bool:
    return isinstance(event, GroupMessageEvent) and str(event.group_id) in cfg.ALLOW_GROUPS


def _command_rule(event: Event) -> bool:
    return _allowed(event) and parse_command(event.get_plaintext()) is not None


def _chat_rule(event: Event) -> bool:
    return _allowed(event)


# priority 1：指令；priority 10：普通聊天 / 水群
command_matcher = on_message(rule=_command_rule, priority=1, block=True)
chat_matcher = on_message(rule=_chat_rule, priority=10, block=False)

# 指令处理逻辑在 commands.py，这里注册到 matcher 上
command_matcher.handle()(handle_command)


# ---------------------------------------------------------------------------
# 普通消息：@机器人 必回；否则按概率水群
# ---------------------------------------------------------------------------


async def _vision_ready() -> bool:
    """当前模型能不能看图：总开关 + 服务端探测（探测一次后缓存）。"""
    if not bool(cfg.VISION_ENABLED):
        return False
    return await llm.async_supports_vision()


def _mark_spoke(state: GroupState) -> None:
    now = time.time()
    state.last_reply = now
    state.bot_replies.append(now)
    del state.bot_replies[:-50]


def _sender_kind(event: GroupMessageEvent) -> str:
    """human / self / push_bot / ai_bot：bot 账号按记忆策略区分。"""
    if int(event.user_id) == int(event.self_id):
        return "self"
    uid = str(event.user_id)
    accounts = getattr(cfg, "BOT_ACCOUNTS", None) or {}
    if not isinstance(accounts, dict) or uid not in accounts:
        return "human"
    return "push_bot" if pipeline.bot_memory_policy(uid) == "ignore" else "ai_bot"


def _message_type(text: str, has_image: bool) -> str:
    if len(text) > int(getattr(cfg, "DECISION_PASTE_FLOOD_CHARS", 400)):
        return "paste_flood"
    if has_image and text:
        return "mixed"
    if has_image:
        return "image_only"
    return "text"


@chat_matcher.handle()
async def handle_group_message(bot: Bot, event: GroupMessageEvent) -> None:
    group_id = str(event.group_id)
    state = _state(group_id)
    if not state.enabled:
        return

    text = segments_to_text(event.message, event.self_id)
    # 模型看不懂图时，按老行为处理：纯图片消息直接忽略
    sources = image_sources(event.message) if await _vision_ready() else []
    if not text and not sources:
        return

    # 延迟 import：messaging 依赖 pipeline 与本模块用到的单例，避免循环
    from .messaging import chat_and_reply, merge_pending
    from .queue import enqueue

    display_text = text or "[图片]"
    is_tome = event.is_tome()
    reply_policy = pipeline.bot_reply_policy(event.user_id)
    if reply_policy == "ignore":
        merge_pending(group_id)
        return

    meta = {
        "id": str(event.message_id),
        "uid": str(event.user_id),
        "name": nickname(event),
        "kind": _sender_kind(event),
        "mtype": _message_type(text, bool(sources)),
        "at": is_tome,
        "reply_to": str(getattr(getattr(event, "reply", None), "message_id", "") or ""),
        "ts": float(event.time or time.time()),
    }
    occurred_at = int(event.time) * 1000 if event.time else None
    # 先按事件时间记录，再排队生成：本地生成一次要几秒，晚记录会把时间线压平
    pipeline.remember_user(
        group_id, nickname(event), event.user_id, display_text, occurred_at, meta=meta
    )

    if reply_policy in {"mention", "mention_low"} and not is_tome:
        # 只回应 @ 的 bot：普通发言既不触发生成，也不参与水群
        merge_pending(group_id)
        return

    if not is_tome and not state.water_enabled:
        # 群里关掉了自动聊天：只对 @ 有反应
        merge_pending(group_id)
        return

    # 决策层：是否回复、回哪条、带哪些上下文，都由 DecisionEngine 判定
    plan = DecisionEngine(DecisionConfig.from_cfg()).evaluate(
        pipeline.store.records(group_id),
        bot_id=event.self_id,
        last_processed_id=state.last_msg_id,
        bot_last_reply=state.last_reply or None,
        bot_replies=list(state.bot_replies),
        books=pipeline.books(),
        roll=random_float(),
    )
    state.last_msg_id = str(event.message_id)
    logger.info(f"[群:{group_id}] 决策 {plan.summary}")

    if reply_policy == "mention_low" and is_tome and plan.action == "reply":
        # 被 @ 也按概率决定回不回，避免被当成有求必应的客服
        allowed = pipeline.should_reply(
            "mention_low",
            is_tome=True,
            roll=random_float(),
            low_chance=cfg.BOT_MENTION_LOW_PROBABILITY,
        )
        if not allowed:
            merge_pending(group_id)
            return

    if plan.action == "skip":
        merge_pending(group_id)
        return

    if plan.action == "repeat":
        from .messaging import reply_text

        await reply_text(bot, event, plan.repeat_text)
        _mark_spoke(state)
        return

    if plan.state == "at_mention":
        # 被点名：走排队，保证同一波连发只回一次、不同人依次回复
        await enqueue(bot, event, display_text, images=sources, plan=plan)
    else:
        # 水群/破冰：像以前一样在群锁内直接回，不排队，免得把别人的 @ 拖住
        async with pipeline.group_lock(group_id):
            await chat_and_reply(
                bot, event, display_text, silent=True, images=sources, plan=plan
            )
    _mark_spoke(state)


def random_float() -> float:
    """单独抽出来，方便测试时替换。"""
    return random.random()


async def _close_providers() -> None:
    await llm.aclose()


# 单元测试会在没有初始化 NoneBot 的情况下 import 本模块，这里允许注册失败；
# 真正运行时（main.py 先 init 再 load_plugins）一定能注册上。
try:
    get_driver().on_shutdown(_close_providers)
except ValueError:
    pass


# 私聊 matcher 在 private.py 里注册，import 即生效（不含群聊的排队/水群/权限）
from .private import handle_private_message, private_matcher  # noqa: E402

__all__ = [
    "STATES",
    "GroupState",
    "chat_matcher",
    "command_matcher",
    "handle_command",
    "handle_group_message",
    "handle_private_message",
    "llm",
    "pipeline",
    "private_matcher",
]
