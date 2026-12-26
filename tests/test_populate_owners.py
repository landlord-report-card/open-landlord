"""populate_owners.py keeps landlord IDs, property IDs and eviction links stable.

    LANDLORD_DATABASE_URI=sqlite:// python -m pytest tests
"""
import argparse
import csv
import io
import os
import sys
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta

import pytest

# Always a throwaway in-memory database: these tests create and drop tables.
os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module  # noqa: E402
import populate_owners as po  # noqa: E402
from link_eviction_groups import plan_links  # noqa: E402
from models import db, Alias, CodeCase, Eviction, Landlord, Property, DataLoad  # noqa: E402


def test_display_name_flips_people_only():
    assert po.display_name("Giglio, Giacomo") == "Giacomo Giglio"
    assert po.display_name("Murillo-Suqui,  Henry J") == "Henry J Murillo-Suqui"
    assert po.display_name("Redway Properties, LLC") == "Redway Properties, LLC"
    assert po.display_name("CTHoffman, L.P.") == "CTHoffman, L.P."
    assert po.display_name("128 Lark St, LLC") == "128 Lark St, LLC"
    assert po.display_name("Smith, Jr") == "Smith, Jr"


def test_keys():
    assert po.name_key("Redway Properties, LLC") == po.name_key("REDWAY PROPERTIES LLC")
    assert po.loose_key("Mellex and Associates Llc") == po.loose_key("Mellex & Associates, Inc.")
    assert po.word_set_key("Lubin James") == po.word_set_key("James Lubin")


def test_reads_tolemi_export(tmp_path):
    path = tmp_path / "export.csv"
    path.write_text('Filters:\n\n\n\n"Parcel ID","Address","Zip Code","Property Type","Current Use","Owner_1",'
                    '"OwnAddr_1"\n="76.24-7-50","99 CHESTNUT ST - 99 Chestnut St, Albany, NY, 12210","12210",'
                    '"Structure","1 Family Res","Darren Samson","99 Chestnut St, Albany, NY 12210"\n')
    rows, kind = po.read_rows(str(path))
    assert kind == "tolemi"
    parcel = po.normalize(rows[0], kind)
    assert parcel["parcel_id"] == "76.24-7-50"
    assert parcel["street"] == "99 CHESTNUT ST"
    assert parcel["house_number"] == "99"
    assert parcel["owner"] == "Darren Samson"
    assert po.owner_occupied(parcel) == "Yes"


def test_keeps_the_unit_number_and_matches_on_the_first_half():
    row = {"Parcel ID": "76.24-1-5", "Address": "399 STATE ST - 399 State St - Unit 605, Albany, NY, 12210"}
    parcel = po.normalize(row, "tolemi")
    assert parcel["street"] == "399 STATE ST"
    assert parcel["full_street"] == "399 STATE ST - 399 State St - Unit 605"
    assert po.normalize({"PRINT_KEY": "1", "PARCEL_ADDR": "5 Elm St"}, "nys")["full_street"] == "5 ELM ST"


FIELDS = ["Parcel ID", "Address", "Zip Code", "Property Type", "Current Use", "Owner_1", "OwnAddr_1"]


def tolemi_row(parcel_id, street, use, owner, mail="9 Elm St, Troy, NY 12180"):
    return {"Parcel ID": '="%s"' % parcel_id, "Address": "%s - %s, Albany, NY, 12208" % (street, street.title()),
            "Zip Code": "12208", "Property Type": "Structure", "Current Use": use, "Owner_1": owner,
            "OwnAddr_1": mail}


