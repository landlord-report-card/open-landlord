"""Refresh owners, properties and aliases from the city's Tolemi property export.

Usage:
    python populate_owners.py --groupings owner-groups-corrected.csv --splits group-splits.csv
    python populate_owners.py --groupings ... --splits ... --apply    # check, then write

By default this reads the newest data/tolemi-city-YYYY-MM-DD.csv, the city's Tolemi
export saved by fetch_city_export.py (Parcel ID, Address, Zip Code, Current Use,
Owner_1, OwnAddr_1, ...). --city names another file, which can also be the NYS parcel
file from fetch_nys_parcels.py. Everything happens in one transaction: the dry run
makes the changes, measures them, and rolls back.

What it does
- Keeps residential parcels only (RESIDENTIAL_USES); vacant land, parking, offices,
  government, religious and other non-residential parcels are left out.
  --keep-rop-parcels also keeps any parcel that has had an ROP case (off by default).
- Each parcel's first owner is the owner. "Last, First" names become "First Last".
- Names are kept separate unless there is a solid tie. A new owner name joins an
  existing landlord group only when its key (capitals, letters and digits only) equals
  the key of a name already in that group: a site alias, or a name in the --groupings
  file. Otherwise it gets its own group, the sha256 of the cleaned name, as in
  populate_db.py, so IDs stay stable. Differently spelled names, co-owners and shared
  addresses never join; they go to review CSVs for a person to check.
- The site comes before the grouping file: when the site holds a key in one group, that
  is the group, even if the file has another. The file only places names the site lacks.
- A key the site holds in more than one group is never guessed. A name spelled exactly
  like a site alias stays with that alias; any other spelling gets a group of its own.
- All of these are listed in review-other.csv.
- --groupings takes the corrected grouping file only. The original 2023 file chained
  unrelated owners together, so it is refused.
- --splits takes group-splits.csv, the names a person separated. It is only a check:
  the run fails if two separated names would end up in one group.
- Existing aliases and landlords are never changed or deleted, so court cases keep
  linking to the landlord that filed them, even after a sale.
- --former-owners adds the owner names from an older roll (the NYS file) as extra
  aliases, without moving any parcels, so former owners' court cases can link.
- A court spelling (eviction matched_name) that is no alias but has the same key as an
  owner name is added as an alias of that owner.
- The site links cases by eviction.group_id, which this script does not write. It
  reports what link_eviction_groups.py would change: run that after --apply.
- One property row per kept parcel. A parcel already on the site keeps its property
  id, so /api/properties/<id> links keep working. Other parcels are removed
  (listed in removed-parcels.csv).

The write stops when the new file has fewer than 90% of the current parcels, more than
2% of its rows lack an owner or parcel ID, a court case would stop linking (now or at
the next eviction load), separated names would rejoin, or a name would newly be in two
groups, unless --force.
"""
import argparse
import csv
import glob
import io
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from urllib.parse import urlparse

import usaddress
from sqlalchemy import Integer, MetaData, Table, bindparam, delete, func, insert, select, text, update

import constants
from app import app
from link_eviction_groups import has_group_column, in_past_year, plan_links
from models import db, CodeCase, DataLoad, Eviction, sync_data_load_id_sequence
from populate_evictions import GroupLookup, name_key

