"""Who owned each parcel, and when, matched to the site's landlord groups.

No database or network access here, so the rules can be tested and rerun on saved data.

The ownership history (built outside this repo from state sales, yearly rolls and city exports)
gives each parcel a list of dated owner names. Here each name becomes an "owner key": the
landlord group it belongs to, or a key made from the name when that owner isn't on the site.

A name belongs to a landlord group only when:
1. It is one of the group's aliases, apart from punctuation, capitals and word order.
2. Or, on a parcel the site already lists under that group: a co-owner is one of its aliases,
   or the owners are exactly the same people ("Victor Smith" with co-owner "Gloria Smith", and
   "Victor & Gloria Smith").
3. Or no owner up to the date of the site's own owner data (constants.SITE_OWNERS_AS_OF) matches
   the group that the site lists the parcel under. Then the owner on that date is that group.

Two different names are never joined because they look alike. The history flags changes that may
be one owner under a new name. A person confirms those, and confirmed ones are passed in.
"""
import csv
import re
from collections import defaultdict, namedtuple
from datetime import date, datetime

import constants

HistoryRow = namedtuple("HistoryRow", "parcel_id owner_name co_owners start until start_earliest start_latest possible_rename")
# start: first day of ownership, or None when it began before the records do.
# until: the day the next owner took over, or None for the current owner.
# start_earliest, start_latest: the range the change falls in. The same day when it is known.

NAME_FILLERS = {"AND"}
UNLISTED_PREFIX = "unlisted:"


def _words(*names):
	return [w for name in names for w in re.findall(r"[0-9A-Z]+", re.sub(r"['’.]", "", (name or "").upper()))
	        if w not in NAME_FILLERS]


def _same_words(name):
	return " ".join(sorted(_words(name)))


def _people(owner_name, co_owners=""):
	return frozenset(_words(owner_name, co_owners))


def _day(value):
	return date.fromisoformat(value) if value else None


def read_history(path):
	"""Map parcel id to its HistoryRows, oldest first, from ownership-history.csv."""
	parcels = defaultdict(list)
	with open(path, encoding="utf-8", newline="") as f:
		for r in csv.DictReader(f):
			parcels[r["parcel"]].append(HistoryRow(
				r["parcel"], r["owner_name"], r["co_owners"], _day(r["start_date"]), None,
				_day(r["start_earliest"]), _day(r["start_latest"]), r["check_same_owner_as_previous"]))
	for parcel_id, rows in parcels.items():
		rows.sort(key=lambda row: row.start or date.min)
		parcels[parcel_id] = [row._replace(until=after.start) for row, after in zip(rows, rows[1:])] + rows[-1:]
	return dict(parcels)


def _read_decisions(path, answers):
	with open(path, encoding="utf-8-sig", newline="") as f:
		return {(r["parcel"], _day(r["change_date"])) for r in csv.DictReader(f)
		        if r["decision"].strip().lower() in answers}


def read_confirmed_renames(path):
	"""The changes a person marked as one owner in possible-same-owner.csv: {(parcel, change date)}."""
	return _read_decisions(path, ("same", "same owner", "yes"))


def read_rejected_renames(path):
	"""The changes a person marked as two different owners there."""
	return _read_decisions(path, ("different", "different owner", "different owners", "no"))


class OwnerNames:
	"""Finds the landlord group for an owner name, from the site's (alias name, group_id) pairs."""

	def __init__(self, aliases):
		self.by_words, self.names_of = defaultdict(set), defaultdict(set)
		self.by_key = defaultdict(set)
		for name, group_id in aliases:
			if group_id is None or not _words(name):
				continue
			self.by_key["".join(_words(name))].add(group_id)
			self.by_words[_same_words(name)].add(group_id)
			self.names_of[group_id].add(_people(name))

	def groups(self, name):
		"""Every group with this name. Usually none or one."""
		return self.by_key.get("".join(_words(name))) or self.by_words.get(_same_words(name)) or set()


def owner_keys(rows, site_group, names):
	"""One owner key per HistoryRow of a parcel. site_group is the group the site lists it under."""
	found = []
	for row in rows:
		groups = names.groups(row.owner_name)
		if site_group in groups:
			found.append(site_group)
		elif len(groups) == 1:
			found.append(next(iter(groups)))
		elif site_group is not None and (
				any(site_group in names.groups(co) for co in (row.co_owners or "").split(";"))
				or _people(row.owner_name, row.co_owners) in names.names_of[site_group]):
			found.append(site_group)
		else:
			found.append(None)

	_same_people(rows, found)
	as_of = constants.SITE_OWNERS_AS_OF
	by_then = [key for row, key in zip(rows, found) if row.start is None or row.start <= as_of]
	if site_group is not None and site_group not in by_then:
		for i, row in enumerate(rows):
			if (row.start is None or row.start <= as_of) and (row.until is None or as_of < row.until) and found[i] is None:
				found[i] = site_group
		_same_people(rows, found)
	return [key or UNLISTED_PREFIX + _same_words(row.owner_name) for key, row in zip(found, rows)]