@pytest.fixture
def setup(tmp_path):
    flask_app = app_module.app
    with flask_app.app_context():
        if "staging_landlord" not in db.metadata.tables:
            db.Table("staging_landlord", db.metadata, db.Column("group_id", db.String(50), primary_key=True))
        db.create_all()
        recent = datetime.now() - timedelta(days=10)
        db.session.add_all([
            Landlord(name="Giacomo Giglio", group_id="g-giglio"),
            Alias(name="Giacomo Giglio", group_id="g-giglio"),
            Alias(name="Old Owner LLC", group_id="g-old"),
            Landlord(name="Old Owner LLC", group_id="g-old"),
            Property(id=7, parcel_id="74.11-2-6", address="15 WOOD TER, Albany, NY, 12208", group_id="g-giglio"),
            Property(id=8, parcel_id="1.1-1-1", address="1 GONE ST, Albany, NY, 12208", group_id="g-old"),
            Property(id=9, parcel_id="2.2-2-2", address="2 MAIN ST, Albany, NY, 12208", group_id="g-old"),
            Property(id=10, parcel_id="3.3-3-3", address="3 LOT ST, Albany, NY, 12208", group_id="g-old"),
            Eviction(caseid="c1", case_date=recent, matched_name="Old Owner LLC", group_id="g-old"),
            Eviction(caseid="c2", case_date=recent, matched_name="New Buyer LLC"),
            Eviction(caseid="c3", case_date=recent, matched_name="Lin, Li"),
        ])
        db.session.commit()
        parcels = tmp_path / "parcels.csv"
        with open(parcels, "w", newline="") as f:
            f.write("Filters:\n\n\n\n")
            w = csv.DictWriter(f, fieldnames=FIELDS, quoting=csv.QUOTE_ALL)
            w.writeheader()
            w.writerow(tolemi_row("74.11-2-6", "15 WOOD TER", "1 Family Res", "Giacomo Giglio",
                                  "15 Wood Ter, Albany, NY 12208"))
            w.writerow(tolemi_row("2.2-2-2", "2 MAIN ST", "2 Family Res", "New Buyer, LLC"))
            w.writerow(tolemi_row("3.3-3-3", "3 LOT ST", "Res vac land", "Someone Else"))
        former = tmp_path / "nys.csv"
        with open(former, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["PRINT_KEY", "PRIMARY_OWNER", "LATITUDE", "LONGITUDE"])
            w.writeheader()
            w.writerow({"PRINT_KEY": "74.11-2-6", "PRIMARY_OWNER": "Giglio, Giacomo",
                        "LATITUDE": "42.1", "LONGITUDE": "-73.1"})
            w.writerow({"PRINT_KEY": "9.9-9-9", "PRIMARY_OWNER": "Lin, Li", "LATITUDE": "42.2", "LONGITUDE": "-73.2"})
        args = argparse.Namespace(parcels=str(parcels), groupings="", splits="", geocoding="", apply=True, coords=str(former),
                                  former_owners=str(former), unlinked="", report_dir=str(tmp_path / "report"),
                                  all_uses=False, keep_rop_parcels=False, force=True)
        yield args
        db.session.remove()
        db.drop_all()


def test_refresh_keeps_ids_and_links(setup):
    with app_module.app.app_context():
        # Only 2 of 4 parcels remain, which trips the 90% check.
        failures = po.refresh(setup)
        assert any("fewer than 90%" in f for f in failures)
        db.session.commit()

        giglio = Property.query.filter_by(parcel_id="74.11-2-6").one()
        assert giglio.id == 7 and giglio.group_id == "g-giglio"
        assert giglio.current_use == "1 Family Res" and giglio.owner_occupied == "Yes"
        assert giglio.latitude == pytest.approx(42.1)
        assert giglio.address == "15 WOOD TER - 15 Wood Ter, Albany, NY, 12208"

        bought = Property.query.filter_by(parcel_id="2.2-2-2").one()
        assert bought.id == 9
        new_alias = Alias.query.filter_by(name="New Buyer, LLC").one()
        assert bought.group_id == new_alias.group_id
        assert Landlord.query.filter_by(group_id=new_alias.group_id).count() == 1
        # The court spelling "New Buyer LLC" has the same key, so the case links now.
        assert Alias.query.filter_by(name="New Buyer LLC").one().group_id == new_alias.group_id

        # Gone from the file, and vacant land: both removed.
        assert Property.query.filter_by(parcel_id="1.1-1-1").count() == 0
        assert Property.query.filter_by(parcel_id="3.3-3-3").count() == 0
        # Old owner keeps its landlord row and alias, so its past case still links.
        assert Landlord.query.filter_by(group_id="g-old").count() == 1
        assert Alias.query.filter_by(name="Old Owner LLC").count() == 1

        # Former owner from the state roll: alias only, plus the court's "Lin, Li" spelling,
        # and a landlord row so the linked case shows.
        li = Alias.query.filter_by(name="Li Lin").one()
        assert Alias.query.filter_by(name="Lin, Li").one().group_id == li.group_id
        assert Landlord.query.filter_by(group_id=li.group_id).count() == 1
        assert Property.query.filter_by(group_id=li.group_id).count() == 0
        # Same person as an existing alias in another order is not added again.
        assert Alias.query.filter_by(name="Giglio, Giacomo").count() == 0

        # The refresh leaves eviction.group_id alone; the link script then links all three.
        assert Eviction.query.filter(Eviction.group_id.isnot(None)).count() == 1
        updates, stats = plan_links(po.eviction_cases(), db.session.query(Alias.name, Alias.group_id).all())
        assert stats["linked"] == 3 and stats["moved"] == 0
        assert set(updates.values()) == {new_alias.group_id, li.group_id}
        assert DataLoad.query.filter_by(dataset="owners").one().row_count == 2


