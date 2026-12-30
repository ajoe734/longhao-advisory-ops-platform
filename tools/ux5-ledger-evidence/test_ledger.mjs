import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { createHash } from "node:crypto";
import { crc32, deflateSync } from "node:zlib";
import {
  bridge,
  bundle,
  scenarios,
  verifyRows,
  outcome,
  visibleText,
  observationTarget,
  batchGaps,
  checks,
  behavior,
  inventory,
  original,
  png,
  replay,
  scopeFor,
  states,
  summary,
  verify,
  verifyObservations,
} from "./ledger.mjs";

const post = {
  method: "POST",
  path: "/api/v1/finance/payment-batches",
  status: 201,
  key: "synthetic",
  version: '"0"',
  body: "{}",
  lost: true,
};
const second = { ...post, lost: false };
test("same operation and exactly one effect", () => {
  replay([post, second], "/payment-batches", 1);
  for (const change of [
    { key: "other" },
    { version: "2" },
    { path: "other" },
    { lost: true },
    { status: 400 },
    { body: "changed" },
  ]) {
    assert.throws(() => replay([post, { ...second, ...change }], "/payment-batches", 1));
  }
  assert.throws(() => replay([post, second, second], "/payment-batches", 1));
  assert.throws(() => replay([post, second], "/payment-batches", 2));
});

const maker = "finance-operator",
  checker = "finance-checker";
const base = "/api/v1/finance/",
  assetPath = "/internal/platform/world/assets";
const uuid = (n) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const id = uuid(1),
  proof = uuid(2),
  batch = uuid(3),
  payable = uuid(4),
  instruction = uuid(5),
  digest = "a".repeat(64);
const period = "2026-01-01:2026-02-01",
  close = "period-closes/" + encodeURIComponent(period);
const get = (actor, path, result = {}, lost = false, status = 200) => ({
  actor,
  method: "GET",
  path: base + path,
  result,
  status,
  lost,
});
const upload = (actor) => ({
  actor,
  method: "POST",
  path: assetPath,
  status: 201,
  lost: false,
  result: { asset_id: proof },
});
const send = (actor, path, status, body, result, version, lost = false) => ({
  actor,
  method: "POST",
  path: base + path,
  key: "test-" + path + "-" + version,
  body: JSON.stringify(body),
  result,
  status,
  lost,
  ...(version === undefined ? {} : { version: '"' + version + '"' }),
});

