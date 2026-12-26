// BA coaching assistant: web UI (D59). Plain JS, no build step. All text goes in through textContent or escaped
// HTML, so a message can never inject markup. Labels and citations come from the server already rendered by code.
"use strict";

const $ = (id) => document.getElementById(id);
const state = { me: null, mode: "login", viewing: null, sending: false };
const EMERGENCY = "If you are in danger, call 112 (India), Tele-MANAS 14416, or your local emergency number.";

// ------------------------------------------------------------------ http
async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || "GET",
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
    credentials: "same-origin",
  });
  if (res.status === 401 && path !== "/api/login") { showLogin(); throw new Error("Please log in."); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    throw new Error(Array.isArray(d) ? d.map((x) => x.msg).join("; ") : d || `Request failed (${res.status})`);
  }
  return data;
}

// ------------------------------------------------------------------ rendering helpers
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function inline(md) {            // escaped text + **bold** only
  return esc(md).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
}

function textToHtml(text) {      // paragraphs, "- " bullet lists, line breaks
  const lines = String(text).split(/\n/);
  let html = "", list = false;
  for (const raw of lines) {
    const line = raw.trimEnd();
    const m = line.match(/^\s*[-•*]\s+(.*)$/);
    if (m) { if (!list) { html += "<ul>"; list = true; } html += `<li>${inline(m[1])}</li>`; continue; }
    if (list) { html += "</ul>"; list = false; }
    if (line.trim()) html += inline(line) + "<br>";
  }
  if (list) html += "</ul>";
  return html.replace(/(<br>)+$/, "");
}

function badgeClass(label) {
  const l = label.replace(/^\[|\]$/g, "");
  if (l.startsWith("BA guide")) return "ba";
  if (l.startsWith("User record")) return "rec";
  if (l.startsWith("Chat")) return "chat";
  if (l.startsWith("Guardrail")) return "guard";
  return "";
}

function badges(labels, links) {
  return (labels || []).map((lab, i) => {
    const text = esc(lab.replace(/^\[|\]$/g, "")), url = (links || [])[i];     // a BA guide opens at the cited page
    return url
      ? `<a class="badge ${badgeClass(lab)}" href="${esc(url)}" target="_blank" rel="noopener" title="Open this page of the guide">${text} ↗</a>`
      : `<span class="badge ${badgeClass(lab)}">${text}</span>`;
  }).join("");
}

function messageEl(m) {
  const row = document.createElement("div");
  row.className = `msg ${m.role}` + (m.tone ? ` ${m.tone}` : "");
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  if (m.role === "assistant") {
    const av = document.createElement("div");
    av.className = "avatar"; av.textContent = "🌱";
    row.appendChild(av);
    const segs = m.segments && m.segments.length ? m.segments : [{ text: m.text, labels: [] }];
    bubble.innerHTML = segs.filter((s) => (s.text || "").trim() || (s.labels || []).length)
      .map((s) => `<p class="seg-p${s.code ? " code" : ""}">${textToHtml(s.text || "")} ${badges(s.labels, s.links)}</p>`).join("");
  } else {
    bubble.textContent = m.text;
  }
  row.appendChild(bubble);
  return row;
}

function renderMessages(msgs) {
  const box = $("messages");
  box.innerHTML = "";
  if (!msgs.length) {
    box.innerHTML = `<div class="welcome"><div class="logo">🌱</div><h3>How are you doing today?</h3>
      <p>Tell me what you did, what you planned, or how you feel. I can suggest small, doable steps from Behavioral Activation and remember what you share.</p></div>`;
    return;
  }
  let prevDay = null;
  for (const m of msgs) {
    if (m.day && m.day !== prevDay) {
      const d = document.createElement("div");
      d.className = "day"; d.innerHTML = `<span>${esc(m.day)}</span>`;
      box.appendChild(d);
      prevDay = m.day;
    }
    box.appendChild(messageEl(m));
  }
  box.scrollTop = box.scrollHeight;
}

