from decimal import Decimal
from datetime import date, datetime, timedelta
from models import db, Landlord, Property, Alias, Eviction, CodeCase, CodeViolation, LandlordRedirect, Ownership
from collections import defaultdict
from sqlalchemy.sql import func
from sqlalchemy import and_, case, or_
from sqlalchemy.exc import SQLAlchemyError
from num2words import num2words
import usaddress
import re
import constants
import math
import ownership
import rental_units
import utils
import statistics
import time


class PaginatedResults:
    def __init__(self, items, total):
        self.items = items
        self.total = total


_cache = {}


def cached(name, work_out):
    """work_out(), or its last result if this process worked it out under CACHE_SECONDS ago."""
    if not constants.CACHE_SECONDS:
        return work_out()
    kept = _cache.get(name)
    if kept is None or time.monotonic() - kept[0] >= constants.CACHE_SECONDS or kept[1] != date.today():
        kept = _cache[name] = (time.monotonic(), date.today(), work_out())
    return kept[2]


def get_landlord(landlord_id):
    return Landlord.query.filter_by(id=landlord_id).first()


def get_all_aliases(landlord_id):
    return Alias.query.filter_by(landlord_id=landlord_id).all()

def get_all_properties_dict(landlord_id):
    properties = Property.query.filter(Property.owner_id == landlord_id).all()
    return [prop.as_dict() for prop in properties]


def get_landlord_stats(landlord_id, properties_list, city_average_stats):
    landlord_stats = Landlord.query.get(landlord_id)

    landlord_stats = landlord_stats.as_dict()
    landlord_stats = add_grade_and_color(landlord_stats, city_average_stats)
    landlord_stats = replace_none_with_zero(landlord_stats)

    return landlord_stats


def get_enriched_landlord(landlord_id):
    landlord = get_landlord(landlord_id).as_dict()
    landlord = replace_none_with_zero(landlord)
    return landlord

def add_grade_and_color(landlord_stats, average_stats):
    """Add each component's grade. They are None for a landlord with no unit count to divide by."""
    total_cases = sum(landlord_stats[f"{component}_count"] for component in constants.GRADE_COMPONENTS)
    single_case_grade = constants.SINGLE_CASE_WORST_GRADE if total_cases == 1 else None
    for component in constants.GRADE_COMPONENTS:
        if landlord_stats[f"{component}_per_unit"] is None:
            for field in ("color", "grade", "grade_value"):
                landlord_stats[f"{component}_{field}"] = None
            continue
        grade_and_color = get_stats_grade_and_color(landlord_stats[f"{component}_per_unit"],
                                                    average_stats[f"mean_{component}_per_unit"], 
                                                    average_stats[f"std_dev_{component}"])
        if single_case_grade and grade_and_color["value"] < single_case_grade["value"]:
            grade_and_color = single_case_grade

        landlord_stats["{}_color".format(component)] = grade_and_color["color"]
        landlord_stats["{}_grade".format(component)] = grade_and_color["grade"]
        landlord_stats["{}_grade_value".format(component)] = grade_and_color["value"]
    return landlord_stats


def replace_none_with_zero(some_dict):
    return { k: (0 if v is None else v) for k, v in some_dict.items() }


def get_std_devs(value, average, std_dev):
    if value is None:
        value = 0.0
    return (average - value) / std_dev


def safe_stdev(values):
    """Standard deviation, or None when it cannot be used to compare owners.

    statistics.stdev needs at least two values, and a spread of zero would
    cause a division by zero when grading. Both happen when little recent
    data is loaded, for example when evictions or code cases stop arriving.
    """
    if len(values) < 2:
        return None
    std_dev = statistics.stdev(values)
    if not std_dev:
        return None
    return std_dev


def get_grade_and_color_from_std_devs(std_devs):
    if std_devs <= -1.5:
        return constants.GRADE_F
    elif std_devs <= -.5:
        return constants.GRADE_D
    elif std_devs >= 1.5:
        return constants.GRADE_A
    elif std_devs >= 0.5:
        return constants.GRADE_B
    else:
        return constants.GRADE_C


