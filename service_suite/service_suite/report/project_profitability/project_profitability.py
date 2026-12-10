"""Project Profitability: ordered value, direct cost by category, margin and budget use per project.

The figures come from service_suite.profitability, the same code the mobile
Project 360 uses, so the desk and the app always agree.
"""

import frappe
from frappe import _
from frappe.utils import flt

from service_suite.profitability import cost_categories, percent, project_money

RISK_LABELS = {
	"loss": _("Loss"),
	"over_budget": _("Over budget"),
	"at_risk": _("At risk"),
	"no_budget": _("No budget"),
	"on_track": _("On track"),
}


def execute(filters=None):
	filters = frappe._dict(filters or {})
	categories = cost_categories()
	columns = get_columns(categories)
	data = get_data(filters, categories)
	return columns, data, None, None, get_summary(data)


def get_columns(categories: list[str]) -> list[dict]:
	columns = [
		{
			"fieldname": "project",
			"label": _("Project"),
			"fieldtype": "Link",
			"options": "Project",
			"width": 110,
		},
		{"fieldname": "project_name", "label": _("Project Name"), "fieldtype": "Data", "width": 180},
		{
			"fieldname": "customer",
			"label": _("Customer"),
			"fieldtype": "Link",
			"options": "Customer",
			"width": 180,
		},
		{
			"fieldname": "division",
			"label": _("Division"),
			"fieldtype": "Link",
			"options": "Division",
			"width": 120,
		},
		{
			"fieldname": "project_manager",
			"label": _("Project Manager"),
			"fieldtype": "Link",
			"options": "User",
			"width": 150,
		},
		{"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 90},
		{"fieldname": "ordered", "label": _("Ordered"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "billed", "label": _("Billed in Tally"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "billing_status", "label": _("Tally Status"), "fieldtype": "Data", "width": 110},
	]
	columns += [
		{"fieldname": _fieldname(category), "label": _(category), "fieldtype": "Currency", "width": 110}
		for category in categories
	]
	columns += [
		{
			"fieldname": "provisional_cost",
			"label": _("Advances Not Yet Claimed"),
			"fieldtype": "Currency",
			"width": 130,
		},
		{"fieldname": "total_cost", "label": _("Total Cost"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "margin", "label": _("Margin"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "margin_pct", "label": _("Margin %"), "fieldtype": "Percent", "width": 90},
		{"fieldname": "budget_total", "label": _("Budget"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "budget_used_pct", "label": _("Budget Used %"), "fieldtype": "Percent", "width": 100},
		{
			"fieldname": "committed_cost",
			"label": _("Open Purchase Orders"),
			"fieldtype": "Currency",
			"width": 120,
		},
		{"fieldname": "risk", "label": _("Risk"), "fieldtype": "Data", "width": 100},
	]
	return columns


def get_data(filters, categories: list[str]) -> list[dict]:
	project_filters = {}
	if filters.status:
		project_filters["status"] = filters.status
	if filters.division:
		project_filters["custom_division"] = filters.division
	if filters.project_manager:
		project_filters["custom_project_manager"] = filters.project_manager
	if filters.customer:
		project_filters["customer"] = filters.customer

	projects = frappe.get_list(
		"Project",
		filters=project_filters,
		fields=["name", "project_name", "customer", "custom_division", "custom_project_manager", "status"],
		order_by="name desc",
		limit_page_length=0,
	)
	money = project_money([p.name for p in projects])

	data = []
	for project in projects:
		summary = money[project.name]
		if filters.risk and summary["risk"] != filters.risk:
			continue
		actual = {row["category"]: row["actual"] for row in summary["by_category"]}
		row = {
			"project": project.name,
			"project_name": project.project_name,
			"customer": project.customer,
			"division": project.custom_division,
			"project_manager": project.custom_project_manager,
			"status": project.status,
			"ordered": summary["ordered"],
			"billed": summary["billed"]["amount"],
			"billing_status": summary["billed"]["status"],
			"provisional_cost": summary["provisional_cost"],
			"total_cost": summary["total_cost"],
			"margin": summary["margin"],
			"margin_pct": summary["margin_pct"],
			"budget_total": summary["budget_total"],
			"budget_used_pct": summary["budget_used_pct"],
			"committed_cost": summary["committed_cost"],
			"risk": RISK_LABELS.get(summary["risk"], summary["risk"]),
		}
		for category in categories:
			row[_fieldname(category)] = actual.get(category, 0.0)
		data.append(row)
	return data


def get_summary(data: list[dict]) -> list[dict]:
	ordered = sum(flt(row["ordered"]) for row in data)
	cost = sum(flt(row["total_cost"]) for row in data)
	margin = ordered - cost
	losses = sum(1 for row in data if flt(row["margin"]) < 0 and flt(row["ordered"]))
	return [
		{"value": ordered, "label": _("Ordered"), "datatype": "Currency"},
		{"value": cost, "label": _("Total Cost"), "datatype": "Currency"},
		{
			"value": margin,
			"label": _("Margin"),
			"datatype": "Currency",
			"indicator": "Red" if margin < 0 else "Green",
		},
		{"value": percent(margin, ordered) or 0, "label": _("Margin %"), "datatype": "Percent"},
		{
			"value": losses,
			"label": _("Projects at a Loss"),
			"datatype": "Int",
			"indicator": "Red" if losses else "Green",
		},
	]


def _fieldname(category: str) -> str:
	return "cost_" + frappe.scrub(category)
