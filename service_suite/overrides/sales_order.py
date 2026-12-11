import frappe
from frappe import _
from frappe.utils import flt

# Quotation field -> Sales Order field. Quotation is not an accounting-dimension
# doctype, so it carries its dimensions in custom_* fields.
QUOTATION_TO_SO_DIMENSIONS = {
	"custom_liason_type": "liason_type",
	"custom_sub_division": "sub_division",
	"custom_cost_center": "cost_center",
	"custom_branch": "branch",
	"custom_division": "division",
	"custom_project": "project",
}


def copy_ad_from_quotation(doc, method=None):
	"""Sales Order before_insert / validate: fill empty dimension fields from the source Quotation."""
	if doc.docstatus != 0:
		return

	quotation_name = next(
		(item.prevdoc_docname for item in doc.items if item.get("prevdoc_docname")),
		None,
	)
	if not quotation_name:
		return

	targets = {q: so for q, so in QUOTATION_TO_SO_DIMENSIONS.items() if not doc.get(so)}
	if not targets:
		return

	values = frappe.db.get_value("Quotation", quotation_name, list(targets), as_dict=True)
	if not values:
		return

	for q_field, so_field in targets.items():
		if values.get(q_field):
			doc.set(so_field, values[q_field])


def sync_project_service_rows(doc, method=None):
	"""Sales Order on_update_after_submit ("Update Items"): the project follows the order (OP-2).

	A task can never do more than the order says. To do more, the order's item
	qty is raised first; the project's service row and its task take the new qty
	here. New order lines become new service rows.
	"""
	for name in frappe.get_all("Project", filters={"sales_order": doc.name}, pluck="name"):
		sync_project(name, doc.items)


def sync_project(project_name: str, so_items) -> None:
	"""Bring a project's service rows in line with its Sales Order lines. The qty can't drop below what is done."""
	from service_suite.overrides.project import is_project_service, service_row

	project = frappe.get_doc("Project", project_name)
	rows = {row.so_detail: row for row in project.get("custom_service_items") or [] if row.so_detail}
	changed = False
	for item in so_items:
		if not is_project_service(item.item_code):
			continue
		row = rows.get(item.name)
		if row is None:
			project.append("custom_service_items", service_row(item))
			changed = True
			continue
		qty, done = flt(item.qty), flt(row.completed_qty)
		if qty == flt(row.qty):
			continue
		if qty < done:
			frappe.throw(
				_("{0} on Project {1} already has {2} done; the order qty can't go below that.").format(
					item.item_name or item.item_code, project_name, done
				)
			)
		row.qty, row.pending_qty = qty, qty - done
		changed = True
		if row.linked_task and frappe.db.exists("Task", row.linked_task):
			frappe.db.set_value(
				"Task", row.linked_task, {"custom_total_qty": qty, "custom_pending_qty": qty - done}
			)
	if changed:
		# Saving recomputes the project's percent complete from the rows.
		project.flags.ignore_permissions = True
		project.save()
