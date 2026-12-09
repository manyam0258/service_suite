"""Repair Project Service Item <-> Task data (assessment defects D1, D4-D6).

Idempotent: re-running it changes nothing once the data is consistent.
"""

import frappe
from frappe.utils import flt

from service_suite.overrides.project_class import SERVICE_QTY, service_qty_percent

ROW = "Project Service Item"


def execute():
	clear_orphan_links()
	fill_blank_task_status()
	sync_rows_from_tasks()
	switch_open_projects_to_service_qty()


def clear_orphan_links():
	"""Rows pointing at a Task that no longer exists."""
	rows = frappe.db.sql(
		f"""select r.name from `tab{ROW}` r left join tabTask t on t.name = r.linked_task
		where ifnull(r.linked_task, '') != '' and t.name is null""",
		pluck=True,
	)
	for name in rows:
		frappe.db.set_value(ROW, name, {"linked_task": None, "task_status": "Open"}, update_modified=False)


def fill_blank_task_status():
	frappe.db.sql("update tabTask set status = 'Open' where ifnull(status, '') = ''")


def sync_rows_from_tasks():
	"""The Task holds the progress users enter; the row holds the total qty."""
	pairs = frappe.db.sql(
		f"""select t.name task, t.status, t.custom_completed_qty completed, r.name row, r.qty,
			r.linked_task
		from tabTask t join `tab{ROW}` r on r.name = t.custom_source_row_name""",
		as_dict=True,
	)
	for p in pairs:
		if p.linked_task and p.linked_task != p.task:
			# A second task on the same row. The row keeps its existing task.
			log(f"Task {p.task} duplicates row {p.row}, which is tracked by Task {p.linked_task}")
			continue
		completed = flt(p.completed)
		if completed > flt(p.qty):
			# Needs a human decision: the task reports more work than ordered.
			log(f"Task {p.task}: completed {completed} exceeds service qty {p.qty} (row {p.row})")
			completed = flt(p.qty)
		frappe.db.set_value(
			ROW,
			p.row,
			{
				"linked_task": p.task,
				"completed_qty": completed,
				"pending_qty": flt(p.qty) - completed,
				"task_status": p.status,
			},
			update_modified=False,
		)
		frappe.db.set_value(
			"Task",
			p.task,
			{"custom_total_qty": p.qty, "custom_pending_qty": flt(p.qty) - flt(p.completed)},
			update_modified=False,
		)


def switch_open_projects_to_service_qty():
	"""Only open projects that track service items. Completed projects mostly
	predate qty tracking (completed qty 0), so switching them would reopen them."""
	projects = frappe.db.sql(
		f"""select distinct p.name from tabProject p join `tab{ROW}` r
		on r.parent = p.name and r.parenttype = 'Project'
		where p.status = 'Open' and ifnull(p.percent_complete_method, '') in ('', 'Task Completion')""",
		pluck=True,
	)
	for name in projects:
		rows = frappe.get_all(
			ROW, filters={"parent": name, "parenttype": "Project"}, fields=["qty", "completed_qty"]
		)
		frappe.db.set_value(
			"Project",
			name,
			{"percent_complete_method": SERVICE_QTY, "percent_complete": service_qty_percent(rows)},
			update_modified=False,
		)


def log(message):
	frappe.log_error(title="Service Suite data repair", message=message)
