import React from 'react';


export default function NotFound() {
  React.useEffect(() => {
    document.title = "Page not found";
  }, []);

  return (
    <div className="main">
      <h2>We couldn’t find that page</h2>
      <p>The landlord or property may have moved when our records were updated. Try <a href="/">searching for the address or the name</a>.</p>
    </div>
  );
}
