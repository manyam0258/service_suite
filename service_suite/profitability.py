"""Project profitability: what a project earned and what it cost, by cost category.

One source of truth for the mobile Project 360, My Projects and the desk
Project Profitability report. Phase 1 model (decided 2026-12-09):

- Revenue is what was ordered: the net value of the project's submitted Sales
  Orders. Billing happens in Tally, so the Project carries a "billed in Tally"
  marker instead of Sales Invoices.
- Actual cost is direct cost only (no salaries), each in a cost category:
  submitted Purchase Invoice lines (category from the Item, default Purchases),
  sanctioned Expense Claim lines (category from the Expense Claim Type, default
  Other) and completed Vehicle Trips not already billed on a Purchase Invoice
  (Vehicle).
- Provisional cost: advances paid for the project but not yet claimed or
  returned. It counts in the total cost and the margin, but has no category.
- Committed cost: submitted Purchase Orders not yet invoiced. Shown only; it is
  not in the total, so nothing is counted twice when the invoice arrives.
"""

import frappe
from frappe.utils import flt

# Share of the budget at which a project is flagged "at risk".
AT_RISK_SHARE = 0.9
FALLBACK_PURCHASE = "Purchases"
FALLBACK_EXPENSE = "Other"


def cost_categories() -> list[str]:
	"""Project cost categories in display order (a master, OP-8)."""
	return frappe.get_all("Project Cost Category", order_by="sort_order asc, name asc", pluck="name")


def project_money(projects: list[str]) -> dict[str, dict]:
	"""Revenue, cost, margin and budget use for each project, keyed by project name."""
	projects = list(dict.fromkeys(p for p in projects if p))
	if not projects:
		return {}

	categories = cost_categories()
	costs = _costs(projects)
	ordered = _ordered(projects)
	budgets = _budgets(projects)
	details = {
		row.name: row
		for row in frappe.get_all(
			"Project",
			filters={"name": ("in", projects)},
			fields=[
				"name",
				"custom_tally_billing_status",
				"custom_tally_billed_amount",
				"custom_tally_invoice_ref",
				"custom_tally_billed_on",
				"custom_liason_amount",
			],
		)
	}

	result = {}
	for project in projects:
		cost = costs[project]
		budget = budgets[project]
		actual = sum(cost["actual"].values())
		total = actual + cost["provisional"]
		revenue = ordered.get(project, 0.0)
		budget_total = sum(budget.values())
		margin = revenue - total
		detail = details.get(project) or frappe._dict()

		by_category = []
		for category in categories + [c for c in cost["actual"] if c not in categories]:
			spent = cost["actual"].get(category, 0.0)
			planned = budget.get(category, 0.0)
			if spent or planned:
				by_category.append(
					{
						"category": category,
						"budget": planned,
						"actual": spent,
						"used_pct": percent(spent, planned),
						"over": bool(planned) and spent > planned,
					}
				)

		result[project] = {
			"ordered": revenue,
			"billed": {
				"status": detail.custom_tally_billing_status or "Not Billed",
				"amount": flt(detail.custom_tally_billed_amount),
				"invoice_ref": detail.custom_tally_invoice_ref,
				"billed_on": detail.custom_tally_billed_on,
			},
			"actual_cost": actual,
			"provisional_cost": cost["provisional"],
			"committed_cost": cost["committed"],
			"total_cost": total,
			"margin": margin,
			"margin_pct": percent(margin, revenue),
			"budget_total": budget_total,
			"budget_used_pct": percent(total, budget_total),
			"planned_liaison": flt(detail.custom_liason_amount),
			"by_category": by_category,
			"risk": risk(total, budget_total, margin, revenue),
		}
	return result


def percent(part: float, whole: float) -> float | None:
	return round(flt(part) / flt(whole) * 100, 1) if flt(whole) else None


def risk(total: float, budget_total: float, margin: float, revenue: float) -> str:
	"""loss > over_budget > at_risk > no_budget > on_track."""
	if revenue and margin < 0:
		return "loss"
	if not budget_total:
		return "no_budget"
	if total > budget_total:
		return "over_budget"
	if total >= AT_RISK_SHARE * budget_total:
		return "at_risk"
	return "on_track"


