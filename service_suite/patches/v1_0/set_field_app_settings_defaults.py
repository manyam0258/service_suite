"""Save the Field App Settings defaults that were never stored.

A Single doctype keeps its field defaults only once the settings are saved. On
sites where nobody saved Field App Settings, the receipt threshold read as 0,
so the app demanded a receipt for every expense line.
"""

import frappe

DOCTYPE = "Field App Settings"


def execute():
	stored = frappe.db.get_singles_dict(DOCTYPE)
	for df in frappe.get_meta(DOCTYPE).fields:
		if df.default and stored.get(df.fieldname) is None:
			frappe.db.set_single_value(DOCTYPE, df.fieldname, df.default)
