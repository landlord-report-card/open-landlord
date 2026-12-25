"""Separate landlords who were wrongly grouped together, and join the owners the site holds twice.

Usage:
    python split_landlord_groups.py --splits group-splits.csv --groupings owner-groups-corrected.csv \\
        --history ownership-history.csv              # preview, changes nothing
    ... --report split-changes.csv                   # also list every change in a CSV
    ... --apply                                      # save, in one transaction

build_group_splits.py makes the first two files from the decisions in landlord-group-review.xlsx.
The history is the ownership-history.csv that populate_ownership.py loads.

Run it before populate_owners.py (the owner refresh), then run link_eviction_groups.py --apply after the
refresh. Never run populate_db.py afterwards: it rebuilds the old groups. If the ownership table is already
loaded, reload it with populate_ownership.py, because it stores group ids too.

What it changes
- Aliases: each separated name moves to its landlord's new group. Names match on letters and digits only.
- Landlords: a new row for each separated landlord that has a name on the site. If the old group was shown
  under a name that moves away, its row gets the name and address of the landlord that stays.
- Properties: the site does not record which name owns a property, only the group. Each one goes to the
  landlord that owned it when the site's owner list was made (SITE_OWNER_LIST_DATE) by the history, else the
  only one that ever owned it, else its owner in the 2023 file. If none of those settles it, it stays with
  the landlord the site shows for it today and is listed. The owner refresh then sets every property from
  the newest city list.
- Evictions: each linked case follows its matched owner name.
- Joined owners: when two groups hold the same name, apart from punctuation, spacing and capitals, they
  become one. Names that differ in any letter or digit are never joined. An emptied landlord row is removed.

It is safe to run again: a second run finds nothing to change.
"""
import argparse
import csv
import sys
from collections import Counter, defaultdict

from sqlalchemy import func, inspect, text
from sqlalchemy.exc import OperationalError

from app import app
from link_eviction_groups import LOCK_TIMEOUT, plan_links
from models import db, Alias, DataLoad, Eviction, Landlord, Property, save_redirects
from build_group_splits import name_key, read_csv, write_csv

# The date the site's owner list best agrees with, until the owner refresh replaces it.
SITE_OWNER_LIST_DATE = "2025-03-01"
REPORT_FIELDS = ["change", "item", "detail", "old_group_id", "new_group_id", "why"]


class Decisions:
	"""Where each owner name belongs, from the two files build_group_splits.py makes."""

	def __init__(self, split_rows, grouping_rows):
		self.new_group = {}  # (old group, name key) -> new group, for the groups that are split
		self.landlord = {}   # group -> (name to show, address)
		self.file_group = {}  # name key -> group in the corrected grouping file
		self.parcel_groups = defaultdict(set)  # parcel -> groups in the corrected grouping file
		for row in grouping_rows:
			key, group_id = name_key(row["name"]), row["group_id"]
			if self.file_group.setdefault(key, group_id) != group_id:
				raise ValueError("%s is in two groups of the grouping file" % row["name"])
			self.parcel_groups[row["parcel_id"]].add(group_id)
		for row in split_rows:
			old, new, key = row["old_group_id"], row["new_group_id"], row["key"]
			if row["action"] not in ("keep", "split") or not (old and new and key):
				raise ValueError("Unexpected row in the splits file: %s" % dict(row))
			if self.new_group.setdefault((old, key), new) != new:
				raise ValueError("%s is listed for two groups" % row["name"])
			if self.file_group.get(key) != new:
				raise ValueError("%s has another group in the grouping file. Use the corrected file, not the 2023 original" % row["name"])
			self.landlord[new] = (row["landlord_name"], row["landlord_address"] or None)


def read_history(rows):
	"""parcel -> [(owner key, start date, end date)]. Blank dates mean unknown or current."""
	history = defaultdict(list)
	for row in rows:
		history[row["parcel"]].append((name_key(row["owner_name"]), row["start_date"] or "", row["end_date"] or ""))
	return history


