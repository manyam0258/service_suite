"""Project controller extension.

Adds a "Service Qty" percent-complete method: completion is the share of
service-item quantity completed, so it no longer fights ERPNext's
task-count calculation (assessment defect D1).

Frappe uses only the last override_doctype_class for a doctype, and HRMS
already overrides Project (EmployeeProject adds Expense Claim totals to
project costing). So this class inherits HRMS's, keeping that behaviour; v16
also requires overrides to inherit from the class they replace.
"""

import frappe
from frappe import _
from frappe.utils import flt, fmt_money, getdate, today
from hrms.overrides.employee_project import EmployeeProject

from service_suite.api.mobile.purchase import can_capture
from service_suite.api.mobile.utils import has_any_role
from service_suite.project_manager import (
	BILLING_ROLES,
	can_plan,
	can_see_money,
	check_biller,
	check_handover,
	validate_manager,
)

SERVICE_QTY = "Service Qty"
SERVICE_ITEM_DOCTYPE = "Project Service Item"

# Set by the project's manager only, in the app and on the desk (OP-19).
PLANNING_FIELDS = (
	"custom_project_manager",
	"status",
	"percent_complete_method",
	"percent_complete",
	"expected_start_date",
	"expected_end_date",
	"customer",
	"sales_order",
	"estimated_costing",
	"cost_center",
	"custom_liason_amount",
	"custom_liason_type",
	"custom_sub_division",
	"custom_branch",
	"custom_division",
)
PLANNING_TABLES = {
	"custom_service_items": ("item_code", "qty", "delivery_date"),
	"custom_budget_items": ("cost_category", "budget_amount", "remarks"),
}
# Set by accounts only. In the order of tally_billing().
TALLY_FIELDS = (
	"custom_tally_billing_status",
	"custom_tally_billed_amount",
	"custom_tally_invoice_ref",
	"custom_tally_billed_on",
)
TALLY_STATUSES = ("Not Billed", "Partly Billed", "Fully Billed")
NOT_BILLED = ("Not Billed", 0, None, None)
# Shown to the project's manager and to project, accounts and sales managers only.
MONEY_FIELDS = (
	"estimated_costing",
	"total_costing_amount",
	"total_expense_claim",
	"total_purchase_cost",
	"total_sales_amount",
	"total_billable_amount",
	"total_billed_amount",
	"total_consumed_material_cost",
	"custom_liason_amount",
	"custom_budget_section",
	"custom_tally_section",
	"margin",
)


