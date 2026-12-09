"""The code case pull must fetch every case and never replace the tables with a short or failed pull.

Runs offline against a fake city API and an in-memory SQLite database:
    LANDLORD_DATABASE_URI=sqlite:// python -m pytest tests
"""
import importlib.util
import json
import os
import sys
from datetime import datetime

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

    def post(self, url, json=None, headers=None, timeout=None):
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
