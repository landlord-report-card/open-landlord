import axios from "axios"
import React from "react"
import Card from 'react-bootstrap/Card';

const NOTICES = ["* Initial Notice *", "** Final Notice **"];
const OLDEST_YEAR = 2017;
// The city marks a violation "In Violation" until it is fixed, then "In Compliance".
const UNFIXED_STATUSES = ["In Violation", "Open"];

function toShow(violations, exceptPropertyId) {
  return violations.filter(v => !NOTICES.includes(v.code_number)
    && (exceptPropertyId === undefined || v.property_id !== exceptPropertyId));
}

function formatDate(date, timeZone) {
  return date && new Date(date).toLocaleDateString(undefined, { timeZone });
}

// The city sends case dates in Albany time without saying so. Reading them as UTC keeps the day.
function formatCaseOpened(date) {
  return formatDate(date, "UTC");
}

// Citation dates really are in UTC, so an evening one falls on the next day unless converted.
function formatCited(date) {
  return formatDate(date, "America/New_York");
}

// Some addresses are stored twice over, as "123 N LAKE AVE - 123 N Lake Ave, Albany, NY, 12206".
function streetAddress(address) {
  return address.split(" - ").pop().replace(/, Albany\b.*$/i, "");
}

function CaseTag({ show, className, children }) {
  if (!show) return null;
  return <div><span className={"case-tag " + className}>{children}</span></div>;
}

function ViolationsTable({ violations, showAddress, limit }) {
  const [showAll, setShowAll] = React.useState(false);
  const isCut = limit !== undefined && violations.length > limit;
  const rows = isCut && !showAll ? violations.slice(0, limit) : violations;

  return (
    <>
    <table className={"table table-sm table-bordered table-hover case-table" + (showAddress ? " with-address" : "")}>
      <thead className="table-light">
        <tr>
          {showAddress && <th scope="col">Address</th>}
          <th scope="col">Case</th>
          <th scope="col">Code</th>
          <th scope="col">Description</th>
          <th scope="col">Status</th>
          <th scope="col">Case opened</th>
          <th scope="col">Cited</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(v => (
          <tr key={v.code_violation_id}>
            {showAddress && (
              <td className="case-address">
                <a href={"/property/" + v.property_id}>{streetAddress(v.address)}</a>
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
            <td className={"case-status" + (UNFIXED_STATUSES.includes(v.status) ? " text-danger" : "")}>{v.status}</td>
            <td className="case-opened">
              <span className="case-date-label">Case opened </span>{formatCaseOpened(v.case_opened)}
              <CaseTag show={v.previous_owner} className="case-tag-owner">Previous owner</CaseTag>
              <CaseTag show={v.ownership_changed} className="case-tag-changed">Ownership changed around this time</CaseTag>
            </td>
            <td className="case-cited">
              {v.cited && <><span className="case-date-label">Cited </span>{formatCited(v.cited)}</>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
    {isCut && (
      <p>
        <button type="button" className="btn btn-link p-0" aria-expanded={showAll} onClick={() => setShowAll(!showAll)}>
          {showAll ? `Show only the newest ${limit}` : `Show all ${violations.length} violations`}
        </button>
      </p>
    )}
    </>
  );
}

/*
 * The code violations on a landlord or property page: the past year, and older ones on request.
 * exceptPropertyId leaves out one property. limit cuts long tables until the reader asks for all rows.
 * hasHistory is false until ownership history is loaded. Then this shows only the past year, without notes.
 */
export default function CodeViolations({
  url, hasHistory, showAddress, note, olderNote, exceptPropertyId, limit,
  title = "Code Violations", none = "No code violations in the past year.",
}) {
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
      if (current) setRecent(toShow(response.data, exceptPropertyId));
    });
    return () => { current = false; };
  }, [url, exceptPropertyId]);

  function toggleOlder() {
    if (showOlder || older) {
      setShowOlder(!showOlder);
      return;
    }
    setOlderStatus("Loading older cases...");
    axios.get(url, { params: { older: 1 } }).then((response) => {
      setOlder(toShow(response.data, exceptPropertyId));
      setShowOlder(true);
      setOlderStatus("");
    }).catch(() => setOlderStatus("Older cases didn't load. Please try again."));
  }

  if (!recent || (!recent.length && !hasHistory)) return null;

  const lastOlderYear = new Date(Date.now() - 365 * 24 * 60 * 60 * 1000).getFullYear();

  return (
    <Card className="case-list mt-3 mb-4">
      <Card.Body>
        <h5 className="property-label">{title} (Past Year)</h5>
        {hasHistory && recent.length > 0 && <p>{note}</p>}
        {recent.length > 0
          ? <ViolationsTable violations={recent} showAddress={showAddress} limit={limit} />
          : <p>{none}</p>}
        {showOlder && (
          <>
            <h5 className="property-label mt-4">Older {title} ({OLDEST_YEAR} to {lastOlderYear})</h5>
            {older.length > 0
              ? <><p>{olderNote}</p><ViolationsTable violations={older} showAddress={showAddress} limit={limit} /></>
              : <p>No older cases since {OLDEST_YEAR}.</p>}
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
