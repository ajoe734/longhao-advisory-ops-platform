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
        if request["competing"]:
            other = {**json.loads(c["body"]), "salesperson_id": s.actor("sales-2")}
            s.call("sales-2", "POST", path, other, etag=c["ifMatch"], expect=(201,))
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
      const response = await request({ action: "claim", command, restricted: ports.restricted, competing: ports.competing });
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
    loseResponse: false, restricted: false, competing: false,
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

test("two controllers race, only the persisted command goes to M11 and a 201 closes the entry", async () => {
  const { ports, open, records, sends, effects, queries } = await fixture();
  const { send } = ports;
  let persisted;
  ports.send = command => {
    persisted = JSON.parse([...records.values()][0]).record.command;
    return send(command);
  };
  const results = await Promise.all([open().submit(due), open().submit(later)]);
  assert.deepEqual(results.map(r => r.kind).sort(), ["accepted", "blocked"]);
  assert.deepEqual(sends, [persisted]);
  assert.deepEqual(effects, [onceOnly]);
  assert.deepEqual(await open().recover(), { kind: "closed" });
  assert.equal(queries.length, 0);
});

test("only a confirmed rejection permits an explicit correction with a new key", async () => {
  const { ports, open, sends, receipts, effects } = await fixture();
  const { send } = ports;
  // Synthetic validation at the receiver boundary before executing M11.
  ports.send = async command => {
    if (command.dueAt !== dueAt) return send(command);
    sends.push(command);
    const rejection = { kind: "rejected", command, status: 422, code: "validation_failed" };
    receipts.set(command.key, rejection);
    if (ports.loseResponse) throw new TypeError("lost rejection");
    return rejection;
  };
  const rejected = { kind: "rejected", status: 422 };
  assert.deepEqual(await open().submit(due), rejected);
  ports.loseResponse = true;
  assert.equal((await open().submit(due)).kind, "unknown");
  assert.equal((await open().submit(later)).kind, "unknown");
  assert.deepEqual(await open().recover(), rejected);
  assert.deepEqual(await open().inspect(), { kind: "idle" });
  assert.equal(sends.length, 2);
  ports.loseResponse = false;
  assert.equal((await open().submit(later)).kind, "accepted");
  assert.equal(new Set(sends.map(c => c.key)).size, 3);
  assert.equal(sends[2].dueAt, later + ":00+08:00");
  assert.deepEqual(effects, [onceOnly]);
});

for (const status of [409, 412]) {
  test(`M11 ${status}: preserve the submitted version and deadline, no automatic retry`, async () => {
    const { entry, ports, open, sends, effects } = await fixture();
    ports.restricted = status === 409;
    ports.competing = status === 412;
    const conflict = await open().submit(due);
    assert.equal(conflict.kind, "conflict");
    assert.equal(conflict.status, status);
    assert.equal(conflict.version, entry.version);
    assert.equal(conflict.dueAt, dueAt);
    if (status === 412) assert.equal(conflict.currentVersion, entry.version + 1);
    assert.deepEqual(await open().submit(later), conflict);
    assert.deepEqual(await open().recover(), conflict);
    assert.equal(sends.length, 1);
    assert.deepEqual(effects, [status === 412 ? onceOnly : { ...onceOnly, claims: 0, events: 0 }]);
  });
}

test("no response, lookup failure, denial, ambiguous rejection and mismatched receipt all retain the original", async () => {
  const { ports, open, sends, records, effects } = await fixture();
  ports.loseResponse = true;
  const unknown = await open().submit(due);
  assert.equal(unknown.kind, "unknown");
  const saved = [...records];
  const { lookup } = ports;
  const mutations = [
    () => { throw new Error("lookup offline"); }, () => ({ kind: "unknown" }),
    r => ({ kind: "rejected", command: r.command, status: 409, code: "idempotency_conflict" }),
    r => ({ kind: "rejected", command: r.command, status: 409, code: "stale_version" }),
    r => ({ kind: "rejected", command: r.command, status: 422, code: {} }),
    r => ({ kind: "rejected", command: r.command, status: 503, code: "unavailable" }),
    r => ({ kind: "rejected", command: { ...r.command, key: "wrong" }, status: 422, code: "validation_failed" }),
    r => ({ ...r, status: 202 }), r => ({ ...r, command: undefined }),
    ...["operation", "tenant_id", "actor_id", "identityKey", "pool_entry_id", "customer_id", "version",
      "dueAt", "ifMatch", "key", "body"].map(field => r => ({
      ...r, command: { ...r.command, [field]: field === "body" ? r.command.body + " " : crypto.randomUUID() },
    })),
    ...["tenant_id", "customer_id", "source_pool_entry_id", "salesperson_id", "reason_code", "state",
      "commission_entitlement_granted"].map(field => r => ({
      ...r, assignment: { ...r.assignment, [field]: field === "commission_entitlement_granted" ? true : crypto.randomUUID() },
    })),
  ];
  for (const change of mutations) {
    ports.lookup = async command => change(await lookup(command));
    assert.deepEqual(await open().recover(), unknown);
    assert.deepEqual(await open().submit(later), unknown);
    assert.deepEqual([...records], saved);
  }
  ports.lookup = async () => ({ kind: "denied" });
  assert.deepEqual(await open().recover(), { kind: "denied" });
  assert.deepEqual([...records], saved);
  ports.lookup = lookup;
  assert.equal((await open().recover()).kind, "accepted");
  assert.deepEqual(effects, [onceOnly]);
  assert.equal(sends.length, 1);
});

