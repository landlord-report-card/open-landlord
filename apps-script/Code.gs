/**
 * Albany Evictions Logger: reads Albany City Court calendar PDFs from Gmail
 * and appends landlord-tenant (LT) cases to the "Log" tab.
 *
 * Script properties (Project Settings → Script properties), all optional:
 *   ALERT_EMAILS            Comma-separated addresses to alert when a PDF can't be read.
 *                           Defaults to the account that owns the trigger.
 *   COURT_SENDER            Gmail "from:" filter for court emails. Default: nycourts.gov
 *   CALENDAR_REQUEST_EMAIL  Address the court emails calendars to. Shown in the weekly reminder.
 *   REMINDER_EMAILS         Comma-separated addresses for the Friday email, the daily
 *                           reminders after it, and the "evictions added" confirmation.
 *                           Defaults to ALERT_EMAILS.
 *   SITE_URL                Default: https://www.albanylandlord.com (read by the watchdog)
 *
 * Triggers: getBlobs every 8 hours. Run installTriggers() once to add the daily
 * watchdog (checkDataFreshness), the Friday email (weeklyEmail) and the daily
 * reminder (remindIfCalendarsMissing).
 *
 * The sheet's "Evictions Logger" menu has "Import matches…", which fills in Confirmed
 * owner and Status on the Matches tab from a CSV of approved matches.
 *
 * What happens to each court email:
 *   - Every PDF attachment is read (not just the first).
 *   - All PDFs OK      → thread labelled court-pdf-logged and archived.
 *   - New landlords    → added to the Matches tab as "Needs review".
 *   - Any PDF problem  → thread labelled court-pdf-needs-attention, left in the
 *                        inbox, one alert email sent. That message is skipped on
 *                        later runs so the alert isn't repeated. Run retryFailed()
 *                        after fixing the parser to try them again.
 * Alerts and logs never include tenant (Defendant) names.
 */

const DAYS_OF_THE_WEEK = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"];

// OCR pacing — Drive's OCR has its own (unpublished) per-user rate limit
const OCR_PAUSE_MS   = 3000;            // pause after each OCR call
const TIME_BUDGET_MS = 4.5 * 60 * 1000; // stop before Apps Script's 6-minute limit
const MAX_THREADS_PER_RUN = 25;

const LABEL_OK     = "court-pdf-logged";
const LABEL_FAILED = "court-pdf-needs-attention";
const FAILED_IDS_PROP = "FAILED_MESSAGE_IDS"; // managed by the script
const BUSY_COUNTS_PROP = "DRIVE_BUSY_COUNTS";  // managed by the script
const MAX_BUSY_RUNS = 3; // after this many runs where Drive keeps failing on one email, alert
const LAST_NEW_CASE_PROP = "LAST_NEW_CASE_AT";        // managed by the script
const DIGEST_COUNT_PROP = "NEW_CASES_SINCE_DIGEST";   // managed by the script
const WEEK_CALENDARS_PROP = "THIS_WEEKS_CALENDARS";   // managed by the script
const REMINDING_WEEK_PROP = "REMINDING_FOR_WEEK";     // managed by the script
const CALENDARS_PER_WEEK = 2; // the Civil part and the Courtroom Calendar part

// ─── Entry point ────────────────────────────────────────────────────────────

function getBlobs() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) {
    Logger.log("Another run is still going. Skipping this one.");
    return;
  }
  try {
    processInbox_();
  } finally {
    lock.releaseLock();
  }
}

function processInbox_() {
  const startedAt = Date.now();
  const props = PropertiesService.getScriptProperties();
  const sender = props.getProperty("COURT_SENDER") || "nycourts.gov";
  const failedIds = loadFailedIds_();
  const busyCounts = JSON.parse(props.getProperty(BUSY_COUNTS_PROP) || "{}");

  const threads = GmailApp.search(`in:inbox has:attachment from:(${sender})`, 0, MAX_THREADS_PER_RUN);
  const problems = [];   // for the alert email
  const newCases = [];   // { caseId, petitioner, date } only, for the Matches step
  const week = loadWeek_();
  let outOfTime = false;

  for (const thread of threads) {
    let threadOk = true;
    let threadPartial = false;

    for (const message of thread.getMessages()) {
      if (failedIds[message.getId()]) { threadOk = false; continue; } // already alerted
      const pdfs = message.getAttachments().filter(isPdf_);
      if (!pdfs.length) continue;

      const messageProblems = [];
      week.unreadable = week.unreadable.filter(id => id !== message.getId()); // being read again now
      for (const attachment of pdfs) {
        if (Date.now() - startedAt > TIME_BUDGET_MS) { outOfTime = true; break; }

        const name = attachment.getName() || "(unnamed attachment)";
        try {
          const result = logEvictions(attachment.copyBlob());
          Logger.log(`${name}: ${result.ltCases} LT cases (${result.added} new, ${result.otherCases} other case lines)`);
          if (result.problem) messageProblems.push(`${name}: ${result.problem}`);
          newCases.push(...result.newRows);
          recordCalendar_(week, message, result);
        } catch (e) {
          const id = message.getId();
          if (isTransientDriveError_(e) && (busyCounts[id] || 0) + 1 < MAX_BUSY_RUNS) {
            // Drive OCR is busy: stop here and leave the email for the next run, no alert yet
            busyCounts[id] = (busyCounts[id] || 0) + 1;
            Logger.log(`${name}: Drive still failing after retries (${e.message}). Run ${busyCounts[id]} of ${MAX_BUSY_RUNS} before alerting.`);
            outOfTime = true;
            break;
          }
          const size = Math.round(attachment.getSize() / 1024);
          messageProblems.push(`${name} (${size} KB): error: ${e.message}` +
            (isTransientDriveError_(e) ? ` (failed on ${MAX_BUSY_RUNS} runs in a row)` : ""));
          recordCalendar_(week, message, null);
        }
        Utilities.sleep(OCR_PAUSE_MS);
      }

      if (outOfTime) { threadPartial = true; break; }
      delete busyCounts[message.getId()];

      if (messageProblems.length) {
        threadOk = false;
        failedIds[message.getId()] = Date.now();
        problems.push({
          subject: message.getSubject(),
          date: message.getDate(),
          threadId: thread.getId(),
          details: messageProblems
        });
      }
    }

    if (threadPartial) break; // leave it in the inbox; next run continues (case IDs are de-duplicated)

    if (threadOk) {
      thread.addLabel(getLabel_(LABEL_OK));
      thread.moveToArchive();
    } else {
      thread.addLabel(getLabel_(LABEL_FAILED)); // stays in the inbox
    }
    if (outOfTime) break;
  }

  saveFailedIds_(failedIds);
  props.setProperty(BUSY_COUNTS_PROP, JSON.stringify(busyCounts));
  if (newCases.length) {
    props.setProperty(LAST_NEW_CASE_PROP, String(Date.now()));
    props.setProperty(DIGEST_COUNT_PROP, String(Number(props.getProperty(DIGEST_COUNT_PROP) || 0) + newCases.length));
    try {
      const added = addNewLandlordsToMatches_(newCases);
      if (added) Logger.log(`Added ${added} new landlord name(s) to Matches as "${NEEDS_REVIEW}".`);
    } catch (e) {
      // The cases are already in Log, so only the Matches step needs a person.
      problems.push({ subject: "(Matches tab)", date: new Date(), threadId: "",
        details: ["Could not add new landlords to Matches: " + e.message] });
    }
  }
  saveWeek_(week);
  if (problems.length) sendAlert_(problems);
  confirmWeekIfComplete_(week);
  if (outOfTime) Logger.log("Stopped early (time limit or Drive busy). Remaining emails stay in the inbox for the next run.");
}

