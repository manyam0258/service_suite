"""Fill Project Manager on existing projects where the assignment is unambiguous.

Projects are assigned with ToDos. Where exactly one person is assigned, that
person is the manager. Projects with several assignees are left blank for a
person to decide; they are listed in the Error Log.
"""

import frappe
from frappe.utils.fixtures import sync_fixtures


def execute():
	# Migrate syncs fixtures after patches; this patch needs the new field now.
	sync_fixtures("service_suite")
	rows = frappe.db.sql(
		"""
		SELECT reference_name AS project, GROUP_CONCAT(DISTINCT allocated_to) AS users,
			COUNT(DISTINCT allocated_to) AS n
		FROM `tabToDo`
		WHERE reference_type = 'Project' AND status != 'Cancelled'
		GROUP BY reference_name
		""",
		as_dict=True,
	)
	enabled = set(frappe.get_all("User", filters={"enabled": 1}, pluck="name"))
	ambiguous = []
	managers = dict(frappe.get_all("Project", fields=["name", "custom_project_manager"], as_list=True))
	for row in rows:
		if row.project not in managers or managers[row.project]:
			continue  # deleted project, or manager already set
		if row.n == 1 and row.users in enabled:
			frappe.db.set_value(
				"Project", row.project, "custom_project_manager", row.users, update_modified=False
			)
		else:
			ambiguous.append(f"{row.project}: {row.users}")

	if ambiguous:
		frappe.log_error(
			title="Service Suite: set Project Manager by hand",
			message="These projects have several assignees, so no manager was set:\n" + "\n".join(ambiguous),
		)
