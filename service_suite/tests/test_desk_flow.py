"""The desk follows the app's steps (OP-18, OP-19): the same approvals, checks and limits.

Documents are saved here as the desk form saves them: plain inserts and saves by
users with only the roles they would have, not through the app's endpoints.
"""

import frappe
from frappe.desk.form.load import run_onload
from frappe.utils import add_days, flt, today

from service_suite.api.mobile import advance
from service_suite.overrides.employee_advance import APPROVED, PENDING, REJECTED
from service_suite.tests.test_mobile_api import (
	ACCOUNTS,
	ENGINEER,
	MANAGER,
	OUTSIDER,
	MobileTestCase,
	any_record,
	make_employee,
	make_user,
	upload,
)

SECOND_MANAGER = "ss-test-manager-2@example.com"


class DeskTestCase(MobileTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_user(SECOND_MANAGER, ["Employee", "Projects User", "Project Lead"])
		cls.cost_center = frappe.get_cached_value("Company", cls.company, "cost_center")
		cls.second_project = cls.make_project(custom_project_manager=SECOND_MANAGER)

	@classmethod
	def make_project(cls, **values):
		return (
			frappe.get_doc(
				{
					"doctype": "Project",
					"project_name": f"_Test Desk {frappe.generate_hash(length=6)}",
					"company": cls.company,
					"custom_project_manager": MANAGER,
					"cost_center": cls.cost_center,
					**values,
				}
			)
			.insert()
			.name
		)

	def opened(self, doctype, name, user):
		"""The document as the desk form loads it for this user."""
		frappe.set_user(user)
		doc = frappe.get_doc(doctype, name)
		run_onload(doc)
		return doc

	def open_todos(self, doctype, name):
		return {
			row.allocated_to: row.description
			for row in frappe.get_all(
				"ToDo",
				filters={"reference_type": doctype, "reference_name": name, "status": "Open"},
				fields=["allocated_to", "description"],
			)
		}


class TestDeskAdvance(DeskTestCase):
	def new_advance(self, user=ENGINEER, **values):
		frappe.set_user(user)
		return frappe.get_doc(
			{
				"doctype": "Employee Advance",
				"employee": self.engineer,
				"company": self.company,
				"posting_date": today(),
				"currency": frappe.get_cached_value("Company", self.company, "default_currency"),
				"exchange_rate": 1,
				"purpose": "Site travel",
				"advance_amount": 1000,
				"advance_account": frappe.get_cached_value(
					"Company", self.company, "default_employee_advance_account"
				),
				"custom_project": self.project,
				**values,
			}
		)

	def test_project_advance_waits_for_the_projects_manager(self):
		name = self.new_advance().insert().name
		doc = self.opened("Employee Advance", name, ENGINEER)
		self.assertEqual((doc.custom_approval_status, doc.custom_approver), (PENDING, MANAGER))
		self.assertFalse(doc.get_onload("can_approve"))
		self.assertEqual(doc.get_onload("approver_name"), frappe.utils.get_fullname(MANAGER))
		self.assertEqual(list(self.open_todos("Employee Advance", name)), [MANAGER])

		# an Expense Approver may submit advances, but not one the manager hasn't approved
		frappe.set_user(ACCOUNTS)
		self.assertRaises(frappe.ValidationError, frappe.get_doc("Employee Advance", name).submit)

		# the manager has no role on advances: it is shared with them, with the buttons
		doc = self.opened("Employee Advance", name, MANAGER)
		doc.check_permission("read")
		self.assertTrue(doc.get_onload("can_approve"))
		self.assertIn(name, [row.name for row in advance.pending_approvals()])
		advance.approve_advance(name, "approve", modified=str(doc.modified))
		doc = self.opened("Employee Advance", name, MANAGER)
		self.assertEqual((doc.docstatus, doc.custom_approval_status), (1, APPROVED))
		self.assertFalse(doc.get_onload("can_approve"))
		self.assertFalse(self.open_todos("Employee Advance", name))

		frappe.set_user(ACCOUNTS)
		self.assertIn(name, [row.name for row in advance.advances_to_pay(limit=100)])

	def test_approval_cannot_be_written_by_hand(self):
		forged = {
			"custom_approval_status": APPROVED,
			"custom_approver": ENGINEER,
			"custom_approval_remark": "ok",
		}
		doc = self.new_advance(**forged).insert()
		self.assertEqual(
			(doc.custom_approval_status, doc.custom_approver, doc.custom_approval_remark),
			(PENDING, MANAGER, None),
		)
		frappe.set_user(ACCOUNTS)
		doc = frappe.get_doc("Employee Advance", doc.name)
		doc.update(forged)
		self.assertRaises(frappe.ValidationError, doc.submit)

		# nor skipped by saving and submitting in one go
		frappe.set_user("Administrator")
		self.assertRaises(
			frappe.ValidationError, self.new_advance("Administrator", docstatus=1, **forged).insert
		)

	def test_without_a_project_erpnexts_flow_stays(self):
		doc = self.new_advance(custom_project=None).insert()
		self.assertFalse(doc.custom_approval_status)
		self.assertFalse(self.open_todos("Employee Advance", doc.name))
		frappe.set_user(ACCOUNTS)
		doc = frappe.get_doc("Employee Advance", doc.name)
		doc.submit()
		self.assertEqual(doc.docstatus, 1)

	def test_drafts_from_before_the_rule(self):
		def old_draft():
			name = self.new_advance().insert().name
			frappe.db.set_value(
				"Employee Advance", name, {"custom_approval_status": "", "custom_approver": None}
			)
			return name

		frappe.set_user(ENGINEER)
		first, second = old_draft(), old_draft()
		frappe.set_user(ACCOUNTS)
		frappe.get_doc("Employee Advance", first).submit()
		self.assertEqual(frappe.db.get_value("Employee Advance", first, "docstatus"), 1)

		# moved to another project: that project's manager approves
		frappe.set_user(ENGINEER)
		doc = frappe.get_doc("Employee Advance", second)
		doc.custom_project = self.second_project
		doc.save()
		self.assertEqual((doc.custom_approval_status, doc.custom_approver), (PENDING, SECOND_MANAGER))

	def test_the_apps_checks(self):
		frappe.set_user("Administrator")
		closed = self.make_project()
		frappe.db.set_value("Project", closed, "status", "Completed")
		for values, message in (
			({"advance_amount": 0}, "greater than zero"),
			({"purpose": " "}, "Purpose is required"),
			({"custom_project": closed}, "open projects"),
		):
			with self.subTest(message):
				self.assertRaisesRegex(frappe.ValidationError, message, self.new_advance(**values).insert)

		# for someone else: the project's manager, not a colleague
		frappe.set_user("Administrator")
		outsider_advance = self.new_advance(OUTSIDER)
		outsider_advance.flags.ignore_permissions = True  # past the Employee limits, to reach our own check
		self.assertRaisesRegex(frappe.PermissionError, "Only the project manager", outsider_advance.insert)
		doc = self.new_advance(MANAGER)
		doc.insert(ignore_permissions=True)
		self.assertEqual(doc.custom_approver, MANAGER)

	def test_approver_follows_the_project_and_amount(self):
		doc = self.new_advance().insert()
		doc.advance_amount = 2500
		doc.save()
		self.assertIn("2,500", self.open_todos("Employee Advance", doc.name)[MANAGER])

		doc.custom_project = self.second_project
		doc.save()
		self.assertEqual(doc.custom_approver, SECOND_MANAGER)
		self.assertEqual(list(self.open_todos("Employee Advance", doc.name)), [SECOND_MANAGER])
		self.assertFalse(frappe.has_permission("Employee Advance", "read", doc.name, user=MANAGER))
		self.assertTrue(frappe.has_permission("Employee Advance", "read", doc.name, user=SECOND_MANAGER))
		frappe.set_user(MANAGER)
		self.assertRaises(frappe.PermissionError, advance.approve_advance, doc.name, "approve")

		frappe.set_user(ENGINEER)
		doc.custom_project = None
		self.assertRaises(frappe.ValidationError, doc.save)

	def test_decision_on_a_changed_advance_is_refused(self):
		doc = self.new_advance().insert()
		seen = str(frappe.db.get_value("Employee Advance", doc.name, "modified"))
		doc.advance_amount = 9000
		doc.save()
		frappe.db.set_value(
			"Employee Advance", doc.name, "modified", add_days(doc.modified, 1), update_modified=False
		)
		frappe.set_user(MANAGER)
		self.assertRaises(
			frappe.TimestampMismatchError, advance.approve_advance, doc.name, "approve", modified=seen
		)

	def test_rejected_stays_rejected(self):
		name = self.new_advance().insert().name
		frappe.set_user(MANAGER)
		self.assertRaises(frappe.ValidationError, advance.approve_advance, name, "reject")
		advance.approve_advance(name, "reject", "Use the company vehicle")
		frappe.set_user(ENGINEER)
		doc = frappe.get_doc("Employee Advance", name)
		doc.advance_amount = 500
		doc.save()
		self.assertEqual(
			(doc.custom_approval_status, doc.custom_approval_remark), (REJECTED, "Use the company vehicle")
		)
		self.assertFalse(self.open_todos("Employee Advance", name))
		frappe.set_user(ACCOUNTS)
		self.assertRaises(frappe.ValidationError, frappe.get_doc("Employee Advance", name).submit)
