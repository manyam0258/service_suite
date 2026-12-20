"""The desk follows the app's steps (OP-18, OP-19): the same approvals, checks and limits.

Documents are saved here as the desk form saves them: plain inserts and saves by
users with only the roles they would have, not through the app's endpoints.
"""

import json

import frappe
from frappe.desk.desktop import get_desktop_page, get_workspace_sidebar_items
from frappe.desk.form.load import run_onload
from frappe.desk.query_report import run as run_report
from frappe.permissions import add_user_permission
from frappe.utils import add_days, flt, getdate, today

from service_suite.api import desk
from service_suite.api.mobile import advance, checkin, expense, project, purchase, tasks, vehicle
from service_suite.api.mobile.utils import receipt_required_above
from service_suite.overrides import dimensions
from service_suite.overrides.employee_advance import APPROVED, PENDING, REJECTED
from service_suite.overrides.expense_claim import get_expense_claim
from service_suite.overrides.project import create_task_from_row
from service_suite.overrides.project_class import SERVICE_QTY, TALLY_FIELDS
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
from service_suite.tests.test_mobile_project import order_without_project

SECOND_MANAGER = "ss-test-manager-2@example.com"
BILLER = "ss-test-biller@example.com"
PROJECTS_MANAGER = "ss-test-projects-manager@example.com"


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

	def paid_advance(self, amount, project):
		"""A paid advance of the engineer's; without a project when that is None."""
		project_manager = (
			frappe.db.get_value("Project", project, "custom_project_manager") if project else None
		)
		frappe.set_user(ENGINEER)
		doc = frappe.get_doc(
			{
				"doctype": "Employee Advance",
				"employee": self.engineer,
				"company": self.company,
				"posting_date": today(),
				"currency": frappe.get_cached_value("Company", self.company, "default_currency"),
				"exchange_rate": 1,
				"purpose": "Site travel",
				"advance_amount": amount,
				"custom_project": project,
			}
		).insert()
		if project:
			frappe.set_user(project_manager)
			advance.approve_advance(doc.name, "approve")
		else:
			frappe.set_user(ACCOUNTS)
			frappe.get_doc("Employee Advance", doc.name).submit()
		frappe.set_user(ACCOUNTS)
		advance.pay_advance(doc.name, "Cash")
		return doc.name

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


