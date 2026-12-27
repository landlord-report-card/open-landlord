import React from 'react';
import { PageCard, CardSection } from './PageCard';


export default function Privacy() {
  React.useEffect(() => {
    document.title = "Privacy";
  }, []);

  return (
    <PageCard title="Privacy">
      <CardSection title="What we show">
        <p>The site shows public records about properties in Albany and who owns them: the city’s property list, rental permits and code cases, and eviction filings from Albany City Court calendars. We never show the names of tenants.</p>
        <p>If a person owns property but has no rental permit, no counted rental units, and no code case, unsafe or unfit case, or eviction filing in the past year, their page calls them an owner, leaves out their mailing address, and asks search engines not to list it.</p>
      </CardSection>
      <CardSection title="What we collect about visitors">
        <p>There are no accounts, and we don’t ask who you are. We use Google Analytics to count visits. It sets cookies and tells Google which pages you open, including landlord and property pages, along with general details such as your browser and rough location. You can block it with a browser extension or your browser’s privacy settings, and the site will still work.</p>
        <p>The maps load from OpenStreetMap, which can see your internet address and the area of the map you look at. The company that hosts the site keeps short-term technical logs, which can include what you search for.</p>
        <p>If you email us, we use your message only to answer it and to correct the site.</p>
      </CardSection>
      <CardSection title="Corrections">
        <p>To correct a page or ask about your information, email <a href="mailto:info@albanylandlord.com">info@albanylandlord.com</a>. Please include the address of the page and what is wrong.</p>
      </CardSection>
    </PageCard>
  );
}
