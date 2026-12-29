"""Isolated DEV-8 evidence. No service endpoints, credentials or production acceptance."""

import ast
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = "8da16ff86ff1bacd72d298b10f28f764b8e021fe"
PATCH = ROOT / "database/proposals/ux-v5/bonus/complete-flow.patch"
DIGEST = "0dfd4653839dbab3a1b6e1f6963587ab747042954c1ad0d460aae3491d6835dd"
TREES = {
    "original": "130286aa452a0ac7d8615b8810678d6d1ad828d5",
    "patched": "89dc95330b3e7c40a50236d0abc975d1dc2f5d89",
}
CLOCK = "2026-12-04T08:00:00+00:00"
HTTP = "tests/modules/bonus/test_ux5_bonus_subflow_behavior.py"
MODULE = "tests/modules/commissions"
STATES = [
    "preview",
    "dispute",
    "refund",
    "unknown",
    "draft",
    "comparison",
    "returned",
    "effective",
    "denied",
]
BROWSERS = ["chrome", "msedge"]
PG = ["migration", "constraint", "isolation", "authorization", "concurrent"]
PY = [sys.executable, str(HERE / "run_bonus.py")]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    )


def git(*args, **kw):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, **kw).strip()


def export(work, variant):
    require(sha(PATCH) == DIGEST, "patch digest")
    env = dict(os.environ, GIT_INDEX_FILE=str(work.parent / (variant + ".index")))
    git("read-tree", BASE, env=env)
    if variant == "patched":
        git("apply", "--cached", "--whitespace=error", str(PATCH), env=env)
    require(git("write-tree", env=env) == TREES[variant], "product tree")
    git("checkout-index", "--all", "--prefix=" + str(work) + "/", env=env)


def cases(work):
    result = []
    for node in ast.parse((work / HTTP).read_text()).body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            suffixes = (
                ["[True]", "[False]"]
                if any(a.arg == "released" for a in node.args.args)
                else [""]
            )
            result.extend(node.name + s for s in suffixes)
    require(len(result) >= 20, "HTTP inventory")
    return result


def trace(request, response):
    def headers(msg):
        return {
            k: v
            for k, v in msg.headers.items()
            if k.lower()
            in (
                "if-match",
                "etag",
                "idempotency-key",
                "idempotency-replayed",
                "x-correlation-id",
            )
        }

    return {
        "method": request.method,
        "path": request.url.raw_path.decode(),
        "headers": headers(request),
        "body": request.content.decode(errors="replace"),
        "status": response.status_code,
        "result": response.text,
        "responseHeaders": headers(response),
    }


def effects(platform):
    data = platform.m12_snapshot()
    return (
        {k: len(v) for k, v in vars(data).items() if isinstance(v, (dict, list, set))}
        if hasattr(data, "__dict__")
        else {
            k: len(getattr(data, k))
            for k in (
                "payout_batches",
                "payout_lines",
                "jobs",
                "audit_events",
                "outbox",
            )
        }
    )


class Recorder:
    def __init__(self, folder, meta):
        self.folder, self.meta = folder, meta

    def pytest_runtest_setup(self, item):
        self.item = item
        self.calls = []
        self.reports = []

    def pytest_runtest_logreport(self, report):
        self.reports.append(
            {
                "stage": report.when,
                "outcome": report.outcome,
                "log": report.longreprtext,
            }
        )
        if report.when == "teardown":
            name = report.nodeid.split("::")[-1]
            write(
                self.folder / (name + ".json"),
                dict(**self.meta, case=name, requests=self.calls, stages=self.reports),
            )

    def observe(self, request, response):
        if "/commissions/" in request.url.path:
            call = trace(request, response)
            platform = self.item.funcargs.get("env")
            if platform:
                call["after"] = effects(platform)
            self.calls.append(call)


def clock():
    import time_machine
    import yaml

    yaml.SafeLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    return time_machine.travel(CLOCK, tick=True)


def suite(folder, meta, target):
    import pytest
    from fastapi.testclient import TestClient

    plugin = Recorder(folder, meta)
    send = TestClient.send

    def record(client, request, **kwargs):
        response = send(client, request, **kwargs)
        plugin.observe(request, response)
        return response

    with clock():
        if target == HTTP:
            TestClient.send = record
        return pytest.main(
            ["-q", "--runxfail", "-rA", "--tb=short", target],
            plugins=[plugin] if target == HTTP else [],
        )


if __name__ == "__main__" and sys.argv[1:2] == ["suite"]:
    sys.exit(suite(Path(sys.argv[2]), json.loads(sys.argv[3]), sys.argv[4]))


