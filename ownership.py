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


def read_confirmed_renames(path):
	"""The changes a person marked as one owner in possible-same-owner.csv: {(parcel, change date)}."""
	with open(path, encoding="utf-8-sig", newline="") as f:
		return {(r["parcel"], _day(r["change_date"])) for r in csv.DictReader(f)
		        if r["decision"].strip().lower() in ("same", "same owner", "yes")}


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


def ownership_records(history, site_groups, aliases, is_confirmed=lambda row: False):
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
				"possible_rename": bool(row.possible_rename),
			})
	return records
