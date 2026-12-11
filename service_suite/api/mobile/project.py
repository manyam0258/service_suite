"""Projects in the Yathva Field app: My Projects, Project 360, planning and the Tally billing marker.

Money (order value, costs, margin, advances, claims, purchases) is shown only to
the project's manager and to project, accounts and sales managers. Field
engineers can read every project (Projects User), but not its money.
"""

import json

import frappe
from frappe import _
from frappe.desk.form.assign_to import add as add_assignment
from frappe.model.mapper import get_mapped_doc
from frappe.utils import add_days, flt, get_fullname, getdate, now_datetime, today

from service_suite.api.mobile import purchase
from service_suite.api.mobile.utils import has_any_role, page, parse_json
from service_suite.overrides.project import create_task_from_row
from service_suite.profitability import cost_categories, project_money

MONEY_ROLES = ("Projects Manager", "Accounts User", "Accounts Manager", "Sales Manager", "System Manager")
PLANNER_ROLES = ("Projects Manager", "System Manager")
BILLING_ROLES = ("Accounts User", "Accounts Manager", "System Manager")
# Who hands a Sales Order over to projects (creates its Project) in the app.
HANDOVER_ROLES = ("Sales User", "Sales Manager", "Projects Manager", "System Manager")
TALLY_STATUSES = ("Not Billed", "Partly Billed", "Fully Billed")
RISKY = ("loss", "over_budget", "at_risk")
DOCUMENT_LIMIT = 20
TEAM_DAYS = 30

LIST_FIELDS = [
	"name",
	"project_name",
	"status",
	"customer",
	"sales_order",
	"custom_division",
	"custom_project_manager",
	"percent_complete",
	"expected_start_date",
	"expected_end_date",
	"custom_tally_billing_status",
	"modified",
]


@frappe.whitelist()
def my_projects(
	scope: str = "managed",
	status: str | None = None,
	division: str | None = None,
	search: str | None = None,
	start=0,
	limit=20,
) -> list[dict]:
	"""Projects for the list screen.

	scope: "managed" (I am the project manager), "team" (I have tasks on it) or
	"all" (every project I may read).
	"""
	start, limit = page(start, limit)
	user = frappe.session.user
	filters: dict = {}
	if scope == "managed":
		filters["custom_project_manager"] = user
	elif scope == "team":
		names = _team_projects(user)
		if not names:
			return []
		filters["name"] = ("in", names)
	elif scope != "all":
		frappe.throw(_("Unknown scope {0}").format(scope))
	if status:
		filters["status"] = status
	if division:
		filters["custom_division"] = division

	or_filters = None
	if search:
		like = f"%{search}%"
		or_filters = [
			["name", "like", like],
			["project_name", "like", like],
			["customer", "like", like],
			["sales_order", "like", like],
		]

	rows = frappe.get_list(
		"Project",
		filters=filters,
		or_filters=or_filters,
		fields=LIST_FIELDS,
		order_by="modified desc",
		start=start,
		page_length=limit,
	)
	money = project_money([row.name for row in rows if can_see_money(row)])
	for row in rows:
		row["project_manager_name"] = _fullname(row.custom_project_manager)
		summary = money.get(row.name)
		row["money"] = (
			{
				key: summary[key]
				for key in (
					"ordered",
					"total_cost",
					"budget_total",
					"budget_used_pct",
					"margin_pct",
					"risk",
				)
			}
			if summary
			else None
		)
	return rows


