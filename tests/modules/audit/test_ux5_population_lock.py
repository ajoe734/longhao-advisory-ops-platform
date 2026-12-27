"""UC-20-A through the registered commands. Only the M14 reader is synthetic."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from qa.test_ux_v4_audit import PLAN_DETAILS

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import Command, PlatformError
from modules.audit.evidence import M14AuditEvidence
from modules.audit.population import select
from modules.audit.service import APPROVE, CREATE, PLAN, SAMPLE, SEAL, AuditService, digest
from modules.finance_control.service import ServiceResponse

LEAD = PERSONAS_BY_KEY["internal-auditor"].principal()
REVIEWER = PERSONAS_BY_KEY["audit-reviewer"].principal()
PLAN_ID = UUID(int=700)
TENANT = str(LEAD.tenant_id)
SCOPE = {"aggregate_type": "payment", "aggregate_id": str(UUID(int=501))}
OTHER = {"aggregate_type": "refund", "aggregate_id": str(UUID(int=502))}
PERIOD = {"period_start": "2025-01-01", "period_end": "2025-02-01", "scopes": [SCOPE, OTHER]}
POLICY = {"method": "sha256-rank-v1", "size": 2, "seed": "synthetic-risk-1"}


def event(number, outcome="success", **changes):
    return {
        "id": str(UUID(int=number)), **SCOPE, "action": "m14.synthetic",
        "occurred_at": "2025-01-01T00:00:00Z", "outcome": outcome, "classification": "internal",
        "actor_id": str(UUID(int=40)), "correlation_id": str(UUID(int=41)),
        "evidence_asset_ids": [], "before_sha256": None, "after_sha256": "a" * 64, **changes,
    }


ORIGINALS = [event(1), event(3, "failed", **OTHER), event(6, "denied")]
MANIFEST = [
    {"id": row["id"], "version": 1, "outcome": row["outcome"], "source_sha256": digest(row)}
    for row in ORIGINALS
]


class Source:
    """The provider's declared ledger is independent of page failures/omissions."""

    def __init__(self):
        self.purpose = "internal_audit"
        visible = deepcopy(ORIGINALS)
        self.rows = [
            visible[0], event(2, classification="aml_restricted", aggregate_id=str(UUID(int=503))), visible[1],
            event(4, occurred_at=PERIOD["period_end"] + "T00:00:00Z"),
            event(5, aggregate_type="invoice"), visible[2],
        ]
        self.calls = []
        self.fault = None
        self.page_size = 2
        self.proof = {
            "source_version": "ledger-7", "tenant_id": TENANT, "scope_sha256": digest(PERIOD),
            "complete": True, "count": 3, "manifest_sha256": digest(MANIFEST),
            "outcomes": ["denied", "failed", "success"],
        }

    def fresh_event(self):
        from modules.audit.evidence import wire_time
        from longhao_platform.types import utc_now
        row = event(100 + len(self.rows), occurred_at=wire_time(utc_now()))
        self.rows.append(row)
        return row["id"]

    def audit_population_manifest(self, context, *, scope, as_of, correlation_id):
        assert scope == PERIOD and context.tenant_id == TENANT and context.purpose == self.purpose
        return {"as_of": as_of.isoformat().replace("+00:00", "Z"), **self.proof}

    def list_audit_events(self, context, *, cursor, limit, as_of, correlation_id):
        assert context.tenant_id == TENANT and context.purpose == self.purpose
        self.calls.append((cursor, limit, as_of, correlation_id))
        rows = [
            {"tenant_id": TENANT, "version": 1, "allowed_actions": [], "actor_type": "staff",
             "created_at": row["occurred_at"], "updated_at": row["occurred_at"], **row}
            for row in self.rows if not cursor or row["id"] > cursor
        ]
        page = rows[:min(self.page_size, limit)]
        next_cursor = page[-1]["id"] if len(rows) > len(page) else None
        # Bound even a broken reader's retry loop during the pre-fix probe.
        if limit > 1 and cursor and len(self.calls) <= 10:
            if self.fault == "offline":
                raise TimeoutError("synthetic interruption")
            if self.fault == "repeat":
                next_cursor = cursor
            if self.fault == "cycle" and cursor == event(4)["id"]:
                next_cursor = event(2)["id"]
            if self.fault == "duplicate":
                page.insert(0, dict(page[0]))
        return ServiceResponse(data={
            "items": page, "next_cursor": next_cursor, "total_estimate": len(rows),
            "as_of": as_of.isoformat().replace("+00:00", "Z"),
        })