function appendMessage(m) {
  const box = $("messages");
  const welcome = box.querySelector(".welcome");
  if (welcome) welcome.remove();
  const days = box.querySelectorAll(".day span");
  const last = days.length ? days[days.length - 1].textContent : null;
  if (m.day && m.day !== last) {
    const d = document.createElement("div");
    d.className = "day"; d.innerHTML = `<span>${esc(m.day)}</span>`;
    box.appendChild(d);
  }
  box.appendChild(messageEl(m));
  box.scrollTop = box.scrollHeight;
}

// ------------------------------------------------------------------ views
function showLogin() {
  $("app-view").classList.add("hidden");
  $("login-view").classList.remove("hidden");
}

async function showApp() {
  state.me = await api("/api/me");
  $("login-view").classList.add("hidden");
  $("app-view").classList.remove("hidden");
  $("who").textContent = `Signed in as ${state.me.username}`;
  $("app-date").value = state.me.app_date;
  markDateChip();
  $("country").innerHTML = state.me.countries.map((c) => `<option ${c === state.me.country ? "selected" : ""}>${c}</option>`).join("");
  $("console-link").href = state.me.console_url;
  setSafety(state.me.risk_state);
  await loadChat();
}

function setSafety(risk) {
  $("safety").classList.toggle("hidden", risk === "none");
  $("safe-btn").disabled = false;
  $("safe-btn").textContent = "I'm safe right now";
}

function markDateChip() {
  document.querySelectorAll("[data-date]").forEach((b) => b.classList.toggle("active",
    b.dataset.date === state.me.app_date || (!b.dataset.date && state.me.app_date === state.me.real_date)));
}

async function loadChat() {
  state.viewing = null;
  $("viewing").classList.add("hidden");
  $("composer").classList.remove("hidden");
  const data = await api("/api/chat");
  renderMessages(data.messages);
  await loadChats();
}

async function loadChats() {
  const { chats } = await api("/api/chats");
  const ul = $("chat-list");
  ul.innerHTML = "";
  if (!chats.length) { ul.innerHTML = `<li class="empty">No chats yet.</li>`; return; }
  for (const c of chats) {
    const li = document.createElement("li");
    li.className = c.id === state.viewing ? "active" : "";
    li.innerHTML = `<div class="t">${esc(c.title)}</div><div class="w">${esc(c.when)} · ${c.n_messages} msgs${c.current ? ' · <span class="cur">current</span>' : ""}</div>`;
    li.onclick = () => (c.current ? loadChat() : viewChat(c));
    ul.appendChild(li);
  }
}

async function viewChat(c) {
  const { messages } = await api(`/api/chats/${c.id}`);
  state.viewing = c.id;
  renderMessages(messages);
  $("viewing-text").textContent = `Past chat from ${c.when} (${c.n_messages} messages), shown exactly as it was.`;
  $("viewing").classList.remove("hidden");
  $("composer").classList.add("hidden");
  switchTab("chat");
  loadChats();
}

function switchTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  for (const t of ["chat", "data", "obs", "appr"]) $(`tab-${t}`).classList.toggle("hidden", name !== t);
  document.querySelector(".legend").classList.toggle("hidden", name !== "chat");   // labels only matter in chat
  if (name === "data") loadData();
  if (name === "obs") loadInsight("obs", "/api/observability");
  if (name === "appr") loadInsight("appr", "/api/approaches");
}

// ------------------------------------------------------------------ observability and approaches
// The server sends blocks (cards, table, bars, line, note, text, picker, cols, details); every value is escaped.
const SERIES_COLORS = ["#2f7d5b", "#2563eb", "#c2410c", "#7c3aed", "#b45309", "#0e7490", "#be185d", "#4d7c0f"];
const insightTab = {};                  // remembers the open sub-tab per page

function fmt(v) {
  if (v === null || v === undefined) return "";
  if (typeof v === "boolean") return v ? "✓" : "✗";
  if (typeof v === "number") {
    if (Number.isInteger(v)) return v.toLocaleString("en");
    const a = Math.abs(v);
    return a >= 100 ? v.toFixed(0) : a >= 1 ? v.toFixed(2) : a >= 0.01 ? v.toFixed(3) : v.toPrecision(2);
  }
  return String(v);
}

function richText(s) {                  // escaped text with **bold**, *italic* and `code`
  return esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\*(.+?)\*/g, "<i>$1</i>")
    .replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\n/g, "<br>");
}

