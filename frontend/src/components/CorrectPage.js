import React from 'react';

const EMAIL = "info@albanylandlord.com";


// Ways to report a mistake, each starting an email that names the page. A plain email link does nothing
// on a computer with no email app set up, so this also shows the address and offers Gmail and a copy button.
export default function CorrectPage({ name }) {
  const [copied, setCopied] = React.useState("");
  const subject = encodeURIComponent("Correction: " + name);
  const body = encodeURIComponent("Page: " + window.location.origin + window.location.pathname + "\n\nWhat is wrong:\n\nWhere we can check it:\n");

  function copy() {
    // The clipboard is missing in some browsers, where this throws instead of failing later.
    Promise.resolve().then(() => navigator.clipboard.writeText(EMAIL))
      .then(() => setCopied("Copied."))
      .catch(() => setCopied("Couldn’t copy. Please select the address above."));
  }

  return (
    <div className="mt-4 mb-3">
      <p className="mb-1">Is something here wrong? Email <strong>{EMAIL}</strong> and tell us what to correct on this page.</p>
      <p className="correct-page mb-0">
        <a href={`mailto:${EMAIL}?subject=${subject}&body=${body}`}>Open your email app</a>
        <a target="_blank" rel="noreferrer" href={`https://mail.google.com/mail/?view=cm&fs=1&to=${EMAIL}&su=${subject}&body=${body}`}>Open Gmail</a>
        <button type="button" className="btn btn-link p-0" onClick={copy}>Copy the address</button>
        <span role="status">{copied}</span>
      </p>
    </div>
  );
}
