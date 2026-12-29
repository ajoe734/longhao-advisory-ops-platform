import assert from "node:assert/strict";
import test from "node:test";
import { check as verify, recordFailure } from "./bonus.mjs";

function check(row) {
  return verify({
    layout: [
      { value: row.text, target: true, field: "", boxes: [[0, 0, 800, 25]] },
    ],
    ...row,
  });
}

test("required text must fit the screenshot without overlapping other text", () => {
  const row = example();
  const a = {
    value: row.text,
    target: true,
    field: "",
    boxes: [[0, 0, 800, 25]],
  };
  const other = {
    ...a,
    target: false,
    value: "policy_sha256",
    boxes: [[800, 0, 900, 25]],
  };
  row.layout = [a, other];
  assert.deepEqual(verify(row), []);
  other.boxes[0][0] = 770;
  assert.ok(verify(row).includes("重疊：共同快照"));
  a.boxes = [[0, 890, 800, 910]];
  assert.ok(verify(row).includes("超出視窗：共同快照"));
  assert.throws(() => verify(example()), /invalid text ranges/);
});

function example() {
  const seed = {
    policy: "policy-a",
    other: "policy-b",
    start: "2026-12-01",
    end: "2027-01-01",
  };
  const body = {
    policy_id: seed.policy,
    compare_policy_id: seed.other,
    period_start: seed.start,
    period_end: seed.end,
  };
  const result = {
    basis_sha256: "shared",
    a: { basis_sha256: "shared" },
    b: { basis_sha256: "shared" },
    snapshot: { rows: [{}] },
    delta: { amount: "50" },
    live_payable: false,
  };
  return {
    case: "comparison",
    seed,
    identity: "commission-operator",
    text: "共同快照 試算不可付款 分拆差額 公司留存 獎金池差額 50",
    requests: [
      {
        method: "POST",
        path: "/api/v1/commissions/previews",
        headers: { "idempotency-key": "trial" },
        status: 201,
        body: JSON.stringify(body),
        result: JSON.stringify(result),
      },
    ],
  };
}

test("A/B needs a real response, shared basis and nonempty difference", () => {
  assert.deepEqual(check(example()), []);
  for (const change of [
    (r) => (r.b.basis_sha256 = "other"),
    (r) => (r.snapshot.rows = []),
    (r) => (r.delta.amount = "0"),
    (r) => (r.live_payable = true),
  ]) {
    const row = example(),
      response = JSON.parse(row.requests[0].result);
    change(response);
    row.requests[0].result = JSON.stringify(response);
    assert.ok(check(row).length);
  }
});

test("text alone, duplicated command, wrong role or wrong response cannot pass", () => {
  for (const mutate of [
    (r) => (r.requests = []),
    (r) => r.requests.push(r.requests[0]),
    (r) => (r.identity = "sales"),
    (r) => (r.requests[0].status = 403),
    (r) => (r.text = ""),
    (r) => (r.requests[0].headers = {}),
  ]) {
    const r = example();
    mutate(r);
    assert.ok(check(r).length);
  }
});

test("unknown requires visible reference and a single successful original lookup", () => {
  const path = "/api/v1/commissions/payout-batches/batch";
  const row = {
    case: "unknown",
    identity: "payroll-operator",
    seed: { batch: "batch", ref: "original" },
    text: "發放尚有未知列，禁止重送 查原發放 reconciliation_required original",
    blocked: true,
    restored: "paid",
    requests: [
      {
        method: "GET",
        path,
        status: 200,
        result:
          '{"external_batch_ref":"original","state":"reconciliation_required"}',
      },
      {
        method: "POST",
        path: path + "/status-lookup",
        status: 200,
        headers: { "idempotency-key": "lookup" },
        body: '{"external_batch_ref":"original"}',
        result: '{"lines":[{"result":"paid"}]}',
      },
    ],
  };
  assert.deepEqual(check(row), []);
  for (const mutate of [
    (r) => (r.text = r.text.replace("original", "")),
    (r) => (r.blocked = false),
    (r) => (r.requests[1].body = "{}"),
    (r) => r.requests.reverse(),
    (r) => (r.requests[1].result = '{"lines":[]}'),
  ]) {
    const copy = structuredClone(row);
    mutate(copy);
    assert.ok(check(copy).length);
  }
});