def test_dry_run_changes_nothing(setup):
    setup.apply = False
    with app_module.app.app_context():
        po.refresh(setup)
        db.session.rollback()
        assert Property.query.count() == 4
        assert Alias.query.count() == 2
        assert Landlord.query.count() == 2
        assert DataLoad.query.count() == 0


def test_second_run_changes_nothing(setup):
    with app_module.app.app_context():
        po.refresh(setup)
        db.session.commit()
        counts = (Property.query.count(), Alias.query.count(), Landlord.query.count())
        po.refresh(setup)
        db.session.commit()
        assert (Property.query.count(), Alias.query.count(), Landlord.query.count()) == counts
        summary = open(os.path.join(setup.report_dir, "impact-summary.txt")).read()
        assert "0 of them with changed values, 0 added, 0 removed" in summary
        assert "Parcels whose owner group changed: 0" in summary


##########################################
# Names stay separate unless there is a solid tie
##########################################

def write_rows(path, fields, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(fields)
        w.writerows(rows)
    return str(path)


GROUPING_FIELDS = ["name", "group_count", "property_count", "group_id", "property_address", "parcel_id"]
SPLIT_FIELDS = ["old_group_id", "new_group_id", "name", "key", "landlord_name"]


def grouping_file(path, rows):
    return write_rows(path, GROUPING_FIELDS, [[name, 1, 1, group, "", ""] for name, group in rows])


def parcel_file(setup, owners):
    """Replace the city file: {parcel_id: owner}."""
    write_rows(setup.parcels, FIELDS, [
        list(tolemi_row(parcel_id, "%d MAIN ST" % (n + 1), "2 Family Res", owner).values())
        for n, (parcel_id, owner) in enumerate(owners.items())])


def run(setup):
    """Refresh, commit, and return (failures, review rows)."""
    failures = po.refresh(setup)
    db.session.commit()
    with open(os.path.join(setup.report_dir, "review-other.csv")) as f:
        return failures, list(csv.DictReader(f))


def group_of(parcel_id):
    return Property.query.filter_by(parcel_id=parcel_id).one().group_id


def test_grouping_file_refused(tmp_path):
    original = grouping_file(tmp_path / po.ORIGINAL_GROUPINGS, [("A LLC", "g1")])
    with pytest.raises(ValueError, match="original 2023"):
        po.read_groupings(original)
    two = grouping_file(tmp_path / "two.csv", [("A LLC", "g1"), ("A, L.L.C.", "g2")])
    with pytest.raises(ValueError, match="more than one group"):
        po.read_groupings(two)
    good = grouping_file(tmp_path / "good.csv", [("A LLC", "g1"), ("A, L.L.C.", "g1"), ("B LLC", "g1")])
    assert po.read_groupings(good) == {"ALLC": "g1", "BLLC": "g1"}
    assert po.read_groupings("") == {}


def test_new_name_joins_only_by_key(setup, tmp_path):
    setup.groupings = grouping_file(tmp_path / "g.csv", [("Elm Homes LLC", "g-elm"), ("Elm Homes Two LLC", "g-elm")])
    parcel_file(setup, {"2.2-2-2": "OLD OWNER, LLC", "4.4-4-4": "ELM HOMES, LLC", "5.5-5-5": "Elm Homes Inc",
                        "6.6-6-6": "Old Owner Holdings LLC"})
    with app_module.app.app_context():
        run(setup)
        assert group_of("2.2-2-2") == "g-old"   # same key as a site alias
        assert group_of("4.4-4-4") == "g-elm"   # same key as a name in the grouping file
        others = {group_of("5.5-5-5"), group_of("6.6-6-6")}
        assert len(others) == 2 and not others & {"g-old", "g-elm", "g-giglio"}


def test_split_group_stays_split(setup, tmp_path):
    # Ann Roe and Bob Poe shared a 2023 group; a person separated them into g-ann and g-bob.
    setup.groupings = grouping_file(tmp_path / "g.csv", [("Ann Roe", "g-ann"), ("Bob Poe", "g-bob"), ("Poe, Bob", "g-bob")])
    setup.splits = write_rows(tmp_path / "group-splits.csv", SPLIT_FIELDS, [
        ["g-2023", "g-ann", "Ann Roe", "ANNROE", "Ann Roe"], ["g-2023", "g-bob", "Bob Poe", "BOBPOE", "Bob Poe"]])
    parcel_file(setup, {"2.2-2-2": "ANN ROE", "4.4-4-4": "BOB POE", "5.5-5-5": "Ann Roe"})
    with app_module.app.app_context():
        db.session.add_all([Alias(name="Ann Roe", group_id="g-ann"), Landlord(name="Ann Roe", group_id="g-ann")])
        db.session.commit()
        for _ in range(2):
            failures, _ = run(setup)
            assert not any("Separated names" in f for f in failures)
            assert group_of("2.2-2-2") == group_of("5.5-5-5") == "g-ann"
            assert group_of("4.4-4-4") == "g-bob"


def test_rejoined_split_fails(setup, tmp_path):
    # The database still has both names in the 2023 group, as if the split was never applied.
    setup.splits = write_rows(tmp_path / "group-splits.csv", SPLIT_FIELDS, [
        ["g-2023", "g-ann", "Ann Roe", "ANNROE", "Ann Roe"], ["g-2023", "g-bob", "Bob Poe", "BOBPOE", "Bob Poe"]])
    with app_module.app.app_context():
        db.session.add_all([Alias(name="Ann Roe", group_id="g-2023"), Alias(name="BOB POE", group_id="g-2023")])
        db.session.commit()
        failures = po.refresh(setup)
        db.session.rollback()
        assert any("Separated names" in f and "Ann Roe" in f for f in failures)


def test_key_in_two_groups_goes_to_review(setup):
    parcel_file(setup, {"2.2-2-2": "Twin LLC", "4.4-4-4": "TWIN, LLC", "5.5-5-5": "TWIN LLC"})
    with app_module.app.app_context():
        db.session.add_all([Alias(name="Twin LLC", group_id=po.sha256(b"twinllc").hexdigest()),
                            Alias(name="Twin, L.L.C", group_id="g-twin2")])
        db.session.commit()
        first = po.sha256(b"twinllc").hexdigest()
        _, review = run(setup)
        assert group_of("2.2-2-2") == first      # spelled exactly like that alias
        own = [group_of("4.4-4-4"), group_of("5.5-5-5")]
        assert not set(own) & {first, "g-twin2"}  # not picked, even where the name's hash is the first group
        assert Landlord.query.filter(Landlord.group_id.in_(own)).count() == len(set(own))
        kinds = {r["name"]: r["type"] for r in review}
        assert "own group" in kinds["TWIN, LLC"] and "own group" in kinds["TWIN LLC"]
        assert "exactly" in kinds["Twin LLC"]
        run(setup)
        assert [group_of("4.4-4-4"), group_of("5.5-5-5")] == own  # stable on a rerun


def test_site_wins_when_the_file_disagrees(setup, tmp_path):
    setup.groupings = grouping_file(tmp_path / "g.csv", [("Old Owner LLC", "g-file")])
    parcel_file(setup, {"2.2-2-2": "Old Owner, LLC"})
    with app_module.app.app_context():
        failures, review = run(setup)
        assert group_of("2.2-2-2") == "g-old"
        assert not any("more than one group" in f for f in failures)
        assert ["site's group" in r["type"] for r in review if r["name"] == "Old Owner, LLC"] == [True]


def test_two_site_spellings_of_a_person(setup):
    # "First Last" and "Last, First" are two landlords on the site: the city's own spelling decides.
    parcel_file(setup, {"2.2-2-2": "ROE, ANN B.", "4.4-4-4": "ANN B. ROE"})
    with app_module.app.app_context():
        db.session.add_all([Alias(name="Ann B Roe", group_id="g-first"), Alias(name="Roe, Ann B", group_id="g-last")])
        db.session.commit()
        failures, _ = run(setup)
        assert (group_of("2.2-2-2"), group_of("4.4-4-4")) == ("g-last", "g-first")
        assert not any("more than one group" in f for f in failures)


def test_name_newly_in_two_groups_fails(setup, monkeypatch):
    parcel_file(setup, {"2.2-2-2": "OLD OWNER, LLC"})
    monkeypatch.setattr(po.Owners, "groups_for", lambda self, *keys: {"a", "b"})  # force a separate group
    with app_module.app.app_context():
        failures = po.refresh(setup)
        db.session.rollback()
        assert any("newly be in more than one group" in f and "OLDOWNERLLC" in f for f in failures)


def test_case_lost_at_next_load_fails(setup, monkeypatch):
    # "OLD OWNER LLC." links by key today. A second group with that key would drop it at the next load.
    parcel_file(setup, {"2.2-2-2": "Old Owner, LLC"})
    lost = "1 eviction cases would stop linking at the next eviction load"
    with app_module.app.app_context():
        db.session.add(Eviction(caseid="c9", case_date=datetime.now(), matched_name="OLD OWNER LLC.", group_id="g-old"))
        db.session.commit()
        assert not any(lost in f for f in po.refresh(setup))
        db.session.rollback()
        monkeypatch.setattr(po.Owners, "groups_for", lambda self, *keys: {"a", "b"})  # force a second group
        assert any(lost in f for f in po.refresh(setup))
        db.session.rollback()


def test_keep_rop_parcels(setup):
    write_rows(setup.parcels, FIELDS, [
        list(tolemi_row("2.2-2-2", "2 MAIN ST", "Office bldg.", "Old Owner LLC").values()),
        list(tolemi_row("3.3-3-3", "3 LOT ST", "Office bldg.", "Old Owner LLC").values()),
        list(tolemi_row("4.4-4-4", "4 LOT ST", "Office bldg.", "Old Owner LLC").values())])
    setup.keep_rop_parcels = True
    with app_module.app.app_context():
        for n, (parcel, days) in enumerate([("2.2-2-2", 30), ("3.3-3-3", 1500)]):
            db.session.add(CodeCase(case_id=str(n), parcel_id=parcel, case_type="ROP", case_status="Closed",
                                    final_date=datetime.now() - timedelta(days=days), issue_rops=True,
                                    number_of_units_to_receive_rops=12))
        db.session.commit()
        run(setup)
        assert {p.parcel_id for p in Property.query.all()} == {"2.2-2-2", "3.3-3-3"}
        summary = open(os.path.join(setup.report_dir, "impact-summary.txt")).read()
        assert "kept for an ROP case: 2 (1 with a current permit, 12 permitted units)" in summary


def test_newest_city_export(tmp_path):
    for name in ("tolemi-city-2026-12-08.csv", "tolemi-city-2027-01-02.csv", "tolemi-city-old.csv"):
        (tmp_path / name).write_text("")
    newest = po.newest_city_export(str(tmp_path / "tolemi-city-*.csv"))
    assert os.path.basename(newest) == "tolemi-city-2027-01-02.csv"
    assert po.export_age(newest, date(2027, 1, 5)) == 3
    assert po.newest_city_export(str(tmp_path / "none-*.csv")) is None


def test_missing_file_stops(monkeypatch, tmp_path):
    parcels = tmp_path / "p.csv"
    parcels.write_text("")
    monkeypatch.setattr(sys, "argv", ["populate_owners.py", "--city", str(parcels), "--groupings", "nope.csv"])
    out = io.StringIO()
    with redirect_stdout(out):
        assert po.main() == 1
    assert "nope.csv not found" in out.getvalue()
