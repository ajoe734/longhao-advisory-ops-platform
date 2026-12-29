"""Isolated DEV-8 evidence. No service endpoints, credentials or production acceptance."""
import ast
import contextlib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = "8da16ff86ff1bacd72d298b10f28f764b8e021fe"
PATCH = ROOT / "database/proposals/ux-v5/bonus/complete-flow.patch"
DIGEST = "0dfd4653839dbab3a1b6e1f6963587ab747042954c1ad0d460aae3491d6835dd"
TREES = {"original":"130286aa452a0ac7d8615b8810678d6d1ad828d5",
         "patched":"89dc95330b3e7c40a50236d0abc975d1dc2f5d89"}
CLOCK = "2026-12-04T08:00:00+00:00"
HTTP = "tests/modules/bonus/test_ux5_bonus_subflow_behavior.py"
MODULE = "tests/modules/commissions"
STATES = ["preview","dispute","refund","unknown","draft","comparison","returned","effective","denied"]
BROWSERS = ["chrome","msedge"]
PG = ["migration","constraint","isolation","authorization","concurrent"]
PY = [sys.executable, str(HERE/"run_bonus.py")]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+"\n")


def git(*args, **kw):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, **kw).strip()


def export(work, variant):
    require(sha(PATCH)==DIGEST, "patch digest")
    env = dict(os.environ,GIT_INDEX_FILE=str(work.parent/(variant+".index")))
    git("read-tree", BASE, env=env)
    if variant=="patched":
        git("apply","--cached","--whitespace=error",str(PATCH),env=env)
    require(git("write-tree",env=env)==TREES[variant], "product tree")
    git("checkout-index","--all","--prefix="+str(work)+"/",env=env)


def cases(work):
    result = []
    for node in ast.parse((work/HTTP).read_text()).body:
        if isinstance(node,ast.FunctionDef) and node.name.startswith("test_"):
            suffixes = ["[True]","[False]"] if any(a.arg=="released" for a in node.args.args) else [""]
            result.extend(node.name+s for s in suffixes)
    require(len(result)>=20,"HTTP inventory")
    return result


def trace(request,response):
    def headers(msg):
        return {k:v for k,v in msg.headers.items() if k.lower() in
                ("if-match","etag","idempotency-key","idempotency-replayed","x-correlation-id")}
    return dict(method=request.method,path=request.url.raw_path.decode(),headers=headers(request),
                body=request.content.decode(errors="replace"),status=response.status_code,
                result=response.text,responseHeaders=headers(response))


def effects(platform):
    data = platform.m12_snapshot()
    return {k:len(v) for k,v in vars(data).items() if isinstance(v,(dict,list,set))} if hasattr(data,"__dict__") else {
        k:len(getattr(data,k)) for k in ("payout_batches","payout_lines","jobs","audit_events","outbox")}


class Recorder:
    def __init__(self, folder, meta):
        self.folder, self.meta = folder, meta

    def pytest_runtest_setup(self,item):
        self.item = item
        self.calls = []
        self.reports = []

    def pytest_runtest_logreport(self,report):
        self.reports.append(dict(stage=report.when,outcome=report.outcome,log=report.longreprtext))
        if report.when=="teardown":
            name = report.nodeid.split("::")[-1]
            write(self.folder/(name+".json"),dict(**self.meta,case=name,requests=self.calls,stages=self.reports))

    def observe(self,request,response):
        if "/commissions/" in request.url.path:
            call = trace(request,response)
            platform = self.item.funcargs.get("env")
            if platform:
                call["after"] = effects(platform)
            self.calls.append(call)


def clock():
    import time_machine
    import yaml
    yaml.SafeLoader = getattr(yaml,"CSafeLoader",yaml.SafeLoader)
    return time_machine.travel(CLOCK,tick=True)


def suite(folder, meta, target):
    import pytest
    from fastapi.testclient import TestClient
    plugin = Recorder(folder, meta)
    send = TestClient.send

    def record(client,request,**kwargs):
        response = send(client,request,**kwargs)
        plugin.observe(request,response)
        return response

    with clock():
        if target==HTTP: TestClient.send = record
        return pytest.main(["-q","--runxfail","-rA","--tb=short",target],plugins=[plugin] if target==HTTP else [])


if __name__=="__main__" and sys.argv[1:2]==["suite"]:
    sys.exit(suite(Path(sys.argv[2]),json.loads(sys.argv[3]),sys.argv[4]))


