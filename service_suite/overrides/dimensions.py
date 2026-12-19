"""Accounting dimensions follow the project, and item rows follow the header.

The Sales Order's dimensions are copied to its Project when the project is made
(overrides/project.py). Everything recorded against the project afterwards
(invoices, payments, purchases, advances, claims, stock) takes the project's
dimensions and cost center here, so income and expense line up per project
(OP-9). Item rows carry the same dimensions as their document (OP-13), unless a
row belongs to another project.

Only empty header fields are filled: a value someone chose on purpose stays.
"""

import frappe
from frappe.permissions import add_permission, update_permission_property

DIMENSIONS = ("branch", "division", "sub_division", "liason_type")

# Document field -> Project field
PROJECT_FIELDS = {
	"branch": "custom_branch",
	"division": "custom_division",
	"sub_division": "custom_sub_division",
	"liason_type": "custom_liason_type",
	"cost_center": "cost_center",
}

# Employee Advance is not an accounting-dimension doctype; it carries them in custom fields.
CUSTOM_HEADER_FIELDS = {
	"Employee Advance": {
		"project": "custom_project",
		"branch": "custom_branch",
		"division": "custom_division",
		"sub_division": "custom_sub_division",
		"cost_center": "custom_cost_center",
	},
}


MASTERS = ("Branch", "Division", "Sub Division", "Liaison Type")


def ensure_access():
	"""Let everyone on the desk pick these names; opening or changing them stays with their own roles.

	The forms fill them in from the project. Anyone who may not pick them met a
	"no permission" popup there, and the project reports refused to open (DV-22).
	"""
	for doctype in MASTERS:
		rule = {"parent": doctype, "role": "Desk User", "permlevel": 0}
		if not frappe.db.exists("DocType", doctype) or frappe.db.exists("Custom DocPerm", rule):
			continue
		add_permission(doctype, "Desk User", 0, ptype="select")
		for ptype in ("read", "report", "export", "print", "email", "share"):
			update_permission_property(doctype, "Desk User", 0, ptype, 0)  # on by default in a new rule


def apply(doc, method=None):
	"""validate: fill the document's dimensions from its project, then make item rows match."""
	if doc.docstatus == 2:
		return
	projects = {}
	fields = _header_fields(doc)
	project = doc.get(fields.get("project", "project")) or _single_row_project(doc)
	if project:
		values = _project_values(project, projects)
		for key, field in fields.items():
			if key != "project" and not doc.get(field) and values.get(key):
				doc.set(field, values[key])

	header = {key: doc.get(field) for key, field in fields.items() if key != "project"}
	for row in _dimension_rows(doc):
		row_project = row.get("project")
		if row_project and row_project != project:
			_fill(row, _project_values(row_project, projects), overwrite=False)
		elif any(header.values()):
			_fill(row, header, overwrite=True)
		elif row_project:
			# Documents with no dimensions on the header (Material Request, Journal Entry).
			_fill(row, _project_values(row_project, projects), overwrite=False)


def _fill(row, values, overwrite):
	for key in (*DIMENSIONS, "cost_center"):
		value = values.get(key)
		if not value or not row.meta.has_field(key):
			continue
		# Dimensions must match the header; a row's own cost center is only filled when empty.
		if (overwrite and key in DIMENSIONS) or not row.get(key):
			row.set(key, value)


def _header_fields(doc) -> dict:
	if doc.doctype in CUSTOM_HEADER_FIELDS:
		return {k: f for k, f in CUSTOM_HEADER_FIELDS[doc.doctype].items() if doc.meta.has_field(f)}
	return {key: key for key in ("project", *DIMENSIONS, "cost_center") if doc.meta.has_field(key)}


def _dimension_rows(doc):
	for table in doc.meta.get_table_fields():
		child = frappe.get_meta(table.options)
		if any(child.has_field(key) for key in DIMENSIONS):
			yield from doc.get(table.fieldname) or []


def _single_row_project(doc) -> str | None:
	"""A document without a header project (Purchase Order, Journal Entry) whose rows all share one."""
	found = {row.get("project") for row in _dimension_rows(doc) if row.get("project")}
	return found.pop() if len(found) == 1 else None


def _project_values(project: str, cache: dict) -> dict:
	if project not in cache:
		meta = frappe.get_meta("Project")
		wanted = {key: field for key, field in PROJECT_FIELDS.items() if meta.has_field(field)}
		row = frappe.db.get_value("Project", project, list(wanted.values()), as_dict=True) or {}
		cache[project] = {key: row.get(field) for key, field in wanted.items()}
	return cache[project]