def seed_state(env, state, auth):
    from uuid import uuid4

    policy = env.business["commission_policy_id"]
    if state in ("draft", "returned"):
        draft, tag = env.create_policy(policy_code="trial-fix", base_pool_rate=None)
        if state == "draft":
            return {"policy": draft["id"]}
        returned = env.raw(
            "POST",
            f"/commissions/policies/{draft['id']}/approval",
            authorization=auth("commission-approver"),
            if_match=tag,
            body={
                "decision": "request_changes",
                "policy_sha256": draft["policy_sha256"],
                "reason_code": "missing_rate_return",
            },
        )
        assert returned.status_code == 200, returned.text
        assert returned.json()["state"] == "returned"
        revised, tag = env.create_policy(
            policy_code="trial-fix", revises_policy_id=draft["id"]
        )
        assert revised["policy_version"] == draft["policy_version"] + 1
        approved, _ = env.approve_policy(revised, tag)
        assert (
            approved["state"] == "approved"
            and approved["approved_by"] != draft["proposed_by"]
        )
        return {"policy": draft["id"], "revision": approved["id"]}
    if state == "effective":
        return {"policy": policy}
    onboard = (
        env.onboard_paid_with_disputed_conversion
        if state == "dispute"
        else env.onboard_paid
    )
    customer = onboard("member-a", "合成客戶甲", "+886900000101")
    start, end, _, cutoff = env.recognize_month()
    data = {"policy": policy, "start": start, "end": end, "cutoff": cutoff}
    if state == "comparison":
        data["other"] = env.create_policy(
            policy_code="trial-b",
            base_pool_rate="0.15",
            allocation_interpretation="whole_pool_decay",
        )[0]["id"]
    if state in ("refund", "unknown"):
        run, _ = env.create_and_approve_run(policy, start, end, cutoff)
        batch, tag = env.create_payout_batch([run["id"]], start)
        approved, _ = env.approve_payout_batch(batch["id"], tag)
        data["batch"] = batch["id"]
        paid = [
            e["id"]
            for e in env.entries_for_run(run["id"])
            if e["recipient_type"] in ("marketing", "sales")
        ]
        ack, _, _ = env.acknowledge_payout_batch(
            approved,
            status="unknown" if state == "unknown" else "accepted",
            accepted_entry_ids=[] if state == "unknown" else paid,
            rejected_entry_ids=[],
        )
        assert ack.status_code == 202, ack.text
        if state == "refund":
            recognition = next(
                iter(env.m14_snapshot().revenue_recognitions.values())
            ).id
            data["refund"], data["receipt"], _, _ = env.confirm_earned_refund(
                customer, recognition, 500
            )
        else:
            from modules.commissions.ports import PayoutStatusFact

            data["ref"] = ack.json()["external_batch_ref"]
            env.world.modules["M12"].services["payroll"].register(
                env.tenant_id,
                PayoutStatusFact(
                    str(uuid4()),
                    data["ref"],
                    approved["control_sha256"],
                    "accepted",
                    tuple(paid),
                    (),
                    env.demo.asset("lookup receipt").asset_id,
                ),
            )
    return data


def bridge(state):
    """One disposable TestClient per screen. Stdout is a private pipe to Playwright."""
    sys.path.insert(0, str(Path(HTTP).resolve().parent))
    import test_ux5_bonus_subflow_behavior as source

    calls = []
    with (
        clock(),
        contextlib.redirect_stdout(sys.stderr),
        contextlib.closing(source.env.__wrapped__()) as fixture,
    ):
        env = next(fixture)
        send = env.client.send

        def observe(request, **kwargs):
            response = send(request, **kwargs)
            if "/commissions/" in request.url.path:
                calls.append(dict(**trace(request, response), after=effects(env)))
            return response

        env.client.send = observe
        try:
            seed = seed_state(env, state, source.auth)
        except Exception as exc:  # noqa: BLE001 - preserve fixture errors
            initial = {
                "error": traceback.format_exc(),
                "productFailure": isinstance(exc, AssertionError),
                "setup": calls,
            }
        else:
            initial = {"seed": seed, "setup": calls}
        print(json.dumps(initial), file=sys.__stdout__, flush=True)
        for line in sys.stdin:
            message = json.loads(line)
            response = env.client.request(**message)
            item = trace(response.request, response)
            print(
                json.dumps(dict(**item, after=effects(env))),
                file=sys.__stdout__,
                flush=True,
            )


if __name__ == "__main__" and sys.argv[1:2] == ["bridge"]:
    bridge(sys.argv[2])


def migrations(work, variant):
    db = work / "database"
    files = sorted((db / "migrations").glob("*.sql"))
    files += [
        db / "proposals/M12/001_commissions.sql",
        db / "proposals/ux-v5/bonus/commission-persistence.sql",
    ]
    if variant == "patched":
        files.append(db / "proposals/ux-v5/bonus/complete-flow.sql")
    return files


