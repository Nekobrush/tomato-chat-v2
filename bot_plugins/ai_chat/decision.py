"""群聊决策层：判断这一轮要不要开口、跟谁开口、带哪些上下文。

设计原则：
- 只做判断，不拼最终 prompt；输出 ``DecisionPlan`` 交给 ``pipeline.build_messages``。
- 概率机制（P3）取代原先「按水群概率直接掷骰」的简单判断。
- 纯函数 + 一个 ``DecisionEngine``，方便单测；随机数可注入。
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from . import worldbook

# 归一化时要去掉的字符：空白与常见中英文标点
_PUNCT = re.compile(r"[\s,.!?;:'\"，。！？；：、“”‘’（）()\[\]【】…~～\-—]+")

MEDIA_TYPES = frozenset({"image_only", "sticker", "paste_flood"})
PUSH_KINDS = frozenset({"push_bot"})
SELF_KINDS = frozenset({"self"})

STATE_BASE_KEYS = {
    "monologue": "p_base_monologue",
    "discussion": "p_base_discussion",
    "crowded": "p_base_crowded",
}


def normalize(text: str) -> str:
    """去掉空白与标点，用于复读判定与关键词匹配。"""
    return _PUNCT.sub("", text or "").strip().lower()


@dataclass(slots=True)
class DecisionConfig:
    """决策层的可调参数；网页「行为概率 › 决策层」里逐项对应。"""

    max_window: int = 12
    max_age: float = 600.0  # T_max，秒
    max_gap: float = 180.0  # T_gap，相邻消息间隔超过就切断
    media_bind_gap: float = 20.0  # 图/表情/粘贴与同人文本的绑定窗口
    cold_after: float = 2700.0  # T_cold，45 分钟没动静算冷群
    bot_cooldown: float = 600.0  # T_bot_cooldown，两次 Bot 发言的最小间隔
    paste_flood_chars: int = 400
    repeat_min_chars: int = 1
    repeat_max_chars: int = 16

    p_base_monologue: float = 0.45
    p_base_discussion: float = 0.25
    p_base_discussion_after_speak: float = 0.05
    p_base_crowded: float = 0.02

    interest_hit_bonus: float = 0.08
    interest_bonus_max: float = 0.35

    cooldown_penalty_max: float = 0.35
    freq_window: float = 1200.0  # 统计话痨的窗口，20 分钟
    freq_free_count: int = 2
    freq_penalty_step: float = 0.08
    freq_penalty_max: float = 0.30

    speed_penalty_threshold: float = 1.0  # 条/秒以上开始惩罚
    speed_penalty_step: float = 0.25
    speed_penalty_max: float = 0.25

    p_min: float = 0.0
    p_max: float = 0.90

    crowded_slice_neighbors: int = 1

    @classmethod
    def from_cfg(cls) -> DecisionConfig:
        """从 ``bot_config`` 读取（字段名 ``DECISION_*``），缺项用默认值。"""
        from dataclasses import fields

        import bot_config as cfg

        values: dict[str, Any] = {}
        for item in fields(cls):
            raw = getattr(cfg, f"DECISION_{item.name.upper()}", None)
            if raw is not None:
                values[item.name] = raw
        return cls(**values)


@dataclass(slots=True)
class MsgMeta:
    """记忆里一条消息的元数据（由插件在写入时附加）。"""

    id: str = ""
    uid: str = ""
    name: str = ""
    kind: str = "human"  # human | self | push_bot | ai_bot
    mtype: str = "text"  # text | image_only | sticker | paste_flood | mixed
    at: bool = False
    reply_to: str = ""
    ts: float = 0.0


@dataclass(slots=True)
class DecisionPlan:
    """决策结果；提示词组装器按它裁剪消息与注入提示。"""

    action: str = "skip"  # skip | repeat | reply
    state: str = "idle"  # at_mention | repeat | cold_start | monologue | discussion | crowded | idle
    selected_ids: list[str] = field(default_factory=list)
    overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    worldbook_refs: list[int] = field(default_factory=list)
    style_hint: str = ""
    gen_params: dict[str, Any] = field(default_factory=dict)
    probability: float = 0.0
    reasons: list[str] = field(default_factory=list)
    repeat_text: str = ""
    human_count: int = 0
    log: dict[str, Any] = field(default_factory=dict)

    @property
    def summary(self) -> str:
        """单行业务摘要：分支、状态、概率拆解、裁剪条数与动作。"""
        if self.action == "repeat":
            branch = "P1:复读"
        elif self.state == "at_mention":
            branch = "P0:@Bot"
        elif self.state == "cold_start":
            branch = "P2:冷群"
        elif self.state == "repeat":
            branch = "P1:复读"
        else:
            branch = "P3:概率"
        if self.action == "skip":
            branch = "SKIP"

        labels = {"monologue": "陈述", "discussion": "谈论", "crowded": "混战"}
        state = labels.get(self.state, self.state)
        picked = len(self.selected_ids)
        cap = int(self.log.get("cap") or len(self.selected_ids) or 0)

        parts = [f"{branch}", f"{state}", f"human={self.human_count}"]
        if self.probability > 0:
            base = float(self.log.get("base") or 0.0)
            interest = float(self.log.get("interest") or 0.0)
            cooldown = float(self.log.get("cooldown") or 0.0)
            freq = float(self.log.get("freq") or 0.0)
            speed = float(self.log.get("speed") or 0.0)
            parts.append(
                f"p={self.probability:.2f}"
                f"(base{base:+.2f} int{interest:+.2f} cd{cooldown:+.2f}"
                f" fq{freq:+.2f} sp{speed:+.2f})"
            )
        parts.append(f"mem={picked}/{cap}")
        parts.append("-> reply" if self.action == "reply" else f"-> {self.action}")
        return " ".join(parts)

    def as_log(self) -> str:
        return (
            f"action={self.action} state={self.state} humans={self.human_count} "
            f"p={self.probability:.3f} ids={len(self.selected_ids)} "
            f"reasons={'|'.join(self.reasons) or '-'}"
        )


def _meta_of(record: Any) -> MsgMeta:
    raw = getattr(record, "meta", None) or {}
    if not isinstance(raw, dict):
        raw = {}
    return MsgMeta(
        id=str(raw.get("id") or ""),
        uid=str(raw.get("uid") or ""),
        name=str(raw.get("name") or ""),
        kind=str(raw.get("kind") or "human"),
        mtype=str(raw.get("mtype") or "text"),
        at=bool(raw.get("at")),
        reply_to=str(raw.get("reply_to") or ""),
        ts=float(raw.get("ts") or 0.0),
    )


def _text_of(record: Any) -> str:
    return str(getattr(record, "content", "") or "")


def _is_text(mtype: str) -> bool:
    return mtype in {"text", "mixed"}


def _flood_ok(meta: MsgMeta) -> bool:
    return meta.mtype != "paste_flood"


class DecisionEngine:
    """按 P0 → P1 → P2 → P3 的顺序短路判断，最后产出裁剪好的 ``DecisionPlan``。"""

    def __init__(self, config: DecisionConfig | None = None) -> None:
        self.config = config or DecisionConfig.from_cfg()

    # ------------------------------------------------------------------ 入口
    def evaluate(
        self,
        records: Iterable[Any],
        *,
        bot_id: int | str = "",
        now: float | None = None,
        last_processed_id: str = "",
        bot_last_reply: float | None = None,
        bot_replies: Iterable[float] = (),
        books: list[worldbook.Book] | None = None,
        roll: float | None = None,
    ) -> DecisionPlan:
        clock = float(now if now is not None else time.time())
        items = [(record, _meta_of(record), _text_of(record)) for record in records]
        items = [item for item in items if _is_text(item[1].mtype) or item[1].mtype in MEDIA_TYPES]

        window, gap_reason = self._window(items, clock)
        bound, overrides = self._bind_media(window, clock)
        news = self._new_items(bound, last_processed_id)

        humans = self._human_count(bound)
        log: dict[str, Any] = {
            "window": len(bound),
            "new": len(news),
            "humans": humans,
            "gap": gap_reason,
        }

        plan = self._at_mention(news, bound, log)
        if plan is None:
            plan = self._repeat(news, log)
        if plan is None:
            plan = self._cold(bound, clock, bot_last_reply, log)
        if plan is None:
            plan = self._probability(
                bound,
                humans,
                news,
                clock,
                bot_last_reply,
                list(bot_replies),
                books or [],
                roll,
                log,
            )

        plan.human_count = humans
        plan.log = log
        plan.overrides = {**overrides, **plan.overrides}
        self._select(plan, bound)
        if not plan.style_hint:
            plan.style_hint = self.style_hint(plan.state)
        if not plan.gen_params:
            plan.gen_params = self.gen_params(plan.state)
        return plan

    # -------------------------------------------------------------- 滑窗/绑定
    def _window(self, items: list[tuple[Any, MsgMeta, str]], clock: float) -> tuple[list[Any], str]:
        cfg = self.config
        reason = "none"
        kept: list[tuple[Any, MsgMeta, str]] = []
        last_ts: float | None = None
        for record, meta, text in reversed(items):
            if meta.kind in PUSH_KINDS:
                continue
            if meta.ts and clock - meta.ts > cfg.max_age:
                reason = "age"
                break
            if last_ts is not None and meta.ts and (last_ts - meta.ts) > cfg.max_gap:
                reason = "gap"
                break
            kept.append((record, meta, text))
            last_ts = meta.ts or last_ts
            if len(kept) >= cfg.max_window:
                reason = "max"
                break
        return list(reversed(kept)), reason

    def _bind_media(
        self, window: list[tuple[Any, MsgMeta, str]], clock: float
    ) -> tuple[list[Any], dict[str, dict[str, Any]]]:
        """把图片/表情/粘贴挂到同人 20 秒内的文本消息上，并标注覆盖。"""
        cfg = self.config
        bound: list[Any] = []
        overrides: dict[str, dict[str, Any]] = {}
        for record, meta, _text in window:
            if meta.mtype not in MEDIA_TYPES:
                continue
            if meta.mtype == "paste_flood":
                overrides[meta.id] = {"folded": True, "reason": "paste_flood"}
            if not meta.id:
                continue
            for peer, peer_meta, _ in window:
                if peer is record or peer_meta.uid != meta.uid or not _is_text(peer_meta.mtype):
                    continue
                if peer_meta.ts and meta.ts and abs(peer_meta.ts - meta.ts) <= cfg.media_bind_gap:
                    entry = overrides.setdefault(peer_meta.id, {})
                    if meta.mtype == "paste_flood":
                        entry["has_long_paste"] = True
                        entry["description"] = "发了一段超长复制文案"
                    else:
                        entry["merged_media"] = True
                        entry["description"] = "发送了一张图片并说"
                    break
        # 把覆盖写回记录（memory.Record 的 meta 是可变 dict）
        for record, meta, _ in window:
            target = overrides.get(meta.id)
            if target and isinstance(getattr(record, "meta", None), dict):
                record.meta.setdefault("override", {}).update(target)
            bound.append(record)
        return bound, overrides

    def _new_items(self, window: list[Any], last_processed_id: str) -> list[Any]:
        if not last_processed_id:
            return window
        for index, record in enumerate(window):
            if str((getattr(record, "meta", None) or {}).get("id") or "") == last_processed_id:
                return window[index + 1 :]
        return window

    def _human_count(self, window: list[Any]) -> int:
        humans: set[str] = set()
        bots = 0
        for record in window:
            meta = _meta_of(record)
            if meta.kind in PUSH_KINDS or meta.kind in SELF_KINDS:
                continue
            if meta.kind == "ai_bot":
                bots += 1
            else:
                humans.add(meta.uid or meta.name)
        return len(humans) + bots // 2

    # -------------------------------------------------------------- 优先级链
    def _at_mention(self, news: list[Any], window: list[Any], log: dict[str, Any]) -> DecisionPlan | None:
        if not any(_meta_of(record).at for record in news):
            return None
        log["hit"] = "P0"
        target = next((_meta_of(r).id for r in reversed(news) if _meta_of(r).at), "")
        return DecisionPlan(
            action="reply",
            state="at_mention",
            selected_ids=[_meta_of(r).id for r in window if _meta_of(r).id],
            reasons=[f"P0 @Bot（{target or '未带 id'}）"],
            probability=1.0,
        )

    def _repeat(self, news: list[Any], log: dict[str, Any]) -> DecisionPlan | None:
        cfg = self.config
        texts = [
            (normalize(_text_of(record)), _text_of(record).strip())
            for record in news
            if _is_text(_meta_of(record).mtype) and _flood_ok(_meta_of(record))
        ]
        texts = [
            (norm, raw)
            for norm, raw in texts
            if cfg.repeat_min_chars <= len(norm) <= cfg.repeat_max_chars and norm
        ]
        for index in range(1, len(texts)):
            if texts[index][0] == texts[index - 1][0]:
                log["hit"] = "P1"
                return DecisionPlan(
                    action="repeat",
                    state="repeat",
                    repeat_text=texts[index][1],
                    reasons=[f"P1 复读「{texts[index][1]}」"],
                    probability=1.0,
                )
        return None

    def _cold(
        self,
        window: list[Any],
        clock: float,
        bot_last_reply: float | None,
        log: dict[str, Any],
    ) -> DecisionPlan | None:
        cfg = self.config
        last = _meta_of(window[-1]) if window else None
        silent = clock - last.ts if last and last.ts else cfg.cold_after
        if last is not None and silent < cfg.cold_after:
            return None
        if last is not None and last.kind in SELF_KINDS:
            return None
        if bot_last_reply and clock - bot_last_reply < cfg.bot_cooldown:
            return None
        log["hit"] = "P2"
        return DecisionPlan(
            action="reply",
            state="cold_start",
            selected_ids=[],
            reasons=[f"P2 冷群破冰（静默 {silent / 60:.0f} 分钟）"],
            probability=1.0,
        )

    def _probability(
        self,
        window: list[Any],
        humans: int,
        news: list[Any],
        clock: float,
        bot_last_reply: float | None,
        bot_replies: list[float],
        books: list[worldbook.Book],
        roll: float | None,
        log: dict[str, Any],
    ) -> DecisionPlan:
        cfg = self.config
        if humans <= 0:
            state = "idle"
            base = 0.0
        elif humans == 1:
            state = "monologue"
            base = cfg.p_base_monologue
        elif humans <= 3:
            state = "discussion"
            spoke = any(_meta_of(record).kind in SELF_KINDS for record in window)
            base = cfg.p_base_discussion_after_speak if spoke else cfg.p_base_discussion
        else:
            state = "crowded"
            base = cfg.p_base_crowded

        interest, refs, matched = self._interest(window, books)
        log["matched"] = matched
        cooldown = self._cooldown_penalty(clock, bot_last_reply)
        freq = self._freq_penalty(clock, bot_replies)
        speed = self._speed_penalty(window)

        score = base + interest - cooldown - freq - speed
        final = max(cfg.p_min, min(cfg.p_max, score))
        dice = random.random() if roll is None else float(roll)
        action = "reply" if dice < final else "skip"

        log.update(
            {
                "hit": "P3",
                "state": state,
                "base": round(base, 3),
                "interest": round(interest, 3),
                "cooldown": round(cooldown, 3),
                "freq": round(freq, 3),
                "speed": round(speed, 3),
                "final": round(final, 3),
                "roll": round(dice, 3),
                "matched": matched,
            }
        )
        reasons = [
            f"P3 {state} 基础 {base:.2f}",
            f"兴趣 +{interest:.2f}",
            f"冷却 -{cooldown:.2f}",
            f"话痨 -{freq:.2f}",
            f"流速 -{speed:.2f}",
            f"→ {final:.2f}，掷骰 {dice:.2f} {'回' if action == 'reply' else '不回'}",
        ]
        return DecisionPlan(
            action=action,
            state=state if action == "reply" else "idle",
            worldbook_refs=refs,
            probability=final,
            reasons=reasons,
            log=log,
        )

    # -------------------------------------------------------------- 概率修正
    def _interest(
        self, window: list[Any], books: list[worldbook.Book]
    ) -> tuple[float, list[int], list[str]]:
        cfg = self.config
        if not books:
            return 0.0, [], []
        texts = [
            _text_of(record)
            for record in window[-3:]
            if _flood_ok(_meta_of(record)) and _is_text(_meta_of(record).mtype)
        ]
        if not texts:
            return 0.0, [], []
        bonus = 0.0
        refs: list[int] = []
        matched: list[str] = []
        for book in books:
            for entry in book.sorted_entries():
                if not entry.enabled or not entry.matches(texts):
                    continue
                weight = 1.0
                raw = entry.extra.get("weight") if isinstance(entry.extra, dict) else None
                try:
                    weight = max(0.0, float(raw))
                except (TypeError, ValueError):
                    pass
                bonus += cfg.interest_hit_bonus * weight
                refs.append(entry.uid)
                matched.extend(
                    _meta_of(record).id
                    for record in window
                    if _meta_of(record).id and entry.matches([_text_of(record)])
                )
                if bonus >= cfg.interest_bonus_max:
                    return cfg.interest_bonus_max, refs, matched
        return min(bonus, cfg.interest_bonus_max), refs, matched

    def _cooldown_penalty(self, clock: float, bot_last_reply: float | None) -> float:
        cfg = self.config
        if not bot_last_reply:
            return 0.0
        elapsed = max(0.0, clock - bot_last_reply)
        if elapsed >= cfg.bot_cooldown:
            return 0.0
        ratio = 1.0 - elapsed / cfg.bot_cooldown
        return cfg.cooldown_penalty_max * ratio

    def _freq_penalty(self, clock: float, bot_replies: list[float]) -> float:
        cfg = self.config
        recent = [stamp for stamp in bot_replies if clock - stamp <= cfg.freq_window]
        over = len(recent) - cfg.freq_free_count
        if over <= 0:
            return 0.0
        return min(cfg.freq_penalty_max, over * cfg.freq_penalty_step)

    def _speed_penalty(self, window: list[Any]) -> float:
        cfg = self.config
        stamps = [_meta_of(record).ts for record in window if _meta_of(record).ts]
        if len(stamps) < 2:
            return 0.0
        span = max(stamps) - min(stamps)
        if span <= 0:
            return cfg.speed_penalty_max
        rate = len(stamps) / span
        over = rate - cfg.speed_penalty_threshold
        if over <= 0:
            return 0.0
        return min(cfg.speed_penalty_max, over * cfg.speed_penalty_step)

    # -------------------------------------------------------------- 裁剪/风格
    def _select(self, plan: DecisionPlan, window: list[Any]) -> None:
        plan.log["cap"] = self.config.max_window
        if plan.action != "reply":
            return
        cfg = self.config
        ids = [_meta_of(record).id for record in window if _meta_of(record).id]
        if plan.state == "cold_start":
            plan.selected_ids = []
            return
        if plan.state == "crowded":
            keep: list[str] = []
            limit = len(window)
            hit = set(plan.log.get("matched") or [])
            for index, record in enumerate(window):
                if _meta_of(record).id in hit:
                    start = max(0, index - cfg.crowded_slice_neighbors)
                    end = min(limit, index + cfg.crowded_slice_neighbors + 1)
                    keep.extend(item for item in ids[start:end] if item not in keep)
            plan.selected_ids = keep or ids[-min(len(ids), 4):]
            return
        plan.selected_ids = ids

    @staticmethod
    def style_hint(state: str) -> str:
        return {
            "at_mention": "有人 @ 你，直接回答他的问题，1–2 句。",
            "cold_start": "群里很久没人说话了，抛一句自然的破冰话题，不要提「我在等你」。",
            "monologue": "只有一个人在说话，顺着他的话说，1–2 句。",
            "discussion": "两三个人在聊，简短自然地插一句话，1–2 句即可。",
            "crowded": "多人在快速聊天，只针对被点到的内容接一句，别抢话。",
            "repeat": "",
            "idle": "",
        }.get(state, "")

    @staticmethod
    def gen_params(state: str) -> dict[str, Any]:
        return {
            "at_mention": {"max_chars": 120, "temperature": 0.7},
            "cold_start": {"max_chars": 80, "temperature": 0.8},
            "monologue": {"max_chars": 80, "temperature": 0.75},
            "discussion": {"max_chars": 60, "temperature": 0.8},
            "crowded": {"max_chars": 40, "temperature": 0.85},
        }.get(state, {})


__all__ = [
    "DecisionConfig",
    "DecisionEngine",
    "DecisionPlan",
    "MsgMeta",
    "normalize",
]
