"""Turn the landlord group decisions into the two files the launch needs.

Usage:
    python build_group_splits.py --review landlord-group-review.xlsx --out group-review \\
        [--addresses newest-city-export.csv older-city-export.csv] [--site-landlords site-landlord-names.csv]

Reads the "Landlord groups" tab of the review workbook and the 2023 grouping file. Changes neither, and
does not touch any database. Needs openpyxl (pip install openpyxl), which the site itself does not use.

Writes to --out:
- group-splits.csv: one row per owner name to move or keep in a split group. split_landlord_groups.py
  reads it to change the site.
- owner-groups-corrected.csv: the 2023 grouping file with the same rows and columns, but with separated
  landlords in groups of their own. populate_owners.py must read this one, not the 2023 original.

Rules
- Only groups whose Decision is "split" change. The parts are read from the workbook's text.
- The part with the most eviction cases keeps the group id, so most links stay as they are. When no part
  has more cases than the others, the part that holds the name the site shows (--site-landlords) keeps it.
- Every other part gets a new id: the sha256 of its landlord name, lowercased and without spaces. That is
  what the site already uses for an owner with no group, so the id is the same on every run.
- Every spelling of a name (same capitals, letters and digits) is in one group. split_landlord_groups.py
  joins the ones the site holds in two.
"""
import argparse
import csv
import os
import re
import sys
from collections import Counter, defaultdict
from hashlib import sha256

GROUPINGS_2023 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data",
                              "albany_owner_groups_with_properties_2023_03_23.csv")
SPLIT_FIELDS = ["action", "group_name", "old_group_id", "new_group_id", "landlord_name", "name", "key",
                "landlord_address"]
SPLITS_FILE, CORRECTED_FILE = "group-splits.csv", "owner-groups-corrected.csv"
NAME_MAX = 80

# (name, name whose group it joins). The first is "EFN Properties Llc" with a date typed on the end.
JOINS = [("EFN Properties Llc05252021", "EFN Properties, LLC")]

SUFFIXES = re.compile(r"\b(LLC|L L C|INC|CORP|CORPORATION|CO|LP|L P|LTD|LLP|PLLC|THE|ASSOC|ASSOCIATES)\b")


def name_key(name):
	"""Capitals, letters and digits only. The same key the eviction sheet and populate_owners.py use."""
	return re.sub(r"[^0-9A-Za-z]", "", name or "").upper()


def owner_key(name):
	"""The review's key: "Smith Realty LLC" and "Smith Realty, Inc." are one line in the workbook."""
	return re.sub(r"\s+", "", SUFFIXES.sub(" ", re.sub(r"[^A-Z0-9 ]", " ", name.upper().replace("&", " AND "))))


def new_group_id(name):
	"""populate_db.py's id for an owner with no group."""
	return sha256("".join(name.split()).lower().encode("utf-8")).hexdigest()


def read_csv(path):
	with open(path, encoding="utf-8-sig", newline="") as file:
		return list(csv.DictReader(file))


##########################################
# The workbook
##########################################

def names_in(text, known):
	"""The known names listed in text, in order. Names can hold commas, so the longest match wins."""
	spellings = {}
	for name in known:
		spellings.setdefault(name, name)
		spellings.setdefault(name.rstrip(".,"), name)
	ordered = sorted(spellings, key=len, reverse=True)
	found, rest = [], text.strip()
	while rest:
		match = next((s for s in ordered if s and rest.startswith(s) and re.match(r"[.,]*\s*(,|$)", rest[len(s):])), None)
		if match is None:
			raise ValueError("Can't find an owner name at: %s" % rest[:80])
		found.append(spellings[match])
		rest = re.sub(r"^[.,\s]*", "", rest[len(match):])
	return found