// Independent HTTP examples for the pinned screens. No browser, server, packages or credentials required.
function observations() {
  const rows = [];
  const add = (id, actor, text, calls = [], search = "", effects = 0, extra = {}) =>
    rows.push({
      id,
      actor,
      text,
      calls,
      search,
      effects,
      status: "passed",
      scope: scopeFor(id),
      ...extra,
    });
  for (const [i, list] of ["reconciliation-items", "period-closes", "budgets"].entries()) {
    const prefix = i + 1 + "-",
      path = list + "?limit=30";
    const lost = get(maker, path, { count: 0 }, true);
    add(prefix + "loading", maker, "載入中…");
    add(prefix + "error", maker, "操作失敗", [lost]);
    add(prefix + "empty", maker, ["此狀態沒有差異", "尚無任何期間", "尚無預算"][i], [
      lost,
      get(maker, path, { count: 0 }),
    ]);
    const denied =
      i === 2 ? [] : i === 1 ? [path, "period-corrections?limit=30", "accounting-exports?limit=30"] : [path];
    add(
      prefix + "denied",
      "sales",
      i === 2 ? "支出與應付僅限財會角色" : "操作失敗",
      denied.map((p) => get("sales", p, {}, false, 403)),
    );
    const actor = i === 0 ? checker : maker;
    add(
      prefix + "required",
      actor,
      ["差異理由代碼", "認列政策版本", "具體用途"][i],
      [get(actor, ["reconciliation-items/" + id + "/source", path, "payable-vouchers?limit=30"][i])],
      i ? "" : "item=" + id,
      0,
      {
        validation: {
          event: "invalid",
          name: ["reason", "policy", "purpose"][i],
          valueMissing: true,
          validationMessage: "請填寫這個欄位。",
        },
      },
    );
  }
  const rec = "reconciliation-items/" + id,
    source = rec + "/source",
    query = "item=" + id;
  const before = get(checker, source, { id, version: 1 });
  const decision = {
    decision: "reject",
    reason_code: "verify_original",
    payment_id: uuid(6),
    evidence_asset_id: proof,
  };
  const saved = { id, state: "investigating", version: 2, reason_code: "verify_original" };
  const resolve = (status, result, v = 1, lost = false, body = decision) =>
    send(checker, rec + "/resolution", status, body, result, v, lost);
  const begin = [before, upload(checker)];
  add(
    "1-pending",
    maker,
    id + " 短收或溢收 -50 TWD 待銀行結算 須由匯入人以外",
    [get(maker, source, { id, allowed_actions: [] })],
    query,
  );
  add(
    "1-payer",
    checker,
    id + " 付款人待核對 核實前不入帳。此頁不顯示檢核內容 轉受限檢核",
    [get(checker, source, { id, difference_type: "third_party_payer", case_handoff: "aml_payer_check" })],
    query,
  );
  add(
    "1-cross",
    checker,
    id + " 操作失敗 reconciliation_payment_mismatch",
    [
      ...begin,
      resolve(409, { code: "reconciliation_payment_mismatch" }, 1, false, {
        ...decision,
        decision: "match",
        reason_code: "try_match",
      }),
    ],
    query,
  );
  const stale = [
    ...begin,
    resolve(412, { code: "stale_version", current_version: 2 }),
    get(checker, source, { ...saved, reason_code: "competing_review" }),
  ];
  add("1-conflict", checker, id + " 他人已修改 competing_review", stale, query);
  const updated = { ...saved, version: 3 };
  add(
    "1-reapplied",
    checker,
    id + " 查明中 verify_original 第 3 版",
    [...stale, resolve(200, updated, 2), get(checker, source, updated)],
    query,
    1,
  );
  const lost = [...begin, resolve(200, saved, 1, true)];
  add("1-lost", checker, id + " 結果未知 不可重送", lost, query, 1);
  add(
    "1-resolved",
    checker,
    id + " 查明中",
    [...lost, resolve(200, saved), get(checker, source, saved)],
    query,
    1,
  );
  const dates = { period_start: "2026-01-01", period_end: "2026-02-01" };
  const run = {
    ...dates,
    recognition_policy_version: "service_period_straight_line_v1",
    dry_run: false,
    cutoff_at: "2026-02-01T00:00:00Z",
  };
  const create = (body, status, result) => send(maker, "revenue-runs", status, body, result);
  add("2-policy", maker, "操作失敗 recognition_policy_not_approved", [
    create({ ...run, recognition_policy_version: "not-approved" }, 409, {
      code: "recognition_policy_not_approved",
    }),
  ]);
  add("2-cross", maker, "操作失敗 validation_failed period_end must be after period_start", [
    create({ ...run, period_start: "2026-03-01" }, 422, {
      code: "validation_failed",
      field_errors: [{ field: "period_end" }],
    }),
  ]);
  const q = "period=" + period,
    locked = { locked: true, close_version: 1 },
    path = "revenue-runs/" + id;
  add("2-locked", maker, "原期間已鎖定", [get(maker, close, locked)], q);
  const pending = {
    id,
    state: "review_pending",
    version: 1,
    dry_run: false,
    calculation_manifest_sha256: digest,
  };
  for (const [name, text] of Object.entries({
    self: "待覆核 尚未入帳 分錄預覽",
    review: "分錄預覽 483 TWD",
    terminated: "終止生效 2026-01-16",
    posted: "控制總額 借方 483 TWD 貸方 483 TWD",
    returned: "· 已退回",
    adjust: "關帳後補認列 分錄預覽",
    restated: "已重編 調整 1000 TWD，入帳 2026-02-03",
  })) {
    const adjustment = ["adjust", "restated"].includes(name);
    const actor = ["self", "adjust"].includes(name) ? maker : checker;
    const calls = adjustment
      ? [
          upload(maker),
          create(
            { ...run, adjustment: { reason_code: "late_invoice", evidence_asset_id: proof } },
            202,
            pending,
          ),
        ]
      : [create(run, 202, pending)];
    calls.push(
      get(actor, close, adjustment ? locked : {}),
      get(actor, path, { ...pending, allowed_actions: actor === maker ? [] : ["approve_revenue_run"] }),
    );
    if (["posted", "returned", "restated"].includes(name)) {
      const reject = name === "returned",
        result = { id, version: 2, state: reject ? "failed" : "posted" };
      calls.push(
        upload(checker),
        send(
          checker,
          path + "/approval",
          200,
          {
            decision: reject ? "reject" : "approve",
            reason_code: adjustment ? "verified" : "reviewed",
            review_evidence_id: proof,
            calculation_manifest_sha256: digest,
            ...(adjustment ? { accounting_date: "2026-02-03" } : {}),
          },
          result,
          1,
        ),
        get(checker, path, result),
      );
      if (adjustment) calls.push(get(checker, close, { ...locked, restated: true, close_version: 2 }));
    }
    add("2-" + name, actor, id + " " + text, calls, q);
  }
  const exports = "accounting-exports";
  const sendExport = (key) => ({
    ...send(
      maker,
      exports,
      202,
      {
        ...dates,
        account_mapping_version: "synthetic-accounts",
        tax_mapping_version: "trial",
        export_format: "csv_v1",
        journal_ids: [uuid(7)],
      },
      { id: key, state: "prepared" },
    ),
    key,
  });
  const sent = [sendExport(batch), get(maker, close, { state: "export_pending" })];
  const lookup = (state) =>
    get(maker, exports + "/" + batch, {
      id: batch,
      state,
      acknowledgement_ref: state === "acknowledged" ? "ack" : null,
    });
  const checked = [...sent, lookup("prepared"), lookup("prepared")];
  const ack = [...checked, lookup("acknowledged"), get(maker, close, { state: "approval_pending" })];
  const signed = { ...locked, state: "closed" };
  add("2-export", maker, "外部接收結果未知", sent, q, 1);
  add("2-query", maker, "相同分錄不會重新匯出", checked, q, 1);
  add("2-ack", maker, "待覆核關帳版本", ack, q, 1);
  add(
    "2-signed",
    checker,
    "已關帳 原期間已鎖定（第 1 版） 第 1 版 · 關帳",
    [
      ...ack,
      upload(checker),
      send(
        checker,
        close + "/approval",
        200,
        { control_sha256: digest, review_evidence_id: proof, reason_code: "checked", disclosures: [] },
        signed,
      ),
      get(checker, close, signed),
    ],
    q,
    1,
  );
  const rejected = [...sent, lookup("failed")];
  add("2-rejected", maker, "會計拒收，可重新匯出", rejected, q, 1);
  add(
    "2-reexport",
    maker,
    uuid(8) + " 已送出，待外部回執",
    [...rejected, sendExport(uuid(8)), lookup("failed")],
    q,
    2,
  );
  spendingRows(add);
  return rows;
}

