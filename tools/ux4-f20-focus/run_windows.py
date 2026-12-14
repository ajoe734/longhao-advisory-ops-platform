"""PR #117 only. Collect synthetic F20 evidence on an authorized Windows desktop."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import zipfile

from inspect_receipt import HERE, ROOT, PRODUCT, SCHEMA, digest, git, require, tool_revision, verify_binding

QUEUE = "/operations/recovery"
ROLE = "delivery-operator"


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_bytes(json.dumps(value, ensure_ascii=False, indent=2).encode())
    temp.replace(path)


def environment():
    keep = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PROGRAMFILES",
            "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
            "HOMEDRIVE", "HOMEPATH", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(LONGHAO_ENV="test", LONGHAO_SYNTHETIC_PROVIDERS="true", LONGHAO_ALLOW_MISSING_MODULES="false",
               LONGHAO_BIND_HOST="127.0.0.1", LONGHAO_DECISION_SQLITE_PATH=":memory:", PYTHONUTF8="1",
               PYTHONDONTWRITEBYTECODE="1", PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD="1")
    return env


def export_product(dest, repo=ROOT):
    """Require the entire archived M tree, including fixture code, byte for byte."""
    verify_binding(repo)
    dest.mkdir()
    sha = PRODUCT["merge"]
    archive = dest.parent / "product.zip"
    git(repo, "archive", "--format=zip", "-o", str(archive), sha)
    with zipfile.ZipFile(archive) as source:
        require(source.comment == sha.encode(), "wrong archive")
        source.extractall(dest)
    paths = set()
    for row in git(repo, "ls-tree", "-rz", sha).rstrip("\0").split("\0"):
        entry, name = row.split("\t", 1)
        mode, kind, oid = entry.split()
        require(kind == "blob" and mode in ("100644", "100755"), "unexpected tree entry")
        data = (dest / name).read_bytes()
        actual = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        require(actual == oid, f"export mismatch: {name}")
        paths.add(name)
    require(paths == {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()},
            "incomplete or mixed export")
    return len(paths)


def fixture_env(product):
    env = environment()
    env.update(PYTHONPATH=os.pathsep.join(map(str, (product / "apps/api/src", product, HERE))),
               LONGHAO_ADMIN_ROOT=str(product / "apps/admin/dist"))
    return env


def build_fixture():
    """Only in a fresh child with cwd at M. TestClient does not open a listener."""
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import ROOT as product_root
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_seed import Seeder, publish_research, seed_app
    from longhao_platform.synthetic_world import existing_world
    from modules.legendflow_delivery.ports import FakeChannelSendPort, SendOutcome

    require(product_root == Path.cwd() and product_root != ROOT, "wrong product root")
    runtime = PlatformRuntime.bootstrap()
    require(runtime.config.environment == "test" and runtime.config.synthetic_providers, "test only")
    app = create_app(runtime)
    world = existing_world(runtime)
    channel = world.service("M09", "channel_send")
    require(isinstance(channel, FakeChannelSendPort), "fake channel required")
    sends, lookups = [], []
    send, lookup = channel.send, channel.lookup

    def timeout(name, destination, key, content):
        sends.append(key)
        channel.queue(key, SendOutcome("timeout"))
        return send(name, destination, key, content)

    def observe(name, key):
        lookups.append(key)
        return lookup(name, key)

    channel.send = timeout
    channel.lookup = observe
    require(not seed_app(app, runtime)["failures"], "seed failed")
    with TestClient(app) as client:
        s = Seeder(client, world)
        for index in range(12):
            publish_research(Seeder(client, world), instrument=str(8000 + index),
                             title=f"合成捲動研究 {index + 1}")
        page = s.call(ROLE, "GET", QUEUE + "?kind=delivery&state=unknown").body
        items = page["items"]
        ids = [row["id"] for row in items]
        keys = {digest(key.encode()): key for key in sends}
        by_id = {row["id"]: keys[row["lookup_key_sha256"]] for row in items}
        require(not world.failures and not page["next_after"] and
                len(set(ids)) == len(set(by_id.values())) == len(sends) == 13 and
                all(row["kind"] == "delivery" and row["state"] == "unknown" and
                    row["version"] == 1 and not row["last_lookup"] for row in items), "unexpected cohort")

        # Only the oldest case receives a setup lookup. Its next real reconciliation
        # removes it from the unknown queue, leaving an untouched tail for F20.
        recoverable = ids[-1]
        path = f"{QUEUE}/{recoverable}"
        before = s.call(ROLE, "GET", path + "?kind=delivery")
        start = len(lookups)
        setup = s.call(ROLE, "POST", path + "/actions?kind=delivery", {"action": "query_original"},
                       etag=before.etag, expect=(200,))
        require(setup.body["state"] == "unknown" and setup.body["version"] == 2 and
                lookups[start:] == [by_id[recoverable]], "setup lookup failed")
        channel.seed_accepted(by_id[recoverable], "synthetic-f20-recovered")
    baseline = len(lookups)
    seed = dict(ids=ids, recoverable=recoverable, target=ids[-2], move=ids[-3],
                setup=dict(id=recoverable, action="query_original", status=setup.status,
                           correlation=setup.body["last_lookup"]["correlation_id"]),
                sends=len(sends), lookups=baseline)
    id_by_key = {value: key for key, value in by_id.items()}

    def final_state():
        with TestClient(app) as client:
            s = Seeder(client, world)
            result = {}
            for name in ("recoverable", "move", "target"):
                item = s.call(ROLE, "GET", f"{QUEUE}/{seed[name]}?kind=delivery").body
                result[name] = dict(id=item["id"], state=item["state"], role=item["responsible_role"],
                                    lookup=item["last_lookup"]["correlation_id"] if item["last_lookup"] else None,
                                    timeline=[[e["action"], e["correlation_id"]] for e in item["timeline"]])
            page = s.call(ROLE, "GET", QUEUE + "?kind=delivery&state=unknown").body
        return dict(cases=result, ids=[r["id"] for r in page["items"]], sends=len(sends),
                    lookups=[id_by_key.get(key) for key in lookups[baseline:]], failures=len(world.failures))

    return app, seed, final_state