def read_parts(row):
	"""[(names, cases)] for one split row of the workbook. The first part has the most cases. Cases are None
	where the workbook gives no count for each part."""
	known = [n.strip() for n in row["All owner names in group"].split("; ") if n.strip()]
	notes, effect = row["Notes"] or "", row["What the decision would do"] or ""
	if "Split into: " in notes:
		parts = []
		for piece in notes.split("Split into: ", 1)[1].rsplit(". Not applied", 1)[0].split(" | "):
			count = re.search(r"\s*\((\d+) cases?\)\s*$", piece)
			parts.append((names_in(piece[:count.start()] if count else piece, known), int(count.group(1)) if count else None))
	elif effect.startswith("Separate: "):
		separate = effect.split("Separate: ", 1)[1].split(". Stays: ", 1)[0]
		parts = [(names_in(piece, known), None) for piece in separate.split(" | ")]
		listed = {owner_key(n) for names, _ in parts for n in names}
		parts.insert(0, ([n for n in known if owner_key(n) not in listed], None))
	else:
		raise ValueError("the parts are not written down")
	if len(parts) < 2 or not all(names for names, _ in parts):
		raise ValueError("fewer than two landlords in the split")
	if not row["Cases since 2023"]:
		parts = [(names, 0) for names, _ in parts]
	return parts


def read_decisions(path):
	"""{group id: (main name, parts)} for the groups decided "split"."""
	from openpyxl import load_workbook
	rows = load_workbook(path, data_only=True, read_only=True)["Landlord groups"].iter_rows(values_only=True)
	header = next(rows)
	splits, undecided = {}, []
	for values in rows:
		row = dict(zip(header, values))
		name, group_id = row.get("Group (main name)"), row.get("Group id (do not edit)")
		if not group_id:
			continue
		decision = (row["Decision"] or "").strip().lower()
		if decision not in ("keep", "split"):
			undecided.append(name)
		if decision == "split":
			try:
				splits[group_id] = (name, read_parts(row))
			except ValueError as err:
				raise ValueError("%s: %s" % (name, err))
	if undecided:
		raise ValueError("%d groups have no keep or split decision, such as %s" % (len(undecided), undecided[0]))
	return splits


##########################################
# The new groups
##########################################

def split_group(group_id, main_name, parts, rows, site_name=None):
	"""[(new group id, landlord name, [names in the 2023 file])] for one group, the part that stays first."""
	part_of = {}
	for number, (names, _) in enumerate(parts):
		for name in names:
			if part_of.setdefault(owner_key(name), number) != number:
				raise ValueError("%s: %s is in two parts" % (main_name, name))
	names_of, parcels = defaultdict(set), Counter()
	for row in rows:
		number = part_of.get(owner_key(row["name"]))
		if number is None:
			raise ValueError("%s: %s is in no part" % (main_name, row["name"]))
		names_of[number].add(row["name"])
		parcels[row["name"]] += 1
	if len(names_of) != len(parts):
		raise ValueError("%s: a part has no names in the 2023 file" % main_name)

	def holds_site_name(number):
		return bool(site_name) and name_key(site_name) in {name_key(n) for n in names_of[number]}

	most = max(cases or 0 for _, cases in parts)
	tied = [n for n, (_, cases) in enumerate(parts) if cases == most] or [0]
	stays = next((n for n in tied if holds_site_name(n)), tied[0])
	out = []
	for number in [stays] + [n for n in range(len(parts)) if n != stays]:
		names = sorted(names_of[number])
		if holds_site_name(number):
			shown = site_name
		elif name_key(main_name) in {name_key(n) for n in names}:
			shown = next(n for n in names if name_key(n) == name_key(main_name))
		else:
			shown = max(names, key=lambda n: (parcels[n], n))
		shown = shown.strip()[:NAME_MAX]
		out.append((group_id if number == stays else new_group_id(shown), shown, names))
	return out


def read_addresses(paths):
	"""name key -> mailing address, from city exports listed newest first."""
	addresses = {}
	for path in paths:
		latest = defaultdict(Counter)
		for row in read_csv(path):
			for n in range(1, 5):
				name, address = (row.get("Owner_%d" % n) or "").strip(), (row.get("OwnAddr_%d" % n) or "").strip()
				if name and address:
					latest[name_key(name)][address] += 1
		for key, found in latest.items():
			addresses.setdefault(key, max(sorted(found), key=lambda a: found[a]))
	return addresses


