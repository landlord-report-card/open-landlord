"""How many rental units a property has, worked out from its rental permit (ROP) cases.

No database or network access here, so the rules can be tested and rerun on saved data.

The rules:
1. Only valid permits count: a Closed ROP case finalized in the last 24 months, unless its
   "issue ROPs" field is no. The city often leaves the field blank, and a closed permit with
   a blank field is valid unless its text says otherwise (void, duplicate, owner occupied).
2. The latest permit for each building address wins, and one marked issued goes ahead of one
   with a blank field, which is often an old case closed late. Permits for different units of the
   same building add up, but never past the number of units in the building
   (constants.ADD_PERMITS_FOR_OTHER_UNITS turns the adding off).
3. A property whose latest case is No Longer Rental has 0 units.
4. The city's own number is used when there is one. When it is blank, the units named in
   the "units to receive an ROP" text are counted, capped at the units in the building.
   Text the rules cannot read makes the count unclear. It is never guessed. For a few of those,
   a person's count is used instead (constants.UNIT_CORRECTIONS).
5. The city enters 99 for "99 or more", so 99 is flagged.
6. When the last permit runs out, the count as it stood that day holds for another year, marked
   expired (constants.ROP_GRACE_DAYS). A property with any current permit counts only those.
"""
import re
from collections import defaultdict, namedtuple
from datetime import date, datetime, timedelta
from functools import lru_cache

import constants

# Where a count came from.
SOURCE_CITY = "city"                          # the city's own number
SOURCE_UNIT_LIST = "unit list"                # counted from the text naming the units
SOURCE_MIXED = "city and unit list"           # several permits, some of each
SOURCE_CORRECTED = "checked by hand"          # constants.UNIT_CORRECTIONS
SOURCE_UNCLEAR = "unclear"                    # a permit was issued, but its count can't be read
SOURCE_NO_LONGER_RENTAL = "no longer rental"  # the property left the rental program
SOURCE_NO_PERMIT = "no valid permit"

NINETY_NINE_OR_MORE = 99

PermitUnits = namedtuple("PermitUnits", "units source at_least")


class ParcelUnits:
	"""The unit count of one parcel.

	units: the count, or None when it is unclear or there is no valid permit.
	source: one of the SOURCE_ values above.
	at_least: True when the count includes a 99, which means "99 or more".
	permits: the (case, units, source) that make up the count, newest first.
	unclear_permits: valid permits that would count if their text could be read.
	expired_on: the last day the permits were valid, when the count only holds for the year after.
	"""

	def __init__(self, units, source, at_least=False, permits=(), unclear_permits=(), expired_on=None):
		self.expired_on = expired_on
		self.units = units
		self.source = source
		self.at_least = at_least
		self.permits = list(permits)
		self.unclear_permits = list(unclear_permits)


# --- Reading the unit list text -------------------------------------------------------

UnitList = namedtuple("UnitList", "count names")
# count: how many units the text covers, or None when the rules cannot read it.
# names: the units it names, as far as they can be read ({"1F", "2", "BASEMENT"}). Used to
#        tell a renewal from a permit for other units, so it can be there without a count.

ORDINALS = ["FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH", "EIGHTH", "NINTH", "TENTH"]
NUMBERS = ["ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE", "TEN"]
UNIT_WORDS = {"APT", "APTS", "APARTMENT", "APARTMENTS", "UNIT", "UNITS", "UNTIS", "APR", "ROOM", "ROOMS"}
FLOOR_WORDS = {"FLOOR", "FLOORS", "FLR", "FLRS", "FL", "FLS", "FLOORD", "LEVEL"}
PLACES = {
	"BASEMENT": "BASEMENT", "BSMT": "BASEMENT", "BSMNT": "BASEMENT", "BASE": "BASEMENT", "GARDEN": "GARDEN",
	"GROUND": "GROUND", "LOWER": "LOWER", "UPPER": "UPPER", "UPSTAIRS": "UPSTAIRS", "DOWNSTAIRS": "DOWNSTAIRS", "ATTIC": "ATTIC",
	"TOP": "TOP", "MAIN": "MAIN", "CARRIAGE": "CARRIAGE", "STUDIO": "STUDIO", "DUPLEX": "DUPLEX",
}
SIDES = {
	"FRONT": "F", "REAR": "R", "BACK": "R", "LEFT": "L", "RIGHT": "R", "MIDDLE": "M",
	"EAST": "E", "WEST": "W", "NORTH": "N", "SOUTH": "S",
}
STREET_WORDS = (r"ST|STREET|AVE|AVENUE|RD|ROAD|DR|DRIVE|BLVD|BOULEVARD|PL|PLACE|TER|TERRACE|LN|LANE|CT|COURT|"
                r"CIR|CIRCLE|WAY|PKWY|SQ|HWY")
