"""Projects in the mobile app (B2): money model, Project 360 privacy, planning, Tally marker, PM Home."""

import unittest

import frappe
from frappe.utils import add_days, add_to_date, now_datetime, today

from service_suite.api.mobile import advance, checkin, expense, project, vehicle
from service_suite.profitability import project_money
from service_suite.service_suite.report.project_profitability import project_profitability
from service_suite.tests.test_mobile_api import (
	ACCOUNTS,
	ENGINEER,
	MANAGER,
	MobileTestCase,
	any_record,
	make_user,
	upload,
)

SALES = "ss-test-sales@example.com"


def order_without_project() -> str:
	"""A submitted Sales Order that can still be handed over to projects."""
	rows = frappe.db.sql(
		"""
		select so.name from `tabSales Order` so
		where so.docstatus = 1 and ifnull(so.project, '') = ''
			and so.status not in ('Closed', 'Completed', 'On Hold')
			and not exists (select 1 from `tabProject` p where p.sales_order = so.name)
		limit 1
		"""
	)
	if not rows:
		raise unittest.SkipTest("No submitted Sales Order without a project")
	return rows[0][0]


class ProjectTestCase(MobileTestCase):
	def new_project(self, **values):
		frappe.set_user("Administrator")
		return (
			frappe.get_doc(
				{
					"doctype": "Project",
					"project_name": f"_Test 360 {frappe.generate_hash(length=6)}",
					"company": self.company,
					"custom_project_manager": MANAGER,
					"cost_center": frappe.get_cached_value("Company", self.company, "cost_center"),
					**values,
				}
			)
			.insert()
			.name
		)

	def paid_advance(self, name, amount):
		frappe.set_user(ENGINEER)
		adv = advance.request_advance(name, "Site travel", amount)["name"]
		frappe.set_user(MANAGER)
		advance.approve_advance(adv, "approve")
		frappe.set_user(ACCOUNTS)
		advance.pay_advance(adv, "Cash")
		return adv

	def completed_trip(self, name, km, rate):
		frappe.set_user(ENGINEER)
		trip = vehicle.start_trip(name, "TEST 01", 1000, upload(name="odo-a.txt"), rate_per_km=rate)
		vehicle.end_trip(trip["name"], 1000 + km, upload(name="odo-b.txt"))
		return trip["name"]


class TestMoneyModel(ProjectTestCase):
	def test_costs_by_category_provisional_and_risk(self):
		name = self.new_project()
		expense_type = any_record("Expense Claim Type")
		frappe.db.set_value("Expense Claim Type", expense_type, "custom_cost_category", "Travel")
		frappe.db.set_single_value("Field App Settings", "receipt_required_above", 100000)

		adv = self.paid_advance(name, 2000)
		frappe.set_user(ENGINEER)
		claim = expense.create_claim(name, [{"expense_type": expense_type, "amount": 600}], advance=adv)
		frappe.set_user(ACCOUNTS)
		expense.sanction_claim(claim["name"], "approve")
		self.completed_trip(name, km=100, rate=10)

		frappe.set_user(MANAGER)
		project.set_budget(
			name,
			[
				{"cost_category": "Travel", "budget_amount": 500},
				{"cost_category": "Vehicle", "budget_amount": 2000},
			],
		)

		money = project_money([name])[name]
		by_category = {row["category"]: row for row in money["by_category"]}
		self.assertEqual(by_category["Travel"]["actual"], 600)
		self.assertTrue(by_category["Travel"]["over"])
		self.assertEqual((by_category["Vehicle"]["actual"], by_category["Vehicle"]["budget"]), (1000, 2000))
		self.assertFalse(by_category["Vehicle"]["over"])
		# the unclaimed part of the advance is provisional cost, without a category
		self.assertEqual(money["provisional_cost"], 1400)
		self.assertEqual(money["actual_cost"], 1600)
		self.assertEqual(money["total_cost"], 3000)
		self.assertEqual(money["budget_total"], 2500)
		self.assertEqual(money["budget_used_pct"], 120)
		self.assertEqual(money["risk"], "over_budget")
		self.assertIsNone(money["margin_pct"])  # nothing ordered

		# the PM Home lists it at risk
		home = project.pm_home()
		self.assertIn(name, [p["name"] for p in home["at_risk"]])

		# an expense type without a category counts as Other
		frappe.db.set_value("Expense Claim Type", expense_type, "custom_cost_category", "")
		by_category = {row["category"]: row for row in project_money([name])[name]["by_category"]}
		self.assertEqual(by_category["Other"]["actual"], 600)

		# the desk report agrees
		frappe.set_user("Administrator")
		_columns, data, *_rest = project_profitability.execute({"status": "Open"})
		row = next(r for r in data if r["project"] == name)
		self.assertEqual((row["total_cost"], row["cost_vehicle"], row["cost_other"]), (3000, 1000, 600))

	def test_trip_billed_on_purchase_invoice_is_not_counted_twice(self):
		name = self.new_project()
		trip = self.completed_trip(name, km=50, rate=10)
		self.assertEqual(project_money([name])[name]["actual_cost"], 500)
		invoice = any_record("Purchase Invoice", {"docstatus": 1})
		frappe.db.set_value("Vehicle Trip", trip, "purchase_invoice", invoice)
		self.assertEqual(project_money([name])[name]["actual_cost"], 0)

	def test_ordered_value_comes_from_the_sales_order(self):
		so = order_without_project()
		name = self.new_project(sales_order=so)
		self.assertEqual(
			project_money([name])[name]["ordered"],
			frappe.db.get_value("Sales Order", so, "base_net_total"),
		)


