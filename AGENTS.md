# AGENTS.md — 多 agent 协作说明书

> 给所有在这个仓库里干活的 AI agent（以及人类协作者）看的**工作契约**。
> 目标：多个 agent 同时改一个仓库时不互相踩脚、不破坏已有功能、验收标准一致。
> 动手之前先读完「协作规范」和「坑」两节；只改自己认领的文件。

## 这是什么项目

QQ 群猫娘机器人 `tomato`：NoneBot2 + OneBot v11 适配器，可以接 ollama 或任意 OpenAI 兼容
API（LM Studio / DeepSeek / OneAPI）。自带一个内嵌在 NoneBot 进程里的网页控制台（FastAPI +
原生 JS，无构建步骤），可以改配置、改人设、导入酒馆设定书/角色卡、看记忆、跑测试群聊。

- 运行环境：Python ≥ 3.10（本机 `.venv` 是 3.14.7），Windows 为主要开发平台
- 依赖：`requirements.txt`；开发依赖 `requirements-dev.txt`（pytest / ruff）
- 端口：`8765`（HTTP + WebUI + OneBot 反向 WS 共用）
- 版本号单一来源：`bot_plugins/ai_chat/_version.py`

## 五分钟上手

```powershell
# 依赖（首次或 requirements 变更后）
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt

# 测试 / 静态检查 / 前端语法（提交前必须全绿）
.\.venv\Scripts\python.exe -m pytest -q          # 基线：269 passed
.\.venv\Scripts\python.exe -m ruff check .       # 全绿
node --check webui\static\app.js                 # 前端单文件，无构建

# 启动（前台，Ctrl+C 停）
.\.venv\Scripts\python.exe main.py
# 或者双击 start.bat / 用 launcher.py（会自动建 venv、装依赖、开浏览器）
```

服务起来后自检：

```powershell
(Invoke-WebRequest http://127.0.0.1:8765/api/health -TimeoutSec 5).Content
# {"ok":true,"name":"tomato-webui","version":"2.0.0"}
```

要重启（改 Python 代码后）：

```powershell
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -match 'tomato-chat' -and $_.CommandLine -match 'main\.py' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep 2
$env:PYTHONUTF8="1"
Start-Process .\.venv\Scripts\python.exe -ArgumentList "main.py" -WindowStyle Hidden `
  -RedirectStandardOutput "logs\run.out.log" -RedirectStandardError "logs\run.err.log"
