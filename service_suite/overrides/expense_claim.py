"""Expense Claim: the desk follows the same steps as the Yathva Field app (OP-11, OP-18).

A claim on a project is a draft that goes to the project's manager, who approves
or rejects it. HRMS shares a claim with its expense approver (with submit
rights), so the manager needs no further role. Each line has an amount, and a
receipt above the limit in Field App Settings. Nobody decides on their own
claim, and a rejection says why.

Claims without a project keep HRMS's own flow.
"""

import frappe
from frappe import _
from frappe.utils import flt, fmt_money

from service_suite.api.mobile.utils import money_approver, receipt_required_above
from service_suite.overrides import dimensions

DOCTYPE = "Expense Claim"


def fit_advances(doc, method=None):
	"""before_validate: a decided claim takes from its advances only what they can give.

	Rejected: nothing, so they stay open. HRMS sets the sanctioned amounts to zero and
	then refuses the claim because its advances exceed them (DV-27).
	Approved: what they still have. Claims can wait on the same advance; once one was
	approved, HRMS refused the next, and its approver can't change the amount (DV-31).
	What the advance no longer covers is paid to the employee.
	"""
	if doc.approval_status == "Rejected":
		for row in doc.get("advances") or []:
			row.allocated_amount = 0
	elif doc.docstatus == 1 and doc.project:
		for row in doc.get("advances") or []:
			_take_what_is_left(doc, row)


def _take_what_is_left(doc, row) -> None:
	paid, claimed, returned = frappe.db.get_value(
		"Employee Advance", row.employee_advance, ["paid_amount", "claimed_amount", "return_amount"]
	)
	left = max(flt(paid) - flt(claimed) - flt(returned), 0)
	if flt(row.allocated_amount) <= left:
		return
	currency = frappe.get_cached_value("Company", doc.company, "default_currency")
	doc.add_comment(
		"Info",
		_(
			"took {0} from advance {1} instead of {2}, all it had left. The rest is paid to the employee."
		).format(
			fmt_money(left, currency=currency),
			row.employee_advance,
			fmt_money(row.allocated_amount, currency=currency),
		),
	)
	row.allocated_amount = left


def take_advances_project(doc, method=None):
	"""validate, before the dimensions: a claim that spends a project's advance belongs to that project."""
	if doc.docstatus != 0 or doc.project:
		return
	advances = [row.employee_advance for row in doc.get("advances") or [] if flt(row.allocated_amount)]
	if not advances:
		return
	projects = set(
		frappe.get_all(
			"Employee Advance",
			filters={"name": ["in", advances], "custom_project": ["is", "set"]},
			pluck="custom_project",
		)
	)
	if len(projects) == 1:
		doc.project = projects.pop()


def set_project_approver(doc, method=None):
	"""validate: the project's manager decides, whoever was picked by hand."""
	if doc.docstatus != 0 or doc.approval_status != "Draft" or not doc.project:
		return
	approver = money_approver(doc.project, doc.employee)
	if approver:
		doc.expense_approver = approver


def unshare_previous_approver(doc, method=None):
	"""validate: when the approver changes, take the claim back from the previous one.

	HRMS does this after saving, but with the user's own rights: staff may not
	delete a share, so they could not move their draft to another project.
	"""
	before = doc.get_doc_before_save()
	previous = before and before.expense_approver
	if previous and previous != doc.expense_approver:
		frappe.share.remove(
			DOCTYPE, doc.name, previous, flags={"ignore_permissions": True, "ignore_share_permission": True}
		)


def check_lines(doc, method=None):
	"""validate: the app's checks on every new or changed line of a project's claim.

	Lines saved before this rule are left alone, so those claims can still be decided.
	"""
	if not doc.project:
		return
	before = doc.get_doc_before_save()
	saved = {row.name: row for row in before.expenses} if before and before.project == doc.project else {}
	limit = receipt_required_above()
	for row in doc.expenses:
		old = saved.get(row.name)
		if (
			old
			and flt(old.amount) == flt(row.amount)
			and (old.custom_receipt or None) == (row.custom_receipt or None)
		):
			continue
		if flt(row.amount) <= 0:
			frappe.throw(_("Line {0}: amount must be greater than zero.").format(row.idx))
		if flt(row.amount) > limit and not (
			row.custom_receipt and frappe.db.exists("File", {"file_url": row.custom_receipt})
		):
			frappe.throw(
				_("Line {0}: a receipt photo is required for amounts above {1}.").format(row.idx, limit)
			)


def check_decision(doc, method=None):
	"""before_submit: submitting a project's claim is the decision on it."""
	if not doc.project:
		return
	if _is_own(doc):
		frappe.throw(_("You cannot sanction your own claim."), frappe.PermissionError)
	if doc.approval_status == "Rejected" and not doc.flags.rejection_reason:
		frappe.throw(_("Please give a reason for rejecting."))


def set_form_state(doc, method=None):
	"""onload: lets the desk form name the approver and offer Approve and Reject to whoever may decide."""
	if doc.docstatus != 0 or not doc.project:
		return
	doc.set_onload("project_approver", money_approver(doc.project, doc.employee))
	if doc.expense_approver:
		doc.set_onload("approver_name", frappe.utils.get_fullname(doc.expense_approver))
	doc.set_onload("can_sanction", may_sanction(doc))


def may_sanction(doc) -> bool:
	"""The claim's approver, or anyone who may submit claims; never the claimant."""
	if _is_own(doc):
		return False
	return doc.expense_approver == frappe.session.user or bool(doc.has_permission("submit"))


def _is_own(doc) -> bool:
	return frappe.db.get_value("Employee", doc.employee, "user_id") == frappe.session.user


@frappe.whitelist()
def get_expense_claim(
	employee_name, company, employee_advance_name, posting_date, paid_amount, claimed_amount, return_amount
):
	"""Replaces HRMS's "Create > Expense Claim" on a paid advance (override_whitelisted_methods).

	HRMS marks the claim as already paid, which needs a Mode of Payment that staff
	may not read. On a project's advance the claim is made as the app makes it:
	on that project, for its manager to approve, with any excess to be reimbursed.
	"""
	from hrms.hr.doctype.expense_claim.expense_claim import get_expense_claim as hrms_get_expense_claim

	claim = hrms_get_expense_claim(
		employee_name,
		company,
		employee_advance_name,
		posting_date,
		paid_amount,
		claimed_amount,
		return_amount,
	)
	advance = frappe.get_doc("Employee Advance", employee_advance_name)
	advance.check_permission("read")
	if advance.custom_project:
		claim.is_paid = 0
		claim.project = advance.custom_project
		claim.cost_center = frappe.db.get_value("Project", claim.project, "cost_center") or claim.cost_center
		claim.expense_approver = money_approver(claim.project, employee_name)
		claim.set_onload("project_approver", claim.expense_approver)
		dimensions.apply(claim)
	return claim
