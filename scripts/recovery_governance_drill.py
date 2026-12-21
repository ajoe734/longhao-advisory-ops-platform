"""UX5-OPS W05. Synthetic, hosted PostgreSQL only. No caller-supplied database or dump."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from inspect import unwrap
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import ROOT
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from modules.crm.domain import canonical_hash, utc_now, wire_time
from modules.recovery.composition import configure_trusted_governance
from modules.recovery.postgres_repository import PostgresConfig

from scripts.recovery_drill import (
    DrillError, FORMAT_VERSION, SOURCES, _damage, _elapsed_ms, _require, _verify_manifest,
)

# This test-only drill shares DEV-22's synthetic projections, issuer, proposal
# registry and schema list. Its sibling imports normally resolve via pytest.
sys.path.insert(0, str(ROOT / "tests/modules/recovery"))
try:
    import test_ux5_governance_persistence as fixtures
    from test_ux5_trusted_governance import Issuer, mounted
finally:
    sys.path.pop(0)

DUMP, CONTROLS = SOURCES["governance"]


def hosted() -> bool:
    return (os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and os.environ.get("GITHUB_JOB") == "contracts-and-documentation")


def _seal(folder: Path, dump: bytes, before: dict) -> dict:
    _require(dump.startswith(b"PGDMP"), "invalid_dump")
    files = {DUMP: dump, CONTROLS: json.dumps(before, sort_keys=True).encode()}
    trusted = {"format_version": FORMAT_VERSION,
               "sha256": {name: sha256(content).hexdigest() for name, content in files.items()}}
    for name, content in files.items():
        (folder / name).write_bytes(content)
    (folder / "manifest.json").write_text(json.dumps(trusted), encoding="utf-8")
    return trusted


def _verified_dump(folder: Path, trusted: dict) -> bytes:
    _verify_manifest(folder, trusted, "governance")
    # Feed these exact bytes to pg_restore rather than reopening an archive by name.
    for name in (CONTROLS, DUMP):
        try:
            content = (folder / name).read_bytes()
        except FileNotFoundError:
            raise DrillError(f"missing:{name}") from None
        _require(sha256(content).hexdigest() == trusted["sha256"][name], f"corrupt:{name}")
    return content


def _proposal_config(root: Path):
    # Reuse the four pure fixture builders outside pytest. Only the temporary
    # directory receives the additional event definitions.
    catalogs = (fixtures.incident_catalog, fixtures.privacy_catalog, fixtures.vendor_catalog)
    config = unwrap(fixtures.proposal_config)(root, *(unwrap(build)(root) for build in catalogs))
    return replace(config, synthetic_providers=False)


def _cases(previous=None):
    if previous is None:
        cases = fixtures.Cases()
    else:
        # Only the independent fake authority and original projections survive.
        cases = fixtures.Cases(previous.originals)
        cases.versions.update(previous.versions)
    cases.grant(fixtures.OWNER, cases.privacy.original.request_id, "refresh")
    return cases


def _effects(cases):
    calls = {
        "incident_external": len(cases.incident.external_calls),
        "vendor_external": len(cases.vendor.external_actions),
        "incident_lookup": len(cases.incident.lookups),
        "privacy_lookup": len(cases.privacy.calls),
        "vendor_lookup": len(cases.vendor.lookups),
    }
    _require(not any(calls.values()), "unexpected_provider_call")
    return calls


@contextmanager
def _client(config, cases, storage: PostgresConfig, *, foreign=False):
    issuer = Issuer()
    if foreign:
        # Same actors, case identifiers and grants. The foreign tenant has no
        # matching revisions, so the committed-version check must deny access.
        authenticate = issuer.authenticate
        issuer.authenticate = lambda request: replace(authenticate(request), tenant_id=fixtures.OTHER)
        cases.grants = {(replace(actor, tenant_id=fixtures.OTHER), uid, action)
                        for actor, uid, action in cases.grants}
    runtime = PlatformRuntime.bootstrap(config, authenticator=issuer, discover_modules=False)
    configure_trusted_governance(runtime, cases.adapters(), persistence=storage)
    with mounted(runtime) as client:
        yield client
    _require(not runtime.store.outbox() and not runtime.store.audits(), "memory_fallback")
    _effects(cases)


def _commands(cases):
    for root, uid, actor, module, body in cases.cases:
        yield root, uid, actor, module, body, 0, "original-key"
        if module.AGGREGATE == "privacy_request":
            # A current v2 read must coexist with the historical receive receipt.
            yield root, uid, actor, module, {"action": "refresh"}, 1, "refresh-key"


def _submit(client, cases, *, replay: bool):
    results = []
    for root, uid, actor, module, body, version, key in _commands(cases):
        response = fixtures.post(client, f"{root}/{uid}", fixtures.auth(actor), body, version=version, key=key)
        _require(response.status_code == 200, f"command_failed:{module.AGGREGATE}:{response.status_code}")
        _require(response.headers.get("idempotency-replayed") == ("true" if replay else "false"),
                 "unexpected_replay_flag")
        value = response.json()
        _require(value["version"] == version + 1 and value["action"] == body["action"], "receipt_mismatch")
        if not replay:
            cases.versions[uid] = value["version"]
        results.append(value)
    return results


def _views(client, cases):
    views = {}
    for root, uid, actor, module, _ in cases.cases:
        response = client.get(f"{root}/{uid}", headers=fixtures.auth(actor))
        _require(response.status_code == 200, f"read_failed:{module.AGGREGATE}:{response.status_code}")
        value = response.json()
        _require(value["version"] == cases.versions[uid], "case_version_mismatch")
        views[module.AGGREGATE] = value
    return views


def _foreign_reads(client, cases):
    denied = {}
    for root, uid, actor, module, _ in cases.cases:
        response = client.get(f"{root}/{uid}", headers=fixtures.auth(actor))
        _require(response.status_code == 403 and "version" not in response.json()
                 and "idempotency-replayed" not in response.headers, "cross_tenant_read")
        denied[module.AGGREGATE] = response.status_code
    return denied
