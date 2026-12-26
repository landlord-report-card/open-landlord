"""Rental unit counts: the counting rules, and the pages that show them.

The rules are plain functions. The page tests run against an in-memory SQLite database.
Addresses and permit texts are public city records. No names of people.
"""
import os
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"  # never a real database; see conftest.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module  # noqa: E402
import constants  # noqa: E402
import rental_units  # noqa: E402
import utils  # noqa: E402
from models import db, Alias, CodeCase, Eviction, Landlord, Property  # noqa: E402

TODAY = date(2026, 12, 11)


def permit(final="2026-06-01", units=None, building=None, text=None, issued=True, address="1 MAIN ST",
           status="Closed", applied=None, number="RCODE", parcel="p1"):
    final_date = datetime.fromisoformat(final) if final else None
    return SimpleNamespace(
        case_id=number, case_number=number, case_type="ROP", case_status=status, final_date=final_date,
        apply_date=datetime.fromisoformat(applied) if applied else final_date, address_line_1=address,
        parcel_id=parcel, issue_rops=issued, number_of_residential_units_in_building=building,
        number_of_units_to_receive_rops=units, units_to_receive_an_rop=text)


def count(*cases):
    return rental_units.parcel_units(cases, TODAY)


@pytest.mark.parametrize("text, expected", [
    ("APT 1 & APT 2", 2),
    ("FLOOR 1 & FLOOR 2", 2),
    ("1ST FLOOR, 2ND FLOOR.", 2),
    ("First Fl.     Second Fl.", 2),
    ("1st & 2nd Fls", 2),
    ("BSMT, APT 1, APT 2.", 3),
    ("Basement, First Floor & Second Floor", 3),
    ("BSMT, 1ST/2ND FLOOR", 2),
    ("1 UNIT- APT 5", 1),
    ("5 Units-- Apts. 1, 2, 3, 4, 5", 5),
    ("UNIT 1 UNIT 2", 2),
    ("UNIT 1 (LEFT), UNIT 2 (RIGHT)", 2),
    ("GROUND FLOOR(#3), FIRST FLOOR(#1), SECOND FLOOR(#2).", 3),
    ("1ST FL. FRONT, 1ST FL. REAR, 2ND FL. FRONT, 2ND FL. REAR.", 4),
    ("APTS 1F, 1R, 2, 3F, 3R, 4F, 4R, 5F", 8),
    ("APT 1-12", 12),
    ("Units 102-133,200-233,300-333", 100),
    ("1-1, 1-2, 1-3, 1-4; 2-1, 2-2, 2-3, 2-4", 8),
    ("28A&B, 30A,B,C", 5),
    ("ONE FAMILY HOME", 1),
    ("392 SECOND ST. ALBANY, NY 12206 (SINGLE FAMILY). ", 1),
    ("622 PARK AVE  (1 UNIT)", 1),
    ("165 WINTHROP AVE- 1 UNIT 167 WINTHROP AVE- 1 UNIT", 2),
    ("11 Oneida Ter- APT 1, APT 2 13 Oneida Ter- APT 1, APT 2", 4),
    ("1ST FLOOR- 2 UNITS 2ND FLOOR- 6 UNITS 3RD FLOOR- 4 UNITS BSMT FLOOR- 1 UNIT", 13),
    ("(273) RESIDENTIAL UNITS", 273),
])
def test_reads_unit_lists(text, expected):
    assert rental_units.read_unit_list(text).count == expected


@pytest.mark.parametrize("text", [
    None, "", "  ", "VOID", "EXPIRED", "New ROP Scheduled for March 2025", "3", "UNIT 1- FFF UNIT 2- SFF",
    "93: 1, 2, 3, 4. 95: 1, 2, 3, 4, 5.", "5 & 7 Beverly--One Family Each.", "TOWNHOUSE, BASEMENT.",
    "1st floor 1101-4178",
])
def test_does_not_guess_unreadable_text(text):
    assert rental_units.read_unit_list(text).count is None


def test_city_number_is_used_when_present():
    result = count(permit(units=3, building=4, text="APT 1, APT 2"))
    assert (result.units, result.source, result.at_least) == (3, "city", False)


