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

function badges(labels) {
  return (labels || []).map((lab) => `<span class="badge ${badgeClass(lab)}">${esc(lab.replace(/^\[|\]$/g, ""))}</span>`).join("");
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
      .map((s) => `<p class="seg-p${s.code ? " code" : ""}">${textToHtml(s.text || "")} ${badges(s.labels)}</p>`).join("");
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
  $("tab-chat").classList.toggle("hidden", name !== "chat");
  $("tab-data").classList.toggle("hidden", name !== "data");
  if (name === "data") loadData();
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
