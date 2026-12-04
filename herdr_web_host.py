#!/usr/bin/env python3
"""Single-port localhost Web Console & REST/SSE gateway for Herdr + Synapse v2.3.

Security properties:
- Strictly binds loopback (`127.0.0.1` / `localhost` / `::1`) unless `--allow-non-local` is set.
- Requires Bearer token or `HttpOnly; SameSite=Strict` signed session cookie on every control endpoint.
- Never echoes raw secrets into `.synapse/` project logs; stores token in `~/.herdr-pi-seal/web_host.token`.
- Never accepts arbitrary shell commands; exposes allowlisted Herdr pane/agent controls and typed Synapse actions.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import pathlib
import sys
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

ROOT_DIR = pathlib.Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.protocol import ensure_project_dirs, load_state
from core.web_bridge import (
    RunnerFn,
    _default_herdr_runner,
    collect_host_snapshot,
    load_or_create_web_token,
    make_session_cookie,
    read_allowed_project_file,
    read_pane_screen,
    run_synapse_user_action,
    send_pane_action,
    validate_bind_host,
    verify_session_cookie,
    verify_token,
)

COOKIE_NAME = "herdr_web_session"

HTML_CONSOLE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1" />
<title>Herdr + Synapse v2.3 Remote Console</title>
<style>
  :root {
    --bg: #0f111a; --panel: #171a26; --panel2: #1e2233; --border: #2c324a;
    --text: #e2e8f0; --muted: #94a3b8; --accent: #7aa2f7; --green: #9ece6a;
    --amber: #e0af68; --red: #f7768e; --purple: #bb9af7; --cyan: #7dcfff;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); }
  a { color: var(--cyan); }
  .hidden { display: none !important; }
  .topbar {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px;
    padding: 10px 14px; background: var(--panel); border-bottom: 1px solid var(--border); position: sticky; top: 0; z-index: 20;
  }
  .brand { font-weight: 700; font-size: 15px; display: flex; align-items: center; gap: 8px; }
  .dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; background: var(--muted); }
  .dot.ok { background: var(--green); box-shadow: 0 0 8px rgba(158,206,106,.7); }
  .dot.err { background: var(--red); }
  .meta-pills { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 12px; }
  .pill { padding: 3px 8px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--border); color: var(--muted); }
  .pill strong { color: var(--text); }
  .btn {
    border: 1px solid var(--border); background: var(--panel2); color: var(--text);
    padding: 6px 10px; border-radius: 6px; cursor: pointer; font-size: 12px; font-weight: 500;
  }
  .btn:hover { border-color: var(--accent); color: #fff; }
  .btn.primary { background: #2b4480; border-color: var(--accent); color: #fff; }
  .btn.danger { background: #4c1d2b; border-color: var(--red); color: #ffd6de; }
  .btn.sm { padding: 4px 8px; font-size: 11px; }
  input, select, textarea {
    background: #10131e; color: var(--text); border: 1px solid var(--border); border-radius: 6px;
    padding: 7px 9px; font-size: 13px; width: 100%; font-family: inherit;
  }
  textarea { font-family: var(--mono); resize: vertical; }
  .mobile-nav { display: none; gap: 6px; padding: 8px 12px; background: var(--panel); border-bottom: 1px solid var(--border); }
  .layout { display: grid; grid-template-columns: 1.25fr 0.95fr; gap: 12px; padding: 12px; max-width: 1700px; margin: 0 auto; }
  @media (max-width: 1020px) {
    .mobile-nav { display: flex; }
    .layout { grid-template-columns: 1fr; }
    .col.mob-hide { display: none; }
  }
  .card { background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 12px; margin-bottom: 12px; }
  .card-title { font-size: 13px; font-weight: 700; text-transform: uppercase; letter-spacing: .04em; color: var(--cyan); margin: 0 0 10px; display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .pane-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }
  .pane-tab {
    padding: 6px 10px; border-radius: 7px; border: 1px solid var(--border); background: var(--panel2);
    cursor: pointer; font-size: 12px; display: flex; align-items: center; gap: 6px;
  }
  .pane-tab.active { border-color: var(--accent); background: #232c45; }
  .status-badge { font-size: 10px; font-weight: 700; padding: 2px 6px; border-radius: 999px; text-transform: uppercase; }
  .st-idle { background: rgba(158,206,106,.16); color: var(--green); }
  .st-working { background: rgba(224,175,104,.18); color: var(--amber); }
  .st-blocked { background: rgba(247,118,142,.22); color: var(--red); }
  .st-unknown, .st-done { background: rgba(148,163,184,.16); color: var(--muted); }
  .term-box {
    background: #0a0c12; border: 1px solid var(--border); border-radius: 8px; padding: 10px;
    font-family: var(--mono); font-size: 12px; line-height: 1.45; white-space: pre-wrap; word-break: break-word;
    height: 460px; overflow-y: auto; color: #d8dee9;
  }
  .keybar { display: flex; flex-wrap: wrap; gap: 5px; margin: 8px 0; }
  .row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-bottom: 8px; }
  .grow { flex: 1; min-width: 140px; }
  .muted { color: var(--muted); font-size: 12px; }
  .badge-untested { background: rgba(148,163,184,.16); color: var(--muted); }
  .badge-supported { background: rgba(158,206,106,.18); color: var(--green); }
  .badge-contested { background: rgba(224,175,104,.20); color: var(--amber); }
  .badge-falsified { background: rgba(247,118,142,.22); color: var(--red); }
  .item { border-top: 1px solid var(--border); padding: 8px 0; font-size: 12.5px; }
  .item:first-child { border-top: 0; padding-top: 0; }
  .login-wrap { max-width: 420px; margin: 9vh auto; padding: 20px; background: var(--panel); border: 1px solid var(--border); border-radius: 12px; }
  .toast {
    position: fixed; bottom: 16px; right: 16px; padding: 9px 14px; border-radius: 8px; font-size: 12.5px;
    background: #1f2937; border: 1px solid var(--accent); color: #fff; z-index: 90; max-width: 380px;
  }
  .modal-backdrop {
    position: fixed; inset: 0; background: rgba(0,0,0,.72); z-index: 80; display: flex; align-items: center; justify-content: center; padding: 14px;
  }
  .modal {
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px; max-width: 860px; width: 100%;
    max-height: 86vh; display: flex; flex-direction: column; overflow: hidden;
  }
  .modal-head { padding: 10px 14px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; }
  .modal-body { padding: 14px; overflow-y: auto; font-family: var(--mono); font-size: 12px; white-space: pre-wrap; }
</style>
</head>
<body>
<div id="loginView" class="login-wrap hidden">
  <h2 style="margin:0 0 8px">Herdr + Synapse v2.3 远控登录</h2>
  <p class="muted" style="margin:0 0 14px">输入本机 <code>~/.herdr-pi-seal/web_host.token</code> 中的访问令牌（仅写入 HttpOnly 本地会话 Cookie）。</p>
  <form id="loginForm">
    <label class="muted">Access Token</label>
    <input id="tokenInput" type="password" placeholder="粘贴 web_host.token 内容..." autocomplete="current-password" required style="margin:6px 0 12px" />
    <button type="submit" class="btn primary" style="width:100%;padding:9px">解锁远控台</button>
  </form>
  <div id="loginErr" class="muted" style="color:var(--red);margin-top:8px"></div>
</div>

<div id="appView" class="hidden">
  <div class="topbar">
    <div class="brand">
      <span id="connDot" class="dot"></span>
      <span>Herdr + Synapse v2.3</span>
      <span id="sessionTag" class="pill">...</span>
    </div>
    <div class="meta-pills">
      <span class="pill">Daemon: <strong id="daemonAge">-</strong></span>
      <span class="pill">Epoch: <strong id="remoteEpoch">-</strong></span>
      <span class="pill">GPU: <strong id="gpuBind">-</strong></span>
      <button class="btn sm" onclick="refreshAll()">刷新</button>
      <button class="btn sm" id="pollBtn" onclick="togglePoll()">自动刷新: 开</button>
      <button class="btn sm" onclick="logout()">退出</button>
    </div>
  </div>

  <div class="mobile-nav">
    <button class="btn primary grow" id="mobLeftBtn" onclick="setMobTab('left')">终端 Pane</button>
    <button class="btn grow" id="mobRightBtn" onclick="setMobTab('right')">科研状态 &amp; PI 操控</button>
  </div>

  <div class="layout">
    <div id="leftCol" class="col">
      <div class="card">
        <div class="card-title">
          <span>实时终端控制 (Herdr Panes)</span>
          <div class="row" style="margin:0">
            <select id="lineCount" style="width:auto;padding:3px 6px;font-size:11px" onchange="refreshPane()">
              <option value="60">60 行</option>
              <option value="140" selected>140 行</option>
              <option value="320">320 行</option>
            </select>
            <select id="readSource" style="width:auto;padding:3px 6px;font-size:11px" onchange="refreshPane()">
              <option value="recent" selected>recent</option>
              <option value="visible">visible</option>
            </select>
            <label class="muted" style="display:flex;align-items:center;gap:4px;font-size:11px">
              <input id="autoScroll" type="checkbox" checked style="width:auto" /> 滚底
            </label>
          </div>
        </div>
        <div id="paneTabs" class="pane-tabs"></div>
        <div id="termBox" class="term-box">正在连接...</div>
        <div class="keybar">
          <button class="btn sm" onclick="sendKeys(['Enter'])">Enter</button>
          <button class="btn sm" onclick="sendKeys(['Escape'])">Esc</button>
          <button class="btn sm danger" onclick="sendKeys(['C-c'])">Ctrl+C</button>
          <button class="btn sm" onclick="sendKeys(['Tab'])">Tab</button>
          <button class="btn sm" onclick="sendKeys(['Up'])">↑</button>
          <button class="btn sm" onclick="sendKeys(['Down'])">↓</button>
          <button class="btn sm" onclick="sendKeys(['y','Enter'])">y+Enter</button>
          <button class="btn sm" onclick="sendKeys(['1','Enter'])">1+Enter</button>
          <button class="btn sm" onclick="sendKeys(['2','Enter'])">2+Enter</button>
          <button class="btn sm" onclick="focusSelectedPane()">Focus Pane</button>
        </div>
        <div id="fishNote" class="muted hidden" style="margin:4px 0 8px;color:var(--amber)">
          注意：`@fish` 通过 `fish_pane.py` 无头读取 Synapse 收件箱，不走 TUI stdin；给 `@fish` 派任务请用右侧「Synapse 消息 / 门禁」。
        </div>
        <div class="row" style="margin-bottom:4px">
          <textarea id="promptBox" rows="3" placeholder="向当前选中 Agent 发送指令（herdr agent prompt）或原始文本..."></textarea>
        </div>
        <div class="row" style="margin-bottom:0">
          <button class="btn primary" onclick="sendPromptAction('prompt')">发送 Agent Prompt</button>
          <button class="btn" onclick="sendPromptAction('send_text')">发送原始 Text</button>
        </div>
      </div>

      <div class="card">
        <div class="card-title"><span>Synapse 看板直发 (`From: @user`)</span></div>
        <div class="row">
          <select id="synTo" style="width:auto">
            <option value="cat">@cat</option>
            <option value="dragon">@dragon</option>
            <option value="fish">@fish</option>
          </select>
          <select id="synKind" style="width:auto">
            <option value="FYI">FYI</option>
            <option value="INTAKE">INTAKE</option>
            <option value="SURVEY_DISPATCH">SURVEY_DISPATCH</option>
            <option value="SPEC_DISPATCH">SPEC_DISPATCH</option>
            <option value="GATE_APPROVED">GATE_APPROVED</option>
          </select>
          <select id="synPriority" style="width:auto">
            <option value="P1" selected>P1</option>
            <option value="P0">P0</option>
            <option value="P2">P2</option>
          </select>
          <input id="synExp" class="grow" placeholder="Exp ID (可选, 如 idea_dir2)" />
        </div>
        <div class="row">
          <input id="synSummary" placeholder="简洁摘要（必填，会直接写入 BOARD.md 并投递目标收件箱）" />
        </div>
        <div class="row">
          <textarea id="synBody" rows="2" placeholder="正文补充说明（可选）"></textarea>
        </div>
        <button class="btn primary" onclick="sendSynapsePost()">投递 Synapse 消息</button>
      </div>
    </div>

    <div id="rightCol" class="col">
      <div class="card">
        <div class="card-title">
          <span>Formal Idea 状态 &amp; 假设矩阵</span>
          <button class="btn sm primary" onclick="openCompareView()">PI 构造比对卡</button>
        </div>
        <div id="ideaBox" class="muted">加载中...</div>
      </div>

      <div class="card">
        <div class="card-title"><span>Logical Branches &amp; PI Gate</span></div>
        <div id="branchBox" class="muted">加载中...</div>
        <div id="manifestBox" style="margin-top:10px"></div>
      </div>

      <div class="card">
        <div class="card-title"><span>队列状态 &amp; 最近 Artifacts</span></div>
        <div id="queueBox" class="muted" style="margin-bottom:8px"></div>
        <div id="artifactList"></div>
      </div>

      <div class="card">
        <div class="card-title"><span>BOARD.md 最新动态</span></div>
        <div id="boardBox" class="muted">加载中...</div>
      </div>
    </div>
  </div>
</div>

<div id="docModal" class="modal-backdrop hidden" onclick="if(event.target===this)closeModal()">
  <div class="modal">
    <div class="modal-head">
      <strong id="modalTitle">文档预览</strong>
      <button class="btn sm" onclick="closeModal()">关闭</button>
    </div>
    <div id="modalBody" class="modal-body"></div>
  </div>
</div>

<div id="toast" class="toast hidden"></div>

<script>
const state = {
  snap: null,
  selectedPane: "w1:p1",
  polling: true,
  es: null,
  timer: null,
};

function showToast(msg, isErr = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.borderColor = isErr ? "var(--red)" : "var(--accent)";
  el.classList.remove("hidden");
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.add("hidden"), 3200);
}

async function api(url, opts = {}) {
  const headers = Object.assign({"X-Requested-With": "HerdrWebHost"}, opts.headers || {});
  if (opts.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  const res = await fetch(url, Object.assign({}, opts, {headers, credentials: "same-origin"}));
  if (res.status === 401) {
    showLogin();
    throw new Error("Unauthorized");
  }
  const data = await res.json();
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || data.stderr || ("HTTP " + res.status));
  }
  return data;
}

function showLogin(errMsg = "") {
  document.getElementById("appView").classList.add("hidden");
  document.getElementById("loginView").classList.remove("hidden");
  document.getElementById("loginErr").textContent = errMsg;
  if (state.es) { state.es.close(); state.es = null; }
}

function showApp() {
  document.getElementById("loginView").classList.add("hidden");
  document.getElementById("appView").classList.remove("hidden");
}

document.getElementById("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const token = document.getElementById("tokenInput").value.trim();
  try {
    await api("/api/login", {method: "POST", body: JSON.stringify({token})});
    document.getElementById("tokenInput").value = "";
    showApp();
    await refreshAll();
    startLiveUpdates();
  } catch (err) {
    document.getElementById("loginErr").textContent = err.message;
  }
});

async function logout() {
  await fetch("/api/logout", {method: "POST", headers: {"X-Requested-With": "HerdrWebHost"}});
  showLogin("已退出登录");
}

function setMobTab(which) {
  const left = document.getElementById("leftCol");
  const right = document.getElementById("rightCol");
  const lb = document.getElementById("mobLeftBtn");
  const rb = document.getElementById("mobRightBtn");
  if (which === "left") {
    left.classList.remove("mob-hide"); right.classList.add("mob-hide");
    lb.classList.add("primary"); rb.classList.remove("primary");
  } else {
    right.classList.remove("mob-hide"); left.classList.add("mob-hide");
    rb.classList.add("primary"); lb.classList.remove("primary");
  }
}

function paneMetaById(pid) {
  const panes = (state.snap && state.snap.panes) || [];
  return panes.find(p => p.pane_id === pid) || null;
}

function agentForPane(pane) {
  if (!pane) return null;
  const agents = (state.snap && state.snap.agents) || [];
  return agents.find(a => a.pane_id === pane.pane_id) || null;
}

function renderSnapshot(snap) {
  state.snap = snap;
  const dot = document.getElementById("connDot");
  dot.className = "dot " + (snap.herdr_online ? "ok" : "err");
  document.getElementById("sessionTag").textContent = snap.session || "-";
  document.getElementById("remoteEpoch").textContent = String(snap.remote_epoch ?? "-");

  const hb = snap.daemon_heartbeat || {};
  if (hb.updated_at) {
    const dt = new Date(hb.updated_at);
    const sec = Math.max(0, Math.round((Date.now() - dt.getTime()) / 1000));
    document.getElementById("daemonAge").textContent = sec + "s (" + (hb.pid || "?") + ")";
  } else {
    document.getElementById("daemonAge").textContent = "offline";
  }

  const db = snap.dsh_binding || {};
  document.getElementById("gpuBind").textContent = db.bound ? (db.pool_key || "bound") : "unbound/local";

  // Pane tabs
  const tabsEl = document.getElementById("paneTabs");
  tabsEl.innerHTML = "";
  const panes = snap.panes || [];
  if (panes.length && !panes.some(p => p.pane_id === state.selectedPane)) {
    state.selectedPane = panes[0].pane_id;
  }
  panes.forEach(p => {
    const ag = agentForPane(p);
    const agName = (ag && ag.name) ? ("@" + ag.name) : (p.label || p.pane_id);
    const st = (ag && ag.agent_status) || p.agent_status || "unknown";
    const btn = document.createElement("button");
    btn.className = "pane-tab" + (p.pane_id === state.selectedPane ? " active" : "");
    btn.onclick = () => { state.selectedPane = p.pane_id; renderSnapshot(state.snap); refreshPane(); };
    const titleSpan = document.createElement("span");
    titleSpan.textContent = `${agName} (${p.pane_id})`;
    const stSpan = document.createElement("span");
    stSpan.className = `status-badge st-${st}`;
    stSpan.textContent = st;
    btn.appendChild(titleSpan);
    btn.appendChild(stSpan);
    tabsEl.appendChild(btn);
  });

  const selAg = agentForPane(paneMetaById(state.selectedPane));
  const fishNote = document.getElementById("fishNote");
  if (selAg && selAg.name === "fish") fishNote.classList.remove("hidden");
  else fishNote.classList.add("hidden");

  // Formal Idea & Assumptions
  const ideaBox = document.getElementById("ideaBox");
  const rs = snap.research || {};
  const ai = rs.active_idea;
  if (!rs.initialized || !ai) {
    ideaBox.textContent = "未初始化 .synapse/research Formal Idea。";
  } else {
    ideaBox.innerHTML = "";
    const head = document.createElement("div");
    head.style.marginBottom = "6px";
    head.innerHTML = `<strong></strong> <span class="pill">Integrity: <strong></strong></span>`;
    head.querySelector("strong").textContent = `${ai.idea_id}@v${ai.version} — ${ai.title}`;
    const ig = rs.integrity || {};
    head.querySelectorAll("strong")[1].textContent = ig.ok ? `OK (${ig.checked})` : "FAILED";
    ideaBox.appendChild(head);

    const hyp = document.createElement("div");
    hyp.style.fontSize = "12.5px"; hyp.style.marginBottom = "8px";
    hyp.textContent = "Core Hypothesis: " + ai.core_hypothesis;
    ideaBox.appendChild(hyp);

    const astat = rs.assumptions_status || {};
    (ai.assumptions || []).forEach(a => {
      const row = document.createElement("div");
      row.className = "item";
      const stVal = (astat[a.id] && astat[a.id].status) || "untested";
      const b = document.createElement("span");
      b.className = `status-badge badge-${stVal}`;
      b.textContent = `${a.id}: ${stVal}`;
      const txt = document.createElement("span");
      txt.style.marginLeft = "6px";
      txt.textContent = a.statement || "";
      row.appendChild(b); row.appendChild(txt);
      ideaBox.appendChild(row);
    });
  }

  // Branches & Manifests
  const brBox = document.getElementById("branchBox");
  brBox.innerHTML = "";
  (rs.branches || []).forEach(b => {
    const div = document.createElement("div");
    div.className = "item";
    const top = document.createElement("div");
    top.style.display = "flex"; top.style.justifyContent = "space-between"; top.style.gap = "8px"; top.style.alignItems = "center";
    const info = document.createElement("div");
    info.innerHTML = `<code></code> <span class="pill"></span> — <span></span>`;
    info.querySelector("code").textContent = b.branch_id;
    info.querySelector(".pill").textContent = b.status;
    info.querySelectorAll("span")[1].textContent = b.title;
    top.appendChild(info);
    if ((snap.host_capabilities || {}).allow_pi_evolve) {
      const actBtn = document.createElement("button");
      actBtn.className = "btn sm";
      actBtn.textContent = "PI 裁决";
      actBtn.onclick = () => promptBranchDecision(b.branch_id);
      top.appendChild(actBtn);
    }
    div.appendChild(top);
    brBox.appendChild(div);
  });

  const manBox = document.getElementById("manifestBox");
  manBox.innerHTML = "";
  const mans = snap.manifests || [];
  if (mans.length) {
    const mh = document.createElement("div");
    mh.className = "muted"; mh.style.marginBottom = "4px"; mh.textContent = "Experiment Manifests:";
    manBox.appendChild(mh);
    mans.slice(0, 6).forEach(m => {
      const d = document.createElement("div");
      d.className = "item";
      d.style.display = "flex"; d.style.justifyContent = "space-between"; d.style.alignItems = "center"; d.style.gap = "8px";
      const sp = document.createElement("span");
      sp.textContent = `${m.experiment_id} [${m.tier}] ${m.stage} | gate=${m.gate_approved ? "Y" : "N"} | audit=${m.audit_verdict}`;
      d.appendChild(sp);
      if (!m.gate_approved && m.tier === "T2" && !(snap.host_capabilities || {}).read_only) {
        const gb = document.createElement("button");
        gb.className = "btn sm primary";
        gb.textContent = "PI Gate Approve";
        gb.onclick = () => approveGate(m.experiment_id);
        d.appendChild(gb);
      }
      manBox.appendChild(d);
    });
  }

  // Queues & Artifacts
  const qBox = document.getElementById("queueBox");
  const qParts = Object.entries(snap.queues || {}).map(([k, v]) => `@${k}: ${v.pending} pending (${v.total} total)`);
  qBox.textContent = qParts.join("  |  ") || "(none)";

  const artEl = document.getElementById("artifactList");
  artEl.innerHTML = "";
  (snap.recent_artifacts || []).slice(0, 10).forEach(a => {
    const btn = document.createElement("button");
    btn.className = "btn sm"; btn.style.margin = "2px 4px 2px 0";
    btn.textContent = a.name;
    btn.onclick = () => openArtifact(a.rel_path, a.name);
    artEl.appendChild(btn);
  });

  // Board
  const bBox = document.getElementById("boardBox");
  bBox.innerHTML = "";
  (snap.board_recent || []).slice(0, 12).forEach(it => {
    const d = document.createElement("div");
    d.className = "item";
    const h = document.createElement("div");
    h.style.color = "var(--accent)"; h.style.fontWeight = "600";
    h.textContent = it.header;
    const s = document.createElement("div");
    s.textContent = it.summary;
    d.appendChild(h); d.appendChild(s);
    bBox.appendChild(d);
  });
}

async function refreshPane() {
  if (!state.selectedPane) return;
  const lines = document.getElementById("lineCount").value;
  const src = document.getElementById("readSource").value;
  try {
    const data = await api(`/api/pane?pane_id=${encodeURIComponent(state.selectedPane)}&lines=${lines}&source=${src}`);
    const box = document.getElementById("termBox");
    const wasAtBottom = (box.scrollHeight - box.scrollTop - box.clientHeight) < 40;
    box.innerHTML = data.html || "";
    if (document.getElementById("autoScroll").checked || wasAtBottom) {
      box.scrollTop = box.scrollHeight;
    }
  } catch (err) {
    if (err.message !== "Unauthorized") showToast("读取 Pane 失败: " + err.message, true);
  }
}

async function refreshAll() {
  try {
    const snap = await api("/api/snapshot");
    renderSnapshot(snap);
    await refreshPane();
  } catch (err) {
    if (err.message !== "Unauthorized") showToast("刷新失败: " + err.message, true);
  }
}

async function sendKeys(keys) {
  try {
    await api("/api/pane/action", {method: "POST", body: JSON.stringify({action: "send_keys", target: state.selectedPane, keys})});
    showToast("已发送按键 " + keys.join("+"));
    setTimeout(refreshPane, 450);
  } catch (err) { showToast(err.message, true); }
}

async function focusSelectedPane() {
  try {
    await api("/api/pane/action", {method: "POST", body: JSON.stringify({action: "focus", target: state.selectedPane})});
    showToast("已切换焦点至 " + state.selectedPane);
  } catch (err) { showToast(err.message, true); }
}

async function sendPromptAction(action) {
  const box = document.getElementById("promptBox");
  const text = box.value;
  if (!text.trim()) return showToast("请输入内容", true);
  const selAg = agentForPane(paneMetaById(state.selectedPane));
  const target = (action === "prompt" && selAg && selAg.name) ? selAg.name : state.selectedPane;
  try {
    await api("/api/pane/action", {method: "POST", body: JSON.stringify({action, target, text})});
    box.value = "";
    showToast("已发送至 " + target);
    setTimeout(refreshAll, 600);
  } catch (err) { showToast(err.message, true); }
}

async function sendSynapsePost() {
  const summary = document.getElementById("synSummary").value.trim();
  if (!summary) return showToast("请填写 Synapse 消息摘要", true);
  const rs = (state.snap && state.snap.research) || {};
  const ai = rs.active_idea || {};
  const payload = {
    action: "post",
    params: {
      to: document.getElementById("synTo").value,
      kind: document.getElementById("synKind").value,
      priority: document.getElementById("synPriority").value,
      exp: document.getElementById("synExp").value.trim(),
      idea_id: ai.idea_id || "",
      summary,
      body: document.getElementById("synBody").value.trim(),
    }
  };
  try {
    await api("/api/synapse/action", {method: "POST", body: JSON.stringify(payload)});
    document.getElementById("synSummary").value = "";
    document.getElementById("synBody").value = "";
    showToast("Synapse 消息已入队");
    setTimeout(refreshAll, 500);
  } catch (err) { showToast(err.message, true); }
}

async function approveGate(expId) {
  const note = window.prompt(`确认批准 T2 PI Gate (${expId})？可输入审批备注：`, "PI approved via Remote Web Host");
  if (note === null) return;
  try {
    await api("/api/synapse/action", {method: "POST", body: JSON.stringify({action: "gate_approve", params: {exp: expId, note}})});
    showToast("PI Gate 已批准: " + expId);
    refreshAll();
  } catch (err) { showToast(err.message, true); }
}

async function promptBranchDecision(branchId) {
  const dec = window.prompt(`为分支 ${branchId} 选择裁决（SELECT / KEEP-ALIVE / EXPERIMENT / PRUNE）：`, "KEEP-ALIVE");
  if (!dec) return;
  const cleanDec = dec.trim().toUpperCase();
  const expected = `DECIDE ${branchId} ${cleanDec}`;
  const confirm = window.prompt(`PI 物理防误触确认：请输入精确短语：\n${expected}`, "");
  if (!confirm) return;
  try {
    await api("/api/synapse/action", {method: "POST", body: JSON.stringify({action: "branch_decide", params: {branch_id: branchId, decision: cleanDec, confirm: confirm.trim()}})});
    showToast("分支裁决已保存");
    refreshAll();
  } catch (err) { showToast(err.message, true); }
}

async function openCompareView() {
  try {
    const res = await api("/api/synapse/action", {method: "POST", body: JSON.stringify({action: "compare_view", params: {}})});
    const out = JSON.parse(res.stdout || "{}");
    const rel = out.file ? out.file.replace(/\\/g, "/").split(".synapse/")[1] : "";
    if (rel) await openArtifact(".synapse/" + rel, "PI Construction 比对卡片");
    else showToast("已生成比对卡片");
  } catch (err) { showToast(err.message, true); }
}

async function openArtifact(relPath, title) {
  try {
    const data = await api(`/api/artifact?path=${encodeURIComponent(relPath)}`);
    document.getElementById("modalTitle").textContent = title || data.path;
    document.getElementById("modalBody").textContent = data.content;
    document.getElementById("docModal").classList.remove("hidden");
  } catch (err) { showToast("打开文档失败: " + err.message, true); }
}

function closeModal() { document.getElementById("docModal").classList.add("hidden"); }

function startLiveUpdates() {
  if (state.es) state.es.close();
  if (!state.polling) return;
  const es = new EventSource("/api/stream");
  es.addEventListener("tick", async () => {
    if (!state.polling) return;
    await refreshAll();
  });
  es.onerror = () => {
    document.getElementById("connDot").className = "dot err";
  };
  state.es = es;
}

function togglePoll() {
  state.polling = !state.polling;
  document.getElementById("pollBtn").textContent = "自动刷新: " + (state.polling ? "开" : "关");
  if (state.polling) { refreshAll(); startLiveUpdates(); }
  else if (state.es) { state.es.close(); state.es = null; }
}

(async function boot() {
  try {
    const snap = await api("/api/snapshot");
    showApp();
    renderSnapshot(snap);
    await refreshPane();
    startLiveUpdates();
  } catch (_) {
    showLogin();
  }
})();
</script>
</body>
</html>
"""


