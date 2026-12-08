"""Refresh owners, properties and aliases from the NYS tax parcel file.

Usage:
    python populate_owners.py --parcels data/nys_parcels_albany_city_2025.csv            # dry run: report only
    python populate_owners.py --parcels data/nys_parcels_albany_city_2025.csv --apply    # check, then write

The file comes from fetch_nys_parcels.py. Everything happens in one transaction:
the dry run makes the changes, measures them, and rolls back.

What it does
- Each parcel's PRIMARY_OWNER is the owner. Names the state writes as "Last, First"
  become "First Last", the way the site and the court write them.
- Owners are matched by key: capitals, letters and digits only. An owner whose key
  matches an existing alias joins that alias's landlord group, under the site's
  spelling. Otherwise the group comes from the 2023 groupings file by key, otherwise
  it is the sha256 of the cleaned name, as in populate_db.py, so IDs stay stable.
- Existing aliases are never changed or deleted (court cases link to old spellings).
  New owner names are added as aliases. Landlords whose group loses every parcel
  are kept, so their past evictions still show.
- Co-owners (ADD_OWNER) and look-alike names are never linked automatically; the
  look-alikes are written to review-near-duplicates.csv for a person to check.
- One property row per parcel with an owner. A parcel already on the site keeps its
  property id, so /api/properties/<id> links keep working. Parcels no longer on the
  roll are removed (listed in retired-parcels.csv) unless --keep-retired.

The write stops when the new file has fewer than 90% of the current parcels or more
than 2% of its rows lack an owner or parcel ID, unless --force.
"""
import argparse
import csv
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from urllib.parse import urlparse

import usaddress
from sqlalchemy import Integer, MetaData, Table, bindparam, delete, insert, select, text, update

import utils
from app import app
from models import db, Alias, DataLoad, Eviction

MIN_SHARE_OF_EXISTING = 0.90
MAX_MISSING_SHARE = 0.02
ALIAS_NAME_MAX = 80
SINCE_2023 = datetime(2023, 1, 1)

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
                   "LTD", "PLLC", "PC", "THE", "L", "P", "C"}

# Short ORPTS property class descriptions, in the spelling the site already shows.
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
# Fallback by first digit of the class.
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
    return "".join(w for w in words((name or "").replace("&", " AND ")) if w not in ENTITY_SUFFIXES | {"AND"})


def person_words(name):
    """Distinctive words of a name: 3+ letters, not organisation words."""
    return {w for w in words(name) if len(w) >= 3 and not w.isdigit() and w not in ORG_WORDS}


##########################################
# Input
##########################################