class TestDeskClaim(DeskTestCase):
	def setUp(self):
		super().setUp()
		self.limit = receipt_required_above()
		self.expense_type = any_record("Expense Claim Type")

	def new_claim(self, *lines, user=ENGINEER, employee=None, **values):
		"""A claim as typed on the desk form; each line is an amount, or (amount, receipt)."""
		frappe.set_user(user)
		doc = frappe.get_doc(
			{
				"doctype": "Expense Claim",
				"employee": employee or self.engineer,
				"company": self.company,
				"posting_date": today(),
				"approval_status": "Draft",
				"project": self.project,
				# what HRMS's approver field offers; on a project the manager decides instead
				"expense_approver": ACCOUNTS,
				**values,
			}
		)
		for line in lines:
			amount, receipt = line if isinstance(line, tuple) else (line, None)
			doc.append(
				"expenses",
				{
					"expense_date": today(),
					"expense_type": self.expense_type,
					"amount": amount,
					"sanctioned_amount": amount,
					"custom_receipt": receipt,
				},
			)
		return doc

	def test_project_claim_goes_to_the_projects_manager(self):
		name = self.new_claim(100).insert().name
		doc = self.opened("Expense Claim", name, ENGINEER)
		self.assertEqual((doc.docstatus, doc.expense_approver), (0, MANAGER))
		self.assertEqual(doc.get_onload("approver_name"), frappe.utils.get_fullname(MANAGER))
		self.assertFalse(doc.get_onload("can_sanction"))
		# staff can't choose ledgers, so the form leaves them out
		self.assertEqual(
			doc.payable_account,
			frappe.get_cached_value("Company", self.company, "default_expense_claim_payable_account"),
		)

		doc = self.opened("Expense Claim", name, MANAGER)
		doc.check_permission("read")
		self.assertTrue(doc.get_onload("can_sanction"))
		out = expense.sanction_claim(name, "approve", modified=str(doc.modified))
		self.assertEqual((out["docstatus"], out["approval_status"]), (1, "Approved"))
		self.assertNotIn("can_sanction", self.opened("Expense Claim", name, MANAGER).get_onload())

	def test_receipt_above_the_limit(self):
		over = self.limit + 150
		for lines, message in (
			([100, over], "Line 2: a receipt photo is required"),
			([(over, "/private/files/not-uploaded.jpg")], "a receipt photo is required"),
			([0], "greater than zero"),
		):
			with self.subTest(message):
				self.assertRaisesRegex(frappe.ValidationError, message, self.new_claim(*lines).insert)

		frappe.set_user(ENGINEER)
		receipt = upload()
		doc = self.new_claim(100, (over, receipt)).insert()
		doc.expenses[0].amount = doc.expenses[0].sanctioned_amount = over
		self.assertRaisesRegex(frappe.ValidationError, "Line 1: a receipt photo", doc.save)
		doc.reload()
		doc.expenses[1].custom_receipt = None
		self.assertRaisesRegex(frappe.ValidationError, "Line 2: a receipt photo", doc.save)

	def test_claims_from_before_the_rule(self):
		over = self.limit + 150
		doc = self.new_claim(100).insert()
		row = doc.expenses[0].name
		frappe.db.set_value("Expense Claim Detail", row, {"amount": over, "sanctioned_amount": over})

		# still editable, and the manager can still decide
		doc.reload()
		doc.remark = "Bills are with accounts"
		doc.save()
		# but a changed line, or another project, needs the receipt
		doc.expenses[0].amount = doc.expenses[0].sanctioned_amount = over + 1
		self.assertRaisesRegex(frappe.ValidationError, "a receipt photo", doc.save)
		doc.reload()
		doc.project = self.second_project
		self.assertRaisesRegex(frappe.ValidationError, "a receipt photo", doc.save)

		frappe.set_user(MANAGER)
		self.assertEqual(expense.sanction_claim(doc.name, "approve")["docstatus"], 1)

	def test_moving_a_claim_to_another_project(self):
		doc = self.new_claim(100).insert()
		doc.project = self.second_project
		doc.save()
		self.assertEqual(doc.expense_approver, SECOND_MANAGER)
		self.assertTrue(frappe.has_permission("Expense Claim", "read", doc.name, user=SECOND_MANAGER))
		self.assertFalse(frappe.has_permission("Expense Claim", "read", doc.name, user=MANAGER))
		frappe.set_user(MANAGER)
		self.assertRaises(frappe.PermissionError, expense.sanction_claim, doc.name, "approve")

	def test_claim_that_spends_a_projects_advance_belongs_to_it(self):
		adv = self.paid_advance(1000, self.second_project)
		doc = self.new_claim(100, project=None)
		doc.append("advances", {"employee_advance": adv, "allocated_amount": 100})
		doc.insert()
		self.assertEqual((doc.project, doc.expense_approver), (self.second_project, SECOND_MANAGER))
		self.assertEqual(doc.cost_center, self.cost_center)

	def test_without_a_project_hrms_flow_stays(self):
		doc = self.new_claim(self.limit + 150, project=None, cost_center=self.cost_center).insert()
		self.assertFalse(doc.project)
		self.assertEqual(doc.expense_approver, ACCOUNTS)
		doc = self.opened("Expense Claim", doc.name, ACCOUNTS)
		self.assertNotIn("can_sanction", doc.get_onload())
		doc.approval_status = "Approved"
		doc.submit()
		self.assertEqual(doc.docstatus, 1)

	def test_nobody_decides_on_their_own_claim(self):
		own = frappe.db.get_value("Employee", {"user_id": ACCOUNTS}, "name")
		name = self.new_claim(100, user=ACCOUNTS, employee=own).insert().name
		doc = self.opened("Expense Claim", name, ACCOUNTS)
		self.assertFalse(doc.get_onload("can_sanction"))
		doc.approval_status = "Approved"
		self.assertRaisesRegex(frappe.PermissionError, "your own claim", doc.submit)
		self.assertRaises(frappe.PermissionError, expense.sanction_claim, name, "approve")

		frappe.set_user(MANAGER)
		self.assertEqual(expense.sanction_claim(name, "approve")["docstatus"], 1)
		# and only those who may decide get to see the result of a repeated request
		frappe.set_user(OUTSIDER)
		self.assertRaises(frappe.PermissionError, expense.sanction_claim, name, "approve")

	def test_rejecting_needs_a_reason(self):
		name = self.new_claim(100).insert().name
		frappe.set_user(ACCOUNTS)  # an Expense Approver may submit any claim
		doc = frappe.get_doc("Expense Claim", name)
		doc.approval_status = "Rejected"
		self.assertRaisesRegex(frappe.ValidationError, "give a reason", doc.submit)
		frappe.set_user(MANAGER)
		self.assertRaisesRegex(
			frappe.ValidationError, "give a reason", expense.sanction_claim, name, "reject"
		)
		out = expense.sanction_claim(name, "reject", "Not for this project")
		self.assertEqual((out["docstatus"], out["approval_status"]), (1, "Rejected"))

	def test_rejecting_a_claim_leaves_its_advance_open(self):
		adv = self.paid_advance(1000, self.project)
		frappe.set_user(ENGINEER)
		name = expense.create_claim(
			self.project, [{"expense_type": self.expense_type, "amount": 300}], advance=adv
		)["name"]
		frappe.set_user(MANAGER)
		out = expense.sanction_claim(name, "reject", "Not for this project")
		self.assertEqual((out["docstatus"], out["approval_status"]), (1, "Rejected"))
		self.assertEqual(
			frappe.db.get_value("Employee Advance", adv, ["claimed_amount", "status"]), (0, "Paid")
		)

	def test_claims_waiting_on_one_advance_can_all_be_approved(self):
		"""Each takes what the advance still has; the rest is paid to the employee (DV-31)."""
		adv = self.paid_advance(600, self.project)
		frappe.set_user(ENGINEER)
		waiting = [
			expense.create_claim(
				self.project, [{"expense_type": self.expense_type, "amount": amount}], advance=adv
			)["name"]
			for amount in (400, 300, 100)
		]
		frappe.set_user(MANAGER)
		for name in waiting:
			expense.sanction_claim(name, "approve")
		fields = ["total_advance_amount", "grand_total", "status"]
		self.assertEqual(
			[frappe.db.get_value("Expense Claim", name, fields) for name in waiting],
			[(400, 0, "Paid"), (200, 100, "Unpaid"), (0, 100, "Unpaid")],
		)
		self.assertEqual(
			frappe.db.get_value("Employee Advance", adv, ["claimed_amount", "status"]), (600, "Claimed")
		)
		# the claims that took less say so
		notes = [
			frappe.db.count("Comment", {"reference_name": name, "comment_type": "Info"}) for name in waiting
		]
		self.assertEqual(notes, [0, 1, 1])

	def test_decision_on_a_changed_claim_is_refused(self):
		doc = self.new_claim(100).insert()
		frappe.set_user(MANAGER)
		seen = str(add_days(doc.modified, -1))
		self.assertRaises(
			frappe.TimestampMismatchError, expense.sanction_claim, doc.name, "approve", modified=seen
		)

	def claim_from(self, name, user=ENGINEER):
		"""The Create > Expense Claim button of a paid advance."""
		frappe.set_user(user)
		adv = frappe.db.get_value("Employee Advance", name, "*", as_dict=True)
		return get_expense_claim(
			adv.employee,
			adv.company,
			name,
			adv.posting_date,
			adv.paid_amount,
			adv.claimed_amount,
			adv.return_amount,
		)

	def test_claim_made_from_an_advance(self):
		self.assertIn(
			"service_suite.overrides.expense_claim.get_expense_claim",
			frappe.get_hooks("override_whitelisted_methods")[
				"hrms.hr.doctype.expense_claim.expense_claim.get_expense_claim"
			],
		)
		on_project = self.paid_advance(1000, self.second_project)
		claim = self.claim_from(on_project)
		self.assertEqual(
			(claim.is_paid, claim.project, claim.expense_approver, claim.cost_center),
			(0, self.second_project, SECOND_MANAGER, self.cost_center),
		)
		claim.advances[0].allocated_amount = 300
		claim.append(
			"expenses",
			{
				"expense_date": today(),
				"expense_type": self.expense_type,
				"amount": 300,
				"sanctioned_amount": 300,
			},
		)
		claim.insert()
		self.assertRaises(frappe.PermissionError, self.claim_from, on_project, OUTSIDER)

		# an advance without a project: HRMS's claim, untouched
		claim = self.claim_from(self.paid_advance(1000, None))
		self.assertEqual((claim.is_paid, claim.project), (1, None))

	def test_form_offers_the_projects_own_advances(self):
		ours, other, none = (self.paid_advance(1000, on) for on in (self.project, self.second_project, None))
		frappe.set_user(ENGINEER)
		for chosen, approver, offered in (
			(self.project, MANAGER, ours),
			(self.second_project, SECOND_MANAGER, other),
			(None, None, none),
		):
			with self.subTest(project=chosen):
				defaults = desk.claim_defaults(self.engineer, chosen)
				self.assertEqual(defaults["project_approver"], approver)
				names = {row.name for row in defaults["advances"]}
				self.assertEqual(names & {ours, other, none}, {offered})

		frappe.set_user(OUTSIDER)
		self.assertEqual(desk.claim_defaults(self.engineer, self.project)["advances"], [])

	def test_new_forms_start_with_the_users_own_employee(self):
		for user, expected in ((ENGINEER, self.engineer), (OUTSIDER, self.outsider), ("Administrator", None)):
			frappe.set_user(user)
			self.assertEqual(desk.my_employee(), expected)


