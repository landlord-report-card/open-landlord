"""Load the ownership history, so code cases and units count for whoever owned the property then.

Usage:
    python populate_ownership.py ownership-history.csv            # preview, changes nothing
    python populate_ownership.py ownership-history.csv --apply    # replace the ownership table

    --same-owner possible-same-owner.csv    also join the renames a person confirmed there
                                            ("same" in the decision column), and stop treating
                                            the ones marked "different" as possible renames

Owner names are matched to landlord groups with the site's aliases when this runs, so run it
again after an owner refresh. Until it has run once, the site counts everything for the current
owner, as before. The new table is created if it's missing, and replaced in one transaction.
"""
import argparse
import sys
from collections import Counter
from datetime import datetime, timezone

import ownership
from app import app
from models import db, Alias, DataLoad, Ownership, Property, sync_data_load_id_sequence

# Refuse a history that covers less of the site than this. It is probably the wrong file.
MIN_COVERAGE = 0.95


def summarize(records, site_groups):
	"""Return (lines, failures) for a loaded history."""
	parcels = {r["parcel_id"] for r in records}
	current = [r for r in records if r["until_date"] is None]
	how = Counter("unlisted" if r["owner_key"].startswith(ownership.UNLISTED_PREFIX)
	              else "same" if r["owner_key"] == site_groups[r["parcel_id"]] else "other" for r in current)
	coverage = len(parcels) / len(site_groups) if site_groups else 0
	lines = [
		"Site properties with history:        %d of %d" % (len(parcels), len(site_groups)),
		"Owner records:                       %d" % len(records),
		"Current owner is the site's owner:   %d" % how["same"],
		"Current owner is another landlord:   %d" % how["other"],
		"Current owner isn't on the site:     %d" % how["unlisted"],
	]
	failures = []
	if coverage < MIN_COVERAGE:
		failures.append("only %.0f%% of the site's properties are in the history." % (100 * coverage))
	return lines, failures


def replace_ownership(records, filename):
	db.session.query(Ownership).delete()
	# render_nulls keeps rows with and without empty fields in the same batches.
	db.session.bulk_insert_mappings(Ownership, records, render_nulls=True)
	sync_data_load_id_sequence(db.session)
	db.session.add(DataLoad(
		dataset="ownership",
		loaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
		row_count=len(records),
		source=filename[-250:],
	))
	db.session.commit()


def main():
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument("history", help="ownership-history.csv")
	parser.add_argument("--same-owner", help="possible-same-owner.csv with decisions filled in")
	parser.add_argument("--apply", action="store_true", help="Replace the ownership table")
	args = parser.parse_args()

	history = ownership.read_history(args.history)
	confirmed = ownership.read_confirmed_renames(args.same_owner) if args.same_owner else set()
	rejected = ownership.read_rejected_renames(args.same_owner) if args.same_owner else set()
	with app.app_context():
		site_groups = dict(db.session.query(Property.parcel_id, Property.group_id))
		aliases = db.session.query(Alias.name, Alias.group_id).all()
		records = ownership.ownership_records(
			history, site_groups, aliases, lambda row: (row.parcel_id, row.start) in confirmed,
			lambda row: (row.parcel_id, row.start) in rejected)
		lines, failures = summarize(records, site_groups)
		print("\n".join(lines))
		if args.same_owner:
			print("Confirmed renames joined:            %d" % len(confirmed))
			print("Renames ruled out:                   %d" % len(rejected))
		for failure in failures:
			print("Stopped: %s Nothing was changed." % failure)
		if failures:
			return 1
		if not args.apply:
			print("Preview: nothing was changed. Rerun with --apply to save.")
			return 0
		# End the read above, or its lock could block creating the table.
		db.session.rollback()
		Ownership.__table__.create(db.engine, checkfirst=True)
		DataLoad.__table__.create(db.engine, checkfirst=True)
		replace_ownership(records, args.history)
		print("Saved: %d owner records." % len(records))
	return 0


if __name__ == "__main__":
	sys.exit(main())
