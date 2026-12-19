"""Expense claims against a project (and optionally an advance), with receipt photos.

The engineer creates a draft claim; the project's manager sanctions it
(approves or rejects) and submits it (OP-11). The checks on lines and receipts
are the document's own (overrides/expense_claim.py), so the desk has them too.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate, today

from service_suite.api.mobile.utils import (
	check_not_changed,
	claim_file,
	current_employee,
	find_by_request_id,
	own_upload,
	page,
	parse_json,
	since_filter,
)
from service_suite.overrides.expense_claim import DOCTYPE

CLAIM_FIELDS = [
	"name",
	"employee",
	"employee_name",
	"posting_date",
	"project",
	"total_claimed_amount",
	"total_sanctioned_amount",
	"total_advance_amount",
	"grand_total",
	"status",
	"approval_status",
	"docstatus",
	"modified",
]
SANCTION_ACTIONS = {"approve": "Approved", "reject": "Rejected"}


@frappe.whitelist(methods=["POST"])
def create_claim(
	project: str,
	lines,
	advance: str | None = None,
	remark: str | None = None,
	client_request_id: str | None = None,
):
	"""lines: [{expense_type, amount, date, description, receipt}] where receipt is a file_url from upload_file."""
	existing = find_by_request_id(DOCTYPE, client_request_id)
	if existing:
		return {"name": existing, "duplicate": True}

	employee = current_employee()
	lines = parse_json(lines, [])
	if not lines:
		frappe.throw(_("Add at least one expense line."))
	if not frappe.db.exists("Project", project):
		frappe.throw(_("Project {0} not found").format(project))

	# On this site claim lines fetch their cost center from the project.
	cost_center = frappe.db.get_value("Project", project, "cost_center")
	if not cost_center:
		frappe.throw(_("Project {0} has no Cost Center. Ask the project manager to set it.").format(project))

	doc = frappe.new_doc(DOCTYPE)
	doc.update(
		{
			"employee": employee.name,
			"company": employee.company,
			"posting_date": today(),
			"project": project,
			"cost_center": cost_center,
			"approval_status": "Draft",
			"payable_account": frappe.get_cached_value(
				"Company", employee.company, "default_expense_claim_payable_account"
			),
			"remark": remark,
			"custom_client_request_id": client_request_id,
		}
	)

	for i, line in enumerate(lines, start=1):
		amount = flt(line.get("amount"))
		expense_type = line.get("expense_type")
		if not expense_type or not frappe.db.exists("Expense Claim Type", expense_type):
			frappe.throw(_("Line {0}: unknown expense type {1}.").format(i, expense_type))
		if line.get("receipt"):
			own_upload(line["receipt"])
		doc.append(
			"expenses",
			{
				"expense_date": getdate(line.get("date")) if line.get("date") else today(),
				"expense_type": expense_type,
				"description": line.get("description"),
				"amount": amount,
				"sanctioned_amount": amount,
				"project": project,
				"cost_center": cost_center,
				"custom_receipt": line.get("receipt"),
			},
		)

	if advance:
		_allocate_advance(doc, advance, employee.name)

	doc.insert()

	for row in doc.expenses:
		claim_file(row.custom_receipt, DOCTYPE, doc.name)
	return {"name": doc.name, "grand_total": doc.grand_total, "duplicate": False}


@frappe.whitelist()
def my_claims(since: str | None = None, start=0, limit=20):
	employee = current_employee()
	start, limit = page(start, limit)
	filters = since_filter([["employee", "=", employee.name]], since)
	rows = frappe.get_list(
		DOCTYPE,
		filters=filters,
		fields=CLAIM_FIELDS,
		order_by="posting_date desc, modified desc",
		limit_start=start,
		limit_page_length=limit,
	)
	return _add_advances(rows)


@frappe.whitelist()
def claims_to_sanction(start=0, limit=50):
	"""Draft claims waiting for the session user to sanction.

	The project's manager sanctions (OP-11): each user sees the claims routed to
	them. Users who may submit any claim (accounts, HR) also see claims with no
	approver.
	"""
	user = frappe.session.user
	start, limit = page(start, limit)
	args = dict(fields=CLAIM_FIELDS, order_by="posting_date asc", limit_start=start, limit_page_length=limit)
	filters = {"docstatus": 0, "approval_status": "Draft"}
	if frappe.has_permission(DOCTYPE, "submit"):
		return frappe.get_list(
			DOCTYPE,
			filters=filters,
			or_filters=[["expense_approver", "=", user], ["expense_approver", "is", "not set"]],
			**args,
		)
	# A project manager may have no role on claims: HRMS shares each claim with its approver.
	return frappe.get_all(DOCTYPE, filters={**filters, "expense_approver": user}, **args)


@frappe.whitelist(methods=["POST"])
def sanction_claim(name: str, action: str, remark: str | None = None, modified: str | None = None):
	"""action: "approve" or "reject". Either way the claim is submitted, as HRMS expects.

	modified: the version the approver is looking at (sent by the desk form); a
	claim edited since then is refused, as Frappe's own Submit would.
	"""
	if action not in SANCTION_ACTIONS:
		frappe.throw(_("Action must be approve or reject."))
	doc = frappe.get_doc(DOCTYPE, name)
	if doc.expense_approver != frappe.session.user:
		doc.check_permission("submit")
	if doc.docstatus == 1 and doc.approval_status == SANCTION_ACTIONS[action]:
		return {f: doc.get(f) for f in CLAIM_FIELDS}  # replay
	if doc.docstatus != 0:
		frappe.throw(_("Expense Claim {0} is already {1}.").format(name, doc.status))
	if frappe.db.get_value("Employee", doc.employee, "user_id") == frappe.session.user:
		frappe.throw(_("You cannot sanction your own claim."), frappe.PermissionError)
	check_not_changed(doc, modified)
	if action == "reject" and not (remark or "").strip():
		frappe.throw(_("Please give a reason for rejecting."))

	doc.approval_status = SANCTION_ACTIONS[action]
	doc.flags.rejection_reason = remark if action == "reject" else None
	# HRMS lets only some roles set the approval status; the approver was checked above.
	doc.flags.ignore_permissions = True
	doc.submit()
	if remark:
		doc.add_comment("Comment", remark)
	return {f: doc.get(f) for f in CLAIM_FIELDS}


def _add_advances(rows: list) -> list:
	"""Name the advance each claim draws on; the app shows the others as direct claims."""
	used = {}
	if rows:
		for row in frappe.get_all(
			"Expense Claim Advance",
			filters={
				"parenttype": DOCTYPE,
				"parent": ["in", [r.name for r in rows]],
				"allocated_amount": [">", 0],
			},
			fields=["parent", "employee_advance"],
			order_by="idx",
		):
			used.setdefault(row.parent, []).append(row.employee_advance)
	for row in rows:
		row["employee_advance"] = ", ".join(used.get(row.name, [])) or None
	return rows


def _allocate_advance(doc, advance: str, employee: str):
	from hrms.hr.doctype.expense_claim.expense_claim import get_advances

	rows = get_advances(employee, advance)
	if not rows or frappe.db.get_value("Employee Advance", advance, "employee") != employee:
		frappe.throw(_("Advance {0} is not yours.").format(advance))
	adv = rows[0]
	if frappe.db.get_value("Employee Advance", advance, "docstatus") != 1 or flt(adv.paid_amount) <= 0:
		frappe.throw(_("Advance {0} has not been paid yet.").format(advance))

	unclaimed = flt(adv.paid_amount) - flt(adv.claimed_amount) - flt(adv.return_amount)
	if unclaimed <= 0:
		frappe.throw(_("Advance {0} has no balance left.").format(advance))
	total = sum(flt(row.amount) for row in doc.expenses)
	doc.append(
		"advances",
		{
			"employee_advance": adv.name,
			"posting_date": adv.posting_date,
			"advance_account": adv.advance_account,
			"advance_paid": adv.paid_amount,
			"unclaimed_amount": unclaimed,
			"allocated_amount": min(unclaimed, total),
		},
	)
