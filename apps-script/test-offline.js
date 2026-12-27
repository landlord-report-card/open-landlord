const fs = require('fs'), vm = require('vm'), assert = require('assert');
const src = fs.readFileSync(process.argv[2], 'utf8');

// A tab as a grid of rows; getRange(row, col, rows, cols) is 1-based like Apps Script.
function gridSheet(grid) {
  const cell = (r, c) => ((grid[r - 1] || [])[c - 1] ?? '');
  const put = (r, c, v) => { while (grid.length < r) grid.push(Array(10).fill('')); grid[r - 1][c - 1] = v; };
  const range = (r, c, nr, nc) => ({
    getValues: () => Array.from({ length: nr }, (_, i) => Array.from({ length: nc }, (_, j) => cell(r + i, c + j))),
    setValues: vals => vals.forEach((row, i) => row.forEach((v, j) => put(r + i, c + j, v))),
    getFormulasR1C1: () => Array.from({ length: nr }, () => Array(nc).fill('')),
    setFormulasR1C1: vals => vals.forEach((row, i) => row.forEach((v, j) => put(r + i, c + j, v))),
  });
  return { getLastRow: () => grid.length, getRange: (a, c, nr = 1, nc = 1) => typeof a === 'string'
    ? range(1, 1, Math.max(grid.length, 1), 1) // only "A:A" is used
    : range(a, c, nr, nc) };
}

// Same result as Utilities.parseCsv for the files used here.
function parseCsv(text) {
  const rows = [[]]; let cell = '', quoted = false;
  const endCell = () => { rows[rows.length - 1].push(cell); cell = ''; };
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted) { if (ch !== '"') cell += ch; else if (text[i + 1] === '"') { cell += '"'; i++; } else quoted = false; }
    else if (ch === '"') quoted = true;
    else if (ch === ',') endCell();
    else if (ch === '\n') { endCell(); rows.push([]); }
    else if (ch !== '\r') cell += ch;
  }
  if (cell || rows[rows.length - 1].length) endCell(); else rows.pop();
  return rows;
}

// Court emails are dated before the current week unless a test says otherwise.
const LONG_AGO = -60 * 864e5;
const realFormat = (d, tz, pattern) => pattern === 'yyyy-MM-dd' ? d.toLocaleDateString('en-CA', { timeZone: tz }) : 'Dec 8';

function makeEnv(threadsSpec, opts = {}) {
  const sheetRows = [['LT-000001-26']]; // pre-existing
  // Matches: header, one existing landlord. Columns A-J.
  const matches = [['Match key', 'Landlord name', 'Confirmed owner', 'Status', 'Cases past year', 'Cases since 2023', 'Leads', 'Source', 'Reviewer', 'Notes'],
                   ['OLDCASELLC', 'Old Case LLC', 'OLD CASE LLC', 'Confirmed', '', '', '', '', '', '']];
  const props = {}; const labels = {}; const sent = []; const logs = [];
  let now = 0;
  const texts = {}; // blob name -> text
  const mkAtt = (a) => ({ getSize: () => 2048000, getName: () => a.name, getContentType: () => a.type,
    copyBlob: () => { const b = { getName: () => a.name, text: a.text,
    getBytes: () => [...Buffer.from(a.raw ?? '%PDF-1.4 binary')].map(x => x > 127 ? x - 256 : x),
    getDataAsString: () => a.raw, setContentType: () => b }; return b; } });
  const threads = threadsSpec.map((t, ti) => ({
    id: 'T' + ti, inInbox: true, labels: new Set(),
    msgs: t.map((m, mi) => ({ id: `M${ti}_${mi}`, subject: 'Calendar', atts: m.map(mkAtt) })),
  }));
  threads.forEach(t => {
    t.getId = () => t.id; t.addLabel = l => t.labels.add(l.name); t.removeLabel = l => t.labels.delete(l.name);
    t.moveToArchive = () => { t.inInbox = false; };
    t.getMessages = () => t.msgs.map(m => ({ getId: () => m.id, getSubject: () => m.subject,
      getDate: () => m.date || new Date(LONG_AGO), getAttachments: () => m.atts }));
  });
  const ctx = {
    Logger: { log: x => logs.push(String(x)) },
    LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock() {} }) },
    PropertiesService: { getScriptProperties: () => ({ getProperty: k => props[k] ?? null,
      setProperty: (k, v) => { props[k] = v; }, deleteProperty: k => { delete props[k]; } }) },
    GmailApp: {
      search: () => threads.filter(t => t.inInbox),
      getUserLabelByName: n => labels[n] ? { name: n, getThreads: () => threads.filter(t => t.labels.has(n)) } : null,
      createLabel: n => (labels[n] = true, { name: n }),
    },
    Utilities: { sleep: ms => { now += ms; }, formatDate: realFormat, parseCsv },
    Session: { getEffectiveUser: () => ({ getEmail: () => 'owner@example.test' }), getScriptTimeZone: () => 'America/New_York' },
    MailApp: { sendEmail: m => sent.push(m) },
    SpreadsheetApp: { getActiveSpreadsheet: () => ({ getSheetByName: name =>
      name === 'Log' ? { appendRow: r => sheetRows.push(r), getRange: () => ({ getValues: () => sheetRows.map(r => [r[0]]) }) }
      : name === 'Matches' ? gridSheet(matches) : null }), flush() {} },
    Drive: { Files: { create: (r, blob) => ({ id: blob.text }), remove() {} } },
    DocumentApp: { openById: id => ({ getBody: () => ({ getText: () => { now += opts.ocrMs || 0; return id; } }) }) },
    MimeType: { GOOGLE_DOCS: 'gdoc' },
    Date: class extends Date { static now() { return now; } },
  };
  vm.createContext(ctx); vm.runInContext(src, ctx);
  return { ctx, threads, sheetRows, matches, props, sent, logs };
}

