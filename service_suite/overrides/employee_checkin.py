import frappe
from frappe import _


def match_task_and_project(doc, method=None):
	"""validate: a check-in on a task belongs to that task's project."""
	if not doc.custom_task:
		return
	project = frappe.db.get_value("Task", doc.custom_task, "project")
	if not doc.custom_project:
		doc.custom_project = project
	elif doc.custom_project != project:
		frappe.throw(_("Task {0} does not belong to project {1}").format(doc.custom_task, doc.custom_project))
