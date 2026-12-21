"""Synthetic read projections, real M14 commands, platform store and event checks."""
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import date
from threading import Barrier
from uuid import uuid4

import pytest

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import EventCatalog, PlatformConfig
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import Command, PlatformError
from modules.payables.composition import compose_payables
from modules.payables.domain import AGGREGATE, APPROVE, CREATE, EVENT, SUBMIT, VERIFY, payable_id
from modules.payables.ports import Acceptance, Money, Originals, TrialPolicy, Voucher


MAKER = PERSONAS_BY_KEY["finance-operator"].principal()
CHECKER = PERSONAS_BY_KEY["finance-checker"].principal()
TENANT = MAKER.tenant_id


def proposal(tmp_path, *, reject_approval=False):
    """Extend a temporary registry only. Keep the entire official M14 envelope validation."""
    config = PlatformConfig(environment="test")
    path = config.event_registry_path
    rows = json.loads(path.read_text())
    for row in rows:
        row["schema"] = str(path.parent / row["schema"])
    schema = json.loads((path.parent / "schemas/finance.revenue_recognized.v1.schema.json").read_text())
    schema.pop("$id")
    schema["title"] = "finance.payable_changed"
    fields = schema["properties"]
    fields["event_type"]["const"] = "finance.payable_changed"
    fields["aggregate_type"]["const"] = "payable"
    statuses = ["draft", "verified", "submitted"]
    if not reject_approval:
        statuses.append("approved")
    fields["payload"] = {
        "type": "object", "additionalProperties": False,
        "required": ["status", "voucher_version", "acceptance_version", "simulation_only"],
        "properties": {
            "status": {"enum": statuses}, "voucher_version": {"type": "integer", "minimum": 1},
            "acceptance_version": {"type": ["integer", "null"], "minimum": 1},
            "simulation_only": {"const": True},
        },
    }
    (tmp_path / "payable.json").write_text(json.dumps(schema))
    rows.append(dict(event_type="finance.payable_changed", producer="M14", aggregate_type="payable",
                     schema_version="1.0.0", consumers=["M14"], classification="internal", schema="payable.json"))
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps(rows))
    return replace(config, event_registry_path=registry)


class Source:
    def __init__(self):
        self.voucher = Voucher(
            tenant_id=TENANT, voucher_id=uuid4(), version=7, supplier_id=uuid4(), supplier_version=3,
            gross=Money(amount="1050.00", currency="TWD"), untaxed_amount="1000.00", tax_amount="50.00",
            tax_code="SYN-A", period_start=date(2026, 3, 1), period_end=date(2026, 3, 31),
            expense_category="data", cost_center="research", budget_cleared=True, account_verified=True,
        )
        self.acceptance = Acceptance(
            tenant_id=TENANT, acceptance_id=uuid4(), version=2, voucher_id=self.voucher.voucher_id,
            voucher_version=7, supplier_id=self.voucher.supplier_id, accepted=True,
        )
        self.policy = TrialPolicy(
            tenant_id=TENANT, approval_version="trial-1", ceiling=self.voucher.gross,
            tax_version="tax-1", tax_code="SYN-A", tax_rate="0.05",
        )
        self.calls = []
        self.offline = False

    def current(self, tenant_id, voucher_id, acceptance_id):
        self.calls.append((tenant_id, voucher_id, acceptance_id))
        if self.offline:
            raise TimeoutError("synthetic dependency")
        if self.voucher is None:
            return None
        # Deliberately allow wrong records through to test trust-boundary checks.
        return Originals(voucher=self.voucher, acceptance=self.acceptance if acceptance_id else None,
                         policy=self.policy)


class Case:
    def __init__(self, config):
        self.source = Source()
        self.runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
        self.service = compose_payables(self.runtime, source=self.source)
        self.store = self.runtime.store
        self.uid = payable_id(TENANT, self.source.voucher.voucher_id)
        self.claim = {"voucher_id": str(self.source.voucher.voucher_id), "voucher_version": 7, "purpose": "合成資料授權"}
        self.proof = {"voucher_version": 7, "acceptance_id": str(self.source.acceptance.acceptance_id),
                      "acceptance_version": 2}

    def run(self, name, *, actor=None, body=None, version=None, key=None):
        default = {CREATE: 0, VERIFY: 1, SUBMIT: 2, APPROVE: 3}[name]
        return self.service.execute(
            actor or (CHECKER if name == APPROVE else MAKER), name,
            {CREATE: self.claim, VERIFY: self.proof}.get(name, {}) if body is None else body,
            uid=None if name == CREATE else self.uid, expected_version=default if version is None else version,
            key=key or f"original-{name}",
        )

    def submit(self):
        for name in (CREATE, VERIFY, SUBMIT):
            self.run(name)

    def snapshot(self):
        return deepcopy((self.store._aggregates, self.store._receipts, self.store.audits(), self.store.outbox()))

    def counts(self):
        return tuple(len(part) for part in self.snapshot())


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    return Case(proposal(tmp_path))