@contextlib.contextmanager
def cluster():
    # No network listener, caller-supplied DSN or existing data directory.
    require(
        os.getenv("GITHUB_ACTIONS") == "true"
        and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted",
        "hosted PG only",
    )
    with tempfile.TemporaryDirectory(dir="/tmp") as socket:
        bindir = Path(
            subprocess.check_output(["pg_config", "--bindir"], text=True).strip()
        )
        data = socket + "/db"
        subprocess.run(
            [
                bindir / "initdb",
                "-D",
                data,
                "-U",
                "postgres",
                "--auth-local=trust",
                "--auth-host=reject",
                "--no-locale",
                "-E",
                "UTF8",
            ],
            check=True,
        )
        ctl = [bindir / "pg_ctl", "-D", data, "-w"]
        subprocess.run(
            [*ctl, "-o", f"-k {socket} -h '' -c log_statement=all", "start"], check=True
        )
        try:
            yield f"host={socket} dbname=postgres user=postgres options='-c statement_timeout=10000'"
        finally:
            subprocess.run([*ctl, "stop", "-m", "fast"], check=True)


def postgres(work, variant, save):
    from concurrent.futures import ThreadPoolExecutor
    from time import sleep
    from uuid import uuid4

    import psycopg

    tenant, other, actor, policy, rec, first, second = [uuid4() for _ in range(7)]
    with cluster() as dsn, psycopg.connect(dsn, autocommit=True) as db:
        files = migrations(work, variant)
        hashes = {}
        for file in files:
            hashes[str(file.relative_to(work))] = sha(file)
            try:
                db.execute(file.read_text())
            except psycopg.Error as exc:
                save(
                    "migration",
                    {"files": hashes, "error": str(exc), "sqlstate": exc.sqlstate},
                )
                return
        save("migration", {"files": hashes, "version": db.info.server_version})
        db.execute(
            "INSERT INTO core.tenant(id,code) VALUES (%s,'one'),(%s,'two')",
            (tenant, other),
        )
        db.execute(
            """INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                      VALUES (%s,%s,'trial','human','synthetic')""",
            (tenant, actor),
        )
        db.execute(
            """INSERT INTO commission.policy_version
          (tenant_id,id,policy_code,policy_version,approval_status,proposed_by,decay_interaction,tail_lineage_rule,effective_from)
          VALUES (%s,%s,'trial',1,'draft',%s,'unresolved','unresolved',now())""",
            (tenant, policy, actor),
        )
        run_sql = """INSERT INTO commission.calculation_run
          (tenant_id,id,policy_version_id,mode,period_key,run_key,period_start,period_end,revenue_cutoff_at,
           input_sha256,prepared_by,started_by,started_at)
          VALUES (%s,%s,%s,%s,'2026-12',%s,'2026-12-01','2027-01-01',now(),repeat('a',64),%s,%s,now())"""

        def connect(role="longhao_m12", scope=tenant):
            conn = psycopg.connect(dsn, autocommit=True)
            conn.execute("SET ROLE " + role)
            conn.execute("SELECT set_config('app.tenant_id',%s,false)", (str(scope),))
            return conn

        def sqlstate(conn, sql, args):
            try:
                conn.execute(sql, args)
                return "accepted"
            except psycopg.Error as exc:
                print(exc, flush=True)
                return exc.sqlstate

        membership = """INSERT INTO commission.calculation_run_recognition
                        (tenant_id,run_id,recognition_id) VALUES (%s,%s,%s)"""
        with connect() as writer:
            for run in (first, second):
                writer.execute(
                    run_sql, (tenant, run, policy, "simulation", str(run), actor, actor)
                )
            writer.execute(membership, (tenant, first, rec))
            evidence = {}
            if variant == "patched":
                writer.execute(
                    """INSERT INTO commission.flow_evidence
                    (tenant_id,id,kind,aggregate_id,aggregate_version,actor_id,payload)
                    VALUES (%s,%s,'preview',%s,1,%s,'{}')""",
                    (tenant, uuid4(), policy, actor),
                )
                evidence["immutable"] = sqlstate(
                    db,
                    "DELETE FROM commission.flow_evidence WHERE tenant_id=%s",
                    (tenant,),
                )
                evidence["unbound_claim"] = sqlstate(
                    writer,
                    "INSERT INTO commission.recognition_claim(tenant_id,run_id,recognition_id) VALUES (%s,%s,%s)",
                    (tenant, first, uuid4()),
                )
            save(
                "constraint",
                {
                    **evidence,
                    "live": sqlstate(
                        writer,
                        run_sql,
                        (tenant, uuid4(), policy, "live", "live", actor, actor),
                    ),
                    "duplicate": sqlstate(writer, membership, (tenant, first, rec)),
                },
            )
            count = "SELECT count(*) FROM commission.calculation_run_recognition"
            with connect(scope=other) as foreign, connect("longhao_audit") as audit:
                save(
                    "isolation",
                    {
                        "own": writer.execute(count).fetchone()[0],
                        "foreign": foreign.execute(count).fetchone()[0],
                        "write": sqlstate(foreign, membership, (tenant, second, rec)),
                    },
                )
                save(
                    "authorization",
                    {
                        "read": audit.execute(count).fetchone()[0],
                        "insert": sqlstate(audit, membership, (tenant, second, rec)),
                    },
                )
            if variant == "original":
                save(
                    "concurrent",
                    {
                        "missing": db.execute(
                            "SELECT to_regclass('commission.recognition_claim') IS NULL"
                        ).fetchone()[0]
                    },
                )
                return
            writer.execute(membership, (tenant, second, rec))
            claim = "INSERT INTO commission.recognition_claim(tenant_id,run_id,recognition_id) VALUES (%s,%s,%s)"
            with connect() as rival, ThreadPoolExecutor(1) as executor:
                with writer.transaction():
                    writer.execute(claim, (tenant, first, rec))
                    future = executor.submit(
                        sqlstate, rival, claim, (tenant, second, rec)
                    )
                    for _ in range(100):
                        blocked = db.execute(
                            "SELECT %s=ANY(pg_blocking_pids(%s))",
                            (writer.info.backend_pid, rival.info.backend_pid),
                        ).fetchone()[0]
                        if blocked or future.done():
                            break
                        sleep(0.02)
                loser = future.result()
                rows = writer.execute(
                    "SELECT run_id FROM commission.recognition_claim"
                ).fetchall()
                save(
                    "concurrent",
                    {
                        "blocked": blocked,
                        "loser": loser,
                        "winner": rows == [(first,)],
                        "count": len(rows),
                    },
                )


