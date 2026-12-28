"""UC-03-A-E01. The current catalogue affects new sales, never the suitability record."""
from copy import deepcopy
from dataclasses import replace

import pytest

from qa.test_ux_v5_catalog import MODEL, pause
from tests.modules.catalog.test_ux5_catalog_sales import _prepare_catalog_checkout
from tests.modules.matching.test_ux5_matching_subflow_behavior import Desk, impact, platform, rows  # noqa: F401


def sales(view):
    return {row["portfolio_ref"]: row.get("sale_status") for row in view["candidates"]}


def test_staff_reads_and_replays_check_sale_without_changing_the_evaluation(platform):
    desk = Desk(platform)
    catalog, listing, *_, other = _prepare_catalog_checkout(platform)
    initial = desk.staff()
    version = initial["evaluation_version"]
    historical = desk.staff(version)
    previous = desk.staff(version - 1)
    comparison = impact(desk, previous, initial)
    assert comparison.status_code == 200
    counts, services = desk.counts(initial["cohort"]), desk.services()
    action = {"action": "evaluate"}
    first = desk.command(action, key="staff-before-pause")
    assert first.status_code == 200
    before = deepcopy(desk.saved())

    pause(catalog, listing)
    desk.world.tick()
    assert MODEL not in catalog.public() and not catalog.events("portfolio.catalog_reassessment_required")
    replay = desk.send(desk.path + "/evaluations", action, version=initial["version"], key="staff-before-pause")
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert desk.saved() == before
    current = desk.staff()
    fresh = desk.command(action)
    assert fresh.status_code == 200
    assert sales(first.json()) == sales(initial) == {MODEL: "available", other: "available"}
    for view in (current, replay.json(), fresh.json()):
        assert sales(view) == {MODEL: "unavailable", other: "available"}
        assert rows(view) == rows(initial) and view["state"] == "eligible" and not view["stale"]
        assert view["evaluation_version"] == version
    assert desk.staff(version) == historical and desk.staff(version - 1) == previous
    assert all("sale_status" not in row for row in historical["candidates"])
    assert impact(desk, previous, current).json()["portfolios"] == comparison.json()["portfolios"]
    assert desk.counts(initial["cohort"]) == counts and desk.services() == services
    assert set(rows(desk.member())) == {other}
    assert desk.select(MODEL).status_code == 409
    workspace, audits, events = desk.saved()
    assert workspace.runs == before[0].runs and workspace.handoffs == before[0].handoffs
    assert (len(audits), len(events)) == (len(before[1]) + 1, len(before[2]) + 1)
    assert all(workspace.receipts[key] == value for key, value in before[0].receipts.items())


def test_all_paused_and_sale_outage_keep_staff_conclusion_and_rows(platform, monkeypatch):
    desk = Desk(platform)
    _, _, *_, other = _prepare_catalog_checkout(platform)
    initial = desk.staff()
    source = desk.matching.sources
    with monkeypatch.context() as patch:
        patch.setattr(source, "blocked_for_sale", lambda tenant, versions: frozenset(versions))
        blocked = desk.staff()
        assert sales(blocked) == {MODEL: "unavailable", other: "unavailable"}
        assert blocked["state"] == "eligible" and rows(blocked) == rows(initial)

        def offline(tenant, versions):
            raise TimeoutError

        patch.setattr(source, "blocked_for_sale", offline)
        for view in (desk.staff(), desk.command({"action": "evaluate"}, key="staff-offline").json()):
            assert sales(view) == {MODEL: "unknown", other: "unknown"}
            assert view["state"] == "eligible" and rows(view) == rows(initial)
    restored = desk.command({"action": "evaluate"}, key="staff-offline")
    assert restored.headers["Idempotency-Replayed"] == "true"
    assert sales(restored.json()) == {MODEL: "available", other: "available"}