class ServiceSuiteProject(EmployeeProject):
	def onload(self):
		"""Tell the form what this user may see and change here, as the app does."""
		super().onload()
		locked = [] if can_plan(self) else [*PLANNING_FIELDS, *PLANNING_TABLES]
		if not has_any_role(*BILLING_ROLES):
			locked += TALLY_FIELDS
		self.set_onload("locked", locked)
		self.set_onload("hidden", [] if can_see_money(self) else list(MONEY_FIELDS))
		self.set_onload("can_capture_bill", self.status == "Open" and can_capture(self))

	def validate(self):
		# Before ERPNext recalculates the status and percent complete.
		self.validate_planning()
		self.validate_tally_billing()
		self.validate_sales_order()
		self.keep_task_progress()
		super().validate()
		self.validate_estimated_cost()
		self.validate_project_manager()
		self.validate_budget()

	def validate_planning(self):
		"""Only the project's manager plans it (OP-19). Others may still edit the rest, such as the notes."""
		before = self.get_doc_before_save()
		if not before or self.flags.ignore_permissions or can_plan(before):
			return
		changed = [
			field
			for field in PLANNING_FIELDS
			# Worked out from the tasks, or taken from the order, unless typed.
			if not (field == "percent_complete" and self.percent_complete_method != "Manual")
			and not (field == "cost_center" and self.sales_order)
			and _values(self, [field]) != _values(before, [field])
		] + [
			table
			for table, columns in PLANNING_TABLES.items()
			if [_values(row, columns) for row in self.get(table)]
			!= [_values(row, columns) for row in before.get(table)]
		]
		if changed:
			frappe.throw(
				_("Only the project manager can change: {0}").format(
					", ".join(_(self.meta.get_label(field)) for field in changed)
				),
				frappe.PermissionError,
			)

	def validate_tally_billing(self):
		"""Accounts record what they billed in Tally, and record it completely (OP-19)."""
		before = self.get_doc_before_save()
		values = _values(self, TALLY_FIELDS)
		if values == (_values(before, TALLY_FIELDS) if before else ["Not Billed", None, None, None]):
			return
		if not self.flags.ignore_permissions:
			check_biller()
		self.update(dict(zip(TALLY_FIELDS, tally_billing(*values), strict=True)))

	def validate_sales_order(self):
		"""An order is handed over once, by sales or a projects manager, as in the app."""
		if not self.sales_order or not self.has_value_changed("sales_order"):
			return
		if self.is_new() and not self.flags.ignore_permissions:
			check_handover()
		other = frappe.db.get_value(
			"Project", {"sales_order": self.sales_order, "name": ("!=", self.name)}, "name"
		)
		if other:
			frappe.throw(_("Sales Order {0} already has project {1}.").format(self.sales_order, other))

	def keep_task_progress(self):
		"""Tasks write their progress straight to the service rows (DV-28).

		A form opened before that still holds the old numbers; saving it must not
		bring them back.
		"""
		before = self.get_doc_before_save()
		saved = {row.name: row for row in before.get("custom_service_items")} if before else {}
		for row in self.get("custom_service_items"):
			if row.name in saved:
				for field in ("completed_qty", "task_status", "linked_task"):
					row.set(field, saved[row.name].get(field))
				row.pending_qty = flt(row.qty) - flt(row.completed_qty)

	def validate_project_manager(self):
		"""Every new project needs a manager: advances route to them for approval.

		The manager must have the Project Lead role (OP-1). Existing projects
		are not forced, so older records still save.
		Set flags.ignore_project_manager to skip (imports, scripts).
		"""
		if self.flags.ignore_project_manager:
			return
		manager = self.get("custom_project_manager")
		if self.is_new() and not manager:
			frappe.throw(_("Please set the Project Manager"), title=_("Project Manager Required"))
		if manager and (self.is_new() or self.has_value_changed("custom_project_manager")):
			validate_manager(manager)

	def validate_budget(self):
		rows = self.get("custom_budget_items")
		seen = set()
		for row in rows:
			if row.cost_category in seen:
				frappe.throw(_("Cost category {0} is listed twice").format(row.cost_category))
			if flt(row.budget_amount) < 0:
				frappe.throw(_("Budget for {0} cannot be negative").format(row.cost_category))
			seen.add(row.cost_category)
		self.custom_total_budget = sum(flt(row.budget_amount) for row in rows)

	def validate_estimated_cost(self):
		"""Estimated cost may not exceed the Sales Order grand total.

		Moved from the "Estimated Cost Validation" server script, so it runs even
		where server scripts are disabled.
		"""
		if not self.sales_order:
			return
		estimated = flt(self.estimated_costing)
		so_total, currency = frappe.db.get_value(
			"Sales Order", self.sales_order, ["grand_total", "currency"]
		) or (0, None)
		so_total = flt(so_total)
		if estimated > so_total:
			frappe.throw(
				_("Estimated Cost ({0}) cannot exceed the Sales Order Grand Total ({1})").format(
					fmt_money(estimated, currency=currency), fmt_money(so_total, currency=currency)
				)
			)

	def update_project(self):
		# Task.on_update calls this on a *cached* Project, whose service rows may
		# be stale. Task sync has already written the rows, so read them from DB.
		self.flags.service_rows_from_db = True
		try:
			super().update_project()
		finally:
			self.flags.service_rows_from_db = False

	def update_percent_complete(self):
		if self.percent_complete_method != SERVICE_QTY:
			return super().update_percent_complete()

		self.percent_complete = service_qty_percent(self._service_rows())

		# Same status rule ERPNext applies to its automatic methods.
		if self.status in ("Cancelled", "On hold"):
			return
		self.status = "Completed" if self.percent_complete == 100 else "Open"

	def _service_rows(self):
		if self.flags.service_rows_from_db and not self.is_new():
			return frappe.get_all(
				SERVICE_ITEM_DOCTYPE,
				filters={"parent": self.name, "parenttype": "Project", "parentfield": "custom_service_items"},
				fields=["qty", "completed_qty"],
			)
		return self.get("custom_service_items") or []


def tally_billing(status, amount, invoice_ref, billed_on) -> tuple:
	"""The Tally fields, checked and complete, in the order of TALLY_FIELDS."""
	if status not in TALLY_STATUSES:
		frappe.throw(_("Unknown billing status {0}").format(status))
	if status == "Not Billed":
		return NOT_BILLED
	if flt(amount) <= 0:
		frappe.throw(_("Enter the amount billed in Tally."))
	invoice_ref = (invoice_ref or "").strip()
	if not invoice_ref:
		frappe.throw(_("Enter the Tally invoice reference."))
	billed_on = getdate(billed_on or today())
	if billed_on > getdate(today()):
		frappe.throw(_("The billing date cannot be in the future."))
	return status, flt(amount), invoice_ref, billed_on


def _values(doc, fields) -> list:
	"""Values that compare equal whether they come from a form or from the database."""
	values = doc.get_valid_dict(convert_dates_to_str=True)
	return [values.get(field) or None for field in fields]


def service_qty_percent(rows) -> float:
	total = sum(flt(r.get("qty")) for r in rows)
	if total <= 0:
		return 0.0
	completed = sum(min(flt(r.get("completed_qty")), flt(r.get("qty"))) for r in rows)
	return flt(completed / total * 100, 2)