def owner_of(parcel_id, groups_by_key, history, file_groups):
	"""(group, why) for a property of a split group. The group is None when no record settles it.

	groups_by_key: the names the site has in the old group, and where each one goes.
	"""
	choices = set(groups_by_key.values())
	if len(choices) == 1:
		return choices.pop(), "only landlord on the site"
	rows = history.get(parcel_id, [])
	then = [r for r in rows if r[1] <= SITE_OWNER_LIST_DATE and (not r[2] or r[2] >= SITE_OWNER_LIST_DATE)]
	for found, why in ((then, "owner on %s" % SITE_OWNER_LIST_DATE), (rows, "owner at another time")):
		groups = {groups_by_key[key] for key, _, _ in found if key in groups_by_key}
		if len(groups) == 1:
			return groups.pop(), why
	if len(file_groups & choices) == 1:
		return (file_groups & choices).pop(), "owner in the 2023 file"
	return None, "no record names one of these landlords"


class Plan:
	def __init__(self):
		self.aliases, self.properties, self.evictions = {}, {}, {}  # row id -> new group
		self.new_landlords = []      # {"name", "address", "group_id"}
		self.renamed_landlords = {}  # landlord row id -> {"name", "address"}
		self.removed_landlords = []  # landlord row ids
		self.moved_to = {}  # group whose names all moved to one other group -> that group
		self.unsettled = []          # properties no record settles: (parcel, address)
		self.unknown_aliases = []    # names in a split group that the splits file does not list
		self.problems = []           # reasons not to save
		self.report = []

	def note(self, change, item, detail, old, new, why=""):
		self.report.append(dict(zip(REPORT_FIELDS, (change, item, detail, old, new, why))))

	def __bool__(self):
		return bool(self.aliases or self.properties or self.evictions or self.new_landlords
		            or self.renamed_landlords or self.removed_landlords)


def plan_joins(plan, decisions, group_after, names, cases, parcels):
	"""{group: group it joins} for names, equal apart from punctuation, that are in more than one group.

	The group in the grouping file wins. For a name the file does not have, it is the one with the most
	cases, then the most properties. group_after: alias id -> group after the splits. names: alias id -> name.
	"""
	keys_in, groups_of, first_id = defaultdict(set), defaultdict(set), {}
	for alias_id, group_id in sorted(group_after.items()):
		key = name_key(names[alias_id])
		if group_id is not None and key:
			keys_in[group_id].add(key)
			groups_of[key].add(group_id)
			first_id.setdefault(group_id, alias_id)
	joins = {}
	for key, groups in sorted(groups_of.items()):
		if len(groups) < 2:
			continue
		target = decisions.file_group.get(key) or min(groups, key=lambda g: (-cases[g], -parcels[g], first_id[g]))
		for group_id in sorted(groups - {target}):
			if keys_in[group_id] != {key}:
				plan.problems.append("%s is in two groups, but the one to empty also holds other names: %s" % (key, group_id))
				continue
			joins[group_id] = target
	return joins


