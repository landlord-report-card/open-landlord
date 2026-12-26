import sys
import constants
import job_errors
import rental_units
import utils
import requests
import json
import time
import logging
from datetime import datetime, timedelta, timezone
from dateutil.relativedelta import relativedelta
from sqlalchemy import func, inspect, or_
from sqlalchemy.exc import SQLAlchemyError
from types import SimpleNamespace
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
# The rental units counted from the new permits must be at least this share of the units counted now.
# If the city renames or empties its unit fields, the cases all arrive but the units, and with them
# most grades, would disappear.
MIN_SHARE_OF_UNITS = 0.90
# How many older permits to fetch unit fields for in one run. There are about 31,000, so
# fetching them all takes about four runs.
BACKFILL_PER_RUN = 10000
# Violations are fetched again until a case has been closed this long.
VIOLATIONS_SETTLE_DAYS = 90
# A closed date alone doesn't mean a case is over: the city leaves the old one on cases that
# became active again. Only these statuses do.
FINISHED_STATUSES = ["Closed", "No Longer Rental", "In Compliance"]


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
	request_body = dict(CUSTOM_FIELDS_REQUEST_TEMPLATE, EntityId=rop_entity_id)
	for attempt in range(MAX_TRIES):
		try:
			body = requests.post(CUSTOM_FIELDS_URL, json=request_body, headers=HEADERS, timeout=REQUEST_TIMEOUT).json()
			if body.get("Success") or body.get("Result"):
				break
			problem = str(body)[:300]
		except (requests.RequestException, ValueError) as e:
			problem = e
		logging.error(f"Rental permit details for {rop_entity_id} failed (attempt {attempt + 1} of {MAX_TRIES}): {problem}")
		time.sleep(2 * (attempt + 1))
	else:
		raise PullError(f"Rental permit details for {rop_entity_id} failed {MAX_TRIES} times.")

	groups = (body.get("Result") or {}).get("CustomGroups") or [{}]
	return groups[0].get("CustomFields") or []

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


def count_units(cases):
	return sum(parcel.units or 0 for parcel in rental_units.units_by_parcel(cases).values())


def check_units(new_rows):
	"""Refuse permits that would lose more than a tenth of the city's rental units."""
	dates = ("apply_date", "final_date")
	new_permits = [SimpleNamespace(**dict(row, **{d: parse_api_time(row[d]) for d in dates}))
	               for row in new_rows if row["case_type"] == constants.ROP_TYPE]
	units_now, new_units = count_units(utils.permit_cases_query().all()), count_units(new_permits)
	if new_units < MIN_SHARE_OF_UNITS * units_now:
		raise PullError(f"Rental units: the new permits count {new_units} units, fewer than "
		                f"{int(MIN_SHARE_OF_UNITS * 100)}% of the {units_now} counted now.")
	logging.error(f"Rental units: {units_now} counted now, {new_units} with the new permits")


def record_load(dataset, row_count):
	"""Add a data_load row in the current transaction, so the site can show when this data was last updated."""
	DataLoad.__table__.create(db.engine, checkfirst=True)
	sync_data_load_id_sequence(db.session)
	db.session.add(DataLoad(dataset=dataset, loaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
	                        row_count=row_count, source="City of Albany code case search"))


PERMIT_FIELDS = {
	"NumberofResidentialUnitsinbuilding": "number_of_residential_units_in_building",
	"NumberofUnitstoReceiveROPs": "number_of_units_to_receive_rops",
	"UnitstoReceiveanROP": "units_to_receive_an_rop",
	"ISSUEROPS": "issue_rops",
}


def parse_api_time(value):
	return datetime.strptime(value[:19], '%Y-%m-%dT%H:%M:%S') if value else None


