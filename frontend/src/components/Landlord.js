import { useParams } from 'react-router-dom'
import axios from "axios"
import React from "react"
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { Accordion } from "react-bootstrap";
import Alert from 'react-bootstrap/Alert';
import Card from 'react-bootstrap/Card';
import Col from 'react-bootstrap/Col';
import Container from 'react-bootstrap/Container';
import Row from 'react-bootstrap/Row';
import { streetAddress } from '../address';
import CodeViolations from './CodeViolations';
import CorrectPage from './CorrectPage';
import LoadError from './LoadError';
import NotFound from './NotFound';
import { MapWidget } from './Maps';
import icon from 'leaflet/dist/images/marker-icon.png';
import iconShadow from 'leaflet/dist/images/marker-shadow.png';

let DefaultIcon = L.icon({
    iconUrl: icon,
    shadowUrl: iconShadow
});

L.Marker.prototype.options.icon = DefaultIcon;

const SMALL_LANDLORD = {"maxSize": 2, "sizeDetail": "Small (One or two units owned)", "gradeClassName": "green-grade"}
const MEDIUM_LANDLORD = {"maxSize": 5, "sizeDetail": "Medium (Between 3 and 5 units owned)", "gradeClassName": "yellow-grade"}
const LARGE_LANDLORD = {"maxSize": 15, "sizeDetail": "Large (Between 6 and 15 units owned)", "gradeClassName": "red-grade"}
const XLARGE_LANDLORD = {"maxSize": null, "sizeDetail": "Very Large (More than 15 units owned)", "gradeClassName": "red-grade"}


function getLandlordSizeInfo(size, feature) {
    if (size > LARGE_LANDLORD["maxSize"]) return XLARGE_LANDLORD[feature];
    if (size > MEDIUM_LANDLORD["maxSize"]) return LARGE_LANDLORD[feature];
    if (size > SMALL_LANDLORD["maxSize"]) return MEDIUM_LANDLORD[feature];
    return SMALL_LANDLORD[feature];
}

function getLandlordSizeClassName(size) {
    return getLandlordSizeInfo(size, "gradeClassName")
}

function getLandlordSize(size) {
    return getLandlordSizeInfo(size, "sizeDetail")
}


// Landlords with no permitted units on file have no grade.
function getNoGradeReason(landlord) {
    if (landlord.unit_count_unclear_properties > 0) return "Unit count unclear in city records";
    return "No permitted units on file";
}


function getColorClassName(grade) {
    const baseGrade = grade.charAt(0)
    switch(baseGrade) {
        case "C":
        case "D":
            return "yellow-grade";
        case "F":
            return "red-grade";
        default:
            return "green-grade";
    } 
}


function UnsafeUnfitProperties(props) {
    return (
        <>
          {props.unsafeUnfit.map(({address, id, case_id, case_number, is_closed}) => (
            <li className="list-group-item" key={case_id}>
              <a href={"/property/" + id}>{streetAddress(address)}</a>, case{' '}
              <a target="_blank" rel="noreferrer" href={"https://albanyny-energovpub.tylerhost.net/Apps/SelfService#/code/" + case_id}>{case_number}</a>
              {is_closed ? " (closed by the city)" : " (still open)"}
            </li>
          ))}
        </>
    )
}

function UnsafeUnfitWarning(props) {
    const unsafe_unfit_list = props.unsafeUnfit;
    if (unsafe_unfit_list.length <= 0) return null;
    return (
        <Alert variant="danger">
            <Accordion>
              <Accordion.Item className="bg-color-warning" eventKey="0">
                <Accordion.Header><h5 className="warning">Unsafe or unfit cases in the past year</h5></Accordion.Header>
                <Accordion.Body>
                  <span className="font-typewriter">
                  <p>The City of Albany opened these unsafe or unfit cases in the past year, while this landlord owned the property. A closed case is one the city has finished with.</p>
                  <p>Call the City of Albany Code Department to find out if the unit you're looking at is affected. <a target="_blank" rel="noreferrer" href="https://www.albanyny.gov/2038/Code-Enforcement#:~:text=Unsafe%2FUnfit%20Orders,gas%2C%20electricity%2C%20or%20heat%20utilities">Learn More</a></p>
                  <strong>Properties:</strong>
                  <UnsafeUnfitProperties unsafeUnfit={unsafe_unfit_list} />
                  </span>
                </Accordion.Body>
              </Accordion.Item>
            </Accordion>
        </Alert>
        )
}

