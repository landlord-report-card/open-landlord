"""Load evictions from the "Export Log" CSV of the Albany Evictions Logger sheet.

Usage:
    python populate_evictions.py --evictions export-log.csv --dry-run   # preview, changes nothing
    python populate_evictions.py --evictions export-log.csv             # check, then replace

The CSV needs the columns Caseid, Petitioner, Date and MatchedName.
The load stops without changing anything when a check fails. Use --force to
load anyway after reading the summary.
"""
import argparse
import csv
import sys
from collections import Counter
from datetime import datetime, timezone

from models import db, Alias, Eviction, DataLoad
from app import app

REQUIRED_COLUMNS = ["Caseid", "Petitioner", "Date", "MatchedName"]
# The sheet stores most dates as 4/19/2023, but recent cases from the Apps Script
# arrive as text such as "Monday November 2, 2026".
DATE_FORMATS = ["%m/%d/%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%m/%d/%y", "%A %B %d, %Y", "%B %d, %Y"]
# The new file must hold at least this share of the cases already loaded.
MIN_SHARE_OF_EXISTING = 0.95
# At least this share of cases must have a matched owner.
MIN_MATCHED_SHARE = 0.5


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


def summarize(evictions, stats, existing_count, alias_names):
	"""Return (summary lines, list of failed checks)."""
	total = len(evictions)
	matched = [e for e in evictions if e["matched_name"]]
	dates = [e["case_date"] for e in evictions if e["case_date"]]
	unknown_owner_cases = [e for e in matched if e["matched_name"] not in alias_names]
	unknown_owners = {e["matched_name"] for e in unknown_owner_cases}

	lines = [
		"Cases in file:             %d" % total,
		"Cases already loaded:      %d" % existing_count,
		"Cases with a matched owner: %d (%.0f%%)" % (len(matched), 100.0 * len(matched) / total if total else 0),
		"Matched owners not on site: %d owners, %d cases" % (len(unknown_owners), len(unknown_owner_cases)),
		"Duplicate case IDs skipped: %d" % stats["duplicate_caseid"],
		"Rows with no case ID:      %d" % stats["blank_caseid"],
		"Unreadable dates:          %d" % stats["unreadable_date"],
		"Court dates:               %s to %s" % (
			min(dates).date() if dates else "none", max(dates).date() if dates else "none"),
	]
	if unknown_owners:
		top = Counter(e["matched_name"] for e in unknown_owner_cases).most_common(10)
		lines.append("Busiest owners not on site (spelling must match exactly):")
		lines += ["    %4d  %s" % (n, name) for name, n in top]

	failures = []
	if total == 0:
		failures.append("The file has no cases.")
	if existing_count and total < MIN_SHARE_OF_EXISTING * existing_count:
		failures.append("The file has %d cases, fewer than %d%% of the %d already loaded." % (
			total, int(MIN_SHARE_OF_EXISTING * 100), existing_count))
	if total and len(matched) < MIN_MATCHED_SHARE * total:
		failures.append("Only %d of %d cases have a matched owner." % (len(matched), total))
	if stats["unreadable_date"] > 0.01 * max(total, 1):
		failures.append("%d dates could not be read." % stats["unreadable_date"])
	return lines, failures


def replace_evictions(evictions, filename):
	db.session.query(Eviction).delete()
	db.session.bulk_save_objects([Eviction(**e) for e in evictions])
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
		DataLoad.__table__.create(db.engine, checkfirst=True)
		existing_count = db.session.query(Eviction).count()
		alias_names = {name for (name,) in db.session.query(Alias.name)}

		lines, failures = summarize(evictions, stats, existing_count, alias_names)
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
	sys.exit(main())
