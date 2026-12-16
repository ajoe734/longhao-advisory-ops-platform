"""UC-20-A through the registered commands. Only the M14 reader is synthetic."""
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import Command, PlatformError
from modules.audit.evidence import M14AuditEvidence
from modules.audit.service import APPROVE, CREATE, PLAN, SAMPLE, SEAL, AuditService, digest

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
        visible = deepcopy(ORIGINALS)
        self.rows = [
            visible[0], event(2, classification="aml_restricted"), visible[1],
            event(4, occurred_at=PERIOD["period_end"] + "T00:00:00Z"),
            event(5, aggregate_type="invoice"), visible[2],
        ]
        self.calls = []
        self.fault = None
        self.proof = {
            "source_version": "ledger-7", "tenant_id": TENANT, "scope_sha256": digest(PERIOD),
            "complete": True, "count": 3, "manifest_sha256": digest(MANIFEST),
            "outcomes": ["denied", "failed", "success"],
        }

    def audit_population_manifest(self, context, *, scope, as_of, correlation_id):
        assert scope == PERIOD and context.tenant_id == TENANT and context.purpose == "internal_audit"
        return {"as_of": as_of.isoformat().replace("+00:00", "Z"), **self.proof}

    def list_audit_events(self, context, *, cursor, limit, as_of, correlation_id):
        assert context.tenant_id == TENANT and context.purpose == "internal_audit"
        self.calls.append((cursor, limit, as_of, correlation_id))
        rows = [dict(row, tenant_id=TENANT, version=1) for row in self.rows if not cursor or row["id"] > cursor]
        page = rows[:min(2, limit)]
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
        return SimpleNamespace(data={
            "items": page, "next_cursor": next_cursor, "total_estimate": len(rows),
            "as_of": as_of.isoformat().replace("+00:00", "Z"),
        })


class Plan:
    def __init__(self, policy=POLICY):
        self.runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
        self.source = Source()
        self.service = AuditService(self.runtime, M14AuditEvidence(SimpleNamespace(service=lambda *args: self.source)))
        self.service.sampling_policy = deepcopy(policy)
        self.execute(CREATE, 0, {
            **PERIOD, "title": "合成稽核", "kind": "project", "objective": "檢查結果",
            "reviewer_id": str(REVIEWER.actor_id),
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
    # Independent expected order for the published v1 ranking inputs.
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


@pytest.mark.parametrize("fault", ["selected", "unselected", "proof", "offline"])
def test_seal_rechecks_population_and_keeps_originals(fault):
    plan = Plan()
    for version, source_id in enumerate(selected(), 2):
        plan.sample(source_id, version)
    before = plan.effects()
    if fault in {"selected", "unselected"}:
        row = next(row for row in plan.source.rows if row in ORIGINALS and (row["id"] in selected()) == (fault == "selected"))
        row["after_sha256"] = "b" * 64
    elif fault == "proof":
        plan.source.proof["complete"] = False
    else:
        plan.source.fault = fault
    with pytest.raises(PlatformError, match="AUDIT_(POPULATION_UNVERIFIED|POPULATION_CHANGED|EVIDENCE_UNAVAILABLE)"):
        plan.seal()
    assert plan.effects() == before
