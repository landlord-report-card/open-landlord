import React from 'react';
import { CardPage, CardSection } from './PageCard';


export default function About () {
    React.useEffect(() => {
        document.title = "About";
    }, []);
    return (
        <CardPage title="About">
          <CardSection title="Who we are">
            <p>Albany Landlord Report Card, Inc. is a volunteer-run nonprofit that helps Albany tenants use public records about landlords. Our <a target="_blank" rel="noreferrer" href="https://github.com/landlord-report-card/open-landlord">code</a> is public.</p>
          </CardSection>
          <CardSection title="Grades">
            <p>Landlords get a grade for code cases opened in the past year, and one for eviction filings with a court date in the past year. The overall grade is the average of the two.</p>
            <p>We compare a landlord’s cases per rental unit with the average for graded landlords. No cases is an A, near average is a C, and well above average is a D or an F.</p>
            <p>A landlord with only one case can’t get an overall grade below a C.</p>
            <p>A code case counts for whoever owned the property when it was opened. An eviction filing doesn’t mean the tenant was evicted.</p>
            <p>Unit counts come from city rental permits, and hold for 12 months after a permit expires. Without a unit count, there is no grade. The Albany Housing Authority doesn’t need permits, so its count comes from its own documents and federal records.</p>
          </CardSection>
          <CardSection title="Contact">
            <p><a href="mailto:info@albanylandlord.com">info@albanylandlord.com</a></p>
          </CardSection>
          <CardSection title="Donate">
            <p><a href="https://www.paypal.com/donate/?hosted_button_id=USWP65CXAZC3Q">Donate with PayPal</a>. Donations are not currently tax deductible.</p>
          </CardSection>
        </CardPage>
    );
}