# "139 MADISON AVE", "28 WEIS RD". The street name is one to three words.
ADDRESS = re.compile(r"(?<![\w-])(\d+[A-Z]?)\s+((?:(?:[A-Z']+|\d+(?:ST|ND|RD|TH))\.?\s+){1,3}?)(?:%s)\b\.?" % STREET_WORDS)
CITY_AND_ZIP = re.compile(r"\bALBANY\b,?(?:\s*(?:NY|N\.Y\.))?(?:\s*\d{5})?")
ONE_HOME = re.compile(r"\b(?:(?:SINGLE|ONE|1)[\s-]*(?:FAMILY|FAMIY)|(?:SINGLE|ONE)\s+UNIT|TOWNHOUSE)\b"
                      r"(?:\s+(?:HOME|HOUSE|RESIDENCE|DWELLING|UNIT|TOWNHOUSE))?")
# "3 UNITS", but not the 1 in "UNIT 1 UNIT 2".
STATED_COUNT = re.compile(r"(?:^|[-(,:;.]\s*|\bFLOOR\s+)\(?(\d{1,3})\)?\s*(?:RESIDENTIAL\s+)?UNITS?\b(?!\s*#?\d+(?!\d|ST|ND|RD|TH))")
CODE = re.compile(r"^(?:[A-Z]{0,2}\d+[A-Z]{0,2}|[A-Z]|[BGL][A-Z]|PH|CH|[A-Z]?\d+(?:-[A-Z]?\d*[A-Z]{0,2})+|[A-Z]-\d+[A-Z]?)$")
RANGE_END = r"([A-Z]{0,2}\d+[A-Z]?|[A-Z])"
RANGE = re.compile(r"(?<![\w-])%s\s*(?:-+|\bTO\b|\bTHRU\b)\s*%s(?![\w-])" % (RANGE_END, RANGE_END))
LONGEST_RANGE = 200


class Unreadable(Exception):
	"""The text does not follow the fixed rules."""


def _expand_range(first, last):
	"""The codes from first to last ("101" to "106", "E1A" to "E1H"), or None if it isn't a range."""
	match_a = re.match(r"^(\D*)(\d+)$", first)
	match_b = re.match(r"^(\D*)(\d+)$", last)
	if match_a and match_b and match_b.group(1) in ("", match_a.group(1)):
		low, high = int(match_a.group(2)), int(match_b.group(2))
		if low < high < low + LONGEST_RANGE:
			return ["%s%d" % (match_a.group(1), n) for n in range(low, high + 1)]
		return None
	if first[-1:].isalpha() and last[-1:].isalpha() and (first[:-1] == last[:-1] or len(last) == 1):
		return [first[:-1] + chr(n) for n in range(ord(first[-1]), ord(last[-1]) + 1)] or None
	return None


def _expand_ranges(text):
	starts = [match.group(1) for match in RANGE.finditer(text)]

	def expand(match):
		first, last = match.groups()
		# "1-1, 1-2, 1-3" are unit numbers with a dash, not ranges.
		codes = None if starts.count(first) > 1 else _expand_range(first, last)
		if codes:
			return ", ".join(codes)
		if first.isdigit() and last.isdigit() and int(last) >= int(first) + LONGEST_RANGE:
			return " UNREADABLE "
		return match.group(0)

	return RANGE.sub(expand, text)


