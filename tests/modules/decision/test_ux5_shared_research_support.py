"""UX5-DECISION-DEV-2: shared research support-scope verification and link-time revalidation.

Scope note:
- Parent card UX5-DECISION (UC-05 / S05.1 / S05.2) keeps its own delivery and
  external acceptance. This suite verifies the independently testable UC-05-D
  gap against the real FastAPI router, SQLite repository and M05/M06/M07/M08
  synthetic modules:
  1. Opposite-direction reports or recommendations and expired/invalidated key
     assumptions are excluded from ``formal_research`` and rejected on link.
  2. Reports missing verifiable support-scope evidence remain ineligible while
     ``supplement`` continues working normally.
  3. Valid shared research is reusable across a model decision and multiple
     distinct members, preserving exact report/publication/content versions in
     API responses, audit events and SQLite restarts, without altering closed
     OpenAPI or event schemas.
  4. Post-listing invalidation (publication withdrawal, M07 signature
     revocation before/after relay, report supersession, recommendation
     supersession, or clock expiry) is rejected at ``link_research`` time with
     zero M05/M06/audit/outbox/case-version side effects.
  5. Cross-tenant isolation, private member research isolation, role/owner
     authorization, stale ``If-Match`` (412), idempotency replay/conflict and
     atomic SQLite outbox rollback hold.
- Policy note (``docs/18-decision-register.md`` ``BIZ-RES-01``): formal
  assumption freshness and risk thresholds remain TBD pending research
  supervisor and compliance approval; missing or unverified evidence stays
  ineligible rather than guessing thresholds.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
import sqlite3
import sys
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[3]
for entry in (str(ROOT / "apps" / "api" / "src"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator  # noqa: E402
from longhao_platform.contracts import PlatformConfig  # noqa: E402
from longhao_platform.http import create_app  # noqa: E402
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY  # noqa: E402
from longhao_platform.synthetic_seed import SERVICE_CODE, Seeder, iso, publish_research, sha256_text  # noqa: E402
from longhao_platform.types import utc_now  # noqa: E402
from modules.decision.member_portfolio import MemberPortfolioBinding  # noqa: E402
from modules.decision.research import MEMBER_REVIEW_SCOPE  # noqa: E402
from modules.decision.synthetic import SyntheticMemberPortfolioLookup  # noqa: E402
from qa.test_ux_v4_decision import (  # noqa: E402
    CASES, action, identity, platform, post_event,
)
from qa.test_ux_v4_research import publish_decision  # noqa: E402


def _support_payload(
    now,
    *,
    instrument: str = "2330",
    direction: str = "long",
    supported_decision_types: list[str] | None = None,
    as_of_offset: timedelta = timedelta(minutes=-30),
    valid_from_offset: timedelta = timedelta(minutes=-30),
    valid_until_offset: timedelta = timedelta(days=25),
    assumption_status: str = "active",
    assumption_valid_from_offset: timedelta = timedelta(minutes=-30),
    assumption_valid_until_offset: timedelta = timedelta(days=20),
    risk_status: str = "disclosed",
    customer_scope: str = "shared",
    reusable_kinds: list[str] | None = None,
    service_codes: list[str] | None = None,
    policy_version: str = "audience-2026.11",
) -> dict:
    return {
        "kind": "shared_research_support_scope",
        "schema_version": "1.0",
        "instrument": {"market": "TWSE", "instrument_code": instrument},
        "direction": direction,
        "supported_decision_types": (
            supported_decision_types
            if supported_decision_types is not None
            else (["entry", "increase"] if direction == "long" else ["exit", "decrease"])
        ),
        "as_of": iso(now + as_of_offset),
        "valid_from": iso(now + valid_from_offset),
        "valid_until": iso(now + valid_until_offset),
        "assumptions": [
            {
                "id": "asm-valuation-01",
                "statement": "產能利用率與毛利率假設仍處於既有區間",
                "status": assumption_status,
                "valid_from": iso(now + assumption_valid_from_offset),
                "valid_until": iso(now + assumption_valid_until_offset),
            }
        ],
        "risks": [
            {
                "code": "FX_VOLATILITY",
                "summary": "匯率波動與下游客戶庫存調整風險已揭露",
                "status": risk_status,
            }
        ],
        "audience_basis": {
            "customer_scope": customer_scope,
            "reusable_for_portfolio_kinds": ["model", "member"] if reusable_kinds is None else reusable_kinds,
            "service_codes": [SERVICE_CODE] if service_codes is None else service_codes,
            "policy_version": policy_version,
        },
    }


class CustomResearchSeeder(Seeder):
    """Real API seeder that supplies explicit synthetic support-scope evidence."""

    def __init__(
        self,
        client,
        world,
        *,
        support_payload: dict | str | None = None,
        extra_support_payload: dict | str | None = None,
        report_type: str = "initial",
        recommendation_action: str = "entry",
        report_valid_until_offset: timedelta = timedelta(days=30),
    ) -> None:
        super().__init__(client, world)
        self.support_payload = support_payload
        self.extra_support_payload = extra_support_payload
        self.report_type = report_type
        self.recommendation_action = recommendation_action
        self.report_valid_until_offset = report_valid_until_offset
        self._extra_asset_id: str | None = None

    def asset(self, label: str, **kwargs):
        if self.support_payload is not None and label.startswith("report evidence "):
            kwargs["content"] = (
                self.support_payload
                if isinstance(self.support_payload, str)
                else json.dumps(self.support_payload, ensure_ascii=False, sort_keys=True)
            )
            if self.extra_support_payload is not None:
                extra = super().asset(
                    f"{label} duplicate",
                    content=(
                        self.extra_support_payload
                        if isinstance(self.extra_support_payload, str)
                        else json.dumps(self.extra_support_payload, ensure_ascii=False, sort_keys=True)
                    ),
                )
                self._extra_asset_id = extra.asset_id
        return super().asset(label, **kwargs)

    def call(self, persona, method, path, body=None, **kwargs):
        if path == "/reports" and method == "POST":
            body = {**body, "report_type": self.report_type}
            return super().call(persona, method, path, body, **kwargs)
        if path.startswith("/reports/") and path.endswith("/versions") and method == "POST":
            if self._extra_asset_id is not None:
                body = {
                    **body,
                    "evidence_snapshot_asset_ids": [*body["evidence_snapshot_asset_ids"], self._extra_asset_id],
                }
            if self.report_valid_until_offset != timedelta(days=30):
                body = {**body, "valid_until": iso(self.now + self.report_valid_until_offset)}
            return super().call(persona, method, path, body, **kwargs)
        if path.startswith("/recommendation-series/") and path.endswith("/versions") and method == "POST":
            if self.recommendation_action != "entry":
                first = super().call(
                    persona,
                    "POST",
                    path,
                    {
                        "action": "entry",
                        "rationale": "初始系列基準版本（合成測試）",
                        "supporting_report_version_ids": body["supporting_report_version_ids"],
                        "valid_from": body["valid_from"],
                        "valid_until": body["valid_until"],
                        "source_candidate_id": body["source_candidate_id"],
                    },
                    **kwargs,
                )
                prior_etag = kwargs.get("etag") or '"1"'
                next_version = int(prior_etag.strip('"')) + 1
                body = {
                    **body,
                    "action": self.recommendation_action,
                    "supersedes_version_id": first.body["id"],
                }
                kwargs["etag"] = f'"{next_version}"'
        return super().call(persona, method, path, body, **kwargs)


def _snapshot_side_effects(world) -> tuple:
    inbox = world.service("M05", "delivery_decisions").repository.snapshot()
    intake = world.modules["M05"].repository.snapshot()
    reviews = world.modules["M06"].repository.snapshot()
    return (
        set(intake.candidates), len(intake.audit_events), set(intake.outbox),
        set(reviews.cases), len(reviews.audit_events), set(reviews.outbox),
        len(inbox.audit_events),
        set(inbox.outbox),
        set(inbox.receipts),
    )


def _template_event(client, kind: str) -> dict:
    page = client.get(CASES, params={"portfolio_kind": kind}, headers=identity())
    assert page.status_code == 200
    seed_row = page.json()["items"][-1]
    detail = client.get(f"{CASES}/{seed_row['id']}", headers=identity())
    assert detail.status_code == 200
    event = deepcopy(detail.json()["event"])
    event["event_id"] = str(uuid4())
    return event


def _open_decision_case(
    client,
    kind: str,
    *,
    instrument: str = "2330",
    decision_type: str = "increase",
    actor: str = "research-supervisor",
):
    event = _template_event(client, kind)
    event["instrument"] = {"market": "TWSE", "instrument_code": instrument}
    if decision_type in {"entry", "increase"}:
        event["before"] = [] if decision_type == "entry" else [{"instrument": event["instrument"], "weight_pct": "5"}]
        event["after"] = [{"instrument": event["instrument"], "weight_pct": "8"}]
    elif decision_type in {"exit", "decrease"}:
        event["before"] = [{"instrument": event["instrument"], "weight_pct": "8"}]
        event["after"] = [] if decision_type == "exit" else [{"instrument": event["instrument"], "weight_pct": "3"}]
    elif decision_type == "rebalance":
        other = {"market": "TWSE", "instrument_code": "2454"}
        event["before"] = [{"instrument": event["instrument"], "weight_pct": "5"}, {"instrument": other, "weight_pct": "5"}]
        event["after"] = [{"instrument": event["instrument"], "weight_pct": "8"}, {"instrument": other, "weight_pct": "2"}]
    event["decision_type"] = decision_type
    accepted = post_event(client, event)
    assert accepted.status_code == 202, accepted.text
    record = client.get(f"{CASES}/{accepted.json()['decision_case_id']}", headers=identity(actor))
    taken = action(client, record, "take", actor=actor)
    assert taken.status_code == 200, taken.text
    return client.get(f"{CASES}/{taken.json()['id']}", headers=identity(actor))


def _assert_link_rejected_no_side_effects(client, world, opened, report_version_id: str, *, actor: str = "research-supervisor"):
    before_effects = _snapshot_side_effects(world)
    before_case = opened.json()
    rejected = action(
        client,
        opened,
        "link_research",
        actor=actor,
        report_version_id=report_version_id,
    )
    assert rejected.status_code == 409
    assert rejected.json()["code"] == "DECISION_RESEARCH_UNAVAILABLE"
    after_case = client.get(f"{CASES}/{before_case['id']}", headers=identity(actor)).json()
    assert after_case["version"] == before_case["version"]
    assert after_case["state"] == before_case["state"] == "opened"
    assert after_case["linked_research"] is None
    assert _snapshot_side_effects(world) == before_effects


@pytest.mark.parametrize("case_mode", ["opposite_short_for_long", "opposite_long_for_exit", "hold_recommendation", "contradictory_rec_action"])
def test_opposite_direction_and_hold_reports_are_excluded_and_rejected_at_link(platform, case_mode):
    client, world = platform
    now = utc_now()
    if case_mode == "opposite_short_for_long":
        seeder = CustomResearchSeeder(
            client,
            world,
            support_payload=_support_payload(now, direction="short", supported_decision_types=["exit", "decrease"]),
            report_type="exit",
            recommendation_action="exit",
        )
        decision_type = "increase"
    elif case_mode == "opposite_long_for_exit":
        seeder = CustomResearchSeeder(
            client,
            world,
            support_payload=_support_payload(now, direction="long", supported_decision_types=["entry", "increase"]),
            report_type="initial",
            recommendation_action="entry",
        )
        decision_type = "exit"
    elif case_mode == "hold_recommendation":
        seeder = CustomResearchSeeder(
            client,
            world,
            support_payload=_support_payload(now, direction="long", supported_decision_types=["entry", "increase"]),
            report_type="update",
            recommendation_action="hold",
        )
        decision_type = "increase"
    else:
        seeder = CustomResearchSeeder(
            client,
            world,
            support_payload=_support_payload(now, direction="long", supported_decision_types=["entry", "increase"]),
            report_type="update",
            recommendation_action="exit",
        )
        decision_type = "increase"

    report = publish_research(seeder, instrument="2330")
    opened = _open_decision_case(client, "model", instrument="2330", decision_type=decision_type)
    assert opened.json()["formal_research"] == []
    _assert_link_rejected_no_side_effects(client, world, opened, report["report_version_id"])


def test_exit_research_can_support_an_exit_but_not_an_increase(platform):
    client, world = platform
    seeder = CustomResearchSeeder(
        client, world, support_payload=_support_payload(utc_now(), direction="short"),
        report_type="exit", recommendation_action="exit",
    )
    report = publish_research(seeder)
    increase = _open_decision_case(client, "model", decision_type="increase")
    assert increase.json()["formal_research"] == []
    exiting = _open_decision_case(client, "model", decision_type="exit")
    match, = exiting.json()["formal_research"]
    assert match["report_version_id"] == report["report_version_id"]
    linked = action(
        client, exiting, "link_research", actor="research-supervisor", report_version_id=report["report_version_id"],
    )
    assert linked.status_code == 200
    assert linked.json()["linked_research"] == match


@pytest.mark.parametrize("assumption_case", ["expired", "invalidated", "not_yet_valid"])
def test_expired_or_invalidated_assumptions_exclude_report_even_while_report_is_valid(platform, assumption_case):
    client, world = platform
    now = utc_now()
    if assumption_case == "expired":
        payload = _support_payload(now, assumption_valid_until_offset=timedelta(minutes=-5))
    elif assumption_case == "invalidated":
        payload = _support_payload(now, assumption_status="invalidated")
    else:
        payload = _support_payload(now, assumption_valid_from_offset=timedelta(hours=2))
    report = publish_research(CustomResearchSeeder(client, world, support_payload=payload), instrument="2330")
    opened = _open_decision_case(client, "model", instrument="2330", decision_type="increase")
    assert opened.json()["formal_research"] == []
    _assert_link_rejected_no_side_effects(client, world, opened, report["report_version_id"])


@pytest.mark.parametrize("gap_case", [
    "bare_no_support_scope",
    "empty_assumptions",
    "undisclosed_risk",
    "empty_risks",
    "service_code_mismatch",
    "policy_version_mismatch",
    "future_as_of",
    "duplicate_conflicting_support",
    "member_excluded_from_reusable_kinds",
])
def test_missing_or_incomplete_support_scope_stays_ineligible_and_preserves_supplement(platform, gap_case):
    client, world = platform
    now = utc_now()
    extra = None
    decision_kind = "model"
    if gap_case == "bare_no_support_scope":
        seeder = Seeder(client, world)
    else:
        if gap_case == "empty_assumptions":
            payload = {**_support_payload(now), "assumptions": []}
        elif gap_case == "undisclosed_risk":
            payload = _support_payload(now, risk_status="pending")
        elif gap_case == "empty_risks":
            payload = {**_support_payload(now), "risks": []}
        elif gap_case == "service_code_mismatch":
            payload = _support_payload(now, service_codes=["OTHER_SERVICE"])
        elif gap_case == "policy_version_mismatch":
            payload = _support_payload(now, policy_version="audience-old-v0")
        elif gap_case == "future_as_of":
            payload = _support_payload(now, as_of_offset=timedelta(hours=1))
        elif gap_case == "duplicate_conflicting_support":
            payload = _support_payload(now)
            extra = _support_payload(now, direction="short", supported_decision_types=["exit"])
        else:
            payload = _support_payload(now, reusable_kinds=["model"])
            decision_kind = "member"
        seeder = CustomResearchSeeder(client, world, support_payload=payload, extra_support_payload=extra)

    report = publish_research(seeder, instrument="2330")
    actor = "analyst" if decision_kind == "member" else "research-supervisor"
    opened = _open_decision_case(client, decision_kind, instrument="2330", decision_type="increase", actor=actor)
    _assert_unavailable_then_supplement(client, world, opened, report["report_version_id"], actor=actor)


def _assert_unavailable_then_supplement(client, world, opened, version_id, *, actor="research-supervisor"):
    _assert_link_rejected_no_side_effects(client, world, opened, version_id, actor=actor)
    assert opened.json()["formal_research"] == []
    supplemented = action(client, opened, "supplement", actor=actor, reason="缺可核實支持範圍，改走補研")
    assert supplemented.status_code == 200, supplemented.text
    assert supplemented.json()["state"] == "handed_off"
    assert supplemented.json()["linked_research"] is None
    assert supplemented.json()["review_case_id"]
    assert len(world.modules["M05"].repository.snapshot().candidates) == 2  # publish_research + supplement
    assert len(world.modules["M06"].repository.snapshot().cases) == 2


def test_valid_shared_research_reused_by_model_and_multiple_members_persists_across_sqlite_restart(tmp_path, monkeypatch):
    db_path = tmp_path / "ux5-shared-research.sqlite"
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", str(db_path))

    runtime_one = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime_one)) as client_one:
        world = runtime_one.decision_inbox._find_research.__self__.world
        now = utc_now()
        payload = _support_payload(now, direction="long", supported_decision_types=["entry", "increase"])
        report = publish_research(CustomResearchSeeder(client_one, world, support_payload=payload), instrument="2330")

        # Register a second distinct member portfolio binding under the same tenant.
        inbox = world.service("M05", "delivery_decisions")
        base_binding = inbox.intake._member_lookup.lookup(world.tenant_id, "MEMBER-SYN-01")
        second_customer_id = str(uuid4())
        second_binding = MemberPortfolioBinding(
            tenant_id=world.tenant_id,
            member_portfolio_ref="MEMBER-SYN-02",
            member_id=str(uuid4()),
            customer_id=second_customer_id,
            approved_agent_ref=base_binding.approved_agent_ref,
            approved_agent_version=base_binding.approved_agent_version,
            authorization_id=str(uuid4()),
            authorization_version=1,
            profile_id=str(uuid4()),
            profile_version=1,
            entitlement_id=str(uuid4()),
            entitlement_version=1,
            authorization_active=True,
            entitlement_active=True,
            effective_from=now - timedelta(days=1),
            effective_until=None,
        )
        inbox.intake._member_lookup = SyntheticMemberPortfolioLookup((base_binding, second_binding), world)
        inbox.intake._member_research_grants[(world.tenant_id, "MEMBER-SYN-02")] = frozenset({
            str(PERSONAS_BY_KEY["analyst"].id),
            str(PERSONAS_BY_KEY["research-supervisor"].id),
        })

        # Model decision links the shared report.
        model_opened = _open_decision_case(client_one, "model", instrument="2330", decision_type="increase")
        (expected_item,) = model_opened.json()["formal_research"]
        assert expected_item["report_version_id"] == report["report_version_id"]
        assert expected_item["publication_id"] == report["publication_id"]
        model_linked = action(
            client_one,
            model_opened,
            "link_research",
            actor="research-supervisor",
            report_version_id=report["report_version_id"],
            reason="方向、假設、時點、風險與受眾完全支持模型增持決策",
        )
        assert model_linked.status_code == 200, model_linked.text

        # First member decision reuses the exact same shared report version.
        member_a_opened = _open_decision_case(client_one, "member", instrument="2330", decision_type="entry", actor="analyst")
        assert member_a_opened.json()["formal_research"] == [expected_item]
        member_a_linked = action(
            client_one,
            member_a_opened,
            "link_research",
            actor="analyst",
            report_version_id=report["report_version_id"],
            reason="會員 A 決策引用同一共用研究版本",
        )
        assert member_a_linked.status_code == 200, member_a_linked.text

        # Second member decision reuses the exact same shared report version.
        member_b_event = _template_event(client_one, "member")
        member_b_event["instrument"] = {"market": "TWSE", "instrument_code": "2330"}
        member_b_event["before"] = []
        member_b_event["after"] = [{"instrument": member_b_event["instrument"], "weight_pct": "6"}]
        member_b_event["decision_type"] = "entry"
        member_b_event["portfolio"] = {
            **member_b_event["portfolio"],
            "portfolio_ref": "MEMBER-SYN-02",
            "owner_ref": second_customer_id,
        }
        member_b_asset = world.register_asset(
            "member-b-evidence",
            content="member b synthetic decision evidence",
            classification="customer_confidential",
            customer_id=second_customer_id,
            asset_id=str(uuid4()),
        )
        member_b_event["evidence"] = [{"asset_id": member_b_asset.asset_id, "sha256": member_b_asset.sha256}]
        accepted_b = post_event(client_one, member_b_event)
        assert accepted_b.status_code == 202, accepted_b.text
        member_b_taken = action(
            client_one,
            client_one.get(f"{CASES}/{accepted_b.json()['decision_case_id']}", headers=identity("analyst")),
            "take",
            actor="analyst",
        )
        member_b_opened = client_one.get(f"{CASES}/{member_b_taken.json()['id']}", headers=identity("analyst"))
        assert member_b_opened.json()["formal_research"] == [expected_item]
        member_b_linked = action(
            client_one,
            member_b_opened,
            "link_research",
            actor="analyst",
            report_version_id=report["report_version_id"],
            reason="會員 B 決策引用同一共用研究版本",
        )
        assert member_b_linked.status_code == 200, member_b_linked.text

        linked_ids = {
            model_linked.json()["id"]: model_linked.json()["linked_research"],
            member_a_linked.json()["id"]: member_a_linked.json()["linked_research"],
            member_b_linked.json()["id"]: member_b_linked.json()["linked_research"],
        }
        assert all(item == expected_item for item in linked_ids.values())
        assert len({
            model_linked.json()["review_case_id"],
            member_a_linked.json()["review_case_id"],
            member_b_linked.json()["review_case_id"],
        }) == 3

        # Verify audit events carry exact version lineage while outbox payload respects closed schema.
        snapshot = inbox.repository.snapshot()
        link_audits = [row for row in snapshot.audit_events if row["action"] == "link_research"]
        assert len(link_audits) == 3
        for audit in link_audits:
            assert audit["linked_report_version_id"] == report["report_version_id"]
            assert audit["linked_publication_id"] == report["publication_id"]
            assert audit["linked_report_content_sha256"] == expected_item["report_content_sha256"]
        event_schema = json.loads((ROOT / "events/schemas/decision.case_changed.v1.schema.json").read_text(encoding="utf-8"))
        event_validator = Draft202012Validator(event_schema, format_checker=FormatChecker())
        for outbox_event in snapshot.outbox.values():
            if outbox_event["aggregate_id"] in linked_ids:
                event_validator.validate(outbox_event)

    # Restart runtime from SQLite and verify exact persisted linked_research & closed OpenAPI schema.
    runtime_two = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime_two)) as client_two:
        schemas = yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))["components"]["schemas"]
        case_validator = Draft202012Validator(
            {"$ref": "#/components/schemas/DecisionCase", "components": {"schemas": schemas}},
            format_checker=FormatChecker(),
        )
        for case_id, expected_linked in linked_ids.items():
            reloaded = client_two.get(f"{CASES}/{case_id}", headers=identity("research-supervisor"))
            assert reloaded.status_code == 200
            assert reloaded.json()["linked_research"] == expected_linked
            case_validator.validate(reloaded.json())


def test_model_scoped_decision_research_reusable_only_by_same_model_portfolio(platform, monkeypatch):
    client, world = platform
    now = utc_now()
    # Create a model-scoped report via the real research workbench + publication path.
    opened_origin = _open_decision_case(client, "model", instrument="2330", decision_type="increase")
    supplemented = action(client, opened_origin, "supplement", actor="research-supervisor")
    assigned = action(
        client,
        supplemented,
        "assign_research",
        actor="research-supervisor",
        analyst_id=str(PERSONAS_BY_KEY["analyst"].id),
    )
    assert assigned.status_code == 200
    # Supply a synthetic scope at the draft input, before the real M07 reviews,
    # signature and M08 projection. Never rewrite a verified manifest in place.
    support_asset = world.register_asset(
        "model-scoped-support-scope",
        content=json.dumps(_support_payload(now, policy_version="audience-ux4-v1")),
        classification="research_confidential",
    )
    reports = world.service("M07", "service")
    create_version = reports.create_report_version

    def create_with_support(context, report_id, body, **kwargs):
        if kwargs.get("research_intake_only"):
            body = {**body, "evidence_snapshot_asset_ids": [*body["evidence_snapshot_asset_ids"], support_asset.asset_id]}
        return create_version(context, report_id, body, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(reports, "create_report_version", create_with_support)
        formal_report = publish_decision(client, world, assigned.json(), SERVICE_CODE)

    # Same model portfolio MODEL-SYN-01 CAN see and link it.
    same_model_opened = _open_decision_case(client, "model", instrument="2330", decision_type="increase")
    assert [row["report_version_id"] for row in same_model_opened.json()["formal_research"]] == [formal_report["id"]]

    # Member case cannot see model-scoped research.
    member_opened = _open_decision_case(client, "member", instrument="2330", decision_type="entry", actor="analyst")
    assert member_opened.json()["formal_research"] == []

    # A different model portfolio cannot see MODEL-SYN-01's scoped research either.
    from modules.decision.intake import PortfolioSource

    inbox = world.service("M05", "delivery_decisions")
    origin_case_obj = inbox.repository.read(lambda store: store.cases[same_model_opened.json()["id"]])
    other_model = PortfolioSource(
        world.tenant_id,
        origin_case_obj.source.integration_actor_id,
        "model",
        "MODEL-SYN-02",
        "AGENT-SYN-MODEL-02",
        "INVESTMENT-COMPANY-SYN",
        "POOL-SYN-02",
    )
    inbox.intake._sources[(world.tenant_id, "MODEL-SYN-02")] = other_model
    other_case_obj = deepcopy(origin_case_obj)
    other_case_obj.source = other_model
    assert inbox._find_research(other_case_obj, utc_now()) == []
    linked = action(
        client, same_model_opened, "link_research", actor="research-supervisor", report_version_id=formal_report["id"],
    )
    assert linked.status_code == 200
    assert linked.json()["linked_research"]["report_version_id"] == formal_report["id"]


@pytest.mark.parametrize("invalidation", [
    "publication_withdrawn",
    "signature_revoked_before_relay",
    "signature_revoked_after_relay",
    "report_version_superseded",
    "recommendation_version_superseded",
    "recommendation_digest_changed",
    "channel_text_changed",
    "evidence_replaced",
    "clock_past_assumption_expiry",
])
def test_post_listing_invalidation_rejects_link_research_with_zero_handoff_side_effects(platform, invalidation):
    client, world = platform
    now = utc_now()
    support_payload = _support_payload(
        now,
        assumption_valid_until_offset=timedelta(minutes=10),
        valid_until_offset=timedelta(days=25),
    )
    seeder = CustomResearchSeeder(client, world, support_payload=support_payload)
    report = publish_research(seeder, instrument="2330")

    opened = _open_decision_case(client, "model", instrument="2330", decision_type="increase")
    assert [row["report_version_id"] for row in opened.json()["formal_research"]] == [report["report_version_id"]]

    publication = seeder.call("analyst", "GET", f"/publications/{report['publication_id']}").body
    if invalidation == "publication_withdrawn":
        withdrawn = seeder.call(
            "analyst-reviewer",
            "POST",
            f"/publications/{report['publication_id']}/withdrawal",
            {
                "reason_code": "material_correction_needed",
                "evidence_asset_id": seeder.asset("withdrawal evidence").asset_id,
                "notify_recipients": True,
                "notice_template_version": "withdraw-v1",
            },
            etag=f'"{publication["version"]}"',
        )
        assert withdrawn.status == 200
    elif invalidation in {"signature_revoked_before_relay", "signature_revoked_after_relay"}:
        revoked = seeder.call(
            "compliance-supervisor",
            "POST",
            f"/signatures/{publication['signature_id']}/revocation",
            {
                "reason_code": "post_listing_revocation",
                "evidence_asset_id": seeder.asset("sig revocation evidence").asset_id,
                "effective_at": iso(now),
                "notify_recipients": True,
            },
            etag='"1"',
        )
        assert revoked.status == 201
        if invalidation == "signature_revoked_after_relay":
            world.tick()
    elif invalidation == "report_version_superseded":
        current_report = seeder.call("analyst", "GET", f"/reports/{report['report_id']}")
        current_version = seeder.call("analyst", "GET", f"/report-versions/{report['report_version_id']}").body
        new_body = seeder.asset("replacement report body", content="修訂版報告內容（合成）")
        new_rec_id = str(uuid4())
        created = seeder.call(
            "analyst",
            "POST",
            f"/reports/{report['report_id']}/versions",
            {
                "source_candidate_id": report["candidate_id"],
                "source_artifact_ref": current_version["source_artifact_ref"],
                "report_asset_id": new_body.asset_id,
                "report_content_sha256": new_body.sha256,
                "evidence_snapshot_asset_ids": [seeder.asset("replacement support").asset_id],
                "recommendation_version_ids": [new_rec_id],
                "channel_texts": [{
                    "channel": "legendflow",
                    "locale": "zh-TW",
                    "body": "修訂版訊號（合成）",
                    "body_sha256": sha256_text("修訂版訊號（合成）"),
                    "template_version": "template-2026.11",
                    "recommendation_version_ids": [new_rec_id],
                }],
                "audience_policy": current_version["audience_policy"],
                "valid_from": iso(now),
                "valid_until": iso(now + timedelta(days=30)),
                "supersedes_version_id": report["report_version_id"],
            },
            etag=current_report.etag,
        )
        assert created.status == 201
    elif invalidation == "recommendation_version_superseded":
        rec_update = seeder.call(
            "analyst",
            "POST",
            f"/recommendation-series/{report['series_id']}/versions",
            {
                "action": "update",
                "rationale": "更新建議目標並取代舊版（合成）",
                "supporting_report_version_ids": [report["report_version_id"]],
                "valid_from": iso(now),
                "valid_until": iso(now + timedelta(days=30)),
                "source_candidate_id": report["candidate_id"],
                "supersedes_version_id": report["recommendation_version_id"],
            },
            etag='"2"',
        )
        assert rec_update.status == 201
    elif invalidation == "recommendation_digest_changed":
        def change_digest(state):
            rec = state.versions[world.tenant_id, report["recommendation_version_id"]]
            rec.content_sha256 = sha256_text("different recommendation")

        world.modules["M08"].repository.atomic(change_digest)
    elif invalidation == "channel_text_changed":
        def change_text(state):
            version = state.versions[world.tenant_id, report["report_version_id"]]
            version.channel_texts = [{**version.channel_texts[0], "body": "different signal"}]

        world.modules["M07"].repository.atomic(change_text)
    elif invalidation == "evidence_replaced":
        version = world.modules["M07"].repository.snapshot().versions[world.tenant_id, report["report_version_id"]]
        asset_id, = version.evidence_snapshot_asset_ids
        # A self-consistent replacement is still different from M07's stored object.
        content = json.dumps(_support_payload(now, assumption_valid_until_offset=timedelta(days=5)))
        world.assets[asset_id] = replace(world.assets[asset_id], content=content, sha256=sha256_text(content))
    else:
        # Advance inbox clock past the assumption's valid_until (+10 minutes).
        inbox = world.service("M05", "delivery_decisions")
        inbox._clock = lambda: now + timedelta(minutes=15)

    _assert_link_rejected_no_side_effects(client, world, opened, report["report_version_id"])
    refreshed = client.get(f"{CASES}/{opened.json()['id']}", headers=identity("research-supervisor"))
    assert refreshed.json()["formal_research"] == []


@pytest.mark.parametrize("when", ["after_expiry", "before_first_lookup"])
def test_reregistered_evidence_cannot_extend_a_signed_assumption(platform, when):
    client, world = platform
    now = utc_now()
    payload = _support_payload(now, assumption_valid_until_offset=timedelta(minutes=10))
    report = publish_research(CustomResearchSeeder(client, world, support_payload=payload))
    version_id = report["report_version_id"]
    inbox = world.service("M05", "delivery_decisions")
    if when == "after_expiry":
        listed = _open_decision_case(client, "model")
        assert [row["report_version_id"] for row in listed.json()["formal_research"]] == [version_id]
        path = f"{CASES}/{listed.json()['id']}"
        inbox._clock = lambda: now + timedelta(minutes=15)
        assert client.get(path, headers=identity("research-supervisor")).json()["formal_research"] == []

    version = world.modules["M07"].repository.snapshot().versions[world.tenant_id, version_id]
    asset_id, = version.evidence_snapshot_asset_ids
    original = world.assets[asset_id]
    doc = json.loads(original.content)
    doc["assumptions"][0]["valid_until"] = iso(now + timedelta(days=5))
    replacement = world.register_asset(original.label, asset_id=asset_id, content=json.dumps(doc))
    assert replacement.sha256 != original.sha256
    assert world.service("M07", "service").assets.sha256_of(world.tenant_id, asset_id) == replacement.sha256

    if when == "after_expiry":
        opened = client.get(path, headers=identity("research-supervisor"))
    else:
        opened = _open_decision_case(client, "model")
    _assert_unavailable_then_supplement(client, world, opened, version_id)


@pytest.mark.parametrize("stage", ["freeze", "signature_verification"])
def test_missing_evidence_cannot_be_backfilled_at_lookup(platform, stage):
    client, world = platform

    class MissingEvidenceSeeder(CustomResearchSeeder):
        def call(self, persona, method, path, body=None, **kwargs):
            freezing = stage == "freeze" and path.endswith("/freeze")
            verifying = stage == "signature_verification" and path == "/webhooks/analyst-signatures"
            if freezing or verifying:
                version_id = path.split("/")[-2] if freezing else body["report_version_id"]
                version = world.modules["M07"].repository.snapshot().versions[world.tenant_id, version_id]
                asset_id, = version.evidence_snapshot_asset_ids
                # M07 still has the ID and digest, but the bytes are unavailable
                # during this step. A later read cannot establish the original.
                evidence = world.assets.pop(asset_id)
                try:
                    return super().call(persona, method, path, body, **kwargs)
                finally:
                    world.assets[asset_id] = evidence
            return super().call(persona, method, path, body, **kwargs)

    report = publish_research(MissingEvidenceSeeder(client, world, support_payload=_support_payload(utc_now())))
    assert report["stage"] == "published"
    opened = _open_decision_case(client, "model")
    _assert_unavailable_then_supplement(client, world, opened, report["report_version_id"])


def test_cross_tenant_and_private_member_research_isolation_and_tampered_asset(platform):
    client, world = platform
    now = utc_now()
    support_payload = _support_payload(now, direction="long", supported_decision_types=["entry", "increase"])

    # 1. Cross-tenant published report cannot be seen or linked.
    foreign_report = publish_research(CustomResearchSeeder(client, world, support_payload=support_payload), instrument="2330")
    foreign_tenant = str(uuid4())
    for module_id in ("M05", "M07", "M08"):
        repo = world.modules[module_id].repository

        def move_tenant(state, m_id=module_id):
            if m_id == "M05":
                cand = state.candidates.pop((world.tenant_id, foreign_report["candidate_id"]))
                cand.tenant_id = foreign_tenant
                state.candidates[(foreign_tenant, cand.id)] = cand
                for table_name in ("candidates_by_event", "candidate_event_fingerprints", "candidate_lineage_head"):
                    table = getattr(state, table_name)
                    for key in [k for k in table if k[0] == world.tenant_id]:
                        if table_name == "candidate_event_fingerprints":
                            if key[2] == cand.external_event_id:
                                table[(foreign_tenant, key[1], key[2])] = table.pop(key)
                        elif table[key] == cand.id:
                            table[(foreign_tenant, key[1], key[2])] = table.pop(key)
            elif m_id == "M07":
                rep = state.reports.pop((world.tenant_id, foreign_report["report_id"]))
                rep.tenant_id = foreign_tenant
                state.reports[(foreign_tenant, rep.id)] = rep
                ver = state.versions.pop((world.tenant_id, foreign_report["report_version_id"]))
                ver.tenant_id = foreign_tenant
                state.versions[(foreign_tenant, ver.id)] = ver
                sig = state.signatures.pop((world.tenant_id, ver.signature_id))
                sig.tenant_id = foreign_tenant
                state.signatures[(foreign_tenant, sig.id)] = sig
            else:
                vr = state.verified_reports.pop((world.tenant_id, foreign_report["report_version_id"]))
                vr.tenant_id = foreign_tenant
                state.verified_reports[(foreign_tenant, vr.report_version_id)] = vr
                pub = state.publications.pop((world.tenant_id, foreign_report["publication_id"]))
                pub.tenant_id = foreign_tenant
                state.publications[(foreign_tenant, pub.id)] = pub
                state.publications_by_version.pop((world.tenant_id, foreign_report["recommendation_version_id"]), None)
                state.publications_by_version[(foreign_tenant, foreign_report["recommendation_version_id"])] = pub.id
                snap = state.snapshots.pop((world.tenant_id, pub.audience_snapshot_id))
                snap.tenant_id = foreign_tenant
                state.snapshots[(foreign_tenant, snap.id)] = snap
                rec = state.versions.pop((world.tenant_id, foreign_report["recommendation_version_id"]))
                rec.tenant_id = foreign_tenant
                state.versions[(foreign_tenant, rec.id)] = rec
                ser = state.series.pop((world.tenant_id, foreign_report["series_id"]))
                ser.tenant_id = foreign_tenant
                state.series[(foreign_tenant, ser.id)] = ser
                if state.series_by_code.get((world.tenant_id, ser.series_code)) == ser.id:
                    state.series_by_code.pop((world.tenant_id, ser.series_code))
                    state.series_by_code[(foreign_tenant, ser.series_code)] = ser.id

        repo.atomic(move_tenant)

    model_opened = _open_decision_case(client, "model", instrument="2330", decision_type="increase")
    assert model_opened.json()["formal_research"] == []
    _assert_link_rejected_no_side_effects(client, world, model_opened, foreign_report["report_version_id"])

    # 2. Private customer_confidential report asset cannot be promoted/linked as shared research.
    private_report = publish_research(CustomResearchSeeder(client, world, support_payload=support_payload), instrument="2330")
    private_version = world.modules["M07"].repository.snapshot().versions[(world.tenant_id, private_report["report_version_id"])]
    world.assets[private_version.report_asset_id] = replace(
        world.assets[private_version.report_asset_id],
        classification="customer_confidential",
        customer_id=str(uuid4()),
    )
    assert client.get(f"{CASES}/{model_opened.json()['id']}", headers=identity("research-supervisor")).json()["formal_research"] == []
    _assert_link_rejected_no_side_effects(client, world, model_opened, private_report["report_version_id"])

    # 3. Private member decision_scope created via member supplement -> publish_decision is never shared.
    member_opened = _open_decision_case(client, "member", instrument="2330", decision_type="entry", actor="analyst")
    member_sup = action(client, member_opened, "supplement", actor="analyst")
    member_assigned = action(
        client,
        member_sup,
        "assign_research",
        actor="research-supervisor",
        analyst_id=str(PERSONAS_BY_KEY["analyst"].id),
    )
    assert member_assigned.status_code == 200
    member_formal = publish_decision(client, world, member_assigned.json(), SERVICE_CODE)
    assert client.get(f"{CASES}/{model_opened.json()['id']}", headers=identity("research-supervisor")).json()["formal_research"] == []
    _assert_link_rejected_no_side_effects(client, world, model_opened, member_formal["id"])
    assert world.modules["M05"].repository.snapshot().candidates[
        (world.tenant_id, member_assigned.json()["candidate_id"])
    ].license_scope_ref == MEMBER_REVIEW_SCOPE

    # 4. Tampered asset content fails hash verification and cannot be linked.
    valid_report = publish_research(CustomResearchSeeder(client, world, support_payload=support_payload), instrument="2330")
    version_obj = world.modules["M07"].repository.snapshot().versions[(world.tenant_id, valid_report["report_version_id"])]
    tampered_id = version_obj.evidence_snapshot_asset_ids[0]
    world.assets[tampered_id] = replace(world.assets[tampered_id], content="tampered-content")
    _assert_link_rejected_no_side_effects(client, world, model_opened, valid_report["report_version_id"])


def test_link_research_auth_expected_version_idempotency_and_outbox_rollback(platform, monkeypatch):
    client, world = platform
    now = utc_now()
    support_payload = _support_payload(now, direction="long", supported_decision_types=["entry", "increase"])
    report = publish_research(CustomResearchSeeder(client, world, support_payload=support_payload), instrument="2330")
    other_report = publish_research(CustomResearchSeeder(client, world, support_payload=support_payload), instrument="2330")

    opened = _open_decision_case(client, "model", instrument="2330", decision_type="increase", actor="analyst")
    case_id = opened.json()["id"]
    case_url = f"{CASES}/{case_id}"

    # Wrong role (reviewer cannot mutate) and wrong owner (analyst-2 cannot mutate analyst's opened case).
    assert action(
        client, opened, "link_research", actor="analyst-reviewer", report_version_id=report["report_version_id"],
    ).status_code == 403
    assert action(
        client, opened, "link_research", actor="analyst-2", report_version_id=report["report_version_id"],
    ).status_code == 403

    # Cross-tenant staff principal cannot view or link case (404).
    foreign = replace(PERSONAS_BY_KEY["analyst"].principal(), tenant_id=uuid4())

    class ForeignTenantAuth(SyntheticAuthenticator):
        def authenticate(self, request):
            if request.headers.get("authorization") == "test-foreign-tenant":
                return foreign
            return super().authenticate(request)

    with monkeypatch.context() as patch:
        patch.setattr(client.app.state.runtime, "authenticator", ForeignTenantAuth())
        assert client.get(case_url, headers={"Authorization": "test-foreign-tenant"}).status_code == 404
        assert client.post(
            f"{case_url}/actions",
            headers={"Authorization": "test-foreign-tenant", "If-Match": opened.headers["etag"], "Idempotency-Key": "foreign-link"},
            json={"action": "link_research", "reason": "cross-tenant", "report_version_id": report["report_version_id"]},
        ).status_code == 404

    # Missing If-Match (428) and stale If-Match (412).
    assert client.post(
        f"{case_url}/actions",
        headers={**identity("analyst"), "Idempotency-Key": "missing-if-match"},
        json={"action": "link_research", "reason": "no etag", "report_version_id": report["report_version_id"]},
    ).status_code == 428
    assert client.post(
        f"{case_url}/actions",
        headers={**identity("analyst"), "If-Match": '"999"', "Idempotency-Key": "stale-if-match"},
        json={"action": "link_research", "reason": "stale etag", "report_version_id": report["report_version_id"]},
    ).status_code == 412

    # Outbox write failure rolls back the SQLite transaction atomically.
    inbox = world.service("M05", "delivery_decisions")
    before_repo = inbox.repository.snapshot()
    connection = inbox.repository._connection

    def deny_outbox(operation, table, column, database, trigger):
        if operation == sqlite3.SQLITE_INSERT and table == "m05_decision_outbox":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    connection.set_authorizer(deny_outbox)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            inbox.act(
                PERSONAS_BY_KEY["analyst"].principal(),
                case_id,
                {"action": "link_research", "reason": "rollback check", "report_version_id": report["report_version_id"]},
                int(opened.headers["etag"].strip('"')),
                "link-rollback-key",
                str(uuid4()),
            )
    finally:
        connection.set_authorizer(None)
    assert inbox.repository.snapshot() == before_repo

    # Valid link_research succeeds, idempotent replay succeeds even after withdrawal, and key reuse with different body is 409.
    link_key = "stable-link-research-key"
    linked = action(
        client,
        opened,
        "link_research",
        actor="analyst",
        key=link_key,
        report_version_id=report["report_version_id"],
        reason="正常連結有效共用研究",
    )
    assert linked.status_code == 200
    assert linked.json()["state"] == "handed_off"
    assert linked.json()["linked_research"]["report_version_id"] == report["report_version_id"]

    # Conflict on same key with different report_version_id.
    conflict = action(
        client,
        opened,
        "link_research",
        actor="analyst",
        key=link_key,
        report_version_id=other_report["report_version_id"],
        reason="正常連結有效共用研究",
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "DECISION_IDEMPOTENCY_CONFLICT"

    # Withdraw publication after linking; idempotent replay still returns the original receipt cleanly.
    pub = Seeder(client, world).call("analyst", "GET", f"/publications/{report['publication_id']}").body
    Seeder(client, world).call(
        "analyst-reviewer",
        "POST",
        f"/publications/{report['publication_id']}/withdrawal",
        {
            "reason_code": "post_link_withdrawal",
            "evidence_asset_id": world.register_asset("post-link-withdraw").asset_id,
            "notify_recipients": True,
            "notice_template_version": "withdraw-v1",
        },
        etag=f'"{pub["version"]}"',
    )
    replayed = action(
        client,
        opened,
        "link_research",
        actor="analyst",
        key=link_key,
        report_version_id=report["report_version_id"],
        reason="正常連結有效共用研究",
    )
    assert replayed.status_code == 200
    assert replayed.headers["idempotency-replayed"] == "true"
    assert replayed.json() == linked.json()


@pytest.mark.parametrize("malformed_sibling", [
    '{"kind": "shared_research_support_scope", "instrument": {"market": "TWSE", "instrument_code": "2330"}',
    '[{"kind":"shared_research_support_scope","direction":"short"}',
    r'[{"k\u0069nd":"shared\u005Fresearch_support_scope","direction":"short"}',
], ids=["truncated_object", "truncated_array", "escaped_truncated_array"])
def test_malformed_support_scope_fails_closed_even_with_valid_sibling(platform, malformed_sibling):
    client, world = platform
    now = utc_now()
    valid_payload = _support_payload(now, direction="long", supported_decision_types=["entry", "increase"])
    report = publish_research(
        CustomResearchSeeder(client, world, support_payload=valid_payload, extra_support_payload=malformed_sibling),
        instrument="2330",
    )
    opened = _open_decision_case(client, "model", instrument="2330", decision_type="increase")
    assert opened.json()["formal_research"] == []
    _assert_link_rejected_no_side_effects(client, world, opened, report["report_version_id"])


def test_conflicting_direction_keys_cannot_override_each_other(platform):
    client, world = platform
    payload = json.dumps(_support_payload(utc_now()))
    ambiguous = '{"direction":"short",' + payload[1:]
    report = publish_research(CustomResearchSeeder(client, world, support_payload=ambiguous))
    opened = _open_decision_case(client, "model")
    assert opened.json()["formal_research"] == []
    _assert_link_rejected_no_side_effects(client, world, opened, report["report_version_id"])


def test_escaped_support_kind_cannot_hide_conflicting_direction_keys(platform):
    client, world = platform
    now = utc_now()
    opposite = json.dumps(_support_payload(now, direction="short"))
    escaped = opposite.replace("shared_research_support_scope", r"\u0073hared_research_support_scope")
    ambiguous = '{"direction":"long",' + escaped[1:]
    report = publish_research(
        CustomResearchSeeder(client, world, support_payload=_support_payload(now), extra_support_payload=ambiguous),
    )
    opened = _open_decision_case(client, "model")
    _assert_unavailable_then_supplement(client, world, opened, report["report_version_id"])


@pytest.mark.parametrize("attachment", [
    {"kind": "analyst_note", "summary": "一般研究附件"},
    '[{"kind":"reference","source":"valuation"}]',
    "[附註] 估值資料",
], ids=["object", "array", "text"])
def test_valid_escaped_scope_and_ordinary_attachments_remain_linkable(platform, attachment):
    client, world = platform
    payload = json.dumps(_support_payload(utc_now())).replace('"kind": "shared', r'"k\u0069nd": "\u0073hared')
    report = publish_research(
        CustomResearchSeeder(client, world, support_payload=payload, extra_support_payload=attachment),
    )
    opened = _open_decision_case(client, "model")
    match, = opened.json()["formal_research"]
    assert match["report_version_id"] == report["report_version_id"]
    linked = action(client, opened, "link_research", actor="research-supervisor", report_version_id=report["report_version_id"])
    assert linked.status_code == 200
    assert linked.json()["linked_research"] == match


def test_multi_instrument_report_requires_target_recommendation_publication(platform):
    client, world = platform
    rec_2317_id = str(uuid4())
    other = {"market": "TWSE", "instrument_code": "2317", "instrument_type": "equity"}

    class TwoInstrumentSeeder(CustomResearchSeeder):
        def call(self, persona, method, path, body=None, **kwargs):
            if method == "POST" and path == "/reports":
                body = {**body, "instrument_refs": [*body["instrument_refs"], other]}
            elif method == "POST" and path.startswith("/reports/") and path.endswith("/versions"):
                ids = [*body["recommendation_version_ids"], rec_2317_id]
                body = {**body, "recommendation_version_ids": ids,
                        "channel_texts": [{**body["channel_texts"][0], "recommendation_version_ids": ids}]}
            elif method == "POST" and path == "/recommendation-series":
                self.other_series = super().call(persona, method, path, {**body, "instrument_ref": other}, **kwargs)
            elif method == "POST" and path.startswith("/recommendation-series/") and path.endswith("/versions"):
                super().call(
                    persona, method, f"/recommendation-series/{self.other_series.body['id']}/versions",
                    {**body, "client_version_id": rec_2317_id}, etag=self.other_series.etag,
                )
            return super().call(persona, method, path, body, **kwargs)

    report = publish_research(TwoInstrumentSeeder(client, world, support_payload=_support_payload(utc_now())))
    repo = world.modules["M08"].repository
    rec_key = world.tenant_id, report["recommendation_version_id"]
    pubs = repo.snapshot().publications_by_version
    pub_2330_id = pubs[rec_key]
    assert pubs[world.tenant_id, rec_2317_id] != pub_2330_id

    # Simulate the interval in which only 2317 has published. Both recommendations
    # and the signed M07 bundle have been created by their normal command handlers.
    def delay_target(state):
        pub_id = state.publications_by_version.pop(rec_key)
        return state.publications.pop((world.tenant_id, pub_id))

    target = repo.atomic(delay_target)
    opened = _open_decision_case(client, "model")
    assert opened.json()["formal_research"] == []
    _assert_link_rejected_no_side_effects(client, world, opened, report["report_version_id"])

    def restore_target(state):
        state.publications[world.tenant_id, pub_2330_id] = target
        state.publications_by_version[rec_key] = pub_2330_id

    repo.atomic(restore_target)
    refreshed = client.get(f"{CASES}/{opened.json()['id']}", headers=identity("research-supervisor"))
    assert len(refreshed.json()["formal_research"]) == 1
    assert refreshed.json()["formal_research"][0]["publication_id"] == pub_2330_id
    linked = action(
        client,
        refreshed,
        "link_research",
        actor="research-supervisor",
        report_version_id=report["report_version_id"],
    )
    assert linked.status_code == 200
    assert linked.json()["linked_research"]["publication_id"] == pub_2330_id
