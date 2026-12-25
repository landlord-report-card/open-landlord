"""Code cases and rental units count for whoever owned the property at the time.

The matching rules are plain functions. The page tests run against an in-memory SQLite database.
All names and addresses are made up.
"""
import os
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"  # never a real database; see conftest.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import constants  # noqa: E402
import ownership  # noqa: E402
import populate_ownership  # noqa: E402
import rental_units  # noqa: E402
import utils  # noqa: E402
from models import db, CodeCase, CodeViolation, DataLoad, Eviction, Ownership  # noqa: E402
from ownership import HistoryRow, OwnerNames, join_confirmed, owner_keys  # noqa: E402
from test_grades_crash import client, grades, top  # noqa: E402,F401

NOW = datetime.now()


def ago(days):
    return NOW - timedelta(days=days)


# --- Matching names to landlords --------------------------------------------------------

ALIASES = [("Smith John", "g1"), ("OAK ST HOLDINGS, L.L.C.", "g2"), ("Gloria Jones", "g3"),
           ("PAT LEE", "g4"), ("PAT-LEE", "g5"), ("NO GROUP LLC", None)]


def rows(*owners):
    """HistoryRows from (name, co-owners, start) with None for a start before the records."""
    starts = [o[2] for o in owners] + [None]
    return [HistoryRow("p1", name, co, start, starts[i + 1], start, start, "")
            for i, (name, co, start) in enumerate(owners)]


def keys(site_group, *owners):
    return owner_keys(rows(*owners), site_group, OwnerNames(ALIASES))


def test_names_match_apart_from_punctuation_and_word_order():
    assert keys("g9x", ("JOHN SMITH", "", None), ("Oak St. Holdings LLC", "", date(2025, 6, 1))) == ["g1", "g2"]


def test_owner_not_on_the_site_gets_their_own_key():
    assert keys("g1", ("John Smith", "", None), ("New Buyer LLC", "", date(2026, 1, 1))) == ["g1", "unlisted:BUYER LLC NEW"]


def test_similar_names_are_not_joined():
    assert keys("g1", ("John Smith", "", None), ("John Smith Jr", "", date(2026, 1, 1)))[1].startswith("unlisted:")


def test_a_name_in_two_groups_is_left_alone_unless_the_site_settles_it():
    assert keys("g1", ("John Smith", "", None), ("Pat Lee", "", date(2026, 1, 1)))[1] == "unlisted:LEE PAT"
    assert keys("g5", ("Pat Lee", "", None)) == ["g5"]


def test_co_owner_and_same_people_count_only_on_the_site_owners_parcel():
    owners = [("Victor Jones", "Gloria Jones", None), ("Victor & Gloria Jones", "", date(2024, 12, 30))]
    assert keys("g3", *owners) == ["g3", "g3"]
    assert all(k.startswith("unlisted:") for k in keys(None, *owners))


def test_site_owner_with_no_matching_name_keeps_the_period_of_the_site_data(monkeypatch):
    monkeypatch.setattr(constants, "SITE_OWNERS_AS_OF", date(2025, 3, 1))
    owners = [("A Older", "", None), ("B Middle", "", date(2024, 1, 1)), ("C Newer", "", date(2026, 1, 1))]
    assert keys("g1", *owners) == ["unlisted:A OLDER", "g1", "unlisted:C NEWER"]
    # The site's owner bought it back later: they are still the owner the site had in 2025.
    owners[2] = ("John Smith", "", date(2026, 1, 1))
    assert keys("g1", *owners) == ["unlisted:A OLDER", "g1", "g1"]


def test_confirmed_renames_use_the_owner_on_the_site():
    history = rows(("Old LLC", "", None), ("Oak St Holdings LLC", "", date(2025, 1, 1)),
                   ("Oak Newco LLC", "", date(2025, 2, 1)), ("Buyer", "", date(2026, 1, 1)))
    before = ["unlisted:a", "g2", "unlisted:b", "unlisted:c"]
    assert join_confirmed(history, before, lambda row: False) == before
    assert join_confirmed(history, before, lambda row: row.start.year == 2025) == ["g2", "g2", "g2", "unlisted:c"]


