"""Employee advances: request → project manager approves → accounts pays.

An advance raised here is a draft Employee Advance with approval status
"Pending Approval", assigned to the approver (the project's manager, else the
employee's expense approver). Approving submits it; accounts then records the
payment as a Payment Entry, so nothing is paid outside the system.
"""

import frappe
from frappe import _
from frappe.desk.form import assign_to
from frappe.utils import flt, fmt_money, get_fullname, getdate, now_datetime, today

from service_suite.api.mobile.session import get_advance_balance
from service_suite.api.mobile.utils import (
	current_employee,
	find_by_request_id,
	has_any_role,
	money_approver,
	page,
	since_filter,
)
from service_suite.overrides.employee_advance import APPROVED, PENDING, REJECTED

DOCTYPE = "Employee Advance"
# Roles that may raise an advance for someone else, or approve any advance.
ADMIN_ROLES = ("System Manager", "HR Manager")
RAISE_FOR_OTHERS_ROLES = (*ADMIN_ROLES, "Projects Manager", "HR User")
PAYABLE_STATUSES = ("Unpaid",)

ADVANCE_FIELDS = [
	"name",
	"employee",
	"employee_name",
	"posting_date",
	"purpose",
	"custom_project",
	"advance_amount",
	"paid_amount",
	"claimed_amount",
	"return_amount",
	"pending_amount",
	"status",
	"docstatus",
	"custom_approval_status",
	"custom_approver",
	"custom_approval_remark",
	"modified",
]


@frappe.whitelist()
def my_advances(status: str | None = None, since: str | None = None, start=0, limit=20):
	"""My advances with their open balance (paid - claimed - returned)."""
	employee = current_employee()
	start, limit = page(start, limit)
	filters = [["employee", "=", employee.name], ["docstatus", "<", 2]]
	if status:
		filters.append(["status", "=", status])
	since_filter(filters, since)
	rows = frappe.get_list(
		DOCTYPE,
		filters=filters,
		fields=ADVANCE_FIELDS,
		order_by="posting_date desc, modified desc",
		limit_start=start,
		limit_page_length=limit,
	)
	return _enrich(rows)


@frappe.whitelist(methods=["POST"])
def request_advance(
	project: str,
	purpose: str,
	amount,
	employee: str | None = None,
	client_request_id: str | None = None,
):
	"""Raise an advance for myself, or (as project manager) for a team member."""
	existing = find_by_request_id(DOCTYPE, client_request_id)
	if existing:
		return {"name": existing, "duplicate": True}

	me = current_employee(required=not employee)
	target = employee or me.name
	for_other = not me or target != me.name
	if for_other and not _can_raise_for_others(project):
		frappe.throw(
			_("Only the project manager can raise an advance for another employee."), frappe.PermissionError
		)

	amount = flt(amount)
	if amount <= 0:
		frappe.throw(_("Amount must be greater than zero."))
	if not (purpose or "").strip():
		frappe.throw(_("Purpose is required."))
	project_status = frappe.db.get_value("Project", project, "status")
	if not project_status:
		frappe.throw(_("Project {0} not found").format(project))
	if project_status != "Open":
		frappe.throw(
			_("Project {0} is {1}; advances can only be raised on open projects.").format(
				project, project_status
			)
		)

	approver = money_approver(project, target)
	if not approver:
		frappe.throw(
			_("No approver found. Set the Project Manager on {0} or the employee's Expense Approver.").format(
				project
			)
		)

	company = frappe.db.get_value("Employee", target, "company")
	doc = frappe.get_doc(
		{
			"doctype": DOCTYPE,
			"employee": target,
			"company": company,
			"posting_date": today(),
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"exchange_rate": 1,
			"purpose": purpose.strip(),
			"advance_amount": amount,
			"advance_account": frappe.get_cached_value(
				"Company", company, "default_employee_advance_account"
			),
			"custom_project": project,
			"custom_approval_status": PENDING,
			"custom_approver": approver,
			"custom_client_request_id": client_request_id,
		}
	)
	# A project manager raising for a team member may not hold Employee
	# permission on that person; authority was checked above.
	doc.insert(ignore_permissions=for_other)

	# The approver may hold no Employee Advance permission; share it with them
	# directly (the requester need not have share rights).
	if not frappe.has_permission(DOCTYPE, "read", doc=doc, user=approver):
		frappe.share.add_docshare(
			DOCTYPE, doc.name, approver, read=1, write=1, flags={"ignore_share_permission": True}
		)
	assign_to._add(
		{
			"assign_to": [approver],
			"doctype": DOCTYPE,
			"name": doc.name,
			"description": _("Approve advance of {0} for {1}").format(
				fmt_money(doc.advance_amount, currency=doc.currency), doc.employee_name
			),
		},
		ignore_permissions=True,
	)
	return {"name": doc.name, "approver": approver, "duplicate": False}