@frappe.whitelist()
def project_360(name: str) -> dict:
	"""Everything about one project on one screen: header, progress, team, money, documents."""
	project = frappe.get_doc("Project", name)
	project.check_permission("read")
	show_money = can_see_money(project)

	sales_order = (
		frappe.db.get_value(
			"Sales Order",
			project.sales_order,
			["name", "po_no", "po_date", "transaction_date", "customer_name"],
			as_dict=True,
		)
		if project.sales_order
		else None
	)
	tasks = _tasks(name)
	live_tasks = [t for t in tasks if t.status != "Cancelled"]
	team = _team(project, tasks)
	documents = _documents(name, show_money)
	money = project_money([name])[name] if show_money else None

	return {
		"project": {
			"name": project.name,
			"project_name": project.project_name,
			"status": project.status,
			"customer": project.customer,
			"customer_name": (sales_order or {}).get("customer_name")
			or (project.customer and frappe.db.get_value("Customer", project.customer, "customer_name")),
			"sales_order": project.sales_order,
			"sales_order_date": (sales_order or {}).get("transaction_date"),
			"client_po": (sales_order or {}).get("po_no"),
			"client_po_date": (sales_order or {}).get("po_date"),
			"division": project.get("custom_division"),
			"sub_division": project.get("custom_sub_division"),
			"branch": project.get("custom_branch"),
			"liaison_type": project.get("custom_liason_type"),
			"project_manager": project.get("custom_project_manager"),
			"project_manager_name": _fullname(project.get("custom_project_manager")),
			"expected_start_date": project.expected_start_date,
			"expected_end_date": project.expected_end_date,
			"percent_complete": flt(project.percent_complete),
			"modified": project.modified,
		},
		"progress": {
			"percent_complete": flt(project.percent_complete),
			"tasks_total": len(live_tasks),
			"tasks_done": sum(1 for t in live_tasks if t.status == "Completed"),
		},
		"service_items": [
			{
				"row": row.name,
				"item_code": row.item_code,
				"item_name": row.item_name,
				"qty": flt(row.qty),
				"completed_qty": flt(row.completed_qty),
				"pending_qty": flt(row.pending_qty),
				"task_status": row.task_status,
				"linked_task": row.linked_task,
				"delivery_date": row.delivery_date,
			}
			for row in project.get("custom_service_items") or []
		],
		"tasks": tasks,
		"team": team,
		"money": money,
		"budget": [
			{
				"cost_category": row.cost_category,
				"budget_amount": flt(row.budget_amount),
				"remarks": row.remarks,
			}
			for row in project.get("custom_budget_items") or []
		]
		if show_money
		else None,
		"documents": documents,
		"checklist": _checklist(project, live_tasks, documents, money),
		"permissions": {
			"can_edit": bool(project.has_permission("write")),
			"can_plan": _is_planner(project),
			"can_mark_billed": has_any_role(*BILLING_ROLES),
			"can_see_money": show_money,
			"can_capture_bill": project.status == "Open" and purchase.can_capture(project),
		},
		"cost_categories": cost_categories(),
	}


@frappe.whitelist(methods=["POST"])
def set_budget(project: str, lines) -> dict:
	"""Replace the project's cost budget. lines: [{cost_category, budget_amount, remarks?}]."""
	doc = frappe.get_doc("Project", project)
	_check_planner(doc)

	categories = cost_categories()
	seen = set()
	rows = []
	for line in parse_json(lines, []) or []:
		category = (line or {}).get("cost_category")
		amount = flt((line or {}).get("budget_amount"))
		if category not in categories:
			frappe.throw(_("Unknown cost category {0}").format(category))
		if category in seen:
			frappe.throw(_("Cost category {0} is listed twice").format(category))
		if amount < 0:
			frappe.throw(_("Budget for {0} cannot be negative").format(category))
		seen.add(category)
		if amount:
			rows.append({"cost_category": category, "budget_amount": amount, "remarks": line.get("remarks")})

	doc.set("custom_budget_items", rows)
	doc.save()
	return project_money([project])[project]


@frappe.whitelist(methods=["POST"])
def create_task(project: str, row: str, assign_to: str | None = None) -> dict:
	"""Create the Task for one service item of the project (or return the one already linked)."""
	doc = frappe.get_doc("Project", project)
	_check_planner(doc)
	service_item = next((r for r in doc.get("custom_service_items") or [] if r.name == row), None)
	if not service_item:
		frappe.throw(_("Service item {0} is not on project {1}").format(row, project))
	if assign_to and not frappe.db.get_value("User", assign_to, "enabled"):
		frappe.throw(_("{0} is not an active user").format(assign_to))

	if service_item.linked_task and frappe.db.exists("Task", service_item.linked_task):
		task = service_item.linked_task
		if assign_to and assign_to not in _assignees(task):
			add_assignment({"doctype": "Task", "name": task, "assign_to": [assign_to]})
		duplicate = True
	else:
		task = create_task_from_row(project, row, assign_to)
		duplicate = False

	return {
		"task": task,
		"duplicate": duplicate,
		"assigned": [{"user": u, "full_name": _fullname(u)} for u in _assignees(task)],
	}


