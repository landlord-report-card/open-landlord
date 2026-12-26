from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy import case, inspect
from sqlalchemy.sql import func, select, text


db = SQLAlchemy()


class Alias(db.Model):
    __tablename__ = "alias"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    group_id = db.Column(db.String(256), unique=False, nullable=True)


class Eviction(db.Model):
    __tablename__ = "eviction"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    caseid = db.Column(db.String(256), unique=True, nullable=True)
    case_date = db.Column(db.DateTime())
    petitioner = db.Column(db.String(256), unique=False, nullable=True)
    matched_name = db.Column(db.String(256), unique=False, nullable=True)
    # The landlord group this case belongs to, set by populate_evictions.py when it loads.
    # Pages and grades join on this rather than on the spelling of matched_name, so a
    # case stays linked when an owner's spelling changes. Added by link_eviction_groups.py.
    group_id = db.Column(db.String(256), unique=False, nullable=True, index=True)


class CodeCase(db.Model):
    __tablename__ = "codecase"
    case_id = db.Column(db.String(80), primary_key=True)
    case_number = db.Column(db.String(256))
    case_type = db.Column(db.String(256))
    case_status = db.Column(db.String(256))
    apply_date = db.Column(db.DateTime())
    final_date = db.Column(db.DateTime())
    description = db.Column(db.Text)
    address_line_1 = db.Column(db.String(256))
    address_line_2 = db.Column(db.String(256))
    postal_code = db.Column(db.String(80))
    parcel_id = db.Column(db.String(80))
    number_of_residential_units_in_building = db.Column(db.Integer)
    number_of_units_to_receive_rops = db.Column(db.Integer)
    units_to_receive_an_rop = db.Column(db.String())
    issue_rops = db.Column(db.Boolean)

class Ownership(db.Model):
    """Who owned each parcel, and when. Loaded by populate_ownership.py.

    start_date is empty when the owner was there before the records begin. until_date is the day
    the next owner took over, and is empty for the current owner.
    """
    __tablename__ = "ownership"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    parcel_id = db.Column(db.String(80), nullable=False, index=True)
    owner_name = db.Column(db.String(256))
    # The landlord group, or "unlisted:" and the name for an owner who isn't on the site.
    owner_key = db.Column(db.String(256), nullable=False, index=True)
    start_date = db.Column(db.DateTime())
    until_date = db.Column(db.DateTime())
    # The range the change falls in when its exact date isn't known.
    start_earliest = db.Column(db.DateTime())
    start_latest = db.Column(db.DateTime())
    # The change to this owner may be the last owner under a new name. A person decides.
    possible_rename = db.Column(db.Boolean)


class LandlordRedirect(db.Model):
    """Where a landlord page went when its landlord was joined into another one."""
    __tablename__ = "landlord_redirect"
    old_group_id = db.Column(db.String(256), primary_key=True)
    new_group_id = db.Column(db.String(256), nullable=False)


def save_redirects(conn, moved_to):
    """Record {old group id: new group id} in the open transaction. A group that is used again loses its old entry."""
    LandlordRedirect.__table__.create(conn, checkfirst=True)
    for old, new in moved_to.items():
        conn.execute(text("DELETE FROM landlord_redirect WHERE old_group_id IN (:old, :new)"), {"old": old, "new": new})
        conn.execute(text("INSERT INTO landlord_redirect (old_group_id, new_group_id) VALUES (:old, :new)"), {"old": old, "new": new})


class CodeViolation(db.Model):
    __tablename__ = "codeviolation"
    code_violation_id  = db.Column(db.String(80), primary_key=True)
    code_case_id = db.Column(db.String(80))
    code_number = db.Column(db.String(80))
    code_description = db.Column(db.Text)
    code_text = db.Column(db.Text)
    corrective_action = db.Column(db.Text)
    category_name = db.Column(db.String(256))
    status = db.Column(db.String(80))
    priority = db.Column(db.String(80))
    issue_date = db.Column(db.DateTime())
    compliance_date = db.Column(db.DateTime())
    resolve_date = db.Column(db.DateTime())


class Landlord(db.Model):
    __tablename__ = "landlord"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    address = db.Column(db.String(250))
    location = db.Column(db.String(250))
    group_id = db.Column(db.String(256))

    def __repr__(self):
        return '<Landlord %r>' % self.name

    def as_dict(self):
       return {c.name: getattr(self, c.name) for c in self.__table__.columns}

class Property(db.Model):
    __tablename__ = "property"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    parcel_id = db.Column(db.String(250), nullable=False)
    address = db.Column(db.String(250), nullable=False)
    house_number = db.Column(db.Integer)
    street_name = db.Column(db.String(250))
    zip_code = db.Column(db.String(10))
    owner_occupied = db.Column(db.String(250))
    is_business = db.Column(db.String(250))
    public_owner = db.Column(db.String(250))
    business_entity_type = db.Column(db.String(250))
    current_use = db.Column(db.String(250))
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    group_id = db.Column(db.String(50), db.ForeignKey("staging_landlord.group_id"))


    def __repr__(self):
        return '<Property %r>' % self.address

    def as_dict(self):
       return {c.name: getattr(self, c.name) for c in self.__table__.columns}



class DataLoad(db.Model):
    """One row each time a dataset is loaded, so the site can show when data was last updated."""
    __tablename__ = "data_load"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    dataset = db.Column(db.String(80), nullable=False)
    loaded_at = db.Column(db.DateTime(), nullable=False)
    row_count = db.Column(db.Integer)
    source = db.Column(db.String(256))


def sync_data_load_id_sequence(session):
    """Move the data_load id counter past the highest id already in the table.

    On production the counter fell behind the rows already there, so a new
    load tried id 1 again and the whole load was rolled back (Pull Data,
    December 11, 2026). Postgres only: SQLite picks ids from the table itself.
    """
    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(text(
        "SELECT setval(pg_get_serial_sequence('data_load', 'id'), "
        "COALESCE((SELECT MAX(id) FROM data_load), 0) + 1, false)"
    ))