def is_settled_permit(code_case):
	"""A permit the city is done with, so its unit fields only need to be fetched once.

	That is one finalized over 24 months ago, or one with the status In Compliance, which
	the city stopped using in 2017 and which mostly has no final date.
	"""
	if code_case["CaseStatus"] == "In Compliance":
		return True
	final_date = parse_api_time(code_case["FinalDate"])
	return final_date is not None and final_date <= datetime.now() - timedelta(days=constants.ROP_VALID_DAYS)


def fetch_permit_fields(code_case):
	fields = dict.fromkeys(PERMIT_FIELDS.values())
	for field in get_custom_fields(code_case["CaseId"]):
		if field["FieldName"] in PERMIT_FIELDS:
			fields[PERMIT_FIELDS[field["FieldName"]]] = field["Value"]
	# An empty text means "fetched, and blank at the city". None means never fetched.
	if fields["units_to_receive_an_rop"] is None:
		fields["units_to_receive_an_rop"] = ""
	return fields


def stored_permit_fields():
	"""The unit fields already loaded for each permit, with the status and final date they go with."""
	rows = db.session.query(
		CodeCase.case_id, CodeCase.case_status, CodeCase.final_date,
		*(getattr(CodeCase, column) for column in PERMIT_FIELDS.values())
	).filter(CodeCase.case_type == constants.ROP_TYPE, CodeCase.units_to_receive_an_rop.isnot(None))
	return {row.case_id: row for row in rows}


def get_permit_fields(code_cases, stored):
	"""Unit fields for every rental permit, as a map from case id to its fields.

	Current and unfinished permits are fetched on every run. Settled ones are fetched once
	and then reused, at most BACKFILL_PER_RUN new ones a run, newest first, so the first runs
	don't take hours longer. Until its turn comes, a settled permit's fields stay None.
	"""
	permit_fields = {}
	active, waiting = [], []
	for code_case in code_cases:
		if code_case["CaseType"] != constants.ROP_TYPE:
			continue
		if not is_settled_permit(code_case):
			active.append(code_case)
			continue
		row = stored.get(code_case["CaseId"])
		final_date = parse_api_time(code_case["FinalDate"])
		if row is not None and row.case_status == code_case["CaseStatus"] \
				and (row.final_date and row.final_date.replace(microsecond=0)) == final_date:
			permit_fields[code_case["CaseId"]] = {column: getattr(row, column) for column in PERMIT_FIELDS.values()}
		else:
			waiting.append(code_case)

	waiting.sort(key=lambda c: c["FinalDate"] or c["ApplyDate"] or "", reverse=True)
	backfill = waiting[:BACKFILL_PER_RUN]
	logging.error(f"Rental permits: fetching {len(active)} current, {len(backfill)} of {len(waiting)} older ones "
	              f"not fetched before, reusing {len(permit_fields)}")

	for count, code_case in enumerate(active):
		if count % 500 == 0:
			logging.error(f"Processing rental permit {count} of {len(active)}...")
		permit_fields[code_case["CaseId"]] = fetch_permit_fields(code_case)

	for count, code_case in enumerate(backfill):
		if count % 500 == 0:
			logging.error(f"Processing older rental permit {count} of {len(backfill)}...")
		try:
			permit_fields[code_case["CaseId"]] = fetch_permit_fields(code_case)
		except PullError as e:
			# Only those that expired in the past year count on the site, and they come first. Leave the rest for the next run.
			logging.error(f"Stopped fetching older permits: {e}")
			break
	return permit_fields


def settled_violations_cutoff():
	"""Violations of cases finalized before this were last fetched well after the case closed, so
	they are kept as they are. None (fetch everything) when there is no earlier load to rely on."""
	last_load = None
	if inspect(db.engine).has_table(DataLoad.__tablename__):
		last_load = db.session.query(func.max(DataLoad.loaded_at)).filter(DataLoad.dataset == "code_violations").scalar()
	return last_load - timedelta(days=VIOLATIONS_SETTLE_DAYS) if last_load else None