TARGETS = {
    "http": HTTP,
    "commissions": MODULE,
    "refund-chain": "tests/diagnostics/test_ux5_bonus_refund_chain.py",
}
WORKFLOW = ROOT / ".github/workflows/ux5-bonus-evidence.yml"


def inventory(work):
    return {
        "http": cases(work),
        "commissions": ["commissions"],
        "refund-chain": ["refund-chain"],
        "dom": ["dom"],
        "postgres": PG,
        **{browser: STATES for browser in BROWSERS},
    }


def context(sha_value, run, attempt):
    require(git("rev-parse", "HEAD") == sha_value, "tool SHA")
    require(
        run.isdecimal() and attempt.isdecimal() and int(run) > 0 and int(attempt) > 0,
        "run identity",
    )
    for path in [HERE / "run_bonus.py", HERE / "bonus.mjs", WORKFLOW, PATCH]:
        require(
            git("hash-object", str(path))
            == git("rev-parse", sha_value + ":" + str(path.relative_to(ROOT))),
            "dirty tool",
        )
    return {
        "product": BASE,
        "patch": DIGEST,
        "tool": sha_value,
        "run": run,
        "attempt": attempt,
        "clock": CLOCK,
    }


def binding(ctx, variant, group):
    return dict(
        **ctx,
        variant=variant,
        tree=TREES[variant],
        applied=variant == "patched",
        group=group,
        browser=group if group in BROWSERS else None,
    )


def execute(work, folder, meta, names, hosted):
    folder.mkdir(parents=True)
    group = meta["group"]
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(
            [str(work), str(work / "apps/api/src"), os.getenv("PYTHONPATH", "")]
        ),
        TZ="UTC",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    code = None
    reason = None
    log = folder / "raw.log"
    with log.open("w") as output:

        def launch(args):
            print(args, file=output, flush=True)
            return subprocess.run(
                args,
                check=False,
                cwd=work,
                env=env,
                stdout=output,
                stderr=subprocess.STDOUT,
            ).returncode

        try:
            args = [str(folder), json.dumps(meta)]
            if group in TARGETS:
                code = launch([*PY, "suite", *args, TARGETS[group]])
                if group != "http":
                    write(
                        folder / (group + ".json"), dict(**meta, case=group, exit=code)
                    )
            elif group == "dom":
                (work / "apps/admin/node_modules").symlink_to(
                    ROOT / "apps/admin/node_modules", target_is_directory=True
                )
                scripts = sorted((work / MODULE).glob("ux5-*.test.mjs"))
                code = launch(["node", "--test", *map(str, scripts)])
                write(
                    folder / "dom.json",
                    dict(
                        **meta, case="dom", exit=code, tests=[f.name for f in scripts]
                    ),
                )
            elif not hosted:
                reason = "Requires disposable hosted runner"
                print(reason, file=output)
            elif group == "postgres":
                code = launch([*PY, "postgres", *args])
            else:
                admin = work / "apps/admin"
                if not (admin / "node_modules").exists():
                    (admin / "node_modules").symlink_to(
                        ROOT / "apps/admin/node_modules", target_is_directory=True
                    )
                code = launch(["npm", "run", "build", "--prefix", "apps/admin"])
                if code == 0:
                    code = launch(["node", str(HERE / "bonus.mjs"), *args, *PY, *names])
        except Exception:  # noqa: BLE001 - retain independent observations
            traceback.print_exc(file=output)
            code = -1
    write(folder / "exit.json", dict(**meta, exit=code, reason=reason))
    for name in names:
        file = folder / (name + ".json")
        if not file.exists():
            write(
                file, dict(**meta, case=name, absent=reason or "no result, see raw.log")
            )


