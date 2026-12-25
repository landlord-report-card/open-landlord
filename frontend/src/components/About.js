import React from 'react';


export default function About () {
    React.useEffect(() => {
        document.title = "About";
    }, []);
    return (
        <div className="main">

            <p><strong>About the Landlord Report Card</strong></p>
            <p>The Albany Landlord Report Card, Inc. is a not for profit, volunteer-led, grassroots project based in Albany, NY, working to provide greater transparency into the City's data for tenants across the city. It is an open-source project whose code is available here: <a target="_blank" rel="noreferrer" href="https://github.com/landlord-report-card/open-landlord">https://github.com/landlord-report-card/open-landlord</a></p>

            <p><strong>About the Data</strong></p>
            <p>Property, permit, and code case data come from the City of Albany. Eviction filings come from Albany City Court calendars. To report an error on this site, email <a href="mailto:info@albanylandlord.com">info@albanylandlord.com</a>. This data is provided for informational purposes, as a public resource for general information. You should not rely on this information for any business, legal, or other decision. The Albany Landlord Report Card is not responsible for and disclaims responsibility for any losses or damages, directly or otherwise, which may result from the use of this data.</p>

            <p><strong>Grading</strong></p>
            <p>All grades are assigned automatically using <a href="https://en.wikipedia.org/wiki/Academic_grading_in_the_United_States#Rank-based_grading">Rank-Based Grading</a> with standard deviations. The top grade, A, is given for performance that exceeds the mean by more than 1.5 standard deviations, a B for performance between 0.5 and 1.5 standard deviations above the mean, etc.</p>
            <p>A landlord is graded only when the city has a current rental permit that shows how many units they rent. The others show “No permitted units on file” with their eviction and code case counts, and are left out of the averages.</p>
            <p>A single eviction or code violation in the past year lowers a grade to a B- at most.</p>

            <p><strong>Contact Us</strong></p>
            <p>If you have feedback on the site or wish to get into contact with the developers and maintainers of the site, you can email us at <a href="mailto:info@albanylandlord.com">info@albanylandlord.com</a></p>

            <p><strong>Support the Albany Landlord Report Card</strong></p>
            <p>The Albany Landlord Report Card, Inc. is a registered not for profit dependent on grassroots support. If you would like to support the report card financially, you may do so <a href="https://www.paypal.com/donate/?hosted_button_id=USWP65CXAZC3Q">here</a>. Note that donations are not currently tax deductible.</p>


        </div>
    );
}