```

前端改动**不需要重启**（静态文件按请求读取），但浏览器要 `Ctrl+F5`：`/webui/*.js|css|html`
带 `Cache-Control: no-store`。

## 目录地图

| 路径 | 职责 | 动手前要知道 |
| --- | --- | --- |
| `main.py` | NoneBot2 启动入口（注册 OneBot v11、加载插件、挂 WebUI） | 很薄，一般不用动 |
| `bot_config.py` | **出厂默认配置**（身份、群白名单、模型源、生成参数、分条、记忆） | 用户在控制台改的值存在 `webui_config.json`，不要写死用户的号 |
| `bot_plugins/ai_chat/__init__.py` | 插件接线：matcher 注册、权限判定、消息分发 | 尽量保持薄，逻辑放下面模块 |
| `…/pipeline.py` | **核心**：提示词组装、记忆读写、生成、分条、锁、聚焦、usage 日志 | 换行是 CRLF；只允许一条开头 system |
| `…/prompts.py` | 提示词分层默认值（前缀/说话方式/人格/示例/装饰/纠正/兜底）+ 渲染 | `webui_prompts.json` 覆盖它；改默认值要同步 `DEFAULTS` |
| `…/model.py` + `…/providers/` | 多模型源管理（ollama / OpenAI 兼容） | 新增源类型要同时改 `providers/__init__.py` 与前端类型下拉 |
| `…/memory.py` | 群/私聊记忆（条数 + token 预算 + 可选持久化） | 键：群号或 `private:<QQ>`；测试里持久化默认关 |
| `…/queue.py` | 按人合并待办、防止多群串行阻塞 | 单卡串行是物理下限，别承诺并发回复 |
| `…/text.py` | 文本清洗、装饰符、分条辅助 | 纯函数，改完跑 `tests/test_text.py` |
| `…/vision.py` | 图片抓取与多模态判定 | 抓图失败要降级为纯文本，不能抛 |
| `…/worldbook.py` / `…/cards.py` | 酒馆设定书、角色卡解析 | 兼容 v2 `entries` 对象与角色书数组 |
| `…/testchat.py` | 测试群聊的成员/消息持久化（`data/testchat.json`） | 纯数据模块，别 import pipeline（会成环） |
| `…/commands.py` / `runtime.py` / `messaging.py` / `private.py` | 指令、群状态、发送、私聊 | 指令文案改动小心冒烟测试 |
| `webui/api.py` | 控制台 REST API（30+ 端点，见下） | 换行是 CRLF；改端点要同步前端与 `tests/test_webui_api.py` |
| `webui/config_store.py` | 可在线修改的配置项清单（`FIELDS`）与覆盖文件读写 | 加一个设置项先在这里声明字段 |
| `webui/group_names.py` | 群名缓存（`data/group_names.json`，TTL 1h） | 取不到群名时就退回群号 |
| `webui/static/*` | 控制台前端（单文件 `app.js`、`style.css`、`index.html`、`theme.js`） | 无构建、无框架；改完由维护者人工验收，agent 不做点按自检 |
| `tests/` | pytest（HTTP 用 FastAPI TestClient，不启真实服务器） | `conftest.py` 已隔离配置/提示词/记忆，别绕过 |
| `tools/` | `bench_prompt.py`（对比提示词长度与 prefill 耗时）、`pack_release.ps1`（发版打包） | 打包脚本必须 UTF-8 with BOM |
| `launcher.py` / `start.bat` | 一键启动：建 venv、装依赖、起服务、开浏览器 | `start.bat` 必须 CRLF |

## 目录结构（已敲定，别再往根目录堆东西）

```text
tomato-chat/
├─ main.py launcher.py logsetup.py bot_config.py start.bat   # 只有入口和顶层配置在根
├─ bot_plugins/ai_chat/     # 插件：pipeline/prompts/decision/memory/...
├─ webui/                   # 控制台：api.py、config_store.py、static/
├─ tests/                   # pytest（conftest 已隔离落盘路径）
├─ tools/                   # 一次性/维护脚本（bench_prompt.py、pack_release.ps1）
├─ deploy/ docs/ .github/   # 部署单元、截图与说明、CI/模板
├─ data/                    # 运行期数据（忽略入库）：webui_config/prompts/books、memory/、testchat.json、group_names.json、tmp/
├─ logs/                    # app.log / access.log（忽略）
└─ resources/emotions/      # 表情包（忽略，不进 git）
```

规则：

- **根目录只放入口、顶层配置、标准文档**。新功能一律进 `bot_plugins/` 或 `webui/`；新增脚本进 `tools/`。
- **临时产物统一放 `data/tmp/`**（已 ignore）：临时脚本、导出文件、实验数据都不许放根目录，用完删掉。
- **参考项目放仓库外**：`../refs/`（如 GPT-Speak、世界书角色卡编辑器），不要复制进仓库。
- **运行期文件不提交**：`data/`、`logs/`、`resources/emotions/*/*`、`.env`、`launcher.*.log`。
- 仓库根出现新的散落文件时，先想清楚它属于上面哪一类；放不进去就说明结构该讨论，而不是直接扔根目录。

## 配置与数据（不要提交）

优先级：`bot_config.py`（默认）→ `webui_config.json`（控制台保存的业务配置）→
`webui_prompts.json`（人格/提示词）→ `webui_books.json`（设定书）。删掉覆盖文件即回默认。

运行期数据（都在 `.gitignore` 里，**不要 commit**）：`webui_config.json`、
`webui_prompts.json`、`webui_books.json`、`data/`（`memory/`、`testchat.json`、`group_names.json`）、
`logs/`、`.env`。测试也不要写这些文件（`conftest.py` 已处理，新测试请沿用 `tmp_path`）。

## 控制台 API 速查

`/api` 前缀，除 `/api/health` 外都可能要求 `X-WebUI-Token`（仅当 `.env` 配了 `WEBUI_TOKEN`）：

- 状态与配置：`GET /status`、`GET|POST /config`
- 人格：`GET|POST /prompts`、`POST /prompts/reset`、`POST /preview`（调试预览）
- 设定书/角色卡：`GET /books`、`POST /books/import`、`PUT /books/entry`、`DELETE /books/{id}`、
  `GET /books/{id}/export`、`POST /cards/import`
- 群：`POST /groups`、`PATCH|DELETE /groups/{id}`、`GET|DELETE /groups/{id}/memory`、
  `GET /group-names`、`PUT /group-names/{id}`
- 测试群聊：`GET|POST /testchat`、`POST /testchat/members`、`DELETE /testchat/members/{uid}`、
  `POST /testchat/messages`、`POST /testchat/reset`
- 试聊（旧接口）：`POST /chat`、`POST /chat/reset`
- 其它：`GET /logs`、`POST /models/sync`、`POST /models/switch`、`GET /emotions/{emotion}`

## 坑（踩过的，别再踩）

1. **换行符不一致**：仓库按 `.gitattributes` 存 LF，但工作区里 `pipeline.py`、`prompts.py`、
   `webui/api.py`、`bot_config.py`、`webui/static/style.css`、`tests/test_webui_api.py` 是 CRLF。
   用「按 LF 精确匹配」的编辑工具改这些文件会**匹配失败**；改用 Python
   `path.read_text(encoding="utf-8").replace("\r\n", "\n")` 改完再按原换行写回，或先统一换行。
   不要为了省事把整文件 LF↔CRLF 翻转（会产生全文件 diff）。
2. **编码**：全部 UTF-8（无 BOM，`pack_release.ps1` 除外）。PowerShell 管道/重定向处理中文容易写坏，
   写文件用编辑工具或 Python。
3. **只允许一条开头 system**：LM Studio 的 Qwen 模板会报
   `System message must be at the beginning`。设定书、纠正提示、时间信息都拼在**尾部 user** 里。
4. **前缀缓存**：常驻前缀里不能放时间戳/随机值，否则每次请求都 miss。易变内容放最后一条 user。
5. **`GLOBAL_CTX` 不是唯一真相**：单源可用 `context` 覆盖；记忆上限按 token 预算算，别只数条数。
6. **测试隔离**：`conftest.py` 把 `SPLIT_*` 钉回默认、把提示词文件指向不存在的路径。
   新测试要自己 `monkeypatch` 掉 `STORE`/`MEMORY_STORE_PATH` 这类落盘路径。
7. **前端布局陷阱**：主区 `.main` 是 flex 纵向，`#view{flex:1 1 auto}`；设置/人格页靠
   `.view-paged` 切成两行网格（内容 + 保存栏）。不要再引入 `:has()` 或依赖「子节点数量」的
   `grid-template-rows`——这两种都在这台机器上失败过。
