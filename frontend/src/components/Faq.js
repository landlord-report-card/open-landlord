import React from 'react';
import { CardPage, CardSection } from './PageCard';


export default function Faq () {
    React.useEffect(() => {
        document.title = "FAQ";
    }, []);
    return (
    <CardPage title="Frequently Asked Questions">
      <CardSection title="What can I look up?">
        <p><a href="/">Search</a> an address or a landlord’s name to see who owns a property, what else they own, and their code violations and eviction filings.</p>
      </CardSection>
      <CardSection title="How are grades decided?">
        <p>By code cases and eviction filings per rental unit in the past year, compared with other landlords. <a href="/about">How grading works</a></p>
      </CardSection>
      <CardSection title="Why does a landlord have no grade?">
        <p>We don’t know how many units they rent. Their city rental permit is missing, too old, or unclear.</p>
      </CardSection>
      <CardSection title="What does “permit expired” mean?">
        <p>The last city rental permit we found has run out. We keep using its unit count for 12 months.</p>
      </CardSection>
      <CardSection title="Why is a landlord listed under several names?">
        <p>Some own property through more than one company or name. We use public records to group them, and we can get it wrong.</p>
      </CardSection>
      <CardSection title="What is an LLC?">
        <p>A limited liability company. It can own property, and its name may not tell you who is behind it.</p>
      </CardSection>
      <CardSection title="Where does the information come from?">
        <p>The City of Albany, Albany City Court calendars, and New York State records.</p>
      </CardSection>
      <CardSection title="How do I correct something?">
        <p>Email <a href="mailto:info@albanylandlord.com">info@albanylandlord.com</a>.</p>
      </CardSection>
    </CardPage>
    );
}
