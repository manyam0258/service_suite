"""B3: workspaces, trimmed metadata, document actions and the My Work inbox, run as real users."""

import frappe
from frappe.desk.form import assign_to

from service_suite.api.mobile import advance, meta, my_work, workspace
from service_suite.tests.test_mobile_api import ACCOUNTS, ENGINEER, MANAGER, MobileTestCase


class TestWorkspaces(MobileTestCase):
	def names(self, user):
		frappe.set_user(user)
		return {w["name"]: w for w in workspace.workspaces()}

	def test_engineer_sees_only_their_departments(self):
		spaces = self.names(ENGINEER)
		self.assertIn("Field", spaces)
		self.assertIn("Projects", spaces)
		for hidden in ("Sales", "Purchase", "Accounts", "Management"):
			self.assertNotIn(hidden, spaces)

	def test_counts_respect_user_permissions(self):
		# the engineer may read only their own Employee record, so the count is 1, not the company headcount
		hr = self.names(ENGINEER)["HR"]
		employee = next(i for i in hr["items"] if i["doctype"] == "Employee")
		self.assertEqual(employee["count"], 1)
		self.assertFalse(employee["can_create"])

	def test_accounts_sees_accounts_and_purchase(self):
		spaces = self.names(ACCOUNTS)
		self.assertIn("Accounts", spaces)
		self.assertIn("Purchase", spaces)
		self.assertNotIn("Sales", spaces)

	def test_admin_sees_everything(self):
		self.assertTrue(
			{"Sales", "Projects", "Purchase", "HR", "Accounts", "Management"}
			<= set(self.names("Administrator"))
		)


class TestMeta(MobileTestCase):
	def test_task_meta_is_trimmed(self):
		frappe.set_user(ENGINEER)
		data = meta.get_meta("Task")
		types = {f["fieldtype"] for f in data["fields"]}
		self.assertNotIn("Column Break", types)
		self.assertIn("custom_test_reports", data["child_tables"])
		self.assertTrue(data["permissions"]["read"])
		self.assertEqual(data["list"]["status_field"], "status")
		self.assertLess(len(frappe.as_json(data)), 60_000)

	def test_no_read_permission(self):
		frappe.set_user(ENGINEER)
		self.assertRaises(frappe.PermissionError, meta.get_meta, "Purchase Invoice")

	def test_hidden_fields_from_setting(self):
		frappe.get_doc(
			{"doctype": "Mobile DocType Setting", "document_type": "Task", "hidden_fields": "description"}
		).insert()
		frappe.set_user(ENGINEER)
		fields = {f["fieldname"]: f for f in meta.get_meta("Task")["fields"]}
		self.assertEqual(fields["description"].get("hidden"), 1)

	def test_default_subtitles_skip_fields_shown_elsewhere(self):
		frappe.set_user(ENGINEER)
		settings = meta.get_meta("Task")["list"]
		self.assertNotIn(settings["status_field"], settings["subtitle_fields"])
		self.assertNotIn(settings["title_field"], settings["subtitle_fields"])

	def test_setting_validation(self):
		bad_field = frappe.get_doc(
			{"doctype": "Mobile DocType Setting", "document_type": "Task", "status_field": "no_such_field"}
		)
		self.assertRaises(frappe.ValidationError, bad_field.insert)
		not_whitelisted = frappe.get_doc(
			{
				"doctype": "Mobile DocType Setting",
				"document_type": "Task",
				"create_actions": [{"label": "X", "target_doctype": "Task", "method": "frappe.utils.now"}],
			}
		)
		self.assertRaises(frappe.ValidationError, not_whitelisted.insert)