@frappe.whitelist()
def pending_approvals(start=0, limit=50):
	"""Advances waiting for the session user's approval."""
	start, limit = page(start, limit)
	filters = {"docstatus": 0, "custom_approval_status": PENDING}
	if not has_any_role(*ADMIN_ROLES):
		filters["custom_approver"] = frappe.session.user
	rows = frappe.get_all(
		DOCTYPE,
		filters=filters,
		fields=ADVANCE_FIELDS,
		order_by="posting_date asc",
		limit_start=start,
		limit_page_length=limit,
	)
	return _enrich(rows, employee_balance=True)


@frappe.whitelist(methods=["POST"])
def approve_advance(name: str, action: str, remark: str | None = None):
	"""action: "approve" (submits the advance) or "reject"."""
	if action not in ("approve", "reject"):
		frappe.throw(_("Action must be approve or reject."))

	doc = frappe.get_doc(DOCTYPE, name)
	target_status = APPROVED if action == "approve" else REJECTED
	if doc.custom_approval_status == target_status:
		return _summary(doc)  # replay
	if doc.docstatus != 0 or doc.custom_approval_status != PENDING:
		frappe.throw(_("Advance {0} is not waiting for approval.").format(name))
	_check_can_approve(doc)
	if action == "reject" and not (remark or "").strip():
		frappe.throw(_("Please give a reason for rejecting."))

	doc.custom_approval_status = target_status
	doc.custom_approver = frappe.session.user
	doc.custom_approved_on = now_datetime()
	doc.custom_approval_remark = remark
	doc.flags.ignore_permissions = True  # the approver needs no submit right on advances
	if action == "approve":
		doc.submit()
	else:
		doc.save()

	assign_to.close_all_assignments(DOCTYPE, doc.name, ignore_permissions=True)
	return _summary(doc)


@frappe.whitelist()
def advances_to_pay(search: str | None = None, start=0, limit=50):
	"""Approved (submitted) advances not yet paid, oldest first. For accounts.

	search matches the advance ID, employee name or purpose.
	"""
	_check_can_pay()
	start, limit = page(start, limit)
	or_filters = None
	if search and search.strip():
		like = f"%{search.strip()}%"
		or_filters = [["name", "like", like], ["employee_name", "like", like], ["purpose", "like", like]]
	rows = frappe.get_all(
		DOCTYPE,
		filters={"docstatus": 1, "status": ["in", PAYABLE_STATUSES]},
		or_filters=or_filters,
		fields=ADVANCE_FIELDS,
		order_by="posting_date asc, name asc",
		limit_start=start,
		limit_page_length=limit,
	)
	return _enrich(rows, employee_balance=True)


