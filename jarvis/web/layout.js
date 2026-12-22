// Resizable columns: drag the edge of the left or right column to make it wider or narrower.
// The widths are remembered on this Mac. Double-click an edge to put that column back to its normal width.
(function () {
  const KEY = "jarvis.layout";
  const frame = document.querySelector(".frame");
  if (!frame) return;
  const LIMIT = { min: 200, max: () => Math.round(window.innerWidth * 0.45) };

  function load() { try { return JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) { return {}; } }
  function save(o) { try { localStorage.setItem(KEY, JSON.stringify(o)); } catch (e) { /* private window: not remembered */ } }
  function apply(o) {
    // clamped here too: a width saved on a big monitor must not squeeze out the middle on the laptop screen
    if (o.left) frame.style.setProperty("--left-w", clamp(o.left) + "px"); else frame.style.removeProperty("--left-w");
    if (o.right) frame.style.setProperty("--right-w", clamp(o.right) + "px"); else frame.style.removeProperty("--right-w");
  }
  function clamp(w) { return Math.max(LIMIT.min, Math.min(LIMIT.max(), Math.round(w))); }

  function bind(side) {
    const col = document.querySelector(".col." + side);
    if (!col) return;
    const handle = document.createElement("div");
    handle.className = "split-h";
    handle.title = "Drag to resize. Double-click to reset.";
    handle.setAttribute("role", "separator");
    handle.setAttribute("aria-label", (side === "left" ? "Left" : "Right") + " column width");
    col.appendChild(handle);

    handle.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      handle.setPointerCapture(e.pointerId);
      handle.classList.add("on");
      const startX = e.clientX, startW = col.getBoundingClientRect().width;
      let width = startW;
      const move = (ev) => {
        const dx = ev.clientX - startX;
        width = clamp(side === "left" ? startW + dx : startW - dx);
        const o = load(); o[side] = width; apply(o);
      };
      const up = () => {
        handle.removeEventListener("pointermove", move);
        handle.removeEventListener("pointerup", up);
        handle.classList.remove("on");
        const o = load(); o[side] = width; save(o);
      };
      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", up);
    });
    handle.addEventListener("dblclick", () => {
      const o = load(); delete o[side]; save(o); apply(o);
    });
  }

  apply(load());
  window.addEventListener("resize", () => apply(load()));
  bind("left");
  bind("right");
})();
