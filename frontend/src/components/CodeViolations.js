import axios from "axios"
import React from "react"
import Card from 'react-bootstrap/Card';

const NOTICES = ["* Initial Notice *", "** Final Notice **"];
const OLDEST_YEAR = 2017;

function withoutNotices(violations) {
  return violations.filter(v => !NOTICES.includes(v.code_number));
}

// Case dates have no time zone. Reading them as UTC keeps the day the city recorded.
function formatDate(date) {
  return date && new Date(date).toLocaleDateString(undefined, { timeZone: "UTC" });
}

function CaseTag({ show, className, children }) {
  if (!show) return null;
  return <div><span className={"case-tag " + className}>{children}</span></div>;
}

function ViolationsTable({ violations, showAddress }) {
  return (
    <table className={"table table-sm table-bordered table-hover case-table" + (showAddress ? " with-address" : "")}>
      <thead className="table-light">
        <tr>
          {showAddress && <th scope="col">Address</th>}
          <th scope="col">Case</th>
          <th scope="col">Code</th>
          <th scope="col">Description</th>
          <th scope="col">Status</th>
          <th scope="col">Issued</th>
        </tr>
      </thead>
      <tbody>
        {violations.map(v => (
          <tr key={v.code_violation_id}>
            {showAddress && (
              <td className="case-address">
                <a href={"/property/" + v.property_id}>{v.address}</a>
                <CaseTag show={v.since_sold} className="case-tag-owner">Since sold</CaseTag>
              </td>
            )}
            <td className="case-number">
              <a
                target="_blank"
                rel="noreferrer"
                href={`https://albanyny-energovpub.tylerhost.net/Apps/SelfService#/code/${v.case_id}`}
              >
                {v.case_number}
              </a>
            </td>
            <td className="case-code">{v.code_number}</td>
            <td className="case-description">{v.code_description}</td>
            <td className={"case-status" + (v.status === "Open" ? " text-danger" : "")}>{v.status}</td>
            <td className="case-issued">
              {formatDate(v.issue_date)}
              <CaseTag show={v.previous_owner} className="case-tag-owner">Previous owner</CaseTag>
              <CaseTag show={v.ownership_changed} className="case-tag-changed">Ownership changed around this time</CaseTag>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/*
 * The code violations on a landlord or property page: the past year, and older ones on request.
 * hasHistory is false until ownership history is loaded. Then this shows only the past year, without notes.
 */
export default function CodeViolations({ url, hasHistory, showAddress, note, olderNote }) {
  const [recent, setRecent] = React.useState(null);
  const [older, setOlder] = React.useState(null);
  const [showOlder, setShowOlder] = React.useState(false);
  const [olderStatus, setOlderStatus] = React.useState("");

  React.useEffect(() => {
    let current = true;
    setRecent(null);
    setOlder(null);
    setShowOlder(false);
    setOlderStatus("");
    axios.get(url).then((response) => {
      if (current) setRecent(withoutNotices(response.data));
    });
    return () => { current = false; };
  }, [url]);

  function toggleOlder() {
    if (showOlder || older) {
      setShowOlder(!showOlder);
      return;
    }
    setOlderStatus("Loading older cases...");
    axios.get(url, { params: { older: 1 } }).then((response) => {
      setOlder(withoutNotices(response.data));
      setShowOlder(true);
      setOlderStatus("");
    }).catch(() => setOlderStatus("Older cases didn't load. Please try again."));
  }

  if (!recent || (!recent.length && !hasHistory)) return null;

  const lastOlderYear = new Date(Date.now() - 365 * 24 * 60 * 60 * 1000).getFullYear();

  return (
    <Card className="case-list mt-3 mb-4">
      <Card.Body>
        <h5 className="property-label">Code Violations (Past Year)</h5>
        {hasHistory && recent.length > 0 && <p>{note}</p>}
        {recent.length > 0
          ? <ViolationsTable violations={recent} showAddress={showAddress} />
          : <p>No code violations in the past year.</p>}
        {showOlder && (
          <>
            <h5 className="property-label mt-4">Older Code Violations ({OLDEST_YEAR} to {lastOlderYear})</h5>
            {older.length > 0
              ? <><p>{olderNote}</p><ViolationsTable violations={older} showAddress={showAddress} /></>
              : <p>No older code violations since {OLDEST_YEAR}.</p>}
          </>
        )}
        {hasHistory && (
          <button type="button" className="btn btn-outline-primary" aria-expanded={showOlder} onClick={toggleOlder}
            disabled={olderStatus.startsWith("Loading")}>
            {showOlder ? "Hide older cases" : "Show older cases"}
          </button>
        )}
        <p className="mb-0" role="status">{olderStatus}</p>
      </Card.Body>
    </Card>
  );
}