@dataclass
class HostConfig:
    project: pathlib.Path
    session: str
    synapse_py: pathlib.Path
    token: str
    token_path: pathlib.Path
    read_only: bool = False
    allow_pi_evolve: bool = True
    no_auth: bool = False
    runner: RunnerFn = _default_herdr_runner
    sse_interval_sec: float = 2.0


class HerdrWebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], RequestHandlerClass: type[BaseHTTPRequestHandler], config: HostConfig) -> None:
        self.config = config
        self.stop_event = threading.Event()
        super().__init__(server_address, RequestHandlerClass)

    def shutdown(self) -> None:
        self.stop_event.set()
        super().shutdown()


class HerdrRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: HerdrWebServer

    def log_message(self, format: str, *args: Any) -> None:
        return  # Keep stdout/logs clean; never emit sensitive query/auth headers

    def _send_bytes(self, code: int, body: bytes, content_type: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, code: int, payload: dict[str, Any], extra_headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(code, raw, "application/json; charset=utf-8", extra_headers=extra_headers)

    def _read_json_body(self, max_bytes: int = 262_144) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise ValueError("Invalid Content-Length")
        if length <= 0 or length > max_bytes:
            raise ValueError("Request body missing or too large")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _check_auth(self, *, is_mutation: bool = False) -> bool:
        cfg = self.server.config
        if cfg.no_auth:
            return True
        auth_hdr = (self.headers.get("Authorization") or "").strip()
        if auth_hdr.lower().startswith("bearer "):
            if verify_token(auth_hdr[7:].strip(), cfg.token):
                return True
        x_tok = (self.headers.get("X-Herdr-Token") or "").strip()
        if x_tok and verify_token(x_tok, cfg.token):
            return True
        raw_cookie = self.headers.get("Cookie") or ""
        if raw_cookie:
            jar = cookies.SimpleCookie()
            try:
                jar.load(raw_cookie)
            except Exception:
                return False
            morsel = jar.get(COOKIE_NAME)
            if morsel and verify_session_cookie(morsel.value, cfg.token):
                if is_mutation and (self.headers.get("X-Requested-With") or "") != "HerdrWebHost":
                    return False
                return True
        return False

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        cfg = self.server.config

        if path == "/api/health":
            self._send_json(200, {"ok": True, "service": "herdr-web-host", "auth_required": not cfg.no_auth, "session": cfg.session})
            return

        if path == "/":
            url_tokens = qs.get("token")
            if url_tokens and verify_token(url_tokens[0].strip(), cfg.token):
                cookie_val = make_session_cookie(cfg.token)
                self._send_bytes(
                    302,
                    b"",
                    "text/plain; charset=utf-8",
                    extra_headers={
                        "Location": "/",
                        "Set-Cookie": f"{COOKIE_NAME}={cookie_val}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000",
                    },
                )
                return
            self._send_bytes(200, HTML_CONSOLE.encode("utf-8"), "text/html; charset=utf-8")
            return

        if not self._check_auth(is_mutation=False):
            self._send_json(401, {"ok": False, "error": "Authentication required"})
            return

        try:
            if path == "/api/snapshot":
                snap = collect_host_snapshot(
                    cfg.project,
                    session=cfg.session,
                    runner=cfg.runner,
                    read_only=cfg.read_only,
                    allow_pi_evolve=cfg.allow_pi_evolve,
                )
                self._send_json(200, snap)
                return

            if path == "/api/pane":
                pane_id = (qs.get("pane_id") or ["w1:p1"])[0]
                lines = int((qs.get("lines") or ["140"])[0])
                source = (qs.get("source") or ["recent"])[0]
                res = read_pane_screen(cfg.session, pane_id, lines=lines, source=source, runner=cfg.runner)
                self._send_json(200 if res["ok"] else 502, res)
                return

            if path == "/api/artifact":
                rel = (qs.get("path") or [""])[0]
                doc = read_allowed_project_file(cfg.project, rel)
                self._send_json(200, doc)
                return

            if path == "/api/stream":
                self.close_connection = True
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                while not self.server.stop_event.is_set():
                    payload = json.dumps({"ts": int(time.time())}).encode("utf-8")
                    self.wfile.write(b"event: tick\ndata: " + payload + b"\n\n")
                    self.wfile.flush()
                    if self.server.stop_event.wait(cfg.sse_interval_sec):
                        break
                return

            self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})
        except PermissionError as exc:
            self._send_json(403, {"ok": False, "error": str(exc)})
        except FileNotFoundError as exc:
            self._send_json(404, {"ok": False, "error": str(exc)})
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        cfg = self.server.config

        if path == "/api/login":
            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            cand = str(body.get("token") or "").strip()
            if not verify_token(cand, cfg.token):
                self._send_json(401, {"ok": False, "error": "Invalid access token"})
                return
            cookie_val = make_session_cookie(cfg.token)
            self._send_json(
                200,
                {"ok": True},
                extra_headers={"Set-Cookie": f"{COOKIE_NAME}={cookie_val}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000"},
            )
            return

        if path == "/api/logout":
            self._send_json(
                200,
                {"ok": True},
                extra_headers={"Set-Cookie": f"{COOKIE_NAME}=deleted; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"},
            )
            return

        if not self._check_auth(is_mutation=True):
            self._send_json(401, {"ok": False, "error": "Authentication or CSRF header required"})
            return

        try:
            body = self._read_json_body()
            if path == "/api/pane/action":
                if cfg.read_only:
                    raise PermissionError("Server is running in --read-only mode; pane input is disabled.")
                res = send_pane_action(
                    cfg.session,
                    action=str(body.get("action") or ""),
                    target=str(body.get("target") or ""),
                    text=str(body.get("text") or ""),
                    keys=body.get("keys"),
                    runner=cfg.runner,
                )
                self._send_json(200 if res["ok"] else 502, res)
                return

            if path == "/api/synapse/action":
                res = run_synapse_user_action(
                    cfg.project,
                    cfg.synapse_py,
                    action=str(body.get("action") or ""),
                    params=dict(body.get("params") or {}),
                    read_only=cfg.read_only,
                    allow_pi_evolve=cfg.allow_pi_evolve,
                )
                self._send_json(200 if res["ok"] else 400, res)
                return

            self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})
        except PermissionError as exc:
            self._send_json(403, {"ok": False, "error": str(exc)})
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})


