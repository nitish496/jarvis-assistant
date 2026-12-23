// The Memory tab: what Jarvis knows, drawn as a live graph you can turn around in 3D.
// Nodes are notes, coloured by category (identity, preference, person...). Hubs are the categories; links join
// notes that share a word. Drag empty space to rotate, Shift-drag to pan, wheel to zoom, double-click to reset.
// Click a note for its two-step neighbourhood (breadth-first search). The 2D button flattens the picture.
(function () {
  const COLORS = { identity: "#57cfff", preference: "#6ff0b4", person: "#ffb24a", place: "#ff7ad9",
    routine: "#b99bff", project: "#ffe66d", other: "#9fb3c2" };
  const canvas = document.getElementById("memcanvas");
  const info = document.getElementById("memInfo");
  const count = document.getElementById("memcount");
  const legend = document.getElementById("memLegend");
  const search = document.getElementById("memSearch");
  const resetBtn = document.getElementById("memReset");
  const modeBtn = document.getElementById("memMode");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");

  let nodes = new Map(), links = [], adj = new Map(), lastGraph = null;
  let visible = false, timer = null, selected = null, hover = null, dragging = null, drag = null;
  let W = 0, H = 0, dpr = 1, t0 = performance.now();
  let view = { k: 1, x: 0, y: 0 };                // zoom and pan on the screen
  let rot = { yaw: 0.6, pitch: -0.25 };           // how the 3D picture is turned
  let is3d = true;
  let hidden = new Set(), query = "";

  const colorOf = (kind) => COLORS[kind] || COLORS.other;
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const short = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
  const focal = () => Math.min(W, H) * 1.15;

  function resize() {
    dpr = window.devicePixelRatio || 1;
    const r = canvas.getBoundingClientRect();
    if (r.width < 20 || r.height < 20) return false;    // hidden: keep the last good size
    W = r.width; H = r.height;
    canvas.width = Math.floor(W * dpr); canvas.height = Math.floor(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return true;
  }

  async function load() {
    try {
      const r = await fetch("/api/memory-graph", { cache: "no-store" });
      lastGraph = await r.json();
      merge(lastGraph);
    } catch (e) { /* the dashboard is restarting; the next poll tries again */ }
  }

  // Keep the place of notes we already have, so the picture does not jump when a note is added.
  function merge(g) {
    const seen = new Set();
    for (const n of g.nodes) {
      seen.add(n.id);
      const old = nodes.get(n.id);
      if (old) { Object.assign(old, n); continue; }
      const u = () => (Math.random() - .5);
      nodes.set(n.id, Object.assign(n, { x: u() * 160, y: u() * 160, z: u() * 160, vx: 0, vy: 0, vz: 0, fresh: performance.now() }));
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

  // Back to the normal picture: default turn, zoom and pan, nothing selected, every kind shown, no search.
  function reset() {
    view = { k: 1, x: 0, y: 0 }; rot = { yaw: 0.6, pitch: -0.25 };
    selected = null; hidden = new Set(); query = "";
    if (search) search.value = "";
    for (const n of nodes.values()) { n.vx += (Math.random() - .5) * 6; n.vy += (Math.random() - .5) * 6; n.vz += (Math.random() - .5) * 6; }
    renderLegend(lastGraph || { nodes: [] });
    info.textContent = "Back to the normal view. Drag to turn it, wheel to zoom, click a note to see its connections.";
  }

  const visibleNode = (n) => !hidden.has(n.kind) && !(query && !n.kind_node && !n.label.toLowerCase().includes(query));

  // Turn a world point by the current rotation (yaw around the vertical axis, then pitch around the sideways axis).
  function turn(p) {
    if (!is3d) return p;
    const cy = Math.cos(rot.yaw), sy = Math.sin(rot.yaw);
    let x = p.x * cy + p.z * sy, z = -p.x * sy + p.z * cy;
    const cp = Math.cos(rot.pitch), sp = Math.sin(rot.pitch);
    const y = p.y * cp - z * sp;
    z = p.y * sp + z * cp;
    return { x, y, z };
  }
  // Undo turn(): a screen-plane point with depth back to a world point (used when dragging a note).
  function unturn(p) {
    const cp = Math.cos(rot.pitch), sp = Math.sin(rot.pitch);
    let y = p.y * cp + p.z * sp, z = -p.y * sp + p.z * cp;
    const cy = Math.cos(rot.yaw), sy = Math.sin(rot.yaw);
    return { x: p.x * cy - z * sy, y, z: p.x * sy + z * cy };
  }
  // Project a world point to the screen. Returns screen x, y, scale and depth.
  function project(n) {
    const p = turn(n);
    const depth = is3d ? p.z : 0;
    const f = focal();
    const scale = is3d ? f / (f + depth) : 1;
    return { x: W / 2 + (p.x * scale) * view.k + view.x, y: H / 2 + (p.y * scale) * view.k + view.y, scale, depth };
  }

  // The layout in 3D: notes push each other apart, links pull their ends together, everything drifts to the middle,
  // and each category's hub sits on a ring around the middle so every category has its own place.
  function step() {
    const arr = [...nodes.values()].filter(visibleNode);
    const live = new Set(arr.map((n) => n.id));
    for (let i = 0; i < arr.length; i++) for (let j = i + 1; j < arr.length; j++) {
      const a = arr[i], b = arr[j];
      let dx = a.x - b.x, dy = a.y - b.y, dz = a.z - b.z, d2 = dx * dx + dy * dy + dz * dz + 0.01;
      const f = 1400 / d2, d = Math.sqrt(d2);
      dx = dx / d * f; dy = dy / d * f; dz = dz / d * f;
      a.vx += dx; a.vy += dy; a.vz += dz; b.vx -= dx; b.vy -= dy; b.vz -= dz;
    }
    for (const l of links) {
      if (!live.has(l.source) || !live.has(l.target)) continue;
      const a = nodes.get(l.source), b = nodes.get(l.target);
      const dx = b.x - a.x, dy = b.y - a.y, dz = b.z - a.z, d = Math.sqrt(dx * dx + dy * dy + dz * dz) + 0.01;
      const k = (d - (l.why === "kind" ? 110 : 75)) * 0.02;
      a.vx += dx / d * k; a.vy += dy / d * k; a.vz += dz / d * k;
      b.vx -= dx / d * k; b.vy -= dy / d * k; b.vz -= dz / d * k;
    }
    const hubs = arr.filter((n) => n.kind_node);
    const R = Math.max(60, Math.min(W, H) * 0.34);
    hubs.forEach((h, i) => {
      const a = (i / Math.max(1, hubs.length)) * Math.PI * 2;
      h.ax = Math.cos(a) * R; h.az = Math.sin(a) * R; h.ay = 0;
      if (h !== dragging) { h.vx += (h.ax - h.x) * 0.06; h.vy += (h.ay - h.y) * 0.06; h.vz += (h.az - h.z) * 0.06; }
    });
    for (const n of arr) {
      n.vx -= n.x * 0.002; n.vy -= n.y * 0.002; n.vz -= n.z * 0.002;
      if (n === dragging) continue;
      n.vx *= 0.82; n.vy *= 0.82; n.vz *= 0.82;
      n.x += n.vx; n.y += n.vy; n.z += n.vz;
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

  function draw(now) {
    ctx.clearRect(0, 0, W, H);
    const lit = selected ? neighbourhood(selected) : null;
    const showAll = nodes.size <= 30;
    const pts = new Map();
    for (const n of nodes.values()) if (visibleNode(n)) { const p = project(n); n.sx = p.x; n.sy = p.y; n.sc = p.scale; n.sd = p.depth; pts.set(n.id, n); }
    // Links first, far ones fainter.
    for (const l of links) {
      const a = pts.get(l.source), b = pts.get(l.target);
      if (!a || !b) continue;
      const on = lit && lit.has(l.source) && lit.has(l.target);
      const far = is3d ? Math.max(0.25, Math.min(1, 1.3 - (a.sd + b.sd) / (2 * focal()))) : 1;
      ctx.strokeStyle = on ? "rgba(230,247,255,.9)" : lit ? "rgba(110,190,235,.05)" : `rgba(110,190,235,${0.26 * far})`;
      ctx.lineWidth = on ? 1.6 : 1;
      ctx.beginPath(); ctx.moveTo(a.sx, a.sy); ctx.lineTo(b.sx, b.sy); ctx.stroke();
    }
    // Notes far to near, so the near ones cover the far ones.
    const order = [...pts.values()].sort((p, q) => q.sd - p.sd);
    for (const n of order) {
      const age = now - n.fresh;
      const pulse = age < 1600 ? 1 + 0.7 * (1 - age / 1600) : 1;
      const breathe = 1 + 0.07 * Math.sin((now - t0) / 800 + n.x * 0.02);
      const base = n.kind_node ? 9 : 4 + Math.min(n.used, 14) * 0.25 + (n.pinned ? 2.5 : 0);
      const r = Math.max(2, base * view.k * (is3d ? n.sc * 1.25 : 1) * pulse * breathe);
      const dim = (lit && !lit.has(n.id)) || (query && !n.kind_node && !n.label.toLowerCase().includes(query));
      const c = colorOf(n.kind);
      const fog = is3d ? Math.max(0.35, Math.min(1, 1.25 - n.sd / focal())) : 1;
      ctx.globalAlpha = dim ? 0.12 : fog;
      ctx.shadowColor = c; ctx.shadowBlur = dim ? 0 : (n.kind_node ? 20 : 12) * pulse;
      ctx.fillStyle = c;
      ctx.beginPath(); ctx.arc(n.sx, n.sy, r, 0, Math.PI * 2); ctx.fill();
      ctx.shadowBlur = 0;
      const label = n.kind_node ? n.label.toUpperCase() : short(n.label, 30);
      if (!dim && (n.kind_node || showAll || n.pinned || n === hover || n.id === selected || (lit && lit.has(n.id)))) {
        ctx.fillStyle = n.kind_node ? "rgba(230,247,255,.95)" : "rgba(230,247,255,.85)";
        ctx.font = (n.kind_node ? "600 11px " : "10px ") + "ui-monospace, Menlo, monospace";
        ctx.fillText(label, n.sx + r + 5, n.sy + 3.5);
      }
      ctx.globalAlpha = 1;
    }
  }

  function localXY(ev) { const r = canvas.getBoundingClientRect(); return { x: ev.clientX - r.left, y: ev.clientY - r.top }; }
  function pick(ev) {
    const p = localXY(ev);
    let best = null, bd = 14 * 14;
    for (const n of nodes.values()) {
      if (!visibleNode(n) || n.sx === undefined) continue;
      const d = (n.sx - p.x) ** 2 + (n.sy - p.y) ** 2;
      if (d < bd) { bd = d; best = n; }
    }
    return best;
  }

  canvas.addEventListener("pointerdown", (ev) => {
    const p = localXY(ev), n = pick(ev);
    drag = { x: p.x, y: p.y, moved: 0, shift: ev.shiftKey || !is3d };
    dragging = n;
    if (n) drag.node = n;
    canvas.setPointerCapture && canvas.setPointerCapture(ev.pointerId);
  });
  canvas.addEventListener("pointermove", (ev) => {
    const p = localXY(ev);
    if (!drag) { hover = pick(ev); canvas.style.cursor = hover ? "pointer" : "grab"; return; }
    const dx = p.x - drag.x, dy = p.y - drag.y;
    drag.moved += Math.abs(dx) + Math.abs(dy);
    drag.x = p.x; drag.y = p.y;
    if (drag.node) {
      // Move the note where the pointer is, at its own depth.
      const f = focal(), n = drag.node, sc = n.sc || 1;
      const sx = (p.x - W / 2 - view.x) / view.k / sc, sy = (p.y - H / 2 - view.y) / view.k / sc;
      const w = unturn({ x: sx, y: sy, z: is3d ? n.sd : 0 });
      n.x = w.x; n.y = w.y; n.z = w.z; n.vx = n.vy = n.vz = 0;
      return;
    }
    if (drag.shift) { view.x += dx; view.y += dy; }
    else { rot.yaw += dx * 0.006; rot.pitch = Math.max(-1.4, Math.min(1.4, rot.pitch + dy * 0.006)); }
  });
  function endDrag(ev) {
    if (drag && drag.node && drag.moved < 4) selectNode(drag.node);
    dragging = null; drag = null;
  }
  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointerleave", () => { hover = null; });
  canvas.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const p = localXY(ev), k0 = view.k;
    view.k = Math.max(.4, Math.min(3.5, view.k * (ev.deltaY < 0 ? 1.12 : 1 / 1.12)));
    view.x = p.x - (p.x - view.x) * (view.k / k0);
    view.y = p.y - (p.y - view.y) * (view.k / k0);
  }, { passive: false });
  canvas.addEventListener("dblclick", (ev) => { if (!pick(ev)) reset(); });

  function selectNode(n) {
    selected = n.id;
    if (n.kind_node) { info.innerHTML = `<b>${esc(n.label)}</b> · ${[...adj.get(n.id) || []].length} notes`; return; }
    const reach = neighbourhood(n.id);
    const names = [...reach.keys()].filter((id) => id !== n.id && !nodes.get(id).kind_node).map((id) => nodes.get(id).label);
    const ago = n.updated ? new Date(n.updated * 1000).toLocaleDateString() : "";
    info.innerHTML = `<b style="color:${colorOf(n.kind)}">${esc(n.kind)}</b> · ${esc(n.label)}<br><span class="dim">used ${n.used}×${ago ? " · learned " + esc(ago) : ""}${n.pinned ? " · pinned" : ""}</span>` +
      (names.length ? `<br>two steps out: ${esc(names.slice(0, 4).join("; "))}${names.length > 4 ? "…" : ""}` : "<br>nothing connected yet");
  }

  if (resetBtn) resetBtn.addEventListener("click", reset);
  if (modeBtn) modeBtn.addEventListener("click", () => {
    is3d = !is3d;
    modeBtn.textContent = is3d ? "2D" : "3D";
    modeBtn.title = is3d ? "Flatten the picture" : "Turn the picture into 3D";
  });

  let running = false, turnNo = 0;
  function loop(now) {
    if (!visible) { running = false; return; }               // not on screen: no work at all until it is shown again
    step();
    if (!(window.JarvisLight && window.JarvisLight.on) || ++turnNo % 3 === 0) draw(now);      // light mode: 20 pictures a second
    requestAnimationFrame(loop);
  }

  window.JarvisMemory = {
    reset,
    show(on) {
      visible = !!on;
      if (on) {
        if (resize()) for (const n of nodes.values()) { n.vx += (Math.random() - .5) * 8; n.vy += (Math.random() - .5) * 8; n.vz += (Math.random() - .5) * 8; }
        if (!running) { running = true; requestAnimationFrame(loop); }
        load(); if (!timer) timer = setInterval(() => { if (visible) load(); }, 3000);
      }
    },
    // For tests and debugging: the current picture, without the animation state.
    state: () => ({ nodes: nodes.size, links: links.length, selected, view: { ...view }, rot: { ...rot }, is3d,
      hidden: [...hidden], query,
      at: [...nodes.values()].map((n) => ({ id: n.id, label: n.label, kind: n.kind, x: n.sx, y: n.sy, depth: n.sd })) }),
  };
  window.addEventListener("resize", () => { if (visible) resize(); });
  resize();
  load();
})();