class TestProject360(ProjectTestCase):
	def test_money_is_hidden_from_field_staff(self):
		name = self.new_project()
		frappe.set_user(ENGINEER)
		view = project.project_360(name)
		self.assertIsNone(view["money"])
		self.assertIsNone(view["budget"])
		self.assertIsNone(view["documents"]["advances"])
		self.assertEqual(
			(view["permissions"]["can_see_money"], view["permissions"]["can_plan"]), (False, False)
		)
		self.assertIsNone(next(c for c in view["checklist"] if c["key"] == "advances_settled")["done"])
		listed = project.my_projects(scope="all", search=name)
		self.assertEqual([(p.name, p.money) for p in listed], [(name, None)])

		frappe.set_user(MANAGER)
		view = project.project_360(name)
		self.assertIsNotNone(view["money"])
		self.assertTrue(view["permissions"]["can_plan"])
		self.assertEqual(view["project"]["project_manager"], MANAGER)
		self.assertIn(name, [p.name for p in project.my_projects()])

	def test_budget_rules(self):
		name = self.new_project()
		frappe.set_user(ENGINEER)
		self.assertRaises(
			frappe.PermissionError,
			project.set_budget,
			name,
			[{"cost_category": "Travel", "budget_amount": 1}],
		)
		frappe.set_user(MANAGER)
		for bad in (
			[{"cost_category": "Salaries", "budget_amount": 1}],
			[
				{"cost_category": "Travel", "budget_amount": 1},
				{"cost_category": "Travel", "budget_amount": 2},
			],
			[{"cost_category": "Travel", "budget_amount": -1}],
		):
			self.assertRaises(frappe.ValidationError, project.set_budget, name, bad)
		project.set_budget(
			name,
			[
				{"cost_category": "Travel", "budget_amount": 700},
				{"cost_category": "Vehicle", "budget_amount": 0},
			],
		)
		doc = frappe.get_doc("Project", name)
		self.assertEqual([r.cost_category for r in doc.custom_budget_items], ["Travel"])
		self.assertEqual(doc.custom_total_budget, 700)

	def test_create_task_from_service_item(self):
		name = self.new_project()
		item = any_record("Item", {"disabled": 0})
		doc = frappe.get_doc("Project", name)
		doc.append("custom_service_items", {"item_code": item, "item_name": item, "qty": 3})
		doc.save()
		row = doc.custom_service_items[0].name

		frappe.set_user(ENGINEER)
		self.assertRaises(frappe.PermissionError, project.create_task, name, row, ENGINEER)
		self.assertNotIn(name, [p.name for p in project.my_projects(scope="team")])

		frappe.set_user(MANAGER)
		made = project.create_task(name, row, ENGINEER)
		self.assertFalse(made["duplicate"])
		self.assertEqual(frappe.db.get_value("Task", made["task"], "project"), name)
		self.assertEqual([a["user"] for a in made["assigned"]], [ENGINEER])
		self.assertEqual(project.create_task(name, row)["task"], made["task"])

		frappe.set_user(ENGINEER)
		self.assertIn(name, [p.name for p in project.my_projects(scope="team")])
		view = project.project_360(name)
		self.assertEqual(view["progress"]["tasks_total"], 1)
		self.assertIn("Assigned", next(m for m in view["team"] if m["user"] == ENGINEER)["roles"])