test("logout, revoked grant, different identity selector, actor or tenant cannot read or replay another claim", async () => {
  const { source, entry, ports, open, records, reads, sends, queries } = await fixture();
  ports.loseResponse = true;
  const mounted = open();
  const original = await mounted.submit(due);
  const saved = [...records], denied = { kind: "denied" };
  reads.length = 0;
  const actor = { ...source, actor_id: crypto.randomUUID(), key: "sales-2" };
  const tenant = { ...source, tenant_id: crypto.randomUUID() };
  for (const current of [null, { ...source, roles: [] }, { ...source, actor_type: "service" },
    { ...source, key: "different" }, actor, tenant]) {
    ports.authorize = () => current;
    assert.deepEqual(await mounted.inspect(), denied);
    assert.deepEqual(await mounted.submit(later), denied);
    assert.deepEqual(await open().recover(), denied);
  }
  assert.deepEqual(reads, []);
  for (const current of [actor, tenant, { ...source, key: "different" }]) {
    ports.authorize = () => current;
    const other = open({ ...entry, tenant_id: current.tenant_id }, current);
    assert.deepEqual(await other.recover(), { kind: "idle" });
  }
  assert.ok(!reads.includes(saved[0][0]));
  assert.equal(queries.length, 0);
  assert.equal(sends.length, 1);
  assert.deepEqual([...records], saved);
  ports.authorize = () => source;
  assert.deepEqual(await open().inspect(), original);
  assert.equal((await mounted.recover()).kind, "accepted");
});

test("a late send and lookup after revocation expose no result or removal", async () => {
  const { source, ports, open, records, sends, effects } = await fixture();
  for (const action of ["send", "lookup"]) {
    const original = ports[action];
    ports[action] = async command => {
      const response = await original(command);
      ports.authorize = () => null;
      return response;
    };
    ports.authorize = () => source;
    const result = action === "send" ? await open().submit(due) : await open().recover();
    assert.deepEqual(result, { kind: "denied" });
    assert.equal(records.size, 1);
    ports[action] = original;
  }
  ports.authorize = () => source;
  assert.equal((await open().recover()).kind, "accepted");
  assert.equal(sends.length, 1);
  assert.deepEqual(effects, [onceOnly]);
});

test("failed reads, failed reservations and silent non-writes block before send", async () => {
  const { ports, open, records, sends, queries } = await fixture();
  const { read, compareAndSet } = ports.store;
  const fail = () => { throw new Error("storage unavailable"); };
  for (const store of [
    { read: fail, compareAndSet },
    { read, compareAndSet: fail },
    { read, compareAndSet: () => false },
    { read, compareAndSet: () => true },
  ]) {
    ports.store = store;
    assert.deepEqual(await open().submit(due), { kind: "blocked" });
  }
  assert.equal(sends.length + queries.length + records.size, 0);
  ports.store = { read, compareAndSet };
  assert.equal((await open().submit(due)).kind, "accepted");
});

