frappe.query_reports["Advances Awaiting Payment"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "stage",
			label: __("Stage"),
			fieldtype: "Select",
			options: "\nWaiting for approval\nApproved, to pay",
		},
		{ fieldname: "from_date", label: __("Raised From"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("Raised To"), fieldtype: "Date" },
		{ fieldname: "employee", label: __("Employee"), fieldtype: "Link", options: "Employee" },
		{ fieldname: "project", label: __("Project"), fieldtype: "Link", options: "Project" },
		{ fieldname: "division", label: __("Division"), fieldtype: "Link", options: "Division" },
	],
};
