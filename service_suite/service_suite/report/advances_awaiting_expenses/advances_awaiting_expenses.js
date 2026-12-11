frappe.query_reports["Advances Awaiting Expenses"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "min_age",
			label: __("Paid At Least (Days Ago)"),
			fieldtype: "Int",
		},
		{ fieldname: "employee", label: __("Employee"), fieldtype: "Link", options: "Employee" },
		{ fieldname: "project", label: __("Project"), fieldtype: "Link", options: "Project" },
		{ fieldname: "division", label: __("Division"), fieldtype: "Link", options: "Division" },
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (data && column.fieldname === "age" && data.age > 30) {
			value = `<span style="color: var(--red-600)">${value}</span>`;
		}
		return value;
	},
};
