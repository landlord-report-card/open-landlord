"""The code case lists on landlord and property pages, and how they mark past owners.

The pages run against an in-memory SQLite database. All names and addresses are made up.
"""
import os
import sys
from datetime import date, datetime, timedelta

import pytest

os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"  # never a real database; see conftest.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import constants  # noqa: E402
import ownership  # noqa: E402
from models import db, CodeCase, CodeViolation, Ownership, Property  # noqa: E402
from ownership import CHANGING, EARLIER_OWNER, LATER_OWNER, OWNER, UNKNOWN, case_owner  # noqa: E402
from test_grades_crash import client, grades  # noqa: E402,F401


def day(text):
    return datetime.fromisoformat(text)


def period(key, start=None, earliest=None, latest=None, rename=False):
    return Ownership(parcel_id="p1", owner_name=key, owner_key=key, start_date=start and day(start),
                     start_earliest=(earliest or start) and day(earliest or start),
                     start_latest=(latest or start) and day(latest or start), possible_rename=rename)


# --- Whose case it is -------------------------------------------------------------------

def test_exact_sale_date():
    periods = [period("a"), period("b", "2024-06-10")]
    assert case_owner(periods, "b", day("2024-06-09")) == EARLIER_OWNER
    assert case_owner(periods, "b", day("2024-06-10T15:30")) == OWNER
    assert case_owner(periods, "a", day("2024-06-09T23:00")) == OWNER
    assert case_owner(periods, "a", day("2024-06-10")) == LATER_OWNER


def test_change_without_an_exact_date():
    periods = [period("a"), period("b", "2024-06-10", "2024-05-01", "2024-07-20")]
    for owner in ("a", "b"):
        assert case_owner(periods, owner, day("2024-05-01")) == CHANGING
        assert case_owner(periods, owner, day("2024-07-20")) == CHANGING
    assert case_owner(periods, "b", day("2024-04-30")) == EARLIER_OWNER
    assert case_owner(periods, "b", day("2024-07-21")) == OWNER


def test_unclear_change_between_two_earlier_owners_is_still_earlier():
    periods = [period("a"), period("b", "2020-06-10", "2020-01-01", "2020-12-31"), period("c", "2024-01-05")]
    assert case_owner(periods, "c", day("2020-06-01")) == EARLIER_OWNER


def test_a_possible_rename_is_not_called_another_owner():
    periods = [period("a"), period("b", "2022-01-05"), period("c", "2024-01-05", "2023-12-01", "2024-02-01", rename=True)]
    assert case_owner(periods, "c", day("2023-01-01")) == OWNER
    assert case_owner(periods, "c", day("2024-01-01")) == OWNER
    assert case_owner(periods, "b", day("2025-01-01")) == OWNER
    assert case_owner(periods, "c", day("2021-01-01")) == EARLIER_OWNER


def test_an_owner_who_bought_it_back():
    periods = [period("a"), period("b", "2020-01-05"), period("a", "2024-01-05")]
    assert case_owner(periods, "a", day("2019-01-01")) == OWNER
    assert case_owner(periods, "a", day("2022-01-01")) == EARLIER_OWNER


def test_before_the_records():
    periods = [period("a", latest="2021-07-01"), period("b", "2024-01-05")]
    assert case_owner(periods, "a", day("2018-01-01")) == UNKNOWN
    assert case_owner(periods, "b", day("2018-01-01")) == EARLIER_OWNER
    assert case_owner(periods, "someone else", day("2022-01-01")) == UNKNOWN
    assert case_owner([], "a", day("2022-01-01")) == UNKNOWN


def test_a_person_can_rule_out_a_rename(tmp_path):
    decisions = tmp_path / "d.csv"
    decisions.write_text("parcel,change_date,decision\np1,2026-01-05,Same\np2,2026-01-05,Different\np3,2026-01-05,\n")
    rejected = ownership.read_rejected_renames(decisions)
    assert rejected == {("p2", date(2026, 1, 5))}
    history = {p: [ownership.HistoryRow(p, "New LLC", "", date(2026, 1, 5), None, None, None, "same address")] for p in ("p2", "p3")}
    records = ownership.ownership_records(history, {"p2": "g1", "p3": "g1"}, [],
                                          is_rejected=lambda row: (row.parcel_id, row.start) in rejected)
    assert [r["possible_rename"] for r in records] == [False, True]


# --- The lists --------------------------------------------------------------------------

def ago(days):
    return datetime.now().replace(hour=9, minute=0, second=0, microsecond=0) - timedelta(days=days)


def midnight(days):
    return ago(days).replace(hour=0)


def code_case(number, days, parcel="p1"):
    db.session.add(CodeCase(case_id=number, case_number=number, case_type=constants.CODE_VIOLATIONS_TYPE,
                            apply_date=ago(days), parcel_id=parcel, description="made-up tenant name"))
    db.session.add(CodeViolation(code_violation_id="v" + number, code_case_id=number, code_number="PM1",
                                 code_description="Broken step", status="Open", code_text="long text"))


def sold(days, earliest=None, latest=None, rename=False):
    """OWNER 1 sold 1 MAIN ST to OWNER 2, and the site's owner list knows."""
    db.session.add(Ownership(parcel_id="p1", owner_key="g1", until_date=midnight(days), start_latest=datetime(2016, 12, 20)))
    db.session.add(Ownership(parcel_id="p1", owner_key="g2", start_date=midnight(days), start_earliest=midnight(earliest or days),
                             start_latest=midnight(latest or days), possible_rename=rename))
    Property.query.filter_by(parcel_id="p1").one().group_id = "g2"