/** Run by hand after fixing the parser: failed messages are tried again on the next run. */
function retryFailed() {
  PropertiesService.getScriptProperties().deleteProperty(FAILED_IDS_PROP);
  const label = GmailApp.getUserLabelByName(LABEL_FAILED);
  if (label) label.getThreads().forEach(t => t.removeLabel(label));
  Logger.log("Cleared failed list. Run getBlobs() to retry.");
}

// ─── Sheet logging ───────────────────────────────────────────────────────────

/**
 * OCRs one PDF, appends new LT cases to Log, and reports what it found.
 * Returns { ltCases, added, otherCases, problem, newRows, calendarKey } where newRows
 * holds { caseId, petitioner, date } only (no tenant names).
 */
function logEvictions(blob) {
  const text = attachmentToText_(blob);
  const parsed = parseCalendar_(text);
  const problem = findProblem_(parsed, text);

  const existingCaseIds = getExistingCaseIds();
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("Log");
  const newRows = [];

  for (const c of parsed.cases) {
    if (existingCaseIds.has(c.caseId)) continue;
    sheet.appendRow([c.caseId, c.petitioner, c.defendant, c.date, c.plaintiffAttorney, c.defendantAttorney]);
    existingCaseIds.add(c.caseId);
    newRows.push({ caseId: c.caseId, petitioner: c.petitioner, date: c.date });
  }

  // The same calendar requested twice gives the same key, so it isn't counted as both parts.
  const ids = parsed.cases.map(c => c.caseId).sort();
  const calendarKey = ids.length ? `${ids.length} cases, ${ids[0]} to ${ids[ids.length - 1]}` : "";

  return { ltCases: parsed.cases.length, added: newRows.length, otherCases: parsed.otherCaseLines, problem, newRows, calendarKey };
}

/** Pure: turns OCR text into LT cases. No Apps Script services used. */
function parseCalendar_(text) {
  const lines = String(text || "").split("\n").map(l => l.trim()).filter(l => l.length > 0);
  const cases = [];
  let currentDate = "";
  let dateLines = 0;
  let otherCaseLines = 0;

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];

    // Track the current date — appears as its own line e.g. "Monday February 23, 2026"
    if (startsWithDayOfWeek(line)) {
      currentDate = line;
      dateLines++;
      continue;
    }

    const parsed = parseCaseLine(line);
    if (!parsed) {
      if (isAnyCaseLine_(line)) otherCaseLines++;
      continue;
    }

    // Look ahead up to 12 lines for attorney info, stopping at the next case
    let plaintiffAttorney = "";
    let defendantAttorney = "";
    for (let j = 1; j < 12 && i + j < lines.length; j++) {
      const ahead = lines[i + j];
      if (isAnyCaseLine_(ahead) || parseCaseLine(ahead)) break;
      if (ahead.startsWith("Plaintiff Attorney -")) {
        plaintiffAttorney = ahead.substring("Plaintiff Attorney -".length).trim();
      }
      if (ahead.startsWith("Defendant Attorney -")) {
        defendantAttorney = ahead.substring("Defendant Attorney -".length).trim();
      }
    }

    cases.push({ ...parsed, date: currentDate, plaintiffAttorney, defendantAttorney });
  }

  return { cases, dateLines, otherCaseLines, lineCount: lines.length };
}

/** Pure: returns a short reason if this PDF looks wrong, or "" if it's fine. */
function findProblem_(parsed, text) {
  if (!text || !String(text).trim()) return "the PDF converted to no text";
  if (!parsed.cases.length) {
    return parsed.otherCaseLines
      ? `no LT cases found (${parsed.otherCaseLines} other case lines were found)`
      : `no case lines found in ${parsed.lineCount} lines of text: the layout may have changed`;
  }
  const undated = parsed.cases.filter(c => !c.date).length;
  if (undated) return `${undated} of ${parsed.cases.length} LT cases had no date line before them`;
  return "";
}

function getExistingCaseIds() {
  const values = SpreadsheetApp
    .getActiveSpreadsheet()
    .getSheetByName("Log")
    .getRange("A:A")
    .getValues();

  const ids = new Set();
  for (const [cell] of values) {
    if (cell) ids.add(cell);
  }
  return ids;
}

