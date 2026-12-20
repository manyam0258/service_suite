"""Field work: the tasks assigned to me, progress updates, test reports."""

import frappe
from frappe import _
from frappe.utils import flt, getdate, today

from service_suite.api.mobile.utils import claim_file, page, since_filter

TASK_FIELDS = [
	"name",
	"subject",
	"project",
	"status",
	"priority",
	"exp_start_date",
	"exp_end_date",
	"custom_item_code",
	"custom_total_qty",
	"custom_completed_qty",
	"custom_pending_qty",
	"modified",
]
APP_STATUSES = ("Open", "Working", "Pending Review", "Completed", "Cancelled")
TEST_RESULTS = ("", "Pass", "Fail", "Observation")


@frappe.whitelist()
def my_tasks(
	status: str | None = None, project: str | None = None, since: str | None = None, start=0, limit=20
):
	"""Tasks assigned to the session user, newest change first."""
	start, limit = page(start, limit)
	filters = [["_assign", "like", f'%"{frappe.session.user}"%']]
	if status:
		filters.append(["status", "=", status])
	if project:
		filters.append(["project", "=", project])
	since_filter(filters, since)

	tasks = frappe.get_list(
		"Task",
		filters=filters,
		fields=TASK_FIELDS,
		order_by="modified desc",
		limit_start=start,
		limit_page_length=limit,
	)
	_add_project_names(tasks)
	return tasks


@frappe.whitelist()
def task_detail(name: str):
	task = frappe.get_doc("Task", name)
	task.check_permission("read")

	data = {f: task.get(f) for f in TASK_FIELDS}
	data["description"] = task.description
	data["test_reports"] = [
		{
			"name": r.name,
			"test_type": r.test_type,
			"report_file": r.report_file,
			"test_date": r.test_date,
			"result": r.result,
			"remarks": r.remarks,
			"uploaded_by": r.uploaded_by,
		}
		for r in task.get("custom_test_reports") or []
	]
	data["project_info"] = (
		frappe.db.get_value(
			"Project",
			task.project,
			["name", "project_name", "customer", "status", "custom_project_manager", "custom_division"],
			as_dict=True,
		)
		if task.project
		else None
	)
	if data["project_info"] and data["project_info"].custom_project_manager:
		data["project_info"].project_manager_name = frappe.utils.get_fullname(
			data["project_info"].custom_project_manager
		)
	data["attachments"] = frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Task", "attached_to_name": task.name},
		fields=["name", "file_name", "file_url", "is_private", "creation"],
		order_by="creation desc",
	)
	return data


@frappe.whitelist(methods=["POST"])
def update_progress(
	task: str,
	completed_qty=None,
	status: str | None = None,
	note: str | None = None,
	timestamp: str | None = None,
):
	"""Set the completed quantity and/or status. Values are absolute, so a retry is harmless.

	timestamp: when it was done, by the phone's clock, so a task completed without
	a network keeps that day as its completion date.
	"""
	doc = frappe.get_doc("Task", task)
	doc.check_permission("write")

	if completed_qty is not None and completed_qty != "":
		doc.custom_completed_qty = flt(completed_qty)
	if status:
		if status not in APP_STATUSES:
			frappe.throw(_("Invalid status {0}").format(status))
		if timestamp and status == "Completed" and doc.status != "Completed":
			doc.completed_on = min(getdate(timestamp), getdate())
		doc.status = status
	doc.save()

	if note:
		doc.add_comment("Comment", note)
	return {f: doc.get(f) for f in TASK_FIELDS}


@frappe.whitelist(methods=["POST"])
def upload_test_report(
	task: str,
	file_url: str,
	test_type: str | None = None,
	result: str | None = None,
	remarks: str | None = None,
	test_date: str | None = None,
	client_request_id: str | None = None,
):
	"""Add a test report (a file uploaded earlier with upload_file) to a Task."""
	doc = frappe.get_doc("Task", task)
	doc.check_permission("write")

	if client_request_id:
		for row in doc.get("custom_test_reports") or []:
			if row.client_request_id == client_request_id:
				return {"name": row.name, "task": doc.name, "duplicate": True}

	if (result or "") not in TEST_RESULTS:
		frappe.throw(_("Invalid result {0}").format(result))

	url = claim_file(file_url, "Task", doc.name)
	row = doc.append(
		"custom_test_reports",
		{
			"report_file": url,
			"test_type": test_type,
			"result": result or None,
			"remarks": remarks,
			"test_date": getdate(test_date) if test_date else today(),
			"uploaded_by": frappe.session.user,
			"client_request_id": client_request_id,
		},
	)
	doc.save()
	return {"name": row.name, "task": doc.name, "duplicate": False}


def _add_project_names(rows):
	projects = {r.project for r in rows if r.get("project")}
	if not projects:
		return
	names = dict(
		frappe.get_all(
			"Project", filters={"name": ["in", list(projects)]}, fields=["name", "project_name"], as_list=True
		)
	)
	for r in rows:
		r["project_name"] = names.get(r.get("project"))