@frappe.whitelist()
def sales_orders_to_plan(search: str | None = None, start=0, limit=20) -> list[dict]:
	"""Submitted Sales Orders that have no Project yet, newest first."""
	_check_handover()
	start, limit = page(start, limit)
	planned = set(frappe.get_all("Project", filters={"sales_order": ("is", "set")}, pluck="sales_order"))
	filters = [
		["docstatus", "=", 1],
		["status", "not in", ("Closed", "Completed", "On Hold")],
		["project", "is", "not set"],
	]
	if planned:
		filters.append(["name", "not in", list(planned)])
	or_filters = None
	if search:
		like = f"%{search}%"
		or_filters = [["name", "like", like], ["customer_name", "like", like], ["po_no", "like", like]]
	return frappe.get_list(
		"Sales Order",
		filters=filters,
		or_filters=or_filters,
		fields=[
			"name",
			"customer",
			"customer_name",
			"transaction_date",
			"delivery_date",
			"base_net_total",
			"po_no",
			"division",
			"status",
		],
		order_by="transaction_date desc, name desc",
		start=start,
		page_length=limit,
	)


@frappe.whitelist(methods=["POST"])
def create_from_so(
	sales_order: str,
	project_manager: str,
	expected_start_date: str | None = None,
	expected_end_date: str | None = None,
	planned_liaison=None,
) -> dict:
	"""Create the Project for a submitted Sales Order, with its project manager.

	Sales staff and project managers hand an order over to projects. Sales
	staff have no Project create permission, so for them the insert skips it.
	One project per order: a repeat returns the existing one.
	"""
	_check_handover()
	so = frappe.get_doc("Sales Order", sales_order)
	so.check_permission("read")
	if so.docstatus != 1:
		frappe.throw(_("Sales Order {0} is not submitted").format(sales_order))

	existing = frappe.db.get_value("Project", {"sales_order": sales_order}, "name")
	if not existing and so.project and frappe.db.exists("Project", so.project):
		existing = so.project
	if existing:
		return {"name": existing, "duplicate": True}

	can_create = bool(frappe.has_permission("Project", "create"))
	if not project_manager or not frappe.db.get_value("User", project_manager, "enabled"):
		frappe.throw(_("Choose an active project manager."))
	if (
		expected_start_date
		and expected_end_date
		and getdate(expected_end_date) < getdate(expected_start_date)
	):
		frappe.throw(_("The planned end date is before the start date."))

	project = _project_from_sales_order(sales_order, ignore_permissions=not can_create)
	# Project.customer is no_copy in ERPNext, so the mapping leaves it empty.
	project.customer = so.customer
	project.custom_project_manager = project_manager
	if expected_start_date:
		project.expected_start_date = getdate(expected_start_date)
	if expected_end_date:
		project.expected_end_date = getdate(expected_end_date)
	if planned_liaison not in (None, ""):
		project.custom_liason_amount = flt(planned_liaison)
	project.flags.ignore_permissions = not can_create
	project.insert()
	return {"name": project.name, "duplicate": False}


def _project_from_sales_order(sales_order: str, ignore_permissions: bool):
	"""ERPNext's Sales Order -> Project mapping (sales_order.make_project, v15).

	make_project always checks Project create permission, which sales staff do
	not have; the caller has already checked their role and the order.
	"""

	def postprocess(source, doc):
		doc.project_type = "External"
		doc.project_name = source.name

	return get_mapped_doc(
		"Sales Order",
		sales_order,
		{
			"Sales Order": {
				"doctype": "Project",
				"validation": {"docstatus": ["=", 1]},
				"field_map": {
					"name": "sales_order",
					"base_grand_total": "estimated_costing",
					"net_total": "total_sales_amount",
				},
			},
		},
		None,
		postprocess,
		ignore_permissions=ignore_permissions,
	)


