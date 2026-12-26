import { useParams } from 'react-router-dom'
import axios from "axios"
import React from "react"
import Card from 'react-bootstrap/Card';
import Col from 'react-bootstrap/Col';
import Container from 'react-bootstrap/Container';
import Row from 'react-bootstrap/Row';
import { Accordion } from "react-bootstrap";
import Alert from 'react-bootstrap/Alert';
import { fullAddress } from '../address';
import { getColorClassName } from '../grades';
import CodeViolations from './CodeViolations';
import CorrectPage from './CorrectPage';
import LoadError from './LoadError';
import NotFound from './NotFound';
import { MapWidget } from './Maps';



function PropertyUnsafeUnfitWarning(props) {
    if (props.property.unsafe_unfit_case_number === null) return null;
    return (
        <Alert variant="danger">
            <Accordion>
              <Accordion.Item className="bg-color-warning" eventKey="0">
                <Accordion.Header><h5 className="warning">Unsafe or unfit case in the past year</h5></Accordion.Header>
                <Accordion.Body className="alert-danger">
                  <span className="font-typewriter">
                  <p>The City of Albany opened an unsafe or unfit case at this property in the past year. {props.property.unsafe_unfit_is_closed ? "The city has since closed it." : "It is still open."}</p>
                  <p>Call the City of Albany Code Department to find out if the unit you're looking at is affected. <a target="_blank" rel="noreferrer" href="https://www.albanyny.gov/2038/Code-Enforcement#:~:text=Unsafe%2FUnfit%20Orders,gas%2C%20electricity%2C%20or%20heat%20utilities">Learn More</a></p>
                  <p>Case number: <a target="_blank" rel="noreferrer" href={"https://albanyny-energovpub.tylerhost.net/Apps/SelfService#/code/" + props.property.unsafe_unfit_case_id}>{props.property.unsafe_unfit_case_number} </a></p>
                  </span>
                </Accordion.Body>
              </Accordion.Item>
            </Accordion>
        </Alert>
        )
}


// Public housing doesn't need a rental permit, so this doesn't tell renters to ask for one or report it.
function PublicHousingBox() {
    return (
        <details className="rent-here font-typewriter">
          <summary>
            <span>
              <span className="rent-here-title font-handwritten">Do you rent here?</span>
              This building belongs to the Albany Housing Authority or one of its partners. See where to get help.
            </span>
          </summary>
          <div className="rent-here-steps">
            <ul>
              <li><strong>Repairs or safety problems:</strong> contact the Housing Authority first, then Code Enforcement, <a href="tel:+15184345995">518-434-5995</a>.</li>
              <li><strong>Get free help</strong> from United Tenants of Albany: <a href="tel:+15184368997">518-436-8997</a>, ext. 3. Talk to them before you stop paying rent.</li>
            </ul>
            <p className="mb-0">The Housing Authority’s buildings don’t need a city rental permit.</p>
          </div>
        </details>
    )
}