8. **推理模型**：Qwen3 / DeepSeek-R1 会把 token 花在思考上，需要模型源 `extra_body` 里加
   `{"reasoning_effort": "none"}`；`chat_template_kwargs.enable_thinking=false` 在 LM Studio 下无效。
9. **自检范围**：agent 只跑 `pytest -q` / `ruff check .` / `node --check`，后端改动用 HTTP 接口验证；
   前端界面点按、截图与验收由维护者本人完成——**不要用 computer-use 自检**。交付说明里写清「改了什么、去哪里点」。

## 多 agent 并行协作规范

### 角色与所有权（一人一块，避免同文件对撞）

| 角色 | 拥有（可写） | 只读参考 |
| --- | --- | --- |
| **前端** | `webui/static/*` | `webui/api.py`（看字段）、`tests/test_webui_api.py` |
| **插件后端** | `bot_plugins/ai_chat/**`（除 `testchat.py` 的作者） | `bot_config.py`、`webui/api.py` |
| **WebUI/API** | `webui/api.py`、`webui/config_store.py`、`webui/group_names.py` | 前端文件、插件模块 |
| **测试与文档** | `tests/**`、`README*.md`、`CHANGELOG.md`、`docs/**` | 全部 |

**共享热点文件**（`bot_config.py`、`webui/api.py`、`webui/static/app.js`、`pipeline.py`）：
同一时刻只允许一个 agent 写。开工前在任务卡里声明「我要改 X」，改完提交再交给下一个。

### 任务卡（认领前先写清楚）

```text
目标：<一句话，可验收>
范围：<要改的文件，精确到路径>
接口契约：<新增/修改的请求与响应 JSON、函数签名>
不改：<明确不碰的部分>
验收：<命令 + 手动步骤；例如 pytest -q / curl / 浏览器步骤>
```

没有契约的跨端任务不要开工：**先定 JSON 形状，再并行写前后端**。

### 交接检查（谁交谁负责）

