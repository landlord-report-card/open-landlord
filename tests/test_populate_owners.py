"""populate_owners.py keeps landlord IDs, property IDs and eviction links stable.

    LANDLORD_DATABASE_URI=sqlite:// python -m pytest tests
"""
import argparse
import csv
import os
import sys
from datetime import datetime, timedelta

import pytest

# Always a throwaway in-memory database: these tests create and drop tables.
os.environ["LANDLORD_DATABASE_URI"] = "sqlite://"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module  # noqa: E402
import populate_owners as po  # noqa: E402
from models import db, Alias, Eviction, Landlord, Property, DataLoad  # noqa: E402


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
            Eviction(caseid="c1", case_date=recent, matched_name="Old Owner LLC"),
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
        args = argparse.Namespace(parcels=str(parcels), groupings="", geocoding="", coords=str(former),
                                  former_owners=str(former), unlinked="", report_dir=str(tmp_path / "report"),
                                  all_uses=False, keep_rop_parcels=False, strict_groupings=False, force=True)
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

        linked = db.session.query(Eviction).join(Alias, Alias.name == Eviction.matched_name).count()
        assert linked == 3
        assert DataLoad.query.filter_by(dataset="owners").one().row_count == 2


def test_dry_run_changes_nothing(setup):
    with app_module.app.app_context():
        po.refresh(setup)
        db.session.rollback()
        assert Property.query.count() == 4
        assert Alias.query.count() == 2
        assert Landlord.query.count() == 2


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