def test_originals_receipts_and_financial_audit(case):
    results = [case.run(name) for name in (CREATE, VERIFY, SUBMIT, APPROVE)]
    assert case.counts() == (1, 4, 4, 4)
    state = case.service.read(CHECKER, case.uid)
    assert state == results[-1].response
    assert state["voucher"] == case.source.voucher.model_dump(mode="json")
    assert state["acceptance"] == case.source.acceptance.model_dump(mode="json")
    assert state["policy"] == case.source.policy.model_dump(mode="json")
    assert state["created_by"] == state["submitted_by"] == str(MAKER.actor_id)
    assert state["approved_by"] == str(CHECKER.actor_id)
    assert state["payment_status"] == "not_initiated" and state["simulation_only"] is True
    assert state["voucher"]["allocation_version"] is None and state["voucher"]["cost_driver"] is None
    assert case.source.calls == [(TENANT, case.source.voucher.voucher_id, None)] + [
        (TENANT, case.source.voucher.voucher_id, case.source.acceptance.acceptance_id)
    ] * 3
    for index, (event, audit, result) in enumerate(zip(case.store.outbox(), case.store.audits(), results, strict=True), 1):
        assert (event.aggregate_id, event.aggregate_version, event.sequence_no) == (case.uid, index, index)
        assert event.event_type == EVENT and event.producer == "M14" and result.event_ids == (event.event_id,)
        assert event.payload["status"] == ("draft", "verified", "submitted", "approved")[index-1]
        assert event.payload["acceptance_version"] == (None if index == 1 else 2)
        assert audit.resource_id == case.uid and audit.correlation_id == event.correlation_id
        assert audit.actor_id == (CHECKER if index == 4 else MAKER).actor_id
        assert audit.outcome == "success" and audit.classification == "financial"
        assert case.claim["purpose"] not in str((audit, event))
    before = case.snapshot()
    case.source.offline = True
    for name, original in zip((CREATE, VERIFY, SUBMIT, APPROVE), results, strict=True):
        assert case.run(name) == replace(original, replayed=True)
    with pytest.raises(PlatformError, match="IDEMPOTENCY_PAYLOAD_CONFLICT"):
        case.run(CREATE, body={**case.claim, "purpose": "另一筆用途"})
    with pytest.raises(PlatformError, match="PAYABLE_STATE_CONFLICT"):
        case.run(VERIFY, version=4, key="new-proof")
    assert case.snapshot() == before


@pytest.mark.parametrize("who", [
    replace(MAKER, roles=frozenset({"platform_admin"})), replace(MAKER, actor_type="service"),
    replace(MAKER, actor_type="customer"), replace(MAKER, enabled=False), CHECKER,
])
def test_replay_cannot_restore_authority_or_bypass_entry(case, who):
    case.run(CREATE)
    with pytest.raises(PlatformError, match="PAYABLE_ACCESS_DENIED"):
        case.run(CREATE, actor=who)
    raw = Command(CREATE, AGGREGATE, case.uid, 0, f"original-{CREATE}", case.claim)
    with pytest.raises(PlatformError, match="AUTHORIZATION_DENIED"):
        case.runtime.commands.execute(raw, MAKER)
    assert case.counts()[0:2] == (1, 1) and len(case.store.outbox()) == 1
    assert case.store.audits()[-1].outcome == "denied"


def test_identity_and_separation(case):
    case.run(CREATE)
    with pytest.raises(PlatformError, match="PAYABLE_MAKER_REQUIRED"):
        case.run(VERIFY, actor=replace(MAKER, actor_id=uuid4()))
    case.run(VERIFY)
    case.run(SUBMIT)
    with pytest.raises(PlatformError, match="PAYABLE_SELF_APPROVAL"):
        case.run(APPROVE, actor=replace(MAKER, roles=CHECKER.roles))
    with pytest.raises(PlatformError, match="PAYABLE_NOT_FOUND"):
        case.run(APPROVE, actor=replace(CHECKER, tenant_id=uuid4()))
    assert case.counts() == (1, 3, 5, 3)
    assert [a.action for a in case.store.audits() if a.outcome == "denied"] == [VERIFY, APPROVE]
    case.run(APPROVE)


