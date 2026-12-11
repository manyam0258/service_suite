"""Advances Awaiting Payment: employee advances raised but not yet paid by accounts (OP-4).

Covers advances waiting for the project manager's approval (raised from the app)
and approved, submitted advances that accounts have not paid in full.
"""

import frappe
from frappe import _
from frappe.utils import date_diff, flt, today

from service_suite.overrides.employee_advance import PENDING

WAITING_APPROVAL = "Waiting for approval"
TO_PAY = "Approved, to pay"


def execute(filters=None):
	filters = frappe._dict(filters or {})
	data = get_data(filters)
	return get_columns(), data, None, None, get_summary(data)


def get_columns() -> list[dict]:
	return [
		{
			"fieldname": "advance",
			"label": _("Advance"),
			"fieldtype": "Link",
			"options": "Employee Advance",
			"width": 150,
		},
		{"fieldname": "stage", "label": _("Stage"), "fieldtype": "Data", "width": 150},
		{"fieldname": "posting_date", "label": _("Raised On"), "fieldtype": "Date", "width": 100},
		{"fieldname": "age", "label": _("Age (Days)"), "fieldtype": "Int", "width": 90},
		{
			"fieldname": "employee",
			"label": _("Employee"),
			"fieldtype": "Link",
			"options": "Employee",
			"width": 120,
		},
		{"fieldname": "employee_name", "label": _("Employee Name"), "fieldtype": "Data", "width": 160},
		{
			"fieldname": "project",
			"label": _("Project"),
			"fieldtype": "Link",
			"options": "Project",
			"width": 110,
		},
		{
			"fieldname": "division",
			"label": _("Division"),
			"fieldtype": "Link",
			"options": "Division",
			"width": 120,
		},
		{"fieldname": "purpose", "label": _("Purpose"), "fieldtype": "Data", "width": 200},
		{"fieldname": "advance_amount", "label": _("Advance Amount"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "paid_amount", "label": _("Paid"), "fieldtype": "Currency", "width": 110},
		{"fieldname": "to_pay", "label": _("To Pay"), "fieldtype": "Currency", "width": 120},
		{
			"fieldname": "approver",
			"label": _("Approved By"),
			"fieldtype": "Link",
			"options": "User",
			"width": 150,
		},
	]


def get_data(filters) -> list[dict]:
	conditions = [["docstatus", "<", 2]]
	for key, field in (
		("company", "company"),
		("employee", "employee"),
		("project", "custom_project"),
		("division", "custom_division"),
	):
		if filters.get(key):
			conditions.append([field, "=", filters.get(key)])
	if filters.get("from_date"):
		conditions.append(["posting_date", ">=", filters.from_date])
	if filters.get("to_date"):
		conditions.append(["posting_date", "<=", filters.to_date])

	# frappe.get_list applies the viewer's permissions on advances.
	advances = frappe.get_list(
		"Employee Advance",
		filters=conditions,
		fields=[
			"name",
			"docstatus",
			"status",
			"custom_approval_status",
			"posting_date",
			"employee",
			"employee_name",
			"custom_project",
			"custom_division",
			"purpose",
			"advance_amount",
			"paid_amount",
			"custom_approver",
		],
		order_by="posting_date asc, creation asc",
	)

	data = []
	for adv in advances:
		stage = _stage(adv)
		if not stage or (filters.get("stage") and filters.stage != stage):
			continue
		data.append(
			{
				"advance": adv.name,
				"stage": stage,
				"posting_date": adv.posting_date,
				"age": date_diff(today(), adv.posting_date) if adv.posting_date else None,
				"employee": adv.employee,
				"employee_name": adv.employee_name,
				"project": adv.custom_project,
				"division": adv.custom_division,
				"purpose": adv.purpose,
				"advance_amount": flt(adv.advance_amount),
				"paid_amount": flt(adv.paid_amount),
				"to_pay": flt(adv.advance_amount) - flt(adv.paid_amount),
				"approver": adv.custom_approver,
			}
		)
	return data


def _stage(adv) -> str | None:
	if adv.docstatus == 0:
		# Drafts raised on the desk without the app's approval step are not "raised" yet.
		return WAITING_APPROVAL if adv.custom_approval_status == PENDING else None
	if adv.status == "Unpaid" and flt(adv.paid_amount) < flt(adv.advance_amount):
		return TO_PAY
	return None


def get_summary(data: list[dict]) -> list[dict]:
	to_pay = [row for row in data if row["stage"] == TO_PAY]
	waiting = [row for row in data if row["stage"] == WAITING_APPROVAL]
	oldest = max((row["age"] or 0 for row in to_pay), default=0)
	return [
		{
			"value": sum(row["to_pay"] for row in to_pay),
			"label": _("Approved, to Pay"),
			"datatype": "Currency",
			"indicator": "Red" if to_pay else "Green",
		},
		{"value": len(to_pay), "label": _("Advances to Pay"), "datatype": "Int"},
		{
			"value": oldest,
			"label": _("Oldest Unpaid (Days)"),
			"datatype": "Int",
			"indicator": "Red" if oldest > 7 else "Green",
		},
		{
			"value": sum(row["to_pay"] for row in waiting),
			"label": _("Waiting for Approval"),
			"datatype": "Currency",
			"indicator": "Orange" if waiting else "Green",
		},
	]
