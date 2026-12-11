# Copyright (c) 2026, Surendhranath and contributors
# For license information, please see license.txt

"""Where a project's costs are grouped: budget lines, expense claim types and purchase items (OP-8).

A master, so new categories can be added on the desk without a code change.
"""

import frappe
from frappe import _
from frappe.model.document import Document

PURCHASES = "Purchases"  # purchase items without a category
OTHER = "Other"  # expense claim types without a category

DEFAULT_CATEGORIES = {
	PURCHASES: 10,
	"Travel": 20,
	"Food and Stay": 30,
	"Vehicle": 40,
	"Liaison": 50,
	"Labour and Subcontract": 60,
	OTHER: 999,
}


class ProjectCostCategory(Document):
	def on_trash(self):
		if self.name in (PURCHASES, OTHER):
			frappe.throw(
				_("{0} is used for costs without a category and cannot be deleted.").format(self.name)
			)


def ensure_categories():
	"""Create the starting categories. Safe to run again (install, patch)."""
	for name, sort_order in DEFAULT_CATEGORIES.items():
		if not frappe.db.exists("Project Cost Category", name):
			frappe.get_doc(
				{"doctype": "Project Cost Category", "category_name": name, "sort_order": sort_order}
			).insert(ignore_permissions=True)
