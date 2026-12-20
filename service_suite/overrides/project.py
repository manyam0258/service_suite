import frappe
from frappe import _
from frappe.utils import flt, getdate

from service_suite.overrides.project_class import SERVICE_QTY
from service_suite.project_manager import check_planner

# Sales Order field -> Project field
SO_TO_PROJECT = {
	# no_copy in ERPNext, so its own mapping leaves it empty.
	"customer": "customer",
	"liason_type": "custom_liason_type",
	"sub_division": "custom_sub_division",
	"cost_center": "cost_center",
	"branch": "custom_branch",
	"division": "custom_division",
}


def copy_from_sales_order(doc, method=None):
	"""Project before_insert: copy customer, dimensions and service items from the linked Sales Order.

	Fills only empty values. Service items are built only when the Project has
	none, so rows supplied by the caller are kept (assessment defect D3).
	"""
	if not doc.get("sales_order"):
		return

	so = frappe.db.exists("Sales Order", doc.sales_order) and frappe.get_doc("Sales Order", doc.sales_order)
	if not so:
		frappe.log_error(f"Sales Order {doc.sales_order} not found during Project creation", "Service Suite")
		return

	for so_field, project_field in SO_TO_PROJECT.items():
		value = so.get(so_field)
		if value and not doc.get(project_field):
			doc.set(project_field, value)

	if doc.get("custom_service_items"):
		return

	for so_item in so.items:
		if is_project_service(so_item.item_code):
			doc.append("custom_service_items", service_row(so_item))

	# Completion follows service quantities unless the user picked a method.
	if doc.custom_service_items and doc.percent_complete_method in (None, "", "Task Completion"):
		doc.percent_complete_method = SERVICE_QTY


def is_project_service(item_code: str | None) -> bool:
	"""Generic Sales Order lines (transport and similar charges) stay out of projects and tasks (OP-3)."""
	return not (item_code and frappe.get_cached_value("Item", item_code, "custom_not_project_service"))


def service_row(so_item) -> dict:
	"""A Project Service Item row for a Sales Order line."""
	return {
		"item_code": so_item.item_code,
		"item_name": so_item.item_name,
		"description": so_item.description,
		"delivery_date": so_item.delivery_date,
		"qty": flt(so_item.qty),
		"completed_qty": 0.0,
		"pending_qty": flt(so_item.qty),
		"so_detail": so_item.name,
		"task_status": "Open",
	}


def _end_within_project(project, delivery_date):
	"""When the line's delivery date lies outside the project's dates, the task ends with the project.

	ERPNext refuses a task outside its project's dates, so such a line could not get
	a task at all (DV-32). The task keeps the line's own date in custom_delivery_date.
	"""
	start, end = project.expected_start_date, project.expected_end_date
	if delivery_date and (
		(end and getdate(delivery_date) > getdate(end)) or (start and getdate(delivery_date) < getdate(start))
	):
		return end
	return delivery_date


def create_task_from_row(project: str, row_name: str, assign_to: str | None = None) -> str:
	"""Create a Task from a Project Service Item row and link the two.

	The app and the desk both call it through api.mobile.project.create_task.
	"""
	project_doc = frappe.get_doc("Project", project)
	# frappe.get_doc doesn't check permissions; the caller must be the one who
	# plans this project (assessment defect D2, OP-19).
	check_planner(project_doc)

	row = next((r for r in project_doc.custom_service_items if r.name == row_name), None)
	if not row:
		frappe.throw(_("Row {0} not found in Project {1}").format(row_name, project))
	if row.linked_task and frappe.db.exists("Task", row.linked_task):
		frappe.throw(_("Row already linked to Task {0}").format(row.linked_task))

	task = frappe.get_doc(
		{
			"doctype": "Task",
			"subject": row.item_name or row.item_code,
			"description": row.description,
			"project": project,
			"exp_end_date": _end_within_project(project_doc, row.delivery_date),
			"custom_item_code": row.item_code,
			"custom_total_qty": row.qty,
			"custom_completed_qty": row.completed_qty or 0,
			"custom_pending_qty": flt(row.qty) - flt(row.completed_qty),
			"custom_delivery_date": row.delivery_date,
			"custom_source_row_name": row.name,
		}
	)
	task.insert()
	frappe.db.set_value(
		"Project Service Item", row_name, {"linked_task": task.name, "task_status": task.status}
	)

	if assign_to:
		from frappe.desk.form.assign_to import add as add_assignment

		add_assignment({"doctype": "Task", "name": task.name, "assign_to": [assign_to]})

	return task.name