def _same_people(rows, found):
	"""Give a row without a group the group of another row on the parcel with exactly the same owners."""
	known = {_people(row.owner_name, row.co_owners): key for row, key in zip(rows, found) if key}
	for i, row in enumerate(rows):
		found[i] = found[i] or known.get(_people(row.owner_name, row.co_owners))


def join_confirmed(rows, keys, is_confirmed):
	"""Treat owners as one across each change that is_confirmed(row) says is a rename.

	The joined owners use the first one on the site, or the first name when none is.
	"""
	keys, start = list(keys), 0
	for i in range(1, len(rows) + 1):
		if i < len(rows) and is_confirmed(rows[i]):
			continue
		block = keys[start:i]
		listed = [key for key in block if not key.startswith(UNLISTED_PREFIX)]
		keys[start:i] = [(listed or block)[0]] * len(block)
		start = i
	return keys


def ownership_records(history, site_groups, aliases, is_confirmed=lambda row: False, is_rejected=lambda row: False):
	"""Rows for the ownership table: one per parcel on the site and owner.

	site_groups: {parcel_id: group_id} from the property table.
	"""
	names = OwnerNames(aliases)

	def midnight(day):
		return datetime(day.year, day.month, day.day) if day else None

	records = []
	for parcel_id, rows in history.items():
		if parcel_id not in site_groups:
			continue
		keys = join_confirmed(rows, owner_keys(rows, site_groups[parcel_id], names), is_confirmed)
		for row, key in zip(rows, keys):
			records.append({
				"parcel_id": parcel_id, "owner_name": row.owner_name[:250], "owner_key": key[:256],
				"start_date": midnight(row.start), "until_date": midnight(row.until),
				"start_earliest": midnight(row.start_earliest), "start_latest": midnight(row.start_latest),
				"possible_rename": bool(row.possible_rename) and not is_rejected(row),
			})
	return records


# How a case relates to one owner of the property: see case_owner().
OWNER, EARLIER_OWNER, LATER_OWNER = "owner", "earlier owner", "later owner"
CHANGING, UNKNOWN = "changing", "unknown"


def same_owner_periods(periods, owner_key):
	"""Positions of the periods that are this owner, or may be: one parcel's Ownership rows, oldest first.

	A neighboring owner counts when the change between them may only be a new name and no person
	has decided yet, so that nobody is called a different owner by mistake.
	"""
	found = {i for i, period in enumerate(periods) if period.owner_key == owner_key}
	for i in range(1, len(periods)):
		if periods[i].possible_rename and i - 1 in found:
			found.add(i)
	for i in range(len(periods) - 1, 0, -1):
		if periods[i].possible_rename and i in found:
			found.add(i - 1)
	return found


def case_owner(periods, owner_key, opened):
	"""Whether a case opened on this date falls under owner_key.

	periods: the parcel's Ownership rows, oldest first. opened: a datetime.
	Returns OWNER, EARLIER_OWNER or LATER_OWNER, CHANGING when an ownership change without an exact
	date could put it on either side, or UNKNOWN when there is no record of the owner then.
	"""
	ours = same_owner_periods(periods, owner_key)
	if not ours or opened is None:
		return UNKNOWN
	opened = opened.replace(hour=0, minute=0, second=0, microsecond=0)

	possible = set()
	for i, period in enumerate(periods):
		after = periods[i + 1] if i + 1 < len(periods) else None
		if period.start_date and opened < (period.start_earliest or period.start_date):
			continue
		if after and after.start_date:
			inexact = after.start_earliest and after.start_latest and after.start_earliest < after.start_latest
			if opened > after.start_latest if inexact else opened >= after.start_date:
				continue
		possible.add(i)
	# The first owner was there by start_latest. Who was there before that isn't known.
	first = periods[0]
	before_records = first.start_date is None and first.start_latest is not None and opened < first.start_latest

	if not possible or (before_records and 0 in ours):
		return UNKNOWN
	if possible <= ours:
		return OWNER
	if possible & ours:
		return CHANGING
	return EARLIER_OWNER if max(possible) < max(ours) else LATER_OWNER
