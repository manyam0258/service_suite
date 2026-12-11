"""Advance follow-up reports: raised but not paid (OP-4), paid but not accounted for (OP-5)."""

import frappe

from service_suite.api.mobile import advance
from service_suite.service_suite.report.advances_awaiting_expenses import advances_awaiting_expenses
from service_suite.service_suite.report.advances_awaiting_payment import advances_awaiting_payment
from service_suite.tests.test_mobile_api import ACCOUNTS, ENGINEER, MANAGER, MobileTestCase


class TestAdvanceReports(MobileTestCase):
	def raise_advance(self, amount):
		frappe.set_user(ENGINEER)
		name = advance.request_advance(self.project, "Report test travel", amount)["name"]
		frappe.set_user("Administrator")
		return name

	def approve(self, name):
		frappe.set_user(MANAGER)
		advance.approve_advance(name, "approve")
		frappe.set_user("Administrator")

	def pay(self, name):
		frappe.set_user(ACCOUNTS)
		advance.pay_advance(name, "Cash")
		frappe.set_user("Administrator")

	def rows(self, report, **filters):
		_columns, data, *_ = report.execute({"project": self.project, **filters})
		return {row["advance"]: row for row in data}

	def test_awaiting_payment_follows_the_advance(self):
		name = self.raise_advance(1500)
		row = self.rows(advances_awaiting_payment)[name]
		self.assertEqual(row["stage"], advances_awaiting_payment.WAITING_APPROVAL)
		self.assertEqual(row["to_pay"], 1500)

		self.approve(name)
		row = self.rows(advances_awaiting_payment)[name]
		self.assertEqual(row["stage"], advances_awaiting_payment.TO_PAY)
		self.assertEqual(row["approver"], MANAGER)
		self.assertIn(name, self.rows(advances_awaiting_payment, stage=advances_awaiting_payment.TO_PAY))
		self.assertNotIn(
			name, self.rows(advances_awaiting_payment, stage=advances_awaiting_payment.WAITING_APPROVAL)
		)
		self.assertNotIn(name, self.rows(advances_awaiting_expenses))

		self.pay(name)
		self.assertNotIn(name, self.rows(advances_awaiting_payment))

	def test_awaiting_expenses_until_claimed_or_returned(self):
		name = self.raise_advance(2000)
		self.approve(name)
		self.pay(name)

		row = self.rows(advances_awaiting_expenses)[name]
		self.assertEqual((row["paid_amount"], row["pending"], row["in_draft_claims"]), (2000, 2000, 0))
		self.assertTrue(row["payment_entry"])
		self.assertEqual(row["age"], 0)
		self.assertNotIn(name, self.rows(advances_awaiting_expenses, min_age=1))

		# Part claimed: still listed for the rest.
		frappe.db.set_value("Employee Advance", name, "claimed_amount", 1200)
		self.assertEqual(self.rows(advances_awaiting_expenses)[name]["pending"], 800)

		# Claimed and returned in full: off the list.
		frappe.db.set_value("Employee Advance", name, "return_amount", 800)
		self.assertNotIn(name, self.rows(advances_awaiting_expenses))
