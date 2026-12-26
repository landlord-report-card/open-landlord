"""Join landlords a person confirmed are one owner under two names.

Usage:
    python join_landlords.py landlord-joins.csv --splits group-splits.csv            # preview, changes nothing
    ... --report join-changes.csv                                                    # also list every change
    ... --apply                                                                      # save, in one transaction

landlord-joins.csv has one row per pair of names: old_name, new_name, old_group_id, new_group_id, decision.
Only rows with "same" in the decision column are joined. Blank, "different" and anything else join nobody.

Run it after the owner refresh and before link_eviction_groups.py --apply and populate_ownership.py. Those two
work from the names this script joins, so new cases, code cases and units follow the joined landlord too.

What it changes
- The landlord with the most properties stays, and keeps its page. A tie goes to the one with the most cases.
- Every name, property and eviction of the others moves to it, and their emptied landlord rows are removed.
  Links to the removed pages forward to it.
- A former owner the refresh added as a name without a page joins the same way.
- A name that isn't on the site at all becomes one of the landlord's names, so its past cases count too.
- Joins chain: if A is B and B is C, all three become one landlord.

It stops without changing anything when a joined landlord would hold two names someone decided are
different, two names a person split apart (--splits), or when a name is now in another group than when the
decision was made. It is safe to run again: a second run finds nothing to change.
"""
import argparse
import csv
import sys
from collections import Counter, defaultdict

from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

import ownership
from app import app
from link_eviction_groups import LOCK_TIMEOUT
from models import db, Alias, Eviction, Landlord, Ownership, Property, save_redirects
from populate_evictions import GroupLookup, name_key

NAME_MAX = 80
COLUMNS = {"old_name", "new_name", "old_group_id", "new_group_id", "decision"}
REPORT_FIELDS = ["change", "item", "detail", "old_group_id", "new_group_id"]


def read_csv(path):
	with open(path, encoding="utf-8-sig", newline="") as f:
		return list(csv.DictReader(f))


def read_joins(rows):
	"""(pairs decided "same", pairs decided "different"). Every other decision is left out."""
	if rows and not COLUMNS <= set(rows[0]):
		raise ValueError("The joins file is missing columns: %s" % ", ".join(sorted(COLUMNS - set(rows[0]))))
	decided = defaultdict(list)
	for row in rows:
		decided[(row["decision"] or "").strip().lower()].append(row)
	return decided["same"], decided["different"]


class Plan:
	def __init__(self):
		self.moved_to = {}           # group id -> the group it joins
		self.new_aliases = {}        # name -> group id
		self.removed_landlords = []  # landlord row ids
		self.without_page = set()    # groups that join another and never had a landlord row
		self.moved = Counter()       # table -> rows that move
		self.landlords = []          # (name that stays, [names that join it])
		self.skipped = []            # pairs that can't be joined because neither has a landlord page
		self.problems = []           # reasons not to save
		self.report = []

	def note(self, change, item, detail, old, new):
		self.report.append(dict(zip(REPORT_FIELDS, (change, item, detail, old, new))))

	def __bool__(self):
		return bool(self.moved_to or self.new_aliases)


class Clusters:
	"""Which groups and new names end up together."""

	def __init__(self):
		self.parent = {}

	def find(self, item):
		self.parent.setdefault(item, item)
		while self.parent[item] != item:
			item = self.parent[item]
		return item

	def join(self, a, b):
		self.parent[self.find(b)] = self.find(a)

	def all(self):
		found = defaultdict(list)
		for item in list(self.parent):
			found[self.find(item)].append(item)
		return list(found.values())