@pytest.mark.parametrize("blank", [None, 0])
def test_blank_number_counts_the_list_capped_at_the_building(blank):
    assert count(permit(units=blank, building=2, text="APT 1, APT 2")).source == "unit list"
    assert count(permit(units=blank, building=2, text="APT 1, APT 2, APT 3")).units == 2
    # A building size that is blank or 99 ("99 or more") is no cap.
    assert count(permit(units=blank, building=None, text="APT 1, APT 2, APT 3")).units == 3
    assert count(permit(units=blank, building=99, text="APTS 1-120")).units == 120


def test_unreadable_is_unclear_not_the_building_size():
    result = count(permit(units=None, building=4, text="see file"))
    assert (result.units, result.source) == (None, "unclear")
    assert len(result.unclear_permits) == 1


def test_99_means_99_or_more():
    result = count(permit(units=99, building=99))
    assert (result.units, result.at_least) == (99, True)
    assert count(permit(units=100)).at_least is False


def test_only_valid_current_permits_count():
    # 278 Morton Ave: a voided permit closed after the issued one.
    issued = permit("2025-08-01", units=2, number="RCODE25-276386")
    voided = permit("2025-12-18", units=2, text="VOID", issued=None, number="RCODE23-224838")
    result = count(issued, voided)
    assert result.units == 2
    assert [c.case_number for c, _, _ in result.permits] == ["RCODE25-276386"]
    for case in [permit(units=2, issued=False), permit("2023-12-11", units=2),
                 permit(units=2, status="In Compliance"), permit(units=2, status="Open")]:
        assert count(case).source == "no valid permit"
    assert count(permit("2024-12-11", units=2)).units == 2


def test_an_expired_permit_holds_for_a_year():
    assert count(permit("2024-12-11", units=2)).expired_on is None
    first, last = count(permit("2024-12-10", units=2)), count(permit("2023-12-12", units=2))
    assert (first.units, first.expired_on, last.units) == (2, date(2026, 12, 10), 2)
    # Any current permit replaces the expired ones, even one whose count can't be read.
    assert count(permit("2024-06-01", units=9), permit("2025-06-01", units=2)).units == 2
    # A permit the city never issued doesn't come back.
    assert count(permit("2024-06-01", units=2, issued=False)).units is None


def test_no_grace_after_no_longer_rental():
    left = permit("2025-06-01", units=2, status="No Longer Rental")
    assert not count(permit("2024-06-01", units=2), left).units


def test_closed_permit_with_a_blank_issue_field_is_valid():
    # 849 New Scotland Ave
    assert count(permit(units=4, building=4, issued=None, text="UNIT 1, UNIT 2, UNIT 3, UNIT 4.")).units == 4
    assert count(permit(final=None, applied="2026-06-01", units=4, issued=None, status="Open")).units is None
    # Nothing at all in the unit fields: they were never fetched.
    assert count(permit(issued=None)).source == "no valid permit"


@pytest.mark.parametrize("note", [
    "VOID", "*VIOD*", "VIOED OLD", "Voided", "[INFORMATION NEEDED] void duplicate", "ROP is expired", "NOT VALID",
    "this ROP is invalid", "Closed due to inactivity", "To old", "OWNER OCCUPIED", "owner lives", "Registered Vacant",
])
def test_blank_issue_field_with_a_note_saying_it_does_not_count(note):
    assert count(permit(units=2, issued=None, text=note)).source == "no valid permit"


def test_permit_marked_issued_goes_ahead_of_a_blank_one():
    # 75 Ten Broeck St: a 2020 case closed after the issued permit.
    cases = [permit("2025-12-06", units=3, building=4, issued=None, text="APTS 1, 2, 3", number="RCODE20-39677"),
             permit("2025-11-20", units=4, building=4, text="APTS 1, 2, 3, 4", number="RCODE25-280011")]
    assert [(c.case_number, units) for c, units, _ in count(*cases).permits] == [("RCODE25-280011", 4)]


def test_renewal_replaces_the_older_permit():
    # 191 N Pearl St
    result = count(permit("2025-06-10", units=18, building=18, text="Apts. 101--106, 201--206, 301--306."),
                   permit("2026-06-15", units=18, building=18, text="101-106, 201-206, 301-306"))
    assert result.units == 18
    # The same two units named another way.
    assert count(permit("2025-01-01", units=2, building=2, text="1st floor, 2nd floor"),
                 permit("2026-01-01", units=2, building=2, text="Apt. A, Apt. B")).units == 2


