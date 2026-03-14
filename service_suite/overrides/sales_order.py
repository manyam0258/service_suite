import frappe

def copy_ad_from_quotation(doc, method=None):
    """
    On Sales Order before_insert or validate:
    Copy Accounting Dimensions from the source Quotation header
    into the Sales Order header fields.
    """
    # Collect all unique quotation references from items
    quotation_names = list({
        item.get("quotation_no") or item.get("prevdoc_docname")
        for item in doc.items
        if (item.get("quotation_no") or item.get("prevdoc_docname"))
        and (item.get("quotation_item") or item.get("prevdoc_doctype") == "Quotation")
    })

    if not quotation_names:
        return

    # Use the first quotation found
    quotation_name = quotation_names[0]

    # Optimization: Only fetch if not already in context
    try:
        quotation = frappe.get_doc("Quotation", quotation_name)
    except frappe.DoesNotExistError:
        return

    # Field mapping: Quotation custom field -> Sales Order field
    ad_mapping = {
        "custom_liason_type":   "liason_type",
        "custom_sub_division":  "sub_division",
        "custom_cost_center":   "cost_center",
        "custom_branch":        "branch",
        "custom_division":      "division",
        "custom_project":       "project",
    }

    modified = False
    for q_field, so_field in ad_mapping.items():
        value = quotation.get(q_field)
        if value and not doc.get(so_field):
            doc.set(so_field, value)
            modified = True

    if modified:
        frappe.msgprint(f"Copied Accounting Dimensions from Quotation {quotation_name}", alert=True)
