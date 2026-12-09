"""Boot data for the Yathva Field mobile app (Flutter)."""

import frappe

# Which roles unlock which area of the app. The server still checks the real
# DocType permissions on every call; this only decides what the home screen shows.
PERSONA_ROLES = {
	"field": {"Projects User"},
	"project": {"Projects Manager"},
	"sales": {"Sales User", "Sales Manager"},
	"accounts": {"Accounts User", "Accounts Manager"},
	"hr": {"HR User", "HR Manager"},
}


def get_boot() -> dict:
	user = frappe.session.user
	roles = set(frappe.get_roles(user))
	is_admin = "System Manager" in roles

	personas = {key: is_admin or bool(roles & needed) for key, needed in PERSONA_ROLES.items()}
	employee = get_employee(user)
	personas["ess"] = bool(employee)

	user_info = frappe.db.get_value("User", user, ["full_name", "user_image", "email"], as_dict=True) or {}
	return {
		"user": user,
		"full_name": user_info.get("full_name") or user,
		"user_image": user_info.get("user_image"),
		"employee": employee,
		"personas": personas,
		"company": (employee or {}).get("company") or frappe.defaults.get_user_default("Company"),
		"hr_settings": get_hr_settings(),
	}


@frappe.whitelist()
def boot() -> dict:
	"""Same data the page embeds, for refreshing it without a reload."""
	return get_boot()


def get_employee(user: str) -> dict | None:
	return frappe.db.get_value(
		"Employee",
		{"user_id": user, "status": "Active"},
		["name", "employee_name", "designation", "department", "company", "branch", "image"],
		as_dict=True,
	)


def get_hr_settings() -> dict:
	fields = ["allow_employee_checkin_from_mobile_app", "allow_geolocation_tracking"]
	meta = frappe.get_meta("HR Settings")
	return {f: frappe.db.get_single_value("HR Settings", f) for f in fields if meta.has_field(f)}


@frappe.whitelist()
def masters() -> dict:
	"""Small lists the app caches for its pickers."""
	return {
		"expense_claim_types": frappe.get_all("Expense Claim Type", pluck="name", order_by="name"),
		"modes_of_payment": frappe.get_all(
			"Mode of Payment", filters={"enabled": 1}, fields=["name", "type"], order_by="name"
		),
		"cost_categories": (
			frappe.get_meta("Project Budget Item").get_field("cost_category").options or ""
		).split("\n"),
		"vehicle_types": [
			v
			for v in (frappe.get_meta("Vehicle Trip").get_field("vehicle_type").options or "").split("\n")
			if v
		],
		"receipt_required_above": frappe.db.get_single_value("Field App Settings", "receipt_required_above"),
		"server_time": frappe.utils.now(),
	}