def make_plan(decisions, history, aliases, landlords, properties, evictions):
	"""Work out every change. Touches no database.

	aliases: (id, name, group). landlords: (id, name, address, group). properties: (id, parcel, address,
	group). evictions: (id, matched name, group).
	"""
	plan = Plan()
	split_groups = {old for old, _ in decisions.new_group}
	names = {row_id: name for row_id, name, _ in aliases}

	# Splits first. Only groups where a name moves now are worked on, so a later run leaves properties alone.
	group_after, splitting = {}, set()
	names_of = defaultdict(dict)  # split group -> {name key: group after the split}
	for row_id, name, group_id in aliases:
		new = group_id
		if group_id in split_groups:
			new = decisions.new_group.get((group_id, name_key(name)))
			if new is None:
				plan.unknown_aliases.append((name, group_id))
				new = group_id
			names_of[group_id][name_key(name)] = new
			if new != group_id:
				splitting.add(group_id)
		group_after[row_id] = new
	cases = Counter(group_id for _, _, group_id in evictions)
	parcels = Counter(group_id for _, _, _, group_id in properties)
	joins = plan_joins(plan, decisions, group_after, names, cases, parcels)
	shown = {group_id: name_key(name) for _, name, _, group_id in landlords}
	changing = splitting | set(joins)

	names_after = defaultdict(list)
	for row_id, name, group_id in aliases:
		new = joins.get(group_after[row_id], group_after[row_id])
		names_after[new].append(name)
		if new != group_id:
			plan.aliases[row_id] = new
			plan.note("name moved", name, "", group_id, new, "same name" if group_after[row_id] in joins else "separate landlord")

	for row_id, parcel_id, address, group_id in properties:
		if group_id not in changing:
			continue
		new, why = group_id, "same name"
		if group_id in splitting:
			new, why = owner_of(parcel_id, names_of[group_id], history, decisions.parcel_groups.get(parcel_id, set()))
			if new is None:
				# Leave it with the landlord the site shows for it today.
				new = names_of[group_id].get(shown.get(group_id), group_id)
				plan.unsettled.append((parcel_id, address))
				plan.note("property to check", parcel_id, address, group_id, joins.get(new, new), why)
				why = "to check, stays with the landlord shown today"
		new = joins.get(new, new)
		if new != group_id:
			plan.properties[row_id] = new
			plan.note("property moved", parcel_id, address, group_id, new, why)

	for row_id, matched_name, group_id in evictions:
		if group_id not in changing:
			continue
		new = decisions.new_group.get((group_id, name_key(matched_name)), group_id)
		new = joins.get(new, new)
		if new != group_id:
			plan.evictions[row_id] = new
			plan.note("eviction moved", "case row %d" % row_id, matched_name, group_id, new)

	went_to = defaultdict(set)
	for row_id, _, group_id in aliases:
		went_to[group_id].add(plan.aliases.get(row_id, group_id))
	plan.moved_to = {old: next(iter(new)) for old, new in went_to.items() if len(new) == 1 and old not in new}
	used = {plan.properties.get(row_id, group_id) for row_id, _, _, group_id in properties}
	used |= {plan.evictions.get(row_id, group_id) for row_id, _, group_id in evictions}
	plan_landlords(plan, decisions, changing, landlords, names_after, used)
	return plan


def plan_landlords(plan, decisions, changing, landlords, names_after, used):
	"""Add, rename and remove landlord rows so every group on the site shows one of its own names.

	used: groups that have a property or a case after the changes.
	"""
	taken = Counter(name for _, name, _, _ in landlords)
	have_row, wanted = set(), []  # wanted: (group, landlord row id to rename or None, old name)
	for row_id, name, _, group_id in landlords:
		have_row.add(group_id)
		if group_id not in changing:
			continue
		if not names_after[group_id]:
			if group_id in used:
				plan.problems.append("%s would keep a property or case but no owner name." % name)
				continue
			plan.removed_landlords.append(row_id)
			plan.note("empty landlord removed", name, "", group_id, "")
			taken[name] -= 1
		elif name_key(name) not in {name_key(n) for n in names_after[group_id]}:
			wanted.append((group_id, row_id, name))
			taken[name] -= 1
	wanted += [(group_id, None, None) for group_id in sorted(set(plan.aliases.values()) - have_row)]

	for group_id, row_id, old_name in wanted:
		preferred, address = decisions.landlord.get(group_id, (None, None))
		# Show a spelling the site has, starting with the one in the splits file.
		choices = sorted(set(names_after[group_id]), key=lambda n: (n != preferred, name_key(n) != name_key(preferred), n))
		name = next((n for n in choices if taken[n] <= 0), None)
		if name is None:
			plan.problems.append("Every name for group %s is already another landlord's name: %s" % (group_id, "; ".join(choices)))
			continue
		taken[name] += 1
		if row_id is not None:
			plan.renamed_landlords[row_id] = {"name": name, "address": address}
			plan.note("landlord now shown as", name, "was %s" % old_name, group_id, group_id)
		else:
			plan.new_landlords.append({"name": name, "address": address, "group_id": group_id})
			plan.note("landlord added", name, address or "", "", group_id)


##########################################
# Database
##########################################

