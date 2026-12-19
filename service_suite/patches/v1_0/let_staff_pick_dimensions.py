"""Let every desk user pick a branch, division, sub division and liaison type (DV-22)."""

from service_suite.overrides.dimensions import ensure_access


def execute():
	ensure_access()