const good1 = `Monday December 7, 2026\nLT-000101-26/AL - Acme Properties LLC vs. TENANT ONE\nPlaintiff Attorney - Smith Law\nCV-000200-26/AL - Bank vs. Someone\nLT-000001-26/AL - Old Case LLC vs. TENANT OLD`;
const good2 = `Tuesday December 8, 2026\nLT-000102-26/AL - Beta Realty vs. TENANT TWO\nDefendant Attorney - Legal Aid`;
const broken = `Calendar\nSome new layout 12/08/2026 LT-000103-26 Gamma vs TENANT THREE`;
const pdf = (name, text) => ({ name, type: 'application/pdf', text });

// 1. Every attachment read; non-PDF ignored; good thread archived
let e = makeEnv([[[pdf('a.pdf', good1), { name: 'logo.png', type: 'image/png', text: 'x' }, pdf('b.pdf', good2)]]]);
e.ctx.getBlobs();
assert.deepStrictEqual(e.sheetRows.map(r => r[0]), ['LT-000001-26', 'LT-000101-26', 'LT-000102-26']);
assert.strictEqual(e.sheetRows[1][3], 'Monday December 7, 2026');
assert.strictEqual(e.sheetRows[1][4], 'Smith Law');
assert.strictEqual(e.sheetRows[2][5], 'Legal Aid');
assert.strictEqual(e.threads[0].inInbox, false);
assert.ok(e.threads[0].labels.has('court-pdf-logged'));
assert.strictEqual(e.sent.length, 0);
assert.ok(!e.logs.join('\n').includes('TENANT'), 'tenant names in logs');
console.log('1 ok: all PDFs read, archived, no tenant names in logs');