class Plan:
    def __init__(self, policy=POLICY):
        self.runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
        self.source = Source()
        world = SimpleNamespace(service=lambda *args: self.source)
        self.service = AuditService(self.runtime, M14AuditEvidence(world), sampling_policy=deepcopy(policy))
        self.execute(CREATE, 0, {
            **PERIOD, "title": "合成稽核", "kind": "project", "objective": "檢查結果",
            **PLAN_DETAILS, "reviewer_id": str(REVIEWER.actor_id),
        })
        self.execute(APPROVE, 1, {"note": "合成核定"}, REVIEWER)

    def execute(self, name, version, payload, actor=LEAD, key=None):
        return self.runtime.commands.execute(
            Command(f"m14.{name}", PLAN, PLAN_ID, version, key or str(uuid4()), payload), actor,
        )

    def state(self):
        return self.runtime.store.aggregate(LEAD.tenant_id, PLAN, PLAN_ID).state

    def effects(self):
        store = self.runtime.store
        return self.state(), store.outbox(), store.audits(), len(store._receipts)

    def sample(self, source_id, version=2, **options):
        return self.execute(SAMPLE, version, {
            "source_event_id": source_id, "selection_reason": "合成選樣", "collection_minutes": 5,
        }, **options)

    def seal(self, version=4, **options):
        return self.execute(SEAL, version, {"note": "合成鎖樣"}, **options)


def selected(policy=POLICY):
    # Known vector is also checked against fixed UUIDs below.
    return sorted([row["id"] for row in ORIGINALS], key=lambda source_id: digest({
        "manifest_sha256": digest(MANIFEST), "seed": policy["seed"], "id": source_id,
    }))[:policy["size"]]


def test_capture_checks_all_pages_and_binds_the_full_population():
    plan = Plan()
    first = plan.service.list_sources(LEAD, PLAN_ID, None, 2, "synthetic")
    last = plan.service.list_sources(LEAD, PLAN_ID, first["next_cursor"], 2, "synthetic")
    assert [row["outcome"] for row in first["items"] + last["items"]] == ["success", "failed", "denied"]
    plan.source.calls.clear()
    plan.sample(selected()[0])
    assert [call[0] for call in plan.source.calls] == [None, event(2)["id"], event(4)["id"]]
    assert plan.state()["population"]["manifest"] == MANIFEST


@pytest.mark.parametrize("fault", ["offline", "duplicate", "repeat", "cycle"])
def test_bad_continuation_blocks_capture_without_mutation(fault):
    plan = Plan()
    plan.source.fault = fault
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_(EVIDENCE_UNAVAILABLE|POPULATION_INVALID_PAGE)"):
        plan.sample(selected()[0])
    assert plan.effects() == before
    assert len(plan.source.calls) <= 3


@pytest.mark.parametrize("stage", ["list", "sample", "seal"])
@pytest.mark.parametrize("status", [403, 503])
def test_failed_page_with_intact_body_is_never_evidence(monkeypatch, stage, status):
    plan = Plan()
    if stage == "seal":
        for version, source_id in enumerate(selected(), 2):
            plan.sample(source_id, version)
    provider = plan.source.list_audit_events

    def failed_page(*args, **kwargs):
        result = provider(*args, **kwargs)
        # Simulate an unsuccessful read carrying the previous, valid page body.
        return replace(result, status=status) if kwargs["cursor"] else result

    monkeypatch.setattr(plan.source, "list_audit_events", failed_page)
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_EVIDENCE_UNAVAILABLE") as exc:
        if stage == "list":
            plan.service.list_sources(LEAD, PLAN_ID, None, 20, "synthetic")
        elif stage == "sample":
            plan.sample(selected()[0])
        else:
            plan.seal()
    assert exc.value.status == status and exc.value.retryable == (status == 503)
    assert plan.effects() == before


@pytest.mark.parametrize("fault", ["duplicate", "repeat", "cycle"])
def test_visible_page_rejects_broken_continuation(fault):
    plan = Plan()
    plan.source.fault = fault
    with pytest.raises(PlatformError, match="AUDIT_POPULATION_INVALID_PAGE"):
        plan.service.list_sources(LEAD, PLAN_ID, None, 20, "synthetic")
    assert len(plan.source.calls) <= 3


def test_nonempty_sample_is_not_a_lock():
    plan = Plan()
    plan.sample(selected()[0])
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_SELECTION_INCOMPLETE"):
        plan.seal(3)
    assert plan.effects() == before
    assert SEAL not in plan.service.read_plan(LEAD, PLAN_ID)["allowed_actions"]