class TestDocActions(MobileTestCase):
	def make_lead(self):
		return (
			frappe.get_doc(
				{
					"doctype": "Lead",
					"first_name": "Ravi",
					"company_name": "_Test Sunrise Solar",
					# this site makes these mandatory on Lead
					"job_title": "Plant Manager",
					"email_id": f"ravi-{frappe.generate_hash(length=6)}@example.com",
					"mobile_no": "9876543210",
				}
			)
			.insert()
			.name
		)

	def test_create_actions_follow_the_seeded_chain(self):
		lead = self.make_lead()
		labels = [a["label"] for a in meta.doc_actions("Lead", lead)["create_actions"]]
		self.assertEqual(labels, ["Opportunity", "Quotation", "Customer"])

	def test_condition_filters_actions(self):
		setting = frappe.get_doc("Mobile DocType Setting", "Lead")
		original = setting.create_actions[0].condition
		setting.create_actions[0].condition = "doc.status == 'Converted'"
		setting.save()

		def restore():
			setting.reload()
			setting.create_actions[0].condition = original
			setting.save()

		self.addCleanup(restore)
		lead = self.make_lead()
		labels = [a["label"] for a in meta.doc_actions("Lead", lead)["create_actions"]]
		self.assertNotIn("Opportunity", labels)

	def test_task_actions_for_engineer(self):
		frappe.set_user(ENGINEER)
		task = frappe.get_doc(
			{"doctype": "Task", "subject": "_Test CT testing", "project": self.project}
		).insert()
		actions = meta.doc_actions("Task", task.name)
		self.assertTrue(actions["can_write"])
		self.assertFalse(actions["can_submit"])
		self.assertEqual(actions["create_actions"], [])


class TestMyWork(MobileTestCase):
	def test_assigned_task_appears_with_title(self):
		task = frappe.get_doc(
			{"doctype": "Task", "subject": "_Test Relay testing", "project": self.project}
		).insert()
		assign_to._add(
			{
				"doctype": "Task",
				"name": task.name,
				"assign_to": [ENGINEER],
				"description": "<b>Bay B</b> today",
			},
			ignore_permissions=True,
		)
		frappe.set_user(ENGINEER)
		assigned = my_work.inbox()["assigned"]
		row = next(r for r in assigned if r.reference_name == task.name)
		self.assertEqual(row.title, "_Test Relay testing")
		self.assertEqual(row.note, "Bay B today")

	def test_automatic_assignment_note_is_blank(self):
		task = frappe.get_doc(
			{"doctype": "Task", "subject": "_Test Isolator", "project": self.project}
		).insert()
		assign_to._add(
			{"doctype": "Task", "name": task.name, "assign_to": [ENGINEER]}, ignore_permissions=True
		)
		frappe.set_user(ENGINEER)
		row = next(r for r in my_work.inbox()["assigned"] if r.reference_name == task.name)
		self.assertEqual(row.note, "")

	def test_advance_waits_in_the_managers_inbox(self):
		frappe.set_user(ENGINEER)
		name = advance.request_advance(self.project, "Site travel", 1500)["name"]
		frappe.set_user(MANAGER)
		box = my_work.inbox()
		item = next(a for a in box["approvals"] if a["name"] == name)
		self.assertEqual(item["kind"], "advance")
		self.assertEqual(box["counts"]["approvals"], len(box["approvals"]))
		frappe.set_user(ENGINEER)
		self.assertNotIn(name, [a["name"] for a in my_work.inbox()["approvals"]])

	def test_mentions(self):
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"for_user": ENGINEER,
				"type": "Mention",
				"document_type": "Project",
				"document_name": self.project,
				"subject": "<p>Please check the <b>budget</b></p>",
				"from_user": MANAGER,
			}
		).insert(ignore_permissions=True)
		frappe.set_user(ENGINEER)
		mention = my_work.inbox()["mentions"][0]
		self.assertEqual(mention.subject, "Please check the budget")

	def test_team_picker(self):
		frappe.set_user(ENGINEER)
		people = my_work.team(search="ss-test-")
		users = {p.user for p in people}
		self.assertIn(MANAGER, users)
		self.assertNotIn("Administrator", users)


class TestBootExtras(MobileTestCase):
	def test_roles_balance_and_last_checkin(self):
		from service_suite.api.mobile import checkin, session

		frappe.set_user(ENGINEER)
		boot = session.boot()
		self.assertIn("Projects User", boot["roles"])
		self.assertNotIn("All", boot["roles"])
		self.assertEqual(boot["advance_balance"], 0)

		checkin.check_in(latitude=14.68, longitude=77.6, project=self.project)
		last = session.boot()["last_checkin"]
		self.assertEqual(last.log_type, "IN")
		self.assertEqual(last.custom_project, self.project)
