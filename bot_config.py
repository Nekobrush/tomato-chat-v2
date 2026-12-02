"""番茄猫娘的业务配置。

这里只放机器人自身的业务配置（模型、概率、群号、生成参数……）。
服务端口、管理员、日志等级等 NoneBot 原生配置放在 `.env` 里。

注意：本文件在 NoneBot 初始化之前就会被导入，所以**不要**在这里导入 nonebot。
"""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# 本地运行期数据（记忆、测试群聊、群名、网页保存的配置）统一放 data/，别堆在仓库根目录
DATA_DIR = BASE_DIR / "data"


def local_data_file(name: str) -> Path:
    """返回 data/<name>；旧版本留在根目录的同名文件会在首次访问时自动搬进来。"""
    target = DATA_DIR / name
    legacy = BASE_DIR / name
    if legacy.is_file() and not target.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        try:
            legacy.replace(target)
        except OSError:  # 文件被占用时保持旧位置，不阻塞启动
            return legacy
    return target

# ------------------------------- 身份 -------------------------------
# AI 的名字（同时用于提示词和提示语）
AI_NAME = "tomato"

# ------------------------------- 群与权限 -------------------------------
# 允许机器人工作的群号（字符串形式，必须是字符串）。
# 默认留空：群号因号而异，不该写死在代码里；在控制台「模型与设置」
# 或群聊页的「添加」里填自己的群，会存进 webui_config.json。
ALLOW_GROUPS: set[str] = set()

# 被标记为 bot 的 QQ 号及其行为策略（值是 {memory, reply}）：
#   memory: "ignore" 完全不写记忆 / "placeholder" 只留一个占位符 / "full" 照常
#   reply : "ignore" 完全不理会 / "mention" 只回应 @ /
#           "mention_low" 只回应 @ 且再掷一次骰子 / "normal" 照常
# 典型用法：推送类 bot 用 {"memory": "ignore", "reply": "ignore"}；
#           模型驱动的 bot 用 {"memory": "placeholder", "reply": "normal"}。
BOT_ACCOUNTS: dict[str, dict[str, str]] = {}
# mention_low 策略下，被 @ 时还要再掷一次骰子，低于这个概率才回复
BOT_MENTION_LOW_PROBABILITY = 0.55


# 管理员请在 `.env` 的 SUPERUSERS 里配置（NoneBot2 原生配置）。
# 群主/群管理员会自动获得群级指令权限（开关水群、清空记忆等）。

# ------------------------------- 模型 -------------------------------
# 模型源：key 是源名称，value 是连接信息。
#   type     "ollama"（ollama 原生协议）或 "openai"（OpenAI 兼容 API，含 LM Studio / DeepSeek / OneAPI 等）
#   label    显示用名称
#   url      服务地址；OpenAI 兼容源可以省略结尾的 /v1
#   api_key  可选，Bearer Token；本地服务留空即可
#   model    候选模型列表（可用 chatset ss 自动同步）
#   extra_body  可选，OpenAI 兼容源额外透传给接口的字段（如 top_k、repeat_penalty）
#   context  可选，这个源自己的上下文长度，留空则用下面的 GLOBAL_CTX。
#            本地小模型 8192、云端大模型 128K，可以各写各的，不用全局统一。
#   concurrency  可选，这个源允许同时进行的生成数，默认 1（本地显存有限时串行更稳）。
#            云端 API 或显存充裕（batching）时可以调大。
MODELS = {
    "local": {
        "type": "ollama",
        "label": "本地 ollama",
        "url": "http://localhost:11434",
        "model": ["llama3.1:latest"],
    },
    "lmstudio": {
        "type": "openai",
        "label": "LM Studio",
        "url": "http://127.0.0.1:1234",  # 也可以写成 http://127.0.0.1:1234/v1
        "api_key": "",
        "model": ["qwen3.5-9b@q6_k", "deepseek-r1-0528-qwen3-8b"],
        # 这两类模型默认会「先思考再回答」，128 token 会被思考内容吃光，
        # LM Studio 支持用 reasoning_effort=none 关闭思考（不支持的服务去掉这一行）
        "extra_body": {"reasoning_effort": "none"},
    },
    # 云端 API 示例：需要时取消注释，把 key 填进去（也可以写 os.getenv("DEEPSEEK_API_KEY", "")）
    # "deepseek": {
    #     "type": "openai",
    #     "label": "DeepSeek",
    #     "url": "https://api.deepseek.com",
    #     "api_key": "sk-xxxx",
    #     "model": ["deepseek-chat"],
    # },
}