function heading(b) { return b.title ? `<h3 class="blk-title">${esc(b.title)}</h3>` : ""; }
function caption(b) { return b.caption ? `<p class="hint">${richText(b.caption)}</p>` : ""; }

function tableHtml(b) {
  if (!b.rows.length) return `${heading(b)}<p class="hint">No rows.</p>`;
  const cols = Object.keys(b.rows[0]);
  const head = cols.map((c) => `<th>${esc(c)}</th>`).join("");
  const body = b.rows.map((r) => `<tr>${cols.map((c) => {
    const v = r[c];
    const cls = typeof v === "number" ? ' class="num"' : typeof v === "boolean" ? ` class="${v ? "yes" : "no"}"` : "";
    return `<td${cls}>${esc(fmt(v))}</td>`;
  }).join("")}</tr>`).join("");
  return `${heading(b)}<div class="table-wrap"><table class="table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>${caption(b)}`;
}

function legend(names) {
  return `<div class="series-legend">${names.map((n, i) =>
    `<span><i style="background:${SERIES_COLORS[i % SERIES_COLORS.length]}"></i>${esc(n)}</span>`).join("")}</div>`;
}

function barsHtml(b) {
  const names = Object.keys(b.series);
  const all = names.flatMap((n) => b.series[n]).filter((v) => v !== null);
  const max = Math.max(...all, 0) || 1;
  const groups = b.labels.map((lab, i) => `<div class="bar-group"><div class="bar-label">${esc(lab)}</div><div class="bar-stack">${
    names.map((n, j) => {
      const v = b.series[n][i];
      const w = v === null ? 0 : Math.max(0.5, (100 * v) / max);
      return `<div class="bar-row"><div class="bar" style="width:${w}%;background:${SERIES_COLORS[j % SERIES_COLORS.length]}"></div><span>${esc(fmt(v))}</span></div>`;
    }).join("")}</div></div>`).join("");
  return `${heading(b)}${names.length > 1 ? legend(names) : ""}<div class="bars">${groups}</div>${caption(b)}`;
}

function lineHtml(b) {
  const names = Object.keys(b.series), n = b.x.length;
  const vals = names.flatMap((k) => b.series[k]).filter((v) => v !== null);
  if (!vals.length) return `${heading(b)}<p class="hint">No values.</p>`;
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (lo === hi) { lo -= 0.5; hi += 0.5; }
  const W = 720, H = 230, L = 52, R = 12, T = 12, B = 34;
  const x = (i) => L + (n === 1 ? (W - L - R) / 2 : (i * (W - L - R)) / (n - 1));
  const y = (v) => T + ((hi - v) * (H - T - B)) / (hi - lo);
  let svg = "";
  for (let k = 0; k <= 4; k++) {
    const v = lo + ((hi - lo) * k) / 4;
    svg += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" class="grid"/><text x="${L - 6}" y="${y(v) + 4}" class="axis" text-anchor="end">${esc(fmt(v))}</text>`;
  }
  [0, n - 1].filter((i, j, a) => a.indexOf(i) === j).forEach((i) => {
    svg += `<text x="${x(i)}" y="${H - 10}" class="axis" text-anchor="${i === 0 && n > 1 ? "start" : "end"}">${esc(b.x[i].slice(0, 10))}</text>`;
  });
  names.forEach((k, j) => {
    const c = SERIES_COLORS[j % SERIES_COLORS.length];
    const pts = b.series[k].map((v, i) => (v === null ? null : [x(i), y(v), v, b.x[i]])).filter(Boolean);
    if (pts.length > 1) svg += `<polyline fill="none" stroke="${c}" stroke-width="2" points="${pts.map((p) => `${p[0]},${p[1]}`).join(" ")}"/>`;
    svg += pts.map((p) => `<circle cx="${p[0]}" cy="${p[1]}" r="3.5" fill="${c}"><title>${esc(k)} · ${esc(p[3])} · ${esc(fmt(p[2]))}</title></circle>`).join("");
  });
  return `${heading(b)}${legend(names)}<svg class="line-chart" viewBox="0 0 ${W} ${H}" role="img">${svg}</svg>`;
}

