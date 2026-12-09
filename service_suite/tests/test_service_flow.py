import unittest

import frappe
from frappe.tests.utils import FrappeTestCase

from service_suite.overrides.project import create_task_from_row
from service_suite.overrides.project_class import SERVICE_QTY, service_qty_percent
from service_suite.overrides.sales_order import copy_ad_from_quotation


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


class TestSalesOrderDimensions(FrappeTestCase):
	def test_fills_only_empty_fields(self):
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
