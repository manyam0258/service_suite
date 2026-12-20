"""Mobile API flows, run as real users with only the roles they would have."""

import unittest

import frappe
from frappe.desk.form import assign_to
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, add_to_date, flt, now_datetime, today

from service_suite.api.mobile import advance, checkin, expense, session, tasks, vehicle
from service_suite.api.mobile.utils import receipt_required_above
from service_suite.overrides.employee_advance import APPROVED, PENDING
from service_suite.patches.v1_0 import set_field_app_settings_defaults

ENGINEER = "ss-test-engineer@example.com"
MANAGER = "ss-test-manager@example.com"
ACCOUNTS = "ss-test-accounts@example.com"
OUTSIDER = "ss-test-outsider@example.com"
NO_EMPLOYEE = "ss-test-no-employee@example.com"


def any_record(doctype, filters=None):
	name = frappe.db.get_value(doctype, filters or {}, "name")
	if not name:
		raise unittest.SkipTest(f"No {doctype} on this site")
	return name


def money_company():
	"""A company set up for advances: receivable advance account and a cash account."""
	for company in frappe.get_all("Company", pluck="name", order_by="creation"):
		account = frappe.db.get_value("Company", company, "default_employee_advance_account")
		if (
			account
			and frappe.db.get_value("Account", account, "account_type") == "Receivable"
			and frappe.db.exists("Mode of Payment Account", {"parent": "Cash", "company": company})
			and frappe.db.get_value("Company", company, "default_expense_claim_payable_account")
		):
			return company
	raise unittest.SkipTest("No company is set up for employee advances")


def make_user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	user = frappe.get_doc("User", email)
	user.add_roles(*roles)
	return email


def make_employee(user, company, restrict_to_self=True):
	name = frappe.db.get_value("Employee", {"user_id": user}, "name")
	if name:
		return name
	return (
		frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": user.split("@")[0],
				"gender": "Male",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2020-01-01",
				"company": company,
				"status": "Active",
				"user_id": user,
				"create_user_permission": 1 if restrict_to_self else 0,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def upload(content=b"receipt", name="receipt.txt"):
	"""A private file uploaded by the current session user, like upload_file does."""
	return (
		frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"{frappe.generate_hash(length=6)}-{name}",
				"content": content,
				"is_private": 1,
			}
		)
		.insert()
		.file_url
	)


class MobileTestCase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = money_company()
		make_user(ENGINEER, ["Employee", "Projects User"])
		make_user(MANAGER, ["Employee", "Projects User", "Project Lead"])
		make_user(ACCOUNTS, ["Accounts User", "Expense Approver", "Employee"])
		make_user(OUTSIDER, ["Employee", "Projects User"])
		make_user(NO_EMPLOYEE, ["Projects User"])
		cls.engineer = make_employee(ENGINEER, cls.company)
		# Accounts staff are employees too; ERPNext drops the Employee role
		# (and with it, read access to employees) from users without one.
		# Like accounts@ in production, they are not limited to their own record.
		make_employee(ACCOUNTS, cls.company, restrict_to_self=False)
		make_user(ACCOUNTS, ["Employee"])
		cls.outsider = make_employee(OUTSIDER, cls.company)
		cls.project = (
			frappe.get_doc(
				{
					"doctype": "Project",
					"project_name": f"_Test Mobile {frappe.generate_hash(length=6)}",
					"company": cls.company,
					"custom_project_manager": MANAGER,
					"cost_center": frappe.get_cached_value("Company", cls.company, "cost_center"),
				}
			)
			.insert()
			.name
		)

	def tearDown(self):
		frappe.set_user("Administrator")


