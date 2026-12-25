"""The code case pull must fetch every case and never replace the tables with a short or failed pull.

Runs offline against a fake city API and an in-memory SQLite database:
    LANDLORD_DATABASE_URI=sqlite:// python -m pytest tests
"""
import importlib.util
import json
import os
import sys
from datetime import datetime, timedelta

import pytest

# Always a throwaway in-memory database: these tests create and drop tables.
os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)  # the script reads ./rop-request-formatted.json

spec = importlib.util.spec_from_file_location("pull", os.path.join(ROOT, "extract-and-populate-code-cases.py"))
pull = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pull)

from app import app  # noqa: E402
from models import db, CodeCase, CodeViolation, DataLoad  # noqa: E402


VIOLATION_KEYS = ["EntityViolationId", "EntityId", "CodeNumber", "CodeDescription", "RevisionCodeText",
                  "CorrectiveAction", "CategoryName", "CodeStatus", "ViolationPriority", "CitationIssueDate",
                  "ComplianceDate", "ResolveDate"]


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


class FakeCity:
    """Answers searches with cases_per_window cases each, and records every window asked for."""

    def __init__(self, cases_per_window=3, fail_windows=0):
        self.cases_per_window = cases_per_window
        self.fail_windows = fail_windows
        self.windows = []
        self.permits_fetched = []
        self.violations_fetched = []
        self.permit_fields = [{"FieldName": "ISSUEROPS", "Value": True},
                              {"FieldName": "NumberofUnitstoReceiveROPs", "Value": 2}]
        self.fail_permits = False

    def post(self, url, json=None, headers=None, timeout=None):
        if url == pull.CUSTOM_FIELDS_URL:
            self.permits_fetched.append(json["EntityId"])
            if self.fail_permits:
                raise pull.requests.Timeout("slow")
            return FakeResponse({"Success": True, "Result": {"CustomGroups": [{"CustomFields": self.permit_fields}]}})
        if url == pull.VIOLATIONS_URL:
            self.violations_fetched.append(json["EntityId"])
            return FakeResponse({"Result": [dict.fromkeys(VIOLATION_KEYS, None) | {
                "EntityViolationId": "new-" + json["EntityId"], "EntityId": json["EntityId"]}]})
        criteria = json["CodeCaseCriteria"]
        window = (criteria["OpenedDateFrom"], criteria["OpenedDateTo"])
        self.windows.append(window)
        if self.fail_windows:
            self.fail_windows -= 1
            return FakeResponse({"Success": False, "ErrorMessage": "busy"})
        cases = [{"CaseId": "%s-%d" % (window[0], n), "CaseNumber": "N", "CaseType": "CODE ENFORCEMENT",
                  "CaseStatus": "Open", "Description": "", "ApplyDate": "2026-01-02T00:00:00",
                  "FinalDate": None, "Address": None, "MainParcel": "1.1-1-1"}
                 for n in range(self.cases_per_window)]
        # The first case of each window repeats as the last of the previous one, as on a shared boundary.
        if len(self.windows) > 1 and self.windows[-2] != window:
            cases.append(dict(cases[0], CaseId="%s-%d" % (self.windows[-2][0], 0)))
        return FakeResponse({"Success": True, "Result": {"EntityResults": cases}})


@pytest.fixture
def city(monkeypatch):
    fake = FakeCity()
    monkeypatch.setattr(pull.requests, "post", fake.post)
    monkeypatch.setattr(pull.time, "sleep", lambda s: None)
    return fake


@pytest.fixture
def database():
    with app.app_context():
        tables = [CodeCase.__table__, CodeViolation.__table__, DataLoad.__table__]
        db.metadata.create_all(db.engine, tables=tables)
        yield
        db.session.remove()
        db.metadata.drop_all(db.engine, tables=tables)


def test_fetches_one_month_at_a_time_without_gaps(city):
    results = pull.build_full_code_case_results()
    windows = city.windows
    assert windows[0] == ("1900-01-01T05:00:00.000Z", "2015-01-01T05:00:00.000Z")
    assert windows[1] == ("2015-01-01T05:00:00.000Z", "2015-02-01T05:00:00.000Z")
    # Each window starts where the last one ended, through the current month.
    for (_, end), (start, _) in zip(windows, windows[1:]):
        assert end == start
    now = datetime.now()
    assert windows[-1][0] == "%04d-%02d-01T05:00:00.000Z" % (now.year, now.month)
    # Cases repeated on a boundary are kept once.
    assert len(results) == len({c["CaseId"] for c in results}) == 3 * len(windows)


def test_a_full_page_stops_the_pull(city):
    with open(pull.REQUEST_BODY_FILE) as f:
        page_size = json.load(f)["CodeCaseCriteria"]["PageSize"]
    city.cases_per_window = page_size
    with pytest.raises(pull.PullError, match="page limit"):
        pull.get_code_case_results("2026-01-01T05:00:00.000Z", "2026-02-01T05:00:00.000Z")


