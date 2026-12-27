from flask import Flask, render_template, flash, request, redirect, send_from_directory, jsonify
from flask_marshmallow import Marshmallow
from flask_cors import CORS, cross_origin
from marshmallow import fields
from models import db, Landlord, Property, Alias, CodeCase, CodeViolation, DataLoad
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
    # The scheduled jobs' logs are public. A failed save must not print the row, which can name a tenant.
    "hide_parameters": True,
}
# Send changed rows to Postgres in batches, not one at a time. The option is psycopg2's, and SQLite (the tests) rejects it.
if app.config['SQLALCHEMY_DATABASE_URI'].startswith("postgresql"):
    app.config['SQLALCHEMY_ENGINE_OPTIONS']["executemany_mode"] = "values_plus_batch"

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

CODE_CASE_SCHEMA = CodeCaseSchema()
CODE_CASES_SCHEMA = CodeCaseSchema(many=True)
CODE_VIOLATION_SCHEMA = CodeViolationSchema()
CODE_VIOLATIONS_SCHEMA = CodeViolationSchema(many=True)
ALIAS_SCHEMA = AliasSchema()
ALIASES_SCHEMA = AliasSchema(many=True)
PROPERTY_SCHEMA = PropertySchema()
PROPERTIES_SCHEMA = PropertySchema(many=True)


@app.route('/')
def serve():
    return app.send_static_file('index.html')


# Pages the site draws in the browser from index.html, as in frontend/src/App.js.
BROWSER_PAGES = {"about", "faq", "top", "action", "privacy"}


@app.errorhandler(404)
def not_found(e):
    known = request.path.strip('/') in BROWSER_PAGES
    return app.send_static_file('index.html'), 200 if known else 404


def page(private):
    """The site's one HTML page. The header asks search engines not to list a private owner."""
    response = app.send_static_file('index.html')
    if private:
        response.headers['X-Robots-Tag'] = 'noindex'
    return response


@app.route('/landlord/<group_id>')
def landlord_page(group_id):
    landlord = Landlord.query.filter_by(group_id=group_id).first()
    if landlord:
        return page(utils.is_private_owner(group_id, landlord.name))
    moved_to = utils.find_redirect(group_id)
    if moved_to:
        return redirect('/landlord/' + moved_to, code=301)
    return page(True), 404


@app.route('/property/<int:id>')
def property_page(id):
    property_obj = db.session.get(Property, id)
    if not property_obj:
        return page(True), 404
    landlord = Landlord.query.filter_by(group_id=property_obj.group_id).first()
    return page(landlord is None or utils.is_private_owner(landlord.group_id, landlord.name))


# API Definitions


def not_found_json(moved_to=None):
    return jsonify({"error": "Not found", "moved_to": moved_to}), 404


def number_arg(name, default, most):
    """A whole number from the query string, kept between 1 and most."""
    try:
        return min(max(int(request.args.get(name) or default), 1), most)
    except ValueError:
        return default


@app.route('/api/landlords/top/', methods=['GET'])
@cross_origin()
def get_top_landlords():
    pageSize = number_arg('pageSize', constants.DEFAULT_PAGE_SIZE, constants.MAX_PAGE_SIZE)
    pageNumber = number_arg('pageNumber', constants.DEFAULT_PAGE_NUMBER, 10 ** 6)
    sortBy = request.args.get('sortBy').lower() if request.args.get('sortBy') else constants.DEFAULT_SORT_BY
    sortDirection = request.args.get('sortDirection') if request.args.get('sortDirection') else constants.DEFAULT_SORT_DIRECTION

    landlords_paginated = utils.get_ranked_landlords(sortBy, sortDirection, pageNumber, pageSize)

    return jsonify({"total_results": landlords_paginated.total, "landlords": landlords_paginated.items})


@app.route('/api/landlords/<group_id>', methods=['GET'])
@cross_origin()
def get_landlord(group_id):
    landlord = Landlord.query.filter_by(group_id=group_id).first()
    if not landlord:
        return not_found_json(utils.find_redirect(group_id))
    row = utils.public_landlord(landlord)
    return jsonify({key: row[key] for key in ("name", "id", "group_id", "address", "is_private_owner")})


@app.route('/api/landlords/', methods=['POST'])
@cross_origin()
def get_landlords_bulk():
    response_json = request.get_json()
    landlord_ids = list(dict.fromkeys(response_json.get("ids") or []))[:constants.SEARCH_DEFAULT_MAX_RESULTS]
    landlords = Landlord.query.filter(Landlord.group_id.in_(landlord_ids)).all()
    aliases = Alias.query.filter(Alias.group_id.in_(landlord_ids)).all()
    landlord_map = {}
    for landlord in landlords:
        landlord_map[landlord.group_id] = utils.public_landlord(landlord)
        alias_names = ', '.join([alias.name for alias in aliases if alias.group_id == landlord.group_id and alias.name != landlord.name])
        landlord_map[landlord.group_id]["aliases"] = alias_names

    return jsonify(landlord_map)


