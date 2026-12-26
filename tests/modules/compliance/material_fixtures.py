"""Explicit dates for synthetic UC-18 approvals, never a production default."""
from qa.test_ux_v4_compliance import draft as base_draft

PERIOD = {"valid_from": "2025-01-01T00:00:00Z", "valid_until": "2099-12-31T00:00:00Z"}


def draft(*args, **kwargs):
    return {**base_draft(*args, **kwargs), **PERIOD}