def get(client, path):
    response = client.get(path, base_url="https://localhost")
    assert response.status_code == 200
    return response.get_json()


def landlord(client, group, older=False):
    return get(client, f"/api/landlords/{group}/code_violations" + ("?older=1" if older else ""))


def building(client, older=False):
    property_id = Property.query.filter_by(parcel_id="p1").one().id
    return get(client, f"/api/properties/{property_id}/violations" + ("?older=1" if older else ""))


def test_seller_keeps_cases_marked_since_sold(client):
    sold(100)
    code_case("before", 200)
    code_case("after", 50)
    db.session.commit()
    seller, buyer = landlord(client, "g1"), landlord(client, "g2")
    assert [(v["case_number"], v["address"], v["since_sold"]) for v in seller] == [("before", "1 MAIN ST", True)]
    assert [(v["case_number"], v["since_sold"]) for v in buyer] == [("after", False)]
    assert seller[0]["property_id"] == Property.query.filter_by(parcel_id="p1").one().id


def test_property_lists_everything_newest_first_without_names(client):
    sold(100)
    code_case("before", 200)
    code_case("after", 50)
    db.session.commit()
    rows = building(client)
    assert [(v["case_number"], v["previous_owner"], v["ownership_changed"]) for v in rows] == \
        [("after", False, False), ("before", True, False)]
    assert set(rows[0]) == {"case_id", "case_number", "code_description", "code_number", "code_violation_id",
                            "case_opened", "cited", "ownership_changed", "previous_owner", "status"}


def test_opened_and_cited_dates_are_separate(client):
    code_case("cited", 50)
    code_case("not cited", 40)
    db.session.flush()
    db.session.get(CodeViolation, "vcited").issue_date = datetime(2026, 9, 10, 16, 32)
    db.session.commit()
    for rows in (building(client), landlord(client, "g1")):
        assert [(v["case_number"], v["cited"]) for v in rows] == \
            [("not cited", None), ("cited", "Thu, 10 Sep 2026 16:32:00 GMT")]
        assert rows[1]["case_opened"] == ago(50).strftime("%a, %d %b %Y 09:00:00 GMT")


def test_unclear_dates_are_marked_on_both_pages(client):
    sold(100, earliest=130, latest=70)
    code_case("c", 110)
    db.session.commit()
    assert [(v["ownership_changed"], v["since_sold"]) for v in landlord(client, "g1")] == [(True, True)]
    assert [(v["ownership_changed"], v["previous_owner"]) for v in building(client)] == [(True, False)]


def test_possible_rename_has_no_tags(client):
    sold(100, rename=True)
    code_case("c", 200)
    db.session.commit()
    assert [(v["ownership_changed"], v["since_sold"]) for v in landlord(client, "g1")] == [(False, False)]
    assert [(v["ownership_changed"], v["previous_owner"]) for v in building(client)] == [(False, False)]


def test_tags_agree_with_an_out_of_date_owner_on_the_site(client):
    sold(100)
    Property.query.filter_by(parcel_id="p1").one().group_id = "g1"  # the site hasn't caught up with the sale
    code_case("before", 200)
    code_case("after", 50)
    db.session.commit()
    assert not any(v["previous_owner"] for v in building(client))
    assert [v["since_sold"] for v in landlord(client, "g1")] == [False]


def test_older_cases_are_separate_and_start_in_2017(client):
    sold(800)
    code_case("recent", 20)
    code_case("older", 500)
    code_case("sellers", 1000)
    code_case("too old", (datetime.now() - datetime(2016, 12, 31)).days)
    db.session.commit()
    assert [v["case_number"] for v in building(client)] == ["recent"]
    assert [(v["case_number"], v["previous_owner"]) for v in building(client, older=True)] == [("older", False), ("sellers", True)]
    assert [v["case_number"] for v in landlord(client, "g2", older=True)] == ["older"]
    assert [v["case_number"] for v in landlord(client, "g1", older=True)] == ["sellers"]


def test_older_cases_from_before_the_first_known_owner(client):
    db.session.add(Ownership(parcel_id="p1", owner_key="g1", start_latest=midnight(600)))
    code_case("known", 500)
    code_case("unknown", 900)
    db.session.commit()
    assert [v["case_number"] for v in landlord(client, "g1", older=True)] == ["known"]
    rows = building(client, older=True)
    assert [(v["case_number"], v["previous_owner"]) for v in rows] == [("known", False), ("unknown", False)]


def test_without_ownership_history_nothing_is_marked(client):
    code_case("recent", 20)
    code_case("older", 500)
    db.session.commit()
    assert [(v["case_number"], v["since_sold"]) for v in landlord(client, "g1")] == [("recent", False)]
    assert [(v["case_number"], v["previous_owner"]) for v in building(client)] == [("recent", False)]
    assert landlord(client, "g1", older=True) == building(client, older=True) == []
    assert grades(client)["has_ownership_history"] is False
    property_id = Property.query.first().id
    assert get(client, f"/api/properties/{property_id}")["has_ownership_history"] is False
    sold(100)
    db.session.commit()
    assert grades(client)["has_ownership_history"] is True


@pytest.mark.parametrize("path", ["/api/properties/999/violations", "/api/landlords/nobody/code_violations"])
def test_unknown_pages_have_empty_lists(client, path):
    assert get(client, path) == []
