"""Site check-in and check-out with GPS (attendance and proof of presence; not costed)."""

import frappe
from frappe import _
from frappe.utils import flt

from service_suite.api.mobile.utils import (
	claim_file,
	current_employee,
	device_time,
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

	doc = frappe.new_doc("Employee Checkin")
	doc.update(
		{
			"employee": employee.name,
			"log_type": log_type,
			"time": device_time(timestamp, _("Check-in")),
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
	# to now. device_time has checked this one, so keep it (DV-26).
	doc.flags.ignore_permlevel_for_fields = ["time"]
	doc.insert()

	if photo:
		doc.db_set("custom_site_photo", claim_file(photo, doc.doctype, doc.name, "custom_site_photo"))
	return {"name": doc.name, "time": doc.time, "duplicate": False}