@pytest.mark.parametrize("fault", ["selected", "unselected", "proof", "revision", "offline"])
def test_seal_rechecks_population_and_keeps_originals(fault):
    plan = Plan()
    for version, source_id in enumerate(selected(), 2):
        plan.sample(source_id, version)
    before = plan.effects()
    if fault in {"selected", "unselected"}:
        row = next(row for row in plan.source.rows if row in ORIGINALS and (row["id"] in selected()) == (fault == "selected"))
        row["after_sha256"] = "b" * 64
    elif fault == "revision":
        plan.source.proof["source_version"] = "ledger-8"
    elif fault == "proof":
        plan.source.proof["complete"] = False
    else:
        plan.source.fault = fault
    with pytest.raises(PlatformError, match="AUDIT_(POPULATION_UNVERIFIED|POPULATION_CHANGED|EVIDENCE_UNAVAILABLE)"):
        plan.seal()
    assert plan.effects() == before


def test_reproducible_lock_preserves_originals_and_one_atomic_receipt():
    plan = Plan()
    plan.service.sampling_policy["size"] = 1  # a later configuration cannot edit an approved plan
    assert selected() == [event(1)["id"], event(6)["id"]]
    sample_key = "select-retry"
    first = plan.sample(selected()[1], key=sample_key)
    after_first = plan.effects()
    calls = len(plan.source.calls)
    retry = plan.sample(selected()[1], key=sample_key)
    assert retry.replayed and retry.response == first.response and retry.event_ids == first.event_ids
    with pytest.raises(PlatformError, match="IDEMPOTENCY_PAYLOAD_CONFLICT"):
        plan.sample(selected()[0], key=sample_key)
    with pytest.raises(PlatformError, match="STALE_AGGREGATE_VERSION"):
        plan.sample(selected()[0], 2)
    assert plan.effects() == after_first and len(plan.source.calls) == calls

    plan.source.page_size = 1
    plan.sample(selected()[0], 3)
    assert SEAL in plan.service.read_plan(LEAD, PLAN_ID)["allowed_actions"]
    assert SAMPLE not in plan.service.read_plan(LEAD, PLAN_ID)["allowed_actions"]
    assert SEAL not in plan.service.read_plan(REVIEWER, PLAN_ID)["allowed_actions"]
    plan.source.page_size = 200
    before, events, audits, receipts = plan.effects()
    result = plan.seal(key="seal-retry")
    state, new_events, new_audits, new_receipts = plan.effects()
    assert state["state"] == "evidence_ready" and state["version"] == 5 and state["policy_status"] == "TBD"
    assert state["samples"] == before["samples"] and state["population"] == before["population"]
    population = state["population"]
    assert population["scope"] == PERIOD and population["scope_sha256"] == digest(PERIOD)
    assert population["tenant_id"] == TENANT and population["source_version"] == "ledger-7"
    assert population["as_of"] == state["approval"]["at"]
    assert all(call[2] == datetime.fromisoformat(state["approval"]["at"]) for call in plan.source.calls)
    assert population["manifest"] == MANIFEST and population["count"] == 3
    assert population["manifest_sha256"] == "11bfe192f4250f55afb0adac0129452ccad4879d5cb18be989df0943c0b5ecd5"
    assert population["outcome_counts"] == {"success": 1, "failed": 1, "denied": 1}
    assert state["sample_lock"] == {
        "selection_version": 3, "lock_version": 5, "population_sha256": digest(population),
        "source_ids": selected(), "policy": POLICY,
    }
    assert select(population, state["sample_lock"]["policy"]) == selected()
    assert result.response == plan.service.read_plan(LEAD, PLAN_ID)
    assert not {"sampling", "sampling_policy", "sample_lock", "population"}.intersection(result.response)
    assert all("snapshot" not in sample for sample in result.response["samples"])
    pack = dict(state["evidence_pack"])
    pack_sha = pack.pop("sha256")
    assert pack_sha == digest({
        "pack": pack, "sample_lock": state["sample_lock"],
        "sources": [row["source_sha256"] for row in state["samples"]],
    })
    assert len(new_events) - len(events) == len(new_audits) - len(audits) == new_receipts - receipts == 1
    assert new_events[-1].payload == {"audit_plan_id": str(PLAN_ID), "action": "seal", "focus_id": None}
    assert new_audits[-1].action == f"m14.{SEAL}" and new_audits[-1].outcome == "success"

    original_rows = plan.source.rows
    plan.source.rows = []
    locked = plan.effects()
    calls = len(plan.source.calls)
    replay = plan.seal(key="seal-retry")
    assert replay.replayed and replay.response == result.response and replay.event_ids == result.event_ids
    with pytest.raises(PlatformError, match="STALE_AGGREGATE_VERSION"):
        plan.seal()
    with pytest.raises(PlatformError, match="AUDIT_STATE_CONFLICT"):
        plan.sample(event(3)["id"], 5)
    assert plan.effects() == locked and len(plan.source.calls) == calls

    # Each fresh read must recheck access, even after a successful seal replay.
    for sample in state["samples"]:
        with pytest.raises(PlatformError, match="AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE") as exc:
            plan.service.read_evidence(REVIEWER, PLAN_ID, UUID(sample["id"]))
        assert exc.value.status == 404
    assert len(plan.source.calls) == calls + len(state["samples"])
    assert plan.effects() == locked

    plan.source.rows = original_rows
    calls = len(plan.source.calls)
    for sample in state["samples"]:
        read = plan.service.read_evidence(REVIEWER, PLAN_ID, UUID(sample["id"]))
        assert read == {**sample["snapshot"], "captured_at": sample["captured_at"], "source_sha256": sample["source_sha256"]}
    assert len(plan.source.calls) == calls + len(state["samples"])
    assert plan.effects() == locked


