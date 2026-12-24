"""Confirmed renames become one landlord, with everything both had. Nobody else is touched.

    LANDLORD_DATABASE_URI=sqlite:// python -m pytest tests
"""
import csv
import os
import sys

import pytest

os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"  # never a real database; see conftest.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import join_landlords  # noqa: E402
from models import db, Alias, Eviction, Landlord, Ownership, Property  # noqa: E402
from test_grades_crash import RECENT, add_eviction, add_violation, client, grades  # noqa: E402,F401

SPLIT_FIELDS = ["name", "old_group_id", "new_group_id"]


def pair(old, new, decision, old_group=None, new_group=None):
	return {"old_name": "OWNER %s" % old, "new_name": "OWNER %s" % new, "old_group_id": old_group or "g%s" % old,
	        "new_group_id": new_group or "g%s" % new, "decision": decision}


@pytest.fixture
def run(client, tmp_path):
	def write(name, fields, rows):
		with open(tmp_path / name, "w", newline="") as f:
			writer = csv.DictWriter(f, fields)
			writer.writeheader()
			writer.writerows(rows)
		return str(tmp_path / name)

	def _run(pairs, *options, splits=()):
		db.session.commit()
		joins = write("joins.csv", ["old_name", "new_name", "old_group_id", "new_group_id", "decision"], pairs)
		code = join_landlords.main([joins, "--splits", write("splits.csv", SPLIT_FIELDS, splits), *options])
		db.session.expire_all()
		return code
	return _run


def site():
	return {
		"landlords": sorted(g for g, in db.session.query(Landlord.group_id)),
		"aliases": dict(db.session.query(Alias.name, Alias.group_id).all()),
		"properties": dict(db.session.query(Property.parcel_id, Property.group_id).all()),
		"evictions": dict(db.session.query(Eviction.caseid, Eviction.group_id).all()),
	}


@pytest.mark.parametrize("decision", ["", "different", "unsure", "different for now"])
def test_nobody_is_joined_without_same(run, decision):
	before = site()
	assert run([pair(1, 2, decision)], "--apply") == 0
	assert site() == before


def test_preview_changes_nothing(run):
	before = site()
	assert run([pair(1, 2, "same")]) == 0
	assert site() == before


def test_join_moves_names_properties_and_evictions(run, client):
	db.session.add(Property(parcel_id="p2b", address="2B MAIN ST", group_id="g2"))
	add_eviction(1, 0)
	add_eviction(2, 0)
	add_violation(1, 0)
	assert run([pair(1, 2, " Same ")], "--apply") == 0
	after = site()
	assert after["landlords"] == ["g2", "g3"]  # g2 has more properties, so its page stays
	assert after["aliases"] == {"OWNER 1": "g2", "OWNER 2": "g2", "OWNER 3": "g3"}
	assert after["properties"] == {"p1": "g2", "p2": "g2", "p2b": "g2", "p3": "g3"}
	assert set(after["evictions"].values()) == {"g2"}
	body = grades(client, "g2")
	assert (body["evictions_count"], body["code_violations_count"]) == (2, 1)
	assert run([pair(1, 2, "same")], "--apply") == 0  # a second run changes nothing
	assert site() == after


def test_joins_chain(run):
	assert run([pair(1, 2, "same"), pair(2, 3, "same")], "--apply") == 0
	assert site()["landlords"] == ["g1"]
	assert set(site()["aliases"].values()) == {"g1"}


def test_chain_never_joins_a_pair_decided_different(run):
	before = site()
	assert run([pair(1, 2, "same"), pair(2, 3, "same"), pair(1, 3, "different")], "--apply") == 1
	assert site() == before


def test_split_landlords_stay_apart(run):
	before = site()
	splits = [{"name": "OWNER 1", "old_group_id": "old", "new_group_id": "g1"},
	          {"name": "Owner 3", "old_group_id": "old", "new_group_id": "g3"}]
	assert run([pair(1, 2, "same"), pair(2, 3, "same")], "--apply", splits=splits) == 1
	assert site() == before


def test_name_not_on_the_site_is_added(run):
	assert run([pair("ONE", 1, "same", old_group="unlisted:ONE OWNER")], "--apply") == 0
	assert site()["aliases"]["OWNER ONE"] == "g1"
	assert site()["landlords"] == ["g1", "g2", "g3"]


def test_pair_with_neither_name_on_the_site_is_skipped(run):
	before = site()
	assert run([pair("X", "Y", "same")], "--apply") == 0
	assert site() == before


def test_stops_when_a_name_has_moved_since_the_decision(run):
	before = site()
	assert run([pair(1, 2, "same", old_group="g3")], "--apply") == 1
	assert site() == before


def test_loaded_ownership_follows_the_join(run, client):
	db.session.add(Ownership(parcel_id="p1", owner_name="OWNER 1", owner_key="g1", until_date=RECENT))
	db.session.add(Ownership(parcel_id="p1", owner_name="OWNER 2", owner_key="g2", start_date=RECENT))
	assert run([pair(1, 2, "same")], "--apply") == 0
	assert {k for k, in db.session.query(Ownership.owner_key)} == {"g1"}


def test_former_owner_without_a_page_joins(run):
	db.session.add(Alias(name="OWNER OLD", group_id="former"))
	assert run([pair("OLD", 1, "same", old_group="former")], "--apply") == 0
	assert site()["aliases"]["OWNER OLD"] == "g1"
	assert site()["landlords"] == ["g1", "g2", "g3"]


def test_two_groups_the_site_shows_under_one_name(run):
	# "Oak and Elm, LLC" is a name of g4, but its property is listed under g5, shown as "Oak & Elm Llc".
	for group_id, name in (("g4", "Oak and Elm, LLC"), ("g5", "Oak & Elm Llc")):
		db.session.add(Landlord(name=name, group_id=group_id))
		db.session.add(Alias(name=name, group_id=group_id))
	row = dict(pair(1, 1, "same", old_group="g4", new_group="g5"), old_name="Oak and Elm, LLC", new_name="Oak and Elm, LLC")
	assert run([row], "--apply") == 0
	assert site()["aliases"]["Oak and Elm, LLC"] == site()["aliases"]["Oak & Elm Llc"]
