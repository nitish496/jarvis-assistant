// Jobs and "Needs your yes".
// - The Jobs tab lists background jobs: the plan with what is done, current and next, what it waits for, Stop, and
//   afterwards the result: the answer first, then details and sources, to copy or to save.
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
          const parts = (x) => [...x.querySelectorAll("a, button, summary")], held = parts(old).indexOf(document.activeElement);
          if (el.tagName === "DETAILS") el.open = old.open;
          const tops = SCROLLS.map((s) => old.querySelector(s)?.scrollTop || 0);
          if (at === old) at = el;
          old.replaceWith(el);
          SCROLLS.forEach((s, i) => { const x = el.querySelector(s); if (x) x.scrollTop = tops[i]; });
          if (held >= 0) (parts(el)[held] || el).focus({ preventScroll: true });      // the keyboard stays where it was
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
  const isLive = (j) => j.status === "running" || j.status === "waiting";
  const clock = (iso) => String(iso || "").slice(11, 16);
  function span(s) {
    const m = Math.floor(Math.max(0, s) / 60);
    return m < 1 ? "under a minute" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
  }
  function metaLine(j, plan) {
    if (isLive(j)) {
      const at = plan.findIndex((p) => p.state === "now") + 1;
      const step = at ? `Step ${at} of ${plan.length}` : plan.length ? "Writing the report" : "";
      return [step, `${step ? "running" : "Running"} ${span(Date.now() / 1000 - (j.started_at || Date.now() / 1000))}`].filter(Boolean).join(" · ");
    }
    const day = String(j.ended || "").slice(0, 10), now = new Date();
    const today = new Date(now - now.getTimezoneOffset() * 6e4).toISOString().slice(0, 10);
    const when = day === today ? clock(j.ended) : day ? new Date(day + "T12:00").toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "";
    // (after a restart the end is when Jarvis came back, so the time it took would be wrong)
    const took = j.status !== "interrupted" && j.ended_ts && j.started_at ? `took ${span(j.ended_ts - j.started_at)}` : "";
    return [when && `${j.status === "done" ? "Finished" : "Ended"} ${when}`, took].filter(Boolean).join(" · ");
  }
  const STEP = { done: "Done", now: "Current step", next: "Next" };
  function planHtml(j, plan) {
    return `<ol class="job-plan">${plan.map((p) => `<li class="${esc(p.state)}"${p.state === "now" ? ' aria-current="step"' : ""}><i aria-hidden="true"></i><span><span class="sr">${
      esc(p.state === "next" && !isLive(j) ? "Not done" : STEP[p.state] || "")}: </span>${esc(p.text)}${p.his ? '<em>added by you</em>' : ""}</span></li>`).join("")}</ol>`;
  }
  // The result is text a model wrote after reading web pages: all of it is escaped, and only an http(s) source is a link
  // (the server has checked the address too). The site a link really goes to is always shown.
  function sourceHtml(s) {
    const ok = /^https?:\/\/[^\s"'<>]+$/i.test(s.url || "");
    return ok ? `<li><a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title || s.host)}</a> <span>${esc(s.host)}</span></li>` : `<li>${esc(s.title)}</li>`;
  }
  const ITEM = /^(?:- |(\d{1,2}[.)]) )/;
  function detailsHtml(text) {
    let html = "", open = false;
    String(text || "").split("\n").forEach((line) => {
      const m = ITEM.exec(line);
      if (m && !open) html += "<ul>"; else if (!m && open) html += "</ul>";
      open = !!m;
      if (m) html += `<li${m[1] ? ` data-n="${esc(m[1])}"` : ""}>${esc(line.slice(m[0].length))}</li>`; else if (line.trim()) html += `<p>${esc(line)}</p>`;
    });
    return html + (open ? "</ul>" : "");
  }
  function resultRows(j, newest) {
    const c = j.card, rows = [];
    if (!c || isLive(j)) return rows;
    if (c.answer) rows.push({ key: "ans", html: `<div class="job-ans">${c.partial ? "<b>What it had so far</b>" : ""}<p>${esc(c.answer)}</p></div>` });
    const src = c.sources || [];
    if (c.details || src.length) rows.push({ key: "more", html: `<details class="job-more"${newest ? " open" : ""}><summary>Details${src.length ? ` and ${src.length} source${src.length > 1 ? "s" : ""}` : ""}</summary>
      <div class="job-det">${detailsHtml(c.details)}${src.length ? `<h4>Sources</h4><ol class="job-src">${src.map(sourceHtml).join("")}</ol>` : ""}</div></details>` });
    return rows;
  }
  function buttons(j) {
    const b = [], id = esc(j.id), saved = j.saved || {};
    if (j.can_restart) b.push(`<button class="btn go" data-again="${id}">Start again</button>`);
    if (j.card && !isLive(j)) b.push(`<button class="btn" data-copy="${id}">Copy</button>`,
      ...["note", "file"].map((k) => `<button class="btn" data-save="${k}" data-id="${id}"${saved[k] ? " disabled" : ""}>${saved[k] ? "Saved" : "Save"} as ${k}</button>`));
    return b.length ? { key: "b", html: `<div class="job-b">${b.join("")}</div>` } : null;
  }
  function jobRows(j, newest) {
    const live = isLive(j), plan = j.plan || [], wait = (j.approvals || []).find((a) => a.state === "pending");
    const later = plan.length ? [] : (j.notes || []).map((n) => `${n.given ? "You added" : live ? "Added for its next step" : "Not taken up"}: ${n.text}`);
    const log = (j.log || []).filter((l) => !(j.card && /^Report( so far)?: /.test(l.text || "")));
    return [
      { key: "h", html: `<div class="job-h"><b>${esc(j.goal)}</b><span class="job-st">${esc(STATUS[j.status] || j.status)}</span></div>` },
      { key: "meta", html: `<div class="job-meta">${esc(metaLine(j, plan))}</div>` },
      live && { key: "stop", html: `<button class="btn job-stop" data-stop="${esc(j.id)}" aria-label="Stop this job: ${esc(j.goal)}">Stop</button>` },
      j.outcome && { key: "out", html: `<p class="job-out">${esc(j.outcome)}</p>` },
      plan.length && (j.status !== "done" || plan.some((p) => p.state !== "done")) && { key: "plan", html: planHtml(j, plan) },
      later.length && { key: "notes", html: `<div class="job-notes">${later.map((t) => `<p>${esc(t)}</p>`).join("")}</div>` },
      live && { key: "now", html: wait && j.status === "waiting" ? `<div class="job-now wait" title="${esc(wait.reason || "")}">Waiting for your yes above: ${esc(wait.reason || "one step")}</div>`
        : `<div class="job-now" title="${esc(j.doing || "")}">${esc(j.doing || "Getting started")}</div>` },
      live && j.live && !plan.length && { key: "live", html: `<div class="job-live">${esc(j.live)}</div>` },
      ...resultRows(j, newest),
      buttons(j),
      { key: "log", html: `<details class="job-log"><summary>What it did (${log.length})</summary>
          <ul>${log.slice(-40).map((l) => `<li><span class="jt">${esc(clock(l.at))}</span> ${esc(l.text)}</li>`).join("")}</ul>
        </details>` },
    ].filter(Boolean);
  }

  const seen = new Map();                                   // job id -> status, to tell a screen reader when one ends
  let shape = "", movedAt = -1e9;
  function render(jobs) {
    if (!jobs) return;
    lastJobs = jobs; drawNeeds();
    const live = jobs.filter(isLive);
    if (count) count.textContent = live.length ? String(live.length) : "";
    const say = document.getElementById("jobsay");
    jobs.forEach((j) => {
      if (say && seen.has(j.id) && seen.get(j.id) !== j.status) say.textContent = `Job ${STATUS[j.status] || j.status}: ${j.goal}`;
      seen.set(j.id, j.status);
    });
    if (!jobs.length) { list.innerHTML = '<li class="empty">No jobs yet. Start one below, or say "start a job to ..."</li>'; return; }
    const newest = jobs.filter((j) => !isLive(j)).reduce((a, j) => (!a || (j.ended_ts || 0) >= (a.ended_ts || 0) ? j : a), null);
    const items = jobs.slice().reverse().map((j) => ({ key: String(j.id), cls: `job job-${j.status}${j === newest || isLive(j) ? "" : " old"}`, rows: jobRows(j, j === newest) }));
    const now = items.map((i) => i.key + i.cls + i.rows.map((r) => r.key)).join();
    if (now !== shape) { shape = now; movedAt = performance.now(); }
    const at = list.contains(document.activeElement) ? document.activeElement.closest("li[data-key]") : null;
    patch(list, items);
    if (at && at.isConnected && !list.contains(document.activeElement)) {       // its button went away: the keyboard stays in the card
      const next = at.querySelector("button:not([disabled]), summary");
      if (next) next.focus({ preventScroll: true });
    }
  }
  setInterval(() => { if (lastJobs.some(isLive) && list.offsetParent) render(lastJobs); }, 15000);      // the running time

  function resultText(j) {                                  // the same text as a saved note
    const c = j.card, out = [j.goal];
    if (j.status !== "done") out.push(j.outcome || "", ...(j.plan || []).map((p) => `${p.state === "done" ? "Done" : "Not done"}: ${p.text}`), "", "What it had written so far:");
    out.push("", c.answer, "", c.details || "");
    if ((c.sources || []).length) out.push("", "Sources:", ...c.sources.map((s) => `- ${s.title}${s.url ? `: ${s.url}` : ""}`));
    return out.join("\n").replace(/\n{3,}/g, "\n\n").trim();
  }

  list.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b || b.disabled) return;
    if (ev.detail && performance.now() - movedAt < 400) return;   // the list has just moved: this click was meant for what was here
    if (b.dataset.stop) send({ type: "job_stop", job: b.dataset.stop });
    else if (b.dataset.again) { if (send({ type: "job_again", job: b.dataset.again })) b.disabled = true; setTimeout(() => { b.disabled = false; }, 4000); }
    else if (b.dataset.save) { if (send({ type: "job_save", job: b.dataset.id, to: b.dataset.save })) b.disabled = true; setTimeout(() => { b.disabled = b.textContent.startsWith("Saved"); }, 4000); }
    else if (b.dataset.copy) {
      const j = lastJobs.find((x) => String(x.id) === b.dataset.copy);
      if (j && j.card) window.JarvisCopy(resultText(j), () => toast("Copied"));
    }
  });
  if (form) form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const g = goal.value.trim();
    if (!g) return;
    if (send({ type: "job_start", goal: g })) goal.value = "";
  });

  window.JarvisJobs = { render, renderPrepared };
})();