def test_second_draft_policy_and_retry_after_interruption():
    plan = Plan(dict(POLICY, seed="synthetic-risk-2", size=1))
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_SOURCE_NOT_SELECTED"):
        plan.sample(event(1)["id"])
    assert plan.effects() == before
    plan.sample(event(3)["id"])
    plan.source.fault = "offline"
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_EVIDENCE_UNAVAILABLE"):
        plan.seal(3, key="seal-after-outage")
    assert plan.effects() == before
    plan.source.fault = None
    assert not plan.seal(3, key="seal-after-outage").replayed
    assert plan.state()["sample_lock"]["source_ids"] == [event(3)["id"]]


@pytest.mark.parametrize("change", [
    {"tenant_id": str(UUID(int=99))}, {"scope_sha256": "a" * 64}, {"as_of": "2025-01-01T00:00:00Z"},
    {"count": 2}, {"count": 3.0}, {"complete": 1}, {"complete": False}, {"source_version": ""},
    {"outcomes": ["success"]}, {"manifest_sha256": "b" * 64}, {"gaps": ["missing"]},
])
def test_matching_rows_alone_do_not_attest_coverage(change):
    plan = Plan()
    plan.source.proof.update(change)
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_POPULATION_UNVERIFIED"):
        plan.sample(selected()[0])
    assert plan.effects() == before


@pytest.mark.parametrize("policy", [None, dict(POLICY, size=True), dict(POLICY, size=0), dict(POLICY, size=501),
                                    dict(POLICY, method="unknown"), dict(POLICY, seed=" ")])
def test_no_implicit_sampling_standard(policy):
    plan = Plan(policy)
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_SAMPLING_POLICY_REQUIRED"):
        plan.sample(selected()[0])
    with pytest.raises(PlatformError, match="AUDIT_SAMPLING_POLICY_REQUIRED"):
        plan.execute("record_audit_population_gap", 2, {"note": "政策待定"})
    assert plan.effects() == before


def test_refuse_insufficient_population_without_clipping_to_available_count():
    plan = Plan(dict(POLICY, size=4))
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_POPULATION_INSUFFICIENT"):
        plan.sample(selected()[0])
    assert plan.effects() == before


@pytest.mark.parametrize("gap", ["outcome", "scope"])
def test_inadequate_coverage_even_when_provider_confirms_the_manifest(gap):
    plan = Plan()
    if gap == "outcome":
        rows = [event(1), event(3, **OTHER)]
    else:
        rows = [event(1), event(3, "failed")]
    plan.source.rows = rows
    manifest = [{"id": r["id"], "version": 1, "outcome": r["outcome"], "source_sha256": digest(r)} for r in rows]
    plan.source.proof.update(count=2, manifest_sha256=digest(manifest))
    before = plan.effects()
    with pytest.raises(PlatformError, match=f"AUDIT_POPULATION_{gap.upper()}_GAP"):
        plan.sample(selected()[0])
    assert plan.effects() == before
    plan.execute("record_audit_population_gap", 2, {"note": "來源核對"})
    assert plan.state()["population_gaps"][0]["missing_scopes"] == ([OTHER] if gap == "scope" else [])


