"""Metadata for the app's generic list / detail / form screens.

The standard getdoctype response is ~100 KB per doctype (scripts, list settings, all layouts). The app needs
only fields, permissions, workflow states and the mobile list settings, filtered to what this user may read.
"""

import frappe
from frappe import _
from frappe.model.workflow import get_transitions, get_workflow_name

from service_suite.service_suite.doctype.mobile_doctype_setting.mobile_doctype_setting import split_fields

# Layout-only or desk-only field types the app does not render.
SKIP_FIELDTYPES = {"Column Break", "HTML", "Button", "Fold", "Heading", "Image"}
FIELD_KEYS = (
	"fieldname",
	"label",
	"fieldtype",
	"options",
	"reqd",
	"read_only",
	"hidden",
	"default",
	"depends_on",
	"mandatory_depends_on",
	"read_only_depends_on",
	"in_list_view",
	"in_standard_filter",
	"bold",
	"precision",
	"fetch_from",
	"allow_on_submit",
	"non_negative",
	"description",
)
PTYPES = ("read", "write", "create", "submit", "cancel", "delete")
DATE_FIELDS = ("transaction_date", "posting_date", "date", "expected_end_date", "exp_end_date", "creation")
AMOUNT_FIELDS = ("rounded_total", "grand_total", "total_amount", "advance_amount", "paid_amount", "amount")


@frappe.whitelist()
def get_meta(doctype: str) -> dict:
	if not frappe.has_permission(doctype, "read"):
		frappe.throw(_("Not permitted to read {0}").format(_(doctype)), frappe.PermissionError)

	meta = frappe.get_meta(doctype)
	setting = _setting(doctype)
	hidden = set(split_fields(setting.hidden_fields)) if setting else set()

	data = {
		"doctype": doctype,
		"title_field": meta.title_field,
		"image_field": meta.image_field,
		"is_submittable": meta.is_submittable,
		"search_fields": split_fields(meta.search_fields),
		"sort_field": meta.sort_field or "modified",
		"sort_order": meta.sort_order or "DESC",
		"fields": _fields(meta, hidden=hidden),
		"child_tables": {},
		"permissions": {p: bool(frappe.has_permission(doctype, p)) for p in PTYPES},
		"workflow": _workflow(doctype),
		"list": _list_settings(meta, setting),
	}
	for df in meta.get_table_fields():
		if df.fieldname in hidden or not _readable(meta, df):
			continue
		child = frappe.get_meta(df.options)
		data["child_tables"][df.fieldname] = {
			"doctype": df.options,
			"fields": _fields(child, parenttype=doctype),
		}
	return data


@frappe.whitelist()
def doc_actions(doctype: str, name: str) -> dict:
	"""What this user can do with one document right now: workflow actions, submit/cancel, create-next."""
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")

	workflow = get_workflow_name(doctype)
	transitions = [t.action for t in get_transitions(doc)] if workflow else []
	submittable = doc.meta.is_submittable and not workflow

	return {
		"workflow_actions": sorted(set(transitions)),
		"can_write": bool(doc.has_permission("write")) and doc.docstatus == 0,
		"can_submit": bool(submittable and doc.docstatus == 0 and doc.has_permission("submit")),
		"can_cancel": bool(submittable and doc.docstatus == 1 and doc.has_permission("cancel")),
		"can_assign": True,  # read permission is what assign_to.add checks
		"create_actions": _create_actions(doc),
	}


def _setting(doctype: str):
	if frappe.db.exists("Mobile DocType Setting", doctype):
		return frappe.get_cached_doc("Mobile DocType Setting", doctype)
	return None


def _readable(meta, df, parenttype=None) -> bool:
	return (df.permlevel or 0) in meta.get_permlevel_access("read", parenttype)


def _fields(meta, parenttype=None, hidden=frozenset()) -> list[dict]:
	readable = meta.get_permlevel_access("read", parenttype)
	writable = meta.get_permlevel_access("write", parenttype)
	fields = []
	for df in meta.fields:
		if df.fieldtype in SKIP_FIELDTYPES or (df.permlevel or 0) not in readable:
			continue
		item = {k: df.get(k) for k in FIELD_KEYS if df.get(k) not in (None, "", 0)}
		if df.fieldname in hidden:
			item["hidden"] = 1
		if (df.permlevel or 0) not in writable:
			item["read_only"] = 1
		fields.append(item)
	return fields


def _workflow(doctype: str) -> dict | None:
	name = get_workflow_name(doctype)
	if not name:
		return None
	wf = frappe.get_cached_doc("Workflow", name)
	return {
		"name": name,
		"state_field": wf.workflow_state_field,
		"states": [{"state": s.state, "doc_status": s.doc_status, "style": s.style} for s in wf.states],
	}


def _list_settings(meta, setting) -> dict:
	def first(candidates):
		return next((f for f in candidates if meta.has_field(f) or f == "creation"), None)

	title = (setting and setting.title_field) or meta.title_field or "name"
	status = (setting and setting.status_field) or (
		"workflow_state" if get_workflow_name(meta.name) else ("status" if meta.has_field("status") else None)
	)
	amount = (setting and setting.amount_field) or first(AMOUNT_FIELDS)
	date = (setting and setting.date_field) or first(DATE_FIELDS)
	# The list card shows title, status, amount and date on their own, so default
	# subtitles skip them instead of repeating them.
	shown = {title, status, amount, date}
	in_list = [
		df.fieldname
		for df in meta.fields
		if df.in_list_view and df.fieldtype not in SKIP_FIELDTYPES and df.fieldname not in shown
	]
	return {
		"title_field": title,
		"subtitle_fields": (setting and split_fields(setting.subtitle_fields)) or in_list[:2],
		"status_field": status,
		"amount_field": amount,
		"date_field": date,
	}


def _create_actions(doc) -> list[dict]:
	setting = _setting(doc.doctype)
	if not setting:
		return []
	actions = []
	for row in setting.create_actions:
		if not frappe.has_permission(row.target_doctype, "create"):
			continue
		if row.condition and not frappe.safe_eval(row.condition, None, {"doc": doc.as_dict()}):
			continue
		actions.append({"label": row.label, "target_doctype": row.target_doctype, "method": row.method})
	return actions
