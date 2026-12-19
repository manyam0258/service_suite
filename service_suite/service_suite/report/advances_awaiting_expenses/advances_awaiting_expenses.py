"""Advances Awaiting Expenses: advances paid out with no (or not enough) expenses recorded against them (OP-5).

The amount still to account for is what was paid less what has been claimed or
returned. Draft expense claims that already allocate the advance are shown
separately, so "claim started" can be told apart from "nothing recorded".
"""

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import date_diff, flt, today

from service_suite.api.mobile.advance import _latest_payments


def execute(filters=None):
	filters = frappe._dict(filters or {})
	data = get_data(filters)
	return get_columns(), data, None, None, get_summary(data)


def get_columns() -> list[dict]:
	columns = [
		{
			"fieldname": "advance",
			"label": _("Advance"),
			"fieldtype": "Link",
			"options": "Employee Advance",
			"width": 150,
		},
		{"fieldname": "paid_on", "label": _("Paid On"), "fieldtype": "Date", "width": 100},
		{"fieldname": "age", "label": _("Days Since Paid"), "fieldtype": "Int", "width": 110},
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
		{"fieldname": "paid_amount", "label": _("Paid"), "fieldtype": "Currency", "width": 110},
		{"fieldname": "claimed_amount", "label": _("Claimed"), "fieldtype": "Currency", "width": 110},
		{"fieldname": "return_amount", "label": _("Returned"), "fieldtype": "Currency", "width": 110},
		{"fieldname": "pending", "label": _("Not Accounted For"), "fieldtype": "Currency", "width": 140},
		{
			"fieldname": "in_draft_claims",
			"label": _("In Draft Claims"),
			"fieldtype": "Currency",
			"width": 120,
		},
	]
	# Frappe refuses the whole report to a viewer who may not open what a column links to.
	if frappe.has_permission("Payment Entry", "read"):
		columns.append(
			{
				"fieldname": "payment_entry",
				"label": _("Payment Entry"),
				"fieldtype": "Link",
				"options": "Payment Entry",
				"width": 150,
			}
		)
	return columns


def get_data(filters) -> list[dict]:
	conditions = [["docstatus", "=", 1], ["paid_amount", ">", 0]]
	for key, field in (
		("company", "company"),
		("employee", "employee"),
		("project", "custom_project"),
		("division", "custom_division"),
	):
		if filters.get(key):
			conditions.append([field, "=", filters.get(key)])

	# frappe.get_list applies the viewer's permissions on advances.
	advances = frappe.get_list(
		"Employee Advance",
		filters=conditions,
		fields=[
			"name",
			"posting_date",
			"employee",
			"employee_name",
			"custom_project",
			"custom_division",
			"purpose",
			"paid_amount",
			"claimed_amount",
			"return_amount",
		],
		order_by="posting_date asc, creation asc",
	)
	advances = [a for a in advances if _pending(a) > 0]
	names = [a.name for a in advances]
	payments = _latest_payments(names)
	drafts = _draft_claim_amounts(names)

	min_age = int(filters.get("min_age") or 0)
	data = []
	for adv in advances:
		payment = payments.get(adv.name) or {}
		paid_on = payment.get("posting_date") or adv.posting_date
		age = date_diff(today(), paid_on) if paid_on else 0
		if age < min_age:
			continue
		data.append(
			{
				"advance": adv.name,
				"paid_on": paid_on,
				"age": age,
				"employee": adv.employee,
				"employee_name": adv.employee_name,
				"project": adv.custom_project,
				"division": adv.custom_division,
				"purpose": adv.purpose,
				"paid_amount": flt(adv.paid_amount),
				"claimed_amount": flt(adv.claimed_amount),
				"return_amount": flt(adv.return_amount),
				"pending": _pending(adv),
				"in_draft_claims": drafts.get(adv.name, 0.0),
				"payment_entry": payment.get("payment_entry"),
			}
		)
	return data


def _pending(adv) -> float:
	return flt(adv.paid_amount) - flt(adv.claimed_amount) - flt(adv.return_amount)


def _draft_claim_amounts(names: list[str]) -> dict:
	if not names:
		return {}
	claim = frappe.qb.DocType("Expense Claim")
	alloc = frappe.qb.DocType("Expense Claim Advance")
	rows = (
		frappe.qb.from_(alloc)
		.join(claim)
		.on(claim.name == alloc.parent)
		.select(alloc.employee_advance, Sum(alloc.allocated_amount).as_("amount"))
		.where(alloc.employee_advance.isin(names) & (claim.docstatus == 0))
		.groupby(alloc.employee_advance)
	).run(as_dict=True)
	return {r.employee_advance: flt(r.amount) for r in rows}


def get_summary(data: list[dict]) -> list[dict]:
	pending = sum(row["pending"] for row in data)
	untouched = [row for row in data if not row["claimed_amount"] and not row["in_draft_claims"]]
	over_30 = sum(1 for row in data if row["age"] > 30)
	return [
		{
			"value": pending,
			"label": _("Not Accounted For"),
			"datatype": "Currency",
			"indicator": "Red" if pending else "Green",
		},
		{"value": len(data), "label": _("Advances"), "datatype": "Int"},
		{
			"value": len(untouched),
			"label": _("No Expense Recorded"),
			"datatype": "Int",
			"indicator": "Red" if untouched else "Green",
		},
		{
			"value": over_30,
			"label": _("Paid Over 30 Days Ago"),
			"datatype": "Int",
			"indicator": "Orange" if over_30 else "Green",
		},
	]
