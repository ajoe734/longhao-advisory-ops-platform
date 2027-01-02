"""Run registered UX5 probes only in an authorized browser environment."""
from contextlib import contextmanager, nullcontext
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from uuid import UUID, uuid4

import receipt


def environment():
    # Like UX4 run_windows.environment, do not inherit product settings or proxy credentials.
    keep = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PROGRAMFILES",
            "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
            "HOMEDRIVE", "HOMEPATH", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "HOME"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(LONGHAO_ENV="test", LONGHAO_SYNTHETIC_PROVIDERS="true", LONGHAO_ALLOW_MISSING_MODULES="false",
               LONGHAO_BIND_HOST="127.0.0.1", LONGHAO_DECISION_SQLITE_PATH=":memory:", PYTHONUTF8="1",
               PYTHONDONTWRITEBYTECODE="1", GIT_TERMINAL_PROMPT="0", PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD="1")
    return env


def build_fixture():
    # Reuse the product revision's socket-free serve-workbench.py loader, not its UX4 case matrix.
    sys.path.insert(0, str(Path("tests/e2e/ux4_uat/windows").resolve()))
    from run_windows import build_fixture as load_workbench

    app, _, _ = load_workbench("smoke")
    return app


def seeded_workbench(*, matching=False, member=False, delivery=False, finance=False, journey=None):
    """Compose the selected QA inputs before the single workbench bootstrap."""
    from contextlib import ExitStack
    from functools import partial
    from unittest.mock import patch
    from longhao_platform import synthetic_seed as seed
    from longhao_platform.app import PlatformRuntime
    from modules.compliance.gate import (
        CUSTOMER_DISPLAY, DEDICATED_MEMBER_PORTFOLIO, MODEL_SIGNAL_SUBSCRIPTION, SERVICE_ACTIVATION,
    )
    from qa.test_ux_v4_compliance import CompanyAuthorityFixture

    authority = CompanyAuthorityFixture()
    if matching:
        authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
    if member:
        authority.approve(DEDICATED_MEMBER_PORTFOLIO, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
    bootstrap = partial(PlatformRuntime.bootstrap, company_approvals=authority)
    if journey:
        from qa.test_ux_v4_aml import TwoTenantAuthenticator
        bootstrap = partial(bootstrap, authenticator=TwoTenantAuthenticator())
    elif finance:
        from qa.test_ux_v4_finance import TwoTenantAuthenticator
        bootstrap = partial(bootstrap, authenticator=TwoTenantAuthenticator())
    seed_app, onboard = seed.seed_app, seed.onboard_customer
    summary = {}

    def remember(app, runtime):
        receipt.require(runtime.config.environment == "test" and runtime.config.synthetic_providers,
                        "synthetic workbench required")
        if journey:
            from fastapi.testclient import TestClient
            from longhao_platform.synthetic_world import existing_world
            from modules.legendflow_delivery.ports import FakeChannelSendPort

            world = existing_world(runtime)
            channel = world.service("M09", "channel_send")
            receipt.require(isinstance(channel, FakeChannelSendPort), "synthetic channel required")
            journey.channel_send = FakeChannelSendPort.send.__get__(channel)
            with TestClient(app) as client, patch.object(channel, "send", journey.observe_channel_send):
                journey.execute(client, world, authority)
            if world.failures:
                journey.save_failure()
            return {"failures": world.failures}
        if delivery:
            # serve-workbench forces every send to time out. Use the existing
            # synthetic channel for this seed only, as in UX4 manual_workbench.
            from longhao_platform.synthetic_world import existing_world
            from modules.legendflow_delivery.ports import FakeChannelSendPort

            channel = existing_world(runtime).service("M09", "channel_send")
            receipt.require(isinstance(channel, FakeChannelSendPort), "fake delivery channel required")
            with patch.object(channel, "send", FakeChannelSendPort.send.__get__(channel)):
                summary.update(seed_app(app, runtime))
        else:
            summary.update(seed_app(app, runtime))
        return summary

    def onboard_dedicated(seeder, config, actor, name, phone, **options):
        # Keep member-a's normal package. Finish member-b's seed through the
        # real onboarding workflow instead of stopping this synthetic case at KYC.
        if actor == "member-a" and matching:
            # An extra completed assessment tracks the same synthetic catalog.
            # Load it before either initial evaluation, then change only A's Profile.
            from datetime import UTC, datetime
            from qa.test_ux_v4_matching import catalog

            risk_at = summary["matching_risk_at"] = datetime.now(UTC)
            seeder.service("M03", "matching_inputs").set_catalog(*catalog({"configuration": config}, risk_at))
        if actor != "member-b":
            return onboard(seeder, config, actor, name, phone, **options)
        from modules.member_portfolio.synthetic import SYNTHETIC_MEMBER_SERVICE_CODE
        from qa.test_ux_v4_uat import DedicatedSeeder

        receipt.require(options == {"stop_after": "kyc"}, "unexpected member-b seed")
        demo = DedicatedSeeder(seeder.client, seeder.world)
        with patch.object(seed, "SERVICE_CODE", SYNTHETIC_MEMBER_SERVICE_CODE):
            return onboard(demo, seed.seed_configuration(demo), actor, name, phone)

    with ExitStack() as setup:
        setup.enter_context(patch.object(PlatformRuntime, "bootstrap", bootstrap))
        setup.enter_context(patch.object(seed, "seed_app", remember))
        if journey:
            from longhao_platform import http
            setup.enter_context(patch.object(http, "AnalyticsService",
                                             partial(http.AnalyticsService, clock=journey.analytics_now)))
        if member:
            setup.enter_context(patch.object(seed, "onboard_customer", onboard_dedicated))
        app = build_fixture()
    return app, summary


class MatchingWorld:
    """Supply only the synthetic company port and M03 inputs to the normal workbench."""

    def __init__(self, seeded=None):
        from longhao_platform.synthetic_world import existing_world

        self.app, self.summary = seeded or seeded_workbench(matching=True)
        self.world = existing_world(self.app.state.runtime)
        self.customer = self.summary["customers"][0]

    def prepare(self, directory):
        from datetime import UTC, datetime
        from fastapi.testclient import TestClient
        from qa.test_ux_v4_matching import catalog, read_assessment, ready_profile

        with TestClient(self.app) as client:
            assessment = read_assessment(client, self.customer)
            receipt.require(assessment["customer_id"] == self.customer["customer_id"]
                            and assessment["tenant_id"] == self.world.tenant_id == receipt.TENANT, "mixed subject")
            ready_profile(client, self.world, self.customer, markets={"US"})
        self.assessment = {key: assessment[key] for key in receipt.ASSESSMENT_FIELDS}
        self.profile_ready_at = datetime.now(UTC)
        self.risk_at = self.summary.get("matching_risk_at")
        if self.risk_at is None:
            self.risk_at = datetime.now(UTC)
            inputs = self.world.service("M03", "matching_inputs")
            inputs.set_catalog(*catalog(self.summary, self.risk_at))
        self.before = self.snapshot()["counts"]
        self.relay_start = self.world.status()["relayed_events"]
        (directory / "matching-subject.json").write_text(json.dumps(self.assessment), encoding="utf-8")

    def snapshot(self):
        from qa.test_ux_v4_matching import matching_snapshot

        workspace, audits, events = matching_snapshot(self.world, self.customer)
        counts = dict(version=workspace.version, runs=len(workspace.runs), activity=len(workspace.activity),
                      receipts=len(workspace.receipts), audits=len(audits), outbox=len(events),
                      handoffs=len(workspace.handoffs), clarifications=len(workspace.clarifications))
        # Keys, Authorization headers and unrelated customer records never leave the fixture.
        commands = [dict(actor_id=actor, mode=mode, key_sha256=receipt.digest(key.encode()),
                         action=list(payload), view=view)
                    for (actor, mode, key), (payload, view) in workspace.receipts.items()]
        return dict(counts=counts, commands=commands,
                    audits=[dict(correlation=a.correlation_id, actor_id=a.actor_id, action=a.action,
                                 version=a.aggregate_version, reason=a.reason_code, result=a.result)
                            for a in audits if a.purpose == "suitability_review"],
                    events=[dict(correlation=e.correlation_id, sequence=e.sequence_no, version=e.aggregate_version,
                                 type=e.event_type, payload=e.payload)
                            for e in events if e.payload["purpose"] == "suitability_review"])

    def evidence(self, binding):
        return dict(binding=binding, assessment=self.assessment, risk_at=self.risk_at.isoformat().replace("+00:00", "Z"),
                    profile_ready_at=self.profile_ready_at.isoformat().replace("+00:00", "Z"),
                    before=self.before, relay_start=self.relay_start, relay=self.relay(), **self.snapshot())

    def relay(self):
        # The shared tick can also advance a timed-out synthetic M09 delivery.
        # Preserve only event metadata, with absolute positions in the global counter.
        total = self.world.status()["relayed_events"]
        events = list(self.world.events)
        receipt.require(len(events) == total, "truncated synthetic relay")
        return [dict(type=e["event_type"], aggregate=e["aggregate_type"], correlation=e["correlation_id"])
                for e in events[self.relay_start:]]


class AuditWorld:
    """Extend only the upstream synthetic M14 reader, never the audit commands or HTTP responses."""

    def __init__(self, app, directory):
        from fastapi.testclient import TestClient
        from modules.audit.service import APPROVE
        from qa.test_ux_v4_audit import plan_body, source_event

        self.runtime = app.state.runtime
        config = self.runtime.config
        receipt.require(config.environment == "test" and config.synthetic_providers, "test world required")
        with TestClient(app) as client:
            success = source_event(client)
            draft = plan_body(client, success, kind="annual")
        self.scope = {k: draft[k] for k in ("period_start", "period_end", "scopes")}
        # As in synthetic_control_population, reserve terminal UUIDs after M14's UUIDv4s.
        # Both additional events already exist at approval. Only their availability changes.
        self.rows = [success, *(
            dict(success, id=str(UUID(int=2**128 - offset)), outcome=result, action=f"m14.synthetic_{result}")
            for offset, result in ((2, "failed"), (1, "denied"))
        )]
        self.directory = directory
        self.proofs = []
        audit = self.runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
        self.reader = audit.evidence.service
        audit.evidence.service = self
        audit.sampling_policy = dict(receipt.AUDIT_POLICY)
        (directory / "audit-scope.json").write_text(json.dumps(self.scope), encoding="utf-8")

    def available(self):
        return self.rows if (self.directory / "audit-complete").is_file() else self.rows[:2]

    def list_audit_events(self, context, *, cursor, limit, as_of, correlation_id):
        result = self.reader.list_audit_events(context, cursor=cursor, limit=limit,
                                               as_of=as_of, correlation_id=correlation_id)
        if result.status != 200 or result.data["next_cursor"] is not None:
            return result
        extra = [row for row in self.available()[1:] if not cursor or row["id"] > cursor]
        rows = result.data["items"] + extra
        return replace(result, data={**result.data, "items": rows[:limit], "total_estimate": None,
                                     "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None})

    def audit_population_manifest(self, context, *, scope, as_of, correlation_id):
        from modules.audit.population import digest

        receipt.require(context.tenant_id == receipt.TENANT and context.purpose == "internal_audit"
                        and scope == self.scope, "unexpected audit scope")
        # The declaration comes from the frozen upstream ledger, independently of page results.
        rows = self.available()
        manifest = [dict(id=r["id"], outcome=r["outcome"], version=r["version"],
                         source_sha256=digest({k: r[k] for k in receipt.SNAPSHOT_FIELDS})) for r in rows]
        proof = dict(tenant_id=context.tenant_id, scope_sha256=digest(self.scope), complete=True,
                     as_of=as_of.isoformat().replace("+00:00", "Z"), count=len(rows),
                     source_version=f"synthetic-controls-v{len(rows) - 1}", manifest_sha256=digest(manifest),
                     outcomes=["denied", "failed", "success"])
        self.proofs.append(proof)
        return proof

    def evidence(self, binding):
        """Read the committed locks from the same memory store. Public plan views omit them."""
        from modules.audit.service import CREATE, PLAN

        tenant = UUID(receipt.TENANT)
        plans = {}
        for event in self.runtime.store.audits(tenant):
            if event.action == f"m14.{CREATE}" and event.outcome == "success":
                state = self.runtime.store.aggregate(tenant, PLAN, event.resource_id).state
                if state["scopes"] == self.scope["scopes"]:
                    plans[state["id"]] = {k: state.get(k) for k in (
                        "title", "version", "state", "tenant_id", "lead_id", "reviewer_id", "approval",
                        "population", "sample_lock", "evidence_pack", "samples",
                    )}
        originals = [{k: row[k] for k in (*receipt.SNAPSHOT_FIELDS, "version")} for row in self.rows]
        return dict(binding=binding, scope=self.scope, originals=originals, proofs=self.proofs, plans=plans)


class MemberWorld:
    """UC-09 setup through M02 commands, then read only committed originals."""

    def __init__(self, app, summary):
        from fastapi.testclient import TestClient
        from longhao_platform.synthetic_seed import Seeder
        from longhao_platform.synthetic_world import existing_world
        from qa import test_ux_v4_member_portfolio as qa

        self.runtime = app.state.runtime
        world = existing_world(self.runtime)
        entry, = (row for row in summary["customers"] if row["member"] == "member-b")
        self.contract_id = UUID(entry["contract_id"])
        self.tenant = UUID(world.tenant_id)
        route = qa.workspace(entry)
        with TestClient(app) as client:
            s = Seeder(client, world)
            customer = world.customer_for(s.actor("member-b"))
            receipt.require(world.tenant_id == receipt.TENANT and entry["stage"] == "effective"
                            and customer == entry["customer_id"] != world.customer_for(s.actor("member-a")),
                            "mixed member subject")
            contract = s.call("contract-operator", "GET", "/contracts/" + entry["contract_id"]).body
            self.contract = {k: contract[k] for k in ("tenant_id", "id", "customer_id", "state", "version")}
            self.contract["services"] = [row["service_code"] for row in contract["services"]]
            entitlement, = s.call("contract-operator", "GET", f"/customers/{customer}/entitlements").body["items"]
            self.entitlement = {k: entitlement[k] for k in (
                "tenant_id", "id", "customer_id", "contract_id", "state", "version", "service_code",
                "valid_from", "valid_until",
            )}
            initial = s.call("member-b", "GET", route)
            receipt.require(initial.etag == '"1"' and initial.body["status"] == "authorization_required"
                            and initial.body["entitlement_id"] == entitlement["id"], "invalid dedicated contract")
            consent = s.call("member-b", "POST", route + "/authorization", {
                "scopes": [qa.ANALYSIS], "policy_version": initial.body["policy_version"],
                "policy_sha256": initial.body["policy_sha256"],
            }, etag=initial.etag)
            source = qa.source_for(s, entry)
            bound = qa.bind(s, route, consent.etag, source)
            receipt.require((consent.etag, bound.etag) == ('"2"', '"3"'), "wrong member setup versions")
            self.source_id = str(source.id)
            self.reader = s.service("M02", "member_portfolio_binding")
        self.before = self.snapshot()

    def snapshot(self):
        from dataclasses import asdict
        from datetime import datetime
        from modules.member_portfolio.service import AGGREGATE, wire_time

        store = self.runtime.store
        record = store.aggregate(self.tenant, AGGREGATE, self.contract_id)
        ref = UUID(record.state["portfolio"]["member_portfolio_ref"])
        current = self.reader.lookup_binding(self.tenant, ref)
        receipt.require(current is not None, "member binding missing")
        authority = {k: wire_time(v) if isinstance(v, datetime) else str(v) if isinstance(v, UUID) else v
                     for k, v in asdict(current).items()}
        # Only the member workspace. Other selected probes can commit unrelated commands.
        audits = [dict(action=a.action, actor=str(a.actor_id), outcome=a.outcome, correlation=str(a.correlation_id))
                  for a in store.audits(self.tenant) if a.resource_type == AGGREGATE]
        events = [dict(id=str(e.event_id), type=e.event_type, version=e.aggregate_version, payload=e.payload,
                       correlation=str(e.correlation_id)) for e in store.outbox(self.tenant)
                  if e.aggregate_type == AGGREGATE]
        commands = [dict(action=action, actor=str(actor), version=r.result.version, response=r.result.response,
                         events=list(map(str, r.result.event_ids)))
                    for (tenant, actor, action, _), r in store._receipts.items()
                    if tenant == self.tenant and r.result.aggregate_id == self.contract_id]
        return dict(version=record.version, state=record.state, authority=authority,
                    commands=commands, audits=audits, events=events)

    def evidence(self, binding):
        return dict(binding=binding, contract=self.contract, entitlement=self.entitlement, source_id=self.source_id,
                    before=self.before, after=self.snapshot())


class CatalogWorld:
    """Keep the repository used by M05 registration. Only signed intake creates records."""

    def __init__(self, app, repository):
        from fastapi.testclient import TestClient
        from qa.test_ux_v4_catalog import catalog_snapshot, ingest
        from uuid import uuid4

        config = app.state.runtime.config
        receipt.require(config.environment == "test" and config.synthetic_providers and repository.is_fake,
                        "synthetic catalog required")
        self.repository = repository
        with TestClient(app) as client:
            # Different model, source, disclosure and client versions expose stale selections.
            for version, name in ((4, "合成平衡模型"), (7, "合成成長模型")):
                source = catalog_snapshot(str(uuid4()), source_version=version, label=name)
                for kind, entity in source.items():
                    if isinstance(entity, dict) and "source_ref" in entity:
                        entity["source_ref"].update(external_id=f"synthetic-{kind}-{version}",
                                                    version=f"ref-v{version}")
                for kind in ("portfolio", "agent", "pool"):
                    source[kind]["external_id"] = f"synthetic-{kind}-{version}"
                if version == 7:
                    source["portfolio"]["strategy_category"] = "growth"
                    source["risk_snapshot"]["risk_level"] = "high"
                source["client_description"].update(version=f"description-v{10 + version}",
                                                    risk_disclosure_version=f"risk-v{20 + version}",
                                                    text=f"{name}。會員自行決定是否採納。")
                result = ingest(client, source, uuid4().hex)
                receipt.require(result.status_code == 202 and result.json()["listing_state"] == "pending_product",
                                "catalog intake failed")
        self.before = repository.snapshot()

    @staticmethod
    def facts(store):
        return dict(records=len(store.records), reviews=sum(len(r.reviews) for r in store.records.values()),
                    commands=[key[2] for key in store.idempotency],
                    events=[event.event_type for event in store.outbox.values()],
                    audits=[a.action for a in store.audit_events if a.result != "denied"])

    def evidence(self, binding):
        after = self.repository.snapshot()
        audits = after.audit_events[len(self.before.audit_events):]
        # Compare every index, command receipt, immutable snapshot and outbox entry.
        # Keep keys and credentials private. Only RBAC denials may extend the audit log.
        unchanged = replace(after, audit_events=after.audit_events[:len(self.before.audit_events)]) == self.before
        originals = []
        for command in self.before.idempotency.values():
            record = self.before.records[receipt.TENANT, command.response["id"]]
            originals.append(dict(source=json.loads(json.dumps(record.snapshot, default=str)),
                                  status=command.status, etag=command.etag, body=command.response))
        return dict(binding=binding, originals=originals, before=self.facts(self.before), after=self.facts(after),
                    unchanged=unchanged, audits=[dict(actor=a.actor_id, tenant=a.tenant_id, action=a.action,
                                                      result=a.result, reason=a.reason_code, record=a.aggregate_id,
                                                      at=a.recorded_at.isoformat()) for a in audits])


async def observe_http(app, scope, receive, send, actor, observations, *, service=False, denied_reads=None,
                       anonymous_startup=None):
    """Bind browser JSON to the actual ASGI exchange without keeping authorization headers."""
    from datetime import UTC, datetime
    from starlette.datastructures import Headers

    query = scope["query_string"].decode("ascii")
    record = dict(actor=actor[0], actor_id=actor[1], method=scope["method"],
                  path=scope["path"] + ("?" + query if query else ""))
    body = bytearray()

    async def observe(message):
        if message["type"] == "http.response.start":
            headers = Headers(raw=message["headers"])
            record.update(status=message["status"], correlation=headers["x-correlation-id"], etag=headers.get("etag"))
            if service:
                record["block"] = headers.get("x-service-closure-block")
        if message["type"] == "http.response.body":
            body.extend(message["body"])
            if not message.get("more_body"):
                record["body"] = receipt.decode(bytes(body))
                if denied_reads is not None and record["status"] == 403:
                    # HTTP observations only. A refused GET need not create a command-bus audit.
                    denied_reads.append(dict(operation=scope["route"].operation_id, actor=record["actor_id"],
                                             correlation=record["correlation"], code=record["body"]["code"]))
                # Readiness can win the App's identity race on navigation or reload.
                # Only an unauthenticated refusal on the original path is startup noise.
                startup = (record["path"] == anonymous_startup and "authorization" not in Headers(scope=scope)
                           and record["status"] == 401 and record["etag"] is None
                           and record["body"].get("code") == "AUTHENTICATION_REQUIRED"
                           and set(record["body"]) == {"type", "title", "status", "code", "detail",
                                                       "correlation_id", "retryable"})
                if not startup:
                    checksum = receipt.service_digest(record) if service else receipt.canonical(record)
                    observations.append(dict(at=datetime.now(UTC).isoformat(), correlation=record["correlation"],
                                             sha256=checksum))
        await send(message)

    await app(scope, receive, observe)


class ResearchWorld:
    """A fresh App with one unsigned preview. Never run the workbench publication seed."""

    def __init__(self, directory):
        from longhao_platform.app import PlatformRuntime
        from longhao_platform.http import create_app
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        from longhao_platform.synthetic_world import existing_world
        from modules.report_signature.ports import FakeQualificationRegistry, FakeSignatureProvider
        from uuid import uuid4

        runtime = PlatformRuntime.bootstrap()
        self.app = create_app(runtime)
        self.state = self.app.state
        world = existing_world(runtime)
        self.signer = PERSONAS_BY_KEY["analyst-signer"]
        self.provider = world.service("M07", "signature_provider")
        self.registry = world.service("M07", "qualifications")
        self.store = runtime.store
        self.reports = world.modules["M07"].repository
        self.publications = world.modules["M08"].repository
        self.people = runtime.people.repository
        receipt.require(runtime.config.environment == "test" and runtime.config.synthetic_providers
                        and world.tenant_id == receipt.TENANT and self.reports.is_fake and self.publications.is_fake
                        and self.people._private_directory is not None
                        and type(self.provider) is FakeSignatureProvider and type(self.registry) is FakeQualificationRegistry,
                        "isolated synthetic research fixture required")
        self.seed_staff(world, PERSONAS_BY_KEY)
        self.identifier = self.seed_preview(world, str(PERSONAS_BY_KEY["analyst"].id))
        self.credential = str(uuid4())
        self.path = "/api/v1/report-versions/" + self.identifier
        self.http = []
        self.writes = 0
        self.before = self.reports.snapshot()
        self.publication_before = self.publications.snapshot()
        self.counts = self.facts(self.before, self.publication_before)
        (directory / "research-subject.json").write_text(json.dumps(dict(
            id=self.identifier, credential=self.credential, version=self.counts["version"],
            version_number=self.counts["version_number"])), encoding="utf-8")

    def seed_staff(self, world, personas):
        """People strips the role without current records. Supply a different credential, never a decision."""
        from dataclasses import asdict
        from datetime import timedelta
        from modules.people.policy import Change, utc_now, wire
        from modules.people.repository import Projection, _encode
        from uuid import uuid4

        now, actor = utc_now(), str(self.signer.id)
        until = wire(now + timedelta(days=1))
        projection = Projection(revisions={actor: 7})
        for order, (kind, details) in enumerate((
            ("qualification", dict(credential_id=str(uuid4()), valid_until=until)),
            ("training", dict(course_code="analyst_report", valid_until=until)),
            ("review", dict(review_due_at=until)),
        ), 1):
            key = str(uuid4())
            projection.changes[key] = Change(
                id=key, tenant=world.tenant_id, staff_id=actor, maker_id=str(personas["hr-operator"].id),
                checker_id=str(personas["hr-supervisor"].id), kind=kind, details=details, reason="合成角色投影",
                evidence_id=world.register_asset("S07.1 " + kind).asset_id, proposed_at=now, effective_at=now,
                state="approved", revision=2, decided_at=now, approval_order=order)
        with self.people._connect() as db, db:
            db.execute("INSERT INTO staff_work_projection(tenant, payload) VALUES (?, ?)",
                       (world.tenant_id, json.dumps(asdict(projection), default=_encode)))

    def seed_preview(self, world, author):
        """Supply stored shared lineage for authorize_report, without invoking a business command."""
        from datetime import timedelta
        from modules.agora_review.domain import ReviewCase
        from modules.pantheon_intake.domain import ResearchCandidate
        from modules.report_signature.domain import AdvisoryReport, ReportVersion, canonical_hash, new_id, utc_now, wire_time

        tenant, now = world.tenant_id, utc_now()
        candidate, case, report, identifier, recommendation = (new_id() for _ in range(5))
        source = dict(system="pantheon", kind="research_candidate", external_id=candidate, version="1")
        asset = world.register_asset("S07.1 synthetic report", content="合成研究，僅供簽署前預覽")
        evidence = world.register_asset("S07.1 synthetic source")
        origin = ResearchCandidate(
            id=candidate, tenant_id=tenant, producer="pantheon", external_candidate_id=candidate, external_version=1,
            external_event_id=new_id(), origin="analyst_requested", ticket_ref=dict(source, kind="ticket"),
            artifact_ref=source, content_sha256=asset.sha256, snapshot_asset_id=evidence.asset_id,
            source_occurred_at=now, source_available_at=now, received_at=now, license_scope_ref="research_only",
            data_scope="research_only", raw_evidence_refs=(), review_case_id=case)
        review = ReviewCase(case, tenant, candidate, source, asset.sha256, current_report_version_id=identifier)
        world.modules["M05"].repository.atomic(lambda s: s.candidates.update({(tenant, candidate): origin}))
        world.modules["M06"].repository.atomic(lambda s: s.cases.update({(tenant, case): review}))
        world.service("M07", "review_cases").add(tenant, case)
        document = AdvisoryReport(report, tenant, case, "合成研究", [], "initial", "S07-TEST", author,
                                  current_version_id=identifier)
        text = "合成研究摘要，僅供測試"
        channel = dict(channel="legendflow", locale="zh-TW", body=text, body_sha256=receipt.digest(text.encode()),
                       template_version="preview-1", recommendation_version_ids=[recommendation])
        policy = dict(policy_id=new_id(), policy_version="preview-1", service_codes=["PREVIEW"],
                      required_entitlement_state="active", restriction_policy_version="preview-1")
        policy["audience_policy_sha256"] = canonical_hash(policy)
        until = now + timedelta(days=1)
        bundle = dict(report_asset_id=asset.asset_id, report_content_sha256=asset.sha256, channel_texts=[channel],
                      audience_policy=policy, recommendation_version_ids=[recommendation],
                      evidence_snapshot_asset_ids=[evidence.asset_id])
        manifest = dict(bundle, valid_from=wire_time(now), valid_until=wire_time(until))
        manifest_id, checksum = world.service("M07", "service").assets.write(tenant, manifest)
        version = ReportVersion(
            id=identifier, tenant_id=tenant, report_id=report, version_number=3, version=4,
            source_candidate_id=candidate, source_artifact_ref=source, created_by=author,
            status="ready_to_sign", frozen_at=now, valid_from=now, valid_until=until,
            bundle_manifest_asset_id=manifest_id, bundle_manifest=manifest, bundle_manifest_sha256=checksum,
            required_review_ids=[new_id(), new_id()], **bundle)

        def load(state):
            state.reports[tenant, report] = document
            state.versions[tenant, identifier] = version

        self.reports.atomic(load)
        return identifier

    def facts(self, reports, publications):
        row = reports.versions[receipt.TENANT, self.identifier]
        staff = self.people.read(receipt.TENANT)
        with self.people._connect() as db:
            commands, = db.execute("SELECT COUNT(*) FROM people_command").fetchone()
        return dict(id=row.id, version=row.version, version_number=row.version_number, state=row.status,
                    original_sha256=receipt.canonical(row.to_api([])), credentials=len(self.registry._credentials),
                    people_commands=commands, known_to_staff=any(c.details.get("credential_id") == self.credential
                                                                 for c in staff.changes.values()),
                    reviews=len(reports.reviews), requests=len(reports.signature_requests),
                    signatures=len(reports.signatures), sessions=len(self.provider._sessions),
                    verified_reports=len(publications.verified_reports), publications=len(publications.publications),
                    jobs=len(publications.jobs), report_commands=len(reports.idempotency),
                    publication_commands=len(publications.idempotency), platform_commands=len(self.store._receipts),
                    report_outbox=len(reports.outbox), publication_outbox=len(publications.outbox),
                    platform_outbox=len(self.store.outbox()))

    async def __call__(self, scope, receive, send):
        from starlette.datastructures import Headers
        from starlette.responses import Response

        if scope["type"] == "http":
            if scope["method"] != "GET":
                self.writes += 1
                return await Response(status_code=405)(scope, receive, send)
            if scope["path"].startswith("/api/"):
                if scope["path"] != self.path or scope["query_string"]:
                    self.http.append(dict(unexpected=True))
                    return await Response(status_code=404)(scope, receive, send)
                actor = (self.signer.key, str(self.signer.id)) if (
                    Headers(scope=scope).get("authorization") == self.signer.authorization) else (None, None)
                return await observe_http(self.app, scope, receive, send, actor, self.http)
        await self.app(scope, receive, send)

    def evidence(self, binding):
        reports, publications = self.reports.snapshot(), self.publications.snapshot()
        original = self.before.versions[receipt.TENANT, self.identifier]
        return dict(binding=binding, credential=self.credential, original=original.to_api([]),
                    evidence_snapshot_asset_ids=original.evidence_snapshot_asset_ids,
                    before=self.counts, after=self.facts(reports, publications), writes=self.writes, http=self.http,
                    unchanged=replace(reports, audit_events=[]) == self.before and publications == self.publication_before,
                    audits=[dict(actor=a.actor_id, tenant=a.tenant_id, action=a.action, result=a.result,
                                 subject=a.aggregate_id, version=a.aggregate_version) for a in reports.audit_events])


class FinanceWorld:
    """Observe M14 in the shared workbench, after all synthetic setup commands."""

    def __init__(self, app):
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        from longhao_platform.synthetic_world import existing_world
        from modules.finance_control.ports import FakeRefundProvider

        self.app, self.state = app, app.state
        runtime = self.state.runtime
        self.world = existing_world(runtime)
        self.provider = self.world.service("M14", "refund_provider")
        service = self.world.service("M14", "service")
        receipt.require(runtime.config.environment == "test" and runtime.config.synthetic_providers
                        and self.world.tenant_id == receipt.TENANT and type(self.provider) is FakeRefundProvider
                        and service.refund_provider is self.provider, "isolated synthetic refund provider required")
        self.repository = service.repository
        self.actors = {p.authorization: (p.key, str(p.id)) for p in
                       (PERSONAS_BY_KEY["finance-operator"], PERSONAS_BY_KEY["sales"])}
        self.before = self.end = None
        self.http = []
        self.denied_reads = []
        self.writes = 0

    @staticmethod
    def check_access(client, runtime, path, attempts):
        """Capture resolved principals from the real authenticator, without storing credentials."""
        from unittest.mock import patch

        authenticate = runtime.authenticator.authenticate
        denials = []

        def observe(request):
            principal = authenticate(request)
            record.update(actor=str(principal.actor_id), tenant=str(principal.tenant_id), roles=sorted(principal.roles))
            return principal

        with patch.object(runtime.authenticator, "authenticate", observe):
            for key, suffix in attempts:
                record = {}
                response = client.get(path + suffix, headers={"Authorization": "Bearer synthetic-" + key})
                record.update(path=response.request.url.path, method=response.request.method,
                              status=response.status_code, body=response.json(), etag=response.headers.get("etag"),
                              correlation=response.headers["x-correlation-id"])
                denials.append(record)
        return denials

    def begin(self):
        self.before = self.repository.snapshot()
        self.counts = self.facts(self.before)

    def audit(self, event):
        return dict(actor=event.actor_id, tenant=event.tenant_id, action=event.action,
                    result=event.outcome, subject=event.aggregate_id)

    async def __call__(self, scope, receive, send):
        from starlette.datastructures import Headers

        if scope["type"] == "http":
            if scope["path"].startswith(self.prefix):
                if self.before is None:
                    self.begin()
                actor = self.actors.get(Headers(scope=scope).get("authorization"), (None, None))
                if scope["method"] == "GET":
                    return await observe_http(self.app, scope, receive, send, actor, self.http,
                                              denied_reads=self.denied_reads, anonymous_startup=self.startup)
            if self.before is not None and scope["method"] != "GET":
                self.writes += 1
        await self.app(scope, receive, send)

    def evidence(self, binding):
        if self.before is None:
            return dict(binding=binding, http=[])
        after = self.end or self.repository.snapshot()
        offset = len(self.before.audit_events)
        return dict(binding=binding, denials=self.denials, http=self.http, **self.originals,
                    before=self.counts, after=self.facts(after), writes=self.writes,
                    unchanged=replace(after, audit_events=after.audit_events[:offset]) == self.before,
                    audits=[self.audit(event) for event in after.audit_events[offset:]])


class UnknownRefund(FinanceWorld):
    """Create one timed-out M14 refund. Observe the original, never execute from the UI."""

    def __init__(self, app, summary, *, client=None):
        from fastapi.testclient import TestClient
        from longhao_platform.synthetic_seed import Seeder
        from qa.test_ux_v4_finance import approve_and_send, refund_body

        super().__init__(app)
        world = self.world
        self.product = app
        self.commission_run = summary["month_close"]["commission_run_id"]
        receipt.require(not self.provider.submit_calls, "unexpected prior refund")
        entry, = (row for row in summary["customers"] if row["member"] == "member-a")
        self.payment_id = entry["payment_id"]
        self.entry = entry
        with (nullcontext(client) if client else TestClient(app)) as client:
            seed = Seeder(client, world)
            payment = seed.call("finance-operator", "GET", f"/finance/payments/{self.payment_id}/trace").body
            body = refund_body(seed, entry, 500, recognition=payment["recognitions"][0]["recognition_id"], earned=500)
            path, self.identifier, self.key = approve_and_send(seed, body)
            original = seed.call("finance-operator", "GET", path + "/impact")
            self.impact = original.body
            row = self.repository.snapshot().refunds[receipt.TENANT, self.identifier]
            receipt.require(row.status == "reconciliation_required" and row.original_payment_id == self.payment_id
                            and row.provider_idempotency_key == self.key and self.provider.submit_calls == [self.key]
                            and original.etag == f'"{row.version}"' and self.impact["refund"] == row.to_api([])
                            and self.impact["source"] == payment, "wrong original refund or submission")
        self.originals = dict(impact=self.impact)

    def facts(self, state):
        row = state.refunds[receipt.TENANT, self.identifier]
        calls = self.provider.submit_calls
        return dict(id=row.id, original_payment_id=row.original_payment_id, state=row.status, version=row.version,
                    key_sha256=receipt.digest(row.provider_idempotency_key.encode()),
                    submit_calls=calls.count(self.key), total_submit_calls=len(calls), commands=len(state.idempotency),
                    refunds=len(state.refunds), journals=len(state.journals), outbox=len(state.outbox))


class RefundWorld(UnknownRefund):
    prefix = "/api/v1/finance/refunds"

    def __init__(self, app, summary, directory):
        from fastapi.testclient import TestClient

        super().__init__(app, summary)
        with TestClient(app) as client:
            self.denials = self.check_access(client, self.state.runtime, self.prefix + "/" + self.identifier, (
                ("sales", "/impact"), ("other-finance", ""), ("other-finance", "/impact"),
            ))
        subject = dict(id=self.identifier, original_payment_id=self.payment_id, version=self.impact["refund"]["version"])
        (directory / "refund-subject.json").write_text(json.dumps(subject), encoding="utf-8")
        self.startup = f"{self.prefix}/{self.identifier}/impact"


class RecoveryWorld(FinanceWorld):
    """Observe the registered recovery router and its actual M07/M09/M14 sources."""

    prefix = startup = "/api/v1/operations/recovery"

    def __init__(self, app, refund):
        super().__init__(app)
        runtime = self.state.runtime
        receipt.require(runtime._recovery_workbench.sources.world is self.world is refund.world,
                        "recovery must use the seeded workbench")
        self.store = runtime.store
        self.refund = refund
        self.identifier = refund.identifier
        self.denials = []  # Both refusals are measured during the interaction.
        self.originals = dict(refund.originals, denied_reads=self.denied_reads)

    def begin(self):
        from unittest.mock import Mock
        from modules.report_signature.domain import wire_time

        # Last read-only probe on the shared workbench. Count even a provider
        # invocation that creates no domain row (including an attempted retry).
        self.calls = {}
        for module, port, methods in (
            ("M07", "signature_provider", ("create_session", "lookup")),
            ("M09", "channel_send", ("send", "lookup")),
            ("M14", "refund_provider", ("query",)),
        ):
            adapter = self.world.service(module, port)
            receipt.require(adapter.is_fake and getattr(self.world.service(module, "service"), port) is adapter,
                            "expected shared synthetic provider")
            for method in methods:
                # S15.1 may already be observing refund queries. Preserve its counter.
                counter = getattr(adapter, method)
                if not isinstance(counter, Mock):
                    counter = Mock(wraps=counter)
                    setattr(adapter, method, counter)
                self.calls[f"{module}_{method}"] = counter
        super().begin()
        self.snapshots, self.initial = self.effects()
        state = self.before
        self.originals.update(
            provider=state.payments[receipt.TENANT, self.refund.payment_id].provider,
            attempts=[dict(id=a.id, correlation=a.correlation_id, outcome=a.outcome, at=wire_time(a.occurred_at))
                      for a in state.audit_events if a.tenant_id == receipt.TENANT
                      and a.aggregate_id == self.identifier and a.action == "m14.execute_refund"],
        )

    def facts(self, state):
        return self.refund.facts(state)

    def effects(self):
        from modules.recovery.service import RECOVERY_AGGREGATE, RECOVERY_COMMAND

        store = self.store
        signing, delivery = (self.world.modules[m].repository.snapshot() for m in ("M07", "M09"))
        effects = dict(
            calls={key: counter.call_count for key, counter in self.calls.items()},
            signature_requests=len(signing.signature_requests), signatures=len(signing.signatures),
            deliveries=len(delivery.deliveries), delivery_attempts=len(delivery.attempts),
            platform_commands=len(store._receipts), platform_outbox=len(store.outbox()),
            platform_audits=len(store.audits()),
            recovery_commands=sum(key[2] == RECOVERY_COMMAND for key in store._receipts),
            recovery_events=sum(e.event_type == "operations.recovery_recorded" for e in store.outbox()),
            recovery_cases=sum(key[1] == RECOVERY_AGGREGATE for key in store._aggregates),
        )
        return (signing, delivery), effects

    def evidence(self, binding):
        result = super().evidence(binding)
        if self.before is not None:
            states, final = self.effects()
            result.update(effects_before=self.initial, effects_after=final,
                          unchanged=result["unchanged"] and states == self.snapshots)
        return result


class ReconciliationWorld(FinanceWorld):
    """Use the unmatched settlement already imported by synthetic_seed.finance_operations."""

    prefix = "/api/v1/finance/reconciliation-items"
    startup = prefix + "?limit=30&state=open"

    def __init__(self, app, summary, refund):
        from fastapi.testclient import TestClient
        from unittest.mock import Mock

        super().__init__(app)
        self.refund = refund
        self.store = self.state.runtime.store
        self.import_id = summary["finance"]["settlement_import_id"]
        state = self.repository.snapshot()
        item, = state.reconciliation_items.values()
        self.identifier = item.id
        batch = state.settlement_imports[receipt.TENANT, self.import_id]
        asset = self.world.assets[batch.statement_asset_id]
        receipt.require(batch.statement_sha256 == asset.sha256 == receipt.digest(asset.content.encode())
                        and batch.exception_count == 1 and batch.status == "exceptions",
                        "missing synthetic settlement or attachment")
        with TestClient(app) as client:
            self.denials = self.check_access(client, self.state.runtime, self.prefix,
                                             [("other-finance", f"/{item.id}/source")])
        # The fake records submissions only. Observe actual lookups as well.
        self.provider.query = Mock(wraps=self.provider.query)
        source = dict(item=item.to_api([]), statement_line=item.source_line,
                      original_payment=None, resolution_evidence_asset_id=item.resolution_evidence_asset_id)
        self.originals = dict(source=source,
                              batch=dict(id=batch.id, asset=asset.asset_id, sha256=asset.sha256,
                                         ref=batch.batch_ref, date=batch.settlement_date.isoformat()),
                              denied_reads=self.denied_reads)

    def begin(self):
        super().begin()
        # In --all the refund probe precedes this one. The identical snapshot
        # closes its audit interval before the first reconciliation read.
        if self.refund:
            self.refund.end = self.before

    def audit(self, event):
        return dict(super().audit(event), id=event.id, at=event.occurred_at.isoformat())

    def facts(self, state):
        return dict(commands=len(state.idempotency), payments=len(state.payments), refunds=len(state.refunds),
                    journals=len(state.journals), imports=len(state.settlement_imports),
                    items=len(state.reconciliation_items), outbox=len(state.outbox),
                    platform_commands=len(self.store._receipts), platform_outbox=len(self.store.outbox()),
                    platform_audits=len(self.store.audits()), submit_calls=len(self.provider.submit_calls),
                    query_calls=self.provider.query.call_count)


class DeliveryWorld:
    """Seed one acknowledged callback before observation. Only observe App GETs thereafter."""

    def __init__(self, app, summary):
        from fastapi.testclient import TestClient
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        from longhao_platform.synthetic_seed import Seeder
        from longhao_platform.synthetic_world import existing_world
        from manual_scenarios import delivered_receipt
        from modules.legendflow_delivery.domain import wire_time

        self.app = app
        self.state = app.state
        runtime = self.state.runtime
        world = existing_world(runtime)
        receipt.require(runtime.config.environment == "test" and runtime.config.synthetic_providers
                        and world.tenant_id == receipt.TENANT, "synthetic delivery fixture required")
        self.store = runtime.store
        self.repositories = {m: world.modules[m].repository for m in ("M08", "M09")}
        self.actors = {p.authorization: (p.key, str(p.id)) for p in
                       (PERSONAS_BY_KEY["service-agent"], PERSONAS_BY_KEY["sales"])}
        research, = summary["research"]
        with TestClient(app) as client:
            seed = Seeder(client, world)
            accepted, = seed.call("service-agent", "GET", "/deliveries").body["items"]
            receipt.require(accepted["state"] == "accepted" and accepted["provider_message_ref"]
                            and accepted["publication_id"] == research["publication_id"]
                            and accepted["customer_id"] == summary["customers"][0]["customer_id"],
                            "unexpected delivery subject")
            callback = delivered_receipt(seed, accepted)

        # Independently pin the signed channel, audience member and applied
        # receipt. No bearer, signing key or webhook headers leave this setup.
        tenant = world.tenant_id
        m08, m09 = (repo.snapshot() for repo in self.repositories.values())
        pub = m08.publications[tenant, research["publication_id"]]
        report = world.modules["M07"].repository.read(lambda state: state.versions[tenant, research["report_version_id"]])
        channel, = (c for c in report.channel_texts if c["channel"] == "legendflow")
        row = m09.deliveries[tenant, accepted["id"]]
        recipient = m08.recipients[tenant, row.recipient_id]
        event = m09.receipts[tenant, callback["receipt"]]
        receipt.require(pub.report_version_id == report.id and pub.signature_id == report.signature_id
                        and pub.recommendation_version_ids == channel["recommendation_version_ids"]
                        and row.rendered_sha256 == channel["body_sha256"] == receipt.digest(channel["body"].encode())
                        and recipient.publication_id == row.publication_id == pub.id
                        and recipient.snapshot_id == pub.audience_snapshot_id and recipient.customer_id == row.customer_id
                        and recipient.entitlement_id == row.entitlement_id
                        and recipient.entitlement_version == row.checked_entitlement_version
                        and event.message_id == row.id and event.provider_event_id == callback["receipt_event"],
                        "mixed signed publication, recipient or receipt")
        self.publication = pub.to_api([])
        self.delivery = dict(row.to_api([]), entitlement_id=row.entitlement_id,
                             entitlement_version=row.checked_entitlement_version,
                             replaces_delivery_id=row.replaces_delivery_id,
                             receipts=[dict(id=event.id, event_id=event.provider_event_id, state=event.receipt_type,
                                            asset_id=event.provider_receipt_asset_id, sha256=event.payload_sha256,
                                            occurred_at=wire_time(event.provider_occurred_at),
                                            received_at=wire_time(event.received_at), applied=event.applied)])
        self.before = None
        self.http = []
        self.writes = 0

    def snapshot(self):
        states = {m: repo.snapshot() for m, repo in self.repositories.items()}
        counts = {m: dict(commands=len(state.idempotency), outbox=len(state.outbox)) for m, state in states.items()}
        counts["platform"] = dict(commands=len(self.store._receipts), outbox=len(self.store.outbox()))
        return states, counts

    async def __call__(self, scope, receive, send):
        from starlette.datastructures import Headers

        if scope["type"] == "http":
            if scope["path"].startswith(("/api/v1/publications", "/api/v1/deliveries")):
                # Earlier --all probes may legitimately write. Subsequent probes only read.
                if self.before is None:
                    self.before, self.counts = self.snapshot()
                if scope["method"] == "GET":
                    actor = self.actors.get(Headers(scope=scope).get("authorization"), (None, None))
                    return await observe_http(self.app, scope, receive, send, actor, self.http)
            if self.before is not None and scope["method"] != "GET":
                self.writes += 1
        await self.app(scope, receive, send)

    def evidence(self, binding):
        if self.before is None:
            return dict(binding=binding, http=[])
        after, counts = self.snapshot()
        audits = {}
        unchanged = True
        for module, state in after.items():
            before = self.before[module]
            offset = len(before.audit_events)
            unchanged &= replace(state, audit_events=state.audit_events[:offset]) == before
            audits[module] = [dict(actor=a.actor_id, tenant=a.tenant_id, action=a.action, result=a.result,
                                   subject=a.aggregate_id, version=a.aggregate_version)
                              for a in state.audit_events[offset:]]
        return dict(binding=binding, publication=self.publication, delivery=self.delivery, http=self.http,
                    audits=audits, unchanged=unchanged, before=self.counts, after=counts, writes=self.writes)


class PeopleWorld:
    """Read the existing synthetic signer projection. No extra People setup commands."""

    def __init__(self, app):
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        from longhao_platform.synthetic_world import existing_world

        self.app = app
        self.state = app.state
        runtime = self.state.runtime
        receipt.require(runtime.config.environment == "test" and runtime.config.synthetic_providers
                        and existing_world(runtime).tenant_id == receipt.TENANT, "synthetic People fixture required")
        self.store = runtime.store
        self.repository = runtime.people.repository
        self.actors = {p.authorization: (p.key, str(p.id)) for p in
                       (PERSONAS_BY_KEY["hr-supervisor"], PERSONAS_BY_KEY["member-a"])}
        projection = self.repository.read(receipt.TENANT)
        self.history = [change.project() for change in projection.changes.values()]
        self.directory = sorted(actor for tenant, actor in runtime.people.identities if tenant == receipt.TENANT)
        self.before = None
        self.http = []
        self.denied_reads = []
        self.writes = 0

    def snapshot(self):
        # The SQLite command ledger is independent of the platform command bus.
        with self.repository._connect() as db:
            commands, = db.execute("SELECT COUNT(*) FROM people_command").fetchone()
            projection = db.execute("SELECT tenant, payload FROM staff_work_projection ORDER BY tenant").fetchall()
        return dict(people_commands=commands, projection=receipt.canonical(projection),
                    platform_commands=len(self.store._receipts), outbox=len(self.store.outbox()))

    async def __call__(self, scope, receive, send):
        from starlette.datastructures import Headers

        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        # In --all the preceding probes legitimately issue commands. Start at
        # the first People GET, after fixture preparation and those interactions.
        if scope["path"].startswith("/api/v1/people/"):
            if self.before is None:
                self.before = self.snapshot()
                self.audit_start = len(self.store.audits())
            actor = self.actors.get(Headers(scope=scope).get("authorization"), (None, None))
            if scope["method"] == "GET":
                return await observe_http(self.app, scope, receive, send, actor, self.http,
                                          denied_reads=self.denied_reads)
        if self.before is not None and scope["method"] != "GET":
            self.writes += 1
        await self.app(scope, receive, send)

    def evidence(self, binding):
        if self.before is None:
            return dict(binding=binding, http=[])
        audits = self.store.audits()[self.audit_start:]
        return dict(binding=binding, directory=self.directory, history=self.history, http=self.http,
                    before=self.before, after=self.snapshot(), writes=self.writes, denied_reads=self.denied_reads,
                    audits=[dict(tenant=str(a.tenant_id), actor=str(a.actor_id), action=a.action,
                                 outcome=a.outcome, correlation=str(a.correlation_id)) for a in audits])


class ServiceFlow:
    """S14.1 to S14.3 with real commands, in their own Apps so the read-only S14.2 world keeps zero writes.

    The host name picks the stage: review-full.localhost, invited.localhost, desk.localhost. A stage only sets
    what the synthetic calendar or contract source answers. Every business write comes from the browser."""

    def __init__(self):
        import runpy
        from unittest.mock import patch

        self.http, self.ids, self.apps, self.seeds = [], {}, {}, {}
        self.denied_slots = set()
        with patch.object(sys, "path", [str(receipt.ROOT), *sys.path]):
            scenario = runpy.run_path(str(Path("tests/diagnostics/ux5-opportunity-source-order.py").resolve()))["scenario"]
            for name in ("review", "invited"):
                with scenario() as (seed, subject):
                    self.keep(name, seed, self.annual(seed, subject, invited=name == "invited"))
            from qa.test_ux_v4_service import service_seeder

            with service_seeder() as seed:
                self.keep("desk", seed, self.desk(seed))
        self.sales = {name: self.sales_effects(seed) for name, seed in self.seeds.items()}

    def keep(self, name, seed, ids):
        from longhao_platform.synthetic_identities import PERSONAS

        receipt.require(seed.world.tenant_id == receipt.TENANT and not seed.world.failures, "synthetic flow fixture required")
        self.apps[name], self.seeds[name], self.ids[name] = seed.client.app, seed, ids
        self.actors = {row.authorization: (row.key, seed.actor(row.key)) for row in PERSONAS}

    @staticmethod
    def sales_effects(seed):
        from tests.modules.service_cases.test_ux5_service_subflow_behavior import sales_effects

        return sales_effects(seed)

    @staticmethod
    def annual(s, subject, *, invited):
        from datetime import datetime, timedelta
        from longhao_platform.synthetic_seed import iso
        from qa.test_ux_v4_crm import generate
        from qa.test_ux_v4_service import AGENT, ANALYST, detail
        from tests.modules.service_cases.test_ux5_annual_review import Availability
        from tests.modules.service_cases.test_ux5_service_subflow_behavior import qualify, to_adviser

        now = datetime.fromisoformat(subject["as_of"])
        service = s.service("M13", "service")
        service._clock = lambda: now
        service.review_availability = Availability()
        service.no_response_after = timedelta(0)  # The waiting period is not approved (TBD).
        s.now = now
        qualify(s, ANALYST, until=now + timedelta(days=9))
        generate(s, "S06")
        case, = s.call(AGENT, "GET", "/service-cases?queue=advisory").body["items"]
        to_adviser(s, case["id"])
        slots = [now + timedelta(days=1), now + timedelta(days=2)]
        service.review_availability.slots |= {(s.world.tenant_id, case["id"], s.actor(ANALYST), at) for at in slots}
        ids = dict(case=case["id"], slots=[iso(at) for at in slots])
        if invited:
            s.call(AGENT, "POST", f"/service-cases/{case['id']}/annual-review",
                   dict(action="scheduled", appointment_at=ids["slots"][0]), etag=detail(s, case["id"]).etag)
            ids["notice"] = ServiceFlow.delivered(s, case["id"], now)
        return ids

    @staticmethod
    def delivered(s, case_id, at):
        """One reply the synthetic channel sent and confirmed, at the module's own clock."""
        from unittest.mock import patch
        from tests.modules.service_cases import test_ux5_service_subflow_behavior as flow

        with patch.object(flow, "current_time", lambda: at):
            return flow.delivery_receipt(s, flow.send_reply(s, case_id, "status"))

    @staticmethod
    def desk(s):
        from datetime import timedelta
        from longhao_platform.synthetic_seed import _consent, iso, onboard_customer, publish_research, seed_configuration
        from modules.service_cases.ports import WorkSession
        from qa.test_ux_v4_service import AGENT, MEMBER, REVIEWER, detail, handoff, open_case
        from tests.modules.service_cases import test_ux5_service_subflow_behavior as flow
        from tests.modules.service_cases.test_ux5_case_continuity import briefing, withdraw

        s.service("M13", "service").no_response_after = timedelta(0)
        profile = onboard_customer(s, seed_configuration(s), MEMBER, "合成標準會員甲", "+886900000101")
        customer, contract = profile["customer_id"], profile["contract_id"]
        usable, recalled = publish_research(s), publish_research(s, instrument="2317", title="合成撤回研究")

        def case(subject, category, **extra):
            return open_case(s, customer, category, subject=subject, contract_id=contract, **extra).body["id"]

        ids = dict(question=case("合成報告風險假設詢問", "research_question", service_origin="contract_service",
                                 publication_id=usable["publication_id"]))
        flow.to_adviser(s, ids["question"])
        ids["handed"] = case("合成登入問題", "access")
        s.call(AGENT, "POST", f"/service-cases/{ids['handed']}/escalations", dict(
            target_queue="technical", reason_code="查登入服務商紀錄", due_at=iso(s.now + timedelta(days=1)),
            minimum_necessary_context_asset_id=s.asset("合成登入錯誤紀錄").asset_id), etag=detail(s, ids["handed"]).etag)
        ids["restricted"] = case("合成專責事項", "billing")
        s.call(AGENT, "POST", f"/service-cases/{ids['restricted']}/escalations", dict(
            target_queue="compliance", reason_code="synthetic_sensitive_reason", due_at=iso(s.now + timedelta(days=1)),
            minimum_necessary_context_asset_id=s.asset("合成受限事證").asset_id), etag=detail(s, ids["restricted"]).etag)
        ids["withdrawn"] = case("合成引用已撤回研究", "contract", publication_id=recalled["publication_id"])
        withdraw(s, recalled["publication_id"])
        ids["refund"] = flow.complain(s, profile, subject="合成申訴退款", payment_id=profile["payment_id"])["id"]
        handoff(s, ids["refund"], detail(s, ids["refund"]).etag, "compliance", s.asset("合成申訴證據").asset_id, target=s.actor(REVIEWER))
        ids["refund_id"], _ = flow.refund_in_doubt(s, profile, ids["refund"])
        for name in ("done", "silent"):
            ids[name] = case(dict(done="合成帳單說明", silent="合成帳單通知")[name], "billing")
            ids[name + "_notice"] = flow.delivery_receipt(s, flow.send_reply(s, ids[name], "billing_explanation"))
        s.service("M13", "work_times").register(s.world.tenant_id, ids["done"], WorkSession(
            "synthetic-call-1", s.actor(AGENT), flow.current_time(), 18))
        served, row = flow.attended_service(s, profile, usable["publication_id"])
        flow.activity_costs(s, row, amount=None, complete=False, budget="900", estimate="1100")
        ids["served"] = served["id"]
        ids["activity"] = s.call(AGENT, "POST", "/service-activities", briefing(s, profile, usable)).body["id"]
        ids["willing"] = s.call(AGENT, "POST", "/service-activities", briefing(
            s, profile, usable, title="合成會員交流會")).body["id"]
        ids["consent"] = _consent(s, customer, "marketing", "synthetic activity follow-up")
        ids["signed_in"] = s.asset("合成簽到").asset_id
        return ids

    def stage(self, host):
        """Returns the App behind one stage after setting what its synthetic sources answer."""
        name = host.removesuffix(".localhost")
        world = "review" if name.startswith("review-") else name
        if host == name or world not in self.apps or name not in receipt.SERVICE_STAGES:
            return None, None
        if world == "review":
            from modules.service_cases.synthetic_annual_review import SyntheticAnnualReviewSource
            from tests.modules.service_cases.test_ux5_annual_review import Availability

            service = self.seeds[world].service("M13", "service")
            calendar = Availability()
            if name != "review-full":
                case = service.repository.snapshot().cases[receipt.TENANT, self.ids[world]["case"]]
                from datetime import datetime

                calendar.slots = {(receipt.TENANT, case.id, case.assignee_id, datetime.fromisoformat(at))
                                  for at in self.ids[world]["slots"]}
            service.review_availability = calendar
            source = SyntheticAnnualReviewSource(self.seeds[world].world)
            if name == "review-outage":
                def due(tenant, at):
                    raise OSError("synthetic contract source outage")
                source.due = due
            service.annual_review_source = source
        return name, self.apps[world]

    async def __call__(self, scope, receive, send):
        from datetime import UTC, datetime
        from starlette.datastructures import Headers
        from starlette.responses import JSONResponse, Response

        headers = Headers(scope=scope)
        stage, app = self.stage(headers.get("host", "").split(":")[0])
        if app is None:
            return await Response(status_code=404)(scope, receive, send)
        if scope["path"] == "/internal/service-flow":
            world = "review" if stage.startswith("review-") else stage
            return await JSONResponse(self.ids[world])(scope, receive, send)
        actor = self.actors.get(headers.get("authorization"))
        if not actor or scope["method"] == "GET":
            return await app(scope, receive, send)
        row = dict(at=datetime.now(UTC).isoformat(), stage=stage, actor=actor[0], method=scope["method"], path=scope["path"],
                   key=headers.get("idempotency-key"), etag=headers.get("if-match"))

        async def observe(message):
            if message["type"] == "http.response.start":
                replayed = Headers(raw=message["headers"]).get("idempotency-replayed") == "true"
                self.http.append(dict(row, status=message["status"], replayed=replayed,
                                      operation=scope["route"].operation_id))
            await send(message)

        await app(scope, receive, observe)

    def evidence(self):
        """What the modules stored, read from their repositories rather than from any screen or response."""
        reviews, cases, time_records = {}, {}, []
        for name, seed in self.seeds.items():
            receipt.require(not seed.world.failures, "synthetic flow relay failed")
            state = seed.world.modules["M13"].repository.snapshot()
            if name != "desk":
                case, = state.cases.values()
                history = case.annual_review.history
                reviews[name] = dict(cases=len(state.cases), status=case.annual_review.status,
                                     due_kept=case.annual_review.original.due_at == case.annual_review.current.due_at,
                                     steps=[[step.action, step.reason] for step in history],
                                     fulfillments=len(state.fulfillments), sales_unchanged=self.sales_effects(seed) == self.sales[name])
                continue
            for key in ("question", "handed", "restricted", "withdrawn", "refund", "done", "silent"):
                case = state.cases[receipt.TENANT, self.ids[name][key]]
                cases[key] = dict(
                    state=case.status,
                    progress=[e.next_step for e in state.sla_events.values() if e.case_id == case.id and e.action == "progress"],
                    resolutions=[r.resolution_code for r in state.case_resolutions.values() if r.case_id == case.id],
                    minutes=[[f.minutes_spent, f.source_minutes, f.correction_reason] for f in state.fulfillments.values()
                             if f.case_id == case.id])
            # Which stored entry each correction replaces. The receipt checks the correction's path against it.
            time_records = [[f.id, f.corrects_id] for f in state.fulfillments.values() if f.case_id == self.ids[name]["done"]]
            activity, = (row for row in state.activities.values() if row.id == self.ids[name]["activity"])
            person, = activity.participants
            refund = seed.world.modules["M14"].repository.snapshot().refunds[receipt.TENANT, self.ids[name]["refund_id"]]
            cases["activity"] = dict(attendance=person.attendance, follow_up=person.follow_up, revisions=len(person.revisions),
                                     sales_unchanged=self.sales_effects(seed) == self.sales[name])
            willing = state.activities[receipt.TENANT, self.ids[name]["willing"]]
            attendee, = willing.participants
            opened = [c for c in state.cases.values() if c.activity_id == willing.id]
            if len(opened) == 1:
                follow, = opened
                self.ids[name]["follow"] = follow.id
                cases["follow"] = dict(state=follow.status, origin=follow.service_origin, attendance=attendee.attendance,
                                       agreement=attendee.follow_up, customer_matches=follow.customer_id == attendee.customer_id,
                                       consent_matches=follow.contact_consent_id == attendee.contact_consent_id == self.ids[name]["consent"])
            cases["refund"]["refund"] = refund.status
        return dict(ids=self.ids, http=self.http, reviews=reviews, cases=cases, time_records=time_records)


class ServiceWorld:
    """Observe the real M13 HTTP boundary without replacing requests or responses."""

    def __init__(self, app, summary):
        from datetime import UTC, datetime
        from fastapi.testclient import TestClient
        from longhao_platform.synthetic_seed import Seeder, iso
        from longhao_platform.synthetic_world import existing_world
        from qa import test_ux_v4_service as qa

        self.app = app
        self.state = app.state
        runtime = app.state.runtime
        world = existing_world(runtime)
        receipt.require(runtime.config.environment == "test" and runtime.config.synthetic_providers
                        and world.tenant_id == receipt.TENANT, "synthetic service fixture required")
        customer, = (item for item in summary["customers"] if item["member"] == qa.MEMBER)
        answered, = (item for item in summary["service_cases"] if item["stage"] == "responded")
        with TestClient(app) as client:
            seed = Seeder(client, world)
            self.repository = seed.service("M13", "service").repository
            opened = qa.open_case(seed, customer["customer_id"], "billing", contract_id=customer["contract_id"])
            case_id = opened.body["id"]
            note = seed.call(qa.AGENT, "POST", f"/service-cases/{case_id}/interactions", {
                "channel": "web", "direction": "internal", "occurred_at": iso(datetime.now(UTC)),
                "content_asset_id": seed.asset("Synthetic service note").asset_id, "summary": "核對合成契約期間",
            }, etag=opened.etag)
            queue = seed.call(qa.AGENT, "GET", "/service-cases?limit=25&queue=support").body["items"]
            self.cases = [next(row for row in queue if row["id"] == key) for key in (case_id, answered["case_id"])]
            self.owners = {key: world.modules[key].repository for key in ("M02", "M14")}
            self.source = dict(customer=customer["customer_id"], contract=customer["contract_id"], payment=customer["payment_id"],
                               note=note.body["id"], draft=answered["draft_id"], response=answered["response_id"])
            self.actors = {qa.auth(key)["Authorization"]: (key, seed.actor(key)) for key in (qa.AGENT, "sales")}
        self.source["originals"] = self.originals()
        self.fixture = self.facts(self.repository.snapshot())
        self.before = None
        self.http = []
        self.flow = None  # serve() adds it. Offline read tests do not need the three extra Apps.

    def originals(self):
        """The records each owner stored for the two cases. No part is read from a case response.

        In --all, S16.2 opens another refund for this customer. It belongs to no case and is not a service fact."""
        def pick(row, *names):
            return {name: value.isoformat() if hasattr(value := getattr(row, name), "isoformat") else value for name in names}

        case_ids = {row["id"] for row in self.cases}
        state = self.repository.snapshot()
        return dict(
            cases=[pick(row, "id", "case_number", "customer_id", "contract_id", "payment_id", "publication_id", "delivery_id",
                        "activity_id", "joined_to_case_id", "original_content_asset_id", "category", "status", "subject",
                        "description", "intake_channel", "created_at") | dict(research=row.research_request is not None)
                   for row in state.cases.values()],
            events=[pick(row, "case_id", "action", "occurred_at", "actor_id", "reason_code", "target_queue", "restricted",
                         "note", "next_step", "next_step_due_at")
                    for row in state.sla_events.values() if row.case_id in case_ids],
            contracts=[pick(row, "id", "customer_id", "status", "terminated_at")
                       for row in self.owners["M02"].read(lambda owner: list(owner.contracts.values()))
                       if row.id == self.source["contract"]],
            refunds=[pick(row, "id", "case_id", "customer_id", "contract_id", "original_payment_id", "status")
                     for row in self.owners["M14"].read(lambda owner: list(owner.refunds.values()))
                     if row.case_id is not None])

    async def __call__(self, scope, receive, send):
        from starlette.datastructures import Headers

        if scope["type"] == "http" and self.flow and Headers(scope=scope).get("host", "").split(":")[0].endswith(".localhost"):
            return await self.flow(scope, receive, send)
        if scope["type"] != "http" or not scope["path"].startswith("/api/v1/service-cases"):
            return await self.app(scope, receive, send)
        actor = self.actors.get(Headers(scope=scope).get("authorization"))
        # Readiness and identity load independently. An anonymous startup request
        # cannot supply evidence for either of the two authenticated roles.
        if not actor:
            return await self.app(scope, receive, send)
        # In --all, S00.1's work-items projection also audits M13 list reads.
        # Start the service interval with the first direct App request.
        if self.before is None:
            self.before = self.repository.snapshot()
        await observe_http(self.app, scope, receive, send, actor, self.http, service=True)

    @staticmethod
    def facts(state):
        from collections import Counter

        return dict(commands=Counter(key[2] for key in state.idempotency), cases=len(state.cases),
                    interactions=len(state.interactions), resolutions=len(state.case_resolutions),
                    dispatches=len(state.response_dispatches), attempts=len(state.response_attempts),
                    outbox=len(state.outbox))

    def evidence(self, binding):
        after = self.repository.snapshot()
        if self.before is None:
            return dict(binding=binding, fixture=self.fixture, http=[])
        offset = len(self.before.audit_events)
        unchanged = (replace(after, audit_events=after.audit_events[:offset]) == self.before
                     and self.originals() == self.source["originals"])
        return dict(binding=binding, cases=self.cases, source=self.source, http=self.http, fixture=self.fixture,
                    before=self.facts(self.before), after=self.facts(after), unchanged=unchanged,
                    **(dict(flow=self.flow.evidence()) if self.flow else {}),
                    audits=[dict(actor=a.actor_id, tenant=a.tenant_id, action=a.action, result=a.result,
                                 case=a.aggregate_id, version=a.aggregate_version)
                            for a in after.audit_events[offset:]])


class ReadOnlyWorld:
    async def __call__(self, scope, receive, send):
        from starlette.datastructures import Headers
        from starlette.responses import Response

        if scope["type"] == "http":
            if scope["method"] != "GET":
                self.writes += 1
                return await Response(status_code=405)(scope, receive, send)
            if scope["path"].startswith("/api/"):
                auth = Headers(scope=scope).get("authorization")
                actor = next(((p.key, str(p.id)) for p in self.actors if auth == p.authorization), (None, None))
                return await self.observe(scope, receive, send, actor)
        await self.app(scope, receive, send)

    async def observe(self, scope, receive, send, actor):
        await observe_http(self.app, scope, receive, send, actor, self.http)

    def evidence(self, binding):
        after = self.repository.snapshot()
        count = len(self.before.audit_events)
        return dict(binding=binding, id=self.identifier, history=self.history, http=self.http, writes=self.writes,
                    before=self.counts, after=self.facts(after),
                    unchanged=replace(after, audit_events=after.audit_events[:count]) == self.before,
                    audits=[dict(correlation=a.correlation_id, actor=a.actor_id, action=a.action, tenant=a.tenant_id,
                                 subject=a.aggregate_id, version=a.aggregate_version, result=a.result)
                            for a in after.audit_events[count:]])


class RevenueWorld(ReadOnlyWorld):
    """Isolate UI-30 so every API request, including the embedded analytics, is observed."""

    def __init__(self, directory):
        from datetime import UTC, datetime, timedelta
        from fastapi.testclient import TestClient
        from longhao_platform import synthetic_seed as seed
        from longhao_platform.app import PlatformRuntime
        from longhao_platform.http import create_app
        from longhao_platform.store import InMemoryAtomicStore
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        from longhao_platform.synthetic_world import existing_world
        from modules.commissions.repository import InMemoryRepository as CommissionRepository
        from modules.finance_control.domain import wire_time
        from modules.finance_control.repository import InMemoryRepository as FinanceRepository
        from qa.test_ux_v4_finance import TwoTenantAuthenticator

        binding = receipt.decode((directory / "revenue-binding.json").read_bytes())
        runtime = PlatformRuntime.bootstrap(authenticator=TwoTenantAuthenticator())
        self.app = create_app(runtime)
        self.store = runtime.store
        world = existing_world(runtime)
        receipt.require(runtime.config.environment == "test" and runtime.config.synthetic_providers
                        and isinstance(self.store, InMemoryAtomicStore) and world.tenant_id == receipt.TENANT,
                        "isolated synthetic revenue app required")
        self.repository = world.service("M14", "service").repository
        self.commissions = world.modules["M12"].repository
        receipt.require(isinstance(self.repository, FinanceRepository)
                        and isinstance(self.commissions, CommissionRepository), "memory ledgers required")
        self.actors = [PERSONAS_BY_KEY[k] for k in ("finance-operator", "sales")]
        self.http, self.writes = [], 0
        with TestClient(self.app) as client:
            demo = seed.Seeder(client, world)
            seed.onboard_customer(demo, seed.seed_configuration(demo), "member-a", "合成客戶甲", "+886900000101")
            start, end = seed._month(demo.now)
            previous, _ = seed._month(demo.now.replace(day=1) - timedelta(days=1))
            cutoff = seed.iso(datetime.now(UTC))
            # A distinct, unposted control makes a stale selection observable in either list order.
            # Bind the control to this capture without inventing a policy (UC-15-B E01).
            # The receipt verifier independently derives the same instant from its own context.
            micros = int(receipt.canonical(binding)[:16], 16) % 86_400_000_000
            control = datetime.fromisoformat(previous).replace(tzinfo=UTC) + timedelta(microseconds=micros)
            demo.call("finance-operator", "POST", "/finance/revenue-runs", dict(
                period_start=previous, period_end=start, dry_run=True,
                cutoff_at=control.isoformat(timespec="microseconds").replace("+00:00", "Z"),
                recognition_policy_version="service_period_straight_line_v1"))
            pending = demo.call("finance-operator", "POST", "/finance/revenue-runs", dict(
                period_start=start, period_end=end, dry_run=False, cutoff_at=cutoff,
                recognition_policy_version="service_period_straight_line_v1"))
            identifier = pending.body["id"]
            demo.call("finance-checker", "POST", f"/finance/revenue-runs/{identifier}/approval", dict(
                decision="approve", calculation_manifest_sha256=pending.body["calculation_manifest_sha256"],
                reason_code="schedule_reconciled", review_evidence_id=demo.asset("synthetic review").asset_id),
                etag=pending.etag)
            world.tick()
            self.denials = FinanceWorld.check_access(client, runtime, "/api/v1/finance/revenue-runs",
                                                     [("other-finance", "/" + identifier)])
        self.before = self.repository.snapshot()
        self.prior = self.commissions.snapshot()
        self.counts = self.facts(self.before, self.prior)
        posted = self.before.revenue_runs[receipt.TENANT, identifier]
        recognition, = self.before.revenue_recognitions.values()
        journal = self.before.journals[receipt.TENANT, posted.journal_ids[0]]
        receipt.require(not world.failures and posted.included_schedule_ids == [recognition.schedule_id]
                        and journal.status == "posted" and journal.source_type == "revenue"
                        and journal.source_id == posted.id == recognition.run_id
                        and posted.approved_by == journal.approved_by == recognition.confirmed_by == receipt.FINANCE_CHECKER
                        and posted.prepared_by == journal.prepared_by == receipt.FINANCE_OPERATOR
                        and posted.currency == journal.currency == recognition.currency == "TWD"
                        and posted.recognition_policy_version == recognition.policy_version
                        and posted.recognized_untaxed_total == recognition.untaxed_amount, "unlinked revenue posting")
        schedule = self.before.service_schedules[receipt.TENANT, recognition.schedule_id]
        invoice = self.before.invoices[receipt.TENANT, schedule.invoice_id]
        self.originals = dict(
            rows=[row.to_api([]) for _, row in sorted(self.before.revenue_runs.items())],
            service=dict(contract=invoice.contract_id, contract_service=schedule.contract_service_id, invoice=invoice.id,
                         start=schedule.period_start.isoformat(), end=schedule.period_end.isoformat(),
                         untaxed=str(schedule.untaxed_amount), collected=format(invoice.paid_amount.normalize(), "f")),
            cutoff=wire_time(posted.cutoff_at), schedule=recognition.schedule_id,
            recognition=recognition.id, journal=journal.id,
            lines=[[line.account_code, str(line.debit), str(line.credit)] for line in journal.lines])

    def facts(self, state, commissions):
        return dict(runs=len(state.revenue_runs), recognitions=len(state.revenue_recognitions),
                    journals=len(state.journals), payments=len(state.payments), refunds=len(state.refunds),
                    commands=len(state.idempotency), outbox=len(state.outbox),
                    payables=len(commissions.entries), adjustments=len(commissions.adjustments),
                    payout_batches=len(commissions.payout_batches), payout_lines=len(commissions.payout_lines),
                    platform_commands=len(self.store._receipts), platform_outbox=len(self.store.outbox()),
                    platform_audits=len(self.store.audits()))

    def evidence(self, binding):
        after, commissions = self.repository.snapshot(), self.commissions.snapshot()
        offset = len(self.before.audit_events)
        return dict(binding=binding, http=self.http, writes=self.writes, denials=self.denials, **self.originals,
                    before=self.counts, after=self.facts(after, commissions),
                    unchanged=replace(after, audit_events=after.audit_events[:offset]) == self.before
                    and commissions == self.prior,
                    audits=[dict(id=a.id, at=a.occurred_at.isoformat(), actor=a.actor_id, tenant=a.tenant_id,
                                 action=a.action, subject=a.aggregate_id, result=a.outcome)
                            for a in after.audit_events[offset:]])


class AmlWorld(ReadOnlyWorld):
    """Use the native M04 composition and start observation only after drafting."""

    def __init__(self, directory):
        from longhao_platform.http import create_app
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        from modules.aml_cft import filing
        from modules.aml_cft.synthetic_filing import SyntheticFilingProvider

        # The native-entry helpers import their local pytest conftest by name.
        original_path = sys.path.copy()
        previous = sys.modules.pop("conftest", None)
        sys.path.insert(0, str(Path("tests/modules/aml_cft").resolve()))
        try:
            from test_ux5_filing_composition import _actors, _bootstrap_m04, _open_case
        finally:
            sys.path[:] = original_path
            sys.modules.pop("conftest", None)
            if previous is not None:
                sys.modules["conftest"] = previous

        composed = _bootstrap_m04()
        self.repository = composed.repository
        self.provider = composed.filing_provider
        self.store = composed.runtime.store
        self.actors = [PERSONAS_BY_KEY[key] for key in ("aml-officer", "sales")]
        receipt.require(composed.tenant_id == receipt.TENANT and type(self.provider) is SyntheticFilingProvider
                        and composed.runtime.config.environment == "test", "synthetic AML fixture required")
        actors = _actors(composed.tenant_id)
        actors["officer"] = replace(actors["officer"], actor_id=str(self.actors[0].id))
        self.identifier, asset, _ = _open_case(composed, actors)
        for i in (1, 2):
            composed.service.command_aml_filing(
                actors["officer"], self.identifier,
                dict(action="draft", content=f"合成受限申報紀錄 {i}", restricted_evidence_ids=[asset]),
                expected_version=i, idempotency_key=f"uat-draft-{i}")
        self.app = create_app(composed.runtime)
        self.before = self.repository.snapshot()
        self.counts = self.facts(self.before)
        key = (receipt.TENANT, self.identifier)
        self.history = dict(version=self.before.cases[key].version,
                            revisions=[filing.detail(row) for row in self.before.filings[key]])
        self.http = []
        self.writes = 0
        subject = dict(id=self.identifier, history=self.history, images=receipt.AML_IMAGES,
                       steps=list(receipt.aml_steps(self.identifier, self.history["revisions"])))
        (directory / "aml-subject.json").write_text(json.dumps(subject), encoding="utf-8")

    def facts(self, state):
        return dict(outbox=len(state.outbox), commands=len(state.idempotency), receipts=len(state.filing_receipts),
                    platform_commands=len(self.store._receipts), platform_outbox=len(self.store.outbox()),
                    submissions=len(self.provider.submissions), lookups=len(self.provider.lookups))



class ProfileWorld(ReadOnlyWorld):
    """Use the M01 plugin, including the native principal resolver and HTTP router."""

    def __init__(self, directory):
        from datetime import UTC, datetime, timedelta
        from uuid import uuid4

        from longhao_platform.app import PlatformRuntime
        from longhao_platform.http import create_app
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        from longhao_platform.synthetic_world import existing_world
        from modules.customer_identity_application.domain import ActorContext
        from modules.customer_identity_application.ports import VerifiedIdentity

        runtime = PlatformRuntime.bootstrap()
        self.app = create_app(runtime)
        world = existing_world(runtime)
        self.store = runtime.store
        self.repository = world.modules["M01"].repository
        receipt.require(runtime.config.environment == "test" and runtime.config.synthetic_providers
                        and world.tenant_id == receipt.TENANT and self.repository.is_fake, "synthetic M01 required")
        self.actors = [PERSONAS_BY_KEY[key] for key in ("cms-operator", "finance-operator")]
        adapter = ActorContext(world.tenant_id, str(uuid4()), frozenset({"legendflow_adapter"}), principal_type="service")
        service = world.service("M01", "service")
        now = datetime.now(UTC)

        def receive(identifier, proof, version, **fields):
            result = service.receive_legendflow_registration(adapter, dict(
                event_id=str(uuid4()), registration_id=identifier, event_version=version,
                verified_identity_proof_ref=proof, occurred_at=datetime.now(UTC).isoformat(),
                submission_state="submitted" if fields else "unsubmitted", **fields), idempotency_key=str(uuid4()))
            receipt.require(result.status == 202, "M01 registration failed")
            return result.data

        def customer(label):
            proof = world.register_asset(label).asset_id
            world.service("M01", "identity_provider").register(proof, VerifiedIdentity(
                "legendflow", proof, "https://legendflow.example.invalid", "longhao-ops",
                now, now + timedelta(hours=1), "aal2", label, None, None))
            return proof, receive(str(uuid4()), proof, 1)

        _, other = customer("合成核對乙")
        proof, first = customer("合成核對甲")
        self.identifier = first["id"]
        answers = world.register_asset("profile answers", customer_id=first["customer_id"])
        pdf = world.register_asset("profile attachment", customer_id=first["customer_id"])
        latest = receive(self.identifier, proof, 2, answers_version="Q-2", answer_snapshot_asset_id=answers.asset_id,
                         answer_sha256=answers.sha256, attachments=[dict(asset_id=pdf.asset_id, attachment_version=3,
                         media_type="application/pdf", readable=True, sha256=pdf.sha256)])
        self.history = dict(first=first, latest=latest, other=other["customer_id"])
        self.before = self.repository.snapshot()
        self.counts = self.facts(self.before)
        self.http = []
        self.writes = 0
        (directory / "profile-subject.json").write_text(
            json.dumps(dict(self.history, steps=list(receipt.profile_steps(self.history)))), encoding="utf-8")

    async def observe(self, scope, receive, send, actor):
        # Platform middleware replaces M01's correlation header. Bind the
        # independently generated M01 audit ID to this exact serial exchange.
        offset = self.repository.read(lambda state: len(state.audit_events))
        await super().observe(scope, receive, send, actor)
        self.http[-1]["audit_ids"] = self.repository.read(
            lambda state: [event.correlation_id for event in state.audit_events[offset:]])

    def facts(self, state):
        return dict(customers=len(state.customers), registrations=len(state.registrations),
                    commands=len(state.idempotency), outbox=len(state.outbox),
                    platform_commands=len(self.store._receipts), platform_outbox=len(self.store.outbox()))


class ComplianceWorld(ReadOnlyWorld):
    """A single proposal on an empty test runtime, before the read-only interval."""

    def __init__(self, directory):
        from copy import deepcopy
        from fastapi.testclient import TestClient
        from longhao_platform.app import PlatformRuntime
        from longhao_platform.http import create_app
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        from longhao_platform.synthetic_world import existing_world
        from qa.test_ux_v4_compliance import REVIEWER, asset, read, write

        binding = receipt.decode((directory / "compliance-binding.json").read_bytes())
        runtime = PlatformRuntime.bootstrap()
        self.app = create_app(runtime)
        self.store = runtime.store
        self.world = existing_world(runtime)
        receipt.require(runtime.config.environment == "test" and runtime.config.synthetic_providers
                        and self.world.tenant_id == receipt.TENANT == binding["tenant_id"], "synthetic M14 required")
        self.actors = [PERSONAS_BY_KEY[key] for key in (REVIEWER, "sales")]
        with TestClient(self.app) as client:
            board = read(client, "/policies", REVIEWER)
            receipt.require(board.status_code == 200 and board.json()["version"] == 1, "expected empty policy board")
            fields = receipt.proposal(binding)
            for key, suffix in receipt.POLICY_ASSETS.items():
                fields[key] = asset(client, fields["change_summary"] + suffix, REVIEWER)["asset_id"]
            result = write(client, "/policies/versions", fields, REVIEWER, version=1)
            receipt.require(result.status_code == 201, "synthetic proposal failed")
            self.board = result.json()
        self.binding = binding
        self.unexpected_reads = 0
        self.before = deepcopy(self.snapshot())
        self.http = []
        self.writes = 0

    async def observe(self, scope, receive, send, actor):
        from starlette.responses import Response

        # The App mounts Materials first, including after the identity switch.
        # Reject any other API call before it reaches a module.
        index = len(self.http) % len(receipt.POLICY_READS)
        path = "/api/v1/compliance/" + receipt.POLICY_READS[index]
        expected = self.actors[index // 2]
        if scope["path"] != path or scope["query_string"] or actor != (expected.key, str(expected.id)):
            self.unexpected_reads += 1
            return await Response(status_code=403)(scope, receive, send)
        await super().observe(scope, receive, send, actor)

    def snapshot(self):
        return dict(commands=self.store._receipts, aggregates=self.store._aggregates,
                    outbox=self.store.outbox(), audits=self.store.audits(), assets=self.world.assets)

    def evidence(self, binding):
        after = self.snapshot()
        receipt.require(receipt.same(binding, self.binding), "changed compliance binding")
        return dict(binding=binding, board=self.board, writes=self.writes, http=self.http,
                    unexpected_reads=self.unexpected_reads,
                    before={key: len(value) for key, value in self.before.items()},
                    after={key: len(value) for key, value in after.items()}, unchanged=self.before == after)


def build_worlds(directory):
    from contextlib import ExitStack
    from unittest.mock import patch

    if (directory / "journeys-binding.json").is_file():
        world = JourneyWorld(directory)
        return world, {"journeys": world}
    names = {probe.command for probe in receipt.PROBES.values()
             if probe.world and (directory / f"{probe.command}-binding.json").is_file()}
    for name, factory in (("research", ResearchWorld), ("aml", AmlWorld), ("profile", ProfileWorld),
                          ("compliance", ComplianceWorld), ("revenue", RevenueWorld)):
        if name in names:
            receipt.require(names == {name}, f"{name} requires an isolated fixture")
            isolated = factory(directory)
            return isolated, {name: isolated}
    with ExitStack() as setup:
        if "catalog" in names:
            from modules import catalog

            repository = catalog.CatalogRepository()
            setup.enter_context(patch.object(catalog, "CatalogRepository", lambda: repository))
        if names & {"refund", "recovery"}:
            from qa.test_ux_v4_finance import earned_refund_window

            setup.enter_context(earned_refund_window())
        finance = names & {"refund", "reconciliation"}
        if finance or names & {"matching", "member", "service", "delivery", "recovery"}:
            app, summary = seeded_workbench(matching="matching" in names, member="member" in names,
                                           delivery="delivery" in names, finance=bool(finance))
        else:
            app = build_fixture()
    worlds = {}
    if "delivery" in names:
        worlds["delivery"] = DeliveryWorld(app, summary)
    if "catalog" in names:
        worlds["catalog"] = CatalogWorld(app, repository)
    if "member" in names:
        worlds["member"] = MemberWorld(app, summary)
    if "audit" in names:
        worlds["audit"] = AuditWorld(app, directory)
    if "service" in names:
        worlds["service"] = ServiceWorld(app, summary)
    if "refund" in names:
        worlds["refund"] = RefundWorld(app, summary, directory)
    if "recovery" in names:
        refund = worlds.get("refund") or UnknownRefund(app, summary)
        worlds["recovery"] = RecoveryWorld(app, refund)
    if "reconciliation" in names:
        worlds["reconciliation"] = ReconciliationWorld(app, summary, worlds.get("refund"))
    if "matching" in names:
        # Finish setup commands first. Writes advance the synthetic refresh worker.
        matching = MatchingWorld((app, summary))
        matching.prepare(directory)
        worlds["matching"] = matching
    if "people" in names:
        worlds["people"] = PeopleWorld(app)
    # Wrap only after all setup commands have finished in the shared workbench.
    for name in ("service", "people", "refund", "reconciliation", "delivery", "recovery"):
        if name in worlds:
            worlds[name].app = app
            app = worlds[name]
    receipt.require(worlds.keys() == names, "missing probe fixture")
    return app, worlds


def return_for_correction(seed, refund):
    """Exercise an independent bad amount after settlement, never re-submit the unknown."""
    from qa.test_ux_v4_finance import refund_body

    recognition = refund.impact["source"]["recognitions"][0]["recognition_id"]
    request = refund_body(seed, refund.entry, 1, recognition=recognition, earned=1)
    base = "/finance/refunds"
    preview = seed.call("finance-operator", "POST", base + "/preview", request)
    pending = seed.call("finance-operator", "POST", base, dict(request, preview_sha256=preview.body["preview_sha256"]))
    path = base + "/" + pending.body["id"]
    decision = dict(decision="request_changes", reason_code="incorrect_amount")
    attempts = []
    for actor, etag, code in (("finance-operator", pending.etag, 403),
                              ("finance-checker", '"2"', 412), ("finance-checker", pending.etag, 200)):
        result = seed.call(actor, "POST", path + "/approval", decision, etag=etag, expect=(code,))
        attempts.append(dict(actor=seed.actor(actor), etag=etag, status=result.status, body=result.body))
    readback = seed.call("finance-operator", "GET", path + "/impact")
    return dict(pending=pending.body, decision=decision, attempts=attempts, etag=readback.etag,
                readback=readback.body["refund"], journal=readback.body["journal"],
                effects=refund.facts(refund.repository.snapshot()))


def settle_refund(refund, binding, *, client=None):
    """After freezing both UI observations, continue in the same in-memory app."""
    from decimal import Decimal
    from fastapi.testclient import TestClient
    from longhao_platform.synthetic_seed import Seeder
    from qa.test_ux_v4_finance import confirmed_callback, send_callback, money

    identifier = refund.identifier
    path = f"/commissions/refunds/{identifier}/trace"
    with (nullcontext(client) if client else TestClient(refund.product)) as client:
        seed = Seeder(client, refund.world)
        missing = seed.call("commission-operator", "GET", path, expect=(404,))
        callback, asset = confirmed_callback(seed, identifier, 500)
        samples = []
        for _ in range(2):
            response = send_callback(seed, callback)
            state = refund.repository.snapshot()
            impact = seed.call("finance-checker", "GET", f"/finance/refunds/{identifier}/impact")
            samples.append(dict(response=response, effects=refund.facts(state), impact=impact.body,
                                etag=impact.etag, audits=len(state.audit_events)))
        trace = seed.call("commission-operator", "GET", path).body
        adjustments = []
        for item in trace["items"]:
            amount = Decimal(item["proposed_adjustment"]["amount"])
            if not amount:
                continue
            request = dict(original_entry_id=item["original_entry_id"], refund_id=identifier,
                           attributable_recognition_id=item["recognition_id"], adjustment_amount=money(amount),
                           reason_code="synthetic_verified_reversal", evidence_asset_id=asset)
            replies = [seed.call("commission-operator", "POST", "/commissions/adjustments", request).body
                       for _ in range(2)]
            adjustments.append(dict(request=request, replies=replies))
        posted = seed.call("finance-checker", "GET", path).body
        customer = refund.impact["refund"]["customer_id"]
        rights = seed.call("contract-operator", "GET", f"/customers/{customer}/entitlements").body
        events = [e["payload"]["refund_id"] for e in refund.world.events
                  if e["event_type"] == "finance.refund_confirmed" and e["payload"]["refund_id"] == identifier]
        return dict(binding=binding, callback=callback, samples=samples, missing=missing.status,
                    trace=trace, posted=posted, adjustments=adjustments, rights=rights,
                    confirmed=events, commission_run=refund.commission_run,
                    correction=return_for_correction(seed, refund))


def serve():
    import uvicorn

    app, worlds = build_worlds(Path.cwd())
    if "service" in worlds:
        worlds["service"].flow = ServiceFlow()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))

        def stop_on_eof():
            os.read(0, 1)
            server.should_exit = True

        threading.Thread(target=stop_on_eof, daemon=True).start()
        Path("listener.tmp").write_text(str(sock.getsockname()[1]), encoding="ascii")
        Path("listener.tmp").replace("listener.port")
        server.run(sockets=[sock])
        for name, world in worlds.items():
            binding = receipt.decode(Path(f"{name}-binding.json").read_bytes())
            Path(f"{name}-world.json").write_text(json.dumps(world.evidence(binding)), encoding="utf-8")

        if "refund" in worlds and "recovery" in worlds and receipt.refund_chain(binding["selected"]):
            result = settle_refund(worlds["refund"], binding)
            Path("settlement.json").write_text(json.dumps(result), encoding="utf-8")


@contextmanager
def fixture(repo, env, commands):
    env.update(PYTHONPATH=os.pathsep.join(map(str, (repo / "apps/api/src", repo))),
               LONGHAO_ADMIN_ROOT=str(repo / "apps/admin/dist"))
    server = subprocess.Popen([sys.executable, "-s", "-B", receipt.HERE / "run.py", "_serve"],
                              cwd=repo, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        listener = repo / "listener.port"
        deadline = time.monotonic() + (420 if (repo / "journeys-binding.json").exists() else 120)
        while not listener.exists():
            receipt.require(server.poll() is None and time.monotonic() < deadline,
                            "synthetic fixture failed or timed out, check product Python dependencies")
            time.sleep(0.2)
        port = int(listener.read_text(encoding="ascii"))
        receipt.require(1024 <= port <= 65535 and server.poll() is None, "invalid listener")
        yield f"http://127.0.0.1:{port}"
        receipt.require(server.poll() is None, "fixture exited early")
    finally:
        server.stdin.close()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
        commands["fixture"] = server.returncode
    receipt.require(server.returncode == 0, "fixture shutdown failed")


def prepare(repo, context, commands, env):
    """Export and build without launching the app or claiming a test result."""
    npm = "npm.cmd" if sys.platform == "win32" else "npm"
    receipt.require(context["channel"] != "msedge" or sys.platform == "win32", "visible Edge requires Windows")
    receipt.require(shutil.which("node") and shutil.which(npm), "Node and npm required")

    def execute(name, *args, cwd=repo):
        print("Running", name, flush=True)
        proc = subprocess.run(args, cwd=cwd, env=env, timeout=300,
                              stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL)
        commands[name] = proc.returncode
        receipt.require(proc.returncode == 0, f"{name} exited {proc.returncode}")

    archive = repo.parent / "product.zip"
    execute("archive", "git", "--no-replace-objects", "-C", receipt.ROOT, "archive",
            "--format=zip", "-o", archive, context["product_sha"])
    with zipfile.ZipFile(archive) as source:
        receipt.require(source.comment == context["product_sha"].encode(), "product archive mismatch")
        source.extractall(repo)
    receipt.require(receipt.digest((repo / receipt.FIXTURE).read_bytes()) == context["fixture_sha256"],
                    "fixture mismatch")
    admin = repo / "apps/admin"
    receipt.require((admin / "package.json").is_file(), "missing archived admin package")
    execute("install", npm, "install", "--ignore-scripts", "--no-package-lock",
            "--no-audit", "--no-fund", cwd=admin)
    execute("build", npm, "run", "build", cwd=admin)
    receipt.require((repo / "apps/admin/dist/index.html").is_file(), "missing admin build")
    for probe in receipt.active_probes(context["selected"]):
        execute("playwright", "node", receipt.HERE / probe.script, "--preflight")


def capture(repo, folder, context, commands):
    env = environment()
    prepare(repo, context, commands, env)
    for active in fixture_groups(context["selected"]):
        capture_fixture(repo, folder, context, commands, env, active)


def fixture_groups(selected):
    """Keep registry order, separating probes that must never run the common seed."""
    from itertools import groupby

    for _, group in groupby(receipt.active_probes(selected), key=lambda probe: probe.fixture):
        yield list(group)


def capture_fixture(repo, folder, context, commands, env, active):
    worlds = {probe.command: probe.evidence_stem for probe in active if probe.world}
    for name in worlds:
        (repo / f"{name}-binding.json").write_text(json.dumps(context), encoding="utf-8")
    try:
        with fixture(repo, env, commands) as origin:
            for probe in active:
                payload = dict(binding=context, entry=probe.entry, widths=receipt.WIDTHS)
                proc = subprocess.run(["node", receipt.HERE / probe.script, origin, folder], cwd=repo,
                                      env=env, timeout=300, input=json.dumps(payload).encode())
                commands[probe.command] = proc.returncode
                receipt.require(proc.returncode in (0, 1),
                                f"{probe.script} exited {proc.returncode}, check channel and readiness")
    finally:
        if "refund" in worlds and (repo / "settlement.json").is_file():
            shutil.copyfile(repo / "settlement.json", folder / "settlement.json")
        (repo / "listener.port").unlink(missing_ok=True)
        for name in worlds:
            (repo / f"{name}-binding.json").unlink()
            path = repo / f"{name}-world.json"
            if path.is_file():
                shutil.copyfile(path, folder / f"{worlds[name]}-world.json")


def collect(folder, context, rows, selected):
    context = {"selected": selected, **context}
    receipt.validate_selection(context, selected)
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    commands = {}
    try:
        if receipt.active_probes(selected):
            with tempfile.TemporaryDirectory(prefix="ux5-") as tmp:
                repo = Path(tmp) / "product"
                repo.mkdir()
                capture(repo, folder, context, commands)
        data = receipt.report(folder, context, rows, selected, commands)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        problem = str(error) or type(error).__name__
        print("UX5 blocked:", problem, file=sys.stderr)
        data = receipt.report(folder, context, rows, selected, commands, problem)
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode()
    (folder / "receipt.json").write_bytes(raw)
    sha = receipt.digest(raw)
    checked = receipt.verify(folder, sha, context, rows, selected)
    print(checked["result"], checked["totals"], "receipt SHA256", sha)
    return checked["exit_code"]


def main():
    try:
        args, context, rows, selected = receipt.arguments()
        return collect(args.folder, context, rows, selected)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        print("UX5 setup failed:", error, file=sys.stderr)
        return 2



def journey_json(value):
    """Never retain generated download, upload, checkout or redirect capabilities."""
    if isinstance(value, list):
        return [journey_json(v) for v in value]
    if isinstance(value, dict):
        return {key: journey_json(v) for key, v in value.items() if not key.endswith("_url")}
    return value


class JourneyWorld:
    """One workbench and one set of originals. No store setters or HTTP response fixtures."""

    def __init__(self, directory):
        from qa.test_ux_v4_finance import earned_refund_window

        self.directory = directory
        self.binding = receipt.decode((directory / "journeys-binding.json").read_bytes())
        self.nodes, self.browser, self.ids = {}, [], {}
        self.channel_sends = 0
        with earned_refund_window():
            self.app, _ = seeded_workbench(finance=True, journey=self)
        views = receipt.journey_views(self.binding["selected"], self.ids)
        (directory / "journey-subjects.json").write_text(json.dumps(views), encoding="utf-8")

    def save_failure(self):
        (self.directory / "journeys-world.json").write_text(json.dumps(self.evidence(self.binding)), encoding="utf-8")

    def analytics_now(self):
        from longhao_platform.types import utc_now
        return getattr(self, "mature_at", None) or utc_now()

    def observe_channel_send(self, *args, **kwargs):
        self.channel_sends += 1
        return self.channel_send(*args, **kwargs)

    def counters(self):
        # Count the committed records, not requests, including the provider's
        # submit log. Audit can increase on a denied request or read.
        totals = {"events": len(self.world.events), "provider": list(self.provider.submit_calls),
                  "channel_sends": self.channel_sends}
        for module, fields in receipt.JOURNEY_RECORDS.items():
            # Project lengths under the repository read lock. Copying the
            # entire history at every checkpoint makes late nodes expensive.
            repository = self.world.modules[module].repository
            totals.update(repository.read(lambda state: {
                module + "." + field: len(getattr(state, field)) for field in (*fields, "audit_events", "outbox")
            }))
        return totals

    def observe(self, request, **kwargs):
        """Record only synthetic API JSON and selected protocol fields, never authorization or webhook headers."""
        response = self.send(request, **kwargs)
        if request.url.path.startswith("/api/v1/"):
            headers = request.headers
            actor = self.actors.get(headers.get("authorization"), "unknown")
            if "authorization" not in headers and headers.get("x-webhook-signature") and request.url.path in (
                    "/api/v1/decision-events", "/api/v1/webhooks/message-receipts"):
                actor = "signed-webhook"
            if "/research-artifacts/" in request.url.path and response.is_success:
                body = dict(sha256=receipt.digest(response.content), size=len(response.content),
                            attachment=response.headers.get("content-disposition", "").startswith("attachment"))
            else:
                body = journey_json(response.json())
            row = dict(actor=actor, method=request.method, path=request.url.raw_path.decode()[7:],
                       key=headers.get("idempotency-key"), version=headers.get("if-match"),
                       request=receipt.decode(request.content) if request.content else None,
                       status=response.status_code, correlation=response.headers.get("x-correlation-id"),
                       etag=response.headers.get("etag"), replay=response.headers.get("idempotency-replayed"),
                       body=body, events=len(self.world.events))
            self.current["http"].append(row)
        return response

    def node(self, name, operation):
        self.current = self.nodes[name] = dict(before=self.counters(), http=[])
        try:
            operation()
        except (AssertionError, ValueError, KeyError, RuntimeError, IndexError, StopIteration, AttributeError,
                TypeError) as error:
            # Keep the original request/response even when a shared QA helper asserts.
            # Exceptions may contain headers. Keep the exception type and source line only.
            frame = error.__traceback__
            while frame.tb_next:
                frame = frame.tb_next
            self.current["failure"] = dict(kind=type(error).__name__, line=frame.tb_lineno,
                                           source=Path(frame.tb_frame.f_code.co_filename).name)
        self.current["after"] = self.counters()
        self.current["digest"] = receipt.canonical([self.binding, name, self.current])

    def challenge(self, actor, path, body, etag, reader, read_path, denied="sales"):
        """Drop the caller's successful reply. Compare the authoritative GET before exact-key transport replay."""
        from httpx import ReadTimeout
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY

        client = self.s.client
        key = "journey-" + str(uuid4())
        samples = []
        self.current["recovery"] = dict(start=len(self.current["http"]), samples=samples)

        def send(who, tag, token):
            return client.post("/api/v1" + path, json=body, headers={
                "Authorization": PERSONAS_BY_KEY[who].authorization, "If-Match": tag, "Idempotency-Key": token})

        def read():
            return self.s.call(reader, "GET", read_path)

        read()
        samples.append(self.counters())
        send(denied, etag, str(uuid4()))
        samples.append(self.counters())
        send(actor, '"99999"', str(uuid4()))
        samples.append(self.counters())
        read()
        try:
            response = send(actor, etag, key)
            if not response.is_success:
                raise AssertionError("original command failed")
            raise ReadTimeout("synthetic lost response", request=response.request)
        except ReadTimeout:
            samples.append(self.counters())
            read()
            # Replay the identical HTTP request, never start another provider submission.
            reply = send(actor, etag, key)
            samples.append(self.counters())
            read()
        return reply.json()

    def execute(self, client, world, authority):
        from longhao_platform.synthetic_identities import PERSONAS
        from longhao_platform.synthetic_seed import Seeder
        from tests.modules.ux5_subscription.test_ux5_subflow_behavior import SubscriptionHarness

        receipt.require(world.tenant_id == receipt.TENANT, "wrong journey tenant")
        self.world, self.s = world, Seeder(client, world)
        self.h = SubscriptionHarness(client, world, authority)
        self.provider = self.s.service("M14", "refund_provider")
        self.actors = {p.authorization: p.key for p in PERSONAS}
        self.actors.update({"qa-other-tenant " + p.authorization: "foreign-" + p.key for p in PERSONAS})
        self.send = client.send
        client.send = self.observe
        from modules.crm.synthetic_sources import OFFERS
        from unittest.mock import patch

        # One price list for the synthetic source and the subscription catalogue.
        offer = replace(OFFERS["online"], amount="36000.00", version="ux4-fixed-standard_member-1")
        with patch.dict(OFFERS, online=offer):
            for name in receipt.journey_nodes(self.binding["selected"]):
                self.node(name, getattr(self, name))
        self.events = json.loads(json.dumps(list(world.events), default=str))
        # Read committed envelopes independently of SyntheticWorld.relay's delivery log.
        self.outbox = {
            module: world.modules[module].repository.read(lambda state: {
                str(event.event_id): receipt.canonical(event.envelope()) for event in state.outbox.values()
            }) for module in receipt.JOURNEY_RECORDS
        }
        self.failures = len(world.failures)

    def foreign(self, actor, path):
        from qa.test_ux_v4_aml import auth
        self.s.client.get("/api/v1" + path, headers=auth(actor, other_tenant=True))

    def isolation(self):
        for actor, path in receipt.tenant_reads(self.ids):
            self.s.call(actor, "GET", path)
            self.foreign(actor, path)

    def sync_original(self, customer, rid, path):
        from unittest.mock import patch
        from tests.modules.customer_identity_application.test_ux5_profile_subflow_behavior import missing

        h = self.h
        original = h.call
        ref, files = missing()

        def send(actor, verb, route, body):
            return original(actor, verb, route, {**body, **files})

        with patch.object(h, "call", send):
            h.website("member-a", customer, rid, 1, horizon="三年", purpose="五年後退休")
        event = self.current["http"][-1]["request"]
        h.call("cms-operator", "POST", path + "/sync-investigations",
               {"reason_code": "local_copy_missing"}, etag='"1"')
        for restored in (False, True):
            if restored:
                self.world.register_asset("合成原檔還原", asset_id=ref, content="合成原檔")
            h.call("legendflow-adapter", "POST", "/webhooks/legendflow/registrations", event)
            h.call("cms-operator", "GET", path + "/review")

    def match_offer(self, member):
        from unittest.mock import patch
        from modules.matching.synthetic import SyntheticMatchingInputs

        h = self.h
        inputs = h.service("M03", "matching_inputs")
        receipt.require(isinstance(getattr(inputs, "base", inputs), SyntheticMatchingInputs), "matching fixture is not synthetic")
        catalog, profile = inputs.set_catalog, inputs.set_profile_facts
        hold = {}

        def options(listings, prices):
            excluded = replace(listings[0], portfolio_ref="excluded-synthetic", risk_level="high")
            price = replace(prices[0], portfolio_ref=excluded.portfolio_ref)
            hold.update(listings=(*listings, excluded), prices=(*prices, price))
            catalog((excluded,), (price,))

        def facts(*args, **kwargs):
            profile(*args, **kwargs)
            self.world.tick()
            path = "/member/portfolio-matching"
            view = h.call(member, "GET", path)
            h.call(member, "POST", path + "/selection", dict(action="select", portfolio_refs=["excluded-synthetic"]),
                   etag=view.etag, expect=(409,))
            h.call("contract-operator", "GET", f'/customers/{self.ids["customer"]}/entitlements')
            catalog(hold["listings"], hold["prices"])

        call = h.call

        def select(actor, method, path, body=None, **kwargs):
            if path != "/member/portfolio-matching/selection" or body["portfolio_refs"] != [self.ids["portfolio"]]:
                return call(actor, method, path, body, **kwargs)
            key = str(uuid4())
            call(actor, method, path, body, key=key, **kwargs)
            call(member, "GET", "/member/portfolio-matching")
            return call(actor, method, path, body, key=key, **kwargs)

        with patch.object(inputs, "set_catalog", options), patch.object(inputs, "set_profile_facts", facts), \
                patch.object(h, "call", select):
            return h.start_model_subscription(member, self.primary, (self.ids["portfolio"],))[0]

    def registration(self):
        h = self.h
        h.call("entitlement-service", "GET", "/compliance/service-gates")
        h.seed_configuration()
        customer = self.ids["customer"] = h.create_customer("member-a", "合成驗收甲", "+886900000516")
        rid = self.ids["registration"] = str(uuid4())
        path = "/legendflow/registrations/" + rid
        self.sync_original(customer, rid, path)
        h.call("cms-operator", "GET", path + "/review")
        h.call("cms-operator", "POST", path + "/reviews", dict(conclusion="not_accepted",
               item_codes=["horizon"], reason_code="期限與用途矛盾"), etag='"1"')
        h.call("cms-operator", "POST", path + "/correction-requests", dict(
            requested_fields=["horizon"], reason_code="請回網站確認期限"), etag='"1"')
        h.website("member-a", customer, rid, 2, horizon="五年", purpose="五年後退休")
        self.challenge("cms-operator", path + "/reviews", {"conclusion": "accepted"},
                       '"2"', "cms-operator", path + "/review")
        h.call("cms-operator", "GET", f"/customers/{customer}/360")

    def opportunity(self):
        from datetime import datetime, timedelta, timezone
        from longhao_platform.synthetic_seed import iso
        from qa.test_ux_v4_crm import actor_for, call, case_path, generate

        s = self.s
        # Only the CRM upstream synthetic signal port is configured.
        source = s.service("M10", "service").source_inputs
        signal = next(iter(source.signal_records.values()))
        source.signal_records[signal.id] = replace(signal, customer_id=self.ids["customer"])
        batch = generate(s, "S01")
        row = next(r for r in batch.body["decisions"] if r["customer_id"] == self.ids["customer"])
        seller, path = actor_for(s, row), case_path(row)
        self.seller = seller
        self.ids["opportunity"] = row["opportunity_id"]
        refused = next(r for r in batch.body["decisions"] if r["opportunity_id"] and r != row)
        other, route = actor_for(s, refused), case_path(refused)
        opened = call(s, other, "GET", route)
        call(s, other, "POST", route, dict(action="close_failed", outcome="declined"), opened.etag)
        call(s, other, "GET", route)
        view = call(s, seller, "GET", path)
        call(s, seller, "POST", path, {"action": "recommend"}, view.etag, expect=(409,))
        self.challenge(seller, path, dict(action="record_outcome", outcome="interested", channel="phone",
                       need_summary="合成每月研究說明", contacted_at=iso(datetime.now(timezone.utc)),
                       next_step="評估"), view.etag, seller, path, denied="service-agent")
        view = call(s, seller, "GET", path)
        recommended = call(s, seller, "POST", path, {"action": "recommend"}, view.etag)
        now = datetime.now(timezone.utc)
        activity = call(s, seller, "POST", path.removesuffix("/source-case") + "/activities", {
            "activity_type": "meeting", "occurred_at": iso(now), "activity_evidence_asset_id": s.asset("會議").asset_id,
            "customer_response_evidence_id": s.asset("回覆").asset_id, "needs_summary": "合成研究訂閱需求",
            "next_action": "客戶自行申辦", "next_action_due_at": iso(now + timedelta(days=1)),
            "outcome": "proposal_requested"}, recommended.etag)
        self.ids["activity"] = activity.body["id"]
        path = "/pricing/workspaces/" + self.ids["opportunity"]
        s.call(seller, "GET", path, expect=(200, 404, 503))

    def checkout(self, model):
        from datetime import datetime, timezone
        from tests.modules.ux5_subscription.test_ux5_subflow_behavior import STD_SERVICE_CODE, MODEL_SERVICE_CODE

        h, member, customer = self.h, "member-a", self.ids["customer"]
        h.now = datetime.now(timezone.utc)
        if model:
            initial = self.match_offer(member)
            package, sha = h.model_package_id, h.model_package_sha256
        else:
            initial = h.call(member, "POST", "/subscriptions/applications", {"plan_id": "standard_member"}).body
            package, sha = h.std_package_id, h.std_package_sha256
        app = initial["application_id"]
        path = "/subscriptions/applications/" + app
        sig = h.sign_application(member, customer, app, package, sha)
        h.call(member, "GET", path)
        codes = [MODEL_SERVICE_CODE] if model else [STD_SERVICE_CODE, MODEL_SERVICE_CODE]
        gates = h.complete_reviews(member, customer, app, sig, service_codes=codes, sync_matching_profile=model)
        contract = h.accept_app(app, package, sig, gates).body["contract_id"]
        h.call(member, "GET", path)
        total = "1200.00" if model else "36000.00"
        invoice = h.prepare_payment(customer, app, contract, total=total)
        intent = invoice["payment_intent_id"]
        original = self.current["http"][-1]
        if not model:
            h.call("finance-operator", "POST", "/finance/payment-intents", original["request"], expect=(409,))
            h.call("finance-operator", "GET", f"/finance/payments/{intent}/trace")
            self.foreign("finance-operator", f"/finance/payments/{intent}/trace")
        h.call(member, "GET", path)
        provider = h.service("M02", "legendflow_subscriptions")
        if model:
            provider.mode = "unknown"
        h.confirm_payment(intent, total)
        if model:
            pending = h.call(member, "GET", path).body
            h.world.tick()
            h.call(member, "GET", path)
            provider.acknowledge(h.world.tenant_id, app, tuple(pending["entitlement"]["active_ids"]),
                                 (self.ids["portfolio"],))
            provider.mode = "success"
        callback = next(row["request"] for row in reversed(self.current["http"]) if row["path"] == "/webhooks/payments")
        h.call("payment-adapter", "POST", "/webhooks/payments", callback, headers=h.webhook_headers("payment-provider-01"))
        h.world.tick()
        h.call(member, "GET", path)
        self.current["activations"] = json.loads(json.dumps(h.submissions_for(app)))
        h.call("sales", "GET", path, expect=(403,))
        service = h.call("contract-operator", "GET", "/contracts/" + contract).body["services"][0]
        h.call("contract-operator", "GET", f"/customers/{customer}/entitlements")
        h.call("finance-operator", "GET", f"/finance/payments/{intent}/trace")
        if not model:
            h.call("finance-operator", "POST", "/finance/payment-intents", original["request"], expect=(409,))
        return dict(member=member, customer_id=customer, contract_id=contract, application_id=app, payment_id=intent,
                    contract_service_id=service["contract_service_id"], **invoice, **gates)

    def subscription(self):
        self.primary = self.checkout(False)
        self.ids.update(contract=self.primary["contract_id"], payment=self.primary["payment_id"],
                        application=self.primary["application_id"])

    def reject_duplicate(self, amount, unearned, tax):
        from qa.test_ux_v4_finance import refund_body

        body = refund_body(self.s, self.primary, amount, unearned=unearned, tax=tax)
        body["reason_code"] = "duplicate_charge"
        preview = self.s.call("finance-operator", "POST", "/finance/refunds/preview", body)
        self.s.call("finance-operator", "POST", "/finance/refunds",
                    dict(body, preview_sha256=preview.body["preview_sha256"]), expect=(409,))

    def duplicate_charge(self):
        # Before recognition or partial refunds, a full unearned request can
        # fail specifically for lack of a second capture on this invoice.
        path = f'/finance/payments/{self.ids["payment"]}/trace'
        trace = next(row["body"] for row in reversed(self.nodes["subscription"]["http"]) if row["path"] == path)
        invoice = trace["invoice"]
        self.reject_duplicate(trace["original_payment"]["amount"], invoice["untaxed_service_amount"]["amount"],
                              invoice["tax_amount"]["amount"])
        self.s.call("finance-checker", "GET", path)
        self.s.call("contract-operator", "GET", f'/customers/{self.ids["customer"]}/entitlements')

    def matching(self):
        from qa.test_ux_v4_decision import event_from

        self.event = event_from(self.s.client, "model")
        self.ids["portfolio"] = self.event["portfolio"]["portfolio_ref"]
        self.secondary = self.checkout(True)
        self.ids.update(second=self.secondary["contract_id"], other_payment=self.secondary["payment_id"])
        self.h.call("cms-operator", "GET", f'/customers/{self.ids["customer"]}/360')

    def revenue(self):
        from datetime import datetime, timedelta
        from unittest.mock import patch
        from longhao_platform import synthetic_seed as seed

        s = self.s
        deal = dict(self.primary, opportunity_id=self.ids["opportunity"], sales_activity_id=self.ids["activity"])
        business = seed.seed_business_configuration(s)
        seed._claim_conversion(s, deal, self.seller)
        seed.assign_owner(s, deal["customer_id"], self.seller)
        path = "/crm/opportunities/" + deal["opportunity_id"] + "/source-case"
        s.call("sales-supervisor", "GET", path)
        service = s.service("M10", "service")
        assigned = next(row["assigned_at"] for row in self.nodes["opportunity"]["http"]
                        if row["path"].endswith("/generations") for row in row["body"]["decisions"]
                        if row["opportunity_id"] == deal["opportunity_id"])
        self.assigned = datetime.fromisoformat(assigned)
        self.mature_at = self.assigned + timedelta(days=8)
        with patch.object(service, "_clock", self.analytics_now):
            s.call("sales-supervisor", "GET", "/crm/sources/S01/cohorts")
        self.month = seed.close_month(s, business)
        self.ids["commission"] = self.month["commission_run_id"]
        s.call("commission-operator", "GET", "/commissions/runs/" + self.ids["commission"])
        s.call("finance-operator", "GET", f'/finance/payments/{deal["payment_id"]}/trace')

    def contribution(self):
        from datetime import timedelta
        from modules.analytics.domain import TAIPEI
        from qa.test_ux_v4_analytics import auth, index

        date = self.assigned.astimezone(TAIPEI).date()
        query = dict(period_start=date.isoformat(), period_end=(date + timedelta(days=1)).isoformat())
        path = "/api/v1/analytics/metrics"
        client = self.s.client
        metric = "rule_conversion_rate"
        for cutoff in (self.assigned + timedelta(days=6), self.mature_at):
            query["as_of"] = cutoff.isoformat()
            metrics = client.get(path, params=query, headers=auth("sales-supervisor"))
        group, = index(metrics.json())[metric]["groups"]
        for actor in ("marketing", "sales-supervisor"):
            client.get(path + "/" + metric + "/records", params=dict(query, group=group["key"]), headers=auth(actor))
        self.s.call("sales-supervisor", "GET", "/crm/opportunities/" + self.ids["opportunity"] + "/source-case")

    def advice_request(self):
        from datetime import timedelta
        from qa.test_ux_v4_service import ANALYST, AGENT, open_case, detail
        from tests.modules.service_cases import test_ux5_service_subflow_behavior as flow

        s = self.s
        flow.qualify(s, ANALYST)
        case = open_case(s, self.ids["customer"], "research_question", service_origin="contract_service",
                         contract_id=self.ids["second"]).body["id"]
        self.ids["advice_case"] = case
        assigned = flow.to_adviser(s, case)
        path = "/service-cases/" + case
        flow.qualify(s, ANALYST, until=s.now - timedelta(days=1))
        s.call(ANALYST, "POST", path + "/fulfillments", flow.explained(str(uuid4())),
               etag=assigned.etag, expect=(403,))
        flow.qualify(s, ANALYST)
        s.call(ANALYST, "POST", path + "/fulfillments", flow.explained(str(uuid4())),
               etag=detail(s, case).etag, expect=(422,))
        source = s.asset("合成核准知識").asset_id
        s.service("M13", "knowledge_base").approve(s.world.tenant_id, "kb-dev20", source)
        draft = s.call(AGENT, "POST", path + "/response-drafts", {
            "knowledge_version": "kb-dev20", "approved_source_refs": [source], "intent": "approved_report_explanation",
            "requested_tone": "professional", "model_policy_version": "policy-v1",
        }, etag=detail(s, case).etag)
        approval = f"/service-response-drafts/{draft.body['id']}/approval"
        s.call("service-agent-2", "POST", approval, {
            "draft_content_sha256": "0" * 64, "decision": "approve", "approval_mode": "human_reviewed",
            "template_version": "manual", "policy_version": "policy-v1", "reason_code": "urgent",
            "publication_reference_ids": [], "valid_until": (s.now + timedelta(days=1)).isoformat(),
        }, etag=draft.etag, expect=(409,))
        detail(s, case)

    def research(self):
        from modules.compliance.gate import MODEL_SIGNAL_SUBSCRIPTION
        from qa.test_ux_v4_research import auth, upload, review, workspace
        from qa.test_ux_v4_decision import post_event
        from qa.test_ux_v5_decision import (handed_off, SUPERVISOR, confirm, isolate, read, refuse, commit,
                                             fresh_evidence, review_path)
        from qa.test_ux_v5_research import Desk
        from tests.modules.research.test_ux5_review_subflow_behavior import approve_both_reviews, revise

        client = self.s.client
        accepted, assignment = handed_off(client, self.world, self.event)
        self.ids["decision"] = accepted["decision_case_id"]
        post_event(client, self.event)
        desk = self.desk = Desk(client, self.world)
        path = review_path(assignment)
        self.review_path = path
        first = workspace(client, path)
        source = first.json()["source_artifact"]
        client.get(path + "/research-artifacts/" + source["id"], headers=auth("analyst"))
        code = self.event["instrument"]["instrument_code"]
        key, text = str(uuid4()), "合成估值 120。待補流動性風險。"
        draft = upload(client, path, first, text, key=key, instrument=code).json()["versions"][0]
        workspace(client, path)
        upload(client, path, first, text, key=key, instrument=code)
        review(client, path, draft, "return", ready=False)
        revised = dict(self.event, event_version=2, rationale="來源更正後的理由（合成）",
                       evidence=[*self.event["evidence"], fresh_evidence(self.world, "revised")])
        confirm(self.world, revised)
        isolate(client, self.world, revised)
        record = read(client, self.ids["decision"], SUPERVISOR)
        refuse(client, self.world, record, "adopt_version", 403, "DECISION_SUPERVISOR_REQUIRED")
        commit(client, self.world, record, "adopt_version", SUPERVISOR, reason="核對原始資料與更正內容")
        ready = workspace(client, path)
        upload(client, path, ready, text, base=draft["id"])
        revision = revise(client, path, ready, "合成估值 145。補入流動性風險及依據。",
                          base=draft["id"], key=str(uuid4()))
        upload(client, path, ready, "過時修訂", base=draft["id"])
        current = revision.json()["versions"][0]
        checked = approve_both_reviews(client, path, current, key_prefix=str(uuid4()))
        scoped = desk.scope(path, current, checked,
                            f"【{code}】{self.ids['portfolio']} 合成對客訊號", audience_policy=dict(
            policy_id=str(uuid4()), policy_version="v5-audience-1", service_codes=[MODEL_SIGNAL_SUBSCRIPTION],
            restriction_policy_version="v5-restriction-1"))
        desk.approve(path, scoped.json()["versions"][0])
        version = workspace(client, path).json()["versions"][0]
        self.ids["report"] = version["id"]
        route = "/report-versions/" + version["id"]
        self.frozen = self.challenge("analyst", route + "/freeze", dict(
            report_content_sha256=version["report_content_sha256"],
            bundle_manifest_sha256=version["bundle_manifest_sha256"],
            required_review_ids=[r["id"] for r in version["reviews"]], canonicalization="RFC8785"),
            f'"{version["version"]}"', "analyst", route)
        desk.get(route + "/signing-package")

    def signature(self):
        from unittest.mock import patch
        from modules.legendflow_delivery.ports import SendOutcome

        desk, frozen = self.desk, self.frozen
        desk.provider.failure_mode = "lost_response"
        desk.sign(frozen)
        desk.outcome(frozen)
        desk.provider.failure_mode = "timeout"
        desk.ask(frozen)
        desk.outcome(frozen)
        desk.provider.failure_mode = None
        session, = desk.provider._sessions
        desk.provider.settle(session, "verified")
        key = str(uuid4())
        desk.ask(frozen, key=key)
        desk.ask(frozen, key=key)
        attempt = desk.outcome(frozen)["signature"]["attempts"][0]
        request = dict(id=attempt["signature_request_id"], provider_session_ref=attempt["provider_ref"])
        calls = self.current["sends"] = []

        def timeout(channel, destination_fingerprint, idempotency_key, content_sha256):
            calls.append(idempotency_key)
            return SendOutcome("timeout")

        with patch.object(self, "channel_send", timeout):
            desk.answer(frozen, request)
        done = desk.outcome(frozen)
        self.ids["publication"], = done["reading"]["publication_ids"]
        self.s.call("service-agent", "GET", "/publications/" + self.ids["publication"])

    def delivery(self):
        from qa.test_ux_v4_recovery import get, act
        from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import _send_signed_receipt

        s = self.s
        rows = s.call("delivery-operator", "GET", "/deliveries").body["items"]
        row, = [r for r in rows if r["publication_id"] == self.ids["publication"]]
        identifier = self.ids["delivery"] = row["id"]
        actor = "delivery-operator"
        pending = get(s.client, "delivery", identifier, actor)
        first = act(s.client, "delivery", pending, actor)
        moved = act(s.client, "delivery", first, actor, "handoff", reason="provider_confirmation_required")
        get(s.client, "delivery", identifier, actor)
        key, = self.nodes["signature"]["sends"]
        s.service("M09", "channel_send").seed_accepted(key, "synthetic-original-message")
        lookup = str(uuid4())
        for _ in range(2):
            act(s.client, "delivery", moved, actor, key=lookup)
        get(s.client, "delivery", identifier, actor)
        for state in ("sent", "delivered"):
            rows = s.call(actor, "GET", "/deliveries").body["items"]
            _send_signed_receipt(s, next(r for r in rows if r["id"] == identifier), provider_status=state)
        self.desk.outcome(self.frozen)
        s.call("member-a", "GET", "/member/feed")
        s.call("member-a", "GET", f'/member/reports/{self.ids["report"]}/access')
        s.call("member-b", "GET", f'/member/reports/{self.ids["report"]}/access', expect=(403, 404))

    def annual(self):
        from datetime import datetime, timedelta
        from unittest.mock import patch
        from modules.crm.synthetic_sources import SYNTHETIC_ANNUAL_TERMS
        from longhao_platform.synthetic_seed import iso
        from qa.test_ux_v4_crm import generate
        from qa.test_ux_v4_service import ANALYST, detail
        from tests.modules.service_cases import test_ux5_service_subflow_behavior as flow
        from tests.modules.service_cases.test_ux5_annual_review import Availability, completion

        s = self.s
        crm, desk = s.service("M10", "service"), s.service("M13", "service")
        rights = s.call("contract-operator", "GET", f'/customers/{self.ids["customer"]}/entitlements').body
        right, = [r for r in rights["items"] if r["contract_id"] == self.ids["contract"]]
        now = datetime.fromisoformat(right["valid_until"]) - timedelta(days=20)
        slot = now + timedelta(days=1)
        # Configure the existing synthetic S06 obligation port for this plan.
        # Only the actual M10 -> M13 intake can create the review case.
        calendar = Availability()
        with patch.dict(SYNTHETIC_ANNUAL_TERMS, {right["service_code"]: 30}), \
                patch.object(crm, "_clock", lambda: now), patch.object(desk, "_clock", lambda: now), \
                patch.object(desk, "review_availability", calendar):
            generate(s, "S06")
            queue = s.call("service-agent", "GET", "/service-cases?queue=advisory").body
            case, = [r["id"] for r in queue["items"] if r["service_origin"] == "annual_review"
                     and r["linked_contract_id"] == self.ids["contract"]]
            path = "/service-cases/" + case
            flow.qualify(s, ANALYST, until=slot + timedelta(days=2))
            flow.to_adviser(s, case)
            s.call("service-agent", "GET", path + "/annual-review")
            calendar.slots.add((self.world.tenant_id, case, s.actor(ANALYST), slot))
            s.call("service-agent", "POST", path + "/annual-review", dict(action="scheduled", appointment_at=iso(slot)),
                   etag=detail(s, case).etag)
            with patch.object(desk, "_clock", lambda: slot):
                s.call(ANALYST, "POST", path + "/fulfillments", completion(slot), etag=detail(s, case).etag)
                flow.resolve(s, case, flow.phone_notice(s, case, at=slot), persona=ANALYST)
                s.call("service-agent", "GET", path + "/annual-review")
            generate(s, "S06")
            s.call("service-agent", "GET", "/service-cases?queue=advisory")

    def common_access(self):
        from unittest.mock import patch
        from tests.modules.legendflow_delivery.test_ux5_common_report_access import _version, SyntheticCommonAuthority

        s = self.s
        secondary = self.h.onboard_active_standard("member-b", "合成驗收乙", "+886900000517")
        self.ids["reader"] = secondary["customer_id"]
        s.call("contract-operator", "GET", f'/customers/{self.ids["reader"]}/entitlements')
        version = _version(s, self.ids["report"])
        path = f"/member/reports/{version.id}/access"
        s.call("member-b", "GET", path, expect=(403,))
        authority = SyntheticCommonAuthority(self.world, version)
        with patch.dict(self.world.modules["M07"].services, common_report_authority=authority):
            for actor in ("member-a", "member-b"):
                s.call(actor, "GET", path)
                s.call(actor, "GET", "/member/feed")
        s.call("member-b", "GET", path, expect=(403,))
        s.call("member-a", "GET", path)
        s.call("delivery-operator", "GET", "/deliveries")

    def service(self):
        from qa.test_ux_v4_service import AGENT, SUPERVISOR, MEMBER, handoff, detail, open_case
        from tests.modules.service_cases import test_ux5_service_subflow_behavior as flow

        s = self.s
        opened = open_case(s, self.ids["customer"], "access", persona=MEMBER, contract_id=self.ids["contract"])
        case = self.ids["case"] = opened.body["id"]
        path = "/service-cases/" + case
        self.challenge(SUPERVISOR, path + "/assignment", dict(assignee_id=s.actor(AGENT), reason_code="access_queue"),
                       opened.etag, AGENT, path)
        body, _ = flow.interaction(s, case, "合成來電", channel="phone", external_message_id="synthetic-call-1")
        s.call(AGENT, "POST", path + "/interactions", body, etag=detail(s, case).etag)
        for index in range(2):
            handoff(s, case, detail(s, case).etag, "technical", s.asset("合成處理紀錄").asset_id)
            reply = flow.send_reply(s, case, "status")
            proof = flow.delivery_receipt(s, reply)
            s.call(AGENT, "GET", "/service-responses/" + reply["id"])
            s.call(AGENT, "POST", path + "/resolution", flow.closing(proof), etag=detail(s, case).etag, expect=(409,))
            flow.technical_result(s, case)
            flow.resolve(s, case, proof)
            if index == 0:
                s.call(MEMBER, "POST", path + "/reopen", dict(reason_code="same_problem", note="仍無法登入"),
                       etag=detail(s, case).etag)
        detail(s, case)
        s.call(SUPERVISOR, "GET", path + "/costs")

    def advisory(self):
        from qa.test_ux_v4_service import ANALYST, detail
        from tests.modules.service_cases import test_ux5_service_subflow_behavior as flow

        s = self.s
        pub = self.ids["publication"]
        case = self.ids["advice_case"]
        assigned = detail(s, case)
        path = "/service-cases/" + case
        work = s.call(ANALYST, "POST", path + "/fulfillments", flow.explained(pub), etag=assigned.etag)
        s.call("service-supervisor", "GET", path + "/costs")
        flow.activity_costs(s, work.body, amount="1000")
        s.call("service-supervisor", "GET", path + "/costs")
        flow.resolve(s, case, flow.phone_notice(s, case), persona=ANALYST)
        detail(s, case)

    def complaint(self):
        from qa.test_ux_v4_service import AGENT, SUPERVISOR, detail, handoff
        from tests.modules.service_cases import test_ux5_service_subflow_behavior as flow

        s = self.s
        case = flow.complain(s, self.primary)["id"]
        route = f"/service-cases/{case}/resolution"
        handoff(s, case, detail(s, case).etag, "service_supervisor", s.asset("合成申訴證據").asset_id,
                target=s.actor(SUPERVISOR))
        reply = flow.send_reply(s, case, "status")
        claimed = s.asset("合成未經通路證實的截圖").asset_id
        etag = detail(s, case).etag
        s.call(AGENT, "POST", route, flow.closing(claimed), etag=etag, expect=(403,))
        s.call(SUPERVISOR, "POST", route, flow.closing(claimed), etag=etag, expect=(409,))
        flow.resolve(s, case, flow.delivery_receipt(s, reply), persona=SUPERVISOR)
        detail(s, case)

    def revise_report(self, text):
        from modules.compliance.gate import MODEL_SIGNAL_SUBSCRIPTION
        from qa.test_ux_v4_research import upload, workspace

        desk, path = self.desk, self.review_path
        source = workspace(desk.client, path)
        base = source.json()["versions"][0]
        draft = upload(desk.client, path, source, text, base=base["id"]).json()["versions"][0]
        scoped = desk.scope(path, draft, desk.approve(path, draft), text, audience_policy=dict(
            policy_id=str(uuid4()), policy_version="v5-audience-1", service_codes=[MODEL_SIGNAL_SUBSCRIPTION],
            restriction_policy_version="v5-restriction-1"))
        desk.approve(path, scoped.json()["versions"][0])
        frozen = desk.freeze(path)
        desk.get("/report-versions/" + frozen["id"] + "/signing-package")
        return frozen

    def correction(self):
        s = self.s
        revision = self.revise_report("合成更正研究：估值調整為 135，重新核對風險。")
        request = self.desk.sign(revision)
        self.desk.answer(revision, request.json())
        signed = self.desk.outcome(revision)
        self.ids["corrected_report"] = revision["id"]
        self.ids["replacement"], = signed["reading"]["publication_ids"]
        path = "/publications/" + self.ids["publication"]
        prior = s.call("analyst", "GET", path)
        change = dict(replacement_publication_id=self.ids["replacement"],
                      replacement_report_version_id=revision["id"], reason_code="material_correction")
        s.call("analyst", "POST", path + "/correction-links", change, etag=prior.etag, expect=(403,))
        s.call("analyst-reviewer", "POST", path + "/correction-links", change, etag=prior.etag)
        self.world.tick()
        s.call("analyst", "GET", path)
        s.call("delivery-operator", "GET", "/deliveries")
        s.call("member-a", "GET", "/member/feed")
        s.call("member-a", "GET", f'/member/reports/{self.ids["report"]}/access', expect=(403,))
        s.call("member-a", "GET", f'/member/reports/{revision["id"]}/access')

    def withdrawal(self):
        s = self.s
        path = "/publications/" + self.ids["replacement"]
        original = s.call("analyst", "GET", path)
        request = dict(reason_code="material_error", evidence_asset_id=s.asset("合成撤回證據").asset_id,
                       notify_recipients=True, notice_template_version="notice-v1")
        s.call("analyst", "POST", path + "/withdrawal", request, etag=original.etag, expect=(403,))
        key = str(uuid4())
        for _ in range(2):
            s.call("compliance-supervisor", "POST", path + "/withdrawal", request, etag=original.etag,
                   headers={"Idempotency-Key": key})
            s.call("analyst", "GET", path)
        self.world.tick()
        s.call("delivery-operator", "GET", "/deliveries")
        for actor in ("member-a", "member-b"):
            s.call(actor, "GET", f'/member/reports/{self.ids["corrected_report"]}/access', expect=(403,))
            s.call(actor, "GET", "/member/feed")

    def refund(self):
        from qa.test_ux_v4_finance import refund_body
        from qa.test_ux_v4_recovery import get, act

        s = self.s
        payment = self.ids["payment"]
        path = f"/finance/payments/{payment}/trace"
        trace = s.call("finance-operator", "GET", path).body
        recognition = trace["recognitions"][0]["recognition_id"]
        for total, changed in ((999999, {}), (1, dict(contract_id=self.ids["second"]))):
            request = refund_body(s, self.primary, total, recognition=recognition, earned=total)
            s.call("finance-operator", "POST", "/finance/refunds/preview", {**request, **changed}, expect=(409, 422))
        summary = dict(month_close=self.month, customers=[self.primary])
        refund = UnknownRefund(s.client.app, summary, client=s.client)
        self.ids["refund"] = refund.identifier
        actor = "finance-operator"
        pending = get(s.client, "refund", refund.identifier, actor)
        act(s.client, "refund", pending, actor)
        get(s.client, "refund", refund.identifier, actor)
        self.current["original"] = dict(impact=refund.impact, after=refund.facts(refund.repository.snapshot()))
        self.current["settlement"] = settle_refund(refund, self.binding, client=s.client)
        get(s.client, "refund", refund.identifier, actor)

    def non_submission(self):
        from datetime import datetime, timezone
        from unittest.mock import patch
        from modules.finance_control.domain import DependencyUnavailableError
        from modules.finance_control.ports import RefundProviderResult
        from qa.test_ux_v4_finance import refund_body

        s = self.s
        request = refund_body(s, self.primary, 2, unearned=2)
        preview = s.call("finance-operator", "POST", "/finance/refunds/preview", request)
        made = s.call("finance-operator", "POST", "/finance/refunds",
                      dict(request, preview_sha256=preview.body["preview_sha256"]))
        identifier = made.body["id"]
        path = "/finance/refunds/" + identifier
        approved = s.call("finance-checker", "POST", path + "/approval", dict(
            decision="approve", reason_code="synthetic_review", evidence_asset_ids=[s.asset("合成覆核").asset_id]),
            etag=made.etag)
        key = "absent-" + identifier
        body = dict(approval_record_id=identifier, original_payment_id=self.ids["payment"],
                    provider_idempotency_key=key, last_provider_status="not_submitted")
        samples = self.current["samples"] = [self.counters()]

        def down(*_):
            raise DependencyUnavailableError("synthetic connection refused", code="refund_provider_timeout")

        with patch.object(self.provider, "submit", down):
            s.call("refund-service", "POST", path + "/execution", body, etag=approved.etag,
                   headers={"Idempotency-Key": key}, expect=(503,))
        unknown = s.call("finance-operator", "GET", path)
        samples.append(self.counters())
        s.call("refund-service", "POST", path + "/execution", dict(body, provider_idempotency_key=str(uuid4())),
               etag=unknown.etag, expect=(409,))
        s.call("finance-operator", "GET", path + "/impact")
        self.current["queries"] = [dict(key=key, result=self.provider.query(key))]
        self.provider.confirm_not_submitted(key)
        self.current["queries"].append(dict(key=key, result=self.provider.query(key).status))
        self.provider.register(key, RefundProviderResult("confirmed", "synthetic-" + identifier, datetime.now(timezone.utc)))
        for _ in range(2):
            s.call("refund-service", "POST", path + "/execution", dict(body, last_provider_status="confirmed_absent"),
                   etag=unknown.etag, headers={"Idempotency-Key": key})
            s.call("finance-operator", "GET", path + "/impact")
            samples.append(self.counters())
        self.world.tick()

    def termination(self):
        from datetime import datetime, timedelta, timezone
        from decimal import Decimal
        from longhao_platform.synthetic_seed import iso
        from qa.test_ux_v4_finance import approve_and_send, confirmed_callback, refund_body, send_callback
        from tests.modules.contracts_entitlements.termination import termination_request

        s, entry = self.s, self.secondary
        now = datetime.now(timezone.utc)
        path = "/contracts/" + self.ids["second"]
        rights = f'/customers/{self.ids["customer"]}/entitlements'
        actor = "contract-operator"
        s.call(actor, "GET", rights)
        body = termination_request(s, self.ids["customer"], self.ids["second"], requested_at=iso(now-timedelta(days=1)),
                                   effective_at=iso(now), reason_code="customer_request", refund_evaluation_required=True)
        self.challenge(actor, path + "/termination", body, s.call(actor, "GET", path).etag, actor, path)
        s.world.tick()
        s.call(actor, "GET", rights)
        net, tax = Decimal(entry["untaxed"]), Decimal(entry["tax"])
        request = refund_body(s, entry, net + tax, unearned=net, tax=tax)
        route, identifier, key = approve_and_send(s, request)
        self.ids["full_refund"] = identifier
        s.call(actor, "GET", path)
        callback, _ = confirmed_callback(s, identifier, net + tax)
        for _ in range(2):
            send_callback(s, callback)
            s.call("finance-checker", "GET", route + "/impact")
        s.call(actor, "GET", rights)

    def dispute(self):
        s = self.s
        self.reject_duplicate(1, 1, 0)
        callback = next(r["request"] for r in self.nodes["subscription"]["http"] if r["path"] == "/webhooks/payments")
        disputed = dict(callback, event_id=str(uuid4()), status="disputed", evidence_asset_id=s.asset("爭議").asset_id)
        for _ in range(2):
            s.call("payment-adapter", "POST", "/webhooks/payments", disputed, headers=s.webhook_headers("payment-provider-01"))
        s.call("finance-checker", "GET", f'/finance/payments/{self.ids["payment"]}/trace')
        s.call("contract-operator", "GET", f'/customers/{self.ids["customer"]}/entitlements')

    def screening(self):
        from datetime import datetime, timezone
        from qa.test_ux_v4_aml import check_status
        from tests.modules.aml_cft.test_ux5_subflow_behavior import screen, report

        s, app = self.s, self.ids["application"]
        path = f"/applications/{app}/business-clearance"
        check_status(s, "sales", app)
        first = screen(s, self.primary, policy="policy-v1")
        failed = screen(s, self.primary, policy="policy-v2")
        for row, result, version in ((failed, "error", "list-v18"), (first, "clear", "list-v17")):
            report(s, row["id"], result, list_version=version, screened_at=datetime.now(timezone.utc))
            s.call("company-acceptor", "GET", path)
            check_status(s, "sales", app)
        fresh = screen(s, self.primary, policy="policy-v3")
        report(s, fresh["id"], "clear", list_version="list-v19", screened_at=datetime.now(timezone.utc))
        s.call("company-acceptor", "GET", path)
        check_status(s, "sales", app)

    def control(self):
        from qa.test_ux_v5_aml import act, cases_for, decide, read_case, refer, restricted, CONDITIONS

        s = self.s
        refer(s, self.ids["payment"])
        case, = cases_for(s, self.ids["payment"])
        identifier = self.ids["aml"] = case["id"]
        path = "/aml/cases/" + identifier
        s.call("sales", "GET", path, expect=(403, 404))
        self.foreign("aml-supervisor", path)
        act(s, identifier, "escalate", recommendation="restrict", restriction_scope=["payment_refund"])
        decide(s, identifier, "request_information", requested_items=["source_of_funds"])
        act(s, identifier, "escalate", recommendation="restrict", restriction_scope=["payment_refund"])
        decide(s, identifier, "deny", restriction_scope=["payment_refund"], release_conditions=CONDITIONS)
        original = read_case(s, identifier)
        review = self.challenge("aml-officer", path + "/actions", dict(action="open_related_review",
            reason_code="synthetic_open_related_review", restricted_note_asset_id=restricted(s, "合成新證據")),
            original.etag, "aml-supervisor", path)
        act(s, review["id"], "escalate", recommendation="unable_to_complete")
        decide(s, review["id"], "approve")
        read_case(s, review["id"])
        read_case(s, identifier)

    def material(self):
        from qa.test_ux_v4_compliance import draft, write, read, target, use, decision

        client = self.s.client
        first = write(client, "/materials", dict(draft(client), source_ref="campaign:" + self.ids["payment"])).json()
        path = "/materials/" + first["id"]
        original = first["versions"][0]
        old = use(client, original)
        write(client, path + "/uses", old, version=1)
        write(client, path + "/submissions", target(original), version=1)
        decision(client, path + "/decisions", original, 2, "return")
        revised = write(client, path + "/versions", dict(draft(client, "合成補正稿"),
                        source_ref="campaign:" + self.ids["payment"]), version=3).json()["versions"][1]
        write(client, path + "/submissions", target(revised), version=4)
        decision(client, path + "/decisions", revised, 5, "approve")
        write(client, path + "/uses", old, version=6)
        current, key = use(client, revised), str(uuid4())
        for _ in range(2):
            write(client, path + "/uses", current, key=key, version=6)
        read(client, path)
        read(client, "/service-gates", "entitlement-service")
        read(client, "/service-gates", "member-a")

    def departure(self):
        from qa.test_ux_v4_people import propose, decide, staff, SIGNER

        s = self.s
        frozen = self.revise_report("離職交接中的合成研究，原案等待簽驗。")
        session = self.desk.sign(frozen).json()
        proposed = propose(s, "departure", {}, maker="hr-maker-checker")
        decide(s, proposed, reviewer="hr-maker-checker", expect=(403,))
        decide(s, proposed, outcome="return")
        staff(s)
        submitted = propose(s, "departure", {})
        decide(s, submitted)
        staff(s)
        s.call(SIGNER, "GET", "/people/staff", expect=(403,))
        self.desk.answer(frozen, session)
        self.desk.sign(frozen)
        s.call("analyst", "GET", "/report-versions/" + frozen["id"])

    def audit(self):
        from datetime import timedelta
        from qa.test_ux_v4_audit import (LEAD, OWNER, REVIEWER, get, identity, internal_asset,
                                        operating_proof, plan_body, post)
        from tests.modules.audit.test_ux5_population_lock import synthetic_control_population

        client = self.s.client
        owner = identity(client, OWNER)

        def write(path, data, version=None, actor=LEAD):
            response = post(client, path, data, actor, version=version)
            receipt.require(response.is_success, "audit command failed")
            return response.json()

        control = write("/control-exceptions", dict(control_code="SYNTHETIC-AUDIT-CONTROL",
            description="合成款項查核 " + self.ids["payment"], severity="medium",
            evidence_asset_ids=[internal_asset(client)], remediation_owner_id=owner,
            due_at=(self.s.now + timedelta(days=4)).isoformat()))
        subject = control["id"]
        source = next(row for row in get(client, "/events", limit=200).json()["items"] if row["aggregate_id"] == subject)
        draft = plan_body(client, source)
        with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
            plan = write("/plans", draft)
            path = "/plans/" + plan["id"]
            write(path + "/approval", dict(note="核定抽樣範圍"), 1, REVIEWER)
            sampled = write(path + "/samples", dict(source_event_id=chosen["id"], selection_reason="原款項查核",
                                                      collection_minutes=10), 2)
            write(path + "/evidence-pack", dict(note="封存"), 3)
        paper = write(path + "/workpapers", dict(title="原款項底稿", procedure="付款覆核", conclusion="補充證據",
                                                 sample_ids=[sampled["samples"][0]["id"]]), 4)
        found = write(path + "/findings", dict(title="合成抽查缺失", description="須補運作證明", severity="high",
                      due_on=(self.s.now.date()+timedelta(days=10)).isoformat(), workpaper_id=paper["workpapers"][0]["id"],
                      responsible_unit="finance", owner_id=owner), 5)
        route = path + "/findings/" + found["findings"][0]["id"]
        weak = write(route + "/remediation", dict(summary="已宣導", evidence_text="寄信提醒"), 6, OWNER)
        write(route + "/review", dict(decision="return", submission_sha256=weak["finding"]["submissions"][0]["sha256"],
              note="退回補證", unmet_conditions=["缺少運作樣本"]), 7, REVIEWER)
        proof = internal_asset(client, OWNER)
        strong = write(route + "/remediation", dict(summary="核決抽測", evidence_text="附運作樣本",
                       evidence_asset_ids=[proof], **operating_proof()), 8, OWNER)
        write(f"/control-exceptions/{subject}/actions", dict(action="add_remediation_evidence",
              reason_code="new_synthetic_evidence", evidence_asset_ids=[proof]), 1, OWNER)
        fresh = next(row for row in get(client, "/events", limit=200).json()["items"]
                     if row["aggregate_id"] == subject and row["action"] == "m14.act_on_control_exception")
        close = dict(decision="close", submission_sha256=strong["finding"]["submissions"][-1]["sha256"],
                     note="獨立複查", recheck_sample_ids=[fresh["id"]])
        post(client, route + "/review", close, OWNER, version=9)
        write(route + "/review", close, 9, REVIEWER)
        get(client, path)

    def evidence(self, binding):
        receipt.require(receipt.same(binding, self.binding), "changed journey binding")
        world = dict(binding=binding, ids=self.ids, events=self.events, outbox=self.outbox, nodes=self.nodes,
                     failures=self.failures, browser=self.browser)
        world["violations"] = receipt.journey_checks(binding, world)
        return world

    async def __call__(self, scope, receive, send):
        from starlette.datastructures import Headers

        if scope["type"] == "http" and scope["path"].startswith("/api/v1/"):
            actor = self.actors.get(Headers(scope=scope).get("authorization"))
            if actor:
                return await observe_http(self.app, scope, receive, send, (actor, self.s.actor(actor)), self.browser)
        await self.app(scope, receive, send)


if __name__ == "__main__":
    if sys.argv[1:] == ["_serve"]:
        serve()
    else:
        sys.exit(main())
