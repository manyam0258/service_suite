from . import __version__ as app_version

app_name = "service_suite"
app_title = "Service Suite"
app_publisher = "Surendhranath"
app_description = "ERPNext service enhancements for accounting dimensions, project management"
app_email = "manyam.surendhranath@gmail.com"
app_license = "mit"

# Fixtures
fixtures = [
	{"dt": "Custom Field", "filters": [["name", "in", [
		"Employee Advance-custom_accounting_dimension",
		"Employee Advance-custom_approval_column_break",
		"Employee Advance-custom_approval_remark",
		"Employee Advance-custom_approval_section",
		"Employee Advance-custom_approval_status",
		"Employee Advance-custom_approved_on",
		"Employee Advance-custom_approver",
		"Employee Advance-custom_branch",
		"Employee Advance-custom_client_request_id",
		"Employee Advance-custom_column_break_vdlbf",
		"Employee Advance-custom_cost_center",
		"Employee Advance-custom_division",
		"Employee Advance-custom_project",
		"Employee Advance-custom_sub_division",
		"Employee Checkin-custom_client_request_id",
		"Expense Claim Type-custom_cost_category",
		"Employee Checkin-custom_gps_accuracy",
		"Employee Checkin-custom_project",
		"Employee Checkin-custom_site_column_break",
		"Employee Checkin-custom_site_photo",
		"Employee Checkin-custom_site_section",
		"Employee Checkin-custom_task",
		"Expense Claim Detail-custom_receipt",
		"Expense Claim-custom_client_request_id",
		"Item-custom_cost_category",
		"Item-custom_not_project_service",
		"Project Service Item-custom_create_task_btn",
		"Project-custom_branch",
		"Project-custom_budget_items",
		"Project-custom_budget_section",
		"Project-custom_division",
		"Project-custom_liason_amount",
		"Project-custom_liason_type",
		"Project-custom_project_manager",
		"Project-custom_service_items",
		"Project-custom_service_section",
		"Project-custom_sub_division",
		"Project-custom_tally_billed_amount",
		"Project-custom_tally_billed_on",
		"Project-custom_tally_billing_status",
		"Project-custom_tally_column_break",
		"Project-custom_tally_invoice_ref",
		"Project-custom_tally_section",
		"Project-custom_total_budget",
		"Purchase Invoice-custom_client_request_id",
		"Task-custom_completed_qty",
		"Task-custom_delivery_date",
		"Task-custom_item_code",
		"Task-custom_pending_qty",
		"Task-custom_source_row_name",
		"Task-custom_test_reports",
		"Task-custom_test_reports_section",
		"Task-custom_total_qty",
	]]]},
	{"dt": "Property Setter", "filters": [["name", "in", [
		"Project-percent_complete_method-options",
	]]]},
]

required_apps = ["erpnext", "hrms"]

# Adds the "Service Qty" percent-complete method. Inherits ERPNext's Project.
override_doctype_class = {
    "Project": "service_suite.overrides.project_class.ServiceSuiteProject",
}

# DocEvents
# Accounting dimensions follow the project, and item rows follow the header (OP-9, OP-13).
DIMENSIONS_HOOK = "service_suite.overrides.dimensions.apply"

doc_events = {
    "Sales Order": {
        "before_insert": "service_suite.overrides.sales_order.copy_ad_from_quotation",
        "validate": [
            "service_suite.overrides.sales_order.copy_ad_from_quotation",
            DIMENSIONS_HOOK,
        ],
        "on_update_after_submit": "service_suite.overrides.sales_order.sync_project_service_rows",
    },
    "Project": {
        "before_insert": "service_suite.overrides.project.copy_from_sales_order",
    },
    "Task": {
        "before_save": "service_suite.overrides.task.update_qty_on_task_change",
        "on_trash": "service_suite.overrides.task.unlink_from_service_row",
    },
    # The app's approval steps, on the desk too (OP-18).
    "Employee Advance": {
        "onload": "service_suite.overrides.employee_advance.set_form_state",
        "validate": [DIMENSIONS_HOOK, "service_suite.overrides.employee_advance.start_approval"],
        "on_update": "service_suite.overrides.employee_advance.ask_approver",
        "before_submit": "service_suite.overrides.employee_advance.check_approval_before_submit",
    },
}

for _doctype in (
    "Sales Invoice",
    "Delivery Note",
    "Payment Entry",
    "Journal Entry",
    "Material Request",
    "Purchase Order",
    "Purchase Receipt",
    "Purchase Invoice",
    "Stock Entry",
    "Expense Claim",
):
    doc_events.setdefault(_doctype, {})["validate"] = DIMENSIONS_HOOK

# The project's manager sanctions its expense claims (OP-11).
doc_events["Expense Claim"]["validate"] = [
    DIMENSIONS_HOOK,
    "service_suite.overrides.expense_claim.set_project_approver",
]

# DocType JS
doctype_js = {
    "Project": "public/js/project.js"
}

after_install = [
    "service_suite.project_manager.ensure_role",
    "service_suite.service_suite.doctype.project_cost_category.project_cost_category.ensure_categories",
]

# Users with only the Project Lead role see their own projects and tasks (OP-1).
permission_query_conditions = {
    "Project": "service_suite.project_manager.project_query_conditions",
    "Task": "service_suite.project_manager.task_query_conditions",
}

has_permission = {
    "Project": "service_suite.project_manager.has_project_permission",
    "Task": "service_suite.project_manager.has_task_permission",
}

# Documentation
# To configure accounting dimensions, please ensure the Link options
# in the custom fields match your actual dimension masters.
