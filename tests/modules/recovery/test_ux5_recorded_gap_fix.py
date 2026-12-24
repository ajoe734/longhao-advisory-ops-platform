"""UC-21-D gap G6 from the bootstrapped platform and its HTTP routes.

Whoever contained an incident cannot verify its repair. All data and evidence are synthetic.
ux5-recorded-gap-fix.md records the choice of gap and the result before the fix.
"""
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.types import utc_now
from modules.recovery.security_incident import AGGREGATE, COMMAND, EVENT
from modules.recovery.security_incident_ports import Evidence, Receipt
from test_ux5_governance_composition import (
    CHECKER, INCIDENT, OWNER, REVIEWER, auth, incident_catalog, local_state, post, privacy_catalog,
    proposal_config, sources, vendor_catalog,
)

CONTAINER = REVIEWER
VERIFIER = "platform-admin"
OUTSIDER = "sales"
SAME_PERSON = "INCIDENT_INDEPENDENT_VERIFICATION_REQUIRED"


class Incident:
    """One incident. Every change is a POST and every result is read back with GET."""

    def __init__(self, sources, client, store):
        self.source, self.client, self.store = sources.incident, client, store
        self.uid = self.source.facts.incident_id
        self.path = f"{INCIDENT}/{self.uid}"
        self.version, self.approval = 0, None
        # The access port alone would let each of these people verify the repair.
        for who in (CONTAINER, VERIFIER, OWNER):
            sources.grant(who, self.uid, "view", "contain", "verify")
        sources.grant(CONTAINER, self.uid, "investigation", "preserve", "lookup")
        sources.grant(CHECKER, self.uid, "approve")

    def view(self):
        response = self.client.get(self.path, headers=auth(CONTAINER))
        assert response.status_code == 200, response.text
        assert response.json()["version"] == self.version
        return response.json()

    def history(self):
        response = self.client.get(self.path + "/investigation", headers=auth(CONTAINER))
        assert response.status_code == 200, response.text
        return response.json()["revisions"][-1]["history"]

    def written(self):
        return (self.store.aggregate(TENANT, AGGREGATE, self.uid), self.store.outbox(),
                dict(self.store._receipts), list(self.source.lookups))

    def send(self, who, action, *, version=None, key=None, **fields):
        return post(self.client, self.path, auth(who), {"action": action, **fields},
                    version=self.version if version is None else version, key=key or str(uuid4()))

    def act(self, who, action, **options):
        """One accepted command writes one version, one audit record and one event."""
        audits, events = self.store.audits(), self.store.outbox()
        response = self.send(who, action, **options)
        assert response.status_code == 200, response.text
        self.version += 1
        assert response.json()["version"] == self.version
        assert response.headers["idempotency-replayed"] == "false"
        *before, audit = self.store.audits()
        assert before == list(audits)
        assert (audit.outcome, audit.action, audit.actor_id) == ("success", COMMAND, PERSONAS_BY_KEY[who].id)
        *before, event = self.store.outbox()
        assert before == list(events)
        assert (event.event_type, event.aggregate_version, event.payload) == (EVENT, self.version, {"action": action})
        assert audit.correlation_id == event.correlation_id == UUID(response.headers["x-correlation-id"])
        return response

    def refuse(self, who, action, status, code, **options):
        """A refused command writes nothing, except one denial when it is an authority decision."""
        before, audits = self.written(), self.store.audits()
        response = self.send(who, action, **options)
        assert (response.status_code, response.json().get("code")) == (status, code), response.text
        assert self.written() == before
        added = self.store.audits()[len(audits):]
        assert [(row.outcome, row.actor_id) for row in added] == (
            [("denied", PERSONAS_BY_KEY[who].id)] if status == 403 else [])

    def attest(self, who, action, outcome):
        """Valid evidence for this exact person, action and version."""
        proof = Evidence(TENANT, self.uid, action, self.version, self.source.facts.digest,
                         PERSONAS_BY_KEY[who].id, uuid4(), utc_now(), outcome, synthetic=True, verified=True,
                         approval_id=self.approval if action == "verify" else None)
        self.source.proofs[action, self.version] = proof
        return proof.evidence_id

    def approve(self, container=CONTAINER):
        digest = self.source.facts.digest
        self.act(CONTAINER, "assess", digest=digest)
        for who, action, outcome in ((container, "contain", "contained"), (CONTAINER, "preserve", "preserved")):
            self.attest(who, action, outcome)
            self.act(who, action)
        self.approval = self.attest(CHECKER, "approve", "approved")
        self.act(CHECKER, "approve", digest=digest)

    def deliver(self):
        notice, = self.source.facts.notices
        self.source.receipts[notice.operation_id] = Receipt(
            TENANT, self.uid, self.approval, self.source.facts.digest, notice.operation_id, notice.audience_id,
            notice.content_sha256, utc_now(), "delivered", uuid4(), synthetic=True, verified=True,
        )
        self.act(CONTAINER, "lookup", operation_id=str(notice.operation_id))


