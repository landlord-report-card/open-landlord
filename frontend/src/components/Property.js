import { useParams } from 'react-router-dom'
import axios from "axios"
import React from "react"
import Card from 'react-bootstrap/Card';
import Col from 'react-bootstrap/Col';
import Container from 'react-bootstrap/Container';
import Row from 'react-bootstrap/Row';
import { Accordion } from "react-bootstrap";
import Alert from 'react-bootstrap/Alert';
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


function PropertyNoROPWarning(props) {
    if (props.property.has_rop) return null;
    if (props.property.owner.is_private_owner) {
        return (
            <Alert variant="light" className="font-typewriter">
              We found no rental permit for this property. An owner who lives there and doesn’t rent it out doesn’t need one.
              If you rent here, <a target="_blank" rel="noreferrer" href="https://www.albanyny.gov/2037/Residential-Occupancy-Permits">read about rental permits</a>.
            </Alert>
        )
    }
    return (
        <Alert variant="danger">
            <Accordion>
              <Accordion.Item className="bg-color-warning" eventKey="0">
                <Accordion.Header><h5 className="warning">Are you renting this property?</h5></Accordion.Header>
                <Accordion.Body className="alert-danger">
                  <span className="font-typewriter">
                  <p>This property does not appear to be registered as a rental property with the City of Albany as it does not have an active ROP/Residential Occupancy Permit on file.</p>
                  <p>If it is currently being rented, check Albany's <a target="_blank" rel="noreferrer" href="https://albanyny-energovpub.tylerhost.net/Apps/SelfService#/home">Self Service Portal</a> or call the City of Albany Code Department to determine if the unit you're looking at has an ROP and is safe to be rented. <a target="_blank" rel="noreferrer" href="https://www.albanyny.gov/2037/Residential-Occupancy-Permits">Learn More</a></p>
                  </span>
                </Accordion.Body>
              </Accordion.Item>
            </Accordion>
        </Alert>
        )
}

function unitCountText(property) {
    if (property.unit_count === null) return 'Unclear in city records';
    return property.unit_count + (property.unit_count_at_least ? ' or more' : '')
        + (property.unit_count_permit_expired ? ' (permit expired)' : '');
}

function PropertyInfo(props) {
    return (
        <>
          <span>Owner: </span> &nbsp;<a href={"/landlord/" + props.property.group_id}>{props.property.owner.name}</a><br />
          <span>Has Active Residential Occupancy Permit (ROP): </span>
          {props.property.has_rop ? 'Yes' : 'No'}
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
        document.title = propertyResponse.address;

        return axios.get("/api/landlords/" + response.data.group_id).then((response2) => {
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
      <PropertyNoROPWarning property={property}/>
      <Container className="container font-typewriter">
        <Row>
          {/* Property info on the left */}
          <Col sm>
            <Card id="property-card">
              <Card.Body>
                <Row className="title-row text-center">
                  <Col sm>
                    <span className="property-label">Property Address</span><br />
                    <span className="property-address font-handwritten">{property.address}</span>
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
        <CorrectPage name={property.address} />
      </Container>
    </>
  );
}


