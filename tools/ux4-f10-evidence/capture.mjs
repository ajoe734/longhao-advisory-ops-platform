// PR #118 only. The fixture is shared with a listener-free TestClient probe.
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release, tmpdir } from "node:os";
import { join, relative, resolve, sep } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";

const root = resolve(import.meta.dirname, "../..");
const verifier = join(import.meta.dirname, "verify.py");
const sha256 = bytes => createHash("sha256").update(bytes).digest("hex");
const now = () => new Date().toISOString();

export const fixture = String.raw`
import json, os, sys
from pathlib import Path
sys.path[:0] = [str(Path.cwd() / "apps/api/src"), str(Path.cwd())]
os.environ.update(LONGHAO_ENV="test", LONGHAO_SYNTHETIC_PROVIDERS="true",
                  LONGHAO_ALLOW_MISSING_MODULES="false", LONGHAO_DECISION_SQLITE_PATH=":memory:")
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import ROOT
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.synthetic_seed import seed_configuration, onboard_customer
from qa.test_ux_v4_compliance import CompanyAuthorityFixture
from qa.test_ux_v4_subscriptions import SubscriptionSeeder, prepare_catalog

authority = CompanyAuthorityFixture()
runtime = PlatformRuntime.bootstrap(company_approvals=authority)
if ROOT != Path.cwd() or runtime.config.environment != "test" or not runtime.config.synthetic_providers:
    raise RuntimeError("isolated synthetic product required")
app = create_app(runtime)
with TestClient(app) as client:
    demo = SubscriptionSeeder(client, existing_world(runtime))
    config = seed_configuration(demo)
    active = onboard_customer(demo, config, "member-a", "合成會員甲", "+886900008601")
    onboard_customer(demo, config, "member-b", "合成會員乙", "+886900008602", stop_after="signed")
    prepare_catalog((demo, authority, config, active))
    contract = active["contract_id"]
`;

const listener = String.raw`
if sys.platform != "win32":
    raise RuntimeError("Windows only")
import socket, threading, time, uvicorn
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))
    def monitor():
        while not server.started and not server.should_exit:
            time.sleep(0.05)
        if server.started:
            print(json.dumps(dict(origin=f"http://127.0.0.1:{sock.getsockname()[1]}", contract=contract,
                                  python=sys.version.split()[0])), flush=True)
            os.read(0, 1)
            server.should_exit = True
    threading.Thread(target=monitor, daemon=True).start()
    server.run(sockets=[sock])
`;
