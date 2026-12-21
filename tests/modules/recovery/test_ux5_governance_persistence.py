"""UC-21-D/E/F across fresh interpreters, using DEV-20's proposal registry and issuer."""
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.types import Command
from modules.recovery.composition import configure_trusted_governance
from modules.recovery.sources import CaseGrant
from test_ux5_governance_composition import (
    auth, incident_catalog, local_state, post, privacy_catalog, proposal_config, vendor_catalog,
)
from test_ux5_trusted_governance import NativeSources, bootstrap, mounted


class Cases(NativeSources):
    """Only the source projections and the independent authority survive restart."""

    def __init__(self, originals=None, version=0):
        super().__init__()
        if originals:
            self.incident.facts, self.privacy.original, self.vendor.source, self.vendor.terms = originals
            facts, original, scope, _ = originals
            self.grants.clear()
            cases = []
            for (root, _, name, module, _), uid, body in zip(self.cases, (
                facts.incident_id, original.request_id, scope.engagement_id,
            ), (
                {"action": "assess", "digest": facts.digest},
                {"action": "receive"},
                {"action": "submit", "scope_digest": scope.digest},
            ), strict=True):
                cases.append((root, uid, name, module, body))
                self.grant(name, uid, "view", body["action"])
            self.cases = tuple(cases)
        self.versions = {uid: version for _, uid, *_ in self.cases}

    @property
    def originals(self):
        return self.incident.facts, self.privacy.original, self.vendor.source, self.vendor.terms

    def resolve(self, tenant_id, actor_id, aggregate, uid, action):
        for actor, case, permission in self.grants:
            if (actor.tenant_id, actor.actor_id, case, permission) == (tenant_id, actor_id, uid, action):
                return CaseGrant(actor, aggregate, uid, action, self.versions[uid])

    def check_effects(self):
        assert not self.incident.external_calls and not self.vendor.external_actions
        assert not self.privacy.calls and not self.incident.lookups and not self.vendor.lookups


def _run(config, originals, version):
    cases = Cases(originals, version)
    runtime = bootstrap(config)
    configure_trusted_governance(runtime, cases.adapters())
    results = []
    with mounted(runtime) as client:
        for root, uid, name, module, body in cases.cases:
            response = post(client, f"{root}/{uid}", auth(name), body)
            actor = PERSONAS_BY_KEY[name].principal()
            cmd = Command(module.COMMAND, module.AGGREGATE, uid, 0, "original-key", body)
            row = runtime.store.aggregate(SYNTHETIC_TENANT_ID, module.AGGREGATE, uid)
            receipt = runtime.store.receipt(cmd, actor)
            results.append((response.status_code, response.headers.get("idempotency-replayed"),
                            row.version if row else None, receipt.version if receipt else None))
    cases.check_effects()
    return results


def process(*args):
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as worker:
        return worker.submit(_run, *args).result(timeout=90)


def test_memory_restart_loses_state_and_receipts(proposal_config):
    originals = Cases().originals
    assert process(proposal_config, originals, 0) == [(200, "false", 1, 1)] * 3
    assert process(proposal_config, originals, 1) == [(403, None, None, None)] * 3