def collect(out, ctx, hosted):
    out.mkdir(parents=True, exist_ok=False)
    for variant in TREES:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / variant
            export(work, variant)
            for group, names in inventory(work).items():
                print(variant, group, flush=True)
                execute(
                    work,
                    out / variant / group,
                    binding(ctx, variant, group),
                    names,
                    hosted,
                )


if __name__ == "__main__" and sys.argv[1:2] == ["postgres"]:
    folder, meta = Path(sys.argv[2]), json.loads(sys.argv[3])

    def save(name, data):
        write(folder / (name + ".json"), dict(**meta, case=name, observed=data))

    postgres(Path.cwd(), meta["variant"], save)


def load(path):
    def unique(items):
        require(len(dict(items)) == len(items), "duplicate JSON key")
        return dict(items)

    return json.loads(path.read_text(), object_pairs_hook=unique)


def indexed(out, ctx):
    rows = []
    for variant in TREES:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / variant
            export(work, variant)
            for group, names in inventory(work).items():
                folder = out / variant / group
                meta = binding(ctx, variant, group)
                log = folder / "raw.log"
                status = folder / "exit.json"
                end = load(status)
                require(
                    all(end[k] == v for k, v in meta.items()) and log.stat().st_size,
                    "group binding",
                )
                for name in names:
                    file = folder / (name + ".json")
                    raw = load(file)
                    identity = dict(**meta, case=name)
                    require(
                        all(raw[k] == v for k, v in identity.items()),
                        "mixed evidence " + name,
                    )
                    files = [file, log, status]
                    if group in BROWSERS and "absent" not in raw:
                        from PIL import Image

                        png = folder / (name + ".png")
                        require(raw["png"] == sha(png), "screenshot mismatch")
                        with Image.open(png) as im:
                            require(
                                im.size == (1440, 900) and im.format == "PNG",
                                "viewport",
                            )
                            im.load()
                        files.append(png)
                    if (
                        group == "postgres"
                        and name == "migration"
                        and "observed" in raw
                    ):
                        expected = {
                            str(f.relative_to(work)): sha(f)
                            for f in migrations(work, variant)
                        }
                        observed = raw["observed"]
                        if "error" not in observed:
                            require(observed["files"] == expected, "migration chain")
                    require(
                        all(
                            p.is_file()
                            and not p.is_symlink()
                            and p.resolve().is_relative_to(out.resolve())
                            for p in files
                        ),
                        "artifact path",
                    )
                    rows.append(
                        dict(
                            **identity,
                            files={str(p.relative_to(out)): sha(p) for p in files},
                        )
                    )
    return rows


def validate(receipt, expected):
    require(
        receipt == expected and expected, "missing, duplicate, mixed or damaged rows"
    )


def http_status(raw):
    stages = raw["stages"]
    calls = raw["requests"]
    if any(x["outcome"] == "skipped" for x in stages):
        return "not_run", "pytest skip"
    if [x["stage"] for x in stages] != ["setup", "call", "teardown"] or any(
        x["outcome"] != "passed" for x in stages[::2]
    ):
        return "collector_error", "fixture or teardown"
    if stages[1]["outcome"] == "failed":
        log = stages[1]["log"]
        return (
            "failed"
            if "AssertionError" in log or "SpecGap" in log or "assert " in log
            else "collector_error"
        ), log.partition("E   test_ux5_bonus_subflow_behavior.SpecGap: ")[2] or log
    require(stages[1]["outcome"] == "passed", "invalid pytest result")
    require(calls and any(c.get("after") for c in calls), "no HTTP sample")
    if "_gap_g1_" in raw.get("case", "") and raw.get("applied"):
        lookups = [r for r in calls if r["path"].endswith("/status-lookup")]
        require(
            [r["status"] for r in lookups] == [409, 200, 200, 200, 200],
            "lookup sequence",
        )
        _, first, replay, paid, again = lookups
        require(
            first["headers"]["idempotency-key"] == replay["headers"]["idempotency-key"]
            and first["body"] == replay["body"] == paid["body"] == again["body"]
            and replay["responseHeaders"]["idempotency-replayed"] == "true"
            and all(r["after"]["payout_batches"] == 1 for r in lookups),
            "lookup identity or side effect",
        )
    for call in calls:
        require(
            call["path"].startswith("/api/v1/commissions/")
            and call["result"]
            and isinstance(call["status"], int),
            "invalid HTTP trace",
        )
        if call["path"].endswith(("/approval", "/submission")):
            require(call["headers"].get("if-match"), "missing expected version")
        if call["method"] == "POST":
            require(call["headers"].get("idempotency-key"), "missing original key")
    return "passed", f"{len(calls)} HTTP"


