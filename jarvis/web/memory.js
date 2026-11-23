// The Memory tab: what Jarvis knows, drawn as a live graph.
// Nodes are notes; hubs are kinds (identity, preference, person...); links join notes that share a word.
// Features: click a note to see its two-step neighbourhood (breadth-first search), drag notes, drag empty space
// to pan, wheel to zoom, a search box, a kind legend that dims other kinds, and live refresh while the tab is open.
(function () {
  const COLORS = { identity: "#57cfff", preference: "#6ff0b4", person: "#ffb24a", place: "#ff7ad9",
    routine: "#b99bff", project: "#ffe66d", other: "#9fb3c2" };
  const canvas = document.getElementById("memcanvas");
  const info = document.getElementById("memInfo");
  const count = document.getElementById("memcount");
  const legend = document.getElementById("memLegend");
  const search = document.getElementById("memSearch");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");

  let nodes = new Map(), links = [], adj = new Map();
  let visible = false, timer = null, selected = null, hover = null, dragging = null, panning = null;
  let W = 0, H = 0, dpr = 1, t0 = performance.now();
  let view = { k: 1, x: 0, y: 0 };               // zoom and pan: screen = world * k + (x, y)
  let hidden = new Set();                         // kinds switched off in the legend
  let query = "";

  const colorOf = (kind) => COLORS[kind] || COLORS.other;
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const short = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

  function resize() {
    dpr = window.devicePixelRatio || 1;
    const r = canvas.getBoundingClientRect();
    W = Math.max(1, r.width); H = Math.max(1, r.height);
    canvas.width = Math.floor(W * dpr); canvas.height = Math.floor(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  async function load() {
    try {
      const r = await fetch("/api/memory-graph", { cache: "no-store" });
      merge(await r.json());
    } catch (e) { /* the dashboard is restarting; the next poll tries again */ }
  }

  // Keep the place of notes we already have, so the graph does not jump when a note is added.
  function merge(g) {
    const seen = new Set();
    for (const n of g.nodes) {
      seen.add(n.id);
      const old = nodes.get(n.id);
      if (old) { Object.assign(old, n); continue; }
      nodes.set(n.id, Object.assign(n, {
        x: W / 2 + (Math.random() - .5) * 140, y: H / 2 + (Math.random() - .5) * 140, vx: 0, vy: 0,
        fresh: performance.now() }));
    }
    for (const id of [...nodes.keys()]) if (!seen.has(id)) nodes.delete(id);
    links = g.links.filter((l) => nodes.has(l.source) && nodes.has(l.target));
    adj = new Map();
    for (const l of links) {
      if (!adj.has(l.source)) adj.set(l.source, []);
      if (!adj.has(l.target)) adj.set(l.target, []);
      adj.get(l.source).push(l.target); adj.get(l.target).push(l.source);
    }
    if (count) count.textContent = g.count ? String(g.count) : "";
    renderLegend(g);
    if (selected && !nodes.has(selected)) { selected = null; info.textContent = "That note was let go."; }
  }

  function renderLegend(g) {
    if (!legend) return;
    const kinds = {};
    for (const n of g.nodes) if (!n.kind_node) kinds[n.kind] = (kinds[n.kind] || 0) + 1;
    legend.innerHTML = Object.keys(kinds).sort().map((k) =>
      `<button type="button" class="memchip${hidden.has(k) ? " off" : ""}" data-kind="${esc(k)}" style="--c:${colorOf(k)}">` +
      `<i></i>${esc(k)} <span>${kinds[k]}</span></button>`).join("");
  }
  if (legend) legend.addEventListener("click", (ev) => {
    const b = ev.target.closest(".memchip");
    if (!b) return;
    const k = b.dataset.kind;
    hidden.has(k) ? hidden.delete(k) : hidden.add(k);
    b.classList.toggle("off", hidden.has(k));
  });
  if (search) search.addEventListener("input", () => { query = search.value.trim().toLowerCase(); });

  const visibleNode = (n) => !hidden.has(n.kind) && !(query && !n.kind_node && !n.label.toLowerCase().includes(query));

  // The layout: notes push each other apart, links pull their ends together, and all drift gently to the middle.
  function step() {
    const arr = [...nodes.values()].filter(visibleNode);
    const live = new Set(arr.map((n) => n.id));
    for (let i = 0; i < arr.length; i++) for (let j = i + 1; j < arr.length; j++) {
      const a = arr[i], b = arr[j];
      let dx = a.x - b.x, dy = a.y - b.y, d2 = dx * dx + dy * dy + 0.01;
      const f = 900 / d2, d = Math.sqrt(d2);
      dx = dx / d * f; dy = dy / d * f;
      a.vx += dx; a.vy += dy; b.vx -= dx; b.vy -= dy;
    }
    for (const l of links) {
      if (!live.has(l.source) || !live.has(l.target)) continue;
      const a = nodes.get(l.source), b = nodes.get(l.target);
      const dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) + 0.01;
      const k = (d - (l.why === "kind" ? 95 : 65)) * 0.02;
      a.vx += dx / d * k; a.vy += dy / d * k; b.vx -= dx / d * k; b.vy -= dy / d * k;
    }
    const cx = W / 2, cy = H / 2;
    // Kind hubs sit on a ring around the middle, one place per kind, so each kind has its own corner of the picture.
    const hubs = arr.filter((n) => n.kind_node);
    const R = Math.max(40, Math.min(W, H) * 0.36);
    hubs.forEach((h, i) => {
      const a = -Math.PI / 2 + (i / Math.max(1, hubs.length)) * Math.PI * 2;
      h.ax = cx + Math.cos(a) * R; h.ay = cy + Math.sin(a) * R;
      if (h !== dragging) { h.vx += (h.ax - h.x) * 0.06; h.vy += (h.ay - h.y) * 0.06; }
    });
    for (const n of arr) {
      n.vx += (cx - n.x) * 0.002; n.vy += (cy - n.y) * 0.002;
      if (n === dragging) continue;
      n.vx *= 0.82; n.vy *= 0.82;
      n.x += n.vx; n.y += n.vy;
      if (!n.kind_node) { n.x = Math.max(10, Math.min(W - 10, n.x)); n.y = Math.max(10, Math.min(H - 10, n.y)); }
    }
  }

  // Breadth-first search from a note, up to two steps out over the links.
  function neighbourhood(id, depth = 2) {
    const dist = new Map([[id, 0]]), queue = [id];
    while (queue.length) {
      const cur = queue.shift();
      if (dist.get(cur) >= depth) continue;
      for (const nb of adj.get(cur) || []) if (!dist.has(nb)) { dist.set(nb, dist.get(cur) + 1); queue.push(nb); }
    }
    return dist;
  }

  const toScreen = (n) => ({ x: n.x * view.k + view.x, y: n.y * view.k + view.y });
  function toWorld(x, y) { return { x: (x - view.x) / view.k, y: (y - view.y) / view.k }; }

  function draw(now) {
    ctx.clearRect(0, 0, W, H);
    const lit = selected ? neighbourhood(selected) : null;
    const showAll = nodes.size <= 30;
    ctx.lineWidth = 1;
    for (const l of links) {
      const a = nodes.get(l.source), b = nodes.get(l.target);
      if (!a || !b || !visibleNode(a) || !visibleNode(b)) continue;
      const on = lit && lit.has(l.source) && lit.has(l.target);
      ctx.strokeStyle = on ? "rgba(230,247,255,.85)" : lit ? "rgba(110,190,235,.05)" : "rgba(110,190,235,.24)";
      const p = toScreen(a), q = toScreen(b);
      ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(q.x, q.y); ctx.stroke();
    }
    for (const n of nodes.values()) {
      if (!visibleNode(n)) continue;
      const p = toScreen(n);
      const age = now - n.fresh;
      const pulse = age < 1600 ? 1 + 0.7 * (1 - age / 1600) : 1;
      const breathe = 1 + 0.07 * Math.sin((now - t0) / 800 + n.x * 0.02);
      const base = n.kind_node ? 9 : 4 + Math.min(n.used, 14) * 0.25 + (n.pinned ? 2.5 : 0);
      const r = base * view.k * pulse * breathe;
      const dim = (lit && !lit.has(n.id)) || (query && !n.kind_node && !n.label.toLowerCase().includes(query));
      const c = colorOf(n.kind);
      ctx.globalAlpha = dim ? 0.14 : 1;
      ctx.shadowColor = c; ctx.shadowBlur = dim ? 0 : (n.kind_node ? 20 : 12) * pulse;
      ctx.fillStyle = c;
      ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(2, r), 0, Math.PI * 2); ctx.fill();
      ctx.shadowBlur = 0;
      const label = n.kind_node ? n.label.toUpperCase() : short(n.label, 30);
      if (!dim && (n.kind_node || showAll || n.pinned || n === hover || n.id === selected || (lit && lit.has(n.id)))) {
        ctx.fillStyle = n.kind_node ? "rgba(230,247,255,.95)" : "rgba(230,247,255,.82)";
        ctx.font = (n.kind_node ? "600 11px " : "10px ") + "ui-monospace, Menlo, monospace";
        ctx.fillText(label, p.x + r + 5, p.y + 3.5);
      }
      ctx.globalAlpha = 1;
    }
  }

  function pick(ev) {
    const r = canvas.getBoundingClientRect(), x = ev.clientX - r.left, y = ev.clientY - r.top;
    let best = null, bd = 14 * 14;
    for (const n of nodes.values()) {
      if (!visibleNode(n)) continue;
      const p = toScreen(n), d = (p.x - x) ** 2 + (p.y - y) ** 2;
      if (d < bd) { bd = d; best = n; }
    }
    return best;
  }
  const localXY = (ev) => { const r = canvas.getBoundingClientRect(); return { x: ev.clientX - r.left, y: ev.clientY - r.top }; };

  canvas.addEventListener("pointerdown", (ev) => {
    dragging = pick(ev);
    if (!dragging) panning = localXY(ev);
    canvas.setPointerCapture && canvas.setPointerCapture(ev.pointerId);
  });
  canvas.addEventListener("pointermove", (ev) => {
    const p = localXY(ev);
    if (dragging) {
      const w = toWorld(p.x, p.y);
      dragging.x = w.x; dragging.y = w.y; dragging.vx = dragging.vy = 0;
      return;
    }
    if (panning) {
      view.x += p.x - panning.x; view.y += p.y - panning.y; panning = p;
      return;
    }
    hover = pick(ev);
    canvas.style.cursor = hover ? "pointer" : "grab";
  });
  canvas.addEventListener("pointerup", () => { dragging = null; panning = null; });
  canvas.addEventListener("pointerleave", () => { hover = null; });
  canvas.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const p = localXY(ev), k0 = view.k;
    view.k = Math.max(.4, Math.min(3.5, view.k * (ev.deltaY < 0 ? 1.12 : 1 / 1.12)));
    view.x = p.x - (p.x - view.x) * (view.k / k0);
    view.y = p.y - (p.y - view.y) * (view.k / k0);
  }, { passive: false });
  canvas.addEventListener("click", (ev) => {
    const n = pick(ev);
    if (!n) { selected = null; info.textContent = "Click a note to see what it connects to. Drag to move, wheel to zoom."; return; }
    selected = n.id;
    if (n.kind_node) { info.innerHTML = `<b>${esc(n.label)}</b> · ${[...adj.get(n.id) || []].length} notes`; return; }
    const reach = neighbourhood(n.id);
    const names = [...reach.keys()].filter((id) => id !== n.id && !nodes.get(id).kind_node).map((id) => nodes.get(id).label);
    const ago = n.updated ? new Date(n.updated * 1000).toLocaleDateString() : "";
    info.innerHTML = `<b>${esc(n.kind)}</b> · ${esc(n.label)}<br><span class="dim">used ${n.used}×${ago ? " · learned " + esc(ago) : ""}${n.pinned ? " · pinned" : ""}</span>` +
      (names.length ? `<br>two steps out: ${esc(names.slice(0, 4).join("; "))}${names.length > 4 ? "…" : ""}` : "<br>nothing connected yet");
  });

  function loop(now) {
    if (visible) { step(); draw(now); }
    requestAnimationFrame(loop);
  }

  window.JarvisMemory = {
    show(on) {
      visible = !!on;
      if (on) { resize(); load(); if (!timer) timer = setInterval(() => { if (visible) load(); }, 3000); }
    },
    // For tests and debugging: the current picture, without the animation state.
    state: () => ({ nodes: nodes.size, links: links.length, selected, view: { ...view }, hidden: [...hidden], query,
      at: [...nodes.values()].map((n) => ({ id: n.id, label: n.label, kind: n.kind, x: toScreen(n).x, y: toScreen(n).y })) }),
  };
  window.addEventListener("resize", () => { if (visible) resize(); });
  resize();
  requestAnimationFrame(loop);
  load();
})();