@pytest.mark.parametrize("part,change,code", [
    ("voucher", {"tenant_id": uuid4()}, "VOUCHER_NOT_FOUND"),
    ("voucher", {"voucher_id": uuid4()}, "VOUCHER_NOT_FOUND"),
    ("voucher", {"version": 8}, "VOUCHER_CHANGED"),
    ("voucher", {"supplier_version": 4}, "VOUCHER_CHANGED"),
    ("voucher", {"tax_amount": "49.99"}, "SOURCE_INVALID"),
    ("voucher", {"untaxed_amount": 1000.0}, "SOURCE_INVALID"),
    ("voucher", {"budget_cleared": "true"}, "SOURCE_INVALID"),
    ("voucher", {"period_end": date(2026, 1, 1)}, "SOURCE_INVALID"),
    ("acceptance", {"tenant_id": uuid4()}, "ACCEPTANCE_NOT_FOUND"),
    ("acceptance", {"acceptance_id": uuid4()}, "ACCEPTANCE_NOT_FOUND"),
    ("acceptance", {"version": 3}, "ACCEPTANCE_CHANGED"),
    ("acceptance", {"voucher_id": uuid4()}, "ACCEPTANCE_MISMATCH"),
    ("acceptance", {"voucher_version": 6}, "ACCEPTANCE_MISMATCH"),
    ("acceptance", {"supplier_id": uuid4()}, "ACCEPTANCE_MISMATCH"),
    ("acceptance", {"accepted": False}, "NOT_ACCEPTED"),
    ("acceptance", {"accepted": 1}, "SOURCE_INVALID"),
    ("policy", {"tenant_id": uuid4()}, "POLICY_REQUIRED"),
    ("policy", {"approval_version": "trial-2"}, "POLICY_CHANGED"),
    ("policy", {"tax_version": "tax-2"}, "POLICY_CHANGED"),
])
def test_recheck_at_approval_and_recover(case, part, change, code):
    case.submit()
    original = getattr(case.source, part)
    setattr(case.source, part, original.model_copy(update=change))
    before = case.snapshot()
    with pytest.raises(PlatformError, match=f"PAYABLE_{code}"):
        case.run(APPROVE)
    assert case.snapshot() == before
    setattr(case.source, part, original)
    assert case.run(APPROVE).version == 4


@pytest.mark.parametrize("change,code", [
    ({"ceiling": Money(amount="1049.999999", currency="TWD")}, "OUTSIDE_AUTHORITY"),
    ({"ceiling": Money(amount="1050", currency="USD")}, "OUTSIDE_AUTHORITY"),
    ({"tax_code": "SYN-Z"}, "TAX_MISMATCH"),
    ({"tax_rate": "0.02"}, "TAX_MISMATCH"),
])
def test_trial_controls(case, change, code):
    case.source.policy = case.source.policy.model_copy(update=change)
    case.run(CREATE)
    case.run(VERIFY)
    with pytest.raises(PlatformError, match=f"PAYABLE_{code}"):
        case.run(SUBMIT)
    assert case.counts() == (1, 2, 2, 2)


@pytest.mark.parametrize("field,error", [("budget_cleared", "BUDGET_BLOCKED"), ("account_verified", "ACCOUNT_UNVERIFIED")])
def test_budget_and_account_block_submission(case, field, error):
    case.source.voucher = case.source.voucher.model_copy(update={field: False})
    case.run(CREATE)
    case.run(VERIFY)
    with pytest.raises(PlatformError, match=f"PAYABLE_{error}"):
        case.run(SUBMIT)
    assert case.counts() == (1, 2, 2, 2)


