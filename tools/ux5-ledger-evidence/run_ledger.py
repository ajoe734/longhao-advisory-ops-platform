"""Run from the directory containing independent product/ and tool/ checkouts."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import UUID
import xml.etree.ElementTree as ET

PRODUCT = "42933338a2adff7d7d14cc52aeb3ff2252daabf8"
HERE = Path(__file__).resolve().parent
# SHA256 of sorted pytest case names (including parameter ids), joined with LF.
SUITES = {
    "finance/test_ux5_spending_postgres": (46, "2dcd99412bacdeaa22f4e0153228faae367c202f0917b1aa5f886ae06bca8725"),
    "finance_control/test_ux5_postgres_persistence": (27, "e58d9fcd03c89dad3a5b1501d356b19ff28a70af6786f55cc83f34b9c12171dd"),
    "finance_control/test_ux5_payment_collection": (31, "eefe4dac595496835ea479626f6834762aa37a6857d475c259618cf57716d6cd"),
    "payables/test_payables_migration": (4, "cb89b6eade3463850108a88d79a3f3e45d71672d6152815264ab5bd6276333c3"),
    "payables/test_postgres_proposal": (43, "ef465b7d809b65514e3d6427575cd19ef5fa343a7341266f4d975eb7cc0e83a8"),
    "payables/test_persistent_composition": (19, "56cf75b6a1a91885c83d521e5728fc4029b91f4954285f2176ec4ca0a8399c60"),
    "payables/test_postgres_recovery": (3, "9d258e527d193aca25004bf18d83b342e99db76e39ad2dda4ce07079c95d6a82"),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")


def junit(path, suites=SUITES):
    root = ET.parse(path).getroot()
    require(root.tag == "testsuites" and len(root) == 1 and root[0].tag == "testsuite", "suite")
    suite = root[0]
    groups = {name: [] for name in suites}
    for row in suite:
        require(row.tag == "testcase" and not len(row), "failure, error, skip or unexpected row")
        cls = row.attrib["classname"]
        name = cls.removeprefix("tests.modules.").replace(".", "/")
        require(cls.startswith("tests.modules.") and name in groups, cls)
        groups[name].append(row.attrib["name"])
    verify_cases(groups, suites)
    totals = dict(tests=len(suite), failures=0, errors=0, skipped=0)
    require(len(suite) and all(suite.get(k) == str(v) for k, v in totals.items()), "totals")
    payments = groups.get("finance_control/test_ux5_payment_collection", [])
    return dict(totals, cases=groups, payment_collection={case: "passed" for case in payments})


def verify_cases(groups, suites=SUITES):
    require(groups.keys() == suites.keys(), "suite inventory")
    for name, cases in groups.items():
        count, fingerprint = suites[name]
        require(count > 0 and len(cases) == len(set(cases)) == count, name)
        names = [re.sub(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", "UUID", case) for case in cases]
        require(hashlib.sha256("\n".join(sorted(names)).encode()).hexdigest() == fingerprint, name)


def binding(lane, tool, run):
    require(lane in ("pg", "edge") and re.fullmatch("[0-9a-f]{40}", tool)
            and tool != PRODUCT and re.fullmatch("[1-9][0-9]*-[1-9][0-9]*", run), "binding")
    return dict(product_sha=PRODUCT, tool_sha=tool, run=run, lane=lane)


def index(out):
    return {p.name: digest(p) for p in sorted(out.iterdir()) if p.name != "receipt.json"}


def inspect_evidence(out, expected):
    require(json.loads((out / "checkout.json").read_bytes()) == expected, "checkout")
    require((out / "commands.log").stat().st_size > 0, "command log")
    if expected["lane"] == "pg":
        version = (out / "postgres.txt").read_text().strip()
        require(re.fullmatch(r"postgres \(PostgreSQL\) 16\.\d+.*", version), version)
        require(junit(out / "junit.xml") == json.loads((out / "results.json").read_bytes()), "results")
        return []
    gaps = subprocess.check_output(["node", HERE / "ledger.mjs", "integrity", out, json.dumps(expected)])
    return json.loads(gaps)


def verify(out, expected, sha, *, strict=True):
    receipt = out / "receipt.json"
    require(digest(receipt) == sha, "receipt digest")
    data = json.loads(receipt.read_bytes())
    gaps = data.pop("not_run", None)
    require(data == dict(expected, files=index(out), exit=0, integrity="complete", acceptance="incomplete"),
            "binding, exit, verdict or file digest")
    require(gaps == inspect_evidence(out, expected), "not_run mismatch")
    print(expected["lane"], "integrity=complete acceptance=incomplete not_run=", len(gaps), flush=True)
    if strict:
        require(not gaps, f"required design states or batch operations missing: {len(gaps)}")


def seal(out, expected, exit_code):
    # Keep failed originals and their digest too. Only verified evidence can be complete.
    receipt = out / "receipt.json"
    record = dict(expected, files=index(out), exit=exit_code, integrity="failed", acceptance="incomplete")
    try:
        require(exit_code == 0, f"capture exited {exit_code}")
        record["not_run"] = inspect_evidence(out, expected)
        record["integrity"] = "complete"
    finally:
        write(receipt, record)
        sha = digest(receipt)
        print(expected, "receipt SHA256", sha, flush=True)
    verify(out, expected, sha, strict=False)


def bridge():
    """Extend the pinned TestClient fixture's input stream, never the product router."""
    from modules.finance.ports import PayeeAccount

    spec = importlib.util.spec_from_file_location("ledger_bridge", "apps/admin/tests/ledger_bridge.py")
    fixture = importlib.util.module_from_spec(spec)

    def messages(source):
        for line in source:
            msg = json.loads(line)
            if "change_account" in msg:
                tenant, supplier = UUID(fixture.world.tenant_id), UUID(msg["change_account"])
                accounts = fixture.world.modules["M14"].services["supplier_accounts"]
                version = accounts.current(tenant, supplier).supplier_version + 1
                accounts.put(PayeeAccount(tenant_id=tenant, supplier_id=supplier, supplier_version=version,
                                          verified=True, masked_account=f"****{9000 + version}"))
                result = {"supplier_version": accounts.current(tenant, supplier).supplier_version}
            elif "reject_export" in msg:
                desk = fixture.Desk(fixture.client, fixture.runtime)
                batch = desk.get(f"{fixture.EXPORTS}/{msg['reject_export']}")
                result = fixture.ok(desk.acknowledge(batch, "rejected", rejected=msg["journals"])[1], 202)
            else:
                yield line
                continue
            print(json.dumps(result), flush=True)

    source = sys.stdin
    try:
        sys.stdin = messages(source)
        spec.loader.exec_module(fixture)
    finally:
        sys.stdin = source


