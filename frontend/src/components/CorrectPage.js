import React from 'react';


// A link that starts an email naming the page, so a report says which page it is about.
export default function CorrectPage({ name }) {
  const subject = encodeURIComponent("Correction: " + name);
  const body = encodeURIComponent("Page: " + window.location.origin + window.location.pathname + "\n\nWhat is wrong:\n\nWhere we can check it:\n");
  return (
    <p className="mt-4">
      Is something here wrong? <a href={`mailto:info@albanylandlord.com?subject=${subject}&body=${body}`}>Ask us to correct this page</a>.
    </p>
  );
}