def read_parcels(filename):
    with open(filename, "r", encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def read_groupings(filename):
    """key -> group_id from the 2023 groupings file (first one wins when a key repeats)."""
    by_key = {}
    if filename and os.path.exists(filename):
        with open(filename, "r", encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                by_key.setdefault(name_key(row["name"]), row["group_id"])
    return by_key


def read_geocoding(filename):
    """parcel_id -> (lat, lon) and parcel_id -> ZIP from the geocoded address file."""
    coords, zips = {}, {}
    if filename and os.path.exists(filename):
        with open(filename, "r", encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                zip_match = re.search(r"\b(\d{5})\s*$", row.get("address") or "")
                if zip_match:
                    zips[row["parcel_id"]] = zip_match.group(1)
                try:
                    coords[row["parcel_id"]] = (float(row["latitude"]), float(row["longitude"]))
                except (TypeError, ValueError):
                    pass
    return coords, zips


def as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def street_name(address):
    try:
        for value, field in usaddress.parse(address):
            if field == "StreetName":
                return value
    except Exception:
        pass
    return None


def mailing_address(row):
    street = (row.get("MAIL_ADDR") or "").strip() or (row.get("PO_BOX") or "").strip()
    city = (row.get("MAIL_CITY") or "").strip()
    state = (row.get("MAIL_STATE") or "").strip()
    zip_code = (row.get("MAIL_ZIP") or "").strip()
    tail = " ".join(p for p in (state, zip_code) if p)
    return ", ".join(p for p in (street, city, tail) if p) or None


def owner_occupied(row):
    """Owner's mailing address is the parcel itself."""
    mail = name_key(row.get("MAIL_ADDR"))
    here = name_key(row.get("PARCEL_ADDR"))
    if not mail or not here:
        return "Unknown"
    return "Yes" if mail == here and (row.get("MAIL_CITY") or "").strip().upper() == "ALBANY" else "No"


def current_use(prop_class):
    code = (prop_class or "").strip()
    if not code:
        return None
    return PROP_CLASS_DESC.get(code) or "%s (%s)" % (PROP_CLASS_GROUP.get(code[0], "Other"), code)


##########################################
# Database snapshots
##########################################

def reflect(name):
    return Table(name, MetaData(), autoload_with=db.engine)


def eviction_links():
    """{eviction id: (group_id, case_date)} for every case that links to an alias."""
    rows = db.session.query(Eviction.id, Alias.group_id, Eviction.case_date) \
        .join(Alias, Alias.name == Eviction.matched_name)
    return {r[0]: (r[1], r[2]) for r in rows}


def all_grades():
    """Overall letter grade for every landlord, using the site's own grade functions."""
    city = utils.get_city_average_stats()
    units = utils.get_all_landlords_with_unit_count()
    evictions = dict(utils.get_all_evictions_by_group_id())
    violations = dict(utils.get_all_code_violations_by_group_id())
    grades = {}
    for (group_id,) in db.session.execute(text("SELECT DISTINCT group_id FROM landlord")):
        unit_count = units.get(group_id)
        denominator = 1 if not unit_count else unit_count
        stats = {
            "evictions_per_unit": evictions.get(group_id, 0) / denominator,
            "code_violations_per_unit": violations.get(group_id, 0) / denominator,
        }
        stats = utils.add_grade_and_color(stats, city)
        grades[group_id] = utils.calculate_landlord_score(stats)["grade"]
    return grades


##########################################
# The refresh
##########################################

def plan(parcels, groupings, prop_table, alias_rows, landlord_rows):
    """Work out the new owner of every parcel. Returns (assignments, new_aliases, review rows, stats)."""
    stats = Counter()
    alias_by_key = defaultdict(list)
    for name, group_id in alias_rows:
        alias_by_key[name_key(name)].append((name, group_id))
    landlord_name = {g: n for n, g in landlord_rows}
    current_parcels = Counter(g for _, g in prop_table)

    review = []
    owners = {}        # raw owner -> (group_id, display, how)
    new_aliases = {}   # alias name -> group_id

    def resolve(raw):
        if raw in owners:
            return owners[raw]
        display = display_name(raw)
        result = None
        for key in (name_key(display), name_key(raw)):
            matches = alias_by_key.get(key)
            if not matches:
                continue
            groups = sorted({g for _, g in matches}, key=lambda g: (-current_parcels.get(g, 0), g or ""))
            group_id = groups[0]
            if len(groups) > 1:
                review.append({"type": "owner key matches several landlord groups", "owner": display,
                               "detail": "; ".join("%s -> %s" % (n, g) for n, g in matches),
                               "chosen_group": group_id})
            names = sorted(n for n, g in matches if g == group_id)
            shown = landlord_name.get(group_id) if landlord_name.get(group_id) in names else names[0]
            result = (group_id, shown, "existing alias")
            break
        if result is None:
            key = name_key(display)
            group_id = groupings.get(key) or groupings.get(name_key(raw)) \
                or sha256(clean_name(display).encode("utf-8")).hexdigest()
            shown = display[:ALIAS_NAME_MAX].strip()
            how = "2023 groupings" if (groupings.get(key) or groupings.get(name_key(raw))) else "new"
            result = (group_id, shown, how)
            if shown not in new_aliases:
                new_aliases[shown] = group_id
                alias_by_key[name_key(shown)].append((shown, group_id))
        owners[raw] = result
        return result

    assignments = []
    seen = set()
    for row in parcels:
        parcel_id = (row.get("PRINT_KEY") or "").strip()
        raw = (row.get("PRIMARY_OWNER") or "").strip()
        if not parcel_id or not raw:
            stats["rows missing owner or parcel"] += 1
            continue
        if parcel_id in seen:
            stats["duplicate parcel rows skipped"] += 1
            continue
        seen.add(parcel_id)
        group_id, shown, how = resolve(raw)
        stats["parcels: owner via " + how] += 1
        assignments.append((row, group_id, shown, mailing_address(row)))
    return assignments, new_aliases, review, stats, owners


def near_duplicates(owners, alias_rows):
    """Distinct keys that agree once LLC/INC/CORP etc. are dropped, across new owners and existing aliases."""
    by_loose = defaultdict(set)
    for raw, (group_id, shown, how) in owners.items():
        lk = loose_key(shown)
        if len(lk) >= 4:
            by_loose[lk].add((shown, group_id))
    for name, group_id in alias_rows:
        lk = loose_key(name)
        if lk in by_loose:
            by_loose[lk].add((name, group_id))
    rows = []
    for lk, names in sorted(by_loose.items()):
        groups = {g for _, g in names}
        if len(groups) > 1:
            rows.append({"loose_key": lk, "groups": len(groups),
                         "names": " | ".join(sorted("%s [%s]" % (n, g[:12]) for n, g in names))})
    return rows


def write_csv(path, rows, fields):
    with open(path, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def refresh(args):
    parcels = read_parcels(args.parcels)
    groupings = read_groupings(args.groupings)
    geocoding, geocoded_zips = read_geocoding(args.geocoding)
    os.makedirs(args.report_dir, exist_ok=True)

    prop_t = reflect("property")
    alias_t = reflect("alias")
    landlord_t = reflect("landlord")
    prop_cols = set(prop_t.c.keys())
    house_col = prop_t.c.get("house_number")
    int_house_number = house_col is not None and isinstance(house_col.type, Integer)

    session = db.session
    DataLoad.__table__.create(db.engine, checkfirst=True)

    # Before
    zip_col = prop_t.c.zip_code if "zip_code" in prop_cols else None
    existing_props = session.execute(select(prop_t.c.id, prop_t.c.parcel_id, prop_t.c.group_id)
                                     .order_by(prop_t.c.id)).all()
    existing_zips = {}
    if zip_col is not None:
        for parcel_id, zip_code in session.execute(select(prop_t.c.parcel_id, zip_col)):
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
    before_grades = all_grades()
    before_group_of_parcel = {}
    id_of_parcel = {}
    for pid, parcel_id, group_id in existing_props:
        if parcel_id not in id_of_parcel:
            id_of_parcel[parcel_id] = pid
            before_group_of_parcel[parcel_id] = group_id
    before_parcels_per_group = Counter(before_group_of_parcel.values())

    assignments, new_aliases, review, stats, owners = plan(
        parcels, groupings, [(p, g) for p, g in before_group_of_parcel.items()], alias_rows, landlord_rows)

    # Checks
    total_rows = len(parcels)
    failures = []
    if not assignments:
        failures.append("The file has no parcels with an owner.")
    if before_group_of_parcel and len(assignments) < MIN_SHARE_OF_EXISTING * len(before_group_of_parcel):
        failures.append("The file has %d parcels, fewer than %d%% of the %d on the site." % (
            len(assignments), int(MIN_SHARE_OF_EXISTING * 100), len(before_group_of_parcel)))
    missing = stats["rows missing owner or parcel"]
    if total_rows and missing > MAX_MISSING_SHARE * total_rows:
        failures.append("%d of %d rows lack an owner or parcel ID." % (missing, total_rows))

    # Write (inside the transaction)
    new_landlords = []
    landlord_name_clash = []
    groups_with_parcels = {}
    for row, group_id, shown, mail in assignments:
        groups_with_parcels.setdefault(group_id, (shown, mail))
    for group_id, (shown, mail) in sorted(groups_with_parcels.items()):
        if group_id in landlord_groups:
            continue
        name = shown[:ALIAS_NAME_MAX]
        if name in landlord_names:
            landlord_name_clash.append({"type": "landlord name already used by another group", "owner": name,
                                        "detail": "group %s not given a landlord row" % group_id,
                                        "chosen_group": group_id})
            continue
        landlord_names.add(name)
        new_landlords.append({"name": name, "address": mail, "group_id": group_id})
    review += landlord_name_clash

    alias_names = {n for n, _ in alias_rows}
    alias_inserts = [{"name": n, "group_id": g} for n, g in sorted(new_aliases.items()) if n not in alias_names]

    inserts, updates = [], []
    changed_parcels = []
    for row, group_id, shown, mail in assignments:
        parcel_id = row["PRINT_KEY"].strip()
        # The state file leaves most ZIPs blank; keep the site's ZIP when it has one.
        zip_code = existing_zips.get(parcel_id) or (row.get("LOC_ZIP") or "").strip()[:10] \
            or geocoded_zips.get(parcel_id)
        street = (row.get("PARCEL_ADDR") or "").strip().upper()
        address = ", ".join(p for p in (street, "Albany", "NY", zip_code) if p)
        lat, lon = as_float(row.get("LATITUDE")), as_float(row.get("LONGITUDE"))
        if (lat is None or lon is None) and parcel_id in geocoding:
            lat, lon = geocoding[parcel_id]
        number = (row.get("LOC_ST_NBR") or "").strip() or None
        if int_house_number:
            digits = re.match(r"\d+", number or "")
            number = int(digits.group()) if digits else None
        values = {
            "parcel_id": parcel_id, "address": address, "house_number": number,
            "street_name": street_name(street) if street else None, "zip_code": zip_code,
            "owner_occupied": owner_occupied(row), "current_use": current_use(row.get("PROP_CLASS")),
            "latitude": lat, "longitude": lon, "group_id": group_id,
        }
        values = {k: v for k, v in values.items() if k in prop_cols}
        old_group = before_group_of_parcel.get(parcel_id)
        if parcel_id in id_of_parcel:
            values["id"] = id_of_parcel[parcel_id]
            updates.append(values)
            if old_group != group_id:
                changed_parcels.append({"parcel_id": parcel_id, "address": address,
                                        "old_group": old_group, "old_owner": name_of_group.get(old_group),
                                        "new_group": group_id, "new_owner": shown})
        else:
            inserts.append(values)

    new_parcel_ids = {a[0]["PRINT_KEY"].strip() for a in assignments}
    retired = [{"parcel_id": p, "property_id": id_of_parcel[p], "group_id": g, "owner": name_of_group.get(g)}
               for p, g in sorted(before_group_of_parcel.items()) if p not in new_parcel_ids]
    duplicate_ids = [pid for pid, parcel_id, _ in existing_props if id_of_parcel.get(parcel_id) != pid]

    if new_landlords:
        session.execute(insert(landlord_t), new_landlords)
    if alias_inserts:
        session.execute(insert(alias_t), alias_inserts)
    if updates:
        # Executemany UPDATE by primary key, in chunks.
        cols = [k for k in updates[0] if k != "id"]
        stmt = update(prop_t).where(prop_t.c.id == bindparam("_id")).values(
            {c: bindparam("_" + c) for c in cols})
        for i in range(0, len(updates), 2000):
            session.execute(stmt, [{"_" + k: v for k, v in u.items()} for u in updates[i:i + 2000]])
    if inserts:
        session.execute(insert(prop_t), inserts)
    removed_ids = []
    if not args.keep_retired:
        removed_ids = [r["property_id"] for r in retired] + duplicate_ids
    if removed_ids:
        session.execute(delete(prop_t).where(prop_t.c.id.in_(removed_ids)))
    session.add(DataLoad(dataset="owners", loaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
                         row_count=len(assignments), source=os.path.basename(args.parcels)[-250:]))
    session.flush()

    # After
    after_links = eviction_links()
    after_grades = all_grades()
    after_parcels_per_group = Counter(g for _, g, _, _ in assignments)

    one_year_ago = datetime.now() - timedelta(days=365)

    def count(links, since):
        return sum(1 for _, d in links.values() if d is not None and d >= since)

    stopped = set(before_links) - set(after_links)
    gained = set(after_links) - set(before_links)
    regrouped = [i for i in set(before_links) & set(after_links) if before_links[i][0] != after_links[i][0]]
    lost_all = sorted(g for g in before_parcels_per_group if g not in after_parcels_per_group)
    new_groups = sorted(g for g in after_parcels_per_group if g not in before_parcels_per_group
                        and g not in landlord_groups)

    # Unlinked owners list from the eviction sheet work
    unlinked_report = []
    if args.unlinked and os.path.exists(args.unlinked):
        before_alias_names = {n for n, _ in alias_rows}
        before_alias_keys = {name_key(n) for n in before_alias_names}
        after_alias_names = {n for (n,) in session.execute(select(alias_t.c.name))}
        after_alias_keys = {name_key(n) for n in after_alias_names}
        with open(args.unlinked, encoding="utf-8-sig") as file:
            for row in csv.DictReader(file):
                unlinked_report.append({
                    "key": row["Match key"], "owner": row["Confirmed owner"],
                    "cases_since_2023": int(row.get("Cases since 2023") or 0),
                    "exact_before": row["Confirmed owner"] in before_alias_names,
                    "by_key_before": row["Match key"] in before_alias_keys,
                    "exact": row["Confirmed owner"] in after_alias_names,
                    "by_key": row["Match key"] in after_alias_keys,
                })

    grade_rows = []
    for group_id in sorted(set(before_grades) | set(after_grades)):
        b, a = before_grades.get(group_id), after_grades.get(group_id)
        if b is None:
            continue  # new landlord, reported separately
        if b != a:
            grade_rows.append({"group_id": group_id, "owner": name_of_group.get(group_id)
                               or groups_with_parcels.get(group_id, ("",))[0],
                               "before": b or "(none)", "after": a or "(none)",
                               "parcels_before": before_parcels_per_group.get(group_id, 0),
                               "parcels_after": after_parcels_per_group.get(group_id, 0)})

    def score(letter):
        if not letter or letter == "(none)":
            return None
        base = "FDCBA".index(letter[0])
        return base + (0.33 if letter.endswith("+") else -0.33 if letter.endswith("-") else 0)

    for r in grade_rows:
        b, a = score(r["before"]), score(r["after"])
        r["change"] = round(a - b, 2) if a is not None and b is not None else ""
    movers = sorted((r for r in grade_rows if r["change"] != ""), key=lambda r: -abs(r["change"]))

    likely_same = [dict(r) for r in changed_parcels
                   if person_words(r["old_owner"]) & person_words(r["new_owner"])
                   or (loose_key(r["old_owner"]) and loose_key(r["old_owner"]) == loose_key(r["new_owner"]))]
    new_landlord_grades = Counter(after_grades.get(g, "(none)")[:1] for g in after_grades if g not in before_grades)

    # Files
    rd = args.report_dir
    write_csv(os.path.join(rd, "review-owner-changes-sharing-a-name.csv"), likely_same,
              ["parcel_id", "address", "old_group", "old_owner", "new_group", "new_owner"])
    write_csv(os.path.join(rd, "parcels-owner-changed.csv"), changed_parcels,
              ["parcel_id", "address", "old_group", "old_owner", "new_group", "new_owner"])
    write_csv(os.path.join(rd, "aliases-added.csv"), alias_inserts, ["name", "group_id"])
    write_csv(os.path.join(rd, "landlords-added.csv"), new_landlords, ["name", "address", "group_id"])
    write_csv(os.path.join(rd, "groups-lost-all-parcels.csv"),
              [{"group_id": g, "owner": name_of_group.get(g), "parcels_before": before_parcels_per_group[g]}
               for g in lost_all], ["group_id", "owner", "parcels_before"])
    write_csv(os.path.join(rd, "retired-parcels.csv"), retired, ["parcel_id", "property_id", "group_id", "owner"])
    write_csv(os.path.join(rd, "grade-changes.csv"), movers + [r for r in grade_rows if r["change"] == ""],
              ["group_id", "owner", "before", "after", "change", "parcels_before", "parcels_after"])
    write_csv(os.path.join(rd, "review-near-duplicates.csv"), near_duplicates(owners, alias_rows),
              ["loose_key", "groups", "names"])
    write_csv(os.path.join(rd, "review-other.csv"), review, ["type", "owner", "detail", "chosen_group"])
    if unlinked_report:
        write_csv(os.path.join(rd, "unlinked-owners-after.csv"), unlinked_report,
                  ["key", "owner", "cases_since_2023", "exact_before", "by_key_before", "exact", "by_key"])

    gained_by_group = Counter(after_links[i][0] for i in gained)
    top_gain = [(name_of_group.get(g) or groups_with_parcels.get(g, ("?",))[0], n)
                for g, n in gained_by_group.most_common(10)]
    grade_shift = Counter((r["before"][:1], r["after"][:1]) for r in grade_rows)

    lines = [
        "Source file:                %s" % args.parcels,
        "Rows in file:               %d" % total_rows,
    ] + ["  %-26s %d" % (k + ":", v) for k, v in sorted(stats.items())] + [
        "Parcels on site before:     %d" % len(before_group_of_parcel),
        "Parcels on site after:      %d (%d updated, %d added, %d %s)" % (
            len(updates) + len(inserts) + (len(retired) if args.keep_retired else 0), len(updates), len(inserts),
            len(retired), "kept, no longer on roll" if args.keep_retired else "removed, no longer on roll"),
        "Duplicate property rows removed: %d" % (len(duplicate_ids) if not args.keep_retired else 0),
        "Parcels whose owner group changed: %d (%d of them old and new owner share a name word; "
        "review-owner-changes-sharing-a-name.csv)" % (len(changed_parcels), len(likely_same)),
        "Landlord groups with parcels: %d before, %d after" % (len(before_parcels_per_group),
                                                              len(after_parcels_per_group)),
        "New landlord groups:        %d (landlord rows added: %d)" % (len(new_groups), len(new_landlords)),
        "Groups that lost every parcel (kept): %d" % len(lost_all),
        "Aliases added:              %d (existing aliases changed or deleted: 0)" % len(alias_inserts),
        "Eviction cases linked, past year:  %d -> %d" % (count(before_links, one_year_ago),
                                                          count(after_links, one_year_ago)),
        "Eviction cases linked, since 2023: %d -> %d" % (count(before_links, SINCE_2023),
                                                          count(after_links, SINCE_2023)),
        "Eviction cases linked, all:        %d -> %d (newly linked %d, stopped linking %d, moved group %d)" % (
            len(before_links), len(after_links), len(gained), len(stopped), len(regrouped)),
    ]
    if unlinked_report:
        exact = [r for r in unlinked_report if r["exact"]]
        keyed = [r for r in unlinked_report if r["by_key"]]
        lines.append("unlinked-owners.csv before: %d exact alias, %d by key" % (
            sum(1 for r in unlinked_report if r["exact_before"]), sum(1 for r in unlinked_report if r["by_key_before"])))
        lines.append("unlinked-owners.csv: %d of %d owners now have the exact alias (%d cases since 2023); "
                     "%d (%d cases) match by key and link after the next eviction load" % (
                         len(exact), len(unlinked_report), sum(r["cases_since_2023"] for r in exact),
                         len(keyed), sum(r["cases_since_2023"] for r in keyed)))
    if top_gain:
        lines.append("Most newly linked cases:")
        lines += ["    %4d  %s" % (n, name) for name, n in top_gain]
    lines.append("Overall grades changed: %d of %d existing landlords" % (len(grade_rows), len(before_grades)))
    lines += ["    %s -> %s: %d" % (b or "-", a or "-", n) for (b, a), n in sorted(grade_shift.items())]
    if movers:
        lines.append("Biggest grade movers:")
        lines += ["    %-3s -> %-3s %s (%d -> %d parcels)" % (
            r["before"], r["after"], r["owner"], r["parcels_before"], r["parcels_after"]) for r in movers[:15]]
    lines.append("New landlords' grades: " + ", ".join("%s %d" % kv for kv in sorted(new_landlord_grades.items())))
    lines.append("Review files: %d near-duplicate name sets, %d other items" % (
        len(near_duplicates(owners, alias_rows)), len(review)))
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
    parser = argparse.ArgumentParser(description="Refresh landlords, properties and aliases from NYS parcel data")
    parser.add_argument("--parcels", required=True, help="CSV from fetch_nys_parcels.py")
    parser.add_argument("--groupings", default="data/albany_owner_groups_with_properties_2023_03_23.csv")
    parser.add_argument("--geocoding", default="data/albany_properties_lat_lon.csv",
                        help="Fallback coordinates by parcel_id")
    parser.add_argument("--unlinked", default="refresh-work/unlinked-owners.csv",
                        help="Optional list of court owners not on the site, to count how many now link")
    parser.add_argument("--report-dir", default="refresh-work/owner-refresh-report")
    parser.add_argument("--keep-retired", action="store_true", help="Keep parcels that are no longer on the roll")
    parser.add_argument("--apply", action="store_true", help="Write the changes (default: dry run)")
    parser.add_argument("--force", action="store_true", help="Write even if a check fails")
    args = parser.parse_args()

    host = urlparse(app.config["SQLALCHEMY_DATABASE_URI"]).hostname or ""
    print("Database: %s" % ("local (%s)" % host if host in ("localhost", "127.0.0.1", "::1", "")
                            else "REMOTE"))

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