// Only LT- cases are logged
function parseCaseLine(line) {
  const match = line.match(/^(LT-[^/]+)\/AL - (.+?) vs\. (.+)$/);
  if (!match) return null;

  return {
    caseId: match[1].trim(),
    petitioner: match[2].trim(),
    defendant: match[3].trim()
  };
}

// Any case type (LT-, CV-, SC-, CC-, ...), used to spot layout changes
function isAnyCaseLine_(line) {
  return /^[A-Z]{2,4}-[^/]+\/[A-Z]{2} - .+ vs\. /.test(line);
}

// ─── Helpers ─────────────────────────────────────────────────────────────────

function startsWithDayOfWeek(input) {
  return DAYS_OF_THE_WEEK.some(day => input.indexOf(day) === 0);
}

/**
 * The court's emails label CourtCalendar.pdf as text/plain, which makes Drive's
 * converter fail with "Internal Error". Look at the bytes instead of the label:
 * a real PDF is OCR'd as application/pdf, and plain text is read directly.
 */
function attachmentToText_(blob) {
  const head = blob.getBytes().slice(0, 5).map(b => String.fromCharCode(b & 0xff)).join("");
  if (head === "%PDF-") return pdfToText(blob.setContentType("application/pdf"));
  return blob.getDataAsString();
}

function isTransientDriveError_(e) {
  return /rate limit|quota|backend error|internal error/i.test(String(e && e.message));
}

function isPdf_(attachment) {
  const type = (attachment.getContentType() || "").toLowerCase();
  const name = (attachment.getName() || "").toLowerCase();
  return type === "application/pdf" || name.endsWith(".pdf");
}

function getLabel_(name) {
  return GmailApp.getUserLabelByName(name) || GmailApp.createLabel(name);
}

function loadFailedIds_() {
  const raw = PropertiesService.getScriptProperties().getProperty(FAILED_IDS_PROP);
  const ids = raw ? JSON.parse(raw) : {};
  const cutoff = Date.now() - 120 * 24 * 3600 * 1000; // forget after 120 days
  for (const id in ids) if (ids[id] < cutoff) delete ids[id];
  return ids;
}

function saveFailedIds_(ids) {
  PropertiesService.getScriptProperties().setProperty(FAILED_IDS_PROP, JSON.stringify(ids));
}

function sendAlert_(problems) {
  const props = PropertiesService.getScriptProperties();
  const to = alertRecipients_();
  if (!to) { Logger.log("No ALERT_EMAILS set and no user email available. Alert not sent."); return; }

  const tz = Session.getScriptTimeZone();
  const body = [
    `The Evictions Logger could not read ${problems.length} court email(s).`,
    "They are still in the inbox, labelled " + LABEL_FAILED + ", and were not archived.",
    ""
  ];
  for (const p of problems) {
    body.push(`• "${p.subject}" received ${Utilities.formatDate(p.date, tz, "MMM d, yyyy h:mm a")}`);
    p.details.forEach(d => body.push("    " + d));
    if (p.threadId) body.push("    https://mail.google.com/mail/#all/" + p.threadId);
    body.push("");
  }
  body.push("To retry after fixing the script: run retryFailed(), then getBlobs().");

  MailApp.sendEmail({
    to: to,
    subject: `Evictions Logger: ${problems.length} court PDF email(s) need attention`,
    body: body.join("\n")
  });
}

/**
 * Runs fn(), retrying with exponential backoff (2s, 4s, 8s, 16s + jitter)
 * when Drive reports a rate-limit or transient error.
 */
function withBackoff_(fn, maxTries = 5) {
  for (let attempt = 0; ; attempt++) {
    try {
      return fn();
    } catch (e) {
      const retryable = isTransientDriveError_(e);
      if (!retryable || attempt >= maxTries - 1) throw e;

      const waitMs = Math.pow(2, attempt) * 2000 + Math.floor(Math.random() * 1000);
      Logger.log(`Drive busy (attempt ${attempt + 1}): ${e.message}. Waiting ${Math.round(waitMs / 1000)}s`);
      Utilities.sleep(waitMs);
    }
  }
}

// ─── Matches: add new landlords ──────────────────────────────────────────────

const MATCHES_SHEET = "Matches";
const NEEDS_REVIEW = "Needs review";
// Matches columns: A key, B landlord, C confirmed owner, D status,
// E-F case counts, G leads, H source, I reviewer, J notes.

/** Same key as the Export Log lookup: capitals, letters and numbers only. */
function matchKey_(name) {
  return String(name || "").replace(/[^0-9A-Za-z]+/g, "").toUpperCase();
}

/**
 * Adds each landlord name whose key is not in Matches yet, with status "Needs review".
 * Never fills Confirmed owner: a person confirms every link. Returns the number added.
 */
function addNewLandlordsToMatches_(newCases) {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(MATCHES_SHEET);
  if (!sheet) throw new Error(`no "${MATCHES_SHEET}" tab`);

  const known = new Set();
  let lastRow = 0;
  sheet.getRange("A:A").getValues().forEach(([key], i) => {
    if (key !== "" && key !== null) { known.add(String(key)); lastRow = i + 1; }
  });

  const today = Utilities.formatDate(new Date(), Session.getScriptTimeZone(), "yyyy-MM-dd");
  const rows = [];
  for (const c of newCases) {
    const key = matchKey_(c.petitioner);
    if (!key || known.has(key)) continue;
    known.add(key);
    rows.push([key, String(c.petitioner).trim(), "", NEEDS_REVIEW]);
  }
  if (!rows.length) return 0;

  const start = lastRow + 1;
  sheet.getRange(start, 1, rows.length, 4).setValues(rows);
  sheet.getRange(start, 8, rows.length, 1).setValues(rows.map(() => ["Court script " + today]));
  // If the case counts are formulas on each row, copy them down. An ARRAYFORMULA fills itself.
  if (lastRow >= 2) {
    const formulas = sheet.getRange(lastRow, 5, 1, 2).getFormulasR1C1()[0];
    if (formulas.some(f => f)) sheet.getRange(start, 5, rows.length, 2).setFormulasR1C1(rows.map(() => formulas));
  }
  return rows.length;
}

