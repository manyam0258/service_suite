"""Vehicle trips: odometer at start and end, with photos, for project transport cost."""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from service_suite.api.mobile.utils import (
	claim_file,
	current_employee,
	device_time,
	find_by_request_id,
	own_upload,
	page,
	since_filter,
)

TRIP_FIELDS = [
	"name",
	"project",
	"task",
	"employee",
	"trip_date",
	"status",
	"vehicle_no",
	"vehicle_type",
	"vehicle_owner",
	"driver_name",
	"start_odometer",
	"end_odometer",
	"distance_km",
	"rate_per_km",
	"amount",
	"modified",
]


@frappe.whitelist(methods=["POST"])
def start_trip(
	project: str,
	vehicle_no: str,
	start_odometer,
	start_odometer_photo: str | None = None,
	vehicle_type: str | None = None,
	vehicle_owner: str | None = None,
	driver_name: str | None = None,
	rate_per_km=None,
	task: str | None = None,
	client_request_id: str | None = None,
	timestamp: str | None = None,
):
	"""timestamp: when the driver started, by the phone's clock. Without it, now."""
	existing = find_by_request_id("Vehicle Trip", client_request_id, "client_request_id")
	if existing:
		return {"name": existing, "duplicate": True}
	if start_odometer_photo:
		own_upload(start_odometer_photo)

	started = device_time(timestamp, _("Trip"))
	employee = current_employee(required=False)
	owner, owner_note = _vehicle_owner(vehicle_owner)
	doc = frappe.get_doc(
		{
			"doctype": "Vehicle Trip",
			"project": project,
			"task": task,
			"employee": employee.name if employee else None,
			"trip_date": getdate(started),
			"vehicle_no": vehicle_no,
			"vehicle_type": vehicle_type,
			"vehicle_owner": owner,
			"remarks": owner_note,
			"driver_name": driver_name,
			"start_odometer": flt(start_odometer),
			"start_odometer_photo": start_odometer_photo,
			"start_time": started,
			"rate_per_km": flt(rate_per_km),
			"client_request_id": client_request_id,
		}
	).insert()
	claim_file(start_odometer_photo, doc.doctype, doc.name, "start_odometer_photo")
	return {"name": doc.name, "duplicate": False}


@frappe.whitelist(methods=["POST"])
def end_trip(
	trip: str,
	end_odometer,
	end_odometer_photo: str | None = None,
	rate_per_km=None,
	remarks: str | None = None,
	timestamp: str | None = None,
):
	doc = frappe.get_doc("Vehicle Trip", trip)
	doc.check_permission("write")
	if doc.status == "Completed" and flt(doc.end_odometer) == flt(end_odometer):
		return {f: doc.get(f) for f in TRIP_FIELDS}  # replay of the same request
	if doc.status != "Started":
		frappe.throw(_("Trip {0} is already {1}.").format(doc.name, doc.status))

	doc.end_odometer = flt(end_odometer)
	doc.end_time = device_time(timestamp, _("Trip"))
	doc.end_odometer_photo = claim_file(end_odometer_photo, doc.doctype, doc.name, "end_odometer_photo")
	if rate_per_km not in (None, ""):
		doc.rate_per_km = flt(rate_per_km)
	if remarks:
		doc.remarks = f"{doc.remarks}\n{remarks}" if doc.remarks else remarks
	doc.save()
	return {f: doc.get(f) for f in TRIP_FIELDS}


@frappe.whitelist()
def my_trips(status: str | None = None, since: str | None = None, start=0, limit=20):
	"""Trips the user entered, and those the office entered for them on the desk."""
	start, limit = page(start, limit)
	employee = current_employee(required=False)
	mine = [["owner", "=", frappe.session.user]]
	if employee:
		mine.append(["employee", "=", employee.name])
	filters = []
	if status:
		filters.append(["status", "=", status])
	since_filter(filters, since)
	return frappe.get_list(
		"Vehicle Trip",
		filters=filters,
		or_filters=mine,
		fields=TRIP_FIELDS,
		order_by="modified desc",
		limit_start=start,
		limit_page_length=limit,
	)


def _vehicle_owner(text: str | None) -> tuple[str | None, str | None]:
	"""The supplier who owns the vehicle, or a note when the text names no supplier.

	The app takes the owner as free text ("Company", "Own", "Hired"), while the
	trip links to a Supplier. An optional field must not lose the whole trip.
	"""
	text = (text or "").strip()
	if not text:
		return None, None
	supplier = frappe.db.get_value("Supplier", text) or frappe.db.get_value(
		"Supplier", {"supplier_name": text}
	)
	return (supplier, None) if supplier else (None, _("Vehicle owner: {0}").format(text))