function spendingRows(add) {
  const payPath = "payables/" + payable,
    query = "item=" + payable;
  const claim = { voucher_id: id, voucher_version: 1, purpose: "合成資料授權" };
  const draft = { payable_id: payable, status: "draft", version: 1, payment_status: "not_initiated" };
  const again = send(
    maker,
    "payables",
    409,
    { ...claim, purpose: "舊頁再次請款" },
    { code: "PAYABLE_DUPLICATE_VOUCHER" },
    0,
  );
  add(
    "3-draft",
    maker,
    "待補憑證或驗收 待歸集",
    [send(maker, "payables", 201, claim, draft, 0), get(maker, payPath, draft)],
    query,
    1,
  );
  add("3-duplicate", maker, "操作失敗 PAYABLE_DUPLICATE_VOUCHER", [again], "", 1);
  add(
    "3-original",
    maker,
    "已付款原批次",
    [
      again,
      get(maker, payPath, {
        payable_id: payable,
        status: "approved",
        payment_status: "paid",
        payment_batch_id: batch,
      }),
    ],
    query,
    1,
    { originalBatch: batch },
  );
  const stale = [
    get(maker, payPath, draft),
    send(
      maker,
      payPath + "/verification",
      412,
      { acceptance_id: id, voucher_version: 1, acceptance_version: 1 },
      { code: "STALE_AGGREGATE_VERSION" },
      1,
    ),
  ];
  add("3-conflict", maker, "應付案件已變版，請查詢原筆並比較差異", stale, query);
  add(
    "3-compared",
    maker,
    "他人已修改 第 1 版 第 2 版 請依上方最新原件重新判斷 送核請款",
    [...stale, get(maker, payPath, { ...draft, status: "verified", version: 2 })],
    query,
  );
  for (const asset of [true, false]) {
    const kind = asset ? "assets" : "deposits",
      path = kind + "/" + id;
    const request = send(
      maker,
      path + "/changes",
      200,
      {
        change: asset ? "dispose" : "return",
        reason_code: "lease_end",
        evidence_asset_id: proof,
        ...(asset ? {} : { amount: "52500.00" }),
      },
      { id, status: "change_pending" },
      2,
    );
    const approval = send(
      checker,
      path + "/approval",
      200,
      { decision: "approve", reason_code: "checked", external_proof_id: proof },
      { id, status: asset ? "disposed" : "refunded", version: 4 },
      3,
    );
    add(
      asset ? "3-disposed" : "3-refunded",
      checker,
      (asset
        ? "合成資產 · 已處分 資產處分 · 核准 外部證明 "
        : "合成保證金 · 已全數退回 保證金退回 · 核准 52500.00 TWD → 0.00 TWD · 外部證明 ") + proof,
      [upload(maker), request, upload(checker), approval],
      "tab=" + kind,
      1,
    );
  }
  const method = (quantity) => ({
    basis_code: "usage",
    substitute: false,
    shares: [
      { target: "signals", quantity: "2" },
      { target: "portfolio", quantity },
    ],
  });
  const cost = send(
    maker,
    "cost-allocations",
    201,
    { ...method(null), payable_id: payable, evidence_asset_id: null },
    { id, status: "basis_missing" },
    0,
  );
  const revise = send(
    maker,
    "cost-allocations/" + id + "/revision",
    200,
    { ...method("1"), evidence_asset_id: proof },
    { id, status: "review_pending" },
    1,
  );
  const approve = (path, v, status, reason_code = "reviewed") =>
    send(
      checker,
      path + "/" + id + "/approval",
      200,
      { decision: "approve", reason_code },
      { id, status },
      v,
    );
  add("3-cost", maker, "待歸集，缺依據 未分攤 12000", [cost], "tab=costs");
  add(
    "3-approved",
    checker,
    "12000.00 TWD · 已核准 歷次方法 1",
    [cost, upload(maker), revise, approve("cost-allocations", 2, "approved", "basis_checked")],
    "tab=costs",
  );
  const budget = { reason_code: "annual", amount: "100.00", evidence_asset_id: proof };
  add(
    "3-cross",
    maker,
    "操作失敗 SPENDING_INPUT_INVALID",
    [
      upload(maker),
      send(
        maker,
        "budgets",
        422,
        { ...budget, period_start: "2026-02-01", period_end: "2026-01-01" },
        { code: "SPENDING_INPUT_INVALID" },
        0,
      ),
    ],
    "tab=budgets",
  );
  const over = [
    upload(maker),
    send(maker, "budgets", 201, budget, { id, status: "review_pending" }, 0),
    approve("budgets", 1, "active"),
  ];
  add("3-budget", checker, "超出核定預算。獨立核准調整前", over, "tab=budgets");
  const make = { payable_ids: [payable], planned_payment_date: "2026-12-31", distinct_from: [] };
  const tab = "tab=batches",
    path = "payment-batches/" + batch;
  add(
    "3-blocked",
    maker,
    "超出核定預算 PAYMENT_OVER_BUDGET",
    [...over, send(maker, "payment-batches", 409, make, { code: "PAYMENT_OVER_BUDGET" }, 0)],
    tab,
    0,
    { submissions: [] },
  );
  function result(status, version, attempts = 0, account = false, bank_line_ref = null) {
    return {
      id: batch,
      status,
      version,
      payment: {
        instruction_key: instruction,
        payable_id: payable,
        attempts,
        account_changed_since_approval: account,
        supplier_version: account ? 2 : 1,
        bank_line_ref,
        status: bank_line_ref
          ? "confirmed"
          : status === "repair_required"
            ? "not_executed"
            : attempts
              ? "unknown"
              : "pending",
      },
    };
  }
  const initial = result("review_pending", 1);
  const create = send(maker, "payment-batches", 201, make, initial, 0);
  const lost = { ...create, lost: true };
  add("3-batch-lost", maker, "結果未知 不可重送", [lost], tab, 1);
  add("3-batch-back", maker, "建立付款批次", [lost, create], tab, 1);
  function detail(name, text, calls, attempts, accountVersions, actor = checker) {
    add("3-" + name, actor, "付款批次 " + batch + " · " + text, calls, tab + "&item=" + batch, attempts, {
      submissions: Array(attempts).fill(instruction),
      ...(accountVersions ? { accountVersions } : {}),
    });
  }
  const decide = (decision, response, status = 200) =>
    send(checker, path + "/approval", status, { decision, reason_code: "reviewed" }, response, 1);
  const account = result("review_pending", 1, 0, true);
  const warning = [{ ...create, result: account }, get(checker, path, account)];
  detail("account", "核准後帳戶已變更", warning, 0, [2]);
  detail(
    "changed",
    "核准後帳戶已變更 建立批次後收款帳戶已變更 PAYMENT_ACCOUNT_CHANGED",
    [...warning, decide("approve", { code: "PAYMENT_ACCOUNT_CHANGED" }, 409)],
    0,
    [2, 3],
  );
  const returned = result("returned", 2);
  detail("returned", "已退回", [create, decide("return", returned), get(checker, path, returned)], 0);
  const prepared = [create, get(maker, path, initial)];
  detail("maker", "等待非製單人", prepared, 0, null, maker);
  const unknown = result("unknown", 3, 1);
  const rail = [...prepared, decide("approve", unknown), get(checker, path, unknown)];
  detail("rail", "出款未知 出款結果未知 不可再次付款", rail, 1);
  for (const resend of [false, true]) {
    const check = result(resend ? "repair_required" : "unknown", 5, 1);
    const seen = [...rail, send(checker, path + "/inquiry", 200, {}, check, 3), get(checker, path, check)];
    detail(resend ? "unexecuted" : "inquiry", resend ? "確認未執行 以原指令重送" : "出款未知", seen, 1);
    const done = result("paid", 7, resend ? 2 : 1, false, resend ? "bank-2" : "bank-77");
    const finish = resend
      ? [
          upload(checker),
          send(
            checker,
            path + "/resubmission",
            200,
            { payable_id: payable, reason_code: "rail_no_action", evidence_asset_id: proof },
            done,
            5,
          ),
        ]
      : [send(checker, path + "/inquiry", 200, {}, done, 5)];
    detail(
      resend ? "resent" : "paid",
      resend ? "已付款（送出 2 次） 銀行 bank-2" : "已付款（送出 1 次） 銀行 bank-77",
      [...seen, ...finish, get(checker, path, done)],
      resend ? 2 : 1,
    );
  }
}