class TestAdvanceFlow(MobileTestCase):
	def request(self, amount=1000, crid=None):
		frappe.set_user(ENGINEER)
		return advance.request_advance(self.project, "Relay testing travel", amount, client_request_id=crid)

	def test_request_approve_pay(self):
		result = self.request(crid="adv-1")
		name = result["name"]
		self.assertEqual(result["approver"], MANAGER)
		self.assertEqual(frappe.db.get_value("Employee Advance", name, "custom_approval_status"), PENDING)
		self.assertTrue(
			frappe.db.exists("ToDo", {"reference_name": name, "allocated_to": MANAGER, "status": "Open"})
		)
		# a retry with the same request id returns the same advance
		self.assertEqual(self.request(crid="adv-1"), {"name": name, "duplicate": True})

		# not payable before approval
		frappe.set_user(ACCOUNTS)
		self.assertRaises(frappe.ValidationError, advance.pay_advance, name, "Cash")

		# only the project manager approves
		frappe.set_user(OUTSIDER)
		self.assertRaises(frappe.PermissionError, advance.approve_advance, name, "approve")
		frappe.set_user(MANAGER)
		self.assertIn(name, [a.name for a in advance.pending_approvals()])
		out = advance.approve_advance(name, "approve", "ok")
		self.assertEqual(out["custom_approval_status"], APPROVED)
		self.assertEqual(frappe.db.get_value("Employee Advance", name, "docstatus"), 1)
		self.assertFalse(frappe.db.exists("ToDo", {"reference_name": name, "status": "Open"}))

		# field staff cannot pay
		frappe.set_user(ENGINEER)
		self.assertRaises(frappe.PermissionError, advance.pay_advance, name, "Cash")

		frappe.set_user(ACCOUNTS)
		self.assertIn(name, [a.name for a in advance.advances_to_pay(limit=100)])
		paid = advance.pay_advance(name, "Cash")
		pe = frappe.get_doc("Payment Entry", paid["payment_entry"])
		self.assertEqual(pe.docstatus, 1)
		self.assertEqual(pe.project, self.project)
		self.assertEqual(pe.mode_of_payment, "Cash")
		self.assertEqual(paid["status"], "Paid")
		self.assertEqual(paid["balance"], 1000)
		# paying twice is refused
		self.assertRaises(frappe.ValidationError, advance.pay_advance, name, "Cash")

	def test_advance_cards_carry_approver_payment_and_balance(self):
		name = self.request(amount=1200)["name"]
		frappe.set_user(MANAGER)
		pending = {r.name: r for r in advance.pending_approvals()}
		self.assertIn("employee_balance", pending[name])
		self.assertIn(
			"1,200",
			frappe.db.get_value("ToDo", {"reference_name": name, "allocated_to": MANAGER}, "description"),
		)
		advance.approve_advance(name, "approve")

		frappe.set_user(ACCOUNTS)
		found = advance.advances_to_pay(search=name)
		self.assertEqual([r.name for r in found], [name])
		self.assertEqual(found[0].approver_name, frappe.utils.get_fullname(MANAGER))
		advance.pay_advance(name, "Cash")

		frappe.set_user(ENGINEER)
		row = next(r for r in advance.my_advances(limit=100) if r.name == name)
		self.assertEqual(row.payment["mode_of_payment"], "Cash")
		self.assertTrue(row.payment["payment_entry"])
		self.assertEqual(row.balance, 1200)

	def test_cannot_approve_own_advance(self):
		frappe.set_user(MANAGER)
		manager_employee = make_employee(MANAGER, self.company)
		frappe.set_user("Administrator")
		frappe.db.set_value("Employee", manager_employee, "expense_approver", ACCOUNTS)
		frappe.set_user(MANAGER)
		result = advance.request_advance(self.project, "My own travel", 500)
		# routed to the expense approver, not to the manager himself
		self.assertEqual(result["approver"], ACCOUNTS)
		self.assertRaises(frappe.PermissionError, advance.approve_advance, result["name"], "approve")

	def test_reject_needs_reason_and_blocks_submit(self):
		name = self.request()["name"]
		frappe.set_user(MANAGER)
		self.assertRaises(frappe.ValidationError, advance.approve_advance, name, "reject")
		advance.approve_advance(name, "reject", "Budget exhausted")
		frappe.set_user("Administrator")
		self.assertRaises(frappe.ValidationError, frappe.get_doc("Employee Advance", name).submit)

	def test_pending_advance_cannot_be_submitted_on_desk(self):
		name = self.request()["name"]
		frappe.set_user("Administrator")
		self.assertRaises(frappe.ValidationError, frappe.get_doc("Employee Advance", name).submit)

	def test_raise_for_team_member(self):
		frappe.set_user(OUTSIDER)
		self.assertRaises(
			frappe.PermissionError, advance.request_advance, self.project, "x", 100, employee=self.engineer
		)
		frappe.set_user(MANAGER)
		result = advance.request_advance(self.project, "Team travel", 700, employee=self.engineer)
		self.assertEqual(frappe.db.get_value("Employee Advance", result["name"], "employee"), self.engineer)

	def test_amount_must_be_positive(self):
		self.assertRaises(frappe.ValidationError, self.request, 0)