def make_plan(joins, different, split_rows, aliases, landlords, properties, evictions):
	"""Work out every change. Touches no database.

	aliases: (id, name, group). landlords: (id, name, group). properties: (id, parcel, group).
	evictions: (id, matched name, group).
	"""
	plan, lookup, clusters = Plan(), GroupLookup([(name, group_id) for _, name, group_id in aliases]), Clusters()
	rows_of = defaultdict(list)
	for row_id, name, group_id in landlords:
		rows_of[group_id].append((row_id, name))
	group_ids = set(rows_of) | {group_id for _, _, group_id in aliases}

	def shown_alike(a, b):
		"""The site shows two groups under one name: "Oak & Elm LLC" and "Oak and Elm, LLC"."""
		return bool({ownership._same_words(n) for _, n in rows_of[a]} & {ownership._same_words(n) for _, n in rows_of[b]})

	def place(name, group_id):
		"""("group", id) for a name on the site, or ("name", key) for one that isn't."""
		_, found, how = lookup.resolve(name.strip())
		if how == "ambiguous":
			raise ValueError("%s is in more than one landlord group." % name)
		if found and group_id in group_ids and found != group_id:
			if not shown_alike(found, group_id):
				raise ValueError("%s is no longer in the group it had when this was decided." % name)
			return "group", group_id
		if found or group_id in group_ids:
			return "group", found or group_id
		return "name", name_key(name)

	spelling = {}
	for row in joins:
		try:
			ends = [place(row[side + "_name"], row[side + "_group_id"]) for side in ("old", "new")]
		except ValueError as err:
			plan.problems.append("%s and %s: %s" % (row["old_name"], row["new_name"], err))
			continue
		for side, end in zip(("old", "new"), ends):
			if end[0] == "name":
				spelling.setdefault(end, " ".join(row[side + "_name"].split())[:NAME_MAX].strip())
		clusters.join(*ends)

	parcels = Counter(group_id for _, _, group_id in properties)
	cases = Counter(group_id for _, _, group_id in evictions)
	target_of = {}
	for members in clusters.all():
		groups = [value for kind, value in members if kind == "group"]
		# The refresh adds former owners as names without a landlord page. They can join one, but not be the one that stays.
		shown = [g for g in groups if rows_of.get(g)]
		if not shown:
			plan.skipped.append(" and ".join(sorted([spelling[m] for m in members if m in spelling]
			                                        + [n for _, n, g in aliases if g in groups])))
			continue
		stays = min(shown, key=lambda g: (-parcels[g], -cases[g], rows_of[g][0][0]))
		joined = []
		for kind, value in members:
			target_of[(kind, value)] = stays
			if kind == "name":
				plan.new_aliases[spelling[(kind, value)]] = stays
				joined.append(spelling[(kind, value)])
				plan.note("name added", spelling[(kind, value)], "wasn't on the site", "", stays)
			elif value != stays:
				plan.moved_to[value] = stays
				if not rows_of.get(value):
					former = sorted(n for _, n, g in aliases if g == value)
					joined += former
					plan.without_page.add(value)
					plan.note("former owner joined", "; ".join(former), "now part of %s" % rows_of[stays][0][1], value, stays)
				for row_id, name in rows_of.get(value, []):
					plan.removed_landlords.append(row_id)
					joined.append(name)
					plan.note("landlord joined", name, "now part of %s" % rows_of[stays][0][1], value, stays)
		if joined:
			plan.landlords.append((rows_of[stays][0][1], sorted(joined)))

	for table, rows in (("alias", aliases), ("property", properties), ("eviction", evictions)):
		for row_id, item, group_id in rows:
			if group_id in plan.moved_to:
				plan.moved[table] += 1
				plan.note("%s moved" % table, item if table != "eviction" else "case row %d" % row_id,
				          item if table == "eviction" else "", group_id, plan.moved_to[group_id])

	def group_after(name, group_id=None):
		try:
			end = place(name, group_id)
		except ValueError:
			return None
		return target_of.get(end, end[1] if end[0] == "group" else None)

	touched = set(target_of.values())
	for row in different:
		a, b = (group_after(row[side + "_name"], row[side + "_group_id"]) for side in ("old", "new"))
		if a is not None and a == b and a in touched:
			plan.problems.append("%s and %s were decided different, but other joins put them together." % (row["old_name"], row["new_name"]))

	# Names a person split apart must not come back together. Change the split first if they should.
	names_after = defaultdict(list)
	for _, name, group_id in aliases:
		after = plan.moved_to.get(group_id, group_id)
		if after in touched:
			names_after[after].append(name)
	for name, group_id in plan.new_aliases.items():
		names_after[group_id].append(name)
	part = {name_key(r["name"]): (r["old_group_id"], r["new_group_id"]) for r in split_rows}
	for group_id, names in names_after.items():
		parts = defaultdict(dict)
		for name in names:
			if name_key(name) in part:
				old, new = part[name_key(name)]
				parts[old].setdefault(new, name)
		for found in parts.values():
			if len(found) > 1:
				plan.problems.append("These were split apart in the group review, but would be joined again: %s" % "; ".join(sorted(found.values())))
	return plan


##########################################
# Database
##########################################

def read_site():
	return {
		"aliases": [tuple(r) for r in db.session.query(Alias.id, Alias.name, Alias.group_id)],
		"landlords": [tuple(r) for r in db.session.query(Landlord.id, Landlord.name, Landlord.group_id).order_by(Landlord.id)],
		"properties": [tuple(r) for r in db.session.query(Property.id, Property.parcel_id, Property.group_id)],
		"evictions": [tuple(r) for r in db.session.query(Eviction.id, Eviction.matched_name, Eviction.group_id)],
	}


