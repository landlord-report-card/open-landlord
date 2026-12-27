"""Missing and moved pages, search, homeowner pages, the page cache, and the jobs' safety checks.

    LANDLORD_DATABASE_URI=sqlite:// python -m pytest tests
"""
import logging
import os
import sys
from datetime import datetime

import pytest
from sqlalchemy.exc import OperationalError

os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"  # never a real database; see conftest.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module  # noqa: E402
import constants  # noqa: E402
import job_errors  # noqa: E402
import move_landlord  # noqa: E402
import utils  # noqa: E402
from models import db, Alias, CodeCase, Eviction, Landlord, Property, save_redirects  # noqa: E402
from test_grades_crash import RECENT, add_eviction, client, grades, top  # noqa: E402,F401


def get(client, path):
	return client.get(path, base_url="https://localhost")


@pytest.fixture
def html(tmp_path, monkeypatch):
	(tmp_path / "index.html").write_text("<html></html>")
	monkeypatch.setattr(app_module.app, "static_folder", str(tmp_path))


def add_homeowner(name="DOE JANE"):
	db.session.add(Landlord(name=name, group_id="home", address="1 PRIVATE ST"))
	db.session.add(Alias(name=name, group_id="home"))
	db.session.add(Property(parcel_id="ph", address="1 HOME ST", group_id="home"))
	db.session.commit()


def test_missing_pages_are_404(client, html):
	for path in ("/landlord/nobody", "/property/999", "/property/abc", "/nothing", "/api/landlords/nobody",
	             "/api/landlords/nobody/grades", "/api/properties/999", "/api/properties/abc"):
		assert get(client, path).status_code == 404, path
	for path in ("/about", "/privacy", "/landlord/g1", "/property/1"):
		assert get(client, path).status_code == 200, path


def test_joined_landlord_forwards(client, html):
	with db.engine.begin() as conn:
		save_redirects(conn, {"old": "middle"})
		save_redirects(conn, {"middle": "g1"})
	response = get(client, "/landlord/old")
	assert (response.status_code, response.headers["Location"]) == (301, "/landlord/g1")
	assert get(client, "/api/landlords/old/grades").get_json()["moved_to"] == "g1"


def test_redirects_never_loop(client, html):
	with db.engine.begin() as conn:
		save_redirects(conn, {"a": "b"})
		save_redirects(conn, {"b": "a"})
	assert get(client, "/landlord/a").status_code == 404


def test_search_counts_every_match_once(client):
	db.session.add(Alias(name="OWNER 1 LLC", group_id="g1"))  # two matching names, still one result
	db.session.commit()
	response = get(client, "/api/search?query=owner&max_results=2")
	assert (len(response.get_json()), response.headers["X-Total-Count"]) == (2, "3")
	assert len(get(client, "/api/search?query=owner&max_results=junk").get_json()) == 3
	assert get(client, "/api/search?query=%25").get_json() == []
	assert get(client, "/api/search?query=").get_json() == []


def test_search_puts_the_typed_address_first(client):
	db.session.add(Landlord(name="STATE STREET LLC", group_id="big"))
	db.session.add(Alias(name="441 STATE ST, LLC", group_id="big"))
	for number, address in (("100", "100 CHESTNUT ST"), ("441", "441 N STATE ST"), ("441", "441 STATE ST"), ("5", "5 ELM ST")):
		db.session.add(Property(parcel_id=address, house_number=number, address=address, group_id="big"))
	db.session.commit()

	def found(query):
		return [row["address"] for row in get(client, "/api/search?query=" + query).get_json()]
	assert found("441 State St") == ["441 STATE ST", "441 N STATE ST", "100 CHESTNUT ST", "5 ELM ST"]
	assert found("441 state st&max_results=1") == ["441 STATE ST"]
	assert found("state") == ["100 CHESTNUT ST", "441 N STATE ST", "441 STATE ST", "5 ELM ST"]