def test_unattested_source_cannot_promote_an_original_to_a_lock():
    plan = Plan()
    plan.source.audit_population_manifest = None
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_POPULATION_UNVERIFIED"):
        plan.sample(selected()[0])
    assert plan.effects() == before

    legacy = Plan(None)
    legacy.source.audit_population_manifest = None
    legacy.sample(selected()[0])
    original = legacy.state()["samples"][0]
    before = legacy.effects()
    assert SEAL not in legacy.service.read_plan(LEAD, PLAN_ID)["allowed_actions"]
    with pytest.raises(PlatformError, match="AUDIT_POPULATION_UNVERIFIED"):
        legacy.seal(3)
    assert legacy.service.read_evidence(REVIEWER, PLAN_ID, UUID(original["id"]))["id"] == selected()[0]
    assert legacy.effects() == before


@pytest.mark.parametrize("change", ["version", "late_row", "lost_row", "replaced_row"])
def test_declared_ledger_revision_cannot_replace_first_selection(change):
    plan = Plan()
    plan.sample(selected()[0])
    before = plan.effects()
    rows = deepcopy(ORIGINALS)
    if change == "late_row":
        rows.append(event(7))
    if change == "lost_row":
        rows.pop(1)
    if change == "replaced_row":
        rows[1]["evidence_asset_ids"] = [str(UUID(int=11))]
    plan.source.rows = rows
    manifest = [{"id": r["id"], "version": 1, "outcome": r["outcome"], "source_sha256": digest(r)} for r in rows]
    plan.source.proof.update(source_version="ledger-8", count=len(rows), manifest_sha256=digest(manifest))
    with pytest.raises(PlatformError, match="AUDIT_POPULATION_(CHANGED|SCOPE_GAP)"):
        plan.sample(selected()[1], 3)
    assert plan.effects() == before


@pytest.mark.parametrize(("actor", "error"), [
    (REVIEWER, "AUDIT_LEAD_REQUIRED"),
    (replace(LEAD, actor_id=uuid4()), "AUDIT_PLAN_NOT_FOUND"),
    (replace(LEAD, tenant_id=uuid4()), "STALE_AGGREGATE_VERSION"),
    (replace(LEAD, actor_type="service"), "AUDIT_PLAN_NOT_FOUND"),
    (replace(LEAD, enabled=False), "ACTOR_DISABLED"),
    (PERSONAS_BY_KEY["audit-finance-owner"].principal(), "AUTHORIZATION_DENIED"),
])
def test_only_assigned_human_lead_may_sample_or_lock(actor, error):
    plan = Plan()
    for version, source_id in enumerate(selected(), 2):
        plan.sample(source_id, version)
    state, events, audits, receipts = plan.effects()
    calls = len(plan.source.calls)
    with pytest.raises(PlatformError, match=error):
        plan.sample(event(3)["id"], 4, actor=actor)
    with pytest.raises(PlatformError, match=error):
        plan.seal(actor=actor)
    after, new_events, new_audits, new_receipts = plan.effects()
    assert (after, new_events, new_receipts) == (state, events, receipts)
    assert all(row.outcome == "denied" for row in new_audits[len(audits):])
    assert len(plan.source.calls) == calls


@pytest.mark.parametrize("row", [
    event(7, classification="aml_restricted"), event(7, action="restricted"), event(7, aggregate_type="refund"),
    event(7, aggregate_id=str(UUID(int=999))), event(7, occurred_at="2024-12-31T23:59:59Z"),
    event(7, occurred_at="2025-02-01T00:00:00Z"),
])
def test_hidden_original_is_neither_selectable_nor_counted(row):
    plan = Plan()
    plan.source.rows.append(row)
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE"):
        plan.sample(row["id"])
    assert plan.effects() == before
    if row["classification"] == "aml_restricted":
        with pytest.raises(PlatformError, match="AUDIT_RESTRICTED_ACCESS_REQUIRED"):
            plan.sample(selected()[0])
        assert plan.effects() == before
    else:
        plan.sample(selected()[0])
        assert plan.state()["population"]["manifest"] == MANIFEST


