import frappe
from frappe import _
from frappe.model.document import Document


def split_fields(value: str | None) -> list[str]:
	return [f.strip() for f in (value or "").replace("\n", ",").split(",") if f.strip()]


class MobileDocTypeSetting(Document):
	"""How one doctype looks in the mobile app's generic screens (list card, hidden fields, create-next actions)."""

	def validate(self):
		meta = frappe.get_meta(self.document_type)
		single = [self.title_field, self.status_field, self.amount_field, self.date_field]
		for fieldname in (
			[f for f in single if f] + split_fields(self.subtitle_fields) + split_fields(self.hidden_fields)
		):
			if fieldname != "name" and not meta.has_field(fieldname):
				frappe.throw(_("{0} has no field {1}").format(self.document_type, fieldname))

		for row in self.create_actions:
			self.validate_method(row)

	def validate_method(self, row):
		try:
			method = frappe.get_attr(row.method)
		except Exception:
			frappe.throw(_("Row {0}: method {1} was not found").format(row.idx, row.method))
		if method not in frappe.whitelisted:
			frappe.throw(_("Row {0}: method {1} is not whitelisted").format(row.idx, row.method))
		if row.condition:
			try:
				compile(row.condition, "<condition>", "eval")
			except SyntaxError:
				frappe.throw(_("Row {0}: the condition is not a valid expression").format(row.idx))
