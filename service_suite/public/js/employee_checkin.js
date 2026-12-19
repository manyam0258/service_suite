// Check in and out of a site, as in the app.
frappe.ui.form.on("Employee Checkin", {
	setup(frm) {
		frm.set_query("custom_project", () => ({ filters: { status: "Open" } }));
		frm.set_query("custom_task", ({ custom_project }) => ({
			filters: custom_project ? { project: custom_project } : {},
		}));
	},

	onload(frm) {
		return service_suite.set_my_employee(frm);
	},

	async employee(frm) {
		const { employee } = frm.doc;
		if (!frm.is_new() || !employee) return;

		// Out after in, in after out.
		const [last] = await frappe.db.get_list("Employee Checkin", {
			filters: { employee },
			fields: ["log_type"],
			order_by: "time desc",
			limit: 1,
		});
		await frm.set_value("log_type", last?.log_type === "IN" ? "OUT" : "IN");

		// Where the person is, but only when they log themselves. Browsers share a
		// location over HTTPS only; without one the check-in is saved all the same.
		if (employee !== (await hrms.get_current_employee())) return;
		navigator.geolocation?.getCurrentPosition(
			({ coords }) => {
				if (!frm.is_new() || frm.doc.employee !== employee) return;
				frm.set_value({
					latitude: coords.latitude,
					longitude: coords.longitude,
					custom_gps_accuracy: coords.accuracy,
				});
			},
			() => {},
			{ enableHighAccuracy: true, timeout: 15000 }
		);
	},
});
