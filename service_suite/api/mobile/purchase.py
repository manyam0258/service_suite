"""Supplier bills captured on site (B4, app F6a).

A project manager photographs a supplier's bill and saves it as a draft
Purchase Invoice on the project. Accounts check it (on the desk or in the
app's generic detail), add GST if the bill has it, and submit it, as they do
today. Material Requests, Purchase Orders and receipts are not used on this
site yet; they wait for a purchasing owner (OP-15).
"""

import frappe
from frappe import _
from frappe.utils import flt, get_fullname, getdate, today

from service_suite.api.mobile.utils import (
	claim_file,
	copy_project_dimensions,
	find_by_request_id,
	has_any_role,
	page,
	parse_json,
	since_filter,
)

DOCTYPE = "Purchase Invoice"
# Besides a project's own manager, these roles may capture bills on any open
# project. Project managers have no Purchase Invoice rights on this site, so
# capture_bill inserts the draft for them; only accounts can submit it.
# ERPNext still checks that the user may see the supplier's payable Account
# (even with ignore_permissions), so a capturer also needs a role that can read
# or select Accounts; Purchase User is the natural one for whoever raises purchases.
CAPTURE_ROLES = (
	"Projects Manager",
	"Purchase User",
	"Purchase Manager",
	"Accounts User",
	"Accounts Manager",
	"System Manager",
)
BILL_FIELDS = [
	"name",
	"supplier",
	"supplier_name",
	"bill_no",
	"bill_date",
	"posting_date",
	"project",
	"total",
	"grand_total",
	"outstanding_amount",
	"status",
	"docstatus",
	"owner",
	"modified",
]
COMMON_ITEM_LIMIT = 30
SEARCH_LIMIT = 50


@frappe.whitelist()
def capture_options():
	"""Suppliers (most used first) and the usual cost items, for the capture form."""
	_check_can_capture()
	suppliers = frappe.db.sql(
		"""
		select s.name, s.supplier_name, count(pi.name) as bills
		from `tabSupplier` s
		left join `tabPurchase Invoice` pi on pi.supplier = s.name and pi.docstatus < 2
		where s.disabled = 0
		group by s.name
		order by bills desc, s.supplier_name asc
		""",
		as_dict=True,
	)
	# Items already bought on a bill, or with a cost category, most used first.
	items = frappe.db.sql(
		"""
		select i.name as item_code, i.item_name, i.stock_uom as uom,
			nullif(i.custom_cost_category, '') as cost_category, count(pii.name) as used
		from `tabItem` i
		left join `tabPurchase Invoice Item` pii on pii.item_code = i.name and pii.docstatus = 1
		where i.disabled = 0 and i.is_purchase_item = 1
			and (ifnull(i.custom_cost_category, '') != '' or pii.name is not null)
		group by i.name
		order by used desc, i.item_name asc
		limit %s
		""",
		(COMMON_ITEM_LIMIT,),
		as_dict=True,
	)
	last_rates = _last_rates([row.item_code for row in items])
	for row in items:
		row.last_rate = last_rates.get(row.item_code)
	return {"suppliers": suppliers, "common_items": items}


@frappe.whitelist()
def purchase_items(search: str | None = None, start=0, limit=SEARCH_LIMIT):
	"""Any enabled purchase item, matched on code or name."""
	_check_can_capture()
	start, limit = page(start, limit)
	or_filters = None
	if search:
		like = f"%{search.strip()}%"
		or_filters = [["name", "like", like], ["item_name", "like", like]]
	rows = frappe.get_all(
		"Item",
		filters={"disabled": 0, "is_purchase_item": 1},
		or_filters=or_filters,
		fields=[
			"name as item_code",
			"item_name",
			"stock_uom as uom",
			"custom_cost_category as cost_category",
		],
		order_by="item_name asc",
		limit_start=start,
		limit_page_length=limit,
	)
	last_rates = _last_rates([row.item_code for row in rows])
	for row in rows:
		row.cost_category = row.cost_category or None
		row.last_rate = last_rates.get(row.item_code)
	return rows


