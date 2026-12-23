"""S18.2 actual-use comparison through ComplianceService.execute, the command bus and the synthetic store."""
from uuid import UUID, uuid4

import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.bus import CommandBus
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Command, Principal
from modules.compliance.http import SyntheticEvidencePort
from modules.compliance.service import CREATE, DECIDE, MATERIAL, SUBMIT, USE, ComplianceService

APPROVED = "合成活動說明。過往模擬績效不代表未來表現。"
REWRITTEN = "合成活動說明。保證獲利。"


def person(number, *roles, tenant=TENANT):
    return Principal(UUID(int=number), tenant, f"synthetic-{number}", frozenset(roles))


MAKER = person(1401, "marketing")
RECORDER = person(1402, "marketing")
REVIEWER = person(1403, "compliance_reviewer")


class ChannelSource:
    """Server-side stand-in for the channel read-back. Callers cannot supply its pages."""

    def __init__(self):
        self.pages = {}
        self.reads = []

    def read_usage(self, tenant_id, material_id, placement_ref, evidence):
        self.reads.append((tenant_id, material_id, placement_ref, evidence["asset_id"]))
        return self.pages.get(placement_ref)


class Desk:
    def __init__(self):
        self.runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
        self.store = self.runtime.store
        self.world = existing_world(self.runtime)
        # The mounted HTTP service keeps the original bus. Both use one store.
        self.runtime.commands = CommandBus(self.store)
        self.source = ChannelSource()
        self.service = ComplianceService(self.runtime, SyntheticEvidencePort(self.world))
        self.service.usage_source = self.source

    def asset(self, content):
        return self.world.register_asset(f"合成附件 {uuid4()}", content=content).asset_id

    def run(self, name, view, payload, actor, *, key=None, version=None):
        version = view["version"] if version is None else version
        return self.service.execute(
            Command(f"m14.{name}", MATERIAL, UUID(view["id"]), version, key or str(uuid4()), payload), actor)

    def approved(self, content=APPROVED, **scope):
        body = {"title": "合成活動", "purpose": "advertisement", "audience": "prospects", "channel": "website",
                "service_scope": "existing_services", "source_ref": "campaign:synthetic-ux5",
                "content_asset_id": self.asset(content), **scope}
        view = self.run(CREATE, {"id": str(uuid4()), "version": 0}, body, MAKER).response
        target = {key: view["versions"][-1][key] for key in ("revision", "revision_sha256")}
        view = self.run(SUBMIT, view, target, MAKER).response
        return self.run(DECIDE, view, {**target, "decision": "approve", "reason": "合成核准",
                                       "evidence_asset_id": self.asset(f"合成核准依據 {uuid4()}")}, REVIEWER).response

    def use_body(self, view, evidence=None, **overrides):
        row = view["versions"][view["effective_revision"] - 1]
        return {**{key: row[key] for key in ("revision", "revision_sha256", "purpose", "audience", "channel")},
                "placement_ref": "home-banner", "evidence_asset_id": evidence or self.asset(f"合成回執 {uuid4()}"),
                "cost_twd_cents": 2400, "opportunities": 8, "conversions": 2, **overrides}


@pytest.fixture
def desk():
    return Desk()


def test_rewritten_content_with_the_approved_digest_is_not_a_qualified_use(desk):
    from datetime import datetime, timezone
    from modules.compliance.usage_review import Publication, UsageReadback

    view = desk.approved()
    body = desk.use_body(view, desk.asset(REWRITTEN))
    assert body["revision_sha256"] == view["versions"][0]["revision_sha256"]
    desk.source.pages["home-banner"] = UsageReadback(
        TENANT, UUID(view["id"]), "synthetic-crawl-1",
        (Publication("website", "home-banner", "prospects", "advertisement", REWRITTEN, datetime.now(timezone.utc)),))
    result = desk.run(USE, view, body, RECORDER).response
    assert result["uses"] == [] and result["metrics_by_source"] == []
