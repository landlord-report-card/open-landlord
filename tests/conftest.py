"""Tests must never touch a real database.

This runs before any test module imports the app, and replaces whatever
LANDLORD_DATABASE_URI the shell has (for example production) with a throwaway
in-memory SQLite database. The check below stops the run if anything else slips through.
"""
import os

os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_cache(monkeypatch):
	import constants
	monkeypatch.setattr(constants, "CACHE_SECONDS", 0)


@pytest.fixture
def everyone_listed(monkeypatch):
	"""List owners on /top who show no sign of renting out, for tests about counts or sorting."""
	import utils
	monkeypatch.setattr(utils, "is_private_owner", lambda group_id, name: False)


@pytest.fixture(autouse=True)
def _only_sqlite():
	from app import app
	from models import db
	with app.app_context():
		url = str(db.engine.url)
	if not url.startswith("sqlite"):
		pytest.exit("Refusing to run tests against a non-SQLite database: %s" % url.split("@")[-1], returncode=2)
	yield
