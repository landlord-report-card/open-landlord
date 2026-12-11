"""Evictions link to landlords by group, so a case stays linked when spellings change.

    LANDLORD_DATABASE_URI=sqlite:// python -m pytest tests
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"  # never a real database; see conftest.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import constants  # noqa: E402
import link_eviction_groups  # noqa: E402
import populate_evictions  # noqa: E402
import utils  # noqa: E402
from models import db, Alias, Eviction  # noqa: E402
from test_grades_crash import client, grades, top  # noqa: E402,F401

RECENT = datetime.now() - timedelta(days=30)
OLD = datetime.now() - timedelta(days=500)

ALIASES = [
    ("REDWAY PROPERTIES LLC", "g1"),
    ("REDWAY PROPERTIES L.L.C.", "g1"),
    ("SMITH JOHN", "g2"),
    ("SMITH, JOHN", "g3"),  # same key as g2: a person must decide
    ("NO GROUP LLC", None),
]


def case(name, date=RECENT):
    return {"caseid": name or "blank", "petitioner": "x", "case_date": date, "matched_name": name}


def test_resolve_exact_key_ambiguous_and_unknown():
    cases = [case("REDWAY PROPERTIES LLC"), case("Redway Properties, LLC"), case("Smith John"),
             case("UNKNOWN OWNER"), case("NO GROUP LLC"), case(None)]
    how = populate_evictions.resolve_groups(cases, ALIASES)
    assert [c["group_id"] for c in cases] == ["g1", "g1", None, None, None, None]
    assert cases[1]["matched_name"] == "REDWAY PROPERTIES L.L.C."  # respelled to a site alias
    assert cases[2]["matched_name"] == "Smith John"  # left alone when the key is ambiguous
    assert how == {"exact": 1, "key": 1, "ambiguous": 1, "none": 2}


def test_summary_flags_a_drop_in_linked_cases():
    cases = [case("REDWAY PROPERTIES LLC"), case("UNKNOWN OWNER"), case("UNKNOWN OWNER")]
    stats = populate_evictions.Counter()
    stats.update(populate_evictions.resolve_groups(cases, ALIASES))
    lines, failures = populate_evictions.summarize(cases, stats, 3, existing_linked_past_year=1)
    assert not any("past-year" in f for f in failures)
    lines, failures = populate_evictions.summarize(cases, stats, 3, existing_linked_past_year=5)
    assert any("past-year" in f for f in failures)


def test_page_counts_cases_by_group_not_spelling(client):
    # The sheet's spelling is not a site alias, but the case was linked when it loaded.
    db.session.add(Eviction(caseid="a", case_date=RECENT, matched_name="Owner One, Inc.", group_id="g1"))
    db.session.add(Eviction(caseid="b", case_date=RECENT, matched_name="OWNER 1", group_id=None))
    db.session.add(Eviction(caseid="c", case_date=OLD, matched_name="OWNER 1", group_id="g1"))
    db.session.commit()
    assert grades(client, "g1")["evictions_count"] == 1
    listed = client.get("/api/landlords/g1/evictions", base_url="https://localhost").get_json()
    assert [e["caseid"] for e in listed] == ["a"]
    assert {r["group_id"]: r["eviction_count"] for r in top(client)["landlords"]}["g1"] == 1


def test_link_script_plan():
    cases = [
        (1, "REDWAY PROPERTIES LLC", None, RECENT),   # new link
        (2, "Redway Properties, LLC", "g1", RECENT),  # unchanged
        (3, "GONE OWNER", "g9", OLD),                 # aliases no longer match: keep
        (4, "SMITH JOHN", "g1", RECENT),              # moved to the alias's group
        (5, None, None, RECENT),
    ]
    updates, stats = link_eviction_groups.plan_links(cases, ALIASES)
    assert updates == {1: "g1", 4: "g2"}
    assert stats["kept"] == 1
    assert stats["linked"] == 4 and stats["linked_past_year"] == 3


def test_link_script_adds_column_and_backfills(client, monkeypatch):
    # Start from the production shape: an eviction table with no group_id column.
    with db.engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE eviction")
        conn.exec_driver_sql("CREATE TABLE eviction (id INTEGER PRIMARY KEY, caseid VARCHAR(256), "
                             "case_date DATETIME, petitioner VARCHAR(256), matched_name VARCHAR(256))")
        conn.exec_driver_sql("INSERT INTO eviction (id, caseid, case_date, matched_name) VALUES "
                             "(1, 'a', '%s', 'OWNER 1'), (2, 'b', '%s', 'owner 2')" % (RECENT, RECENT))
    assert not link_eviction_groups.has_group_column()
    monkeypatch.setattr(sys, "argv", ["link_eviction_groups.py"])
    link_eviction_groups.main()
    assert not link_eviction_groups.has_group_column()  # preview changes nothing
    monkeypatch.setattr(sys, "argv", ["link_eviction_groups.py", "--apply"])
    link_eviction_groups.main()
    link_eviction_groups.main()  # safe to run twice
    assert dict(db.session.query(Eviction.caseid, Eviction.group_id).all()) == {"a": "g1", "b": "g2"}
    assert grades(client, "g2")["evictions_count"] == 1


def test_grades_sort_best_to_worst():
    rows = [{"grade": g} for g in ["D+", "A", "D-", "F", "D", "B-", "B+"]]
    assert [r["grade"] for r in sorted(rows, key=utils.grade_sort_key)] == ["A", "B+", "B-", "D+", "D", "D-", "F"]
    desc = sorted(rows, key=utils.grade_sort_key, reverse=True)
    assert [r["grade"] for r in desc][:4] == ["F", "D-", "D", "D+"]
    assert constants.GRADES_BEST_TO_WORST[0] == "A"


def test_past_year_accepts_dates_and_datetimes():
    # Production's case_date column is a Postgres DATE, so the driver hands back
    # datetime.date rather than datetime. Both must count the same way.
    assert link_eviction_groups.in_past_year(RECENT)
    assert link_eviction_groups.in_past_year(RECENT.date())
    assert not link_eviction_groups.in_past_year(OLD.date())
    assert not link_eviction_groups.in_past_year(None)
    aliases = [("Owner One, Inc.", "g1")]
    cases = [(1, "Owner One, Inc.", None, RECENT.date()), (2, "Owner One, Inc.", None, OLD.date())]
    _, stats = link_eviction_groups.plan_links(cases, aliases)
    assert stats["linked"] == 2 and stats["linked_past_year"] == 1
    evictions = [{"group_id": "g1", "case_date": RECENT.date()},
                 {"group_id": "g1", "case_date": RECENT},
                 {"group_id": "g1", "case_date": OLD.date()}]
    assert populate_evictions.past_year_linked(evictions) == 2
