"""The group splits: separated landlords stay apart, and nothing else on the site changes.

    LANDLORD_DATABASE_URI=sqlite:// python -m pytest tests
"""
import os
import sys
from datetime import datetime

import pytest

os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"  # never a real database; see conftest.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import build_group_splits as build  # noqa: E402
import split_landlord_groups as split  # noqa: E402
from models import db, Alias, DataLoad, Eviction, Landlord, Property  # noqa: E402
from test_grades_crash import client  # noqa: E402,F401

GROUPINGS = [
	("Oak Homes LLC", "g1", "1"), ("Oak Homes", "g1", "2"), ("Pat Reed", "g1", "3"), ("Lee Shaw", "g1", "4"),
	("Elm Rentals LLC", "g2", "5"), ("Elm Rentals Two", "g2", "6"),
	("Kim Cole", "g3", "7"), ("Ray Dunn", "g3", "8"),
	("EFN Properties, LLC", "g4", "9"), ("EFN Properties Llc05252021", "g5", "10"),
]
PAT, LEE = build.new_group_id("Pat Reed"), build.new_group_id("Lee Shaw")
KIM, RAY = build.new_group_id("Kim Cole"), build.new_group_id("Ray Dunn")


def grouping_rows():
	return [{"name": n, "group_count": "9", "property_count": "9", "group_id": g, "property_address": "%s MAIN ST" % p,
	         "parcel_id": p} for n, g, p in GROUPINGS]


def review_row(**values):
	row = {"Group (main name)": "Oak Homes LLC", "Cases since 2023": 5, "What the decision would do": "", "Notes": "",
	       "All owner names in group": "Lee Shaw; Oak Homes; Oak Homes LLC; Pat Reed"}
	row.update(values)
	return row


def files(**kwargs):
	decisions = {"g1": ("Oak Homes LLC", [(["Oak Homes LLC"], 4), (["Pat Reed"], 1), (["Lee Shaw"], 0)]),
	             "g3": ("Kim Cole", [(["Kim Cole"], 0), (["Ray Dunn"], 0)])}
	return build.build(decisions, grouping_rows(), **kwargs)


##########################################
# The two files
##########################################

def test_parts_are_read_from_notes_with_commas_in_names():
	parts = build.read_parts(review_row(**{
		"All owner names in group": "A & B Homes, LLC; Smith, John; Oak Inc.",
		"Notes": "By rule. Split into: Smith, John, Oak Inc. (3 cases) | A & B Homes, LLC (1 case). Not applied to the site yet."}))
	assert parts == [(["Smith, John", "Oak Inc."], 3), (["A & B Homes, LLC"], 1)]


def test_parts_are_read_from_the_suggestion_when_the_notes_have_none():
	parts = build.read_parts(review_row(**{"What the decision would do": "Separate: Pat Reed | Lee Shaw. Stays: Oak Homes LLC"}))
	assert parts == [(["Oak Homes", "Oak Homes LLC"], None), (["Pat Reed"], None), (["Lee Shaw"], None)]


@pytest.mark.parametrize("notes", ["Split into: Pat Reed (1 case) | Somebody Else (0 cases)", "Talk to David first"])
def test_an_unreadable_split_stops_the_build(notes):
	with pytest.raises(ValueError):
		build.read_parts(review_row(Notes=notes))


def test_corrected_file_keeps_its_rows_and_separates_the_landlords():
	splits, corrected = files()
	group = {r["name"]: r["group_id"] for r in corrected}
	assert [r["parcel_id"] for r in corrected] == [p for _, _, p in GROUPINGS]
	# "Oak Homes" is the same owner as "Oak Homes LLC", though the workbook lists only one of them.
	assert group["Oak Homes LLC"] == group["Oak Homes"] == "g1"
	assert (group["Pat Reed"], group["Lee Shaw"]) == (PAT, LEE)
	assert group["Elm Rentals LLC"] == group["Elm Rentals Two"] == "g2"  # not split, not changed
	assert corrected[4] == grouping_rows()[4]
	assert group["EFN Properties Llc05252021"] == "g4"
	assert {r["name"] for r in splits} == {"Oak Homes LLC", "Oak Homes", "Pat Reed", "Lee Shaw", "Kim Cole", "Ray Dunn"}