def test_retries_then_gives_up(city):
    city.fail_windows = 2
    assert len(pull.get_code_case_results("a", "b")) == 3
    city.fail_windows = pull.MAX_TRIES
    with pytest.raises(pull.PullError, match="failed"):
        pull.get_code_case_results("a", "b")


def test_short_pull_leaves_existing_cases(city, database, monkeypatch):
    for n in range(100):
        db.session.add(CodeCase(case_id="old-%d" % n, case_type="CODE ENFORCEMENT"))
    db.session.commit()
    monkeypatch.setattr(pull, "build_full_code_case_results", lambda: [
        {"CaseId": "new-1", "CaseNumber": "N", "CaseType": "CODE ENFORCEMENT", "CaseStatus": "Open",
         "Description": "", "ApplyDate": None, "FinalDate": None, "Address": None, "MainParcel": "1"}])
    assert pull.main() == 1
    assert db.session.query(CodeCase).count() == 100


def test_check_new_count():
    pull.check_new_count("x", 96, 100)
    pull.check_new_count("x", 5, 0)
    with pytest.raises(pull.PullError):
        pull.check_new_count("x", 94, 100)
    with pytest.raises(pull.PullError):
        pull.check_new_count("x", 0, 0)


def test_successful_load_is_recorded(city, database, monkeypatch):
    monkeypatch.setattr(pull, "build_full_code_case_results", lambda: [
        {"CaseId": "new-%d" % n, "CaseNumber": "N", "CaseType": "ROP", "CaseStatus": "Open",
         "Description": "", "ApplyDate": None, "FinalDate": None, "Address": None, "MainParcel": "1"}
        for n in range(3)])
    pull.populate_code_cases()
    loads = db.session.query(DataLoad).all()
    assert [(d.dataset, d.row_count) for d in loads] == [("code_cases", 3)]
    assert db.session.query(CodeCase).count() == 3


class ApiTime(datetime):
    """The city sends times as text, which Postgres takes but SQLite does not. This is both."""

    def __getitem__(self, key):
        return self.isoformat()[key]


def permit(case_id, final_days_ago=None, status="Closed", case_type="ROP"):
    final = None if final_days_ago is None else \
        ApiTime.fromtimestamp((datetime.now() - timedelta(days=final_days_ago)).timestamp())
    return {"CaseId": case_id, "CaseNumber": case_id, "CaseType": case_type, "CaseStatus": status,
            "Description": "", "ApplyDate": ApiTime(2015, 1, 2), "FinalDate": final, "Address": None,
            "MainParcel": "1"}


def test_every_permit_is_fetched_and_settled_ones_only_once(city, database, monkeypatch):
    cases = [permit("open", status="Open"), permit("recent", 30), permit("old", 1000),
             permit("legacy", status="In Compliance"), permit("not-a-permit", 5, case_type="CODE ENFORCEMENT")]
    monkeypatch.setattr(pull, "build_full_code_case_results", lambda: cases)
    pull.populate_code_cases()
    assert sorted(city.permits_fetched) == ["legacy", "old", "open", "recent"]
    stored = {c.case_id: c for c in db.session.query(CodeCase).all()}
    assert stored["old"].number_of_units_to_receive_rops == 2
    assert stored["old"].issue_rops is True
    assert stored["old"].units_to_receive_an_rop == ""  # fetched, and blank at the city
    assert stored["not-a-permit"].units_to_receive_an_rop is None

    city.permits_fetched.clear()
    pull.populate_code_cases()
    assert sorted(city.permits_fetched) == ["open", "recent"]
    assert db.session.get(CodeCase, "old").number_of_units_to_receive_rops == 2

    # A settled permit that changes is fetched again.
    city.permits_fetched.clear()
    cases[2]["CaseStatus"] = "No Longer Rental"
    pull.populate_code_cases()
    assert sorted(city.permits_fetched) == ["old", "open", "recent"]


def test_older_permits_are_spread_over_runs_newest_first(city, monkeypatch):
    monkeypatch.setattr(pull, "BACKFILL_PER_RUN", 2)
    cases = [permit("a", 3000), permit("b", 1000), permit("c", 2000), permit("now", 10)]
    fields = pull.get_permit_fields(cases, stored={})
    assert city.permits_fetched == ["now", "b", "c"]
    assert "a" not in fields


def test_failed_permit_fetches(city):
    city.fail_permits = True
    # An older permit can wait for the next run.
    assert pull.get_permit_fields([permit("old", 1000), permit("older", 1001)], stored={}) == {}
    assert city.permits_fetched == ["old"] * pull.MAX_TRIES
    # A current one stops the pull, so the tables keep their data.
    with pytest.raises(pull.PullError):
        pull.get_permit_fields([permit("recent", 30)], stored={})