test("preview needs recipient and contract in the rendered result", () => {
  const row = example();
  row.case = "preview";
  row.text = "逐筆拆分 試算不可付款 品質 規則軌跡 recognition";
  row.requests[0].result = JSON.stringify({
    live_payable: false,
    lines: [
      {
        policy_id: row.seed.policy,
        recognition_id: "recognition",
        hold_reasons: [],
        contract_id: "contract",
        salesperson_id: "seller",
      },
    ],
  });
  assert.ok(check(row).includes("實際促成者與原契約"));
  row.text += " contract seller";
  assert.deepEqual(check(row), []);
});

test("missing entry and transport failures preserve product revision", () => {
  const row = { product: "8da16ff86ff1bacd72d298b10f28f764b8e021fe" };
  recordFailure(row, new Error("missing entry"), true);
  assert.equal(row.productFailure, true);
  recordFailure(row, "bridge exit 1", false);
  assert.equal(row.productFailure, false);
  assert.equal(row.product, "8da16ff86ff1bacd72d298b10f28f764b8e021fe");
});

test("a refund trace requires both original entries to be adjusted then read back", () => {
  const seed = {
    batch: "batch",
    policy: "policy",
    refund: "refund",
    receipt: "asset",
  };
  const items = ["-15", "-35"].map((amount, i) => ({
    original_entry_id: "entry" + i,
    original_recipient_id: "actor" + i,
    recognition_id: "rec",
    original_policy_id: "policy",
    original_payout_batch_id: "batch",
    proposed_adjustment: { amount, currency: "TWD" },
  }));
  const requests = [];
  const read = (i) =>
    requests.push({
      method: "GET",
      path: "/api/v1/commissions/refunds/refund/trace",
      status: 200,
      after: { adjustments: i },
      result: JSON.stringify({ items }),
    });
  read(0);
  for (const [i, x] of items.entries()) {
    x.adjustment = {
      id: "adj" + i,
      original_recipient_id: x.original_recipient_id,
      original_payout_batch_id: "batch",
      payroll_offset_allowed: false,
    };
    requests.push({
      method: "POST",
      path: "/api/v1/commissions/adjustments",
      status: 201,
      headers: { "idempotency-key": "key" + i },
      body: JSON.stringify({
        refund_id: "refund",
        original_entry_id: x.original_entry_id,
        evidence_asset_id: "asset",
        attributable_recognition_id: "rec",
        adjustment_amount: x.proposed_adjustment,
      }),
      result: JSON.stringify(x.adjustment),
      after: { adjustments: i + 1 },
    });
    read(i + 1);
  }
  const row = {
    case: "refund",
    identity: "commission-operator",
    seed,
    requests,
    text: "原批次 batch 原分錄 entry0 entry1 -15 -35 已追調 政策",
  };
  assert.deepEqual(check(row), []);
  assert.ok(check({ ...row, requests: requests.slice(0, 1) }).length);
  requests[3].headers = requests[1].headers;
  assert.ok(check(row).length);
});

test("a visible form hint cannot stand in for the obscured draft rate", () => {
  const row = {
    case: "draft",
    identity: "commission-operator",
    seed: { policy: "p1" },
    requests: [
      {
        method: "GET",
        path: "/api/v1/commissions/policies/p1",
        status: 200,
        result: JSON.stringify({ id: "p1", state: "draft", policy_version: 1 }),
      },
    ],
    layout: [
      ["", "留空＝未核定"],
      ["id", "p1"],
      ["版本與期間", "版本與期間 v1"],
      ["衰減與品質", "衰減與品質"],
      ["state", "draft"],
      ["base_pool_rate", "base_pool_rate"],
      ["base_pool_rate", "未核定"],
      ["policy_sha256", "0123456789abcdef"],
    ].map(([field, value], i) => ({
      field,
      value,
      target: true,
      boxes: [[0, i * 30, 150, i * 30 + 20]],
    })),
  };
  row.text = row.layout.map((n) => n.value).join("\n");
  assert.deepEqual(verify(row), []);
  row.layout.at(-1).boxes = [[45, 180, 460, 200]];
  assert.ok(verify(row).includes("重疊：未核定"));
});