@pytest.mark.parametrize("fault", [
    "as_of", "future", "wrong_cursor", "empty_continuation", "duplicate_across_pages", "missing_original",
    "malformed_hash", "truncated", "manifest_offline",
])
def test_inconsistent_provider_fails_closed(monkeypatch, fault):
    plan = Plan()
    provider = plan.source.list_audit_events

    def broken_page(*args, **kwargs):
        result = provider(*args, **kwargs)
        page = result.data
        if kwargs["cursor"] is None:
            if fault == "as_of":
                page["as_of"] = "2025-02-01T00:00:00Z"
            if fault == "future":
                page["items"][0]["occurred_at"] = "2099-01-01T00:00:00Z"
            if fault == "wrong_cursor":
                page["next_cursor"] = event(5)["id"]
            if fault == "empty_continuation":
                page["items"] = []
            if fault == "missing_original":
                del page["items"][0]["evidence_asset_ids"]
            if fault == "malformed_hash":
                page["items"][0]["after_sha256"] = "not-a-digest"
            if fault == "truncated":
                page["next_cursor"] = None
        elif fault == "duplicate_across_pages":
            page["items"][0]["id"] = kwargs["cursor"]
        return result

    def unavailable(*args, **kwargs):
        raise TimeoutError("synthetic")

    monkeypatch.setattr(plan.source, "list_audit_events", broken_page)
    if fault == "manifest_offline":
        monkeypatch.setattr(plan.source, "audit_population_manifest", unavailable)
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_(POPULATION_INVALID_PAGE|POPULATION_UNVERIFIED|EVIDENCE_UNAVAILABLE)"):
        plan.sample(selected()[0])
    assert plan.effects() == before


def test_cross_tenant_row_is_excluded_and_client_cannot_supply_lock_metadata():
    plan = Plan()
    foreign = event(7, tenant_id=str(UUID(int=99)))
    plan.source.rows.append(foreign)
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE"):
        plan.sample(foreign["id"])
    assert plan.effects() == before
    for version, source_id in enumerate(selected(), 2):
        plan.sample(source_id, version)
    assert plan.state()["population"]["manifest"] == MANIFEST
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_INVALID_REQUEST"):
        plan.execute(SEAL, 4, {"note": "合成", "sample_ids": [], "lock_version": 99})
    with pytest.raises(PlatformError, match="AUDIT_PLAN_EXISTS"):
        plan.execute(CREATE, 4, {})
    assert plan.effects() == before


@pytest.mark.parametrize("changes", [
    {"scopes": [{**SCOPE, "aggregate_type": "security"}]},
    {"scopes": [SCOPE, SCOPE]},
    {"period_start": "2024-02-30"},
])
def test_command_rejects_invalid_plan_scope_before_approval(changes):
    plan = Plan()
    body = {
        **PERIOD, "title": "合成稽核", "kind": "project", "objective": "核對範圍",
        "reviewer_id": str(REVIEWER.actor_id), **changes,
    }
    plan_id = uuid4()
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_INVALID_REQUEST"):
        plan.runtime.commands.execute(Command(f"m14.{CREATE}", PLAN, plan_id, 0, str(uuid4()), body), LEAD)
    assert plan.runtime.store.aggregate(LEAD.tenant_id, PLAN, plan_id) is None
    assert plan.effects() == before


@pytest.mark.parametrize("changes", [
    {"collection_minutes": -1}, {"collection_minutes": True}, {"collection_minutes": 1441},
    {"selection_reason": " "}, {"source_event_id": "invalid"},
])
def test_command_rejects_invalid_selection_inputs_before_source_read(changes):
    plan = Plan()
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_INVALID_REQUEST"):
        plan.execute(SAMPLE, 2, {
            "source_event_id": selected()[0], "selection_reason": "合成選樣", "collection_minutes": 5, **changes,
        })
    assert plan.effects() == before and plan.source.calls == []


def test_command_rejects_blank_lock_reason_before_source_read():
    plan = Plan()
    for version, source_id in enumerate(selected(), 2):
        plan.sample(source_id, version)
    calls = len(plan.source.calls)
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_INVALID_REQUEST"):
        plan.execute(SEAL, 4, {"note": " "})
    assert plan.effects() == before and len(plan.source.calls) == calls


