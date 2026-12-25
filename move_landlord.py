"""Fix a wrong join: move names and properties from one landlord to another.

Usage:
    python move_landlord.py --name "LI LIN" --parcel 65.71-1-1 --to new                # preview, changes nothing
    python move_landlord.py --name "LI LIN" --to 0123abcd --apply                      # save, in one transaction

--name    a name to move, spelled as on the site. Repeat it for more. Its eviction filings move too.
--parcel  a property to move, by parcel ID. Repeat it for more. Properties don't follow a name by themselves.
--to      the group id of the landlord they go to (the last part of its page address), or "new" for a page of
          their own, shown under the first --name.

All of them must come from one landlord. That landlord must keep a name, so use join_landlords.py to move everything.

Afterwards reload the ownership history with populate_ownership.py, so past code cases follow. Also write the
decision into group-splits.csv, or the next owner refresh won't know about it.
"""
import argparse
import hashlib
import sys

from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

from app import app
from link_eviction_groups import LOCK_TIMEOUT
from models import db, Alias, Eviction, Landlord, Property
from populate_evictions import name_key


class Refused(Exception):
	"""The move doesn't make sense, so nothing is changed."""


def make_plan(names, parcels, to):
	"""{"from", "to", "new", "aliases", "properties", "evictions"}: row ids to move, and the landlord row to add."""
	keys = {name_key(name) for name in names}
	aliases = [a for a in Alias.query.all() if name_key(a.name) in keys]
	properties = Property.query.filter(Property.parcel_id.in_(parcels)).all()
	missing = [n for n in names if name_key(n) not in {name_key(a.name) for a in aliases}]
	missing += sorted(set(parcels) - {p.parcel_id for p in properties})
	if missing:
		raise Refused("Not on the site: %s" % "; ".join(missing))
	groups = {row.group_id for row in aliases + properties}
	if len(groups) != 1:
		raise Refused("These belong to %d landlords. Move them one landlord at a time." % len(groups))
	old = groups.pop()

	new = None
	if to == "new":
		if not aliases:
			raise Refused("A new page needs a --name.")
		first = next(a for a in aliases if name_key(a.name) == name_key(names[0]))
		to = hashlib.sha256(("%s|%s" % (old, name_key(first.name))).encode()).hexdigest()[:32]
		if Landlord.query.filter_by(group_id=to).first():
			raise Refused("%s already has a page of its own: %s" % (first.name, to))
		new = {"name": first.name, "group_id": to}
	elif not Landlord.query.filter_by(group_id=to).first():
		raise Refused("There is no landlord with the group id %s." % to)
	if to == old:
		raise Refused("They are already with that landlord.")

	left = [a.name for a in Alias.query.filter_by(group_id=old) if a not in aliases]
	if not left:
		raise Refused("This would leave the old landlord without a name. Use join_landlords.py instead.")
	shown = Landlord.query.filter_by(group_id=old).first()
	rename = left[0] if shown and name_key(shown.name) in keys else None
	evictions = [e.id for e in Eviction.query.filter_by(group_id=old) if name_key(e.matched_name) in keys]
	return {"from": old, "to": to, "new": new, "rename": rename, "aliases": [a.id for a in aliases],
	        "properties": [p.id for p in properties], "evictions": evictions}


def save(plan):
	with db.engine.begin() as conn:
		if db.engine.dialect.name == "postgresql":
			conn.execute(text("SET LOCAL lock_timeout = '%s'" % LOCK_TIMEOUT))
		if plan["rename"]:
			conn.execute(text("UPDATE landlord SET name = :name WHERE group_id = :g"), {"name": plan["rename"], "g": plan["from"]})
		if plan["new"]:
			# The live landlord table has no id counter, so ids continue from the highest.
			next_id = (conn.execute(text("SELECT MAX(id) FROM landlord")).scalar() or 0) + 1
			conn.execute(text("INSERT INTO landlord (id, name, group_id) VALUES (:id, :name, :group_id)"), dict(plan["new"], id=next_id))
		for table, ids in (("alias", plan["aliases"]), ("property", plan["properties"]), ("eviction", plan["evictions"])):
			for row_id in ids:
				moved = conn.execute(text("UPDATE %s SET group_id = :new WHERE id = :id AND group_id = :old" % table),
				                     {"new": plan["to"], "id": row_id, "old": plan["from"]}).rowcount
				if moved != 1:
					raise RuntimeError("The site changed since the preview, so nothing was saved.")


def main(argv=None):
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument("--name", action="append", default=[])
	parser.add_argument("--parcel", action="append", default=[])
	parser.add_argument("--to", required=True)
	parser.add_argument("--apply", action="store_true", help="save the changes")
	args = parser.parse_args(argv)
	with app.app_context():
		print("Database: %s on %s" % (db.engine.url.database, db.engine.url.host or "this machine"))
		try:
			plan = make_plan(args.name, args.parcel, args.to)
		except Refused as err:
			print("Stopped: %s" % err)
			return 1
		print("From %s to %s%s" % (plan["from"], plan["to"], ", a new page for %s" % plan["new"]["name"] if plan["new"] else ""))
		print("Names: %d, properties: %d, eviction filings: %d" % tuple(len(plan[k]) for k in ("aliases", "properties", "evictions")))
		if plan["rename"]:
			print("The old page will now be shown as %s." % plan["rename"])
		if not args.apply:
			print("Preview: nothing was changed. Rerun with --apply to save.")
			return 0
		has_history = inspect(db.engine).has_table("ownership")
		db.session.rollback()  # or the read above would block the writes
		db.session.close()
		try:
			save(plan)
		except OperationalError as err:
			if "lock timeout" not in str(err):
				raise
			print("Stopped: the site was using these tables. Nothing was changed. Run it again.")
			return 1
		print("Saved. Next: record the decision in group-splits.csv%s." % (
			", then reload the history with populate_ownership.py" if has_history else ""))
	return 0


if __name__ == "__main__":
	sys.exit(main())
