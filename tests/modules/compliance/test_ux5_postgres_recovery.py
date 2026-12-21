"""UC-18 recovery via the registered module, using synthetic identities and assets only."""
from uuid import uuid4, uuid5

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Command, Request
from modules.compliance.http import SyntheticEvidencePort, _MATERIAL_NAMESPACE
from modules.compliance.service import CREATE, MATERIAL, ComplianceService
from qa.test_ux_v4_compliance import MARKETING, PREFIX


def test_memory_restart_loses_aggregate_and_original_receipt():
    config = PlatformConfig(environment="test")
    runtime = PlatformRuntime.bootstrap(config)
    request = Request("POST", PREFIX + "/materials", {"authorization": PERSONAS_BY_KEY[MARKETING].authorization})
    actor = runtime.authenticator.authenticate(request)
    key = str(uuid4())
    uid = uuid5(_MATERIAL_NAMESPACE, f"{actor.tenant_id}:{actor.actor_id}:{key}")
    evidence = existing_world(runtime).register_asset("合成初稿", content="合成活動內容")
    payload = dict(title="合成活動", content_asset_id=evidence.asset_id, purpose="event", audience="prospects",
                   channel="event", service_scope="existing_services", source_ref="campaign:synthetic-ux18")
    proof = dict(operation=CREATE, aggregate_id=uid, expected_version=0, idempotency_key=key, payload=payload)
    result = runtime.commands.execute(Command("m14." + CREATE, MATERIAL, uid, 0, key, payload), actor)
    assert result.version == 1 and not result.replayed

    def lookup(instance):
        service = ComplianceService(instance, SyntheticEvidencePort(None), register_handlers=False)
        return service.lookup_command_receipt(instance.authenticator.authenticate(request), **proof)

    assert lookup(runtime)["kind"] == "accepted"
    restarted = PlatformRuntime.bootstrap(config)
    assert restarted.store.aggregate(actor.tenant_id, MATERIAL, uid) is None
    assert lookup(restarted) == {"kind": "unknown"}
