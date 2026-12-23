/* Jarvis dashboard: live link to the backend + the animated core. No libraries. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const CAPS = {
    Music: "Play a song, pause, skip, change the volume",
    Files: "Find, read, create and move files. Deleting asks first",
    Apps: "Open and quit apps, open websites, type for you",
    Web: "Search and read the web, weather, type into ChatGPT and other sites",
    Mail: "Read the inbox, draft mail. Sending asks first",
    Personal: "WhatsApp, calendar, reminders, notes, contacts. Sending and deleting ask first",
    Screen: "See the screen and click things on it",
    System: "Battery, memory, disk, time, mute",
    Tasks: "Add, list and tick off tasks",
  };
  const STATE_TEXT = {
    idle: ["Online", 'Say "Jarvis", or hold Option+Space'],
    listening: ["Listening", "Go ahead"],
    thinking: ["Working", ""],
    speaking: ["Speaking", 'Say "Jarvis, stop" to cut in'],
    waiting_permission: ["Waiting for your OK", ""],
  };
  let ws = null, retry = 500, state = "idle", tasks = [], asks = new Map(), liveMsg = null;

  // ---------------------------------------------------------------- link
  // false means it did not go: the caller keeps what was typed. A dropped push-to-talk release needs no message.
  const send = (o) => {
    if (ws && ws.readyState === 1) { ws.send(JSON.stringify(o)); return true; }
    if (o.type !== "ptt") toast("Not connected to Jarvis. Try again in a moment.");
    return false;
  };
  const toast = (msg) => { if (window.JarvisToast) window.JarvisToast(msg, null, 4000); };
  window.JarvisSend = send;
  function connect() {
    ws = new WebSocket(`ws://${location.host}/ws`);
    ws.onopen = () => { retry = 500; $("link").classList.add("on"); $("link").lastElementChild.textContent = "LINKED"; };
    ws.onclose = () => {
      $("link").classList.remove("on"); $("link").lastElementChild.textContent = "Offline";
      ptt(false);                                           // the server lets go when the link drops; so does the button
      setTimeout(connect, retry); retry = Math.min(retry * 2, 8000);
    };
    ws.onmessage = (m) => { try { handle(JSON.parse(m.data)); } catch (e) { console.error(e); } };
  }
  function showStatus(st) {
    const b = document.getElementById("statusline"); if (!b || !st) return;
    b.hidden = !st.headline; b.textContent = st.headline || "";
  }
  const statusBtn = document.getElementById("statusline");
  if (statusBtn) statusBtn.onclick = () => document.querySelector('.tab[data-tab="jobs"]').click();
  if (location.hash === "#jobs") setTimeout(() => document.querySelector('.tab[data-tab="jobs"]').click(), 300);
  function handle(ev) {
    switch (ev.type) {
      case "snapshot":
        if (ev.accent) window.JarvisAccent.apply(ev.accent, cores);
        $("feed").innerHTML = ""; $("log").innerHTML = ""; asks.clear(); liveMsg = null;
        (ev.activity || []).forEach(addActivity);
        replaying = true;                                   // a redraw of old talk: no entrance animation
        (ev.transcript || []).forEach((t) => addMessage(t.role, t.text, t.source, true));
        replaying = false;
        if (!(ev.transcript || []).length) $("log").innerHTML = '<p class="empty">Nothing said yet. Type below, or just talk.</p>';
        setCaps(ev.capabilities || {}); setListening(!!ev.listening_paused); setBrain(ev.provider || {}); setEars(ev.ears || "en");
        setTasks(ev.tasks || []); if (ev.stats) setStats(ev.stats); window.JarvisLight(ev.light);
        if (window.JarvisJobs) JarvisJobs.render(ev.jobs || []);
        if (ev.status) showStatus(ev.status);
        if (window.JarvisJobs) JarvisJobs.renderPrepared(ev.prepared || []);
        (ev.permissions || []).forEach((p) => asks.set(p.id, p)); showAsk();
        JarvisSuggest.setProactive(ev.proactive); JarvisSuggest.render(ev.suggestions);
        setState(ev.state || "idle", ev.detail || "");
        break;
      case "state": setState(ev.state, ev.detail || ""); break;
      case "accent": window.JarvisAccent.apply(ev.hex, cores); break;
      case "activity": addActivity(ev); break;
      case "transcript": addMessage(ev.role, ev.text, ev.source, ev.final !== false); break;
      case "permission":
        if (ev.status === "pending") asks.set(ev.id, ev); else asks.delete(ev.id);
        showAsk(); break;
      case "tasks": setTasks(ev.tasks || []); break;
      case "jobs": if (window.JarvisJobs) JarvisJobs.render(ev.jobs || []); break;
      case "job_note": toast(ev.text || ""); break;
      case "status": showStatus(ev.status); break;
      case "prepared": if (window.JarvisJobs) JarvisJobs.renderPrepared(ev.items || []); break;
      case "briefing": showBriefing(ev.rows || [], ev.line || ""); break;
      case "suggestions": JarvisSuggest.render(ev.items); break;
      case "proactive": JarvisSuggest.setProactive(ev); break;
      case "capabilities": setCaps(ev.groups || {}); break;
      case "provider": setBrain(ev); break;
      case "picked": addFiles(ev.paths || []); break;
      case "ears": setEars(ev.mode); break;
      case "listening": setListening(!!ev.paused); break;
      case "stats": setStats(ev); window.JarvisLight(ev.light); break;
      case "light": window.JarvisLight(ev.on); break;
      case "level": cores.forEach((c) => c.push(ev.v || 0)); break;
      case "stop": endLive(); cores.forEach((c) => c.push(0)); break;
    }
  }

  // ---------------------------------------------------------------- morning briefing: one card for each thing, in turn
  const BRIEF_ITEMS = 3;                                      // more than this is a list, not a glance: the rest is counted
  function showBriefing(rows, line) {
    const el = (cls, text) => { const x = document.createElement("div"); x.className = cls; x.textContent = String(text); return x; };
    const isToday = (r) => String(r.label || "").toLowerCase() === "today";
    const ORDER = ["news", "mail", "classes", "meetings"], rank = (r) => { const i = ORDER.indexOf(String(r.label || "").toLowerCase()); return i < 0 ? ORDER.length : i; };     // the day first, then the extras
    const cards = rows.filter((r) => r && !(line && isToday(r))).sort((a, b) => rank(a) - rank(b));
    // the line that sums up the day goes last, as the Today card; what Today counted goes under it
    if (line) { const t = rows.find((r) => r && isToday(r)) || {}; cards.push({ ...t, label: "Today", value: line, sub: t.value !== line ? t.value : "" }); }
    $("brief-rows").replaceChildren(...cards.map((r, i) => {
      const li = document.createElement("li"), mid = el("brief-m", ""), items = Array.isArray(r.items) ? r.items.filter((x) => x && (x.text || x.t)) : [];
      li.className = isToday(r) ? "brief-row today" : "brief-row"; li.style.setProperty("--i", i);
      mid.append(el("brief-v", r.value || ""));
      if (r.sub) mid.append(el("brief-s", r.sub));
      items.slice(0, BRIEF_ITEMS).forEach((x) => {
        const row = el("brief-i", ""); if (x.t) row.append(el("brief-t", x.t));
        const what = el("brief-w", x.text || ""); what.title = String(x.text || ""); row.append(what); mid.append(row);
      });
      if (items.length > BRIEF_ITEMS) mid.append(el("brief-s", `and ${items.length - BRIEF_ITEMS} more`));
      const label = String(r.label || "");                     // the older rows are named in capitals
      li.append(el("brief-k", label === label.toUpperCase() ? label.charAt(0) + label.slice(1).toLowerCase() : label), mid); return li;
    }));
    $("brief").hidden = !cards.length; $("brief-rows").scrollTop = 0; place();
  }
  $("brief-x").onclick = () => { $("brief").hidden = true; place(); };
  // the core keeps to the space the briefing leaves it, above the wave and the words
  function place() {
    const box = $("corewrap"), all = box.clientWidth, open = !$("brief").hidden && !asks.size;
    box.classList.toggle("split", open);
    core.setRoom(open ? (all - $("brief").offsetWidth) / all : 1, box.clientHeight - 104);
  }

  // ---------------------------------------------------------------- state + captions
  function setState(s, detail) {
    state = s; document.body.dataset.state = s;
    const [label, hint] = STATE_TEXT[s] || [s, ""];
    $("state").textContent = label;
    $("detail").textContent = s === "waiting_permission" ? "" : (detail || hint);
    cores.forEach((c) => c.setState(s));
  }
  function caption(text, who) {
    if (who === "user") return;
    $("caption").textContent = text || "";
  }

  // ---------------------------------------------------------------- chat
  const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
  function copyText(text, btn) {
    copy(text, () => { btn.textContent = "COPIED"; setTimeout(() => { btn.textContent = "COPY"; }, 1200); });
  }
  function copy(text, done) {
    const old = () => {                           // for windows where the clipboard API is not allowed
      const t = document.createElement("textarea"); t.value = text; t.style.position = "fixed"; t.style.opacity = "0";
      document.body.appendChild(t); t.select(); try { document.execCommand("copy"); done(); } catch (_) {} t.remove();
    };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, old); else old();
  }
  window.JarvisCopy = copy;
  let replaying = false;
  function endLive() { if (liveMsg) { liveMsg.classList.remove("live"); liveMsg = null; } }   // a reply cut off gets no final line
  function addMessage(role, text, source, final) {
    const log = $("log"); const empty = log.querySelector(".empty"); if (empty) empty.remove();
    const mine = role === "user";
    // His next request ends a cut-off reply. With a question waiting, his line is the answer and the reply goes on.
    if (mine && !asks.size) endLive();
    if (!mine && liveMsg) {                       // a streaming reply grows in place
      liveMsg.querySelector(".body").textContent = text;
      if (final) { liveMsg.classList.remove("live"); liveMsg = null; }
    } else {
      const d = document.createElement("div");
      d.className = `msg ${mine ? "you" : "jarvis"}${final ? "" : " live"}${replaying ? "" : " fresh"}`;
      const via = mine && source && source !== "typed" ? ` · ${source === "hotkey" ? "PUSH TO TALK" : "VOICE"}` : "";
      d.innerHTML = `<div class="who">${mine ? "YOU" : "JARVIS"}${via}<button class="copy" type="button" title="Copy this message">COPY</button></div><div class="body">${esc(text)}</div>`;
      d.querySelector(".copy").onclick = (e) => copyText(d.querySelector(".body").textContent, e.target);
      log.appendChild(d); if (!mine && !final) liveMsg = d;
      while (log.children.length > 200) log.firstChild.remove();
    }
    log.scrollTop = log.scrollHeight;
    caption(text, role);
  }

  // ---------------------------------------------------------------- activity
  function addActivity(a) {
    const li = document.createElement("li"); li.className = `k-${a.kind || "info"}`;   // prefixed: "ask" is also the permission card's class
    const t = new Date((a.ts || Date.now() / 1000) * 1000).toTimeString().slice(0, 8);
    li.innerHTML = `<time>${t}</time><span class="t">${esc(a.text)}${a.level ? `<span class="lv">L${a.level}</span>` : ""}</span>`;
    const feed = $("feed"); feed.prepend(li);
    while (feed.children.length > 200) feed.lastChild.remove();
    $("actcount").textContent = feed.children.length;
  }

  // ---------------------------------------------------------------- permission
  let askedAt = 0;                                       // when the question on screen appeared
  function answerAsk(allow) {
    if (performance.now() - askedAt < 450) return;       // a double click must not answer the next question too
    send({ type: "permission", id: $("ask").dataset.id, allow });
  }
  function showAsk() {
    const first = asks.values().next().value;
    $("ask").hidden = !first;
    document.body.classList.toggle("asking", !!first); JarvisSuggest.ask(!!first); place();     // the question goes first: the briefing steps aside
    if (first) {
      $("ask-t").textContent = first.summary;
      const d = $("ask-d"), more = first.detail || "";           // the whole command or message being approved
      d.hidden = !more;
      if (d.textContent !== more || $("ask").dataset.id !== first.id) { d.textContent = more; d.scrollTop = 0; }
      if ($("ask").dataset.id !== first.id) askedAt = performance.now();
      $("ask").dataset.id = first.id;
    }
  }
  $("ask-yes").onclick = () => answerAsk(true);
  $("ask-no").onclick = () => answerAsk(false);

  // ---------------------------------------------------------------- capabilities, system, tasks
  const ASKS = new Set(["Files", "Mail", "Personal"]);
  const DOT = { System: "#e6e1ff", Tasks: "#e6e1ff", Music: "#e6e1ff", Apps: "#8fb4f0", Web: "#8fb4f0", Screen: "#8fb4f0", Files: "#e0a84a", Mail: "#e0a84a", Personal: "#e0a84a" };
  function setCaps(groups) {
    const box = $("caps"); box.innerHTML = "";
    let onCount = 0;
    Object.keys(CAPS).forEach((g) => {
      const on = groups[g] !== false; if (on) onCount++;
      const row = document.createElement("div"); row.className = `cap${on ? "" : " off"}`;
      row.innerHTML = `<i aria-hidden="true" style="background:${on ? DOT[g] : "#3a3e50"}"></i>
        <div class="mid"><div><span class="name">${g}</span>${ASKS.has(g) ? '<span class="asks">asks first</span>' : ""}</div><div class="what" title="${esc(CAPS[g])}">${esc(CAPS[g])}</div></div>
        <button class="sw" role="switch" aria-checked="${on}" aria-label="${g}"><i></i></button>`;
      row.querySelector(".sw").onclick = () => send({ type: "capability", group: g, on: !on });
      box.appendChild(row);
    });
    $("capcount").textContent = `${onCount} of ${Object.keys(CAPS).length} on`;
    core.setCaps(groups);
  }
  // ---------------------------------------------------------------- attachments
  const attached = [];
  const KIND = [[/\.(png|jpe?g|gif|webp|heic)$/i, "IMG"], [/\.(mp4|mov|webm|m4v)$/i, "VID"], [/\.(mp3|wav|m4a|aac|ogg)$/i, "AUD"], [/\.pdf$/i, "PDF"], [/\/$/, "DIR"]];
  function drawChips() {
    const box = $("chips"); box.innerHTML = "";
    attached.forEach((p, i) => {
      const name = p.replace(/\/$/, "").split("/").pop().replace(/^\d{10}_/, "");
      const kind = (KIND.find(([re]) => re.test(p)) || [0, "FILE"])[1];
      const c = document.createElement("span"); c.className = "chip"; c.title = p;
      c.innerHTML = `<b>${kind}</b><i></i><button type="button" aria-label="Remove">×</button>`;
      c.querySelector("i").textContent = name;
      c.querySelector("button").onclick = () => { attached.splice(i, 1); drawChips(); };
      box.appendChild(c);
    });
  }
  function addFiles(paths) { paths.forEach((p) => { if (!attached.includes(p)) attached.push(p); }); drawChips(); $("text").focus(); }
  async function upload(files) {
    if (!files || !files.length) return;
    const fd = new FormData(); [...files].forEach((f) => fd.append("file", f, f.name));
    $("chips").classList.add("busy");
    try {
      const r = await fetch("/api/upload", { method: "POST", body: fd });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || r.status);
      addFiles(j.paths || []);
    } catch (e) { console.error(e); toast(`Could not attach: ${e.message}`); }
    $("chips").classList.remove("busy");
  }
  $("attach").onclick = (e) => { e.stopPropagation(); $("attach-menu").hidden = !$("attach-menu").hidden; };
  document.addEventListener("click", () => { $("attach-menu").hidden = true; });
  $("attach-menu").querySelectorAll("button").forEach((b) => b.onclick = () => {
    if (b.dataset.pick === "upload") $("filein").click(); else send({ type: "pick", kind: b.dataset.pick });
  });
  $("filein").onchange = (e) => { upload(e.target.files); e.target.value = ""; };
  const pane = $("pane-chat");
  // a file dropped anywhere is attached; left to the browser it would open the file and leave the dashboard.
  // Dragged text is left alone, so it still drops into the boxes.
  const hasFiles = (e) => !!e.dataTransfer && [...e.dataTransfer.types].includes("Files");
  window.addEventListener("dragover", (e) => { if (hasFiles(e)) { e.preventDefault(); pane.classList.add("drop"); } });
  window.addEventListener("dragleave", (e) => { if (!e.relatedTarget) pane.classList.remove("drop"); });
  window.addEventListener("drop", (e) => {
    pane.classList.remove("drop");
    if (hasFiles(e)) { e.preventDefault(); upload(e.dataTransfer.files); }
  });
  $("text").addEventListener("paste", (e) => { const f = e.clipboardData && e.clipboardData.files; if (f && f.length) { e.preventDefault(); upload(f); } });

  const mark = (box, v) => $(box).querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === v)));
  let earsMode = "en";
  function setEars(m) { earsMode = m === "multi" ? "multi" : "en"; mark("earsseg", earsMode); }
  $("earsseg").querySelectorAll("button").forEach((b) => (b.onclick = () => send({ type: "ears", mode: b.dataset.v })));
  let brainMode = "cloud";
  function setBrain(p) {
    brainMode = p.mode === "local" ? "local" : "cloud"; mark("brainseg", brainMode);
    $("brainseg").title = `Thinking with ${p.model || brainMode}`;
    $("provider").textContent = p.model || "Personal system";
  }
  $("brainseg").querySelectorAll("button").forEach((b) => (b.onclick = () => send({ type: "provider", mode: b.dataset.v })));
  function setListening(paused) {
    const b = $("listen"); b.setAttribute("aria-pressed", String(!paused)); $("listen-t").textContent = paused ? "Mic paused" : "Mic on";
  }
  $("listen").onclick = () => send({ type: "listening", paused: $("listen").getAttribute("aria-pressed") === "true" });
  const hist = { cpu: [], mem: [] };
  let hotCpu = 0;                                             // readings in a row: a short burst is not worth a word
  // word: said only when it needs him. Memory and CPU move, so they show a trend; battery and disk show how full.
  function meter(k, pct, word) {
    const m = document.querySelector(`.meter[data-k="${k}"]`), v = Math.max(0, Math.min(100, pct || 0));
    if (hist[k]) {
      const h = hist[k]; h.push(v); while (h.length > 30) h.shift();
      const pts = h.length < 2 ? [v, v] : h;
      m.querySelector("polyline").setAttribute("points", pts.map((x, i) => `${(i / (pts.length - 1) * 100).toFixed(1)},${(20 - x / 100 * 19).toFixed(1)}`).join(" "));
    } else m.querySelector(".level i").style.width = `${v}%`;
    m.querySelector("b").textContent = `${Math.round(v)}%`; m.querySelector(".meter-w").textContent = word || "";
    m.classList.toggle("hot", !!word); return word ? 1 : 0;
  }
  function setStats(s) {
    hotCpu = s.cpu_percent > 85 ? hotCpu + 1 : 0;
    const bat = s.battery_percent, low = bat != null && bat < 20 && !s.battery_charging;
    document.querySelector('.meter[data-k="bat"]').hidden = bat == null;                  // a desktop Mac has none
    const n = meter("cpu", s.cpu_percent, hotCpu > 2 && "very busy") + meter("mem", s.memory_percent, s.memory_percent > 88 && "tight") +
      meter("bat", bat, low && (bat < 10 ? "almost empty" : "low, plug in")) + meter("disk", s.disk_percent, s.disk_percent > 90 && "nearly full");
    $("sysword").textContent = n ? `${n} to look at` : "all fine"; $("sysword").classList.toggle("hot", n > 0);
    const bits = [];
    if (s.memory_used_gb != null) bits.push(`${s.memory_used_gb.toFixed(1)} of ${Math.round(s.memory_total_gb)} GB memory`);
    if (s.disk_free_gb != null) bits.push(`${Math.round(s.disk_free_gb)} GB free`);
    if (s.battery_charging) bits.push("charging");
    $("statnote").textContent = bits.join(" · ");
  }
  // When it is due, in words: the badge reads the same without its colour.
  function dueBadge(due, done) {
    const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(due || ""); if (!m) return { text: due ? String(due) : "", cls: "", full: "" };
    const d = new Date(+m[1], m[2] - 1, +m[3]), t = new Date(), days = Math.round((d - new Date(t.getFullYear(), t.getMonth(), t.getDate())) / 864e5);
    const date = d.toLocaleDateString("en-GB", { day: "numeric", month: "short", ...(d.getFullYear() === t.getFullYear() ? {} : { year: "numeric" }) });
    const full = `Due ${d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" })}`;
    if (done) return { text: date, cls: "", full };
    if (days < 0) return { text: days === -1 ? "Overdue 1 day" : days > -31 ? `Overdue ${-days} days` : `Overdue, ${date}`, cls: "late", full };
    if (days < 2) return { text: days ? "Tomorrow" : "Today", cls: days ? "soon" : "today", full };
    return { text: days < 7 ? d.toLocaleDateString("en-GB", { weekday: "long" }) : date, cls: "", full };
  }
  let knownTasks = null, tasksDay = "";
  function setTasks(list) {
    const ul = $("tasks"), held = ul.contains(document.activeElement) ? document.activeElement.dataset : null;
    tasks = list; ul.innerHTML = ""; tasksDay = new Date().toDateString();
    const open = list.filter((t) => !t.done).length;
    $("taskcount").textContent = open ? open : "";
    if (!list.length) ul.innerHTML = '<li class="empty" style="display:block">No tasks. Say "Jarvis, add task ..."</li>';
    [...list].sort((a, b) => (a.done - b.done) || String(a.due || "9").localeCompare(String(b.due || "9"))).forEach((t) => {
      const li = document.createElement("li"), due = dueBadge(t.due, t.done);
      li.className = `${t.done ? "done" : ""}${knownTasks && !knownTasks.has(t.id) ? " fresh" : ""}`;     // just added: lit for a moment
      li.innerHTML = `<button class="box" type="button" role="checkbox" aria-checked="${!!t.done}"></button><span class="title">${esc(t.title)}</span>
        ${due.text ? `<span class="due ${due.cls}">${esc(due.text)}</span>` : "<span></span>"}<button class="x" type="button">×</button>`;
      if (due.full) li.querySelector(".due").title = due.full;
      const box = li.querySelector(".box"), x = li.querySelector(".x");
      box.setAttribute("aria-label", `Done: ${t.title}`); x.setAttribute("aria-label", `Delete: ${t.title}`);
      box.dataset.t = x.dataset.t = t.id; x.dataset.x = "1";
      box.onclick = () => send({ type: "task_done", id: t.id, done: !t.done });
      x.onclick = () => send({ type: "task_delete", id: t.id });
      ul.appendChild(li);
      if (held && held.t === String(t.id)) (held.x ? x : box).focus();         // the list was redrawn under the keyboard
    });
    knownTasks = new Set(list.map((t) => t.id));
  }
  $("addtask").onsubmit = (e) => {
    e.preventDefault(); const v = $("tasktitle").value.trim(); if (!v) return;
    if (!send({ type: "task_add", title: v, due: $("taskdue").value || null })) return;
    $("tasktitle").value = ""; $("taskdue").value = "";
  };

  // ---------------------------------------------------------------- controls
  $("say").onsubmit = (e) => {
    e.preventDefault(); const v = $("text").value.trim(); if (!v && !attached.length) return;
    if (!send({ type: "command", text: v, attachments: attached.slice() })) return;
    $("text").value = ""; attached.length = 0; drawChips();
  };
  $("stop").onclick = () => send({ type: "stop" });
  $("actfilter").querySelectorAll("button").forEach((b) => (b.onclick = () => {
    $("feed").dataset.filter = b.dataset.v; mark("actfilter", b.dataset.v);
  }));
  const run = (text) => send({ type: "command", text });
  [["Check my mail", "Check my mail"], ["What's on today?", "What's on today?"], ["Battery status", "How is my battery?"]].forEach(([label, text]) => {
    const b = document.createElement("button"); b.type = "button"; b.className = "btn"; b.textContent = label; b.onclick = () => run(text); $("quick").appendChild(b);
  });
  // ---- command palette (Cmd+K)
  const PAL = [
    ["Check my mail", "Mail", () => run("Check my mail")],
    ["What's on today?", "Tasks", () => run("What's on today?")],
    ["Battery status", "System", () => run("How is my battery?")],
    ["Open the Jobs tab", "Jobs", () => document.querySelector('.tab[data-tab="jobs"]').click()],
    ["Open the Memory graph", "Memory", () => document.querySelector('.tab[data-tab="memory"]').click()],
    ["Switch brain to cloud", "Setting", () => send({ type: "provider", mode: "cloud" })],
    ["Switch brain to local", "Setting", () => send({ type: "provider", mode: "local" })],
    ["Pause or resume the mic", "Setting", () => $("listen").click()],
    ["Turn suggestions on or off", "Setting", () => JarvisSuggest.toggle()],
    ["Bring back stopped suggestions", "Setting", async () => { if ($("set").hidden) await window.toggleSettings(); $("set-proactive").scrollIntoView({ block: "center" }); $("set-proactive").focus(); }],
    ["Settings", "Panel", () => window.toggleSettings()],
    ["Diagnostics", "Panel", () => window.toggleDiag()],
    ["What to say", "Panel", () => { $("help").hidden = false; }],
    ["Send feedback", "Panel", () => $("feedback").click()],
  ];
  function drawPalette() {
    const q = $("palette-q").value.trim().toLowerCase(), box = $("palette-items"); box.innerHTML = "";
    PAL.filter(([t]) => !q || t.toLowerCase().includes(q)).forEach(([t, meta, fn]) => {
      const b = document.createElement("button"); b.type = "button"; b.className = "pal-item";
      b.innerHTML = `<span>${esc(t)}</span><span>${esc(meta)}</span>`;
      b.onclick = () => { closePalette(); fn(); };
      box.appendChild(b);
    });
    if (!box.children.length && q) {                         // anything else typed is sent to Jarvis as it is
      const b = document.createElement("button"); b.type = "button"; b.className = "pal-item";
      b.innerHTML = `<span>Ask Jarvis: ${esc(q)}</span><span>Enter</span>`; b.onclick = () => { closePalette(); run($("palette-q").value.trim()); };
      box.appendChild(b);
    }
  }
  function openPalette() { $("palette").hidden = false; $("palette-q").value = ""; drawPalette(); $("palette-q").focus(); }
  function closePalette() { $("palette").hidden = true; }
  $("palette-btn").onclick = openPalette; $("palette-x").onclick = closePalette;
  $("palette-q").oninput = drawPalette;
  $("palette-q").onkeydown = (e) => {
    if (e.key === "Escape") { closePalette(); e.stopPropagation(); }
    else if (e.key === "Enter") { const first = $("palette-items").firstElementChild; if (first) first.click(); }
  };
  // ---- a toast with Undo: an action waits a few seconds before it really happens
  let toastTimer = null, toastUndo = null;
  window.JarvisToast = (msg, onUndo, ms) => {
    if (!onUndo && toastUndo) { $("toast-msg").textContent = msg; return; }   // a plain notice never takes Undo away
    clearTimeout(toastTimer); toastUndo = onUndo || null;
    $("toast-msg").textContent = msg; $("toast-undo").hidden = !onUndo; $("toast").hidden = false;
    toastTimer = setTimeout(() => { $("toast").hidden = true; toastUndo = null; }, ms || 6000);
  };
  $("toast-undo").onclick = () => { if (toastUndo) toastUndo(); clearTimeout(toastTimer); $("toast").hidden = true; toastUndo = null; };
  document.querySelectorAll(".tab").forEach((t) => (t.onclick = () => {
    document.querySelectorAll(".tab").forEach((x) => { x.classList.toggle("on", x === t); x.setAttribute("aria-selected", String(x === t)); });
    $("pane-chat").hidden = t.dataset.tab !== "chat"; $("pane-tasks").hidden = t.dataset.tab !== "tasks";
    $("pane-memory").hidden = t.dataset.tab !== "memory";
    $("pane-jobs").hidden = t.dataset.tab !== "jobs";
    if (window.JarvisMemory) window.JarvisMemory.show(t.dataset.tab === "memory");
  }));
  let held = false;
  const ptt = (down) => { if (down === held) return; held = down; $("ptt").classList.toggle("held", down); send({ type: "ptt", down }); };
  $("feedback").onclick = async () => {
    const text = window.prompt("What should I fix or add? (saved on this Mac)");
    if (!text || !text.trim()) return;
    try {
      const r = await fetch("/api/feedback", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
      if (!r.ok) throw new Error(r.status);
      toast("Thanks. Your feedback is saved on this Mac.");            // the button itself is hidden: say it where it is seen
    } catch (e) { console.error(e); toast("Could not save your feedback."); }
  };
  $("ptt").onpointerdown = () => ptt(true);
  window.addEventListener("pointerup", () => ptt(false));
  // a window left behind never gets the keyup or pointerup, and the mic would go on sending
  window.addEventListener("pointercancel", () => ptt(false));
  window.addEventListener("blur", () => ptt(false));
  document.addEventListener("visibilitychange", () => { if (document.hidden) ptt(false); });
  const typing = () => /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  // Space talks, except on a button reached with Tab: there it presses it. A button only clicked does not count.
  let tabAt = 0, onButton = false;
  window.addEventListener("keydown", (e) => { if (e.key === "Tab") tabAt = performance.now(); }, true);
  window.addEventListener("focusin", (e) => { onButton = /BUTTON|SUMMARY/.test(e.target.tagName) && performance.now() - tabAt < 200; });
  window.addEventListener("focusout", () => { onButton = false; });
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { send({ type: "stop" }); $("text").blur(); }
    else if (e.key === "/" && !typing()) { e.preventDefault(); document.querySelector('.tab[data-tab="chat"]').click(); $("text").focus(); }
    else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("palette").hidden ? openPalette() : closePalette(); }
    else if (e.code === "Space" && !typing() && !onButton && !e.repeat) { e.preventDefault(); ptt(true); }
    else if (!typing() && !e.metaKey && !e.ctrlKey && e.key.toLowerCase() === "d") { e.preventDefault(); toggleDiag(); }
    else if (!typing() && !e.metaKey && !e.ctrlKey && e.key.toLowerCase() === "s") { e.preventDefault(); toggleSettings(); }
    else if (!typing() && !e.metaKey && !e.ctrlKey && e.key.toLowerCase() === "h") { e.preventDefault(); $("help").hidden = !$("help").hidden; }
    else if (!typing() && !e.metaKey && !e.ctrlKey && e.key.toLowerCase() === "m") { e.preventDefault(); $("listen").click(); }
    else if (!typing() && !e.metaKey && !e.ctrlKey && e.key.toLowerCase() === "f") { e.preventDefault(); $("feedback").click(); }
  });
  window.addEventListener("keyup", (e) => { if (e.code === "Space" && held) ptt(false); });
  setInterval(() => {
    const d = new Date();
    $("clock").textContent = d.toTimeString().slice(0, 8);
    $("date").textContent = d.toLocaleDateString(undefined, { weekday: "short", day: "2-digit", month: "short" }).toUpperCase();
    if (tasksDay && tasksDay !== d.toDateString()) setTasks(tasks);        // past midnight: "tomorrow" is today
  }, 500);

  // ---------------------------------------------------------------- the core (canvas): core.js
  const core = window.JarvisCore3D($("core")), cores = [core, window.JarvisWave($("wave"))];
  new ResizeObserver(place).observe($("corewrap"));

  connect();
})();

// ---------------------------------------------------------------- diagnostics panel (D)
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  window.toggleDiag = async () => {
    const box = $("diag"); box.hidden = !box.hidden;
    if (!box.hidden) await refresh();
  };
  async function refresh() {
    let d;
    try { d = await (await fetch("/api/diagnostics", { cache: "no-store" })).json(); }
    catch (e) { $("diag-rows").innerHTML = "<dt>server</dt><dd>not reachable</dd>"; return; }
    const s = d.stats || {};
    const row = (k, v) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`;
    $("diag-rows").innerHTML = [
      row("state", d.state), row("provider", d.provider || "?"),
      row("mic", d.mic_asleep ? "asleep" : d.listening ? "on" : "off (paused)"),
      row("cpu", s.cpu_percent != null ? Math.round(s.cpu_percent) + "%" : "?"),
      row("memory", s.memory_percent != null ? Math.round(s.memory_percent) + "%" : "?"),
      row("battery", s.battery_percent != null ? Math.round(s.battery_percent) + "%" + (s.battery_charging ? " (charging)" : "") : "n/a"),
      row("light mode", (d.light ? "on" : "off") + (d.light_mode === "auto" ? " (automatic)" : "")),
      row("errors (last hour)", d.errors_last_hour), row("tools", d.tools),
      row("internet", d.online === false ? "down (local model)" : "up"),
      row("talking", d.focus ? "held (focus mode)" : d.quiet_now ? "held (quiet hours)" : "normal"),
      row("cloud ears (clips sent)", d.cloud_ears != null ? d.cloud_ears : 0),
      row("speed (to first word)", d.speed ? `median ${d.speed.median_s}s · worst ${d.speed.worst_s}s over ${d.speed.turns} turns` : "no turns yet"),
    ].join("");
    $("diag-keys").innerHTML = Object.entries(d.shortcuts || {}).map(([k, v]) => row(k, v)).join("");
    $("diag-ask").textContent = (d.always_ask || []).join(", ");
  }
  $("diag-x").onclick = () => { $("diag").hidden = true; };
  setInterval(() => { if (!$("diag").hidden) refresh(); }, 3000);
})();

// ---------------------------------------------------------------- settings panel (S)
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  let st = null;
  const say = (t) => { $("set-msg").textContent = t; };
  async function post(url, body) {
    try {
      const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const j = await r.json(); if (!j.ok) throw new Error(j.error || "failed"); return j;
    } catch (e) { say("Could not save: " + e.message); return null; }
  }
  function draw() {
    if (!st) return;
    $("set-indic").value = st.indic_voice || "natural";
    $("set-indic").onchange = async (e) => { const j = await post("/api/settings", { what: "indic_voice", value: e.target.value }); if (j) say(e.target.value === "quick" ? "Telugu and Hindi will use the Mac voice: instant, but robotic." : "Telugu and Hindi will use the Gemini voice."); };
    $("set-convo").checked = st.conversation !== false;
    $("set-convo").onchange = async (e) => { const j = await post("/api/settings", { what: "conversation", value: e.target.checked }); if (j) say(e.target.checked ? "I will keep listening after I answer." : "I will wait for my name each time."); };
    $("set-light").value = st.light || "auto";
    $("set-light").onchange = async (e) => { const j = await post("/api/settings", { what: "light", value: e.target.value }); if (j) say(e.target.value === "auto" ? "I will save power when this Mac needs it." : e.target.value === "on" ? "Light mode is on." : "Light mode is off."); };
    $("set-quiet").value = st.quiet || "23-7";
    $("set-quiet").onchange = async (e) => { const j = await post("/api/settings", { what: "quiet", value: e.target.value }); if (j) say(e.target.value === "off" ? "I may speak at any hour." : "I will stay quiet then."); };
    $("set-cloud").checked = !!st.cloud_ears;
    $("set-cloud").onchange = async (e) => { const j = await post("/api/settings", { what: "cloud_ears", value: e.target.checked }); if (j) { st.cloud_ears = e.target.checked; say(st.cloud_ears ? "Gemini will listen to Telugu clips." : "Nothing leaves this Mac now."); } };
    $("set-accent").innerHTML = Object.entries(st.presets || {}).map(([n, h]) =>
      `<button type="button" class="sw-c" data-c="${h}" style="background:${h}" aria-label="${esc(n)}" aria-pressed="${(st.accent || "").toLowerCase() === h}" title="${esc(n)}"></button>`).join("") +
      `<input type="color" id="set-accent-any" value="${esc(st.accent || "#57cfff")}" aria-label="Any colour">`;
    const setAcc = async (h) => { const j = await post("/api/settings", { what: "accent", value: h }); if (j) { st.accent = h; draw(); } };
    $("set-accent").querySelectorAll("[data-c]").forEach((b) => b.onclick = () => setAcc(b.dataset.c));
    $("set-accent-any").onchange = (e) => setAcc(e.target.value);
    $("set-voices").innerHTML = (st.voices || []).map((v) =>
      `<button type="button" class="chip-v" data-v="${esc(v.name)}" aria-pressed="${v.current}" title="${esc(v.feel)}">${esc(v.name)}</button>`).join("");
    $("set-voices").querySelectorAll("button").forEach((b) => b.onclick = async () => {
      const j = await post("/api/voice", { name: b.dataset.v });
      if (j) { say("Voice: " + j.voice); st.voices.forEach((v) => { v.current = v.name === j.voice; }); draw(); }
    });
    $("set-keys").innerHTML = (st.providers || []).map((p) =>
      `<div class="keyrow"><label for="k-${p.id}">${esc(p.label)}</label>` +
      `<input id="k-${p.id}" type="password" autocomplete="off" spellcheck="false" placeholder="${p.set ? "saved " + esc(p.hint) : "paste key"}">` +
      `<button type="button" class="btn" data-p="${p.id}">SAVE</button></div>`).join("");
    $("set-keys").querySelectorAll("button").forEach((b) => b.onclick = async () => {
      const inp = $("k-" + b.dataset.p); const j = await post("/api/settings", { what: "key", provider: b.dataset.p, value: inp.value });
      if (j) { inp.value = ""; st = { ...st, ...j }; say("Saved."); draw(); }
    });
    $("set-mail").innerHTML = (st.mail || []).map((a) =>
      `<div class="mailrow"><span>${esc(a.email)}${a.has_password ? "" : " (no password)"}</span><button type="button" class="btn" data-rm="${esc(a.email)}">REMOVE</button></div>`).join("") ||
      '<p class="note">No extra accounts yet.</p>';
    $("set-mail").querySelectorAll("[data-rm]").forEach((b) => b.onclick = async () => {
      const j = await post("/api/mail-account", { remove: true, email: b.dataset.rm });
      if (j) { st.mail = j.mail; say("Removed."); draw(); }
    });
    const has = Object.fromEntries((st.providers || []).map((p) => [p.id, p.set]));
    const order = (st.order || []).concat((st.providers || []).map((p) => p.id).filter((id) => !(st.order || []).includes(id)));
    $("set-order").innerHTML = order.map((id, i) => {
      const p = (st.providers || []).find((x) => x.id === id);
      return `<li class="${has[id] ? "" : "off"}"><span>${i + 1}. ${esc(p ? p.label : id)}${has[id] ? "" : " (no key)"}</span>` +
        `<button type="button" class="btn" data-up="${i}" aria-label="Move up">↑</button>` +
        `<button type="button" class="btn" data-dn="${i}" aria-label="Move down">↓</button></li>`;
    }).join("");
    const move = async (i, d) => {
      const o = order.slice(); const j = i + d; if (j < 0 || j >= o.length) return;
      [o[i], o[j]] = [o[j], o[i]];
      const r = await post("/api/settings", { what: "order", order: o });
      if (r) { st = { ...st, ...r }; say("Order saved."); draw(); }
    };
    $("set-order").querySelectorAll("[data-up]").forEach((b) => b.onclick = () => move(+b.dataset.up, -1));
    $("set-order").querySelectorAll("[data-dn]").forEach((b) => b.onclick = () => move(+b.dataset.dn, 1));
    $("set-ollama").value = (st.ollama && st.ollama.url) || "";
  }
  $("mail-add").onclick = async () => {
    say("Checking the login...");
    const j = await post("/api/mail-account", { email: $("mail-addr").value, password: $("mail-pw").value });
    if (j) { st.mail = j.mail; $("mail-pw").value = ""; $("mail-addr").value = ""; say("Account added."); draw(); }
  };
  $("set-ollama-save").onclick = async () => {
    const j = await post("/api/settings", { what: "ollama", url: $("set-ollama").value });
    if (j) { st = { ...st, ...j }; say("Address saved."); draw(); }
  };
  window.toggleSettings = async () => {
    const box = $("set"); box.hidden = !box.hidden;
    if (box.hidden) return;
    try { st = await (await fetch("/api/settings", { cache: "no-store" })).json(); say(""); draw(); }
    catch (e) { say("Server not reachable."); }
  };
  $("set-x").onclick = () => { $("set").hidden = true; };
  $("help-x").onclick = () => { $("help").hidden = true; };
  $("help-btn").onclick = () => { $("help").hidden = !$("help").hidden; };
})();