def test_read_files(tmp_path):
    history = tmp_path / "h.csv"
    history.write_text("parcel,owner_name,co_owners,start_date,start_earliest,start_latest,check_same_owner_as_previous\n"
                       "p1,New LLC,,2026-01-05,2026-01-01,2026-01-09,same mailing address\np1,Old LLC,,,,2016-12-20,\n")
    old, new = ownership.read_history(history)["p1"]
    assert (old.owner_name, old.start, old.until) == ("Old LLC", None, date(2026, 1, 5))
    assert (new.until, new.start_earliest, new.possible_rename) == (None, date(2026, 1, 1), "same mailing address")
    decisions = tmp_path / "d.csv"
    decisions.write_text("parcel,change_date,decision\np1,2026-01-05,Same\np2,2026-01-05,different\np3,2026-01-05,\n")
    assert ownership.read_confirmed_renames(decisions) == {("p1", date(2026, 1, 5))}


# --- Pages and grades -------------------------------------------------------------------

def own(parcel, key, start=None, until=None):
    db.session.add(Ownership(parcel_id=parcel, owner_name=key, owner_key=key, start_date=start, until_date=until))


def code_case(number, parcel, days, violation=True):
    db.session.add(CodeCase(case_id=number, case_number=number, case_type=constants.CODE_VIOLATIONS_TYPE,
                            apply_date=ago(days), parcel_id=parcel))
    if violation:
        db.session.add(CodeViolation(code_violation_id="v" + number, code_case_id=number))


def permit(number, parcel, units, days, address="1 MAIN ST"):
    db.session.add(CodeCase(case_id=number, case_number=number, case_type="ROP", case_status="Closed", parcel_id=parcel,
                            apply_date=ago(days), final_date=ago(days), address_line_1=address, issue_rops=True,
                            number_of_units_to_receive_rops=units))


def sale(parcel="p1", seller="g1", buyer="g2", days=100):
    own(parcel, seller, until=ago(days))
    own(parcel, buyer, start=ago(days))


def test_cases_stay_with_the_owner_when_they_were_opened(client):
    code_case("before", "p1", 200)
    code_case("after", "p1", 50)
    db.session.commit()
    assert grades(client)["code_violations_count"] == 2  # no history loaded: the site's owner
    sale()
    db.session.commit()
    assert [grades(client, g)["code_violations_count"] for g in ("g1", "g2", "g3")] == [1, 1, 0]
    assert dict(utils.get_all_code_violations_by_group_id()) == {"g1": 1, "g2": 1}
    for group, case in (("g1", "before"), ("g2", "after")):
        body = client.get(f"/api/landlords/{group}/code_violations", base_url="https://localhost").get_json()
        assert [v["case_number"] for v in body] == [case]


def test_the_setting_turns_it_off(client, monkeypatch):
    code_case("before", "p1", 200)
    code_case("after", "p1", 50)
    permit("r", "p1", 4, 300)
    sale()
    db.session.commit()
    monkeypatch.setattr(constants, "GRADE_BY_OWNER_AT_THE_TIME", False)
    assert grades(client)["code_violations_count"] == 2
    assert utils.get_units_by_group().keys() == {"g1"}


def test_a_missing_table_falls_back_to_the_site_owner(client):
    code_case("c", "p1", 50)
    db.session.commit()
    Ownership.__table__.drop(db.engine)
    assert grades(client)["code_violations_count"] == 1


def test_seller_keeps_units_while_their_cases_count(client):
    permit("r", "p1", 10, 300)
    sale()
    db.session.commit()
    units = utils.get_units_by_group()
    assert (units["g1"]["units"], units["g1"]["units_sold"]) == (10, 10)
    assert (units["g2"]["units"], units["g2"]["units_sold"]) == (10, 0)
    assert units.city_total == 10  # each property once
    assert grades(client)["unit_count_sold"] == 10


def test_units_sold_over_a_year_ago_are_gone(client):
    permit("r", "p1", 10, 500)
    sale(days=400)
    db.session.commit()
    assert utils.get_units_by_group().keys() == {"g2"}


def test_seller_does_not_get_the_buyers_permit(client):
    permit("old", "p1", 3, 700)
    permit("new", "p1", 8, 20)
    sale()
    db.session.commit()
    units = utils.get_units_by_group()
    assert (units["g1"]["units"], units["g2"]["units"]) == (3, 8)


