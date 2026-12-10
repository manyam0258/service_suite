"""Seed the project cost category on expense claim types and purchase items.

Only blanks are filled, so a choice made on the desk is kept. Post-model-sync
patches run before fixtures are synced, so the fields are synced here first.
"""

import frappe
from frappe.utils.fixtures import sync_fixtures

EXPENSE_TYPES = {
	"Traveling Expenses": "Travel",
	"OLA CHARGES": "Travel",
	"Food": "Food and Stay",
	"Food-Officials": "Food and Stay",
	"Accommodation": "Food and Stay",
	"Staff Daily Allowances": "Food and Stay",
	"Driver daily Allowance": "Food and Stay",
	"Diesel": "Vehicle",
	"Hydra Expenses": "Vehicle",
	"Liaison Charges": "Liaison",
}

# Item name patterns (lower case) -> category. Unmatched items count as Purchases.
ITEM_PATTERNS = {
	"%liaison%": "Liaison",
	"%liason%": "Liaison",
	"%transport%": "Vehicle",
	"%supporting charge%": "Labour and Subcontract",
}


def execute():
	if not (
		frappe.get_meta("Expense Claim Type").has_field("custom_cost_category")
		and frappe.get_meta("Item").has_field("custom_cost_category")
	):
		sync_fixtures("service_suite")
		frappe.clear_cache(doctype="Expense Claim Type")
		frappe.clear_cache(doctype="Item")

	for expense_type, category in EXPENSE_TYPES.items():
		if frappe.db.exists(
			"Expense Claim Type", {"name": expense_type, "custom_cost_category": ("is", "not set")}
		):
			frappe.db.set_value(
				"Expense Claim Type", expense_type, "custom_cost_category", category, update_modified=False
			)

	for pattern, category in ITEM_PATTERNS.items():
		for item in frappe.get_all(
			"Item",
			filters={"item_name": ("like", pattern), "custom_cost_category": ("is", "not set")},
			pluck="name",
		):
			frappe.db.set_value("Item", item, "custom_cost_category", category, update_modified=False)
