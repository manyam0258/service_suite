"""Site check-in and check-out with GPS (attendance and proof of presence; not costed)."""

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, flt, get_datetime, now_datetime

from service_suite.api.mobile.utils import (
	claim_file,
	current_employee,
	find_by_request_id,
	page,
	since_filter,
)

CHECKIN_FIELDS = [
	"name",
	"employee",
	"log_type",
	"time",
	"latitude",
	"longitude",
	"custom_gps_accuracy",
	"custom_project",
	"custom_task",
	"custom_site_photo",
	"modified",
]
# Offline check-ins are sent later with the time they happened.
MAX_BACKDATE_DAYS = 7
MAX_CLOCK_SKEW_MINUTES = 5


@frappe.whitelist(methods=["POST"])
def check_in(
	latitude=None,
	longitude=None,
	accuracy=None,
	project: str | None = None,
	task: str | None = None,
	photo: str | None = None,
	timestamp: str | None = None,
	device_id: str | None = None,
	client_request_id: str | None = None,
):
	return _log(
		"IN", latitude, longitude, accuracy, project, task, photo, timestamp, device_id, client_request_id
	)


@frappe.whitelist(methods=["POST"])
def check_out(
	latitude=None,
	longitude=None,
	accuracy=None,
	project: str | None = None,
	task: str | None = None,
	photo: str | None = None,
	timestamp: str | None = None,
	device_id: str | None = None,
	client_request_id: str | None = None,
):
	return _log(
		"OUT", latitude, longitude, accuracy, project, task, photo, timestamp, device_id, client_request_id
	)


@frappe.whitelist()
def my_checkins(since: str | None = None, start=0, limit=20):
	employee = current_employee()
	start, limit = page(start, limit)
	filters = since_filter([["employee", "=", employee.name]], since)
	return frappe.get_list(
		"Employee Checkin",
		filters=filters,
		fields=CHECKIN_FIELDS,
		order_by="time desc",
		limit_start=start,
		limit_page_length=limit,
	)


def _log(
	log_type: str,
	latitude=None,
	longitude=None,
	accuracy=None,
	project: str | None = None,
	task: str | None = None,
	photo: str | None = None,
	timestamp: str | None = None,
	device_id: str | None = None,
	client_request_id: str | None = None,
):
	existing = find_by_request_id("Employee Checkin", client_request_id)
	if existing:
		return {"name": existing, "duplicate": True}

	employee = current_employee()
	if latitude in (None, "") or longitude in (None, ""):
		frappe.throw(_("Location is required to check in or out."))

	if task and not project:
		project = frappe.db.get_value("Task", task, "project")
	if task and project and frappe.db.get_value("Task", task, "project") != project:
		frappe.throw(_("Task {0} does not belong to project {1}").format(task, project))

	doc = frappe.new_doc("Employee Checkin")
	doc.update(
		{
			"employee": employee.name,
			"log_type": log_type,
			"time": _log_time(timestamp),
			"latitude": flt(latitude),
			"longitude": flt(longitude),
			"device_id": device_id,
			"custom_project": project,
			"custom_task": task,
			"custom_gps_accuracy": flt(accuracy) if accuracy not in (None, "") else None,
			"custom_client_request_id": client_request_id,
		}
	)
	# HRMS lets only HR set the time of a log; for everyone else it would fall back
	# to now. _log_time has checked this one, so keep it (DV-26).
	doc.flags.ignore_permlevel_for_fields = ["time"]
	doc.insert()

	if photo:
		doc.db_set("custom_site_photo", claim_file(photo, doc.doctype, doc.name, "custom_site_photo"))
	return {"name": doc.name, "time": doc.time, "duplicate": False}


def _log_time(timestamp: str | None):
	now = now_datetime()
	if not timestamp:
		return now
	when = get_datetime(timestamp)
	if when > add_to_date(now, minutes=MAX_CLOCK_SKEW_MINUTES):
		frappe.throw(_("Check-in time cannot be in the future."))
	if when < add_days(now, -MAX_BACKDATE_DAYS):
		frappe.throw(_("Check-in time is more than {0} days old.").format(MAX_BACKDATE_DAYS))
	return when