// 2. Zero-case PDF: good PDF still logged, thread kept + labelled, one alert, no tenant names
e = makeEnv([[[pdf('a.pdf', good1), pdf('broken.pdf', broken)]], [[pdf('c.pdf', good2)]]]);
e.ctx.getBlobs();
assert.ok(e.sheetRows.some(r => r[0] === 'LT-000101-26'));
assert.strictEqual(e.threads[0].inInbox, true);
assert.ok(e.threads[0].labels.has('court-pdf-needs-attention'));
assert.strictEqual(e.threads[1].inInbox, false);
assert.strictEqual(e.sent.length, 1);
assert.strictEqual(e.sent[0].to, 'owner@example.test');
assert.ok(e.sent[0].body.includes('broken.pdf') && e.sent[0].body.includes('layout may have changed'));
assert.ok(!e.sent[0].body.includes('TENANT') && !e.sent[0].subject.includes('TENANT'));
console.log('2 ok: zero-case PDF alerts once, stays in inbox:\n' + e.sent[0].body);
// 2b. Next run: no repeat alert, thread still in inbox
e.ctx.getBlobs();
assert.strictEqual(e.sent.length, 1); assert.strictEqual(e.threads[0].inInbox, true);
console.log('2b ok: no repeat alert');
// 2c. retryFailed then run again -> alerts again (still broken)
e.ctx.retryFailed(); e.ctx.getBlobs();
assert.strictEqual(e.sent.length, 2);
console.log('2c ok: retryFailed re-tries');

// 3. Empty OCR text and OCR error both alert
e = makeEnv([[[pdf('empty.pdf', '')]]]);
e.ctx.Drive.Files.create = (r, b) => { if (!b.text) throw new Error('Drive exploded'); return { id: b.text }; };
e.ctx.getBlobs();
assert.ok(e.sent[0].body.includes('Drive exploded')); assert.strictEqual(e.threads[0].inInbox, true);
console.log('3 ok: OCR error alerts');

// 4. Only non-LT cases -> alert mentions other case lines
e = makeEnv([[[pdf('cv.pdf', 'Monday December 7, 2026\nCV-000200-26/AL - Bank vs. Someone')]]]);
e.ctx.getBlobs();
assert.ok(e.sent[0].body.includes('no LT cases found (1 other'));
console.log('4 ok: civil-only calendar flagged');

// 5. Out of time: stops, unfinished thread stays in inbox, no alert, next run finishes (dedupe)
e = makeEnv([[[pdf('a.pdf', good1), pdf('b.pdf', good2)]]], { ocrMs: 300 * 1000 });
e.ctx.getBlobs();
assert.strictEqual(e.threads[0].inInbox, true); assert.strictEqual(e.sent.length, 0);
const n = e.sheetRows.length;
// re-run with fast OCR
e.ctx.DocumentApp.openById = id => ({ getBody: () => ({ getText: () => id }) });
e.ctx.getBlobs();
assert.deepStrictEqual(e.sheetRows.map(r => r[0]).sort(), ['LT-000001-26', 'LT-000101-26', 'LT-000102-26']);
assert.strictEqual(e.threads[0].inInbox, false);
console.log('5 ok: time budget respected, no duplicates on resume');

// 6. ALERT_EMAILS property used
e = makeEnv([[[pdf('broken.pdf', broken)]]]); e.props.ALERT_EMAILS = 'a@example.test,b@example.test';
e.ctx.getBlobs(); assert.strictEqual(e.sent[0].to, 'a@example.test,b@example.test');
console.log('6 ok: ALERT_EMAILS property');
// 7. Drive rate limit: no alert, not marked failed, retried next run
e = makeEnv([[[pdf('a.pdf', good1)]], [[pdf('b.pdf', good2)]]]);
let busy = true;
e.ctx.Drive.Files.create = (r, b) => { if (busy) throw new Error('User rate limit exceeded'); return { id: b.text }; };
e.ctx.getBlobs();
assert.strictEqual(e.sent.length, 0); assert.strictEqual(e.threads[0].inInbox, true); assert.strictEqual(e.threads[1].inInbox, true);
assert.ok(!e.threads[0].labels.has('court-pdf-needs-attention'));
busy = false; e.ctx.getBlobs();
assert.strictEqual(e.threads[0].inInbox, false); assert.strictEqual(e.threads[1].inInbox, false); assert.strictEqual(e.sent.length, 0);
console.log('7 ok: rate limit retried next run without alert');

