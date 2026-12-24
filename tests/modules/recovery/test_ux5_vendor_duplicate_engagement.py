"""UC-21-F gap G10 from the platform's HTTP routes: one open case per vendor and service.

All data and providers are synthetic. ux5-vendor-duplicate-engagement.md records why this gap
was chosen and the result before the fix. The PostgreSQL cases are in
test_ux5_governance_persistence.py.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.types import utc_now
from modules.recovery.vendor import AGGREGATE, COMMAND
from modules.recovery.vendor_ports import ExitReceipt
from test_ux5_governance_composition import (
    CHECKER, CONTRACT, VENDOR, auth, incident_catalog, local_state, post, privacy_catalog, proposal_config,
    sources, vendor_catalog,
)
from test_ux5_vendor_governance import Synthetic

ENGAGED = "VENDOR_SERVICE_ALREADY_ENGAGED"
OUTSIDER = "sales"


class Engagement:
    """One case number on the shared platform. Changes are POSTs and results are read back with GET."""

    def __init__(self, desk, **changes):
        self.desk, self.uid = desk, uuid4()
        self.path = f"{VENDOR}/{self.uid}"
        original = Synthetic()
        original.source = replace(original.source, **{"tenant_id": TENANT, "engagement_id": self.uid, **changes})
        original.evaluate()
        self.original = desk.originals[self.uid] = original
        desk.sources.grant(CONTRACT, self.uid, "view", "submit", "begin_exit", "check_exit")
        desk.sources.grant(CHECKER, self.uid, "view", "approve")

    @property
    def scope(self):
        return self.original.source

    def read(self, who=CONTRACT):
        response = self.desk.client.get(self.path, headers=auth(who))
        assert response.status_code == 200, response.text
        return response.json()

    def send(self, who, action, *, key=None, **fields):
        if action == "submit":
            fields.setdefault("scope_digest", self.scope.digest)
        row = self.desk.store.aggregate(TENANT, AGGREGATE, self.uid)
        return post(self.desk.client, self.path, auth(who), {"action": action, **fields},
                    version=row.version if row else 0, key=key or str(uuid4()))

    def act(self, who, action, **fields):
        """One accepted command writes one version, one audit record and one event."""
        before = self.desk.written()
        response = self.send(who, action, **fields)
        assert response.status_code == 200, response.text
        assert [now - then for now, then in zip(self.desk.written(), before)] == [1, 1, 1, 0]
        return self.read()

    def submit(self):
        return self.act(CONTRACT, "submit")

    def approve(self):
        return self.act(CHECKER, "approve", **self.read()["target"])

    def refuse(self, who, status, code):
        """A refused first submission writes nothing, except one denial for an authority decision."""
        before = self.desk.written()
        response = self.send(who, "submit")
        assert (response.status_code, response.json().get("code")) == (status, code), response.text
        assert [now - then for now, then in zip(self.desk.written(), before)] == [0, 0, 0, int(status == 403)]
        assert self.desk.store.aggregate(TENANT, AGGREGATE, self.uid) is None
        return response.json()

    def exit(self):
        view = self.act(CONTRACT, "begin_exit")
        for item in view["remaining"]:
            operation = UUID(item["operation_id"])
            self.original.receipts[operation] = ExitReceipt(
                TENANT, self.uid, operation, item["digest"], item["kind"], item["item"],
                "revoked" if item["kind"] == "access" else "deleted", uuid4(), utc_now())
        return self.act(CONTRACT, "check_exit")


class Desk:
    def __init__(self, client, store, sources):
        self.client, self.store, self.sources, self.originals = client, store, sources, {}

    def scope(self, tenant_id, uid):
        return self.originals[uid].source if uid in self.originals else None

    def assessment(self, tenant_id, uid, digest):
        return self.originals[uid].terms

    def lookup(self, tenant_id, uid, operation_id):
        return self.originals[uid].lookup(tenant_id, uid, operation_id)

    def written(self):
        audits = [row.outcome for row in self.store.audits()]
        return len(self.store._receipts), audits.count("success"), len(self.store.outbox()), audits.count("denied")

    def open(self, **changes):
        return Engagement(self, **changes)

    def duplicate(self, first, **changes):
        """The same vendor and service under another case number."""
        return self.open(**{"vendor_id": first.scope.vendor_id, "service_id": first.scope.service_id, **changes})


@pytest.fixture
def desk(sources, proposal_config):
    desk = Desk(None, None, sources)
    runtime = sources.bootstrap(proposal_config, vendor_scopes=desk, vendor_assessments=desk, vendor_receipts=desk)
    desk.store = runtime.store
    with TestClient(create_app(runtime)) as desk.client:
        yield desk
    assert not any(original.external_actions for original in desk.originals.values())


@pytest.mark.parametrize("stage", ["pending", "review", "approved", "exiting"])
def test_an_open_case_blocks_a_second_one_for_the_same_service(desk, stage):
    first = desk.open()
    if stage == "pending":
        first.original.evaluate(exit=None)
    first.submit()
    if stage in ("approved", "exiting"):
        first.approve()
    if stage == "exiting":
        first.act(CONTRACT, "begin_exit")
    before = first.read()
    assert before["status"] == stage

    # Another purpose, scope or contract is a change to the first case, not a second purchase.
    for second in (desk.duplicate(first), desk.duplicate(
            first, purpose="another_team", data_classes=("demo_contacts",), contract_version_id=uuid4(), cost="1.00")):
        second.refuse(CONTRACT, 409, ENGAGED)
        view = second.read()
        assert (view["status"], view["version"], view["allowed_actions"]) == ("new", 0, [])
        second.refuse(OUTSIDER, 403, "VENDOR_ACCESS_DENIED")
    assert first.read() == before


def test_the_original_case_is_named_only_to_someone_who_may_view_it(desk):
    first = desk.open()
    first.submit()
    second = desk.duplicate(first)
    assert str(first.uid) in second.refuse(CONTRACT, 409, ENGAGED)["detail"]
    desk.sources.grants.discard((PERSONAS_BY_KEY[CONTRACT].principal(), first.uid, "view"))
    problem = second.refuse(CONTRACT, 409, ENGAGED)
    assert problem["detail"] and str(first.uid) not in str(problem)


def test_the_original_case_still_takes_a_wider_scope_and_its_own_replay(desk):
    first, key = desk.open(), str(uuid4())
    body = {"action": "submit", "scope_digest": first.scope.digest}
    accepted = post(desk.client, first.path, auth(CONTRACT), body, key=key)
    first.approve()
    desk.duplicate(first).refuse(CONTRACT, 409, ENGAGED)

    before = desk.written()
    replay = post(desk.client, first.path, auth(CONTRACT), body, key=key)
    assert replay.headers["idempotency-replayed"] == "true" and replay.json() == accepted.json()
    assert desk.written() == before

    first.original.source = replace(first.scope, version=2, data_classes=("demo_contacts", "demo_metrics"))
    first.original.evaluate()
    assert first.submit()["status"] == "review"
    assert first.approve()["status"] == "approved"


@pytest.mark.parametrize("change", ["vendor_id", "service_id"])
def test_another_vendor_or_service_is_a_separate_case(desk, change):
    first = desk.open()
    first.submit()
    second = desk.duplicate(first, **{change: uuid4()})
    assert second.read()["allowed_actions"] == ["submit"]
    second.submit()
    assert second.approve()["status"] == "approved"


def test_a_proven_exit_leaves_the_old_case_closed_and_allows_a_new_one(desk):
    first = desk.open()
    first.submit()
    first.approve()
    closed = first.exit()
    assert closed["status"] == "exited"
    second = desk.duplicate(first)
    assert second.submit()["status"] == "review"
    desk.duplicate(first).refuse(CONTRACT, 409, ENGAGED)
    assert first.read() == closed


def test_only_one_of_two_simultaneous_cases_is_created(desk):
    first = desk.open()
    cases, start = (first, desk.duplicate(first)), Barrier(2, timeout=10)

    def submit(case):
        body = {"action": "submit", "scope_digest": case.scope.digest}
        start.wait()
        return post(desk.client, case.path, auth(CONTRACT), body, key=str(uuid4()))

    with ThreadPoolExecutor(2) as pool:
        seen = list(pool.map(submit, cases))
    assert sorted((row.status_code, row.json().get("code")) for row in seen) == [(200, None), (409, ENGAGED)]
    assert desk.written() == (1, 1, 1, 0)
    assert [row.action for row in desk.store.audits()] == [COMMAND]