class TestExpenseClaim(MobileTestCase):
	def paid_advance(self, amount=2000):
		frappe.set_user(ENGINEER)
		name = advance.request_advance(self.project, "Site travel", amount)["name"]
		frappe.set_user(MANAGER)
		advance.approve_advance(name, "approve")
		frappe.set_user(ACCOUNTS)
		advance.pay_advance(name, "Cash")
		return name

	def test_receipt_threshold_uses_default_when_settings_never_saved(self):
		frappe.db.delete("Singles", {"doctype": "Field App Settings", "field": "receipt_required_above"})
		self.assertEqual(receipt_required_above(), 500)
		self.assertEqual(session.masters()["receipt_required_above"], 500)

		set_field_app_settings_defaults.execute()
		self.assertEqual(
			flt(frappe.db.get_singles_dict("Field App Settings").get("receipt_required_above")), 500
		)

	def test_claim_against_advance_with_receipts(self):
		adv = self.paid_advance()
		frappe.db.set_single_value("Field App Settings", "receipt_required_above", 500)
		expense_type = any_record("Expense Claim Type")

		frappe.set_user(ENGINEER)
		# a line above the limit needs a receipt
		self.assertRaises(
			frappe.ValidationError,
			expense.create_claim,
			self.project,
			[{"expense_type": expense_type, "amount": 800}],
			adv,
		)
		receipt = upload()
		result = expense.create_claim(
			self.project,
			[
				{"expense_type": expense_type, "amount": 800, "receipt": receipt, "description": "Bus"},
				{"expense_type": expense_type, "amount": 200, "description": "Tea"},
			],
			advance=adv,
			client_request_id="claim-1",
		)
		claim = frappe.get_doc("Expense Claim", result["name"])
		self.assertEqual(claim.total_claimed_amount, 1000)
		self.assertEqual(claim.project, self.project)
		self.assertEqual(claim.advances[0].allocated_amount, 1000)
		self.assertEqual(claim.expenses[0].custom_receipt, receipt)
		self.assertEqual(frappe.db.get_value("File", {"file_url": receipt}, "attached_to_name"), claim.name)
		self.assertTrue(expense.create_claim(self.project, [], client_request_id="claim-1")["duplicate"])

		# the claims list names the advance, so the app can tell it from a direct claim
		direct = expense.create_claim(self.project, [{"expense_type": expense_type, "amount": 50}])
		listed = {c.name: c.employee_advance for c in expense.my_claims()}
		self.assertEqual((listed[claim.name], listed[direct["name"]]), (adv, None))

		# the engineer cannot sanction; the project's manager can (OP-11)
		self.assertEqual(claim.expense_approver, MANAGER)
		self.assertRaises(frappe.PermissionError, expense.sanction_claim, claim.name, "approve")
		frappe.set_user(ACCOUNTS)
		self.assertNotIn(claim.name, [c.name for c in expense.claims_to_sanction()])
		frappe.set_user(MANAGER)
		self.assertIn(claim.name, [c.name for c in expense.claims_to_sanction()])
		out = expense.sanction_claim(claim.name, "approve")
		self.assertEqual(out["docstatus"], 1)
		self.assertEqual(frappe.db.get_value("Employee Advance", adv, "claimed_amount"), 1000)

	def test_cannot_use_someone_elses_advance(self):
		adv = self.paid_advance()
		frappe.set_user(OUTSIDER)
		self.assertRaises(
			frappe.ValidationError,
			expense.create_claim,
			self.project,
			[{"expense_type": any_record("Expense Claim Type"), "amount": 100}],
			adv,
		)

	def test_cannot_attach_another_users_file(self):
		frappe.set_user(OUTSIDER)
		theirs = upload()
		frappe.db.set_single_value("Field App Settings", "receipt_required_above", 0)
		frappe.set_user(ENGINEER)
		self.assertRaises(
			frappe.ValidationError,
			expense.create_claim,
			self.project,
			[{"expense_type": any_record("Expense Claim Type"), "amount": 100, "receipt": theirs}],
		)


