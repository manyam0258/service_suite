import json

import frappe
from frappe import _
from frappe.model.document import Document


class MobileWorkspace(Document):
	"""A department area in the mobile app's Modules tab: who sees it, and which document types it lists."""

	def validate(self):
		seen = set()
		for row in self.items:
			if row.document_type in seen:
				frappe.throw(_("{0} is listed twice").format(row.document_type))
			seen.add(row.document_type)
			if frappe.get_meta(row.document_type).istable:
				frappe.throw(_("{0} is a child table and cannot be listed").format(row.document_type))
			if row.default_filters:
				try:
					filters = json.loads(row.default_filters)
				except ValueError:
					frappe.throw(_("Row {0}: default filters must be valid JSON").format(row.idx))
				if not isinstance(filters, list | dict):
					frappe.throw(_("Row {0}: default filters must be a list or an object").format(row.idx))