def test_a_tie_leaves_the_group_with_the_name_the_site_shows():
	group = {r["name"]: r["group_id"] for r in files(site_names={"g3": "RAY DUNN", "g1": "Pat Reed"})[1]}
	assert (group["Ray Dunn"], group["Kim Cole"]) == ("g3", KIM)
	assert group["Pat Reed"] == PAT  # g1 is no tie: Oak Homes has the most cases


def test_a_name_in_no_part_stops_the_build():
	with pytest.raises(ValueError, match="Lee Shaw is in no part"):
		build.build({"g1": ("Oak Homes LLC", [(["Oak Homes LLC"], 1), (["Pat Reed"], 0)])}, grouping_rows())


##########################################
# The site
##########################################

HISTORY = [
	{"parcel": "3", "owner_name": "PAT REED", "start_date": "", "end_date": "2025-06-01"},
	{"parcel": "3", "owner_name": "Oak Homes LLC", "start_date": "2025-06-01", "end_date": ""},
	{"parcel": "4", "owner_name": "Lee Shaw", "start_date": "2025-08-01", "end_date": ""},
]


@pytest.fixture
def site(client):  # noqa: F811
	db.session.query(Alias).delete()
	db.session.query(Landlord).delete()
	db.session.query(Property).delete()
	db.session.query(Eviction).delete()
	names = [("Oak Homes LLC", "g1"), ("Pat Reed", "g1"), ("Lee Shaw", "g1"), ("Elm Rentals LLC", "g2"),
	         ("Elm Rentals Two", "g2"), ("ELM RENTALS, LLC", "hash-elm"), ("Fir Co LLC", "hash-fir1"),
	         ("Fir Co, LLC", "hash-fir2"), ("Smith John", "s1"), ("John Smith", "s2")]
	db.session.add_all(Alias(name=n, group_id=g) for n, g in names)
	db.session.add_all(Landlord(name=n, group_id=g, address="old") for n, g in [
		("Pat Reed", "g1"), ("Elm Rentals LLC", "g2"), ("ELM RENTALS, LLC", "hash-elm"), ("Fir Co LLC", "hash-fir1"),
		("Fir Co, LLC", "hash-fir2"), ("Smith John", "s1"), ("John Smith", "s2")])
	db.session.add_all(Property(parcel_id=p, address="%s MAIN ST" % p, group_id=g) for p, g in [
		("1", "g1"), ("3", "g1"), ("4", "g1"), ("99", "g1"), ("5", "g2"), ("50", "hash-elm"), ("60", "hash-fir1"),
		("61", "hash-fir2"), ("70", "s1")])
	db.session.add_all(Eviction(caseid=str(n), matched_name=m, group_id=g, case_date=datetime(2026, 1, 1)) for n, (m, g) in enumerate([
		("Oak Homes LLC", "g1"), ("PAT REED", "g1"), ("ELM RENTALS, LLC", "hash-elm"), ("Fir Co, LLC", "hash-fir2"),
		("Elm Rentals Llc", None)]))
	db.session.commit()
	return client


def state():
	db.session.expire_all()
	return {
		"alias": dict(db.session.query(Alias.name, Alias.group_id).all()),
		"landlord": {g: (n, a) for n, a, g in db.session.query(Landlord.name, Landlord.address, Landlord.group_id)},
		"property": dict(db.session.query(Property.parcel_id, Property.group_id).all()),
		"eviction": dict(db.session.query(Eviction.caseid, Eviction.group_id).all()),
	}