def _piece_names(piece, previous):
	"""The units named between two separators: usually one, but "APT 1 APT 2" names two.

	previous is the last unit named before this piece, so "2A, B, C" reads as 2A, 2B, 2C.
	"""
	codes, floors, places, side = [], [], [], ""
	for word in piece.split():
		word = word.strip("-'\"")
		if not word or word in UNIT_WORDS or word in FLOOR_WORDS or word == "ONLY" or (word == "HOUSE" and "CARRIAGE" in places):
			continue
		if word in PLACES:
			places.append(PLACES[word])
		elif word in SIDES:
			side += SIDES[word]
		elif re.match(r"^\d+(?:ST|ND|RD|TH)$", word):
			floors.append(str(int(word[:-2])))
		elif CODE.match(word):
			codes.append(re.sub(r"(?<!\d)0+(?=\d)", "", word))
		else:
			raise Unreadable(word)

	codes = list(dict.fromkeys(codes))  # "UNIT 1 (APT 1)"
	if len(floors) > 1:
		if side or codes:
			raise Unreadable(piece)  # "1ST FLOOR FRONT 1ST FLOOR REAR" with nothing between
		return places + floors
	if len(codes) > 1:
		return codes
	if codes:
		code = codes[0]
		if len(code) == 1 and code.isalpha():
			if floors:
				return [floors[0] + code]  # "1ST FLOOR L"
			carried = re.match(r"^(\d+)[A-Z]$", previous or "")
			if carried and piece.strip() == code:
				return [carried.group(1) + code]
		# "APT 1 FRONT" is unit 1F, and "BSMT APT 1" is not apartment 1.
		return [" ".join(filter(None, [" ".join(places), code + side]))]
	if len(places) > 1 and len(re.findall(r"\b(?:APT|UNIT)\b", piece)) > 1:
		return places
	name = " ".join(places + ["".join(floors) + side]).strip()
	return [name] if name else []


def _names(text):
	"""The units named in a stretch of text, and whether all of it could be read."""
	text = _expand_ranges(text)
	text = re.sub(r"[():]|\s-+|-+(?=\s|$)", " ", text)
	names, readable = [], True
	for piece in re.split(r"[,;.&+\n]|\bAND\b", text):
		try:
			names.extend(_piece_names(piece, names[-1] if names else None))
		except Unreadable:
			readable = False
	# The same unit twice means the text covers more than the rules can tell apart,
	# as in "93: 1, 2 95: 1, 2".
	return list(dict.fromkeys(names)), readable and len(names) == len(set(names))


def _read_segment(text):
	"""Read text that has no street address in it. Returns (count or None, names)."""
	stated = [int(n) for n in STATED_COUNT.findall(text)]
	names, readable = _names(STATED_COUNT.sub(" ", text))
	if stated:
		return sum(stated), names
	if ONE_HOME.search(text):
		# Nothing else may be named, except the address without its "ST": "112 MOUNT HOPE--ONE FAMILY".
		rest = ONE_HOME.sub(" ", text, count=1)
		return (1 if re.match(r"^\W*(?:\d+\s+[A-Z ]+)?\W*$", rest) and "EACH" not in rest else None), []
	return (len(names) if readable else None), names