def get_letter_grade_and_color(value):
    base = math.floor(value)
    if base == 0:
        letter = "F"
    elif base == 1:
        letter = "D"
    elif base == 2:
        letter = "C"
    elif base == 3:
        letter = "B"
    else:
        letter = "A"

    remainder = value - base
    if remainder < (1.0/3.0):
        modifier = "-"
    elif remainder > (2.0/3.0):
        modifier = "+"
    else:
        modifier = ""

    # No modifiers for F or A
    if letter == "F" or letter == "A":
        modifier = ""

    return {"grade": "{}{}".format(letter, modifier), "color":constants.GRADE_COLORS[letter]}

def calculate_landlord_score(stats):
    if any(stats["{}_grade_value".format(component)] is None for component in constants.GRADE_COMPONENTS):
        return {"grade": None, "color": None}

    total_score = 0
    has_failing_grade = False
    for component in constants.GRADE_COMPONENTS:
        component_score = stats["{}_grade_value".format(component)]
        total_score = total_score + component_score
        if component_score < 2:
            has_failing_grade = True

    grade_score = float(total_score) / len(constants.GRADE_COMPONENTS)

    # If there is a failing component (e.g. a D or F), then the max overall grade should be C
    if has_failing_grade and grade_score >= 3.0:
        grade_score = 2.5

    return get_letter_grade_and_color(grade_score)



def get_stats_grade_and_color(value, average, std_dev):
    if value == 0 or value is None:
        return constants.GRADE_A

    # Too few owners have cases to compare against, so give a neutral grade
    # instead of crashing the page.
    if not std_dev:
        return constants.GRADE_C

    std_devs = get_std_devs(value, average, std_dev)
    grade_and_color = get_grade_and_color_from_std_devs(std_devs)
    return grade_and_color

def one_year_ago():
    return date.today() - timedelta(days=365)


def use_ownership_history():
    """True when cases and units go to the owner at the time: the setting is on and history is loaded."""
    if not constants.GRADE_BY_OWNER_AT_THE_TIME:
        return False
    try:
        return db.session.query(Ownership.id).first() is not None
    except SQLAlchemyError:
        db.session.rollback()  # no ownership table yet
        return False


def permit_cases_query(as_of=None):
    """The permit cases that decide unit counts: every closed permit still in date, or in
    the year after it ran out, on as_of (today when left out) or issued since, plus all permit
    cases of parcels that have ever been marked No Longer Rental."""
    left_program = db.session.query(CodeCase.parcel_id)\
        .filter(CodeCase.case_type == constants.ROP_TYPE)\
        .filter(CodeCase.case_status == constants.ROP_NO_LONGER_RENTAL_STATUS)
    return db.session.query(
            CodeCase.case_number, CodeCase.case_type, CodeCase.case_status, CodeCase.apply_date,
            CodeCase.final_date, CodeCase.address_line_1, CodeCase.parcel_id, CodeCase.issue_rops,
            CodeCase.number_of_residential_units_in_building, CodeCase.number_of_units_to_receive_rops,
            CodeCase.units_to_receive_an_rop)\
        .filter(CodeCase.case_type == constants.ROP_TYPE)\
        .filter(or_(
            and_(CodeCase.case_status == constants.ROP_CLOSED_STATUS,
                 CodeCase.final_date >= rental_units.permit_window_start(as_of) - timedelta(days=constants.ROP_GRACE_DAYS)),
            CodeCase.parcel_id.in_(left_program)))


