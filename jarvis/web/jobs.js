// Jobs and "Needs your yes".
// - The Jobs tab lists background jobs: what each is doing, its log, and Stop.
// - "Needs your yes" holds what waits for you: drafted replies and job steps that ask first.
// Sending or discarding a draft waits six seconds with an Undo button, so a misclick never sends mail.
(function () {
  const list = document.getElementById("joblist");
  const needs = document.getElementById("preparedlist");
  const needsCount = document.getElementById("needscount");
  const needsEmpty = document.getElementById("needsempty");
  const count = document.getElementById("jobcount");
  const form = document.getElementById("jobform");
  const goal = document.getElementById("jobgoal");
  if (!list) return;
  const STATUS = { running: "running", waiting: "waiting for you", done: "done", failed: "failed",
    stopped: "stopped", interrupted: "interrupted by a restart" };
  const send = (o) => !!(window.JarvisSend && window.JarvisSend(o));
  const toast = (msg, onUndo, ms) => window.JarvisToast && window.JarvisToast(msg, onUndo, ms);
  const HOLD_MS = 6000;
  let lastJobs = [], lastPrepared = [];
  const held = new Map();                                   // draft id -> {timer, allow}: waiting out the undo time

  function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

  // ---- redrawing: a running job publishes every 2 s, so only what changed is replaced. Scroll positions, an opened
  // or closed log and the button under the cursor stay as they are.
  const SCROLLS = [".draft-body", ".draft-detail", "ul"];
  function patch(parent, rows) {                 // rows: {key, html}, or {key, cls, rows} for an item with parts
    const keys = new Set(rows.map((r) => r.key)), have = new Map();
    [...parent.children].forEach((el) => { if (keys.has(el.dataset.key)) have.set(el.dataset.key, el); else el.remove(); });
    let at = parent.firstElementChild;
    rows.forEach((r) => {
      let el = have.get(r.key);
      if (r.rows) {
        if (!el) { el = document.createElement("li"); el.dataset.key = r.key; }
        if (el.className !== r.cls) el.className = r.cls;
        patch(el, r.rows);
      } else if (!el || el.html !== r.html) {
        const old = el, t = document.createElement("template");
        t.innerHTML = r.html.trim();
        el = t.content.firstElementChild; el.dataset.key = r.key; el.html = r.html;
        if (old) {
          if (el.tagName === "DETAILS") el.open = old.open;
          const tops = SCROLLS.map((s) => old.querySelector(s)?.scrollTop || 0);
          if (at === old) at = el;
          old.replaceWith(el);
          SCROLLS.forEach((s, i) => { const x = el.querySelector(s); if (x) x.scrollTop = tops[i]; });
        }
      }
      if (el === at) at = at.nextElementSibling; else parent.insertBefore(el, at);
    });
  }

  // ---- what waits for you
  function drawNeeds() {
    if (!needs) return;
    const drafts = lastPrepared.filter((it) => !held.has(it.id));
    const approvals = [];
    lastJobs.forEach((j) => (j.approvals || []).forEach((a) => { if (a.state === "pending") approvals.push({ job: j, a }); }));
    const total = drafts.length + approvals.length;
    if (needsCount) { needsCount.textContent = `${total} waiting`; needsCount.style.color = total ? "var(--warn)" : ""; }
    if (needsEmpty) needsEmpty.hidden = total > 0;
    const rows = approvals.map(({ job, a }) => ({ key: `a:${job.id}:${a.id}`, html:
      `<li class="draft"><div class="draft-from">Job · ${esc(job.goal)}</div>
        <p class="draft-body"><span class="tag">Asks first</span>${esc(a.reason || a.tool)}</p>
        ${a.detail ? `<pre class="draft-detail">${esc(a.detail)}</pre>` : ""}
        <div class="draft-b"><button class="send" data-allow="1" data-job="${esc(job.id)}" data-aid="${esc(a.id)}">Allow</button>
          <button class="btn" data-allow="0" data-job="${esc(job.id)}" data-aid="${esc(a.id)}">Deny</button></div></li>` })).concat(
      drafts.map((it) => ({ key: `d:${it.id}`, html:
      `<li class="draft"><div class="draft-from">${it.kind === "report" ? "Report" : "Mail"} · ${esc(it.title)}</div>
        <pre class="draft-body"><span class="tag">${it.kind === "report" ? "Report" : "Draft"}</span>${esc(it.body)}</pre>
        <div class="draft-b"><button class="send" data-prep="1" data-id="${esc(it.id)}" data-kind="${esc(it.kind)}">${it.kind === "report" ? "Mark read" : "Send"}</button>
          <button class="btn" data-prep="0" data-id="${esc(it.id)}">Discard</button></div></li>` })));
    // what is already on screen keeps its place and new items go underneath: an Allow never moves under the cursor
    const shown = [...needs.children].map((el) => el.dataset.key);
    const place = (r) => (shown.includes(r.key) ? shown.indexOf(r.key) : shown.length);
    patch(needs, rows.sort((x, y) => place(x) - place(y)));
    if (window.JarvisSuggest) window.JarvisSuggest.refresh();                 // suggestions make room for what needs a yes
  }

  function renderPrepared(items) { lastPrepared = items || []; drawNeeds(); }

  // One toast, so its Undo takes back everything still waiting, not only the last press.
  function undoAll() { held.forEach((h) => clearTimeout(h.timer)); held.clear(); drawNeeds(); }

  function hold(id, allow, msg) {
    if (held.has(id)) return;
    const timer = setTimeout(() => {
      held.delete(id);
      if (!send({ type: "prepared_answer", id, allow })) { drawNeeds(); toast("Not connected: nothing was sent. The draft is back."); }
    }, HOLD_MS);
    held.set(id, { timer, allow });
    drawNeeds();
    toast(held.size > 1 ? `${msg}. Undo takes back all ${held.size}` : msg, undoAll, HOLD_MS);
  }

  needs && needs.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.dataset.job) { send({ type: "job_answer", job: b.dataset.job, approval: b.dataset.aid, allow: b.dataset.allow === "1" }); return; }
    if (!b.dataset.id) return;
    const allow = b.dataset.prep === "1";
    if (allow && b.dataset.kind === "report") send({ type: "prepared_answer", id: b.dataset.id, allow: true });
    else hold(b.dataset.id, allow, allow ? "Sending in 6 seconds" : "Discarding in 6 seconds");
  });

  // ---- the Jobs tab
  function render(jobs) {
    if (!jobs) return;
    lastJobs = jobs; drawNeeds();
    const live = jobs.filter((j) => j.status === "running" || j.status === "waiting");
    if (count) count.textContent = live.length ? String(live.length) : "";
    if (!jobs.length) { list.innerHTML = '<li class="empty">No jobs yet. Start one below, or say "start a job to ..."</li>'; return; }
    patch(list, jobs.slice().reverse().map((j) => {
      const live2 = j.status === "running" || j.status === "waiting";
      const pend = (j.approvals || []).filter((a) => a.state === "pending").length;
      const parts = [
        { key: "h", html: `<div class="job-h"><b>${esc(j.goal)}</b><span class="job-st">${esc(STATUS[j.status] || j.status)}</span></div>` },
        { key: "meta", html: `<div class="job-meta">${j.steps || 0} of ${j.max_steps} steps${live2 ? " · working" : ""}${pend ? ` · ${pend} waiting in "Needs your yes"` : ""}</div>` },
        j.live && live2 && { key: "live", html: `<div class="job-live"><b>thinking</b> ${esc(j.live)}</div>` },
        { key: "log", html: `<details class="job-log"${live2 ? " open" : ""}><summary>what it did (${(j.log || []).length})</summary>
          <ul>${(j.log || []).slice(-12).map((l) => `<li><span class="jt">${esc((l.at || "").slice(11, 16))}</span> ${esc(l.text)}</li>`).join("")}</ul>
        </details>` },
        live2 && { key: "stop", html: `<button class="btn job-stop" data-stop="${esc(j.id)}">Stop this job</button>` },
      ];
      return { key: String(j.id), cls: `job job-${j.status}`, rows: parts.filter(Boolean) };
    }));
  }

  list.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (b && b.dataset.stop) send({ type: "job_stop", job: b.dataset.stop });
  });
  if (form) form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const g = goal.value.trim();
    if (!g) return;
    if (send({ type: "job_start", goal: g })) goal.value = "";
  });

  window.JarvisJobs = { render, renderPrepared };
})();