def test_homeowner_page_hides_the_mailing_address(client, html):
	add_homeowner()
	for path in ("/api/landlords/home", "/api/landlords/home/grades"):
		row = get(client, path).get_json()
		assert row["is_private_owner"] and row["address"] is None
	assert "home" not in {r["group_id"] for r in top(client)["landlords"]}
	assert get(client, "/landlord/home").headers["X-Robots-Tag"] == "noindex"


@pytest.mark.parametrize("why", ["company", "old permit", "eviction", "unsafe"])
def test_anyone_who_may_rent_out_is_a_landlord(client, why):
	add_homeowner("HOME LLC" if why == "company" else "DOE JANE")
	if why == "eviction":
		db.session.add(Eviction(caseid="h", case_date=RECENT, matched_name="DOE JANE", group_id="home"))
	if why in ("old permit", "unsafe"):
		db.session.add(CodeCase(case_id="h", parcel_id="ph", apply_date=RECENT if why == "unsafe" else datetime(2012, 1, 1),
		                        case_type=constants.UNSAFE_UNFIT_TYPE if why == "unsafe" else constants.ROP_TYPE, case_status="Closed"))
	db.session.commit()
	assert not get(client, "/api/landlords/home").get_json()["is_private_owner"]


def test_cache_keeps_results_until_they_are_old(monkeypatch):
	monkeypatch.setattr(constants, "CACHE_SECONDS", 60)
	monkeypatch.setattr(utils, "_cache", {})
	clock = [100.0]
	monkeypatch.setattr(utils.time, "monotonic", lambda: clock[0])
	calls = []
	for now in (100.0, 159.0, 160.0):
		clock[0] = now
		utils.cached("x", lambda: calls.append(now))
	assert calls == [100.0, 160.0]


def test_database_errors_are_not_spelled_out(caplog):
	def fail():
		raise OperationalError("INSERT", {"petitioner": "SECRET"}, Exception("server db.example.com user bob"))
	with caplog.at_level(logging.ERROR):
		assert job_errors.run(fail) == 1
	assert "OperationalError" in caplog.text
	assert "SECRET" not in caplog.text and "example.com" not in caplog.text


@pytest.fixture
def joined(client):
	"""Owner 3 was wrongly joined into owner 1."""
	Alias.query.filter_by(group_id="g3").update({"group_id": "g1"})
	Property.query.filter_by(group_id="g3").update({"group_id": "g1"})
	Landlord.query.filter_by(group_id="g3").delete()
	db.session.add(Eviction(caseid="m", case_date=RECENT, matched_name="Owner 3", group_id="g1"))
	db.session.commit()


def groups(model, column):
	db.session.expire_all()
	return dict(db.session.query(column, model.group_id).all())


def test_move_undoes_a_wrong_join(joined):
	args = ["--name", "Owner 3", "--parcel", "p3", "--to", "new"]
	assert move_landlord.main(args) == 0
	assert groups(Property, Property.parcel_id)["p3"] == "g1"  # only a preview
	assert move_landlord.main(args + ["--apply"]) == 0
	new = groups(Alias, Alias.name)["OWNER 3"]
	assert new not in ("g1", "g2")
	assert groups(Property, Property.parcel_id) == {"p1": "g1", "p2": "g2", "p3": new}
	assert groups(Eviction, Eviction.caseid) == {"m": new}
	assert Landlord.query.filter_by(group_id=new).one().name == "OWNER 3"


@pytest.mark.parametrize("args", [
	["--name", "NOBODY", "--to", "new"], ["--parcel", "p3", "--to", "new"], ["--name", "OWNER 3", "--to", "nowhere"],
	["--name", "OWNER 3", "--name", "OWNER 2", "--to", "new"], ["--name", "OWNER 2", "--to", "g1"],
	["--name", "OWNER 3", "--to", "g1"],
])
def test_move_refuses_what_makes_no_sense(joined, args):
	before = groups(Alias, Alias.name)
	assert move_landlord.main(args + ["--apply"]) == 1
	assert groups(Alias, Alias.name) == before