def test_new_source_versions_invalidate_submission_and_preserve_evidence(case):
    case.submit()
    old = case.service.read(MAKER, case.uid)
    case.source.voucher = case.source.voucher.model_copy(update={"version": 8, "supplier_version": 4})
    case.source.acceptance = case.source.acceptance.model_copy(update={"voucher_version": 8, "version": 3})
    with pytest.raises(PlatformError, match="PAYABLE_DUPLICATE_VOUCHER"):
        case.run(CREATE, body={**case.claim, "voucher_version": 8}, key="second-claim")
    with pytest.raises(PlatformError, match="PAYABLE_VOUCHER_CHANGED"):
        case.run(APPROVE)
    proof = {**case.proof, "voucher_version": 8, "acceptance_version": 3}
    updated = case.run(VERIFY, version=3, key="correct-proof", body=proof).response
    assert updated["status"] == "verified" and updated["submitted_by"] is updated["policy"] is None
    assert all(value == old[key] for key, value in updated["previous_reviews"][-1].items())
    with pytest.raises(PlatformError, match="PAYABLE_STATE_CONFLICT"):
        case.run(APPROVE, version=4)
    case.run(SUBMIT, version=4, key="new-submission")
    result = case.run(APPROVE, version=5)
    assert result.response["acceptance"]["version"] == 3 and result.version == 6
    assert case.counts() == (1, 6, 6, 6)


def test_zero_tax_policy_is_configurable(case):
    case.source.voucher = case.source.voucher.model_copy(update={
        "tax_code": "SYN-Z", "tax_amount": "0", "untaxed_amount": "1050.00",
    })
    case.source.policy = case.source.policy.model_copy(update={"tax_code": "SYN-Z", "tax_rate": "0"})
    case.submit()
    assert case.run(APPROVE).response["voucher"]["tax_amount"] == "0"


def test_two_checkers_compete(case):
    case.submit()
    barrier = Barrier(2)

    def approve(actor):
        barrier.wait(timeout=5)
        try:
            return case.run(APPROVE, actor=actor).response["approved_by"]
        except PlatformError as error:
            return error.code

    actors = [CHECKER, replace(CHECKER, actor_id=uuid4())]
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(approve, actors))
    assert outcomes.count("STALE_AGGREGATE_VERSION") == 1
    assert case.service.read(MAKER, case.uid)["approved_by"] in outcomes
    assert case.counts() == (1, 4, 4, 4)


def test_catalog_failure_rolls_back_command_and_key(tmp_path, monkeypatch):
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    case = Case(proposal(tmp_path, reject_approval=True))
    case.submit()
    before = case.snapshot()
    with pytest.raises(PlatformError, match="EVENT_SCHEMA_VALIDATION_FAILED"):
        case.run(APPROVE)
    assert case.snapshot() == before
    case.store.catalog = EventCatalog.load(proposal(tmp_path).event_registry_path)
    assert not case.run(APPROVE).replayed
    assert case.counts() == (1, 4, 4, 4)


def test_composition_cannot_enable_production_or_auto_register(case):
    assert not case.runtime.module_statuses and len(case.runtime.routers) == 1
    with pytest.raises(PlatformError, match="DUPLICATE_COMMAND_HANDLER"):
        compose_payables(case.runtime, source=case.source)
    for env in ("production", "test"):
        config = PlatformConfig(environment=env, synthetic_providers=False, allow_missing_modules=False)
        runtime = PlatformRuntime.bootstrap(config, authenticator=SyntheticAuthenticator(), discover_modules=False)
        with pytest.raises(PlatformError, match="PAYABLE_SYNTHETIC_ONLY"):
            compose_payables(runtime, source=case.source)
        assert not runtime.routers and not runtime.store.outbox()


def test_revoked_command_leaves_only_denial(case):
    case.run(CREATE)
    before = case.snapshot()
    revoked = replace(MAKER, roles=frozenset({"platform_admin"}))
    with pytest.raises(PlatformError, match="PAYABLE_ACCESS_DENIED"):
        case.run(CREATE, actor=revoked)
    after = case.snapshot()
    assert after[:2] == before[:2] and after[3] == before[3]
    assert [a.outcome for a in after[2]] == ["success", "denied"]
    assert after[2][-1].resource_id == case.uid and after[2][-1].actor_id == MAKER.actor_id


def test_approval_audit_tracks_actor_without_claiming_voucher_change(case):
    case.submit()
    case.run(APPROVE)
    assert set(case.store.audits()[-1].redacted_changes) == {"approved_by", "status"}


def test_same_key_different_json_text_is_a_conflict(case):
    case.run(CREATE)
    with pytest.raises(PlatformError, match="IDEMPOTENCY_PAYLOAD_CONFLICT"):
        case.run(CREATE, body={**case.claim, "purpose": case.claim["purpose"] + " "})
    assert case.counts() == (1, 1, 1, 1)