def test_ambiguous_current_sale_on_replay(platform):
    desk = Desk(platform)
    _, _, *_, other = _prepare_catalog_checkout(platform)
    inputs = desk.inputs.read(desk.world.tenant_id, desk.customer)
    body = {"action": "evaluate"}
    before = desk.command(body, key="before-ambiguity").json()
    found = []
    for listings, offers in [
        (inputs.listings, (*inputs.offers, replace(inputs.offers[0], offer_version="second-active"))),
        ((*inputs.listings, replace(inputs.listings[0], state="paused")), inputs.offers),
    ]:
        desk.inputs.set_catalog(listings, offers)
        desk.world.tick()
        saved = desk.saved()
        replay = desk.send(desk.path + "/evaluations", body, version=before["version"], key="before-ambiguity")
        assert replay.headers["Idempotency-Replayed"] == "true"
        found.append(sales(replay.json()))
        assert desk.saved() == saved
    assert found == [{MODEL: "unknown", other: "available"}] * 2


@pytest.mark.parametrize("change", ["amount", "package", "description"])
def test_replay_cannot_offer_changed_terms_under_the_same_version(platform, change):
    desk = Desk(platform)
    _, _, *_, other = _prepare_catalog_checkout(platform)
    inputs = desk.inputs.read(desk.world.tenant_id, desk.customer)
    body = {"action": "evaluate"}
    before = desk.command(body, key="before-change").json()
    assert sales(before) == {MODEL: "available", other: "available"}
    listing, offer = inputs.listings[0], inputs.offers[0]
    assert listing.portfolio_ref == offer.portfolio_ref == MODEL
    if change == "amount":
        offer = replace(offer, amount="2700.00")
    elif change == "package":
        offer = replace(offer, package_version_id="44c87506-d4a8-42c0-826b-a2ef286f7541")
    else:
        listing = replace(listing, description="異動後的合成說明")
    desk.inputs.set_catalog((listing, *inputs.listings[1:]), (offer, *inputs.offers[1:]))
    desk.world.tick()
    latest = desk.staff()
    assert latest["evaluation_version"] > before["evaluation_version"] and sales(latest) == sales(before)
    saved = desk.saved()
    replay = desk.send(desk.path + "/evaluations", body, version=before["version"], key="before-change")
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert desk.saved() == saved
    expected = deepcopy(before)
    next(row for row in expected["candidates"] if row["portfolio_ref"] == MODEL)["sale_status"] = "unknown"
    assert replay.json() == expected


def test_repricing_during_evaluation_and_restoring_original_terms(platform, monkeypatch):
    desk = Desk(platform)
    _, _, *_, other = _prepare_catalog_checkout(platform)
    before = desk.staff()
    read = desk.inputs.read
    inputs = read(desk.world.tenant_id, desk.customer)
    original = inputs.offers[0]
    assert original.portfolio_ref == MODEL and original.amount == "1200.00"

    def post():
        return desk.send(desk.path + "/evaluations", {"action": "evaluate"},
                         version=before["version"], key="price-race")

    def reprice_after_read(*subject):
        snapshot = read(*subject)
        patch.undo()
        desk.inputs.set_catalog(inputs.listings, (replace(original, amount="2700.00"), *inputs.offers[1:]))
        return snapshot

    def amount(view):
        return next(row["offer"]["amount"] for row in view["candidates"] if row["portfolio_ref"] == MODEL)

    with monkeypatch.context() as patch:
        patch.setattr(desk.inputs, "read", reprice_after_read)
        first = post()
    assert first.status_code == 200 and first.headers["Idempotency-Replayed"] == "false"
    assert amount(first.json()) == original.amount
    assert sales(first.json()) == {MODEL: "unknown", other: "available"}
    latest = desk.staff()
    assert amount(latest) == "2700.00" and sales(latest) == {MODEL: "available", other: "available"}

    desk.inputs.set_catalog(inputs.listings, inputs.offers)
    desk.world.tick()
    saved = desk.saved()
    restored = post()
    assert restored.headers["Idempotency-Replayed"] == "true" and restored.json() == before
    assert desk.saved() == saved
