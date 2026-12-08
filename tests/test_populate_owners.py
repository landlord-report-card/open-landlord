"""populate_owners.py keeps landlord IDs, property IDs and eviction links stable.

    LANDLORD_DATABASE_URI=sqlite:// python -m pytest tests
"""
import argparse
import csv
import os
import sys
from datetime import datetime, timedelta

import pytest

os.environ.setdefault("LANDLORD_DATABASE_URI", "sqlite://")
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


def test_name_key_and_loose_key():
    assert po.name_key("Redway Properties, LLC") == po.name_key("REDWAY PROPERTIES LLC")
    assert po.loose_key("Mellex and Associates Llc") == po.loose_key("Mellex & Associates, Inc.")


FIELDS = ["PRINT_KEY", "PARCEL_ADDR", "LOC_ST_NBR", "LOC_ZIP", "PRIMARY_OWNER", "MAIL_ADDR", "MAIL_CITY",
          "MAIL_STATE", "MAIL_ZIP", "PROP_CLASS", "LATITUDE", "LONGITUDE"]


@pytest.fixture
def setup(tmp_path):
    flask_app = app_module.app
    with flask_app.app_context():
        if "staging_landlord" not in db.metadata.tables:
            db.Table("staging_landlord", db.metadata, db.Column("group_id", db.String(50), primary_key=True))
        db.create_all()
        db.session.add_all([
            Landlord(name="Giacomo Giglio", group_id="g-giglio"),
            Alias(name="Giacomo Giglio", group_id="g-giglio"),
            Alias(name="Old Owner LLC", group_id="g-old"),
            Landlord(name="Old Owner LLC", group_id="g-old"),
            Property(id=7, parcel_id="74.11-2-6", address="15 WOOD TER, Albany, NY, 12208", group_id="g-giglio"),
            Property(id=8, parcel_id="1.1-1-1", address="1 GONE ST, Albany, NY, 12208", group_id="g-old"),
            Property(id=9, parcel_id="2.2-2-2", address="2 MAIN ST, Albany, NY, 12208", group_id="g-old"),
            Eviction(caseid="c1", case_date=datetime.now() - timedelta(days=10), matched_name="Old Owner LLC"),
            Eviction(caseid="c2", case_date=datetime.now() - timedelta(days=10), matched_name="New Buyer LLC"),
        ])
        db.session.commit()
        parcels = tmp_path / "parcels.csv"
        with open(parcels, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            w.writerow({"PRINT_KEY": "74.11-2-6", "PARCEL_ADDR": "15 Wood Ter", "LOC_ST_NBR": "15",
                        "LOC_ZIP": "12208", "PRIMARY_OWNER": "Giglio, Giacomo", "MAIL_ADDR": "15 Wood Ter",
                        "MAIL_CITY": "Albany", "PROP_CLASS": "210", "LATITUDE": "42.1", "LONGITUDE": "-73.1"})
            w.writerow({"PRINT_KEY": "2.2-2-2", "PARCEL_ADDR": "2 Main St", "LOC_ST_NBR": "2",
                        "LOC_ZIP": "12208", "PRIMARY_OWNER": "New Buyer, LLC", "MAIL_ADDR": "9 Elm St",
                        "MAIL_CITY": "Troy", "PROP_CLASS": "220", "LATITUDE": "42.2", "LONGITUDE": "-73.2"})
        args = argparse.Namespace(parcels=str(parcels), groupings="", geocoding="", unlinked="",
                                  report_dir=str(tmp_path / "report"), keep_retired=False, force=True)
        yield args
        db.session.remove()
        db.drop_all()


def test_refresh_keeps_ids_and_links(setup):
    with app_module.app.app_context():
        # Only 2 of 3 parcels remain, which trips the 90% check.
        failures = po.refresh(setup)
        assert any("fewer than 90%" in f for f in failures)
        db.session.commit()

        giglio = Property.query.filter_by(parcel_id="74.11-2-6").one()
        assert giglio.id == 7 and giglio.group_id == "g-giglio"
        assert giglio.current_use == "1 Family Res" and giglio.owner_occupied == "Yes"

        bought = Property.query.filter_by(parcel_id="2.2-2-2").one()
        assert bought.id == 9
        new_alias = Alias.query.filter_by(name="New Buyer, LLC").one()
        assert bought.group_id == new_alias.group_id
        assert Landlord.query.filter_by(group_id=new_alias.group_id).count() == 1

        assert Property.query.filter_by(parcel_id="1.1-1-1").count() == 0
        # Old owner keeps its landlord row and alias, so its past case still links.
        assert Landlord.query.filter_by(group_id="g-old").count() == 1
        assert Alias.query.filter_by(name="Old Owner LLC").count() == 1
        assert DataLoad.query.filter_by(dataset="owners").one().row_count == 2


def test_dry_run_changes_nothing(setup):
    with app_module.app.app_context():
        po.refresh(setup)
        db.session.rollback()
        assert Property.query.count() == 3
        assert Alias.query.count() == 2