@frappe.whitelist(methods=["POST"])
def capture_bill(
	project: str,
	supplier: str,
	bill_no: str,
	bill_date: str,
	items,
	photo: str | None = None,
	remark: str | None = None,
	client_request_id: str | None = None,
):
	"""Save a supplier's bill as a draft Purchase Invoice on the project.

	items: [{item_code, qty, rate, description}]. photo: the file_url of the bill
	photo from upload_file; it is required and stays private.
	"""
	existing = find_by_request_id(DOCTYPE, client_request_id)
	if existing:
		return {"name": existing, "duplicate": True}

	project_row = frappe.db.get_value(
		"Project", project, ["name", "status", "company", "custom_project_manager"], as_dict=True
	)
	if not project_row:
		frappe.throw(_("Project {0} not found").format(project), frappe.DoesNotExistError)
	_check_can_capture(project_row)
	if project_row.status != "Open":
		frappe.throw(
			_("Project {0} is {1}. Bills go on open projects only.").format(project, project_row.status)
		)

	disabled = frappe.db.get_value("Supplier", supplier, "disabled")
	if disabled is None:
		frappe.throw(_("Supplier {0} not found").format(supplier))
	if disabled:
		frappe.throw(_("Supplier {0} is disabled.").format(supplier))

	bill_no = (bill_no or "").strip()
	if not bill_no:
		frappe.throw(_("Enter the bill number printed on the supplier's bill."))
	if not bill_date:
		frappe.throw(_("Enter the date printed on the supplier's bill."))
	if getdate(bill_date) > getdate(today()):
		frappe.throw(_("The bill date cannot be in the future."))
	if not photo:
		frappe.throw(_("Take a photo of the supplier's bill."))

	items = parse_json(items, [])
	if not items:
		frappe.throw(_("Add at least one item."))

	duplicate = frappe.db.get_value(
		DOCTYPE, {"supplier": supplier, "bill_no": bill_no, "docstatus": ("<", 2)}, "name"
	)
	if duplicate:
		frappe.throw(
			_("Bill {0} from {1} is already recorded as {2}.").format(bill_no, supplier, duplicate),
			frappe.DuplicateEntryError,
		)

	doc = frappe.new_doc(DOCTYPE)
	doc.update(
		{
			"company": project_row.company,
			"supplier": supplier,
			"bill_no": bill_no,
			"bill_date": getdate(bill_date),
			"posting_date": today(),
			"remarks": (remark or "").strip() or None,
			"custom_client_request_id": client_request_id,
		}
	)
	copy_project_dimensions(doc, project)

	for i, line in enumerate(items, start=1):
		item_code = line.get("item_code")
		qty = flt(line.get("qty"))
		rate = flt(line.get("rate"))
		item = item_code and frappe.db.get_value(
			"Item", item_code, ["is_purchase_item", "disabled"], as_dict=True
		)
		if not item or not item.is_purchase_item or item.disabled:
			frappe.throw(_("Line {0}: {1} is not a purchase item.").format(i, item_code))
		if qty <= 0:
			frappe.throw(_("Line {0}: quantity must be greater than zero.").format(i))
		if rate <= 0:
			frappe.throw(_("Line {0}: rate must be greater than zero.").format(i))
		row = doc.append("items", {"item_code": item_code, "qty": qty, "rate": rate})
		description = (line.get("description") or "").strip()
		if description:
			row.description = description
		copy_project_dimensions(row, project)

	doc.insert(ignore_permissions=True)
	claim_file(photo, DOCTYPE, doc.name)
	return {"name": doc.name, "grand_total": doc.grand_total, "duplicate": False}


@frappe.whitelist()
def my_bills(since: str | None = None, start=0, limit=20):
	"""Bills the session user captured or recorded, newest first."""
	start, limit = page(start, limit)
	filters = since_filter([["owner", "=", frappe.session.user]], since)
	rows = frappe.get_all(
		DOCTYPE,
		filters=filters,
		fields=BILL_FIELDS,
		order_by="creation desc",
		limit_start=start,
		limit_page_length=limit,
	)
	return _enrich(rows)


@frappe.whitelist()
def bills_to_submit(search: str | None = None, start=0, limit=50):
	"""Draft bills waiting for accounts, oldest first. Needs submit permission on Purchase Invoice."""
	if not frappe.has_permission(DOCTYPE, "submit"):
		return []
	start, limit = page(start, limit)
	or_filters = None
	if search:
		like = f"%{search.strip()}%"
		or_filters = [
			["name", "like", like],
			["supplier_name", "like", like],
			["bill_no", "like", like],
			["project", "like", like],
		]
	rows = frappe.get_list(
		DOCTYPE,
		filters={"docstatus": 0},
		or_filters=or_filters,
		fields=BILL_FIELDS,
		order_by="posting_date asc, creation asc",
		limit_start=start,
		limit_page_length=limit,
	)
	return _enrich(rows)


def can_capture(project=None) -> bool:
	"""Whether the session user may capture a bill (on this project, or on any of theirs)."""
	return _capture_refusal(project) is None


def _check_can_capture(project=None) -> None:
	refusal = _capture_refusal(project)
	if refusal:
		frappe.throw(refusal, frappe.PermissionError)


def _capture_refusal(project=None) -> str | None:
	user = frappe.session.user
	if project is not None:
		allowed = project.get("custom_project_manager") == user
	else:
		allowed = bool(frappe.db.exists("Project", {"custom_project_manager": user, "status": "Open"}))
	if not (allowed or has_any_role(*CAPTURE_ROLES)):
		return _("Only the project's manager, purchase staff or accounts can capture bills.")
	if not (frappe.has_permission("Account", "select") or frappe.has_permission("Account", "read")):
		return _(
			"To capture bills your user also needs the Project Manager (or Purchase User) role. Ask your administrator."
		)
	return None


def _last_rates(item_codes: list[str]) -> dict:
	"""The rate each item was last bought at on a submitted bill."""
	if not item_codes:
		return {}
	rows = frappe.db.sql(
		"""
		select pii.item_code, pii.rate
		from `tabPurchase Invoice Item` pii
		join `tabPurchase Invoice` pi on pi.name = pii.parent
		where pi.docstatus = 1 and pii.item_code in %s
		order by pi.posting_date asc, pi.creation asc
		""",
		(tuple(item_codes),),
		as_dict=True,
	)
	return {row.item_code: flt(row.rate) for row in rows}


def _enrich(rows: list) -> list:
	"""Add the project title, who captured the bill and the bill photo."""
	if not rows:
		return rows
	names = [row.name for row in rows]
	photos = {}
	for f in frappe.get_all(
		"File",
		filters={"attached_to_doctype": DOCTYPE, "attached_to_name": ("in", names)},
		fields=["attached_to_name", "file_url"],
		order_by="creation asc",
	):
		photos.setdefault(f.attached_to_name, f.file_url)
	projects = {row.project for row in rows if row.project}
	titles = dict(
		frappe.get_all(
			"Project", filters={"name": ("in", list(projects))}, fields=["name", "project_name"], as_list=True
		)
	)
	for row in rows:
		row.project_name = titles.get(row.project)
		row.captured_by = get_fullname(row.owner)
		row.photo = photos.get(row.name)
	return rows
