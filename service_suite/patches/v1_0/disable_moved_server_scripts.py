"""Server scripts whose logic now lives in the app's code."""

import frappe

MOVED = ["Estimated Cost Validation", "Copy Accounting Dimensions: Quotation \u2192 Sales Order"]


def execute():
	for name in MOVED:
		if frappe.db.exists("Server Script", name):
			frappe.db.set_value("Server Script", name, "disabled", 1)