def run(tmp_path, *extra, rows=None):
	splits, corrected = rows or files(addresses={"OAKHOMESLLC": "1 Oak St", "LEESHAW": "2 Lee St"})
	build.write_csv(str(tmp_path / "s.csv"), splits, build.SPLIT_FIELDS)
	build.write_csv(str(tmp_path / "g.csv"), corrected, list(corrected[0]))
	build.write_csv(str(tmp_path / "h.csv"), HISTORY, list(HISTORY[0]))
	return split.main(["--splits", str(tmp_path / "s.csv"), "--groupings", str(tmp_path / "g.csv"),
	                   "--history", str(tmp_path / "h.csv")] + list(extra))


def test_preview_changes_nothing(site, tmp_path, capsys):
	before = state()
	assert run(tmp_path) == 0
	assert state() == before
	assert "Preview: nothing was changed" in capsys.readouterr().out


def test_apply_separates_names_properties_and_cases(site, tmp_path):
	assert run(tmp_path, "--apply") == 0
	after = state()
	assert (after["alias"]["Oak Homes LLC"], after["alias"]["Pat Reed"], after["alias"]["Lee Shaw"]) == ("g1", PAT, LEE)
	# The site showed the whole group as Pat Reed. Oak Homes, which stays, gets the row.
	assert after["landlord"]["g1"] == ("Oak Homes LLC", "1 Oak St")
	assert after["landlord"][PAT] == ("Pat Reed", None)
	assert after["landlord"][LEE] == ("Lee Shaw", "2 Lee St")
	assert after["property"]["1"] == "g1"    # the 2023 file
	assert after["property"]["3"] == PAT     # its owner in March 2025, not the later one
	assert after["property"]["4"] == LEE     # the only one of the three that ever owned it
	assert after["property"]["99"] == PAT    # no record: stays with the landlord the site shows
	assert (after["eviction"]["0"], after["eviction"]["1"]) == ("g1", PAT)


def test_apply_joins_the_same_name_but_not_a_reordered_one(site, tmp_path):
	assert run(tmp_path, "--apply") == 0
	after = state()
	assert after["alias"]["ELM RENTALS, LLC"] == after["property"]["50"] == after["eviction"]["2"] == "g2"
	assert after["alias"]["Elm Rentals Two"] == "g2"
	# Not in the 2023 file: the group with the most cases stays.
	assert after["alias"]["Fir Co LLC"] == after["alias"]["Fir Co, LLC"] == after["property"]["60"] == "hash-fir2"
	assert "hash-elm" not in after["landlord"] and "hash-fir1" not in after["landlord"]
	assert (after["alias"]["Smith John"], after["alias"]["John Smith"]) == ("s1", "s2")
	assert after["eviction"]["4"] is None  # link_eviction_groups.py links it, now that one group has the name


def test_a_second_run_changes_nothing(site, tmp_path, capsys):
	assert run(tmp_path, "--apply") == 0
	after = state()
	assert run(tmp_path, "--apply") == 0
	assert state() == after
	assert "Nothing to change." in capsys.readouterr().out


def test_an_error_part_way_saves_nothing(site, tmp_path, monkeypatch):
	before, real = state(), split.expect_one

	def fail_on_landlords(result, table, row_id):
		if table == "landlord":
			raise RuntimeError("stop")
		real(result, table, row_id)

	monkeypatch.setattr(split, "expect_one", fail_on_landlords)
	with pytest.raises(RuntimeError):
		run(tmp_path, "--apply")
	db.session.rollback()
	assert state() == before


def test_refuses_after_the_owner_refresh(site, tmp_path, capsys):
	db.session.add(DataLoad(dataset="owners", loaded_at=datetime(2026, 12, 28), row_count=1))
	db.session.commit()
	before = state()
	assert run(tmp_path, "--apply") == 1
	assert state() == before
	assert "owner refresh already ran" in capsys.readouterr().out


def test_refuses_the_original_2023_file(site, tmp_path, capsys):
	splits, _ = files()
	before = state()
	assert run(tmp_path, "--apply", rows=(splits, grouping_rows())) == 1
	assert state() == before
	assert "Use the corrected file" in capsys.readouterr().out