// 8. Drive keeps failing on one email -> alert after 3 runs, then no more alerts
e = makeEnv([[[pdf('big.pdf', good1)]]]);
e.ctx.Drive.Files.create = () => { throw new Error('API call to drive.files.create failed with error: Internal Error'); };
e.ctx.getBlobs(); e.ctx.getBlobs(); assert.strictEqual(e.sent.length, 0);
e.ctx.getBlobs(); assert.strictEqual(e.sent.length, 1);
assert.ok(e.sent[0].body.includes('big.pdf (2000 KB)') && e.sent[0].body.includes('3 runs in a row'));
assert.ok(e.threads[0].labels.has('court-pdf-needs-attention'));
e.ctx.getBlobs(); assert.strictEqual(e.sent.length, 1);
console.log('8 ok: persistent Drive failure alerts after 3 runs');

// 9. Mislabelled attachment: real PDF bytes labelled text/plain -> OCR; plain text -> read directly, no Drive
e = makeEnv([[[{ name: 'CourtCalendar.pdf', type: 'text/plain', text: good1 }, { name: 'x.pdf', type: 'text/plain', raw: good2 }]]]);
let ocrCalls = 0; const orig = e.ctx.Drive.Files.create; e.ctx.Drive.Files.create = (r, b) => { ocrCalls++; return orig(r, b); };
e.ctx.getBlobs();
assert.deepStrictEqual(e.sheetRows.map(r => r[0]), ['LT-000001-26', 'LT-000101-26', 'LT-000102-26']);
assert.strictEqual(ocrCalls, 1); assert.strictEqual(e.sent.length, 0);
console.log('9 ok: text/plain-labelled PDF and plain-text attachments both handled');

// 10. New landlords go to Matches once, as Needs review, with no owner filled and no tenant names
e = makeEnv([[[pdf('a.pdf', good1 + '\nLT-000104-26/AL - ACME PROPERTIES, LLC vs. TENANT FOUR'), pdf('b.pdf', good2)]]]);
e.ctx.getBlobs();
assert.deepStrictEqual(e.matches.slice(2).map(r => r.slice(0, 4)), [
  ['ACMEPROPERTIESLLC', 'Acme Properties LLC', '', 'Needs review'],
  ['BETAREALTY', 'Beta Realty', '', 'Needs review'],
]);
assert.ok(e.matches[2][7].startsWith('Court script'));
assert.strictEqual(e.matches.length, 4, 'existing key OLDCASELLC not re-added, ACME added once');
assert.ok(!JSON.stringify(e.matches).includes('TENANT'));
assert.strictEqual(e.props.NEW_CASES_SINCE_DIGEST, '3');
assert.ok(Number(e.props.LAST_NEW_CASE_AT) > 0 || e.props.LAST_NEW_CASE_AT === '0');
assert.strictEqual(e.sent.length, 0);
console.log('10 ok: new landlords added to Matches as Needs review');

// 11. Missing Matches tab: cases still logged and archived, one alert about Matches
e = makeEnv([[[pdf('a.pdf', good1)]]]);
const book = e.ctx.SpreadsheetApp.getActiveSpreadsheet();
const getSheet = book.getSheetByName;
e.ctx.SpreadsheetApp.getActiveSpreadsheet = () => ({ getSheetByName: n => n === 'Matches' ? null : getSheet(n) });
e.ctx.getBlobs();
assert.ok(e.sheetRows.some(r => r[0] === 'LT-000101-26'));
assert.strictEqual(e.threads[0].inInbox, false);
assert.strictEqual(e.sent.length, 1);
assert.ok(e.sent[0].body.includes('Could not add new landlords to Matches'));
console.log('11 ok: a Matches failure alerts but does not block logging');

// 12. Watchdog: fresh data sends nothing; stale evictions, a down site, or 15 quiet days alert
const siteStatus = (ageDays) => ({ getResponseCode: () => 200, getContentText: () => JSON.stringify({ datasets: {
  evictions: { loaded_at: new Date(Date.now() - ageDays * 864e5).toISOString(), row_count: 10045 } } }) });