MIN_SHARE_OF_EXISTING = 0.90
MAX_MISSING_SHARE = 0.02
NAME_MAX = 80
SINCE_2023 = date(2023, 1, 1)
CITY_EXPORTS = "data/tolemi-city-*.csv"
CITY_EXPORT_MAX_AGE = 7  # days before the report suggests a fresh download
ORIGINAL_GROUPINGS = "albany_owner_groups_with_properties_2023_03_23.csv"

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
    """One parcel as {parcel_id, owner, mail, street, full_street, zip, use, house_number, lat, lon}.

    The city writes most streets twice, "399 STATE ST - 399 State St - Unit 605, Albany, NY, 12210".
    street is the first half, used for matching. full_street keeps both, because sometimes only the
    second has the unit number, or the two differ. The website shows it once (frontend/src/address.js)."""
    if kind == "nys":
        mail_street = (row.get("MAIL_ADDR") or "").strip() or (row.get("PO_BOX") or "").strip()
        tail = " ".join(p for p in ((row.get("MAIL_STATE") or "").strip(), (row.get("MAIL_ZIP") or "").strip()) if p)
        mail = ", ".join(p for p in (mail_street, (row.get("MAIL_CITY") or "").strip(), tail) if p) or None
        street = (row.get("PARCEL_ADDR") or "").strip().upper()
        return {
            "parcel_id": (row.get("PRINT_KEY") or "").strip(),
            "owner": (row.get("PRIMARY_OWNER") or "").strip(),
            "mail": mail, "street": street, "full_street": street,
            "zip": (row.get("LOC_ZIP") or "").strip(),
            "use": current_use_from_class(row.get("PROP_CLASS")),
            "house_number": (row.get("LOC_ST_NBR") or "").strip(),
            "lat": as_float(row.get("LATITUDE")), "lon": as_float(row.get("LONGITUDE")),
        }
    full_street = re.sub(r",\s*Albany\b.*$", "", strip_excel(row.get("Address")), flags=re.I).strip()
    street = strip_excel(row.get("Address")).split(" - ")[0].strip().upper()
    number = re.match(r"^(\d+[A-Z]?(?:[-/.]\d+[A-Z]?)?)\s", street)
    return {
        "parcel_id": strip_excel(row.get("Parcel ID")),
        "owner": strip_excel(row.get("Owner_1")),
        "mail": strip_excel(row.get("OwnAddr_1")) or None,
        "street": street, "full_street": full_street, "zip": strip_excel(row.get("Zip Code")),
        "use": strip_excel(row.get("Current Use")),
        "house_number": number.group(1) if number else "",
        "lat": None, "lon": None,
    }


def newest_city_export(pattern=CITY_EXPORTS):
    """The export with the latest date in its file name, or None."""
    dated = [(m.group(1), f) for f in glob.glob(pattern)
             for m in [re.search(r"(\d{4}-\d{2}-\d{2})\.csv$", f)] if m]
    return max(dated)[1] if dated else None


def export_age(filename, today=None):
    """Days since the date in an export's file name, or None when it has no date."""
    match = re.search(r"(\d{4}-\d{2}-\d{2})\.csv$", filename)
    if not match:
        return None
    return ((today or date.today()) - datetime.strptime(match.group(1), "%Y-%m-%d").date()).days


