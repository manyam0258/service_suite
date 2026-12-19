"""What the desk forms fill in on their own, as the Yathva Field app does on its screens."""

import frappe

from service_suite.api.mobile import purchase
from service_suite.api.mobile.utils import current_employee, has_any_role, money_approver
from service_suite.overrides.employee_advance import RAISE_FOR_OTHERS_ROLES


@frappe.whitelist()
def my_employee() -> str | None:
	"""The employee a new form starts with: the user's own.

	None for office staff, who mostly enter documents for other people: a wrong
	name filled in is easier to miss than an empty one.
	"""
	if has_any_role(*RAISE_FOR_OTHERS_ROLES):
		return None
	me = current_employee(required=False)
	return me.name if me else None


@frappe.whitelist()
def claim_defaults(employee: str, project: str | None = None) -> dict:
	"""Who approves the employee's claims on a project, and their paid, open advances on it.

	Without a project: the advances that have none either. HRMS offers every open
	advance, so a claim could draw on another project's by accident.
	"""
	from hrms.hr.doctype.expense_claim.expense_claim import get_advances

	advances = []
	if frappe.has_permission("Employee", "read", employee):
		on_project = set(
			frappe.get_all(
				"Employee Advance",
				filters={"employee": employee, "custom_project": project or ["is", "not set"]},
				pluck="name",
			)
		)
		advances = [row for row in get_advances(employee) if row.name in on_project]
	return {
		"project_approver": money_approver(project, employee) if project else None,
		"advances": advances,
	}


@frappe.whitelist()
def purchase_item_options(txt: str | None = None) -> list[dict]:
	"""The app's purchase item search, as options for the desk's bill dialog."""
	return [
		{"value": row.item_code, "label": row.item_name, "description": row.cost_category}
		for row in purchase.purchase_items(txt, limit=20)
	]