class UnitsByOwner(dict):
    """Map each landlord group to {"units", "units_sold", "units_expired", "at_least", "unclear_properties", "source"}.

    source is None when the units come from city permits.

    Owners who aren't on the site have their "unlisted:" key, and parcels that aren't on the site
    are under None. city_total counts each parcel once, at its count today.
    """
    city_total = 0

    def add(self, owner, parcel, share=1, sold=False):
        if not parcel.units and not parcel.unclear_permits:
            return
        group = self.setdefault(owner, dict(NO_UNITS))
        if parcel.units:
            group["units"] = (group["units"] or 0) + parcel.units * share
            group["units_sold"] += parcel.units * share if sold else 0
            group["units_expired"] += parcel.units * share if parcel.expired_on else 0
        group["at_least"] = group["at_least"] or parcel.at_least
        group["unclear_properties"] += bool(parcel.unclear_permits)


    def use_other_sources(self):
        """Give landlords in UNITS_FROM_OTHER_SOURCES that count, in place of any from permits."""
        listed = constants.UNITS_FROM_OTHER_SOURCES
        on_site = db.session.query(Landlord.group_id).filter(Landlord.group_id.in_(list(listed))).distinct()
        for group_id, in on_site:
            self.city_total += listed[group_id]["units"] - (self.get(group_id, NO_UNITS)["units"] or 0)
            self[group_id] = {**NO_UNITS, "units": listed[group_id]["units"], "source": listed[group_id]["source"]}


NO_UNITS = {"units": None, "units_sold": 0, "units_expired": 0, "at_least": False, "unclear_properties": 0, "source": None}


def get_units_by_group():
    """Each owner's rental units. See rental_units.py for how a parcel's units are counted.

    With ownership history, an owner has the units of every property they owned in the past year,
    because their evictions and code cases from that year stay with them after a sale. A property
    they sold counts as it stood on their last day. Groups with no permitted units are left out
    unless they have a permit whose count is unclear, in which case units is None.
    """
    by_owner = UnitsByOwner()
    if not use_ownership_history():
        by_parcel = rental_units.units_by_parcel(permit_cases_query().all())
        groups = dict(db.session.query(Property.parcel_id, Property.group_id).filter(Property.parcel_id.in_(list(by_parcel))))
        for parcel_id, parcel in by_parcel.items():
            by_owner.add(groups.get(parcel_id), parcel)
            by_owner.city_total += parcel.units or 0
        by_owner.use_other_sources()
        return by_owner

    today, window_start = date.today(), one_year_ago()
    cases = defaultdict(list)
    for case in permit_cases_query(window_start).all():
        if case.parcel_id:
            cases[case.parcel_id].append(case)
    periods = defaultdict(list)
    for period in db.session.query(Ownership.parcel_id, Ownership.owner_key, Ownership.start_date, Ownership.until_date)\
            .filter(Ownership.parcel_id.in_(list(cases)))\
            .filter(or_(Ownership.until_date.is_(None), Ownership.until_date > window_start))\
            .filter(or_(Ownership.start_date.is_(None), Ownership.start_date <= today)):
        periods[period.parcel_id].append(period)
    groups = dict(db.session.query(Property.parcel_id, Property.group_id).filter(Property.parcel_id.in_(list(cases))))

    for parcel_id, parcel_cases in cases.items():
        now = rental_units.parcel_units(parcel_cases)
        by_owner.city_total += now.units or 0
        bought = owners_since(periods[parcel_id]) if parcel_id in periods else {}
        if parcel_id not in periods:
            by_owner.add(groups.get(parcel_id), now)
            continue
        for owner, last_day, share in owners_in_period(periods[parcel_id], window_start, today):
            sold = last_day < today
            parcel = rental_units.parcel_units_on(parcel_cases, last_day) if sold else now
            if parcel.expired_on and bought[owner] and bought[owner] > parcel.expired_on:
                continue  # the permit ran out under an earlier owner, so it says nothing about this one
            by_owner.add(owner, parcel, share if constants.UNITS_BY_SHARE_OF_YEAR else 1, sold)
    by_owner.use_other_sources()
    return by_owner


def owners_since(periods):
    """The first day each owner had one parcel, or None when they were there before the records."""
    since = {}
    for period in periods:
        start = period.start_date.date() if period.start_date else None
        since[period.owner_key] = min(since.get(period.owner_key, start) or date.min, start or date.min)
    return {owner: None if start == date.min else start for owner, start in since.items()}