// ─── Matches: import a file of approved matches ──────────────────────────────

/** Adds the "Evictions Logger" menu each time the sheet is opened. */
function onOpen() {
  SpreadsheetApp.getUi().createMenu("Evictions Logger")
    .addItem("Import matches…", "showMatchImport")
    .addToUi();
}

/** Opens the box where a person picks the CSV, checks the changes, then saves them. */
function showMatchImport() {
  const page = HtmlService.createHtmlOutput(MATCH_IMPORT_HTML).setWidth(760).setHeight(520);
  SpreadsheetApp.getUi().showModalDialog(page, "Import matches");
}

/** Called by the import box. Returns what the file would change, without writing. */
function previewMatchImport(csvText) {
  return planMatchImport_(matchesSheet_(), readMatchFile_(csvText));
}

/**
 * Called by the import box. Writes Confirmed owner and Status for each match key in
 * the file, and nothing else. Importing the same file again changes nothing.
 */
function applyMatchImport(csvText) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) throw new Error("The script is reading court emails right now. Try again in a few minutes.");
  try {
    const sheet = matchesSheet_();
    const plan = planMatchImport_(sheet, readMatchFile_(csvText));
    plan.changes.forEach(c => sheet.getRange(c.row, 3, 1, 2).setValues([[c.newOwner, c.newStatus]]));
    SpreadsheetApp.flush();
    return plan;
  } finally {
    lock.releaseLock();
  }
}

function matchesSheet_() {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(MATCHES_SHEET);
  if (!sheet) throw new Error(`There is no "${MATCHES_SHEET}" tab.`);
  return sheet;
}

/** Turns the CSV into [{ key, name, owner, status }]. Throws if any row can't be trusted. */
function readMatchFile_(csvText) {
  const [header, ...lines] = Utilities.parseCsv(String(csvText || "").replace(/^\uFEFF/, ""));
  const column = name => {
    const i = (header || []).findIndex(h => h.trim().toLowerCase() === name.toLowerCase());
    if (i < 0) throw new Error(`This file has no "${name}" column, so it isn't a matches file.`);
    return i;
  };
  const [keyCol, nameCol, ownerCol, statusCol] = ["Match key", "Landlord name", "Confirmed owner", "Status"].map(column);

  const byKey = new Map();
  lines.forEach((line, i) => {
    if (line.every(cell => !cell.trim())) return;
    const cell = col => String(line[col] || "").trim();
    const entry = { key: matchKey_(cell(keyCol)), name: cell(nameCol), owner: cell(ownerCol), status: cell(statusCol) };
    const where = `Entry ${i + 1} of the file (${entry.name || entry.key || "no name"})`;
    if (!entry.key || !entry.owner || !entry.status) throw new Error(`${where} is missing its match key, confirmed owner or status.`);
    // A leading = or + would turn into a formula in the sheet.
    if (/^[=+]/.test(entry.owner) || /^[=+]/.test(entry.status)) throw new Error(`${where} starts with = or +, which the sheet would read as a formula.`);
    const earlier = byKey.get(entry.key);
    if (earlier && (earlier.owner !== entry.owner || earlier.status !== entry.status)) {
      throw new Error(`${where} is in the file twice with different answers.`);
    }
    byKey.set(entry.key, entry);
  });
  if (!byKey.size) throw new Error("This file has no matches in it.");
  return [...byKey.values()];
}

/** Compares the file with the tab. Every row with a listed key is included, as the key may repeat. */
function planMatchImport_(sheet, entries) {
  const rowsByKey = new Map();
  sheet.getRange(1, 1, sheet.getLastRow(), 4).getValues().forEach((values, i) => {
    const key = matchKey_(values[0]);
    if (i === 0 || !key) return;
    if (!rowsByKey.has(key)) rowsByKey.set(key, []);
    rowsByKey.get(key).push({ row: i + 1, owner: String(values[2]), status: String(values[3]) });
  });

  const changes = [], same = [], missing = [];
  for (const e of entries) {
    const rows = rowsByKey.get(e.key);
    if (!rows) { missing.push(e.name || e.key); continue; }
    const different = rows.filter(r => r.owner !== e.owner || r.status !== e.status);
    if (!different.length) same.push(e.name || e.key);
    different.forEach(r => changes.push({ row: r.row, name: e.name || e.key,
      oldOwner: r.owner, oldStatus: r.status, newOwner: e.owner, newStatus: e.status }));
  }
  return { changes, same, missing };
}

