import sys
import requests
import json
import time
import logging
from datetime import datetime, timedelta, timezone
from dateutil.relativedelta import relativedelta
from sqlalchemy.exc import SQLAlchemyError
from models import db, CodeCase, CodeViolation, DataLoad, sync_data_load_id_sequence
from app import app

REQUEST_BODY_FILE = './rop-request-formatted.json'
CODE_SEARCH_URL = 'https://albanyny-energovpub.tylerhost.net/apps/selfservice/api/energov/search/search'
CUSTOM_FIELDS_URL = 'https://albanyny-energovpub.tylerhost.net/apps/selfservice/api/energov/customfields/data/'
VIOLATIONS_URL = 'https://albanyny-energovpub.tylerhost.net/apps/selfservice/api/energov/entity/violations/search'
HISTORICAL_START_YEAR = 1900
HISTORICAL_END_YEAR = 2014
MAX_TRIES = 5
REQUEST_TIMEOUT = 120
# A new pull must hold at least this share of the rows already loaded, or nothing is replaced.
MIN_SHARE_OF_EXISTING = 0.95


class PullError(Exception):
	"""A pull that must not replace the tables."""

CODE_ENFORCEMENT_CODE_CASE_TYPE_ID = '48e1603a-4b28-40be-89bc-61793ed7241b'

CUSTOM_FIELDS_REQUEST_TEMPLATE = {"EntityId":"","ModuleId":3,"LayoutId":"13521345-000d-47f0-9a55-83489ead05d7","OnlineLayoutId":"cb89531e-b1fc-d4ca-c403-4b673d90ac57"}

VIOLATIONS_REQUEST_TEMPLATE = {"PageNumber":1,"PageSize":10000,"SortField":"","IsSortedInAscendingOrder":True,"ModuleId":3,"EntityId":""}

HEADERS = {
	"tenantId": "1",
	"tenantName": "AlbanyNY",
}

def get_custom_fields(rop_entity_id):
	request_body = CUSTOM_FIELDS_REQUEST_TEMPLATE
	request_body["EntityId"] = rop_entity_id
	for attempt in range(MAX_TRIES):
		r = requests.post(CUSTOM_FIELDS_URL, json=request_body, headers=HEADERS, timeout=REQUEST_TIMEOUT)
		if "Success" in r.json():
			break
		logging.error(f"Rental permit details for {rop_entity_id} failed (attempt {attempt + 1} of {MAX_TRIES}). Trying again.")
		time.sleep(2 * (attempt + 1))
	else:
		raise PullError(f"Rental permit details for {rop_entity_id} failed {MAX_TRIES} times.")

	results = r.json()
	# time.sleep(2)
	return results["Result"]["CustomGroups"][0]["CustomFields"]

def month_starts(first_year, last_month_start):
	"""Yield the first day of every month from January of first_year through last_month_start."""
	month = datetime(first_year, 1, 1)
	while month <= last_month_start:
		yield month
		month = month + relativedelta(months=1)


def as_api_time(day):
	# Midnight in Albany, written in UTC the way the city's site sends it.
	return day.strftime("%Y-%m-%dT05:00:00.000Z")


def get_code_case_results(from_datetime, to_datetime):
	"""All code cases opened in the window. Raises PullError rather than returning a partial list."""
	with open(REQUEST_BODY_FILE) as f:
		request_body = json.load(f)
	request_body["CodeCaseCriteria"]["OpenedDateFrom"] = from_datetime
	request_body["CodeCaseCriteria"]["OpenedDateTo"] = to_datetime
	page_size = request_body["CodeCaseCriteria"]["PageSize"]

	for attempt in range(MAX_TRIES):
		try:
			r = requests.post(CODE_SEARCH_URL, json=request_body, headers=HEADERS, timeout=REQUEST_TIMEOUT)
			body = r.json()
			if body.get("Success"):
				break
			logging.error(f"Search {from_datetime} to {to_datetime} failed: {str(body)[:300]}")
		except (requests.RequestException, ValueError) as e:
			logging.error(f"Search {from_datetime} to {to_datetime} failed: {e}")
		time.sleep(5 * (attempt + 1))
	else:
		raise PullError(f"Search {from_datetime} to {to_datetime} failed {MAX_TRIES} times.")

	results = body["Result"]["EntityResults"]
	# The search returns at most one page. A full page means cases were left out.
	if len(results) >= page_size:
		raise PullError(f"Search {from_datetime} to {to_datetime} hit the {page_size}-case page limit; "
		                "use a shorter window.")
	return results