@pytest.fixture
def incident(sources, proposal_config):
    runtime = sources.bootstrap(proposal_config)
    with TestClient(create_app(runtime)) as client:
        yield Incident(sources, client, runtime.store)


@pytest.mark.parametrize("outcome", ["passed", "failed"])
def test_the_person_who_contained_an_incident_cannot_verify_its_repair(incident, outcome):
    incident.approve()
    incident.deliver()
    incident.attest(CONTAINER, "verify", outcome)
    incident.refuse(CONTAINER, "verify", 403, SAME_PERSON)
    view = incident.view()
    assert (view["repair"], view["notification"], view["complete"]) == ("unverified", "delivered", False)

    incident.attest(VERIFIER, "verify", "passed")
    incident.act(VERIFIER, "verify")
    view = incident.view()
    assert (view["repair"], view["notification"], view["complete"]) == ("passed", "delivered", True)
    recorded = [(row["action"], row["actor_id"]) for row in incident.history()]
    assert recorded[1] == ("contain", str(PERSONAS_BY_KEY[CONTAINER].id))
    assert recorded[-1] == ("verify", str(PERSONAS_BY_KEY[VERIFIER].id))
    assert len(incident.source.lookups) == 1


def test_a_new_scope_does_not_release_anyone_who_contained_the_incident(incident):
    incident.approve()
    notice, = incident.source.facts.notices
    incident.source.facts = replace(incident.source.facts, revision=2, groups=("fixture-group", "vendor-log-group"),
                                    notices=(replace(notice, operation_id=uuid4()),))
    incident.approve(container=VERIFIER)
    for who in (CONTAINER, VERIFIER):
        incident.attest(who, "verify", "passed")
        incident.refuse(who, "verify", 403, SAME_PERSON)
    assert incident.view()["repair"] == "unverified"
    incident.attest(OWNER, "verify", "passed")
    incident.act(OWNER, "verify")
    assert incident.view()["repair"] == "passed"


def test_verification_needs_authority_the_current_version_and_runs_once(incident):
    incident.approve()
    incident.attest(OUTSIDER, "verify", "passed")
    incident.refuse(OUTSIDER, "verify", 403, "INCIDENT_ACCESS_DENIED")

    held, key = incident.version, "repair-verification"
    incident.attest(CONTAINER, "verify", "passed")
    for _ in range(2):  # A refusal leaves no receipt that a retry could replay.
        incident.refuse(CONTAINER, "verify", 403, SAME_PERSON, key=key)
    incident.attest(VERIFIER, "verify", "passed")
    first = incident.act(VERIFIER, "verify", key=key)

    before, audits = incident.written(), incident.store.audits()
    retry = incident.send(VERIFIER, "verify", version=held, key=key)
    assert retry.status_code == 200 and retry.json() == first.json()
    assert retry.headers["idempotency-replayed"] == "true"
    assert incident.written() == before and incident.store.audits() == audits
    # The same key never lends one person's receipt to another.
    incident.refuse(CONTAINER, "verify", 412, "STALE_AGGREGATE_VERSION", version=held, key=key)
    incident.refuse(VERIFIER, "verify", 412, "STALE_AGGREGATE_VERSION", version=held)
    assert [row["action"] for row in incident.history()].count("verify") == 1