// The import box. Names are only ever set as text, never as HTML.
const MATCH_IMPORT_HTML = `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body { font: 14px Arial, sans-serif; color: #202124; margin: 0; }
  #list { max-height: 330px; overflow: auto; margin: 12px 0; }
  table { border-collapse: collapse; width: 100%; }
  th, td { text-align: left; vertical-align: top; padding: 6px 8px; border-bottom: 1px solid #dadce0; }
  th { position: sticky; top: 0; background: #f1f3f4; }
  .replaced { color: #a50e0e; font-weight: bold; }
  .error { color: #a50e0e; }
  button { font: inherit; padding: 8px 16px; }
</style>
</head>
<body>
<label>Matches file (CSV): <input type="file" id="file" accept=".csv,text/csv"></label>
<p id="message" role="status">Choose a file. You'll see every change before anything is saved.</p>
<div id="list"></div>
<button id="save" hidden></button>
<script>
  var csv = "";
  var byId = function (id) { return document.getElementById(id); };

  function say(text, isError) {
    byId("message").textContent = text;
    byId("message").className = isError ? "error" : "";
  }
  function count(n, one, many) { return n + " " + (n === 1 ? one : many); }
  function fail(error) {
    byId("save").hidden = true;
    byId("file").disabled = false;
    byId("file").value = ""; // so the same file can be picked again
    byId("list").textContent = "";
    say(error.message, true);
  }
  function leftovers(plan) {
    var text = "";
    if (plan.same.length) text += " " + count(plan.same.length, "name already has", "names already have") + " this answer.";
    if (plan.missing.length) text += " Not in the Matches tab, so skipped: " + plan.missing.join("; ");
    return text;
  }
  function addRow(table, tag, texts) {
    var tr = table.insertRow();
    return texts.map(function (text) {
      var cell = document.createElement(tag);
      cell.textContent = text;
      tr.appendChild(cell);
      return cell;
    });
  }
  function showPlan(plan) {
    byId("file").disabled = false;
    if (!plan.changes.length) { say("Nothing to change." + leftovers(plan)); return; }
    say(count(plan.changes.length, "row", "rows") + " will change." + leftovers(plan));
    var table = document.createElement("table");
    addRow(table, "th", ["Landlord", "Now", "Will be"]);
    plan.changes.forEach(function (c) {
      var cells = addRow(table, "td", [c.name,
        (c.oldOwner || "No owner") + " (" + (c.oldStatus || "no status") + ")",
        c.newOwner + " (" + c.newStatus + ")"]);
      if (c.oldOwner && c.oldOwner !== c.newOwner) cells[1].className = "replaced";
    });
    byId("list").appendChild(table);
    byId("save").textContent = "Update " + count(plan.changes.length, "row", "rows");
    byId("save").hidden = false;
  }

  byId("file").addEventListener("change", function () {
    var file = byId("file").files[0];
    byId("list").textContent = "";
    byId("save").hidden = true;
    if (!file) return;
    say("Checking the file…");
    byId("file").disabled = true;
    var reader = new FileReader();
    reader.onerror = function () { fail({ message: "The file could not be read." }); };
    reader.onload = function () {
      csv = reader.result;
      google.script.run.withSuccessHandler(showPlan).withFailureHandler(fail).previewMatchImport(csv);
    };
    reader.readAsText(file);
  });

  byId("save").addEventListener("click", function () {
    byId("save").hidden = true;
    byId("file").disabled = true;
    say("Saving…");
    google.script.run.withSuccessHandler(function (plan) {
      byId("file").disabled = false;
      byId("file").value = "";
      byId("list").textContent = "";
      say("Done, you can close this box. Updated " + count(plan.changes.length, "row", "rows") + "." + leftovers(plan));
    }).withFailureHandler(fail).applyMatchImport(csv);
  });
</script>
</body>
</html>`;

// ─── Watchdog, weekly reminder and digest ───────────────────────────────────

const STALE_AFTER_DAYS = { evictions: 3, code_cases: 4 };
const DATASET_NAMES = { evictions: "Evictions", code_cases: "Code cases" };
const NO_NEW_CASES_ALERT_DAYS = 14;
const DAY_MS = 24 * 3600 * 1000;

/** Run once by hand. Adds the watchdog, the Friday email and the daily reminder, replacing earlier copies. */
function installTriggers() {
  const handlers = ["checkDataFreshness", "weeklyEmail", "remindIfCalendarsMissing"];
  ScriptApp.getProjectTriggers()
    .filter(t => handlers.includes(t.getHandlerFunction()))
    .forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger("checkDataFreshness").timeBased().everyDays(1).atHour(9).create();
  ScriptApp.newTrigger("weeklyEmail").timeBased().onWeekDay(ScriptApp.WeekDay.FRIDAY).atHour(8).create();
  ScriptApp.newTrigger("remindIfCalendarsMissing").timeBased().everyDays(1).atHour(8).create();
  Logger.log("Installed: checkDataFreshness daily at 9 AM, weeklyEmail on Fridays at 8 AM, " +
    "remindIfCalendarsMissing daily at 8 AM (script time zone).");
}

/** Daily: emails ALERT_EMAILS when the site's data or the court emails have gone quiet. */
function checkDataFreshness() {
  const props = PropertiesService.getScriptProperties();
  const problems = [];

  const status = fetchSiteStatus_();
  if (status.error) {
    problems.push(status.error);
  } else {
    if (!status.datasets.evictions) problems.push("The site has no record of an eviction load.");
    for (const ds in STALE_AFTER_DAYS) {
      const d = status.datasets[ds];
      if (!d) continue;
      const days = Math.floor((Date.now() - new Date(d.loaded_at).getTime()) / DAY_MS);
      if (days > STALE_AFTER_DAYS[ds]) {
        problems.push(`${DATASET_NAMES[ds]} were last loaded ${days} days ago. ` +
          (ds === "evictions" ? "Check the \"Load Evictions\" run in GitHub Actions." : "Check the \"Pull Data\" run in GitHub Actions."));
      }
    }
  }

  const lastNew = Number(props.getProperty(LAST_NEW_CASE_PROP) || 0);
  if (!lastNew) {
    props.setProperty(LAST_NEW_CASE_PROP, String(Date.now())); // start the clock
  } else {
    const days = Math.floor((Date.now() - lastNew) / DAY_MS);
    if (days > NO_NEW_CASES_ALERT_DAYS) {
      problems.push(`No new court case has been logged in ${days} days. Check that calendars are being ` +
        "requested and that court emails reach this inbox.");
    }
  }

  if (!problems.length) { Logger.log("Data is fresh."); return; }
  MailApp.sendEmail({
    to: alertRecipients_(),
    subject: "Landlord Report Card: data is going stale",
    body: problems.map(p => "• " + p).join("\n\n") +
      "\n\nThis check runs daily from the Evictions Logger script (checkDataFreshness)."
  });
}

