"""Shared helpers for the Yathva Field mobile API."""

import json

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, flt, get_datetime, now_datetime

MAX_PAGE = 100
# What is done without a network is sent later, with the time it happened.
MAX_BACKDATE_DAYS = 7
MAX_CLOCK_SKEW_MINUTES = 5


def current_employee(required: bool = True) -> dict | None:
	"""The active Employee linked to the session user."""
	employee = frappe.db.get_value(
		"Employee",
		{"user_id": frappe.session.user, "status": "Active"},
		["name", "employee_name", "company", "user_id", "expense_approver"],
		as_dict=True,
	)
	if required and not employee:
		frappe.throw(_("Your user is not linked to an active Employee."), frappe.PermissionError)
	return employee


def page(start=0, limit=20) -> tuple[int, int]:
	return max(cint(start), 0), min(max(cint(limit) or 20, 1), MAX_PAGE)


def since_filter(filters: list, since: str | None) -> list:
	"""Delta sync: only rows changed after `since` (site-local datetime string)."""
	if since:
		filters.append(["modified", ">", get_datetime(since)])
	return filters


def device_time(timestamp: str | None, what: str):
	"""When it happened by the phone's clock; now when the phone did not say."""
	now = now_datetime()
	if not timestamp:
		return now
	when = get_datetime(timestamp)
	if when > add_to_date(now, minutes=MAX_CLOCK_SKEW_MINUTES):
		frappe.throw(_("{0} time cannot be in the future.").format(what))
	if when < add_days(now, -MAX_BACKDATE_DAYS):
		frappe.throw(_("{0} time is more than {1} days old.").format(what, MAX_BACKDATE_DAYS))
	return when


def parse_json(value, default=None):
	if value is None or value == "":
		return default
	if isinstance(value, str):
		return json.loads(value)
	return value


def find_by_request_id(
	doctype: str, client_request_id: str | None, fieldname: str = "custom_client_request_id"
):
	"""Name of the document an earlier, identical request by this user already created."""
	if not client_request_id:
		return None
	return frappe.db.get_value(doctype, {fieldname: client_request_id, "owner": frappe.session.user}, "name")


def own_upload(file_url: str, doctype: str | None = None, name: str | None = None):
	"""The File the session user uploaded at this URL (via /api/method/upload_file).

	Someone else's file is refused, and so is one already attached to another
	document than this, so nobody can pull another user's private file into theirs.
	"""
	file_name = frappe.db.get_value(
		"File",
		{"file_url": file_url, "owner": frappe.session.user},
		"name",
		order_by="creation desc",
	)
	if not file_name:
		frappe.throw(_("File {0} was not found or was not uploaded by you.").format(file_url))
	file_doc = frappe.get_doc("File", file_name)
	if file_doc.attached_to_name and (file_doc.attached_to_doctype, str(file_doc.attached_to_name)) != (
		doctype,
		str(name),
	):
		frappe.throw(_("File {0} is already attached to another document.").format(file_url))
	return file_doc


def claim_file(file_url: str | None, doctype: str, name: str, fieldname: str | None = None) -> str | None:
	"""Attach a file the app uploaded earlier to a document."""
	if not file_url:
		return None
	file_doc = own_upload(file_url, doctype, name)
	file_doc.attached_to_doctype = doctype
	file_doc.attached_to_name = name
	if fieldname:
		file_doc.attached_to_field = fieldname
	file_doc.save(ignore_permissions=True)
	return file_doc.file_url


def money_approver(project: str | None, employee: str | None) -> str | None:
	"""Who approves money (advances, claims) for this project and employee.

	The project's manager, else the employee's expense approver. Never the
	employee themself: nobody approves their own advance.
	"""
	employee_user = frappe.db.get_value("Employee", employee, "user_id") if employee else None
	candidates = [
		frappe.db.get_value("Project", project, "custom_project_manager") if project else None,
		frappe.db.get_value("Employee", employee, "expense_approver") if employee else None,
	]
	for user in candidates:
		if user and user != employee_user:
			return user
	return None


def copy_project_dimensions(doc, project: str | None):
	"""Set the project and its cost center, branch, division and sub-division on a document or row."""
	if not project:
		return
	doc.project = project
	values = frappe.db.get_value(
		"Project",
		project,
		["cost_center", "custom_branch", "custom_division", "custom_sub_division"],
		as_dict=True,
	)
	if values.cost_center:
		doc.cost_center = values.cost_center
	for target, source in (
		("branch", "custom_branch"),
		("division", "custom_division"),
		("sub_division", "custom_sub_division"),
	):
		if doc.meta.has_field(target) and not doc.get(target) and values.get(source):
			doc.set(target, values.get(source))


def check_not_changed(doc, modified: str | None) -> None:
	"""Refuse a decision on a version the user has not seen. The desk sends the one on screen; the app sends none."""
	if modified and get_datetime(modified) != get_datetime(doc.modified):
		frappe.throw(
			_("{0} changed after you opened it. Reload it and check again.").format(doc.name),
			frappe.TimestampMismatchError,
		)


def has_any_role(*roles: str) -> bool:
	return bool(set(roles) & set(frappe.get_roles()))


def receipt_required_above() -> float:
	"""Receipt threshold from Field App Settings, falling back to the field's default when never saved."""
	stored = frappe.db.get_singles_dict("Field App Settings").get("receipt_required_above")
	if stored is None:
		stored = frappe.get_meta("Field App Settings").get_field("receipt_required_above").default
	return flt(stored)
