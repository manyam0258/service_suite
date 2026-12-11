"""Remove the old Division dropdown from Item.

It was made on the site (Sub Station / NABL), nothing reads it, and documents
now take their Division from the project. Deleting the Custom Field keeps the
database column and its values, so the field can be added back if missed;
`bench trim-tables` would drop them for good.
"""

import frappe

FIELD = "Item-custom_division"


def execute():
	if frappe.db.exists("Custom Field", FIELD):
		frappe.delete_doc("Custom Field", FIELD, ignore_permissions=True)
		frappe.clear_cache(doctype="Item")