/** Fridays: the court calendar request reminder, plus a short digest. Landlord names only. */
function weeklyEmail() {
  const props = PropertiesService.getScriptProperties();
  const to = reminderRecipients_();
  const tz = Session.getScriptTimeZone();
  const thisWeek = weekOf_(new Date());
  // Only a Friday run starts the reminders, so a test run on another day doesn't.
  if (localDay_(new Date()) === thisWeek) props.setProperty(REMINDING_WEEK_PROP, thisWeek);

  const body = [
    "1. REQUEST THIS WEEK'S COURT CALENDARS (about a minute)",
    "",
    ...calendarRequestSteps_(thisWeek),
    "",
    "You'll get a confirmation once both calendars are in. If they aren't, a reminder comes",
    "every morning from Saturday until they are.",
    "",
    "2. THIS WEEK'S DIGEST",
    "",
  ];

  const newCases = Number(props.getProperty(DIGEST_COUNT_PROP) || 0);
  body.push(`New cases logged since the last digest: ${newCases}`);

  const digest = matchDigest_();
  body.push(`Landlords in Matches with status "${NEEDS_REVIEW}": ${digest.needsReview}`);
  body.push("");
  if (digest.topUnmatched.length) {
    body.push("Busiest landlords with no confirmed owner (cases in the past year):");
    digest.topUnmatched.forEach(([name, n]) => body.push(`    ${String(n).padStart(4)}  ${name}`));
    body.push("");
  }

  const status = fetchSiteStatus_();
  if (status.error) {
    body.push(status.error);
  } else {
    for (const ds in DATASET_NAMES) {
      const d = status.datasets[ds];
      body.push(`${DATASET_NAMES[ds]} last loaded on the site: ` +
        (d ? `${Utilities.formatDate(new Date(d.loaded_at), tz, "MMM d, yyyy")} (${d.row_count} rows)` : "no record"));
    }
  }

  MailApp.sendEmail({ to: to, subject: "Landlord Report Card: request court calendars + weekly digest", body: body.join("\n") });
  props.setProperty(DIGEST_COUNT_PROP, "0");
}

// ─── This week's calendars: confirmation and daily reminders ─────────────────
//
// A week runs Friday to Thursday and is named by its Friday, e.g. "2026-12-25".
// It is done when both calendars requested that week have been read, even if they
// held no new cases.

/** The calendar day in the script's time zone, as yyyy-MM-dd. */
function localDay_(date) {
  return Utilities.formatDate(date, Session.getScriptTimeZone(), "yyyy-MM-dd");
}

/** The Friday that starts the week this date falls in, as yyyy-MM-dd. */
function weekOf_(date) {
  const day = localDay_(date);
  const daysSinceFriday = (new Date(day + "T12:00:00Z").getUTCDay() + 2) % 7;
  return addDays_(day, -daysSinceFriday);
}

function addDays_(day, n) {
  return new Date(new Date(day + "T12:00:00Z").getTime() + n * DAY_MS).toISOString().slice(0, 10);
}

/** This week's record: { week, calendars: { key: { cases, added } }, unreadable: [message IDs], confirmed }. */
function loadWeek_() {
  const current = weekOf_(new Date());
  const saved = JSON.parse(PropertiesService.getScriptProperties().getProperty(WEEK_CALENDARS_PROP) || "null");
  return saved && saved.week === current ? saved : { week: current, calendars: {}, unreadable: [], confirmed: false };
}

function saveWeek_(week) {
  PropertiesService.getScriptProperties().setProperty(WEEK_CALENDARS_PROP, JSON.stringify(week));
}

/** Notes one PDF from this week's court emails. Pass a null result when reading it failed. */
function recordCalendar_(week, message, result) {
  if (weekOf_(message.getDate()) !== week.week) return;
  const id = message.getId();
  // Any case line, landlord-tenant or not, means a calendar arrived and was read.
  if (!result || !(result.ltCases || result.otherCases)) {
    if (!week.unreadable.includes(id)) week.unreadable.push(id);
    return;
  }
  const key = result.calendarKey || id;
  // Keep the first reading: reading the same PDF again finds no new cases.
  if (!week.calendars[key]) week.calendars[key] = { cases: result.ltCases, added: result.added };
}

function calendarsIn_(week) {
  return Object.keys(week.calendars).length;
}

/** Emails REMINDER_EMAILS once, when the week's calendars have all been read. */
function confirmWeekIfComplete_(week) {
  if (week.confirmed || calendarsIn_(week) < CALENDARS_PER_WEEK) return;
  const read = Object.values(week.calendars);
  const added = read.reduce((sum, c) => sum + c.added, 0);
  const cases = read.reduce((sum, c) => sum + c.cases, 0);

  MailApp.sendEmail({
    to: reminderRecipients_(),
    subject: added
      ? `Landlord Report Card: this week's evictions are in (${added} new)`
      : "Landlord Report Card: this week's calendars are in, no new evictions",
    body: [
      "This week's court calendars have been read. Nobody else needs to request them.",
      "",
      `Calendars read:        ${read.length}`,
      `Eviction cases listed: ${cases}`,
      `New cases added:       ${added}`,
      "",
      added
        ? "The new cases are in the Evictions Logger and go to the site with its next daily load."
        : "Every case listed was already in the Evictions Logger.",
      "The next request email comes on Friday."
    ].join("\n")
  });
  week.confirmed = true;
  saveWeek_(week);
}