def capture(out, expected):
    out.mkdir()
    try:
        exit_code = run_lane(out, expected)
    except Exception:
        write(out / "receipt.json", dict(expected, files=index(out), exit=1, integrity="failed", acceptance="incomplete"))
        print(expected, "receipt SHA256", digest(out / "receipt.json"), flush=True)
        raise
    seal(out, expected, exit_code)


def run_lane(out, expected):
    actual = dict(expected)
    for role in ("tool", "product"):
        actual[role + "_sha"] = subprocess.check_output(["git", "-C", role, "rev-parse", "HEAD"], text=True).strip()
    write(out / "checkout.json", actual)
    require(actual == expected, "checkout")
    for role in ("tool", "product"):
        subprocess.run(["git", "-C", role, "diff", "--exit-code", "HEAD", "--"], check=True)
    if expected["lane"] == "pg":
        postgres = "/usr/lib/postgresql/16/bin/postgres"
        version = subprocess.check_output([postgres, "--version"], text=True)
        (out / "postgres.txt").write_text(version)
        cmd = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q", "-ra",
               "--rootdir=.", f"--junitxml={out / 'junit.xml'}",
               *(f"tests/modules/{name}.py" for name in SUITES)]
    else:
        cmd = ["node", HERE / "ledger.mjs", "capture", out, json.dumps(expected)]
    with (out / "commands.log").open("w", encoding="utf8") as log:
        print(*cmd, file=log, flush=True)
        result = subprocess.run(cmd, cwd="product", stdout=log, stderr=subprocess.STDOUT,
                                env=dict(os.environ, LEDGER_PYTHON=sys.executable, PYTHONPATH=os.pathsep.join(["apps/api/src", "."]),
                                         PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", LONGHAO_DECISION_SQLITE_PATH=":memory:"))
    if expected["lane"] == "pg" and (out / "junit.xml").exists():
        try:
            results = junit(out / "junit.xml")
        except (KeyError, ValueError, ET.ParseError) as error:
            results = {"rejected": str(error)}
        write(out / "results.json", results)
    return result.returncode


if __name__ == "__main__":
    if sys.argv[1:] == ["bridge"]:
        bridge()
        sys.exit(0)
    if sys.argv[1:2] in (["pair"], ["check-pair"]):
        action, tool, run, pg, pg_sha, edge, edge_sha = sys.argv[1:]
        verify(Path(pg), binding("pg", tool, run), pg_sha)
        verify(Path(edge), binding("edge", tool, run), edge_sha, strict=action == "pair")
        sys.exit(0)
    action, folder, lane, tool, run, *args = sys.argv[1:]
    context = binding(lane, tool, run)
    if action == "capture" and not args:
        capture(Path(folder).resolve(), context)
    else:
        require(action == "verify" and len(args) == 1, "usage")
        verify(Path(folder).resolve(), context, args[0])
