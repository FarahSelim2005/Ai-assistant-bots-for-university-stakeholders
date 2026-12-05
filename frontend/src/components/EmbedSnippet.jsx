import { useState } from "react";

// The line a university pastes into its website to get the chat button (public/widget.js),
// and where to paste it. Shown at the end of the sign-up and on the admin's "Website" page.
// `chatUrl`: the university's chat address (https://giu.<domain>, or http://giu.localhost:5173).
export function embedCode(chatUrl, name, colour) {
  const attribute = (value) => String(value).replace(/[&"<>]/g, (c) => ({ "&": "&amp;", '"': "&quot;", "<": "&lt;", ">": "&gt;" })[c]);
  return `<!-- ${attribute(name)} chat (UniBots) -->\n`
    + `<script src="${attribute(chatUrl.replace(/\/+$/, ""))}/widget.js" data-name="${attribute(name)}" data-color="${attribute(colour)}" defer></script>`;
}

export default function EmbedSnippet({ chatUrl, name, colour }) {
  const code = embedCode(chatUrl, name, colour);
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false); // no clipboard (e.g. not https): the code can still be selected by hand
    }
  }

  return (
    <div className="embed">
      <div className="embed-code">
        <pre><code>{code}</code></pre>
        <button type="button" className="embed-copy" onClick={copy}>{copied ? "Copied" : "Copy"}</button>
      </div>
      <ol className="embed-steps">
        <li>Copy the code above.</li>
        <li>In your website's HTML, paste it <b>just before the closing <code>&lt;/body&gt;</code> tag</b>, on every page
          that should show the chat. Paste it once in the shared footer or layout template, and it shows everywhere.
          <ul>
            <li><b>WordPress:</b> a “header and footer scripts” plugin (footer box), or your theme’s <code>footer.php</code> before <code>&lt;/body&gt;</code>.</li>
            <li><b>Wix, Squarespace, Webflow:</b> Settings → Custom code / Code injection → Footer.</li>
          </ul>
        </li>
        <li>Save and reload your website: a round chat button appears at the bottom right. Clicking it opens the
          chat, with your assistants, your documents and your colours.</li>
      </ol>
    </div>
  );
}
