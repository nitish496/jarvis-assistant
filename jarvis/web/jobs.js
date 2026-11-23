// The Jobs tab: background jobs, what each is doing, its approvals (Allow / Deny), its log, and Stop.
// Jobs arrive from the server ("jobs" events and the snapshot). Every button sends a message back to the server.
(function () {
  const list = document.getElementById("joblist");
  const count = document.getElementById("jobcount");
  const form = document.getElementById("jobform");
  const goal = document.getElementById("jobgoal");
  if (!list) return;
  const STATUS = { running: "running", waiting: "waiting for you", done: "done", failed: "failed",
    stopped: "stopped", interrupted: "interrupted by a restart" };
  const send = (o) => window.JarvisSend && window.JarvisSend(o);

  function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

  function render(jobs) {
    if (!jobs) return;
    const live = jobs.filter((j) => j.status === "running" || j.status === "waiting");
    const waiting = jobs.reduce((n, j) => n + (j.approvals || []).filter((a) => a.state === "pending").length, 0);
    if (count) count.textContent = waiting ? `${waiting} to OK` : (live.length ? String(live.length) : "");
    if (!jobs.length) { list.innerHTML = '<li class="empty">No jobs yet. Start one below, or say "start a job to ..."</li>'; return; }
    list.innerHTML = jobs.slice().reverse().map((j) => {
      const pending = (j.approvals || []).filter((a) => a.state === "pending");
      const asks = pending.map((a) => `<div class="job-ask"><span>Needs your OK: ${esc(a.reason || a.tool)}</span>
        <span class="job-ask-b"><button class="btn go" data-allow="1" data-job="${esc(j.id)}" data-aid="${esc(a.id)}">ALLOW</button>
        <button class="btn" data-allow="0" data-job="${esc(j.id)}" data-aid="${esc(a.id)}">DENY</button></span></div>`).join("");
      const live2 = j.status === "running" || j.status === "waiting";
      return `<li class="job job-${esc(j.status)}">
        <div class="job-h"><b>${esc(j.goal)}</b><span class="job-st">${esc(STATUS[j.status] || j.status)}</span></div>
        <div class="job-meta">${j.steps || 0} of ${j.max_steps} steps${live2 ? " · working" : ""}</div>
        ${j.live && live2 ? `<div class="job-live"><b>thinking</b> ${esc(j.live)}</div>` : ""}
        <details class="job-log"${live2 ? " open" : ""}><summary>what it did (${(j.log || []).length})</summary>
          <ul>${(j.log || []).slice(-12).map((l) => `<li><span class="jt">${esc((l.at || "").slice(11, 16))}</span> ${esc(l.text)}</li>`).join("")}</ul>
        </details>
        ${asks}
        ${live2 ? `<button class="btn job-stop" data-stop="${esc(j.id)}">STOP THIS JOB</button>` : ""}
      </li>`;
    }).join("");
  }

  const prepared = document.getElementById("preparedlist");
  function renderPrepared(items) {
    if (!prepared) return;
    if (count) { const n = items.length; count.textContent = n ? `${n} to OK` : count.textContent; }
    if (!items.length) { prepared.innerHTML = ""; return; }
    prepared.innerHTML = '<li class="empty">PREPARED FOR YOU · nothing is sent until you approve</li>' + items.map((it) =>
      `<li class="job job-waiting">
        <div class="job-h"><b>${esc(it.title)}</b><span class="job-st">draft</span></div>
        <pre class="job-draft">${esc(it.body)}</pre>
        <div class="job-ask"><span></span><span class="job-ask-b">
          <button class="btn go" data-prep="1" data-id="${esc(it.id)}">${it.kind === "report" ? "MARK READ" : "APPROVE &amp; SEND"}</button>
          <button class="btn" data-prep="0" data-id="${esc(it.id)}">DISMISS</button></span></div>
      </li>`).join("");
  }
  prepared && prepared.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (b && b.dataset.id) send({ type: "prepared_answer", id: b.dataset.id, allow: b.dataset.prep === "1" });
  });

  list.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.dataset.stop) send({ type: "job_stop", job: b.dataset.stop });
    else if (b.dataset.job) send({ type: "job_answer", job: b.dataset.job, approval: b.dataset.aid, allow: b.dataset.allow === "1" });
  });
  if (form) form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const g = goal.value.trim();
    if (!g) return;
    send({ type: "job_start", goal: g });
    goal.value = "";
  });

  window.JarvisJobs = { render, renderPrepared };
})();