def read_site():
	return {
		"aliases": [tuple(r) for r in db.session.query(Alias.id, Alias.name, Alias.group_id)],
		"landlords": [tuple(r) for r in db.session.query(Landlord.id, Landlord.name, Landlord.address, Landlord.group_id)],
		"properties": [tuple(r) for r in db.session.query(Property.id, Property.parcel_id, Property.address, Property.group_id)],
		"evictions": [tuple(r) for r in db.session.query(Eviction.id, Eviction.matched_name, Eviction.group_id)],
	}


def save(plan):
	"""Write the plan in one transaction. Any surprise rolls all of it back."""
	with db.engine.begin() as conn:
		if db.engine.dialect.name == "postgresql":
			conn.execute(text("SET LOCAL lock_timeout = '%s'" % LOCK_TIMEOUT))
		before = counts(conn)
		for table, updates in (("alias", plan.aliases), ("property", plan.properties), ("eviction", plan.evictions)):
			for row_id, group_id in updates.items():
				expect_one(conn.execute(text("UPDATE %s SET group_id = :g WHERE id = :id" % table), {"g": group_id, "id": row_id}), table, row_id)
		for row_id in plan.removed_landlords:
			expect_one(conn.execute(text("DELETE FROM landlord WHERE id = :id"), {"id": row_id}), "landlord", row_id)
		for row_id, values in plan.renamed_landlords.items():
			expect_one(conn.execute(text("UPDATE landlord SET name = :name, address = :address WHERE id = :id"), dict(values, id=row_id)), "landlord", row_id)
		# The live landlord table has no id counter, so ids continue from the highest.
		next_id = (conn.execute(text("SELECT MAX(id) FROM landlord")).scalar() or 0) + 1
		for n, values in enumerate(plan.new_landlords):
			conn.execute(text("INSERT INTO landlord (id, name, address, group_id) VALUES (:id, :name, :address, :group_id)"), dict(values, id=next_id + n))
		save_redirects(conn, plan.moved_to)
		after = counts(conn)
		before["landlord"] += len(plan.new_landlords) - len(plan.removed_landlords)
		if before != after:
			raise RuntimeError("Row counts are not what they should be, so nothing was saved: %s, not %s" % (after, before))


def expect_one(result, table, row_id):
	if result.rowcount != 1:
		raise RuntimeError("%s row %s matched %d rows, not 1, so nothing was saved." % (table, row_id, result.rowcount))


def counts(conn):
	found = {t: conn.execute(text("SELECT COUNT(*) FROM %s" % t)).scalar() for t in ("alias", "landlord", "property", "eviction")}
	found["linked evictions"] = conn.execute(text("SELECT COUNT(group_id) FROM eviction")).scalar()
	# A group with properties or cases but no landlord row would break its page.
	for table in ("property", "eviction"):
		found["%s rows with no landlord" % table] = conn.execute(text(
			"SELECT COUNT(*) FROM %s t WHERE t.group_id IS NOT NULL AND NOT EXISTS "
			"(SELECT 1 FROM landlord l WHERE l.group_id = t.group_id)" % table)).scalar()
	return found


def owner_refresh_date():
	"""When populate_owners.py last ran here, or None."""
	if not inspect(db.engine).has_table(DataLoad.__tablename__):
		return None
	return db.session.query(func.max(DataLoad.loaded_at)).filter(DataLoad.dataset == "owners").scalar()


def split_names(aliases):
	"""{name key: groups} for names, equal apart from punctuation, that are in more than one group."""
	groups = defaultdict(set)
	for name, group_id in aliases:
		if group_id is not None and name_key(name):
			groups[name_key(name)].add(group_id)
	return {key for key, found in groups.items() if len(found) > 1}