/** Daily: from Saturday until the week's calendars are in, reminds REMINDER_EMAILS to request them. */
function remindIfCalendarsMissing() {
  const today = localDay_(new Date());
  const thisWeek = weekOf_(new Date());
  if (today === thisWeek) return; // Friday: weeklyEmail does the asking
  const props = PropertiesService.getScriptProperties();
  if (props.getProperty(REMINDING_WEEK_PROP) !== thisWeek) { Logger.log("No reminders are on for this week."); return; }

  // Read anything that arrived since the last 8-hourly run, so nobody is asked for what's already here.
  try {
    getBlobs();
  } catch (e) {
    Logger.log("Could not check for new court emails first: " + e.message);
  }
  const week = loadWeek_();
  const count = calendarsIn_(week);
  if (count >= CALENDARS_PER_WEEK) { Logger.log("This week's calendars are in."); return; }

  const body = [];
  if (count) {
    body.push(`Only ${count} of this week's ${CALENDARS_PER_WEEK} court calendars has arrived. Please request both parts again:`,
      "a calendar that comes in twice does no harm.");
  } else {
    body.push("This week's court calendars haven't come in yet, so no new evictions have been added.",
      "It takes about a minute, and whoever gets to it first can do it.");
  }
  if (week.unreadable.length) {
    body.push("", `${week.unreadable.length} court email(s) did arrive this week but could not be read. A separate alert has the`,
      "details. If a new request fails the same way, the script needs fixing.");
  }
  body.push("", ...calendarRequestSteps_(thisWeek), "",
    "If you requested them in the last few hours, you can ignore this.",
    "This reminder repeats every morning until both calendars are in.");

  MailApp.sendEmail({
    to: reminderRecipients_(),
    subject: count
      ? `Reminder: ${count} of ${CALENDARS_PER_WEEK} court calendars in, please request them again`
      : "Reminder: this week's court calendars still need to be requested",
    body: body.join("\n")
  });
}

/** Run by hand to skip the rest of this week's reminders, for example when the court is closed. */
function stopRemindersThisWeek() {
  PropertiesService.getScriptProperties().deleteProperty(REMINDING_WEEK_PROP);
  Logger.log("No more reminders until the next Friday email.");
}

/** How to fill in the court's form. The dates start a week before the given Friday. */
function calendarRequestSteps_(friday) {
  const requestEmail = PropertiesService.getScriptProperties().getProperty("CALENDAR_REQUEST_EMAIL") || "(set CALENDAR_REQUEST_EMAIL)";
  const fmt = day => { const [y, m, d] = day.split("-"); return `${m}/${d}/${y}`; };
  return [
    "Open https://iapps.courts.state.ny.us/webcivilLocal/LCCalendarSearch and submit it twice,",
    "once for each part:",
    "    Court:        Albany City Court",
    "    Part:         the Civil part, then the Courtroom Calendar part",
    `    From:         ${fmt(addDays_(friday, -7))}`,
    `    To:           ${fmt(addDays_(localDay_(new Date()), 14))}`,
    "    Sort by:      Index number",
    "    Output:       Email",
    `    Email:        ${requestEmail}`,
    "Solve the CAPTCHA and submit. The script logs the PDFs when they arrive.",
  ];
}

function reminderRecipients_() {
  return PropertiesService.getScriptProperties().getProperty("REMINDER_EMAILS") || alertRecipients_();
}

/** Reads Export Log (case ID, landlord, date, matched owner) and Matches. Never reads Log. */
function matchDigest_() {
  const book = SpreadsheetApp.getActiveSpreadsheet();
  const cutoff = Date.now() - 365 * DAY_MS;
  const counts = {};
  const exportRows = book.getSheetByName("Export Log").getRange("A2:D").getValues();
  for (const [caseId, landlord, date, matched] of exportRows) {
    if (!caseId || !landlord || matched) continue;
    const when = date instanceof Date ? date : new Date(String(date).replace(/^[A-Za-z]+day\s+/, ""));
    if (isNaN(when) || when.getTime() < cutoff) continue;
    counts[landlord] = (counts[landlord] || 0) + 1;
  }
  const topUnmatched = Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, 10);

  const statuses = book.getSheetByName(MATCHES_SHEET).getRange("D2:D").getValues();
  const needsReview = statuses.filter(([s]) => String(s).trim() === NEEDS_REVIEW).length;
  return { topUnmatched, needsReview };
}

/** Returns { datasets } from the site's /api/status, or { error } with a sentence for a person. */
function fetchSiteStatus_() {
  const site = PropertiesService.getScriptProperties().getProperty("SITE_URL") || "https://www.albanylandlord.com";
  try {
    const response = UrlFetchApp.fetch(site + "/api/status", { muteHttpExceptions: true });
    if (response.getResponseCode() !== 200) {
      return { error: `The site's status page returned HTTP ${response.getResponseCode()}.` };
    }
    return { datasets: JSON.parse(response.getContentText()).datasets || {} };
  } catch (e) {
    return { error: "Could not reach the site's status page: " + e.message };
  }
}

function alertRecipients_() {
  return PropertiesService.getScriptProperties().getProperty("ALERT_EMAILS") || Session.getEffectiveUser().getEmail();
}

// ─── PDF to text (no Drive clutter) ─────────────────────────────────────────

/**
 * Convert a PDF blob to plain text using Google Drive OCR (Drive API v3).
 * No files are kept in Drive after extraction.
 *
 * Requires the Drive advanced service set to v3:
 * Apps Script editor → Services → Drive API → Version: v3.
 */
function pdfToText(pdfFile) {
  if (typeof Drive === 'undefined') {
    throw new Error("To use pdfToText(), add the Drive API (v3) under Services in the Apps Script editor.");
  }

  const resource = {
    name: (pdfFile.getName() || 'calendar').replace(/\.pdf$/i, ''),
    mimeType: MimeType.GOOGLE_DOCS // in v3, asking for a Google Doc is what triggers OCR
  };

  const gdocFile = withBackoff_(() =>
    Drive.Files.create(resource, pdfFile, { ocrLanguage: 'en', fields: 'id' })
  );

  let text = "";
  try {
    const doc = DocumentApp.openById(gdocFile.id);
    text = doc.getBody().getText();
  } finally {
    Drive.Files.remove(gdocFile.id); // always clean up, even if getText() throws
  }

  return text;
}

// ─── Debug (run manually; reads only, changes nothing) ───────────────────────

