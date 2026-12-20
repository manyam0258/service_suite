import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, today

from service_suite.overrides.project import create_task_from_row, is_project_service
from service_suite.overrides.project_class import SERVICE_QTY, service_qty_percent
from service_suite.overrides.sales_order import (
	copy_ad_from_quotation,
	sync_project,
	sync_project_service_rows,
)
from service_suite.tests.test_mobile_purchase import hsn_code


def any_record(doctype, filters=None):
	name = frappe.db.get_value(doctype, filters or {}, "name")
	if not name:
		raise unittest.SkipTest(f"No {doctype} on this site")
	return name


class TestServiceQtyPercent(FrappeTestCase):
	def test_percent_from_rows(self):
		rows = [{"qty": 10, "completed_qty": 5}, {"qty": 10, "completed_qty": 10}]
		self.assertEqual(service_qty_percent(rows), 75.0)

	def test_overrun_is_capped_per_row(self):
		rows = [{"qty": 5, "completed_qty": 50}, {"qty": 5, "completed_qty": 0}]
		self.assertEqual(service_qty_percent(rows), 50.0)

	def test_no_qty(self):
		self.assertEqual(service_qty_percent([]), 0.0)


class TestProjectFields(FrappeTestCase):
	def test_new_project_needs_manager_and_totals_budget(self):
		company = any_record("Company")
		project = frappe.get_doc(
			{
				"doctype": "Project",
				"project_name": f"_Test PM {frappe.generate_hash(length=6)}",
				"company": company,
				"custom_budget_items": [
					{"cost_category": "Travel", "budget_amount": 1500},
					{"cost_category": "Liaison", "budget_amount": 2500},
				],
			}
		)
		self.assertRaises(frappe.ValidationError, project.insert)

		project.custom_project_manager = "Administrator"
		project.insert()
		self.assertEqual(project.custom_total_budget, 4000)

		# Existing projects without a manager still save.
		frappe.db.set_value("Project", project.name, "custom_project_manager", None)
		frappe.get_doc("Project", project.name).save()