@lru_cache(maxsize=20000)  # every grade page reads the same few hundred lists
def read_unit_list(text):
	"""Read the "units to receive an ROP" text with fixed rules. Returns a UnitList."""
	text = (text or "").upper().replace("\u2019", "'").replace("'S", "S").replace("#", " ")
	text = CITY_AND_ZIP.sub(" ", text)
	for n, (ordinal, number) in enumerate(zip(ORDINALS, NUMBERS), start=1):
		text = re.sub(r"\b%s\b" % ordinal, "%d%s" % (n, {1: "ST", 2: "ND", 3: "RD"}.get(n, "TH")), text)
		text = re.sub(r"\b(APT|APARTMENT|UNIT|FLOOR)\b(\.?\s*)%s\b(?!\s+FAMILY)" % number, r"\1 %d" % n, text)
	text = re.sub(r"\b(\d+\s*UNITS?)\s*-+", r"\1; ", text)  # "2 UNITS--1ST & 2ND FLS"
	text = re.sub(r"(\d(?:ST|ND|RD|TH))(?=FL)", r"\1 ", text)
	text = re.sub(r"\b(APARTMENTS?|APTS?|UNITS?|FLOORS?)\.?-*(?=\d)", r"\1 ", text)
	text = re.sub(r"\b(APARTMENTS?|APTS?|UNITS?|FLOORS?)-+", r"\1 ", text)
	text = re.sub(r"(?<=\d)(?=UNITS?\b)", " ", text)
	text = re.sub(r"\b(APTS?|UNITS?|FLR?S?|BSMT)\.", r"\1 ", text)
	# "1ST/2ND FLOOR" is one unit on two floors.
	text = re.sub(r"\b(\d(?:ST|ND|RD|TH))(?:\s+FLOOR)?/\d(?:ST|ND|RD|TH)\b", r"\1", text)
	# "2 F" is unit 2F.
	text = re.sub(r"\b(\d+)\s+([A-Z])\b(?!-|\.?\s+[A-Z]{2})", r"\1\2", text)
	text = re.sub(r"(?<=[,\s])-+(?=\w)", " ", text)
	# A bare number could be a count or an apartment number.
	if re.match(r"^\W*\d*\W*$", text):
		return UnitList(None, frozenset())

	segments, start, address = [], 0, ""  # (address, text after it)
	for match in ADDRESS.finditer(text):
		segments.append((address, text[start:match.start()]))
		start, address = match.end(), "%s %s" % (match.group(1), match.group(2).strip())
	segments.append((address, text[start:]))
	several_addresses = len({address for address, _ in segments if address}) > 1

	total, all_names, bare_addresses, readable = 0, [], [], True
	for address, segment in segments:
		count, names = _read_segment(segment)
		all_names.extend("%s: %s" % (address, name) if several_addresses and address else name for name in names)
		if count is None:
			readable = False
		elif count:
			total += count
		elif address:
			bare_addresses.append(address)
	if len(set(all_names)) < len(all_names):
		readable = False
	if bare_addresses:
		if total and not (len(bare_addresses) == 1 and len(segments) == 2):
			readable = False  # some addresses have units listed and some don't
		elif not total:
			# "4A WEIS RD, 4B WEIS RD": each address is a unit.
			total, all_names = len(bare_addresses), bare_addresses
	return UnitList(total if readable and total else None, frozenset(all_names))


# --- One permit -----------------------------------------------------------------------

def _building_limit(case):
	"""Units in the building, or None when it is blank or the city's "99 or more"."""
	limit = case.number_of_residential_units_in_building
	if not limit or limit == NINETY_NINE_OR_MORE:
		return None
	return limit


def _capped(units, limit):
	return units if limit is None else min(units, limit)


def permit_units(case):
	"""The units one permit covers, and where the number came from."""
	# A permit for 0 units makes no sense, so 0 is treated as blank.
	number = case.number_of_units_to_receive_rops
	if number and number > 0:
		return PermitUnits(number, SOURCE_CITY, number == NINETY_NINE_OR_MORE)
	count = read_unit_list(case.units_to_receive_an_rop).count
	if count is None:
		return PermitUnits(None, SOURCE_UNCLEAR, False)
	return PermitUnits(_capped(count, _building_limit(case)), SOURCE_UNIT_LIST, False)


# What the city writes in the unit list when a permit doesn't count, typos included. Only read
# when the "issue ROPs" field is blank.
NOT_VALID = re.compile(
	r"\bV(?:OI|IO)E?D|DUPLICATE|EXPIRED|INVALID|NOT VALID|RESCINDED|REVOKED|INACTIVITY|FAILURE TO|NEVER COMPLETED|"
	r"IN ERROR|\bTOO? OLD\b|\bNEW ROP\b|\bNO ROP\b|DO NOT ISSUE|REGISTER(?:ED)? VACANT|OWNER OCCUPIED|OWNER LIVES|"
	r"NO CURRENT OWNER", re.IGNORECASE)


# A permit can stay marked issued after the city takes it back.
TAKEN_BACK = re.compile(r"RESCINDED|REVOKED", re.IGNORECASE)


def _as_date(value):
	return value.date() if isinstance(value, datetime) else value


def permit_window_start(today=None):
	return (today or date.today()) - timedelta(days=constants.ROP_VALID_DAYS)


def is_closed_permit(case):
	return case.case_type == constants.ROP_TYPE and case.case_status == constants.ROP_CLOSED_STATUS \
		and case.final_date is not None


def city_ruled_out(case):
	"""True when the city says the permit doesn't count: "issue ROPs" is no, or it is blank and
	the text says why ("VOID", "duplicate case", "owner occupied"), or it took an issued one back."""
	if case.issue_rops is None:
		return bool(NOT_VALID.search(case.units_to_receive_an_rop or ""))
	return not case.issue_rops or bool(TAKEN_BACK.search(case.units_to_receive_an_rop or ""))