def unfinished_enforcement_cases():
	"""The ids of the code enforcement cases stored as still active."""
	rows = db.session.query(CodeCase.case_id).filter(
		CodeCase.case_type == constants.CODE_VIOLATIONS_TYPE,
		or_(CodeCase.case_status.is_(None), CodeCase.case_status.notin_(FINISHED_STATUSES)))
	return {row.case_id for row in rows}


def populate_violations(recently_active=()):
	"""Load violations, reusing the stored ones of cases that ended long ago.

	recently_active holds ids of cases that were active until this run. They are fetched once
	more even if finished now, because their closed date can be older than their last changes.
	"""
	with app.app_context():
		# Get all code cases of type code enforcement
		code_enforcement_cases = CodeCase.query.filter(CodeCase.case_type == 'CODE ENFORCEMENT')

		# Keep the violations of cases that closed long ago, and fetch the rest. This saves about
		# two thirds of the requests. A case with none stored is always fetched.
		replaced = CodeViolation.query
		cutoff = settled_violations_cutoff()
		if cutoff is not None:
			settled = db.session.query(CodeCase.case_id).filter(
				CodeCase.case_type == 'CODE ENFORCEMENT', CodeCase.final_date < cutoff,
				CodeCase.case_status.in_(FINISHED_STATUSES), CodeCase.case_id.notin_(recently_active))
			replaced = replaced.filter(or_(CodeViolation.code_case_id.is_(None), CodeViolation.code_case_id.notin_(settled)))
			has_violations = db.session.query(CodeViolation.code_case_id).filter(CodeViolation.code_case_id.isnot(None))
			code_enforcement_cases = code_enforcement_cases.filter(or_(
				CodeCase.case_id.notin_(settled), CodeCase.case_id.notin_(has_violations)))
		existing_count = CodeViolation.query.count()
		kept_count = existing_count - replaced.count()
		logging.error(f"Keeping {kept_count} violations of cases closed long ago")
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

		check_new_count("Code violations", kept_count + len(code_violations), existing_count)
		logging.error("Writing out code violations...")
		replaced.delete(synchronize_session=False)
		db.session.bulk_save_objects(code_violations)
		record_load("code_violations", kept_count + len(code_violations))
		try:
			db.session.commit()
		except SQLAlchemyError as e:
		    logging.error(f"Error: {type(e).__name__}")
		    db.session.rollback() # Rollback the failed transaction
		    raise
		finally:
		    db.session.close()



def populate_code_cases():
	"""Replace the stored cases. Returns the ids of code enforcement cases that were active before."""
	json_results = build_full_code_case_results()
	with app.app_context():
		stored = stored_permit_fields()
		db.session.close()  # don't hold a connection open through hours of requests
	permit_fields = get_permit_fields(json_results, stored)
	no_fields = dict.fromkeys(PERMIT_FIELDS.values())

	code_case_rows = []
	total = len(json_results)
	count = 0
	for code_case in json_results:
		if count % 500 == 0:
			logging.error(f"Processing code case {count} of {total}...")
		count = count + 1

		custom_fields = permit_fields.get(code_case["CaseId"], no_fields)
		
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

		code_case_rows.append(code_case_json)

	with app.app_context():
		check_new_count("Code cases", len(code_case_rows), db.session.query(CodeCase).count())
		check_units(code_case_rows)
		were_active = unfinished_enforcement_cases()
		db.session.query(CodeCase).delete()
		db.session.bulk_save_objects([CodeCase(**row) for row in code_case_rows])
		record_load("code_cases", len(code_case_rows))
		try:
			db.session.commit()
		except SQLAlchemyError as e:
		    logging.error(f"Error: {type(e).__name__}")
		    db.session.rollback() # Rollback the failed transaction
		    raise
		finally:
		    db.session.close()
	return were_active

def main():
	try:
		were_active = populate_code_cases()
		populate_violations(were_active)
	except PullError as e:
		logging.error(f"Stopped, nothing more was replaced: {e}")
		return 1
	return 0

if __name__ == "__main__":
	sys.exit(job_errors.run(main))

