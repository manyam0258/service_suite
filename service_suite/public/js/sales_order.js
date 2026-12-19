frappe.ui.form.on("Sales Order", {
	setup(frm) {
		// ERPNext adds its Create > Project button after our refresh; this runs after that.
		frm.cscript.custom_refresh = () => set_project_button(frm);
	},
});

// An order is handed over to projects once, by sales or a projects manager, as in the app.
function set_project_button(frm) {
	const { docstatus, project, status } = frm.doc;
	const hands_over = frappe.user.has_role([
		"Sales User",
		"Sales Manager",
		"Projects Manager",
		"System Manager",
	]);
	if (project || !hands_over) {
		frm.remove_custom_button(__("Project"), __("Create"));
	} else if (
		docstatus === 1 &&
		!["Closed", "Completed", "On Hold"].includes(status) &&
		!frappe.model.can_create("Project")
	) {
		// ERPNext's button needs the right to create projects; sales staff may not have it.
		frm.add_custom_button(__("Project"), () => hand_over(frm), __("Create"));
	}
}

function hand_over(frm) {
	frappe.prompt(
		[
			{
				fieldname: "project_manager",
				fieldtype: "Link",
				options: "User",
				label: __("Project Manager"),
				reqd: 1,
				get_query: () => ({ query: "service_suite.project_manager.users_query" }),
			},
			{
				fieldname: "expected_start_date",
				fieldtype: "Date",
				label: __("Expected Start Date"),
			},
			{ fieldname: "expected_end_date", fieldtype: "Date", label: __("Expected End Date") },
			{
				fieldname: "planned_liaison",
				fieldtype: "Currency",
				label: __("Planned Liaison"),
			},
		],
		async (values) => {
			const { name } = await frappe.xcall(
				"service_suite.api.mobile.project.create_from_so",
				{ ...values, sales_order: frm.doc.name }
			);
			frappe.show_alert(
				{ message: __("Project {0} created", [name]), indicator: "green" },
				5
			);
			frm.reload_doc();
		},
		__("Hand Over to Projects"),
		__("Create Project")
	);
}
