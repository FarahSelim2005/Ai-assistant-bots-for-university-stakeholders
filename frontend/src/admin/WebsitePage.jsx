import { useEffect, useState } from "react";
import EmbedSnippet from "../components/EmbedSnippet.jsx";
import { tenant } from "../tenant.js";
import { request } from "./api.js";

// The chat on the university's own website: the line to paste (public/widget.js), where to
// paste it, and a preview of the button. The admin page is on the university's chat address,
// so that address is this page's own. Below: the university's own domain for the chat
// (e.g. chat.youruniversity.edu), added and checked here (backend app/routers/domains.py).
export default function WebsitePage({ call }) {
  const university = tenant();
  const name = `${university.short_name} Assistants`;
  return (
    <>
      <div className="crow"><h3>Website</h3></div>
      <div className="panel">
        <h4>Add the chat to your website</h4>
        <p className="note">A round chat button appears on your website. Clicking it opens this chat in a small window,
          with your assistants, your documents and your colours. People never leave your website.</p>
        <EmbedSnippet chatUrl={window.location.origin} name={name} colour={university.colors.primary} />
        <p className="note">If you change your colours or name on the Branding page, the button follows them as soon as
          someone opens the chat; copy the code again to show them before the first click too.</p>
      </div>
      <OwnDomain call={call} />
    </>
  );
}

function OwnDomain({ call }) {
  const [data, setData] = useState(null); // {target, server_ip, domains}
  const [host, setHost] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const send = (path, method = "GET", body) => call((token) => request(path, { method, token, body }));

  useEffect(() => {
    send("/admin/domains").then(setData).catch((err) => setError(`Could not load your domains: ${err.message}`));
  }, []);

  async function act(work, done) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await work();
      setData(result);
      setNotice(done(result));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  const add = (event) => {
    event.preventDefault();
    act(() => send("/admin/domains", "POST", { host }), () => {
      setHost("");
      return "Added. Now create the DNS record below, then press Check.";
    });
  };
  const check = (domain) => act(() => send(`/admin/domains/${encodeURIComponent(domain)}/check`, "POST"),
    (result) => (result.verified ? `${domain} is verified: the chat opens at https://${domain} (the first visit gets its certificate).`
      : `Not verified yet: ${result.message}`));
  const remove = (domain) => {
    if (!window.confirm(`Remove ${domain}? The chat stops opening there.`)) return;
    act(() => send(`/admin/domains/${encodeURIComponent(domain)}`, "DELETE"), () => `${domain} is removed.`);
  };

  if (!data) return error ? <div className="panel"><p className="error">{error}</p></div> : null;
  const own = data.domains.filter((d) => d.custom);
  return (
    <div className="panel">
      <h4>Your own domain</h4>
      <p className="note">The chat is at <b>{data.target}</b>. It can also open at a domain of your university, for example
        <b> chat.youruniversity.edu</b>: add it here, create one DNS record where your domain is managed (your IT department,
        or your domain provider), then press <b>Check</b>. The domain works only once it is verified.</p>
      <form className="domain-add" onSubmit={add}>
        <input className="finput" value={host} onChange={(e) => setHost(e.target.value)} placeholder="chat.youruniversity.edu"
               aria-label="Your domain" disabled={busy} />
        <button type="submit" disabled={busy || !host.trim()}>Add domain</button>
      </form>
      <div className="note">
        <b>The DNS record to create</b> (for a domain like chat.youruniversity.edu):
        <ul className="dns-records">
          <li><b>CNAME</b> record: name <code>chat</code>, pointing to <code>{data.target}</code> (recommended)</li>
          {data.server_ip
            ? <li>or an <b>A</b> record: name <code>chat</code>, pointing to <code>{data.server_ip}</code></li>
            : <li>or an <b>A</b> record pointing to the server's public IP address (ask the platform)</li>}
        </ul>
        A new record can take from a few minutes to an hour to work.
      </div>
      {own.length > 0 && (
        <table className="tbl">
          <thead><tr><th>Domain</th><th>Status</th><th /></tr></thead>
          <tbody>
            {own.map((d) => (
              <tr key={d.host}>
                <td>{d.verified ? <a href={`https://${d.host}`} target="_blank" rel="noreferrer">{d.host}</a> : d.host}</td>
                <td>{d.verified
                  ? <span className="pill ok">verified</span>
                  : <span className="pill warn" title="It opens nothing until its DNS points to this server">not verified</span>}</td>
                <td className="actions">
                  <button type="button" className="ghost" disabled={busy} onClick={() => check(d.host)}>Check</button>{" "}
                  <button type="button" className="ghost" disabled={busy} onClick={() => remove(d.host)}>Remove</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="notice">{notice}</p>}
    </div>
  );
}
