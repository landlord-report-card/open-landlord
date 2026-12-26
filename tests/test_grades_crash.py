"""Landlord grade pages must load however little recent data is in the database.

Runs against an in-memory SQLite database, so no production data is needed:
    LANDLORD_DATABASE_URI=sqlite:// python -m pytest tests
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"  # never a real database; see conftest.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module  # noqa: E402
import constants  # noqa: E402
import utils  # noqa: E402
from models import db, Alias, CodeCase, Eviction, Landlord, Property  # noqa: E402

RECENT = datetime.now() - timedelta(days=30)


@pytest.fixture
def client():
    flask_app = app_module.app
    flask_app.config["TESTING"] = True
    with flask_app.app_context():
        # Property has a foreign key to a table that has no model here.
        if "staging_landlord" not in db.metadata.tables:
            db.Table("staging_landlord", db.metadata,
                     db.Column("group_id", db.String(50), primary_key=True))
        db.create_all()
        for n in range(1, 4):
            gid = f"g{n}"
            db.session.add(Landlord(name=f"OWNER {n}", group_id=gid))
            db.session.add(Alias(name=f"OWNER {n}", group_id=gid))
            db.session.add(Property(parcel_id=f"p{n}", address=f"{n} MAIN ST", group_id=gid))
        db.session.commit()
        yield flask_app.test_client()
        db.session.remove()
        db.drop_all()


def add_eviction(owner, n):
    db.session.add(Eviction(caseid=f"e{owner}-{n}", case_date=RECENT, matched_name=f"OWNER {owner}",
                            group_id=f"g{owner}"))


def add_violation(owner, n):
    db.session.add(CodeCase(case_id=f"c{owner}-{n}", case_type=constants.CODE_VIOLATIONS_TYPE,
                            apply_date=RECENT, parcel_id=f"p{owner}"))


def add_rop(owner, units):
    db.session.add(CodeCase(case_id=f"rop{owner}", case_type=constants.ROP_TYPE, case_status="Closed",
                            final_date=RECENT, parcel_id=f"p{owner}", number_of_units_to_receive_rops=units,
                            issue_rops=True))


def grades(client, gid="g1"):
    response = client.get(f"/api/landlords/{gid}/grades", base_url="https://localhost")
    assert response.status_code == 200, response.data
    return response.get_json()


def test_empty_database(client):
    body = grades(client)
    assert (body["grade"], body["evictions_grade"], body["evictions_per_unit"]) == (None, None, None)
    stats = client.get("/api/stats", base_url="https://localhost")
    assert stats.status_code == 200


def test_only_one_owner_has_evictions(client):
    add_rop(1, 1)
    add_eviction(1, 1)
    add_violation(1, 1)
    db.session.commit()
    body = grades(client, "g1")
    assert body["evictions_grade"] in {"A", "B", "C", "D", "F"}
    grades(client, "g2")


def test_all_owners_have_the_same_rate(client):
    # Two owners with one eviction each: the spread is zero.
    for owner in (1, 2):
        add_rop(owner, 1)
        add_eviction(owner, 1)
        add_violation(owner, 1)
    db.session.commit()
    grades(client, "g1")
    grades(client, "g3")


def test_registered_units_but_no_cases(client):
    add_rop(1, 4)
    db.session.commit()
    assert grades(client, "g1")["grade"] == "A"


def test_normal_spread_still_grades(client):
    add_rop(1, 10)
    add_rop(2, 10)
    add_rop(3, 10)
    for n in range(8):
        add_eviction(1, n)
    add_eviction(2, 0)
    add_eviction(3, 0)
    db.session.commit()
    assert grades(client, "g1")["evictions_grade"] in {"D", "F"}


def add_landlords_with_one_two_and_many_cases():
    for owner in (1, 2, 3):
        add_rop(owner, 1 if owner == 1 else 50)
    add_eviction(1, 0)
    add_eviction(2, 0)
    add_violation(2, 0)
    for n in range(3):
        add_eviction(3, n)
    db.session.commit()


def test_single_case_can_count_in_full(client, monkeypatch):
    add_landlords_with_one_two_and_many_cases()
    monkeypatch.setattr(constants, "SINGLE_CASE_WORST_GRADE", None)
    body = grades(client, "g1")
    assert (body["evictions_grade"], body["grade"]) == ("F", "C-")


@pytest.mark.parametrize("worst, overall", [("GRADE_C", "B-"), ("GRADE_A", "A")])
def test_single_case_worst_grade(client, monkeypatch, worst, overall):
    add_landlords_with_one_two_and_many_cases()
    averages = utils.get_city_average_stats()
    before = {gid: grades(client, gid)["grade"] for gid in ("g2", "g3")}
    monkeypatch.setattr(constants, "SINGLE_CASE_WORST_GRADE", getattr(constants, worst))
    body = grades(client, "g1")
    assert (body["grade"], body["evictions_grade"], body["evictions_count"]) == (overall, worst[-1], 1)
    # One eviction and one code violation are two cases, so g2 is graded on both.
    assert {gid: grades(client, gid)["grade"] for gid in ("g2", "g3")} == before
    assert utils.get_city_average_stats() == averages
    assert {row["group_id"]: row["grade"] for row in top(client)["landlords"]} == {"g1": overall, **before}


def test_single_case_holds_at_c(client):
    add_landlords_with_one_two_and_many_cases()
    assert grades(client, "g1")["grade"] == "C"


def test_single_case_keeps_a_better_grade():
    stats = {"evictions_count": 1, "code_violations_count": 0, "evictions_per_unit": 0.1, "code_violations_per_unit": 0}
    averages = {"mean_evictions_per_unit": 1.0, "std_dev_evictions": 1.0,
                "mean_code_violations_per_unit": 1.0, "std_dev_code_violations": 1.0}
    assert utils.add_grade_and_color(stats, averages)["evictions_grade"] == "B"


def test_single_case_still_needs_units(client, monkeypatch):
    monkeypatch.setattr(constants, "SINGLE_CASE_WORST_GRADE", constants.GRADE_A)
    add_eviction(1, 0)
    db.session.commit()
    assert grades(client, "g1")["grade"] is None


def test_safe_stdev():
    assert utils.safe_stdev([]) is None
    assert utils.safe_stdev([1.0]) is None
    assert utils.safe_stdev([2.0, 2.0]) is None
    assert utils.safe_stdev([1.0, 3.0]) == pytest.approx(1.41421356)


def test_grade_without_spread_is_neutral():
    assert utils.get_stats_grade_and_color(0, 0.5, None) == constants.GRADE_A
    assert utils.get_stats_grade_and_color(1, 0.5, None) == constants.GRADE_C


def top(client, query=""):
    response = client.get(f"/api/landlords/top/{query}", base_url="https://localhost")
    assert response.status_code == 200, response.data
    return response.get_json()


def test_top_landlords_default_sort(client, everyone_listed):
    db.session.add(Property(parcel_id="p1b", address="1B MAIN ST", group_id="g1"))
    add_eviction(2, 0)
    add_violation(3, 0)
    add_violation(3, 1)
    db.session.commit()
    body = top(client)
    assert body["total_results"] == 3
    first = body["landlords"][0]
    assert first["group_id"] == "g1"
    assert first["property_count"] == 2
    assert {row["group_id"]: row["code_violations_count"] for row in body["landlords"]}["g3"] == 2


def test_top_landlords_every_column_sorts(client, everyone_listed):
    add_rop(1, 4)
    add_eviction(2, 0)
    db.session.commit()
    for column in ["name", "address", "id", "tenant_complaints_count", "property_count", "unit_count",
                   "code_violations_count", "police_incidents_count", "eviction_count", "grade"]:
        for direction in ["asc", "desc"]:
            body = top(client, f"?pageNumber=1&pageSize=2&sortBy={column}&sortDirection={direction}")
            assert body["total_results"] == 3
            assert len(body["landlords"]) == 2


def test_top_landlords_unknown_sort_and_paging(client, everyone_listed):
    body = top(client, "?sortBy=nonsense&pageNumber=2&pageSize=2")
    assert len(body["landlords"]) == 1
