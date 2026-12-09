"""Employee Advance approval guard.

Advances raised from the Yathva Field app start as "Pending Approval" and must
be approved by the project manager before they can be submitted (and then
paid by accounts). Advances raised on the desk have a blank approval status
and keep their current behaviour.
"""

import frappe
from frappe import _

PENDING = "Pending Approval"
APPROVED = "Approved"
REJECTED = "Rejected"


def check_approval_before_submit(doc, method=None):
	status = doc.get("custom_approval_status")
	if status == PENDING:
		frappe.throw(
			_("Advance {0} is waiting for the project manager's approval.").format(doc.name),
			title=_("Approval Pending"),
		)
	if status == REJECTED:
		frappe.throw(
			_("Advance {0} was rejected and cannot be submitted.").format(doc.name), title=_("Rejected")
		)