class TestCheckin(MobileTestCase):
	def test_check_in_and_out(self):
		frappe.set_user(ENGINEER)
		photo = upload(name="selfie.txt")
		first = checkin.check_in(
			17.385, 78.4867, 12, project=self.project, photo=photo, client_request_id="ci-1"
		)
		doc = frappe.get_doc("Employee Checkin", first["name"])
		self.assertEqual(
			(doc.log_type, doc.custom_project, doc.employee), ("IN", self.project, self.engineer)
		)
		self.assertEqual(doc.custom_site_photo, photo)
		self.assertTrue(checkin.check_in(17.385, 78.4867, client_request_id="ci-1")["duplicate"])

		later = add_to_date(now_datetime(), minutes=1)
		out = checkin.check_out(17.385, 78.4867, timestamp=str(later), client_request_id="co-1")
		self.assertEqual(frappe.db.get_value("Employee Checkin", out["name"], "log_type"), "OUT")
		self.assertEqual(len(checkin.my_checkins()), 2)

	def test_late_check_in_keeps_the_time_it_happened(self):
		# sent once back in coverage; HRMS lets only HR set the time of a log (DV-26)
		frappe.set_user(ENGINEER)
		happened = add_to_date(now_datetime(), hours=-5).replace(microsecond=0)
		late = checkin.check_in(17.385, 78.4867, timestamp=str(happened), client_request_id="ci-late")
		self.assertEqual(frappe.db.get_value("Employee Checkin", late["name"], "time"), happened)

	def test_rejects_bad_input(self):
		frappe.set_user(ENGINEER)
		self.assertRaises(frappe.ValidationError, checkin.check_in, None, None)
		future = add_to_date(now_datetime(), hours=2)
		self.assertRaises(frappe.ValidationError, checkin.check_in, 1, 1, timestamp=str(future))
		old = add_days(now_datetime(), -30)
		self.assertRaises(frappe.ValidationError, checkin.check_in, 1, 1, timestamp=str(old))

	def test_needs_employee(self):
		frappe.set_user(NO_EMPLOYEE)
		self.assertRaises(frappe.PermissionError, checkin.check_in, 1, 1)


class TestTasks(MobileTestCase):
	def make_task(self):
		task = frappe.get_doc(
			{"doctype": "Task", "subject": "_Test site test", "project": self.project, "custom_total_qty": 4}
		).insert()
		assign_to._add(
			{"assign_to": [ENGINEER], "doctype": "Task", "name": task.name}, ignore_permissions=True
		)
		return task.name

	def test_my_tasks_progress_and_report(self):
		name = self.make_task()
		frappe.set_user(ENGINEER)
		mine = tasks.my_tasks()
		self.assertIn(name, [t.name for t in mine])
		self.assertTrue(all(t.get("project_name") for t in mine if t.name == name))

		updated = tasks.update_progress(name, completed_qty=2, status="Working", note="Half done")
		self.assertEqual((updated["custom_completed_qty"], updated["status"]), (2, "Working"))

		report = upload(b"insulation resistance ok", "report.txt")
		first = tasks.upload_test_report(name, report, "IR test", "Pass", client_request_id="tr-1")
		again = tasks.upload_test_report(name, report, "IR test", "Pass", client_request_id="tr-1")
		self.assertTrue(again["duplicate"])
		detail = tasks.task_detail(name)
		self.assertEqual(len(detail["test_reports"]), 1)
		self.assertEqual(detail["test_reports"][0]["name"], first["name"])
		self.assertEqual(detail["test_reports"][0]["uploaded_by"], ENGINEER)
		info = detail["project_info"]
		if info.custom_project_manager:
			self.assertEqual(
				info.project_manager_name, frappe.utils.get_fullname(info.custom_project_manager)
			)

	def test_task_completed_offline_keeps_its_day(self):
		"""Completed without a network, sent two days later (DV-29)."""
		done_on = add_days(now_datetime(), -2)
		for sent, expected in ((str(done_on), done_on.date()), (None, now_datetime().date())):
			name = self.make_task()
			frappe.set_user(ENGINEER)
			tasks.update_progress(name, completed_qty=4, status="Completed", timestamp=sent)
			self.assertEqual(frappe.db.get_value("Task", name, "completed_on"), expected)
			frappe.set_user("Administrator")

	def test_invalid_status(self):
		name = self.make_task()
		frappe.set_user(ENGINEER)
		self.assertRaises(frappe.ValidationError, tasks.update_progress, name, status="Template")


