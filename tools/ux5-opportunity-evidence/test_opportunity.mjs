import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import test from "node:test";
import { evaluate, plan, submitGeneration } from "./opportunity.mjs";

test("a matching rule explanation cannot settle a pending generation", async () => {
  const path = "/api/v1/crm/sources/S03", seen = [];
  const { promise, resolve } = Promise.withResolvers();
  const rows = [{ opportunity_id: randomUUID() }];
  const response = {
    request: () => ({ method: () => "POST" }), status: () => 201,
    url: () => "https://opportunity.invalid" + path + "/generations",
    text: async () => JSON.stringify({ decisions: rows }),
  };
  const page = {
    waitForResponse: match => {
      assert.ok(!match({ ...response, url: () => response.url().replace("S03", "S01") }));
      assert.ok(match(response));
      return promise;
    },
    getByRole: () => ({ click: async () => seen.push("clicked") }),
    getByText: (text, options) => ({
      first() { return this; }, waitFor: async () => seen.push([text, options.exact]),
    }),
  };
  const result = submitGeneration(page, page, path);
  await new Promise(done => setImmediate(done));
  assert.deepEqual(seen, ["clicked"]);
  resolve(response);
  assert.deepEqual(await result, rows);
  assert.deepEqual(seen.slice(1), [["已處理 1 筆，分派 1 筆。", true], ["已分派 1 筆", false]]);
});

test("inventory is the exact screen ledger, with distinct screenshot targets", () => {
  const ledger = JSON.parse(readFileSync(new URL("../../project/reviews/2026-12-15-ux5/screen-acceptance.json", import.meta.url)));
  const screens = ledger.screens.filter(s => s.owner_task_id === "UX5-OPPORTUNITY");
  assert.deepEqual(screens.map(s => s.specific_states.length), [5, 5, 4]);
  assert.deepEqual(Object.values(plan).map(s => [s.screen, s.state]),
    screens.flatMap(s => s.specific_states.map(state => [s.screen_id, state.state])));
  for (const [id, spec] of Object.entries(plan)) {
    assert.ok(spec.shots.some(s => s.name === id));
    assert.equal(new Set(spec.shots.map(s => s.name)).size, spec.shots.length);
    assert.ok(spec.shots.every(s => s.scope && s.text[0]));
  }
});

// Invented transport observations for verifier tests only. No browser or receipt export.
function conflict() {
  const object = randomUUID(), actor = randomUUID(), customer = randomUUID(), boss = randomUUID();
  const path = "/api/v1/crm/opportunities/" + object + "/source-case";
  const board = "/api/v1/crm/sources/S03";
  const current_contract_id = randomUUID(), other = "另一視窗已記錄", mine = "明天再撥";
  const entry = (...notes) => ({
    opportunity: { id: object, version: notes.length + 1, owner_id: actor, customer_id: customer },
    original_service_active: true, current_contract_id, next_step: notes[0], contacts: notes.map(next_step => ({ next_step })),
  });
  const update = next_step => ({ action: "record_outcome", outcome: "unreachable", next_step });
  const calls = [];
  function event(url, status, reply, body, version) {
    const manager = url.startsWith(board);
    const row = {
      via: "ui", path: url, role: manager ? "sales-supervisor" : "sales", actor: manager ? boss : actor,
      roles: [manager ? "sales_supervisor" : "sales"], method: body ? "POST" : "GET",
      body: body ? JSON.stringify(body) : null, status, raw: JSON.stringify(reply),
      key: body ? "crm-source:" + randomUUID() : null, match: version ? '"' + version + '"' : null,
      headers: { "content-type": "application/json", etag: '"' + (reply.opportunity?.version ?? 1) + '"',
        "idempotency-replayed": "false" },
    };
    calls.push(row);
    return row;
  }
  event(board, 200, { source: "S03", configuration: "synthetic" });
  event(board + "/generations", 201, { decisions: [
    { opportunity_id: object, customer_id: customer, owner_id: actor, reason: "assigned", current_contract_id },
  ] }, { number: 1 }, 1);
  event(path, 200, entry());
  event(path, 200, entry());
  event(path, 200, entry(other), update(other), 1);
  event(path, 412, { status: 412, current_version: 2, code: "stale_version" }, update(mine), 1);
  event(path, 200, entry(other));
  const lost = event(path, 200, entry(mine, other), update(mine), 2);
  const replay = structuredClone(lost);
  replay.headers["idempotency-replayed"] = "true";
  calls.push(replay);
  lost.lost = true;
  event(path, 200, entry(mine, other)).via = "probe";
  const shots = plan.conflict.shots.map(({ name, text, scope, controls }, i) => ({
    name, text: text.join(" "), scope, file: "conflict-" + name + ".png", sha256: String(i).repeat(64),
    language: "zh-TW", zone: "Asia/Taipei", lang: "zh-Hant", viewport: [1440, 900, 1], sizes: [[1440, 1440], [960, 960]],
    through: [7, 7, 8, 9][i], visible: { x: 40, y: 20, width: 160, height: 80, text: text[0], exposed: true },
    role: "sales", route: "/crm/opportunities/" + object, draft: i === 3 ? "" : mine,
    buttons: Object.entries(controls).filter(([, state]) => state !== "absent"),
  }));
  return { id: "conflict", object, customer, calls, shots, inputs: [], errors: [], toolErrors: [],
    failures: [{ path, method: "POST", key: lost.key, error: "net::ERR_CONNECTION_FAILED" }] };
}

