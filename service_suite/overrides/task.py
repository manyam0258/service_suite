import frappe
from frappe.utils import flt

def update_qty_on_task_change(doc, method=None):
    """
    On Task save: recalculate pending_qty, update linked
    Project Service Item row, and refresh Project completion.
    """
    total = flt(doc.custom_total_qty)
    completed = flt(doc.custom_completed_qty)

    if completed > total:
        frappe.throw(
            f"Completed Qty ({completed}) cannot exceed Total Qty ({total}) for Task {doc.name}"
        )

    pending = total - completed
    doc.custom_pending_qty = pending

    # Sync back to Project Service Item row
    _sync_to_project_row(doc, completed, pending)

def _sync_to_project_row(task_doc, completed_qty, pending_qty):
    if not task_doc.get("custom_source_row_name"):
        return

    row_name = task_doc.custom_source_row_name

    if not frappe.db.exists("Project Service Item", row_name):
        return

    frappe.db.set_value(
        "Project Service Item",
        row_name,
        {
            "completed_qty": completed_qty,
            "pending_qty":   pending_qty,
            "task_status":   task_doc.status,
        },
        update_modified=False
    )

    # Recalculate Project percent_complete
    project_name = frappe.db.get_value(
        "Project Service Item", row_name, "parent"
    )
    if project_name:
        _recalculate_project_completion(project_name)

def _recalculate_project_completion(project_name):
    rows = frappe.get_all(
        "Project Service Item",
        filters={"parent": project_name, "parentfield": "custom_service_items"},
        fields=["qty", "completed_qty"]
    )

    total_qty = sum(flt(r.qty) for r in rows)
    total_completed = sum(flt(r.completed_qty) for r in rows)

    pct = round((total_completed / total_qty) * 100, 2) if total_qty > 0 else 0.0

    frappe.db.set_value(
        "Project", project_name, "percent_complete", pct, update_modified=False
    )