def seed_state(env, state, auth):
    from uuid import uuid4
    policy = env.business["commission_policy_id"]
    if state in ("draft","returned"):
        draft, tag = env.create_policy(policy_code="trial-fix",base_pool_rate=None)
        if state=="draft":
            return dict(policy=draft["id"])
        returned = env.raw("POST",f"/commissions/policies/{draft['id']}/approval",
                           authorization=auth("commission-approver"),if_match=tag,
                           body=dict(decision="request_changes",policy_sha256=draft["policy_sha256"],
                                     reason_code="missing_rate_return"))
        assert returned.status_code==200,returned.text
        assert returned.json()["state"]=="returned"
        revised, tag = env.create_policy(policy_code="trial-fix",revises_policy_id=draft["id"])
        assert revised["policy_version"]==draft["policy_version"]+1
        approved, _ = env.approve_policy(revised,tag)
        assert approved["state"]=="approved" and approved["approved_by"]!=draft["proposed_by"]
        return dict(policy=draft["id"],revision=approved["id"])
    if state=="effective":
        return dict(policy=policy)
    onboard = env.onboard_paid_with_disputed_conversion if state=="dispute" else env.onboard_paid
    customer = onboard("member-a","合成客戶甲","+886900000101")
    start,end,_,cutoff = env.recognize_month()
    data = dict(policy=policy,start=start,end=end,cutoff=cutoff)
    if state=="comparison":
        data["other"] = env.create_policy(policy_code="trial-b",base_pool_rate="0.15",
                                          allocation_interpretation="whole_pool_decay")[0]["id"]
    if state in ("refund","unknown"):
        run,_ = env.create_and_approve_run(policy,start,end,cutoff)
        batch,tag = env.create_payout_batch([run["id"]],start)
        approved,_ = env.approve_payout_batch(batch["id"],tag)
        data["batch"] = batch["id"]
        paid = [e["id"] for e in env.entries_for_run(run["id"]) if e["recipient_type"] in ("marketing","sales")]
        ack,_,_ = env.acknowledge_payout_batch(approved,status="unknown" if state=="unknown" else "accepted",
                    accepted_entry_ids=[] if state=="unknown" else paid,rejected_entry_ids=[])
        assert ack.status_code==202,ack.text
        if state=="refund":
            recognition = next(iter(env.m14_snapshot().revenue_recognitions.values())).id
            data["refund"] = env.confirm_earned_refund(customer,recognition,500)[0]
        else:
            from modules.commissions.ports import PayoutStatusFact
            data["ref"] = ack.json()["external_batch_ref"]
            env.world.modules["M12"].services["payroll"].register(env.tenant_id,PayoutStatusFact(
                str(uuid4()),data["ref"],approved["control_sha256"],"accepted",
                tuple(paid),(),env.demo.asset("lookup receipt").asset_id))
    return data


def bridge(state):
    """One disposable TestClient per screen. Stdout is a private pipe to Playwright."""
    sys.path.insert(0,str(Path(HTTP).resolve().parent))
    import test_ux5_bonus_subflow_behavior as source
    calls = []
    with clock(),contextlib.redirect_stdout(sys.stderr),contextlib.closing(source.env.__wrapped__()) as fixture:
        env = next(fixture)
        send = env.client.send

        def observe(request,**kwargs):
            response = send(request,**kwargs)
            if "/commissions/" in request.url.path:
                calls.append(dict(**trace(request,response),after=effects(env)))
            return response

        env.client.send = observe
        try:
            seed = seed_state(env,state,source.auth)
        except Exception as exc:
            print(json.dumps(dict(error=traceback.format_exc(),product=isinstance(exc,AssertionError),
                                  setup=calls)),file=sys.__stdout__,flush=True)
            return
        print(json.dumps(dict(seed=seed,setup=calls)),file=sys.__stdout__,flush=True)
        for line in sys.stdin:
            message = json.loads(line)
            response = env.client.request(**message)
            item = trace(response.request,response)
            print(json.dumps(dict(**item,after=effects(env))),file=sys.__stdout__,flush=True)


if __name__=="__main__" and sys.argv[1:2]==["bridge"]:
    bridge(sys.argv[2])


def migrations(work,variant):
    db = work/"database"
    files = sorted((db/"migrations").glob("*.sql"))
    files += [db/"proposals/M12/001_commissions.sql",db/"proposals/ux-v5/bonus/commission-persistence.sql"]
    if variant=="patched":
        files.append(db/"proposals/ux-v5/bonus/complete-flow.sql")
    return files