// A valid, deterministic RGB PNG with scanline filters, CRCs and IDAT, never used outside this test.
function sample() {
  function chunk(name, bytes) {
    const data = Buffer.concat([Buffer.from(name), bytes]),
      out = Buffer.alloc(data.length + 8);
    out.writeUInt32BE(bytes.length);
    data.copy(out, 4);
    out.writeUInt32BE(crc32(data), data.length + 4);
    return out;
  }
  const header = Buffer.alloc(13);
  header.writeUInt32BE(1440);
  header.writeUInt32BE(900, 4);
  header[8] = 8;
  header[9] = 2;
  const raw = Buffer.alloc(900 * 4321);
  for (let y = 0; y < 900; y++) raw.fill(y % 256, 4321 * y + 1, 4321 * (y + 1));
  return Buffer.concat([
    Buffer.from("89504e470d0a1a0a", "hex"),
    chunk("IHDR", header),
    chunk("IDAT", deflateSync(raw)),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

function fixture(t) {
  const out = mkdtempSync(join(tmpdir(), "ledger-test-"));
  t.after(() => rmSync(out, { recursive: true, force: true }));
  const context = {
    product_sha: "42933338a2adff7d7d14cc52aeb3ff2252daabf8",
    tool_sha: "b".repeat(40),
    lane: "edge",
    run: "123-1",
  };
  const image = sample(),
    sha256 = createHash("sha256").update(image).digest("hex");
  const rows = observations();
  for (const r of rows) {
    r.sha256 = sha256;
    writeFileSync(join(out, r.id + ".png"), image);
  }
  const design = states(rows);
  const data = {
    context,
    lang: "zh-TW",
    edge: "130.0.1.0",
    ua: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/130.0.1.0",
    rows,
    failures: [],
    states: design,
    batchGaps,
    summary: summary(rows, design),
  };
  // Round-trip to remove shared object identities, as in a downloaded results.json.
  return { out, context, data: JSON.parse(JSON.stringify(data)) };
}

test("complete observations pass integrity and stop at the unproven design states", (t) => {
  const { out, data, context } = fixture(t);
  assert.equal(data.rows.length, 61);
  verifyObservations(out, data, context);
  assert.equal(data.states.length, 45);
  assert.deepEqual(
    data.states.filter((s) => s.status === "not_run").map((s) => s.screen + s.state),
    ["S15.1不採用／撤回／終止", "S15.2他人已修改", "S15.2不採用／撤回／終止", "S15.2政策待核定"],
  );
  assert.deepEqual(data.summary.design, { passed: 41, failed: 0, not_run: 4 });
  assert.equal(data.batchGaps.length, 2);
  assert.throws(() => verify(out, data, context), /required design states missing/);
  assert(states([]).every((s) => s.status !== "passed"));
});

test("seal preserves six reasons, rejects failed observations and keeps strict verification closed", (t) => {
  const { out, data, context } = fixture(t);
  const python = process.platform === "win32" ? "python" : "python3";
  const run = (...args) =>
    spawnSync(python, ["-B", ...args], { cwd: import.meta.dirname, encoding: "utf8" });
  const seal = () => {
    writeFileSync(join(out, "results.json"), JSON.stringify(data));
    return run(
      "-c",
      "import json,sys; from pathlib import Path; from run_ledger import seal; seal(Path(sys.argv[1]),json.loads(sys.argv[2]),0)",
      out,
      JSON.stringify(context),
    );
  };
  const receipt = () => readFileSync(join(out, "receipt.json"));
  writeFileSync(join(out, "checkout.json"), JSON.stringify(context));
  writeFileSync(join(out, "commands.log"), "synthetic");
  const ok = seal();
  assert.equal(ok.status, 0, ok.stderr);
  const record = JSON.parse(receipt());
  const hash = createHash("sha256").update(receipt()).digest("hex");
  assert.ok(ok.stdout.includes(hash));
  assert.equal(record.integrity, "complete");
  assert.equal(record.acceptance, "incomplete");
  assert.equal(record.not_run.length, 6);
  assert(record.not_run.every((gap) => gap.status === "not_run" && gap.reason.trim()));
  const strict = run("run_ledger.py", "verify", out, "edge", context.tool_sha, context.run, hash);
  assert.equal(strict.status, 1);
  assert.match(strict.stderr, /required design states or batch operations missing: 6/);
  data.rows[0].status = "failed";
  const failed = seal();
  assert.equal(failed.status, 1);
  assert.match(failed.stderr, /observation status/);
  assert.equal(JSON.parse(receipt()).integrity, "failed");
});

test("each altered original fails for its own reason before the design gate", (t) => {
  const { out, data, context } = fixture(t);
  function corrupt(reason, mutate) {
    const broken = structuredClone(data);
    mutate(
      broken,
      broken.rows[0],
      broken.rows.find((r) => r.id === "3-returned"),
    );
    assert.throws(() => verifyObservations(out, broken, context), reason);
  }
  corrupt(/PNG digest/, (_, row) => (row.sha256 = "0".repeat(64)));
  corrupt(/scenario failures/, (d) => d.failures.push({ name: "lost" }));
  corrupt(/observation count/, (d) => d.rows.pop());
  corrupt(/observation status/, (_, row) => (row.status = "not_run"));
  corrupt(/Windows Edge UA/, (d) => (d.ua = "X11 Edg/130.0.1.0"));
  corrupt(/Edge version/, (d) => (d.edge = "129.0.0.1"));
  corrupt(/3-returned POST 1 status/, (_, r, row) => (row.calls[1].status = 409));
  corrupt(/design recomputation/, (d) => {
    d.states.forEach((s) => (s.status = "passed"));
    d.summary = summary(d.rows, d.states);
  });
  corrupt(/batch gaps/, (d) => (d.batchGaps = []));
  for (const [key, value] of [
    ["run", "123-2"],
    ["tool_sha", "c".repeat(40)],
    ["product_sha", "d".repeat(40)],
  ])
    corrupt(/run binding/, (d) => (d.context[key] = value));
  corrupt(/1-lost continuity/, (d) => (d.rows.find((r) => r.id === "1-resolved").calls[2].key = "wrong"));
  corrupt(/3-returned visible result/, (_, r, row) => (row.text = "批次狀態 已退回"));
  const first = data.rows[0];
  rmSync(join(out, first.id + ".png"));
  assert.throws(() => verify(out, data, context), /ENOENT/);
});

test("no missing, duplicate, malformed or substituted samples", () => {
  assert.throws(() => inventory([]));
  const rows = observations();
  inventory(rows);
  assert.throws(() => inventory([...rows.slice(1), rows[1]]));
  assert.throws(() => original(".", { id: "missing-image" }), /ENOENT/);
  assert.throws(() => png(Buffer.from("89504e470d0a1a0a", "hex")));
  assert.throws(() => png(Buffer.alloc(128)));
  const bad = sample();
  bad[20] ^= 1;
  assert.throws(() => png(bad));
});

test("false positives from 377ad6cf fail on the exact operation or outcome", () => {
  const rows = observations();
  function reject(id, reason, mutate) {
    const row = structuredClone(rows.find((r) => r.id === id));
    behavior(row);
    const commands = row.calls.filter((c) => c.method === "POST" && c.path.startsWith(base));
    mutate(row, commands.at(-1));
    assert.throws(() => behavior(row), reason, id);
  }
  for (const id of ["3-returned", "3-inquiry", "2-returned", "2-restated", "2-policy"]) {
    reject(id, /POST count/, (r) => (r.calls = r.calls.filter((c) => c.method === "GET")));
    reject(id, /actor/, (r) => delete r.actor);
    reject(id, /actor/, (_, c) => (c.actor = "sales"));
    reject(id, /path/, (_, c) => (c.path = base + "wrong"));
    reject(id, /status/, (_, c) => (c.status = id === "2-policy" ? 403 : 409));
  }
  reject("2-policy", /status/, (_, c) => (c.status = 422));
  reject("2-policy", /result code/, (_, c) => (c.result.code = "other"));
  reject(
    "3-returned",
    /body decision/,
    (_, c) => (c.body = JSON.stringify({ decision: "approve", reason_code: "reviewed" })),
  );
  reject("3-returned", /result status/, (_, c) => (c.result.status = "review_pending"));
  reject("3-returned", /scope/, (r) => (r.scope = "main"));
  reject("3-inquiry", /POST count/, (r) => (r.calls = r.calls.filter((c) => !c.path.endsWith("/inquiry"))));
  reject(
    "2-restated",
    /accounting_date/,
    (_, c) => (c.body = JSON.stringify({ ...JSON.parse(c.body), accounting_date: "2026-01-01" })),
  );
  reject("2-returned", /result state/, (_, c) => (c.result.state = "posted"));
  reject("1-reapplied", /version/, (r) => (r.calls.at(-1).result.version = 2));
  reject("3-compared", /versions/, (r) => (r.calls.at(-1).result.version = 1));
  reject("3-changed", /rail/, (r) => (r.submissions = [instruction]));
  reject("3-resent", /rail/, (r) => (r.submissions[1] = id));
  reject(
    "2-cross",
    /period_start/,
    (_, c) => (c.body = JSON.stringify({ ...JSON.parse(c.body), period_start: "2026-01-01" })),
  );
  for (const n of [1, 2, 3]) {
    reject(n + "-required", /validationMessage/, (r) => (r.validation.validationMessage = ""));
    reject(n + "-required", /name/, (r) => (r.validation.name = "other"));
    reject(n + "-required", /event/, (r) => (r.validation.event = "input"));
  }
  reject("3-denied", /denied paths/, (r) => (r.calls = [post]));
  reject("3-denied", /visible result/, (r) => (r.text = "操作失敗"));
});

// Opt-in smoke test against the same bundle and in-process fixture. Never writes browser evidence.
// jsdom has no layout engine. These DOM helpers cover only the controls the scenarios exercise.
if (process.argv.includes("--dom"))
  test("pinned finance screens and TestClient exercise all observation contracts", async (t) => {
    const { require: req, script } = await bundle();
    const { JSDOM } = req("jsdom");
    const { rpc, close } = bridge();
    t.after(close);
    const rows = [];
    let pending;
    const wait = async () => {
      for (let i = 0; i < 6; i++) {
        await new Promise((r) => setTimeout(r, 12));
        await pending;
      }
    };
    async function run(n, name, test) {
      const world = await rpc({ start: true });
      const people = Object.fromEntries(
        (await rpc({ method: "GET", path: "/internal/platform/dev-identities", headers: {} })).body.items.map(
          (p) => [p.key, p],
        ),
      );
      const calls = [];
      let actor, search, win, drop, hold, release;
      const api = async (path, body, version, who = "finance-checker") => {
        const headers = { "Content-Type": "application/json", Authorization: people[who].authorization };
        if (body)
          Object.assign(headers, { "If-Match": '"' + version + '"', "Idempotency-Key": crypto.randomUUID() });
        const r = await rpc({
          path: path.startsWith("/") ? path : "/api/v1/finance/" + path,
          body: JSON.stringify(body),
          method: body ? "POST" : "GET",
          headers,
        });
        if (r.status >= 400) throw Error(path + " setup " + r.status + " " + r.body.code);
        return body ? r.body : r.body.items;
      };
      const open = async (who, q = "", pause = false) => {
        actor = who;
        search = q;
        win?.close();
        win = new JSDOM("<main></main>", {
          url: "https://synthetic.invalid/admin/",
          runScripts: "outside-only",
          pretendToBeVisual: true,
        }).window;
        Object.assign(win, { Headers, Request, Response, confirm: () => true, TextEncoder, TextDecoder });
        win.Element.prototype.checkVisibility = function () {
          return win.getComputedStyle(this).display !== "none";
        };
        if (!rows.length) {
          const sample = win.document.createElement("div");
          sample.innerHTML =
            "<select><option>已退回</option></select><details><summary>歷史</summary>已退回</details><span hidden>已退回</span>";
          assert.equal(visibleText(sample), "歷史");
        }
        if (pause) hold = new Promise((done) => (release = done));
        win.fetch = async (path, init = {}) => {
          if (hold) await hold;
          let headers = Object.fromEntries(new Headers(init.headers));
          headers.Authorization = people[who].authorization;
          const method = init.method ?? "GET",
            body = init.body;
          const answer = await (pending = rpc({ method, path, body, headers }));
          const lost = !!drop?.(method, path);
          if (lost) drop = null;
          calls.push({
            actor: who,
            method,
            path,
            key: headers["idempotency-key"],
            version: headers["if-match"],
            body,
            status: answer.status,
            lost,
            result: outcome(answer.body),
          });
          if (lost) throw new TypeError("lost");
          return Response.json(answer.body, { status: answer.status, headers: answer.headers });
        };
        win.eval(script);
        const { authorization, ...identity } = people[who];
        win.mount({
          index: n - 1,
          identity,
          path: "/finance/" + ["reconciliation", "close", "expenditure"][n - 1],
          search: q,
        });
        await wait();
      };
      const elem = (find) => ({
        find,
        first: () => elem(() => find().slice(0, 1)),
        count: async () => find().length,
        node: () => {
          const els = find();
          if (els.length !== 1) throw Error("matches " + els.length + " " + find.toString());
          return els[0];
        },
        getByText: (t) =>
          elem(() =>
            [...find()[0].querySelectorAll("*")].filter(
              (x) => x.textContent.includes(t) && ![...x.children].some((c) => c.textContent.includes(t)),
            ),
          ),
        locator: (s) =>
          elem(() =>
            s === "xpath=ancestor::form"
              ? [find()[0].closest("form")]
              : find().flatMap((x) => [...x.querySelectorAll(s)]),
          ),
        last: () => elem(() => find().slice(-1)),
        filter: ({ has, hasText }) =>
          elem(() =>
            find().filter((x) =>
              hasText ? x.textContent.includes(hasText) : has.find().some((y) => x.contains(y)),
            ),
          ),
        textContent: async () => elem(find).node().textContent,
        evaluate: async (f) => f(elem(find).node()),
        getAttribute: async (k) => elem(find).node().getAttribute(k),
        inputValue: async () => elem(find).node().value,
        isDisabled: async () => elem(find).node().matches(":disabled"),
        check: async () => elem(find).node().click(),
        click: async () => {
          elem(find).node().click();
          await wait();
        },
        fill: async (value) => {
          let x = elem(find).node();
          Object.getOwnPropertyDescriptor(Object.getPrototypeOf(x), "value").set.call(x, value);
          x.dispatchEvent(new win.Event(x.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
          await new Promise((r) => setTimeout(r, 2));
        },
        selectOption: async (v) => elem(find).fill(v),
      });
      const page = elem(() => [win.document]);
      page.getByLabel = (t) =>
        elem(() =>
          [...win.document.querySelectorAll("label")]
            .filter((x) => x.textContent === t)
            .map((x) => x.querySelector("input")),
        );
      page.getByRole = (role, { name }) => {
        assert.equal(role, "link");
        return elem(() => [...win.document.querySelectorAll("a")].filter((x) => x.textContent === name));
      };
      const button = (label, scope = page) =>
        elem(() =>
          scope
            .find()
            .flatMap((el) => [...el.querySelectorAll("button")].filter((x) => x.textContent === label)),
        );
      const field = (key, scope = page) => scope.locator('[name="' + key + '"]');
      const fill = async (obj, scope) => {
        for (let [k, v] of Object.entries(obj)) await field(k, scope).fill(v);
      };

      const shot = async (label, effects, focus, extra = {}) => {
        const id = n + "-" + label;
        const text = visibleText(observationTarget(page, id, focus).node());
        if (focus) assert(text.includes(focus), id + " focus");
        const row = {
          id,
          actor,
          search,
          scope: scopeFor(id),
          text,
          effects,
          calls: structuredClone(calls),
          ...extra,
          status: "passed",
        };
        behavior(row);
        rows.push(row);
      };
      try {
        await test({
          page,
          world,
          api,
          button,
          field,
          fill,
          shot,
          open,
          calls,
          wait,
          click: async (l, s) => button(l, s).click(),
          drop: (f) => (drop = f),
          resume: async () => {
            release();
            hold = undefined;
            await wait();
          },
          makerId: people["finance-operator"].actor_id,
          proof: async () =>
            (
              await api(
                "/internal/platform/world/assets",
                { label: "setup", classification: "internal" },
                0,
                "finance-operator",
              )
            ).asset_id,
        });
      } catch (error) {
        throw new Error(name + ": " + error.message, { cause: error });
      } finally {
        release?.();
        win?.close();
      }
    }
    await scenarios(run, rpc);
    verifyRows(JSON.parse(JSON.stringify(rows)));
    t.diagnostic(rows.length + " DOM observations, no Windows Edge screenshots");
  });
