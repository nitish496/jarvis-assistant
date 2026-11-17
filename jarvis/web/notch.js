/* Jarvis in the notch: the same live link as the dashboard, drawn small. The native shell (JarvisNotch.app)
   opens and closes it on hover; this page tells the shell when it wants to stay open (typing, a question
   waiting) or to pop open for a moment (Jarvis answering). Works in a normal browser too, for testing. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const native = (m) => { try { window.webkit.messageHandlers.notch.postMessage(m); } catch (e) { /* plain browser */ } };
  const WORD = { idle: "JARVIS", listening: "LISTENING", thinking: "WORKING", speaking: "SPEAKING", waiting_permission: "YOUR OK?" };
  let ws = null, retry = 500, live = null, asks = new Map(), open = false;

  const mini = window.JarvisCore($("mini"));
  const big = window.JarvisCore($("big"));
  const cores = [mini, big];

  // ---------------------------------------------------------------- link
  const send = (o) => { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); };
  function connect() {
    ws = new WebSocket(`ws://${location.host}/ws`);
    ws.onopen = () => { retry = 500; document.body.classList.remove("offline"); };
    ws.onclose = () => {
      document.body.classList.add("offline"); $("word").textContent = "OFFLINE";
      setTimeout(connect, retry); retry = Math.min(retry * 2, 8000);
    };
    ws.onmessage = (m) => { try { handle(JSON.parse(m.data)); } catch (e) { console.error(e); } };
  }
  function handle(ev) {
    switch (ev.type) {
      case "snapshot":
        $("log").innerHTML = ""; live = null; asks.clear();
        (ev.transcript || []).slice(-30).forEach((t) => add(t.role, t.text, true));
        if (!(ev.transcript || []).length) $("log").innerHTML = '<p class="empty">Say "Jarvis", or type here.</p>';
        (ev.permissions || []).forEach((p) => asks.set(p.id, p)); showAsk();
        setState(ev.state || "idle"); break;
      case "state": setState(ev.state); break;
      case "transcript":
        add(ev.role, ev.text, ev.final !== false);
        break;
      case "permission":
        if (ev.status === "pending") asks.set(ev.id, ev); else asks.delete(ev.id);
        showAsk(); break;
      case "level": cores.forEach((c) => c.push(ev.v || 0, ev.source)); break;
      case "stop": cores.forEach((c) => c.push(0, "voice")); break;
    }
  }

  // ---------------------------------------------------------------- state, chat, questions
  let shown = "idle";
  function setState(s) {
    if (s === "speaking" && shown !== "speaking") native({ speaking: true });       // show while Jarvis talks
    else if (s !== "speaking" && shown === "speaking") native({ speaking: false }); // then hide again
    shown = s;
    document.body.dataset.state = s;
    if (!document.body.classList.contains("offline")) $("word").textContent = WORD[s] || s.toUpperCase();
    cores.forEach((c) => c.setState(s));
  }
  function add(role, text, final) {
    const log = $("log"); const empty = log.querySelector(".empty"); if (empty) empty.remove();
    const mine = role === "user";
    if (!mine && live) {                                   // a streaming reply grows in place
      live.textContent = text;
      if (final) { live.classList.remove("live"); live = null; }
    } else {
      const d = document.createElement("div");
      d.className = `msg ${mine ? "you" : "jarvis"}${final ? "" : " live"}`;
      d.textContent = text;
      log.appendChild(d); if (!mine && !final) live = d;
      while (log.children.length > 40) log.firstChild.remove();
    }
    log.scrollTop = log.scrollHeight;
  }
  function showAsk() {
    const p = [...asks.values()][0];
    $("ask").classList.toggle("on", !!p);
    if (p) { $("ask-t").textContent = p.summary || p.text || "Allow this?"; $("ask").dataset.id = p.id; }
    native({ hold: !!p });                                 // stay open while a question waits
  }
  $("yes").onclick = () => send({ type: "permission", id: $("ask").dataset.id, allow: true });
  $("no").onclick = () => send({ type: "permission", id: $("ask").dataset.id, allow: false });

  // ---------------------------------------------------------------- typing and buttons
  $("say").onsubmit = (e) => {
    e.preventDefault();
    const text = $("text").value.trim(); if (!text) return;
    send({ type: "command", text }); $("text").value = ""; typingNow();
  };
  const typingNow = () => native({ typing: document.activeElement === $("text") && $("text").value.length > 0 });
  $("text").addEventListener("input", typingNow);
  $("text").addEventListener("blur", typingNow);
  $("text").addEventListener("keydown", (e) => { if (e.key === "Escape") { $("text").blur(); native({ close: true }); } });
  let held = false;
  const ptt = (down) => { if (down === held) return; held = down; send({ type: "ptt", down }); };
  $("talk").onpointerdown = () => ptt(true);
  window.addEventListener("pointerup", () => ptt(false));
  $("stop").onclick = () => send({ type: "stop" });
  $("dash").onclick = () => native({ dashboard: true });

  // the shell calls this when it opens or closes the panel
  window.notchOpen = (on) => {
    open = !!on; document.body.classList.toggle("open", open);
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