def owners_in_period(periods, first_day, last_day):
    """Each owner of one parcel between two days, once: [(owner_key, last day owned, share of the period)]."""
    owners = {}
    length = (last_day - first_day).days + 1
    for period in periods:
        start = max(first_day, period.start_date.date()) if period.start_date else first_day
        end = min(last_day, period.until_date.date() - timedelta(days=1)) if period.until_date else last_day
        if end < start:
            continue
        latest, days = owners.get(period.owner_key, (end, 0))
        owners[period.owner_key] = (max(latest, end), days + (end - start).days + 1)
    return [(owner, end, days / length) for owner, (end, days) in owners.items()]


def get_property_permit_info(parcel_id):
    """The permit and unit fields shown on a property page."""
    cases = CodeCase.query.filter(CodeCase.parcel_id == parcel_id, CodeCase.case_type == constants.ROP_TYPE).all()
    units = rental_units.parcel_units(cases)
    permit, is_current = rental_units.permit_to_show(cases)
    return {
        "has_rop": is_current,
        "expired_rop": permit is not None and not is_current,
        "rop_expired_on": rental_units.last_valid_day(permit).isoformat() if permit and not is_current else None,
        "rop_case_id": permit.case_id if permit else None,
        "rop_case_number": permit.case_number if permit else None,
        "rop_issue_date": permit.final_date if permit else None,
        # None when a permit was issued but its count can't be read (unit_count_source "unclear").
        "unit_count": None if units.source == rental_units.SOURCE_UNCLEAR else units.units or 0,
        "unit_count_permit_expired": units.expired_on is not None,
        "unit_count_source": units.source,
        "unit_count_at_least": units.at_least,
        "unit_count_has_unclear_permit": bool(units.unclear_permits),
    }


def shown_units(units):
    """Whole units for display. Only UNITS_BY_SHARE_OF_YEAR gives fractions."""
    return units if units is None else math.ceil(units)


def unit_counts(units_by_group):
    """Map group to its unit count, for the groups that have one."""
    return {group_id: group["units"] for group_id, group in units_by_group.items() if group["units"]}


def units_for_rate(unit_count):
    """What to divide cases by, or None for a landlord who isn't graded (see UNITS_WHEN_NONE_PERMITTED)."""
    return max(unit_count, 1) if unit_count else constants.UNITS_WHEN_NONE_PERMITTED


def per_unit(count, unit_count):
    denominator = units_for_rate(unit_count)
    return None if denominator is None else count / denominator


def evictions_query():
    return Eviction.query\
        .with_entities(Eviction.group_id, func.count(Eviction.id).label('eviction_count'))\
        .filter(Eviction.case_date >= one_year_ago())\
        .filter(Eviction.group_id.isnot(None))\
        .group_by(Eviction.group_id)

def get_all_evictions_by_group_id():
    return evictions_query().all()

def get_evictions_for_group(group_id):
    value = evictions_query().filter(Eviction.group_id == group_id).first()
    if value is None:
        return 0
    return value[1]


def with_case_owner(query):
    """Join a query on CodeCase to the owner of each case. Returns (query, owner column).

    The owner is whoever owned the property when the case was opened, or the owner on the site for
    parcels without ownership history. Cases at parcels that aren't on the site are left out.
    """
    query = query.join(Property, Property.parcel_id == CodeCase.parcel_id)
    if not use_ownership_history():
        return query, Property.group_id
    query = query.outerjoin(Ownership, and_(
        Ownership.parcel_id == CodeCase.parcel_id,
        or_(Ownership.start_date.is_(None), CodeCase.apply_date >= Ownership.start_date),
        or_(Ownership.until_date.is_(None), CodeCase.apply_date < Ownership.until_date)))
    return query, func.coalesce(Ownership.owner_key, Property.group_id)


def code_violations_query(group_id=None):
    query, owner = with_case_owner(CodeCase.query)
    query = query\
        .with_entities(owner, func.count(CodeCase.case_id).label('code_violation_count'))\
        .filter(CodeCase.apply_date >= one_year_ago())\
        .filter(CodeCase.case_type == constants.CODE_VIOLATIONS_TYPE)\
        .group_by(owner)
    return query if group_id is None else query.filter(owner == group_id)

