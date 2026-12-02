/* tomato 控制台前端 —— 单文件、无依赖，状态和渲染都集中在这里。 */
(() => {
  "use strict";

  const WEBUI_TEST = "test-chat";
  const SORTED_TABS = ["overview", "memory"];

  const state = {
    status: null,
    view: "overview", // overview | group | settings | prompts | logs
    groupId: null,
    tab: "overview",
    search: "",
    fields: [],
    config: null,
    dirty: false,
    settingsSection: 0,
    prompts: null,
    promptDirty: false,
    promptSection: 0,
    books: null,
    memory: [],
    memoryGroup: null,
    testchat: null,
    testchatMember: null,
    testchatBusy: false,
    testchatMention: false,
    testchatNote: "",
    mentionItems: [],
    mentionIndex: 0,
    dragDepth: 0,
    logs: [],
    logAuto: true,
    logFile: "app",
    booted: false,
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const clampSection = (value, total) => {
    const index = Number.isFinite(Number(value)) ? Number(value) : 0;
    return Math.min(Math.max(0, Math.trunc(index)), Math.max(0, total - 1));
  };
  const switchSection = (button) => {
    const layout = button.closest(".settings-layout");
    if (!layout) return;
    const target = button.dataset.section ?? button.dataset.promptSection;
    layout.querySelectorAll(".setting-group").forEach((section) => {
      section.classList.toggle("is-active", section.dataset.sectionIndex === String(target));
    });
    layout.querySelectorAll(".settings-index button").forEach((item) => {
      item.classList.toggle("active", item === button);
    });
    const body = layout.querySelector(".settings-body");
    if (body) body.scrollTop = 0;
  };
  const esc = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[ch]));

  const num = (value) => Number(value || 0).toLocaleString("zh-CN");
  const pct = (value) => `${(Number(value || 0) * 100).toFixed(1)}%`;

  function uptime(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    const days = Math.floor(total / 86400);
    const hours = Math.floor((total % 86400) / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    if (days) return `${days} 天 ${hours} 小时`;
    if (hours) return `${hours} 小时 ${minutes} 分`;
    if (minutes) return `${minutes} 分钟`;
    return `${total} 秒`;
  }

  function ago(iso) {
    const then = new Date(iso).getTime();
    if (!Number.isFinite(then)) return iso || "—";
    return uptime((Date.now() - then) / 1000) + "前";
  }

  /* ---------------------------------------------------------------- 网络 */

  function storedToken() {
    try {
      return localStorage.getItem("tomato-token") || "";
    } catch {
      return "";
    }
  }

  function saveToken(token) {
    try {
      if (token) localStorage.setItem("tomato-token", token);
      else localStorage.removeItem("tomato-token");
    } catch {}
  }

  function askToken() {
    return new Promise((resolve) => {
      const dialog = $("#token-dialog");
      const input = $("#token-input");
      const error = $("#token-error");
      input.value = storedToken();
      error.hidden = true;
      dialog.returnValue = "";
      const onClose = () => {
        dialog.removeEventListener("close", onClose);
        const token = dialog.returnValue === "ok" ? input.value.trim() : "";
        if (token) saveToken(token);
        resolve(token);
      };
      dialog.addEventListener("close", onClose);
      dialog.showModal();
      setTimeout(() => input.focus(), 30);
    });
  }

  async function api(path, options = {}, retried = false) {
    const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
    const token = storedToken();
    if (token) headers["X-WebUI-Token"] = token;
    let response;
    try {
      response = await fetch(`/api${path}`, { ...options, headers });
    } catch (err) {
      throw new Error("连不上后台服务，确认程序还在运行喵");
    }
    if (response.status === 403 && !retried) {
      const entered = await askToken();
      if (entered) return api(path, options, true);
    }
    let data = null;
    try {
      data = await response.json();
    } catch {}
    if (!response.ok) {
      const detail = data && (data.detail || data.message);
      const label =
        typeof detail === "string"
          ? detail
          : `请求失败（HTTP ${response.status}）：${(options.method || "GET").toUpperCase()} ${path}`;
      throw new Error(label);
    }
    return data;
  }

  /* ---------------------------------------------------------------- 提示 */

  let toastTimer = 0;
  function toast(message, kind = "") {
    const box = $("#toast");
    box.textContent = message;
    box.className = `toast ${kind}`.trim();
    box.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      box.hidden = true;
    }, kind === "error" ? 4200 : 2600);
  }

  function confirmAction(text, { title = "确认操作", okText = "确认" } = {}) {
    return new Promise((resolve) => {
      const dialog = $("#confirm-dialog");
      $("#confirm-title").textContent = title;
      $("#confirm-text").textContent = text;
      $("#confirm-ok").textContent = okText;
      dialog.returnValue = "";
      const onClose = () => {
        dialog.removeEventListener("close", onClose);
        resolve(dialog.returnValue === "ok");
      };
      dialog.addEventListener("close", onClose);
      dialog.showModal();
    });
  }

  /* ------------------------------------------------------------ 数据加载 */

  async function loadStatus(force = false) {
    try {
      const data = await api("/status");
      if (force) state.dirty = false; // 手动刷新：丢弃设置页未保存的编辑，回到服务端值
      state.status = data;
      state.fields = data.config.fields || [];
      if (!state.config || !state.dirty) state.config = data.config.values;
      const groups = data.groups || [];
      if (state.groupId && state.groupId !== WEBUI_TEST && !groups.some((g) => g.group_id === state.groupId)) {
        state.groupId = null;
        if (state.view === "group") state.view = "overview";
      }
      if (!state.groupId && groups.length) state.groupId = groups[0].group_id;
      const first = !state.booted;
      state.booted = true;
      if (!first && !force && refreshLive()) return true;
      render();
      return true;
    } catch (err) {
      renderOffline(err);
      return false;
    }
  }

  function renderOffline(err) {
    state.booted = false;
    $("#conn-dot").className = "dot error";
    $("#conn-text").textContent = "连接失败";
    toast(err.message || "连接失败", "error");
  }

  function currentGroup() {
    if (!state.status) return null;
    if (state.groupId === WEBUI_TEST) {
      const data = state.testchat;
      return {
        group_id: WEBUI_TEST,
        name: data?.name || "测试群聊",
        enabled: true,
        water_enabled: false,
        water_probability: 0,
        records: (data?.messages || []).length,
        max_records: data?.max_messages || 200,
      };
    }
    return (state.status.groups || []).find((g) => g.group_id === state.groupId) || null;
  }

  /* ---------------------------------------------------------------- 渲染 */

  function render() {
    if (!state.status) return;
    const online = Boolean(state.status.online);
    $("#conn-dot").className = `dot ${online ? "live" : "warn"}`;
    $("#conn-text").textContent = online ? `在线 · ${(state.status.self_ids || []).join(" / ") || "已连接"}` : "离线（等待 QQ 连接）";
    renderSidebar();
    renderHeader();
    renderTabs();
    const skipSettings = state.view === "settings" && state.dirty;
    const skipPrompts = state.view === "prompts" && state.promptDirty;
    const skipChat = state.view === "group" && state.tab === "chat";
    if (!skipSettings && !skipPrompts && !skipChat) renderView();
    if (skipSettings) {
      // 设置页只更新侧栏与标题，避免打断正在编辑的表单
      syncSaveBar();
    }
    if (skipPrompts) syncPromptBar();
  }

  function renderSidebar() {
    const groups = state.status?.groups || [];
    $("#group-count").textContent = groups.length;
    const query = state.search.trim();
    const visible = groups.filter((group) => !query || group.group_id.includes(query));

    const entries = [];
    entries.push(`
      <button type="button" class="group ${state.groupId === WEBUI_TEST && state.view === "group" ? "active" : ""}" data-group="${WEBUI_TEST}">
        <span class="group-avatar">🧪</span>
        <span>
          <span class="group-name">测试群聊</span>
          <span class="group-sub">可模拟多个群员，不经过 QQ</span>
        </span>
      </button>`);

    for (const group of visible) {
      const active = state.view === "group" && state.groupId === group.group_id;
      const dot = group.water_enabled ? "live" : "warn";
      const custom = (group.name || "").trim();
      const label = custom && custom !== group.group_id ? custom : `群 ${group.group_id}`;
      const sub = custom && custom !== group.group_id ? group.group_id : `记忆 ${num(group.records)}/${num(group.max_records)} · 水群 ${pct(group.water_probability)}`;
      entries.push(`
        <button type="button" class="group ${active ? "active" : ""}" data-group="${group.group_id}">
          <span class="group-avatar">${esc(group.group_id.slice(-2))}<span class="dot ${dot}"></span></span>
          <span>
            <span class="group-name">${esc(label)}</span>
            <span class="group-sub">${esc(sub)}</span>
          </span>
        </button>`);
    }

    if (!visible.length && query) {
      entries.push(`<div class="empty" style="grid-column:1/-1;padding:24px 10px">没有匹配的群号</div>`);
    }
    const html = entries.join("");
    if ($("#groups").innerHTML !== html) $("#groups").innerHTML = html;
    $("#footer-model").textContent = state.status.model?.model || "未选择模型";
    $("#footer-model").title = `${state.status.model?.label || ""} · ${state.status.model?.model || ""}`;
  }

  function statusPill(online) {
    return online
      ? `<span class="status-pill ok">在线</span>`
      : `<span class="status-pill bad">离线（等待 QQ 连接）</span>`;
  }

  function renderHeader() {
    const status = state.status;
    const model = status?.model;
    let title = "所有群总览";
    let meta = [];
    let actions = [`<button type="button" data-action="refresh">刷新</button>`];

    if (state.view === "overview") {
      meta = [
        statusPill(status.online),
        `<span>${status.stats.group_count} 个群</span>`,
        `<span>记忆 ${num(status.stats.record_total)} 条</span>`,
        `<span class="mono">${esc(model?.label || "—")} · ${esc(model?.model || "未选择模型")}</span>`,
      ];
    } else if (state.view === "group") {
      const group = currentGroup();
      const test = state.groupId === WEBUI_TEST;
      title = test ? state.testchat?.name || "测试群聊" : group?.name || `群 ${state.groupId}`;
      meta = test
        ? [
            `<span class="status-pill ok">本地模拟</span>`,
            `<span>${num((state.testchat?.members || []).length)} 个成员</span>`,
            `<span>${num((state.testchat?.messages || []).length)} 条消息</span>`,
            `<span class="mono">${esc(model?.model || "—")}</span>`,
          ]
        : [
            group?.enabled ? `<span class="status-pill ok">响应消息</span>` : `<span class="status-pill warn">不响应</span>`,
            group?.water_enabled ? `<span class="status-pill ok">自动聊天</span>` : `<span class="status-pill">自动聊天关闭</span>`,
            `<span>记忆 ${num(group?.records)}/${num(group?.max_records)}</span>`,
            `<span>水群 ${pct(group?.water_probability)}</span>`,
          ];
      actions = test
        ? [
            `<button type="button" data-action="refresh">刷新</button>`,
            `<button type="button" data-action="testchat-reset">重置群聊</button>`,
          ]
        : [
            `<button type="button" data-action="refresh">刷新</button>`,
            `<button type="button" data-action="goto-testchat">去测试群聊</button>`,
          ];
      if (!test) {
        actions.push(`<button type="button" class="danger-text" data-action="remove-group">移除白名单</button>`);
      }
    } else if (state.view === "settings") {
      title = "模型与设置";
      meta = [
        `<span class="mono">${esc(model?.label || "—")}</span>`,
        `<span class="mono">${esc(model?.model || "未选择模型")}</span>`,
        status.restart_required?.length
          ? `<span class="status-pill warn">${state.status.restart_required.length} 项待重启</span>`
          : `<span class="status-pill ok">已生效</span>`,
      ];
      actions = [`<button type="button" data-action="refresh">刷新</button>`];
    } else if (state.view === "prompts") {
      title = "人格与提示词";
      meta = [
        `<span class="status-pill ok">改完立即生效</span>`,
        `<span class="mono">webui_prompts.json</span>`,
      ];
      actions = [`<button type="button" data-action="reload-prompts">重新读取</button>`];
    } else if (state.view === "logs") {
      title = "运行日志";
      meta = [
        statusPill(status.online),
        `<span>启动于 ${esc(status.started_at?.replace("T", " "))}</span>`,
        `<span>已运行 ${uptime(status.uptime_seconds)}</span>`,
      ];
      actions = [
        `<button type="button" data-action="refresh-logs">刷新</button>`,
        `<select id="logs-file" class="ghost" style="height:28px"><option value="app" ${state.logFile === "app" ? "selected" : ""}>业务日志 app.log</option><option value="access" ${state.logFile === "access" ? "selected" : ""}>访问日志 access.log</option></select><label class="hint" style="display:flex;align-items:center;gap:6px"><input type="checkbox" id="logs-auto" ${state.logAuto ? "checked" : ""}> 自动刷新</label>`,
      ];
    }

    const metaHtml = meta.join("");
    const actionsHtml = actions.join("");
    const canRename = state.view === "group" && state.groupId !== WEBUI_TEST;
    const editBtn = $("#title-edit");
    if (editBtn && !$("#title-rename")) editBtn.hidden = !canRename;
    const titleEl = $("#title");
    if (titleEl && titleEl.textContent !== title) titleEl.textContent = title;
    const metaEl = $("#meta");
    if (metaEl && metaEl.innerHTML !== metaHtml) metaEl.innerHTML = metaHtml;
    const actionsEl = $("#actions");
    if (actionsEl && actionsEl.innerHTML !== actionsHtml) actionsEl.innerHTML = actionsHtml;
  }

  function beginRenameGroup() {
    const title = $("#title");
    const current = (currentGroup()?.name || "").trim();
    if (!title || !state.groupId || $("#title-rename")) return;
    const input = document.createElement("input");
    input.id = "title-rename";
    input.className = "title-rename";
    input.maxLength = 40;
    input.placeholder = current || `群 ${state.groupId}`;
    $("#title-edit").hidden = true;
    title.replaceWith(input);
    input.focus();
    let settled = false;
    const restore = (nextTitle) => {
      const heading = document.createElement("h1");
      heading.id = "title";
      heading.textContent = nextTitle;
      input.replaceWith(heading);
      heading.classList.add("title-clickable");
      $("#title-edit").hidden = false;
    };
    const finish = async (commit) => {
      if (settled) return;
      settled = true;
      const value = input.value.trim();
      if (!commit || value === current) {
        restore(current || `群 ${state.groupId}`);
        return;
      }
      restore(value || `群 ${state.groupId}`);
      await renameGroup(value);
    };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        finish(true);
      } else if (event.key === "Escape") {
        event.preventDefault();
        finish(false);
      }
    });
    input.addEventListener("blur", () => finish(true));
  }

  function renderTabs() {
    const tabs = $("#tabs");
    if (state.view !== "group") {
      tabs.hidden = true;
      tabs.innerHTML = "";
      return;
    }
    tabs.hidden = false;
    const test = state.groupId === WEBUI_TEST;
    const order = test ? ["chat", "memory"] : SORTED_TABS;
    const labels = test ? { memory: "记忆", chat: "群聊" } : { overview: "概览", memory: "记忆" };
    tabs.innerHTML = order.map(
      (tab) => `<button type="button" data-tab="${tab}" class="${state.tab === tab ? "active" : ""}">${labels[tab]}</button>`,
    ).join("");
  }

  function renderView() {
    const view = $("#view");
    if (state.view === "overview") view.innerHTML = viewOverview();
    else if (state.view === "group") {
      if (state.tab === "overview") view.innerHTML = viewGroup();
      else if (state.tab === "memory") {
        view.innerHTML = viewMemory();
        loadMemory(state.groupId).then((ok) => {
          if (ok && state.view === "group" && state.tab === "memory") {
            $("#memory-body").innerHTML = memoryBody();
          }
        });
      } else if (state.tab === "chat" && state.groupId === WEBUI_TEST) {
        view.innerHTML = viewTestChat();
        renderTestChat();
      }
    } else if (state.view === "settings") view.innerHTML = viewSettings();
    else if (state.view === "prompts") view.innerHTML = viewPrompts();
    else if (state.view === "logs") {
      view.innerHTML = viewLogs();
      loadLogs();
    }
    // 设置 / 人格页：整块铺满可视区，保存栏固定在最底部
    // 这里同时写内联样式：样式表被浏览器缓存时（旧的没有 .view-paged 规则）也能生效
    const paged = state.view === "settings" || state.view === "prompts";
    view.classList.toggle("view-paged", paged);
    view.style.display = paged ? "grid" : "";
    view.style.gridTemplateRows = paged ? "minmax(0,1fr) auto" : "";
  }

  /* -------------------------------------------------- 增量刷新（不重绘） */

  function liveHtml() {
    if (state.view === "overview") return viewOverview();
    if (state.view === "group" && state.tab === "overview") return viewGroup();
    return null;
  }

  // 只替换内容真的变了的块，其余 DOM 原样保留（选中文字、滚动位置都不动）
  function syncView() {
    const html = liveHtml();
    if (!html) return false;
    const probe = document.createElement("div");
    probe.innerHTML = html;
    const fresh = probe.querySelectorAll("[data-block]");
    if (!fresh.length) return false;
    for (const node of fresh) {
      if (!document.querySelector(`#view [data-block="${node.dataset.block}"]`)) return false;
    }
    for (const node of fresh) {
      const current = document.querySelector(`#view [data-block="${node.dataset.block}"]`);
      if (current.innerHTML !== node.innerHTML) current.innerHTML = node.innerHTML;
    }
    return true;
  }

  // 轮询到达后的刷新：状态页增量、编辑页/试聊/记忆只更新外壳
  function refreshLive() {
    if (!state.booted) return false;
    renderSidebar();
    renderHeader();
    if (state.view === "settings" || state.view === "prompts") return true; // 纯手动刷新
    if (state.view === "overview" || (state.view === "group" && state.tab === "overview")) return syncView();
    return true; // 记忆 / 日志 / 关于：内容由手动刷新或各自的定时器负责
  }

  /* -------------------------------------------------------- 视图：总览 */

  function vitals(status) {
    return `
      <div class="vitals">
        <div class="vital">
          <div class="vital-label">运行状态</div>
          <div class="vital-value ${status.online ? "ok" : "bad"}">${status.online ? "在线" : "离线"}</div>
          <div class="vital-note">${status.online ? `QQ ${status.self_ids.map(esc).join(" / ")}` : "等待 QQ 框架连上反向 WS"}</div>
        </div>
        <div class="vital">
          <div class="vital-label">当前模型</div>
          <div class="vital-value">${esc(status.model?.model || "未选择")}</div>
          <div class="vital-note">${esc(status.model?.label || "—")} · ${esc(status.model?.kind || "—")}</div>
        </div>
        <div class="vital">
          <div class="vital-label">群聊</div>
          <div class="vital-value">${num(status.stats.group_count)}</div>
          <div class="vital-note">${num(status.stats.water_enabled)} 个群在自动聊天</div>
        </div>
        <div class="vital">
          <div class="vital-label">记忆</div>
          <div class="vital-value">${num(status.stats.record_total)}</div>
          <div class="vital-note">每群上限 ${num(status.stats.max_memory)} 条 · 表情包 ${num(status.stats.emotion_total)} 张</div>
        </div>
      </div>`;
  }

  function modelCard(status) {
    const model = status.model;
    const sources = model?.sources || [];
    const models = model?.models || [];
    const modelList = models.length
      ? `${esc(models.slice(0, 3).join(" · "))}${models.length > 3 ? ` 等 ${models.length} 个` : ""}`
      : "点右侧同步";
    return `
      <div class="status-card">
        <h3>当前模型</h3>
        <div class="status-row"><span class="label">模型源</span><span class="value">${esc(model?.label || "—")} <span class="badge">${esc(model?.kind || "—")}</span></span></div>
        <div class="status-row"><span class="label">模型</span><span class="value mono">${esc(model?.model || "未选择")}</span></div>
        <div class="status-row"><span class="label">看图</span><span class="value">${model?.vision ? '<span class="badge ok">支持多模态</span>' : '<span class="badge">纯文本（图片会被忽略）</span>'}</span></div>
        <div class="status-row"><span class="label">可选模型</span><span class="value">${modelList}</span></div>
        <div class="status-row"><span class="label">操作</span><span class="value" style="display:flex;gap:6px;justify-content:flex-end">
          <button type="button" data-action="sync-models" style="font-size:12px;padding:3px 9px">同步模型</button>
          <button type="button" data-action="open-settings" style="font-size:12px;padding:3px 9px">修改源</button>
        </span></div>
        <div class="source-list">
          ${sources
            .map(
              (source) => `
            <div class="source-row">
              <span class="source-name">${esc(source.label)}</span>
              <span class="badge ${source.active ? "accent" : ""}">${source.active ? "使用中" : esc(source.kind)}</span>
              <span class="source-url mono">${esc(source.url)}</span>
              ${source.active ? "" : `<button type="button" data-action="switch-source" data-source="${esc(source.name)}" style="font-size:12px;padding:3px 9px">切换</button>`}
            </div>`,
            )
            .join("")}
        </div>
      </div>`;
  }

  function emotionCard(status) {
    const counts = status.emotions?.counts || {};
    const names = Object.keys(counts);
    return `
      <div class="status-card">
        <h3>表情包 <span class="hint" style="font-weight:400">共 ${num(status.stats.emotion_total)} 张</span></h3>
        <div class="stat-chips chips-left">
          ${names
            .map((name) => `<span>${esc(name)} ${num(counts[name])}</span>`)
            .join("")}
        </div>
        <div class="emotion-mini">
          ${names
            .slice(0, 6)
            .map((name) => `<img src="/api/emotions/${encodeURIComponent(name)}" alt="${esc(name)}" title="${esc(name)}" loading="lazy">`)
            .join("")}
        </div>
      </div>`;
  }

  function viewOverview() {
    const status = state.status;
    const groups = status.groups || [];
    return `
      <div class="page">
        <div class="live-block" data-block="vitals">${vitals(status)}</div>
        <div class="page-title">
          <div><h2>群聊</h2><p>每个群的对话开关、自动聊天概率和记忆都在这里，点开可以细调。</p></div>
        </div>
        <div class="live-block" data-block="groups">
          <div class="overview-grid">
          ${
            groups.length
              ? groups
                  .map(
                    (group) => `
            <article class="overview-card">
              <header>
                <span class="group-avatar">${esc(group.group_id.slice(-2))}</span>
                <h3>群 ${esc(group.group_id)}</h3>
                <span class="badge ${group.enabled ? "ok" : "warn"}">${group.enabled ? "响应中" : "已关闭"}</span>
              </header>
              <dl>
                <dt>记忆</dt><dd>${num(group.records)} / ${num(group.max_records)}</dd>
                <dt>自动聊天</dt><dd>${group.water_enabled ? "开启" : "关闭"}</dd>
                <dt>水群概率</dt><dd>${pct(group.water_probability)}</dd>
              </dl>
              <footer>
                <button type="button" data-group="${group.group_id}">打开</button>
                <button type="button" data-action="toggle-enabled" data-group="${group.group_id}">${group.enabled ? "停止响应" : "开始响应"}</button>
              </footer>
            </article>`,
                  )
                  .join("")
              : `<div class="empty" style="grid-column:1/-1"><strong>还没有添加群</strong>左下角输入群号，或者在 QQ 里发指令加群。</div>`
          }
          </div>
        </div>
        <div class="page-title" style="margin-top:26px">
          <div><h2>模型与表情包</h2><p>当前使用的模型源，以及每个情绪下的表情包数量。</p></div>
        </div>
        <div class="status-sections">
          <div class="live-block" data-block="model">${modelCard(status)}</div>
          <div class="live-block" data-block="emotions">${emotionCard(status)}</div>
        </div>
      </div>`;
  }

  /* -------------------------------------------------------- 视图：单群 */

  function emotionGrid(status) {
    const counts = status.emotions?.counts || {};
    return `
      <div class="page-title" style="margin:22px 0 8px"><div><h2>表情包</h2><p>每种情绪随机抽一张，点一下换一张。</p></div></div>
      <div class="emotion-grid">
        ${Object.entries(counts)
          .map(
            ([name, count]) => `
          <button type="button" class="emotion" data-action="reload-emotion" data-emotion="${esc(name)}" title="换一张 ${esc(name)}">
            <img src="/api/emotions/${encodeURIComponent(name)}" alt="${esc(name)}" loading="lazy">
            <em>${num(count)}</em>
            <span>${esc(name)}</span>
          </button>`,
          )
          .join("")}
      </div>`;
  }

  function agoMs(ms) {
    const then = Number(ms);
    if (!Number.isFinite(then) || then <= 0) return "—";
    return uptime((Date.now() - then) / 1000) + "前";
  }

  function clockOf(ms) {
    const then = Number(ms);
    if (!Number.isFinite(then) || then <= 0) return "";
    const date = new Date(then);
    const pad = (value) => String(value).padStart(2, "0");
    return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function viewGroup() {
    const status = state.status;
    const group = currentGroup();
    const records = group?.records ?? 0;
    const maxRecords = group?.max_records || status.stats.max_memory;
    const tokens = group?.tokens ?? 0;
    const budget = group?.token_budget || 0;
    const recent = group?.recent || [];
    const memoryPct = maxRecords ? Math.min(100, Math.round((records / maxRecords) * 100)) : 0;
    const tokenPct = budget ? Math.min(100, Math.round((tokens / budget) * 100)) : 0;
    const roleLabel = { user: "用户", assistant: "tomato", system: "系统" };
    const roleKind = { user: "", assistant: "bot", system: "system" };
    const lastAt = group?.last_at ? `${agoMs(group.last_at)}更新` : "暂无记录";

    return `
      <div class="page">
        <div class="live-block" data-block="cards">
          <div class="status-sections">
            <div class="status-card">
              <h3>对话设置</h3>
              <div class="status-row">
                <span class="label">响应消息</span>
                <span class="value"><label class="switch"><input type="checkbox" data-action="toggle-enabled" ${group?.enabled ? "checked" : ""}><span></span></label></span>
              </div>
              <div class="status-row">
                <span class="label">自动聊天（水群）</span>
                <span class="value"><label class="switch"><input type="checkbox" data-action="toggle-water" ${group?.water_enabled ? "checked" : ""}><span></span></label></span>
              </div>
              <div class="status-row">
                <span class="label">水群概率</span>
                <span class="value slider">
                  <input type="range" min="0" max="1" step="0.01" value="${group?.water_probability ?? 0}" data-action="water-slider">
                  <output data-water-out>${pct(group?.water_probability)}</output>
                </span>
              </div>
              <div class="status-row">
                <span class="label">操作</span>
                <span class="value" style="display:flex;gap:6px;justify-content:flex-end">
                  <button type="button" data-action="clear-memory" style="font-size:12px;padding:3px 9px">清空记忆</button>
                  <button type="button" class="danger-text" data-action="remove-group" style="font-size:12px;padding:3px 9px">移出白名单</button>
                </span>
              </div>
            </div>

            <div class="status-card">
              <h3>记忆 <span class="hint">${esc(lastAt)}</span></h3>
              <div class="meter" title="条数占用 ${memoryPct}%"><span style="width:${memoryPct}%"></span></div>
              <div class="status-row"><span class="label">条数</span><span class="value">${num(records)} / ${num(maxRecords)}</span></div>
              <div class="status-row"><span class="label">预估占用</span><span class="value">${num(tokens)} / ${num(budget)} token</span></div>
              <div class="meter soft" title="token 预算 ${tokenPct}%"><span style="width:${tokenPct}%"></span></div>
              <div class="recent-list">
                ${
                  recent.length
                    ? recent
                        .map(
                          (item) => `<div class="recent-item ${roleKind[item.role] || ""}">
                    <span class="recent-role">${esc(item.header || roleLabel[item.role] || item.role)}</span>
                    <span class="recent-text">${esc(item.text || "（空）")}</span>
                    <span class="recent-at">${clockOf(item.at)}</span>
                  </div>`,
                        )
                        .join("")
                    : '<div class="empty small">还没有记忆。群里聊一句，或去测试群聊演练一下。</div>'
                }
              </div>
              <div class="recent-foot">
                <button type="button" data-tab="memory" class="link">查看全部记忆 →</button>
              </div>
            </div>

            <div class="status-card">
              <h3>情绪分布</h3>
              <div class="status-row"><span class="label">已有表情</span><span class="value stat-chips">${Object.entries(status.emotions?.counts || {})
                .slice(0, 8)
                .map(([emotion, count]) => `<span>${esc(emotion)} ${num(count)}</span>`)
                .join("")}</span></div>
            </div>
          </div>
        </div>
        <div class="live-block" data-block="emotion-grid">${emotionGrid(status)}</div>
      </div>`;
  }

  /* -------------------------------------------------------- 视图：记忆 */

  function memoryBody() {
    if (state.memoryGroup !== state.groupId) {
      return `<div class="empty">正在读取记忆…</div>`;
    }
    if (!state.memory.length) {
      return `<div class="empty"><strong>还没有记忆</strong>群里聊几句，或者去试聊页说句话，记忆会出现在这里。</div>`;
    }
    return state.memory
      .map((record) => {
        const role = record.role === "assistant" ? "tomato" : record.role === "system" ? "系统" : "用户";
        const kind = record.role === "system" ? "system" : record.role === "assistant" ? "bot" : "";
        const mark = record.mark && record.mark !== "default" ? `<span class="badge warn">${esc(record.mark)}</span>` : "";
        return `
          <div class="memory-item ${kind}">
            <header><strong>${role}</strong>${mark}<span class="spacer"></span><span>${num(record.chars)} 字</span></header>
            <div class="memory-text">${esc(record.content)}</div>
          </div>`;
      })
      .join("");
  }

  function viewMemory() {
    return `
      <div class="page-bar">
        <span class="hint">记忆按条裁剪，system 记录会一直保留。</span>
        <span class="spacer"></span>
        <button type="button" data-action="reload-memory">刷新</button>
        <button type="button" class="danger-text" data-action="clear-memory">清空记忆</button>
      </div>
      <div class="page">
        <div id="memory-body" class="memory-list">${state.memoryGroup === state.groupId ? memoryBody() : '<div class="empty">正在读取记忆…</div>'}</div>
      </div>`;
  }

  async function loadMemory(groupId) {
    if (!groupId) return false;
    try {
      const data = await api(`/groups/${encodeURIComponent(groupId)}/memory`);
      if (state.groupId !== groupId) return false;
      state.memory = data.records || [];
      state.memoryGroup = groupId;
      return true;
    } catch (err) {
      toast(err.message, "error");
      return false;
    }
  }

  /* ------------------------------------------------------ 视图：测试群聊 */

  function testchatMembers() {
    return (state.testchat?.members || []).slice();
  }

  function currentMember() {
    const members = testchatMembers();
    return members.find((item) => item.user_id === state.testchatMember) || members[0] || null;
  }

  function testchatMemberList() {
    const members = testchatMembers();
    if (!members.length) return `<p class="hint">还没有成员，先在下面加一个。</p>`;
    return members
      .map(
        (member) => `
        <div class="member-row">
          <span class="avatar">${esc(String(member.name || "?").slice(0, 1))}</span>
          <span class="member-info">
            <strong>${esc(member.name)}</strong>
            <span class="mono hint">${member.user_id}</span>
          </span>
          <button type="button" class="ghost danger-text" data-action="testchat-remove-member" data-user-id="${member.user_id}">删除</button>
        </div>`,
      )
      .join("");
  }

  function testchatMentionHint() {
    return state.testchatMention
      ? "这条会 @ 机器人，按回复策略决定回不回。"
      : "没有 @ 时按水群概率随机，和真实群聊一致。";
  }

  function mentionCandidates() {
    const data = state.testchat || {};
    const botName = (state.config && state.config.AI_NAME) || "tomato";
    const bots = [{ name: botName, user_id: null, isBot: true }];
    return bots.concat((data.members || []).map((item) => ({ name: item.name, user_id: item.user_id, isBot: false })));
  }

  function mentionContext() {
    const input = $("#testchat-text");
    if (!input) return null;
    const caret = input.selectionStart ?? 0;
    const match = /@([^\s@]*)$/.exec(input.value.slice(0, caret));
    if (!match) return null;
    return { start: caret - match[0].length, end: caret, query: match[1].toLowerCase() };
  }

  function renderMentionPop() {
    const pop = $("#mention-pop");
    const input = $("#testchat-text");
    if (!pop || !input) return;
    const ctx = mentionContext();
    const items = ctx
      ? mentionCandidates().filter((item) => item.name.toLowerCase().includes(ctx.query))
      : [];
    if (!ctx || !items.length) {
      pop.hidden = true;
      pop.innerHTML = "";
      state.mentionItems = [];
      state.mentionIndex = 0;
      return;
    }
    state.mentionItems = items;
    state.mentionIndex = Math.min(state.mentionIndex || 0, items.length - 1);
    pop.innerHTML = items
      .map(
        (item, index) =>
          `<button type="button" class="mention-item${index === state.mentionIndex ? " active" : ""}" data-action="testchat-pick" data-index="${index}">
            <span class="mention-name">${esc(item.name)}</span>
            <span class="mention-meta">${item.isBot ? "机器人" : item.user_id}</span>
          </button>`,
      )
      .join("");
    pop.hidden = false;
  }

  function pickMention(index) {
    const items = state.mentionItems || [];
    const item = items[index];
    const input = $("#testchat-text");
    const ctx = mentionContext();
    if (!item || !input || !ctx) return;
    const inserted = `@${item.name} `;
    input.value = input.value.slice(0, ctx.start) + inserted + input.value.slice(ctx.end);
    const caret = ctx.start + inserted.length;
    input.setSelectionRange(caret, caret);
    state.testchatMention = Boolean(item.isBot);
    const hint = $("#testchat-mention-hint");
    if (hint) hint.textContent = testchatMentionHint();
    const pop = $("#mention-pop");
    if (pop) {
      pop.hidden = true;
      pop.innerHTML = "";
    }
    input.focus();
  }

  function viewTestChat() {
    const data = state.testchat || { name: "测试群聊", members: [], messages: [] };
    const member = currentMember();
    const options = (data.members || [])
      .map(
        (item) =>
          `<option value="${item.user_id}" ${member && item.user_id === member.user_id ? "selected" : ""}>${esc(item.name)}（${item.user_id}）</option>`,
      )
      .join("");
    return `
      <div class="chat-layout">
        <div class="chat-column">
          <div id="testchat-scroll" class="chat" role="log" aria-live="polite"></div>
          <form id="test-composer" class="composer" autocomplete="off">
            <div id="mention-pop" class="mention-pop" hidden></div>
            <div class="composer-bottom" style="margin-bottom:8px">
              <span class="hint">以
                <select id="testchat-member" ${options ? "" : "disabled"}>${options || ""}</select>
                的身份发言
              </span>
              <span class="composer-actions"><span class="hint">输入 @ 选择要 @ 的人</span></span>
            </div>
            <textarea id="testchat-text" rows="2" maxlength="500" placeholder="说点什么…（输入 @ 选择对象，Enter 发送，Shift+Enter 换行）" aria-label="测试群聊内容"></textarea>
            <div class="composer-bottom">
              <span id="testchat-mention-hint" class="hint">${testchatMentionHint()}</span>
              <span class="composer-actions"><button class="primary" type="submit">发送</button></span>
            </div>
            <div id="testchat-result" class="composer-result"></div>
          </form>
        </div>
        <aside class="inspector">
          <h3>模拟成员</h3>
          <div id="testchat-members">${testchatMemberList()}</div>
          <form id="testchat-add-form" class="inline-form" autocomplete="off">
            <input id="testchat-new-name" maxlength="20" placeholder="新成员名字">
            <button class="ghost" type="submit">加成员</button>
          </form>
          <p class="hint">QQ 号随机生成且互不重复，只用来区分说话人。</p>
          <h3 style="margin-top:18px">回复设置</h3>
          <div class="inline-form">
            <label class="toggle-row">
              <input type="checkbox" id="testchat-water" ${data.water_enabled ? "checked" : ""}>
              <span>没被 @ 时也允许水群</span>
            </label>
          </div>
          <div class="inline-form">
            <input id="testchat-prob" type="number" min="0" max="100" step="1" value="${Math.round((data.water_probability ?? 0.03) * 100)}" ${data.water_enabled ? "" : "disabled"}>
            <span class="hint">% 水群概率</span>
          </div>
          <p class="hint">在输入框里打 @ 会列出成员，选中谁是机器人就按 @ 处理；没 @ 时按这里的概率随机决定回不回，和真实群聊同一套判定。</p>
          <h3 style="margin-top:18px">群名</h3>
          <div class="inline-form">
            <input id="testchat-name" maxlength="40" value="${esc(data.name || "")}">
            <button type="button" class="ghost" data-action="testchat-rename">改名</button>
          </div>
          <p class="hint" style="margin-top:14px">这里的对话不会发到 QQ，也不影响任何真实群；「重置群聊」会清空消息和记忆。</p>
        </aside>
      </div>`;
  }

  function testchatBubble(message) {
    const bot = message.role === "bot";
    const name = bot ? "tomato" : message.name || "成员";
    const qq = bot ? "" : `<span class="mono hint">${message.user_id}</span>`;
    const time = message.ts
      ? new Date(message.ts).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })
      : "";
    return `
      <div class="msg ${bot ? "bot" : "sent"}">
        <span class="avatar">${bot ? "🍅" : esc(String(name).slice(0, 1))}</span>
        <div class="msg-body">
          <div class="msg-head"><strong>${esc(name)}</strong>${qq}<span>${time}</span></div>
          <div class="bubble">${esc(message.text)}</div>
        </div>
      </div>`;
  }

  function renderTestChat() {
    const box = $("#testchat-scroll");
    if (!box) return;
    const messages = state.testchat?.messages || [];
    box.innerHTML = messages.length
      ? messages.map(testchatBubble).join("")
      : `<div class="empty"><strong>测试群聊</strong>右边加几个成员，选一个身份说句话试试。<br>回复会按真实提示词生成，并按句自动分条。</div>`;
    const members = $("#testchat-members");
    if (members) members.innerHTML = testchatMemberList();
    box.scrollTop = box.scrollHeight;
  }

  async function loadTestChat() {
    try {
      state.testchat = await api("/testchat");
      const members = testchatMembers();
      if (!members.some((item) => item.user_id === state.testchatMember)) {
        state.testchatMember = members.length ? members[0].user_id : null;
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function sendTestChat(text) {
    if (state.testchatBusy) return;
    const member = currentMember();
    if (!member) {
      toast("先加一个成员再发言", "error");
      return;
    }
    const clean = String(text || "").trim();
    if (!clean) return;
    state.testchatBusy = true;
    const result = $("#testchat-result");
    if (result) {
      result.textContent = `${member.name} 说完，tomato 正在想…`;
      result.classList.remove("error");
    }
    try {
      const payload = await api("/testchat/messages", {
        method: "POST",
        body: JSON.stringify({ user_id: member.user_id, text: clean, mention: state.testchatMention }),
      });
      state.testchat = payload;
      state.testchatMention = false;
      if (result) {
        result.textContent = payload.replied === false ? `没回复：${payload.reason}` : "";
        result.classList.toggle("error", false);
      }
    } catch (err) {
      if (result) {
        result.textContent = err.message;
        result.classList.add("error");
      }
    } finally {
      state.testchatBusy = false;
      renderTestChat();
      renderHeader();
      const mentionHint = $("#testchat-mention-hint");
      if (mentionHint) mentionHint.textContent = testchatMentionHint();
      const input = $("#testchat-text");
      if (input) input.focus();
    }
  }

  async function updateTestChatSettings(patch) {
    try {
      state.testchat = await api("/testchat", {
        method: "POST",
        body: JSON.stringify({ name: state.testchat?.name || "", ...patch }),
      });
      renderView();
      renderTestChat();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function addTestChatMember(name) {
    const clean = String(name || "").trim();
    if (!clean) return;
    try {
      state.testchat = await api("/testchat/members", { method: "POST", body: JSON.stringify({ name: clean }) });
      const added = state.testchat.member;
      if (added) state.testchatMember = added.user_id;
      toast(`已加成员 ${clean}（${added?.user_id ?? ""}）`, "ok");
      render();
      renderView();
      renderTestChat();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function removeTestChatMember(userId) {
    const member = testchatMembers().find((item) => item.user_id === userId);
    if (!(await confirmAction(`删掉成员「${member?.name || userId}」？聊天记录不会跟着删。`, { okText: "删除" }))) return;
    try {
      state.testchat = await api(`/testchat/members/${userId}`, { method: "DELETE" });
      if (state.testchatMember === userId) state.testchatMember = testchatMembers()[0]?.user_id || null;
      render();
      renderView();
      renderTestChat();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function renameTestChat() {
    const input = $("#testchat-name");
    const name = input ? input.value.trim() : "";
    try {
      state.testchat = await api("/testchat", { method: "POST", body: JSON.stringify({ name }) });
      renderHeader();
      toast("群名已更新", "ok");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function resetTestChat() {
    if (!(await confirmAction("清空测试群聊的消息和记忆？成员会保留。", { okText: "清空" }))) return;
    try {
      state.testchat = await api("/testchat/reset", { method: "POST" });
      state.memory = [];
      toast("测试群聊已清空", "ok");
      renderView();
      renderTestChat();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  /* -------------------------------------------------------- 视图：设置 */

  const SETTING_GROUPS = [
    { title: "基本", keys: ["VISION_ENABLED", "VISION_MAX_IMAGES", "VISION_MAX_BYTES", "SPLIT_PATTERN", "SPLIT_MAX_CHARS", "SPLIT_DELAY_BASE", "SPLIT_DELAY_PER_CHAR", "SPLIT_DELAY_JITTER"], desc: "看不看图片，以及把长回复切成多条气泡的规则（AI 名字在「人格与提示词」里改，群白名单在「白名单」里）。" },
    { title: "白名单", keys: ["ALLOW_GROUPS", "BOT_ACCOUNTS"], desc: "机器人只在白名单群里说话；被标记成 bot 的账号按各自策略写记忆、决定要不要回应。" },
    { title: "模型", keys: ["MODELS", "DEFAULT_SOURCE", "DEFAULT_MODEL_INDEX"], desc: "ollama 和 OpenAI 兼容（LM Studio / DeepSeek / OneAPI）都可以。" },
    { title: "生成参数", keys: ["GLOBAL_CTX", "PREDICT", "TEMPERATURE", "TOP_K", "TOP_P", "REPEAT_PENALTY", "REQUEST_TIMEOUT"], desc: "决定回复的长度和风格，改完立刻生效。" },
    { title: "行为概率", keys: ["DEFAULT_WATER_PROBABILITY", "SEND_IMAGE_PROBABILITY", "REPLY_PROBABILITY", "NORMAL_USER_MAX_WATER_PROBABILITY", "PENDING_DEBOUNCE", "PENDING_TTL", "MERGE_MAX_LEN", "RESP_LEN_LIMIT"], desc: "水群、发图、引用回复和合并消息的规则。" },
    { title: "决策层", keys: ["DECISION_MAX_WINDOW", "DECISION_MAX_AGE", "DECISION_MAX_GAP", "DECISION_MEDIA_BIND_GAP", "DECISION_COLD_AFTER", "DECISION_BOT_COOLDOWN", "DECISION_PASTE_FLOOD_CHARS", "DECISION_P_BASE_MONOLOGUE", "DECISION_P_BASE_DISCUSSION", "DECISION_P_BASE_DISCUSSION_AFTER_SPEAK", "DECISION_P_BASE_CROWDED", "DECISION_INTEREST_HIT_BONUS", "DECISION_INTEREST_BONUS_MAX", "DECISION_COOLDOWN_PENALTY_MAX", "DECISION_FREQ_FREE_COUNT", "DECISION_FREQ_PENALTY_STEP", "DECISION_FREQ_PENALTY_MAX", "DECISION_SPEED_PENALTY_THRESHOLD", "DECISION_SPEED_PENALTY_STEP", "DECISION_SPEED_PENALTY_MAX", "DECISION_P_MIN", "DECISION_P_MAX"], desc: "要不要接话由决策层决定：活跃窗口、断层、冷群破冰，以及陈述/谈论/混战三种状态的基础意愿与各种惩罚。" },
    { title: "记忆", keys: ["MAX_MEMORY", "MEMORY_TOKEN_BUDGET", "MEMORY_PERSIST_ENABLED"], desc: "每个群保留多少条上下文、最多占多少 token；开启持久化后重启不再失忆。" },
  ];

  const BOT_MEMORY_OPTIONS = [
    ["ignore", "完全忽略"],
    ["placeholder", "占位符代替"],
    ["full", "完整记忆"],
  ];

  const BOT_REPLY_OPTIONS = [
    ["ignore", "完全忽略"],
    ["mention", "仅 @"],
    ["mention_low", "仅 @，且降低回复意愿"],
    ["normal", "常规策略"],
  ];

  const BOT_DEFAULT_RULE = { memory: "full", reply: "normal" };

  function optionsHtml(options, current) {
    return options
      .map(([value, label]) => `<option value="${value}" ${value === current ? "selected" : ""}>${label}</option>`)
      .join("");
  }

  function optionLabel(options, value) {
    const hit = options.find(([key]) => key === value);
    return hit ? hit[1] : value;
  }

  function botRule(raw) {
    if (typeof raw === "string") return { ...BOT_DEFAULT_RULE, memory: raw };
    const rule = raw && typeof raw === "object" ? raw : {};
    return {
      memory: String(rule.memory || BOT_DEFAULT_RULE.memory),
      reply: String(rule.reply || BOT_DEFAULT_RULE.reply),
    };
  }

  function botmarkRowHtml(qq, rule) {
    const summary = `记忆：${optionLabel(BOT_MEMORY_OPTIONS, rule.memory)} · 回复：${optionLabel(BOT_REPLY_OPTIONS, rule.reply)}`;
    return `<span class="mono">${esc(qq)}</span>
      <span class="botmark-summary">${esc(summary)}</span>
      <span class="spacer"></span>
      <button type="button" class="ghost small" data-action="edit-botmark" data-qq="${esc(qq)}">编辑</button>
      <button type="button" class="danger-text" data-action="remove-botmark">删除</button>`;
  }

  function botmarksEditor(marks) {
    const rows = Object.entries(marks)
      .map(([qq, raw]) => {
        const rule = botRule(raw);
        return `
        <div class="botmark-row" data-qq="${esc(qq)}" data-memory="${esc(rule.memory)}" data-reply="${esc(rule.reply)}">
          ${botmarkRowHtml(qq, rule)}
        </div>`;
      })
      .join("");
    return `<div class="botmarks-editor" id="botmarks-editor">
      <div class="botmark-head">
        <button type="button" class="primary small" data-action="add-botmark">添加 bot 账号</button>
      </div>
      <div class="botmark-list">${rows || '<div class="empty small">还没有标记任何 bot 账号。</div>'}</div>
    </div>`;
  }

  function openBotmarkDialog(qq, rule) {
    const dialog = $("#botmark-dialog");
    if (!dialog) return;
    const qqInput = $("#botmark-qq");
    const memorySelect = $("#botmark-memory");
    const replySelect = $("#botmark-reply");
    const errorBox = $("#botmark-error");
    const title = $("#botmark-title");
    const editing = Boolean(qq);
    memorySelect.innerHTML = optionsHtml(BOT_MEMORY_OPTIONS, (rule || BOT_DEFAULT_RULE).memory);
    replySelect.innerHTML = optionsHtml(BOT_REPLY_OPTIONS, (rule || BOT_DEFAULT_RULE).reply);
    qqInput.value = qq || "";
    qqInput.disabled = editing;
    title.textContent = editing ? `编辑 bot ${qq}` : "添加 bot 账号";
    if (errorBox) {
      errorBox.hidden = true;
      errorBox.textContent = "";
    }
    dialog.returnValue = "";
    dialog.showModal();
    if (!editing) qqInput.focus();
    dialog.addEventListener(
      "close",
      () => {
        if (dialog.returnValue !== "ok") return;
        const rawQq = (qqInput.value || "").trim();
        if (!/^\d{3,12}$/.test(rawQq)) {
          toast("QQ 号应为 3-12 位数字", "error");
          return;
        }
        const next = { memory: memorySelect.value, reply: replySelect.value };
        upsertBotmarkRow(rawQq, next, { replace: editing });
        if (!editing) qqInput.value = "";
      },
      { once: true },
    );
  }

  function upsertBotmarkRow(qq, rule, { replace = false } = {}) {
    const editor = $("#botmarks-editor");
    if (!editor) return;
    const existing = editor.querySelector(`.botmark-row[data-qq="${qq}"]`);
    if (existing && !replace) {
      toast("这个 QQ 已经标记过了，直接编辑那一行就行", "error");
      return;
    }
    const holder = editor.querySelector(".empty");
    if (holder) holder.remove();
    const row = existing || document.createElement("div");
    row.className = "botmark-row";
    row.dataset.qq = qq;
    row.dataset.memory = rule.memory;
    row.dataset.reply = rule.reply;
    row.innerHTML = botmarkRowHtml(qq, rule);
    if (!existing) editor.querySelector(".botmark-list").appendChild(row);
    markDirty();
  }

  function fieldByKey(key) {
    return state.fields.find((field) => field.key === key) || { key, label: key, kind: "str" };
  }

  function control(field, value) {
    const key = esc(field.key);
    if (field.kind === "groups") {
      const groups = (value || []).map(
        (group) => `<span class="tag" data-group="${esc(group)}">${esc(group)}<button type="button" data-action="remove-chip" aria-label="移除 ${esc(group)}">×</button></span>`,
      );
      return `<div class="groups-editor" id="groups-editor">${groups.join("")}<input id="group-chip-input" maxlength="12" inputmode="numeric" placeholder="群号 + 回车"></div>`;
    }
    if (field.kind === "botmarks") {
      return botmarksEditor(value || {});
    }
    if (field.kind === "source") {
      const models = modelDraft();
      const names = Object.keys(models);
      return `<select data-key="${key}">${names
        .map((name) => `<option value="${esc(name)}" ${name === value ? "selected" : ""}>${esc(name)}（${esc(models[name]?.label || name)}）</option>`)
        .join("")}</select>`;
    }
    if (field.kind === "models") return modelsEditor();
    if (field.kind === "bool") {
      return `<label class="switch"><input type="checkbox" data-key="${key}" ${value ? "checked" : ""}><span></span></label>`;
    }
    if (field.kind === "prob") {
      const v = Number(value) || 0;
      return `<div class="slider">
        <input type="range" min="0" max="1" step="0.01" value="${v}" data-key="${key}" data-prob>
        <output data-prob-out>${pct(v)}</output>
      </div>`;
    }
    if (field.kind === "int" || field.kind === "float") {
      const step = field.step ?? (field.kind === "int" ? 1 : 0.01);
      return `<input type="number" data-key="${key}" value="${Number(value) || 0}" min="${field.min ?? ""}" max="${field.max ?? ""}" step="${step}">`;
    }
    return `<input type="text" data-key="${key}" value="${esc(value ?? "")}">`;
  }

  function visionText(vision) {
    if (vision === true) return "*";
    if (vision === false) return "off";
    if (Array.isArray(vision)) return vision.join("\n");
    return vision ? String(vision) : "";
  }

  function parseVision(raw) {
    const text = String(raw || "").trim();
    if (!text) return null;
    const lower = text.toLowerCase();
    if (["*", "all", "true", "yes", "on"].includes(lower)) return true;
    if (["false", "no", "off", "none"].includes(lower)) return false;
    return text
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
  }

  function modelDraft() {
    if (!state.modelsDraft) {
      state.modelsDraft = JSON.parse(JSON.stringify(state.config?.MODELS || {}));
    }
    return state.modelsDraft;
  }

  function modelSummary(name, spec) {
    const count = Array.isArray(spec.model) ? spec.model.length : 0;
    const kind = spec.type === "openai" ? "OpenAI 兼容" : "ollama";
    return `${spec.label || name} · ${kind} · ${spec.url || "未填地址"} · ${count} 个模型`;
  }

  function modelRowHtml(name, spec) {
    return `<span class="mono">${esc(name)}</span>
      <span class="botmark-summary">${esc(modelSummary(name, spec))}</span>
      <span class="spacer"></span>
      <button type="button" class="ghost small" data-action="model-edit" data-source="${esc(name)}">编辑</button>
      <button type="button" class="danger-text" data-action="model-remove" data-source="${esc(name)}">删除</button>`;
  }

  function modelsEditor() {
    const models = modelDraft();
    const rows = Object.entries(models)
      .map(([name, spec]) => `<div class="botmark-row" data-source="${esc(name)}">${modelRowHtml(name, spec)}</div>`)
      .join("");
    return `<div class="botmarks-editor" id="models-editor">
      <div class="botmark-head">
        <button type="button" class="primary small" data-action="model-add">添加模型源</button>
      </div>
      <div class="botmark-list">${rows || '<div class="empty small">还没有模型源，先添加一个。</div>'}</div>
    </div>`;
  }

  function renderModelsList() {
    const list = $("#models-editor .botmark-list");
    if (!list) return;
    const models = modelDraft();
    const rows = Object.entries(models)
      .map(([name, spec]) => `<div class="botmark-row" data-source="${esc(name)}">${modelRowHtml(name, spec)}</div>`)
      .join("");
    list.innerHTML = rows || '<div class="empty small">还没有模型源，先添加一个。</div>';
    refreshSourceSelect();
  }

  function refreshSourceSelect() {
    const el = $('[data-key="DEFAULT_SOURCE"]');
    if (!el) return;
    const models = modelDraft();
    const names = Object.keys(models);
    const current = el.value || state.config?.DEFAULT_SOURCE || "";
    el.innerHTML = names
      .map((name) => `<option value="${esc(name)}">${esc(name)}（${esc(models[name]?.label || name)}）</option>`)
      .join("");
    if (names.includes(current)) el.value = current;
    else if (names.length) el.value = names[0];
    if (el.value) state.config.DEFAULT_SOURCE = el.value;
  }

  function openModelDialog(name) {
    const dialog = $("#model-dialog");
    if (!dialog) return;
    const models = modelDraft();
    const editing = Boolean(name);
    const spec = editing && models[name] ? models[name] : { label: "", type: "ollama", url: "", model: [] };
    $("#model-title").textContent = editing ? `编辑模型源 ${name}` : "添加模型源";
    const nameInput = $("#model-name");
    nameInput.value = name || "";
    nameInput.disabled = editing;
    $("#model-label").value = spec.label || "";
    $("#model-type").value = spec.type === "openai" ? "openai" : "ollama";
    $("#model-url").value = spec.url || "";
    $("#model-key").value = spec.api_key || "";
    $("#model-list").value = (spec.model || []).join("\n");
    $("#model-vision").value = visionText(spec.vision);
    $("#model-extra").value = spec.extra_body ? JSON.stringify(spec.extra_body, null, 2) : "";
    const err = $("#model-error");
    if (err) {
      err.hidden = true;
      err.textContent = "";
    }
    dialog.returnValue = "";
    dialog.showModal();
    if (!editing) nameInput.focus();
    dialog.addEventListener(
      "close",
      () => {
        if (dialog.returnValue !== "ok") return;
        saveModelDialog(name);
      },
      { once: true },
    );
  }

  function saveModelDialog(previous) {
    const draft = modelDraft();
    const name = ($("#model-name").value || "").trim();
    const err = $("#model-error");
    const fail = (message) => {
      if (err) {
        err.textContent = message;
        err.hidden = false;
      }
      toast(message, "error");
    };
    if (!/^[A-Za-z0-9_.-]{1,32}$/.test(name)) return fail("源名称只能用字母、数字、下划线、点或短横线（1-32 位）");
    if (!previous && draft[name]) return fail(`已经有一个叫 ${name} 的模型源了`);
    const url = ($("#model-url").value || "").trim();
    if (!url) return fail("地址不能为空");
    const spec = {
      label: ($("#model-label").value || "").trim() || name,
      type: $("#model-type").value === "openai" ? "openai" : "ollama",
      url,
      model: ($("#model-list").value || "")
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean),
    };
    const apiKey = ($("#model-key").value || "").trim();
    if (apiKey) spec.api_key = apiKey;
    const vision = parseVision($("#model-vision").value);
    if (vision !== null) spec.vision = vision;
    const rawExtra = ($("#model-extra").value || "").trim();
    if (rawExtra) {
      try {
        spec.extra_body = JSON.parse(rawExtra);
      } catch {
        return fail("extra_body 不是合法 JSON");
      }
    }
    if (previous && previous !== name) delete draft[previous];
    draft[name] = spec;
    renderModelsList();
    markDirty();
    toast(previous ? `已更新模型源 ${name}` : `已添加模型源 ${name}`, "ok");
  }

  async function discoverModels() {
    const type = $("#model-type").value;
    const url = ($("#model-url").value || "").trim();
    if (!url) {
      toast("先填地址再拉取", "error");
      return;
    }
    const button = $("#model-discover");
    const old = button ? button.textContent : "";
    if (button) {
      button.disabled = true;
      button.textContent = "拉取中…";
    }
    try {
      const data = await api("/models/discover", {
        method: "POST",
        body: JSON.stringify({ type, url, api_key: $("#model-key").value || undefined }),
      });
      const models = data.models || [];
      $("#model-list").value = models.join("\n");
      toast(models.length ? `拉到 ${models.length} 个模型` : "这个源没有返回模型", models.length ? "ok" : "error");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      if (button) {
        button.disabled = false;
        button.textContent = old;
      }
    }
  }

  function viewSettings() {
    const values = state.config || {};
    const active = clampSection(state.settingsSection, SETTING_GROUPS.length);
    const index = SETTING_GROUPS.map(
      (group, index) => `<button type="button" data-section="${index}" class="${index === active ? "active" : ""}">${esc(group.title)}</button>`,
    ).join("");
    const body = SETTING_GROUPS.map(
      (group, index) => `
      <section class="setting-group${index === active ? " is-active" : ""}" id="setting-group-${index}" data-section-index="${index}">
        <h3>${esc(group.title)}</h3>
        <p>${esc(group.desc)}</p>
        ${group.keys
          .map((key) => {
            const field = fieldByKey(key);
            // 后端还没重启 / 老版本 API 可能没有这个字段，跳过而不是整页报错
            if (!field) return "";
            const wide = field.kind === "botmarks" || field.kind === "models";
            return `
          <div class="setting${wide ? " is-wide" : ""}">
            <div>
              <div class="setting-title">${esc(field.label)}${field.restart ? '<span class="badge warn">需重启</span>' : ""}</div>
              ${field.help ? `<div class="setting-help">${esc(field.help)}</div>` : ""}
              <div class="key">${esc(key)}</div>
            </div>
            <div class="setting-control">${control(field, values[key])}</div>
          </div>`;
          })
          .join("")}
      </section>`,
    ).join("");

    return `
      <div class="settings-layout is-paged">
        <nav class="settings-index" aria-label="设置分类">${index}</nav>
        <div class="settings-body">
          ${body}
        </div>
      </div>
      <div class="save-bar">
        <span id="save-state" class="state">所有修改都会写进 webui_config.json</span>
        <span class="spacer"></span>
        <button type="button" data-action="discard-config" class="ghost">放弃修改</button>
        <button type="button" data-action="save-config" class="primary">保存并应用</button>
      </div>`;
  }

  function syncSaveBar() {
    const label = $("#save-state");
    if (!label) return;
    if (state.dirty) {
      label.textContent = "有未保存的修改";
      label.className = "state dirty";
    } else if (state.status?.restart_required?.length) {
      label.textContent = `${state.status.restart_required.join("、")} 需要重启进程生效`;
      label.className = "state dirty";
    } else {
      label.textContent = "所有修改都会写进 webui_config.json";
      label.className = "state";
    }
  }

  function collectModels() {
    const models = modelDraft();
    if (!Object.keys(models).length) throw new Error("至少要保留一个模型源");
    return JSON.parse(JSON.stringify(models));
  }

  function collectConfig() {
    const values = { ...state.config };
    for (const field of state.fields) {
      if (!field.key || field.kind === "models" || field.kind === "groups") continue;
      const el = $(`[data-key="${field.key}"]`);
      if (!el) continue;
      if (field.kind === "source") values[field.key] = el.value;
      else if (field.kind === "bool") values[field.key] = !!el.checked;
      else if (field.kind === "int") values[field.key] = Number.parseInt(el.value, 10);
      else if (field.kind === "float" || field.kind === "prob") values[field.key] = Number.parseFloat(el.value);
      else values[field.key] = el.value;
    }
    values.ALLOW_GROUPS = $$("#groups-editor .tag").map((tag) => tag.dataset.group);
    const marks = {};
    for (const row of $$("#botmarks-editor .botmark-row")) {
      const qq = row.dataset.qq || "";
      if (!qq) continue;
      marks[qq] = {
        memory: row.dataset.memory || BOT_DEFAULT_RULE.memory,
        reply: row.dataset.reply || BOT_DEFAULT_RULE.reply,
      };
    }
    values.BOT_ACCOUNTS = marks;
    values.MODELS = collectModels();
    return values;
  }

  /* ------------------------------------------------ 视图：人格与提示词 */

  const PROMPT_GROUPS = [
    {
      title: "分层提示词",
      keys: ["ai_name", "prefix", "style", "persona"],
      desc: "每轮请求最前面的三层：常驻前缀（规则与格式）→ 说话方式 → 人格设定。"
        + "前缀越稳定越容易命中模型缓存；改完下一句回复就会变。",
    },
    {
      title: "示例与消息装饰",
      keys: ["example_user", "example_assistant", "message_start", "message_prefix", "message_suffix", "message_end"],
      desc: "few-shot 示例，以及每条消息自动加的起始符、前后缀与结束符。",
    },
    {
      title: "纠正提示",
      keys: ["tip_no_emotion", "tip_too_long"],
      desc: "回复不合要求时，下一次生成会看到其中一条提醒（只保留最新一条）。",
    },
    {
      title: "场景与兜底",
      keys: ["reqfail_tips", "private_note", "focus_hint", "context_note", "empty_reply"],
      desc: "私聊说明、多人轮流 @ 时的聚焦指令、每轮附带的当前时间，以及各种失败兜底。",
    },
  ];

  function promptField(key) {
    return (state.prompts?.fields || []).find((field) => field.key === key) || { key, label: key, kind: "text", rows: 3 };
  }

  function promptControl(field, value) {
    const key = esc(field.key);
    const text = Array.isArray(value) ? value.join("\n") : String(value ?? "");
    if (field.kind === "str") {
      const maxlength = field.maxlength || 24;
      return `<input type="text" data-prompt="${key}" value="${esc(text)}" maxlength="${maxlength}" autocomplete="off">`;
    }
    return `<textarea data-prompt="${key}" rows="${field.rows || 3}" spellcheck="false">${esc(text)}</textarea>`;
  }

  function renderBooks() {
    const books = state.books;
    if (!books) return `<div class="empty" style="padding:16px 0">正在读取设定书…</div>`;
    const list = books.books || [];
    const items = list.length
      ? list
          .map(
            (book) => `
      <details class="book-card" data-book="${esc(book.id)}">
        <summary>
          <span class="book-name">${esc(book.name)}</span>
          <span class="badge">${book.kind === "character" ? "角色书" : "世界书"}</span>
          <span class="hint">${book.entries.length} 条</span>
        </summary>
        ${book.entries
          .map(
            (entry) => `
        <div class="book-entry" data-entry="${entry.uid}">
          <div class="book-entry-head">
            <input type="text" data-book-field="title" value="${esc(entry.title)}" placeholder="条目标题">
            <label class="switch" title="启用这条">
              <input type="checkbox" data-book-field="enabled" ${entry.enabled ? "checked" : ""}>
              <span></span>
            </label>
          </div>
          <input type="text" data-book-field="keys" value="${esc(entry.keys.join(", "))}" placeholder="关键词，用逗号分隔">
          <textarea data-book-field="content" rows="3" spellcheck="false">${esc(entry.content)}</textarea>
        </div>`,
          )
          .join("")}
        <div class="book-actions">
          <button type="button" class="ghost" data-action="export-book" data-book="${esc(book.id)}">导出酒馆格式</button>
          <button type="button" class="danger ghost" data-action="delete-book" data-book="${esc(book.id)}">删除这本书</button>
        </div>
      </details>`,
          )
          .join("")
      : `<div class="empty" style="padding:12px 0">还没有设定书。粘贴一份酒馆世界书 JSON 导入试试。</div>`;

    return `
      <div class="books-toolbar">
        <button type="button" class="ghost" data-action="import-book">导入酒馆世界书 / 角色卡</button>
        <button type="button" class="ghost" data-action="import-card">导入角色卡文件（PNG / JSON）</button>
        <input type="file" id="card-file" accept=".png,.json,image/png,application/json" hidden>
        <span class="hint">支持世界书 v2（entries 为对象）与角色书（entries 为数组）；角色卡会拆成人格层、示例与角色书。</span>
      </div>
      ${items}`;
  }

  async function loadBooks() {
    try {
      state.books = await api("/books");
    } catch (error) {
      state.books = { books: [], error: error.message };
    }
    render();
  }

  function bookFieldTarget(event) {
    const field = event.target.dataset.bookField;
    if (!field) return null;
    const entryEl = event.target.closest("[data-entry]");
    const bookEl = event.target.closest("[data-book]");
    if (!entryEl || !bookEl) return null;
    return { field, entry: entryEl, book: bookEl };
  }

  async function saveBookEntry(entryEl, bookEl) {
    const payload = {
      book_id: bookEl.dataset.book,
      uid: Number(entryEl.dataset.entry),
      title: entryEl.querySelector('[data-book-field="title"]').value,
      keys: entryEl
        .querySelector('[data-book-field="keys"]')
        .value.split(/[,，]/)
        .map((item) => item.trim())
        .filter(Boolean),
      content: entryEl.querySelector('[data-book-field="content"]').value,
      enabled: entryEl.querySelector('[data-book-field="enabled"]').checked,
    };
    try {
      const result = await api("/books/entry", { method: "PUT", body: JSON.stringify(payload) });
      const index = (state.books.books || []).findIndex((item) => item.id === result.book.id);
      if (index >= 0) state.books.books[index] = result.book;
      toast("条目已保存");
    } catch (error) {
      toast(`保存失败：${error.message}`);
    }
  }

  async function importBook() {
    const dialog = $("#book-dialog");
    const input = $("#book-json");
    if (!dialog || !input) return;
    input.value = "";
    const errorBox = $("#book-error");
    if (errorBox) {
      errorBox.hidden = true;
      errorBox.textContent = "";
    }
    dialog.showModal();
    input.focus();
    const pasted = await new Promise((resolve) => {
      dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok" ? input.value.trim() : ""), { once: true });
    });
    if (!pasted) return;
    try {
      const result = await api("/books/import", { method: "POST", body: JSON.stringify({ json_text: pasted }) });
      state.books = { books: result.books };
      toast("已导入");
      render();
    } catch (error) {
      toast(`导入失败：${error.message}`);
      dialog.showModal();
      input.value = pasted;
      if (errorBox) {
        errorBox.hidden = false;
        errorBox.textContent = `导入失败：${error.message}`;
      }
    }
  }

  async function exportBook(bookId) {
    try {
      const data = await api(`/books/${bookId}/export`);
      const blob = new Blob([JSON.stringify(data.book, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${bookId}.json`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      toast(`导出失败：${error.message}`);
    }
  }

  async function deleteBook(bookId) {
    const ok = await confirmAction("删除设定书", "删除后无法恢复，确定吗？", "删除");
    if (!ok) return;
    try {
      const result = await api(`/books/${bookId}`, { method: "DELETE" });
      state.books = { books: result.books };
      render();
      toast("已删除");
    } catch (error) {
      toast(`删除失败：${error.message}`);
    }
  }

  function readCardFile(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error("读取文件失败"));
      if (file.name.toLowerCase().endsWith(".png")) {
        reader.onload = () => resolve({ png_base64: String(reader.result) });
        reader.readAsDataURL(file);
      } else {
        reader.onload = () => resolve({ json_text: String(reader.result) });
        reader.readAsText(file, "utf-8");
      }
    });
  }

  async function importCardFile(file) {
    if (!file) return;
    let payload;
    try {
      payload = await readCardFile(file);
    } catch (error) {
      toast(error.message, "error");
      return;
    }
    let preview;
    try {
      preview = await api("/cards/import", { method: "POST", body: JSON.stringify(payload) });
    } catch (error) {
      toast(`解析角色卡失败：${error.message}`, "error");
      return;
    }
    const lines = [
      `名字：${preview.name || "（无）"}`,
      `人格层：${preview.persona_chars} 字`,
      preview.book ? `角色书：${preview.book.name}（${preview.book.entries} 条）` : "角色书：没有",
      "",
      "导入会覆盖「人格设定」和两条示例，并写入角色书。确定吗？",
    ];
    const ok = await confirmAction("导入角色卡", lines.join("\n"), "导入");
    if (!ok) return;
    try {
      await api("/cards/import", { method: "POST", body: JSON.stringify({ ...payload, apply: true }) });
      await Promise.all([loadPrompts(), loadBooks()]);
      state.promptDirty = false;
      render();
      toast("角色卡已导入");
    } catch (error) {
      toast(`导入失败：${error.message}`, "error");
    }
  }

  function renderPreview(data) {
    const box = $("#preview-out");
    if (!box) return;
    const items = (data.messages || [])
      .map(
        (message) => `
        <div class="preview-item">
          <div class="preview-head"><span class="badge">${esc(message.role)}</span><span class="hint">${message.chars} 字${message.images ? ` · ${message.images} 张图` : ""}</span></div>
          <pre>${esc(message.content)}</pre>
        </div>`,
      )
      .join("");
    box.innerHTML = `<div class="hint">共 ${data.messages.length} 条消息，${data.chars} 字，约 ${data.approx_tokens} token</div>${items}`;
  }

  async function previewMessages() {
    const input = $("#preview-text");
    const text = (input?.value || "").trim();
    const box = $("#preview-out");
    if (box) box.innerHTML = `<div class="hint">正在组装…</div>`;
    try {
      renderPreview(await api("/preview", { method: "POST", body: JSON.stringify({ text }) }));
    } catch (error) {
      if (box) box.innerHTML = `<div class="hint">生成失败：${esc(error.message)}</div>`;
    }
  }

  function viewPrompts() {
    if (!state.prompts) return `<div class="empty" style="padding:40px 0">正在读取提示词…</div>`;
    const values = state.prompts.values || {};
    const booksOffset = PROMPT_GROUPS.length;
    const previewOffset = booksOffset + 1;
    const active = clampSection(state.promptSection, previewOffset + 1);
    const booksIndex = `<button type="button" data-prompt-section="${booksOffset}" class="${active === booksOffset ? "active" : ""}">设定书</button>`;
    const previewIndex = `<button type="button" data-prompt-section="${previewOffset}" class="${active === previewOffset ? "active" : ""}">调试预览</button>`;
    const booksSection = `
      <section class="setting-group${active === booksOffset ? " is-active" : ""}" id="prompt-group-${booksOffset}" data-section-index="${booksOffset}">
        <h3>设定书（世界书 / 角色书）</h3>
        <p>酒馆格式。命中关键词的条目会拼进每轮消息的尾部（不是真的插在角色定义前后——LM Studio 的模板不允许中途出现 system 消息）。</p>
        ${renderBooks()}
      </section>`;
    const previewSection = `
      <section class="setting-group${active === previewOffset ? " is-active" : ""}" id="prompt-group-${previewOffset}" data-section-index="${previewOffset}">
        <h3>调试预览</h3>
        <p>看看这一轮实际会发给模型什么：稳定前缀、示例、记忆，以及尾部拼上的时间、设定书与纠正提示。</p>
        <div class="preview-controls">
          <input type="text" id="preview-text" placeholder="用一句话模拟群友发来的消息，例如：番茄是谁呀？">
          <button type="button" class="primary" data-action="preview-messages">生成预览</button>
        </div>
        <div id="preview-out" class="preview-out"></div>
      </section>`;
    const index = PROMPT_GROUPS.map(
      (group, offset) => `<button type="button" data-prompt-section="${offset}" class="${offset === active ? "active" : ""}">${esc(group.title)}</button>`,
    ).join("") + booksIndex + previewIndex;
    const body = PROMPT_GROUPS.map(
      (group, offset) => `
      <section class="setting-group${offset === active ? " is-active" : ""}" id="prompt-group-${offset}" data-section-index="${offset}">
        <h3>${esc(group.title)}</h3>
        ${group.desc ? `<p>${esc(group.desc)}</p>` : ""}
        ${group.keys
          .map((key) => {
            const field = promptField(key);
            return `
          <div class="setting prompt-setting">
            <div>
              <div class="setting-title">${esc(field.label)}</div>
              ${field.help ? `<div class="setting-help">${esc(field.help)}</div>` : ""}
              <div class="key">${esc(key)}</div>
            </div>
            <div class="setting-control">${promptControl(field, values[key])}</div>
          </div>`;
          })
          .join("")}
      </section>`,
    ).join("") + booksSection + previewSection;

    return `
      <div class="settings-layout is-paged">
        <nav class="settings-index" aria-label="提示词分类">${index}</nav>
        <div class="settings-body">${body}</div>
      </div>
      <div class="save-bar">
        <span id="prompt-state" class="state">改动立即生效，写进 webui_prompts.json</span>
        <span class="spacer"></span>
        <button type="button" data-action="reset-prompts" class="ghost">恢复默认</button>
        <button type="button" data-action="save-prompts" class="primary">保存并应用</button>
      </div>`;
  }

  async function loadPrompts() {
    try {
      state.prompts = await api("/prompts");
    } catch (err) {
      toast(`读取提示词失败：${err.message}`, "error");
    }
  }

  function collectPrompts() {
    const values = { ...(state.prompts?.values || {}) };
    for (const field of state.prompts?.fields || []) {
      const el = $(`[data-prompt="${field.key}"]`);
      if (!el) continue;
      values[field.key] =
        field.kind === "lines"
          ? el.value
              .split("\n")
              .map((line) => line.trim())
              .filter(Boolean)
          : el.value;
    }
    return values;
  }

  function syncPromptBar() {
    const label = $("#prompt-state");
    if (!label) return;
    if (state.promptDirty) {
      label.textContent = "有未保存的修改";
      label.className = "state dirty";
    } else {
      label.textContent = "改动立即生效，写进 webui_prompts.json";
      label.className = "state";
    }
  }

  function markPromptDirty() {
    if (state.view !== "prompts" || state.promptDirty) return;
    state.promptDirty = true;
    syncPromptBar();
  }

  async function savePrompts() {
    const button = $('[data-action="save-prompts"]');
    if (button) button.disabled = true;
    try {
      const data = await api("/prompts", { method: "POST", body: JSON.stringify({ values: collectPrompts() }) });
      state.prompts = { ...state.prompts, ...data };
      state.promptDirty = false;
      syncPromptBar();
      toast("提示词已保存，立即生效", "ok");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function resetPrompts() {
    if (!(await confirmAction("恢复默认会删掉 webui_prompts.json，页面上的修改都会丢失。继续吗？", { okText: "恢复默认" }))) return;
    try {
      const data = await api("/prompts/reset", { method: "POST" });
      state.prompts = { ...state.prompts, ...data };
      state.promptDirty = false;
      render();
      toast("已恢复默认提示词", "ok");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  /* -------------------------------------------------------- 视图：日志 */

  function logLine(line) {
    const level = /ERROR|Exception|Traceback/.test(line) ? "error" : /WARNING|WARN/.test(line) ? "warn" : /SUCCESS|Succeeded/.test(line) ? "success" : "";
    const match = line.match(/^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})/);
    const rest = match ? line.slice(match[0].length) : line;
    return `<span class="log-line ${level}">${match ? `<span class="ts">${esc(match[0])}</span>` : ""}${esc(rest)}</span>`;
  }

  function viewLogs() {
    return `
      <div class="logs-page">
        <pre id="logs-console" class="logs-console"><span class="log-empty">正在读取日志…</span></pre>
      </div>`;
  }

  // /api/logs 返回的是「最后 N 行」，窗口会滑动；这里找旧窗口尾巴与新窗口开头的重叠长度
  function logsOverlap(previous, lines) {
    const max = Math.min(previous.length, lines.length);
    for (let n = max; n > 0; n -= 1) {
      let same = true;
      for (let i = 0; i < n; i += 1) {
        if (lines[i] !== previous[previous.length - n + i]) {
          same = false;
          break;
        }
      }
      if (same) return n;
    }
    return 0;
  }

  async function loadLogs() {
    const consoleBox = $("#logs-console");
    if (!consoleBox) return;
    try {
      const data = await api(`/logs?lines=400&file=${state.logFile}`);
      const lines = data.lines || [];
      if (!lines.length) {
        consoleBox.innerHTML = `<span class="log-empty">${esc(data.hint || "当前文件还没有日志，程序运行后会自动创建")}</span>`;
        state.logs = [];
        return;
      }
      const previous = state.logs || [];
      const overlap = previous.length ? logsOverlap(previous, lines) : 0;
      if (overlap > 0) {
        // 只把新行插到末尾：不重建 <pre>，滚动位置和选中文字都不动
        const fresh = lines.slice(overlap);
        if (fresh.length) {
          const atBottom = consoleBox.scrollHeight - consoleBox.scrollTop - consoleBox.clientHeight < 48;
          consoleBox.insertAdjacentHTML("beforeend", fresh.map(logLine).join(""));
          if (atBottom) consoleBox.scrollTop = consoleBox.scrollHeight;
        }
        while (consoleBox.childElementCount > 1200) consoleBox.removeChild(consoleBox.firstElementChild);
      } else {
        consoleBox.innerHTML = lines.map(logLine).join("");
        consoleBox.scrollTop = consoleBox.scrollHeight;
      }
      state.logs = lines;
    } catch (err) {
      consoleBox.innerHTML = `<span class="log-line error">读取日志失败：${esc(err.message)}</span>`;
    }
  }

  /* ------------------------------------------------------------ 交互动作 */

  function selectView(view) {
    if (state.view === view) return;
    state.view = view;
    if (view === "group" && !state.groupId) {
      const groups = state.status?.groups || [];
      if (groups.length) state.groupId = groups[0].group_id;
      else if (!state.groupId) state.groupId = WEBUI_TEST;
    }
    if (view === "settings") {
      state.config = state.status?.config?.values || state.config;
      state.dirty = false;
    }
    if (view === "prompts") {
      state.promptDirty = false;
      if (!state.prompts) loadPrompts().then(() => {
        if (state.view === "prompts") {
      if (!state.books) loadBooks();
      render();
    }
      });
    }
    render();
  }

  function openGroup(groupId, tab = "overview") {
    state.groupId = groupId;
    state.view = "group";
    state.tab = groupId === WEBUI_TEST ? (tab === "memory" ? "memory" : "chat") : tab;
    render();
    if (groupId === WEBUI_TEST) {
      loadTestChat().then(() => {
        renderHeader();
        renderView();
        renderTestChat();
        const input = $("#testchat-text");
        if (input) input.focus();
      });
    } else if (tab === "memory") {
      loadMemory(groupId).then(() => {
        if (state.view === "group" && state.tab === "memory") {
          const body = $("#memory-body");
          if (body) body.innerHTML = memoryBody();
        }
      });
    }
  }

  async function patchGroup(groupId, patch) {
    try {
      await api(`/groups/${encodeURIComponent(groupId)}`, { method: "PATCH", body: JSON.stringify(patch) });
      await loadStatus();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function removeGroup(groupId) {
    if (!(await confirmAction(`确定把群 ${groupId} 移出白名单吗？移出后这个群不会再收到任何回复，记忆也会一起清掉。`, { okText: "移出" }))) return;
    try {
      await api(`/groups/${encodeURIComponent(groupId)}`, { method: "DELETE" });
      toast("已移出白名单", "ok");
      if (state.groupId === groupId) {
        state.groupId = null;
        state.view = "overview";
        state.memory = [];
        state.memoryGroup = null;
      }
      await loadStatus();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function addGroup(groupId) {
    if (!/^\d{3,12}$/.test(groupId)) {
      toast("群号必须是 3-12 位数字", "error");
      return;
    }
    try {
      await api("/groups", { method: "POST", body: JSON.stringify({ group_id: groupId }) });
      toast(`已添加群 ${groupId}`, "ok");
      state.groupId = groupId;
      state.view = "group";
      state.tab = "overview";
      await loadStatus();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function renameGroup(name) {
    const groupId = state.groupId;
    if (!groupId) return;
    try {
      await api(`/group-names/${encodeURIComponent(groupId)}`, {
        method: "PUT",
        body: JSON.stringify({ name }),
      });
      toast(name ? `群名已改为「${name}」` : "已清空群名备注", "ok");
      await loadStatus();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function clearMemory(groupId) {
    if (!(await confirmAction(`确定清空群 ${groupId} 的记忆吗？这会把上下文一起丢掉。`, { okText: "清空" }))) return;
    try {
      const data = await api(`/groups/${encodeURIComponent(groupId)}/memory`, { method: "DELETE" });
      toast(`已清空 ${num(data.removed)} 条记忆`, "ok");
      state.memory = [];
      state.memoryGroup = groupId;
      await loadStatus();
      if (state.view === "group" && state.tab === "memory") render();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function syncModels() {
    toast("正在向模型源同步模型列表…");
    try {
      const data = await api("/models/sync", { method: "POST", body: JSON.stringify({}) });
      toast(`已同步 ${data.models?.length || 0} 个模型`, "ok");
      await loadStatus();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function switchModel(source) {
    try {
      await api("/models/switch", { method: "POST", body: JSON.stringify({ source }) });
      toast(`已切换到 ${source}`, "ok");
      await loadStatus();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function saveConfig() {
    const button = $('[data-action="save-config"]');
    if (button) button.disabled = true;
    try {
      const values = collectConfig();
      const data = await api("/config", { method: "POST", body: JSON.stringify({ values }) });
      state.config = data.values;
      state.modelsDraft = null;
      state.dirty = false;
      const restart = data.restart_required || [];
      toast(restart.length ? `已保存；${restart.join("、")} 需要重启进程生效` : "设置已保存并生效", restart.length ? "" : "ok");
      await loadStatus();
    } catch (err) {
      toast(err.message, "error");
    } finally {
      if (button) button.disabled = false;
      syncSaveBar();
    }
  }

  function markDirty() {
    if (state.view !== "settings" || state.dirty) return;
    state.dirty = true;
    syncSaveBar();
  }

  function bindEvents() {

  // 设定书条目的改动走独立保存（不标脏提示词、也不进保存栏）
  document.addEventListener("change", (event) => {
    const target = event.target;
    if (!target || !target.dataset) return;
    if (!target.dataset.bookField) return;
    const entryEl = target.closest("[data-entry]");
    const bookEl = target.closest("[data-book]");
    if (entryEl && bookEl) saveBookEntry(entryEl, bookEl);
  });

    $("#group-search").addEventListener("input", (event) => {
      state.search = event.target.value;
      renderSidebar();
    });

    $("#add-group").addEventListener("submit", (event) => {
      event.preventDefault();
      const input = $("#add-group-id");
      const value = input.value.trim();
      input.value = "";
      addGroup(value);
    });

    document.addEventListener("click", (event) => {
      const viewButton = event.target.closest("[data-view]");
      if (viewButton) {
        selectView(viewButton.dataset.view);
        return;
      }
      const groupButton = event.target.closest("[data-group]");
      if (groupButton && !event.target.closest("[data-action]")) {
        openGroup(groupButton.dataset.group);
        return;
      }
      const tabButton = event.target.closest("[data-tab]");
      if (tabButton) {
        state.tab = tabButton.dataset.tab;
        render();
        renderView();
        if (state.tab === "chat" && state.groupId === WEBUI_TEST) {
          loadTestChat().then(() => renderTestChat());
        }
        return;
      }
      const sectionButton = event.target.closest("[data-section]");
      if (sectionButton) {
        state.settingsSection = Number(sectionButton.dataset.section);
        switchSection(sectionButton);
        return;
      }
      const promptSectionButton = event.target.closest("[data-prompt-section]");
      if (promptSectionButton) {
        state.promptSection = Number(promptSectionButton.dataset.promptSection);
        switchSection(promptSectionButton);
        return;
      }
      const action = event.target.closest("[data-action]");
      if (!action) return;
      handleAction(action, event);
    });

    $("#view").addEventListener("input", (event) => {
      const target = event.target;
      if (target.matches("[data-prob]")) {
        const out = target.parentElement.querySelector("[data-prob-out]");
        if (out) out.textContent = pct(target.value);
      }
      if (target.matches('[data-action="water-slider"]')) {
        const out = target.parentElement.querySelector("[data-water-out]");
        if (out) out.textContent = pct(target.value);
      }
      if (target.matches("[data-key]") || target.closest("#models-editor") || target.closest("#groups-editor")) {
        markDirty();
      }
      if (target.matches("[data-prompt]")) markPromptDirty();
    });

    $("#view").addEventListener("change", (event) => {
      const target = event.target;
      if (target.id === "testchat-member") {
        state.testchatMember = Number(target.value);
        return;
      }
      if (target.id === "testchat-water") {
        updateTestChatSettings({ water_enabled: target.checked });
        return;
      }
      if (target.id === "testchat-prob") {
        const value = Math.min(Math.max(Number(target.value) || 0, 0), 100);
        updateTestChatSettings({ water_probability: value / 100 });
        return;
      }
      if (target.id === "card-file") {
        const file = target.files && target.files[0];
        target.value = "";
        if (file) importCardFile(file);
        return;
      }
      if (target.matches('[data-action="water-slider"]')) {
        // 松手才提交，拖动过程中只更新显示
        patchGroup(state.groupId, { water_probability: Number(target.value) });
        return;
      }
      if (target.matches("[data-key]") || target.closest("#models-editor")) markDirty();
    });

    // 顶栏的「自动刷新」勾选框：事件挂在顶层容器上，重绘内部节点不会丢监听
    $("#actions").addEventListener("change", (event) => {
      if (event.target.id === "logs-auto") state.logAuto = event.target.checked;
    });

    $("#view").addEventListener("input", (event) => {
      if (event.target.id === "testchat-text") {
        state.mentionIndex = 0;
        renderMentionPop();
      }
    });

    $("#view").addEventListener("click", (event) => {
      const pop = $("#mention-pop");
      if (!pop || pop.hidden) return;
      if (pop.contains(event.target) || event.target.id === "testchat-text") return;
      pop.hidden = true;
    });

    $("#view").addEventListener("keydown", (event) => {
      const target = event.target;
      if (target.id === "testchat-text") {
        const pop = $("#mention-pop");
        if (pop && !pop.hidden) {
          const items = state.mentionItems || [];
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            const step = event.key === "ArrowDown" ? 1 : -1;
            state.mentionIndex = (state.mentionIndex + step + items.length) % items.length;
            renderMentionPop();
            return;
          }
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            pickMention(state.mentionIndex);
            return;
          }
          if (event.key === "Escape") {
            event.preventDefault();
            pop.hidden = true;
            return;
          }
        }
      }
      if (target.id === "testchat-text" && event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        const form = $("#test-composer");
        if (form) form.requestSubmit();
        return;
      }
      if (target.id === "group-chip-input" && event.key === "Enter") {
        event.preventDefault();
        const value = target.value.trim();
        if (!/^\d{3,12}$/.test(value)) {
          toast("群号必须是 3-12 位数字", "error");
          return;
        }
        if (!state.config.ALLOW_GROUPS.includes(value)) {
          state.config.ALLOW_GROUPS.push(value);
          const editor = $("#groups-editor");
          const input = $("#group-chip-input");
          const tag = document.createElement("span");
          tag.className = "tag";
          tag.dataset.group = value;
          tag.innerHTML = `${esc(value)}<button type="button" data-action="remove-chip" aria-label="移除 ${esc(value)}">×</button>`;
          editor.insertBefore(tag, input);
        }
        target.value = "";
        markDirty();
      }
    });

    $("#title-edit").addEventListener("click", () => beginRenameGroup());

    $("#view").addEventListener("click", (event) => {
      const button = event.target.closest("[data-action]");
      if (!button) return;
      const action = button.dataset.action;
      if (action === "add-botmark") {
        event.preventDefault();
        openBotmarkDialog("", { ...BOT_DEFAULT_RULE });
      } else if (action === "edit-botmark") {
        event.preventDefault();
        const row = button.closest(".botmark-row");
        if (!row) return;
        openBotmarkDialog(row.dataset.qq || "", {
          memory: row.dataset.memory || BOT_DEFAULT_RULE.memory,
          reply: row.dataset.reply || BOT_DEFAULT_RULE.reply,
        });
      } else if (action === "remove-botmark") {
        event.preventDefault();
        const row = button.closest(".botmark-row");
        if (!row) return;
        const qq = row.dataset.qq || "";
        confirmAction(`把 ${qq} 从 bot 列表里去掉？保存后生效。`, {
          title: "删除 bot 标记",
          okText: "删除",
        }).then((ok) => {
          if (!ok) return;
          const list = $("#botmarks-editor .botmark-list");
          row.remove();
          if (list && !list.querySelector(".botmark-row")) {
            list.innerHTML = '<div class="empty small">还没有标记任何 bot 账号。</div>';
          }
          markDirty();
        });
      }
    });
    document.addEventListener("click", (event) => {
      if (!event.target.closest("#title")) return;
      if (state.view !== "group" || state.groupId === WEBUI_TEST) return;
      beginRenameGroup();
    });

    $("#view").addEventListener("submit", (event) => {
      const form = event.target;
      if (form.id === "test-composer") {
        event.preventDefault();
        const input = $("#testchat-text");
        const text = input ? input.value.trim() : "";
        if (!text) return;
        if (input) input.value = "";
        sendTestChat(text);
        return;
      }
      if (form.id === "testchat-add-form") {
        event.preventDefault();
        const input = $("#testchat-new-name");
        const value = input ? input.value.trim() : "";
        if (input) input.value = "";
        addTestChatMember(value);
        return;
      }
      if (form.id === "group-rename") {
        event.preventDefault();
        const input = $("#group-name-input");
        renameGroup(input ? input.value.trim() : "");
        return;
      }
    });
  }

  function handleAction(element, event) {
    const action = element.dataset.action;
    const groupId = element.dataset.group || state.groupId;
    switch (action) {
      case "refresh":
        state.dirty = false;
        loadStatus(true).then(() => {
          if (state.view === "group" && state.tab === "memory") loadMemory(state.groupId).then(() => render());
          if (state.view === "prompts") {
            loadPrompts().then(() => {
              state.promptDirty = false;
              if (state.view === "prompts") render();
            });
          }
        });
        break;
      case "refresh-logs":
        loadLogs();
        break;
      case "open-settings":
        selectView("settings");
        break;
      case "goto-testchat":
        openGroup(WEBUI_TEST, "chat");
        break;
      case "testchat-pick":
        pickMention(Number(element.dataset.index));
        break;
      case "testchat-remove-member":
        removeTestChatMember(Number(element.dataset.userId));
        break;
      case "testchat-rename":
        renameTestChat();
        break;
      case "testchat-reset":
        resetTestChat();
        break;
      case "toggle-enabled": {
        const group = (state.status?.groups || []).find((item) => item.group_id === groupId);
        if (group) patchGroup(groupId, { enabled: !group.enabled });
        break;
      }
      case "toggle-water": {
        const group = (state.status?.groups || []).find((item) => item.group_id === groupId);
        if (group) patchGroup(groupId, { water_enabled: !group.water_enabled });
        break;
      }
      case "water-slider": {
        // 滑杆在 input 时只更新显示，松手（change）才提交
        break;
      }
      case "remove-chip": {
        element.closest(".tag")?.remove();
        markDirty();
        break;
      }
      case "model-add": {
        openModelDialog("");
        break;
      }
      case "model-edit": {
        const name = element.dataset.source || "";
        if (name) openModelDialog(name);
        break;
      }
      case "model-discover": {
        discoverModels();
        break;
      }
      case "model-remove": {
        const name = element.dataset.source || "";
        const draft = modelDraft();
        if (!name || !draft[name]) break;
        confirmAction(`把模型源 ${name} 从配置里删掉？保存后生效。`, {
          title: "删除模型源",
          okText: "删除",
        }).then((ok) => {
          if (!ok) return;
          delete draft[name];
          renderModelsList();
          markDirty();
        });
        break;
      }
      case "save-config":
        saveConfig();
        break;
      case "import-book":
        importBook();
        return;
      case "import-card":
        $("#card-file")?.click();
        return;
      case "preview-messages":
        previewMessages();
        return;
      case "export-book":
        exportBook(element.dataset.book);
        return;
      case "delete-book":
        deleteBook(element.dataset.book);
        return;
      case "save-prompts":
        savePrompts();
        break;
      case "reset-prompts":
        resetPrompts();
        break;
      case "reload-prompts":
        loadPrompts().then(() => {
          render();
          toast("已重新读取提示词", "ok");
        });
        break;
      case "discard-config":
        state.dirty = false;
        state.config = state.status?.config?.values || state.config;
        render();
        break;
      case "sync-models":
        syncModels();
        break;
      case "switch-source":
        switchModel(element.dataset.source);
        break;
      case "add-group":
        break;
      case "remove-group":
        removeGroup(groupId);
        break;
      case "clear-memory":
        clearMemory(groupId);
        break;
      case "reload-memory":
        loadMemory(groupId).then(() => {
          render();
          toast("记忆已刷新", "ok");
        });
        break;
      case "reload-emotion": {
        const image = element.querySelector("img");
        if (image) image.src = `/api/emotions/${encodeURIComponent(element.dataset.emotion)}?t=${Date.now()}`;
        break;
      }
      case "shutdown": {
        if (!window.confirm("停止服务？机器人会立刻下线，需要重新运行 start.bat。")) return;
        api("/shutdown", { method: "POST" })
          .then(() => {
            const about = $("#about-dialog");
            if (about) about.close();
            toast("服务正在停止，可以关闭这个页面");
          })
          .catch((err) => toast(`停止失败：${err.message}`));
        break;
      }
      case "about": {
        const about = $("#about-dialog");
        $("#about-version").textContent = `v${state.status?.version || "2.0.0"}`;
        $("#about-started").textContent = state.status?.started_at?.replace("T", " ") || "—";
        about.showModal();
        break;
      }
      default:
        break;
    }
  }

  /* ------------------------------------------------------------ 生命周期 */

  function startPolling() {
    setInterval(() => {
      if (document.hidden) return;
      // 设置页 / 人格页是手动刷新，轮询不打断正在编辑的表单
      if (state.view === "settings" || state.view === "prompts") return;
      loadStatus();
    }, 8000);
    setInterval(() => {
      if (document.hidden) return;
      if (state.view === "logs" && state.logAuto) loadLogs();
    }, 4000);
  }

  async function boot() {
    window.addEventListener("error", (event) => toast(`页面脚本错误：${event.message || event.error}`, "error"));
    window.addEventListener("unhandledrejection", (event) => {
      const reason = event.reason;
      toast(`请求出错：${(reason && reason.message) || reason}`, "error");
    });
    bindEvents();
    const ok = await loadStatus();
    if (ok && state.view === "group" && state.tab === "chat" && state.groupId === WEBUI_TEST) {
      await loadTestChat();
      render();
    }
    startPolling();
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
