import EmbedSnippet from "../components/EmbedSnippet.jsx";
import { tenant } from "../tenant.js";

// The chat on the university's own website: the line to paste (public/widget.js), where to
// paste it, and a preview of the button. The admin page is on the university's chat address,
// so that address is this page's own.
export default function WebsitePage() {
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
    </>
  );
}