def classify(folder, raw):

    group = raw["group"]
    name = raw["case"]
    end = load(folder / "exit.json")
    code = end["exit"]
    if "absent" in raw:
        return (
            "not_run"
            if code is None or (group == "postgres" and code == 0)
            else "collector_error"
        ), raw["absent"]
    if code != 0 and not (group in (*TARGETS, "dom") and code == 1):
        return "collector_error", f"exit {code}"
    log = (folder / "raw.log").read_text()
    if group == "dom":
        stats = {
            k: int(n)
            for k, n in re.findall(
                r"(?:#|ℹ) (tests|pass|fail|cancelled|skipped|todo) (\d+)", log
            )
        }
        require(stats and stats["tests"] and code == raw["exit"], "empty DOM suite")
        if (
            stats["cancelled"]
            or "MODULE_NOT_FOUND" in log
            or "ERR_MODULE_NOT_FOUND" in log
        ):
            return "collector_error", log[-500:]
        if stats["skipped"] or stats["todo"]:
            return "not_run", str(stats)
        if stats["fail"] or code:
            return "failed", str(stats)
        require(stats["pass"] == stats["tests"], "DOM count")
        return "passed", str(stats)
    if group == "http":
        outcome = http_status(raw)
        if outcome[0] == "passed":
            require(f"PASSED {HTTP}::{name}" in log, "missing pytest log")
        return outcome
    if group in TARGETS:
        samples = re.findall(r"^(PASSED|FAILED|SKIPPED|ERROR) ", log, re.MULTILINE)
        require(samples and code == raw["exit"], "empty suite")
        if "ERROR" in samples:
            return "collector_error", "suite error"
        if "FAILED" in samples:
            return "failed", log[-400:]
        if "SKIPPED" in samples:
            return "not_run", "skipped cases"
        require(code == 0 and samples.count("PASSED") > 0, "suite exit")
        if group == "commissions" and raw["applied"]:
            for probe in (
                "test_finance_clearance_bound_to_exact_policy",
                "test_partial_refunds_never_overrecover",
                "test_only_the_run_with_an_unapproved_remainder",
                "test_readback_preserves_comparison",
            ):
                require(probe in log, "missing " + probe)
        return "passed", f"{len(samples)} tests"
    if group in BROWSERS:
        require(raw["version"], "missing browser version")
        if raw.get("error"):
            return (
                "failed"
                if raw.get("productFailure") is True
                and (raw.get("requests") or raw.get("identity"))
                else "collector_error"
            ), browser_reason(raw["error"])
        require(raw["text"] and raw["requests"], "empty browser sample")
        if raw["locale"] != ["zh-Hant", "zh-TW"]:
            return "failed", "繁中語系缺失"
        missing = json.loads(
            subprocess.check_output(
                ["node", HERE / "bonus.mjs", "verify", folder / (name + ".json")]
            )
        )
        return ("failed", str(missing)) if missing else ("passed", raw["version"])
    actual = raw["observed"]
    if name == "migration":
        if actual.get("error"):
            return "failed", actual["error"]
        require(actual["version"] >= 160000, "PostgreSQL 16 required")
        return "passed", str(actual["version"])
    if actual.get("missing"):
        return "not_run", "original schema lacks recognition_claim"
    target = {
        "concurrent": {"blocked": True, "loser": "23505", "winner": True, "count": 1},
        "isolation": {"own": 1, "foreign": 0, "write": "42501"},
        "constraint": {"live": "23514", "duplicate": "23505"},
        "authorization": {"read": 1, "insert": "42501"},
    }
    if name == "constraint" and raw["applied"]:
        target[name].update(immutable="23514", unbound_claim="23503")
    return ("passed" if actual == target[name] else "failed"), str(actual)


def verify(out, ctx, digest):
    receipt = out / "receipt.json"
    require(sha(receipt) == digest, "receipt digest")
    rows = load(receipt)
    validate(rows, indexed(out, ctx))
    answers = []
    for row in rows:
        folder = out / row["variant"] / row["group"]
        try:
            status, detail = classify(folder, load(folder / (row["case"] + ".json")))
        except Exception:  # noqa: BLE001 - retain independent observations
            status, detail = "collector_error", str(sys.exc_info()[1])
        answers.append(dict(**row, status=status, detail=detail))
    return answers