function renderBlocks(container, blocks) {
  for (const b of blocks) {
    const el = document.createElement("div");
    el.className = `blk blk-${b.kind}`;
    if (b.kind === "cards") {
      el.innerHTML = b.items.map((c) => `<div class="metric"><div class="m-label">${esc(c.label)}</div>
        <div class="m-value">${esc(fmt(c.value))}</div>${c.sub ? `<div class="m-sub">${esc(c.sub)}</div>` : ""}</div>`).join("");
    } else if (b.kind === "table") el.innerHTML = tableHtml(b);
    else if (b.kind === "bars") el.innerHTML = barsHtml(b);
    else if (b.kind === "line") el.innerHTML = lineHtml(b);
    else if (b.kind === "note") el.innerHTML = `${heading(b)}<div class="note ${esc(b.tone)}">${richText(b.body)}</div>`;
    else if (b.kind === "text") el.innerHTML = `${heading(b)}<div class="prose">${richText(b.body)}</div>`;
    else if (b.kind === "cols") { el.className += " cols"; b.items.forEach((it) => { const c = document.createElement("div"); renderBlocks(c, [it]); el.appendChild(c); }); }
    else if (b.kind === "details") {
      const det = document.createElement("details");
      det.innerHTML = `<summary>${esc(b.title)}</summary>`;
      const inner = document.createElement("div"); renderBlocks(inner, b.blocks); det.appendChild(inner);
      el.appendChild(det);
    } else if (b.kind === "picker") {
      const names = Object.keys(b.options);
      el.innerHTML = `<label class="picker">${esc(b.title)} <select>${names.map((n) =>
        `<option ${n === b.default ? "selected" : ""}>${esc(n)}</option>`).join("")}</select></label>`;
      const body = document.createElement("div");
      const show = (n) => { body.innerHTML = ""; renderBlocks(body, b.options[n] || []); };
      el.querySelector("select").addEventListener("change", (e) => show(e.target.value));
      el.appendChild(body);
      show(b.default || names[0]);
    }
    container.appendChild(el);
  }
}

async function loadInsight(key, path) {
  const box = $(`tab-${key}`);
  if (!box.dataset.loaded) box.innerHTML = `<p class="hint">Loading…</p>`;
  let page;
  try { page = await api(path); } catch (e) { box.innerHTML = `<div class="note warn">${esc(e.message)}</div>`; return; }
  box.dataset.loaded = "1";
  box.innerHTML = `<div class="insight-head"><h2>${esc(page.title)}</h2><button class="btn small ghost" data-refresh>Refresh</button></div>
    <p class="hint">${richText(page.caption)}</p>`;
  box.querySelector("[data-refresh]").addEventListener("click", () => loadInsight(key, path));
  renderBlocks(box, [page.cards]);
  const nav = document.createElement("nav"); nav.className = "subtabs";
  const body = document.createElement("div"); body.className = "subtab-body";
  const open = (i) => {
    insightTab[key] = i;
    nav.querySelectorAll("button").forEach((x, j) => x.classList.toggle("active", j === i));
    body.innerHTML = ""; renderBlocks(body, page.tabs[i].blocks);
  };
  page.tabs.forEach((t, i) => { const btn = document.createElement("button"); btn.textContent = t.name; btn.onclick = () => open(i); nav.appendChild(btn); });
  box.append(nav, body);
  open(Math.min(insightTab[key] || 0, page.tabs.length - 1));
}

async function loadData() {
  const { facts, history } = await api("/api/data");
  $("facts").innerHTML = facts.length ? facts.map((f) => `<tr><td>${esc(f.type)}</td><td>${esc(f.value)}</td>
      <td><span class="status ${esc(f.status)}">${esc(f.status)}</span></td><td>${esc(f.date)}</td><td>${esc(f.noted)}</td></tr>`).join("")
    : `<tr><td colspan="5" class="hint">Nothing stored yet.</td></tr>`;
  $("history").innerHTML = history.map((f) => `<tr class="${f.is_current ? "" : "old"}"><td>${f.id}</td><td>${esc(f.fact_type)}</td>
      <td>${esc(f.value_text)}</td><td><span class="status ${esc(f.status)}">${esc(f.status)}</span></td><td>${esc(f.event_date || "")}</td>
      <td>${f.is_current ? "yes" : "no"}</td><td>${esc(f.change_kind)}</td></tr>`).join("");
}

