"""Add the eviction table's group_id column, and link loaded cases to landlord groups.

Usage:
    python link_eviction_groups.py            # preview, changes nothing
    python link_eviction_groups.py --apply    # add the column if missing, then save the links

Run it once before deploying the code that reads eviction.group_id. It is safe to run
again, for example after an owner refresh: it links each case from its matched owner
name with the same rules as populate_evictions.py, and never removes a link that the
current aliases cannot rebuild.

Adding the column is a quick change in Postgres: the column is empty and nullable, so
the running site, which does not read it yet, is not affected. It does need a brief
exclusive lock on the table. The script waits at most LOCK_TIMEOUT for it, so a busy
site query makes it stop with nothing changed (run it again) rather than queue up and
hold the site's own reads behind it.
"""
import argparse
import sys
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

from models import db, Alias, Eviction
from app import app
from populate_evictions import GroupLookup

COLUMN_DDL = "ALTER TABLE eviction ADD COLUMN group_id VARCHAR(256)"
INDEX_DDL = "CREATE INDEX IF NOT EXISTS ix_eviction_group_id ON eviction (group_id)"
LOCK_TIMEOUT = "5s"


def has_group_column():
	return "group_id" in {c["name"] for c in inspect(db.engine).get_columns(Eviction.__tablename__)}


def in_past_year(case_date, now=None):
	"""True when case_date is within 365 days of now.

	Production stores eviction.case_date as a Postgres DATE, so the driver returns
	datetime.date, while the model and SQLite give datetime. Compare as dates.
	"""
	if case_date is None:
		return False
	if isinstance(case_date, datetime):
		case_date = case_date.date()
	return case_date >= ((now or datetime.now()) - timedelta(days=365)).date()


def plan_links(cases, aliases):
	"""Work out the group for each case.

	cases: list of (id, matched_name, current group_id or None, case_date).
	Returns (updates, stats): updates maps case id to its new group_id.
	"""
	lookup = GroupLookup(aliases)
	updates = {}
	stats = Counter()
	for case_id, matched_name, current, case_date in cases:
		_, group_id, how = lookup.resolve(matched_name)
		past_year = in_past_year(case_date)
		if matched_name:
			stats["matched"] += 1
		if how:
			stats[how] += 1
		if group_id is None and current is not None:
			# The aliases no longer resolve this owner. Keep the link it had.
			stats["kept"] += 1
			group_id = current
		if group_id is not None:
			stats["linked"] += 1
			stats["linked_past_year"] += past_year
		if current is not None:
			stats["linked_before"] += 1
			stats["linked_before_past_year"] += past_year
		if group_id != current:
			updates[case_id] = group_id
			stats["moved" if current is not None else "new"] += 1
	return updates, stats


def main():
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument("--apply", action="store_true", help="Add the column if missing and save the links")
	args = parser.parse_args()

	with app.app_context():
		column_exists = has_group_column()
		aliases = db.session.query(Alias.name, Alias.group_id).all()
		if column_exists:
			cases = db.session.query(Eviction.id, Eviction.matched_name, Eviction.group_id, Eviction.case_date).all()
		else:
			cases = [(i, name, None, d) for i, name, d in
			         db.session.query(Eviction.id, Eviction.matched_name, Eviction.case_date).all()]
		# How the site links today, by exact alias spelling, for comparison.
		alias_names = {name for name, group_id in aliases if group_id is not None}
		exact_past_year = sum(1 for _, name, _, d in cases if name in alias_names and in_past_year(d))

		updates, stats = plan_links(cases, aliases)
		print("group_id column:             %s" % ("present" if column_exists else "missing, will be added"))
		print("Cases:                       %d" % len(cases))
		print("Cases with a matched owner:  %d" % stats["matched"])
		print("Linked before:               %d (%d past year)" % (stats["linked_before"], stats["linked_before_past_year"]))
		print("Linked after:                %d (%d past year)" % (stats["linked"], stats["linked_past_year"]))
		print("    by exact alias spelling: %d" % stats["exact"])
		print("    by key:                  %d" % stats["key"])
		print("    kept, aliases no longer match: %d" % stats["kept"])
		print("    key fits several groups, left unlinked: %d" % stats["ambiguous"])
		print("Past-year cases the site links by exact spelling today: %d" % exact_past_year)
		print("Cases to change:             %d new links, %d moved to another group" % (stats["new"], stats["moved"]))

		if not args.apply:
			print("Preview: nothing was changed. Rerun with --apply to save.")
			return 0

		# End the read above, or its lock on the table would block the column change.
		db.session.rollback()
		db.session.close()
		try:
			save(updates, column_exists)
		except OperationalError as err:
			if "lock timeout" not in str(err):
				raise
			print("Stopped: the site was using the eviction table. Nothing was changed. Run it again.")
			return 1
		print("Saved: %d cases changed." % len(updates))
	return 0


def save(updates, column_exists):
	"""Add the column and index if missing, and save the links, in one transaction."""
	with db.engine.begin() as conn:
		if db.engine.dialect.name == "postgresql":
			conn.execute(text("SET LOCAL lock_timeout = '%s'" % LOCK_TIMEOUT))
		if not column_exists:
			conn.execute(text(COLUMN_DDL))
		conn.execute(text(INDEX_DDL))
		if updates:
			save_links(conn, updates)


SAVE_BATCH = 1000


def save_links(conn, updates):
	"""Write the links. On Postgres, send them in batches of SAVE_BATCH rows per
	statement, so the eviction table (locked by the column change) is held for
	seconds, not one round trip per case."""
	rows = list(updates.items())
	if conn.dialect.name != "postgresql":
		conn.execute(text("UPDATE eviction SET group_id = :group_id WHERE id = :id"),
		             [{"id": case_id, "group_id": group_id} for case_id, group_id in rows])
		return
	for start in range(0, len(rows), SAVE_BATCH):
		chunk = rows[start:start + SAVE_BATCH]
		values = ", ".join("(CAST(:i%d AS INTEGER), CAST(:g%d AS VARCHAR))" % (n, n) for n in range(len(chunk)))
		params = {}
		for n, (case_id, group_id) in enumerate(chunk):
			params["i%d" % n] = case_id
			params["g%d" % n] = group_id
		conn.execute(text("UPDATE eviction AS e SET group_id = v.group_id FROM (VALUES %s) AS v(id, group_id) "
		                  "WHERE e.id = v.id" % values), params)


if __name__ == "__main__":
	sys.exit(main())
