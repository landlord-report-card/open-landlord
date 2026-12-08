from flask import Flask, render_template, flash, request, redirect, send_from_directory, jsonify
from flask_marshmallow import Marshmallow
from flask_cors import CORS, cross_origin
from marshmallow import fields
from models import db, Landlord, Property, Alias, CodeCase, CodeViolation, Eviction, DataLoad
from sqlalchemy.exc import SQLAlchemyError
from constants import SEARCH_DEFAULT_MAX_RESULTS
from datetime import date, timedelta
from werkzeug.middleware.proxy_fix import ProxyFix
from datetime import date, timedelta
from sqlalchemy.sql import func
import os
import utils
import constants


app = Flask(__name__,static_folder='frontend/build',static_url_path='')
ma = Marshmallow(app)
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ['LANDLORD_DATABASE_URI']

# Fix for Github Actions
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    "pool_pre_ping": True,
    "pool_recycle": 300,
}

db.init_app(app)
CORS(app)


# Trust Heroku's proxy headers
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

@app.before_request
def force_https():
    if not app.debug and not request.host.startswith("localhost"):
        if request.headers.get('X-Forwarded-Proto', 'http') != 'https':
            return redirect(request.url.replace('http://', 'https://'), code=301)

# Schema API initializations 
class LandlordSchema(ma.SQLAlchemySchema):
    class Meta:
        model = Landlord
        include_fk = True
        include_relationships = True
        load_instance = True

    name = ma.auto_field()
    id = ma.auto_field()
    group_id = ma.auto_field()
    address = ma.auto_field()

class PropertySchema(ma.Schema):
    class Meta:
        fields = (
            "parcel_id", 
            "address", 
            "latitude", 
            "longitude",
            "id",
            "property_type",
            "owner_id",
            "group_id",
            "owner_occupied",
            "current_use",
        )


class AliasSchema(ma.Schema):
    class Meta:
        fields = ("name", "landlord_id")

class CodeCaseSchema(ma.Schema):
    class Meta:
        fields = (
            "parcel_id",
            "apply_date",
            "final_date",
            "case_id",
            "case_status",
            "case_number",
            "case_type",
            )

class CodeViolationSchema(ma.Schema):
    class Meta:
        fields = (
            "code_violation_id",
            "code_number",
            "code_description",
            "category_name",
            "status",
            "issue_date",
            "resolve_date",
            "case_number",
            "case_id",
        )

class EvictionSchema(ma.Schema):
    class Meta:
        fields = (
            "caseid",
            "case_date",
            "petitioner",
            "matched_name",
            )

LANDLORD_SCHEMA = LandlordSchema()
LANDLORDS_SCHEMA = LandlordSchema(many=True)
CODE_CASE_SCHEMA = CodeCaseSchema()
CODE_CASES_SCHEMA = CodeCaseSchema(many=True)
CODE_VIOLATION_SCHEMA = CodeViolationSchema()
CODE_VIOLATIONS_SCHEMA = CodeViolationSchema(many=True)
ALIAS_SCHEMA = AliasSchema()
ALIASES_SCHEMA = AliasSchema(many=True)
EVICTION_SCHEMA = EvictionSchema()
EVICTIONS_SCHEMA = EvictionSchema(many=True)
PROPERTY_SCHEMA = PropertySchema()
PROPERTIES_SCHEMA = PropertySchema(many=True)


@app.route('/')
def serve():
    return app.send_static_file('index.html')


@app.errorhandler(404)
def not_found(e):
    return app.send_static_file('index.html')

# API Definitions


@app.route('/api/landlords/top/', methods=['GET'])
@cross_origin()
def get_top_landlords():
    pageSize = int(request.args.get('pageSize')) if request.args.get('pageSize') else constants.DEFAULT_PAGE_SIZE
    pageNumber = int(request.args.get('pageNumber')) if request.args.get('pageNumber') else constants.DEFAULT_PAGE_NUMBER
    sortBy = request.args.get('sortBy').lower() if request.args.get('sortBy') else constants.DEFAULT_SORT_BY
    sortDirection = request.args.get('sortDirection') if request.args.get('sortDirection') else constants.DEFAULT_SORT_DIRECTION

    landlords_paginated = utils.get_ranked_landlords(sortBy, sortDirection, pageNumber, pageSize)

    return jsonify({"total_results": landlords_paginated.total, "landlords": landlords_paginated.items})


@app.route('/api/landlords/<group_id>', methods=['GET'])
@cross_origin()
def get_landlord(group_id):
    return LANDLORD_SCHEMA.jsonify(Landlord.query.filter_by(group_id=group_id).first())


