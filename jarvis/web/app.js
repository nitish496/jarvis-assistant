"use strict";
(() => {
const $ = (id) => document.getElementById(id);
const GROUPS = {
  Music:  ["Play a song or playlist", "Pause, resume, skip", "Change the volume"],
  Files:  ["Find files by name", "Read and summarize files", "Create new files", "Delete files (asks first)"],
  Apps:   ["Open any app", "Quit apps"],
  Web:    ["Search the web", "Open websites"],
  System: ["Check CPU, battery and disk", "Set the system volume"],
  Tasks:  ["Add tasks", "List what is due", "Mark tasks complete"],
};
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const S = { state: "idle", detail: "", paused: false, caps: {}, tasks: [], perms: {}, ws: null, retry: 0, talking: false, partial: null };

/* ---------------------------------------------------------------- websocket */
function connect() {
  const ws = new WebSocket(`ws://${location.host}/ws`);
  S.ws = ws;
  ws.onopen = () => { S.retry = 0; setConn("ok", "connected"); };
  ws.onmessage = (e) => { let m; try { m = JSON.parse(e.data); } catch { return; } onEvent(m); };
  ws.onclose = () => {
    if (S.ws !== ws) return;
    setConn("bad", "reconnecting");
    const delay = Math.min(8000, 400 * 2 ** S.retry++);
    setTimeout(connect, delay);
  };
  ws.onerror = () => { try { ws.close(); } catch {} };
}
function send(obj) { if (S.ws && S.ws.readyState === 1) { S.ws.send(JSON.stringify(obj)); return true; } return false; }
function setConn(cls, text) { const c = $("conn"); c.className = "conn " + cls; c.querySelector("span").textContent = text; }

function onEvent(m) {
  switch (m.type) {
    case "snapshot":
      $("feed").innerHTML = ""; $("msgs").innerHTML = ""; $("perms").innerHTML = ""; S.perms = {}; S.partial = null;
      setState(m.state, m.detail);
      (m.activity || []).forEach((a) => addActivity(a, true));
      (m.transcript || []).forEach((t) => addTranscript(t));
      renderCaps(m.capabilities || {});
      setPaused(!!m.listening_paused);
      renderTasks(m.tasks || []);
      (m.permissions || []).forEach(onPermission);
      if (m.stats) renderStats(m.stats);
      break;
    case "state": setState(m.state, m.detail); break;
    case "activity": addActivity(m); break;
    case "transcript": addTranscript(m); break;
    case "permission": onPermission(m); break;
    case "tasks": renderTasks(m.tasks || []); break;
    case "capabilities": renderCaps(m.groups || {}); break;
    case "listening": setPaused(!!m.paused); break;
    case "stats": renderStats(m); break;
    case "stop": S.partial = null; break;
  }
}

/* ---------------------------------------------------------------- state */
const NAMES = { idle: "IDLE", listening: "LISTENING", thinking: "THINKING", speaking: "SPEAKING", waiting_permission: "NEEDS YOUR OK" };
const DEFAULT_DETAIL = { idle: 'Say "Jarvis" or type a command', listening: "I'm listening...", thinking: "Working on it...", speaking: "", waiting_permission: "" };
function setState(state, detail) {
  S.state = state || "idle"; S.detail = detail || "";
  document.body.dataset.state = S.state;
  $("stateName").textContent = NAMES[S.state] || S.state.toUpperCase();
  $("stateDetail").textContent = S.detail || DEFAULT_DETAIL[S.state] || "";
  if (reduceMotion) drawCore(0);
}

/* ---------------------------------------------------------------- activity feed */
const ICONS = { info: "•", tool: "⚙", warn: "⚠", error: "✖", ask: "?" };
function hms(ts) { const d = new Date((ts || Date.now() / 1000) * 1000); return d.toTimeString().slice(0, 8); }
function addActivity(a, bulk) {
  const li = document.createElement("li");
  const kind = ICONS[a.kind] ? a.kind : "info";
  li.className = "k-" + kind;
  const ts = document.createElement("span"); ts.className = "ts"; ts.textContent = hms(a.ts);
  const ic = document.createElement("span"); ic.className = "ic"; ic.textContent = ICONS[kind];
  const tx = document.createElement("span"); tx.className = "tx"; tx.textContent = a.text || "";
  li.append(ts, ic, tx);
  if (a.level) { const lv = document.createElement("span"); lv.className = "lv l" + a.level; lv.textContent = "L" + a.level; lv.title = "Permission level " + a.level; li.append(lv); }
  if (bulk) li.style.animation = "none";
  const feed = $("feed");
  feed.prepend(li);   // snapshot arrives oldest-first, so prepending keeps newest on top
  while (feed.children.length > 200) feed.lastChild.remove();
  $("feedCount").textContent = feed.children.length + " events";
}

/* ---------------------------------------------------------------- permissions */
function onPermission(p) {
  const box = $("perms");
  const old = S.perms[p.id];
  if (p.status !== "pending") { if (old) { old.remove(); delete S.perms[p.id]; } return; }
  if (old) return;
  const card = document.createElement("div"); card.className = "perm"; card.setAttribute("role", "alertdialog");
  const q = document.createElement("div"); q.className = "q"; q.textContent = "Jarvis needs your permission" + (p.tool ? " · " + p.tool : "");
  const s = document.createElement("div"); s.className = "s"; s.textContent = p.summary;
  const row = document.createElement("div"); row.className = "row";
  const a = document.createElement("button"); a.className = "btn allow"; a.textContent = "Allow";
  const d = document.createElement("button"); d.className = "btn deny"; d.textContent = "Deny";
  a.onclick = () => send({ type: "permission", id: p.id, allow: true });
  d.onclick = () => send({ type: "permission", id: p.id, allow: false });
  row.append(a, d); card.append(q, s, row); box.append(card); S.perms[p.id] = card;
  a.focus({ preventScroll: true });
}

/* ---------------------------------------------------------------- capabilities */
function renderCaps(groups) {
  S.caps = groups;
  const box = $("caps");
  if (!box.children.length) {
    for (const g of Object.keys(GROUPS)) {
      const d = document.createElement("div"); d.className = "cap"; d.dataset.g = g;
      d.innerHTML = `<div class="cap-head"><span></span><label class="toggle"><input type="checkbox" aria-label="${g}"><span class="sw"></span></label></div><ul></ul>`;
      d.querySelector("span").textContent = g;
      GROUPS[g].forEach((t) => { const li = document.createElement("li"); li.textContent = t; d.querySelector("ul").append(li); });
      d.querySelector("input").onchange = (e) => send({ type: "capability", group: g, on: e.target.checked });
      box.append(d);
    }
  }
  box.querySelectorAll(".cap").forEach((d) => {
    const on = groups[d.dataset.g] !== false;
    d.querySelector("input").checked = on; d.classList.toggle("off", !on);
  });
}
function setPaused(p) { S.paused = p; $("pause").checked = p; }

/* ---------------------------------------------------------------- tasks */
function renderTasks(tasks) {
  S.tasks = tasks;
  const ul = $("tasks"); ul.innerHTML = "";
  if (!tasks.length) { const li = document.createElement("li"); li.className = "empty"; li.textContent = "No tasks yet."; ul.append(li); return; }
  const today = new Date().toISOString().slice(0, 10);
  for (const t of tasks) {
    const li = document.createElement("li"); if (t.done) li.className = "done";
    const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = !!t.done; cb.setAttribute("aria-label", "Done: " + t.title);
    cb.onchange = () => send({ type: "task_done", id: t.id, done: cb.checked });
    const tt = document.createElement("span"); tt.className = "t"; tt.textContent = t.title;
    li.append(cb, tt);
    if (t.due) { const du = document.createElement("span"); du.className = "due" + (!t.done && String(t.due).slice(0, 10) < today ? " over" : ""); du.textContent = String(t.due).slice(0, 10); li.append(du); }
    const x = document.createElement("button"); x.className = "del"; x.textContent = "×"; x.title = "Delete"; x.setAttribute("aria-label", "Delete " + t.title);
    x.onclick = () => send({ type: "task_delete", id: t.id });
    li.append(x); ul.append(li);
  }
}

/* ---------------------------------------------------------------- stats gauges */
const GAUGES = [["cpu", "CPU"], ["mem", "Memory"], ["bat", "Battery"], ["disk", "Disk"]];
const R = 34, C = 2 * Math.PI * R;
function buildGauges() {
  const box = $("gauges");
  for (const [k, name] of GAUGES) {
    const d = document.createElement("div"); d.className = "gauge"; d.id = "g-" + k;
    d.innerHTML = `<svg viewBox="0 0 84 84"><circle class="track" cx="42" cy="42" r="${R}"/><circle class="val" cx="42" cy="42" r="${R}" transform="rotate(-90 42 42)" stroke-dasharray="${C}" stroke-dashoffset="${C}"/><text x="42" y="49">--</text></svg><div class="name">${name}</div><div class="sub-t">&nbsp;</div>`;
    box.append(d);
  }
}
function gauge(k, pct, sub, invert) {
  const d = $("g-" + k), v = d.querySelector(".val"), t = d.querySelector("text");
  if (pct == null || isNaN(pct)) { t.textContent = "--"; v.style.strokeDashoffset = C; d.querySelector(".sub-t").textContent = sub || "n/a"; return; }
  pct = Math.max(0, Math.min(100, pct));
  v.style.strokeDashoffset = C * (1 - pct / 100);
  const bad = invert ? 100 - pct : pct;
  v.setAttribute("class", "val" + (bad >= 90 ? " crit" : bad >= 75 ? " warn" : ""));
  t.textContent = Math.round(pct) + "%"; d.querySelector(".sub-t").textContent = sub || "";
}
function renderStats(s) {
  gauge("cpu", s.cpu_percent, "");
  gauge("mem", s.memory_percent, s.memory_used_gb != null ? `${s.memory_used_gb} / ${s.memory_total_gb} GB` : "");
  gauge("bat", s.battery_percent, s.battery_percent == null ? "no battery" : (s.battery_charging ? "charging" : "on battery"), true);
  gauge("disk", s.disk_percent, s.disk_free_gb != null ? `${s.disk_free_gb} GB free` : "");
}

/* ---------------------------------------------------------------- chat */
function addTranscript(t) {
  const msgs = $("msgs");
  const role = t.role === "user" ? "user" : "jarvis";
  if (role === "jarvis" && S.partial) { S.partial.remove(); S.partial = null; }   // final (or newer partial) replaces the old partial
  const b = document.createElement("div"); b.className = "bubble " + role + (t.final === false ? " partial" : "");
  b.textContent = t.text;
  if (t.source && role === "user" && t.source !== "typed") { const sm = document.createElement("small"); sm.textContent = t.source; b.append(sm); }
  msgs.append(b);
  if (t.final === false && role === "jarvis") S.partial = b;
  while (msgs.children.length > 200) msgs.firstChild.remove();
  msgs.scrollTop = msgs.scrollHeight;
}
function openChat(open) {
  const c = $("chat"); c.classList.toggle("open", open); c.setAttribute("aria-hidden", String(!open));
  if (open) { setTimeout(() => $("chatInput").focus(), 120); $("msgs").scrollTop = $("msgs").scrollHeight; }
}
function sendCommand(input) {
  const v = input.value.trim(); if (!v) return;
  if (send({ type: "command", text: v })) input.value = "";
}

/* ---------------------------------------------------------------- the core (canvas HUD) */
const cv = $("core"), cx = cv.getContext("2d");
const COL = { idle: [51, 161, 255], listening: [63, 240, 255], thinking: [90, 150, 255], speaking: [63, 220, 255], waiting_permission: [255, 178, 63] };
let col = COL.idle.slice(), level = 0, spin = 0, last = 0, t0 = performance.now();
function rgba(c, a) { return `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`; }
function arc(r, a0, a1, w, c, a) { cx.beginPath(); cx.arc(0, 0, r, a0, a1); cx.lineWidth = w; cx.strokeStyle = rgba(c, a); cx.stroke(); }
function drawCore(now) {
  const dpr = Math.min(2, window.devicePixelRatio || 1), size = cv.clientWidth || 460;
  if (cv.width !== size * dpr) { cv.width = cv.height = size * dpr; }
  const dt = Math.min(0.05, (now - last) / 1000 || 0.016); last = now;
  const t = reduceMotion ? 0 : (now - t0) / 1000;
  const target = COL[S.state] || COL.idle;
  for (let i = 0; i < 3; i++) col[i] += (target[i] - col[i]) * Math.min(1, dt * 6);
  const st = S.state;
  const lvTarget = st === "listening" ? 1 : st === "speaking" ? 0.8 : st === "thinking" ? 0.5 : st === "waiting_permission" ? 0.4 : 0.2;
  level += (lvTarget - level) * Math.min(1, dt * 4);
  if (!reduceMotion) spin += dt * (st === "thinking" ? 2.4 : 0.25);
  cx.setTransform(dpr, 0, 0, dpr, 0, 0); cx.clearRect(0, 0, size, size);
  cx.translate(size / 2, size / 2);
  const u = size / 460;                      // design units
  cx.scale(u, u);
  cx.lineCap = "round";
  let breath = 0;
  if (st === "idle") breath = Math.sin(t * 1.1) * 0.5 + 0.5;
  else if (st === "waiting_permission") breath = Math.sin(t * 1.6) * 0.5 + 0.5;
  else if (st === "listening") breath = Math.sin(t * 5) * 0.5 + 0.5;
  else if (st === "speaking") breath = (Math.sin(t * 9) * Math.sin(t * 5.3) * 0.5 + 0.5);
  else breath = Math.sin(t * 2.5) * 0.5 + 0.5;
  const dim = st === "idle" ? 0.55 : 1;
  // outer glow
  const g = cx.createRadialGradient(0, 0, 40, 0, 0, 215);
  g.addColorStop(0, rgba(col, 0.22 * dim + 0.12 * breath)); g.addColorStop(1, rgba(col, 0));
  cx.fillStyle = g; cx.beginPath(); cx.arc(0, 0, 215, 0, 7); cx.fill();
  // tick ring
  cx.save(); cx.rotate(spin * 0.4);
  for (let i = 0; i < 72; i++) { const a = i / 72 * Math.PI * 2, big = i % 6 === 0; cx.beginPath();
    cx.moveTo(Math.cos(a) * 200, Math.sin(a) * 200); cx.lineTo(Math.cos(a) * (big ? 190 : 194), Math.sin(a) * (big ? 190 : 194));
    cx.lineWidth = big ? 2 : 1; cx.strokeStyle = rgba(col, (big ? 0.5 : 0.25) * dim); cx.stroke(); }
  cx.restore();
  arc(182, 0, 7, 1.5, col, 0.25 * dim);
  // rotating segments (thinking: fast and bold)
  const segs = st === "thinking" ? 3 : 4, segA = st === "thinking" ? 0.95 : 0.35;
  for (let i = 0; i < segs; i++) { const a = spin * (st === "thinking" ? 1 : -0.6) + i * (Math.PI * 2 / segs); arc(164, a, a + segA, st === "thinking" ? 5 : 2, col, (st === "thinking" ? 0.95 : 0.35) * dim); }
  if (st === "thinking") for (let i = 0; i < 3; i++) { const a = -spin * 1.6 + i * 2.09; arc(142, a, a + 0.6, 3, col, 0.7); }
  else arc(142, 0, 7, 1, col, 0.2 * dim);
  // ripple rings (listening pulses outward, speaking waveform)
  if (st === "listening" || st === "speaking") {
    for (let k = 0; k < 3; k++) { const p = ((t * (st === "listening" ? 0.7 : 0.5) + k / 3) % 1);
      arc(60 + p * 100, 0, 7, 2, col, (1 - p) * 0.6); }
  }
  // core disc
  const pulse = st === "idle" ? 4 * breath : st === "listening" ? 8 * breath : st === "waiting_permission" ? 7 * breath : st === "speaking" ? 7 * breath : 3 * breath;
  const r = 66 + pulse;
  const cg = cx.createRadialGradient(0, -r * 0.3, 4, 0, 0, r);
  cg.addColorStop(0, rgba([255, 255, 255], 0.55 * dim)); cg.addColorStop(0.35, rgba(col, 0.75 * dim)); cg.addColorStop(1, rgba(col, 0.12));
  cx.fillStyle = cg; cx.beginPath(); cx.arc(0, 0, r, 0, 7); cx.fill();
  cx.shadowColor = rgba(col, 0.9); cx.shadowBlur = 20; arc(r, 0, 7, 2.5, col, 0.9 * dim); cx.shadowBlur = 0;
  // speaking waveform across the core
  if (st === "speaking" || st === "listening") {
    cx.beginPath();
    for (let x = -50; x <= 50; x += 2) { const env = 1 - (x / 50) ** 2, amp = (st === "speaking" ? 22 : 8) * env * (0.5 + 0.5 * Math.sin(t * 7 + x * 0.12) * Math.sin(t * 3.1 + x * 0.05));
      const y = Math.sin(t * 12 + x * 0.22) * amp; x === -50 ? cx.moveTo(x, y) : cx.lineTo(x, y); }
    cx.lineWidth = 2.5; cx.strokeStyle = "rgba(255,255,255,.9)"; cx.stroke();
  } else if (st === "waiting_permission") {
    cx.fillStyle = "rgba(255,255,255,.9)"; cx.font = "600 54px -apple-system,Helvetica,sans-serif"; cx.textAlign = "center"; cx.textBaseline = "middle"; cx.fillText("?", 0, 3);
  }
}
function loop(now) { drawCore(now); if (!reduceMotion) requestAnimationFrame(loop); }

/* ---------------------------------------------------------------- wiring */
function pttDown() { if (S.talking) return; S.talking = true; $("ptt").classList.add("talking"); send({ type: "ptt", down: true }); }
function pttUp() { if (!S.talking) return; S.talking = false; $("ptt").classList.remove("talking"); send({ type: "ptt", down: false }); }
function init() {
  buildGauges(); renderCaps({}); renderTasks([]);
  $("stop").onclick = () => send({ type: "stop" });
  $("pause").onchange = (e) => send({ type: "listening", paused: e.target.checked });
  const p = $("ptt");
  p.addEventListener("pointerdown", (e) => { e.preventDefault(); p.setPointerCapture(e.pointerId); pttDown(); });
  p.addEventListener("pointerup", pttUp); p.addEventListener("pointercancel", pttUp); p.addEventListener("lostpointercapture", pttUp);
  $("chatBtn").onclick = () => openChat(!$("chat").classList.contains("open"));
  $("chatClose").onclick = () => openChat(false);
  $("quick").onsubmit = (e) => { e.preventDefault(); sendCommand($("quickInput")); };
  $("chatForm").onsubmit = (e) => { e.preventDefault(); sendCommand($("chatInput")); };
  $("taskForm").onsubmit = (e) => {
    e.preventDefault(); const t = $("taskTitle").value.trim(); if (!t) return;
    if (send({ type: "task_add", title: t, due: $("taskDue").value || null })) { $("taskTitle").value = ""; $("taskDue").value = ""; }
  };
  document.addEventListener("keydown", (e) => {
    const typing = /^(INPUT|TEXTAREA)$/.test(document.activeElement && document.activeElement.tagName);
    if (e.key === "Escape") { openChat(false); send({ type: "stop" }); return; }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openChat(!$("chat").classList.contains("open")); return; }
    if (e.key === "/" && !typing) { e.preventDefault(); openChat(true); return; }
    if (e.code === "Space" && !typing && !e.repeat && document.activeElement === document.body) { e.preventDefault(); pttDown(); }
  });
  document.addEventListener("keyup", (e) => { if (e.code === "Space") pttUp(); });
  window.addEventListener("blur", pttUp);
  setConn("", "connecting"); connect();
  if (reduceMotion) { drawCore(0); window.addEventListener("resize", () => drawCore(0)); } else requestAnimationFrame(loop);
}
init();
window.__jarvis = { S, onEvent };   // debugging / tests
})();
