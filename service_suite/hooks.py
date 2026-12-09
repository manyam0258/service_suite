from . import __version__ as app_version

app_name = "service_suite"
app_title = "Service Suite"
app_publisher = "Antigravity"
app_description = "ERPNext service enhancements for accounting dimensions, project management"
app_email = "antigravity@google.com"
app_license = "mit"

# Fixtures
fixtures = [
    {"dt": "Custom Field", "filters": [["name", "in", [
        "Project-custom_liason_type",
        "Project-custom_liason_amount",
        "Project-custom_sub_division",
        "Project-custom_branch",
        "Project-custom_division",
        "Project-custom_service_items",
        "Project-custom_service_section",
        "Project Service Item-custom_create_task_btn",
        "Task-custom_item_code",
        "Task-custom_total_qty",
        "Task-custom_completed_qty",
        "Task-custom_pending_qty",
        "Task-custom_delivery_date",
        "Task-custom_source_row_name"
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
doc_events = {
    "Sales Order": {
        "before_insert": "service_suite.overrides.sales_order.copy_ad_from_quotation",
        "validate": "service_suite.overrides.sales_order.copy_ad_from_quotation"
    },
    "Project": {
        "before_insert": "service_suite.overrides.project.copy_from_sales_order",
    },
    "Task": {
        "before_save": "service_suite.overrides.task.update_qty_on_task_change",
        "on_trash": "service_suite.overrides.task.unlink_from_service_row",
    }
}

# DocType JS
doctype_js = {
    "Project": "public/js/project.js"
}

# Documentation
# To configure accounting dimensions, please ensure the Link options 
# in the custom fields match your actual dimension masters.
