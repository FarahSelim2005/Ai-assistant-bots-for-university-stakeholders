// A campus map that opens full screen when tapped, to zoom and move around: pinch or the mouse
// wheel zooms, one finger or the mouse drags, a double tap zooms in or back out, and the
// buttons do the same. Escape or ✕ closes it. Used by CampusMap.jsx and OwnCampusMap.jsx.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

const MIN = 1, MAX = 6;
const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

export default function MapZoom({ children }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="map-zoom-open" onClick={() => setOpen(true)} aria-label="Open the map full screen to zoom">
        {children}
        <span className="map-zoom-hint" aria-hidden="true">⤢ Zoom</span>
      </button>
      {open && createPortal(<MapViewer onClose={() => setOpen(false)}>{children}</MapViewer>, document.body)}
    </>
  );
}

function MapViewer({ children, onClose }) {
  const stage = useRef(null);
  const view = useRef({ scale: 1, x: 0, y: 0 });
  const [, redraw] = useState(0);
  const pointers = useRef(new Map());
  const pinch = useRef(null);
  const lastTap = useRef(0);

  // Moves are kept so that some of the map stays on the screen.
  const show = ({ scale, x, y }) => {
    const box = stage.current.getBoundingClientRect();
    const maxX = (box.width * scale) / 2, maxY = (box.height * scale) / 2;
    view.current = scale === MIN ? { scale, x: 0, y: 0 } : { scale, x: clamp(x, -maxX, maxX), y: clamp(y, -maxY, maxY) };
    redraw((n) => n + 1);
  };
  // The point (relative to the screen's middle) stays where it is while the map grows or shrinks.
  const point = (clientX, clientY) => {
    const box = stage.current.getBoundingClientRect();
    return [clientX - box.left - box.width / 2, clientY - box.top - box.height / 2];
  };
  const zoomTo = (scale, [px, py] = [0, 0], from = view.current) => {
    const next = clamp(scale, MIN, MAX), ratio = next / from.scale;
    show({ scale: next, x: px - (px - from.x) * ratio, y: py - (py - from.y) * ratio });
  };

  useEffect(() => {
    const onKey = (event) => {
      if (event.key === "Escape") { event.preventDefault(); onClose(); }  // the widget stays open
      if (event.key === "+" || event.key === "=") zoomTo(view.current.scale * 1.5);
      if (event.key === "-") zoomTo(view.current.scale / 1.5);
    };
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", onKey);
    return () => { document.body.style.overflow = overflow; document.removeEventListener("keydown", onKey); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const down = (event) => {
    event.preventDefault();
    stage.current.setPointerCapture(event.pointerId);
    pointers.current.set(event.pointerId, [event.clientX, event.clientY]);
    if (pointers.current.size === 2) {
      const [[ax, ay], [bx, by]] = [...pointers.current.values()];
      pinch.current = { distance: Math.hypot(ax - bx, ay - by), middle: point((ax + bx) / 2, (ay + by) / 2), from: view.current };
    } else if (pointers.current.size === 1) {
      const now = Date.now();
      if (now - lastTap.current < 300) zoomTo(view.current.scale > 1.5 ? 1 : 2.5, point(event.clientX, event.clientY));
      lastTap.current = now;
    }
  };
  const move = (event) => {
    const before = pointers.current.get(event.pointerId);
    if (!before) return;
    pointers.current.set(event.pointerId, [event.clientX, event.clientY]);
    if (pointers.current.size === 2 && pinch.current) {
      const [[ax, ay], [bx, by]] = [...pointers.current.values()];
      const { distance, middle, from } = pinch.current;
      const [mx, my] = point((ax + bx) / 2, (ay + by) / 2);
      const scale = clamp(from.scale * (Math.hypot(ax - bx, ay - by) / distance), MIN, MAX), ratio = scale / from.scale;
      show({ scale, x: mx - (middle[0] - from.x) * ratio, y: my - (middle[1] - from.y) * ratio });
    } else if (pointers.current.size === 1 && view.current.scale > MIN) {
      show({ ...view.current, x: view.current.x + event.clientX - before[0], y: view.current.y + event.clientY - before[1] });
    }
  };
  const up = (event) => {
    pointers.current.delete(event.pointerId);
    if (pointers.current.size < 2) pinch.current = null;
  };

  const { scale, x, y } = view.current;
  return (
    <div className="map-viewer" role="dialog" aria-modal="true" aria-label="Campus map">
      <div className="map-viewer-bar">
        <button type="button" onClick={() => zoomTo(scale / 1.5)} disabled={scale <= MIN} aria-label="Zoom out">−</button>
        <span>{Math.round(scale * 100)}%</span>
        <button type="button" onClick={() => zoomTo(scale * 1.5)} disabled={scale >= MAX} aria-label="Zoom in">+</button>
        <button type="button" onClick={() => zoomTo(1)} disabled={scale <= MIN}>Fit</button>
        <button type="button" className="map-viewer-close" onClick={onClose} aria-label="Close the map" autoFocus>✕</button>
      </div>
      <div ref={stage} className="map-viewer-stage" onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}
           onWheel={(event) => zoomTo(scale * (event.deltaY < 0 ? 1.2 : 1 / 1.2), point(event.clientX, event.clientY))}>
        <div className="map-viewer-content" style={{ transform: `translate(${x}px, ${y}px) scale(${scale})` }}>
          {children}
        </div>
      </div>
      <p className="map-viewer-help">Pinch or scroll to zoom · drag to move · double-tap to zoom in or out</p>
    </div>
  );
}