@contextlib.contextmanager
def cluster():
    # No network listener, caller-supplied DSN or existing data directory.
    with tempfile.TemporaryDirectory(dir="/tmp") as socket:
        bindir = Path(subprocess.check_output(["pg_config","--bindir"],text=True).strip())
        data = socket+"/db"
        subprocess.run([bindir/"initdb","-D",data,"-U","postgres","--auth-local=trust",
                        "--auth-host=reject","--no-locale","-E","UTF8"],check=True)
        ctl = [bindir/"pg_ctl","-D",data,"-w"]
        subprocess.run([*ctl,"-o",f"-k {socket} -h '' -c log_statement=all","start"],check=True)
        try:
            yield f"host={socket} dbname=postgres user=postgres options='-c statement_timeout=10000'"
        finally:
            subprocess.run([*ctl,"stop","-m","fast"],check=True)


def postgres(work,variant,save):
    import psycopg
    from uuid import uuid4
    from concurrent.futures import ThreadPoolExecutor
    from time import sleep
    tenant,other,actor,policy,rec,first,second = [uuid4() for _ in range(7)]
    with cluster() as dsn, psycopg.connect(dsn,autocommit=True) as db:
        files = migrations(work,variant)
        hashes = {}
        for file in files:
            hashes[str(file.relative_to(work))]=sha(file)
            try:
                db.execute(file.read_text())
            except psycopg.Error as exc:
                save("migration",dict(files=hashes,error=str(exc),sqlstate=exc.sqlstate))
                return
        save("migration",dict(files=hashes,version=db.info.server_version))
        db.execute("INSERT INTO core.tenant(id,code) VALUES (%s,'one'),(%s,'two')",(tenant,other))
        db.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                      VALUES (%s,%s,'trial','human','synthetic')""",(tenant,actor))
        db.execute("""INSERT INTO commission.policy_version
          (tenant_id,id,policy_code,policy_version,approval_status,proposed_by,decay_interaction,tail_lineage_rule,effective_from)
          VALUES (%s,%s,'trial',1,'draft',%s,'unresolved','unresolved',now())""",(tenant,policy,actor))
        run_sql = """INSERT INTO commission.calculation_run
          (tenant_id,id,policy_version_id,mode,period_key,run_key,period_start,period_end,revenue_cutoff_at,
           input_sha256,prepared_by,started_by,started_at)
          VALUES (%s,%s,%s,%s,'2026-12',%s,'2026-12-01','2027-01-01',now(),repeat('a',64),%s,%s,now())"""

        def connect(role="longhao_m12",scope=tenant):
            conn = psycopg.connect(dsn,autocommit=True)
            conn.execute("SET ROLE "+role)
            conn.execute("SELECT set_config('app.tenant_id',%s,false)",(str(scope),))
            return conn

        def sqlstate(conn,sql,args):
            try:
                conn.execute(sql,args)
                return "accepted"
            except psycopg.Error as exc:
                print(exc,flush=True)
                return exc.sqlstate

        membership = """INSERT INTO commission.calculation_run_recognition
                        (tenant_id,run_id,recognition_id) VALUES (%s,%s,%s)"""
        with connect() as writer:
            for run in (first,second):
                writer.execute(run_sql,(tenant,run,policy,"simulation",str(run),actor,actor))
            writer.execute(membership,(tenant,first,rec))
            save("constraint",dict(live=sqlstate(writer,run_sql,(tenant,uuid4(),policy,"live","live",actor,actor)),
                                  duplicate=sqlstate(writer,membership,(tenant,first,rec))))
            count = "SELECT count(*) FROM commission.calculation_run_recognition"
            with connect(scope=other) as foreign, connect("longhao_audit") as audit:
                save("isolation",dict(own=writer.execute(count).fetchone()[0],
                     foreign=foreign.execute(count).fetchone()[0],
                     write=sqlstate(foreign,membership,(tenant,second,rec))))
                save("authorization",dict(read=audit.execute(count).fetchone()[0],
                     insert=sqlstate(audit,membership,(tenant,second,rec))))
            if variant=="original":
                save("concurrent",dict(missing=db.execute(
                    "SELECT to_regclass('commission.recognition_claim') IS NULL").fetchone()[0]))
                return
            writer.execute(membership,(tenant,second,rec))
            claim = "INSERT INTO commission.recognition_claim(tenant_id,run_id,recognition_id) VALUES (%s,%s,%s)"
            with connect() as rival, ThreadPoolExecutor(1) as executor:
                with writer.transaction():
                    writer.execute(claim,(tenant,first,rec))
                    future = executor.submit(sqlstate,rival,claim,(tenant,second,rec))
                    for _ in range(100):
                        blocked = db.execute("SELECT %s=ANY(pg_blocking_pids(%s))",
                                    (writer.info.backend_pid,rival.info.backend_pid)).fetchone()[0]
                        if blocked or future.done():
                            break
                        sleep(.02)
                loser = future.result()
                rows = writer.execute("SELECT run_id FROM commission.recognition_claim").fetchall()
                save("concurrent",dict(blocked=blocked,loser=loser,winner=rows==[(first,)],count=len(rows)))


TARGETS = {"http":HTTP,"commissions":MODULE,"refund-chain":"tests/diagnostics/test_ux5_bonus_refund_chain.py"}
WORKFLOW = ".github/workflows/ux5-bonus-evidence.yml"


def inventory(work):
    return {"http":cases(work),"commissions":["commissions"],"refund-chain":["refund-chain"],
            "postgres":PG,**{browser:STATES for browser in BROWSERS}}


def context(sha_value,run,attempt):
    require(git("rev-parse","HEAD")==sha_value,"tool SHA")
    require(run.isdecimal() and attempt.isdecimal() and int(run)>0 and int(attempt)>0,"run identity")
    for path in [HERE/"run_bonus.py",HERE/"bonus.mjs",PATCH]:
        require(git("hash-object",str(path))==git("rev-parse",sha_value+":"+str(path.relative_to(ROOT))),"dirty tool")
    return dict(product=BASE,patch=DIGEST,tool=sha_value,run=run,attempt=attempt,clock=CLOCK)


def binding(ctx,variant,group):
    return dict(**ctx,variant=variant,tree=TREES[variant],applied=variant=="patched",
                group=group,browser=group if group in BROWSERS else None)


def execute(work,folder,meta,names,hosted):
    folder.mkdir(parents=True)
    group = meta["group"]
    env = dict(os.environ,PYTHONPATH=os.pathsep.join([str(work),str(work/"apps/api/src"),os.getenv("PYTHONPATH","")]),
               TZ="UTC",PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    code = None
    reason = None
    log = folder/"raw.log"
    with log.open("w") as output:
        def launch(args):
            print(args,file=output,flush=True)
            return subprocess.run(args,cwd=work,env=env,stdout=output,stderr=subprocess.STDOUT).returncode
        try:
            args = [str(folder),json.dumps(meta)]
            if group in TARGETS:
                code = launch([*PY,"suite",*args,TARGETS[group]])
                if group!="http":
                    write(folder/(group+".json"),dict(**meta,case=group,exit=code))
            elif not hosted:
                reason="Requires disposable hosted runner"
                print(reason,file=output)
            elif group=="postgres":
                code=launch([*PY,"postgres",*args])
            else:
                admin = work/"apps/admin"
                if not (admin/"node_modules").exists():
                    (admin/"node_modules").symlink_to(ROOT/"apps/admin/node_modules",target_is_directory=True)
                code=launch(["npm","run","build","--prefix","apps/admin"])
                if code==0:
                    code=launch(["node",str(HERE/"bonus.mjs"),*args,*PY,*names])
        except Exception:
            traceback.print_exc(file=output)
            code=-1
    write(folder/"exit.json",dict(**meta,exit=code,reason=reason))
    for name in names:
        file=folder/(name+".json")
        if not file.exists():
            write(file,dict(**meta,case=name,absent=reason or "no result, see raw.log"))


def collect(out,ctx,hosted):
    out.mkdir(parents=True,exist_ok=False)
    for variant in TREES:
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)/variant
            export(work,variant)
            for group,names in inventory(work).items():
                print(variant,group,flush=True)
                execute(work,out/variant/group,binding(ctx,variant,group),names,hosted)


if __name__=="__main__" and sys.argv[1:2]==["postgres"]:
    folder,meta=Path(sys.argv[2]),json.loads(sys.argv[3])
    def save(name,data):
        write(folder/(name+".json"),dict(**meta,case=name,observed=data))
    postgres(Path.cwd(),meta["variant"],save)