def test_one_owner_under_two_names_counts_once(client):
    permit("r", "p1", 5, 300)
    sale(buyer="g1")
    db.session.commit()
    assert utils.get_units_by_group()["g1"]["units"] == 5


def test_share_of_year_setting(client, monkeypatch):
    permit("r", "p1", 10, 300)
    sale(days=73)  # a fifth of the year
    db.session.commit()
    monkeypatch.setattr(constants, "UNITS_BY_SHARE_OF_YEAR", True)
    units = utils.get_units_by_group()
    assert units["g1"]["units"] == pytest.approx(8, abs=.1)
    assert units["g2"]["units"] == pytest.approx(2, abs=.1)
    assert isinstance(grades(client)["unit_count"], int)


def test_owner_not_on_the_site_keeps_their_cases(client, everyone_listed):
    code_case("c", "p1", 50)
    sale(buyer="unlisted:NEW BUYER")
    db.session.commit()
    assert grades(client)["code_violations_count"] == 0
    assert dict(utils.get_all_code_violations_by_group_id()) == {"unlisted:NEW BUYER": 1}
    rows = {r["name"]: r for r in top(client)["landlords"]}
    assert rows["OWNER 1"]["code_violations_count"] == 0


def test_owners_not_on_the_site_stay_out_of_the_averages(client):
    permit("r1", "p1", 10, 300)
    permit("r2", "p2", 10, 300)
    own("p1", "g1")
    own("p2", "unlisted:SOMEONE")
    code_case("c1", "p1", 50)
    code_case("c2", "p2", 50)
    db.session.commit()
    assert utils.get_city_average_stats()["mean_code_violations_per_unit"] == 1 / 10


def test_parcel_units_on_an_earlier_day():
    def rop(final, units=None, issued=True, text=None):
        return SimpleNamespace(case_number="r", case_type="ROP", case_status="Closed", apply_date=final, final_date=final,
                               address_line_1="1 MAIN ST", issue_rops=issued, number_of_residential_units_in_building=None,
                               number_of_units_to_receive_rops=units, units_to_receive_an_rop=text)
    last_day = ago(100).date()
    not_fetched = rop(ago(800), issued=None)
    assert rental_units.parcel_units_on([rop(ago(20), 6)], last_day).units is None
    # The permit in force then was never fetched: use the building's count today, or say unclear.
    assert rental_units.parcel_units_on([not_fetched, rop(ago(20), 6)], last_day).units == 6
    assert rental_units.parcel_units_on([not_fetched], last_day).source == rental_units.SOURCE_UNCLEAR


# --- Loading ----------------------------------------------------------------------------

def load(monkeypatch, tmp_path, text, *flags):
    path = tmp_path / "history.csv"
    path.write_text("parcel,owner_name,co_owners,start_date,start_earliest,start_latest,check_same_owner_as_previous\n" + text)
    monkeypatch.setattr(sys, "argv", ["populate_ownership.py", str(path), *flags])
    return populate_ownership.main()


def test_loader_previews_saves_and_refuses(client, monkeypatch, tmp_path):
    full = "p1,Owner 1,,,,2016-12-20,\np1,Owner 2,,2026-01-05,2026-01-05,2026-01-05,\np2,Owner 2,,,,2016-12-20,\n" \
           "p3,Owner 3,,,,2016-12-20,\np99,Not On Site,,,,2016-12-20,\n"
    assert load(monkeypatch, tmp_path, full) == 0
    assert Ownership.query.count() == 0
    for _ in range(2):  # a second load replaces the first
        assert load(monkeypatch, tmp_path, full, "--apply") == 0
        assert {(o.parcel_id, o.owner_key) for o in Ownership.query} == {("p1", "g1"), ("p1", "g2"), ("p2", "g2"), ("p3", "g3")}
        assert Ownership.query.count() == 4
    assert DataLoad.query.filter_by(dataset="ownership").count() == 2
    assert load(monkeypatch, tmp_path, "p1,Owner 1,,,,2016-12-20,\n", "--apply") == 1
    assert Ownership.query.count() == 4
