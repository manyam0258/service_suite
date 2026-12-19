frappe.ui.form.on("Vehicle Trip", {
	setup(frm) {
		frm.set_query("project", () => ({ filters: { status: "Open" } }));
		frm.set_query("task", ({ project }) => ({ filters: project ? { project } : {} }));
	},

	onload(frm) {
		return service_suite.set_my_employee(frm);
	},

	refresh(frm) {
		service_suite.leave_out_closed_links(frm, ["vehicle_owner", "purchase_invoice"]);
		if (!frm.is_new() && frm.doc.status === "Started") {
			service_suite.say(
				frm,
				__(
					"Trip under way. To end it, enter the end odometer, attach its photo and save."
				),
				"blue"
			);
		}
	},
});
