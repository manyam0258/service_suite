// Claim on a project, its manager decides, accounts reimburses: the app's steps (OP-11, OP-18).
// Claims without a project keep HRMS's own flow.

// Replaced below. HRMS loads every open advance of the employee, oldest first, so a
// claim could draw on another project's.
frappe.ui.form.off("Expense Claim", "get_advances");

frappe.ui.form.on("Expense Claim", {
	setup(frm) {
		service_suite.lead_with_project(frm, "project");
		service_suite.leave_out_closed_links(frm, ["payable_account", "mode_of_payment"]);

		frm.set_query("employee_advance", "advances", ({ employee, project }) => {
			const filters = [
				["docstatus", "=", 1],
				["employee", "=", employee],
				["paid_amount", ">", 0],
				["status", "not in", ["Claimed", "Returned", "Partly Claimed and Returned"]],
			];
			if (project) filters.push(["custom_project", "=", project]);
			return { filters };
		});
	},

	onload(frm) {
		return service_suite.set_my_employee(frm);
	},

	project(frm) {
		return frm.events.get_advances(frm);
	},

	// The approver and the open advances that go with the employee and the project.
	get_advances(frm) {
		const { employee, project } = frm.doc;
		if (!employee) return;
		return frappe
			.xcall("service_suite.api.desk.claim_defaults", { employee, project })
			.then(({ project_approver, advances }) => {
				// Someone chose another employee or project while this was loading.
				if (frm.doc.employee !== employee || frm.doc.project !== project) return;

				frappe.model.clear_table(frm.doc, "advances");
				for (const advance of advances) {
					const unclaimed = flt(advance.paid_amount) - flt(advance.claimed_amount);
					frm.add_child("advances", {
						employee_advance: advance.name,
						posting_date: advance.posting_date,
						advance_account: advance.advance_account,
						advance_paid: advance.paid_amount,
						unclaimed_amount: unclaimed,
						return_amount: advance.return_amount,
						allocated_amount: unclaimed - flt(advance.return_amount),
					});
				}
				frm.refresh_field("advances");
				frm.trigger("update_employee_advance_claimed_amount");

				frm.doc.__onload = { ...frm.doc.__onload, project_approver };
				frm.events.show_who_decides(frm);
				if (project_approver) return frm.set_value("expense_approver", project_approver);
			});
	},

	// On a project its manager decides, with the buttons, so neither the approver nor
	// the approval status is set by hand.
	show_who_decides(frm) {
		const { project, docstatus, __onload } = frm.doc;
		frm.toggle_enable("expense_approver", !(project && __onload?.project_approver));
		frm.toggle_display("approval_status", !project || docstatus !== 0);
	},

	refresh(frm) {
		service_suite.leave_out_closed_links(frm, ["payable_account", "mode_of_payment"]);
		frm.events.show_who_decides(frm);
		show_receipts(frm.fields_dict.expenses.grid);

		const { doc } = frm;
		if (frm.is_new() || doc.docstatus !== 0 || !doc.project) return;
		const { approver_name, can_sanction } = doc.__onload || {};
		service_suite.wait_for_decision(frm, {
			project: doc.project,
			approver: doc.expense_approver,
			approver_name,
			can_decide: can_sanction,
			method: "service_suite.api.mobile.expense.sanction_claim",
			what: __("claim"),
		});
	},
});

// The receipt in the table of expenses, next to the amount; the date makes room for it.
function show_receipts(grid) {
	const column = (name) => grid.docfields.find(({ fieldname }) => fieldname === name);
	const receipt = column("custom_receipt");
	if (receipt.in_list_view) return;

	Object.assign(receipt, { in_list_view: 1, columns: 1 });
	column("expense_date").columns = 1;
	grid.update_docfield_property("custom_receipt", "formatter", (url) =>
		url ? `<a href="${encodeURI(url)}" target="_blank">${__("View")}</a>` : ""
	);
	// Rows drawn without the new column would show it out of place.
	grid.reset_grid();
}