class TestVehicleTrip(MobileTestCase):
	def test_trip_distance_and_cost(self):
		frappe.set_user(ENGINEER)
		start = vehicle.start_trip(
			self.project,
			"ts09 ab 1234",
			1200,
			upload(name="odo1.txt"),
			rate_per_km=12,
			client_request_id="vt-1",
		)
		self.assertTrue(vehicle.start_trip(self.project, "x", 1, "y", client_request_id="vt-1")["duplicate"])
		self.assertEqual(frappe.db.get_value("Vehicle Trip", start["name"], "vehicle_no"), "TS09 AB 1234")

		self.assertRaises(
			frappe.ValidationError, vehicle.end_trip, start["name"], 1100, upload(name="odo2.txt")
		)
		done = vehicle.end_trip(start["name"], 1350, upload(name="odo3.txt"))
		self.assertEqual((done["status"], done["distance_km"], done["amount"]), ("Completed", 150, 1800))
		self.assertIn(start["name"], [t.name for t in vehicle.my_trips()])

	def test_vehicle_owner_typed_by_hand(self):
		supplier = any_record("Supplier")
		frappe.set_user(ENGINEER)

		def start(owner):
			trip = vehicle.start_trip(self.project, "TS09", 10, upload(name="odo.txt"), vehicle_owner=owner)
			return frappe.get_doc("Vehicle Trip", trip["name"])

		self.assertEqual(start(supplier).vehicle_owner, supplier)

		# the app's own hint suggests "Company / Own / Hired", which is no supplier
		trip = start("Company")
		self.assertFalse(trip.vehicle_owner)
		self.assertIn("Company", trip.remarks)
		vehicle.end_trip(trip.name, 20, upload(name="odo.txt"), remarks="Toll paid")
		remarks = frappe.db.get_value("Vehicle Trip", trip.name, "remarks")
		self.assertIn("Company", remarks)
		self.assertIn("Toll paid", remarks)

	def test_start_needs_photo(self):
		frappe.set_user(ENGINEER)
		self.assertRaises(frappe.ValidationError, vehicle.start_trip, self.project, "TS09", 10, None)

	def test_trip_sent_late_keeps_its_own_time(self):
		"""Started and ended without a network yesterday, sent today (DV-29)."""
		frappe.set_user(ENGINEER)
		now = now_datetime().replace(microsecond=0)
		started, ended = add_to_date(now, hours=-26), add_to_date(now, hours=-25)
		trip = vehicle.start_trip(self.project, "TS09", 10, upload(name="late1.txt"), timestamp=str(started))
		vehicle.end_trip(trip["name"], 20, upload(name="late2.txt"), timestamp=str(ended))
		doc = frappe.get_doc("Vehicle Trip", trip["name"])
		self.assertEqual((doc.trip_date, doc.start_time, doc.end_time), (started.date(), started, ended))

		for when, why in ((add_days(now, -8), "days old"), (add_to_date(now, hours=1), "future")):
			self.assertRaisesRegex(
				frappe.ValidationError,
				why,
				vehicle.start_trip,
				self.project,
				"TS09",
				10,
				upload(name="late3.txt"),
				timestamp=str(when),
			)


class TestSession(MobileTestCase):
	def test_boot_and_masters(self):
		frappe.set_user(ENGINEER)
		boot = session.boot()
		self.assertEqual(boot["employee"]["name"], self.engineer)
		self.assertTrue(boot["personas"]["field"])
		self.assertFalse(boot["personas"]["accounts"])
		masters = session.masters()
		self.assertIn("Travel", masters["cost_categories"])
		self.assertTrue(masters["expense_claim_types"])
		self.assertEqual(frappe.db.get_single_value("Field App Settings", "oauth_client"), "yathva-field")
		self.assertEqual(str(today())[:4], masters["server_time"][:4])
