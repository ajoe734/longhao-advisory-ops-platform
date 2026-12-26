"""The S02.1 receipt must reject a response whose evidence fields differ from the signed intake."""

from copy import deepcopy
from pathlib import Path
import sys

import pytest

from modules.catalog import CatalogRepository
from qa.test_ux_v4_catalog import client as client


# Last, so the runner's plain module names cannot shadow anything this suite imports.
sys.path.append(str(Path(__file__).resolve().parents[2] / "e2e/ux5_uat"))

import receipt  # noqa: E402
import run  # noqa: E402


FIELDS = ("display_rights", "performance_fee_basis", "performance_trade_evidence_ref")


@pytest.fixture(autouse=True)
def repository(monkeypatch):
    store = CatalogRepository()
    monkeypatch.setattr("modules.catalog.CatalogRepository", lambda: store)
    return store


@pytest.fixture
def world(repository, client):
    """The runner's own fixture and evidence export, without a listener or browser."""
    return run.CatalogWorld(client.app, repository).evidence({})


def test_receipt_accepts_the_evidence_fields_of_the_signed_intake(world):
    rows = receipt.catalog_originals(world)
    assert [row["snapshot_version"] for row in rows] == [7, 4]
    for row, original in zip(rows[::-1], world["originals"], strict=True):
        source = original["source"]
        assert [row[field] for field in FIELDS] == [
            source["display_rights"], source["performance_snapshot"]["fee_basis"],
            source["performance_snapshot"]["trade_evidence_ref"]]
        assert all(row[field] for field in FIELDS)


@pytest.mark.parametrize("fault", ["missing", "tampered"])
@pytest.mark.parametrize("field", FIELDS)
def test_receipt_rejects_a_changed_evidence_field(world, field, fault):
    receipt.catalog_originals(world)  # Only the change below may cause the refusal.
    for index in range(len(world["originals"])):
        changed = deepcopy(world)
        body = changed["originals"][index]["body"]
        if fault == "missing":
            del body[field]
        elif field == "display_rights":
            body[field]["evidence_ref"] += "-tampered"
        else:
            body[field] += "-tampered"
        with pytest.raises(ValueError, match="different catalog intake"):
            receipt.catalog_originals(changed)
