"""Department workspaces for the app's Modules tab, filtered by the user's roles and permissions."""

import json

import frappe


@frappe.whitelist()
def workspaces(with_counts: int | str = 1) -> list[dict]:
	roles = set(frappe.get_roles())
	is_admin = "System Manager" in roles
	result = []

	for ws in frappe.get_all(
		"Mobile Workspace", filters={"enabled": 1}, fields=["name", "icon"], order_by="sequence asc, name asc"
	):
		doc = frappe.get_cached_doc("Mobile Workspace", ws.name)
		allowed = {r.role for r in doc.roles}
		if allowed and not is_admin and not (allowed & roles):
			continue

		items = [_item(row, int(with_counts or 0)) for row in doc.items]
		items = [i for i in items if i]
		if items:
			result.append({"name": doc.name, "icon": doc.icon, "items": items})
	return result


def _item(row, with_counts: int) -> dict | None:
	doctype = row.document_type
	if not frappe.has_permission(doctype, "read"):
		return None

	filters = json.loads(row.default_filters) if row.default_filters else []
	item = {
		"doctype": doctype,
		"label": row.label or doctype,
		"icon": row.icon,
		"filters": filters,
		"can_create": bool(frappe.has_permission(doctype, "create")),
	}
	if with_counts and row.show_count:
		item["count"] = count_visible(doctype, filters)
	return item


def count_visible(doctype: str, filters) -> int:
	"""Count only the records this user may see (user permissions and permission queries apply)."""
	rows = frappe.get_list(doctype, filters=filters, fields=["count(name) as total"], order_by=None)
	return rows[0].total if rows else 0