@frappe.whitelist(methods=["POST"])
def pay_advance(
	name: str,
	mode_of_payment: str,
	reference_no: str | None = None,
	reference_date: str | None = None,
):
	"""Record the payment of an approved advance as a submitted Payment Entry."""
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import get_bank_cash_account
	from hrms.overrides.employee_payment_entry import get_payment_entry_for_employee

	_check_can_pay()
	doc = frappe.get_doc(DOCTYPE, name)
	if doc.docstatus != 1:
		frappe.throw(_("Advance {0} must be approved before it is paid.").format(name))
	if doc.status not in PAYABLE_STATUSES or flt(doc.paid_amount) >= flt(doc.advance_amount):
		frappe.throw(_("Advance {0} is already {1}.").format(name, doc.status))

	if not frappe.has_permission("Employee", "read", doc.employee):
		frappe.throw(
			_("You need read access to Employee {0} to record this payment.").format(doc.employee),
			frappe.PermissionError,
		)

	account = get_bank_cash_account(mode_of_payment, doc.company)["account"]
	pe = get_payment_entry_for_employee(DOCTYPE, name, bank_account=account)
	pe.mode_of_payment = mode_of_payment
	pe.reference_no = reference_no
	pe.reference_date = getdate(reference_date) if reference_date else (today() if reference_no else None)
	_copy_project_dimensions(pe, doc.custom_project)
	pe.insert()
	pe.submit()

	doc.reload()
	return {"payment_entry": pe.name, **_summary(doc)}


def _can_raise_for_others(project: str) -> bool:
	if has_any_role(*RAISE_FOR_OTHERS_ROLES):
		return True
	return frappe.db.get_value("Project", project, "custom_project_manager") == frappe.session.user


def _check_can_approve(doc):
	user = frappe.session.user
	if frappe.db.get_value("Employee", doc.employee, "user_id") == user:
		frappe.throw(_("You cannot approve your own advance."), frappe.PermissionError)
	allowed = {
		doc.custom_approver,
		frappe.db.get_value("Project", doc.custom_project, "custom_project_manager"),
	}
	if user in allowed or has_any_role(*ADMIN_ROLES):
		return
	frappe.throw(_("Only the project manager can approve this advance."), frappe.PermissionError)


def _check_can_pay():
	if not frappe.has_permission("Payment Entry", "submit"):
		frappe.throw(_("Only accounts can pay advances."), frappe.PermissionError)


def _copy_project_dimensions(pe, project: str | None):
	if not project:
		return
	pe.project = project
	values = frappe.db.get_value(
		"Project",
		project,
		["cost_center", "custom_branch", "custom_division", "custom_sub_division"],
		as_dict=True,
	)
	if values.cost_center:
		pe.cost_center = values.cost_center
	for target, source in (
		("branch", "custom_branch"),
		("division", "custom_division"),
		("sub_division", "custom_sub_division"),
	):
		if pe.meta.has_field(target) and not pe.get(target) and values.get(source):
			pe.set(target, values.get(source))


def _balance(row) -> float:
	return flt(row.get("paid_amount")) - flt(row.get("claimed_amount")) - flt(row.get("return_amount"))


def _enrich(rows: list, employee_balance: bool = False) -> list:
	"""Add what the app shows on advance cards: the open balance, the approver's
	name, the latest payment and, for approvers and accounts, the employee's
	total open balance."""
	payments = _latest_payments([r.name for r in rows if flt(r.paid_amount)])
	balances = {}
	for row in rows:
		row["balance"] = _balance(row)
		row["approver_name"] = get_fullname(row.custom_approver) if row.custom_approver else None
		row["payment"] = payments.get(row.name)
		if employee_balance:
			if row.employee not in balances:
				balances[row.employee] = get_advance_balance(row.employee)
			row["employee_balance"] = balances[row.employee]
	return rows


def _latest_payments(names: list[str]) -> dict:
	if not names:
		return {}
	pe = frappe.qb.DocType("Payment Entry")
	ref = frappe.qb.DocType("Payment Entry Reference")
	rows = (
		frappe.qb.from_(ref)
		.join(pe)
		.on(pe.name == ref.parent)
		.select(
			ref.reference_name,
			pe.name.as_("payment_entry"),
			pe.mode_of_payment,
			pe.reference_no,
			pe.reference_date,
			pe.posting_date,
		)
		.where((ref.reference_doctype == DOCTYPE) & ref.reference_name.isin(names) & (pe.docstatus == 1))
		.orderby(pe.posting_date)
		.orderby(pe.creation)
	).run(as_dict=True)
	# Ordered oldest first, so the latest payment wins.
	return {r.pop("reference_name"): r for r in rows}


def _summary(doc) -> dict:
	data = {f: doc.get(f) for f in ADVANCE_FIELDS}
	data["balance"] = _balance(data)
	return data