def create_web_host_server(
    *,
    project: pathlib.Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    session: str = "",
    token_path: pathlib.Path | None = None,
    rotate_token: bool = False,
    password: str = "",
    no_auth: bool = False,
    allow_non_local: bool = False,
    read_only: bool = False,
    allow_pi_evolve: bool = True,
    runner: RunnerFn = _default_herdr_runner,
    sse_interval_sec: float = 2.0,
) -> HerdrWebServer:
    """Create configured HerdrWebServer instance bound strictly to host:port."""
    bind_host = validate_bind_host(host, allow_non_local=allow_non_local)
    proj = project.resolve()
    ensure_project_dirs(proj)
    st = load_state(proj)
    eff_session = session or str(st.get("session") or "root-research-v2")
    tp, token = load_or_create_web_token(token_path, rotate=rotate_token, password=password)
    cfg = HostConfig(
        project=proj,
        session=eff_session,
        synapse_py=ROOT_DIR / "synapse.py",
        token=token,
        token_path=tp,
        read_only=read_only,
        allow_pi_evolve=allow_pi_evolve,
        no_auth=no_auth,
        runner=runner,
        sse_interval_sec=sse_interval_sec,
    )
    return HerdrWebServer((bind_host, int(port)), HerdrRequestHandler, cfg)