test("two real versions, one unresolved write, original-key replay, one effect", () => {
  const result = evaluate(conflict());
  assert.equal(result.status, "passed", result.reason);
});

for (const [name, change] of Object.entries({
  "wrong target": t => { t.shots[0].scope = ".other"; },
  "recovered image before replay": t => { t.shots[3].through = 8; },
  "draft image after write": t => { t.shots[1].through = 8; },
  "wrong GET target": t => { t.calls[3].path = t.calls[3].path.replace(t.object, randomUUID()); },
  "different object": t => { t.calls[3].path += "-other"; t.calls[7].path += "-other"; },
  "different role": t => { t.calls[8].role = "sales-supervisor"; },
  "changed version": t => { t.calls[8].match = '"3"'; },
  "new idempotency key": t => { t.calls[8].key = randomUUID(); },
  "changed request": t => { t.calls[8].body = t.calls[4].body; },
  "no replay": t => { t.calls[8].headers["idempotency-replayed"] = "false"; },
  "412 rewritten": t => { t.calls[5].status = 200; },
  "failure omitted": t => { t.failures = []; },
  "successful response ignored": t => { t.calls[7].raw = "{}"; },
  "duplicate effect": t => { const r = JSON.parse(t.calls[9].raw); r.contacts.push(r.contacts[0]); t.calls[9].raw = JSON.stringify(r); },
  "lost draft": t => { t.shots[1].draft = ""; },
  "occlusion": t => { t.shots[2].visible.exposed = false; },
  "API only": t => { t.shots = []; },
  "missing button": t => { t.shots[2].buttons = []; },
  "wrong locale": t => { t.shots[0].language = "en-US"; },
  "missing text": t => { t.shots[2].text = ""; },
  "duplicate screenshot": t => { t.shots[3] = t.shots[2]; },
  "missing request": t => { t.calls.splice(8, 1); },
  "silent extra operation": t => { t.calls.push(t.calls[4]); },
  "page error": t => { t.errors.push("render failed"); },
})) {
  test("reject " + name, () => {
    const trace = conflict();
    change(trace);
    assert.equal(evaluate(trace).status, "failed");
  });
}

test("tool errors and unavailable data cannot be promoted to a product verdict", () => {
  const trace = conflict();
  trace.issue = { kind: "not_run", reason: "missing input" };
  assert.equal(evaluate(trace).status, "not_run");
  trace.toolErrors.push("bridge crashed");
  assert.equal(evaluate(trace).status, "tool_error");
});
