frappe.ui.form.on('Project Service Item', {
    form_render: function(frm, cdt, cdn) {
        render_task_button(frm, cdt, cdn);
    }
});

function render_task_button(frm, cdt, cdn) {
    const row = locals[cdt][cdn];
    const grid_row = frm.fields_dict.custom_service_items.grid.get_row(cdn);
    
    if (!grid_row) return;

    // Avoid duplicate buttons
    if (grid_row.$row.find('.btn-create-task').length) return;

    const btn_label = row.linked_task ? `📋 View Task` : `＋ Create Task`;

    const $btn = $(`
        <button class="btn btn-xs btn-default btn-create-task" 
                style="margin-top: 4px; margin-left: 10px;">
            ${btn_label}
        </button>
    `);

    $btn.on('click', function(e) {
        e.stopPropagation();
        if (row.linked_task) {
            frappe.set_route('Form', 'Task', row.linked_task);
        } else {
            create_task_for_row(frm, row);
        }
    });

    // Append to the last column or a specific container
    grid_row.$row.find('.col:last').append($btn);
}

function create_task_for_row(frm, row) {
    if (!frm.doc.name || frm.doc.__islocal) {
        frappe.msgprint(__('Please save the Project first before creating tasks.'));
        return;
    }

    frappe.confirm(
        `Create a Task for <b>${row.item_name || row.item_code}</b> (Qty: ${row.qty})?`,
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
                            message: `Task <b>${r.message}</b> created successfully`,
                            indicator: 'green'
                        }, 5);
                        frm.reload_doc();
                    }
                }
            });
        }
    );
}