def main() -> int:
    p = argparse.ArgumentParser(description="Host Herdr + Synapse v2.3 on a localhost TCP port for external forwarding")
    p.add_argument("--project", required=True, help="Research repository root (containing .synapse/)")
    p.add_argument("--host", default="127.0.0.1", help="Bind IP (default 127.0.0.1)")
    p.add_argument("--port", type=int, default=8765, help="Bind port (default 8765)")
    p.add_argument("--session", default="", help="Herdr session name override")
    p.add_argument("--token-file", default="", help="Optional path to web_host.token")
    p.add_argument("--password", default="", help="Set/use a custom persistent password instead of random token")
    p.add_argument("--no-auth", action="store_true", help="Disable login auth (ONLY for WireGuard/trusted tunnels)")
    p.add_argument("--rotate-token", action="store_true", help="Rotate access token before starting")
    p.add_argument("--print-token", action="store_true", help="Print access token on stdout once (use carefully)")
    p.add_argument("--read-only", action="store_true", help="Disable all Herdr/Synapse mutating actions")
    p.add_argument("--no-pi-evolve", action="store_true", help="Disable branch-decide/pi-construct via web console")
    p.add_argument("--allow-non-local", action="store_true", help="Explicitly allow binding non-loopback address")
    args = p.parse_args()

    tp = pathlib.Path(args.token_file).resolve() if args.token_file else None
    srv = create_web_host_server(
        project=pathlib.Path(args.project),
        host=args.host,
        port=args.port,
        session=args.session,
        token_path=tp,
        rotate_token=bool(args.rotate_token),
        password=str(args.password or ""),
        no_auth=bool(args.no_auth),
        allow_non_local=bool(args.allow_non_local),
        read_only=bool(args.read_only),
        allow_pi_evolve=not bool(args.no_pi_evolve),
    )
    addr_host, addr_port = srv.server_address[:2]
    print(f"[herdr-web-host] Listening on http://{addr_host}:{addr_port}/ (session={srv.config.session})", flush=True)
    print(f"[herdr-web-host] Project: {srv.config.project}", flush=True)
    if srv.config.no_auth:
        print("[herdr-web-host] Auth: DISABLED (--no-auth; trusted WireGuard/tunnel mode)", flush=True)
    else:
        print(f"[herdr-web-host] Token File: {srv.config.token_path} (read-only={srv.config.read_only})", flush=True)
    print(f"[herdr-web-host] Port-forward target: 127.0.0.1:{addr_port}", flush=True)
    if args.print_token and not srv.config.no_auth:
        print(f"[herdr-web-host] Access Token: {srv.config.token}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[herdr-web-host] Shutting down...", flush=True)
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
