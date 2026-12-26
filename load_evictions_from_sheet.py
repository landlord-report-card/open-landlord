"""Load evictions straight from the tenant-free "public export" spreadsheet.

The GitHub Action "Load Evictions" runs this on a schedule. It:
  1. downloads the export tab through the Google Sheets API, with a read-only
     service account that can open only that one spreadsheet,
  2. refuses the file unless its columns are exactly Caseid, Petitioner, Date
     and MatchedName, so tenant columns can never reach the database,
  3. copies the current eviction table to eviction_previous (rollback copy),
  4. runs populate_evictions.py, whose checks refuse bad data. It never passes --force.

Settings come from environment variables, never from code:
    GOOGLE_SHEETS_SA_KEY     the service account's JSON key
    EVICTIONS_SHEET_ID       ID of the public export spreadsheet
    EVICTIONS_SHEET_RANGE    optional, default "Export!A:D"
    LANDLORD_DATABASE_URI    the site database

Usage:
    python load_evictions_from_sheet.py --dry-run   # download and check, change nothing
    python load_evictions_from_sheet.py             # download, check, snapshot, load

To undo the last load, copy by column name (add group_id if eviction_previous has it):
    BEGIN; DELETE FROM eviction;
    INSERT INTO eviction (id, caseid, case_date, petitioner, matched_name)
        SELECT id, caseid, case_date, petitioner, matched_name FROM eviction_previous;
    COMMIT;
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter

EXPECTED_HEADER = ["Caseid", "Petitioner", "Date", "MatchedName"]
SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
import job_errors
DEFAULT_RANGE = "Export!A:D"


def fetch_rows(sheet_id, cell_range, key_json):
    """Return the tab's rows as lists of strings, using the Sheets API with read-only scope."""
    import google.auth.transport.requests
    from google.oauth2 import service_account

    creds = service_account.Credentials.from_service_account_info(json.loads(key_json), scopes=[SHEETS_SCOPE])
    session = google.auth.transport.requests.AuthorizedSession(creds)
    url = "https://sheets.googleapis.com/v4/spreadsheets/%s/values/%s" % (sheet_id, cell_range)
    response = session.get(url, params={"valueRenderOption": "FORMATTED_VALUE", "majorDimension": "ROWS"}, timeout=120)
    if response.status_code != 200:
        # The body can echo the request but never holds sheet data or the key.
        raise RuntimeError("Sheets API returned %d: %s" % (response.status_code, response.text[:300]))
    return response.json().get("values", [])


def check_shape(rows):
    """Raise ValueError unless the rows hold exactly the four tenant-free columns."""
    if not rows:
        raise ValueError("The export tab is empty.")
    header = [str(c).strip() for c in rows[0]]
    if header != EXPECTED_HEADER:
        raise ValueError("Expected columns %s but found %s. Nothing was loaded." % (EXPECTED_HEADER, header))
    wide = sum(1 for r in rows[1:] if len(r) > len(EXPECTED_HEADER) and any(str(c).strip() for c in r[4:]))
    if wide:
        raise ValueError("%d rows have values past column D. Nothing was loaded." % wide)


def write_csv(rows, path):
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        for r in rows:
            r = [str(c) for c in r[:4]]
            writer.writerow(r + [""] * (4 - len(r)))


def name_key(name):
    return re.sub(r"[^0-9A-Za-z]", "", name or "").upper()


def easy_matches(rows, alias_names):
    """Unmatched landlords whose key equals a site alias: (cases, landlord, alias), busiest first."""
    by_key = {}
    for name in alias_names:
        by_key.setdefault(name_key(name), set()).add(name)
    counts = Counter()
    for r in rows[1:]:
        petitioner = str(r[1]).strip() if len(r) > 1 else ""
        matched = str(r[3]).strip() if len(r) > 3 else ""
        if petitioner and not matched and len(by_key.get(name_key(petitioner), ())) == 1:
            counts[petitioner] += 1
    return [(n, p, next(iter(by_key[name_key(p)]))) for p, n in counts.most_common()]


def snapshot_evictions(db):
    """Keep a copy of the current eviction table so a bad load can be undone."""
    from sqlalchemy import text
    with db.engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS eviction_previous"))
        conn.execute(text("CREATE TABLE eviction_previous AS SELECT * FROM eviction"))
        return conn.execute(text("SELECT COUNT(*) FROM eviction_previous")).scalar()


def summary(lines):
    """Print, and add to the GitHub run page when running in Actions."""
    text = "\n".join(lines)
    print(text)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("```\n%s\n```\n" % text)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="Download and check, change nothing")
    args = parser.parse_args()

    key_json = os.environ.get("GOOGLE_SHEETS_SA_KEY")
    sheet_id = os.environ.get("EVICTIONS_SHEET_ID")
    cell_range = os.environ.get("EVICTIONS_SHEET_RANGE") or DEFAULT_RANGE
    missing = [n for n, v in [("GOOGLE_SHEETS_SA_KEY", key_json), ("EVICTIONS_SHEET_ID", sheet_id),
                              ("LANDLORD_DATABASE_URI", os.environ.get("LANDLORD_DATABASE_URI"))] if not v]
    if missing:
        print("Stopped: set %s." % ", ".join(missing))
        return 1

    try:
        rows = fetch_rows(sheet_id, cell_range, key_json)
        check_shape(rows)
    except (RuntimeError, ValueError) as err:
        print("Stopped: %s" % err)
        return 1

    from app import app
    from models import db, Alias
    with app.app_context():
        alias_names = [name for (name,) in db.session.query(Alias.name).all()]
        suggestions = easy_matches(rows, alias_names)
        if suggestions:
            lines = ["Unmatched landlords whose name matches a site alias (confirm in Matches):"]
            lines += ["    %4d  %s  ->  %s" % s for s in suggestions[:15]]
            summary(lines)

        if not args.dry_run:
            summary(["Saved %d current cases to eviction_previous." % snapshot_evictions(db)])
        db.session.remove()

    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "public-export-sheet.csv")  # recorded as the load's source
    try:
        write_csv(rows, path)
        command = [sys.executable, "populate_evictions.py", "--evictions", path]
        if args.dry_run:
            command.append("--dry-run")
        here = os.path.dirname(os.path.abspath(__file__))
        result = subprocess.run(command, capture_output=True, text=True, cwd=here)
        summary([result.stdout.strip()] + ([result.stderr.strip()[-2000:]] if result.returncode else []))
        return result.returncode
    finally:
        if os.path.exists(path):
            os.remove(path)
        os.rmdir(folder)


if __name__ == "__main__":
    sys.exit(job_errors.run(main))
