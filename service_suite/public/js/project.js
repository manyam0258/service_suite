frappe.ui.form.on("Project", {
	setup(frm) {
		// Only users with the Project Lead role can manage a project (OP-1).
		frm.set_query("custom_project_manager", () => ({
			query: "service_suite.project_manager.users_query",
		}));

		// Before the table's own click, which would open the line for editing instead.
		const { $wrapper } = frm.fields_dict.custom_service_items;
		$wrapper[0].addEventListener("click", new_task_clicked, true);

		function new_task_clicked(event) {
			const button = event.target.closest(".static-area button");
			if (!button) return;
			event.stopPropagation();
			const { name } = button.closest(".grid-row").dataset;
			create_task_for_row(frm, locals["Project Service Item"][name]);
		}
	},

	refresh(frm) {
		// What this user may see and change here, by the app's rules.
		const { locked = [], hidden = [], can_capture_bill } = frm.doc.__onload || {};
		frm.toggle_enable(locked, false);
		frm.toggle_display(hidden, false);
		show_task_buttons(
			frm.fields_dict.custom_service_items.grid,
			!locked.includes("custom_service_items")
		);
		if (can_capture_bill) {
			frm.add_custom_button(__("Capture Supplier Bill"), () => capture_bill(frm));
		}
	},

	// ERPNext adds the button just before this.
	set_project_status_button(frm) {
		if (frm.doc.__onload?.locked?.includes("status")) {
			frm.remove_custom_button(__("Set Project Status"), __("Actions"));
		}
	},
});

frappe.ui.form.on("Project Service Item", {
	custom_create_task_btn(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (row.linked_task) {
			frappe.set_route("Form", "Task", row.linked_task);
		} else {
			create_task_for_row(frm, row);
		}
	},
});

// "＋ Task" on every service line without a task, as in the app. The table itself draws
// buttons only in the line being edited.
function show_task_buttons(grid, can_plan) {
	const set = (property, value) =>
		grid.update_docfield_property("custom_create_task_btn", property, value);
	if (can_plan) {
		// A space, not "": the table asks again for an empty cell, with the project in place of the line.
		set("formatter", (value, { label }, options, row) =>
			row.linked_task ? " " : `<button class="btn btn-default btn-xs">${__(label)}</button>`
		);
	} else {
		set("hidden", 1);
		grid.reset_grid();
	}
}

function create_task_for_row(frm, row) {
	if (frm.is_new() || frm.is_dirty()) {
		frappe.msgprint(__("Please save the Project first before creating tasks."));
		return;
	}

	frappe.prompt(
		{
			fieldname: "assign_to",
			fieldtype: "Link",
			options: "User",
			label: __("Assign To"),
			get_query: () => ({ filters: { enabled: 1, user_type: "System User" } }),
		},
		async ({ assign_to }) => {
			const { task, duplicate } = await frappe.xcall(
				"service_suite.api.mobile.project.create_task",
				{
					project: frm.doc.name,
					row: row.name,
					assign_to,
				}
			);
			// Someone else, perhaps in the app, may have made it since this form was opened.
			const message = duplicate
				? __("Updated existing task {0}", [task])
				: __("Created task {0}", [task]);
			frappe.show_alert({ message, indicator: duplicate ? "blue" : "green" }, 5);
			frm.reload_doc();
		},
		__("New Task: {0}", [row.item_name || row.item_code]),
		__("Create")
	);
}

// The app's supplier bill: saved as a draft Purchase Invoice for accounts to check.
async function capture_bill(frm) {
	const { suppliers } = await frappe.xcall("service_suite.api.mobile.purchase.capture_options");
	const dialog = new frappe.ui.Dialog({
		title: __("Capture Supplier Bill"),
		size: "large",
		fields: [
			{
				// Lists, not links: managers have no rights on suppliers and items.
				fieldname: "supplier",
				fieldtype: "Autocomplete",
				label: __("Supplier"),
				reqd: 1,
				options: suppliers.map((s) => ({ value: s.name, label: s.supplier_name })),
			},
			{ fieldname: "photo", fieldtype: "Attach", label: __("Photo of the Bill"), reqd: 1 },
			{ fieldtype: "Column Break" },
			{ fieldname: "bill_no", fieldtype: "Data", label: __("Bill No"), reqd: 1 },
			{ fieldname: "bill_date", fieldtype: "Date", label: __("Bill Date"), reqd: 1 },
			{ fieldtype: "Section Break" },
			{
				fieldname: "items",
				fieldtype: "Table",
				label: __("Items"),
				reqd: 1,
				data: [],
				in_place_edit: true,
				cannot_delete_rows: false,
				fields: [
					{
						fieldname: "item_code",
						fieldtype: "Autocomplete",
						label: __("Item"),
						reqd: 1,
						in_list_view: 1,
						columns: 5,
						get_query: "service_suite.api.desk.purchase_item_options",
					},
					{
						fieldname: "qty",
						fieldtype: "Float",
						label: __("Qty"),
						reqd: 1,
						in_list_view: 1,
						columns: 2,
					},
					{
						fieldname: "rate",
						fieldtype: "Currency",
						label: __("Rate"),
						reqd: 1,
						in_list_view: 1,
						columns: 2,
					},
				],
			},
			{ fieldname: "remark", fieldtype: "Small Text", label: __("Remark") },
		],
		primary_action_label: __("Save Bill"),
		async primary_action(values) {
			const bill = await frappe.xcall("service_suite.api.mobile.purchase.capture_bill", {
				...values,
				project: frm.doc.name,
			});
			dialog.hide();
			frappe.msgprint(
				__("Bill saved as draft {0}. Accounts will check and submit it.", [bill.name])
			);
		},
	});
	dialog.show();
}