def is_current_valid_permit(case, today=None):
	if not is_closed_permit(case) or city_ruled_out(case) or _as_date(case.final_date) < permit_window_start(today):
		return False
	# A blank field with no unit information at all is a case whose fields were never fetched.
	return bool(case.issue_rops or case.number_of_units_to_receive_rops
	            or case.number_of_residential_units_in_building or case.units_to_receive_an_rop)


# --- One parcel -----------------------------------------------------------------------

@lru_cache(maxsize=20000)
def building_address(address):
	"""A key for the building a permit covers.

	The city files every building on a parcel under one address and puts the building's own
	address after "aka": "137 MADISON AVE aka 135 MADISON AVE" is building 135.
	"""
	text = re.sub(r"[().]", " ", (address or "").upper())
	parts = [re.sub(r"\s+", " ", part).strip(" ,") for part in re.split(r"\bAKA\b", text)]
	main, other = parts[0], (parts[1] if len(parts) > 1 else "")
	if re.match(r"^\d+[A-Z]?$", other):
		other = other + " " + main.partition(" ")[2]  # "192 S ALLEN ST (AKA 190)"
	if not other or "," in other:
		other = main  # "6 WEIS RD aka 4, 10, 16 WEIS RD" covers them all
	return re.sub(r"\s+(?:%s)$" % STREET_WORDS, "", other)


def _newest_first(case):
	# Marked issued first. Same-day permits: the larger one, then by number so the order never varies.
	return (case.issue_rops is True, _as_date(case.final_date), permit_units(case).units or 0, case.case_number or "")


def _count_building(permits):
	"""Count one building from its valid permits. Returns (counted permits, unclear permits)."""
	permits = sorted(permits, key=_newest_first, reverse=True)
	latest = permits[0]
	latest_units = permit_units(latest)
	if latest_units.units is None:
		return [], [latest]
	counted = [(latest, latest_units.units, latest_units.source)]
	if not constants.ADD_PERMITS_FOR_OTHER_UNITS:
		return counted, []

	# A permit for one apartment sometimes gives the building size as 1, so take the largest.
	limit = max((_building_limit(permit) or 0 for permit in permits)) or None
	total = latest_units.units
	known = set(read_unit_list(latest.units_to_receive_an_rop).names)
	for permit in permits[1:]:
		units = permit_units(permit).units
		names = read_unit_list(permit.units_to_receive_an_rop).names
		# Without unit names on both there is no telling a renewal from a permit for other units.
		if not known or not names or units is None:
			continue
		if known.isdisjoint(names):
			extra = units
		else:
			extra = min(len(names - known), units)
		if limit is not None:
			extra = min(extra, limit - total)
		if extra > 0:
			counted.append((permit, extra, permit_units(permit).source))
			total += extra
		known.update(names)
	return counted, []


def _same_large_building(a, b):
	"""One large building filed under two addresses, like 19 and 21 Erie Blvd (273 units each)."""
	units = permit_units(a).units
	return units is not None and units >= constants.SAME_BUILDING_MIN_UNITS \
		and units == permit_units(b).units == _building_limit(a) == _building_limit(b)


def left_rental_program(cases):
	"""True when the parcel's latest permit case is No Longer Rental."""
	cases = [c for c in cases if c.case_type == constants.ROP_TYPE and c.apply_date is not None]
	if not cases:
		return False
	latest = max(cases, key=lambda c: (_as_date(c.apply_date), c.case_number or ""))
	return latest.case_status == constants.ROP_NO_LONGER_RENTAL_STATUS


def _corrected_units(cases, today):
	"""A person's count for this parcel, or None when there is none or the city has issued a newer permit."""
	correction = next((constants.UNIT_CORRECTIONS[c.parcel_id] for c in cases
	                   if getattr(c, "parcel_id", None) in constants.UNIT_CORRECTIONS), None)
	if not correction or (today or date.today()) > correction.get("until", date.max):
		return None
	if any(is_current_valid_permit(c, today) and _as_date(c.final_date) > correction["checked"]
	       and permit_units(c).units is not None for c in cases):
		return None
	return ParcelUnits(correction["units"], SOURCE_CORRECTED)


def last_valid_day(permit):
	"""The last day a closed permit is valid."""
	return _as_date(permit.final_date) + timedelta(days=constants.ROP_VALID_DAYS)