提交前在本地跑完并贴结果：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
node --check webui\static\app.js
```

- 新功能要有测试；纯文案/样式改动至少说明「手动验证步骤」。
- **不要用 computer-use 自检**（点浏览器、截图、按坐标点按钮都不做）：维护者要求界面验收由他本人完成。
  agent 只做三件事——`pytest -q`、`ruff check .`、`node --check`；改后端需要真实请求时用 HTTP 接口验证（curl / python 客户端），
  并在交付说明里写清「改了什么、去哪里点什么」供维护者复查。
- 不留调试代码：探针、`console.log`、临时脚本（`_patch.py` 之类）、被注释掉的旧实现。
- **平时不要在功能提交里改 `README*.md` / `CHANGELOG.md`**：维护者要求把这些留到推送 GitHub 前一次性补齐，功能提交只做代码 + 测试。

### 冲突处理

- 同一个文件被两人先后改：**后提交的人负责重跑全部检查**，冲突以上下文里谁的功能更完整为准，不要机械 `--ours`。
- 接口对不上：以任务卡里的契约为准；契约本身要改，先停下同步，别各自加字段。
- 发现别人的 bug：不要顺手重构对方文件；在任务卡里记一条，交给对应 owner 或写进 `CHANGELOG`。

### 提交约定

- 一次提交只做一件事；信息格式 `feat|fix|docs|test|refactor|chore(范围): 中文简述`。
- **不要 `git push`**：维护者环境（校园网）经常连不上 GitHub，推送由维护者决定；本地提交即可。
- 不提交运行期文件（见「配置与数据」），不提交 `resources/emotions/`（表情包不入库）。
- 文档（README 中英、CHANGELOG、截图）集中到「推送 GitHub」那一刻统一编辑，功能提交不夹带。

## 常见任务配方

**加一个设置项**：`webui/config_store.py` 的 `FIELDS` 加字段 → `bot_config.py` 加默认值 →
（需要重启的标 `restart_required`）→ 前端 `SETTING_GROUPS` 里归组 → 测试 `test_config_store.py`。

**加一个 API 端点**：`webui/api.py` 加 `@router.xxx` + Pydantic 入参 → 前端 `api()` 调用 →
`tests/test_webui_api.py` 用 `client` fixture 覆盖正常/错误分支。

**改提示词默认值**：`prompts.py` 的常量 + `DEFAULTS` 都要改（否则「恢复默认」不生效）→
如果用户已保存 `webui_prompts.json`，他们需要点一次「恢复默认」才看到新值，说明写进 CHANGELOG。

**加一种模型源**：`providers/` 新增实现 + `SUPPORTED_TYPES` 注册 → 前端类型下拉 →
`tests/test_providers.py` 用 `httpx.MockTransport` 测 payload 与错误映射。

**加分条策略**：`pipeline.split_reply()`（注意 `fallback` 参数只给测试群聊）→
`tests/test_pipeline.py` 或 `tests/test_testchat.py` 覆盖边界（空串、超长、无标点）。

## 禁止清单

- 不改 `data/`、`logs/`、`webui_*.json`、`.env`（用户数据与密钥）。
- 不在代码里写死群号 / QQ 号 / 本机路径（默认值要能跑在别人机器上）。
- 不引入构建步骤、前端框架或新运行时依赖；不升级 `nonebot2` 大版本。
- 不把已通过的测试改成「跳过」来过关；不删别人的测试。
- 不在没有验收标准的情况下改 `pipeline.py` 的提示词结构（最容易回归的地方）。

## 效率与验收纪律（维护者要求，2026-12 起强制）

1. **不做界面自检**：不截图、不点按、不用 OCR 找坐标；界面验收由维护者本人完成。
2. **只跑相关测试**：`pytest -q -k "关键字"`；全量 `pytest -q` 只在提交前跑一次。
3. **lint 只查改动**：`ruff check <改动文件>`，不扫全仓库。
4. **改动前 grep + 只读命中几行**，不整文件读。
5. **CRLF 文件用行级 python 脚本改**（`read_bytes().decode()` → 精确块替换 → `write_bytes()`），不反复试锚点。
6. **一轮只做一件事**，不顺手整理无关代码或文档。
7. **交付写三行**：改了哪些文件、怎么验证的、维护者去哪里点什么。

## 自检清单（提交前逐条过）

- [ ] 只改了自己 owner 的文件；共享热点文件没有和别人同时改
- [ ] 已有相关用例全绿；提交前跑过一次全量 `pytest -q`（基线 269，新增用例数写进提交信息）
- [ ] `ruff check <改动文件>` 全绿；改了前端再跑 `node --check webui/static/app.js`
- [ ] 改后端时用 HTTP 接口验证过（不经浏览器）；改前端**不做** computer-use 自检，交付里写清人工验收步骤
- [ ] 没有截图/点按自检留下的临时探针或临时默认值（如临时改过 `state.xxx` 默认值，必须改回）
- [ ] 本次提交**没有**夹带 README / CHANGELOG（文档留到推送 GitHub 前一次性补齐）
- [ ] 没有调试残留；没有提交运行期文件；没有 `git push`
