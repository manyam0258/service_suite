# Copyright (c) 2026, Surendhranath and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

from service_suite.profitability import cost_categories
from service_suite.service_suite.doctype.project_cost_category.project_cost_category import (
	OTHER,
	PURCHASES,
	ensure_categories,
)


class TestProjectCostCategory(FrappeTestCase):
	def test_new_categories_are_listed_before_other(self):
		ensure_categories()
		name = f"_Test Category {frappe.generate_hash(length=5)}"
		frappe.get_doc({"doctype": "Project Cost Category", "category_name": name}).insert()
		categories = cost_categories()
		self.assertEqual(categories[0], PURCHASES)
		self.assertEqual(categories[-1], OTHER)
		self.assertIn(name, categories)

	def test_fallback_categories_cannot_be_deleted(self):
		ensure_categories()
		for name in (PURCHASES, OTHER):
			self.assertRaises(frappe.ValidationError, frappe.delete_doc, "Project Cost Category", name)
