"""Expense claims against a project go to the project's manager to sanction (OP-11).

HRMS shares a claim with its expense approver (with submit rights), so the
project manager can sanction it without any further role. Claims without a
project keep the approver HRMS gave them.
"""

from service_suite.api.mobile.utils import money_approver


def set_project_approver(doc, method=None):
	if doc.docstatus != 0 or doc.approval_status != "Draft" or not doc.project:
		return
	approver = money_approver(doc.project, doc.employee)
	if approver:
		doc.expense_approver = approver