# Full SpecGap messages and browser diagnostics from hosted run 52440767526.
HTTP_GAPS = {
    "test_uc15_d_e01_gap_g6_disputed_attribution_row_is_not_blocked_from_run_approval": "exception_count=0, approval_status=200 (approved)",
    "test_uc15_d_e01_gap_g7_resolving_disputed_conversion_does_not_recalculate_only_disputed_row": "salesperson_id=None, sales_award='0' after crm.conversion_decided=approved",
    "test_uc15_d_e02_gap_g1_unknown_payout_has_no_explicit_unknown_state_or_original_lookup_command": "ack(status='unknown')=422 (status is not supported); has_lookup_route=False",
    "test_uc15_d_e02_gap_g2_adjustment_and_refund_trace_omit_original_payout_batch_reference": "trace_item_keys=['adjustment', 'original_entry_id', 'original_recipient_id', "
    "'original_run_id', 'proposed_adjustment', 'recognition_id', "
    "'refund_earned_reversal']; adjustment_keys=['allowed_actions', 'amount', "
    "'created_at', 'id', 'original_entry_id', 'original_recipient_id', "
    "'payroll_offset_allowed', 'reason_code', 'refund_id', 'state', 'tenant_id', "
    "'updated_at', 'version']",
    "test_uc15_d_e03_gap_g3_partial_payout_rejection_marks_rejected_entry_as_exported": "rejected_entry_state='exported' despite accepted=False",
    "test_uc15_d_e03_gap_g4_partial_payout_rejection_blocks_rebatching_failed_entry_without_repaying_accepted": "status=409, code=entry_already_batched",
    "test_uc15_d_n01_gap_g5_no_quality_hold_condition_gate_on_preview_or_run": "line_keys=['base_pool', 'base_pool_rate', 'basis', 'company_retained', 'contract_id', "
    "'conversion_id', 'customer_id', 'marketing_age_coefficient', 'marketing_attribution_id', "
    "'marketing_award', 'marketing_share', 'policy_id', 'recognition_id', 'rule_trace_codes', "
    "'sales_award', 'sales_share', 'salesperson_id']; run_keys=['allowed_actions', 'approved_by', "
    "'basis_total', 'company_retained_total', 'created_at', 'entry_count', 'exception_count', 'id', "
    "'marketing_total', 'period_end', 'period_start', 'policy_id', 'pool_total', 'prepared_by', "
    "'revenue_cutoff_at', 'sales_total', 'state', 'tenant_id', 'updated_at', 'version']; "
    "entry_keys=['allowed_actions', 'amount', 'calculation', 'created_at', 'id', 'original_entry_id', "
    "'recipient_id', 'recipient_type', 'run_id', 'state', 'tenant_id', 'updated_at', 'version']",
    "test_uc15_g_e01_gap_g9_policy_return_for_revision_not_supported": "status=422, detail='decision is not supported'",
    "test_uc15_g_e02_gap_g10_same_recognition_can_be_settled_twice_across_runs": "run2_status=202, entries_for_same_recognition=6 (expected 3)",
    "test_uc15_g_e03_gap_g11_new_policy_effective_from_not_enforced_against_run_period": "status=202 accepted future policy effective_from=2027-01-01T00:00:00Z for "
    "period=2026-12-01..2027-01-01",
    "test_uc15_g_e03_gap_g12_retroactive_policy_approval_overlapping_settled_period_is_not_guarded": "status=200, state='approved', effective_from='2025-01-01T00:00:00.000000Z'",
    "test_uc15_g_n01_gap_g8_policy_approval_allows_unresolved_age_anchor_and_year3_rule": "status=200, state='approved', unresolved_parameters=['age_anchor', "
    "'year3_assisted_marketing_rule']",
}
# Rechecked against run 52453489689, including visible policy collisions.
SCREEN_GAPS = {
    "original": {
        "dispute": "['attribution_disputed', '品質', '認列與保留']",
        "draft": "TimeoutError: locator.fill: Timeout 5000ms exceeded.\n"
        "Call log:\n"
        "  - waiting for getByRole('form', { name: '查詢政策' }).locator('input')\n",
        "effective": "TimeoutError: locator.fill: Timeout 5000ms exceeded.\n"
        "Call log:\n"
        "  - waiting for getByRole('form', { name: '查詢政策' }).locator('input')\n",
        "preview": "['品質', '認列與保留', '實際促成者與原契約']",
        "refund": "TimeoutError: locator.fill: Timeout 5000ms exceeded.\nCall log:\n  - waiting for getByLabel('原退款編號')\n",
        "returned": '{"type":"https://problems.example.invalid/m12/validation_failed","title":"Validation Failed","status":422,"detail":"missing fields: '
        "approved_base_pool_rate, effective_from, "
        'parameter_decision_evidence_asset_id","instance":"urn:longhao:correlation:<correlation>","code":"validation_failed","correlation_id":"<correlation>","retryable":false,"field_errors":[{"field":"approved_base_pool_rate","code":"validation_failed","message":"missing '
        'fields: approved_base_pool_rate, effective_from, parameter_decision_evidence_asset_id"}],"current_version":null}',
        "unknown": '{"type":"https://problems.example.invalid/m12/validation_failed","title":"Validation Failed","status":422,"detail":"status is not '
        'supported","instance":"urn:longhao:correlation:<correlation>","code":"validation_failed","correlation_id":"<correlation>","retryable":false,"field_errors":[{"field":"status","code":"validation_failed","message":"status '
        'is not supported"}],"current_version":null}',
    },
    "patched": {
        "draft": "['重疊：base_pool_rate', '重疊：未核定', '重疊：版本與期間', '重疊：衰減與品質']",
        "returned": "['重疊：base_pool_rate', '重疊：state', '重疊：未核定', '重疊：版本與期間', '重疊：衰減與品質', '重疊：補正事項']",
        "effective": "['核定附件', '核定依據', '重疊：base_pool_rate', '重疊：版本與期間', '重疊：衰減與品質']",
        "preview": "['實際促成者與原契約']",
        "unknown": "['顯示原支付識別', '重疊：reconciliation_required']",
    },
}