def get_all_code_violations_by_group_id():
    return code_violations_query().all()

def get_code_violations_for_group(group_id):
    value = code_violations_query(group_id).first()
    if value is None:
        return 0
    return value[1]

def _violations_query(older):
    """Code violations with their case, newest first: the past year, or everything older on record."""
    query = db.session.query(
            CodeViolation.code_violation_id, CodeViolation.code_number, CodeViolation.code_description,
            CodeViolation.status, CodeViolation.issue_date, CodeCase.case_id, CodeCase.case_number, CodeCase.apply_date, CodeCase.parcel_id)\
        .select_from(CodeViolation)\
        .join(CodeCase, CodeCase.case_id == CodeViolation.code_case_id)\
        .order_by(CodeCase.apply_date.desc(), CodeCase.case_number, CodeViolation.code_violation_id)
    if older:
        return query.filter(CodeCase.apply_date >= constants.OWNERSHIP_RECORDS_START, CodeCase.apply_date < one_year_ago())
    return query.filter(CodeCase.apply_date >= one_year_ago())


def _violation_dict(row):
    return {
        "code_violation_id": row.code_violation_id, "code_number": row.code_number,
        "code_description": row.code_description, "status": row.status,
        "case_id": row.case_id, "case_number": row.case_number,
        "case_opened": row.apply_date,  # Albany time
        "cited": row.issue_date,  # when the city formally cited it, in UTC. None when it hasn't.
    }


def _ownership_periods(parcel_ids):
    """Map each parcel to its Ownership rows, oldest first. Empty without ownership history."""
    periods = defaultdict(list)
    if parcel_ids and use_ownership_history():
        for period in Ownership.query.filter(Ownership.parcel_id.in_(list(parcel_ids))).order_by(Ownership.id):
            periods[period.parcel_id].append(period)
        for rows in periods.values():
            rows.sort(key=lambda period: period.start_date or datetime.min)
    return periods


def get_landlord_violations(group_id, older=False):
    """Violations from cases opened while this landlord owned the property, the cases their grade counts.

    since_sold: they no longer own it. ownership_changed: it changed hands around then, so the case
    could belong to the other owner. Older cases need ownership history, or they'd all go to
    the current owner.
    """
    if older and not use_ownership_history():
        return []
    query, owner = with_case_owner(_violations_query(older))
    rows = query.filter(owner == group_id)\
        .add_columns(Property.id.label("property_id"), Property.address, Property.group_id.label("site_owner")).all()
    periods = _ownership_periods({row.parcel_id for row in rows})

    results = []
    for row in rows:
        history = periods.get(row.parcel_id, [])
        whose = ownership.case_owner(history, group_id, row.apply_date)
        if older and whose == ownership.UNKNOWN and history:
            continue  # opened before the records say who the owner was
        sold = bool(history) and row.site_owner != group_id \
            and len(history) - 1 not in ownership.same_owner_periods(history, group_id)
        results.append({
            **_violation_dict(row), "property_id": row.property_id, "address": row.address,
            "since_sold": sold, "ownership_changed": whose == ownership.CHANGING,
        })
    return results


def get_property_violations(property_obj, older=False):
    """Every violation at a property, whoever owned it.

    previous_owner: opened before the owner shown on the page took over. ownership_changed: opened
    around the time they did. Neither is set while the change may only be a new name.
    """
    if older and not use_ownership_history():
        return []
    rows = _violations_query(older).filter(CodeCase.parcel_id == property_obj.parcel_id).all()
    periods = _ownership_periods({property_obj.parcel_id})[property_obj.parcel_id]
    results = []
    for row in rows:
        whose = ownership.case_owner(periods, property_obj.group_id, row.apply_date)
        results.append({
            **_violation_dict(row), "previous_owner": whose == ownership.EARLIER_OWNER,
            "ownership_changed": whose == ownership.CHANGING,
        })
    return results


