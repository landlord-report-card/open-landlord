import React from 'react';
import { PageCard } from './PageCard';


export default function NotFound() {
  React.useEffect(() => {
    document.title = "Page not found";
  }, []);

  return (
    <PageCard title="We couldn’t find that page">
      <p>The landlord or property may have moved when our records were updated. Try <a href="/">searching for the address or the name</a>.</p>
    </PageCard>
  );
}