function GradeTitleRow(props) {
    if (!props.landlord.grade) {
        return (<span className="landlord-name font-handwritten">{getNoGradeReason(props.landlord)}</span>)
    }
    return (
        <span className={getColorClassName(props.landlord.grade) + " font-handwritten grade"}>
            {props.landlord.grade}
        </span>
    )
}


function LandlordTitleRow(props) {
    if (props.landlord.is_private_owner) {
        return (
          <Row className="title-row text-center">
            <Col>
              <span className="title-label">Owner</span><br />
              <span className="landlord-name font-handwritten">{props.landlord.name}</span>
            </Col>
          </Row>
        )
    }
    return (
      <Row className="title-row text-center">
        <Col sm={7}>
          <span className="title-label">Landlord</span><br />
          <span className="landlord-name font-handwritten">{props.landlord.name}</span>
        </Col>
        <Col sm>
          <span className="title-label">Grade</span><br />
          <GradeTitleRow landlord={props.landlord}/>
        </Col>        
      </Row>
    )
  }


function AliasesBlock(props) {
    if (!props.aliases || props.aliases.length <= 1) {
        return null;
    }
    
    const commaSep = props.aliases.map(item => item.name).join(', ');

    return (
        <>
            <span className="landlord-attribute">Also Known As: </span> 
            <span className="font-handwritten">{commaSep}</span>
        </>
    )

}

function LandlordDetailColumn(props) {
    return (
        <Col sm className="landlord-info">
          <span className="landlord-attribute">Address: </span>
          <span className="font-handwritten">{props.landlord.address}</span><br/>
          <span className="landlord-attribute">Landlord Size: </span> 
          {props.landlord.unit_count === null
            ? <span className="font-handwritten">{getNoGradeReason(props.landlord)}</span>
            : <span className={getLandlordSizeClassName(props.landlord.unit_count) + " font-handwritten"}>{getLandlordSize(props.landlord.unit_count)}</span>}<br/>
          {props.landlord.unit_count > 0 &&
            <><span className="landlord-attribute">Total Rental Unit Count: </span>
            <span className="font-handwritten">{props.landlord.unit_count}{props.landlord.unit_count_at_least && " or more"}
            {props.landlord.unit_count_sold > 0 && " (" + props.landlord.unit_count_sold + " at properties sold in the past year)"}
            {props.landlord.unit_count_expired > 0 && " (permit expired for " + props.landlord.unit_count_expired + ")"}
            {props.landlord.unit_count_source && " (from " + props.landlord.unit_count_source + ")"}</span><br/></>
          }
          <AliasesBlock aliases={props.aliases}/>
        </Col>
    )
  }


function GradeDetailWidget(props) {
    return (
        <Accordion>
          <Accordion.Item eventKey="0">
            <Accordion.Header>{props.heading}
              {props.individual_grade
                ? <span className={getColorClassName(props.individual_grade) + " font-handwritten grade-value"}>{props.individual_grade}</span>
                : <span className="font-handwritten grade-value">{props.total}</span>}
            </Accordion.Header>
            <Accordion.Body>
              <p className="mb-0">{props.heading_total}: {props.total} </p>
              {props.about && <p className="mb-0">{props.about}</p>}
              {props.per_unit !== null
                ? <>
                    <p className="mb-0">{props.heading} Per Unit: {Math.round(props.per_unit * 100) / 100} </p>
                    <p className="mb-0">City Average Per Unit: {Math.round(props.city_average * 1000) / 1000} </p>
                  </>
                : <p className="mb-0">Not graded, because we have no unit count to compare it with. </p>}
            </Accordion.Body>
          </Accordion.Item>
        </Accordion>
    )
}

function GradeDetailColumn(props) {
    return (
        <Col sm={5} className="landlord-grades">
            <GradeDetailWidget heading="Code Cases" heading_total="Code Cases (Past Year)" about="One case can list several violations, or none." individual_grade={props.landlord.code_violations_grade}
            total={props.landlord.code_violations_count} per_unit={props.landlord.code_violations_per_unit} city_average={props.city_average_stats.mean_code_violations_per_unit} />
            <GradeDetailWidget heading="Eviction Filings" heading_total="Eviction Filings (Past Year)" about="Counted by court date. A filing doesn’t mean the tenant was evicted." individual_grade={props.landlord.evictions_grade}
            total={props.landlord.evictions_count} per_unit={props.landlord.evictions_per_unit} city_average={props.city_average_stats.mean_evictions_per_unit} />
        </Col>
    )
  }