class TestDeskFieldWork(DeskTestCase):
	def new_trip(self, user=ENGINEER, **values):
		frappe.set_user(user)
		return frappe.get_doc(
			{
				"doctype": "Vehicle Trip",
				"project": self.project,
				"employee": self.engineer,
				"vehicle_no": " ts09 ab 1234 ",
				"start_odometer": 100,
				**values,
			}
		)

	def photo(self):
		return upload(content=frappe.generate_hash().encode(), name="odo.txt")

	def test_trip_needs_a_photo_with_each_reading(self):
		self.assertRaisesRegex(frappe.ValidationError, "start odometer is required", self.new_trip().insert)
		trip = self.new_trip(start_odometer_photo=self.photo()).insert()
		self.assertEqual((trip.status, trip.vehicle_no), ("Started", "TS09 AB 1234"))
		self.assertEqual(getdate(trip.start_time), getdate())

		trip.end_odometer = 150
		self.assertRaisesRegex(frappe.ValidationError, "end odometer is required", trip.save)
		trip.reload()
		trip.update({"end_odometer": 150, "end_odometer_photo": self.photo(), "rate_per_km": 10})
		trip.save()
		self.assertEqual((trip.status, trip.distance_km, trip.amount), ("Completed", 50, 500))
		self.assertEqual(getdate(trip.end_time), getdate())

	def test_trips_from_before_the_rule(self):
		trip = self.new_trip(start_odometer_photo=self.photo()).insert()
		trip.db_set("start_odometer_photo", None)
		trip.remarks = "Photo lost"
		trip.save()
		trip.start_odometer = 90
		self.assertRaises(frappe.ValidationError, trip.save)

	def test_trip_entered_afterwards_gets_no_made_up_times(self):
		photos = {"start_odometer_photo": self.photo(), "end_odometer_photo": self.photo()}
		trip = self.new_trip(end_odometer=150, **photos).insert()
		self.assertEqual((trip.status, trip.start_time, trip.end_time), ("Completed", None, None))
		earlier = self.new_trip(trip_date=add_days(today(), -2), start_odometer_photo=self.photo()).insert()
		self.assertIsNone(earlier.start_time)

	def test_one_photo_cannot_serve_two_trips(self):
		frappe.set_user(ENGINEER)
		photo = self.photo()
		first = vehicle.start_trip(self.project, "TS09", 10, photo)["name"]
		files = frappe.get_all("File", {"file_url": photo}, ["attached_to_name", "attached_to_field"])
		self.assertEqual(files, [{"attached_to_name": first, "attached_to_field": "start_odometer_photo"}])
		self.assertRaisesRegex(
			frappe.ValidationError, "already attached", vehicle.start_trip, self.project, "TS09", 10, photo
		)

	def test_trip_entered_by_the_office_is_in_the_app(self):
		trip = self.new_trip(MANAGER, start_odometer_photo=self.photo()).insert().name
		for user, listed in ((ENGINEER, True), (MANAGER, True), (OUTSIDER, False)):
			frappe.set_user(user)
			self.assertEqual(trip in [row.name for row in vehicle.my_trips()], listed, user)
		self.assertNotIn(trip, [row.name for row in vehicle.my_trips(status="Completed")])

	def test_check_in_on_a_task_belongs_to_its_project(self):
		task = frappe.get_doc({"doctype": "Task", "subject": "_Test", "project": self.project}).insert().name

		def log(**values):
			return frappe.get_doc(
				{"doctype": "Employee Checkin", "employee": self.engineer, "log_type": "IN", **values}
			).insert()

		frappe.set_user(ENGINEER)
		self.assertEqual(log(custom_task=task).custom_project, self.project)
		wrong = {"custom_task": task, "custom_project": self.second_project, "log_type": "OUT"}
		self.assertRaisesRegex(frappe.ValidationError, "does not belong", log, **wrong)
		self.assertRaisesRegex(
			frappe.ValidationError, "does not belong", checkin.check_out, 1, 1, 5, self.second_project, task
		)

	def test_completed_task_gets_its_date(self):
		def completed(**values):
			task = frappe.get_doc({"doctype": "Task", "subject": "_Test", "project": self.project}).insert()
			task.update({"status": "Completed", **values})
			task.save()
			return getdate(task.completed_on)

		yesterday = getdate(add_days(today(), -1))
		self.assertEqual(completed(), getdate())
		self.assertEqual(completed(completed_on=yesterday), yesterday)


