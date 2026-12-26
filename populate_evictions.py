"""Load evictions from the "Export Log" CSV of the Albany Evictions Logger sheet.

Usage:
    python populate_evictions.py --evictions export-log.csv --dry-run   # preview, changes nothing
    python populate_evictions.py --evictions export-log.csv             # check, then replace

The CSV needs the columns Caseid, Petitioner, Date and MatchedName.
Each case is linked to a landlord group when it loads (see resolve_groups), and the
site joins on that group rather than on the spelling of the owner's name.
The load stops without changing anything when a check fails. Use --force to
load anyway after reading the summary.

The eviction table needs its group_id column first: run link_eviction_groups.py once.
"""
import argparse
import csv
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

import job_errors
from sqlalchemy import inspect

from models import db, Alias, Eviction, DataLoad, sync_data_load_id_sequence
from app import app

REQUIRED_COLUMNS = ["Caseid", "Petitioner", "Date", "MatchedName"]
# The sheet stores most dates as 4/19/2023, but recent cases from the Apps Script
# arrive as text such as "Monday November 2, 2026".
DATE_FORMATS = ["%m/%d/%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%m/%d/%y", "%A %B %d, %Y", "%B %d, %Y"]
# The new file must hold at least this share of the cases already loaded.
MIN_SHARE_OF_EXISTING = 0.95
# At least this share of cases must have a matched owner.
MIN_MATCHED_SHARE = 0.5
# Past-year cases linked to a landlord group must be at least this share of those linked
# now. A big drop means owner spellings stopped lining up with the site's aliases.
MIN_SHARE_OF_LINKED = 0.9


def parse_date(value):
	value = (value or "").strip()
	if not value or value == "#N/A":
		return None
	for fmt in DATE_FORMATS:
		try:
			return datetime.strptime(value, fmt)
		except ValueError:
			continue
	return None


def read_evictions(filename):
	"""Read the CSV and return (evictions, stats). Raises ValueError on a missing column."""
	with open(filename, "r", encoding="utf-8-sig", newline="") as file:
		reader = csv.DictReader(file)
		missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
		if missing:
			raise ValueError(
				"Missing column(s): %s. Found: %s" % (", ".join(missing), ", ".join(reader.fieldnames or []))
			)

		evictions = []
		seen_cases = set()
		stats = Counter()
		for row in reader:
			caseid = (row["Caseid"] or "").strip()
			if not caseid:
				stats["blank_caseid"] += 1
				continue
			if caseid in seen_cases:
				stats["duplicate_caseid"] += 1
				continue
			seen_cases.add(caseid)

			raw_date = (row["Date"] or "").strip()
			case_date = parse_date(raw_date)
			if raw_date and raw_date != "#N/A" and case_date is None:
				stats["unreadable_date"] += 1

			matched_name = (row["MatchedName"] or "").strip() or None
			evictions.append({
				"caseid": caseid,
				"petitioner": (row["Petitioner"] or "").strip(),
				"case_date": case_date,
				"matched_name": matched_name,
			})
		return evictions, stats


def name_key(name):
	"""Same key the sheet uses: capitals, letters and numbers only."""
	return re.sub(r"[^0-9A-Za-z]", "", name or "").upper()


class GroupLookup:
	"""Finds the landlord group for an owner name from the site's aliases.

	aliases: list of (name, group_id) from the alias table.
	"""

	def __init__(self, aliases):
		self.by_name = {}
		self.by_key = {}
		for name, group_id in aliases:
			if group_id is None:
				continue
			self.by_name[name] = group_id
			self.by_key.setdefault(name_key(name), []).append((name, group_id))

	def resolve(self, owner):
		"""Return (site spelling, group_id, how) for an owner name.

		how is "exact" when the name is a site alias, "key" when it matches aliases by
		key (capitals, letters and digits) that all belong to one group, "ambiguous" when
		the key matches aliases of more than one group, and None when nothing matches.
		group_id is None unless how is "exact" or "key".
		"""
		if not owner:
			return owner, None, None
		if owner in self.by_name:
			return owner, self.by_name[owner], "exact"
		candidates = self.by_key.get(name_key(owner), [])
		groups = {g for _, g in candidates}
		if len(groups) == 1:
			return sorted(n for n, _ in candidates)[0], groups.pop(), "key"
		if len(groups) > 1:
			return owner, None, "ambiguous"
		return owner, None, None


def resolve_groups(evictions, aliases):
	"""Link each case to the landlord group of its matched owner.

	Sets "group_id" on every case, and changes "matched_name" to the site's spelling
	when the owner matches by key, so "Redway Properties, LLC" in the sheet shows as
	"Redway Properties LLC" on the site. Returns a Counter of how each owner resolved.
	"""
	lookup = GroupLookup(aliases)
	how_counts = Counter()
	for e in evictions:
		site_name, group_id, how = lookup.resolve(e["matched_name"])
		e["group_id"] = group_id
		if how == "key":
			e["matched_name"] = site_name
		if e["matched_name"]:
			how_counts[how or "none"] += 1
	return how_counts


