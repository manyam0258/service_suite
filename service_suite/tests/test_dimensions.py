"""Accounting dimensions follow the project, and item rows follow the header (OP-9, OP-13)."""

import unittest

import frappe
from frappe.tests.utils import FrappeTestCase

from service_suite.overrides import dimensions
from service_suite.tests.test_mobile_api import MANAGER, make_user

BRANCH = "_Test B5 Branch"
DIVISION = "_Test B5 Division"
OTHER_DIVISION = "_Test B5 Other Division"
SUB_DIVISION = "_Test B5 Sub Division"
LIAISON = "_Test B5 Liaison"


def make(doctype, field, value):
	if not frappe.db.exists(doctype, value):
		frappe.get_doc({"doctype": doctype, field: value}).insert(ignore_permissions=True)
	return value


class TestDimensions(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# The dimensions are site customizations (not shipped with the app yet, DV-11).
		if not frappe.get_meta("Purchase Invoice").has_field("division"):
			raise unittest.SkipTest("Accounting dimensions are not set up on this site")
		make("Branch", "branch", BRANCH)
		make("Division", "division", DIVISION)
		make("Division", "division", OTHER_DIVISION)
		make("Sub Division", "sub_division", SUB_DIVISION)
		make("Liaison Type", "order_type", LIAISON)
		make_user(MANAGER, ["Employee", "Projects User", "Project Manager"])
		company = frappe.db.get_value("Company", {}, "name")
		cls.cost_center = frappe.get_cached_value("Company", company, "cost_center")
		cls.project = cls.make_project(company, DIVISION)
		cls.other_project = cls.make_project(company, OTHER_DIVISION)

	@classmethod
	def make_project(cls, company, division):
		return (
			frappe.get_doc(
				{
					"doctype": "Project",
					"project_name": f"_Test Dimensions {frappe.generate_hash(length=6)}",
					"company": company,
					"cost_center": cls.cost_center,
					"custom_project_manager": MANAGER,
					"custom_branch": BRANCH,
					"custom_division": division,
					"custom_sub_division": SUB_DIVISION,
					"custom_liason_type": LIAISON,
				}
			)
			.insert()
			.name
		)

	def doc(self, doctype, table, rows, **header):
		doc = frappe.new_doc(doctype)
		doc.update(header)
		for row in rows:
			doc.append(table, row)
		dimensions.apply(doc)
		return doc

	def assertDimensions(self, row, division=DIVISION):
		self.assertEqual(
			(row.branch, row.division, row.sub_division, row.liason_type),
			(BRANCH, division, SUB_DIVISION, LIAISON),
		)

	def test_header_and_rows_take_the_projects_dimensions(self):
		pi = self.doc("Purchase Invoice", "items", [{}, {"division": OTHER_DIVISION}], project=self.project)
		self.assertDimensions(pi)
		self.assertEqual(pi.cost_center, self.cost_center)
		for row in pi.items:
			# A row that differed is brought in line with the header.
			self.assertDimensions(row)
			self.assertEqual(row.cost_center, self.cost_center)

	def test_a_value_chosen_on_the_header_stays_and_rows_follow_it(self):
		pi = self.doc("Purchase Invoice", "items", [{}], project=self.project, division=OTHER_DIVISION)
		self.assertDimensions(pi, OTHER_DIVISION)
		self.assertDimensions(pi.items[0], OTHER_DIVISION)

	def test_rows_without_a_header_project(self):
		# Purchase Order: no project on the header; its rows all belong to one project.
		po = self.doc("Purchase Order", "items", [{"project": self.project}, {"project": self.project}])
		self.assertDimensions(po)
		for row in po.items:
			self.assertDimensions(row)
		# Material Request: no dimensions on the header at all; rows use their own project.
		mr = self.doc("Material Request", "items", [{"project": self.project}])
		self.assertDimensions(mr.items[0])

	def test_rows_of_another_project_keep_that_projects_dimensions(self):
		je = self.doc(
			"Journal Entry",
			"accounts",
			[{"project": self.project}, {"project": self.other_project}],
		)
		self.assertDimensions(je.accounts[0])
		self.assertDimensions(je.accounts[1], OTHER_DIVISION)

	def test_employee_advance_custom_fields(self):
		advance = frappe.new_doc("Employee Advance")
		advance.custom_project = self.project
		dimensions.apply(advance)
		self.assertEqual(
			(advance.custom_branch, advance.custom_division, advance.custom_cost_center),
			(BRANCH, DIVISION, self.cost_center),
		)

	def test_sales_order_rows_follow_the_header(self):
		so = self.doc(
			"Sales Order",
			"items",
			[{"division": OTHER_DIVISION}],
			branch=BRANCH,
			division=DIVISION,
			sub_division=SUB_DIVISION,
			liason_type=LIAISON,
		)
		self.assertDimensions(so.items[0])

	def test_cancelled_documents_are_left_alone(self):
		pi = frappe.new_doc("Purchase Invoice")
		pi.project = self.project
		pi.docstatus = 2
		dimensions.apply(pi)
		self.assertIsNone(pi.division)

	def test_hook_is_registered(self):
		events = frappe.get_hooks("doc_events")
		for doctype in (
			"Sales Order",
			"Sales Invoice",
			"Delivery Note",
			"Payment Entry",
			"Journal Entry",
			"Material Request",
			"Purchase Order",
			"Purchase Receipt",
			"Purchase Invoice",
			"Stock Entry",
			"Expense Claim",
			"Employee Advance",
		):
			with self.subTest(doctype=doctype):
				self.assertIn("service_suite.overrides.dimensions.apply", events[doctype]["validate"])