class TestDeskAccess(DeskTestCase):
	def test_everyone_may_pick_the_dimensions(self):
		dimensions.ensure_access()
		dimensions.ensure_access()  # safe to repeat
		masters = [doctype for doctype in dimensions.MASTERS if frappe.db.exists("DocType", doctype)]
		self.assertIn("Branch", masters)
		for doctype in masters:
			with self.subTest(doctype=doctype):
				self.assertTrue(frappe.has_permission(doctype, "select", user=ENGINEER))
				self.assertFalse(frappe.has_permission(doctype, "read", user=ENGINEER))

	def test_reports_open_for_the_office(self):
		# The dimensions (DV-22) and the payment are links, which not everyone may open.
		make_user(PROJECTS_MANAGER, ["Projects User", "Projects Manager"])
		make_employee(PROJECTS_MANAGER, self.company, restrict_to_self=False)
		make_user(PROJECTS_MANAGER, ["Employee"])
		payment = {ACCOUNTS: True, PROJECTS_MANAGER: False}
		for user, sees_payment in payment.items():
			frappe.set_user(user)
			for report in (
				"Advances Awaiting Payment",
				"Advances Awaiting Expenses",
				"Project Profitability",
			):
				with self.subTest(user=user, report=report):
					columns = {column["fieldname"] for column in run_report(report, {})["columns"]}
					if report == "Advances Awaiting Expenses":
						self.assertEqual("payment_entry" in columns, sees_payment)

	def test_to_pay_follows_the_users_employee_limits(self):
		frappe.set_user(ENGINEER)
		name = advance.request_advance(self.project, "Site travel", 700)["name"]
		frappe.set_user(MANAGER)
		advance.approve_advance(name, "approve")

		def listed():
			return name in [row.name for row in advance.advances_to_pay(search=name)]

		frappe.set_user(ACCOUNTS)
		self.assertTrue(listed())
		frappe.set_user("Administrator")
		add_user_permission("Employee", self.outsider, ACCOUNTS)
		frappe.set_user(ACCOUNTS)
		self.assertFalse(listed())
		frappe.set_user("Administrator")
		add_user_permission("Employee", self.engineer, ACCOUNTS)
		frappe.set_user(ACCOUNTS)
		self.assertTrue(listed())


