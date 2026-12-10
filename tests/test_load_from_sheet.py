"""The scheduled eviction load and the /api/status endpoint.

Runs against a throwaway SQLite file, so no production data or Google access is needed:
    python -m pytest tests
"""
import os
import sys
import tempfile
from datetime import datetime

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"  # never a real database; see conftest.py

import load_evictions_from_sheet as loader  # noqa: E402

HEADER = ["Caseid", "Petitioner", "Date", "MatchedName"]


def rows(n, matched=True):
	return [HEADER] + [
		["LT-%06d-26" % i, "Redway Properties, LLC", "11/%d/2026" % (i % 28 + 1),
		 "Redway Properties LLC" if matched else ""]
		for i in range(n)
	]


def test_shape_accepts_the_four_columns():
	loader.check_shape(rows(3))


@pytest.mark.parametrize("header", [
	["Caseid", "Petitioner", "Defendant ", "Date"],
	["Caseid", "Petitioner", "Date", "MatchedName", "Defendant "],
	["Caseid", "Petitioner", "Date"],
])
def test_shape_refuses_other_columns(header):
	with pytest.raises(ValueError):
		loader.check_shape([header, ["LT-1", "A", "1/1/2026", ""]])


def test_shape_refuses_values_past_column_d():
	data = rows(2)
	data[1] = data[1] + ["a tenant name"]
	with pytest.raises(ValueError):
		loader.check_shape(data)


def test_shape_refuses_empty_tab():
	with pytest.raises(ValueError):
		loader.check_shape([])


def test_write_csv_pads_short_rows(tmp_path):
	path = tmp_path / "x.csv"
	loader.write_csv([HEADER, ["LT-1", "A", "1/1/2026"]], str(path))
	assert path.read_text().splitlines() == ["Caseid,Petitioner,Date,MatchedName", "LT-1,A,1/1/2026,"]


def test_easy_matches_lists_unmatched_names_with_one_alias():
	data = [HEADER,
			["1", "Redway Properties, LLC", "", ""],
			["2", "Redway Properties, LLC", "", ""],
			["3", "Redway Properties, LLC", "", "Redway Properties LLC"],
			["4", "Nobody LLC", "", ""]]
	assert loader.easy_matches(data, ["Redway Properties LLC", "Other"]) == [
		(2, "Redway Properties, LLC", "Redway Properties LLC")]


@pytest.fixture
def db_file(monkeypatch):
	"""A SQLite file shared by this process and the populate_evictions.py subprocess."""
	folder = tempfile.mkdtemp()
	uri = "sqlite:///" + os.path.join(folder, "test.db")
	monkeypatch.setenv("LANDLORD_DATABASE_URI", uri)
	monkeypatch.setenv("GOOGLE_SHEETS_SA_KEY", "{}")
	monkeypatch.setenv("EVICTIONS_SHEET_ID", "sheet")
	monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

	import app as app_module
	from sqlalchemy import create_engine
	from models import db, Alias, Eviction, DataLoad
	flask_app = app_module.app
	engines = db._app_engines[flask_app]  # Flask-SQLAlchemy 3.0: one engine per app and bind
	original = engines[None]
	engines[None] = create_engine(uri)
	with flask_app.app_context():
		if "staging_landlord" not in db.metadata.tables:
			db.Table("staging_landlord", db.metadata, db.Column("group_id", db.String(50), primary_key=True))
		db.create_all()
		db.session.add(Alias(name="Redway Properties LLC", group_id="g1"))
		for i in range(100):
			db.session.add(Eviction(caseid="OLD-%d" % i, petitioner="Redway Properties LLC",
									matched_name="Redway Properties LLC", case_date=datetime(2026, 1, 1)))
		db.session.commit()
		yield flask_app, db, Eviction, DataLoad
		db.session.remove()
	engines[None].dispose()
	engines[None] = original


def run_main(monkeypatch, data, *argv):
	monkeypatch.setattr(loader, "fetch_rows", lambda *a: data)
	monkeypatch.setattr(sys, "argv", ["load_evictions_from_sheet.py"] + list(argv))
	return loader.main()


def test_dry_run_changes_nothing(db_file, monkeypatch):
	app, db, Eviction, _ = db_file
	assert run_main(monkeypatch, rows(120), "--dry-run") == 0
	with app.app_context():
		assert db.session.query(Eviction).count() == 100
		assert not db.inspect(db.engine).has_table("eviction_previous")


def test_load_snapshots_then_replaces(db_file, monkeypatch):
	app, db, Eviction, DataLoad = db_file
	assert run_main(monkeypatch, rows(120)) == 0
	with app.app_context():
		db.session.remove()
		assert db.session.query(Eviction).count() == 120
		previous = db.session.execute(db.text("SELECT COUNT(*) FROM eviction_previous")).scalar()
		assert previous == 100
		load = db.session.query(DataLoad).one()
		assert load.source.endswith("public-export-sheet.csv") and load.row_count == 120


def test_short_file_is_refused(db_file, monkeypatch):
	app, db, Eviction, _ = db_file
	assert run_main(monkeypatch, rows(50)) == 1
	with app.app_context():
		db.session.remove()
		assert db.session.query(Eviction).count() == 100


def test_tenant_column_is_refused_before_the_database(db_file, monkeypatch):
	app, db, Eviction, _ = db_file
	bad = [["Caseid", "Petitioner", "Defendant ", "Date"], ["LT-1", "A", "someone", "1/1/2026"]]
	assert run_main(monkeypatch, bad) == 1
	with app.app_context():
		assert not db.inspect(db.engine).has_table("eviction_previous")


def test_status_reports_latest_load(db_file):
	app, db, _, DataLoad = db_file
	with app.app_context():
		db.session.add(DataLoad(dataset="evictions", loaded_at=datetime(2026, 12, 1), row_count=9))
		db.session.add(DataLoad(dataset="evictions", loaded_at=datetime(2026, 12, 8, 12), row_count=10))
		db.session.commit()
		body = app.test_client().get("/api/status", base_url="https://localhost").get_json()
	assert body == {"datasets": {"evictions": {"loaded_at": "2026-12-08T12:00:00Z", "row_count": 10}}}
