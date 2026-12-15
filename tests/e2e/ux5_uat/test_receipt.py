"""Offline receipt tests use synthetic artifacts and grant no browser credit."""
import json

import pytest

import receipt


def test_real_selection():
    rows = receipt.ledger(receipt.sources())
    assert receipt.select(rows, ["UC-01-A"]) == [
        key for key in rows if key.startswith("UX5-UC-01-A-")
    ]
    assert rows["UX5-UC-11-C-E01"]["kind"] == "exception"
    assert rows["S00.1"]["owner"] == "UX5-FOUNDATION"
    assert "UX5-OPS" in rows["E2E-07"]["owners"]


@pytest.mark.parametrize("requested", [
    [], ["UC-01-A", "UX5-UC-01-A-N01"], ["UX5-UC-01-A-E99"], ["S00.1", "S00.1"], ["E2E-08"],
])
def test_reject_bad_selection(requested):
    with pytest.raises(ValueError):
        receipt.select(receipt.ledger(receipt.sources()), requested)


def test_ledger_drift():
    raw = receipt.sources()
    raw[receipt.SOURCES[3]] = raw[receipt.SOURCES[3]].replace(b"### E2E-07 ", b"### E2E-08 ")
    with pytest.raises(ValueError, match="map and plan"):
        receipt.ledger(raw)
    raw = receipt.sources()
    flows = json.loads(raw[receipt.SOURCES[0]])
    flows["flows"][0]["exception_cases"].pop()
    raw[receipt.SOURCES[0]] = json.dumps(flows).encode()
    with pytest.raises(ValueError, match="incomplete"):
        receipt.ledger(raw)
    with pytest.raises(ValueError, match="duplicate JSON"):
        receipt.decode('{"result":"FAIL","result":"PASS"}')