@contextmanager
def synthetic_control_population(client, draft, success, *, selected_outcome=None):
    """Extend a real QA control event with a synthetic failure on the last page."""
    runtime = client.app.state.runtime
    assert runtime.config.synthetic_providers and runtime.config.environment in {"test", "development"}
    assert success["outcome"] == "success" and success["aggregate_type"] == "control_exception"
    scope = {key: deepcopy(draft[key]) for key in PERIOD}
    assert scope["scopes"] == [{"aggregate_type": "control_exception", "aggregate_id": success["aggregate_id"]}]
    # Freeze the expected ledger before the first page read. M14 issues UUIDv4 IDs.
    failure = dict(success, id=str(UUID(int=2**128 - 1)), outcome="failed", action="m14.synthetic_failure")
    ledger = [success, failure]
    manifest = [{
        "id": row["id"], "version": row["version"], "outcome": row["outcome"],
        "source_sha256": digest({key: row[key] for key in ORIGINALS[0]}),
    } for row in ledger]
    policy = dict(POLICY, size=1)
    snapshot = {"manifest": manifest, "manifest_sha256": digest(manifest)}
    if selected_outcome is not None:
        # M14 assigns fresh UUIDs. Choose a reproducible test seed for this fixed
        # manifest before approval, without retrying a command or replacing select.
        target, = [row["id"] for row in ledger if row["outcome"] == selected_outcome]
        for index in range(256):
            policy["seed"] = f"synthetic-control-{index}"
            if select(snapshot, policy) == [target]:
                break
        else:
            pytest.fail(f"No sampling seed for {selected_outcome}")
    chosen, = select(snapshot, policy)

    def declare(context, *, scope, as_of, correlation_id):
        assert context.tenant_id == TENANT and context.purpose == "internal_audit"
        assert digest(scope) == scope_hash
        return {
            "source_version": "synthetic-controls-v1", "tenant_id": TENANT, "scope_sha256": scope_hash,
            "as_of": as_of.isoformat().replace("+00:00", "Z"), "complete": True,
            "outcomes": ["denied", "failed", "success"], "count": 2, "manifest_sha256": snapshot["manifest_sha256"],
        }

    scope_hash = digest(scope)
    # Only replace the source and settings on this already composed test instance.
    # The HTTP router and registered command handlers continue to use the same service.
    audit = runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
    read = audit.evidence.service.list_audit_events

    def page(context, *, cursor, limit, as_of, correlation_id):
        result = read(context, cursor=cursor, limit=limit, as_of=as_of, correlation_id=correlation_id)
        data = result.data
        if result.status == 200 and data["next_cursor"] is None and cursor != failure["id"]:
            if data["items"]:
                return replace(result, data={**data, "next_cursor": data["items"][-1]["id"]})
            return replace(result, data={**data, "items": [deepcopy(failure)], "total_estimate": None})
        return result

    provider = SimpleNamespace(list_audit_events=page, audit_population_manifest=declare)
    with patch.object(audit.evidence, "service", provider), patch.object(audit, "sampling_policy", policy):
        yield next(row for row in ledger if row["id"] == chosen)


@pytest.mark.parametrize("outcome", ["success", "failed"])
def test_composed_control_with_synthetic_failure_and_unconfigured_followup(outcome):
    from fastapi.testclient import TestClient

    from longhao_platform.http import create_app
    from qa.test_ux_v4_audit import REVIEWER as reviewer, denied, get, plan_body, post, source_event

    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        success = source_event(client)
        draft = plan_body(client, success)

        def approve():
            path = "/plans/" + post(client, "/plans", draft).json()["id"]
            assert post(client, path + "/approval", {"note": "核定合成範圍"}, reviewer, version=1).status_code == 200
            return path

        def sample(path, source):
            body = {"source_event_id": source["id"], "selection_reason": "合成控制抽樣", "collection_minutes": 32}
            response = post(client, path + "/samples", body, version=2)
            assert response.status_code == 201, response.text
            return response.json()["samples"][0]

        with synthetic_control_population(client, draft, success, selected_outcome=outcome) as chosen:
            assert chosen["outcome"] == outcome
            path = approve()
            rows = get(client, path + "/source-events").json()["items"]
            assert [row["outcome"] for row in rows] == ["success", "failed"]
            assert rows[0]["id"] == success["id"]
            original = sample(path, chosen)
            sealed = post(client, path + "/evidence-pack", {"note": "合成鎖樣"}, version=3)
            assert sealed.status_code == 200, sealed.text
            assert sealed.json()["evidence_pack"]["sample_ids"] == [original["id"]]
            response = get(client, path + f"/samples/{original['id']}/evidence", reviewer)
            assert response.status_code == 200, response.text
            snapshot = response.json()
            assert snapshot["id"] == chosen["id"] and snapshot["outcome"] == outcome
            assert snapshot["source_sha256"] == original["source_sha256"]

        other = approve()
        assert get(client, other + "/source-events").json()["items"] == rows[:1]
        denied(post(client, other + "/samples", {
            "source_event_id": success["id"], "selection_reason": "單一成功事件缺口", "collection_minutes": 32,
        }, version=2), 409, "AUDIT_POPULATION_OUTCOME_GAP")