@app.route('/api/landlords/', methods=['POST'])
@cross_origin()
def get_landlords_bulk():
    response_json = request.get_json()
    landlord_ids = response_json["ids"] if "ids" in response_json else []
    landlords = Landlord.query.filter(Landlord.group_id.in_(landlord_ids)).all()
    aliases = Alias.query.filter(Alias.group_id.in_(landlord_ids)).all()
    landlord_map = {}
    for landlord in landlords:
        landlord_map[landlord.group_id] = landlord.as_dict()
        alias_names = ', '.join([alias.name for alias in aliases if alias.group_id == landlord.group_id and alias.name != landlord.name])
        landlord_map[landlord.group_id]["aliases"] = alias_names

    return jsonify(landlord_map)


@app.route('/api/landlords/<group_id>/aliases', methods=['GET'])
@cross_origin()
def get_landlord_aliases(group_id):
    aliases = Alias.query.filter_by(group_id=group_id).all()
    return ALIASES_SCHEMA.jsonify(aliases)


@app.route('/api/properties/<id>/violations', methods=['GET'])
@cross_origin()
def get_property_violations(id):
    property_obj = Property.query.get(id)
    if not property_obj:
        return jsonify([])

    one_year_ago = date.today() - timedelta(days=365)

    # Join CodeViolation → CodeCase, filter by parcel_id and apply_date
    violations = db.session.query(
        CodeViolation,
        CodeCase.case_number,
        CodeCase.case_id,
        CodeCase.apply_date
    ).join(
        CodeCase, CodeCase.case_id == CodeViolation.code_case_id
    ).filter(
        CodeCase.parcel_id == property_obj.parcel_id,
        CodeCase.apply_date >= one_year_ago
    ).all()

    results = []
    for violation, case_number, case_id, apply_date in violations:
        v = violation.__dict__.copy()
        v.pop("_sa_instance_state", None)

        v["case_number"] = case_number
        v["case_id"] = case_id
        v["issue_date"] = apply_date  # Use apply_date as issued date

        results.append(v)

    return jsonify(results)


@app.route('/api/landlords/<group_id>/code_violations', methods=['GET'])
@cross_origin()
def get_landlord_code_violations(group_id):
    one_year_ago = date.today() - timedelta(days=365)

    # Query all properties for this landlord
    properties = Property.query.filter_by(group_id=group_id).all()
    parcel_ids = [p.parcel_id for p in properties]

    if not parcel_ids:
        return jsonify([])

    # Get CodeViolations joined with CodeCase, only past year
    violations = db.session.query(
        CodeViolation,
        CodeCase.case_number,
        CodeCase.case_id,
        CodeCase.apply_date
    ).join(
        CodeCase, CodeCase.case_id == CodeViolation.code_case_id
    ).filter(
        CodeCase.parcel_id.in_(parcel_ids),
        CodeCase.apply_date >= one_year_ago
    ).all()

    results = []
    for violation, case_number, case_id, apply_date in violations:
        v = violation.__dict__.copy()
        v.pop("_sa_instance_state", None)

        v["case_number"] = case_number
        v["case_id"] = case_id
        v["issue_date"] = apply_date

        results.append(v)

    return jsonify(results)


@app.route('/api/landlords/<group_id>/evictions', methods=['GET'])
@cross_origin()
def get_landlord_evictions(group_id):
    one_year_ago = date.today() - timedelta(days=365) 
    evictions = Eviction.query.join(Alias, Alias.name == Eviction.matched_name)\
        .filter(Eviction.case_date >= one_year_ago)\
        .filter_by(group_id=group_id)
    return EVICTIONS_SCHEMA.jsonify(evictions)


@app.route('/api/landlords/<group_id>/grades', methods=['GET'])
@cross_origin()
def get_landlord_grades(group_id):
    landlord = Landlord.query.filter_by(group_id=group_id).first().as_dict()
    city_stats = utils.get_city_average_stats()
    landlord_stats = utils.get_landlord_stats(group_id)

    grades = utils.add_grade_and_color(landlord_stats, city_stats)
    grades.update(landlord)
    grades.update(utils.calculate_landlord_score(grades))
    return jsonify(grades)


@app.route('/api/landlords/<group_id>/properties', methods=['GET'])
@cross_origin()
def get_landlord_properties(group_id):
    properties = Property.query.filter_by(group_id=group_id).all()
    return PROPERTIES_SCHEMA.jsonify(properties)