e = makeEnv([]); e.ctx.Date = Date; // real clock for the date maths below
e.ctx.UrlFetchApp = { fetch: () => siteStatus(1) };
e.ctx.checkDataFreshness();
assert.strictEqual(e.sent.length, 0); assert.ok(e.props.LAST_NEW_CASE_AT);
e.ctx.UrlFetchApp = { fetch: () => siteStatus(5) };
e.props.LAST_NEW_CASE_AT = String(Date.now() - 15 * 864e5);
e.ctx.checkDataFreshness();
assert.strictEqual(e.sent.length, 1);
assert.ok(e.sent[0].body.includes('Evictions were last loaded 5 days ago'));
assert.ok(e.sent[0].body.includes('No new court case has been logged in 15 days'));
e.ctx.UrlFetchApp = { fetch: () => ({ getResponseCode: () => 503 }) };
e.props.LAST_NEW_CASE_AT = String(Date.now());
e.ctx.checkDataFreshness();
assert.ok(e.sent[1].body.includes('HTTP 503'));
console.log('12 ok: watchdog alerts only when stale');

// 13. Weekly email: reminder values and digest, from Export Log and Matches only
e = makeEnv([]); e.ctx.Date = Date;
e.props.CALENDAR_REQUEST_EMAIL = 'cal@example.test'; e.props.REMINDER_EMAILS = 'r@example.test';
e.props.NEW_CASES_SINCE_DIGEST = '7';
e.matches.push(['XLLC', 'X LLC', '', 'Needs review'], ['YLLC', 'Y LLC', '', 'Needs review']);
const recent = 'Monday ' + new Date(Date.now() - 30 * 864e5).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' });
const exportLog = [['Caseid', 'Petitioner', 'Date', 'MatchedName'],
  ['LT-1', 'Busy LLC', recent, ''], ['LT-2', 'Busy LLC', new Date(Date.now() - 864e5), ''],
  ['LT-3', 'Quiet LLC', recent, ''], ['LT-4', 'Matched LLC', recent, 'MATCHED LLC'],
  ['LT-5', 'Old LLC', '4/19/2020', '']];
const book2 = e.ctx.SpreadsheetApp.getActiveSpreadsheet();
e.ctx.SpreadsheetApp.getActiveSpreadsheet = () => ({ getSheetByName: n => n === 'Export Log'
  ? { getRange: () => ({ getValues: () => exportLog.slice(1) }) }
  : n === 'Matches' ? { getRange: () => ({ getValues: () => e.matches.slice(1).map(r => [r[3]]) }) } : book2.getSheetByName(n) });
e.ctx.UrlFetchApp = { fetch: () => siteStatus(1) };
e.ctx.weeklyEmail();
const w = e.sent[0];
assert.strictEqual(w.to, 'r@example.test');
assert.ok(w.body.includes('LCCalendarSearch') && w.body.includes('cal@example.test'));
assert.ok(w.body.includes('New cases logged since the last digest: 7'));
assert.ok(w.body.includes('"Needs review": 2'));
assert.ok(/2  Busy LLC/.test(w.body) && w.body.includes('Quiet LLC'));
assert.ok(!w.body.includes('Old LLC') && !w.body.includes('Matched LLC'));
assert.strictEqual(e.props.NEW_CASES_SINCE_DIGEST, '0');
console.log('13 ok: weekly email\n' + w.body);

// 14. installTriggers replaces its own triggers and leaves getBlobs alone
e = makeEnv([]);
let triggers = [{ h: 'getBlobs' }, { h: 'weeklyEmail' }];
const builder = h => { let day; const b = { timeBased: () => b, everyDays: () => b, atHour: () => b,
  onWeekDay: d => { day = d; return b; }, create: () => triggers.push({ h, day }) }; return b; };
e.ctx.ScriptApp = { getProjectTriggers: () => triggers.map(t => ({ getHandlerFunction: () => t.h, t })),
  deleteTrigger: x => { triggers = triggers.filter(t => t !== x.t); }, newTrigger: builder, WeekDay: { MONDAY: 'MONDAY', FRIDAY: 'FRIDAY' } };
e.ctx.installTriggers();
assert.deepStrictEqual(triggers.map(t => t.h).sort(), ['checkDataFreshness', 'getBlobs', 'remindIfCalendarsMissing', 'weeklyEmail']);
assert.strictEqual(triggers.find(t => t.h === 'weeklyEmail').day, 'FRIDAY');
console.log('14 ok: installTriggers is idempotent, weekly email on Fridays');

