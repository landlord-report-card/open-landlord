"""Refresh owners, properties and aliases from the city's Tolemi property export.

Usage:
    python populate_owners.py --parcels data/tolemi-city-2026-12-08.csv            # dry run: report only
    python populate_owners.py --parcels data/tolemi-city-2026-12-08.csv --apply    # check, then write

--parcels takes either the city's Tolemi "Download List as Spreadsheet" export
(Parcel ID, Address, Zip Code, Current Use, Owner_1, OwnAddr_1, ...) or the NYS
parcel file from fetch_nys_parcels.py. Everything happens in one transaction: the
dry run makes the changes, measures them, and rolls back.

What it does
- Keeps residential parcels only (RESIDENTIAL_USES); vacant land, parking, offices,
  government, religious and other non-residential parcels are left out.
  --keep-rop-parcels also keeps any parcel that has had an ROP case (off by default).
- Each parcel's first owner is the owner. "Last, First" names become "First Last".
- Owners are matched by key: capitals, letters and digits only. An owner whose key
  matches an existing alias joins that alias's landlord group, under the site's
  spelling. Otherwise the group comes from the 2023 groupings file by key, otherwise
  it is the sha256 of the cleaned name, as in populate_db.py, so IDs stay stable.
- Existing aliases and landlords are never changed or deleted, so court cases keep
  linking to the landlord that filed them, even after a sale.
- --former-owners adds the owner names from an older roll (the NYS file) as extra
  aliases, without moving any parcels, so former owners' court cases can link.
- A court spelling (eviction matched_name) that links to no alias but has the same
  key as an owner name is added as an alias of that owner, so the case links now.
- Different spellings (other than punctuation and case), co-owners and reversed
  names are never merged; they go to review CSVs for a person to check.
- One property row per kept parcel. A parcel already on the site keeps its property
  id, so /api/properties/<id> links keep working. Other parcels are removed
  (listed in removed-parcels.csv).

The write stops when the new file has fewer than 90% of the current parcels or more
than 2% of its rows lack an owner or parcel ID, unless --force.
"""
import argparse
import csv
import io
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from urllib.parse import urlparse

import usaddress
from sqlalchemy import Integer, MetaData, Table, bindparam, delete, func, insert, select, text, update

import constants
import utils
from app import app
from models import db, Alias, CodeCase, DataLoad, Eviction

MIN_SHARE_OF_EXISTING = 0.90
MAX_MISSING_SHARE = 0.02
NAME_MAX = 80
SINCE_2023 = datetime(2023, 1, 1)

# Current Use values kept: homes, apartments, and small mixed-use buildings that can hold apartments.
RESIDENTIAL_USES = {
    "1 Family Res", "2 Family Res", "3 Family Res", "Apartment", "Res Multiple", "Multiple res",
    "1 Fam Res w/Apt", "Att row bldg", "Det row bldg", "Converted Res", "1 use sm bld", ">1use sm bld",
    "Mfg housing", "Estate", "Mult-use bld",
}

# Words that mark a name as an organisation rather than a person. Used to decide
# whether "A, B" is "Last, First", and to find near-duplicate names.
ORG_WORDS = {
    "LLC", "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LP", "LLP", "LTD", "PLLC", "PC",
    "TRUST", "TRUSTEE", "TRUSTEES", "ASSOC", "ASSOCIATES", "ASSN", "ASSOCIATION", "PARTNERS", "PARTNERSHIP",
    "HOLDINGS", "HOLDING", "PROPERTIES", "PROPERTY", "REALTY", "MANAGEMENT", "MGMT", "DEVELOPMENT", "GROUP",
    "FUND", "BANK", "CHURCH", "CITY", "COUNTY", "STATE", "AUTHORITY", "HOUSING", "CONDOMINIUM", "CONDO",
    "APARTMENTS", "ENTERPRISES", "VENTURES", "CAPITAL", "INVESTMENTS", "INVESTORS", "UNIVERSITY", "COLLEGE",
    "SCHOOL", "HOSPITAL", "CENTER", "SOCIETY", "FOUNDATION", "MINISTRIES", "TEMPLE", "SYNAGOGUE", "DISTRICT",
    "DEPT", "DEPARTMENT", "NATIONAL", "NY", "NYS", "USA", "ALBANY", "OF", "THE", "HOMES", "RENTALS",
    "ESTATE", "ESTATES", "PEOPLE", "UNITED", "INTERNATIONAL", "CORPORATE", "MORTGAGE", "LENDING", "SERVICES",
}
# Words dropped when looking for near-duplicates ("Smith Realty LLC" ~ "Smith Realty, Inc.").
ENTITY_SUFFIXES = {"LLC", "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LP", "LLP",
                   "LTD", "PLLC", "PC", "THE", "L", "P", "C", "AND"}