def _units_when_expired(cases, today):
	"""The count on the last day the parcel had a valid permit, if that was within ROP_GRACE_DAYS."""
	today = today or date.today()
	ended = [last_valid_day(c) for c in cases if is_closed_permit(c)]
	for last_day in sorted({day for day in ended if day < today and (today - day).days <= constants.ROP_GRACE_DAYS}, reverse=True):
		then = _count_parcel(cases, last_day)
		if then.source != SOURCE_NO_PERMIT:
			then.expired_on = last_day
			return then
	return None


def parcel_units(cases, today=None):
	"""Count one parcel's units from its permit cases. Other cases in the list are ignored."""
	if left_rental_program(cases):
		return ParcelUnits(0, SOURCE_NO_LONGER_RENTAL)
	corrected = _corrected_units(cases, today)
	if corrected:
		return corrected
	counted = _count_parcel(cases, today)
	return counted if counted.source != SOURCE_NO_PERMIT else _units_when_expired(cases, today) or counted


def _count_parcel(cases, today):
	"""Count the permits that are valid on one day."""
	buildings = defaultdict(list)
	for case in cases:
		if is_current_valid_permit(case, today):
			buildings[building_address(case.address_line_1)].append(case)
	if not buildings:
		return ParcelUnits(None, SOURCE_NO_PERMIT)

	counted, unclear, whole_buildings = [], [], []
	for permits in sorted(buildings.values(), key=lambda p: max(map(_newest_first, p)), reverse=True):
		building_counted, building_unclear = _count_building(permits)
		unclear.extend(building_unclear)
		if building_counted:
			latest = building_counted[0][0]
			if any(_same_large_building(latest, other) for other in whole_buildings):
				continue
			whole_buildings.append(latest)
			counted.extend(building_counted)
	if not counted:
		return ParcelUnits(None, SOURCE_UNCLEAR, unclear_permits=unclear)

	sources = {source for _, _, source in counted}
	return ParcelUnits(
		units=sum(units for _, units, _ in counted),
		source=sources.pop() if len(sources) == 1 else SOURCE_MIXED,
		at_least=any(permit_units(case).at_least for case, _, _ in counted),
		permits=counted,
		unclear_permits=unclear,
	)


def parcel_units_on(cases, last_day):
	"""Count one parcel's units as they stood on an earlier day: a past owner's last one.

	The city's unit fields were not always fetched for permits older than 24 months. When the
	permit in force that day is one of those, the building's count today is used instead, or the
	count is unclear if the building has no permit now.
	"""
	known = [c for c in cases if c.apply_date is None or _as_date(c.apply_date) <= last_day]
	known = [c for c in known if not is_closed_permit(c) or _as_date(c.final_date) <= last_day]
	then = parcel_units(known, last_day)
	if then.source != SOURCE_NO_PERMIT:
		return then
	not_fetched = [c for c in known if is_closed_permit(c) and _as_date(c.final_date) >= permit_window_start(last_day)
	               and c.issue_rops is None and c.number_of_units_to_receive_rops is None
	               and c.units_to_receive_an_rop is None]
	if not not_fetched:
		return then
	now = parcel_units(cases)
	return now if now.units else ParcelUnits(None, SOURCE_UNCLEAR, unclear_permits=not_fetched)


def permit_to_show(cases, today=None):
	"""The permit a property page names, and whether it is current: (case or None, bool).

	A voided or duplicate case is never shown. One older than 24 months is shown as expired.
	"""
	left = left_rental_program(cases)
	start = permit_window_start(today)
	shown = [c for c in cases if is_closed_permit(c) and (
		is_current_valid_permit(c, today) or (_as_date(c.final_date) < start and not city_ruled_out(c)))]
	if left or not shown:
		return None, False
	latest = max(shown, key=lambda c: (is_current_valid_permit(c, today), _newest_first(c)))
	return latest, is_current_valid_permit(latest, today)


def units_by_parcel(cases, today=None):
	"""Map parcel id to its ParcelUnits."""
	parcels = defaultdict(list)
	for case in cases:
		if case.parcel_id:
			parcels[case.parcel_id].append(case)
	return {parcel_id: parcel_units(parcel_cases, today) for parcel_id, parcel_cases in parcels.items()}
