// Shared by this app's desk forms, which follow the same steps as the Yathva Field app.
// The rules are checked on the server; these only save people from being refused.
frappe.provide("service_suite");

Object.assign(service_suite, {
	// A new form starts with the user's own employee, as in the app.
	set_my_employee(frm) {
		if (!frm.is_new() || frm.doc.employee) return;
		return frappe.xcall("service_suite.api.desk.my_employee").then((employee) => {
			if (employee && frm.is_new() && !frm.doc.employee) {
				return frm.set_value("employee", employee);
			}
		});
	},

	// The app asks for the project first; on these forms it sat far below. Call it from setup.
	lead_with_project(frm, fieldname) {
		const field = frm.fields_dict[fieldname];
		const { $wrapper, section, tab } = frm.fields_dict.employee_name;
		field.$wrapper.insertAfter($wrapper);
		Object.assign(field, { section, tab });
	},

	// Leaves out the fields whose records this user may not pick: ledgers, payment modes,
	// suppliers. The server fills in the ledgers on save. Filling them in on the form gave
	// a "no permission" popup. Call it from setup (stops the fetch) and refresh.
	leave_out_closed_links(frm, fieldnames) {
		const fetched = Object.values(frm.fetch_dict[frm.doctype] || {});
		for (const fieldname of fieldnames) {
			const { options } = frappe.meta.get_docfield(frm.doctype, fieldname);
			if (frappe.model.can_select(options) || frappe.model.can_read(options)) continue;
			fetched.forEach((targets) => delete targets[fieldname]);
			if (frm.docname) frm.toggle_display(fieldname, false);
		}
	},

	// One message on top of the form, in place of "Submit this document to confirm".
	say(frm, text, color) {
		frm.dashboard.clear_headline();
		frm.set_intro(text, color);
	},

	// A project's document waits for the project's manager: a note saying so, and Approve
	// and Reject for whoever may decide. They take the place of Submit.
	wait_for_decision(frm, { project, approver, approver_name, can_decide, method, what }) {
		const text =
			approver === frappe.session.user
				? __("This {0} on {1} is waiting for your approval.", [what, project])
				: __("Waiting for {0} to approve.", [
						frappe.utils.escape_html(approver_name || approver || __("an approver")),
				  ]);
		service_suite.say(frm, text, "orange");
		if (frm.is_dirty()) return; // Save comes first
		frm.page.clear_primary_action();
		if (can_decide) service_suite.add_decision_buttons(frm, method, what);
	},

	// The method gets the version on screen, so a document edited meanwhile is refused,
	// as Submit would be.
	add_decision_buttons(frm, method, what) {
		const decide = (action) => {
			if (frm.is_dirty()) frappe.throw(__("Please save your changes first."));
			const rejecting = action === "reject";
			const dialog = new frappe.ui.Dialog({
				title: rejecting
					? __("Reject this {0}?", [what])
					: __("Approve this {0}?", [what]),
				fields: [
					{
						fieldname: "remark",
						fieldtype: "Small Text",
						label: rejecting ? __("Reason") : __("Remark (optional)"),
						reqd: rejecting ? 1 : 0,
					},
				],
				primary_action_label: rejecting ? __("Reject") : __("Approve"),
				primary_action: ({ remark }) =>
					frappe.call({
						method,
						args: { name: frm.doc.name, action, remark, modified: frm.doc.modified },
						freeze: true,
						callback: () => {
							dialog.hide();
							frm.reload_doc();
						},
					}),
			});
			dialog.show();
		};
		frm.page.set_primary_action(__("Approve"), () => decide("approve"));
		frm.add_custom_button(__("Reject"), () => decide("reject")).addClass("btn-danger");
	},
});