def test_permits_for_other_units_of_a_building_add_up(monkeypatch):
    # 101 S Pearl St: one permit per floor or wing. "E76J" is the city's typo.
    cases = [permit("2026-08-06", units=195, building=240, text="Apts. E1A--E1H, E1K--E1N, E76J--E6N"),
             permit("2026-10-01", units=16, building=347, text="W6A, W6B, W6C"),
             permit("2026-11-05", units=15, building=347, text="W5A, W5B, W5C")]
    assert count(*cases).units == 226
    monkeypatch.setattr(constants, "ADD_PERMITS_FOR_OTHER_UNITS", False)
    assert count(*cases).units == 15


def test_added_permits_never_pass_the_building_size():
    assert count(permit("2025-01-01", units=2, building=2, text="1ST FLOOR, 2ND FLOOR"),
                 permit("2026-01-01", units=1, building=3, text="BASEMENT")).units == 3
    assert count(permit("2025-01-01", units=3, building=3, text="APT 1, APT 2, APT 3"),
                 permit("2026-01-01", units=2, building=3, text="GARDEN, 1ST FLOOR")).units == 3


def test_no_unit_names_means_the_latest_permit_stands():
    assert count(permit("2025-01-01", units=2, building=9, text=None),
                 permit("2026-01-01", units=3, building=9, text="APT 1, 2, 3")).units == 3


def test_separate_buildings_on_one_parcel_add_up():
    # 135, 137 and 139 Madison Ave
    result = count(permit(units=3, building=3, address="137 MADISON AVE"),
                   permit(units=3, building=3, address="137 MADISON AVE aka 135 MADISON AVE"),
                   permit(units=3, building=3, address="137 MADISON AVE aka 139 MADISON AVE"))
    assert result.units == 9


def test_one_large_building_under_two_addresses_counts_once():
    # 19 and 21 Erie Blvd
    assert count(permit("2025-09-11", units=273, building=273, address="19 ERIE BLVD"),
                 permit("2026-07-20", units=273, building=273, address="21 ERIE BLVD")).units == 273


def test_building_address():
    key = rental_units.building_address
    assert key("192 S ALLEN ST  (AKA 190 )") == key("192 S ALLEN ST aka 190 S Allen St") == "190 S ALLEN"
    assert key("425 N PEARL ST   AKA 413 N Pearl St.") == key("425 N PEARL ST aka 413 N PEARL")
    assert key("365-375 HACKETT BLVD") == key("365-375 Hackett Blvd.")
    assert key("6 WEIS RD aka 4, 10, 16, 20, 24 WEIS RD") == key("6 WEIS RD")
    assert key(None) == ""


def test_no_longer_rental_is_zero_only_when_it_is_the_latest_case():
    issued = permit("2025-06-01", units=2, applied="2025-05-01")
    left = permit("2026-06-01", status="No Longer Rental", issued=None, applied="2026-05-01")
    assert (count(issued, left).units, count(issued, left).source) == (0, "no longer rental")
    back = permit("2026-11-13", units=1, applied="2026-07-27")
    assert count(left, back).units == 1


# --- Pages -----------------------------------------------------------------------------

NOW = datetime.now()


@pytest.fixture
def client():
    flask_app = app_module.app
    flask_app.config["TESTING"] = True
    with flask_app.app_context():
        if "staging_landlord" not in db.metadata.tables:
            db.Table("staging_landlord", db.metadata, db.Column("group_id", db.String(50), primary_key=True))
        db.create_all()
        for n in (1, 2):
            db.session.add(Landlord(name=f"OWNER {n}", group_id=f"g{n}"))
            db.session.add(Alias(name=f"OWNER {n}", group_id=f"g{n}"))
            db.session.add(Property(id=n, parcel_id=f"p{n}", address=f"{n} MAIN ST", group_id=f"g{n}"))
        db.session.commit()
        yield flask_app.test_client()
        db.session.remove()
        db.drop_all()


def add_case(number, days_ago, parcel="p1", status="Closed", issued=True, **fields):
    db.session.add(CodeCase(
        case_id=number, case_number=number, case_type="ROP", case_status=status, parcel_id=parcel,
        apply_date=NOW - timedelta(days=days_ago + 5), final_date=NOW - timedelta(days=days_ago),
        address_line_1="1 MAIN ST", issue_rops=issued, **fields))
    db.session.commit()