test("bad bytes, valid-looking changes and another subject never become a fresh slot", async () => {
  const { ports, open, entry, records, sends, queries } = await fixture();
  ports.loseResponse = true;
  await open().submit(due);
  const [[scope, raw]] = records;
  const change = fields => {
    const saved = JSON.parse(raw);
    Object.assign(saved.record.command, fields);
    return JSON.stringify(saved);
  };
  for (const damaged of [
    "", "{", "null", "{}", change({ body: sends[0].body + " " }),
    change({ key: "claim_pool_customer:" + crypto.randomUUID() }), change({ version: 9, ifMatch: '"9"' }),
    change({ pool_entry_id: crypto.randomUUID() }), change({ customer_id: crypto.randomUUID() }),
    change({ actor_id: crypto.randomUUID() }), change({ tenant_id: crypto.randomUUID() }),
    change({ dueAt: later + ":00+08:00", body: sends[0].body.replace(due, later) }),
  ]) {
    records.set(scope, damaged);
    assert.deepEqual(await open().recover(), { kind: "blocked" });
    assert.deepEqual(await open().submit(later), { kind: "blocked" });
    assert.equal(records.get(scope), damaged);
  }
  records.set(scope, raw);
  const other = open({ ...entry, customer_id: crypto.randomUUID() });
  assert.deepEqual(await other.inspect(), { kind: "blocked" });
  assert.deepEqual(await other.submit(later), { kind: "blocked" });
  assert.equal(queries.length, 0);
  assert.equal(sends.length, 1);
  assert.equal((await open().recover()).kind, "accepted");
});

test("a failed final write stays recoverable, a late lookup cannot overwrite a newer result", async () => {
  const { ports, open, sends, effects, records } = await fixture();
  const { compareAndSet } = ports.store;
  ports.store.compareAndSet = (scope, before, after) => before === null && compareAndSet(scope, before, after);
  assert.deepEqual(await open().submit(due), { kind: "blocked" });
  assert.equal((await open().submit(later)).kind, "unknown");
  ports.store.compareAndSet = compareAndSet;
  const { lookup } = ports;
  const started = Promise.withResolvers(), delayed = Promise.withResolvers();
  ports.lookup = async command => {
    started.resolve();
    await delayed.promise;
    return lookup(command);
  };
  const old = open().recover();
  await started.promise;
  ports.lookup = lookup;
  assert.equal((await open().recover()).kind, "accepted");
  const closed = [...records];
  delayed.resolve();
  assert.deepEqual(await old, { kind: "blocked" });
  assert.deepEqual([...records], closed);
  assert.equal(sends.length, 1);
  assert.deepEqual(effects, [onceOnly]);
});

test("invalid dates, suppressed rows, stale grants and tenant mismatches cannot start a claim", async () => {
  const { entry, source, ports, open, sends, records } = await fixture();
  for (const local of ["", "2027-02-29T12:00", "2027-01-01T24:00", dueAt]) {
    assert.deepEqual(await open().submit(local), { kind: "invalid" });
  }
  for (const change of [
    { state: "suppressed" }, { state: "claimed" }, { allowed_actions: [] },
    { version: 0 }, { tenant_id: crypto.randomUUID() },
  ]) assert.deepEqual(await open({ ...entry, ...change }).submit(due), { kind: "denied" });
  ports.authorize = (_, access) => access === "read" ? source : null;
  assert.deepEqual(await open().submit(due), { kind: "denied" });
  ports.authorize = () => { throw new Error("no active grant"); };
  assert.deepEqual(await open().submit(due), { kind: "denied" });
  assert.equal(sends.length + records.size, 0);
});

test("withdrawal between persistence and transport blocks sending, a missing receipt stays unknown", async () => {
  const { source, ports, open, records, sends, queries } = await fixture();
  const { compareAndSet } = ports.store;
  ports.store.compareAndSet = (...args) => {
    const saved = compareAndSet(...args);
    ports.authorize = (_, access) => access === "read" ? source : null;
    return saved;
  };
  assert.deepEqual(await open().submit(due), { kind: "denied" });
  const saved = [...records];
  ports.authorize = () => source;
  const result = await open().recover();
  assert.equal(result.kind, "unknown");
  assert.deepEqual(await open().submit(later), result);
  assert.equal(sends.length, 0);
  assert.equal(queries.length, 1);
  assert.deepEqual([...records], saved);
});

test("an unrelated 201 cannot confirm the send, another pool entry remains independent", async () => {
  const { ports, open, sends, effects, queries } = await fixture();
  const second = await request({ action: "seed" });
  const { send } = ports;
  ports.send = async command => {
    const reply = await send(command);
    reply.assignment.source_pool_entry_id = second.entry.id;
    return reply;
  };
  assert.equal((await open().submit(due)).kind, "unknown");
  ports.send = send;
  assert.equal((await open(second.entry).submit(later)).kind, "accepted");
  assert.equal((await open().recover()).kind, "accepted");
  assert.deepEqual(queries, [sends[0]]);
  assert.notEqual(sends[0].key, sends[1].key);
  assert.deepEqual(effects, [onceOnly, onceOnly]);
});
