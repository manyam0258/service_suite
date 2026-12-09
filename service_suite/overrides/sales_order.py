import frappe

# Quotation field -> Sales Order field. Quotation is not an accounting-dimension
# doctype, so it carries its dimensions in custom_* fields.
QUOTATION_TO_SO_DIMENSIONS = {
	"custom_liason_type": "liason_type",
	"custom_sub_division": "sub_division",
	"custom_cost_center": "cost_center",
	"custom_branch": "branch",
	"custom_division": "division",
	"custom_project": "project",
}


def copy_ad_from_quotation(doc, method=None):
	"""Sales Order before_insert / validate: fill empty dimension fields from the source Quotation."""
	if doc.docstatus != 0:
		return

	quotation_name = next(
		(item.prevdoc_docname for item in doc.items if item.get("prevdoc_docname")),
		None,
	)
	if not quotation_name:
		return

	targets = {q: so for q, so in QUOTATION_TO_SO_DIMENSIONS.items() if not doc.get(so)}
	if not targets:
		return

	values = frappe.db.get_value("Quotation", quotation_name, list(targets), as_dict=True)
	if not values:
		return

	for q_field, so_field in targets.items():
		if values.get(q_field):
			doc.set(so_field, values[q_field])