@app.route('/api/landlords/<group_id>/unsafe_unfit', methods=['GET'])
@cross_origin()
def get_landlord_unsafe_unfit_properties(group_id):
    one_year_ago = date.today() - timedelta(days=365) 
    properties = Property.query.filter(Property.group_id == group_id).join(CodeCase, Property.parcel_id==CodeCase.parcel_id) \
        .filter(CodeCase.case_type == constants.UNSAFE_UNFIT_TYPE) \
        .filter(CodeCase.apply_date >= one_year_ago) \
        .all()
    return PROPERTIES_SCHEMA.jsonify(properties)


@app.route('/api/status', methods=['GET'])
@cross_origin()
def get_data_status():
    """When each dataset was last loaded, from the data_load table.

    Used by the site footer and by the Apps Script watchdog that emails when data goes stale.
    """
    datasets = {}
    try:
        latest = db.session.query(DataLoad.dataset, func.max(DataLoad.loaded_at)) \
            .group_by(DataLoad.dataset).all()
        for dataset, loaded_at in latest:
            row = DataLoad.query.filter_by(dataset=dataset, loaded_at=loaded_at).first()
            datasets[dataset] = {
                "loaded_at": loaded_at.isoformat() + "Z",
                "row_count": row.row_count if row else None,
            }
    except SQLAlchemyError:
        db.session.rollback()  # no data_load table yet: report nothing rather than fail
    return jsonify({"datasets": datasets})


@app.route('/api/stats', methods=['GET'])
@cross_origin()
def get_city_stats():
    stats = utils.get_city_average_stats()
    return stats


@app.route('/api/search', methods=['GET'])
@cross_origin()
def get_search_results():
    max_results = request.args.get('max_results') if request.args.get('max_results') else SEARCH_DEFAULT_MAX_RESULTS
    search_string = request.args.get('query') if request.args.get('query') else ""
    return PROPERTIES_SCHEMA.jsonify(utils.perform_search(search_string, max_results).all())
    


@app.route('/api/properties/<id>', methods=['GET'])
@cross_origin()
def get_property(id):

    property_obj = Property.query.get(id).as_dict()

    two_years_ago = date.today() - timedelta(days=730)
    one_year_ago = date.today() - timedelta(days=365)

    # MOST RECENT ROP (valid OR expired)
    most_recent_rop = db.session.query(CodeCase).filter(
        CodeCase.parcel_id == property_obj["parcel_id"],
        CodeCase.case_type == constants.ROP_TYPE,
        CodeCase.case_status == "Closed"
    ).order_by(
        CodeCase.final_date.desc()
    ).first()

    # MOST RECENT VALID ROP
    recent_rop = db.session.query(CodeCase).filter(
        CodeCase.parcel_id == property_obj["parcel_id"],
        CodeCase.case_type == constants.ROP_TYPE,
        CodeCase.case_status == "Closed",
        CodeCase.final_date >= two_years_ago
    ).order_by(
        CodeCase.final_date.desc()
    ).first()

    print(recent_rop)

    # Active / Expired Logic
    property_obj["has_rop"] = recent_rop is not None

    property_obj["expired_rop"] = (
        most_recent_rop is not None and recent_rop is None
    )

    # Unit Count (VALID ROP ONLY)
    if recent_rop and recent_rop.number_of_units_to_receive_rops:
        property_obj["unit_count"] = int(recent_rop.number_of_units_to_receive_rops)
    else:
        property_obj["unit_count"] = 0

    # ROP Fields (MOST RECENT ROP)
    if most_recent_rop:
        property_obj["rop_case_id"] = most_recent_rop.case_id
        property_obj["rop_case_number"] = most_recent_rop.case_number
        property_obj["rop_issue_date"] = most_recent_rop.final_date
    else:
        property_obj["rop_case_id"] = None
        property_obj["rop_case_number"] = None
        property_obj["rop_issue_date"] = None

    # Unsafe / Unfit Case (unchanged)
    unsafe_unfit = CodeCase.query.filter(
        CodeCase.parcel_id == property_obj["parcel_id"],
        CodeCase.case_type == constants.UNSAFE_UNFIT_TYPE,
        CodeCase.apply_date >= one_year_ago
    ).first()

    if unsafe_unfit:
        property_obj["unsafe_unfit_case_number"] = unsafe_unfit.case_number
        property_obj["unsafe_unfit_case_id"] = unsafe_unfit.case_id
    else:
        property_obj["unsafe_unfit_case_number"] = None
        property_obj["unsafe_unfit_case_id"] = None

    return jsonify(property_obj)


if __name__ == '__main__':
    app.run(host='0.0.0.0')