def build_full_code_case_results():
	"""Every code case: one search up to 2014, then one search per month, so no search nears the page limit."""
	results = get_code_case_results(as_api_time(datetime(HISTORICAL_START_YEAR, 1, 1)),
	                                 as_api_time(datetime(HISTORICAL_END_YEAR + 1, 1, 1)))
	logging.error(f"Through {HISTORICAL_END_YEAR}: {len(results)} cases")

	this_month = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
	for month in month_starts(HISTORICAL_END_YEAR + 1, this_month):
		monthly = get_code_case_results(as_api_time(month), as_api_time(month + relativedelta(months=1)))
		results = results + monthly
		if month.month == 12 or month == this_month:
			logging.error(f"Through {month:%Y-%m}: {len(results)} cases")

	# Windows share their boundary instant, so a case can come back twice.
	unique = {}
	for code_case in results:
		unique[code_case["CaseId"]] = code_case
	logging.error(f"Fetched {len(results)} rows, {len(unique)} distinct cases")
	return list(unique.values())


def check_new_count(label, new_count, existing_count):
	"""Refuse to replace a table with far fewer rows than it already holds."""
	if new_count == 0:
		raise PullError(f"{label}: the new pull is empty.")
	if existing_count and new_count < MIN_SHARE_OF_EXISTING * existing_count:
		raise PullError(f"{label}: the new pull has {new_count} rows, fewer than "
		                f"{int(MIN_SHARE_OF_EXISTING * 100)}% of the {existing_count} already loaded.")
	logging.error(f"{label}: {existing_count} rows now, {new_count} in the new pull")


def record_load(dataset, row_count):
	"""Add a data_load row in the current transaction, so the site can show when this data was last updated."""
	DataLoad.__table__.create(db.engine, checkfirst=True)
	sync_data_load_id_sequence(db.session)
	db.session.add(DataLoad(dataset=dataset, loaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
	                        row_count=row_count, source="City of Albany code case search"))


def handle_custom_fields(code_case):
	custom_fields_to_return = {
		"number_of_residential_units_in_building": None,
		"number_of_units_to_receive_rops": None,
		"units_to_receive_an_rop": None,
		"issue_rops": None
	}

	if code_case["FinalDate"] is None or code_case["CaseType"] != "ROP":
		return custom_fields_to_return

	final_datetime = datetime.strptime(code_case["FinalDate"][:19], '%Y-%m-%dT%H:%M:%S')
	rop_validity = datetime.now() - relativedelta(years=2)

	if final_datetime > rop_validity:
		custom_fields_for_case = get_custom_fields(code_case["CaseId"])

		for field in custom_fields_for_case:
			if field["FieldName"] == "NumberofResidentialUnitsinbuilding":
				custom_fields_to_return["number_of_residential_units_in_building"] = field["Value"]
			elif field["FieldName"] == "NumberofUnitstoReceiveROPs":
				custom_fields_to_return["number_of_units_to_receive_rops"] = field["Value"]
			elif field["FieldName"] == "UnitstoReceiveanROP":
				custom_fields_to_return["units_to_receive_an_rop"] = field["Value"]
			elif field["FieldName"] == "ISSUEROPS":
				custom_fields_to_return["issue_rops"] = field["Value"]
	   
	return custom_fields_to_return


