"""Employee Advance: the desk follows the same steps as the Yathva Field app (OP-18).

An advance on a project is raised as "Pending Approval" and goes to the
project's manager, else to the employee's expense approver. Approving submits
it; accounts then pays it. The rules live here, so an advance raised on the
desk, in the app or over the API meets the same ones.

Advances without a project keep ERPNext's own flow, and so do drafts from
before these rules (blank approval status) until their project changes.
"""

import frappe
from frappe import _
from frappe.desk.form import assign_to
from frappe.utils import flt, fmt_money, get_fullname

from service_suite.api.mobile.utils import current_employee, has_any_role, money_approver

DOCTYPE = "Employee Advance"
PENDING = "Pending Approval"
APPROVED = "Approved"
REJECTED = "Rejected"

# Roles that may raise an advance for someone else, or approve any advance.
ADMIN_ROLES = ("System Manager", "HR Manager")
RAISE_FOR_OTHERS_ROLES = (*ADMIN_ROLES, "Projects Manager", "HR User")

APPROVAL_FIELDS = (
	"custom_approval_status",
	"custom_approver",
	"custom_approved_on",
	"custom_approval_remark",
)


def start_approval(doc, method=None):
	"""validate: an advance on a project waits for its approver.

	Only approve_advance decides. The approval fields are read-only on the form,
	but a request can still carry them, so every other save puts them back.
	"""
	if doc.flags.approval_decision:
		return
	before = doc.get_doc_before_save()
	for field in APPROVAL_FIELDS:
		doc.set(field, before.get(field) if before else None)

	project_changed = not before or (before.custom_project or None) != (doc.custom_project or None)
	waiting = doc.custom_approval_status == PENDING
	if doc.custom_approval_status == REJECTED or not (waiting or (project_changed and doc.custom_project)):
		return

	if flt(doc.advance_amount) <= 0:
		frappe.throw(_("Amount must be greater than zero."))
	if not (doc.purpose or "").strip():
		frappe.throw(_("Purpose is required."))
	if not doc.custom_project:
		frappe.throw(_("An advance that is waiting for approval must keep its project."))
	if not project_changed and before.employee == doc.employee:
		return

	if project_changed:
		_check_project_is_open(doc.custom_project)
	_check_can_raise(doc)
	approver = money_approver(doc.custom_project, doc.employee)
	if not approver:
		frappe.throw(
			_("No approver found. Set the Project Manager on {0} or the employee's Expense Approver.").format(
				doc.custom_project
			)
		)
	doc.custom_approval_status = PENDING
	doc.custom_approver = approver


def ask_approver(doc, method=None):
	"""on_update: put a waiting advance on its approver's list; ask again when the approver or amount changes."""
	if doc.docstatus != 0 or doc.custom_approval_status != PENDING:
		return
	before = doc.get_doc_before_save()
	asked = before if before and before.custom_approval_status == PENDING else None
	if asked:
		same_approver = asked.custom_approver == doc.custom_approver
		if (
			same_approver
			and asked.employee == doc.employee
			and flt(asked.advance_amount) == flt(doc.advance_amount)
		):
			return
		assign_to.set_status(
			DOCTYPE,
			doc.name,
			assign_to=asked.custom_approver,
			status="Cancelled",
			ignore_permissions=True,
		)
		if not same_approver:
			frappe.share.remove(
				DOCTYPE,
				doc.name,
				asked.custom_approver,
				flags={"ignore_permissions": True, "ignore_share_permission": True},
			)

	# The approver may hold no Employee Advance permission; share it with them
	# directly (the requester need not have share rights).
	if not frappe.has_permission(DOCTYPE, "read", doc=doc, user=doc.custom_approver):
		frappe.share.add_docshare(
			DOCTYPE,
			doc.name,
			doc.custom_approver,
			read=1,
			write=1,
			flags={"ignore_share_permission": True},
		)
	assign_to._add(
		{
			"assign_to": [doc.custom_approver],
			"doctype": DOCTYPE,
			"name": doc.name,
			"description": _("Approve advance of {0} for {1}").format(
				fmt_money(doc.advance_amount, currency=doc.currency), doc.employee_name
			),
		},
		ignore_permissions=True,
	)


def check_approval_before_submit(doc, method=None):
	status = doc.get("custom_approval_status")
	if status == PENDING:
		frappe.throw(
			_("Advance {0} is waiting for the project manager's approval.").format(doc.name),
			title=_("Approval Pending"),
		)
	if status == REJECTED:
		frappe.throw(
			_("Advance {0} was rejected and cannot be submitted.").format(doc.name), title=_("Rejected")
		)


def set_form_state(doc, method=None):
	"""onload: lets the desk form name the approver and offer Approve and Reject to whoever may decide."""
	if not doc.get("custom_approval_status"):
		return
	doc.set_onload("approver_name", get_fullname(doc.custom_approver) if doc.custom_approver else None)
	doc.set_onload(
		"can_approve",
		doc.docstatus == 0 and doc.custom_approval_status == PENDING and not approval_refusal(doc),
	)


def approval_refusal(doc) -> str | None:
	"""Why the session user may not decide on this advance; None when they may."""
	user = frappe.session.user
	if frappe.db.get_value("Employee", doc.employee, "user_id") == user:
		return _("You cannot approve your own advance.")
	if user == doc.custom_approver or _manages(doc.custom_project) or has_any_role(*ADMIN_ROLES):
		return None
	return _("Only the project manager can approve this advance.")


def _check_project_is_open(project: str) -> None:
	status = frappe.db.get_value("Project", project, "status")
	if status != "Open":
		frappe.throw(
			_("Project {0} is {1}; advances can only be raised on open projects.").format(project, status)
		)


def _check_can_raise(doc) -> None:
	"""Anyone may raise their own advance; the project's manager (or HR) raises one for someone else."""
	me = current_employee(required=False)
	if me and me.name == doc.employee:
		return
	if not (_manages(doc.custom_project) or has_any_role(*RAISE_FOR_OTHERS_ROLES)):
		frappe.throw(
			_("Only the project manager can raise an advance for another employee."), frappe.PermissionError
		)


def _manages(project: str | None) -> bool:
	if not project:
		return False
	return frappe.db.get_value("Project", project, "custom_project_manager") == frappe.session.user