// ─── This week's calendars: confirmation and reminders ───
// A clock the test can move. Times are Albany time (UTC-5 in winter).
function atTime(env, iso) {
  const t = new Date(iso + '-05:00').getTime();
  env.ctx.Date = class extends Date { constructor(...a) { if (a.length) super(...a); else super(t); } static now() { return t; } };
}
const mail = (date, ...atts) => Object.assign(atts, { date: new Date(date + '-05:00') });
const cvOnly = 'Monday December 28, 2026\nCV-000200-26/AL - Bank vs. Someone';
// Runs the Friday email with its digest parts stubbed, and drops it from the sent list.
function friday(env, iso) {
  atTime(env, iso);
  env.ctx.matchDigest_ = () => ({ topUnmatched: [], needsReview: 0 });
  env.ctx.fetchSiteStatus_ = () => ({ datasets: {} });
  env.ctx.weeklyEmail();
  return env.sent.pop();
}
const deliver = (env, m) => { const t = env.threads[0]; t.msgs.push({ id: 'N' + t.msgs.length, subject: 'Calendar', date: m.date,
  atts: makeEnv([[m]]).threads[0].msgs[0].atts }); t.inInbox = true; };

// 15. Nobody requests: Friday asks, then one reminder each morning through Thursday, none on Friday
e = makeEnv([[]]); e.props.REMINDER_EMAILS = 'team@example.test';
const ask = friday(e, '2026-12-25T08:20:00');
assert.ok(ask.body.includes('From:         12/18/2026') && ask.body.includes('To:           01/08/2027'));
e.ctx.remindIfCalendarsMissing(); assert.strictEqual(e.sent.length, 0, 'no reminder on Friday itself');
for (const d of ['12-26', '12-27', '12-28', '12-29', '12-30', '12-31']) { atTime(e, `2026-${d}T08:20:00`); e.ctx.remindIfCalendarsMissing(); }
assert.strictEqual(e.sent.length, 6);
assert.ok(e.sent.every(m => m.to === 'team@example.test' && m.body.includes('From:         12/18/2026')));
atTime(e, '2027-01-01T08:20:00'); e.ctx.remindIfCalendarsMissing(); assert.strictEqual(e.sent.length, 6);
console.log('15 ok: daily reminders Saturday to Thursday\nSubject: ' + e.sent[0].subject + '\n' + e.sent[0].body);

// 16. Both calendars in on Friday: one confirmation, no reminders, asked again the next Friday
e = makeEnv([[]]); e.props.REMINDER_EMAILS = 'team@example.test'; friday(e, '2026-12-25T08:20:00');
deliver(e, mail('2026-12-25T10:00:00', pdf('CourtCalendar.pdf', good1)));
deliver(e, mail('2026-12-25T10:01:00', pdf('CourtCalendar.pdf', good2)));
atTime(e, '2026-12-25T16:24:00'); e.ctx.getBlobs();
assert.strictEqual(e.sent.length, 1);
assert.strictEqual(e.sent[0].to, 'team@example.test');
assert.ok(e.sent[0].subject.includes('(2 new)') && /cases listed: 3/.test(e.sent[0].body));
assert.ok(!JSON.stringify([e.sent, e.props]).includes('TENANT'));
e.ctx.getBlobs(); atTime(e, '2026-12-26T08:20:00'); e.ctx.remindIfCalendarsMissing();
assert.strictEqual(e.sent.length, 1);
friday(e, '2027-01-01T08:20:00'); atTime(e, '2027-01-02T08:20:00'); e.ctx.remindIfCalendarsMissing();
assert.strictEqual(e.sent.length, 2); assert.ok(e.sent[1].subject.startsWith('Reminder'));
console.log('16 ok: one confirmation, then quiet until next week\nSubject: ' + e.sent[0].subject + '\n' + e.sent[0].body);