// What a renter can do about a missing or expired rental permit. Closed until clicked.
function RentHereBox({ property }) {
    if (property.has_rop) return null;
    if (property.is_public_housing) return <PublicHousingBox />;
    // The date has no time, so read it as UTC to keep the day.
    const expired = property.rop_expired_on && new Date(property.rop_expired_on).toLocaleDateString('en-US',
        { month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
    return (
        <details className="rent-here font-typewriter">
          <summary>
            <span>
              <span className="rent-here-title font-handwritten">Do you rent here?</span>
              {expired ? `The rental permit expired on ${expired}.` : "We found no rental permit for this address."} See what you can do.
            </span>
          </summary>
          <div className="rent-here-steps">
            <ul>
              <li><strong>Check</strong> <a target="_blank" rel="noreferrer" href="https://albanyny-energovpub.tylerhost.net/Apps/SelfService#/home">the city’s records</a>. Ours can be out of date.</li>
              <li><strong>Ask</strong> the owner for the permit before you sign or pay a deposit.</li>
              <li><strong>Report</strong> a rental without a permit: Code Enforcement, <a href="tel:+15184345995">518-434-5995</a>.</li>
              <li><strong>Get free help</strong> from United Tenants of Albany: <a href="tel:+15184368997">518-436-8997</a>, ext. 3. Talk to them before you stop paying rent.</li>
            </ul>
            <p className="mb-0">Homes where only the owner or their family lives don’t need a permit.</p>
          </div>
        </details>
    )
}

function unitCountText(property) {
    if (property.unit_count === null) return 'Unclear in city records';
    if (property.is_public_housing && !property.unit_count) return 'Not listed for this building';
    return property.unit_count + (property.unit_count_at_least ? ' or more' : '')
        + (property.unit_count_permit_expired ? ' (permit expired)' : '');
}

// Homeowners aren't graded, and neither are landlords with no units on file.
function OwnerGrade({ owner }) {
    if (owner.is_private_owner || !owner.grade) return null;
    return (
        <span className="owner-grade"> Grade: <span className={getColorClassName(owner.grade)}>{owner.grade}</span></span>
    )
}

function PropertyInfo(props) {
    return (
        <>
          <span>Owner: </span> &nbsp;<a href={"/landlord/" + props.property.group_id}>{props.property.owner.name}</a>
          <OwnerGrade owner={props.property.owner}/><br />
          <span>Has Active Residential Occupancy Permit (ROP): </span>
          {props.property.has_rop ? 'Yes' : props.property.is_public_housing ? 'Not required' : 'No'}
          <br />

          {props.property.rop_case_id && (
            <>
              <span>ROP Case: </span>
              <a
                target="_blank"
                rel="noreferrer"
                href={"https://albanyny-energovpub.tylerhost.net/Apps/SelfService#/code/" + props.property.rop_case_id}
              >
                {props.property.rop_case_number}
              </a>
              <br />
            </>
          )}

          {props.property.rop_issue_date && (
            <>
              <span>ROP Issue Date: </span>
              {new Date(props.property.rop_issue_date).toLocaleDateString()}
              <br />
            </>
          )}

          {props.property.expired_rop && (
            <>
              <span>ROP Status: </span>
              <span className="text-danger">
                Expired
              </span>
              <br />
            </>
          )}
          <span>Number of Rental Units: </span>{unitCountText(props.property)}<br />
          <span>Parcel ID: </span>{props.property.parcel_id}<br />
        </>
    )
  }

export default function Property () {
    let { id } = useParams();

    const [property, setProperty] = React.useState(null)
    const [problem, setProblem] = React.useState(null)

    React.useEffect(() => {
      axios.get("/api/properties/" + id).then((response) => {
        const propertyResponse = response.data;
        document.title = fullAddress(propertyResponse.address);

        return axios.get("/api/landlords/" + response.data.group_id + "/grades").then((response2) => {
          propertyResponse["owner"] = response2.data;
          setProperty(propertyResponse);
        });
      }).catch((error) => setProblem(error.response?.status === 404 ? "missing" : "failed"));
    }, [id]);

    if (problem === "missing") return <NotFound />;
    if (problem) return <LoadError />;
    if (!property) return null;

return (
    <>
      <PropertyUnsafeUnfitWarning property={property}/>
      <RentHereBox property={property}/>
      <Container className="container font-typewriter">
        <Row>
          {/* Property info on the left */}
          <Col sm>
            <Card id="property-card">
              <Card.Body>
                <Row className="title-row text-center">
                  <Col sm>
                    <span className="property-label">Property Address</span><br />
                    <span className="property-address font-handwritten">{fullAddress(property.address)}</span>
                  </Col>
                </Row>
                <div className="card-lines property-info">
                  <PropertyInfo property={property}/>
                </div>        
              </Card.Body>
            </Card>
          </Col>

          {/* Map on the right */}
          <Col sm>
            <MapWidget properties={[property]} />
          </Col>
        </Row>
        <CodeViolations
          url={`/api/properties/${id}/violations`}
          hasHistory={property.has_ownership_history}
          title="Code Violations at This Property"
          none="No code violations at this property in the past year."
          note={"Every case at this address. \u201cPrevious owner\u201d means the case was opened before the current owner took over."}
          olderNote="Cases since 2017, when our ownership records start."
        />
        <CodeViolations
          url={`/api/landlords/${property.group_id}/code_violations`}
          hasHistory={property.has_ownership_history}
          exceptPropertyId={property.id}
          showAddress
          limit={10}
          title="Code Violations at This Owner’s Other Properties"
          note={`Cases opened while ${property.owner.name} owned the property, including properties they have since sold.`}
          olderNote="Cases since 2017, when our ownership records start."
          none={`No code violations at other properties of ${property.owner.name} in the past year.`}
        />
        <CorrectPage name={fullAddress(property.address)} />
      </Container>
    </>
  );
}


