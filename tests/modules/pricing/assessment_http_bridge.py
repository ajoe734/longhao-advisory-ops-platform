"""JSON lines over stdio for S13.2. Only the session and upstream fixtures are synthetic."""
from base64 import b64encode
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

from qa.test_ux_v4_matching import auth
import test_ux5_assessment_http as http
from test_ux5_quote_commands import Sources, open_commands


def prepare(scenario, authority, source, grant):
    """Select test inputs only. The real issuer, reader and router decide the response."""
    if scenario == "retry":
        # Continue with exactly the same ports and binding after the one-shot failure.
        return auth("sales")
    authority.grant = grant
    source.snapshot = replace(http.SNAPSHOT, ref=grant.ref)
    source.on_load = None
    if scenario == "signed-out":
        return {}
    if scenario == "operator":
        return auth("contract-operator")
    if scenario == "other-owner":
        return auth("sales-2")
    if scenario == "other-tenant":
        return auth("sales", "qa-other-tenant ")
    if scenario == "revoked":
        source.on_load = lambda: setattr(authority, "grant", None)
    elif scenario in ("other", "unknown-purpose"):
        purpose = "other" if scenario == "other" else "unknown"
        source.snapshot = replace(source.snapshot, evidence=replace(http.EVIDENCE, purpose=purpose))
    elif scenario == "absent":
        source.snapshot = None
    elif scenario == "incomplete":
        costs = tuple(replace(row, amount=None) if row.kind == "contact" else row
                      for row in http.PROPOSAL.costs)
        source.snapshot = replace(source.snapshot, evidence=replace(http.EVIDENCE, source="model"),
                                  proposal=replace(http.PROPOSAL, fixed_fee=None, costs=costs))
    elif scenario == "precision":
        low = replace(http.PROPOSAL, fixed_fee=Decimal("200.000001"), retention_probability=Decimal("0.5"))
        high = replace(low, retention_probability=Decimal("0.5" + "0" * 118 + "1"))
        source.snapshot = replace(source.snapshot, original=high, proposal=low)
    elif scenario == "outage":
        def fail_once():
            source.on_load = None
            raise RuntimeError("private-source")

        source.on_load = fail_once
    elif scenario != "normal":
        raise ValueError("unknown fixture")
    return auth("sales")


def serve(demo, active, path):
    # Use the same mounted TestClient and seeded state as the HTTP isolation regression.
    client, world = demo.client, demo.world
    runtime = client.app.state.runtime
    sources = Sources()
    quotes = open_commands(path, sources)
    http.draft.__wrapped__(quotes, sources)
    authority, source = http.FakeAuthority(), http.FakeSource()
    reader = http.AssessmentService(authority, source)
    client.app.include_router(http.create_quote_router(runtime.authenticator, quotes), prefix="/api/v1")
    client.app.include_router(http.create_assessment_router(runtime.authenticator, reader), prefix="/api/v1")
    actor = http.PERSONAS_BY_KEY["sales"].principal()
    ref = replace(http.REF, tenant_id=actor.tenant_id, customer_id=UUID(active["customer_id"]))
    grant = replace(http.GRANT, principal=actor, owner_actor_id=actor.actor_id, ref=ref)
    subscriptions = world.service("M02", "subscriptions")

    def records():
        return (
            http.quote_records(path),
            {m: world.modules[m].repository.snapshot() for m in ("M01", "M02", "M10", "M12", "M14")},
            deepcopy((subscriptions.requests, subscriptions.records, world.events, world.failures)),
            runtime.store.audits(), runtime.store.outbox(),
        )

    before = records()
    assert before[0][0]
    assert before[1]["M02"].contracts[world.tenant_id, active["contract_id"]].status == "effective"
    assert (world.tenant_id, active["payment_id"]) in before[1]["M14"].payments
    with (patch.object(runtime.commands, "execute", wraps=runtime.commands.execute) as command,
          patch.object(quotes, "execute", wraps=quotes.execute) as quote):
        print(json.dumps({"caseId": str(ref.case_id), "identityScope": grant.identity_scope,
                          "revision": grant.revision}), flush=True)
        for line in sys.stdin:
            request = json.loads(line)
            if request["method"] != "GET" or request["path"] != http.URL or set(request["headers"]) != {"if-match"}:
                raise ValueError("expected only the assessment GET and its If-Match")
            session = prepare(request["scenario"], authority, source, grant)
            checks, loads = len(authority.calls), len(source.calls)
            response = client.request(request["method"], request["path"], headers=request["headers"] | session,
                                      follow_redirects=False)
            command.assert_not_called()
            quote.assert_not_called()
            assert records() == before, "assessment changed business state"
            assert all(binding == ref for binding in source.calls[loads:])
            print(json.dumps({
                "status": response.status_code, "headers": response.headers.multi_items(),
                "body": b64encode(response.content).decode("ascii"),
                "checks": len(authority.calls) - checks, "loads": len(source.calls) - loads,
            }), flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("bridge requires Python assertions")
    with contextmanager(http.subscription_platform.__wrapped__)() as (demo, _, _, active), TemporaryDirectory() as tmp:
        serve(demo, active, Path(tmp) / "quotes.sqlite3")