def past_year_linked(evictions, today=None):
	one_year_ago = (today or datetime.now().date()) - timedelta(days=365)

	def day(d):
		# Accept datetime or date: production's case_date column is a DATE.
		return d.date() if isinstance(d, datetime) else d

	return sum(1 for e in evictions if e["group_id"] and e["case_date"] and day(e["case_date"]) >= one_year_ago)


def summarize(evictions, stats, existing_count, existing_linked_past_year=0):
	"""Return (summary lines, list of failed checks).

	existing_linked_past_year: past-year cases linked to a group in the table now.
	"""
	total = len(evictions)
	matched = [e for e in evictions if e["matched_name"]]
	dates = [e["case_date"] for e in evictions if e["case_date"]]
	unknown_owner_cases = [e for e in matched if not e["group_id"]]
	unknown_owners = {e["matched_name"] for e in unknown_owner_cases}
	linked_past_year = past_year_linked(evictions)

	lines = [
		"Cases in file:             %d" % total,
		"Cases already loaded:      %d" % existing_count,
		"Cases with a matched owner: %d (%.0f%%)" % (len(matched), 100.0 * len(matched) / total if total else 0),
		"Cases linked to a landlord: %d" % (len(matched) - len(unknown_owner_cases)),
		"    by exact alias spelling: %d" % stats["exact"],
		"    by key, respelled:       %d" % stats["key"],
		"Matched owners not on site: %d owners, %d cases" % (len(unknown_owners), len(unknown_owner_cases)),
		"    key fits several groups: %d cases" % stats["ambiguous"],
		"Past-year cases linked:    %d (now %d)" % (linked_past_year, existing_linked_past_year),
		"Duplicate case IDs skipped: %d" % stats["duplicate_caseid"],
		"Rows with no case ID:      %d" % stats["blank_caseid"],
		"Unreadable dates:          %d" % stats["unreadable_date"],
		"Court dates:               %s to %s" % (
			min(dates).date() if dates else "none", max(dates).date() if dates else "none"),
	]
	if unknown_owners:
		top = Counter(e["matched_name"] for e in unknown_owner_cases).most_common(10)
		lines.append("Busiest owners not on site (add them, or their spelling, to the site's aliases):")
		lines += ["    %4d  %s" % (n, name) for name, n in top]

	failures = []
	if total == 0:
		failures.append("The file has no cases.")
	if existing_count and total < MIN_SHARE_OF_EXISTING * existing_count:
		failures.append("The file has %d cases, fewer than %d%% of the %d already loaded." % (
			total, int(MIN_SHARE_OF_EXISTING * 100), existing_count))
	if total and len(matched) < MIN_MATCHED_SHARE * total:
		failures.append("Only %d of %d cases have a matched owner." % (len(matched), total))
	if existing_linked_past_year and linked_past_year < MIN_SHARE_OF_LINKED * existing_linked_past_year:
		failures.append("Only %d past-year cases link to a landlord, fewer than %d%% of the %d linked now." % (
			linked_past_year, int(MIN_SHARE_OF_LINKED * 100), existing_linked_past_year))
	if stats["unreadable_date"] > 0.01 * max(total, 1):
		failures.append("%d dates could not be read." % stats["unreadable_date"])
	return lines, failures


def replace_evictions(evictions, filename):
	db.session.query(Eviction).delete()
	db.session.bulk_save_objects([Eviction(**e) for e in evictions])
	sync_data_load_id_sequence(db.session)
	db.session.add(DataLoad(
		dataset="evictions",
		loaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
		row_count=len(evictions),
		source=filename[-250:],
	))
	db.session.commit()


def main():
	parser = argparse.ArgumentParser(description="Populate evictions from spreadsheet into DB")
	parser.add_argument("--evictions", type=str, required=True, help="Export Log CSV")
	parser.add_argument("--dry-run", action="store_true", help="Print the summary and change nothing")
	parser.add_argument("--force", action="store_true", help="Load even if a check fails")
	args = parser.parse_args()

	try:
		evictions, stats = read_evictions(args.evictions)
	except ValueError as err:
		print("Stopped: %s" % err)
		return 1

	with app.app_context():
		columns = {c["name"] for c in inspect(db.engine).get_columns(Eviction.__tablename__)}
		if "group_id" not in columns:
			print("Stopped: the eviction table has no group_id column. Run link_eviction_groups.py first.")
			return 1
		DataLoad.__table__.create(db.engine, checkfirst=True)
		existing_count = db.session.query(Eviction).count()
		one_year_ago = datetime.now() - timedelta(days=365)
		existing_linked_past_year = db.session.query(Eviction)\
			.filter(Eviction.group_id.isnot(None), Eviction.case_date >= one_year_ago).count()
		aliases = db.session.query(Alias.name, Alias.group_id).all()
		stats.update(resolve_groups(evictions, aliases))

		lines, failures = summarize(evictions, stats, existing_count, existing_linked_past_year)
		print("\n".join(lines))
		for failure in failures:
			print("Check failed: %s" % failure)

		if args.dry_run:
			print("Dry run: nothing was changed.")
			return 1 if failures else 0
		if failures and not args.force:
			print("Stopped: nothing was changed. Fix the file, or rerun with --force after reading the summary.")
			return 1

		replace_evictions(evictions, args.evictions)
		print("Loaded %d cases." % len(evictions))
	return 0


if __name__ == "__main__":
	sys.exit(job_errors.run(main))