/** Parses every PDF in the newest court email and logs counts, without writing to the sheet. */
function debug_checkNewestEmail() {
  const sender = PropertiesService.getScriptProperties().getProperty("COURT_SENDER") || "nycourts.gov";
  const threads = GmailApp.search(`has:attachment from:(${sender})`, 0, 1);
  if (!threads.length) { Logger.log("No court emails found"); return; }

  const messages = threads[0].getMessages();
  const message = messages[messages.length - 1];
  Logger.log(`Subject: ${message.getSubject()} (${message.getDate()})`);
  const all = message.getAttachments();
  Logger.log(`${all.length} attachment(s): ` +
    all.map(a => `${a.getName()} [${a.getContentType()}, ${Math.round(a.getSize() / 1024)} KB]`).join(", "));
  for (const attachment of all.filter(isPdf_)) {
    try {
      const blob = attachment.copyBlob();
      const head = blob.getBytes().slice(0, 5).map(b => String.fromCharCode(b & 0xff)).join("");
      Logger.log(`${attachment.getName()} starts with "${head}" (${head === "%PDF-" ? "a real PDF" : "not a PDF, reading as text"})`);
      const text = attachmentToText_(blob);
      const parsed = parseCalendar_(text);
      Logger.log(`${attachment.getName()}: ${text.length} chars, ${parsed.dateLines} date lines, ` +
        `${parsed.cases.length} LT cases, ${parsed.otherCaseLines} other case lines. ` +
        `Problem: ${findProblem_(parsed, text) || "none"}`);
    } catch (e) {
      Logger.log(`${attachment.getName()}: FAILED: ${e.message}`);
    }
    Utilities.sleep(OCR_PAUSE_MS);
  }
}

// ─── Calendar email requester ─────────────────────────────────────────────────

/**
 * Submits the WebCivil Local form twice (Civil + Courtroom Calendar)
 * to trigger the court calendar PDFs to be emailed.
 * Date range: 14 days ago → today.
 * The address comes from the CALENDAR_REQUEST_EMAIL script property.
 */
function requestCalendarEmails() {
  const EMAIL = PropertiesService.getScriptProperties().getProperty("CALENDAR_REQUEST_EMAIL");
  if (!EMAIL) throw new Error("Set the CALENDAR_REQUEST_EMAIL script property first.");
  const COURT = "143";                       // Albany City Court
  const CIVIL_PART = "906";
  const COURTROOM_PART = "7074";
  const BASE_URL = "https://iapps.courts.state.ny.us/webcivilLocal/LCCalendarSearch";

  const today = new Date();
  const twoWeeksAgo = new Date(today);
  twoWeeksAgo.setDate(today.getDate() - 14);

  const toDate   = formatDate(today);
  const fromDate = formatDate(twoWeeksAgo);

  [CIVIL_PART, COURTROOM_PART].forEach(function(part) {
    try {
      // Step 1: GET the search page to obtain a valid session cookie
      const getResponse = UrlFetchApp.fetch(BASE_URL, {
        method: "get",
        followRedirects: true,
        muteHttpExceptions: true
      });
      const cookies = getResponse.getAllHeaders()["Set-Cookie"];
      const cookieHeader = Array.isArray(cookies) ? cookies.map(c => c.split(";")[0]).join("; ") : (cookies || "").split(";")[0];

      // Step 2: POST the form with the session cookie
      const postResponse = UrlFetchApp.fetch(BASE_URL, {
        method: "post",
        payload: buildPayload(COURT, part, fromDate, toDate, EMAIL),
        headers: {
          "Cookie": cookieHeader,
          "Referer": BASE_URL
        },
        followRedirects: true,
        muteHttpExceptions: true
      });

      Logger.log("Part " + part + " status: " + postResponse.getResponseCode());
    } catch(e) {
      Logger.log("Error for part " + part + ": " + e.message);
    }
  });
}

function formatDate(date) {
  const mm = String(date.getMonth() + 1).padStart(2, '0');
  const dd = String(date.getDate()).padStart(2, '0');
  const yyyy = date.getFullYear();
  return { mm, dd, yyyy, full: mm + "/" + dd + "/" + yyyy };
}

function buildPayload(court, part, fromDate, toDate, email) {
  return {
    hAction: "showJustice",
    hCourt: "?default('')",
    cboCourt: court,
    cboCourtPart: part,
    cboJustice: "",
    hInclude: "NO",
    txtMonthcalFromDate: fromDate.mm,
    txtDatecalFromDate: fromDate.dd,
    txtYearcalFromDate: fromDate.yyyy,
    txtHiddenDatecalFromDate: fromDate.full,
    txtMonthcalToDate: toDate.mm,
    txtDatecalToDate: toDate.dd,
    txtYearcalToDate: toDate.yyyy,
    txtHiddenDatecalToDate: toDate.full,
    cboSort: "index_no",
    rbOutputFormat: "EMAIL",
    txtAttorneyEmail: email,
    "g-recaptcha-response": "",
    "h-captcha-response": ""
  };
}

// ─── One-off: save a year's court attachments to Drive ───────────────────────

function downloadAttachmentsWithSearch() {
  const year = 2026;
  const folder = DriveApp.createFolder("Attachments" + year);
  const searchQuery = `from:no-reply@nycourts.gov has:attachment ${createSearchQuery(year)}`;
  const threads = GmailApp.search(searchQuery);

  for (const thread of threads) {
    for (const message of thread.getMessages()) {
      for (const attachment of message.getAttachments()) {
        folder.createFile(attachment);
        Logger.log(`Saved: ${attachment.getName()}`);
      }
    }
  }
}

function createSearchQuery(targetYear) {
  const timeZone = Session.getScriptTimeZone();
  const start = Utilities.formatDate(new Date(targetYear, 0, 1), timeZone, 'yyyy/MM/dd');
  const end = Utilities.formatDate(new Date(targetYear + 1, 0, 1), timeZone, 'yyyy/MM/dd');
  return `after:${start} before:${end}`;
}
