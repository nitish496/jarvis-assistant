// The Memory tab: what Jarvis knows, drawn as a live graph.
// Nodes are notes, hubs are kinds (identity, preference, person...), and links join notes that share a word.
// It polls the memory graph only while the tab is open, keeps each note's place as the graph grows, and a click
// runs a breadth-first search two steps out, so you can see what a fact connects to.
(function () {
  const COLORS = { identity: "#57cfff", preference: "#6ff0b4", person: "#ffb24a", place: "#ff7ad9",
    routine: "#b99bff", project: "#ffe66d", other: "#9fb3c2" };
  const canvas = document.getElementById("memcanvas");
  const info = document.getElementById("memInfo");
  const count = document.getElementById("memcount");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  let nodes = new Map(), links = [], visible = false, timer = null, selected = null, hover = null, dpr = 1;
  let W = 0, H = 0, t0 = performance.now();

  function colorOf(kind) { return COLORS[kind] || COLORS.other; }
  function resize() {
    dpr = window.devicePixelRatio || 1;
    const r = canvas.getBoundingClientRect();
    W = r.width; H = r.height;
    canvas.width = Math.max(1, Math.floor(W * dpr)); canvas.height = Math.max(1, Math.floor(H * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  async function load() {
    try {
      const r = await fetch("/api/memory-graph", { cache: "no-store" });
      const g = await r.json();
      merge(g);
      if (count) count.textContent = g.count ? String(g.count) : "";
    } catch (e) { /* the dashboard is restarting; try again next time */ }
  }

  // Keep positions of nodes we already have, so the graph does not jump when a note is added.
  function merge(g) {
    const seen = new Set();
    for (const n of g.nodes) {
      seen.add(n.id);
      const old = nodes.get(n.id);
      if (old) { Object.assign(old, n); continue; }
      nodes.set(n.id, Object.assign(n, { x: W / 2 + (Math.random() - .5) * 120, y: H / 2 + (Math.random() - .5) * 120, vx: 0, vy: 0, fresh: performance.now() }));
    }
    for (const id of [...nodes.keys()]) if (!seen.has(id)) nodes.delete(id);
    links = g.links.filter((l) => nodes.has(l.source) && nodes.has(l.target));
    if (selected && !nodes.has(selected)) { selected = null; info.textContent = "That note was let go."; }
  }

  // The layout: notes push each other apart, links pull their ends together, everything drifts gently to the middle.
  function step() {
    const arr = [...nodes.values()];
    for (let i = 0; i < arr.length; i++) for (let j = i + 1; j < arr.length; j++) {
      const a = arr[i], b = arr[j];
      let dx = a.x - b.x, dy = a.y - b.y, d2 = dx * dx + dy * dy + 0.01;
      const f = 900 / d2, d = Math.sqrt(d2);
      dx = dx / d * f; dy = dy / d * f;
      a.vx += dx; a.vy += dy; b.vx -= dx; b.vy -= dy;
    }
    for (const l of links) {
      const a = nodes.get(l.source), b = nodes.get(l.target);
      if (!a || !b) continue;
      const dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) + 0.01;
      const k = (d - (l.why === "kind" ? 90 : 60)) * 0.02;
      a.vx += dx / d * k; a.vy += dy / d * k; b.vx -= dx / d * k; b.vy -= dy / d * k;
    }
    for (const n of arr) {
      n.vx += (W / 2 - n.x) * 0.002; n.vy += (H / 2 - n.y) * 0.002;
      if (n === dragging) continue;
      n.vx *= 0.82; n.vy *= 0.82;
      n.x += n.vx; n.y += n.vy;
      n.x = Math.max(12, Math.min(W - 12, n.x)); n.y = Math.max(12, Math.min(H - 12, n.y));
    }
  }

  // Breadth-first search from a note, up to two steps out, over the links.
  function neighbourhood(id, depth = 2) {
    const adj = new Map();
    for (const l of links) {
      if (!adj.has(l.source)) adj.set(l.source, []);
      if (!adj.has(l.target)) adj.set(l.target, []);
      adj.get(l.source).push(l.target); adj.get(l.target).push(l.source);
    }
    const dist = new Map([[id, 0]]), queue = [id];
    while (queue.length) {
      const cur = queue.shift();
      if (dist.get(cur) >= depth) continue;
      for (const nb of adj.get(cur) || []) if (!dist.has(nb)) { dist.set(nb, dist.get(cur) + 1); queue.push(nb); }
    }
    return dist;
  }

  function draw(now) {
    ctx.clearRect(0, 0, W, H);
    const lit = selected ? neighbourhood(selected) : null;
    ctx.lineWidth = 1;
    for (const l of links) {
      const a = nodes.get(l.source), b = nodes.get(l.target);
      if (!a || !b) continue;
      const on = lit && lit.has(l.source) && lit.has(l.target);
      ctx.strokeStyle = on ? "rgba(230,247,255,.8)" : lit ? "rgba(110,190,235,.04)" : "rgba(110,190,235,.22)";
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
    }
    for (const n of nodes.values()) {
      const pulse = now - n.fresh < 1500 ? 1 + 0.6 * (1 - (now - n.fresh) / 1500) : 1;
      const breathe = 1 + 0.08 * Math.sin((now - t0) / 700 + n.x * 0.01);
      const r = (n.kind_node ? 9 : 4 + Math.min(n.used, 12) * 0.25 + (n.pinned ? 2 : 0)) * pulse * breathe;
      const dim = lit && !lit.has(n.id);
      const c = colorOf(n.kind);
      ctx.globalAlpha = dim ? 0.15 : 1;
      ctx.shadowColor = c; ctx.shadowBlur = dim ? 0 : (n.kind_node ? 18 : 10) * pulse;
      ctx.fillStyle = c;
      ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, Math.PI * 2); ctx.fill();
      ctx.shadowBlur = 0;
      if (n.kind_node || n.pinned || n.id === selected || n.id === hover || (lit && lit.has(n.id))) {
        ctx.fillStyle = "rgba(230,247,255,.92)";
        ctx.font = (n.kind_node ? "600 12px " : "11px ") + "ui-monospace, Menlo, monospace";
        const label = n.kind_node ? n.label.toUpperCase() : (n.label.length > 42 ? n.label.slice(0, 41) + "…" : n.label);
        ctx.fillText(label, n.x + r + 5, n.y + 4);
      }
      ctx.globalAlpha = 1;
    }
  }

  let dragging = null;
  function pick(ev) {
    const r = canvas.getBoundingClientRect(), x = ev.clientX - r.left, y = ev.clientY - r.top;
    let best = null, bd = 16 * 16;
    for (const n of nodes.values()) {
      const d = (n.x - x) ** 2 + (n.y - y) ** 2;
      if (d < bd) { bd = d; best = n; }
    }
    return best;
  }
  canvas.addEventListener("pointerdown", (ev) => { dragging = pick(ev); });
  canvas.addEventListener("pointermove", (ev) => {
    if (dragging) {
      const r = canvas.getBoundingClientRect();
      dragging.x = ev.clientX - r.left; dragging.y = ev.clientY - r.top; dragging.vx = dragging.vy = 0;
      return;
    }
    hover = pick(ev);
    if (hover && !hover.kind_node) info.innerHTML = `<b>${esc(hover.kind)}</b> · ${esc(hover.label)}`;
    canvas.style.cursor = hover ? "pointer" : "grab";
  });
  window.addEventListener("pointerup", () => { if (dragging && !dragging.moved) {} dragging = null; });
  canvas.addEventListener("click", (ev) => {
    const n = pick(ev);
    if (!n) { selected = null; info.textContent = "Click a note to see what it connects to."; return; }
    selected = n.id;
    const reach = neighbourhood(n.id);
    const names = [...reach.keys()].filter((id) => id !== n.id && !nodes.get(id).kind_node).map((id) => nodes.get(id).label);
    info.innerHTML = `<b>${esc(n.kind_node ? n.label : n.label)}</b>` + (n.kind_node ? "" : ` · used ${n.used}×`) +
      (names.length ? `<br>connected (two steps): ${esc(names.slice(0, 4).join("; "))}${names.length > 4 ? "…" : ""}` : "");
  });
  function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

  function loop(now) {
    if (visible) { step(); draw(now); }
    requestAnimationFrame(loop);
  }

  window.JarvisMemory = {
    show(on) {
      visible = !!on;
      if (on) { resize(); load(); if (!timer) timer = setInterval(() => { if (visible) load(); }, 3000); }
    },
  };
  window.addEventListener("resize", resize);
  resize();
  requestAnimationFrame(loop);
  load();   // so the count shows before the tab is opened
})();
