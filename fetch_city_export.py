"""Download the city's full property list (Tolemi BuildingBlocks) for populate_owners.py.

Usage:
    python fetch_city_export.py                # writes data/tolemi-city-<YYYY-MM-DD>.csv
    python fetch_city_export.py --out file.csv

Source: https://albany-ny.tolemi.com, the public site's own Export > Download List as
Spreadsheet, asked for the same columns. Owner phone and email columns are dropped
before anything is saved. The file is ignored by git: it holds owners' addresses.

Nothing is saved when the list looks incomplete: fewer than MIN_OWNERS rows with an
owner, or Current Use missing.
"""
import argparse
import csv
import io
import json
import os
import re
import sys
import time
import urllib.request
from datetime import date
from urllib.parse import urlparse

API = "https://cg.tolemi.com/q"
SITE = "https://albany-ny.tolemi.com"
HEADERS = {
    "Content-Type": "application/json", "city-alias": "albany-ny", "product": "buildingBlocks",
    "Origin": SITE, "Referer": SITE + "/",
}
# Column ids from the site's own column list: filter1953 is Property Type, filter903 is Current Use.
ATTRIBUTES = ["pid", "address", "zip", "filter1953", "filter903", "identity_owner"]
EXPORT_PARAMS = {
    "limit": None, "sort": None, "order": "asc", "attributes": ATTRIBUTES, "fmt": "csv",
    "heatAttribute": "filter1953", "query": "Q0yH7mSQGr/EYTufMhfWJQ==",  # no filters: every property
    "product": "buildingBlocks",
}
REQUEST_EXPORT = "mutation requestAssetExport($params: JSON!) { requestAssetExport(params: $params) { id status } }"
CHECK_EXPORT = "query assetExport($id: ID!) { assetExport(id: $id) { status url error } }"

REQUIRED = ["Parcel ID", "Address", "Zip Code", "Property Type", "Current Use", "Owner_1", "OwnAddr_1"]
PRIVATE = re.compile(r"phone|e-?mail", re.IGNORECASE)
MIN_OWNERS = 28000
MIN_SHARE_WITH_USE = 0.90
POLL_SECONDS = 3
MAX_WAIT = 180


def ask(query, variables):
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    with urllib.request.urlopen(urllib.request.Request(API, data=body, headers=HEADERS), timeout=60) as response:
        answer = json.load(response)
    if answer.get("errors"):
        raise RuntimeError("The city site refused the request: %s" % answer["errors"][0].get("message"))
    return answer["data"]


def request_export():
    """Ask the site to build the export, wait for it, and return its text."""
    export_id = ask(REQUEST_EXPORT, {"params": EXPORT_PARAMS})["requestAssetExport"]["id"]
    deadline = time.monotonic() + MAX_WAIT
    while time.monotonic() < deadline:
        export = ask(CHECK_EXPORT, {"id": export_id})["assetExport"]
        if export["error"]:
            raise RuntimeError("The city site could not build the export: %s" % export["error"])
        if export["url"]:
            if urlparse(export["url"]).scheme != "https":
                raise RuntimeError("The export link is not https.")
            with urllib.request.urlopen(export["url"], timeout=120) as response:
                return response.read().decode("utf-8-sig")
        time.sleep(POLL_SECONDS)
    raise RuntimeError("The export was not ready after %d seconds." % MAX_WAIT)


def clean(text):
    """Return (fields, rows) without the "Filters:" lines above the header and without
    phone and email columns."""
    header = re.search(r'^"?Parcel ID"?,', text, re.MULTILINE)
    if not header:
        raise ValueError("The export has no Parcel ID column.")
    reader = csv.DictReader(io.StringIO(text[header.start():], newline=""))
    fields = [f for f in reader.fieldnames if f and not PRIVATE.search(f)]
    return fields, [{f: row.get(f) or "" for f in fields} for row in reader]


def problems(fields, rows):
    """Reasons not to save the list."""
    missing = [f for f in REQUIRED if f not in fields]
    if missing:
        return ["Missing column(s): %s. Found: %s" % (", ".join(missing), ", ".join(fields))]
    found = []
    owners = sum(1 for r in rows if r["Owner_1"].strip())
    if owners < MIN_OWNERS:
        found.append("Only %d rows have an owner; expected at least %d." % (owners, MIN_OWNERS))
    uses = sum(1 for r in rows if r["Current Use"].strip())
    if uses < MIN_SHARE_WITH_USE * len(rows):
        found.append("Only %d of %d rows have a Current Use." % (uses, len(rows)))
    return found


def save(path, fields, rows):
    with open(path + ".part", "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(path + ".part", path)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", help="Output CSV (default data/tolemi-city-<today>.csv)")
    args = parser.parse_args()
    out = args.out or "data/tolemi-city-%s.csv" % date.today().isoformat()
    try:
        fields, rows = clean(request_export())
    except (OSError, RuntimeError, ValueError) as err:
        print("Stopped: %s" % err, file=sys.stderr)
        return 1
    found = problems(fields, rows)
    if found:
        print("Stopped, nothing saved: %s" % " ".join(found), file=sys.stderr)
        return 1
    save(out, fields, rows)
    print("Wrote %d parcels, %d with an owner, to %s" % (
        len(rows), sum(1 for r in rows if r["Owner_1"].strip()), out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