function PropertiesList(props) {
    return (
        <>
          {props.properties.map(({address, id}) => (
            <li className="list-group-item" key={id}><a href={"/property/" + id}>{streetAddress(address)}</a></li>
          ))}
        </>
    )
}


function PropertyList(props) {
    return (
        <Col sm className={props.className}>
          <h5>Properties Owned By or Associated with {props.landlord.name}:</h5>
          <ul className="list-group">
          <PropertiesList properties={props.properties} />
          </ul>
        </Col>
    )
  }

export default function Landlord () {
    let { id } = useParams();

    const [landlord, setLandlord] = React.useState(null)
    const [aliases, setAliases] = React.useState([])
    const [cityAverageStats, setCityAverageStats] = React.useState({})
    const [properties, setProperties] = React.useState([])
    const [unsafeUnfit, setUnsafeUnfit] = React.useState([])
    const [problem, setProblem] = React.useState(null)

    React.useEffect(() => {
        axios.get("/api/landlords/" + id + "/grades").then((response) => {
          setLandlord(response.data);
          document.title = response.data.name;
        }).catch((error) => {
          const response = error.response;
          if (response?.status === 404 && response.data.moved_to) {
            window.location.replace("/landlord/" + response.data.moved_to);
          } else {
            setProblem(response?.status === 404 ? "missing" : "failed");
          }
        });
      }, []);

    React.useEffect(() => {
        axios.get("/api/landlords/" + id + "/aliases").then((response) => {
          setAliases(response.data);
        });
      }, []);

    React.useEffect(() => {
        axios.get("/api/stats").then((response) => {
          setCityAverageStats(response.data);
        });
      }, []);

    React.useEffect(() => {
        axios.get("/api/landlords/" + id + "/properties").then((response) => {
          setProperties(response.data);
        });
      }, []);

    React.useEffect(() => {
        axios.get("/api/landlords/" + id + "/unsafe_unfit").then((response) => {
          setUnsafeUnfit(response.data);
        });
      }, []);

    if (problem === "missing") return <NotFound />;
    if (problem) return <LoadError />;
    if (!landlord) return null;

    if (landlord.is_private_owner) {
        return (
            <Container className="container font-typewriter">
              <Card className="card">
                <Card.Body className="card-body">
                  <LandlordTitleRow landlord={landlord} />
                  <p className="mt-3 px-3">We found no sign in city or court records that this owner rents out property, so there is no grade.</p>
                </Card.Body>
              </Card>
              <br/>
              <Row>
                <PropertyList properties={properties} landlord={landlord} />
                <Col sm>
                  <MapWidget properties={properties} />
                </Col>
              </Row>
              <CorrectPage name={landlord.name} />
            </Container>
        );
    }

    return (
        <>
             {<UnsafeUnfitWarning unsafeUnfit={unsafeUnfit} /> }
             <Container className="container font-typewriter">
              <Card className="card">
                <Card.Body className="card-body">
                  <LandlordTitleRow landlord={landlord} />
                  <span className="row card-lines">
                      <LandlordDetailColumn landlord={landlord} aliases={aliases}/>
                      { <GradeDetailColumn landlord={landlord} city_average_stats={cityAverageStats}/> }
                  </span>
                </Card.Body>
              </Card>
             </Container>
             <br/>

            <Container className="container font-typewriter">
              <Row className="landlord-columns">
                <PropertyList className="landlord-properties" properties={properties} landlord={landlord} />
                <Col sm>
                  <MapWidget properties={properties} />
                  <CodeViolations
                    url={`/api/landlords/${id}/code_violations`}
                    hasHistory={landlord.has_ownership_history}
                    showAddress
                    note="Cases opened while this landlord owned the property, including properties they have since sold."
                    olderNote="These do not count toward the grade."
                    none={landlord.code_violations_count > 0
                      ? "The city opened code cases in the past year but listed no violations in them."
                      : "No code violations in the past year."}
                  />
                </Col>
              </Row>
              <CorrectPage name={landlord.name} />
            </Container>
        </>
    );
}
