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
from frappe.utils import flt, fmt_money
from hrms.overrides.employee_project import EmployeeProject

from service_suite.project_manager import validate_manager

SERVICE_QTY = "Service Qty"
SERVICE_ITEM_DOCTYPE = "Project Service Item"


class ServiceSuiteProject(EmployeeProject):
	def validate(self):
		super().validate()
		self.validate_estimated_cost()
		self.validate_project_manager()
		self.set_total_budget()

	def validate_project_manager(self):
		"""Every new project needs a manager: advances route to them for approval.

		The manager must have the Project Manager role (OP-1). Existing projects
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

	def set_total_budget(self):
		self.custom_total_budget = sum(
			flt(row.budget_amount) for row in self.get("custom_budget_items") or []
		)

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


def service_qty_percent(rows) -> float:
	total = sum(flt(r.get("qty")) for r in rows)
	if total <= 0:
		return 0.0
	completed = sum(min(flt(r.get("completed_qty")), flt(r.get("qty"))) for r in rows)
	return flt(completed / total * 100, 2)
