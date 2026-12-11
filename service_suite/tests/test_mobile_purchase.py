"""Supplier bills captured in the mobile app (B4): capture, who may, checks, accounts queue."""

import frappe
from frappe.utils import add_days, today

from service_suite.api.mobile import project, purchase
from service_suite.profitability import project_money
from service_suite.project_manager import ROLE
from service_suite.tests.test_mobile_api import (
	ACCOUNTS,
	ENGINEER,
	MANAGER,
	OUTSIDER,
	MobileTestCase,
	any_record,
	make_user,
	upload,
)

SUPPLIER = "_Test Mobile Supplier"
ITEM = "_Test Mobile Bill Item"
# A site project manager like the real ones: no purchase or accounts role, but
# Sales User, which (like Purchase User) may read Accounts.
SITE_PM = "ss-test-site-pm@example.com"


def hsn_code() -> dict:
	"""India Compliance (installed on the real site, not in CI) needs a valid HSN/SAC code on every item."""
	if not frappe.get_meta("Item").has_field("gst_hsn_code"):
		return {}
	return {
		"gst_hsn_code": frappe.db.get_value("Item", {"gst_hsn_code": ("like", "______%")}, "gst_hsn_code")
	}


class TestCaptureBill(MobileTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_user(SITE_PM, ["Employee", "Projects User", "Sales User", "Project Manager"])
		cls.site_project = (
			frappe.get_doc(
				{
					"doctype": "Project",
					"project_name": f"_Test Bills {frappe.generate_hash(length=6)}",
					"company": cls.company,
					"custom_project_manager": SITE_PM,
					"cost_center": frappe.get_cached_value("Company", cls.company, "cost_center"),
				}
			)
			.insert()
			.name
		)
		if not frappe.db.exists("Supplier", SUPPLIER):
			frappe.get_doc(
				{
					"doctype": "Supplier",
					"supplier_name": SUPPLIER,
					"supplier_group": any_record("Supplier Group"),
				}
			).insert()
		# Items here are named from a naming series, so look the test item up by its code.
		cls.item = frappe.db.get_value("Item", {"item_code": ITEM}) or (
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": ITEM,
					"item_name": ITEM,
					"item_group": any_record("Item Group", {"is_group": 0}),
					"stock_uom": any_record("UOM"),
					"is_stock_item": 0,
					"is_purchase_item": 1,
					"custom_cost_category": "Vehicle",
					**hsn_code(),
				}
			)
			.insert()
			.name
		)

	def capture(self, user=SITE_PM, project=None, **values):
		frappe.set_user(user)
		args = {
			"project": project or self.site_project,
			"supplier": SUPPLIER,
			"bill_no": f"B-{frappe.generate_hash(length=6)}",
			"bill_date": today(),
			"items": [{"item_code": self.item, "qty": 2, "rate": 750}],
			"photo": upload(name="bill.txt"),
			**values,
		}
		return purchase.capture_bill(**args)

	def test_project_manager_captures_a_draft_bill_with_photo(self):
		result = self.capture(remark="Crane hire, day 1")
		self.assertFalse(result["duplicate"])
		self.assertEqual(result["grand_total"], 1500)

		frappe.set_user("Administrator")
		doc = frappe.get_doc("Purchase Invoice", result["name"])
		self.assertEqual((doc.docstatus, doc.owner, doc.project), (0, SITE_PM, self.site_project))
		self.assertEqual(doc.cost_center, frappe.db.get_value("Project", self.site_project, "cost_center"))
		self.assertEqual(doc.items[0].project, self.site_project)
		self.assertEqual(doc.items[0].rate, 750)
		self.assertEqual(doc.remarks, "Crane hire, day 1")
		self.assertTrue(
			frappe.db.exists(
				"File",
				{"attached_to_doctype": "Purchase Invoice", "attached_to_name": doc.name, "is_private": 1},
			)
		)

		# The project manager has no Purchase Invoice rights, but sees their bills in the app.
		frappe.set_user(SITE_PM)
		self.assertFalse(frappe.has_permission("Purchase Invoice", "read"))
		mine = {row.name: row for row in purchase.my_bills()}
		self.assertIn(doc.name, mine)
		self.assertTrue(mine[doc.name].photo)
		self.assertEqual(
			mine[doc.name].project_name, frappe.db.get_value("Project", self.site_project, "project_name")
		)

	def test_replay_and_duplicate_bill(self):
		first = self.capture(client_request_id="purchase-replay-1", bill_no="DUP-1")
		again = self.capture(client_request_id="purchase-replay-1", bill_no="DUP-1")
		self.assertEqual((again["name"], again["duplicate"]), (first["name"], True))
		with self.assertRaises(frappe.DuplicateEntryError):
			self.capture(bill_no="DUP-1")

	def test_who_may_capture(self):
		# A project user who does not manage the project, someone with no project at all,
		# and a project manager on someone else's project.
		with self.assertRaises(frappe.PermissionError):
			self.capture(user=ENGINEER)
		frappe.set_user(OUTSIDER)
		with self.assertRaises(frappe.PermissionError):
			purchase.capture_options()
		with self.assertRaises(frappe.PermissionError):
			self.capture(project=self.project)
		# A manager who lost the Project Manager role cannot pick accounts and is told so.
		frappe.set_user("Administrator")
		frappe.get_doc("User", MANAGER).remove_roles(ROLE)
		try:
			with self.assertRaisesRegex(frappe.PermissionError, "Project Manager"):
				self.capture(user=MANAGER, project=self.project)
			frappe.set_user(MANAGER)
			self.assertFalse(project.project_360(self.project)["permissions"]["can_capture_bill"])
		finally:
			frappe.set_user("Administrator")
			frappe.get_doc("User", MANAGER).add_roles(ROLE)
		# Accounts may capture on any project.
		self.assertFalse(self.capture(user=ACCOUNTS, project=self.project)["duplicate"])

		# Project 360 tells the app whether to offer "Capture bill".
		for user, name, expected in (
			(SITE_PM, self.site_project, True),
			(MANAGER, self.project, True),
		):
			frappe.set_user(user)
			with self.subTest(user=user):
				self.assertEqual(project.project_360(name)["permissions"]["can_capture_bill"], expected)

	def test_checks(self):
		cases = {
			"future date": {"bill_date": add_days(today(), 1)},
			"no photo": {"photo": None},
			"no bill number": {"bill_no": "  "},
			"no items": {"items": []},
			"zero quantity": {"items": [{"item_code": self.item, "qty": 0, "rate": 10}]},
			"not a purchase item": {"items": [{"item_code": "_Not An Item", "qty": 1, "rate": 10}]},
			"no item": {"items": [{"item_code": "", "qty": 1, "rate": 10}]},
		}
		for label, values in cases.items():
			with self.subTest(label), self.assertRaises(frappe.ValidationError):
				self.capture(**values)

		frappe.set_user("Administrator")
		closed = frappe.get_doc(
			{
				"doctype": "Project",
				"project_name": f"_Test Closed {frappe.generate_hash(length=6)}",
				"company": self.company,
				"custom_project_manager": SITE_PM,
				"status": "Completed",
			}
		).insert()
		with self.assertRaises(frappe.ValidationError):
			self.capture(project=closed.name)

	def test_accounts_queue_submit_and_project_cost(self):
		name = self.capture()["name"]

		frappe.set_user(ENGINEER)
		self.assertEqual(purchase.bills_to_submit(), [])

		frappe.set_user(ACCOUNTS)
		queue = {row.name: row for row in purchase.bills_to_submit(search=SUPPLIER)}
		self.assertIn(name, queue)
		self.assertTrue(queue[name].photo)
		self.assertTrue(queue[name].captured_by)

		before = project_money([self.site_project])[self.site_project]["actual_cost"]
		frappe.get_doc("Purchase Invoice", name).submit()
		self.assertEqual(project_money([self.site_project])[self.site_project]["actual_cost"], before + 1500)
		self.assertNotIn(name, [row.name for row in purchase.bills_to_submit()])

		frappe.set_user(SITE_PM)
		options = purchase.capture_options()
		self.assertIn(SUPPLIER, [row.name for row in options["suppliers"]])
		item = next(row for row in options["common_items"] if row.item_code == self.item)
		self.assertEqual((item.cost_category, item.last_rate), ("Vehicle", 750))
		self.assertIn(self.item, [row.item_code for row in purchase.purchase_items(search="Mobile Bill")])
