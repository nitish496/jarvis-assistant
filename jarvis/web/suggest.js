// "Jarvis noticed": suggestions the server found by looking (a deadline, a clash, a reply owed). The best one is open,
// the others are one line each and open when chosen. Nothing here acts by itself: every button only sends his answer.
// All the words come from mail, calendars and tasks, so they are only ever set as text.
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const panel = $("noticed"), list = $("noticed-list");
  if (!panel) return;
  const KIND = { deadline: "Deadlines", clash: "Calendar clashes", get_ready: "Getting ready for a class or meeting",
    owed_reply: "Replies you owe", follow_up: "Follow-ups on your own mail", missed: "Missed deadlines" };
  const kindName = (k) => KIND[k] || String(k).replace(/_/g, " ");
  const toast = (msg) => window.JarvisToast && window.JarvisToast(msg, null, 4000);
  let items = [], chosen = null, asking = false, on = true, muted = [], drawn = "", opened = null, openedAt = 0, retry = null;

  // The panel sits above the tabs, so a new suggestion moves them. That waits while the mouse is busy in this column.
  const col = panel.closest(".col"); let moved = 0;
  col.addEventListener("pointermove", () => { moved = performance.now(); });
  col.addEventListener("pointerleave", () => { moved = 0; });
  const busy = () => moved && performance.now() - moved < 3000;

  const el = (tag, cls, text) => { const x = document.createElement(tag); if (cls) x.className = cls; if (text != null) x.textContent = String(text); return x; };
  const button = (cls, text, act, id) => { const b = el("button", cls, text); b.type = "button"; b.dataset.act = act; b.dataset.id = id; return b; };

  function card(it) {                                          // the open one: what, why, how he knows, and the answers
    const li = el("li", "sug open"), h = el("h3", "sug-t", it.title); h.tabIndex = -1; h.dataset.id = it.id;
    li.append(h);
    if (it.why) li.append(el("p", "sug-why", it.why));
    const facts = (it.evidence || []).slice(0, 3).filter(Boolean);
    if (facts.length) { const ul = el("ul", "sug-ev"); facts.forEach((f) => ul.append(el("li", "", f))); li.append(ul); }
    const row = el("div", "sug-b");
    row.append(button("send", it.yes || "Yes", "yes", it.id), button("btn", "Later", "later", it.id), button("btn", "No", "no", it.id));
    const never = button("sug-never", "Don't suggest this kind", "never", it.id);
    never.title = `Stop suggesting: ${kindName(it.kind)}. You can bring it back in Settings.`;
    [...row.children].forEach((b) => b.setAttribute("aria-label", `${b.textContent}: ${it.title}`));
    li.append(row, never);
    return li;
  }
  function line(it) {
    const li = el("li", "sug"), b = button("sug-line", null, "open", it.id);
    b.append(el("span", "", it.title)); b.setAttribute("aria-expanded", "false"); b.title = it.title;
    li.append(b); return li;
  }

  function visible() {
    const now = Date.now() / 1000;
    return on ? items.filter((it) => !it.expires || it.expires > now).slice(0, 5) : [];
  }
  function draw(his) {                                         // his: he pressed something, so it is shown at once
    const show = visible();
    // what needs a yes comes first: with something waiting there, every suggestion stays a single line until he opens one
    const crowded = $("preparedlist").children.length > 0;
    const open = show.find((it) => it.id === chosen) || (crowded ? null : show[0]) || null;
    const now = JSON.stringify([show, open && open.id]);
    if (now === drawn) return;
    if (!his && busy()) { clearTimeout(retry); retry = setTimeout(draw, 500); return; }
    const inside = panel.contains(document.activeElement), was = inside && document.activeElement.dataset;
    drawn = now;
    list.replaceChildren(...show.map((it) => (it === open ? card(it) : line(it))));
    panel.hidden = !show.length;
    if ((open && open.id) !== opened) {
      opened = open && open.id; openedAt = performance.now();
      if (open && !his) $("noticed-say").textContent = `Jarvis noticed: ${open.title}`;
    }
    count();
    if (inside) {                                              // the keyboard stays where it was, or goes to the next one
      const same = was.id && [...list.querySelectorAll("[data-id]")].find((x) => x.dataset.id === was.id && x.dataset.act === was.act);
      const to = same || list.querySelector(".sug-t") || list.querySelector("button"); if (to) to.focus({ preventScroll: true });
    }
  }
  function count() { const n = list.children.length; $("noticed-n").textContent = asking ? "after your answer" : n > 1 ? String(n) : ""; }

  list.addEventListener("click", (ev) => {
    const b = ev.target.closest("button"); if (!b) return;
    const id = b.dataset.id, act = b.dataset.act, it = items.find((x) => String(x.id) === id); if (!it) return;
    if (act === "open") { chosen = it.id; draw(true); const h = list.querySelector(".sug-t"); if (h) h.focus({ preventScroll: true }); return; }
    // the next card slides under the mouse when one is answered: a double click must not answer that one too
    if (ev.detail && performance.now() - openedAt < 450) return;
    if (!window.JarvisSend({ type: "suggestion_answer", id: it.id, answer: act })) return;       // it says so itself
    if (act === "later") toast("I will bring it back in 3 hours.");
    if (act === "never") toast(`Stopped: ${kindName(it.kind)}. Settings brings it back.`);
    items = items.filter((x) => x !== it && !(act === "never" && x.kind === it.kind)); chosen = null; draw(true);
  });

  // ---- Settings: on or off, and the kinds he stopped
  function drawSettings() {
    $("set-proactive").checked = on;
    const box = $("set-muted"); box.replaceChildren();
    muted.forEach((k) => {
      const row = el("div", "mailrow"), b = button("btn", "Bring back", "unmute", k);
      b.setAttribute("aria-label", `Bring back: ${kindName(k)}`);
      b.onclick = () => window.JarvisSend({ type: "proactive_unmute", kind: k });
      row.append(el("span", "", `${kindName(k)}: stopped`), b); box.append(row);
    });
    box.hidden = !muted.length;
  }
  function turn(want) { if (!window.JarvisSend({ type: "proactive", on: want })) drawSettings(); }
  $("set-proactive").onchange = (e) => turn(e.target.checked);

  window.JarvisSuggest = {
    render(next) { items = Array.isArray(next) ? next.filter((x) => x && x.id != null && x.title) : []; draw(); },
    setProactive(p) { on = !p || p.on !== false; muted = (p && Array.isArray(p.muted)) ? p.muted : []; drawSettings(); draw(true); },
    ask(waiting) { asking = waiting; panel.inert = waiting; panel.classList.toggle("wait", waiting); count(); },   // a permission question goes first
    refresh: () => draw(),
    toggle() { const want = !on; if (window.JarvisSend({ type: "proactive", on: want })) toast(want ? "Suggestions are on." : "Suggestions are off."); },
  };
  setInterval(draw, 30000);                                    // one that has run out goes away by itself
  drawSettings();
})();
