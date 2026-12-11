"""The Project Manager role (OP-1) and claims sanctioned by the project's manager (OP-11)."""

import frappe

from service_suite.overrides.expense_claim import set_project_approver
from service_suite.project_manager import ROLE, ensure_role, users_query
from service_suite.tests.test_mobile_api import ENGINEER, MANAGER, MobileTestCase, make_user

ONLY_PM = "ss-test-only-pm@example.com"
NOT_PM = "ss-test-not-pm@example.com"


class TestProjectManagerRole(MobileTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_role()
		make_user(ONLY_PM, ["Employee", ROLE])
		make_user(NOT_PM, ["Employee", "Projects User"])
		cls.own = cls.make_project(ONLY_PM)
		cls.other = cls.make_project(MANAGER)
		cls.own_task = cls.make_task(cls.own)
		cls.other_task = cls.make_task(cls.other)

	@classmethod
	def make_project(cls, manager):
		return (
			frappe.get_doc(
				{
					"doctype": "Project",
					"project_name": f"_Test PM Role {frappe.generate_hash(length=6)}",
					"company": cls.company,
					"custom_project_manager": manager,
				}
			)
			.insert()
			.name
		)

	@classmethod
	def make_task(cls, project):
		return (
			frappe.get_doc({"doctype": "Task", "subject": "_Test PM task", "project": project}).insert().name
		)

	def test_manager_must_have_the_role(self):
		project = frappe.get_doc(
			{
				"doctype": "Project",
				"project_name": f"_Test PM Role {frappe.generate_hash(length=6)}",
				"company": self.company,
				"custom_project_manager": NOT_PM,
			}
		)
		self.assertRaises(frappe.ValidationError, project.insert)

		# Projects saved before the role keep saving while the manager stays the same.
		frappe.db.set_value("Project", self.other, "custom_project_manager", NOT_PM)
		doc = frappe.get_doc("Project", self.other)
		doc.notes = "Edited"
		doc.save()
		doc.custom_project_manager = ONLY_PM
		doc.save()
		frappe.db.set_value("Project", self.other, "custom_project_manager", MANAGER)

	def test_field_lists_only_project_managers(self):
		users = [row[0] for row in users_query("User", "ss-test", "name", 0, 50, {})]
		self.assertIn(ONLY_PM, users)
		self.assertIn(MANAGER, users)
		self.assertNotIn(NOT_PM, users)

	def test_role_alone_sees_own_projects_and_tasks(self):
		frappe.set_user(ONLY_PM)
		projects = frappe.get_list("Project", pluck="name", limit_page_length=0)
		self.assertIn(self.own, projects)
		self.assertNotIn(self.other, projects)
		tasks = frappe.get_list("Task", pluck="name", limit_page_length=0)
		self.assertIn(self.own_task, tasks)
		self.assertNotIn(self.other_task, tasks)
		self.assertTrue(frappe.has_permission("Project", "write", doc=self.own))
		self.assertFalse(frappe.has_permission("Project", "read", doc=self.other))
		self.assertTrue(frappe.has_permission("Task", "write", doc=self.own_task))
		self.assertFalse(frappe.has_permission("Task", "read", doc=self.other_task))
		# Bill capture needs to pick accounts, not read the chart of accounts.
		self.assertTrue(frappe.has_permission("Account", "select"))
		self.assertFalse(frappe.has_permission("Account", "read"))

	def test_projects_user_still_sees_everything(self):
		frappe.set_user(NOT_PM)
		projects = frappe.get_list("Project", pluck="name", limit_page_length=0)
		self.assertIn(self.own, projects)
		self.assertIn(self.other, projects)

	def test_project_claims_go_to_the_projects_manager(self):
		claim = frappe._dict(
			docstatus=0, approval_status="Draft", project=self.other, employee=None, expense_approver=ENGINEER
		)
		set_project_approver(claim)
		self.assertEqual(claim.expense_approver, MANAGER)

		# Claims without a project, or already sanctioned, are left alone.
		claim = frappe._dict(docstatus=0, approval_status="Draft", project=None, expense_approver=ENGINEER)
		set_project_approver(claim)
		self.assertEqual(claim.expense_approver, ENGINEER)
		claim = frappe._dict(
			docstatus=1, approval_status="Approved", project=self.other, expense_approver=ENGINEER
		)
		set_project_approver(claim)
		self.assertEqual(claim.expense_approver, ENGINEER)