def get_landlord_stats(group_id, units_by_group=None):
    if units_by_group is None:
        units_by_group = get_units_by_group()
    group = units_by_group.get(group_id, NO_UNITS)
    total_evictions = get_evictions_for_group(group_id)
    total_code_violations = get_code_violations_for_group(group_id)

    return {
        "unit_count": shown_units(group["units"]),
        "unit_count_sold": shown_units(group["units_sold"]),
        "unit_count_expired": shown_units(group["units_expired"]),
        "unit_count_at_least": group["at_least"],
        "unit_count_unclear_properties": group["unclear_properties"],
        "unit_count_source": group["source"],
        "evictions_count": total_evictions,
        "code_violations_count": total_code_violations,
        "evictions_per_unit": per_unit(total_evictions, group["units"]),
        "code_violations_per_unit": per_unit(total_code_violations, group["units"]),
    }

def get_city_average_stats(units_by_group=None):
    """The citywide averages and spread that landlords are graded against.

    Both cover the landlords who get a grade: those on the site with permitted units. An average is
    all their cases over all their units, and the spread is across the ones with at least one case.
    """
    if units_by_group is None:
        units_by_group = get_units_by_group()
    evictions = dict(get_all_evictions_by_group_id())
    violations = dict(get_all_code_violations_by_group_id())
    if constants.UNITS_WHEN_NONE_PERMITTED is None:
        units = {group_id: count for group_id, count in unit_counts(units_by_group).items() if is_on_site(group_id)}
        evictions = {group_id: count for group_id, count in evictions.items() if group_id in units}
        violations = {group_id: count for group_id, count in violations.items() if group_id in units}
        total_units = sum(units.values())
        total_evictions, total_violations = sum(evictions.values()), sum(violations.values())
    else:
        # Everyone is graded, so every case in the city counts, but only units with a permit.
        units, total_units = unit_counts(units_by_group), units_by_group.city_total
        total_evictions = Eviction.query.filter(Eviction.case_date >= one_year_ago()).count()
        total_violations = CodeCase.query.filter(
            CodeCase.apply_date >= one_year_ago(), CodeCase.case_type == constants.CODE_VIOLATIONS_TYPE).count()

    return {
        "mean_evictions_per_unit": total_evictions / total_units if total_units else 0.0,
        "mean_code_violations_per_unit": total_violations / total_units if total_units else 0.0,
        "std_dev_evictions": safe_stdev([per_unit(n, units.get(g)) for g, n in evictions.items()]),
        "std_dev_code_violations": safe_stdev([per_unit(n, units.get(g)) for g, n in violations.items()]),
    }


def is_on_site(owner_key):
    """False for owners without a landlord page: "unlisted:" keys, and None for parcels not on the site."""
    return owner_key is not None and not owner_key.startswith(ownership.UNLISTED_PREFIX)


def replace_ordinals(text):
    match = re.search(r'((\d+)(st|nd|rd|th))', text) 
    
    if match != None: 
        number = int(match.group(2))
        ordinalAsString = num2words(number, ordinal=True)
        text = text.replace(match.group(1), ordinalAsString)

    return text


def get_address_dict(parsed_address_tuple_list):
    address_dict = {}
    for value, field in parsed_address_tuple_list:
        address_dict[field] = value
    return address_dict


def escape_like(text):
    """Match % and _ as typed, not as wildcards."""
    return re.sub(r"([\\%_])", r"\\\1", text)


def get_address_filter_criteria(search_string):
    search_string = utils.replace_ordinals(search_string)
    parsed_address_tuple_list = usaddress.parse(search_string)
    parsed_address = get_address_dict(parsed_address_tuple_list)

    if "AddressNumber" in parsed_address and "StreetName" in parsed_address:
        filter_criteria = Property.house_number.ilike(escape_like(parsed_address["AddressNumber"]), escape="\\") & Property.address.ilike("%{}%".format(escape_like(parsed_address["StreetName"])), escape="\\")
    elif "StreetName" in parsed_address:
        filter_criteria = Property.address.ilike("%{}%".format(escape_like(parsed_address["StreetName"])), escape="\\")
    else:
        filter_criteria = Property.address.ilike("%{}%".format(escape_like(search_string)), escape="\\")

    return filter_criteria


