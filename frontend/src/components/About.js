import React from 'react';
import { PageCard, CardSection } from './PageCard';


export default function About () {
    React.useEffect(() => {
        document.title = "About";
    }, []);
    return (
        <PageCard title="About">
          <CardSection title="About the Landlord Report Card">
            <p>The Albany Landlord Report Card, Inc. is a not for profit, volunteer-led, grassroots project based in Albany, NY, working to provide greater transparency into the City's data for tenants across the city. It is an open-source project whose code is available here: <a target="_blank" rel="noreferrer" href="https://github.com/landlord-report-card/open-landlord">https://github.com/landlord-report-card/open-landlord</a></p>
          </CardSection>
          <CardSection title="About the Data">
            <p>Property, permit, and code case data come from the City of Albany. Eviction filings come from Albany City Court calendars. To report an error on this site, email <a href="mailto:info@albanylandlord.com">info@albanylandlord.com</a>. This data is provided for informational purposes, as a public resource for general information. You should not rely on this information for any business, legal, or other decision. The Albany Landlord Report Card is not responsible for and disclaims responsibility for any losses or damages, directly or otherwise, which may result from the use of this data.</p>
          </CardSection>
          <CardSection title="Grading">
            <p>A landlord gets two letters, one for code cases and one for eviction filings, and an overall grade that averages them. Both look at the past year. We divide the number of cases by the number of rental units on the landlord’s city permits, and compare that rate with other graded landlords.</p>
            <p>No cases is an A. A rate around the city average is a C. Rates well above the average get a D or an F.</p>
            <p>One case in the past year can lower a landlord to a C overall, but no further. Two or more count in full.</p>
            <p>A case counts for whoever owned the property when it was opened, so a new owner doesn’t inherit the last owner’s cases.</p>
            <p>A landlord is graded only when a city rental permit shows how many units they rent. If a permit runs out, its unit count still holds for 12 months, marked “permit expired”. The others show “No permitted units on file” with their case counts, and are left out of the averages. The Albany Housing Authority doesn’t need city permits, so its units come from its own documents and federal housing records.</p>
            <p>Eviction filings are counted by court date. A filing means a landlord took a case to court. It doesn’t mean the tenant was evicted.</p>
          </CardSection>
          <CardSection title="Contact Us">
            <p>If you have feedback on the site or wish to get into contact with the developers and maintainers of the site, you can email us at <a href="mailto:info@albanylandlord.com">info@albanylandlord.com</a></p>
          </CardSection>
          <CardSection title="Support the Albany Landlord Report Card">
            <p>The Albany Landlord Report Card, Inc. is a registered not for profit dependent on grassroots support. If you would like to support the report card financially, you may do so <a href="https://www.paypal.com/donate/?hosted_button_id=USWP65CXAZC3Q">here</a>. Note that donations are not currently tax deductible.</p>
          </CardSection>
        </PageCard>
    );
}
