/* The Jarvis core animation, shared by the dashboard and the notch. JarvisCore(canvas) -> {setState, push}. */
// What he is doing has its own colour: green listening, blue speaking, amber working or waiting. The same values are
// in style.css and notch.html as --state. Idle has none: it is the owner's accent, which also keeps the outer rings.
window.JarvisTones = { listening: [79, 214, 160], speaking: [86, 180, 255], thinking: [242, 180, 84], waiting_permission: [242, 180, 84] };
// Light mode (light.py): fewer pictures a second and no blur, for a machine that would run hot. The same picture otherwise.
window.JarvisLight = (on) => { window.JarvisLight.on = !!on; document.documentElement.classList.toggle("lite", !!on); };
window.JarvisCore = (cv, opts = {}) => {   // opts.lite: lower frame rate (the notch); setPaused(true) stops drawing
    const g = cv.getContext("2d");
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const BARS = 96, bars = new Float32Array(BARS), seed = Array.from({ length: BARS }, (_, i) => Math.sin(i * 12.9898) * 43758.5453 % 1);
    let W = 0, H = 0, dpr = 1, st = "idle", level = 0, target = 0, lastLevel = 0, spin = 0, t0 = performance.now(), energy = 0;
    const col = [87, 207, 255];                               // colour now, eased towards the state's colour
    let acc = [87, 207, 255];                                 // the owner's colour: idle, and the outer rings always
    const HIST = 180, hist = new Float32Array(HIST); let hi = 0;   // rolling loudness, drawn as a wave ring
    const waves = [];                                          // shock rings: one on every state change and loud beat
    const motes = Array.from({ length: 70 }, (_, i) => ({     // dust orbiting the core
      a: (i * 2.399963) % (Math.PI * 2), r: 1.34 + ((i * 0.6180339) % 1) * .42, s: .05 + ((i * 0.7548776) % 1) * .22,
      z: .6 + ((i * 0.5698402) % 1) * 1.2, k: (i * 0.4142135) % 1 }));
    const blips = Array.from({ length: 36 }, () => 0);          // outer data segments that flicker
    let beat = 0, sweep = 0;
    const P = {   // per state: accent rgb, ring speed, how lively the bars are when no loudness arrives
      idle: { c: [87, 207, 255], speed: .12, base: .04 },
      listening: { c: window.JarvisTones.listening, speed: .3, base: .1 },
      thinking: { c: window.JarvisTones.thinking, speed: 1.5, base: .14 },
      speaking: { c: window.JarvisTones.speaking, speed: .45, base: .0 },
      waiting_permission: { c: window.JarvisTones.waiting_permission, speed: .08, base: .05 },
    };
    function size() {
      const r = cv.getBoundingClientRect(); dpr = Math.min(2, window.devicePixelRatio || 1);
      if (r.width === 0 || r.height === 0) return;          // hidden (closed notch): keep the last size, so opening does not start from nothing
      W = r.width; H = r.height; cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
    }
    new ResizeObserver(size).observe(cv); size();
    const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
    function arc(r, a0, a1, w, col) { g.beginPath(); g.arc(0, 0, r, a0, a1); g.lineWidth = w; g.strokeStyle = col; g.stroke(); }
    function ring(r, segs, gap, rot, w, col) {
      const step = (Math.PI * 2) / segs;
      for (let i = 0; i < segs; i++) arc(r, rot + i * step + gap / 2, rot + (i + 1) * step - gap / 2, w, col);
    }
    let paused = false, lastDraw = 0, running = true;
    function frame(now) {
      if (paused) { running = false; return; }                // stop completely; setPaused(false) restarts at once
      const calm = st === "idle" || st === "waiting_permission";
      const gap = window.JarvisLight.on ? (calm ? 95 : 48) : (calm ? 48 : 31);
      if (opts.lite && now - lastDraw < gap) { requestAnimationFrame(frame); return; }   // ~20 fps idle, ~30 busy; half of it in light mode
      lastDraw = now;
      const dt = Math.min(.1, (now - t0) / 1000); t0 = now;
      const p = P[st] || P.idle, T = now / 1000;
      for (let i = 0; i < 3; i++) col[i] += (p.c[i] - col[i]) * Math.min(1, dt * 5);
      const c = [col[0] | 0, col[1] | 0, col[2] | 0];
      // loudness: real values from the backend while they arrive, otherwise a gentle synthetic pulse
      const fresh = now - lastLevel < 350;
      let want = fresh ? target : (st === "speaking" ? .35 + .3 * Math.abs(Math.sin(T * 7.3) * Math.sin(T * 3.1)) : p.base);
      level += (want - level) * Math.min(1, dt * (want > level ? 22 : 7));
      energy += (level - energy) * Math.min(1, dt * 3);
      spin += dt * p.speed * (1 + energy * 1.6);
      hist[hi = (hi + 1) % HIST] = level;
      if (level - energy > .22 && now - beat > 260) { beat = now; waves.push({ t: now, k: .5 }); }   // a loud word
      g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
      const R = Math.max(30, Math.min(W, H * .92) * .36);
      g.translate(W / 2, H * .43);

      // soft glow that swells with the voice
      const glow = g.createRadialGradient(0, 0, R * .1, 0, 0, R * 1.5);
      glow.addColorStop(0, rgba(c, .16 + level * .22)); glow.addColorStop(1, rgba(c, 0));
      g.fillStyle = glow; g.beginPath(); g.arc(0, 0, R * 1.5, 0, 7); g.fill();

      // dust: slow orbit, pushed outward and brightened by the voice, pulled inward while listening
      const pull = st === "listening" ? -.1 : 0;
      for (const m of motes) {
        m.a += dt * m.s * (1 + energy * 3) * (st === "thinking" ? 3.2 : 1);
        const rr = R * (m.r + pull + level * .28 * m.k + .03 * Math.sin(T * 1.3 + m.k * 9));
        const x = Math.cos(m.a) * rr, y = Math.sin(m.a) * rr;
        g.fillStyle = rgba(c, (.18 + .5 * level + .25 * Math.abs(Math.sin(T * 2 + m.k * 20))) * (m.z > 1.2 ? 1 : .6));
        g.beginPath(); g.arc(x, y, m.z, 0, 7); g.fill();
        if (st === "thinking" || level > .4) {                    // short comet tails when things get busy
          g.beginPath(); g.arc(0, 0, rr, m.a - .09 - level * .12, m.a); g.lineWidth = m.z * .8; g.strokeStyle = rgba(c, .16); g.stroke();
        }
      }

      // shock rings
      for (let i = waves.length - 1; i >= 0; i--) {
        const w = waves[i], q = (now - w.t) / 900;
        if (q >= 1) { waves.splice(i, 1); continue; }
        arc(R * (.6 + q * 1.05), 0, 7, 2.2 * (1 - q), rgba(c, w.k * (1 - q)));
      }

      // radar sweep while thinking, a slow one when idle
      sweep += dt * (st === "thinking" ? 2.6 : st === "idle" ? .35 : 0);
      if (st === "thinking" || st === "idle") {
        const n = 26, span = st === "thinking" ? 1.5 : .8;
        for (let i = 0; i < n; i++) {
          const a0 = sweep - (i / n) * span;
          g.beginPath(); g.moveTo(0, 0); g.arc(0, 0, R * 1.2, a0 - span / n, a0); g.closePath();
          g.fillStyle = rgba(c, (st === "thinking" ? .1 : .035) * (1 - i / n)); g.fill();
        }
      }

      // outer data segments: flicker at random, all light up with the voice
      for (let i = 0; i < blips.length; i++) {
        if (Math.random() < dt * (.5 + energy * 9 + (st === "thinking" ? 4 : 0))) blips[i] = 1;
        blips[i] = Math.max(0, blips[i] - dt * 2.2);
        const a = (i / blips.length) * Math.PI * 2 - spin * .18;
        arc(R * 1.36, a + .02, a + (Math.PI * 2) / blips.length - .02, 3, rgba(acc, .08 + blips[i] * .7));
      }

      // outer scale: 120 ticks, every fifth longer, drifting slowly
      g.save(); g.rotate(spin * .25);
      for (let i = 0; i < 120; i++) {
        const a = (i / 120) * Math.PI * 2, long = i % 5 === 0, r1 = R * 1.22, r2 = r1 + (long ? R * .05 : R * .022);
        g.beginPath(); g.moveTo(Math.cos(a) * r1, Math.sin(a) * r1); g.lineTo(Math.cos(a) * r2, Math.sin(a) * r2);
        g.lineWidth = 1; g.strokeStyle = rgba(acc, long ? .55 : .22); g.stroke();
      }
      g.restore();
      arc(R * 1.3, 0, 7, 1, rgba(acc, .16));

      // segmented rings turning against each other
      ring(R * 1.12, 3, .5, spin * .9, 2, rgba(c, .75));
      ring(R * 1.04, 12, .1, -spin * .55, 5, rgba(c, .16));
      ring(R * .93, 2, 1.9, -spin * 1.4, 1.5, rgba(c, .9));
      ring(R * .93, 40, .06, spin * .3, 1, rgba(c, .22));

      // the voice: bars around the core, driven by loudness
      for (let i = 0; i < BARS; i++) {
        const wob = .5 + .5 * Math.sin(T * (5 + seed[i] * 9) + i * .7) * Math.sin(T * 2.3 + i * .21);
        const mirror = i < BARS / 2 ? i : BARS - i;                       // left-right symmetric
        const shape = .35 + .65 * Math.abs(Math.sin(mirror * .19 + T * 1.7));
        const v = Math.max(.035, level * wob * shape + p.base * .6 * wob);
        bars[i] += (v - bars[i]) * Math.min(1, dt * 24);
        const a = (i / BARS) * Math.PI * 2 - Math.PI / 2, r1 = R * .6, r2 = r1 + bars[i] * R * .3;
        g.beginPath(); g.moveTo(Math.cos(a) * r1, Math.sin(a) * r1); g.lineTo(Math.cos(a) * r2, Math.sin(a) * r2);
        g.lineWidth = Math.max(1.2, R * .012); g.strokeStyle = rgba(c, .35 + bars[i] * .65); g.stroke();
      }
      arc(R * .58, 0, 7, 1, rgba(c, .5));

      // wave ring: the last three seconds of loudness wrapped around the core, like a scope trace
      g.beginPath();
      for (let i = 0; i <= HIST; i++) {
        const v = hist[(hi + 1 + (i % HIST)) % HIST], a = (i / HIST) * Math.PI * 2 + spin * .4;
        const r = R * (.99 + v * .11 * (i % 2 ? 1 : -1));
        i ? g.lineTo(Math.cos(a) * r, Math.sin(a) * r) : g.moveTo(Math.cos(a) * r, Math.sin(a) * r);
      }
      g.closePath(); g.lineWidth = 1; g.strokeStyle = rgba(c, .25 + level * .6); g.stroke();

      // two triangles turning against each other inside the core
      for (const [dir, rad, al] of [[1, .5, .5], [-1, .42, .3]]) {
        g.save(); g.rotate(dir * spin * (1.1 + (st === "thinking" ? 2 : 0))); g.beginPath();
        for (let k = 0; k < 3; k++) { const a = (k / 3) * Math.PI * 2 - Math.PI / 2, r = R * (rad + level * .05); k ? g.lineTo(Math.cos(a) * r, Math.sin(a) * r) : g.moveTo(Math.cos(a) * r, Math.sin(a) * r); }
        g.closePath(); g.lineWidth = 1; g.strokeStyle = rgba(c, al + level * .4); g.stroke(); g.restore();
      }

      // inner core: breathing disc, sweep line while working
      const breathe = st === "idle" || st === "waiting_permission" ? .03 * Math.sin(T * 1.6) : 0;
      const rc = R * (.34 + level * .1 + breathe);
      const disc = g.createRadialGradient(0, 0, 0, 0, 0, rc);
      disc.addColorStop(0, rgba([235, 250, 255], .85 + level * .15)); disc.addColorStop(.35, rgba(c, .55)); disc.addColorStop(1, rgba(c, .04));
      g.fillStyle = disc; g.beginPath(); g.arc(0, 0, rc, 0, 7); g.fill();
      arc(R * .46, 0, 7, 1, rgba(c, .3));
      ring(R * .46, 6, .7, spin * 2.2, 2.5, rgba(c, .8));
      if (st === "thinking") { g.save(); g.rotate(T * 3.2); arc(R * .52, 0, 1.1, 3, rgba([235, 250, 255], .9)); g.restore(); }
      if (st === "listening") for (let k = 0; k < 3; k++) {       // rings closing in: it is taking your voice in
        const q = ((T * .8) + k / 3) % 1;
        arc(R * (1.2 - q * .6), 0, 7, 1.5, rgba(c, .55 * q * (1 - q) * 3));
      }
      if (st === "waiting_permission") {                           // slow amber pulse and a broken ring
        const q = .5 + .5 * Math.sin(T * 3);
        ring(R * 1.2, 8, .25, T * .4, 3, rgba(c, .25 + q * .55));
      }
      // bright sparks riding the two fast arcs
      for (const [r, sp] of [[1.12, .9], [.93, -1.4]]) {
        const a = spin * sp, x = Math.cos(a) * R * r, y = Math.sin(a) * R * r;
        const sg = g.createRadialGradient(x, y, 0, x, y, R * .06);
        sg.addColorStop(0, rgba([235, 250, 255], .9)); sg.addColorStop(1, rgba(c, 0));
        g.fillStyle = sg; g.beginPath(); g.arc(x, y, R * .06, 0, 7); g.fill();
      }

      if (!still) requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
    if (still) setInterval(() => requestAnimationFrame(frame), 250);
    return {
      setPaused(p) { paused = !!p; if (!paused && !running) { running = true; requestAnimationFrame(frame); } },
      setState(s) { if (s !== st) waves.push({ t: performance.now(), k: .9 }); st = s; if (s !== "speaking" && s !== "listening") target = 0; },
      push(v) { target = Math.max(0, Math.min(1, v)); lastLevel = performance.now(); },
      setAccent(rgb) { acc = rgb; P.idle.c = rgb; },            // the owner's colour: the idle core and the outer rings
    };
};
// The voice as a line of bars. Loudness enters in the middle and travels outwards, so a word is seen leaving. Only real
// readings move it (the "level" events); with none it is a row of dots, and while he works a light passes along them.
window.JarvisWave = (cv) => {
  "use strict";
  const g = cv.getContext("2d"), still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const HALF = 30, STEP = 5, hist = new Array(HALF).fill(0);
  const shape = Array.from({ length: HALF }, (_, i) => (.55 + .45 * Math.abs(Math.sin(i * 1.7 + .9))) * (1 - .75 * i / HALF));
  let st = "idle", acc = [87, 207, 255], level = 0, last = 0, shifted = 0, busy = false;
  function draw(now) {
    const w = cv.clientWidth, h = cv.clientHeight, dpr = Math.min(2, window.devicePixelRatio || 1);
    if (!w || !h) return;
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
    g.fillStyle = `rgb(${(window.JarvisTones[st] || acc).join(",")})`;
    const n = Math.min(HALF, Math.floor(w / 2 / STEP));
    // working, or speaking with a voice that gives no readings (the Mac's own): alive, without inventing a loudness
    const pass = !still && (st === "thinking" || st === "speaking" && now - last > 600) ? (now / 1400 % 1) * (2 * n + 16) - n - 8 : null;
    for (let i = -n + 1; i < n; i++) {
      const k = Math.abs(i), v = hist[k] * shape[k], bh = Math.max(2, v * h);
      const near = pass === null ? 0 : Math.max(0, 1 - Math.abs(i - pass) / 7);
      g.globalAlpha = (v > .03 ? .95 : .3 + .7 * near) * (1 - .55 * k / n);
      g.fillRect(w / 2 + i * STEP - 1.25, (h - bh) / 2, 2.5, bh);
    }
    g.globalAlpha = 1;
  }
  function tick(now) {
    if (now - last > 250) level = 0;                          // readings stopped: the line settles
    const steps = Math.min(HALF, Math.floor((now - shifted) / (still ? 200 : 38)));
    if (steps > 0) {
      shifted = now;
      if (still) hist.fill(level); else for (let i = 0; i < steps; i++) { hist.pop(); hist.unshift(hist[0] + (level - hist[0]) * .7); }
      draw(now);
    }
    busy = !still && (st === "thinking" || st === "speaking") || level > 0 || hist.some((v) => v > .01);
    if (busy) requestAnimationFrame(tick); else { hist.fill(0); draw(now); }   // nothing moving: nothing drawn
  }
  const wake = () => { if (!busy) { busy = true; requestAnimationFrame(tick); } };
  new ResizeObserver(() => draw(performance.now())).observe(cv);
  return {
    setState(s) { st = s; wake(); },
    push(v) { level = Math.max(0, Math.min(1, +v || 0)); last = performance.now(); wake(); },
    setAccent(rgb) { acc = rgb; draw(performance.now()); },
  };
};
// the accent colour for the page and every core on it (#rrggbb)
window.JarvisAccent = {
  // how far two colours are apart, as WCAG counts it (4.5 is the least for small text)
  contrast(a, b) {
    const lum = (c) => c.map((x) => (x /= 255) <= .03928 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4).reduce((t, x, i) => t + x * [.2126, .7152, .0722][i], 0);
    const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m); return (x + .05) / (y + .05);
  },
  apply(hex, cores) {
    const m = /^#([0-9a-f]{6})$/i.exec(hex || ""); if (!m) return;
    const n = parseInt(m[1], 16), rgb = [n >> 16, (n >> 8) & 255, n & 255];
    const lift = (k) => rgb.map((x) => Math.round(x + (255 - x) * k));
    let k = 0; while (k < 1 && this.contrast(lift(k), [18, 24, 34]) < 4.5) k += .1;     // a dark colour, light enough to read as text
    const r = document.documentElement.style;
    r.setProperty("--acc", hex); r.setProperty("--acc-ink", `rgb(${lift(k).join(",")})`); r.setProperty("--acc-hot", `rgb(${lift(.85).join(",")})`);
    r.setProperty("--on-acc", this.contrast(rgb, [6, 10, 16]) >= 4.5 ? "#060a10" : "#fff"); r.setProperty("--line", `rgba(${rgb.join(",")}, .2)`);
    (cores || []).forEach((c) => c.setAccent && c.setAccent(rgb));
  },
};