def read_groupings(filename):
    """key -> group_id from the corrected grouping file. Raises ValueError for the original
    2023 file, and for a file that puts one key in several groups."""
    if not filename:
        return {}
    if os.path.basename(filename).lower() == ORIGINAL_GROUPINGS:
        raise ValueError("%s is the original 2023 grouping file, which joins unrelated owners. "
                         "Use the corrected file." % filename)
    groups_of_key = defaultdict(set)
    with open(filename, "r", encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            key = name_key(row["name"])
            if key and row["group_id"]:
                groups_of_key[key].add(row["group_id"])
    repeated = sorted(k for k, groups in groups_of_key.items() if len(groups) > 1)
    if repeated:
        raise ValueError("%d names are in more than one group in %s: %s" % (
            len(repeated), filename, ", ".join(repeated[:10])))
    return {key: groups.pop() for key, groups in groups_of_key.items()}


def read_splits(filename):
    """key -> new_group_id for every name in group-splits.csv."""
    if not filename:
        return {}
    with open(filename, "r", encoding="utf-8-sig", newline="") as file:
        return {name_key(row["name"]): row["new_group_id"] for row in csv.DictReader(file) if name_key(row["name"])}


def rejoined_splits(splits, aliases):
    """Groups that hold names a person separated: [(group_id, [names])]."""
    parts, names = defaultdict(set), defaultdict(set)
    for name, group_id in aliases:
        part = splits.get(name_key(name))
        if part and group_id:
            parts[group_id].add(part)
            names[group_id].add(name)
    return sorted((g, sorted(names[g])) for g, p in parts.items() if len(p) > 1)


def keys_in_two_groups(aliases):
    """Keys whose spellings are in more than one group."""
    groups = defaultdict(set)
    for name, group_id in aliases:
        if group_id and name_key(name):
            groups[name_key(name)].add(group_id)
    return {key for key, found in groups.items() if len(found) > 1}


def read_coordinates(nys_filename, geocode_filename):
    """parcel_id -> (lat, lon): NYS parcel centroids first, then the geocoded address file.
    Also parcel_id -> ZIP from the geocoded addresses."""
    coords, zips = {}, {}
    if geocode_filename:
        with open(geocode_filename, "r", encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                zip_match = re.search(r"\b(\d{5})\s*$", row.get("address") or "")
                if zip_match:
                    zips[row["parcel_id"]] = zip_match.group(1)
                lat, lon = as_float(row.get("latitude")), as_float(row.get("longitude"))
                if lat is not None and lon is not None:
                    coords[row["parcel_id"]] = (lat, lon)
    if nys_filename:
        with open(nys_filename, "r", encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                lat, lon = as_float(row.get("LATITUDE")), as_float(row.get("LONGITUDE"))
                if row.get("PRINT_KEY") and lat is not None and lon is not None:
                    coords[row["PRINT_KEY"].strip()] = (lat, lon)
    return coords, zips


def read_former_owners(filename):
    """Owner names from an older roll (NYS file)."""
    if not filename:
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


def eviction_cases():
    """(id, matched_name, group_id, case_date) for every case, as link_eviction_groups.py reads them."""
    return [tuple(r) for r in db.session.execute(
        select(Eviction.id, Eviction.matched_name, Eviction.group_id, Eviction.case_date))]


def groups_at_next_load(cases, aliases):
    """{case id: group_id} as the daily eviction load would link the cases from scratch.
    Unlike link_eviction_groups.py it keeps no old links, so a key that starts to fit
    several groups would drop its cases."""
    lookup = GroupLookup(aliases)
    found = ((case_id, lookup.resolve(name)[1]) for case_id, name, _, _ in cases)
    return {case_id: group_id for case_id, group_id in found if group_id}


def rop_parcels():
    rows = db.session.query(CodeCase.parcel_id).filter(CodeCase.case_type == constants.ROP_TYPE).distinct()
    return {p for (p,) in rows if p}


def permitted_units(parcel_ids):
    """{parcel_id: units} with a current permit, for the given parcels, by the site's own rules."""
    try:
        import rental_units  # the newer unit rules, once they are on main
    except ImportError:
        two_years_ago = date.today() - timedelta(days=730)  # as utils.landlords_with_unit_count_query
        rows = db.session.query(CodeCase.parcel_id, func.sum(CodeCase.number_of_units_to_receive_rops)) \
            .filter(CodeCase.final_date >= two_years_ago, CodeCase.case_type == constants.ROP_TYPE,
                    CodeCase.case_status == "Closed", CodeCase.number_of_units_to_receive_rops > 0) \
            .group_by(CodeCase.parcel_id)
        return {p: int(n) for p, n in rows if p in parcel_ids}
    cases = db.session.query(CodeCase).filter(CodeCase.case_type == constants.ROP_TYPE).all()
    counted = rental_units.units_by_parcel([c for c in cases if c.parcel_id in parcel_ids])
    return {p: u.units for p, u in counted.items() if u.units}


##########################################
# The refresh
##########################################

class Owners:
    """Resolves owner names to landlord groups without ever changing an existing alias."""

    def __init__(self, alias_rows, landlord_rows, groupings):
        self.alias_by_key = defaultdict(list)
        self.groups_of_name = defaultdict(set)
        for name, group_id in alias_rows:
            if group_id:
                self.alias_by_key[name_key(name)].append((name, group_id))
                self.groups_of_name[name].add(group_id)
        self.alias_names = {n for n, _ in alias_rows}
        self.landlord_name = {g: n for n, g in landlord_rows}
        self.groupings = groupings
        self.cache = {}
        self.new_aliases = {}   # name -> (group_id, why)
        self.review = []

    def site_groups(self, key):
        return {g for _, g in self.alias_by_key.get(key, [])}

    def groups_for(self, *keys):
        """The groups a name is tied to: more than one means nothing settles it.
        The keys are spellings of one name, the city's own first. The first one the site
        has decides; the grouping file counts only when the site has none of them."""
        for key in keys:
            if self.site_groups(key):
                return self.site_groups(key)
        return {self.groupings[key] for key in keys if key in self.groupings}

    def every_group(self, *keys):
        return {g for key in keys for g in self.site_groups(key)} | {
            self.groupings[key] for key in keys if key in self.groupings}

    def shown_name(self, group_id, keys, default):
        names = sorted(n for key in keys for n, g in self.alias_by_key.get(key, []) if g == group_id)
        if not names:
            return default
        return self.landlord_name.get(group_id) if self.landlord_name.get(group_id) in names else names[0]

    def flag(self, kind, label, keys, chosen):
        sites = ["%s -> %s" % (n, g) for key in keys for n, g in self.alias_by_key.get(key, [])]
        files = ["grouping file -> %s" % self.groupings[key] for key in keys if key in self.groupings]
        self.review.append({"type": kind, "name": label, "detail": "; ".join(sites + files), "chosen_group": chosen})

    def add_alias(self, name, group_id, why):
        name = name[:NAME_MAX].strip()
        if not name or name in self.alias_names:
            return
        self.alias_names.add(name)
        self.groups_of_name[name].add(group_id)
        self.new_aliases[name] = (group_id, why)
        self.alias_by_key[name_key(name)].append((name, group_id))

    def resolve(self, raw, why="owner"):
        """(group_id, display name, how) for an owner name; adds an alias for a new owner."""
        if raw in self.cache:
            return self.cache[raw]
        display = display_name(raw)
        keys = list(dict.fromkeys(k for k in (name_key(raw), name_key(display)) if k))
        exact = self.groups_of_name.get(display, set()) | self.groups_of_name.get(raw, set())
        tied, every = self.groups_for(*keys), self.every_group(*keys)
        default = display[:NAME_MAX].strip()
        if len(exact) == 1:
            group_id = next(iter(exact))
            if len(every) > 1:
                self.flag("same key in several groups: kept with the alias spelled exactly like it",
                          display, keys, group_id)
            result = (group_id, self.shown_name(group_id, keys, default), "existing alias")
        elif len(tied) > 1:
            # Never pick one. Its own group, and not one of theirs even when the hash is the same.
            group_id = sha256(clean_name(display).encode("utf-8")).hexdigest()
            if group_id in every:
                group_id = sha256(("separate:" + display).encode("utf-8")).hexdigest()
            self.flag("same key in several groups: given its own group", display, keys, group_id)
            self.add_alias(display, group_id, why)
            result = (group_id, default, "own group, key in several groups")
        elif tied:
            group_id = next(iter(tied))
            if len(every) > 1:
                self.flag("same key in several groups: kept with the site's group", display, keys, group_id)
            on_site = any(self.alias_by_key.get(k) for k in keys)
            result = (group_id, self.shown_name(group_id, keys, default),
                      "existing alias" if on_site else "grouping file")
            if not on_site:
                self.add_alias(display, group_id, why)
        else:
            group_id = sha256(clean_name(display).encode("utf-8")).hexdigest()
            result = (group_id, default, "new")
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


def as_day(value):
    """Production stores case_date as a DATE, SQLite as a datetime."""
    return value.date() if isinstance(value, datetime) else value


def write_csv(path, rows, fields):
    with open(path, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def refresh(args):
    raw_rows, kind = read_rows(args.parcels)
    parcels = [normalize(r, kind) for r in raw_rows]
    groupings, splits = read_groupings(args.groupings), read_splits(args.splits)
    coords, geocoded_zips = read_coordinates(args.coords, args.geocoding)
    former = read_former_owners(args.former_owners)
    os.makedirs(args.report_dir, exist_ok=True)

    prop_t, alias_t, landlord_t = reflect("property"), reflect("alias"), reflect("landlord")
    prop_cols = set(prop_t.c.keys())
    house_col = prop_t.c.get("house_number")
    int_house_number = house_col is not None and isinstance(house_col.type, Integer)

    session = db.session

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
    court_cases = eviction_cases()
    before_next_load = groups_at_next_load(court_cases, alias_rows)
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
    owners = Owners(alias_rows, landlord_rows, groupings)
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
        owners.resolve(raw, why="former owner")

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
            groups = owners.groups_for(key)
            if len(groups) == 1:
                target = groups.pop()
            else:
                owners.flag("court spelling matches several groups: not linked", matched_name, [key], "")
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
        address = ", ".join(x for x in (p["full_street"], "Albany", "NY", zip_code) if x)
        lat, lon = p["lat"], p["lon"]
        if lat is None or lon is None:
            old = current_row.get(id_of_parcel.get(parcel_id), {})
            lat, lon = coords.get(parcel_id) or (old.get("latitude"), old.get("longitude"))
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
    if args.apply:
        DataLoad.__table__.create(session.connection(), checkfirst=True)
        sync_data_load_id_sequence(session)
        session.add(DataLoad(dataset="owners", loaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
                             row_count=len(assignments), source=os.path.basename(args.parcels)[-250:]))
    session.flush()

    # After
    after_parcels_per_group = Counter(g for _, g, _ in assignments)
    after_aliases = [tuple(r) for r in session.execute(select(alias_t.c.name, alias_t.c.group_id))]
    landlord_groups_after = {g for (g,) in session.execute(select(landlord_t.c.group_id))}

    # Court cases. The site shows a case on a landlord's page through eviction.group_id.
    day_of = {case_id: as_day(day) for case_id, _, _, day in court_cases}
    name_of_case = {case_id: name for case_id, name, _, _ in court_cases}
    before_links = {case_id: g for case_id, _, g, _ in court_cases if g}
    stopped = [c for c, g in before_links.items() if g in landlord_groups and g not in landlord_groups_after]
    relinks, _ = plan_links(court_cases, after_aliases)
    after_links = dict(before_links)
    after_links.update(relinks)
    newly_linked = [c for c in relinks if c not in before_links]
    moved_links = [c for c in relinks if c in before_links]
    no_page = [c for c in newly_linked if after_links[c] not in landlord_groups_after]
    after_next_load = groups_at_next_load(court_cases, after_aliases)
    lost_at_next_load = [c for c in before_next_load if c not in after_next_load]

    def count(links, since=None):
        if since is None:
            return sum(1 for c in links if in_past_year(day_of[c]))
        return sum(1 for c in links if day_of[c] is not None and day_of[c] >= since)

    lost_all = sorted(g for g in before_parcels_per_group if g not in after_parcels_per_group)
    new_groups = sorted(g for g in after_parcels_per_group if g not in before_parcels_per_group
                        and g not in landlord_groups)

    rejoined = rejoined_splits(splits, after_aliases)
    in_two = keys_in_two_groups(after_aliases)
    newly_in_two = sorted(in_two - keys_in_two_groups(alias_rows))
    # Names whose group on the site is not the one in the grouping file.
    file_differs = sorted({n for n, g in alias_rows if g and groupings.get(name_key(n), g) != g})

    unlinked_report = []
    if args.unlinked and os.path.exists(args.unlinked):
        before_names = {n for n, _ in alias_rows}
        after_names = {n for n, _ in after_aliases}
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
    write_csv(os.path.join(rd, "eviction-relinks.csv"),
              [{"owner": name_of_case[c], "old_group": before_links.get(c), "new_group": g,
                "case_date": day_of[c]} for c, g in sorted(relinks.items())],
              ["owner", "old_group", "new_group", "case_date"])
    write_csv(os.path.join(rd, "review-near-duplicates.csv"), review_dupes, ["kind", "key", "groups", "names"])
    write_csv(os.path.join(rd, "review-other.csv"), owners.review, ["type", "name", "detail", "chosen_group"])
    if unlinked_report:
        write_csv(os.path.join(rd, "unlinked-owners-after.csv"), unlinked_report,
                  ["key", "owner", "cases_since_2023", "cases_past_year", "exact_before", "by_key_before",
                   "exact", "by_key"])

    gained_by_group = Counter(after_links[c] for c in newly_linked)
    alias_group_name = {}
    for n, (g, _) in owners.new_aliases.items():
        alias_group_name.setdefault(g, n)
    top_gain = [(name_of_group.get(g) or alias_group_name.get(g, "?"), n) for g, n in gained_by_group.most_common(10)]
    why = Counter(w for _, (_, w) in owners.new_aliases.items())

    lines = [
        "Source file:                %s (%s format)" % (args.parcels, kind),
        "Grouping file:              %s" % (args.groupings or "none: only site aliases can tie a name to a group"),
        "Splits checked:             %s" % ("%d names in %s" % (len(splits), args.splits) if splits else "none"),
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
        "Eviction cases linked by group, now (the refresh does not change these):",
        "    all %d, since 2023 %d, past year %d" % (
            len(before_links), count(before_links, SINCE_2023), count(before_links)),
        "Eviction cases linked after link_eviction_groups.py --apply:",
        "    all %d, since 2023 %d, past year %d (%d new links from %d court owners, %d moved to another group)" % (
            len(after_links), count(after_links, SINCE_2023), count(after_links), len(newly_linked),
            len({name_of_case[c] for c in newly_linked}), len(moved_links)),
        "Eviction cases that would stop linking: %d now, %d at the next eviction load" % (
            len(stopped), len(lost_at_next_load)),
        "Names in more than one group: %d (%d new)" % (len(in_two), len(newly_in_two)),
    ]
    if keep_rop:
        kept_for_rop = {p["parcel_id"] for p in kept if p["use"] not in RESIDENTIAL_USES and p["parcel_id"] in keep_rop}
        units = permitted_units(kept_for_rop)
        lines.append("Non-residential parcels kept for an ROP case: %d (%d with a current permit, %d permitted units)" % (
            len(kept_for_rop), len(units), sum(units.values())))
    age = export_age(args.parcels)
    if age is not None and age > CITY_EXPORT_MAX_AGE:
        lines.append("Note: the city export is %d days old. Run fetch_city_export.py for a fresh one." % age)
    if file_differs:
        lines.append("Note: %d site names are in a different group than in the grouping file, e.g. %s" % (
            len(file_differs), "; ".join(file_differs[:3])))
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
    lines.append("Review files: %d near-duplicate sets, %d other items" % (len(review_dupes), len(owners.review)))
    if stopped:
        failures.append("%d eviction cases would stop linking." % len(stopped))
    if lost_at_next_load:
        failures.append("%d eviction cases would stop linking at the next eviction load." % len(lost_at_next_load))
    if no_page:
        failures.append("%d eviction cases would link to a group with no landlord page." % len(no_page))
    for group_id, names in rejoined:
        failures.append("Separated names are in one group again (%s): %s" % (group_id, "; ".join(names)))
    if newly_in_two:
        failures.append("%d names would newly be in more than one group: %s" % (
            len(newly_in_two), ", ".join(newly_in_two[:10])))
    for failure in failures:
        lines.append("Check failed: %s" % failure)

    report = "\n".join(lines)
    with open(os.path.join(rd, "impact-summary.txt"), "w", encoding="utf-8") as file:
        file.write(report + "\n")
    print(report)
    return failures


def main():
    parser = argparse.ArgumentParser(description="Refresh landlords, properties and aliases from a parcel owner file")
    parser.add_argument("--city", "--parcels", dest="parcels", default=None,
                        help="City Tolemi export, or NYS file (default: the newest %s)" % CITY_EXPORTS)
    parser.add_argument("--former-owners", default="data/nys_parcels_albany_city_2025.csv",
                        help="Older roll whose owner names are added as aliases only ('' to skip)")
    parser.add_argument("--coords", default="data/nys_parcels_albany_city_2025.csv",
                        help="NYS file with parcel centroids")
    parser.add_argument("--geocoding", default="data/albany_properties_lat_lon.csv",
                        help="Fallback coordinates by parcel_id")
    parser.add_argument("--groupings", default="", help="Corrected grouping file. The original 2023 file is refused")
    parser.add_argument("--splits", default="",
                        help="group-splits.csv: fail if names separated there would share a group (check only)")
    parser.add_argument("--unlinked", default="refresh-work/unlinked-owners.csv",
                        help="Optional list of court owners not on the site, to count how many now link")
    parser.add_argument("--report-dir", default="refresh-work/owner-refresh-report")
    parser.add_argument("--all-uses", action="store_true", help="Keep non-residential parcels too")
    parser.add_argument("--keep-rop-parcels", action="store_true",
                        help="Also keep non-residential parcels that have had an ROP case")
    parser.add_argument("--allow-remote", action="store_true",
                        help="Needed with --apply when the database is not on this machine")
    parser.add_argument("--apply", action="store_true", help="Write the changes (default: dry run)")
    parser.add_argument("--force", action="store_true", help="Write even if a check fails")
    args = parser.parse_args()
    args.parcels = args.parcels or newest_city_export()
    if not args.parcels:
        print("Stopped: no %s found. Name a file with --city." % CITY_EXPORTS)
        return 1
    for path in (args.parcels, args.groupings, args.splits, args.former_owners, args.coords, args.geocoding):
        if path and not os.path.exists(path):
            print("Stopped: %s not found." % path)
            return 1

    host = urlparse(app.config["SQLALCHEMY_DATABASE_URI"]).hostname or ""
    local = host in ("localhost", "127.0.0.1", "::1")
    print("Database host: %s" % (host if local else "REMOTE (not shown)"))
    if args.apply and not local and not args.allow_remote:
        print("Stopped: --apply on a database that is not on this machine also needs --allow-remote.")
        return 1

    with app.app_context():
        if not has_group_column():
            print("Stopped: the eviction table has no group_id column. Run link_eviction_groups.py first.")
            return 1
        try:
            failures = refresh(args)
        except ValueError as err:
            db.session.rollback()
            print("Stopped: %s" % err)
            return 1
        if not args.apply:
            db.session.rollback()
            print("Dry run: nothing was changed. Reports in %s" % args.report_dir)
            return 1 if failures else 0
        if failures and not args.force:
            db.session.rollback()
            print("Stopped: nothing was changed. Rerun with --force after reading the report.")
            return 1
        db.session.commit()
        print("Committed. Now run link_eviction_groups.py to link the court cases.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