@frappe.whitelist(methods=["POST"])
def mark_billed_in_tally(
	project: str,
	status: str,
	amount=None,
	invoice_ref: str | None = None,
	billed_on: str | None = None,
) -> dict:
	"""Record what accounts billed for the project in Tally (until invoicing moves to ERPNext)."""
	if not has_any_role(*BILLING_ROLES):
		frappe.throw(_("Only accounts staff can record Tally billing."), frappe.PermissionError)
	if not frappe.db.exists("Project", project):
		frappe.throw(_("Project {0} not found").format(project), frappe.DoesNotExistError)
	if status not in TALLY_STATUSES:
		frappe.throw(_("Unknown billing status {0}").format(status))

	if status == "Not Billed":
		values = {
			"custom_tally_billing_status": status,
			"custom_tally_billed_amount": 0,
			"custom_tally_invoice_ref": None,
			"custom_tally_billed_on": None,
		}
		note = _("Tally billing cleared: Not Billed")
	else:
		amount = flt(amount)
		if amount <= 0:
			frappe.throw(_("Enter the amount billed in Tally."))
		if not (invoice_ref or "").strip():
			frappe.throw(_("Enter the Tally invoice reference."))
		billed_on = getdate(billed_on or today())
		if billed_on > getdate(today()):
			frappe.throw(_("The billing date cannot be in the future."))
		values = {
			"custom_tally_billing_status": status,
			"custom_tally_billed_amount": amount,
			"custom_tally_invoice_ref": invoice_ref.strip(),
			"custom_tally_billed_on": billed_on,
		}
		note = _("Tally billing: {0}, {1}, invoice {2} dated {3}").format(
			status,
			frappe.format_value(amount, {"fieldtype": "Currency"}),
			values["custom_tally_invoice_ref"],
			frappe.format_value(billed_on, {"fieldtype": "Date"}),
		)

	frappe.db.set_value("Project", project, values)
	frappe.get_doc("Project", project).add_comment("Info", note)
	return project_money([project])[project]["billed"]


@frappe.whitelist()
def pm_home() -> dict:
	"""The project manager's Home: open projects, those at risk, and who is on site today."""
	user = frappe.session.user
	projects = frappe.get_list(
		"Project",
		filters={"custom_project_manager": user, "status": "Open"},
		fields=["name", "project_name", "customer", "expected_end_date"],
		order_by="modified desc",
		limit_page_length=500,
	)
	names = [p.name for p in projects]
	money = project_money(names)
	severity = {key: i for i, key in enumerate(RISKY)}
	at_risk = [
		{
			**p,
			"risk": money[p.name]["risk"],
			"budget_total": money[p.name]["budget_total"],
			"total_cost": money[p.name]["total_cost"],
			"budget_used_pct": money[p.name]["budget_used_pct"],
			"margin_pct": money[p.name]["margin_pct"],
		}
		for p in projects
		if money[p.name]["risk"] in RISKY
	]
	at_risk.sort(key=lambda p: (severity[p["risk"]], -(p["budget_used_pct"] or 0)))
	return {
		"open_projects": len(projects),
		"at_risk": at_risk[:10],
		"at_risk_count": len(at_risk),
		"team_on_site": _on_site_today(names),
	}


def can_see_money(project) -> bool:
	return project.get("custom_project_manager") == frappe.session.user or has_any_role(*MONEY_ROLES)


def _check_handover() -> None:
	if not has_any_role(*HANDOVER_ROLES):
		frappe.throw(
			_("Only sales staff and project managers create projects from orders."), frappe.PermissionError
		)


def _is_planner(project) -> bool:
	return bool(project.has_permission("write")) and (
		project.get("custom_project_manager") == frappe.session.user or has_any_role(*PLANNER_ROLES)
	)


def _check_planner(project) -> None:
	if not _is_planner(project):
		frappe.throw(_("Only the project manager can plan this project."), frappe.PermissionError)


def _fullname(user: str | None) -> str | None:
	return get_fullname(user) if user else None


def _assignees(task: str) -> list[str]:
	return json.loads(frappe.db.get_value("Task", task, "_assign") or "[]")


