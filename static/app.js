/* Crawler Manager 前端：原生 JS，无第三方依赖。 */
(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);

  const state = {
    tasks: [],
    system: null,
    selectedId: null,
    tab: "log",
    autoScroll: true,
    logPaused: false,
    editingId: null,
    panelLoop: null,
    filesSig: "",
    logSig: "",
    offline: false,
  };

  const STATUS = {
    running: { label: "运行中", cls: "running" },
    waiting: { label: "等待调度", cls: "waiting" },
    restarting: { label: "自动重启中", cls: "restarting" },
    exited: { label: "已退出", cls: "exited" },
    stopped: { label: "已停止", cls: "stopped" },
  };

  const MODE_LABEL = { continuous: "持续运行", scheduled: "定时执行" };

  const esc = (value) =>
    String(value == null ? "" : value).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));

  async function api(path, options = {}) {
    const res = await fetch(path, options);
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { error: text || `HTTP ${res.status}` };
    }
    if (!res.ok) throw new Error(data.error || `请求失败（${res.status}）`);
    return data;
  }

  function fmtBytes(bytes) {
    if (bytes == null) return "—";
    if (bytes < 1024) return `${bytes} B`;
    const units = ["KB", "MB", "GB", "TB"];
    let value = bytes / 1024;
    let i = 0;
    while (value >= 1024 && i < units.length - 1) {
      value /= 1024;
      i += 1;
    }
    return `${value.toFixed(value >= 100 ? 0 : 1)} ${units[i]}`;
  }

  function fmtDuration(seconds) {
    if (seconds == null || seconds < 0) return "—";
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    const s = Math.floor(seconds % 60);
    const pad = (n) => String(n).padStart(2, "0");
    return h ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }

  function briefTime(ts) {
    if (!ts) return "—";
    return String(ts).length >= 16 ? String(ts).slice(5, 16) : String(ts);
  }

  function toast(message, isError = false) {
    const el = document.createElement("div");
    el.className = "toast" + (isError ? " error" : "");
    el.textContent = message;
    $("#toastWrap").appendChild(el);
    setTimeout(() => {
      el.classList.add("out");
      setTimeout(() => el.remove(), 320);
    }, 2600);
  }

  /* ---------------- 渲染：监控 ---------------- */
  function setMeter(barId, meterId, percent) {
    const bar = $(barId);
    const meter = $(meterId);
    if (!bar || !meter) return;
    const value = Math.max(0, Math.min(100, percent || 0));
    bar.style.width = `${value}%`;
    meter.classList.toggle("is-hot", value >= 85);
  }

  function renderSystem(sys) {
    state.system = sys;
    const cpu = sys.cpu == null ? 0 : sys.cpu;
    $("#cpuValue").textContent = cpu.toFixed(1);
    setMeter("#cpuBar", "#cpuMeter", cpu);
    $("#cpuNote").textContent = sys.load ? `1 分钟负载 ${sys.load[0].toFixed(2)}` : `采样于 ${sys.time.slice(11)}`;

    $("#memValue").textContent = sys.memory.percent.toFixed(1);
    setMeter("#memBar", "#memMeter", sys.memory.percent);
    $("#memNote").textContent = `${fmtBytes(sys.memory.used)} / ${fmtBytes(sys.memory.total)}`;

    $("#diskValue").textContent = sys.disk.percent.toFixed(1);
    setMeter("#diskBar", "#diskMeter", sys.disk.percent);
    $("#diskNote").textContent = `${fmtBytes(sys.disk.used)} / ${fmtBytes(sys.disk.total)}`;

    const running = state.tasks.filter((t) => t.status === "running").length;
    const total = state.tasks.length;
    $("#taskValue").textContent = running;
    $("#taskTotal").textContent = total;
    setMeter("#taskBar", "#taskMeter", total ? (running / total) * 100 : 0);
    $("#taskNote").textContent = `运行中 / 任务总数 · 服务已运行 ${fmtDuration(sys.uptime)}`;
  }

  /* ---------------- 渲染：任务列表 ---------------- */
  function taskCard(t) {
    const st = STATUS[t.status] || STATUS.stopped;
    const cpu = t.cpu == null ? "—" : `${t.cpu.toFixed(1)}%`;
    const rss = t.rss_mb == null ? "—" : `${t.rss_mb.toFixed(1)} MB`;
    const timeLabel = t.mode === "scheduled" ? "下次运行" : "上次退出";
    const timeValue = t.mode === "scheduled" ? t.next_run || "—" : t.last_exit || "—";
    const timeTitle = t.mode === "scheduled" ? t.next_run || "" : t.last_exit || "";
    const editing = state.editingId === t.id;

    return `
      <article class="task-card" data-id="${t.id}">
        <div class="task-head">
          <div class="task-title">
            <span class="dot ${st.cls}"></span>
            <h3>${esc(t.name)}</h3>
            <span class="tag">${MODE_LABEL[t.mode] || t.mode}</span>
          </div>
          <div class="task-state ${st.cls}">${st.label}</div>
        </div>
        <div class="task-meta">
          <div><span>PID</span><b>${t.pid == null ? "—" : t.pid}</b></div>
          <div><span>运行时长</span><b>${t.status === "running" ? fmtDuration(t.uptime) : "—"}</b></div>
          <div><span>CPU</span><b>${cpu}</b></div>
          <div><span>内存</span><b>${rss}</b></div>
          <div><span>${timeLabel}</span><b title="${esc(timeTitle)}">${esc(briefTime(timeValue))}</b></div>
          <div><span>运行次数</span><b>${t.run_count}</b></div>
        </div>
        <div class="task-actions">
          <button class="btn-ghost" data-action="start" ${t.status === "running" ? "disabled" : ""}>启动</button>
          <button class="btn-ghost" data-action="stop" ${!t.enabled ? "disabled" : ""}>停止</button>
          <button class="btn-ghost" data-action="restart">重启</button>
          <button class="btn-ghost" data-action="open">观察</button>
          <button class="btn-ghost" data-action="config">设置</button>
          <button class="btn-ghost danger" data-action="delete">删除</button>
        </div>
        <form class="task-config" data-id="${t.id}" ${editing ? "" : "hidden"}>
          <label>运行模式
            <select name="mode">
              <option value="continuous" ${t.mode === "continuous" ? "selected" : ""}>持续运行</option>
              <option value="scheduled" ${t.mode === "scheduled" ? "selected" : ""}>定时执行</option>
            </select>
          </label>
          <label>间隔（分钟）
            <input type="number" name="interval_min" min="1" max="1440" value="${t.interval_min}">
          </label>
          <label class="switch"><input type="checkbox" name="autorestart" ${t.autorestart ? "checked" : ""}> 异常自动重启</label>
          <div class="config-actions">
            <button class="btn-ghost" type="submit">保存</button>
            <button class="btn-ghost" type="button" data-action="cancel-config">取消</button>
          </div>
        </form>
      </article>`;
  }

  function renderTasks() {
    if (state.editingId != null) return;
    const list = $("#taskList");
    if (!state.tasks.length) {
      list.innerHTML = `
        <div class="empty-archive">
          <p>档案架还是空的。</p>
          <p class="hint">从上方上传第一个 .py 爬虫，它会出现在这里。</p>
        </div>`;
      return;
    }
    list.innerHTML = state.tasks.map(taskCard).join("");
  }

  function renderSummary(total, running) {
    const waiting = state.tasks.filter((t) => t.status === "waiting").length;
    const parts = [`共 ${total} 个任务`, `运行中 ${running}`];
    if (waiting) parts.push(`等待调度 ${waiting}`);
    $("#taskSummary").textContent = parts.join(" · ");
  }

  /* ---------------- 观察室面板 ---------------- */
  function emptyPanel() {
    return `
      <div class="panel-empty">
        <p class="quote">“让进程自己说话，<br>你只需要看。”</p>
        <p class="hint">选择左侧任务 · 查看实时日志与产出文件</p>
      </div>`;
  }

  function currentTask() {
    return state.tasks.find((t) => t.id === state.selectedId) || null;
  }

  function renderPanel() {
    const panel = $("#detailPanel");
    const task = currentTask();
    if (!task) {
      panel.innerHTML = emptyPanel();
      return;
    }
    const st = STATUS[task.status] || STATUS.stopped;
    panel.innerHTML = `
      <div class="panel">
        <div class="panel-head">
          <div>
            <div class="kicker">Observatory · 观察室</div>
            <h2>${esc(task.name)}</h2>
          </div>
          <button class="panel-close" data-panel="close" title="关闭观察室">×</button>
        </div>
        <div class="panel-status-line">
          <span class="dot ${st.cls}" id="panelDot"></span>
          <span id="panelState">${st.label}</span>
          <span class="panel-divider">/</span>
          <span id="panelPid">PID ${task.pid == null ? "—" : task.pid}</span>
          <span class="panel-divider">/</span>
          <span>${esc(task.filename)}</span>
        </div>
        <nav class="tabs">
          <button class="tab ${state.tab === "log" ? "active" : ""}" data-tab="log">实时日志</button>
          <button class="tab ${state.tab === "files" ? "active" : ""}" data-tab="files">产出文件</button>
          <button class="tab ${state.tab === "runs" ? "active" : ""}" data-tab="runs">运行记录</button>
        </nav>
        <div class="panel-body" id="panelBody"></div>
      </div>`;
    renderPanelBody();
  }

  function renderPanelBody() {
    const body = $("#panelBody");
    if (!body) return;
    const task = currentTask();
    if (!task) return;
    state.filesSig = "";
    state.logSig = "";

    if (state.tab === "log") {
      body.innerHTML = `
        <div class="log-toolbar">
          <label class="check-item"><input type="checkbox" id="autoScroll" ${state.autoScroll ? "checked" : ""}> 自动滚动</label>
          <button class="btn-mini" type="button" data-panel="toggle-pause">${state.logPaused ? "继续" : "暂停"}</button>
          <a class="btn-mini" href="/api/tasks/${task.id}/logfile">下载日志</a>
          <span class="grow"></span>
          <span id="logSize">—</span>
        </div>
        <pre class="log-view" id="logView" data-sig=""></pre>`;
      pollLog();
    } else if (state.tab === "files") {
      body.innerHTML = `<div id="fileList" class="muted">载入中…</div>`;
      loadFiles();
    } else {
      body.innerHTML = `<div id="runsBox" class="muted">载入中…</div>`;
      loadRuns();
    }
  }

  function updatePanelHeader() {
    const task = currentTask();
    if (!task) return;
    const dot = $("#panelDot");
    const stateEl = $("#panelState");
    const pidEl = $("#panelPid");
    if (!dot) return;
    const st = STATUS[task.status] || STATUS.stopped;
    dot.className = `dot ${st.cls}`;
    stateEl.textContent = st.label;
    pidEl.textContent = `PID ${task.pid == null ? "—" : task.pid}`;
  }

  function openPanel(taskId) {
    state.selectedId = taskId;
    state.tab = "log";
    state.logPaused = false;
    renderPanel();
    startPanelLoop();
    if (window.innerWidth <= 1080) {
      $("#detailPanel").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  function closePanel() {
    state.selectedId = null;
    stopPanelLoop();
    renderPanel();
  }

  function startPanelLoop() {
    stopPanelLoop();
    state.panelLoop = setInterval(() => {
      if (!state.selectedId) return;
      if (state.tab === "log" && !state.logPaused) pollLog();
      else if (state.tab === "files") loadFiles();
      else if (state.tab === "runs") loadRuns();
    }, 2000);
  }

  function stopPanelLoop() {
    if (state.panelLoop) clearInterval(state.panelLoop);
    state.panelLoop = null;
  }

  async function pollLog() {
    const id = state.selectedId;
    if (!id) return;
    const pre = $("#logView");
    try {
      const data = await api(`/api/tasks/${id}/logs?tail=400`);
      if (!pre || state.selectedId !== id) return;
      const sizeEl = $("#logSize");
      const lineCount = data.content ? data.content.split("\n").length : 0;
      if (sizeEl) sizeEl.textContent = `${fmtBytes(data.size)} · ${lineCount} 行`;
      const sig = `${data.size}:${data.content.length}`;
      if (pre.dataset.sig !== sig) {
        const atBottom = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 48;
        const prevTop = pre.scrollTop;
        pre.dataset.sig = sig;
        pre.textContent = data.content || "";
        if (state.autoScroll && atBottom) {
          pre.scrollTop = pre.scrollHeight;
        } else {
          pre.scrollTop = prevTop;
        }
      }
    } catch (err) {
      // 轮询失败不打断界面
    }
  }

  async function loadFiles() {
    const task = currentTask();
    if (!task) return;
    const box = $("#fileList");
    if (!box) return;
    try {
      const data = await api(`/api/files?task=${encodeURIComponent(task.name)}`);
      const sig = JSON.stringify(data.files);
      if (sig === state.filesSig) return;
      state.filesSig = sig;
      if (!data.files.length) {
        box.className = "muted";
        box.innerHTML = `该任务还没有产出文件。<em>把文件写入环境变量 CM_OUTPUT_DIR 指向的目录，这里就会出现。</em>`;
        return;
      }
      box.className = "";
      box.innerHTML = data.files
        .map(
          (f) => `
          <div class="file-row">
            <div class="file-name">${esc(f.name)}</div>
            <a class="file-link" href="/api/download?path=${encodeURIComponent(f.path)}">下载</a>
            <div class="file-meta">${esc(f.path)} · ${fmtBytes(f.size)} · ${esc(f.mtime)}</div>
          </div>`
        )
        .join("");
    } catch (err) {
      box.className = "muted";
      box.textContent = `读取失败：${err.message}`;
    }
  }

  async function loadRuns() {
    const id = state.selectedId;
    if (!id) return;
    const box = $("#runsBox");
    if (!box) return;
    try {
      const detail = await api(`/api/tasks/${id}`);
      if (!$("#runsBox") || state.selectedId !== id) return;
      if (!detail.runs || !detail.runs.length) {
        box.className = "muted";
        box.innerHTML = `还没有运行记录。<em>点击「启动」之后，每一次进程的生死都会记录在这里。</em>`;
        return;
      }
      box.className = "";
      box.innerHTML = `
        <table class="runs-table">
          <thead><tr><th>开始</th><th>结束</th><th>退出码</th></tr></thead>
          <tbody>
            ${detail.runs
              .map((r) => {
                const code = r.exit_code;
                const cls = code == null ? "" : code === 0 ? "exit-ok" : "exit-bad";
                return `<tr>
                  <td>${esc(r.started_at)}</td>
                  <td>${esc(r.ended_at || "运行中")}</td>
                  <td class="${cls}">${code == null ? "—" : code}</td>
                </tr>`;
              })
              .join("")}
          </tbody>
        </table>`;
    } catch (err) {
      box.className = "muted";
      box.textContent = `读取失败：${err.message}`;
    }
  }

  /* ---------------- 任务操作 ---------------- */
  async function doAction(id, action, btn) {
    if (btn) btn.disabled = true;
    try {
      if (action === "start" || action === "stop" || action === "restart") {
        await api(`/api/tasks/${id}/${action}`, { method: "POST" });
        toast({ start: "已启动", stop: "已停止", restart: "已重启" }[action]);
      } else if (action === "delete") {
        const task = state.tasks.find((t) => t.id === id);
        const name = task ? task.name : `#${id}`;
        if (!window.confirm(`删除任务「${name}」？\n将同时删除上传的 .py 文件与日志，产出文件会保留在 output 目录。`)) {
          return;
        }
        await api(`/api/tasks/${id}`, { method: "DELETE" });
        if (state.selectedId === id) closePanel();
        toast(`已删除任务 ${name}`);
      }
      await refreshAll(true);
    } catch (err) {
      toast(err.message, true);
      if (btn) btn.disabled = false;
    }
  }

  async function saveConfig(id, form) {
    const payload = {
      mode: form.mode.value,
      interval_min: Number(form.interval_min.value),
      autorestart: form.autorestart.checked,
    };
    try {
      await api(`/api/tasks/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      state.editingId = null;
      toast("设置已保存");
      await refreshAll(true);
    } catch (err) {
      toast(err.message, true);
    }
  }

  function openConfig(id) {
    state.editingId = id;
    renderTasks();
    const card = document.querySelector(`.task-card[data-id="${id}"]`);
    const form = card ? card.querySelector(".task-config") : null;
    if (form) {
      form.hidden = false;
      const input = form.querySelector("input[name='interval_min']");
      if (input) input.focus();
    }
  }

  function closeConfig() {
    state.editingId = null;
    renderTasks();
  }

  /* ---------------- 上传 ---------------- */
  async function uploadFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    for (const file of files) {
      if (!/\.py$/i.test(file.name)) {
        toast(`已跳过 ${file.name}：只接受 .py 文件`, true);
        continue;
      }
      if (file.size > 2 * 1024 * 1024) {
        toast(`已跳过 ${file.name}：超过 2MB`, true);
        continue;
      }
      try {
        const data = await api(`/api/files?name=${encodeURIComponent(file.name)}`, {
          method: "PUT",
          headers: { "Content-Type": "application/octet-stream" },
          body: file,
        });
        toast(`${data.replaced ? "已覆盖" : "已上传"} ${data.task.name}.py`);
      } catch (err) {
        toast(`${file.name}：${err.message}`, true);
      }
    }
    $("#fileInput").value = "";
    await refreshAll(true);
  }

  /* ---------------- 刷新 ---------------- */
  async function refreshAll(force = false) {
    try {
      const [taskData, sys] = await Promise.all([api("/api/tasks"), api("/api/system")]);
      state.tasks = taskData.tasks || [];
      if (state.editingId != null && !state.tasks.some((t) => t.id === state.editingId)) {
        state.editingId = null;
      }
      renderTasks();
      renderSummary(taskData.total || 0, taskData.running || 0);
      updatePanelHeader();
      renderSystem(sys);
      if (state.selectedId && !currentTask()) closePanel();
      if (force) {
        if (state.tab === "files") state.filesSig = "";
        if (state.tab === "runs") loadRuns();
      }
      if (state.offline) {
        state.offline = false;
        toast("已重新连接服务");
      }
    } catch (err) {
      if (!state.offline) {
        state.offline = true;
        toast(`服务连接失败：${err.message}`, true);
      }
    }
  }

  /* ---------------- 事件绑定 ---------------- */
  function bindEvents() {
    $("#uploadBtn").addEventListener("click", () => $("#fileInput").click());
    $("#fileInput").addEventListener("change", (e) => uploadFiles(e.target.files));

    const dropzone = $("#dropzone");
    dropzone.addEventListener("click", () => $("#fileInput").click());
    dropzone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        $("#fileInput").click();
      }
    });
    ["dragenter", "dragover"].forEach((type) =>
      dropzone.addEventListener(type, (e) => {
        e.preventDefault();
        dropzone.classList.add("drag");
      })
    );
    ["dragleave", "drop"].forEach((type) =>
      dropzone.addEventListener(type, (e) => {
        e.preventDefault();
        dropzone.classList.remove("drag");
      })
    );
    dropzone.addEventListener("drop", (e) => uploadFiles(e.dataTransfer.files));

    $("#taskList").addEventListener("click", (e) => {
      const actionEl = e.target.closest("[data-action]");
      if (!actionEl) return;
      const card = actionEl.closest(".task-card");
      if (!card) return;
      const id = Number(card.dataset.id);
      const action = actionEl.dataset.action;
      if (action === "open") return openPanel(id);
      if (action === "config") return openConfig(id);
      if (action === "cancel-config") return closeConfig();
      doAction(id, action, actionEl);
    });

    $("#taskList").addEventListener("submit", (e) => {
      const form = e.target.closest(".task-config");
      if (!form) return;
      e.preventDefault();
      saveConfig(Number(form.dataset.id), form);
    });

    $("#detailPanel").addEventListener("click", (e) => {
      if (e.target.closest("[data-panel='close']")) return closePanel();
      const pauseBtn = e.target.closest("[data-panel='toggle-pause']");
      if (pauseBtn) {
        state.logPaused = !state.logPaused;
        pauseBtn.textContent = state.logPaused ? "继续" : "暂停";
        if (!state.logPaused) pollLog();
        return;
      }
      const tabBtn = e.target.closest("[data-tab]");
      if (tabBtn) {
        const tab = tabBtn.dataset.tab;
        if (tab === state.tab) return;
        state.tab = tab;
        renderPanel();
        return;
      }
    });

    $("#detailPanel").addEventListener("change", (e) => {
      if (e.target.id === "autoScroll") state.autoScroll = e.target.checked;
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && state.selectedId) closePanel();
    });
  }

  function init() {
    const now = new Date();
    const week = "日一二三四五六";
    $("#dateline").textContent =
      `第 001 期 · ${now.getFullYear()}年${now.getMonth() + 1}月${now.getDate()}日 · 星期${week[now.getDay()]}`;
    renderPanel();
    bindEvents();
    refreshAll();
    setInterval(refreshAll, 2000);
  }

  init();
})();