class TestProjectTaskSync(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = any_record("Company")
		cls.item = any_record("Item", {"disabled": 0})

	def make_project(self, qtys=(10, 10)):
		project = frappe.get_doc(
			{
				"doctype": "Project",
				"project_name": f"_Test Service Suite {frappe.generate_hash(length=6)}",
				"company": self.company,
				"percent_complete_method": SERVICE_QTY,
				"custom_project_manager": "Administrator",
				"custom_service_items": [{"item_code": self.item, "qty": q} for q in qtys],
			}
		).insert()
		return project

	def test_task_progress_drives_project_percent(self):
		project = self.make_project()
		row = project.custom_service_items[0]
		task_name = create_task_from_row(project.name, row.name)

		task = frappe.get_doc("Task", task_name)
		task.custom_completed_qty = 5
		task.save()

		row_vals = frappe.db.get_value(
			"Project Service Item", row.name, ["completed_qty", "pending_qty", "linked_task"], as_dict=True
		)
		self.assertEqual(row_vals.completed_qty, 5)
		self.assertEqual(row_vals.pending_qty, 5)
		self.assertEqual(row_vals.linked_task, task_name)
		# 5 of 20 total units done
		self.assertEqual(frappe.db.get_value("Project", project.name, "percent_complete"), 25.0)

		# Saving the project must keep the same number, not a task-count figure (D1).
		frappe.get_doc("Project", project.name).save()
		self.assertEqual(frappe.db.get_value("Project", project.name, "percent_complete"), 25.0)

	def test_completed_cannot_exceed_total(self):
		project = self.make_project()
		task = frappe.get_doc(
			"Task", create_task_from_row(project.name, project.custom_service_items[0].name)
		)
		task.custom_completed_qty = 11
		self.assertRaises(frappe.ValidationError, task.save)

	def test_task_total_follows_row(self):
		project = self.make_project()
		task = frappe.get_doc(
			"Task", create_task_from_row(project.name, project.custom_service_items[0].name)
		)
		task.custom_total_qty = 999
		task.save()
		self.assertEqual(task.custom_total_qty, 10)

	def test_task_for_a_line_due_outside_the_project(self):
		"""It ends with the project. ERPNext refuses it otherwise, but skips that check in tests (DV-32)."""
		project = self.make_project(qtys=(1, 1, 1))
		project.expected_start_date, project.expected_end_date = today(), add_days(today(), 30)
		for row, days in zip(project.custom_service_items, (10, 90, -5), strict=True):
			row.delivery_date = add_days(today(), days)
		project.save()
		with patch.dict(frappe.local.flags, {"in_test": False}):
			ends = [
				frappe.db.get_value("Task", create_task_from_row(project.name, row.name), "exp_end_date")
				for row in project.custom_service_items
			]
		self.assertEqual(ends, [getdate(add_days(today(), days)) for days in (10, 30, 30)])

	def test_duplicate_task_creation_blocked(self):
		project = self.make_project()
		row = project.custom_service_items[0]
		create_task_from_row(project.name, row.name)
		self.assertRaises(frappe.ValidationError, create_task_from_row, project.name, row.name)

	def test_deleting_task_frees_row(self):
		project = self.make_project()
		row = project.custom_service_items[0]
		task_name = create_task_from_row(project.name, row.name)
		frappe.delete_doc("Task", task_name)
		self.assertFalse(frappe.db.get_value("Project Service Item", row.name, "linked_task"))
		# and a new task can be created for it
		self.assertTrue(create_task_from_row(project.name, row.name))

	def test_new_tasks_start_open(self):
		project = self.make_project(qtys=(10,))
		row = project.custom_service_items[0]
		# Like the live site, where the status list starts with a blank option.
		blank = frappe.get_doc({"doctype": "Task", "subject": "_Test no status", "status": ""}).insert()
		self.assertEqual(blank.status, "Open")

		task_name = create_task_from_row(project.name, row.name)
		self.assertEqual(frappe.db.get_value("Task", task_name, "status"), "Open")
		self.assertEqual(frappe.db.get_value("Project Service Item", row.name, "task_status"), "Open")

	def test_create_task_requires_project_write(self):
		project = self.make_project()
		user = "guest-ish-service-suite@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc(
				{"doctype": "User", "email": user, "first_name": "No Perm", "send_welcome_email": 0}
			).insert(ignore_permissions=True)
		frappe.set_user(user)
		try:
			self.assertRaises(
				frappe.PermissionError,
				create_task_from_row,
				project.name,
				project.custom_service_items[0].name,
			)
		finally:
			frappe.set_user("Administrator")

	def test_completed_needs_the_completed_qty(self):
		project = self.make_project()
		task = frappe.get_doc(
			"Task", create_task_from_row(project.name, project.custom_service_items[0].name)
		)
		task.custom_completed_qty = 4
		task.status = "Completed"
		self.assertRaises(frappe.ValidationError, task.save)

		task.reload()
		task.custom_completed_qty = 10
		task.status = "Completed"
		task.save()
		self.assertEqual(task.status, "Completed")

	def test_older_completed_tasks_can_still_be_edited(self):
		project = self.make_project()
		task_name = create_task_from_row(project.name, project.custom_service_items[0].name)
		frappe.db.set_value("Task", task_name, {"status": "Completed", "custom_completed_qty": 3})
		task = frappe.get_doc("Task", task_name)
		task.description = "Edited later"
		task.save()

	def test_order_qty_change_flows_to_project_and_task(self):
		project = self.make_project(qtys=(9, 10))
		row = project.custom_service_items[0]
		frappe.db.set_value("Project Service Item", row.name, "so_detail", "_test-so-line-1")
		task_name = create_task_from_row(project.name, row.name)
		task = frappe.get_doc("Task", task_name)
		task.custom_completed_qty = 9
		task.save()
		# More work than ordered is refused...
		task.custom_completed_qty = 19
		self.assertRaises(frappe.ValidationError, task.save)

		# ...until the order is raised first; then the project and task follow it.
		line = frappe._dict(name="_test-so-line-1", item_code=self.item, item_name="Line", qty=19)
		sync_project(project.name, [line])
		self.assertEqual(frappe.db.get_value("Project Service Item", row.name, "qty"), 19)
		self.assertEqual(frappe.db.get_value("Task", task_name, "custom_total_qty"), 19)
		task.reload()
		task.custom_completed_qty = 19
		task.save()

		# The order can't drop below what is done.
		line.qty = 5
		self.assertRaises(frappe.ValidationError, sync_project, project.name, [line])

	def test_new_order_lines_become_rows_but_generic_lines_stay_out(self):
		generic = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": f"_Test Transport {frappe.generate_hash(length=6)}",
				"item_group": any_record("Item Group", {"is_group": 0}),
				"stock_uom": any_record("UOM"),
				"is_stock_item": 0,
				"custom_not_project_service": 1,
				**hsn_code(),
			}
		).insert()
		self.assertFalse(is_project_service(generic.name))
		self.assertTrue(is_project_service(self.item))

		project = self.make_project(qtys=(10,))
		lines = [
			frappe._dict(name="_test-new-line", item_code=self.item, item_name="New", qty=4),
			frappe._dict(name="_test-transport", item_code=generic.name, item_name="Transport", qty=1),
		]
		sync_project(project.name, lines)
		so_details = frappe.get_all(
			"Project Service Item", filters={"parent": project.name}, pluck="so_detail"
		)
		self.assertIn("_test-new-line", so_details)
		self.assertNotIn("_test-transport", so_details)

	def test_order_update_hook_is_registered(self):
		events = frappe.get_hooks("doc_events")["Sales Order"]["on_update_after_submit"]
		self.assertIn("service_suite.overrides.sales_order.sync_project_service_rows", events)
		self.assertTrue(callable(sync_project_service_rows))


class TestSalesOrderDimensions(FrappeTestCase):
	def test_fills_only_empty_fields(self):
		if not all(frappe.db.has_column("Quotation", f) for f in ("custom_division", "custom_branch")):
			self.skipTest("Quotation has no dimension fields on this site")
		quotation = frappe.db.get_value(
			"Quotation", {"custom_division": ["is", "set"], "custom_branch": ["is", "set"]}, "name"
		)
		if not quotation:
			self.skipTest("No Quotation with dimensions")
		q = frappe.db.get_value("Quotation", quotation, ["custom_division", "custom_branch"], as_dict=True)

		so = FakeDoc(
			docstatus=0,
			division=None,
			branch="Already Set",
			items=[frappe._dict(prevdoc_docname=quotation)],
		)

		copy_ad_from_quotation(so)
		self.assertEqual(so.division, q.custom_division)
		self.assertEqual(so.branch, "Already Set")


class FakeDoc:
	"""Just enough of a Document for hooks that use get/set and attributes."""

	def __init__(self, **values):
		self.__dict__.update(values)

	def get(self, key, default=None):
		return self.__dict__.get(key, default)

	def set(self, key, value):
		self.__dict__[key] = value