# 默认使用的模型源 / 模型下标
# 留空时自动使用 MODELS 里的第一个源；用 LM Studio 就写 "lmstudio"（先启动它的 server 模式），
# 装了 ollama 就写 "local"。
DEFAULT_SOURCE = "local"
DEFAULT_MODEL_INDEX = 0

# ------------------------------- 生成参数 -------------------------------
GLOBAL_CTX = 8192          # 上下文长度
REPEAT_PENALTY = 1.55      # 不重复率（越高越不重复）
PREDICT = 128              # 最多生成的 token 数（非推理模型 128 足够；推理模型走 extra_body 关思考）
THINK_BUDGET = 1024        # 推理模型额外给的思考预算；PREDICT 只约束正文，关闭思考时不加
TEMPERATURE = 0.85         # 越大感情越丰富
TOP_K = 70                 # k 越大答案越百花齐放
TOP_P = 0.975              # p 越大答案越百花齐放
REQUEST_TIMEOUT = 120.0    # 单次生成超时（秒）；本地小模型可能较慢

# 不再按换行截断：聊天模板常在正文前后带换行，禁掉会让回复只剩半句。
# 多段内容交给发送前的分条逻辑处理。
STOP_SEQUENCES: tuple[str, ...] = ()

# 每次调用后打印 prompt/completion token 与耗时，方便本地对比优化效果
LOG_USAGE = True

# ------------------------------- 行为概率 -------------------------------
# 自动水群时“开口说话”的概率（旧版用 1-p 表示，这里直接用真实概率，默认 3%）
DEFAULT_WATER_PROBABILITY = 0.03
# 回复附带一张情绪表情包的概率
SEND_IMAGE_PROBABILITY = 0.55
# 回复时带上“引用回复”的概率
REPLY_PROBABILITY = 0.5
# 普通群成员允许设置的最大水群概率
NORMAL_USER_MAX_WATER_PROBABILITY = 0.125

# ------------------------------- 记忆 -------------------------------
MAX_MEMORY = 48            # 每个群最多保留的记忆条数（硬上限）
    # 真正卡住记忆长度的是下面的 MEMORY_TOKEN_BUDGET；条数只是防止极端情况下无限增长。
    # 12 条太小：一个活跃群 5–8 轮就会忘掉前文，而 token 预算往往只用了两成。
# 每个群记忆最多占多少 token；0 表示按 GLOBAL_CTX 的 35% 自动估算。
# 条数上限解决不了"长句占满上下文"，所以再按 token 预算裁一次：
# 短句群能多留几条，长句群会自动少留。
MEMORY_TOKEN_BUDGET = 0

# ---------------------------------------------------------------- 设定书
# 世界书 / 角色书：酒馆格式的 JSON，命中关键词的条目会被拼进每轮消息尾部。
WORLDBOOK_ENABLED = True
WORLDBOOK_FILE = local_data_file("webui_books.json")
WORLDBOOK_MAX_CHARS = 1200  # 每轮最多注入多少字（超出就按优先级截断）
MERGE_MAX_LEN = 128        # 未回复的连续消息合并时，单条内容的最大长度
# 记忆持久化：开启后每个群一份 JSON，重启不再失忆。
# 默认关闭（避免老用户升级后突然多出 data/ 目录），想要就改成 True。
MEMORY_PERSIST_ENABLED = False
MEMORY_STORE_PATH = BASE_DIR / "data" / "memory"

