import React from 'react';
import { Accordion } from "react-bootstrap";
import { PageCard } from './PageCard';


export default function TakeAction () {
    React.useEffect(() => {
        document.title = "Take Action";
    }, []);
    return (
 <PageCard title="Take Action">
    <p>
        The information below has been aggregated from the City of Albany’s <a target="_blank" href="https://albanyny.gov/2410/Tenant-Resources-Information">Albany Tenant Resource & Information Center</a> and the United Tenants of
        Albany’s (UTA) <a target="_blank" href="https://utalbany.org/resources/">resources for tenants</a>. Please visit these sites for the most up to date resources and information.
    </p>

    <div className="card-topics">
            <Accordion>
              <Accordion.Item eventKey="0">
                <Accordion.Header><span className="accordion-title font-handwritten">My rights as a tenant have been violated.</span></Accordion.Header>
                <Accordion.Body>
                <span className="action-accordion-body">
                            <p><a href="https://albanyny.gov/2410/Tenant-Resources-Information">Know your rights as a renter.</a> (scroll down to 'Your Rights as a Renter'</p>
                            <p>For assistance or guidance in pursuing civil legal action against a landlord, visit <a href="https://nycourts.gov/courthelp/">New York State CourtHelp</a> for a variety of self-help resources.</p>
                            <p>You may also try contacting the <strong>Legal Aid Society of Northeastern New York</strong> at (833) 628-0087.</p>
                            <p>For tenant advocacy or mediation services, contact <strong>United Tenants of Albany </strong>at (518) 436-8997 x3.</p>
                </span>
                </Accordion.Body>
              </Accordion.Item>
            </Accordion>

            <Accordion>
              <Accordion.Item eventKey="0">
                <Accordion.Header><span className="accordion-title font-handwritten">I'm facing eviction.</span></Accordion.Header>
                <Accordion.Body>
                <span className="action-accordion-body">
                            <p>For tenants facing eviction, the <strong>worst thing to do is to do nothing</strong>.&nbsp;</p>
                            <p>Pay attention to any court dates or deadlines. Talk to your landlord - can you work out a payment plan? Apply for assistance? Fix the lease violations?</p>
                            <p>Contact the <strong>Legal Aid Society of Northeastern New York</strong> at <strong>(833) 628-0087</strong> to see if you may be eligible for free civil legal services.&nbsp;</p>
                            <p><strong>Your landlord cannot evict you without going to court.</strong> The landlord must first get a judgment of possession from a judge, and only a sheriff, marshal, or constable can carry out the eviction. It is illegal for a landlord to lock you out, remove your belongings, or shut off essential services such as heat or water to force you to leave.</p>
                            <p><strong>Never ignore court papers.</strong> The case can go ahead without you if you do not respond.</p>
                            <p>Under the Good Cause Eviction Law, most Albany landlords also need a specific reason, such as unpaid rent or a lease violation, to evict you or to refuse to renew your lease. Some homes are exempt. See the Attorney General's guide to <a target="_blank" rel="noreferrer" href="https://ag.ny.gov/publications/new-york-state-good-cause-eviction-law">Good Cause Eviction</a> to check whether you are covered.</p>
                            Learn more in the New York State Attorney General's <a target="_blank" rel="noreferrer" href="https://ag.ny.gov/publications/residential-tenants-rights-guide">Residential Tenants' Rights Guide</a>.
                </span>
                </Accordion.Body>
              </Accordion.Item>
            </Accordion>

            <Accordion>
              <Accordion.Item eventKey="0">
                <Accordion.Header><span className="accordion-title font-handwritten">I'm behind on rent or utilities.</span></Accordion.Header>
                <Accordion.Body>
                <span className="action-accordion-body">
                                <p>
                                    <strong>United Tenants of Albany</strong> is currently the community's primary rental assistance provider. They also have some funding for utility assistance. UTA can be reached by phone at
                                    <strong>(518) 436-8997 x3</strong>. More information on financial assistance from UTA can be found <a href="https://utalbany.org/services/rental-assistance/">here</a>.
                                </p>
                                The <strong>Home Energy Assistance Program </strong>from the Albany County Department of Social Services is also open and accepting applications for utility assistance. To learn more or apply, call
                                <strong>(518) 447-7323</strong>.
                </span>
                </Accordion.Body>
              </Accordion.Item>
            </Accordion>

            <Accordion>
              <Accordion.Item eventKey="0">
                <Accordion.Header><span className="accordion-title font-handwritten">I am interested in learning about how to form a Tenant Association in my building.</span></Accordion.Header>
                <Accordion.Body>
                <span className="action-accordion-body">
                         <strong>United Tenants of Albany</strong> is able to support tenants in the City of Albany who want to canvas their neighbors, hold tenant meetings, and form a Tenant Association. Tenant Associations are a
                                powerful way to bargain with your landlord for repairs and have tenant voices be heard. Go <a href="https://utalbany.org/services/tenant-organizing/">here</a> for more information or Call <strong>(518) 436-8997 </strong>to be connected to a tenant organizer.
                </span>
                </Accordion.Body>
              </Accordion.Item>
            </Accordion>

            <Accordion>
              <Accordion.Item eventKey="0">
                <Accordion.Header><span className="accordion-title font-handwritten">I have code violations in my apartment.</span></Accordion.Header>
                <Accordion.Body>
                <span className="action-accordion-body">
                                <p>First,&nbsp; alert your landlord to anything broken or dangerous in your apartment. Make sure this is in writing. (text, e-email, certified mail)</p>

                                If your landlord does not fix the issue, reach out to code enforcement at&nbsp;<strong>518-434-5995 or by emailing </strong><a href="mailto:codes@albanyny.gov"><strong>codes@albanyny.gov</strong></a>. Code
                                enforcement will ask for your contact information and set up a date/time to come inspect the property.

                                <p>Code enforcement is likely not going to solve all of your habitability issues, but is a tool for tenants to use to improve their housing.</p>
                </span>
                </Accordion.Body>
              </Accordion.Item>
            </Accordion>

            <Accordion>
              <Accordion.Item eventKey="0">
                <Accordion.Header><span className="accordion-title font-handwritten">I need help finding an apartment.</span></Accordion.Header>
                <Accordion.Body>
                <span className="action-accordion-body">
                                    <p>Finding &amp; Applying for Housing: This <em> <a href="https://www.youtube.com/watch?v=S1UKXz_3ocM">Good Neighbor School </a></em>module covers tips for&nbsp; searching for housing and getting through the rental application process.&nbsp;&nbsp;</p>
                                    <p>Capital Region Affordable Housing Directory: This guidebook includes many&nbsp; affordable housing developments in the region. <em>Note: Some may be on waitlists.&nbsp;</em></p>
                                    Affordable Rental Listing (ARL): This is a resource prepared by Fawn Dalton at the&nbsp; Albany Housing Coalition. To join the monthly distribution list, you can contact&nbsp; Fawn by emailing
                                    f.dalton@ahcvets.org.
                </span>
                </Accordion.Body>
              </Accordion.Item>
            </Accordion>

            <Accordion>
              <Accordion.Item eventKey="0">
                <Accordion.Header><span className="accordion-title font-handwritten">I want to check to see if my building/apartment has a Residential Occupancy Permit (ROP).</span></Accordion.Header>
                <Accordion.Body>
                <span className="action-accordion-body">
                            <p>To check if your building has an current ROP, check the <a target="_blank" href="https://albanyny-energovpub.tylerhost.net/Apps/SelfService#/home">Self Service Portal.</a></p>
                            <strong>If you do not see your property listed here, reach out to code enforcement at 518-434-5995 or by emailing <a href="mailto:codes@albanyny.gov">codes@albanyny.gov</a> to clarify why.</strong>
                </span>
                </Accordion.Body>
              </Accordion.Item>
            </Accordion>
    </div>
 </PageCard>

    );
}
