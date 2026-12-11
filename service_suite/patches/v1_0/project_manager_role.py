"""Create the Project Manager role and give it to everyone who manages a project now (OP-1)."""

import frappe

from service_suite.project_manager import ROLE, ensure_role


def execute():
	ensure_role()
	managers = frappe.get_all(
		"Project",
		filters={"custom_project_manager": ["is", "set"]},
		pluck="custom_project_manager",
		distinct=True,
	)
	for user in managers:
		if user in ("Administrator", "Guest") or not frappe.db.get_value("User", user, "enabled"):
			continue
		if ROLE not in frappe.get_roles(user):
			frappe.get_doc("User", user).add_roles(ROLE)