def get_landlord_filter_criteria(search_string):
    filter_criteria = Alias.name.ilike("%{}%".format(escape_like(search_string)), escape="\\")
    return filter_criteria


def best_address_first(text):
    """Sort order for search: the address as typed, then the same house number and street, then the rest.

    Without this, "441 State St" is lost among the other properties of a landlord whose company is
    named after it. A search with no house number stays in address order.
    """
    parsed_address = get_address_dict(usaddress.parse(utils.replace_ordinals(text)))
    if "AddressNumber" not in parsed_address or "StreetName" not in parsed_address:
        return []
    as_typed = Property.address.ilike(escape_like(utils.replace_ordinals(text)) + "%", escape="\\")
    return [case((as_typed, 0), (get_address_filter_criteria(text), 1), else_=2)]


def perform_search(text, max_results):
    """Properties whose address or owner matches: (the first max_results, how many match in all)."""
    owned_by_match = Property.group_id.in_(db.session.query(Alias.group_id).filter(get_landlord_filter_criteria(text)))
    matches = Property.query.filter(get_address_filter_criteria(text) | owned_by_match)
    return matches.order_by(*best_address_first(text), Property.address, Property.id).limit(max_results).all(), matches.count()


def get_unsafe_unfit_cases(group_id):
    """Past-year unsafe or unfit cases opened while this landlord owned the property, newest first."""
    query, owner = with_case_owner(db.session.query(
        CodeCase.case_id, CodeCase.case_number, CodeCase.case_status, CodeCase.apply_date,
        Property.id, Property.address).select_from(CodeCase))
    rows = query.filter(owner == group_id, CodeCase.case_type == constants.UNSAFE_UNFIT_TYPE, CodeCase.apply_date >= one_year_ago())\
        .order_by(CodeCase.apply_date.desc(), CodeCase.case_number).all()
    return [{"id": row.id, "address": row.address, "case_id": row.case_id, "case_number": row.case_number,
             "case_opened": row.apply_date, "is_closed": row.case_status == "Closed"} for row in rows]


COMPANY_NAME = re.compile(
    r"\b(LLC|L\.L\.C|INC|CORP|CORPORATION|CO|COMPANY|LP|L\.P|LLP|LTD|PARTNERS|PARTNERSHIP|ASSOC|ASSOCIATES|ASSOCIATION|REALTY|"
    r"PROPERTIES|PROPERTY|HOLDINGS?|MANAGEMENT|MGMT|HOUSING|APARTMENTS?|BANK|CITY|COUNTY|STATE|AUTHORITY|CHURCH|"
    r"FOUNDATION|DEVELOPMENT|ENTERPRISES?|GROUP|VENTURES?|INVESTMENTS?|RENTALS?|EQUITIES|CAPITAL|FUND)\b", re.IGNORECASE)


def get_active_landlord_ids():
    """Groups with something to show as a landlord: a rental permit case of any kind, units, or a past-year case."""
    def work_out():
        permits = db.session.query(Property.group_id).join(CodeCase, CodeCase.parcel_id == Property.parcel_id)\
            .filter(CodeCase.case_type == constants.ROP_TYPE).distinct()
        unsafe, owner = with_case_owner(db.session.query(CodeCase.case_id).select_from(CodeCase))
        unsafe = unsafe.with_entities(owner).filter(
            CodeCase.case_type == constants.UNSAFE_UNFIT_TYPE, CodeCase.apply_date >= one_year_ago()).distinct()
        return {row[0] for query in (permits, unsafe) for row in query} | set(get_city()["units"]) \
            | set(get_city()["evictions"]) | set(get_city()["violations"])
    return cached("active", work_out)


def is_private_owner(group_id, name):
    """True for a person who owns property but shows no sign of renting it out.

    Their page says "Owner", leaves out the mailing address, and asks search engines to skip it.
    """
    return not COMPANY_NAME.search(name or "") and group_id not in get_active_landlord_ids()


