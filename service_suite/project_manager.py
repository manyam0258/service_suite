"""The Project Lead role (OP-1).

Named "Project Lead" so it is not confused with ERPNext's "Projects Manager".
A project lead is the person set as a project's manager. They run their own
projects: on the desk they see and edit those projects and their tasks; in the
app they capture supplier bills, approve their team's advances and sanction their
team's expense claims (HRMS shares each claim with its approver). Only users with
this role can be set as a project's manager.

Users who also have Projects User or Projects Manager keep seeing every project.
"""

import frappe
from frappe import _
from frappe.permissions import add_permission, update_permission_property

from service_suite.api.mobile.utils import has_any_role

ROLE = "Project Lead"
# Roles that already see every project and task.
SEES_ALL_PROJECTS = ("Projects User", "Projects Manager", "System Manager")

# Who may do what on a project, in the app and on the desk. Besides these roles, a
# project's own manager plans it and sees its money.
PLANNER_ROLES = ("Projects Manager", "System Manager")
MONEY_ROLES = ("Projects Manager", "Accounts User", "Accounts Manager", "Sales Manager", "System Manager")
BILLING_ROLES = ("Accounts User", "Accounts Manager", "System Manager")
# Who hands a Sales Order over to projects (creates its Project).
HANDOVER_ROLES = ("Sales User", "Sales Manager", "Projects Manager", "System Manager")

PERMISSIONS = {
	"Project": ("read", "write", "create", "report", "print", "email"),
	"Task": ("read", "write", "create", "report", "print", "email"),
	# Capturing a supplier bill checks the expense account.
	"Account": ("select",),
}
RIGHTS = (
	"select",
	"read",
	"write",
	"create",
	"delete",
	"submit",
	"cancel",
	"report",
	"print",
	"email",
	"share",
	"export",
	"import",
)


def ensure_role():
	"""Create the role and its desk permissions. Safe to run again (install, patch)."""
	if not frappe.db.exists("Role", ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 1}).insert(
			ignore_permissions=True
		)
	for doctype, ptypes in PERMISSIONS.items():
		if not frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": ROLE, "permlevel": 0}):
			add_permission(doctype, ROLE, 0, ptype=ptypes[0])
		for ptype in RIGHTS:
			update_permission_property(doctype, ROLE, 0, ptype, int(ptype in ptypes))


def validate_manager(user: str) -> None:
	if ROLE not in frappe.get_roles(user):
		frappe.throw(
			_("{0} can't manage projects yet: give them the {1} role first.").format(user, ROLE),
			title=_("Not a Project Lead"),
		)


def can_plan(project) -> bool:
	return bool(project.has_permission("write")) and (
		project.get("custom_project_manager") == frappe.session.user or has_any_role(*PLANNER_ROLES)
	)


def check_planner(project) -> None:
	if not can_plan(project):
		frappe.throw(_("Only the project manager can plan this project."), frappe.PermissionError)


def can_see_money(project) -> bool:
	return project.get("custom_project_manager") == frappe.session.user or has_any_role(*MONEY_ROLES)


def check_biller() -> None:
	if not has_any_role(*BILLING_ROLES):
		frappe.throw(_("Only accounts staff can record Tally billing."), frappe.PermissionError)


def check_handover() -> None:
	if not has_any_role(*HANDOVER_ROLES):
		frappe.throw(
			_("Only sales staff and project managers create projects from orders."), frappe.PermissionError
		)


def own_projects_only(user: str | None = None) -> bool:
	roles = frappe.get_roles(user or frappe.session.user)
	return ROLE in roles and not any(role in roles for role in SEES_ALL_PROJECTS)


def project_query_conditions(user=None):
	user = user or frappe.session.user
	if not own_projects_only(user):
		return ""
	return f"`tabProject`.`custom_project_manager` = {frappe.db.escape(user)}"


def task_query_conditions(user=None):
	user = user or frappe.session.user
	if not own_projects_only(user):
		return ""
	return (
		"`tabTask`.`project` in (select `name` from `tabProject`"
		f" where `custom_project_manager` = {frappe.db.escape(user)})"
	)


def has_project_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if not own_projects_only(user) or ptype == "create":
		return None
	return doc.get("custom_project_manager") == user


def has_task_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if not own_projects_only(user) or (ptype == "create" and not doc.get("project")):
		return None
	project = doc.get("project")
	return bool(project) and frappe.db.get_value("Project", project, "custom_project_manager") == user


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def users_query(doctype, txt, searchfield, start, page_len, filters):
	"""Enabled users with the Project Lead role, for the Project Manager field."""
	return frappe.db.sql(
		"""
		select u.name, u.full_name
		from `tabUser` u
		join `tabHas Role` r on r.parent = u.name and r.parenttype = 'User' and r.role = %(role)s
		where u.enabled = 1 and (u.name like %(txt)s or u.full_name like %(txt)s)
		order by u.full_name
		limit %(start)s, %(page_len)s
		""",
		{"role": ROLE, "txt": f"%{txt}%", "start": start, "page_len": page_len},
	)
