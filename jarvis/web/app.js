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
    Personal: "Calendar, reminders, notes, contacts, clipboard. Messages ask first",
    Screen: "See the screen and click things on it",
    System: "Battery, memory, disk, time, mute",
    Tasks: "Add, list and tick off tasks",
  };
  const STATE_TEXT = {
    idle: ["STANDING BY", 'Say "Jarvis", or hold Option+Space'],
    listening: ["LISTENING", "Go ahead"],
    thinking: ["WORKING", ""],
    speaking: ["SPEAKING", 'Say "Jarvis, stop" to cut in'],
    waiting_permission: ["AWAITING YOUR OK", ""],
  };
  let ws = null, retry = 500, state = "idle", tasks = [], asks = new Map(), liveMsg = null;

  // ---------------------------------------------------------------- link
  const send = (o) => { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); };
  function connect() {
    ws = new WebSocket(`ws://${location.host}/ws`);
    ws.onopen = () => { retry = 500; $("link").classList.add("on"); $("link").lastElementChild.textContent = "LINKED"; };
    ws.onclose = () => {
      $("link").classList.remove("on"); $("link").lastElementChild.textContent = "OFFLINE";
      setTimeout(connect, retry); retry = Math.min(retry * 2, 8000);
    };
    ws.onmessage = (m) => { try { handle(JSON.parse(m.data)); } catch (e) { console.error(e); } };
  }
  function handle(ev) {
    switch (ev.type) {
      case "snapshot":
        $("feed").innerHTML = ""; $("log").innerHTML = ""; asks.clear(); liveMsg = null;
        (ev.activity || []).forEach(addActivity);
        (ev.transcript || []).forEach((t) => addMessage(t.role, t.text, t.source, true));
        if (!(ev.transcript || []).length) $("log").innerHTML = '<p class="empty">Nothing said yet. Type below, or just talk.</p>';
        setCaps(ev.capabilities || {}); setListening(!!ev.listening_paused); setBrain(ev.provider || {}); setEars(ev.ears || "en");
        setTasks(ev.tasks || []); if (ev.stats) setStats(ev.stats);
        (ev.permissions || []).forEach((p) => asks.set(p.id, p)); showAsk();
        setState(ev.state || "idle", ev.detail || "");
        break;
      case "state": setState(ev.state, ev.detail || ""); break;
      case "activity": addActivity(ev); break;
      case "transcript": addMessage(ev.role, ev.text, ev.source, ev.final !== false); break;
      case "permission":
        if (ev.status === "pending") asks.set(ev.id, ev); else asks.delete(ev.id);
        showAsk(); break;
      case "tasks": setTasks(ev.tasks || []); break;
      case "capabilities": setCaps(ev.groups || {}); break;
      case "provider": setBrain(ev); break;
      case "ears": setEars(ev.mode); break;
      case "listening": setListening(!!ev.paused); break;
      case "stats": setStats(ev); break;
      case "level": core.push(ev.v || 0, ev.source); break;
      case "stop": core.push(0, "voice"); break;
    }
  }

  // ---------------------------------------------------------------- state + captions
  function setState(s, detail) {
    state = s; document.body.dataset.state = s;
    const [label, hint] = STATE_TEXT[s] || [s.toUpperCase(), ""];
    $("state").textContent = label;
    $("detail").textContent = s === "waiting_permission" ? "" : (detail || hint);
    core.setState(s);
  }
  function caption(text, who) {
    const c = $("caption"); c.textContent = text || ""; c.classList.toggle("you", who === "user");
  }

  // ---------------------------------------------------------------- chat
  const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
  function addMessage(role, text, source, final) {
    const log = $("log"); const empty = log.querySelector(".empty"); if (empty) empty.remove();
    const mine = role === "user";
    if (!mine && liveMsg) {                       // a streaming reply grows in place
      liveMsg.querySelector(".body").textContent = text;
      if (final) { liveMsg.classList.remove("live"); liveMsg = null; }
    } else {
      const d = document.createElement("div");
      d.className = `msg ${mine ? "you" : "jarvis"}${final ? "" : " live"}`;
      const via = mine && source && source !== "typed" ? ` · ${source === "hotkey" ? "PUSH TO TALK" : "VOICE"}` : "";
      d.innerHTML = `<div class="who">${mine ? "YOU" : "JARVIS"}${via}</div><div class="body">${esc(text)}</div>`;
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
  function showAsk() {
    const first = asks.values().next().value;
    $("ask").hidden = !first;
    if (first) { $("ask-t").textContent = first.summary; $("ask").dataset.id = first.id; }
  }
  $("ask-yes").onclick = () => send({ type: "permission", id: $("ask").dataset.id, allow: true });
  $("ask-no").onclick = () => send({ type: "permission", id: $("ask").dataset.id, allow: false });

  // ---------------------------------------------------------------- capabilities, system, tasks
  function setCaps(groups) {
    const box = $("caps"); box.innerHTML = "";
    Object.keys(CAPS).forEach((g) => {
      const on = groups[g] !== false;
      const row = document.createElement("div"); row.className = `cap${on ? "" : " off"}`;
      row.innerHTML = `<span class="name">${g.toUpperCase()}</span>
        <button class="sw" role="switch" aria-checked="${on}" aria-label="${g}"></button><span class="what">${CAPS[g]}</span>`;
      row.querySelector(".sw").onclick = () => send({ type: "capability", group: g, on: !on });
      box.appendChild(row);
    });
  }
  let earsMode = "en";
  function setEars(m) {
    earsMode = m === "multi" ? "multi" : "en";
    const b = $("ears"); b.textContent = earsMode === "multi" ? "EARS: ALL" : "EARS: EN";
    b.classList.toggle("local", earsMode === "multi");
  }
  $("ears").onclick = () => send({ type: "ears", mode: earsMode === "multi" ? "en" : "multi" });
  let brainMode = "cloud";
  function setBrain(p) {
    brainMode = p.mode === "local" ? "local" : "cloud";
    const b = $("brain"); b.textContent = brainMode === "local" ? "BRAIN: LOCAL" : "BRAIN: CLOUD";
    b.classList.toggle("local", brainMode === "local");
    b.title = `Thinking with ${p.model || brainMode}. Click to switch to ${brainMode === "local" ? "the cloud model" : "the local model on this Mac"}`;
    $("provider").textContent = (p.model || "PERSONAL SYSTEM").toUpperCase();
  }
  $("brain").onclick = () => send({ type: "provider", mode: brainMode === "local" ? "cloud" : "local" });
  function setListening(paused) {
    const b = $("listen"); b.setAttribute("aria-pressed", String(!paused)); b.textContent = paused ? "MIC PAUSED" : "MIC ON";
  }
  $("listen").onclick = () => send({ type: "listening", paused: $("listen").getAttribute("aria-pressed") === "true" });
  function meter(k, pct, text, hot) {
    const m = document.querySelector(`.meter[data-k="${k}"]`); if (!m) return;
    m.querySelector("i").style.width = `${Math.max(0, Math.min(100, pct || 0))}%`;
    m.querySelector("b").textContent = text; m.classList.toggle("hot", !!hot);
  }
  function setStats(s) {
    meter("cpu", s.cpu_percent, `${Math.round(s.cpu_percent || 0)}%`, s.cpu_percent > 85);
    meter("mem", s.memory_percent, `${Math.round(s.memory_percent || 0)}%`, s.memory_percent > 88);
    if (s.battery_percent == null) meter("bat", 0, "n/a");
    else meter("bat", s.battery_percent, `${Math.round(s.battery_percent)}%`, s.battery_percent < 20 && !s.battery_charging);
    meter("disk", s.disk_percent, `${Math.round(s.disk_percent || 0)}%`, s.disk_percent > 90);
    const bits = [];
    if (s.memory_used_gb != null) bits.push(`${s.memory_used_gb.toFixed(1)} of ${Math.round(s.memory_total_gb)} GB memory`);
    if (s.disk_free_gb != null) bits.push(`${Math.round(s.disk_free_gb)} GB free`);
    if (s.battery_charging) bits.push("charging");
    $("statnote").textContent = bits.join(" · ");
  }
  function setTasks(list) {
    tasks = list; const ul = $("tasks"); ul.innerHTML = "";
    const today = new Date().toISOString().slice(0, 10);
    const open = list.filter((t) => !t.done).length;
    $("taskcount").textContent = open ? open : "";
    if (!list.length) { ul.innerHTML = '<li class="empty" style="display:block">No tasks. Say "Jarvis, add task ..."</li>'; return; }
    [...list].sort((a, b) => (a.done - b.done) || String(a.due || "9").localeCompare(String(b.due || "9"))).forEach((t) => {
      const li = document.createElement("li"); if (t.done) li.className = "done";
      const cls = !t.due || t.done ? "" : t.due < today ? " late" : t.due === today ? " today" : "";
      li.innerHTML = `<button class="box" aria-label="Done"></button><span class="title">${esc(t.title)}</span>
        <span class="due${cls}">${t.due ? (t.due === today ? "TODAY" : t.due.slice(5)) : ""}</span><button class="x" aria-label="Delete">×</button>`;
      li.querySelector(".box").onclick = () => send({ type: "task_done", id: t.id, done: !t.done });
      li.querySelector(".x").onclick = () => send({ type: "task_delete", id: t.id });
      ul.appendChild(li);
    });
  }
  $("addtask").onsubmit = (e) => {
    e.preventDefault(); const v = $("tasktitle").value.trim(); if (!v) return;
    send({ type: "task_add", title: v, due: $("taskdue").value || null }); $("tasktitle").value = ""; $("taskdue").value = "";
  };

  // ---------------------------------------------------------------- controls
  $("say").onsubmit = (e) => {
    e.preventDefault(); const v = $("text").value.trim(); if (!v) return;
    send({ type: "command", text: v }); $("text").value = "";
  };
  $("stop").onclick = () => send({ type: "stop" });
  document.querySelectorAll(".tab").forEach((t) => (t.onclick = () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("on", x === t));
    $("pane-chat").hidden = t.dataset.tab !== "chat"; $("pane-tasks").hidden = t.dataset.tab !== "tasks";
  }));
  let held = false;
  const ptt = (down) => { if (down === held) return; held = down; $("ptt").classList.toggle("held", down); send({ type: "ptt", down }); };
  $("ptt").onpointerdown = () => ptt(true);
  window.addEventListener("pointerup", () => ptt(false));
  const typing = () => /INPUT|TEXTAREA/.test(document.activeElement.tagName);
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { send({ type: "stop" }); $("text").blur(); }
    else if (e.key === "/" && !typing()) { e.preventDefault(); document.querySelector('.tab[data-tab="chat"]').click(); $("text").focus(); }
    else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("text").focus(); }
    else if (e.code === "Space" && !typing() && !e.repeat) { e.preventDefault(); ptt(true); }
  });
  window.addEventListener("keyup", (e) => { if (e.code === "Space" && held) ptt(false); });
  setInterval(() => {
    const d = new Date();
    $("clock").textContent = d.toTimeString().slice(0, 8);
    $("date").textContent = d.toLocaleDateString(undefined, { weekday: "short", day: "2-digit", month: "short" }).toUpperCase();
  }, 500);

  // ---------------------------------------------------------------- the core (canvas)
  const core = (() => {
    const cv = $("core"), g = cv.getContext("2d");
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const BARS = 96, bars = new Float32Array(BARS), seed = Array.from({ length: BARS }, (_, i) => Math.sin(i * 12.9898) * 43758.5453 % 1);
    let W = 0, H = 0, dpr = 1, st = "idle", level = 0, target = 0, lastLevel = 0, spin = 0, t0 = performance.now(), energy = 0;
    const P = {   // per state: accent rgb, ring speed, how lively the bars are when no loudness arrives
      idle: { c: [87, 207, 255], speed: .12, base: .04 },
      listening: { c: [120, 235, 255], speed: .3, base: .1 },
      thinking: { c: [200, 240, 255], speed: 1.5, base: .14 },
      speaking: { c: [87, 207, 255], speed: .45, base: .0 },
      waiting_permission: { c: [255, 178, 74], speed: .08, base: .05 },
    };
    function size() {
      const r = cv.getBoundingClientRect(); dpr = Math.min(2, window.devicePixelRatio || 1);
      W = r.width; H = r.height; cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
    }
    new ResizeObserver(size).observe(cv); size();
    const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
    function arc(r, a0, a1, w, col) { g.beginPath(); g.arc(0, 0, r, a0, a1); g.lineWidth = w; g.strokeStyle = col; g.stroke(); }
    function ring(r, segs, gap, rot, w, col) {
      const step = (Math.PI * 2) / segs;
      for (let i = 0; i < segs; i++) arc(r, rot + i * step + gap / 2, rot + (i + 1) * step - gap / 2, w, col);
    }
    function frame(now) {
      const dt = Math.min(.05, (now - t0) / 1000); t0 = now;
      const p = P[st] || P.idle, c = p.c, T = now / 1000;
      // loudness: real values from the backend while they arrive, otherwise a gentle synthetic pulse
      const fresh = now - lastLevel < 350;
      let want = fresh ? target : (st === "speaking" ? .35 + .3 * Math.abs(Math.sin(T * 7.3) * Math.sin(T * 3.1)) : p.base);
      level += (want - level) * Math.min(1, dt * (want > level ? 22 : 7));
      energy += (level - energy) * Math.min(1, dt * 3);
      spin += dt * p.speed * (1 + energy * 1.6);
      g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
      const R = Math.max(60, Math.min(W, H * .92) * .36);
      g.translate(W / 2, H * .43);

      // soft glow that swells with the voice
      const glow = g.createRadialGradient(0, 0, R * .1, 0, 0, R * 1.5);
      glow.addColorStop(0, rgba(c, .16 + level * .22)); glow.addColorStop(1, rgba(c, 0));
      g.fillStyle = glow; g.beginPath(); g.arc(0, 0, R * 1.5, 0, 7); g.fill();

      // outer scale: 120 ticks, every fifth longer, drifting slowly
      g.save(); g.rotate(spin * .25);
      for (let i = 0; i < 120; i++) {
        const a = (i / 120) * Math.PI * 2, long = i % 5 === 0, r1 = R * 1.22, r2 = r1 + (long ? R * .05 : R * .022);
        g.beginPath(); g.moveTo(Math.cos(a) * r1, Math.sin(a) * r1); g.lineTo(Math.cos(a) * r2, Math.sin(a) * r2);
        g.lineWidth = 1; g.strokeStyle = rgba(c, long ? .55 : .22); g.stroke();
      }
      g.restore();
      arc(R * 1.3, 0, 7, 1, rgba(c, .12));

      // segmented rings turning against each other
      ring(R * 1.12, 3, .5, spin * .9, 2, rgba(c, .75));
      ring(R * 1.04, 12, .1, -spin * .55, 5, rgba(c, .16));
      ring(R * .93, 2, 1.9, -spin * 1.4, 1.5, rgba(c, .9));
      ring(R * .93, 40, .06, spin * .3, 1, rgba(c, .22));

      // the voice: bars around the core, driven by loudness
      for (let i = 0; i < BARS; i++) {
        const wob = .5 + .5 * Math.sin(T * (5 + seed[i] * 9) + i * .7) * Math.sin(T * 2.3 + i * .21);
        const mirror = i < BARS / 2 ? i : BARS - i;                       // left-right symmetric
        const shape = .35 + .65 * Math.abs(Math.sin(mirror * .19 + T * 1.7));
        const v = Math.max(.035, level * wob * shape + p.base * .6 * wob);
        bars[i] += (v - bars[i]) * Math.min(1, dt * 24);
        const a = (i / BARS) * Math.PI * 2 - Math.PI / 2, r1 = R * .6, r2 = r1 + bars[i] * R * .3;
        g.beginPath(); g.moveTo(Math.cos(a) * r1, Math.sin(a) * r1); g.lineTo(Math.cos(a) * r2, Math.sin(a) * r2);
        g.lineWidth = Math.max(1.2, R * .012); g.strokeStyle = rgba(c, .35 + bars[i] * .65); g.stroke();
      }
      arc(R * .58, 0, 7, 1, rgba(c, .5));

      // inner core: breathing disc, sweep line while working
      const breathe = st === "idle" || st === "waiting_permission" ? .03 * Math.sin(T * 1.6) : 0;
      const rc = R * (.34 + level * .1 + breathe);
      const disc = g.createRadialGradient(0, 0, 0, 0, 0, rc);
      disc.addColorStop(0, rgba([235, 250, 255], .85 + level * .15)); disc.addColorStop(.35, rgba(c, .55)); disc.addColorStop(1, rgba(c, .04));
      g.fillStyle = disc; g.beginPath(); g.arc(0, 0, rc, 0, 7); g.fill();
      arc(R * .46, 0, 7, 1, rgba(c, .3));
      ring(R * .46, 6, .7, spin * 2.2, 2.5, rgba(c, .8));
      if (st === "thinking") { g.save(); g.rotate(T * 3.2); arc(R * .52, 0, 1.1, 3, rgba([235, 250, 255], .9)); g.restore(); }
      if (st === "listening") arc(R * (.62 + ((T * .9) % 1) * .5), 0, 7, 1.5, rgba(c, .5 * (1 - ((T * .9) % 1))));

      if (!still) requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
    if (still) setInterval(() => requestAnimationFrame(frame), 250);
    return {
      setState(s) { st = s; if (s !== "speaking" && s !== "listening") target = 0; },
      push(v) { target = Math.max(0, Math.min(1, v)); lastLevel = performance.now(); },
    };
  })();

  connect();
})();
