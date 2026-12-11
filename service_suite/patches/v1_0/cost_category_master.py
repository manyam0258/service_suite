"""Project cost categories become a master (OP-8): create the categories the Select field had."""

from service_suite.service_suite.doctype.project_cost_category.project_cost_category import (
	ensure_categories,
)


def execute():
	ensure_categories()