def get(client, path):
    response = client.get(path, base_url="https://localhost")
    assert response.status_code == 200, response.data
    return response.get_json()


def test_property_page_shows_the_issued_permit_not_the_voided_one(client):
    add_case("issued", 200, number_of_units_to_receive_rops=2)
    add_case("voided", 10, issued=None, units_to_receive_an_rop="VOID")
    body = get(client, "/api/properties/1")
    assert body["rop_case_number"] == "issued"
    assert (body["has_rop"], body["expired_rop"], body["unit_count"]) == (True, False, 2)
    assert body["unit_count_source"] == "city"


def test_property_page_with_only_a_voided_permit(client):
    add_case("voided", 10, issued=None, number_of_units_to_receive_rops=2, units_to_receive_an_rop="VOID")
    body = get(client, "/api/properties/1")
    assert (body["has_rop"], body["expired_rop"], body["unit_count"], body["rop_case_id"]) == (False, False, 0, None)
    assert body["rop_expired_on"] is None


def test_property_page_expired_permit(client):
    add_case("old", 900, issued=None)
    body = get(client, "/api/properties/1")
    assert (body["has_rop"], body["expired_rop"], body["rop_case_number"]) == (False, True, "old")
    assert body["rop_expired_on"] == (date.today() - timedelta(days=170)).isoformat()


def test_property_page_valid_permit_with_a_blank_issue_field(client):
    add_case("older", 900)
    add_case("blank", 10, issued=None, number_of_units_to_receive_rops=2)
    body = get(client, "/api/properties/1")
    assert (body["has_rop"], body["rop_case_number"], body["unit_count"]) == (True, "blank", 2)


def test_property_page_unclear_count(client):
    add_case("unclear", 10, units_to_receive_an_rop="see file")
    body = get(client, "/api/properties/1")
    assert (body["has_rop"], body["unit_count"], body["unit_count_source"]) == (True, None, "unclear")


def test_property_page_no_longer_rental(client):
    add_case("issued", 200, number_of_units_to_receive_rops=2)
    add_case("left", 10, status="No Longer Rental", issued=None)
    body = get(client, "/api/properties/1")
    assert (body["has_rop"], body["unit_count"]) == (False, 0)
    assert get(client, "/api/landlords/g1/grades")["unit_count"] is None


def test_landlord_units_and_flags(client, everyone_listed):
    db.session.add(Property(id=3, parcel_id="p3", address="3 MAIN ST", group_id="g1"))
    db.session.add(Property(id=4, parcel_id="p4", address="4 MAIN ST", group_id="g1"))
    add_case("a", 10, number_of_units_to_receive_rops=99)
    add_case("b", 10, parcel="p3", units_to_receive_an_rop="APT 1 & APT 2")
    add_case("c", 10, parcel="p4", units_to_receive_an_rop="see file")
    body = get(client, "/api/landlords/g1/grades")
    assert (body["unit_count"], body["unit_count_at_least"], body["unit_count_unclear_properties"]) == (101, True, 1)
    rows = {row["group_id"]: row for row in get(client, "/api/landlords/top/")["landlords"]}
    assert (rows["g1"]["unit_count"], rows["g2"]["unit_count"]) == (101, None)


def evict(group, count):
    for n in range(count):
        db.session.add(Eviction(caseid=f"{group}-{n}", case_date=NOW - timedelta(days=30), group_id=group))


def test_average_covers_the_landlords_with_permitted_units(client):
    add_case("elsewhere", 10, parcel="unknown", number_of_units_to_receive_rops=4)
    add_case("here", 10, number_of_units_to_receive_rops=4)
    evict("g1", 1)
    evict("g2", 50)  # no permitted units
    evict(None, 5)   # not linked to a landlord
    db.session.commit()
    stats = utils.get_city_average_stats()
    assert stats["mean_evictions_per_unit"] == 1 / 4
    assert stats["std_dev_evictions"] is None  # only one graded landlord has evictions


