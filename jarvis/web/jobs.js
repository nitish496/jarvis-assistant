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
      const last = (j.log || []).slice(-1)[0];
      const live2 = j.status === "running" || j.status === "waiting";
      return `<li class="job job-${esc(j.status)}">
        <div class="job-h"><b>${esc(j.goal)}</b><span class="job-st">${esc(STATUS[j.status] || j.status)}</span></div>
        <div class="job-meta">${j.steps || 0} of ${j.max_steps} steps${last ? " · " + esc(last.text) : ""}</div>
        ${asks}
        ${live2 ? `<button class="btn job-stop" data-stop="${esc(j.id)}">STOP THIS JOB</button>` : ""}
      </li>`;
    }).join("");
  }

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

  window.JarvisJobs = { render };
})();