// 17. One of two, or the same one twice, still reminds. The missing one then completes the week.
e = makeEnv([[]]); friday(e, '2026-12-25T08:20:00');
deliver(e, mail('2026-12-25T10:00:00', pdf('CourtCalendar.pdf', good1)));
deliver(e, mail('2026-12-25T10:05:00', pdf('CourtCalendar.pdf', good1)));
atTime(e, '2026-12-26T08:20:00'); e.ctx.remindIfCalendarsMissing();
assert.strictEqual(e.sent.length, 1); assert.ok(e.sent[0].subject.includes('1 of 2'));
deliver(e, mail('2026-12-27T07:00:00', pdf('CourtCalendar.pdf', good2)));
atTime(e, '2026-12-27T08:20:00'); e.ctx.remindIfCalendarsMissing(); // reads the inbox first
assert.strictEqual(e.sent.length, 2); assert.ok(e.sent[1].subject.includes("evictions are in (2 new)"));
console.log('17 ok: a partial week keeps reminding, and new mail is read before reminding');

// 18. No new cases, and a calendar with no evictions on it, still finish the week
e = makeEnv([[]]); friday(e, '2026-12-25T08:20:00'); e.sheetRows.push(['LT-000102-26']);
deliver(e, mail('2026-12-25T10:00:00', pdf('a.pdf', good2)));
deliver(e, mail('2026-12-25T10:01:00', pdf('b.pdf', cvOnly)));
atTime(e, '2026-12-25T16:24:00'); e.ctx.getBlobs();
assert.ok(e.sent.some(m => m.subject.includes('no new evictions')));
const before = e.sent.length; atTime(e, '2026-12-26T08:20:00'); e.ctx.remindIfCalendarsMissing();
assert.strictEqual(e.sent.length, before);
console.log('18 ok: a week with nothing new still counts as done');

// 19. An unreadable calendar doesn't count, and the reminder says so. Fixing it completes the week.
e = makeEnv([[]]); friday(e, '2026-12-25T08:20:00');
deliver(e, mail('2026-12-25T10:00:00', pdf('a.pdf', good1)));
deliver(e, mail('2026-12-25T10:01:00', pdf('b.pdf', broken)));
atTime(e, '2026-12-26T08:20:00'); e.ctx.remindIfCalendarsMissing();
assert.deepStrictEqual(e.sent.map(m => /need attention|1 of 2/.exec(m.subject)[0]), ['need attention', '1 of 2']);
assert.ok(e.sent[1].body.includes('1 court email(s) did arrive'));
assert.ok(e.props.THIS_WEEKS_CALENDARS.includes('"unreadable":["N1"]'));
e.ctx.DocumentApp.openById = id => ({ getBody: () => ({ getText: () => id === broken ? good2 : id }) });
e.ctx.retryFailed(); e.ctx.getBlobs();
assert.ok(e.sent[2].subject.includes('evictions are in (2 new)'));
assert.ok(e.props.THIS_WEEKS_CALENDARS.includes('"unreadable":[]'));
// A bad PDF followed by a good one in the same email is still reported
e = makeEnv([[]]); friday(e, '2026-12-25T08:20:00');
deliver(e, mail('2026-12-25T10:00:00', pdf('b.pdf', broken), pdf('a.pdf', good1)));
atTime(e, '2026-12-26T08:20:00'); e.ctx.remindIfCalendarsMissing();
assert.ok(e.sent[1].body.includes('1 court email(s) did arrive'));
console.log('19 ok: unreadable calendars keep the reminders on until fixed');

// 20. Last week's email doesn't count, a midweek install or test run starts no reminders, and a week can be skipped
e = makeEnv([[]]); friday(e, '2026-12-25T08:20:00');
deliver(e, mail('2026-12-24T23:30:00', pdf('a.pdf', good1), pdf('b.pdf', good2)));
atTime(e, '2026-12-26T08:20:00'); e.ctx.remindIfCalendarsMissing();
assert.strictEqual(e.sent.length, 1); assert.ok(e.sent[0].subject.startsWith('Reminder'));
e.ctx.stopRemindersThisWeek(); atTime(e, '2026-12-27T08:20:00'); e.ctx.remindIfCalendarsMissing();
assert.strictEqual(e.sent.length, 1);
e = makeEnv([[]]); friday(e, '2026-12-26T12:00:00'); atTime(e, '2026-12-27T08:20:00'); e.ctx.remindIfCalendarsMissing();
assert.strictEqual(e.sent.length, 0);
console.log('20 ok: week boundary, midweek install and skipping a week');

