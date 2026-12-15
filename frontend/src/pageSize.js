// Page size on phones: phones never let you pinch a page smaller than the screen, so the chat's
// "Page size" buttons (in the Assistants menu) do it instead. The page is laid out as if the screen
// were wider and the phone shrinks it to fit, so more of the chat shows at once; pinching to zoom in
// still works. Remembered on this device. Computers ignore the viewport tag, so nothing changes there.
const KEY = "unibots-page-size";
export const PAGE_SIZES = [1, 0.9, 0.8, 0.7, 0.6];

export function pageSize() {
  const saved = Number(localStorage.getItem(KEY));
  return PAGE_SIZES.includes(saved) ? saved : 1;
}

// The screen's width now: iPhones keep screen.width the portrait width when turned sideways.
function screenWidth() {
  const { width, height } = window.screen;
  return window.matchMedia("(orientation: landscape)").matches ? Math.max(width, height) : Math.min(width, height);
}

export function applyPageSize(size = pageSize()) {
  const meta = document.querySelector('meta[name="viewport"]');
  if (!meta) return;
  meta.content = size === 1
    ? "width=device-width, initial-scale=1.0"
    : `width=${Math.round(screenWidth() / size)}, initial-scale=${size}`;
}

export function setPageSize(size) {
  if (size === 1) localStorage.removeItem(KEY);
  else localStorage.setItem(KEY, String(size));
  applyPageSize(size);
}

// Turning the phone changes the screen's width, so the page is sized again.
export function keepPageSize() {
  applyPageSize();
  window.matchMedia("(orientation: landscape)").addEventListener("change", () => applyPageSize());
}