# ------------------------------- 排队与合并 -------------------------------
# 本地生成一条要几秒，生成期间别人再 @ 就不再各排一条：
# 同一个人连发的消息合并成一条待办，不同的人各占一条，按顺序回复。
# 这两个值没有普适的最优解，取决于你机器的生成速度：
#   debounce 约等于“一个人连打两句话的间隔”，本地 0.3–0.5 秒即可；
#   TTL 约等于“等 4–6 条回复还没轮到就过时了”，即 4–6 × 单条生成耗时
#   （本地 1–4 秒/条 → 20 秒；云端更快可以调小）。
# ---------------------------------------------------------------- 决策层
# 群聊要不要接话由 ai_chat.decision.DecisionEngine 判断，不再直接用水群概率掷骰。
# 下面几项都能在网页「行为概率 › 决策层」里改。
DECISION_MAX_WINDOW = 12            # 活跃滑窗最多回看几条（12 条记忆里取）
DECISION_MAX_AGE = 600.0            # T_max：超过这么多秒的消息不进窗口
DECISION_MAX_GAP = 180.0            # T_gap：相邻消息间隔超过就切断窗口
DECISION_MEDIA_BIND_GAP = 20.0       # 图片/表情/粘贴与同人文本的绑定窗口（秒）
DECISION_COLD_AFTER = 2700.0         # T_cold：这么久没动静算冷群（秒）
DECISION_BOT_COOLDOWN = 600.0        # T_bot_cooldown：两次主动发言的最小间隔（秒）
DECISION_PASTE_FLOOD_CHARS = 400     # 超过这么多字算超长粘贴，不参与关键词与字数统计
DECISION_REPEAT_MAX_CHARS = 16       # 复读判定只看这么长的短文本
DECISION_P_BASE_MONOLOGUE = 0.45     # 只有一个人说话时的基础意愿
DECISION_P_BASE_DISCUSSION = 0.25     # 2~3 人谈论时的基础意愿
DECISION_P_BASE_DISCUSSION_AFTER_SPEAK = 0.05  # 本窗口已经说过话后的谈论意愿
DECISION_P_BASE_CROWDED = 0.02       # 多人混战时的基础意愿
DECISION_INTEREST_HIT_BONUS = 0.08    # 命中一条世界书的兴趣加权
DECISION_INTEREST_BONUS_MAX = 0.35    # 兴趣加权上限
DECISION_COOLDOWN_PENALTY_MAX = 0.35  # 时间冷却惩罚上限
DECISION_FREQ_WINDOW = 1200.0         # 统计话痨的窗口（秒）
DECISION_FREQ_FREE_COUNT = 2          # 窗口内这么多次发言以内不惩罚
DECISION_FREQ_PENALTY_STEP = 0.08     # 超一次扣多少
DECISION_FREQ_PENALTY_MAX = 0.30      # 话痨惩罚上限
DECISION_SPEED_PENALTY_THRESHOLD = 1.0  # 条/秒，超过开始扣
DECISION_SPEED_PENALTY_STEP = 0.25      # 每超 1 条/秒扣多少
DECISION_SPEED_PENALTY_MAX = 0.25       # 流速惩罚上限
DECISION_P_MIN = 0.0                  # 最终概率下限
DECISION_P_MAX = 0.90                 # 最终概率上限，留一点随机性
PENDING_DEBOUNCE = 0.4     # 收到第一条后先等这么久，把同一波连发合并（秒）
PENDING_TTL = 20.0         # 待办超过这么久还没轮到就丢弃（秒），别回过时的话
PENDING_TEXT_LIMIT = 200   # 合并后的待办文本最多保留多长（字符）

# ------------------------------- 私聊 -------------------------------
PRIVATE_CHAT_ENABLED = True       # 是否回应私聊
ALLOW_PRIVATE_USERS = set()       # 留空=所有私聊用户；填 QQ 号则只回这些人
PRIVATE_MEMORY_PREFIX = "private"  # 私聊记忆的键前缀，如 private:123456

# ------------------------------- 网页试聊 -------------------------------
# 试聊走一个虚拟会话，不经过 QQ：改这两个值可以把试聊记录与"机器人身份"换掉。
WEBUI_SESSION_GROUP = "webui-test"   # 试聊记忆的会话键
WEBUI_SESSION_BOT_ID = 10000         # 提示词里"你的 QQ 号"用这个值

# ------------------------------- 多模态（看图） -------------------------------
# 只有模型本身支持图片时才会真的把图发给它；不支持时退回纯文本行为。
VISION_ENABLED = True             # 总开关
VISION_MAX_IMAGES = 3             # 一条消息最多看几张图，多了忽略
VISION_MAX_BYTES = 4 * 1024 * 1024  # 单张图的字节上限，超过就跳过
# LM Studio / ollama 都不会主动声明"我支持图片"，所以按模型名判断。
# 模型源里也可以写 "vision": true / false 强制指定。
VISION_MODEL_PATTERNS = (
    "vl",
    "vision",
    "visual",
    "llava",
    "minicpm-v",
    "internvl",
    "moondream",
    "pixtral",
    "gemma3",
    "gemma-3",
    "qwen2.5-vl",
    "qwen3-vl",
    "gpt-4o",
    "gpt-4.1",
    "o4-mini",
    "claude",
    "gemini",
    "glm-4v",
    "glm-4.1v",
)


# ------------------------------- 表情包 -------------------------------
EMOTION_PIC_PATH = BASE_DIR / "resources" / "emotions"
# 允许的情绪（与 resources/emotions 下的文件夹名一致）
EMOTIONS = (
    "angry",
    "confusion",
    "disgusted",
    "fear",
    "happy",
    "calm",
    "sad",
    "suki",
    "curious",
    "surprised",
    "other",
)
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
IMAGE_MAX_BYTES = 8 * 1024 * 1024  # 超过这个大小的图不发，避免 QQ 拒收