def test_no_permitted_units_means_no_grade(client):
    add_case("here", 10, number_of_units_to_receive_rops=4)
    evict("g2", 4)
    db.session.commit()
    body = get(client, "/api/landlords/g2/grades")
    assert body["evictions_count"] == 4
    for field in ("unit_count", "grade", "color", "evictions_per_unit", "evictions_grade", "code_violations_grade"):
        assert body[field] is None, field
    assert get(client, "/api/landlords/g1/grades")["grade"] == "A"
    for direction in ("asc", "desc"):  # no grade sorts last either way
        rows = get(client, f"/api/landlords/top/?sortBy=grade&sortDirection={direction}")["landlords"]
        assert [r["grade"] for r in rows] == ["A", None]


def test_a_unit_count_from_any_source_brings_the_grade_back(client, monkeypatch):
    evict("g2", 4)
    db.session.commit()
    units = utils.UnitsByOwner({"g2": {**utils.NO_UNITS, "units": 100}})
    monkeypatch.setattr(utils, "get_units_by_group", lambda: units)
    assert get(client, "/api/landlords/g2/grades")["grade"] is not None
    assert utils.get_city_average_stats()["mean_evictions_per_unit"] == 4 / 100


def test_a_count_from_other_sources_replaces_the_permits(client, monkeypatch):
    add_case("here", 10, number_of_units_to_receive_rops=4)
    evict("g1", 4)
    db.session.commit()
    monkeypatch.setattr(constants, "UNITS_FROM_OTHER_SOURCES", {
        "g1": {"units": 100, "source": "federal records"}, "not on the site": {"units": 900, "source": "x"}})
    body = get(client, "/api/landlords/g1/grades")
    assert (body["unit_count"], body["unit_count_source"], body["evictions_per_unit"]) == (100, "federal records", 4 / 100)
    assert body["grade"] is not None
    assert get(client, "/api/landlords/g2/grades")["unit_count_source"] is None
    assert get(client, "/api/properties/1")["is_public_housing"] is False
    constants.UNITS_FROM_OTHER_SOURCES["g1"]["public_housing"] = True
    assert get(client, "/api/properties/1")["is_public_housing"] is True
    units = utils.get_units_by_group()
    assert "not on the site" not in units and units.city_total == 100  # the permit's 4 aren't added
    assert utils.get_city_average_stats()["mean_evictions_per_unit"] == 4 / 100


def test_every_count_from_other_sources_is_complete():
    for listed in constants.UNITS_FROM_OTHER_SOURCES.values():
        assert listed["units"] > 0 and isinstance(listed["checked"], date) and listed["source"]


def test_no_permitted_units_treatment_is_one_setting(client, monkeypatch):
    evict("g2", 4)
    db.session.commit()
    monkeypatch.setattr(constants, "UNITS_WHEN_NONE_PERMITTED", 2)
    body = get(client, "/api/landlords/g2/grades")
    assert body["evictions_per_unit"] == 2
    assert body["grade"] is not None


def test_a_persons_count_is_used_until_the_city_issues_a_newer_permit(monkeypatch):
    monkeypatch.setattr(constants, "UNIT_CORRECTIONS", {"p1": {"units": 223, "checked": date(2026, 11, 1)}})
    unreadable = permit(text="see list", final="2026-06-01")
    assert count(unreadable).units == 223
    assert count(unreadable).source == rental_units.SOURCE_CORRECTED
    assert count(permit(parcel="p2", text="see list")).units is None  # other parcels are untouched
    renewed = count(unreadable, permit(final="2026-12-01", units=220, text="see list"))
    assert (renewed.units, renewed.source) == (220, rental_units.SOURCE_CITY)
    # An open application is not a permit, and a parcel that left the program has no units.
    applied = permit(status="In Violation", final=None, applied="2026-12-01")
    assert count(unreadable, applied).units == 223
    assert count(unreadable, permit(status="No Longer Rental", final="2026-12-02")).units == 0


def test_every_unit_correction_has_a_count_and_a_date():
    for correction in constants.UNIT_CORRECTIONS.values():
        assert correction["units"] > 0 and isinstance(correction["checked"], date)


@pytest.mark.parametrize("text", ["ROP RESCINDED", "ROP IS BEING REVOKED DUE TO NO SPRINKLER"])
def test_an_issued_permit_the_city_took_back_does_not_count(text):
    assert count(permit(units=3, text=text)).units is None
    assert count(permit(units=3, text=text), permit(units=2, final="2026-01-01", text="APT 1, APT 2")).units == 2