// ------------------------------------------------------------------ send a message
async function send(text) {
  if (state.sending || !text.trim()) return;
  state.sending = true;
  $("send").disabled = true;
  appendMessage({ role: "user", text, day: "Today" });          // a new message is always on the app's today
  const typing = document.createElement("div");
  typing.className = "msg assistant typing";
  typing.innerHTML = `<div class="avatar">🌱</div><div class="bubble"><span class="dots"><span></span><span></span><span></span></span></div>`;
  $("messages").appendChild(typing);
  $("messages").scrollTop = $("messages").scrollHeight;
  try {
    const id = window.crypto && crypto.randomUUID ? crypto.randomUUID() : undefined;    // only on https/localhost
    const r = await api("/api/chat", { method: "POST", body: { text, client_turn_id: id } });
    typing.remove();
    appendMessage(r.assistant);
    setSafety(r.risk_state);
    loadChats();
  } catch (e) {
    typing.remove();
    appendMessage({ role: "assistant", tone: "error", segments: [{ text: e.message, labels: [] }, { text: EMERGENCY, labels: [], code: true }] });
  } finally {
    state.sending = false;
    $("send").disabled = false;
    $("input").focus();
  }
}

// ------------------------------------------------------------------ events
document.querySelectorAll("[data-auth]").forEach((b) => b.addEventListener("click", () => {
  state.mode = b.dataset.auth;
  document.querySelectorAll("[data-auth]").forEach((x) => x.classList.toggle("active", x === b));
  $("country-row").classList.toggle("hidden", state.mode !== "signup");
  $("auth-submit").textContent = state.mode === "signup" ? "Create account" : "Log in";
  $("auth-error").textContent = "";
}));

document.querySelectorAll("[data-demo]").forEach((b) => b.addEventListener("click", () => {
  const [u, p] = b.dataset.demo.split("|");
  $("auth-user").value = u; $("auth-pass").value = p;
}));

$("auth-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("auth-error").textContent = "";
  const body = { username: $("auth-user").value.trim(), password: $("auth-pass").value };
  try {
    if (state.mode === "signup") await api("/api/signup", { method: "POST", body: { ...body, country: $("auth-country").value } });
    else await api("/api/login", { method: "POST", body });
    $("auth-pass").value = "";
    await showApp();
  } catch (err) { $("auth-error").textContent = err.message; }
});

$("composer").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("input").value;
  $("input").value = ""; $("input").style.height = "auto";
  send(text);
});
$("input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("composer").requestSubmit(); }
});
$("input").addEventListener("input", () => {
  $("input").style.height = "auto";
  $("input").style.height = Math.min($("input").scrollHeight, 160) + "px";
});

async function setDate(d) {
  const r = await api("/api/date", { method: "POST", body: { date: d || null } });
  state.me.app_date = r.app_date;
  $("app-date").value = r.app_date;
  markDateChip();
  await loadChat();
}
$("app-date").addEventListener("change", () => setDate($("app-date").value));
document.querySelectorAll("[data-date]").forEach((b) => b.addEventListener("click", () => setDate(b.dataset.date)));

$("new-chat").addEventListener("click", async () => {
  await api("/api/new-session", { method: "POST" });
  switchTab("chat");
  await loadChat();
});
$("continue-btn").addEventListener("click", async () => {
  await api(`/api/chats/${state.viewing}/continue`, { method: "POST" });
  await loadChat();
});
$("back-btn").addEventListener("click", loadChat);
$("safe-btn").addEventListener("click", async () => {
  await api("/api/safe", { method: "POST" });
  $("safe-btn").textContent = "Noted";
  $("safe-btn").disabled = true;
});
$("country").addEventListener("change", () => api("/api/country", { method: "POST", body: { country: $("country").value } }));
$("logout").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }); showLogin(); });
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));

$("delete-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!confirm("Delete your account, facts and chats permanently?")) return;
  try {
    await api("/api/data/delete", { method: "POST", body: { confirm_username: $("delete-confirm").value.trim() } });
    showLogin();
  } catch (err) { alert(err.message); }
});

// ------------------------------------------------------------------ start
api("/api/me").then(showApp).catch(showLogin);
