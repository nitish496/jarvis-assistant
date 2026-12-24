/* The Jarvis core, night console version: a 3D particle sphere with orbits and one planet for each permission.
   Ported from the "Night console" design. It follows the real assistant:
   - setState("idle" | "listening" | "thinking" | "speaking" | "waiting_permission")
   - push(level)       the voice level, 0 to 1, moves the sphere while Jarvis speaks
   - setCaps(groups)   a permission that is off shows its planet dark
   - setAccent(rgb)    the owner's colour: the whole core when idle; the outer ring and inner orbit always
   - setRoom(part, h)  the core keeps to the left part of the canvas (1 = all of it) and its top h pixels
   The state colours are JarvisTones in core.js.
   Drawn on a 2D canvas, no libraries. Light mode (JarvisLight in core.js) draws it less often and less finely. Under reduced motion it moves at a fifth of the speed. */
window.JarvisCore3D = function (cv) {
  "use strict";
  const ctx = cv.getContext("2d");
  const reduce = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  let state = "idle", level = 0, caps = {}, acc = [87, 207, 255], room = 1, roomNow = 1, roomH = 0;
  const tone = [87, 207, 255];                              // the colour now, eased towards the state's colour
  const mix = (c, w) => c.map((x) => Math.round(x + (255 - x) * w)).join(",");      // w: how much white
  const NAME = { system: "System", tasks: "Tasks", music: "Music", apps: "Apps", web: "Web", screen: "Screen", files: "Files", mail: "Mail", personal: "Personal" };

  // ---- the scene
  let seed = 7;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
  const N = 1500, ga = Math.PI * (3 - Math.sqrt(5)), pts = [];
  for (let i = 0; i < N; i++) {
    const y = 1 - (i / (N - 1)) * 2, r = Math.sqrt(1 - y * y), th = ga * i;
    pts.push({ x: Math.cos(th) * r, y, z: Math.sin(th) * r, lon: Math.atan2(Math.sin(th) * r, Math.cos(th) * r), lat: Math.asin(y), s: rnd() });
  }
  const dust = [];
  for (let i = 0; i < 460; i++) dust.push({ a: rnd() * 6.2832, r: 3.08 + (rnd() - 0.5) * 0.3, y: (rnd() - 0.5) * 0.1, sp: 0.07 + rnd() * 0.05, s: 0.4 + rnd() * 0.7 });
  // inner orbit = everyday, middle = apps and web, outer = things that ask first
  const orbits = [
    { r: 1.95, sp: 0.62, inc: 0.0, node: 0.0, hue: ["#e4eef6", "#5f86a8"], ids: ["system", "tasks", "music"] },
    { r: 2.7, sp: 0.38, inc: 0.2, node: 0.7, hue: ["#d0e4ff", "#3f6fc4"], ids: ["apps", "web", "screen"] },
    { r: 3.45, sp: 0.24, inc: -0.15, node: -0.5, hue: ["#ffe9c4", "#c98a2e"], ids: ["files", "mail", "personal"] },
  ];
  const SIZE = { system: 15, tasks: 13, music: 16, apps: 17, web: 20, screen: 15, files: 18, mail: 15, personal: 21 };
  const planets = [];
  orbits.forEach((o, oi) => o.ids.forEach((id, i) => planets.push({ id, oi, a0: i * 2.0944 + oi * 0.9, size: SIZE[id], name: NAME[id] })));
  let rip = [], lastRip = 0, time = 0, ang = 0.6, orbT = 0, last = performance.now();
  const k = { amp: 0.12, rot: 0.35, rad: 1.03, glow: 0.9, orb: 1, swirl: 0 };
  const TARGETS = {
    idle: { amp: 0.012, rot: 0.12, rad: 1.0, glow: 0.35, orb: 0.25, swirl: 0 },
    listening: { amp: 0.04, rot: 0.2, rad: 1.0, glow: 0.6, orb: 0.5, swirl: 0 },
    thinking: { amp: 0.03, rot: 1.1, rad: 0.9, glow: 0.8, orb: 2.6, swirl: 1 },
    speaking: { amp: 0.13, rot: 0.35, rad: 1.03, glow: 1, orb: 1, swirl: 0 },
  };
  const lite = () => !!(window.JarvisLight && window.JarvisLight.on);
  const look = () => (state === "waiting_permission" ? "listening" : state);
  const hex = (h) => { const n = parseInt(h.slice(1), 16); return ((n >> 16) & 255) + "," + ((n >> 8) & 255) + "," + (n & 255); };

  function frame(now) {
    let dt = Math.min(0.25, (now - last) / 1000); last = now;
    level *= Math.pow(0.9, dt * 60);                        // the voice level falls away between updates
    if (reduce) dt *= 0.2;
    time += dt; const t = time;
    const cw = cv.clientWidth, ch = cv.clientHeight;
    if (!cw || !ch) return;
    const dpr = lite() ? 1 : Math.min(2, Math.max(1.5, window.devicePixelRatio || 1));
    const bw = Math.round(cw * dpr), bh = Math.round(ch * dpr);
    if (cv.width !== bw || cv.height !== bh) { cv.width = bw; cv.height = bh; }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cw, ch);

    const mode = look();
    const TG = TARGETS[mode] || TARGETS.idle;
    const ease = 1 - Math.exp(-dt * 3);
    for (const key in TG) k[key] += (TG[key] - k[key]) * ease;
    ang += dt * k.rot; orbT += dt * k.orb;
    const ot = orbT;
    const speaking = state === "speaking", listening = state === "listening";
    const synth = Math.max(0, Math.min(1, 0.55 + 0.45 * Math.sin(t * 6.1) * Math.sin(t * 2.3 + 1.2) + 0.15 * Math.sin(t * 13)));
    const env = speaking ? Math.max(0, Math.min(1, 0.45 * synth + 0.9 * level)) : synth;

    const want = window.JarvisTones[state] || acc;
    for (let i = 0; i < 3; i++) tone[i] += (want[i] - tone[i]) * (1 - Math.exp(-dt * (reduce ? 40 : 6)));
    roomNow += (room - roomNow) * (reduce ? 1 : 1 - Math.exp(-dt * 6));
    const C = (w, al) => "rgba(" + mix(tone, w) + "," + al + ")", A = (w, al) => "rgba(" + mix(acc, w) + "," + al + ")";
    const R = Math.min(cw * 0.46 / 3.7 * Math.sqrt(roomNow), (roomH || ch * 0.6) / 4.1);
    const cx = cw * roomNow / 2, cy = (roomH || ch * 0.6) * 0.47;
    const E = 0.5, ce = Math.cos(E), se = Math.sin(E), F = 900;
    const proj = (x, y, z) => { const y1 = y * ce - z * se, z1 = y * se + z * ce, f = F / (F - z1 * R * 0.9); return { x: cx + x * R * f, y: cy - y1 * R * f, z: z1, f }; };
    const opoint = (o, a, rr) => {
      const r = rr || o.r; const x = r * Math.cos(a), y = 0, z = r * Math.sin(a);
      const ci = Math.cos(o.inc), si = Math.sin(o.inc), x2 = x * ci - y * si, y2 = x * si + y * ci;
      const cn = Math.cos(o.node), sn = Math.sin(o.node);
      return [x2 * cn + z * sn, y2, -x2 * sn + z * cn];
    };

    // the flat ring behind everything
    const hr = Math.min(cw * 0.5, ch * 0.5);
    ctx.save(); ctx.translate(cx, cy); ctx.rotate(t * 0.03);
    const hud = new Path2D();
    for (let i = 0; i < 120; i++) { const a = i / 120 * 6.2832, l = i % 5 === 0 ? 9 : 4; hud.moveTo(Math.cos(a) * hr, Math.sin(a) * hr); hud.lineTo(Math.cos(a) * (hr - l), Math.sin(a) * (hr - l)); }
    ctx.strokeStyle = A(0, 0.22); ctx.lineWidth = 1; ctx.stroke(hud);
    ctx.beginPath(); ctx.arc(0, 0, hr - 14, 0, 6.2832); ctx.strokeStyle = A(0, 0.08); ctx.stroke();
    ctx.restore();

    ctx.globalCompositeOperation = "lighter";
    let g = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 4);
    g.addColorStop(0, C(0, 0.16 * k.glow)); g.addColorStop(1, C(0, 0));
    ctx.fillStyle = g; ctx.fillRect(0, 0, cw, ch);

    // orbit paths
    orbits.forEach((o, oi) => {
      const pf = new Path2D(), pb = new Path2D(); let prev = null;
      for (let i = 0; i <= 180; i++) {
        const q = opoint(o, i / 180 * 6.2832), p = proj(q[0], q[1], q[2]);
        if (prev) { const tgt = (p.z + prev.z) > 0 ? pf : pb; tgt.moveTo(prev.x, prev.y); tgt.lineTo(p.x, p.y); }
        prev = p;
      }
      const col = oi === 2 ? "150,128,96" : (oi === 1 ? "96,128,168" : mix(acc, 0));
      ctx.lineWidth = 1; ctx.strokeStyle = "rgba(" + col + ",0.08)"; ctx.stroke(pb);
      ctx.strokeStyle = "rgba(" + col + ",0.24)"; ctx.stroke(pf);
    });

    // the dust belt
    const dB = [[], []];
    for (const d of dust) {
      const q = opoint({ r: d.r, inc: 0.05, node: 0.3 }, d.a + ot * d.sp), p = proj(q[0], q[1] + d.y, q[2]);
      dB[p.z > 0 ? 1 : 0].push(p.x, p.y, d.s * p.f);
    }
    [0, 1].forEach((j) => {
      ctx.fillStyle = j ? C(0.55, 0.42) : C(0.1, 0.2); ctx.beginPath();
      const a = dB[j]; for (let i = 0; i < a.length; i += 3) { ctx.moveTo(a[i] + a[i + 2], a[i + 1]); ctx.arc(a[i], a[i + 1], a[i + 2], 0, 6.2832); }
      ctx.fill();
    });

    // planets and their trails
    const P = planets.map((pl) => {
      const o = orbits[pl.oi], a = pl.a0 + ot * o.sp, q = opoint(o, a), p = proj(q[0], q[1], q[2]);
      return { pl, o, a, p, on: caps[pl.id] !== false };
    });
    P.forEach((it) => {
      if (!it.on) return;
      let prev = it.p;
      for (let j = 1; j <= 26; j++) {
        const q = opoint(it.o, it.a - j * 0.05), p = proj(q[0], q[1], q[2]), fall = 1 - j / 27;
        ctx.strokeStyle = "rgba(" + hex(it.o.hue[1]) + "," + (0.55 * fall * fall) + ")";
        ctx.lineWidth = Math.max(0.4, it.pl.size * 0.07 * fall * (R / 100));
        ctx.beginPath(); ctx.moveTo(prev.x, prev.y); ctx.lineTo(p.x, p.y); ctx.stroke(); prev = p;
      }
    });
    // the look of each planet: rings for two, bands for three, craters for three, a moon for two
  const RINGS = { music: "rgba(232,226,255,0.6)", mail: "rgba(255,233,196,0.5)" };
  const CRATERS = [[-0.35, -0.2, 0.2], [0.28, 0.32, 0.13], [0.12, -0.5, 0.09], [-0.1, 0.38, 0.07]];
  function surface(id, x, y, rad, on, hue) {
    const dark = on ? "rgba(7,8,13,0.5)" : "rgba(10,11,16,0.6)";
    if (id === "system" || id === "apps" || id === "files") {                 // bands, like a gas giant
      const n = id === "apps" ? 6 : 4;
      for (let i = 0; i < n; i++) {
        const yy = y - rad + (i + 0.5) * (2 * rad / n);
        ctx.fillStyle = i % 2 ? "rgba(255,255,255,0.10)" : "rgba(7,8,13,0.22)";
        ctx.fillRect(x - rad, yy, 2 * rad, rad * (id === "apps" ? 0.1 : 0.2));
      }
    } else if (id === "tasks" || id === "screen" || id === "personal") {    // craters, like rock
      ctx.fillStyle = dark;
      CRATERS.forEach(([cx, cy, r]) => { ctx.beginPath(); ctx.arc(x + cx * rad, y + cy * rad, Math.max(1, r * rad), 0, 6.2832); ctx.fill(); });
    }
  }
  const drawPlanet = (it) => {
      const p = it.p, rad = it.pl.size * 0.42 * (R / 100) * p.f;
      const dx = cx - p.x, dy = cy - p.y, dl = Math.sqrt(dx * dx + dy * dy) || 1, ux = dx / dl, uy = dy / dl;
      ctx.globalCompositeOperation = "lighter";
      if (it.on) {
        const ag = ctx.createRadialGradient(p.x, p.y, rad * 0.8, p.x, p.y, rad * 3);
        ag.addColorStop(0, "rgba(" + hex(it.o.hue[1]) + ",0.35)"); ag.addColorStop(1, "rgba(" + hex(it.o.hue[1]) + ",0)");
        ctx.fillStyle = ag; ctx.beginPath(); ctx.arc(p.x, p.y, rad * 3, 0, 6.2832); ctx.fill();
      }
      ctx.globalCompositeOperation = "source-over";
      const isWeb = it.pl.id === "web";
      const ringed = RINGS[it.pl.id];
      if (isWeb) { ctx.strokeStyle = "rgba(208,228,255,0.55)"; ctx.lineWidth = 1; ctx.beginPath(); ctx.ellipse(p.x, p.y, rad * 1.95, rad * 0.55, -0.35, Math.PI, 6.2832); ctx.stroke(); }
      if (ringed) { ctx.strokeStyle = ringed; ctx.lineWidth = Math.max(1, rad * 0.16); ctx.beginPath(); ctx.ellipse(p.x, p.y, rad * 2.1, rad * 0.5, -0.3, Math.PI, 6.2832); ctx.stroke(); }
      const gr = ctx.createRadialGradient(p.x + ux * rad * 0.4, p.y + uy * rad * 0.4, rad * 0.05, p.x, p.y, rad * 1.1);
      if (it.on) { gr.addColorStop(0, it.o.hue[0]); gr.addColorStop(0.55, it.o.hue[1]); gr.addColorStop(1, "#07080d"); }
      else { gr.addColorStop(0, "#4a4e63"); gr.addColorStop(0.6, "#262a3a"); gr.addColorStop(1, "#0a0b10"); }
      ctx.fillStyle = gr; ctx.beginPath(); ctx.arc(p.x, p.y, rad, 0, 6.2832); ctx.fill();
      // each planet has its own surface, drawn inside its disc
      ctx.save(); ctx.beginPath(); ctx.arc(p.x, p.y, rad, 0, 6.2832); ctx.clip();
      surface(it.pl.id, p.x, p.y, rad, it.on, it.o.hue[1]);
      ctx.restore();
      if (isWeb) { ctx.strokeStyle = "rgba(208,228,255,0.7)"; ctx.beginPath(); ctx.ellipse(p.x, p.y, rad * 1.95, rad * 0.55, -0.35, 0, Math.PI); ctx.stroke(); }
      if (ringed) { ctx.strokeStyle = ringed; ctx.lineWidth = Math.max(1, rad * 0.16); ctx.beginPath(); ctx.ellipse(p.x, p.y, rad * 2.1, rad * 0.5, -0.3, 0, Math.PI); ctx.stroke(); }
      if (it.pl.id === "files" || it.pl.id === "personal") {
        const ma = ot * 2.2 + it.pl.a0, mr = rad * 1.9;
        ctx.fillStyle = it.on ? "#ffe9c4" : "#4a4e63"; ctx.beginPath(); ctx.arc(p.x + Math.cos(ma) * mr, p.y + Math.sin(ma) * mr * 0.5, Math.max(1, rad * 0.22), 0, 6.2832); ctx.fill();
      }
      ctx.font = '500 11px "JetBrains Mono", ui-monospace, monospace'; ctx.textAlign = "center";
      ctx.fillStyle = it.on ? "rgba(200,203,220," + (0.45 + 0.5 * (p.z + 1) / 2) + ")" : "rgba(110,114,132,0.6)";
      if (p.x > 70 && p.x < cw * roomNow - (roomNow < 0.99 ? 40 : 70)) ctx.fillText(it.pl.name, p.x, p.y + rad + 13);        // a name cut by the edge says nothing
      ctx.globalCompositeOperation = "lighter";
    };
    P.filter((it) => it.p.z < 0).sort((a, b) => a.p.z - b.p.z).forEach(drawPlanet);

    // the particle sphere
    const B = [[], [], [], []];
    const tw = k.swirl * 1.3 * Math.sin(t * 1.1);
    for (const p of pts) {
      const d = k.amp * (env * 0.8 * Math.sin(p.lon * 3 + t * 5) * Math.cos(p.lat * 4 - t * 3) + 0.45 * Math.sin(p.lon * 7 - t * 8 + p.lat * 2)) + 0.012 * Math.sin(t * 1.3 + p.s * 6);
      const r = k.rad * (1 + d), a = ang + tw * p.y, ca = Math.cos(a), sa = Math.sin(a);
      const x = (p.x * ca + p.z * sa) * r, y = p.y * r, z = (-p.x * sa + p.z * ca) * r;
      const q = proj(x, y, z), b = q.z < -0.5 ? 0 : q.z < 0 ? 1 : q.z < 0.5 ? 2 : 3;
      B[b].push(q.x, q.y, (0.5 + 0.55 * (q.z + 1) / 2) * q.f * (R / 100) * 1.1);
    }
    const bc = [C(0, 0.22), C(0, 0.4), C(0.15, 0.62), C(0.5, 0.8)];
    for (let j = 0; j < 4; j++) {
      ctx.fillStyle = bc[j]; ctx.beginPath(); const a = B[j];
      for (let i = 0; i < a.length; i += 3) { ctx.moveTo(a[i] + a[i + 2], a[i + 1]); ctx.arc(a[i], a[i + 1], a[i + 2], 0, 6.2832); }
      ctx.fill();
    }

    // the core itself: a bright disc that swells with the voice, in a halo of the state's colour
    const swell = 1 + 0.16 * level + 0.03 * Math.sin(t * 1.6), rc = R * 0.4 * swell;
    g = ctx.createRadialGradient(cx, cy, rc * 0.5, cx, cy, R * 1.5);
    g.addColorStop(0, C(0.1, 0.5 + 0.3 * k.glow)); g.addColorStop(0.35, C(0, 0.18 + 0.14 * k.glow)); g.addColorStop(1, C(0, 0));
    ctx.fillStyle = g; ctx.fillRect(0, 0, cw, ch);
    ctx.globalCompositeOperation = "source-over";
    g = ctx.createRadialGradient(cx, cy, 0, cx, cy, rc);
    g.addColorStop(0, C(0.94, 1)); g.addColorStop(0.86, C(0.8, 1)); g.addColorStop(1, C(0.6, 0));
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(cx, cy, rc, 0, 6.2832); ctx.fill();
    ctx.globalCompositeOperation = "lighter";

    // two broken rings round it, turning against each other
    [[0.62, 6, 0.45, -0.6, 1.4], [1.16, 4, 0.5, 0.45, 2]].forEach(([r, n, gap, sp, w]) => {
      ctx.lineWidth = w; ctx.strokeStyle = C(0.15, 0.75); ctx.beginPath();
      for (let j = 0; j < n; j++) {
        const a0 = ang * sp + j * 6.2832 / n, a1 = a0 + 6.2832 / n - gap;
        ctx.moveTo(cx + Math.cos(a0) * r * R, cy + Math.sin(a0) * r * R); ctx.arc(cx, cy, r * R, a0, a1);
      }
      ctx.stroke();
    });

    // the voice halo: a ring whose edge moves with the voice
    const ha = Math.max(0, Math.min(1, k.amp / 0.12));
    if (ha > 0.03) {
      const pf = new Path2D(), pb = new Path2D(); let prev = null;
      for (let i = 0; i <= 200; i++) {
        const u = i / 200 * 6.2832 + ang * 0.5;
        const w = env * (0.10 * Math.sin(u * 9 + t * 7) + 0.05 * Math.sin(u * 17 - t * 11)) * (speaking ? 1 : 0.35);
        const r = 1.62 + w * 0.6, p = proj(Math.cos(u) * r, w * 1.3, Math.sin(u) * r);
        if (prev) { const tg = (p.z + prev.z) > 0 ? pf : pb; tg.moveTo(prev.x, prev.y); tg.lineTo(p.x, p.y); }
        prev = p;
      }
      ctx.lineWidth = 1.5; ctx.strokeStyle = C(0.2, 0.2 * ha); ctx.stroke(pb);
      ctx.strokeStyle = C(0.4, 0.7 * ha); ctx.stroke(pf);
    }

    // ripples on the equator plane
    if ((speaking && t - lastRip > 0.9) || (listening && t - lastRip > 1.2)) { rip.push({ age: 0, inward: listening }); lastRip = t; }
    rip = rip.filter((r) => (r.age += dt) < 3);
    rip.forEach((r) => {
      const u = r.age / 3, rr = r.inward ? 3.6 - u * 2.5 : 1.1 + u * 2.6, al = (r.inward ? u : 1 - u) * 0.4 * (r.inward ? (1 - u) * 2 : 1);
      ctx.strokeStyle = C(0.2, Math.max(0, al)); ctx.lineWidth = 1.2;
      ctx.beginPath(); ctx.ellipse(cx, cy, rr * R, rr * R * se, 0, 0, 6.2832); ctx.stroke();
    });

    // thinking arcs
    if (k.swirl > 0.05) {
      ctx.lineWidth = 2; ctx.lineCap = "round";
      for (let j = 0; j < 3; j++) {
        const a0 = ot * 2.4 * (j % 2 ? -1 : 1) + j * 2.09;
        ctx.strokeStyle = C(0.2, 0.8 * k.swirl); ctx.beginPath(); ctx.arc(cx, cy, R * (1.5 + j * 0.12), a0, a0 + 0.9); ctx.stroke();
      }
      ctx.lineCap = "butt";
    }

    P.filter((it) => it.p.z >= 0).sort((a, b) => a.p.z - b.p.z).forEach(drawPlanet);
    ctx.globalCompositeOperation = "source-over";
  }

  // How often it is drawn decides nearly all of what it costs, not what is in it. At rest it turns so slowly that 30 pictures
  // a second look like 60. Light mode: 20 while he talks or works, 10 at rest, and after 20 seconds in which nothing
  // happened and nobody touched the page it stands still, until something does.
  let running = true, timer = 0, touched = performance.now();
  const calm = () => state === "idle" || state === "waiting_permission";
  const still = () => lite() && calm() && performance.now() - touched > 20000;
  const next = () => { timer = 0; requestAnimationFrame(loop); };
  const wake = () => { const was = still(); touched = performance.now(); if (was && timer) { clearTimeout(timer); last = touched; next(); } };
  ["pointermove", "pointerdown", "keydown", "focus", "resize"].forEach((e) => window.addEventListener(e, wake, { passive: true }));
  function loop(now) {
    if (!running) return;
    const rest = still();
    if (!rest && cv.isConnected && !document.hidden) { try { frame(now); } catch (e) { /* a bad frame must not stop the picture */ } }
    const gap = rest ? 1000 : lite() ? (calm() ? 100 : 50) : (calm() ? 33 : 0);
    if (gap) timer = setTimeout(next, gap - 14); else next();
  }
  requestAnimationFrame(loop);

  return {
    setState(s) { if ((s || "idle") !== state) wake(); state = s || "idle"; },
    push(v) { level = Math.max(level, Math.max(0, Math.min(1, +v || 0))); },
    // groups: {Music: true, Files: false, ...}; anything not listed is on
    setCaps(groups) { const c = {}; Object.keys(groups || {}).forEach((g) => { c[g.toLowerCase()] = groups[g] !== false; }); caps = c; wake(); },
    setAccent(rgb) { acc = rgb; wake(); },
    setRoom(part, h) { wake(); room = Math.max(0.3, Math.min(1, +part || 1)); roomH = Math.max(120, +h || 0); },
    stop() { running = false; },
  };
};
