import frappe
from frappe.utils import flt

def copy_from_sales_order(doc, method=None):
    """
    On Project before_insert:
    If project is linked to a Sales Order, copy:
    - Accounting Dimensions
    - Items table into custom_service_items child table
    """
    if not doc.get("sales_order"):
        return

    try:
        so = frappe.get_doc("Sales Order", doc.sales_order)
    except frappe.DoesNotExistError:
        frappe.log_error(
            f"Sales Order {doc.sales_order} not found during Project creation",
            "Service Suite"
        )
        return

    # 1. Copy Accounting Dimensions
    ad_mapping = {
        "liason_type":   "custom_liason_type",
        "sub_division":  "custom_sub_division",
        "cost_center":   "cost_center",       # core field on Project
        "branch":        "custom_branch",
        "division":      "custom_division",
    }

    for so_field, project_field in ad_mapping.items():
        value = so.get(so_field)
        if value and not doc.get(project_field):
            doc.set(project_field, value)

    # 2. Copy Items into custom_service_items
    doc.set("custom_service_items", [])

    for so_item in so.items:
        doc.append("custom_service_items", {
            "item_code":       so_item.item_code,
            "item_name":       so_item.item_name,
            "description":     so_item.description,
            "delivery_date":   so_item.delivery_date,
            "qty":             flt(so_item.qty),
            "completed_qty":   0.0,
            "pending_qty":     flt(so_item.qty),
            "so_detail":       so_item.name,
            "task_status":     "Open",
        })

@frappe.whitelist()
def create_task_from_row(project, row_name):
    """
    Whitelisted method to create a Task from a Project Service Item row
    """
    project_doc = frappe.get_doc("Project", project)
    row = next((r for r in project_doc.custom_service_items if r.name == row_name), None)
    
    if not row:
        frappe.throw(f"Row {row_name} not found in Project {project}")

    if row.linked_task:
        frappe.throw(f"Row already linked to Task {row.linked_task}")

    # Real-world scenario: Task subject is the Item Name, Description is full item description
    task = frappe.get_doc({
        "doctype": "Task",
        "subject": row.item_name or row.item_code,
        "description": row.description,
        "project": project,
        "custom_item_code": row.item_code,
        "custom_total_qty": row.qty,
        "custom_completed_qty": 0,
        "custom_pending_qty": row.qty,
        "custom_delivery_date": row.delivery_date,
        "custom_source_row_name": row.name
    })
    task.insert()

    # Link task back to row
    frappe.db.set_value("Project Service Item", row_name, "linked_task", task.name)
    
    return task.name

def update_project_completion(doc, method=None):
    """
    Called after Project save — recalculates overall completion
    based on service items' completed quantities.
    """
    if not doc.get("custom_service_items"):
        return

    total_qty = sum(flt(row.qty) for row in doc.custom_service_items)
    total_completed = sum(flt(row.completed_qty) for row in doc.custom_service_items)

    if total_qty > 0:
        pct = round((total_completed / total_qty) * 100, 2)
        # Update the standard `percent_complete` field on Project
        frappe.db.set_value("Project", doc.name, "percent_complete", pct, update_modified=False)
