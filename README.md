# tomato-chat v2

[![tests](https://github.com/Nekobrush/tomato-chat-v2/actions/workflows/tests.yml/badge.svg)](https://github.com/Nekobrush/tomato-chat-v2/actions/workflows/tests.yml)
[![license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![nonebot2](https://img.shields.io/badge/NoneBot2-2.5%2B-EA5252.svg)](https://nonebot.dev/)

**English** | [简体中文](README.zh-CN.md)

A QQ group chatbot that runs on [NoneBot2](https://nonebot.dev/) + OneBot v11 and talks to a
local LLM (ollama / LM Studio) or any OpenAI-compatible API. It ships with a built-in web
console, editable persona and prompts, group/private memory, emotion stickers, and
multimodal image input.

> This is the v2 rewrite. The original NoneBot1 plugin lives at
> [3035936740/tomato-chat](https://github.com/3035936740/tomato-chat).

![WebUI overview](docs/screenshots/webui-overview.png)

## Features

- **Any model source** — ollama, LM Studio, DeepSeek, OneAPI, or anything speaking the
  OpenAI chat-completions API. Sources are declared in `bot_config.MODELS`; context size,
  concurrency and vision support can be set per source.
- **Web console** at `http://127.0.0.1:8765/webui/` — live status, per-group pages, model
  switching, log viewer, and a prompt editor. Each group shows its QQ group **name** (fetched
  and cached in `data/group_names.json`; click the pencil next to the title, or the title
  itself, to rename it in place) and has its own overview: chat switches, water probability,
  and a memory block (records, token budget, the five most recent entries, one click to the
  full memory list). The "Models & settings"
  and "Persona & prompts" tabs paginate by category in the left index (one page at a time)
  instead of scrolling a single long page.
- **Decision layer** — whether the bot speaks comes from the recent window plus group
  state: an @ always answers, repeated lines get echoed without a model call, a quiet group
  gets an icebreaker after 45 minutes, everything else rolls against
  `base(state) + interest - cooldown - frequency - speed`, and the plan also picks which
  memory items to send. All knobs live under Models & settings › Decision layer.
- **Test group chat** — a local chat room that never touches QQ: create as many simulated
  members as you like (custom names, random unique QQ numbers), speak as any of them, and the
  bot answers through the real prompt pipeline, automatically split into several bubbles
  (sentence boundaries + 60-character cap when you have no split rule configured), so long
  replies never come back as one wall of text.
- **Editable persona** — the persona is split into three layers (stable prefix, speaking
  style, character sheet) plus few-shot examples, correction tips, fallback copy and scene
  notes; all of it lives in `webui_prompts.json` and can be edited in the browser. Nothing
  needs a restart.
- **Tavern-compatible world books** — import SillyTavern World Info v2 / character books
  (paste JSON or drop a character card), edit entries in the console, export back to the same
  format. Matched entries are appended to the tail of the current message, never spliced into
  the middle of the prompt.
- **Character cards** — import a Tavern character card as PNG (`chara` / `ccv3` text chunk) or
  JSON; it is previewed first, then split into persona, examples and a character book.
- **Prompt debugger** — type one message and see exactly what would be sent to the model this
  turn: every message, character count, image count and a token estimate.
- **Message decoration** — optional start marker, prefix, suffix and end marker, assembled as
  `start + prefix + body + suffix + trailing punctuation + end`; the suffix is inserted
  before a trailing punctuation mark, the end marker always goes last.
- **Multi-bubble replies** — split a reply by regex or by character count and send the
  pieces with a human-like delay (`base + per-char × length ± jitter`).
- **Bot accounts** — mark any QQ as a bot and give it its own memory policy (ignore /
  placeholder / full) and reply policy (never / only when @-mentioned / @ with reduced
  eagerness / normal), so push-only bots and model-driven bots are handled differently.
- **Group + private chat** — private messages reuse the persona, memory and stickers but
  skip group-only machinery (allow-list, water probability, queueing, commands).
- **Queueing & focus** — simultaneous @mentions are queued per user, merged while typing,
  and each reply is anchored to the current speaker so topics do not blur together.
- **Multimodal** — when the model supports images (auto-probed, or pinned per source), @
  mentions and replies to the bot are always inspected; other images follow the water
  probability. Images are downscaled/size-capped and sent as data parts.
- **Memory** — per-group (and per-user for private chats) with a token budget, optional
  persistence to `data/memory/`, and `--persistence` records that survive trimming.
- **2620+ emotion stickers** — a reply ends with `--*emotion*--`, and a matching sticker is
  attached with configurable probability.

## Quick start

Requirements: Python 3.10+ and a running model endpoint (ollama at `127.0.0.1:11434`, or
LM Studio at `127.0.0.1:1234` with a model loaded).

```bash
git clone https://github.com/Nekobrush/tomato-chat-v2.git
cd tomato-chat-v2
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # Linux / macOS
pip install -r requirements.txt
copy .env.example .env          # Windows; cp on Linux/macOS
python main.py
```

On Windows you can also just double-click **`start.bat`**: it creates the venv, installs
dependencies, starts the bot with a visible console, and opens the web console. Closing that
console window stops the bot.

Open <http://127.0.0.1:8765/webui/> for the console.

> **Stickers are not in git.** `resources/emotions/` holds ~372 MB of images and is ignored by
> git, so a plain `git clone` gives you code only. If you want the ready-to-run package (code +
> all 2613 stickers), download `tomato-chat-v2.2.0.zip` from
> [Releases](https://github.com/Nekobrush/tomato-chat-v2/releases), unpack it and skip the clone.
> Without stickers the bot still works, it just replies with text only.

## Connecting to QQ

The bot speaks OneBot v11 over a reverse WebSocket:

```
ws://127.0.0.1:8765/onebot/v11/ws
```

Point your QQ framework (NapCat, LLOneBot, Lagrange, SnowLuma, …) at that URL, or configure
a forward connection in `.env`:

```ini
ONEBOT_WS_URLS=["ws://127.0.0.1:3001"]
```

Only one direction is needed. Set `ONEBOT_ACCESS_TOKEN` on both sides if your framework uses
a token. Add the target group numbers to `ALLOW_GROUPS` (or via the console) — it is a strict
allow-list, ships empty, and the bot replies to nothing until you add a group.

## Configuration

Two layers:

| File | Purpose |
| --- | --- |
| `.env` | NoneBot runtime: driver, host/port, `SUPERUSERS`, `COMMAND_START`, access token |
| `bot_config.py` | Business defaults: model sources, probabilities, memory, vision, splitting |
| `data/webui_config.json` | Overrides written by the console; delete it to fall back to `bot_config.py` |
| `data/webui_prompts.json` | Persona and prompt overrides; delete it to restore the built-in defaults |
| `data/webui_books.json` | Tavern world books / character books; delete it to drop all of them |

Model source example:

```python
MODELS = {
    "local": {"type": "ollama", "label": "本地 ollama",
              "url": "http://localhost:11434", "model": ["llama3.1:latest"]},
    "lmstudio": {"type": "openai", "label": "LM Studio",
                 "url": "http://127.0.0.1:1234", "model": ["qwen3.5-9b@q6_k"],
                 "extra_body": {"reasoning_effort": "none"},
                 "vision": ["qwen3.5-9b"]},   # or True / "*" / "off"
}
DEFAULT_SOURCE = "local"
```

Per-source options: `type` (`ollama`/`openai`), `url`, `api_key`, `extra_body`, `model`,
`vision`, `context`, `concurrency`. The console can edit all of them.

## Commands

| Command | Who | What |
| --- | --- | --- |
| `chat <text>` | everyone | force a reply in this group |
| `chatsys [--persistence] <text>` | superuser | append/update a system rule for this group |
| `chatcls` | group admin | clear the group's memory |
| `chatstart` / `chatstop` | group admin | enable / pause automatic replies |
| `chatset p <0-1>` | everyone (capped 0.125) | set water probability |
| `chatset l` | everyone | list model sources / models |
| `chatset s <source>` / `chatset m <index>` | superuser | switch source / model |
| `chatset ss` | superuser | sync the model list from the source |
| `chatset c` / `chatset r` | group admin | ignore / resume a group |

Commands are prefixed with any of `/ ! ！ y tomato`, e.g. `tomato chat 你好`.

## Deployment

Docker:

```bash
docker build -t tomato-chat .
docker run -d --name tomato-chat -p 8765:8765 \
  -v "$PWD/data:/app/data" -v "$PWD/webui_config.json:/app/webui_config.json" \
  tomato-chat
```

Linux service: copy `deploy/tomato-chat.service` to `/etc/systemd/system/`, adjust
`WorkingDirectory`/`ExecStart`, then `systemctl enable --now tomato-chat`.

Put a reverse proxy in front of it if it must be public, and set `WEBUI_TOKEN` — once the
request no longer comes from localhost, the console requires that token.

## Development

```bash
pip install -r requirements-dev.txt
pytest -q          # 315 tests
ruff check .       # lint
```

Layout: `bot_plugins/ai_chat/` (plugin: pipeline, queue, providers, prompts, vision, memory),
`webui/` (FastAPI console + static files), `tests/`, `tools/` (benchmarks).

## License

[MIT](LICENSE). The sticker images under `resources/emotions/` are not part of the
repository history; bring your own or use the empty directories.