class TestDeskProject(DeskTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# Most accounts staff on the desk can also edit projects.
		make_user(BILLER, ["Accounts User", "Projects User"])
		cls.item = any_record("Item", {"disabled": 0})

	def edit(self, name, user, **values):
		"""Change the project on its form and save it."""
		frappe.set_user(user)
		doc = frappe.get_doc("Project", name)
		doc.update(values)
		return doc.save()

	def test_only_its_manager_plans_a_project(self):
		name = self.make_project()
		plans = (
			{"status": "On hold"},
			{"expected_end_date": add_days(today(), 30)},
			{"custom_liason_amount": 5000},
			{"custom_service_items": [{"item_code": self.item, "qty": 3}]},
			{"custom_budget_items": [{"cost_category": "Travel", "budget_amount": 700}]},
			{"custom_project_manager": SECOND_MANAGER},
		)
		for values in plans:
			with self.subTest(values=values):
				self.assertRaises(frappe.PermissionError, self.edit, name, ENGINEER, **values)
				self.edit(name, MANAGER, **values)
				# what is planned already doesn't keep others from saving the rest
				self.edit(name, ENGINEER, notes=f"Gate pass {frappe.generate_hash()}")

		row = frappe.get_doc("Project", name).custom_service_items[0].name
		self.assertRaises(frappe.PermissionError, create_task_from_row, name, row)
		# no longer the manager
		self.assertRaises(frappe.PermissionError, self.edit, name, MANAGER, status="Open")

	def test_budget_lines_are_checked(self):
		name = self.make_project()
		for lines in ([("Travel", 1), ("Travel", 2)], [("Travel", -1)]):
			rows = [{"cost_category": category, "budget_amount": amount} for category, amount in lines]
			self.assertRaises(frappe.ValidationError, self.edit, name, MANAGER, custom_budget_items=rows)

	def test_accounts_record_tally_billing(self):
		name = self.make_project()
		billed = {"custom_tally_billing_status": "Fully Billed", "custom_tally_billed_amount": 900}
		self.assertRaises(frappe.PermissionError, self.edit, name, MANAGER, **billed)
		self.assertRaisesRegex(frappe.ValidationError, "invoice reference", self.edit, name, BILLER, **billed)
		doc = self.edit(name, BILLER, custom_tally_invoice_ref=" T-9 ", **billed)
		self.assertEqual(
			(doc.custom_tally_invoice_ref, getdate(doc.custom_tally_billed_on)), ("T-9", getdate())
		)
		self.edit(name, MANAGER, notes="Billed")
		doc = self.edit(name, BILLER, custom_tally_billing_status="Not Billed")
		self.assertEqual([doc.get(field) for field in TALLY_FIELDS], ["Not Billed", 0, None, None])

	def test_the_form_knows_what_each_user_may_do(self):
		name = self.make_project()

		def state(user):
			return self.opened("Project", name, user).get_onload()

		engineer, manager, biller = state(ENGINEER), state(MANAGER), state(BILLER)
		for field in ("custom_project_manager", "custom_budget_items", "custom_tally_billing_status"):
			self.assertIn(field, engineer.locked)
		self.assertEqual(manager.locked, list(TALLY_FIELDS))
		self.assertIn("status", biller.locked)
		self.assertFalse(set(TALLY_FIELDS) & set(biller.locked))

		self.assertIn("estimated_costing", engineer.hidden)
		self.assertFalse(manager.hidden or biller.hidden)
		self.assertEqual(
			(engineer.can_capture_bill, manager.can_capture_bill, biller.can_capture_bill),
			(False, True, True),
		)

	def test_an_order_becomes_one_project(self):
		so = order_without_project()
		frappe.set_user(ENGINEER)
		self.assertRaises(frappe.PermissionError, self.make_project, sales_order=so)
		frappe.set_user("Administrator")
		first = self.make_project(sales_order=so)
		self.assertEqual(
			frappe.db.get_value("Project", first, "customer"),
			frappe.db.get_value("Sales Order", so, "customer"),
		)
		self.assertRaisesRegex(frappe.ValidationError, first, self.make_project, sales_order=so)

	def test_a_form_opened_earlier_does_not_undo_task_progress(self):
		name = self.make_project(
			percent_complete_method=SERVICE_QTY, custom_service_items=[{"item_code": self.item, "qty": 10}]
		)
		frappe.set_user(MANAGER)
		opened_earlier = frappe.get_doc("Project", name)
		task = project.create_task(name, opened_earlier.custom_service_items[0].name, ENGINEER)["task"]
		frappe.set_user(ENGINEER)
		tasks.update_progress(task, completed_qty=4, status="Working")

		frappe.set_user(MANAGER)
		opened_earlier.expected_end_date = add_days(today(), 30)
		opened_earlier.save()
		saved = frappe.get_doc("Project", name)
		row = saved.custom_service_items[0]
		self.assertEqual(
			(row.linked_task, row.task_status, row.completed_qty, row.pending_qty, saved.percent_complete),
			(task, "Working", 4, 6, 40),
		)

	def test_bill_dialog_finds_purchase_items(self):
		item = any_record("Item", {"disabled": 0, "is_purchase_item": 1})
		frappe.set_user(MANAGER)
		self.assertIn(item, [row["value"] for row in desk.purchase_item_options(item)])
		frappe.set_user(ENGINEER)
		self.assertRaises(frappe.PermissionError, desk.purchase_item_options, item)


class TestDeskHome(DeskTestCase):
	"""The Yathva Field and Yathva Office pages on the desk have the lists of the app's Home."""

	def shortcuts(self, user):
		frappe.set_user(user)
		rows = {}
		for page in get_workspace_sidebar_items()["pages"]:
			if page.name in ("Yathva Field", "Yathva Office"):
				found = get_desktop_page(json.dumps({"name": page.name, "title": page.title, "public": 1}))
				rows.update({row["label"]: row for row in found["shortcuts"]["items"]})
		return rows

	def listed(self, label, user):
		"""The documents behind a shortcut; its filter is JavaScript that names the session user."""
		shortcut = self.shortcuts(user)[label]
		filters = (
			shortcut["stats_filter"]
			.replace('`%"${frappe.session.user}"%`', json.dumps(f'%"{user}"%'))
			.replace("frappe.session.user", json.dumps(user))
		)
		return set(frappe.get_list(shortcut["link_to"], filters=json.loads(filters), limit=0, pluck="name"))

	def test_lists_match_the_app(self):
		frappe.set_user(MANAGER)
		plan = frappe.get_doc("Project", self.project)
		plan.append("custom_service_items", {"item_code": any_record("Item", {"disabled": 0}), "qty": 1})
		plan.save()
		task = project.create_task(self.project, plan.custom_service_items[0].name, ENGINEER)["task"]

		frappe.set_user(ENGINEER)
		waiting = advance.request_advance(self.project, "Bus", 100)["name"]
		line = {"expense_type": any_record("Expense Claim Type"), "amount": 100}
		claim = expense.create_claim(self.project, [line])["name"]
		trip = vehicle.start_trip(self.project, "TS09", 10, upload(name="odo.txt"))["name"]
		self.assertEqual(self.listed("My Tasks", ENGINEER), {task})
		self.assertEqual(self.listed("Trips Under Way", ENGINEER), {trip})
		self.assertFalse(
			self.listed("Advances to Approve", ENGINEER) | self.listed("Claims to Approve", ENGINEER)
		)

		lists = {
			"Advances to Approve": (waiting, advance.pending_approvals),
			"Claims to Approve": (claim, expense.claims_to_sanction),
		}
		for label, (name, app_list) in lists.items():
			with self.subTest(label):
				on_desk = self.listed(label, MANAGER)
				self.assertIn(name, on_desk)
				self.assertEqual(on_desk, {row.name for row in app_list(limit=100)})
		self.assertIn(self.project, self.listed("My Projects", MANAGER))

	def test_office_lists_are_for_the_office(self):
		office = {"Orders to Plan", "Bills to Check", "Advances Awaiting Payment", "Project Profitability"}
		self.assertFalse(office & set(self.shortcuts(ENGINEER)))
		self.assertLessEqual(office, set(self.shortcuts(ACCOUNTS)))

		drafts = {bill.name for bill in purchase.bills_to_submit(limit=100)}
		self.assertEqual(self.listed("Bills to Check", ACCOUNTS), drafts)
