"""Development-only composition for UC-05 with scoped, synthetic source records."""
from __future__ import annotations

from datetime import timedelta
import os
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import ROOT
from longhao_platform.synthetic_identities import PERSONAS
from longhao_platform.synthetic_world import SyntheticWorld
from longhao_platform.types import utc_now
from modules.pantheon_intake.domain import canonical_hash, wire_time
from modules.pantheon_intake.ports import WebhookSignaturePort

from .http import create_router
from .intake import DecisionIntake, PortfolioSource
from .member_portfolio import MemberPortfolioBinding, MemberPortfolioLookup
from .repository import SQLiteDecisionRepository
from .research import SyntheticResearch
from .service import DecisionInbox


# This is deliberately repository-relative for the synthetic adapter: an
# ordinary local reboot must recover inbox receipts, but development data must
# remain outside the tracked source tree.  Deployments may override it with a
# writable volume through LONGHAO_DECISION_SQLITE_PATH.
DEFAULT_DECISION_DATABASE_PATH = ROOT / ".local" / "longhao" / "m05-decision-inbox.sqlite"


def decision_repository_path() -> str | Path:
    """Return the configured durable path, or the local-adapter default."""
    configured = os.getenv("LONGHAO_DECISION_SQLITE_PATH")
    return configured if configured else DEFAULT_DECISION_DATABASE_PATH


class SyntheticMemberPortfolioLookup:
    def __init__(self, records: tuple[MemberPortfolioBinding, ...]) -> None:
        self._records = {(row.tenant_id, row.member_portfolio_ref): row for row in records}

    def lookup(self, tenant_id: str, member_portfolio_ref: str) -> MemberPortfolioBinding | None:
        return self._records.get((tenant_id, member_portfolio_ref))


def register(
    runtime: PlatformRuntime, world: SyntheticWorld, verifier: WebhookSignaturePort, key_id: str,
    *, member_lookup: MemberPortfolioLookup | None = None, repository: SQLiteDecisionRepository | None = None,
) -> None:
    actor_id = str(uuid5(NAMESPACE_URL, f"longhao:pantheon-adapter:{key_id}"))
    research_team = frozenset(str(persona.id) for persona in PERSONAS if persona.key in {
        "analyst", "analyst-reviewer", "compliance-reviewer", "research-supervisor",
    })
    # Purpose-specific grants are never eligible M05 analyst identities.
    research_team |= frozenset(f"m07:{persona.id}" for persona in PERSONAS
                               if persona.key in {"analyst-signer", "compliance-supervisor"})
    model = PortfolioSource(world.tenant_id, actor_id, "model", "MODEL-SYN-01", "AGENT-SYN-MODEL",
                            "INVESTMENT-COMPANY-SYN", "POOL-SYN-01")
    member_ref = "MEMBER-SYN-01"

    def demo_id(label: str) -> str:
        return str(uuid5(NAMESPACE_URL, f"longhao:{world.tenant_id}:decision-demo:{label}"))

    demo_binding = MemberPortfolioBinding(
        tenant_id=world.tenant_id, member_portfolio_ref=member_ref, member_id=demo_id("member"),
        customer_id=demo_id("customer"), approved_agent_ref="AGENT-SYN-MEMBER", approved_agent_version="1",
        authorization_id=demo_id("authorization"), authorization_version=1, profile_id=demo_id("profile"),
        profile_version=1, entitlement_id=demo_id("entitlement"), entitlement_version=1,
        authorization_active=True, entitlement_active=True,
        effective_from=utc_now() - timedelta(days=1), effective_until=None,
    )
    lookup = member_lookup if member_lookup is not None else SyntheticMemberPortfolioLookup((demo_binding,))

    def evidence_exists(source: PortfolioSource, ref: dict[str, str]) -> bool:
        asset = world.assets.get(ref["asset_id"])
        if (asset is None or asset.asset_id != ref["asset_id"] or asset.sha256 != ref["sha256"]
                or sha256(asset.content.encode()).hexdigest() != asset.sha256):
            return False
        if source.kind == "member":
            return asset.classification == "customer_confidential" and asset.customer_id == source.owner_ref
        return asset.classification == "research_confidential" and asset.customer_id is None

    research = SyntheticResearch(world)
    intake = DecisionIntake([model], evidence_exists, lookup, actor_id, {(world.tenant_id, member_ref): research_team})
    repository = repository or SQLiteDecisionRepository(decision_repository_path())
    inbox = DecisionInbox(
        intake, research.find_shared, research.handoff, research.eligible_analysts, research.assign, repository=repository,
    )
    # Exposed only to the synthetic composition and restart-recovery tests; no
    # HTTP handler reads this attribute as an authority source.
    runtime.decision_inbox = inbox
    runtime.decision_repository = repository
    _seed_inbox(inbox, world, model)
    if member_lookup is None:
        member = PortfolioSource(
            world.tenant_id, actor_id, "member", member_ref, demo_binding.approved_agent_ref,
            demo_binding.customer_id, None, research_team, demo_binding,
        )
        _seed_inbox(inbox, world, member)
    runtime.include_router(create_router(runtime, inbox, verifier, world.tenant_id))


def _seed_inbox(inbox: DecisionInbox, world: SyntheticWorld, source: PortfolioSource) -> None:
    model = source.kind == "model"
    asset = world.register_asset(
        f"decision demo {source.portfolio_ref}",
        classification="research_confidential" if model else "customer_confidential",
        customer_id=None if model else source.owner_ref,
    )
    now = utc_now()
    instrument = {"market": "TWSE", "instrument_code": "2330" if model else "2317"}
    event = {
        "schema_version": "1.0", "event_id": str(uuid5(NAMESPACE_URL, f"longhao:{world.tenant_id}:{source.portfolio_ref}")),
        "event_version": 1, "portfolio": source.reference(), "instrument": instrument, "decision_type": "increase" if model else "entry",
        "rationale": "依模型風險預算增加持倉（合成示例）。" if model else "因應投組集中度調整，提請分析師補研（合成示例）。",
        "data_at": wire_time(now - timedelta(hours=2)), "decided_at": wire_time(now - timedelta(hours=1)),
        "executed_at": wire_time(now - timedelta(minutes=40)) if model else None, "research_at": None,
        "before": [{"instrument": instrument, "weight_pct": "5"}] if model else [],
        "after": [{"instrument": instrument, "weight_pct": "8"}],
        "evidence": [{"asset_id": asset.asset_id, "sha256": asset.sha256}],
    }
    event["payload_sha256"] = canonical_hash(event)
    correlation_id = str(uuid5(NAMESPACE_URL, f"longhao:decision-demo:{event['event_id']}"))
    if inbox.repository.has_event(world.tenant_id, event["event_id"]):
        return
    inbox.ingest(world.tenant_id, source.integration_actor_id, event, f"demo:{event['event_id']}", correlation_id)
