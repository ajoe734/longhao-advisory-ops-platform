import test from "node:test";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { costs, period, recorder, replay, revenue } from "./replay_scenarios.mjs";

test("Taipei snapshot, IDs, chain, times and amounts are read from displayed sources", () => {
  const payments = [{ id: randomUUID() }, { id: randomUUID() }];
  const time = { formatted: "2026/12/10 凌晨12:00:00", local: "2026-12-10 00:00:00" };
  const lines = ["親帶會員 72,000", "標準會員 36,000"].map((label, i) =>
    "實收 " + label + " · M14 confirmed_payment " + payments[1 - i].id + " · " + time.formatted + " · v1");
  const read = rows => period("2026-12-10 至 2026-12-11（不含） · Asia/Taipei · 快照 12:00",
    "108,000", rows, [time, time], payments);
  const actual = read(["預收 1", ...lines]);
  assert.deepEqual(actual, { start: "2026-12-10", end: "2026-12-11", zone: "Asia/Taipei", total: 108000,
    payments: [{ ...payments[0], local: time.local, chain: "標準會員", amount: 36000 },
      { ...payments[1], local: time.local, chain: "親帶會員", amount: 72000 }] });
  assert.notDeepEqual(read([lines[0], lines[0]]), actual);
  assert.equal(read([lines[0].replace("12:00:00", "12:00:01")]).payments[0].local, null);
  assert.throws(() => read([lines[0].replace(payments[1].id, randomUUID())]));
});

test("cost categories and posted journals reject duplicates or malformed indexes", () => {
  const rows = ["共用研究 300.01", "AI 150", "資料 90", "人工 300", "履約 60"];
  assert.equal(Object.values(costs(rows)).reduce((a, b) => a + b), 900.01);
  assert.throws(() => costs([...rows, "人工 300"]));
  const id = randomUUID();
  const read = index => revenue("批次 " + id, "posted · 政策 v1 · 未稅認列 104000 TWD · 預收餘額 0 TWD · 3 筆", index);
  assert.deepEqual(read(["總帳索引 " + randomUUID()]), { id, state: "posted", count: 3, total: "104000", journals: 1 });
  assert.equal(read([]).journals, 0);
  assert.throws(() => read(["總帳索引 invalid"]));
});

test("preserve failed measurements and the last stage without serializing errors", async () => {
  const saved = [], images = [], result = {};
  const step = recorder({ initial: { disabled: true }, denied: { status: 404 }, history: {} }, result,
    () => saved.push(JSON.stringify(result)), async key => {
      if (key === "history") throw Error("private screenshot exception");
      images.push(key);
    });
  await step("initial", async () => ({ disabled: true }));
  await assert.rejects(step("denied", async () => ({ status: 200 })), /failed at denied/);
  await assert.rejects(step("history", async () => { throw Error("private headers"); }), /failed at history/);
  await assert.rejects(step("denied", async () => ({ status: 404 })));
  assert.deepEqual(images, ["initial", "denied"]);
  assert.equal(result.initial.state, "passed");
  assert.deepEqual(result.denied, { state: "failed", observed: { status: 200 } });
  assert.equal(result.history.state, "failed");
  assert.ok(saved.some(item => JSON.parse(item).history?.state === "running"));
  assert.doesNotMatch(saved.join(""), /private/);
});

test("X6-disabled ignores anonymous reload responses and preserves authenticated errors", async () => {
  const version = randomUUID();
  const response = (status, headers) => ({
    url: () => "http://127.0.0.1/api/v1/report-versions/" + version,
    request: () => ({ method: () => "GET", headers: () => headers }),
    status: () => status,
  });
  const locator = {
    getByRole: () => locator, filter: () => locator, first: () => locator,
    scrollIntoViewIfNeeded: async () => {}, isDisabled: async () => true,
    innerText: async () => version + "（測試）",
  };
  for (const expected of [200, 401, 404]) {
    const responses = [response(401, {}), response(200, {}), response(expected, { authorization: "synthetic" })];
    const page = {
      locator: () => locator, getByRole: () => locator,
      waitForResponse: async match => responses.find(match),
    };
    const reported = [];
    await replay(page, async key => assert.equal(key, "X6"), { midnight: { trials: [] }, X6: { version } },
      async (key, run) => {
        if (key === "X6-disabled") {
          const result = await run(status => reported.push(status));
          assert.equal(result.status, expected);
        }
      });
    assert.deepEqual(reported, [expected]);
  }
});
