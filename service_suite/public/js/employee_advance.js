// Raise for a project, its manager approves, accounts pays: the app's steps (OP-18).

// HRMS looks up the currency in the employee's Salary Structure Assignment, which only
// HR may open, so everyone else met a "No permission" popup. Advances are in the
// company's currency, as in the app.
frappe.ui.form.off("Employee Advance", "get_employee_currency");

frappe.ui.form.on("Employee Advance", {
	setup(frm) {
		service_suite.lead_with_project(frm, "custom_project");
		service_suite.leave_out_closed_links(frm, ["advance_account", "mode_of_payment"]);
		frm.set_query("custom_project", () => ({ filters: { status: "Open" } }));
	},

	onload(frm) {
		return service_suite.set_my_employee(frm);
	},

	get_employee_currency(frm) {
		return frm
			.set_value("currency", erpnext.get_currency(frm.doc.company))
			.then(() => frm.doc.exchange_rate || frm.set_value("exchange_rate", 1));
	},

	refresh(frm) {
		service_suite.leave_out_closed_links(frm, ["advance_account", "mode_of_payment"]);

		const { doc } = frm;
		if (frm.is_new() || doc.docstatus !== 0 || !doc.custom_approval_status) return;

		const { approver_name, can_approve } = doc.__onload || {};
		if (doc.custom_approval_status !== "Rejected") {
			return service_suite.wait_for_decision(frm, {
				project: doc.custom_project,
				approver: doc.custom_approver,
				approver_name,
				can_decide: can_approve,
				method: "service_suite.api.mobile.advance.approve_advance",
				what: __("advance"),
			});
		}
		if (!frm.is_dirty()) frm.page.clear_primary_action();
		const text = __("Rejected by {0}: {1}. Raise a new advance if it is still needed.", [
			frappe.utils.escape_html(approver_name || doc.custom_approver || ""),
			frappe.utils.escape_html(doc.custom_approval_remark || ""),
		]);
		service_suite.say(frm, text, "red");
	},
});
