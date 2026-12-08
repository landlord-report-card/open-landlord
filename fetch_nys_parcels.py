"""Download City of Albany tax parcels and owners from the NYS public parcel service.

Usage:
    python fetch_nys_parcels.py                # writes data/nys_parcels_albany_city_<ROLL_YR>.csv
    python fetch_nys_parcels.py --out file.csv

Source: NYS ITS Geospatial Services, NYS Tax Parcels Public (assessment roll data
from ORPTS, published for counties that allow it; Albany County does).
City of Albany is SWIS 010100.
"""
import argparse
import csv
import sys
import json
import time
import urllib.parse
import urllib.request

SERVICE = "https://nysgeohub.ny.gov/arcgis/rest/services/Parcels/NYS_Tax_Parcels_Public/FeatureServer/1/query"
WHERE = "SWIS='010100'"
FIELDS = [
    "PRINT_KEY", "SBL", "SWIS", "MUNI_NAME", "COUNTY_NAME", "PARCEL_ADDR", "LOC_ST_NBR", "LOC_STREET",
    "LOC_UNIT", "LOC_ZIP", "PRIMARY_OWNER", "ADD_OWNER", "MAIL_ADDR", "PO_BOX", "MAIL_CITY", "MAIL_STATE",
    "MAIL_ZIP", "PROP_CLASS", "ROLL_SECTION", "ROLL_YR", "OWNER_TYPE", "OBJECTID",
]
PAGE = 1000


def get(params, tries=4):
    for attempt in range(tries):
        try:
            url = SERVICE + "?" + urllib.parse.urlencode(params)
            with urllib.request.urlopen(url, timeout=120) as response:
                data = json.load(response)
            if "error" in data:
                raise RuntimeError(data["error"])
            return data
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(5 * (attempt + 1))


def fetch():
    total = get({"where": WHERE, "returnCountOnly": "true", "f": "json"})["count"]
    rows = []
    offset = 0
    while offset < total:
        data = get({
            "where": WHERE,
            "outFields": ",".join(FIELDS),
            "orderByFields": "OBJECTID",
            "resultOffset": offset,
            "resultRecordCount": PAGE,
            "returnGeometry": "false",
            "returnCentroid": "true",
            "outSR": 4326,
            "f": "json",
        })
        features = data.get("features", [])
        if not features:
            break
        for feature in features:
            row = {k: feature["attributes"].get(k) for k in FIELDS}
            centroid = feature.get("centroid") or {}
            row["LATITUDE"] = round(centroid["y"], 7) if centroid.get("y") is not None else None
            row["LONGITUDE"] = round(centroid["x"], 7) if centroid.get("x") is not None else None
            rows.append(row)
        offset += len(features)
        print("Fetched %d of %d" % (offset, total), file=sys.stderr)
    return rows, total


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", help="Output CSV (default data/nys_parcels_albany_city_<ROLL_YR>.csv)")
    args = parser.parse_args()

    rows, total = fetch()
    if len(rows) != total:
        print("Stopped: got %d rows but the service reports %d." % (len(rows), total), file=sys.stderr)
        return 1
    years = sorted({r["ROLL_YR"] for r in rows if r["ROLL_YR"]})
    out = args.out or "data/nys_parcels_albany_city_%s.csv" % (years[-1] if years else "unknown")
    rows.sort(key=lambda r: (r["PRINT_KEY"] or "", r["OBJECTID"]))
    with open(out, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=[f for f in FIELDS if f != "OBJECTID"] + ["LATITUDE", "LONGITUDE"],
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print("Wrote %d parcels (roll years %s) to %s" % (len(rows), ", ".join(map(str, years)), out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
