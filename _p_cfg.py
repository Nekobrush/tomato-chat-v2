from pathlib import Path

cfg = Path("bot_config.py")
text = cfg.read_bytes().decode("utf-8")

old_predict = "PREDICT = 128              # 最多生成的 token 数"
new_predict = "PREDICT = 512              # 最多生成的 token 数（回复长度靠提示词约束，不靠硬停）"
assert old_predict in text, "PREDICT line not found"
text = text.replace(old_predict, new_predict, 1)

old_stop = '''# 解码时直接停在这些字符串：提示词要求「不换行、结尾一个情绪标记」，
# 遇到换行说明它开始写多余内容了，本地每多生成一个 token 都要多等。
# 注意不要把 "--*" 放进来，那会把结尾的情绪标记一起切掉。
STOP_SEQUENCES = ("\\n",)'''
new_stop = '''# 不再按换行截断：聊天模板常在正文前后带换行，禁掉会让回复只剩半句。
# 多段内容交给发送前的分条逻辑处理。
STOP_SEQUENCES: tuple[str, ...] = ()'''
assert old_stop in text, "STOP block not found"
text = text.replace(old_stop, new_stop, 1)

cfg.write_bytes(text.encode("utf-8"))
print("bot_config patched")