def public_landlord(landlord):
    """A landlord row for the API, without the mailing address of a private owner."""
    row = landlord.as_dict()
    row["is_private_owner"] = is_private_owner(row["group_id"], row["name"])
    if row["is_private_owner"]:
        row["address"] = row["location"] = None
    return row


def find_redirect(group_id):
    """The landlord that an old landlord page was joined into, or None."""
    seen = set()
    try:
        while group_id not in seen:
            seen.add(group_id)
            row = db.session.get(LandlordRedirect, group_id)
            if row is None:
                break
            group_id = row.new_group_id
    except SQLAlchemyError:
        db.session.rollback()  # no redirect table yet
        return None
    return group_id if len(seen) > 1 and Landlord.query.filter_by(group_id=group_id).first() else None


TOP_LANDLORD_SORT_KEYS = {
    "name", "address", "id", "property_count", "unit_count", "code_violations_count",
    "eviction_count", "grade",
}


def get_property_counts_by_group_id():
    rows = Property.query.with_entities(Property.group_id, func.count(Property.id)).group_by(Property.group_id).all()
    return {group_id: count for group_id, count in rows}


def get_city():
    """The citywide figures every landlord page needs: units, evictions and code cases by landlord, and the averages."""
    def work_out():
        units = get_units_by_group()
        return {"units": units, "stats": get_city_average_stats(units),
                "evictions": dict(get_all_evictions_by_group_id()), "violations": dict(get_all_code_violations_by_group_id())}
    return cached("city", work_out)


def get_all_landlords_with_grades():
    """Every landlord with the counts and grade shown on the top landlords page.

    Counts come from one grouped query per dataset rather than one query per landlord.
    """
    return cached("landlords", _all_landlords_with_grades)


def _all_landlords_with_grades():
    city = get_city()
    units_by_group, city_stats, evictions, violations = (city[key] for key in ("units", "stats", "evictions", "violations"))
    units = unit_counts(units_by_group)
    property_counts = get_property_counts_by_group_id()

    landlord_list = []
    for landlord in Landlord.query.all():
        row = public_landlord(landlord)
        group_id = row["group_id"]
        unit_count = units.get(group_id)
        eviction_count = evictions.get(group_id, 0)
        violation_count = violations.get(group_id, 0)

        stats = {
            "evictions_count": eviction_count,
            "code_violations_count": violation_count,
            "evictions_per_unit": per_unit(eviction_count, unit_count),
            "code_violations_per_unit": per_unit(violation_count, unit_count),
        }
        add_grade_and_color(stats, city_stats)
        row.update({
            "property_count": property_counts.get(group_id, 0),
            "unit_count": shown_units(unit_count),
            "unit_count_unclear": unit_count is None and units_by_group.get(group_id, NO_UNITS)["unclear_properties"] > 0,
            "code_violations_count": violation_count,
            "eviction_count": eviction_count,
            "grade": calculate_landlord_score(stats)["grade"],
        })
        landlord_list.append(row)
    return landlord_list


def grade_sort_key(row):
    """Sort grades best to worst (A, B+, B, B-, ... F), not as text, where D- would come before D+."""
    try:
        return constants.GRADES_BEST_TO_WORST.index(row["grade"])
    except ValueError:
        return len(constants.GRADES_BEST_TO_WORST)


def get_ranked_landlords(sort_by, sort_direction, page_number, page_size):
    if sort_by not in TOP_LANDLORD_SORT_KEYS:
        sort_by = constants.DEFAULT_SORT_BY
    landlord_list = [row for row in get_all_landlords_with_grades() if not row["is_private_owner"]]

    # Landlords without a value for the sort column go last in either direction.
    with_value = [row for row in landlord_list if row[sort_by] is not None]
    without_value = [row for row in landlord_list if row[sort_by] is None]
    sort_key = grade_sort_key if sort_by == "grade" else (lambda row: row[sort_by])
    with_value.sort(key=sort_key, reverse=(sort_direction != "asc"))
    ranked = with_value + without_value

    page_number = max(page_number, 1)
    first_result = (page_number - 1) * page_size
    return PaginatedResults(ranked[first_result:first_result + page_size], len(ranked))