class TestTallyBilling(ProjectTestCase):
	def test_only_accounts_record_tally_billing(self):
		name = self.new_project()
		frappe.set_user(MANAGER)
		self.assertRaises(
			frappe.PermissionError, project.mark_billed_in_tally, name, "Fully Billed", 100, "T-1"
		)

		frappe.set_user(ACCOUNTS)
		self.assertRaises(frappe.ValidationError, project.mark_billed_in_tally, name, "Fully Billed", 100)
		self.assertRaises(
			frappe.ValidationError, project.mark_billed_in_tally, name, "Fully Billed", 0, "T-1"
		)
		self.assertRaises(
			frappe.ValidationError,
			project.mark_billed_in_tally,
			name,
			"Fully Billed",
			100,
			"T-1",
			add_days(today(), 1),
		)
		billed = project.mark_billed_in_tally(name, "Partly Billed", 1500, " TALLY/26/7 ", today())
		self.assertEqual(
			(billed["status"], billed["amount"], billed["invoice_ref"]), ("Partly Billed", 1500, "TALLY/26/7")
		)
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{"reference_doctype": "Project", "reference_name": name, "content": ("like", "%TALLY/26/7%")},
			)
		)
		cleared = project.mark_billed_in_tally(name, "Not Billed")
		self.assertEqual(
			(cleared["status"], cleared["amount"], cleared["invoice_ref"]), ("Not Billed", 0, None)
		)


class TestPMHome(ProjectTestCase):
	def test_team_on_site_today(self):
		name = self.new_project()
		frappe.set_user(ENGINEER)
		checkin.check_in(17.385, 78.4867, 10, project=name)

		frappe.set_user(MANAGER)
		home = project.pm_home()
		self.assertGreaterEqual(home["open_projects"], 1)
		on_site = [p for p in home["team_on_site"] if p["employee"] == self.engineer]
		self.assertEqual([p["project"] for p in on_site], [name])

		frappe.set_user(ENGINEER)
		checkin.check_out(17.385, 78.4867, timestamp=str(add_to_date(now_datetime(), minutes=1)))
		frappe.set_user(MANAGER)
		self.assertNotIn(self.engineer, [p["employee"] for p in project.pm_home()["team_on_site"]])


class TestProjectFromSalesOrder(ProjectTestCase):
	def test_sales_hand_over_an_order_once(self):
		so = order_without_project()
		make_user(SALES, ["Sales User"])

		frappe.set_user(ENGINEER)
		self.assertRaises(frappe.PermissionError, project.create_from_so, so, MANAGER)

		frappe.set_user(SALES)
		self.assertIn(so, [r.name for r in project.sales_orders_to_plan(search=so)])
		self.assertRaises(frappe.ValidationError, project.create_from_so, so, "")
		self.assertRaises(
			frappe.ValidationError, project.create_from_so, so, MANAGER, today(), add_days(today(), -1)
		)
		made = project.create_from_so(so, MANAGER, today(), add_days(today(), 30), 5000)
		self.assertFalse(made["duplicate"])
		doc = frappe.get_doc("Project", made["name"])
		self.assertEqual(
			(doc.sales_order, doc.custom_project_manager, doc.custom_liason_amount), (so, MANAGER, 5000)
		)
		self.assertEqual(frappe.db.get_value("Sales Order", so, "project"), made["name"])
		self.assertEqual(doc.customer, frappe.db.get_value("Sales Order", so, "customer"))
		self.assertEqual(project.create_from_so(so, MANAGER), {"name": made["name"], "duplicate": True})
		self.assertNotIn(so, [r.name for r in project.sales_orders_to_plan(search=so)])