def print_summary(plan, site):
	after = [(name, plan.aliases.get(row_id, group_id)) for row_id, name, group_id in site["aliases"]]
	before = [(name, group_id) for _, name, group_id in site["aliases"]]
	whys = Counter((r["change"], r["why"]) for r in plan.report)
	print("Names moved:                 %d" % len(plan.aliases))
	for (change, why), count in sorted(whys.items()):
		if change == "name moved":
			print("    %-28s %d" % (why + ":", count))
	print("Landlords added:             %d" % len(plan.new_landlords))
	print("Landlords renamed to the owner that stays: %d" % len(plan.renamed_landlords))
	print("Empty landlords removed:     %d" % len(plan.removed_landlords))
	print("Properties moved:            %d" % len(plan.properties))
	for (change, why), count in sorted(whys.items()):
		if change == "property moved":
			print("    %-28s %d" % (why + ":", count))
	print("Properties to check, no record settles the owner: %d" % len(plan.unsettled))
	for parcel_id, address in plan.unsettled[:10]:
		print("    %s  %s" % (parcel_id, address))
	print("Evictions moved:             %d" % len(plan.evictions))
	if plan.unknown_aliases:
		print("Names not in the splits file, left in place: %d" % len(plan.unknown_aliases))
		for name, _ in plan.unknown_aliases[:10]:
			print("    %s" % name)

	twice_before, twice_after = split_names(before), split_names(after)
	print("Names in two groups:         %d before, %d after" % (len(twice_before), len(twice_after)))
	for key in sorted(twice_after - twice_before):
		print("    new: %s" % key)
	cases = [(row_id, name, group_id, None) for row_id, name, group_id in site["evictions"]]
	cases_after = [(row_id, name, plan.evictions.get(row_id, group_id), None) for row_id, name, group_id in site["evictions"]]
	_, links_before = plan_links(cases, before)
	links, links_after = plan_links(cases_after, after)
	print("Cases left unlinked because their owner's name is in two groups: %d before, %d after" % (links_before["ambiguous"], links_after["ambiguous"]))
	print("Cases link_eviction_groups.py would link next: %d (%d without these changes)" % (links_after["new"], links_before["new"]))
	if links_after["moved"]:
		moved = sum(1 for row_id, _, group_id, _ in cases_after if group_id is not None and links.get(row_id, group_id) != group_id)
		plan.problems.append("%d linked cases disagree with their owner's group after the changes." % moved)


def main(argv=None):
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument("--splits", required=True, help="group-splits.csv")
	parser.add_argument("--groupings", required=True, help="owner-groups-corrected.csv")
	parser.add_argument("--history", required=True, help="ownership-history.csv")
	parser.add_argument("--report", help="write every change to this CSV")
	parser.add_argument("--apply", action="store_true", help="save the changes")
	args = parser.parse_args(argv)

	try:
		decisions = Decisions(read_csv(args.splits), read_csv(args.groupings))
	except ValueError as err:
		print("Stopped: %s." % err)
		return 1
	history = read_history(read_csv(args.history))

	with app.app_context():
		print("Database: %s on %s" % (db.engine.url.database, db.engine.url.host or "this machine"))
		site = read_site()
		plan = make_plan(decisions, history, **site)
		print_summary(plan, site)
		refreshed = owner_refresh_date()
		if plan and refreshed:
			plan.problems.append("The owner refresh already ran here (%s). The splits must come first, because "
			                     "they place properties by the older owner list." % refreshed)
		if args.report:
			write_csv(args.report, plan.report, REPORT_FIELDS)
			print("Every change is listed in %s" % args.report)
		for problem in plan.problems:
			print("PROBLEM: %s" % problem)
		if not plan:
			print("Nothing to change.")
			return 0
		if not args.apply:
			print("Preview: nothing was changed. Rerun with --apply to save.")
			return 1 if plan.problems else 0
		if plan.problems:
			print("Stopped: nothing was changed.")
			return 1
		# End the read above, or its lock would block the writes.
		db.session.rollback()
		db.session.close()
		try:
			save(plan)
		except OperationalError as err:
			if "lock timeout" not in str(err):
				raise
			print("Stopped: the site was using these tables. Nothing was changed. Run it again.")
			return 1
		print("Saved.")
		if inspect(db.engine).has_table("ownership"):
			print("Next: the ownership table stores group ids too. Reload it with populate_ownership.py after the owner refresh.")
	return 0


if __name__ == "__main__":
	sys.exit(main())