def test_permit_without_custom_fields_is_blank(city, monkeypatch):
    for result in [None, {"CustomGroups": []}, {"CustomGroups": [{"CustomFields": None}]}]:
        monkeypatch.setattr(pull.requests, "post", lambda *a, **k: FakeResponse({"Success": True, "Result": result}))
        assert pull.fetch_permit_fields(permit("x"))["units_to_receive_an_rop"] == ""


def add_enforcement_case(case_id, closed_days_ago, violations=1, status="Closed"):
    final = None if closed_days_ago is None else datetime.now() - timedelta(days=closed_days_ago)
    db.session.add(CodeCase(case_id=case_id, case_type="CODE ENFORCEMENT", case_status=status, final_date=final))
    for n in range(violations):
        db.session.add(CodeViolation(code_violation_id="old-%s-%d" % (case_id, n), code_case_id=case_id))


def test_violations_of_long_closed_cases_are_kept(city, database):
    add_enforcement_case("long-closed", 400)
    add_enforcement_case("long-closed-none-stored", 400, violations=0)
    add_enforcement_case("just-closed", 10)
    add_enforcement_case("open", None, status="Open")
    db.session.add(DataLoad(dataset="code_violations", loaded_at=datetime.now() - timedelta(days=2), row_count=3))
    db.session.commit()
    pull.populate_violations()
    assert sorted(city.violations_fetched) == ["just-closed", "long-closed-none-stored", "open"]
    assert {v.code_violation_id for v in db.session.query(CodeViolation).all()} == {
        "old-long-closed-0", "new-just-closed", "new-long-closed-none-stored", "new-open"}
    assert db.session.query(DataLoad).order_by(DataLoad.id.desc()).first().row_count == 4


def test_violations_of_active_cases_with_an_old_closed_date_are_fetched(city, database):
    # The city leaves the old closed date on a case that became active again (CODE26-286470).
    for status in ["In Prosecution", "In Violation", "In Collections", "Open", None]:
        add_enforcement_case(str(status), 400, status=status)
    for status in pull.FINISHED_STATUSES:
        add_enforcement_case(status, 400, status=status)
    db.session.add(DataLoad(dataset="code_violations", loaded_at=datetime.now() - timedelta(days=2), row_count=8))
    db.session.commit()
    pull.populate_violations()
    assert sorted(city.violations_fetched) == ["In Collections", "In Prosecution", "In Violation", "None", "Open"]


def test_a_case_that_just_ended_with_an_old_closed_date_is_fetched_once_more(city, database, monkeypatch):
    add_enforcement_case("case", 400, status="In Prosecution")
    db.session.add(DataLoad(dataset="code_violations", loaded_at=datetime.now() - timedelta(days=2), row_count=1))
    db.session.commit()
    monkeypatch.setattr(pull, "build_full_code_case_results", lambda: [permit("case", 400, case_type="CODE ENFORCEMENT")])
    assert pull.main() == 0
    assert city.violations_fetched == ["case"]
    assert pull.main() == 0
    assert city.violations_fetched == ["case"]
    assert db.session.query(CodeViolation).one().code_violation_id == "new-case"


def test_violations_are_all_fetched_when_the_last_load_was_long_ago(city, database):
    # Closed 200 days ago but last loaded 150 days ago: too soon after closing to rely on.
    add_enforcement_case("closed", 200)
    db.session.commit()
    assert pull.settled_violations_cutoff() is None
    db.session.add(DataLoad(dataset="code_violations", loaded_at=datetime.now() - timedelta(days=150), row_count=1))
    db.session.commit()
    pull.populate_violations()
    assert city.violations_fetched == ["closed"]


def test_losing_a_tenth_of_the_units_stops_the_load(monkeypatch):
    def permit(case_id, units):
        return {"case_id": case_id, "case_type": "ROP", "case_status": "Closed", "case_number": case_id, "parcel_id": case_id,
                "apply_date": None, "final_date": datetime.now().strftime("%Y-%m-%dT05:00:00"), "address_line_1": case_id + " ELM ST",
                "address_line_2": "", "number_of_residential_units_in_building": units, "number_of_units_to_receive_rops": units,
                "units_to_receive_an_rop": "", "issue_rops": True}
    rows = [permit("a", 9), permit("b", 1)]
    with app.app_context():
        monkeypatch.setattr(pull.utils, "permit_cases_query", lambda: type("Q", (), {
            "all": lambda self: [pull.SimpleNamespace(**dict(r, final_date=datetime.now(), apply_date=None)) for r in rows]})())
        pull.check_units(rows[:1])
        with pytest.raises(pull.PullError):
            pull.check_units(rows[1:])