// 21. Importing matches: preview writes nothing, import changes only owner and status, a second import does nothing
e = makeEnv([]);
e.matches.push(['ACMELLC', 'Acme LLC', '', 'Needs review', 3, 9, 'a lead', 'Court script', 'DR', 'note'],
  ['BETAREALTY', 'Beta Realty', 'Wrong Owner', 'Confirmed', 1, 1, '', '', '', ''],
  ['ACMELLC', 'ACME, LLC', '', 'Needs review', 1, 1, '', '', '', '']);
const plain = x => JSON.parse(JSON.stringify(x));
const start21 = plain(e.matches);
const csv21 = '\uFEFFMatch key,Landlord name,Confirmed owner,Status,Why\r\n' +
  'ACMELLC,Acme LLC,"Acme Holdings, LLC",Confirmed,"Same ""Acme"""\r\n' +
  'BETAREALTY,Beta Realty,Right Owner,Confirmed,\r\nOLDCASELLC,Old Case LLC,OLD CASE LLC,Confirmed,\r\nNOTTHERE,Not There,Someone,Confirmed,\r\n';
const preview = plain(e.ctx.previewMatchImport(csv21));
assert.deepStrictEqual(e.matches, start21, 'preview must not write');
assert.deepStrictEqual(preview.changes.map(c => [c.row, c.oldOwner, c.newOwner]),
  [[3, '', 'Acme Holdings, LLC'], [5, '', 'Acme Holdings, LLC'], [4, 'Wrong Owner', 'Right Owner']]);
assert.deepStrictEqual([preview.same, preview.missing], [['Old Case LLC'], ['Not There']]);
assert.deepStrictEqual(plain(e.ctx.applyMatchImport(csv21)), preview);
const want21 = plain(start21);
for (const [i, owner] of [[2, 'Acme Holdings, LLC'], [3, 'Right Owner'], [4, 'Acme Holdings, LLC']]) { want21[i][2] = owner; want21[i][3] = 'Confirmed'; }
assert.deepStrictEqual(e.matches, want21);
assert.strictEqual(e.ctx.applyMatchImport(csv21).changes.length, 0);
assert.deepStrictEqual(e.matches, want21);
console.log('21 ok: match import updates owner and status only, and can be repeated');

// 22. A file that can't be trusted is refused whole
const head22 = 'Match key,Landlord name,Confirmed owner,Status\n';
for (const [bad, message] of [
  ['Name,Owner\nx,y\n', /no "Match key" column/], ['', /no "Match key" column/], [head22, /no matches in it/],
  [head22 + 'ACMELLC,Acme LLC,Right,Confirmed\nBETAREALTY,Beta,,Confirmed\n', /Entry 2 .*missing/],
  [head22 + 'ACMELLC,Acme LLC,One,Confirmed\nACMELLC,Acme LLC,Two,Confirmed\n', /twice/],
  [head22 + 'ACMELLC,Acme LLC,=1+1,Confirmed\n', /formula/],
]) assert.throws(() => e.ctx.applyMatchImport(bad), message);
assert.deepStrictEqual(e.matches, want21);
e.ctx.LockService.getScriptLock = () => ({ tryLock: () => false });
assert.throws(() => e.ctx.applyMatchImport(csv21), /reading court emails/);
console.log('22 ok: bad files and a busy script change nothing');

// 23. The menu opens the import box
const menuFunctions = []; let box;
e.ctx.HtmlService = { createHtmlOutput: html => { box = html; const o = { setWidth: () => o, setHeight: () => o }; return o; } };
e.ctx.SpreadsheetApp.getUi = () => {
  const m = { addItem: (label, fn) => { menuFunctions.push(fn); return m; }, addToUi() {} };
  return { createMenu: () => m, showModalDialog() {} };
};
e.ctx.onOpen(); e.ctx[menuFunctions[0]]();
assert.ok(box.includes('previewMatchImport') && box.includes('applyMatchImport'));
console.log('23 ok: menu item opens the import box');