# Short ORPTS property class descriptions (for the NYS file), in the site's spelling.
PROP_CLASS_DESC = {
    "210": "1 Family Res", "215": "1 Fam Res w/Apt", "220": "2 Family Res", "230": "3 Family Res",
    "250": "Estate", "270": "Mfg housing", "280": "Res Multiple", "281": "Multiple res",
    "300": "Vacant land", "310": "Res vac land", "311": "Res vac land", "312": "Vac w/imprv",
    "330": "Vacant comm", "331": "Com vac w/imp", "340": "Vacant indus", "341": "Ind vac w/imp",
    "380": "Pub util vac", "411": "Apartment", "414": "Hotel", "415": "Motel", "418": "Inn/lodge",
    "421": "Restaurant", "422": "Diner/lunch", "424": "Night club", "425": "Bar", "426": "Fast food",
    "430": "Mtor veh srv", "431": "Auto dealer", "432": "Gas station", "433": "Auto body",
    "434": "Auto carwash", "437": "Parking gar", "438": "Parking lot", "439": "Sm park gar",
    "440": "Warehouse", "441": "Fuel Store&Dist", "442": "Mini warehouse", "443": "Feed sales",
    "447": "Truck termnl", "449": "Other Storage", "450": "Retail srvce", "451": "Reg shop ctr",
    "452": "Nbh shop ctr", "453": "Large retail", "454": "Supermarket", "457": "Small Retail",
    "461": "Bank", "462": "Branch bank", "463": "Bank complex", "464": "Office bldg.",
    "465": "Prof. bldg.", "470": "Misc service", "471": "Funeral home", "472": "Kennel / vet",
    "474": "Billboard", "475": "Junkyard", "480": "Mult-use bld", "481": "Att row bldg",
    "482": "Det row bldg", "483": "Converted Res", "484": "1 use sm bld", "485": ">1use sm bld",
    "486": "Mini-mart",
}
PROP_CLASS_GROUP = {
    "1": "Agricultural", "2": "Residential", "3": "Vacant land", "4": "Commercial",
    "5": "Recreation & entertainment", "6": "Community services", "7": "Industrial",
    "8": "Public services", "9": "Parks & public land",
}


##########################################
# Names
##########################################

def name_key(name):
    """Same key the eviction sheet uses: capitals, letters and numbers only."""
    return re.sub(r"[^0-9A-Za-z]", "", name or "").upper()


def words(name):
    return re.findall(r"[A-Z0-9]+", (name or "").upper())


def looks_like_org(part):
    return bool(re.search(r"\d", part)) or name_key(part) in ORG_WORDS or any(w in ORG_WORDS for w in words(part))


def display_name(raw):
    """Tidy spacing and turn "Giglio, Giacomo" into "Giacomo Giglio"; leave organisations alone."""
    name = " ".join((raw or "").split()).strip(" ,")
    if name.count(",") == 1:
        last, first = [p.strip() for p in name.split(",")]
        if last and first and not looks_like_org(last) and not looks_like_org(first) \
                and first.upper().strip(".") not in ("JR", "SR", "II", "III", "IV", "ETAL", "ET AL"):
            name = "%s %s" % (first, last)
    return name


def clean_name(name):
    """populate_db.py's key for hashing group IDs."""
    return "".join(name.split()).lower()


def loose_key(name):
    return "".join(w for w in words((name or "").replace("&", " AND ")) if w not in ENTITY_SUFFIXES)


def word_set_key(name):
    """Same words in any order ("Lubin James" ~ "James Lubin")."""
    return " ".join(sorted(words(name)))


def person_words(name):
    """Distinctive words of a name: 3+ letters, not organisation words."""
    return {w for w in words(name) if len(w) >= 3 and not w.isdigit() and w not in ORG_WORDS}


##########################################
# Input
##########################################

def strip_excel(value):
    """Tolemi writes ="76.73-4-16" so spreadsheets keep the text."""
    value = (value or "").strip()
    if value.startswith('="') and value.endswith('"'):
        value = value[2:-1]
    return value.strip()


def read_rows(filename):
    """Return (rows, kind). Skips the 'Filters:' lines Tolemi puts above the header."""
    with open(filename, "r", encoding="utf-8-sig", newline="") as file:
        lines = file.read().splitlines()
    start = 0
    for n, line in enumerate(lines):
        if line.startswith('"Parcel ID"') or line.startswith("Parcel ID") or line.startswith("PRINT_KEY"):
            start = n
            break
    rows = list(csv.DictReader(io.StringIO("\n".join(lines[start:]))))
    kind = "nys" if rows and "PRINT_KEY" in rows[0] else "tolemi"
    return rows, kind


def as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def current_use_from_class(prop_class):
    code = (prop_class or "").strip()
    if not code:
        return None
    return PROP_CLASS_DESC.get(code) or "%s (%s)" % (PROP_CLASS_GROUP.get(code[0], "Other"), code)


def normalize(row, kind):
    """One parcel as {parcel_id, owner, mail, street, zip, use, house_number, lat, lon}."""
    if kind == "nys":
        mail_street = (row.get("MAIL_ADDR") or "").strip() or (row.get("PO_BOX") or "").strip()
        tail = " ".join(p for p in ((row.get("MAIL_STATE") or "").strip(), (row.get("MAIL_ZIP") or "").strip()) if p)
        mail = ", ".join(p for p in (mail_street, (row.get("MAIL_CITY") or "").strip(), tail) if p) or None
        return {
            "parcel_id": (row.get("PRINT_KEY") or "").strip(),
            "owner": (row.get("PRIMARY_OWNER") or "").strip(),
            "mail": mail, "street": (row.get("PARCEL_ADDR") or "").strip().upper(),
            "zip": (row.get("LOC_ZIP") or "").strip(),
            "use": current_use_from_class(row.get("PROP_CLASS")),
            "house_number": (row.get("LOC_ST_NBR") or "").strip(),
            "lat": as_float(row.get("LATITUDE")), "lon": as_float(row.get("LONGITUDE")),
        }
    street = strip_excel(row.get("Address")).split(" - ")[0].strip().upper()
    number = re.match(r"^(\d+[A-Z]?(?:[-/.]\d+[A-Z]?)?)\s", street)
    return {
        "parcel_id": strip_excel(row.get("Parcel ID")),
        "owner": strip_excel(row.get("Owner_1")),
        "mail": strip_excel(row.get("OwnAddr_1")) or None,
        "street": street, "zip": strip_excel(row.get("Zip Code")),
        "use": strip_excel(row.get("Current Use")),
        "house_number": number.group(1) if number else "",
        "lat": None, "lon": None,
    }