def test_http_projection_and_retries_with_explicit_synthetic_source(monkeypatch):
    """Exercise existing HTTP schemas only. Inject a source and policy at composition."""
    from functools import partial

    from fastapi.testclient import TestClient

    from longhao_platform.http import create_app
    from longhao_platform.synthetic_world import existing_world
    from modules.audit import http
    from qa.test_ux_v4_analytics import live_period, read
    from qa.test_ux_v4_audit import REVIEWER as reviewer, denied, get, post

    monkeypatch.setattr(http, "AuditService", partial(AuditService, sampling_policy=POLICY))
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    provider = Source()
    finance = existing_world(runtime).service("M14", "service")
    monkeypatch.setattr(finance, "list_audit_events", provider.list_audit_events)
    monkeypatch.setattr(finance, "audit_population_manifest", provider.audit_population_manifest, raising=False)

    def checked(response, status):
        assert response.status_code == status, response.text
        detail = response.json()
        http._validator("AuditPlanDetail").validate(detail)
        return detail

    with TestClient(create_app(runtime)) as client:
        draft = checked(post(client, "/plans", {
            **PERIOD, "title": "合成稽核", "kind": "project", "objective": "查核全部狀態",
            **PLAN_DETAILS, "reviewer_id": str(REVIEWER.actor_id),
        }), 201)
        path = f"/plans/{draft['id']}"
        checked(post(client, path + "/approval", {"note": "核定合成範圍"}, reviewer, version=1), 200)
        for version, source_id in enumerate(selected(), 2):
            request = {"source_event_id": source_id, "selection_reason": "核對原件", "collection_minutes": 3}
            checked(post(client, path + "/samples", request, version=version), 201)
        key = "synthetic-lock"
        url = path + "/evidence-pack"
        body = {"note": "合成鎖樣"}
        denied(post(client, url, body, reviewer, version=4), 403, "AUDIT_LEAD_REQUIRED")
        denied(post(client, url, body, version=3), 412, "STALE_AGGREGATE_VERSION")
        provider.proof["complete"] = False
        before = runtime.store.outbox(), runtime.store.audits(), len(runtime.store._receipts)
        denied(post(client, url, body, version=4, key=key), 409, "AUDIT_POPULATION_UNVERIFIED")
        assert (runtime.store.outbox(), runtime.store.audits(), len(runtime.store._receipts)) == before
        assert checked(get(client, path), 200)["version"] == 4
        metric = "/metrics/audit_evidence_time/records"
        assert read(client, metric, reviewer, **live_period())["records"][0]["state"] == "pending"
        provider.proof["complete"] = True
        sealed = checked(post(client, url, body, version=4, key=key), 200)
        assert sealed["state"] == "evidence_ready" and sealed["version"] == 5
        assert sealed["evidence_pack"]["collection_minutes"] == 6
        assert checked(get(client, path, reviewer), 200)["evidence_pack"] == sealed["evidence_pack"]
        provider.rows.clear()
        replay = post(client, url, body, version=4, key=key)
        assert replay.headers["Idempotency-Replayed"] == "true" and checked(replay, 200) == sealed
        entry, = read(client, metric, reviewer, **live_period())["records"]
        assert entry["id"] == draft["id"] and entry["denominator"] == "1"
        assert [ref["resource"] for ref in entry["sources"]] == ["audit_plan", "evidence_pack"]
        paper = {
            "title": "合成查核", "procedure": "核對封存樣本", "conclusion": "合成查核結果",
            "sample_ids": sealed["evidence_pack"]["sample_ids"],
        }
        checked(post(client, path + "/workpapers", paper, version=5), 201)
        reported = checked(post(client, path + "/reports", {"note": "合成報告"}, version=6), 201)
        assert reported["report"]["evidence_pack_sha256"] == sealed["evidence_pack"]["sha256"]
        assert reported["samples"] == sealed["samples"]


def test_visible_manifest_cannot_certify_hidden_in_scope_aml_row():
    plan = Plan()
    plan.source.rows[1] = event(2, classification="aml_restricted")
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_RESTRICTED_ACCESS_REQUIRED"):
        plan.sample(selected()[0])
    assert plan.effects() == before


def test_plan_cannot_be_approved_without_method_resources_or_scope_rationale():
    plan = Plan()
    pid = uuid4()
    body = {**PERIOD, "title": "待補", "kind": "annual", "objective": "查核",
            "reviewer_id": str(REVIEWER.actor_id)}
    plan.runtime.commands.execute(Command(f"m14.{CREATE}", PLAN, pid, 0, str(uuid4()), body), LEAD)
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_PLAN_DETAILS_REQUIRED"):
        plan.runtime.commands.execute(Command(f"m14.{APPROVE}", PLAN, pid, 1, str(uuid4()), {"note": "核定"}), REVIEWER)
    assert plan.effects() == before