# ------------------------------- 指令与提示 -------------------------------
# 指令前缀（与旧版保持一致，支持 “ychat”“y chat”“!chat”“tomato chat”“/chat”）
COMMAND_PREFIXES = ("y", "!", "！", "tomato", "/")

# 已注册的指令名
COMMANDS = {"chat", "chatsys", "chatcls", "chatstart", "chatstop", "chatset"}

# 回复长度超过这个值时，往记忆里塞一条“缩短”提示
RESP_LEN_LIMIT = 75

# 分条发送：把一条回复切成多条消息气泡，中间停顿一下再发下一条
# SPLIT_PATTERN 是正则（留空表示不按正则切），SPLIT_MAX_CHARS 是每条的字符上限
# （0 表示不按字数截断），两个都关闭时就是整条发出去。
# 停顿 = 基准 + 每条字符的追加时长 × 上一条的字数 ± 随机浮动，更像真人打字。
SPLIT_PATTERN = ""
SPLIT_MAX_CHARS = 0
SPLIT_DELAY_BASE = 0.6
SPLIT_DELAY_PER_CHAR = 0.02
SPLIT_DELAY_JITTER = 0.3


# ------------------------------- WebUI 覆盖 -------------------------------
# 网页控制台保存设置时会写这个文件；存在时用它覆盖上面的同名配置，
# 这样既不用改 Python 源码，也不用把配置写进 .env。
# 删掉 data/webui_config.json 就回到本文件的默认值。
import json  # noqa: E402  (放在最后，避免打乱上面的配置阅读顺序)

_WEBUI_OVERLAY = local_data_file("webui_config.json")


def _as_bool(value) -> bool:
    """JSON 里的 true/false 或 "true"/"false" 都能认，避免 bool("false") 的坑。"""
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on", "是"}


_OVERLAY_SCALARS = {
    "DEFAULT_SOURCE": str,
    "DEFAULT_MODEL_INDEX": int,
    "GLOBAL_CTX": int,
    "REPEAT_PENALTY": float,
    "PREDICT": int,
    "THINK_BUDGET": int,
    "TEMPERATURE": float,
    "TOP_K": int,
    "TOP_P": float,
    "REQUEST_TIMEOUT": float,
    "DEFAULT_WATER_PROBABILITY": float,
    "SEND_IMAGE_PROBABILITY": float,
    "REPLY_PROBABILITY": float,
    "NORMAL_USER_MAX_WATER_PROBABILITY": float,
    "MAX_MEMORY": int,
    "MEMORY_TOKEN_BUDGET": int,
    "MEMORY_PERSIST_ENABLED": _as_bool,
    "PENDING_DEBOUNCE": float,
    "PENDING_TTL": float,
    "MERGE_MAX_LEN": int,
    "RESP_LEN_LIMIT": int,
    "SPLIT_PATTERN": str,
    "SPLIT_MAX_CHARS": int,
    "SPLIT_DELAY_BASE": float,
    "SPLIT_DELAY_PER_CHAR": float,
    "SPLIT_DELAY_JITTER": float,
    "VISION_ENABLED": _as_bool,
    "VISION_MAX_IMAGES": int,
    "VISION_MAX_BYTES": int,
}


def _apply_webui_overlay() -> None:
    """读取 webui_config.json 覆盖默认配置；文件损坏时保持默认值。"""
    if not _WEBUI_OVERLAY.exists():
        return
    try:
        data = json.loads(_WEBUI_OVERLAY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return

    for key, cast in _OVERLAY_SCALARS.items():
        if key not in data:
            continue
        try:
            globals()[key] = cast(data[key])
        except (TypeError, ValueError):
            continue

    groups = data.get("ALLOW_GROUPS")
    if isinstance(groups, list):
        globals()["ALLOW_GROUPS"] = {str(gid) for gid in groups if str(gid).strip()}

    models = data.get("MODELS")
    if isinstance(models, dict) and models:
        cleaned = {
            str(name): dict(spec)
            for name, spec in models.items()
            if isinstance(spec, dict) and spec.get("url")
        }
        if cleaned:
            globals()["MODELS"] = cleaned

    if DEFAULT_SOURCE not in MODELS:
        globals()["DEFAULT_SOURCE"] = next(iter(MODELS))


_apply_webui_overlay()