def counts(conn):
	found = {t: conn.execute(text("SELECT COUNT(*) FROM %s" % t)).scalar() for t in ("alias", "landlord", "property", "eviction")}
	found["linked evictions"] = conn.execute(text("SELECT COUNT(group_id) FROM eviction")).scalar()
	# A group with properties, cases or names but no landlord row would break its page.
	for table in ("property", "eviction", "alias"):
		found["%s rows with no landlord" % table] = conn.execute(text(
			"SELECT COUNT(*) FROM %s t WHERE t.group_id IS NOT NULL AND NOT EXISTS "
			"(SELECT 1 FROM landlord l WHERE l.group_id = t.group_id)" % table)).scalar()
	return found


def save(plan):
	"""Write the plan in one transaction. Any surprise rolls all of it back."""
	has_ownership = inspect(db.engine).has_table(Ownership.__tablename__)
	with db.engine.begin() as conn:
		if db.engine.dialect.name == "postgresql":
			conn.execute(text("SET LOCAL lock_timeout = '%s'" % LOCK_TIMEOUT))
		before, moved = counts(conn), Counter()
		for old, new in plan.moved_to.items():
			for table in ("alias", "property", "eviction"):
				moved[table] += conn.execute(text("UPDATE %s SET group_id = :new WHERE group_id = :old" % table), {"new": new, "old": old}).rowcount
			if has_ownership:
				conn.execute(text("UPDATE ownership SET owner_key = :new WHERE owner_key = :old"), {"new": new, "old": old})
		if +moved != +plan.moved:
			raise RuntimeError("The site changed since the preview, so nothing was saved: %s, not %s" % (dict(moved), dict(plan.moved)))
		for row_id in plan.removed_landlords:
			conn.execute(text("DELETE FROM landlord WHERE id = :id"), {"id": row_id})
		save_redirects(conn, plan.moved_to)
		# The live alias table has no id counter, so ids continue from the highest.
		next_id = (conn.execute(text("SELECT MAX(id) FROM alias")).scalar() or 0) + 1
		for n, (name, group_id) in enumerate(plan.new_aliases.items()):
			conn.execute(text("INSERT INTO alias (id, name, group_id) VALUES (:id, :name, :g)"), {"id": next_id + n, "name": name, "g": group_id})
		after = counts(conn)
		before["landlord"] -= len(plan.removed_landlords)
		before["alias"] += len(plan.new_aliases)
		before["alias rows with no landlord"] -= sum(1 for r in plan.report if r["change"] == "alias moved" and r["old_group_id"] in plan.without_page)
		if before != after:
			raise RuntimeError("Row counts are not what they should be, so nothing was saved: %s, not %s" % (after, before))
	return has_ownership


def main(argv=None):
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument("joins", help="landlord-joins.csv")
	parser.add_argument("--splits", required=True, help="group-splits.csv, to keep split landlords apart")
	parser.add_argument("--report", help="write every change to this CSV")
	parser.add_argument("--apply", action="store_true", help="save the changes")
	args = parser.parse_args(argv)

	try:
		joins, different = read_joins(read_csv(args.joins))
	except ValueError as err:
		print("Stopped: %s" % err)
		return 1
	with app.app_context():
		print("Database: %s on %s" % (db.engine.url.database, db.engine.url.host or "this machine"))
		print("Pairs decided same: %d, different: %d" % (len(joins), len(different)))
		plan = make_plan(joins, different, read_csv(args.splits), **read_site())
		print("Landlords joined into another: %d" % len(plan.removed_landlords))
		print("Names added:                   %d" % len(plan.new_aliases))
		for table, label in (("alias", "Names moved:"), ("property", "Properties moved:"), ("eviction", "Evictions moved:")):
			print("%-30s %d" % (label, plan.moved[table]))
		for name, joined in sorted(plan.landlords):
			print("    %s  <-  %s" % (name, "; ".join(joined)))
		for names in plan.skipped:
			print("Skipped, neither has a landlord page: %s" % names)
		if args.report:
			with open(args.report, "w", newline="", encoding="utf-8") as f:
				writer = csv.DictWriter(f, REPORT_FIELDS)
				writer.writeheader()
				writer.writerows(plan.report)
			print("Every change is listed in %s" % args.report)
		for problem in plan.problems:
			print("PROBLEM: %s" % problem)
		if plan.problems:
			print("Stopped: nothing was changed.")
			return 1
		if not plan:
			print("Nothing to change.")
			return 0
		if not args.apply:
			print("Preview: nothing was changed. Rerun with --apply to save.")
			return 0
		# End the read above, or its lock would block the writes.
		db.session.rollback()
		db.session.close()
		try:
			has_ownership = save(plan)
		except OperationalError as err:
			if "lock timeout" not in str(err):
				raise
			print("Stopped: the site was using these tables. Nothing was changed. Run it again.")
			return 1
		print("Saved. Next: link_eviction_groups.py --apply%s" % (
			", then reload the history with populate_ownership.py" if has_ownership else ", then populate_ownership.py"))
	return 0


if __name__ == "__main__":
	sys.exit(main())