def _team_projects(user: str) -> list[str]:
	return frappe.get_all(
		"Task",
		filters={"_assign": ("like", f'%"{user}"%'), "project": ("is", "set")},
		pluck="project",
		distinct=True,
	)


def _tasks(project: str) -> list[dict]:
	tasks = frappe.get_all(
		"Task",
		filters={"project": project},
		fields=[
			"name",
			"subject",
			"status",
			"priority",
			"progress",
			"exp_start_date",
			"exp_end_date",
			"custom_total_qty",
			"custom_completed_qty",
			"_assign",
		],
		order_by="exp_end_date asc, creation asc",
		limit_page_length=200,
	)
	for task in tasks:
		users = json.loads(task.pop("_assign") or "[]")
		task["assigned"] = [{"user": u, "full_name": _fullname(u)} for u in users]
	return tasks


def _team(project, tasks: list[dict]) -> list[dict]:
	"""PM, task assignees and everyone who checked in to the project in the last 30 days."""
	members: dict[str, dict] = {}

	def member(user: str | None, employee: str | None = None, name: str | None = None) -> dict:
		key = user or f"employee:{employee}"
		if key not in members:
			members[key] = {
				"user": user,
				"employee": employee,
				"full_name": name or _fullname(user),
				"user_image": frappe.db.get_value("User", user, "user_image") if user else None,
				"roles": [],
				"tasks": 0,
				"last_checkin": None,
				"on_site_today": False,
			}
		return members[key]

	if project.get("custom_project_manager"):
		member(project.custom_project_manager)["roles"].append("Project manager")
	for task in tasks:
		if task.status == "Cancelled":
			continue
		for assignee in task["assigned"]:
			row = member(assignee["user"])
			row["tasks"] += 1
			if "Assigned" not in row["roles"]:
				row["roles"].append("Assigned")

	since = add_days(now_datetime(), -TEAM_DAYS)
	seen = set()
	for log in frappe.get_all(
		"Employee Checkin",
		filters={"custom_project": project.name, "time": (">=", since)},
		fields=["employee", "employee_name", "log_type", "time"],
		order_by="time desc",
	):
		if log.employee in seen:
			continue
		seen.add(log.employee)
		user = frappe.db.get_value("Employee", log.employee, "user_id")
		row = member(user, log.employee, log.employee_name)
		row["employee"] = log.employee
		row["last_checkin"] = {"time": log.time, "log_type": log.log_type}
		row["on_site_today"] = log.log_type == "IN" and getdate(log.time) == getdate(today())
		if "Site visits" not in row["roles"]:
			row["roles"].append("Site visits")
	return list(members.values())


def _documents(project: str, show_money: bool) -> dict:
	"""Recent documents of the project. Money documents only for those who may see money."""
	trip_fields = [
		"name",
		"employee_name",
		"vehicle_no",
		"trip_date",
		"status",
		"distance_km",
		"purchase_invoice",
	]
	if show_money:
		trip_fields.append("amount")
	documents = {
		"vehicle_trips": frappe.get_all(
			"Vehicle Trip",
			filters={"project": project},
			fields=trip_fields,
			order_by="trip_date desc, creation desc",
			limit_page_length=DOCUMENT_LIMIT,
		),
		"test_reports": frappe.db.sql(
			"""
			select r.parent as task, t.subject as task_subject, r.test_type, r.result,
				r.test_date, r.report_file, r.uploaded_by
			from `tabTask Test Report` r
			join `tabTask` t on t.name = r.parent
			where r.parenttype = 'Task' and t.project = %s
			order by r.test_date desc, r.creation desc
			limit %s
			""",
			(project, DOCUMENT_LIMIT),
			as_dict=True,
		),
		"advances": None,
		"expense_claims": None,
		"purchase_invoices": None,
		"purchase_orders": None,
	}
	if not show_money:
		return documents

	documents["advances"] = frappe.get_all(
		"Employee Advance",
		filters={"custom_project": project, "docstatus": ("<", 2)},
		fields=[
			"name",
			"employee_name",
			"posting_date",
			"purpose",
			"advance_amount",
			"paid_amount",
			"claimed_amount",
			"return_amount",
			"status",
			"docstatus",
			"custom_approval_status",
		],
		order_by="posting_date desc, creation desc",
		limit_page_length=DOCUMENT_LIMIT,
	)
	for row in documents["advances"]:
		row["balance"] = flt(row.paid_amount) - flt(row.claimed_amount) - flt(row.return_amount)
	documents["expense_claims"] = frappe.get_all(
		"Expense Claim",
		filters={"project": project, "docstatus": ("<", 2)},
		fields=[
			"name",
			"employee_name",
			"posting_date",
			"total_claimed_amount",
			"total_sanctioned_amount",
			"status",
			"approval_status",
			"docstatus",
		],
		order_by="posting_date desc, creation desc",
		limit_page_length=DOCUMENT_LIMIT,
	)
	documents["purchase_invoices"] = _purchases("Purchase Invoice", project)
	documents["purchase_orders"] = _purchases("Purchase Order", project)
	return documents


