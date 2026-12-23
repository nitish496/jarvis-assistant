/* Jarvis in the notch: the same live link as the dashboard, drawn small. The native shell (JarvisNotch.app)
   opens and closes it on hover; this page tells the shell when it wants to stay open (typing, a question
   waiting) or to pop open for a moment (Jarvis answering). Works in a normal browser too, for testing. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const native = (m) => { try { window.webkit.messageHandlers.notch.postMessage(m); } catch (e) { /* plain browser */ } };
  const WORD = { idle: "Online", listening: "Listening", thinking: "Working", speaking: "Speaking", waiting_permission: "Your OK?" };
  let ws = null, retry = 500, live = null, asks = new Map(), open = false;

  const big = window.JarvisCore($("big"), { lite: true });
  big.setPaused(true);                                     // closed notch: draw nothing (CPU), until it opens
  const cores = [big];

  // ---------------------------------------------------------------- equalizer: the loudness of the voice, as small bars
  const eq = $("eq"), eqx = eq.getContext("2d"), BARS = 18, levels = new Array(BARS).fill(0);
  let eqTimer = null;
  function drawEq() {
    const w = eq.width, h = eq.height, gap = 3, bw = (w - gap * (BARS - 1)) / BARS;
    eqx.clearRect(0, 0, w, h);
    eqx.fillStyle = getComputedStyle(document.body).getPropertyValue("--state").trim() || "#57cfff";
    levels.forEach((v, i) => {
      const bh = Math.max(2, Math.min(1, v) * h);                 // never less than a 2 px dot, so the strip is always there
      eqx.globalAlpha = v > 0.02 ? 0.95 : 0.35;
      eqx.fillRect(i * (bw + gap), (h - bh) / 2, bw, bh);
    });
    eqx.globalAlpha = 1;
  }
  function eqPush(v) {                                            // a new loudness reading (0 to 1) enters on the right
    levels.push(Math.max(0, Math.min(1, Number(v) || 0))); levels.shift(); drawEq();
  }
  function eqRun(on) {                                            // while open: bars settle back down when no readings arrive
    if (on && !eqTimer) eqTimer = setInterval(() => { for (let i = 0; i < BARS; i++) levels[i] *= 0.86; drawEq(); }, 70);
    if (!on && eqTimer) { clearInterval(eqTimer); eqTimer = null; levels.fill(0); drawEq(); }
  }
  window.notchLevel = (v) => { if (open) eqPush(v); };            // the native shell can feed the strip too
  drawEq();

  // ---------------------------------------------------------------- link
  const send = (o) => { if (ws && ws.readyState === 1) { ws.send(JSON.stringify(o)); return true; } return false; };
  function connect() {
    ws = new WebSocket(`ws://${location.host}/ws`);
    ws.onopen = () => { retry = 500; document.body.classList.remove("offline"); };
    ws.onclose = () => {
      document.body.classList.add("offline"); $("word").textContent = "Offline";
      ptt(false);
      setTimeout(connect, retry); retry = Math.min(retry * 2, 8000);
    };
    ws.onmessage = (m) => { try { handle(JSON.parse(m.data)); } catch (e) { console.error(e); } };
  }
  function showStatus(st) {
    const b = $("statusline"); if (!b || !st) return;
    b.hidden = !st.headline; b.textContent = st.headline || "";
    b.title = "Open the Jobs tab";
    b.onclick = () => native({ dashboard: true, tab: "jobs" });
  }
  function handle(ev) {
    switch (ev.type) {
      case "snapshot":
        if (ev.accent) window.JarvisAccent.apply(ev.accent, cores);
        $("log").innerHTML = ""; live = null; asks.clear();
        (ev.transcript || []).slice(-30).forEach((t) => add(t.role, t.text, true));
        if (!(ev.transcript || []).length) $("log").innerHTML = '<p class="empty">Say "Jarvis", or type here.</p>';
        (ev.permissions || []).forEach((p) => asks.set(p.id, p)); showAsk();
        hints(ev.suggestions, ev.proactive);
        if (ev.stats) setBattery({ ...ev.stats, __server: true });
        window.JarvisLight(ev.light);
        micAsleep = !!ev.mic_sleeping; setMicOff(!!ev.listening_paused);
        if (ev.status) showStatus(ev.status);
        setState(ev.state || "idle"); break;
      case "state": setState(ev.state); break;
      case "suggestions": hints(ev.items); break;
      case "proactive": hints(null, ev); break;
      case "status": showStatus(ev.status); break;
      case "accent": window.JarvisAccent.apply(ev.hex, cores); break;
      case "light": window.JarvisLight(ev.on); break;
      case "stats": window.JarvisLight(ev.light); setBattery({ ...ev, __server: true }); nextRem = ev.next_reminder || null; mailNeed = ev.mail_needing || 0; netOn = ev.online !== false; focusOn = !!ev.focus; setState(shown); break;
      case "net": netOn = !!ev.online; setState(shown); break;
      case "transcript":
        add(ev.role, ev.text, ev.final !== false);
        break;
      case "permission":
        if (ev.status === "pending") asks.set(ev.id, ev); else asks.delete(ev.id);
        showAsk(); break;
      case "level": if (open) { cores.forEach((c) => c.push(ev.v || 0, ev.source)); eqPush(ev.v); } break;
      case "stats": setBattery({ ...ev, __server: true }); break;
      case "listening": setMicOff(!!ev.paused); break;
      case "mic_sleep": micAsleep = !!ev.sleeping; setState(shown); break;
      case "stop": endLive(); cores.forEach((c) => c.push(0, "voice")); levels.fill(0); drawEq(); break;
      case "activity": {                                    // what Jarvis is doing: opening, drafting, checking
        const log = $("log");
        if (log.querySelector(".empty")) log.innerHTML = "";
        const p = document.createElement("p");
        p.className = "act " + (ev.kind || "info");
        p.textContent = "› " + (ev.text || "");
        log.appendChild(p);
        while (log.querySelectorAll(".act").length > 6) log.querySelector(".act").remove();
        log.scrollTop = log.scrollHeight;
        break;
      }
    }
  }

  window.nativeBattery = (pct, charging) => { native_ok = true; setBattery({ battery_percent: pct, battery_charging: charging }); };
  let native_ok = false;                                    // macOS's own reading wins when the shell provides it
  function setBattery(s) {
    if (native_ok && s.__server) return;
    const el = $("bat"), pct = s.battery_percent;
    if (pct == null) { el.hidden = true; return; }               // a desktop Mac has no battery
    el.hidden = false;
    $("batp").textContent = `${Math.round(pct)}%`;
    $("batfill").setAttribute("width", String(Math.max(1, 14.6 * Math.min(100, pct) / 100)));
    $("batbolt").hidden = !s.battery_charging;
    el.classList.toggle("low", pct < 20 && !s.battery_charging);
    el.classList.toggle("chg", !!s.battery_charging);
    el.title = `Battery ${Math.round(pct)}%` + (s.battery_charging ? ", charging" : "");
  }

  // ---------------------------------------------------------------- state, chat, questions
  let shown = "idle", micAsleep = false, micOff = false, nextRem = null, mailNeed = 0, netOn = true, focusOn = false;
  // Glance line: the next reminder's countdown shows under the core while idle, so it's seen without opening anything.
  function idleWord() {
    if (micOff) return "Mic off";
    if (micAsleep) return "Mic asleep";
    if (!netOn) return "NO NET · LOCAL";
    if (focusOn) return "Focus";                            // focus mode: news is held                   // internet gone: Jarvis is thinking on this Mac
    if (nextRem) {
      const m = nextRem.minutes;
      const t = m >= 2880 ? `IN ${Math.round(m / 1440)}D` : m >= 60 ? `IN ${Math.round(m / 60)}H` : `IN ${m}M`;   // minutes, hours, then days (an exam in 3 days reads "IN 3D")
      return `${t} · ${String(nextRem.title).slice(0, 10).toUpperCase()}`;
    }
    if (mailNeed > 0) return `${mailNeed} MAIL`;          // mail that needs him, when no reminder is due
    return "Jarvis";
  }
  function setState(s) {
    if (s === "speaking" && shown !== "speaking") native({ speaking: true });       // show while Jarvis talks
    else if (s !== "speaking" && shown === "speaking") native({ speaking: false }); // then hide again
    shown = s;
    document.body.dataset.state = s;
    if (!document.body.classList.contains("offline")) $("word").textContent = s === "idle" ? idleWord() : (WORD[s] || s.toUpperCase());
    cores.forEach((c) => c.setState(s));
  }
  function endLive() { if (live) { live.classList.remove("live"); live = null; } }   // a reply cut off gets no final line
  function add(role, text, final) {
    const log = $("log"); const empty = log.querySelector(".empty"); if (empty) empty.remove();
    const mine = role === "user";
    if (mine && !asks.size) endLive();                    // with a question waiting, his line is only the answer
    if (!mine && live) {                                   // a streaming reply grows in place
      live.querySelector(".body").textContent = text;
      if (final) { live.classList.remove("live"); live = null; }
    } else {
      const d = document.createElement("div");
      d.className = `msg ${mine ? "you" : "jarvis"}${final ? "" : " live"}`;
      d.innerHTML = `<span class="body"></span><button class="copy" type="button" title="Copy">Copy</button>`;
      d.querySelector(".body").textContent = text;
      d.querySelector(".copy").onclick = (e) => copyText(d.querySelector(".body").textContent, e.target);
      log.appendChild(d); if (!mine && !final) live = d;
      while (log.children.length > 60) log.firstChild.remove();
    }
    if (log.scrollHeight - log.scrollTop - log.clientHeight < 80) log.scrollTop = log.scrollHeight;   // follow, unless he scrolled up to read
  }
  let askedAt = 0;                                       // when the question on screen appeared
  function answerAsk(allow) {
    if (performance.now() - askedAt < 450) return;       // a double click must not answer the next question too
    send({ type: "permission", id: $("ask").dataset.id, allow });
  }
  function showAsk() {
    const p = [...asks.values()][0];
    $("ask").classList.toggle("on", !!p);
    const more = (p && p.detail) || "", d = $("ask-d");     // the whole command or message being approved
    $("ask").parentElement.classList.toggle("reviewing", !!more);   // it takes the room of the chat log
    d.hidden = !more;
    if (d.textContent !== more || (p && $("ask").dataset.id !== p.id)) { d.textContent = more; d.scrollTop = 0; }
    if (p) {
      if ($("ask").dataset.id !== p.id) askedAt = performance.now();
      $("ask-t").textContent = p.summary || p.text || "Allow this?"; $("ask").dataset.id = p.id;
    }
    updateHold();
  }
  // Stay open while a question waits, a file is attached or one is being dragged in. One place decides, so that
  // every reason that goes away also lets the panel close again.
  function updateHold() { native({ hold: asks.size > 0 || attached.length > 0 || uploading > 0 || dragDepth > 0 }); }
  $("yes").onclick = () => answerAsk(true);
  $("no").onclick = () => answerAsk(false);

  // ---------------------------------------------------------------- the best suggestion, on one line
  // Only shown: it never opens the notch, holds it open or takes the keyboard. The dashboard has the why and the rest.
  let hintList = [], hintOn = true, hint = null, hintAt = 0;
  function hints(items, setting) {
    if (setting) hintOn = setting.on !== false;
    if (items || !setting) hintList = Array.isArray(items) ? items : [];
    drawHint();
  }
  function drawHint() {
    const best = hintOn ? hintList.find((x) => x && x.id != null && x.title && !(x.expires && x.expires * 1000 < Date.now())) || null : null;
    if ((best && best.id) !== (hint && hint.id)) hintAt = performance.now();
    hint = best; $("hint").hidden = !best; if (!best) return;
    $("hint-t").textContent = best.title; $("hint-t").title = best.why ? `${best.title}. ${best.why}` : best.title;
    const yes = String(best.yes || "Yes");                     // a long label would leave no room for what it is about
    $("hint-yes").textContent = yes.length > 14 ? "Yes" : yes; $("log").scrollTop = $("log").scrollHeight; $("hint-yes").title = yes;
    $("hint-yes").setAttribute("aria-label", `${yes}: ${best.title}`); $("hint-later").setAttribute("aria-label", `Later: ${best.title}`);
  }
  $("hint").addEventListener("mousedown", (e) => e.preventDefault());        // a press leaves the keyboard where it was
  [["hint-yes", "yes"], ["hint-later", "later"]].forEach(([id, answer]) => {
    $(id).onclick = (e) => {
      if (!hint || e.detail && performance.now() - hintAt < 450) return;     // a double click must not answer the next one too
      if (send({ type: "suggestion_answer", id: hint.id, answer })) { hintList = hintList.filter((x) => x !== hint); drawHint(); }
    };
  });
  setInterval(drawHint, 30000);

  // ---------------------------------------------------------------- files: drop, paste, chips
  const attached = [];
  let dragDepth = 0, uploading = 0;
  function drawChips() {
    const box = $("chips"); box.innerHTML = "";
    attached.forEach((p, i) => {
      const name = p.replace(/\/$/, "").split("/").pop().replace(/^\d{10}_/, "");
      const c = document.createElement("span"); c.className = "chip"; c.title = p;
      c.innerHTML = `<i></i><button type="button" aria-label="Remove">×</button>`;
      c.querySelector("i").textContent = name;
      c.querySelector("button").onclick = () => { attached.splice(i, 1); drawChips(); };
      box.appendChild(c);
    });
    updateHold();
  }
  async function upload(files) {
    if (!files || !files.length) return;
    const fd = new FormData(); [...files].forEach((f) => fd.append("file", f, f.name || "pasted.png"));
    uploading++; updateHold();
    try {
      const r = await fetch("/api/upload", { method: "POST", body: fd });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || r.status);
      j.paths?.forEach((p) => { if (!attached.includes(p)) attached.push(p); });
      $("text").focus();
    } catch (e) { console.error(e); handle({ type: "activity", kind: "error", text: `Could not attach: ${e.message}` }); }
    uploading--; drawChips();
  }
  // drag a file anywhere over the notch; the veil shows while it is over the shell
  window.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; document.body.classList.add("dragging"); updateHold(); });
  window.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; document.body.classList.remove("dragging"); updateHold(); } });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => {
    e.preventDefault(); dragDepth = 0; document.body.classList.remove("dragging");
    upload(e.dataTransfer.files); updateHold();
  });
  // paste: an image or a file from the clipboard is attached; text goes in the box as usual
  window.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData?.files || [])];
    if (files.length) { e.preventDefault(); upload(files); }
  });
  // send with the attachments: the same message format the dashboard uses
  function sendWithFiles(text) {
    const paths = attached.slice();
    const body = text || (paths.length ? "Take a look at what I attached." : "");
    if (!body) return false;
    if (!send({ type: "command", text: paths.length ? body + "\n[Attached: " + paths.join(", ") + "]" : body })) return false;
    attached.length = 0; drawChips();
    return true;
  }

  // copy a reply: the button shows on hover, copies the words only
  function copyText(text, el) {
    const done = () => { if (el) { el.textContent = "Copied"; setTimeout(() => (el.textContent = "Copy"), 1200); } };
    navigator.clipboard?.writeText(text).then(done, () => {});
  }

  // ---------------------------------------------------------------- typing and buttons
  $("say").onsubmit = (e) => {
    e.preventDefault();
    const text = $("text").value.trim();
    if (!text && !attached.length) return;
    if (!sendWithFiles(text)) return;                  // offline: what was typed stays in the box
    $("text").value = ""; typingNow();
  };
  const typingNow = () => native({ typing: document.activeElement === $("text") && $("text").value.length > 0 });
  $("text").addEventListener("input", typingNow);
  $("text").addEventListener("blur", typingNow);
  $("text").addEventListener("keydown", (e) => { if (e.key === "Escape") { $("text").blur(); native({ close: true }); } });
  let held = false;
  const ptt = (down) => { if (down === held) return; held = down; $("talk").classList.toggle("held", down); send({ type: "ptt", down }); };
  $("talk").onpointerdown = () => ptt(true);
  window.addEventListener("pointerup", () => ptt(false));
  // a window left behind never gets the pointerup, and the mic would go on sending
  window.addEventListener("pointercancel", () => ptt(false));
  window.addEventListener("blur", () => ptt(false));
  document.addEventListener("visibilitychange", () => { if (document.hidden) ptt(false); });
  $("stop").onclick = () => send({ type: "stop" });
  // microphone on / off: off closes the microphone itself (the orange dot goes out), not just ignores it
  function setMicOff(off) {
    micOff = !!off; $("mic").classList.toggle("off", micOff); $("mic").setAttribute("aria-pressed", String(!micOff));
    $("mic").title = micOff ? "Microphone is off: click to turn it on" : "Microphone is on: click to turn it off";
    setState(shown);
  }
  $("mic").onclick = () => send({ type: "listening", paused: !micOff });
  // ask about whatever is on the clipboard (text, or a file list), in one press
  $("clip").onclick = async () => {
    let text = "";
    try { text = await navigator.clipboard.readText(); } catch (e) { /* no permission: fall back to the box */ }
    if (!text.trim()) { $("text").focus(); return; }
    send({ type: "command", text: "Here is what I copied, look at it and tell me what matters: " + text.slice(0, 4000) });
  };
  $("dash").onclick = () => native({ dashboard: true });

  // the shell calls this when it opens or closes the panel
  window.notchOpen = (on) => {
    open = !!on; document.body.classList.toggle("open", open);
    big.setPaused(!open); eqRun(open);
    if (open) { setTimeout(() => { $("log").scrollTop = $("log").scrollHeight; }, 30); }
  };
  window.notchFocus = () => $("text").focus();
  window.notchSize = (notch, bar) => {                     // the real notch and menu bar size, from the shell
    document.documentElement.style.setProperty("--notch", `${notch}px`);
    document.documentElement.style.setProperty("--bar", `${bar}px`);
  };
  if (!window.webkit) window.notchOpen(true);              // in a plain browser: show the open panel
  connect();
})();