def browser_reason(error):
    # Ignore Python stack locations and the generated correlation UUID only.
    if error.startswith("Traceback (") and "\nAssertionError: {" in error:
        problem = error.split("\nAssertionError: ", 1)[1].strip()
        correlation = json.loads(problem)["correlation_id"]
        require(
            re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", correlation),
            "invalid correlation",
        )
        return problem.replace(correlation, "<correlation>")
    return error


def known_defects():
    expected = {
        ("original", "postgres", "concurrent"): (
            "not_run",
            "original schema lacks recognition_claim",
        ),
    }
    for case, reason in HTTP_GAPS.items():
        expected["original", "http", case] = ("failed", reason)
    for variant, failures in SCREEN_GAPS.items():
        for browser in BROWSERS:
            for case, reason in failures.items():
                expected[variant, browser, case] = ("failed", reason)
    return expected


def verdict(rows, gate):
    if any(r["status"] == "collector_error" for r in rows):
        return 2
    failures = {
        (r["variant"], r["group"], r["case"]): (r["status"], r["detail"])
        for r in rows
        if r["status"] != "passed"
    }
    if not gate:
        return int(bool(failures))
    keys = {(r["variant"], r["group"], r["case"]) for r in rows}
    require(len(keys) == len(rows) == 94, "expected 94 unique observations")
    expected = known_defects()
    if failures != expected:
        for key in sorted(failures.keys() | expected.keys()):
            if failures.get(key) != expected.get(key):
                print(
                    "unexpected difference",
                    key,
                    "expected",
                    expected.get(key),
                    "actual",
                    failures.get(key),
                )
        return 4
    return 0


def main():
    try:
        return run()
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - CLI rejection boundary
        if isinstance(exc, SystemExit) and exc.code == 0:
            return 0
        traceback.print_exc()
        return 3


def run():
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["offline", "hosted", "verify"])
    parser.add_argument("out", type=Path)
    for flag in ("tool", "run", "attempt"):
        parser.add_argument("--" + flag, required=True)
    parser.add_argument("--digest")
    parser.add_argument("--check-known-defects", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    ctx = context(args.tool, args.run, args.attempt)
    digest = args.digest
    if args.mode != "verify":
        hosted = args.mode == "hosted"
        if hosted:
            require(
                os.getenv("GITHUB_ACTIONS") == "true"
                and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
                and os.environ["GITHUB_RUN_ID"] == args.run
                and os.environ["GITHUB_RUN_ATTEMPT"] == args.attempt
                and os.environ["HEAD_SHA"] == args.tool,
                "hosted only",
            )
        collect(out, ctx, hosted)
        write(out / "receipt.json", indexed(out, ctx))
        digest = sha(out / "receipt.json")
        print("receipt sha256", digest)
    results = verify(out, ctx, digest)
    from collections import Counter

    for variant in TREES:
        totals = Counter(r["status"] for r in results if r["variant"] == variant)
        print(variant, dict(totals))
    report = {
        "receipt": digest,
        "rows": results,
        "operational_acceptance_sha": None,
        "ux_v5_acceptance_report": None,
        "pending": [
            "DEV-FIX-2B0E7D8C6C906E9E",
            "PG repository",
            "BIZ-COM-01",
            "財務具名確認與正式啟用參數",
        ],
    }
    if args.mode != "verify":
        write(out / "diagnostic.json", report)
    else:
        require(load(out / "diagnostic.json") == report, "report mismatch")
    counts = Counter(r["status"] for r in results)
    if args.check_known_defects and os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print("## UX5-BONUS 產品未通過", file=summary)
            print(
                f"核驗 {len(results)} 列，failed={counts['failed']}，"
                f"not_run={counts['not_run']}，collector_error={counts['collector_error']}。"
                "工作流僅檢查收證完整性與已知缺陷是否一致。",
                file=summary,
            )
            print(f"\nreceipt SHA-256 `{digest}`", file=summary)
    return verdict(results, args.check_known_defects)


if __name__ == "__main__" and sys.argv[1:2] not in (["bridge"], ["postgres"]):
    sys.exit(main())