def _purchases(doctype: str, project: str) -> list[dict]:
	"""Purchase documents with any line for the project, with the project's share of the amount."""
	child = f"{doctype} Item"
	date_field = "posting_date" if doctype == "Purchase Invoice" else "transaction_date"
	return frappe.db.sql(
		f"""
		select d.name, d.supplier_name, d.{date_field} as date, d.status, d.docstatus,
			sum(c.base_net_amount) as amount
		from `tab{doctype}` d
		join `tab{child}` c on c.parent = d.name
		where d.docstatus < 2 and coalesce(nullif(c.project, ''), d.project) = %s
		group by d.name
		order by d.{date_field} desc, d.creation desc
		limit %s
		""",
		(project, DOCUMENT_LIMIT),
		as_dict=True,
	)


def _checklist(project, live_tasks: list[dict], documents: dict, money: dict | None) -> list[dict]:
	"""Close-out checklist. Money items are None for people who may not see money."""
	advances = documents.get("advances")
	claims = documents.get("expense_claims")
	return [
		{
			"key": "tasks_done",
			"label": _("All tasks completed"),
			"done": bool(live_tasks) and all(t.status == "Completed" for t in live_tasks),
		},
		{
			"key": "test_reports",
			"label": _("Test reports uploaded"),
			"done": bool(documents.get("test_reports")),
		},
		{
			"key": "advances_settled",
			"label": _("Advances settled"),
			"done": None if advances is None else all(flt(a["balance"]) <= 0 for a in advances),
		},
		{
			"key": "claims_sanctioned",
			"label": _("Expense claims sanctioned"),
			"done": None if claims is None else all(c.docstatus == 1 for c in claims),
		},
		{
			"key": "billed_in_tally",
			"label": _("Billed in Tally"),
			"done": None if money is None else money["billed"]["status"] == "Fully Billed",
		},
	]


def _on_site_today(projects: list[str]) -> list[dict]:
	"""People whose latest check-in today, on one of these projects, is still IN."""
	if not projects:
		return []
	midnight = getdate(today())
	employees = frappe.get_all(
		"Employee Checkin",
		filters={"custom_project": ("in", projects), "time": (">=", midnight)},
		pluck="employee",
		distinct=True,
	)
	if not employees:
		return []
	# Each person's latest log today on any project: a later check-in elsewhere moves them off our site.
	latest: dict[str, dict] = {}
	for log in frappe.get_all(
		"Employee Checkin",
		filters={"employee": ("in", employees), "time": (">=", midnight)},
		fields=["employee", "employee_name", "log_type", "time", "custom_project"],
		order_by="time asc",
	):
		latest[log.employee] = log
	project_names = dict(
		frappe.get_all(
			"Project", filters={"name": ("in", projects)}, fields=["name", "project_name"], as_list=True
		)
	)
	people = []
	for log in latest.values():
		if log.log_type != "IN" or log.custom_project not in project_names:
			continue
		user = frappe.db.get_value("Employee", log.employee, "user_id")
		people.append(
			{
				"employee": log.employee,
				"employee_name": log.employee_name,
				"user": user,
				"user_image": frappe.db.get_value("User", user, "user_image") if user else None,
				"project": log.custom_project,
				"project_name": project_names.get(log.custom_project),
				"since": log.time,
			}
		)
	people.sort(key=lambda p: p["since"])
	return people
