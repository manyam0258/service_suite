frappe.query_reports["Project Profitability"] = {
	filters: [
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: "\nOpen\nCompleted\nCancelled",
			default: "Open",
		},
		{
			fieldname: "division",
			label: __("Division"),
			fieldtype: "Link",
			options: "Division",
		},
		{
			fieldname: "project_manager",
			label: __("Project Manager"),
			fieldtype: "Link",
			options: "User",
		},
		{
			fieldname: "customer",
			label: __("Customer"),
			fieldtype: "Link",
			options: "Customer",
		},
		{
			fieldname: "risk",
			label: __("Risk"),
			fieldtype: "Select",
			options: "\nloss\nover_budget\nat_risk\nno_budget\non_track",
		},
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (!data) return value;
		if (column.fieldname === "margin" || column.fieldname === "margin_pct") {
			if (data.margin < 0) value = `<span style="color: var(--red-600)">${value}</span>`;
		}
		if (column.fieldname === "budget_used_pct" && data.budget_used_pct > 100) {
			value = `<span style="color: var(--red-600)">${value}</span>`;
		}
		return value;
	},
};
