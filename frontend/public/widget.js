/* UniBots chat widget: a chat button on any website that opens the university's chatbot.
 *
 * A university pastes one line before </body> on its website (the address is its own chat's):
 *   <script src="https://<university address>/widget.js" defer></script>
 * The admin page and the end of the sign-up give the line with data-color and data-name filled
 * in. Optional: data-position="left" puts the button on the left.
 * The ⤢ button in the chat's title bar makes the chat window large (and small again).
 *
 * The chat itself runs in a frame on the university's own address (?embed=1), so it knows which
 * university it belongs to and needs nothing from the website. When it opens it tells the widget
 * its current name and colour (postMessage). Everything is inside a shadow root, so the website's
 * styles and the widget's do not mix.
 */
(function () {
  "use strict";
  if (window.__uniBotsWidget) return; // pasted twice: one button
  window.__uniBotsWidget = true;

  var script = document.currentScript;
  if (!script || !script.src) return;
  var origin = new URL(script.src).origin;
  var left = script.getAttribute("data-position") === "left";
  // The snippet carries the university's colour and name, so the button looks right at once;
  // the chat sends the current ones when it opens (a later change of colour still shows).
  var given = script.getAttribute("data-color") || "";
  var colour = /^#[0-9a-fA-F]{3,8}$/.test(given) ? given : "#1f2937";
  var name = script.getAttribute("data-name") || "Chat";

  var host = document.createElement("div");
  host.setAttribute("data-unibots-widget", "");
  var root = host.attachShadow ? host.attachShadow({ mode: "open" }) : host;
  var side = left ? "left" : "right";
  root.innerHTML =
    "<style>" +
    ":host{all:initial}" +
    ".ub{position:fixed;" + side + ":20px;bottom:20px;z-index:2147483000;font-family:system-ui,-apple-system,'Segoe UI',sans-serif}" +
    ".btn{width:60px;height:60px;border-radius:50%;border:0;cursor:pointer;color:#fff;background:var(--c);" +
    "box-shadow:0 6px 20px rgba(0,0,0,.25);display:grid;place-items:center;transition:transform .15s}" +
    ".btn:hover{transform:scale(1.06)}.btn:focus-visible{outline:3px solid #fff;outline-offset:2px;box-shadow:0 0 0 6px var(--c)}" +
    ".btn svg{width:28px;height:28px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}" +
    ".panel{position:fixed;" + side + ":20px;bottom:92px;width:400px;max-width:calc(100vw - 24px);height:640px;" +
    "max-height:calc(100vh - 116px);border-radius:16px;overflow:hidden;background:#fff;box-shadow:0 12px 40px rgba(0,0,0,.28);" +
    "display:none;flex-direction:column}" +
    ".panel.open{display:flex}" +
    ".panel.big{width:min(1000px,calc(100vw - 40px));height:calc(100vh - 116px)}" +
    ".bar{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 8px 8px 14px;background:var(--c);color:#fff;font-size:14px;font-weight:600}" +
    ".bar span{flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}" +
    ".x,.size{border:0;background:transparent;color:#fff;cursor:pointer;width:32px;height:32px;border-radius:8px;font-size:22px;line-height:1}" +
    ".size{font-size:18px}" +
    ".x:hover,.size:hover{background:rgba(255,255,255,.15)}.x:focus-visible,.size:focus-visible{outline:2px solid #fff}" +
    "iframe{flex:1;width:100%;border:0;display:block;background:#f6f6f7}" +
    "@media (max-width:520px){.panel{inset:0;width:auto;height:auto;max-width:none;max-height:none;border-radius:0}" +
    ".panel.open~.btn,.size{display:none}}" +
    "</style>" +
    "<div class='ub' style='--c:" + colour + "'>" +
    "<div class='panel' role='dialog' aria-label='Chat'>" +
    "<div class='bar'><span class='title'>Chat</span>" +
    "<button type='button' class='size' aria-pressed='false' aria-label='Make the chat larger' title='Larger'>\u2922</button>" +
    "<button type='button' class='x' aria-label='Close the chat' title='Close'>\u00d7</button></div>" +
    "</div>" +
    "<button type='button' class='btn' aria-expanded='false' aria-label='Open the chat'>" +
    "<svg viewBox='0 0 24 24' aria-hidden='true'><path d='M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z'/></svg>" +
    "</button></div>";

  var box = root.querySelector(".ub");
  var panel = root.querySelector(".panel");
  var button = root.querySelector(".btn");
  var title = root.querySelector(".title");
  var frame = null;
  title.textContent = name;
  panel.setAttribute("aria-label", name);

  function open(show) {
    if (show && !frame) { // the chat loads on the first open, not with the website
      frame = document.createElement("iframe");
      frame.src = origin + "/?embed=1";
      frame.title = name;
      frame.allow = "microphone; clipboard-write"; // voice questions, "Copy"
      panel.appendChild(frame);
    }
    panel.classList.toggle("open", show);
    button.setAttribute("aria-expanded", String(show));
    button.setAttribute("aria-label", show ? "Close the chat" : "Open the chat");
    if (show && frame) frame.focus();
  }

  button.addEventListener("click", function () { open(!panel.classList.contains("open")); });
  root.querySelector(".x").addEventListener("click", function () { open(false); button.focus(); });
  var size = root.querySelector(".size");
  size.addEventListener("click", function () {  // a large chat window, or the normal size again
    var big = panel.classList.toggle("big");
    size.textContent = big ? "\u2921" : "\u2922";
    size.setAttribute("aria-pressed", String(big));
    size.setAttribute("aria-label", big ? "Make the chat smaller" : "Make the chat larger");
    size.title = big ? "Smaller" : "Larger";
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && panel.classList.contains("open")) open(false);
  });

  // The chat (in the frame, or a hidden first load) says which university it is.
  window.addEventListener("message", function (event) {
    if (event.origin !== origin || !event.data) return;
    if (event.data.type === "unibots:close") { open(false); button.focus(); return; }  // Escape inside the chat
    if (event.data.type !== "unibots:tenant") return;
    if (event.data.colour) box.style.setProperty("--c", event.data.colour);
    if (event.data.name) {
      name = event.data.name;
      title.textContent = name;
      panel.setAttribute("aria-label", name);
      if (frame) frame.title = name;
    }
  });

  function start() { document.body.appendChild(host); }
  if (document.body) start(); else document.addEventListener("DOMContentLoaded", start);
})();