def build(decisions, groupings, site_names=None, addresses=None):
	"""Return (rows for group-splits.csv, rows of the corrected grouping file)."""
	site_names, addresses = site_names or {}, addresses or {}
	rows_of = defaultdict(list)
	for row in groupings:
		rows_of[row["group_id"]].append(row)
	group_of = {row["name"]: row["group_id"] for row in groupings}
	splits = []
	for old, (main_name, parts) in decisions.items():
		if old not in rows_of:
			raise ValueError("%s is not in the 2023 grouping file" % main_name)
		for new, shown, names in split_group(old, main_name, parts, rows_of[old], site_names.get(old)):
			address = next((addresses[name_key(n)] for n in [shown] + names if name_key(n) in addresses), "")
			for name in names:
				group_of[name] = new
				splits.append({"action": "keep" if new == old else "split", "group_name": main_name,
				               "old_group_id": old, "new_group_id": new, "landlord_name": shown, "name": name,
				               "key": name_key(name), "landlord_address": address})
	for name, target in JOINS:
		if name in group_of and target in group_of:
			group_of[name] = group_of[target]

	names_in_group = defaultdict(set)
	for name, group_id in group_of.items():
		names_in_group[group_id].add(name)
	changed = {g for r in splits for g in (r["old_group_id"], r["new_group_id"])}
	parcels_in_group = Counter(group_of[row["name"]] for row in groupings)
	corrected = []
	for row in groupings:
		row, group_id = dict(row), group_of[row["name"]]
		if group_id in changed or group_id != row["group_id"]:
			row.update(group_id=group_id, group_count=len(names_in_group[group_id]), property_count=parcels_in_group[group_id])
		corrected.append(row)
	check(splits, corrected, groupings)
	return splits, corrected


def check(splits, corrected, groupings):
	"""Stop if the files could join separated landlords, or lose an owner."""
	if [(r["name"], r["parcel_id"]) for r in corrected] != [(r["name"], r["parcel_id"]) for r in groupings]:
		raise ValueError("The corrected file does not have the same rows as the 2023 file.")
	groups_of_key = defaultdict(set)
	for row in corrected:
		groups_of_key[name_key(row["name"])].add(row["group_id"])
	for row in splits:
		groups_of_key[row["key"]].add(row["new_group_id"])
	repeated = sorted(k for k, groups in groups_of_key.items() if len(groups) > 1)
	if repeated:
		raise ValueError("These owner names would be in two groups: %s" % ", ".join(repeated[:10]))
	parts = {(r["old_group_id"], r["landlord_name"]) for r in splits}
	if len({r["new_group_id"] for r in splits}) != len(parts):
		raise ValueError("Two separated landlords have the same group id.")
	made, original = {r["new_group_id"] for r in splits if r["action"] == "split"}, {r["group_id"] for r in groupings}
	if made & original:
		raise ValueError("A new group id is already in use in the 2023 file.")


def write_csv(path, rows, fields):
	with open(path, "w", encoding="utf-8", newline="") as file:
		writer = csv.DictWriter(file, fieldnames=fields)
		writer.writeheader()
		writer.writerows(rows)


def main():
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument("--review", required=True, help="landlord-group-review.xlsx")
	parser.add_argument("--out", required=True, help="folder to write the two files to")
	parser.add_argument("--groupings", default=GROUPINGS_2023, help="the original 2023 grouping file")
	parser.add_argument("--addresses", nargs="*", default=[], help="city exports with owner mailing addresses, newest first")
	parser.add_argument("--site-landlords", help="CSV with group_id and name: the name the site shows for each group")
	args = parser.parse_args()

	groupings = read_csv(args.groupings)
	site_names = {r["group_id"]: r["name"] for r in read_csv(args.site_landlords)} if args.site_landlords else {}
	splits, corrected = build(read_decisions(args.review), groupings, site_names, read_addresses(args.addresses))
	write_csv(os.path.join(args.out, SPLITS_FILE), splits, SPLIT_FIELDS)
	write_csv(os.path.join(args.out, CORRECTED_FILE), corrected, list(groupings[0]))
	made = {r["new_group_id"] for r in splits if r["action"] == "split"}
	print("Groups split:          %d" % len({r["old_group_id"] for r in splits if r["action"] == "split"}))
	print("Separated landlords:   %d" % len(made))
	print("Rows with a new group: %d of %d" % (sum(a["group_id"] != b["group_id"] for a, b in zip(corrected, groupings)), len(groupings)))
	return 0


if __name__ == "__main__":
	sys.exit(main())