def populate_violations():
	with app.app_context():
		# Get all code cases of type code enforcement
		code_enforcement_cases = CodeCase.query.filter(CodeCase.case_type == 'CODE ENFORCEMENT')
		code_violations = []

		total = code_enforcement_cases.count()
		count = 0

		# for each, do a request and add an entry to code violations table
		for code_case in code_enforcement_cases:
			if count % 500 == 0:
				logging.error(f"Processing code case {count} of {total}...")
			count = count + 1
			request_body = VIOLATIONS_REQUEST_TEMPLATE
			request_body["EntityId"] = code_case.case_id
			r = requests.post(VIOLATIONS_URL, json=request_body, headers=HEADERS)
			results = r.json()
			if "Result" not in results:
				logging.error(f"No results found for {results}")
				continue

			if not results["Result"]:
				continue

			for violation in results["Result"]:
				violations_json = {
				    "code_violation_id": violation["EntityViolationId"],
				    "code_case_id": violation["EntityId"],
				    "code_number": violation["CodeNumber"],
				    "code_description": violation["CodeDescription"],
				    "code_text": violation["RevisionCodeText"],
				    "corrective_action": violation["CorrectiveAction"],
				    "category_name": violation["CategoryName"],
				    "status": violation["CodeStatus"],
				    "priority": violation["ViolationPriority"],
				    "issue_date": violation["CitationIssueDate"],
				    "compliance_date": violation["ComplianceDate"],
				    "resolve_date": violation["ResolveDate"],
				}
				code_violations.append(CodeViolation(**violations_json))

		check_new_count("Code violations", len(code_violations), db.session.query(CodeViolation).count())
		logging.error("Writing out code violations...")
		db.session.query(CodeViolation).delete()
		db.session.bulk_save_objects(code_violations)
		record_load("code_violations", len(code_violations))
		try:
			db.session.commit()
		except SQLAlchemyError as e:
		    logging.error(f"Error: {e}")
		    db.session.rollback() # Rollback the failed transaction
		    raise
		finally:
		    db.session.close()



def populate_code_cases():
	json_results = build_full_code_case_results()
	code_case_objects = []
	total = len(json_results)
	count = 0
	for code_case in json_results:
		if count % 500 == 0:
			logging.error(f"Processing code case {count} of {total}...")
		count = count + 1

		custom_fields = handle_custom_fields(code_case)
		
		address1 = "" if code_case["Address"] is None else code_case["Address"]["AddressLine1"]
		address2 = "" if code_case["Address"] is None else code_case["Address"]["AddressLine2"]
		postal_code = "" if code_case["Address"] is None else code_case["Address"]["PostalCode"]
		code_case_json = {
			"case_id": code_case["CaseId"],
			"case_number": code_case["CaseNumber"],
			"case_type": code_case["CaseType"],
			"case_status": code_case["CaseStatus"],
			"description": code_case["Description"],
			"apply_date": code_case["ApplyDate"],
			"final_date": code_case["FinalDate"],
			"address_line_1": address1,
			"address_line_2": address2,
			"postal_code": postal_code,
			"parcel_id": code_case["MainParcel"],
			"number_of_residential_units_in_building": custom_fields["number_of_residential_units_in_building"],
			"number_of_units_to_receive_rops": custom_fields["number_of_units_to_receive_rops"],
			"units_to_receive_an_rop": custom_fields["units_to_receive_an_rop"],
			"issue_rops": custom_fields["issue_rops"]
		}

		code_case_objects.append(CodeCase(**code_case_json))

	with app.app_context():
		check_new_count("Code cases", len(code_case_objects), db.session.query(CodeCase).count())
		db.session.query(CodeCase).delete()
		db.session.bulk_save_objects(code_case_objects)
		record_load("code_cases", len(code_case_objects))
		try:
			db.session.commit()
		except SQLAlchemyError as e:
		    logging.error(f"Error: {e}")
		    db.session.rollback() # Rollback the failed transaction
		    raise
		finally:
		    db.session.close()

def main():
	try:
		populate_code_cases()
		populate_violations()
	except PullError as e:
		logging.error(f"Stopped, nothing more was replaced: {e}")
		return 1
	return 0

if __name__ == "__main__":
	sys.exit(main())

