frappe.ui.form.on("Task", {
	// Completed today, unless another day is typed: as in the app.
	status(frm) {
		if (frm.doc.status === "Completed" && !frm.doc.completed_on) {
			frm.set_value("completed_on", frappe.datetime.get_today());
		}
	},
});
