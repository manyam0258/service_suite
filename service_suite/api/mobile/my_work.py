"""My Work: one inbox of everything waiting on the session user, across every department."""

import frappe
from frappe import _
from frappe.utils import strip_html

from service_suite.api.mobile import advance, expense
from service_suite.api.mobile.utils import page

INBOX_LIMIT = 100


@frappe.whitelist()
def inbox() -> dict:
	assigned = _assigned()
	approvals = _workflow_approvals() + _advance_approvals() + _claim_approvals()
	mentions = _mentions()
	return {
		"assigned": assigned,
		"approvals": approvals,
		"mentions": mentions,
		"counts": {"assigned": len(assigned), "approvals": len(approvals), "mentions": len(mentions)},
	}


@frappe.whitelist()
def team(search: str | None = None, start=0, limit=50) -> list[dict]:
	"""People who can be assigned work: enabled desk users, with their designation and department."""
	start, limit = page(start, limit)
	User = frappe.qb.DocType("User")
	Employee = frappe.qb.DocType("Employee")
	query = (
		frappe.qb.from_(User)
		.left_join(Employee)
		.on((Employee.user_id == User.name) & (Employee.status == "Active"))
		.select(
			User.name.as_("user"),
			User.full_name,
			User.user_image,
			Employee.designation,
			Employee.department,
		)
		.where(
			(User.enabled == 1)
			& (User.user_type == "System User")
			& User.name.notin(["Administrator", "Guest"])
		)
		.orderby(User.full_name)
		.limit(limit)
		.offset(start)
	)
	if search:
		like = f"%{search}%"
		query = query.where(User.full_name.like(like) | User.name.like(like))
	return query.run(as_dict=True)


def _assigned() -> list[dict]:
	rows = frappe.get_all(
		"ToDo",
		filters={"allocated_to": frappe.session.user, "status": "Open"},
		fields=[
			"name",
			"reference_type",
			"reference_name",
			"description",
			"date",
			"priority",
			"assigned_by",
			"assigned_by_full_name",
			"creation",
		],
		order_by="date is null, date asc, creation desc",
		limit_page_length=INBOX_LIMIT,
	)
	for row in rows:
		row.note = _note(row)
		row.title = _title(row.reference_type, row.reference_name)
	return rows


def _workflow_approvals() -> list[dict]:
	rows = frappe.get_list(
		"Workflow Action",
		filters={"status": "Open"},
		fields=["name", "reference_doctype", "reference_name", "workflow_state", "creation"],
		order_by="creation desc",
		limit_page_length=INBOX_LIMIT,
	)
	items = []
	for row in rows:
		if not frappe.has_permission(row.reference_doctype, "read", row.reference_name):
			continue
		items.append(
			{
				"kind": "workflow",
				"doctype": row.reference_doctype,
				"name": row.reference_name,
				"title": _title(row.reference_doctype, row.reference_name),
				"state": row.workflow_state,
				"since": row.creation,
			}
		)
	return items


def _advance_approvals() -> list[dict]:
	return [
		{
			"kind": "advance",
			"doctype": "Employee Advance",
			"name": row.name,
			"title": f"{row.employee_name}: {row.purpose or ''}".strip(": "),
			"amount": row.advance_amount,
			"state": row.custom_approval_status,
			"since": row.posting_date,
		}
		for row in advance.pending_approvals(limit=INBOX_LIMIT)
	]


def _claim_approvals() -> list[dict]:
	return [
		{
			"kind": "claim",
			"doctype": "Expense Claim",
			"name": row.name,
			"title": row.employee_name,
			"amount": row.total_claimed_amount,
			"state": row.approval_status,
			"since": row.posting_date,
		}
		for row in expense.claims_to_sanction(limit=INBOX_LIMIT)
	]


def _mentions() -> list[dict]:
	rows = frappe.get_all(
		"Notification Log",
		filters={"for_user": frappe.session.user, "type": "Mention", "read": 0},
		fields=["name", "document_type", "document_name", "subject", "from_user", "creation"],
		order_by="creation desc",
		limit_page_length=INBOX_LIMIT,
	)
	for row in rows:
		row.subject = strip_html(row.subject or "").strip()
	return rows


def _note(row) -> str:
	"""The assignment note, or "" when it is only Frappe's automatic "Assignment for <doctype> <name>"."""
	note = strip_html(row.pop("description") or "").strip()
	automatic = {
		f"Assignment for {row.reference_type} {row.reference_name}",
		_("Assignment for {0} {1}").format(_(row.reference_type), row.reference_name),
	}
	return "" if note in automatic else note


def _title(doctype: str | None, name: str | None) -> str | None:
	if not (doctype and name):
		return None
	title_field = frappe.get_meta(doctype).get_title_field()
	if title_field == "name":
		return name
	return frappe.db.get_value(doctype, name, title_field) or name