def _costs(projects: list[str]) -> dict[str, dict]:
	out = {p: {"actual": {}, "provisional": 0.0, "committed": 0.0} for p in projects}
	params = {"projects": tuple(projects)}

	def add(rows):
		for project, category, amount in rows:
			if project in out:
				actual = out[project]["actual"]
				actual[category] = actual.get(category, 0.0) + flt(amount)

	# Purchase Invoice lines: the line's project, else the invoice's.
	add(
		frappe.db.sql(
			"""
			select coalesce(nullif(pii.project, ''), pi.project),
				coalesce(nullif(i.custom_cost_category, ''), %(purchase)s),
				sum(pii.base_net_amount)
			from `tabPurchase Invoice Item` pii
			join `tabPurchase Invoice` pi on pi.name = pii.parent
			left join `tabItem` i on i.name = pii.item_code
			where pi.docstatus = 1
				and coalesce(nullif(pii.project, ''), pi.project) in %(projects)s
			group by 1, 2
			""",
			{**params, "purchase": FALLBACK_PURCHASE},
		)
	)

	# Sanctioned Expense Claim lines: the line's project, else the claim's.
	add(
		frappe.db.sql(
			"""
			select coalesce(nullif(d.project, ''), e.project),
				coalesce(nullif(t.custom_cost_category, ''), %(expense)s),
				sum(d.sanctioned_amount)
			from `tabExpense Claim Detail` d
			join `tabExpense Claim` e on e.name = d.parent
			left join `tabExpense Claim Type` t on t.name = d.expense_type
			where e.docstatus = 1 and e.approval_status = 'Approved'
				and coalesce(nullif(d.project, ''), e.project) in %(projects)s
			group by 1, 2
			""",
			{**params, "expense": FALLBACK_EXPENSE},
		)
	)

	# Completed vehicle trips, unless the owner already billed them on a Purchase Invoice.
	add(
		frappe.db.sql(
			"""
			select project, 'Vehicle', sum(amount)
			from `tabVehicle Trip`
			where status = 'Completed' and ifnull(purchase_invoice, '') = ''
				and project in %(projects)s
			group by project
			""",
			params,
		)
	)

	for project, amount in frappe.db.sql(
		"""
		select custom_project, sum(greatest(paid_amount - claimed_amount - return_amount, 0))
		from `tabEmployee Advance`
		where docstatus = 1 and custom_project in %(projects)s
		group by custom_project
		""",
		params,
	):
		out[project]["provisional"] = flt(amount)

	for project, amount in frappe.db.sql(
		"""
		select coalesce(nullif(poi.project, ''), po.project),
			sum((poi.amount - poi.billed_amt) * po.conversion_rate)
		from `tabPurchase Order Item` poi
		join `tabPurchase Order` po on po.name = poi.parent
		where po.docstatus = 1 and po.status not in ('Closed', 'Completed')
			and poi.amount > poi.billed_amt
			and coalesce(nullif(poi.project, ''), po.project) in %(projects)s
		group by 1
		""",
		params,
	):
		if project in out:
			out[project]["committed"] = flt(amount)
	return out


def _ordered(projects: list[str]) -> dict[str, float]:
	"""Net value of each project's submitted Sales Orders, each order counted once."""
	ordered: dict[str, float] = {}
	for project, amount in frappe.db.sql(
		"""
		select p.name, sum(so.base_net_total)
		from `tabProject` p
		join `tabSales Order` so
			on so.docstatus = 1 and (so.name = p.sales_order or so.project = p.name)
		where p.name in %(projects)s
		group by p.name
		""",
		{"projects": tuple(projects)},
	):
		ordered[project] = flt(amount)
	return ordered


def _budgets(projects: list[str]) -> dict[str, dict[str, float]]:
	out: dict[str, dict[str, float]] = {p: {} for p in projects}
	for project, category, amount in frappe.db.sql(
		"""
		select parent, cost_category, sum(budget_amount)
		from `tabProject Budget Item`
		where parenttype = 'Project' and parentfield = 'custom_budget_items' and parent in %(projects)s
		group by parent, cost_category
		""",
		{"projects": tuple(projects)},
	):
		out[project][category] = flt(amount)
	return out
