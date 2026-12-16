import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = fileURLToPath(new URL("../../../", import.meta.url));
const admin = join(root, "apps/admin");
const { build } = createRequire(join(admin, "package.json"))("vite");
const outDir = await mkdtemp(join(admin, "node_modules/.claim-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root: admin, configFile: false, logLevel: "error",
  build: {
    outDir, lib: { entry: "src/features/ownership_pool/claimRecovery.ts", formats: ["es"], fileName: () => "claim.mjs" },
    rolldownOptions: { external: ["react"] },
  },
});
const { createClaimRecovery } = await import(pathToFileURL(join(outDir, "claim.mjs")));

// One in-process TestClient, fresh synthetic customer per fixture. Exercise the
// actual M11 handler, idempotency store and event relay without a listening port.
const receiver = spawn("python3", ["-u", "-c", `
import json, sys
from datetime import datetime, timedelta
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder, assign_owner
from longhao_platform.synthetic_world import existing_world
from modules.customer_identity_application.ports import VerifiedIdentity

runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
with TestClient(create_app(runtime)) as client:
    s = Seeder(client, existing_world(runtime))
    policies = "/ownership/company-pool-policies"
    draft = s.call("sales-supervisor", "POST", policies, {"lapse_days": 7, "departure_immediate": True})
    s.call("sales-supervisor-2", "POST", f"{policies}/{draft.body['id']}/approval",
           {"decision": "approve"}, etag=draft.etag)

    def snapshot(module):
        return s.world.modules[module].repository.snapshot()

    for index, line in enumerate(sys.stdin):
        request = json.loads(line)
        if request["action"] == "seed":
            name = f"合成名單{index}"
            proof = s.asset(name)
            s.service("M01", "identity_provider").register(proof.asset_id, VerifiedIdentity(
                "legendflow", f"synthetic:pool-{index}", "https://legendflow.example.invalid", "longhao-ops",
                s.now, s.now + timedelta(days=30), "aal2", name, f"pool-{index}@example.invalid", f"+886900000{index:03}"))
            customer = s.call("cms-operator", "POST", "/customers", {
                "external_system": "legendflow", "verified_identity_proof_ref": proof.asset_id,
                "display_name": name, "marketing_source_ref": "campaign:synthetic-2026q4",
            }).body["id"]
            owner = assign_owner(s, customer, "sales-2")
            s.call("sales-supervisor", "POST", f"/ownership/assignments/{owner}/release",
                   {"reason_code": "handoff"}, etag='"1"', expect=(201,))
            s.world.relay()
            rows = s.call("sales", "GET", "/ownership/company-pool?limit=100").body["items"]
            entry, = [r for r in rows if r["customer_id"] == customer]
            print(json.dumps({"entry": entry, "actor_id": s.actor("sales")}))
            continue

        c = request["command"]
        tenant, pool, customer = c["tenant_id"], c["pool_entry_id"], c["customer_id"]
        if request["restricted"]:
            s.service("M11", "restriction").restrict(tenant, customer)
        path = f"/ownership/pool-entries/{pool}/claim"
        result = s.call("sales", "POST", path, raw=c["body"].encode(), etag=c["ifMatch"],
                        headers={"Idempotency-Key": c["key"]}, expect=(201, 409, 412, 422))
        s.world.relay()
        assert not s.world.failures
        state, m12 = snapshot("M11"), snapshot("M12")
        claims = [a for a in state.assignments.values() if a.source_pool_entry_id == pool]
        events = [e for e in state.outbox.values() if e.event_type == "ownership.assignment_changed"
                  and e.aggregate_id in {a.id for a in claims}]
        receipt = state.idempotency.get((tenant, s.actor("sales"), "claim_pool_customer", c["key"]))
        if result.status == 201:
            assert receipt and receipt.response_value == result.body
            assert state.pool_entries[tenant, pool].first_contact_due_at == datetime.fromisoformat(c["dueAt"])
        print(json.dumps({"status": result.status, "body": result.body, "effects": {
            "claims": len(claims), "active": sum(a.customer_id == customer and a.valid_until is None
                                                   for a in state.assignments.values()),
            "events": len(events), "conversions": len(snapshot("M10").conversions),
            "commissions": len(m12.entries), "runs": len(m12.runs), "payouts": len(m12.payout_lines)}}))
`], {
  cwd: root, stdio: ["pipe", "pipe", "inherit"],
  env: { ...process.env, PYTHONPATH: ".:apps/api/src", LONGHAO_M10_STATE_PATH: "", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
});
const exited = once(receiver, "close");
const lines = createInterface({ input: receiver.stdout })[Symbol.asyncIterator]();
after(async () => {
  receiver.stdin.end();
  assert.deepEqual(await exited, [0, null]);
});
async function request(message) {
  receiver.stdin.write(JSON.stringify(message) + "\n");
  const line = await lines.next();
  assert.ok(!line.done, "M11 receiver exited before responding");
  return JSON.parse(line.value);
}

const due = "2027-01-02T10:30";
const later = "2027-01-03T11:45";
const dueAt = due + ":00+08:00";
const onceOnly = { claims: 1, active: 1, events: 1, conversions: 0, commissions: 0, runs: 0, payouts: 0 };

async function fixture() {
  const { entry, actor_id } = await request({ action: "seed" });
  const source = { key: "sales", actor_id, tenant_id: entry.tenant_id, actor_type: "human", roles: ["sales"] };
  const records = new Map(), receipts = new Map(), sends = [], queries = [], reads = [], effects = [];
  const store = {
    read(scope) {
      reads.push(scope);
      return records.get(scope) ?? null;
    },
    compareAndSet(scope, before, after) {
      if ((records.get(scope) ?? null) !== before) return false;
      if (after === null) records.delete(scope);
      else records.set(scope, after);
      return true;
    },
  };
  const ports = {
    store, authorize: () => source,
    async send(command) {
      sends.push(command);
      const response = await request({ action: "claim", command, restricted: ports.restricted });
      const { status, body } = response;
      effects.push(response.effects);
      // The synthetic receipt index adds the original wire binding missing
      // from today's public API. Never synthesize success from the latest row.
      const original = structuredClone(command);
      const reply = status === 201
        ? { kind: "accepted", command: original, status, assignment: body }
        : { kind: "rejected", command: original, status, code: body.code, current_version: body.current_version };
      receipts.set(command.key, reply);
      if (ports.loseResponse) throw new TypeError("response lost after commit");
      return structuredClone(reply);
    },
    async lookup(command) {
      queries.push(command);
      return structuredClone(receipts.get(command.key) ?? { kind: "unknown" });
    },
    loseResponse: false, restricted: false,
  };
  const open = (row = entry, identity = source) => createClaimRecovery(identity, row, ports);
  return { entry, source, ports, open, records, receipts, sends, queries, reads, effects };
}

test("accepted then disconnected: editing, retry and reconstruction keep exactly one M11 claim", async () => {
  const { entry, source, ports, open, records, receipts, sends, queries, effects } = await fixture();
  ports.loseResponse = true;
  const first = open();
  const unknown = { kind: "unknown", version: entry.version, dueAt };
  assert.deepEqual(await first.submit(due), unknown);
  const [original] = sends;
  assert.match(original.key, /^claim_pool_customer:[a-f0-9-]{36}$/);
  assert.equal(original.body, JSON.stringify({ salesperson_id: source.actor_id, first_contact_due_at: dueAt, reason_code: "pool_claim" }));
  assert.equal(original.ifMatch, `"${entry.version}"`);
  assert.equal(original.pool_entry_id, entry.id);
  assert.ok(Object.isFrozen(original));
  assert.deepEqual(effects, [onceOnly]);
  const saved = [...records];
  assert.deepEqual(await first.submit(later), unknown);
  const rebuilt = open({ ...entry, version: entry.version + 1, state: "claimed", allowed_actions: [] });
  assert.deepEqual(await rebuilt.inspect(), unknown);
  assert.deepEqual(await rebuilt.submit(later), unknown);
  assert.deepEqual([...records], saved);
  assert.deepEqual(await rebuilt.recover(), { kind: "accepted", assignmentId: receipts.get(original.key).assignment.id });
  assert.deepEqual(queries, [original]);
  assert.notEqual(queries[0], original);
  assert.deepEqual(await open().submit(later), { kind: "closed" });
  assert.equal(sends.length, 1);
  assert.deepEqual(effects, [onceOnly]);
});