@app.route('/api/landlords/<group_id>/aliases', methods=['GET'])
@cross_origin()
def get_landlord_aliases(group_id):
    aliases = Alias.query.filter_by(group_id=group_id).all()
    return ALIASES_SCHEMA.jsonify(aliases)


def wants_older_cases():
    """?older=1 asks for the cases from before the past year instead of the past year's."""
    return request.args.get('older') == '1'


@app.route('/api/properties/<int:id>/violations', methods=['GET'])
@cross_origin()
def get_property_violations(id):
    property_obj = Property.query.get(id)
    if not property_obj:
        return jsonify([])

    return jsonify(utils.get_property_violations(property_obj, older=wants_older_cases()))


@app.route('/api/landlords/<group_id>/code_violations', methods=['GET'])
@cross_origin()
def get_landlord_code_violations(group_id):
    return jsonify(utils.get_landlord_violations(group_id, older=wants_older_cases()))


@app.route('/api/landlords/<group_id>/grades', methods=['GET'])
@cross_origin()
def get_landlord_grades(group_id):
    landlord = Landlord.query.filter_by(group_id=group_id).first()
    if not landlord:
        return not_found_json(utils.find_redirect(group_id))
    city = utils.get_city()
    landlord_stats = utils.get_landlord_stats(group_id, city["units"])

    grades = utils.add_grade_and_color(landlord_stats, city["stats"])
    grades.update(utils.public_landlord(landlord))
    grades.update(utils.calculate_landlord_score(grades))
    grades["has_ownership_history"] = utils.use_ownership_history()
    return jsonify(grades)


@app.route('/api/landlords/<group_id>/properties', methods=['GET'])
@cross_origin()
def get_landlord_properties(group_id):
    properties = Property.query.filter_by(group_id=group_id).all()
    return PROPERTIES_SCHEMA.jsonify(properties)


@app.route('/api/landlords/<group_id>/unsafe_unfit', methods=['GET'])
@cross_origin()
def get_landlord_unsafe_unfit_properties(group_id):
    return jsonify(utils.get_unsafe_unfit_cases(group_id))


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
    return jsonify(utils.get_city()["stats"])


@app.route('/api/search', methods=['GET'])
@cross_origin()
def get_search_results():
    max_results = number_arg('max_results', SEARCH_DEFAULT_MAX_RESULTS, SEARCH_DEFAULT_MAX_RESULTS)
    search_string = (request.args.get('query') or "").strip()
    if not search_string:
        return jsonify([])
    results, total = utils.perform_search(search_string, max_results)
    response = PROPERTIES_SCHEMA.jsonify(results)
    response.headers['X-Total-Count'] = str(total)
    return response


@app.route('/api/properties/<int:id>', methods=['GET'])
@cross_origin()
def get_property(id):

    property_obj = Property.query.get(id)
    if not property_obj:
        return not_found_json()
    property_obj = property_obj.as_dict()

    one_year_ago = date.today() - timedelta(days=365)

    property_obj.update(utils.get_property_permit_info(property_obj["parcel_id"]))
    property_obj["is_public_housing"] = bool(
        constants.UNITS_FROM_OTHER_SOURCES.get(property_obj["group_id"], {}).get("public_housing"))

    # Unsafe / Unfit Case
    unsafe_unfit = CodeCase.query.filter(
        CodeCase.parcel_id == property_obj["parcel_id"],
        CodeCase.case_type == constants.UNSAFE_UNFIT_TYPE,
        CodeCase.apply_date >= one_year_ago
    ).order_by(CodeCase.case_status == "Closed", CodeCase.apply_date.desc()).first()

    if unsafe_unfit:
        property_obj["unsafe_unfit_case_number"] = unsafe_unfit.case_number
        property_obj["unsafe_unfit_case_id"] = unsafe_unfit.case_id
        property_obj["unsafe_unfit_is_closed"] = unsafe_unfit.case_status == "Closed"
    else:
        property_obj["unsafe_unfit_case_number"] = None
        property_obj["unsafe_unfit_case_id"] = None

    property_obj["has_ownership_history"] = utils.use_ownership_history()
    return jsonify(property_obj)


if __name__ == '__main__':
    app.run(host='0.0.0.0')