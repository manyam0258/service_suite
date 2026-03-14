import frappe

def copy_ad_from_quotation(doc, method=None):
    """
    On Sales Order before_insert:
    Copy Accounting Dimensions from the source Quotation header
    into the Sales Order header fields.
    """
    # Collect all unique quotation references from items
    quotation_names = list({
        item.quotation_no
        for item in doc.items
        if item.get("quotation_no")
    })

    if not quotation_names:
        return  # SO not created from a Quotation

    # Use the first quotation (typical case: one SO from one Quotation)
    quotation_name = quotation_names[0]

    try:
        quotation = frappe.get_doc("Quotation", quotation_name)
    except frappe.DoesNotExistError:
        frappe.log_error(f"Quotation {quotation_name} not found during AD copy", "Service Suite")
        return

    # Field mapping: Quotation custom field → Sales Order field
    # Adjust mapping if field names differ in the actual site
    ad_mapping = {
        "custom_liason_type":   "liason_type",
        "custom_sub_division":  "sub_division",
        "custom_cost_center":   "cost_center",
        "custom_branch":        "branch",
        "custom_division":      "division",
    }

    for q_field, so_field in ad_mapping.items():
        value = quotation.get(q_field)
        if value and not doc.get(so_field):
            # Only copy if destination is currently blank
            doc.set(so_field, value)

    frappe.logger().info(
        f"[Service Suite] Copied ADs from Quotation {quotation_name} to SO {doc.name}"
    )
