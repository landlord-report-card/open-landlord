import React from 'react';
import { PageCard, CardSection } from './PageCard';


export default function Faq () {
    React.useEffect(() => {
        document.title = "FAQ";
    }, []);
    return (
    <PageCard title="Frequently Asked Questions">
      <CardSection title="What is this site for?">
        <p>It helps current and future renters look up who owns a property, what else they own, and how often they have had code cases or filed evictions in the past year.</p>
      </CardSection>
      <CardSection title="How do I use it?">
        <p>Type an address or a landlord’s name in the <a href="/">search box</a>. A landlord’s page shows their grade, properties, and code violations. A property’s page shows its owner, rental permit, and code violations.</p>
      </CardSection>
      <CardSection title="How are the grades decided?">
        <p>By the number of code cases and eviction filings in the past year for each rental unit, compared with other landlords in the city. <a href="/about">About</a> explains the rules.</p>
      </CardSection>
      <CardSection title="Why does a landlord have no grade?">
        <p>We only grade landlords when a city rental permit tells us how many units they rent. Some have no permit on file, and some permits don’t give a clear number.</p>
      </CardSection>
      <CardSection title="Why does a page say “permit expired”?">
        <p>The property’s last rental permit has run out and we have no new one on file. We keep using its unit count for 12 months.</p>
      </CardSection>
      <CardSection title="Why is a landlord listed under several names?">
        <p>Some landlords own property through more than one company or name. We join names only when public records tie them together. If we got one wrong, please tell us.</p>
      </CardSection>
      <CardSection title="What is an LLC?">
        <p>A limited liability company is a business that can own property in its own name. Its owners usually aren’t personally responsible for its debts, and its name may not tell you who they are.</p>
      </CardSection>
      <CardSection title="Where does the information come from?">
        <p>Property, permit, and code case data come from the City of Albany. Eviction filings come from Albany City Court calendars. The bottom of each page shows when the data was last updated.</p>
      </CardSection>
      <CardSection title="How do I correct something?">
        <p>Use the link at the bottom of the landlord or property page, or email <a href="mailto:info@albanylandlord.com">info@albanylandlord.com</a>.</p>
      </CardSection>
    </PageCard>
    );
}
