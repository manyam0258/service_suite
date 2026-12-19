import frappe
from frappe import _
from frappe.utils import flt, today

ROW_DOCTYPE = "Project Service Item"


def update_qty_on_task_change(doc, method=None):
	"""Task before_save: validate qty and mirror it onto the source service-item row.

	The Project's percent complete is then recomputed by ERPNext's own
	Task.on_update -> Project.update_project(), which uses the "Service Qty"
	method from ServiceSuiteProject. No second writer (assessment defect D1).
	"""
	# This site's Task status list starts with a blank option, so a task created
	# without a status would be saved blank and drop out of every "Open" list.
	if not doc.status:
		doc.status = "Open"

	row = _source_row(doc)
	if row and row.linked_task and row.linked_task != doc.name and frappe.db.exists("Task", row.linked_task):
		# A duplicate task for a row another task already tracks: don't let it
		# overwrite that task's progress.
		frappe.msgprint(
			_("Service row is tracked by Task {0}; this task's qty is not synced to the project.").format(
				row.linked_task
			),
			indicator="orange",
			alert=True,
		)
		row = None
	if row:
		# The service row owns the total; the task can't drift from it (D6).
		doc.custom_total_qty = flt(row.qty)

	total = flt(doc.custom_total_qty)
	completed = flt(doc.custom_completed_qty)
	if completed < 0:
		frappe.throw(_("Completed Qty cannot be negative"))
	if completed > total:
		frappe.throw(
			_("Completed Qty ({0}) cannot exceed Total Qty ({1}) for Task {2}").format(
				completed, total, doc.name
			)
		)
	doc.custom_pending_qty = total - completed

	# A task with a quantity is done only when all of it is done (OP-3). Checked
	# when the status changes, so older tasks can still be edited.
	becomes_completed = doc.status == "Completed" and (doc.is_new() or doc.has_value_changed("status"))
	if becomes_completed and total > 0 and completed < total:
		frappe.throw(
			_("Fill in the completed qty before marking Task {0} Completed: {1} of {2} done.").format(
				doc.name, completed, total
			),
			title=_("Completed qty missing"),
		)
	if becomes_completed and not doc.completed_on:
		doc.completed_on = today()

	if row:
		frappe.db.set_value(
			ROW_DOCTYPE,
			row.name,
			{
				"completed_qty": completed,
				"pending_qty": doc.custom_pending_qty,
				"task_status": doc.status,
				"linked_task": doc.name,
			},
			update_modified=False,
		)


def unlink_from_service_row(doc, method=None):
	"""Task on_trash: free the service row so a new task can be created (D4)."""
	if not doc.get("custom_source_row_name"):
		return
	frappe.db.set_value(
		ROW_DOCTYPE,
		{"name": doc.custom_source_row_name, "linked_task": doc.name},
		{"linked_task": None, "task_status": "Open"},
		update_modified=False,
	)


def _source_row(task_doc):
	row_name = task_doc.get("custom_source_row_name")
	if not row_name:
		return None
	return frappe.db.get_value(ROW_DOCTYPE, row_name, ["name", "qty", "parent", "linked_task"], as_dict=True)