def read_groupings(filename, strict=False):
    """key -> group_id from the 2023 groupings file (first one wins when a key repeats).
    strict=True leaves out groups that hold differently spelled names (more than one key),
    so a new owner never joins other names without a person confirming it."""
    by_key, keys_in_group = {}, defaultdict(set)
    if filename and os.path.exists(filename):
        with open(filename, "r", encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                by_key.setdefault(name_key(row["name"]), row["group_id"])
                keys_in_group[row["group_id"]].add(name_key(row["name"]))
    if strict:
        by_key = {k: g for k, g in by_key.items() if len(keys_in_group[g]) == 1}
    return by_key


def read_coordinates(nys_filename, geocode_filename):
    """parcel_id -> (lat, lon): NYS parcel centroids first, then the geocoded address file.
    Also parcel_id -> ZIP from the geocoded addresses."""
    coords, zips = {}, {}
    if geocode_filename and os.path.exists(geocode_filename):
        with open(geocode_filename, "r", encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                zip_match = re.search(r"\b(\d{5})\s*$", row.get("address") or "")
                if zip_match:
                    zips[row["parcel_id"]] = zip_match.group(1)
                lat, lon = as_float(row.get("latitude")), as_float(row.get("longitude"))
                if lat is not None and lon is not None:
                    coords[row["parcel_id"]] = (lat, lon)
    if nys_filename and os.path.exists(nys_filename):
        with open(nys_filename, "r", encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                lat, lon = as_float(row.get("LATITUDE")), as_float(row.get("LONGITUDE"))
                if row.get("PRINT_KEY") and lat is not None and lon is not None:
                    coords[row["PRINT_KEY"].strip()] = (lat, lon)
    return coords, zips


def read_former_owners(filename):
    """Owner names from an older roll (NYS file)."""
    if not filename or not os.path.exists(filename):
        return []
    rows, kind = read_rows(filename)
    names = (normalize(r, kind)["owner"] for r in rows)
    return sorted({n for n in names if n})


def street_name(address):
    try:
        for value, field in usaddress.parse(address):
            if field == "StreetName":
                return value
    except Exception:
        pass
    return None


def owner_occupied(parcel):
    """Owner's mailing address is the parcel itself."""
    mail = name_key((parcel["mail"] or "").split(",")[0])
    here = name_key(parcel["street"])
    if not mail or not here:
        return "Unknown"
    return "Yes" if mail == here and "ALBANY" in (parcel["mail"] or "").upper() else "No"


##########################################
# Database snapshots
##########################################

def reflect(name):
    return Table(name, MetaData(), autoload_with=db.engine)


def eviction_links():
    """{eviction id: (group_id, case_date)} for every case that links to an alias."""
    rows = db.session.query(Eviction.id, Alias.group_id, Eviction.case_date) \
        .join(Alias, Alias.name == Eviction.matched_name)
    return {r[0]: (r[1], as_datetime(r[2])) for r in rows}


def all_grades(count_unlinked):
    """Overall letter grade for every landlord, using the site's own grade functions.
    count_unlinked=True uses the old city mean (every case in the city, linked or not)."""
    city = utils.get_city_average_stats(count_unlinked=count_unlinked)
    units = utils.get_all_landlords_with_unit_count()
    evictions = dict(utils.get_all_evictions_by_group_id())
    violations = dict(utils.get_all_code_violations_by_group_id())
    grades = {}
    for (group_id,) in db.session.execute(text("SELECT DISTINCT group_id FROM landlord")):
        denominator = units.get(group_id) or 1
        stats = {
            "evictions_per_unit": evictions.get(group_id, 0) / denominator,
            "code_violations_per_unit": violations.get(group_id, 0) / denominator,
        }
        stats = utils.add_grade_and_color(stats, city)
        grades[group_id] = utils.calculate_landlord_score(stats)["grade"]
    return grades


def rop_parcels():
    rows = db.session.query(CodeCase.parcel_id).filter(CodeCase.case_type == constants.ROP_TYPE).distinct()
    return {p for (p,) in rows if p}


##########################################
# The refresh
##########################################

class Owners:
    """Resolves owner names to landlord groups without ever changing an existing alias."""

    def __init__(self, alias_rows, landlord_rows, parcels_per_group, groupings):
        self.alias_by_key = defaultdict(list)
        for name, group_id in alias_rows:
            self.alias_by_key[name_key(name)].append((name, group_id))
        self.alias_names = {n for n, _ in alias_rows}
        self.landlord_name = {g: n for n, g in landlord_rows}
        self.parcels_per_group = parcels_per_group
        self.groupings = groupings
        self.cache = {}
        self.new_aliases = {}   # name -> (group_id, why)
        self.review = []

    def existing_group(self, key, label):
        matches = self.alias_by_key.get(key)
        if not matches:
            return None
        groups = sorted({g for _, g in matches}, key=lambda g: (-self.parcels_per_group.get(g, 0), g or ""))
        if len(groups) > 1:
            self.review.append({"type": "key matches several landlord groups", "name": label,
                                "detail": "; ".join("%s -> %s" % (n, g) for n, g in matches),
                                "chosen_group": groups[0]})
        group_id = groups[0]
        names = sorted(n for n, g in matches if g == group_id)
        shown = self.landlord_name.get(group_id) if self.landlord_name.get(group_id) in names else names[0]
        return group_id, shown

    def add_alias(self, name, group_id, why):
        name = name[:NAME_MAX].strip()
        if not name or name in self.alias_names:
            return
        self.alias_names.add(name)
        self.new_aliases[name] = (group_id, why)
        self.alias_by_key[name_key(name)].append((name, group_id))

    def resolve(self, raw, why="owner"):
        """(group_id, display name, how) for an owner name; adds an alias for a new owner."""
        if raw in self.cache:
            return self.cache[raw]
        display = display_name(raw)
        result = None
        for key in (name_key(display), name_key(raw)):
            found = self.existing_group(key, display)
            if found:
                result = (found[0], found[1], "existing alias")
                break
        if result is None:
            grouped = self.groupings.get(name_key(display)) or self.groupings.get(name_key(raw))
            group_id = grouped or sha256(clean_name(display).encode("utf-8")).hexdigest()
            result = (group_id, display[:NAME_MAX].strip(), "2023 groupings" if grouped else "new")
            self.add_alias(display, group_id, why)
        self.cache[raw] = result
        return result


def same_value(old, new):
    """True when a stored value equals the value we would write (floats compared loosely)."""
    if old is None or new is None:
        return old is None and new is None
    if isinstance(old, (float, Decimal)) or isinstance(new, (float, Decimal)):
        try:
            return abs(float(old) - float(new)) < 1e-9
        except (TypeError, ValueError):
            return False
    return str(old) == str(new)


def with_ids(table, rows):
    """Give new rows explicit ids. The live alias, landlord and property tables have
    no id sequence, so ids continue from the current maximum."""
    if not rows or "id" not in table.c:
        return rows
    next_id = (db.session.execute(select(func.max(table.c.id))).scalar() or 0) + 1
    out = []
    for n, row in enumerate(rows):
        row = dict(row)
        row["id"] = next_id + n
        out.append(row)
    return out


def as_datetime(value):
    if value is None or isinstance(value, datetime):
        return value
    return datetime(value.year, value.month, value.day)


def write_csv(path, rows, fields):
    with open(path, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def letter_counts(grades):
    counts = Counter((g or "?")[:1] for g in grades.values())
    return ", ".join("%s %d" % (k, counts.get(k, 0)) for k in "ABCDF")


def refresh(args):
    raw_rows, kind = read_rows(args.parcels)
    parcels = [normalize(r, kind) for r in raw_rows]
    groupings = read_groupings(args.groupings, strict=args.strict_groupings)
    coords, geocoded_zips = read_coordinates(args.coords, args.geocoding)
    former = read_former_owners(args.former_owners)
    os.makedirs(args.report_dir, exist_ok=True)

    prop_t, alias_t, landlord_t = reflect("property"), reflect("alias"), reflect("landlord")
    prop_cols = set(prop_t.c.keys())
    house_col = prop_t.c.get("house_number")
    int_house_number = house_col is not None and isinstance(house_col.type, Integer)

    session = db.session
    DataLoad.__table__.create(db.engine, checkfirst=True)

    # Before
    existing_props = session.execute(select(prop_t.c.id, prop_t.c.parcel_id, prop_t.c.group_id)
                                     .order_by(prop_t.c.id)).all()
    existing_zips = {}
    if "zip_code" in prop_cols:
        for parcel_id, zip_code in session.execute(select(prop_t.c.parcel_id, prop_t.c.zip_code)):
            if zip_code:
                existing_zips.setdefault(parcel_id, zip_code)
    alias_rows = [tuple(r) for r in session.execute(select(alias_t.c.name, alias_t.c.group_id))]
    landlord_rows = [tuple(r) for r in session.execute(select(landlord_t.c.name, landlord_t.c.group_id))]
    landlord_names = {n for n, _ in landlord_rows}
    landlord_groups = {g for _, g in landlord_rows}
    name_of_group = {}
    for n, g in alias_rows:
        name_of_group.setdefault(g, n)
    for n, g in landlord_rows:
        name_of_group[g] = n
    before_links = eviction_links()
    before_grades = {"old": all_grades(True), "new": all_grades(False)}
    before_group_of_parcel, id_of_parcel = {}, {}
    for pid, parcel_id, group_id in existing_props:
        if parcel_id not in id_of_parcel:
            id_of_parcel[parcel_id] = pid
            before_group_of_parcel[parcel_id] = group_id
    before_parcels_per_group = Counter(before_group_of_parcel.values())
    current_row = {r._mapping["id"]: dict(r._mapping) for r in session.execute(select(prop_t))}

    # Which parcels
    stats = Counter()
    keep_rop = rop_parcels() if args.keep_rop_parcels else set()
    kept, seen, left_out_uses = [], set(), Counter()
    for p in parcels:
        if not p["parcel_id"] or not p["owner"]:
            stats["rows missing owner or parcel"] += 1
            continue
        if p["parcel_id"] in seen:
            stats["duplicate parcel rows skipped"] += 1
            continue
        seen.add(p["parcel_id"])
        if args.all_uses:
            stats["parcels kept: all uses"] += 1
        elif p["use"] in RESIDENTIAL_USES:
            stats["parcels kept: residential use"] += 1
        elif p["parcel_id"] in keep_rop:
            stats["parcels kept: has an ROP case"] += 1
        else:
            stats["parcels left out: not residential"] += 1
            left_out_uses[p["use"] or "(blank)"] += 1
            continue
        kept.append(p)

    # Owners
    owners = Owners(alias_rows, landlord_rows, before_parcels_per_group, groupings)
    assignments = []
    for p in kept:
        group_id, shown, how = owners.resolve(p["owner"])
        stats["owner via " + how] += 1
        assignments.append((p, group_id, shown))

    # Former owners from the older roll: aliases only, never parcels
    for raw in former:
        display = display_name(raw)
        if name_key(display) in owners.alias_by_key or name_key(raw) in owners.alias_by_key:
            continue
        group_id = groupings.get(name_key(display)) or sha256(clean_name(display).encode("utf-8")).hexdigest()
        owners.add_alias(display, group_id, "former owner")

    # Court spellings: a matched_name with no alias, same key as a known name or a raw owner spelling
    raw_spellings = defaultdict(set)
    for raw in [p["owner"] for p in kept] + former:
        raw_spellings[name_key(raw)].add(raw)
    court_added = []
    unlinked_names = session.execute(text(
        "SELECT e.matched_name, COUNT(*) FROM eviction e LEFT JOIN alias a ON a.name = e.matched_name "
        "WHERE e.matched_name IS NOT NULL AND e.matched_name <> '' AND a.id IS NULL "
        "GROUP BY e.matched_name")).all()
    for matched_name, cases in unlinked_names:
        key = name_key(matched_name)
        target = None
        if key in owners.alias_by_key:
            groups = {g for _, g in owners.alias_by_key[key]}
            if len(groups) == 1:
                target = groups.pop()
            else:
                owners.review.append({"type": "court spelling matches several groups", "name": matched_name,
                                      "detail": "; ".join(sorted(groups)), "chosen_group": ""})
        elif key in raw_spellings:
            target = owners.resolve(sorted(raw_spellings[key])[0], why="former owner")[0]
        if target and len(matched_name) <= NAME_MAX:
            owners.add_alias(matched_name, target, "court spelling")
            court_added.append({"name": matched_name, "group_id": target, "cases": cases})

    # Checks
    total_rows = len(parcels)
    failures = []
    if not assignments:
        failures.append("The file has no parcels to keep.")
    if before_group_of_parcel and len(assignments) < MIN_SHARE_OF_EXISTING * len(before_group_of_parcel):
        failures.append("Keeping %d parcels, fewer than %d%% of the %d on the site." % (
            len(assignments), int(MIN_SHARE_OF_EXISTING * 100), len(before_group_of_parcel)))
    missing = stats["rows missing owner or parcel"]
    if total_rows and missing > MAX_MISSING_SHARE * total_rows:
        failures.append("%d of %d rows lack an owner or parcel ID." % (missing, total_rows))

    # Landlord rows for groups that now own parcels, or that have court cases, and have none yet
    alias_inserts = [{"name": n, "group_id": g} for n, (g, _) in sorted(owners.new_aliases.items())]
    wanted = {}
    for p, group_id, shown in assignments:
        wanted.setdefault(group_id, (shown, p["mail"]))
    group_of_alias = dict(alias_rows)
    group_of_alias.update({a["name"]: a["group_id"] for a in alias_inserts})
    first_new_name = {}
    for a in alias_inserts:
        first_new_name.setdefault(a["group_id"], a["name"])
    for matched_name, cases in session.execute(text(
            "SELECT matched_name, COUNT(*) FROM eviction WHERE matched_name IS NOT NULL GROUP BY matched_name")):
        group_id = group_of_alias.get(matched_name)
        if group_id and group_id not in wanted and group_id in first_new_name:
            wanted[group_id] = (first_new_name[group_id], None)
    new_landlords = []
    for group_id, (shown, mail) in sorted(wanted.items()):
        if group_id in landlord_groups:
            continue
        name = shown[:NAME_MAX]
        if name in landlord_names:
            owners.review.append({"type": "landlord name already used by another group", "name": name,
                                  "detail": "group %s not given a landlord row" % group_id,
                                  "chosen_group": group_id})
            continue
        landlord_names.add(name)
        new_landlords.append({"name": name, "address": mail, "group_id": group_id})

    # Property rows
    inserts, updates, changed_parcels, changed_rows = [], [], [], []
    no_coords = 0
    for p, group_id, shown in assignments:
        parcel_id = p["parcel_id"]
        zip_code = existing_zips.get(parcel_id) or p["zip"][:10] or geocoded_zips.get(parcel_id)
        address = ", ".join(x for x in (p["street"], "Albany", "NY", zip_code) if x)
        lat, lon = p["lat"], p["lon"]
        if lat is None or lon is None:
            lat, lon = coords.get(parcel_id, (None, None))
        if lat is None:
            no_coords += 1
        number = p["house_number"] or None
        if int_house_number:
            digits = re.match(r"\d+", number or "")
            number = int(digits.group()) if digits else None
        values = {
            "parcel_id": parcel_id, "address": address, "house_number": number,
            "street_name": street_name(p["street"]) if p["street"] else None, "zip_code": zip_code,
            "owner_occupied": owner_occupied(p), "current_use": p["use"] or None,
            "latitude": lat, "longitude": lon, "group_id": group_id,
        }
        values = {k: v for k, v in values.items() if k in prop_cols}
        if parcel_id in id_of_parcel:
            values["id"] = id_of_parcel[parcel_id]
            updates.append(values)
            old = current_row.get(values["id"], {})
            if any(not same_value(old.get(k), v) for k, v in values.items()):
                changed_rows.append(values)
            old_group = before_group_of_parcel.get(parcel_id)
            if old_group != group_id:
                changed_parcels.append({"parcel_id": parcel_id, "address": address,
                                        "old_group": old_group, "old_owner": name_of_group.get(old_group),
                                        "new_group": group_id, "new_owner": shown})
        else:
            inserts.append(values)

    kept_ids = {p["parcel_id"] for p, _, _ in assignments}
    use_of = {p["parcel_id"]: p["use"] for p in parcels}
    removed = [{"parcel_id": p, "property_id": id_of_parcel[p], "group_id": g, "owner": name_of_group.get(g),
                "reason": ("not residential: %s" % use_of[p]) if p in use_of else "not in file"}
               for p, g in sorted(before_group_of_parcel.items()) if p not in kept_ids]
    duplicate_ids = [pid for pid, parcel_id, _ in existing_props if id_of_parcel.get(parcel_id) != pid]

    # Write (inside the transaction)
    if new_landlords:
        session.execute(insert(landlord_t), with_ids(landlord_t, new_landlords))
    if alias_inserts:
        session.execute(insert(alias_t), with_ids(alias_t, alias_inserts))
    if changed_rows:
        cols = [k for k in changed_rows[0] if k != "id"]
        stmt = update(prop_t).where(prop_t.c.id == bindparam("_id")).values({c: bindparam("_" + c) for c in cols})
        for i in range(0, len(changed_rows), 2000):
            session.execute(stmt, [{"_" + k: v for k, v in u.items()} for u in changed_rows[i:i + 2000]])
    if inserts:
        session.execute(insert(prop_t), with_ids(prop_t, inserts))
    removed_ids = [r["property_id"] for r in removed] + duplicate_ids
    if removed_ids:
        session.execute(delete(prop_t).where(prop_t.c.id.in_(removed_ids)))
    session.add(DataLoad(dataset="owners", loaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
                         row_count=len(assignments), source=os.path.basename(args.parcels)[-250:]))
    session.flush()

    # After
    after_links = eviction_links()
    after_grades = {"old": all_grades(True), "new": all_grades(False)}
    after_parcels_per_group = Counter(g for _, g, _ in assignments)
    one_year_ago = datetime.now() - timedelta(days=365)

    def count(links, since):
        return sum(1 for _, d in links.values() if d is not None and d >= since)

    stopped = set(before_links) - set(after_links)
    gained = set(after_links) - set(before_links)
    regrouped = [i for i in set(before_links) & set(after_links) if before_links[i][0] != after_links[i][0]]
    lost_all = sorted(g for g in before_parcels_per_group if g not in after_parcels_per_group)
    new_groups = sorted(g for g in after_parcels_per_group if g not in before_parcels_per_group
                        and g not in landlord_groups)

    unlinked_report = []
    if args.unlinked and os.path.exists(args.unlinked):
        before_names = {n for n, _ in alias_rows}
        after_names = {n for (n,) in session.execute(select(alias_t.c.name))}
        before_keys, after_keys = {name_key(n) for n in before_names}, {name_key(n) for n in after_names}
        with open(args.unlinked, encoding="utf-8-sig") as file:
            for row in csv.DictReader(file):
                unlinked_report.append({
                    "key": row["Match key"], "owner": row["Confirmed owner"],
                    "cases_since_2023": int(row.get("Cases since 2023") or 0),
                    "cases_past_year": int(row.get("Cases past year") or 0),
                    "exact_before": row["Confirmed owner"] in before_names,
                    "by_key_before": row["Match key"] in before_keys,
                    "exact": row["Confirmed owner"] in after_names,
                    "by_key": row["Match key"] in after_keys,
                })

    def score(letter):
        if not letter:
            return None
        base = "FDCBA".index(letter[0])
        return base + (0.33 if letter.endswith("+") else -0.33 if letter.endswith("-") else 0)

    grade_rows = []
    for group_id, b in before_grades["old"].items():
        a = after_grades["old"].get(group_id)
        if b != a:
            grade_rows.append({"group_id": group_id, "owner": name_of_group.get(group_id), "before": b, "after": a,
                               "change": round(score(a) - score(b), 2),
                               "parcels_before": before_parcels_per_group.get(group_id, 0),
                               "parcels_after": after_parcels_per_group.get(group_id, 0)})
    movers = sorted(grade_rows, key=lambda r: -abs(r["change"]))

    likely_same = [dict(r) for r in changed_parcels
                   if person_words(r["old_owner"]) & person_words(r["new_owner"])
                   or (loose_key(r["old_owner"]) and loose_key(r["old_owner"]) == loose_key(r["new_owner"]))]

    # Near-duplicates involving a new alias: same name without LLC/INC/&, or same words in another order
    review_dupes = []
    new_names = set(owners.new_aliases)
    all_names = [(n, g) for n, (g, _) in owners.new_aliases.items()] + list(alias_rows)
    for label, keyfn in (("same without LLC/INC/&", loose_key), ("same words, other order", word_set_key)):
        by = defaultdict(set)
        for n, g in all_names:
            k = keyfn(n)
            if len(k.replace(" ", "")) >= 4:
                by[k].add((n, g))
        for k, members in sorted(by.items()):
            if len({g for _, g in members}) > 1 and any(n in new_names for n, _ in members):
                review_dupes.append({"kind": label, "key": k, "groups": len({g for _, g in members}),
                                     "names": " | ".join(sorted("%s [%s]" % (n, g[:12]) for n, g in members))})

    rd = args.report_dir
    write_csv(os.path.join(rd, "parcels-owner-changed.csv"), changed_parcels,
              ["parcel_id", "address", "old_group", "old_owner", "new_group", "new_owner"])
    write_csv(os.path.join(rd, "review-owner-changes-sharing-a-name.csv"), likely_same,
              ["parcel_id", "address", "old_group", "old_owner", "new_group", "new_owner"])
    write_csv(os.path.join(rd, "aliases-added.csv"),
              [{"name": n, "group_id": g, "why": w} for n, (g, w) in sorted(owners.new_aliases.items())],
              ["name", "group_id", "why"])
    write_csv(os.path.join(rd, "court-spellings-added.csv"), court_added, ["name", "group_id", "cases"])
    write_csv(os.path.join(rd, "landlords-added.csv"), new_landlords, ["name", "address", "group_id"])
    write_csv(os.path.join(rd, "groups-lost-all-parcels.csv"),
              [{"group_id": g, "owner": name_of_group.get(g), "parcels_before": before_parcels_per_group[g]}
               for g in lost_all], ["group_id", "owner", "parcels_before"])
    write_csv(os.path.join(rd, "removed-parcels.csv"), removed,
              ["parcel_id", "property_id", "group_id", "owner", "reason"])
    write_csv(os.path.join(rd, "grade-changes.csv"), movers,
              ["group_id", "owner", "before", "after", "change", "parcels_before", "parcels_after"])
    write_csv(os.path.join(rd, "review-near-duplicates.csv"), review_dupes, ["kind", "key", "groups", "names"])
    write_csv(os.path.join(rd, "review-other.csv"), owners.review, ["type", "name", "detail", "chosen_group"])
    if unlinked_report:
        write_csv(os.path.join(rd, "unlinked-owners-after.csv"), unlinked_report,
                  ["key", "owner", "cases_since_2023", "cases_past_year", "exact_before", "by_key_before",
                   "exact", "by_key"])

    gained_by_group = Counter(after_links[i][0] for i in gained)
    alias_group_name = {}
    for n, (g, _) in owners.new_aliases.items():
        alias_group_name.setdefault(g, n)
    top_gain = [(name_of_group.get(g) or alias_group_name.get(g, "?"), n) for g, n in gained_by_group.most_common(10)]
    why = Counter(w for _, (_, w) in owners.new_aliases.items())

    lines = [
        "Source file:                %s (%s format)" % (args.parcels, kind),
        "Rows in file:               %d" % total_rows,
    ] + ["  %-36s %d" % (k + ":", v) for k, v in sorted(stats.items())] + [
        "Most common uses left out:  " + ", ".join("%s %d" % kv for kv in left_out_uses.most_common(8)),
        "Parcels on site before:     %d" % len(before_group_of_parcel),
        "Parcels on site after:      %d (%d kept, %d of them with changed values, %d added, %d removed)" % (
            len(updates) + len(inserts), len(updates), len(changed_rows), len(inserts), len(removed)),
        "  removed because not residential: %d; not in file: %d" % (
            sum(1 for r in removed if r["reason"] != "not in file"),
            sum(1 for r in removed if r["reason"] == "not in file")),
        "Duplicate property rows removed: %d" % len(duplicate_ids),
        "Parcels without coordinates: %d" % no_coords,
        "Parcels whose owner group changed: %d (%d where old and new owner share a name word)" % (
            len(changed_parcels), len(likely_same)),
        "Landlord groups with parcels: %d before, %d after" % (len(before_parcels_per_group),
                                                              len(after_parcels_per_group)),
        "New landlord groups with parcels: %d" % len(new_groups),
        "Landlord rows added:        %d" % len(new_landlords),
        "Groups that lost every parcel (kept): %d" % len(lost_all),
        "Aliases added:              %d (%s); existing aliases changed or deleted: 0" % (
            len(alias_inserts), ", ".join("%s %d" % kv for kv in sorted(why.items()))),
        "Court spellings added as aliases: %d (%d cases)" % (len(court_added),
                                                             sum(c["cases"] for c in court_added)),
        "Eviction cases linked, past year:  %d -> %d" % (count(before_links, one_year_ago),
                                                          count(after_links, one_year_ago)),
        "Eviction cases linked, since 2023: %d -> %d" % (count(before_links, SINCE_2023),
                                                          count(after_links, SINCE_2023)),
        "Eviction cases linked, all:        %d -> %d (newly linked %d, stopped linking %d, moved group %d)" % (
            len(before_links), len(after_links), len(gained), len(stopped), len(regrouped)),
    ]
    if unlinked_report:
        def tally(flag):
            rows = [r for r in unlinked_report if r[flag]]
            return "%d owners, %d cases since 2023, %d past year" % (
                len(rows), sum(r["cases_since_2023"] for r in rows), sum(r["cases_past_year"] for r in rows))
        lines += [
            "unlinked-owners.csv (%d owners):" % len(unlinked_report),
            "  exact alias before: %s" % tally("exact_before"),
            "  exact alias after:  %s" % tally("exact"),
            "  same key after (links at next eviction load): %s" % tally("by_key"),
        ]
    if top_gain:
        lines.append("Most newly linked cases:")
        lines += ["    %4d  %s" % (n, name) for name, n in top_gain]
    lines += [
        "Grade distribution of existing landlords, city mean counting every case (as today):",
        "    before: %s" % letter_counts(before_grades["old"]),
        "    after:  %s" % letter_counts({g: after_grades["old"].get(g) for g in before_grades["old"]}),
        "Grade distribution of existing landlords, city mean counting only cases that link:",
        "    before: %s" % letter_counts(before_grades["new"]),
        "    after:  %s" % letter_counts({g: after_grades["new"].get(g) for g in before_grades["new"]}),
        "New landlords' grades (linked-only mean): %s" % letter_counts(
            {g: v for g, v in after_grades["new"].items() if g not in before_grades["new"]}),
        "Overall grades changed by the refresh (city mean as today): %d of %d" % (
            len(grade_rows), len(before_grades["old"])),
    ]
    if movers:
        lines.append("Biggest grade movers:")
        lines += ["    %-3s -> %-3s %s (%d -> %d parcels)" % (
            r["before"], r["after"], r["owner"], r["parcels_before"], r["parcels_after"]) for r in movers[:15]]
    lines.append("Review files: %d near-duplicate sets, %d other items" % (len(review_dupes), len(owners.review)))
    for failure in failures:
        lines.append("Check failed: %s" % failure)
    if stopped:
        failures.append("%d eviction cases would stop linking." % len(stopped))
        lines.append("Check failed: %d eviction cases would stop linking." % len(stopped))

    report = "\n".join(lines)
    with open(os.path.join(rd, "impact-summary.txt"), "w", encoding="utf-8") as file:
        file.write(report + "\n")
    print(report)
    return failures


def main():
    parser = argparse.ArgumentParser(description="Refresh landlords, properties and aliases from a parcel owner file")
    parser.add_argument("--parcels", required=True, help="City Tolemi export, or NYS file from fetch_nys_parcels.py")
    parser.add_argument("--former-owners", default="data/nys_parcels_albany_city_2025.csv",
                        help="Older roll whose owner names are added as aliases only ('' to skip)")
    parser.add_argument("--coords", default="data/nys_parcels_albany_city_2025.csv",
                        help="NYS file with parcel centroids")
    parser.add_argument("--geocoding", default="data/albany_properties_lat_lon.csv",
                        help="Fallback coordinates by parcel_id")
    parser.add_argument("--groupings", default="data/albany_owner_groups_with_properties_2023_03_23.csv")
    parser.add_argument("--unlinked", default="refresh-work/unlinked-owners.csv",
                        help="Optional list of court owners not on the site, to count how many now link")
    parser.add_argument("--report-dir", default="refresh-work/owner-refresh-report")
    parser.add_argument("--all-uses", action="store_true", help="Keep non-residential parcels too")
    parser.add_argument("--keep-rop-parcels", action="store_true",
                        help="Also keep non-residential parcels that have had an ROP case")
    parser.add_argument("--strict-groupings", action="store_true",
                        help="Do not join 2023 groupings that hold differently spelled names")
    parser.add_argument("--allow-remote", action="store_true",
                        help="Needed with --apply when the database is not on this machine")
    parser.add_argument("--apply", action="store_true", help="Write the changes (default: dry run)")
    parser.add_argument("--force", action="store_true", help="Write even if a check fails")
    args = parser.parse_args()

    host = urlparse(app.config["SQLALCHEMY_DATABASE_URI"]).hostname or ""
    local = host in ("localhost", "127.0.0.1", "::1")
    print("Database host: %s" % (host if local else "REMOTE (not shown)"))
    if args.apply and not local and not args.allow_remote:
        print("Stopped: --apply on a database that is not on this machine also needs --allow-remote.")
        return 1

    with app.app_context():
        failures = refresh(args)
        if not args.apply:
            db.session.rollback()
            print("Dry run: nothing was changed. Reports in %s" % args.report_dir)
            return 1 if failures else 0
        if failures and not args.force:
            db.session.rollback()
            print("Stopped: nothing was changed. Rerun with --force after reading the report.")
            return 1
        db.session.commit()
        print("Committed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
