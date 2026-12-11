frappe.ui.form.on('Project', {
    setup: function(frm) {
        // Only users with the Project Manager role can manage a project (OP-1).
        frm.set_query('custom_project_manager', () => ({
            query: 'service_suite.project_manager.users_query'
        }));
    },
    refresh: function(frm) {
        // Apply styling to the grid to make the button look nice
        $('.grid-row[data-fieldname="custom_service_items"] .btn-custom_create_task_btn').addClass('btn-primary btn-xs');
    }
});

frappe.ui.form.on('Project Service Item', {
    custom_create_task_btn: function(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        if (row.linked_task) {
            frappe.set_route('Form', 'Task', row.linked_task);
        } else {
            create_task_for_row(frm, row);
        }
    }
});

function create_task_for_row(frm, row) {
    if (!frm.doc.name || frm.doc.__islocal) {
        frappe.msgprint(__('Please save the Project first before creating tasks.'));
        return;
    }

    frappe.confirm(
        `Create a Task for <b>${row.item_name || row.item_code}</b>?`,
        function() {
            frappe.call({
                method: 'service_suite.overrides.project.create_task_from_row',
                args: {
                    project:  frm.doc.name,
                    row_name: row.name
                },
                callback: function(r) {
                    if (r.message) {
                        frappe.show_alert({
                            message: `Task created successfully`,
                            indicator: 'green'
                        }, 5);
                        frm.reload_doc();
                    }
                }
            });
        }
    );
}
