"""Run registered UX5 probes only in an authorized browser environment."""
from contextlib import contextmanager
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
from uuid import UUID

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


class MatchingWorld:
    """Supply only the synthetic company port and M03 inputs to the normal workbench."""

    def __init__(self):
        from functools import partial
        from unittest.mock import patch
        from longhao_platform import synthetic_seed
        from longhao_platform.app import PlatformRuntime
        from longhao_platform.synthetic_world import existing_world
        from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION
        from qa.test_ux_v4_compliance import CompanyAuthorityFixture

        authority = CompanyAuthorityFixture()
        authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
        bootstrap = partial(PlatformRuntime.bootstrap, company_approvals=authority)
        seed = synthetic_seed.seed_app

        def remember(app, runtime):
            receipt.require(runtime.config.environment == "test" and runtime.config.synthetic_providers,
                            "synthetic matching fixture required")
            self.summary = seed(app, runtime)
            return self.summary

        # serve-workbench.py owns bootstrap and discards seed_app's return value.
        with patch.object(PlatformRuntime, "bootstrap", bootstrap), patch.object(synthetic_seed, "seed_app", remember):
            self.app = build_fixture()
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


def serve():
    import uvicorn

    worlds = {}
    matching = MatchingWorld() if Path("matching-binding.json").exists() else None
    app = matching.app if matching else build_fixture()
    if Path("audit-binding.json").exists():
        worlds["audit"] = AuditWorld(app, Path.cwd())
    if matching:
        # Finish setup commands first. Writes advance the synthetic refresh worker.
        matching.prepare(Path.cwd())
        worlds["matching"] = matching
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


@contextmanager
def fixture(repo, env, commands):
    env.update(PYTHONPATH=os.pathsep.join(map(str, (repo / "apps/api/src", repo))),
               LONGHAO_ADMIN_ROOT=str(repo / "apps/admin/dist"))
    server = subprocess.Popen([sys.executable, "-s", "-B", receipt.HERE / "run.py", "_serve"],
                              cwd=repo, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        listener = repo / "listener.port"
        deadline = time.monotonic() + 120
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

    def execute(name, *args):
        print("Running", name, flush=True)
        proc = subprocess.run(args, cwd=repo, env=env, timeout=300,
                              stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
    execute("install", npm, "install", "--prefix", "apps/admin", "--ignore-scripts",
            "--no-package-lock", "--no-audit", "--no-fund")
    execute("build", npm, "run", "build", "--prefix", "apps/admin")
    receipt.require((repo / "apps/admin/dist/index.html").is_file(), "missing admin build")
    for probe in receipt.probes(context["selected"]):
        execute("playwright", "node", receipt.HERE / probe.script, "--preflight")


def capture(repo, folder, context, commands):
    env = environment()
    prepare(repo, context, commands, env)
    active = receipt.probes(context["selected"])
    worlds = [probe.command for probe in active if probe.world]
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
        for name in worlds:
            path = repo / f"{name}-world.json"
            if path.is_file():
                shutil.copyfile(path, folder / path.name)


def collect(folder, context, rows, selected):
    context = {"selected": selected, **context}
    receipt.validate_selection(context, selected)
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    commands = {}
    try:
        if receipt.probes(selected):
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


if __name__ == "__main__":
    if sys.argv[1:] == ["_serve"]:
        serve()
    else:
        sys.exit(main())
