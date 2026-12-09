"""Seed the mobile app's department workspaces and create-next actions.

Only creates records that do not exist yet, so an admin's later edits are never overwritten.
"""

import frappe

SALES = ["Sales User", "Sales Manager"]
PROJECTS = ["Projects User", "Projects Manager"]
PURCHASE = ["Purchase User", "Purchase Manager", "Projects Manager", "Accounts User"]
HR = ["HR User", "HR Manager"]
ACCOUNTS = ["Accounts User", "Accounts Manager"]

# (name, icon, roles, [(doctype, icon, default_filters)])
WORKSPACES = [
	(
		"Sales",
		"storefront",
		SALES,
		[
			("Lead", "person_add", None),
			("Opportunity", "handshake", None),
			("Quotation", "request_quote", None),
			("Sales Order", "shopping_cart", None),
			("Customer", "business", None),
		],
	),
	(
		"Projects",
		"engineering",
		PROJECTS,
		[
			("Project", "folder_open", '[["status", "=", "Open"]]'),
			("Task", "task_alt", '[["status", "not in", ["Completed", "Cancelled"]]]'),
			("Vehicle Trip", "local_shipping", None),
		],
	),
	(
		"Field",
		"construction",
		["Projects User", "Employee"],
		[
			("Task", "task_alt", '[["status", "not in", ["Completed", "Cancelled"]]]'),
			("Employee Checkin", "location_on", None),
			("Vehicle Trip", "local_shipping", None),
		],
	),
	(
		"Purchase",
		"inventory_2",
		PURCHASE,
		[
			("Material Request", "assignment", None),
			("Purchase Order", "receipt_long", None),
			("Purchase Receipt", "move_to_inbox", None),
			("Purchase Invoice", "request_page", None),
			("Supplier", "local_mall", None),
		],
	),
	(
		"HR",
		"badge",
		[*HR, "Employee"],
		[
			("Leave Application", "event_busy", None),
			("Attendance", "how_to_reg", None),
			("Employee Advance", "payments", None),
			("Expense Claim", "receipt", None),
			("Employee", "group", None),
		],
	),
	(
		"Accounts",
		"account_balance",
		ACCOUNTS,
		[
			("Payment Entry", "currency_rupee", None),
			("Employee Advance", "payments", '[["docstatus", "=", 1], ["status", "=", "Unpaid"]]'),
			("Expense Claim", "receipt", '[["docstatus", "=", 0]]'),
			("Purchase Invoice", "request_page", '[["docstatus", "=", 0]]'),
		],
	),
	(
		"Management",
		"insights",
		["System Manager"],
		[
			("Sales Order", "shopping_cart", None),
			("Project", "folder_open", None),
			("Quotation", "request_quote", '[["status", "=", "Open"]]'),
		],
	),
]

ERP = "erpnext"
# doctype -> [(label, target, method, condition)]
CREATE_ACTIONS = {
	"Lead": [
		("Opportunity", "Opportunity", f"{ERP}.crm.doctype.lead.lead.make_opportunity", None),
		("Quotation", "Quotation", f"{ERP}.crm.doctype.lead.lead.make_quotation", None),
		("Customer", "Customer", f"{ERP}.crm.doctype.lead.lead.make_customer", None),
	],
	"Opportunity": [
		("Quotation", "Quotation", f"{ERP}.crm.doctype.opportunity.opportunity.make_quotation", None),
	],
	"Quotation": [
		(
			"Sales Order",
			"Sales Order",
			f"{ERP}.selling.doctype.quotation.quotation.make_sales_order",
			"doc.docstatus == 1",
		),
	],
	"Sales Order": [
		(
			"Project",
			"Project",
			f"{ERP}.selling.doctype.sales_order.sales_order.make_project",
			"doc.docstatus == 1",
		),
		(
			"Material Request",
			"Material Request",
			f"{ERP}.selling.doctype.sales_order.sales_order.make_material_request",
			"doc.docstatus == 1",
		),
	],
	"Material Request": [
		(
			"Purchase Order",
			"Purchase Order",
			f"{ERP}.stock.doctype.material_request.material_request.make_purchase_order",
			"doc.docstatus == 1",
		),
	],
	"Purchase Order": [
		(
			"Purchase Receipt",
			"Purchase Receipt",
			f"{ERP}.buying.doctype.purchase_order.purchase_order.make_purchase_receipt",
			"doc.docstatus == 1",
		),
		(
			"Purchase Invoice",
			"Purchase Invoice",
			f"{ERP}.buying.doctype.purchase_order.purchase_order.make_purchase_invoice",
			"doc.docstatus == 1",
		),
	],
	"Purchase Receipt": [
		(
			"Purchase Invoice",
			"Purchase Invoice",
			f"{ERP}.stock.doctype.purchase_receipt.purchase_receipt.make_purchase_invoice",
			"doc.docstatus == 1",
		),
	],
}


def execute():
	for seq, (name, icon, roles, items) in enumerate(WORKSPACES, start=1):
		if frappe.db.exists("Mobile Workspace", name):
			continue
		frappe.get_doc(
			{
				"doctype": "Mobile Workspace",
				"workspace_name": name,
				"icon": icon,
				"sequence": seq * 10,
				"enabled": 1,
				"roles": [{"role": r} for r in roles if frappe.db.exists("Role", r)],
				"items": [
					{"document_type": dt, "icon": ic, "default_filters": flt, "show_count": 1}
					for dt, ic, flt in items
					if frappe.db.exists("DocType", dt)
				],
			}
		).insert(ignore_permissions=True)

	for doctype, actions in CREATE_ACTIONS.items():
		if frappe.db.exists("Mobile DocType Setting", doctype) or not frappe.db.exists("DocType", doctype):
			continue
		frappe.get_doc(
			{
				"doctype": "Mobile DocType Setting",
				"document_type": doctype,
				"create_actions": [
					{"label": label, "target_doctype": target, "method": method, "condition": cond}
					for label, target, method, cond in actions
				],
			}
		).insert(ignore_permissions=True)
