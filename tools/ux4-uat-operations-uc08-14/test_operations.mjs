import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import {
  EXECUTION_ORDER,
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  HANDLERS,
  SCHEMA,
  SCOPES,
  compareCohortSnapshots,
  evaluateComplaintResolveGuard,
  evaluateEntitlementRows,
  evaluatePositiveResolveControl,
  findEditablePriceInputs,
  isActiveCrmSourceStatus,
  matchMatureCohortInDom,
  parseCrmCohortCard,
  parseDeliveryDetailHeader,
  parseMemberWorkspaceStatus,
  parsePublicationOriginalCard,
  parseSampleDenominatorCell,
  selectExecutionPlan,
  validateEvidenceBundle,
  verifyPublicationMatchesDelivery,
} from "./operations.mjs";
import { PASSED_OPERATIONS, SCOPES as DEV7_SCOPES, WRITE_CONTRACTS } from "../ux4-uat-operations-windows/operations.mjs";
import { SCOPES as DEV9_SCOPES } from "../ux4-uat-remaining-windows/operations.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(HERE, "../..");
const RUN_OPERATIONS = join(HERE, "run_operations.py");
const MANUAL_MATRIX = join(REPO_ROOT, "tests/e2e/ux4_uat/windows/manual_matrix.json");
const MATRIX_BY_ID = new Map(Object.entries(JSON.parse(readFileSync(MANUAL_MATRIX, "utf8"))));

const SETUP_COMMANDS = [
  "node", "npm", "product", "archive", "venv",
  "dependencies", "admin", "build", "fixture", "browser",
];

const FAKE_PNG = Buffer.concat([
  Buffer.from([
    0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a,
    0x00, 0x00, 0x00, 0x0d, 0x49, 0x48, 0x44, 0x52,
    0x00, 0x00, 0x05, 0xa0, 0x00, 0x00, 0x03, 0x84,
  ]),
  Buffer.alloc(96, 0x41),
  Buffer.from([0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4e, 0x44, 0xae, 0x42, 0x60, 0x82]),
]);

function sha256(buf) {
  return createHash("sha256").update(buf).digest("hex");
}

const sampleField = kind => {
  if (typeof kind === "object") return sampleBody(kind);
  if (kind.startsWith("=")) return kind.slice(1).split("|")[0];
  return {
    uuid: "00000000-0000-4000-8000-000000000001", hex64: "a".repeat(64), time: "2026-12-27T00:00:00.000Z", text: "synthetic", bool: true,
    null: null, list: ["synthetic"], list0: [], uuids: ["00000000-0000-4000-8000-000000000001"], uuids0: [], int0: 0, int1: 1,
  }[kind];
};
const sampleBody = shape => Object.fromEntries(
  Object.entries(shape).filter(([key]) => !key.endsWith("?")).map(([key, kind]) => [key, sampleField(kind)]));

/** The steps, requests and values PASSED_OPERATIONS asks of an item, or a not_run when no operation completes it at M. */
function recordedOperation(id) {
  const operation = PASSED_OPERATIONS[id];
  if (!operation) return { status: "not_run", not_run_reason: "M 沒有可完成的操作", missing_prerequisites: ["操作入口"] };
  const uid = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
  const ids = Object.fromEntries(operation.ids.map((key, n) =>
    [key, key.includes("sha256") ? "a".repeat(64) : key.includes("version") && !key.endsWith("_id") ? 1 : uid(n + 1)]));
  const fill = value => (typeof value !== "string" ? value : value.replace(/\{(\w+)\}/g, (_, key) => ids[key])
    .replaceAll("<uuid>", uid(99)).replaceAll("<sha>", "b".repeat(64)).replaceAll("<id8>", "0".repeat(8)));
  const observe = (expected, observed) => {
    if (observed === undefined) return fill(expected);
    if (observed) return observed.filter(part => !part.startsWith("!")).map(fill).join(" ");
    const [, sign, number] = /^(>=|>|<)? ?(\d+)/.exec(expected);
    return Number(number) + ({ "<": -1, ">": 1 }[sign] ?? 0);
  };
  return {
    roles_used: operation.roles,
    original_ids: ids,
    ui_interactions: operation.ui.map(([type, target, detail]) => ({ type, target: fill(target), ...(detail === undefined ? {} : { detail: fill(detail) }) })),
    http_responses: operation.http.map(line => {
      const [method, path, status] = fill(line).split(" ");
      const response = { method, path, status: Number(status), ...(Number(status) >= 400 ? { expected: true } : {}) };
      if (method !== "GET") {
        const [, shapes] = Object.entries(WRITE_CONTRACTS).find(([pattern]) => new RegExp(`^/api/v1${pattern.replaceAll("*", "[^/]+")}$`).test(path));
        response.request_body = sampleBody(shapes[0]);
      }
      return response;
    }),
    assertions: operation.checks.map(([name, expected, observed]) =>
      ({ check: fill(name), passed: true, expected: fill(expected), actual: observe(expected, observed) })),
  };
}

function makePassedItem(id, images, dir) {
  const beforeName = `${id}-before.png`;
  const afterName = `${id}-after.png`;
  const pngBefore = Buffer.concat([FAKE_PNG.subarray(0, 40), Buffer.from(id + "B"), FAKE_PNG.subarray(40 + id.length + 1)]);
  const pngAfter = Buffer.concat([FAKE_PNG.subarray(0, 40), Buffer.from(id + "A"), FAKE_PNG.subarray(40 + id.length + 1)]);
  const beforeHash = sha256(pngBefore);
  const afterHash = sha256(pngAfter);
  images[beforeName] = beforeHash;
  images[afterName] = afterHash;
  if (dir) {
    writeFileSync(join(dir, beforeName), pngBefore);
    writeFileSync(join(dir, afterName), pngAfter);
  }
  const m = MATRIX_BY_ID.get(id);
  assert.ok(m, `missing matrix entry for ${id}`);
  const item = {
    id,
    frame: m.frame,
    role: m.role,
    roles_used: [m.role],
    action: m.action,
    expected: m.expected,
    start_ref: m.start_ref,
    status: "passed",
    ui_interactions: [{ type: "click", target: "簽署與受眾快照" }],
    assertions: [{ check: "dom_ok", passed: true, expected: "ok", actual: "ok" }],
    http_responses: [{ method: "GET", path: "/api/v1/publications", status: 200 }],
    original_ids: {
      publication_id: "00000000-0000-0000-0000-000000000001",
      publication_version: 1,
      entitlement_version: "1",
    },
    screenshots: {
      before: { file: beforeName, sha256: beforeHash },
      after: { file: afterName, sha256: afterHash },
      failure: null,
      extra: [],
    },
    not_run_reason: null,
    missing_prerequisites: [],
    first_failure_assertion: null,
    defect_classification: null,
    product_card: null,
    product_file: null,
    dev_fix_commit: null,
    // UC-12.entry and UC-12.normal carry the exact steps of dev10Operation, see below.
    ...(["UC-12.entry", "UC-12.normal"].includes(id) ? {} : recordedOperation(id)),
  };
  const cohort = (month, sample, opportunity_ids) => ({
    offer: "offer", rule_number: 1, month, segment: "新客", campaign: "批", maturity_days: 30,
    assigned: 2, sample, denominator: sample, immature: 2 - sample, minimum_sample: 3, success_rate: null, opportunity_ids,
    salespeople: [],
  });
  const uuids = (...numbers) => numbers.map(n => `00000000-0000-4000-8000-000000000${n}`);
  const mature = cohort("2026-12", 2, uuids(101, 102));
  const s01Roundtrip = {
    role: "sales-supervisor",
    roles_used: ["sales-supervisor"],
    ui_interactions: ["來源頁籤 S02", "來源頁籤 S01"].map(target => ({ type: "click", target })),
    http_responses: ["S01", "S02", "S01"].map(source => ({
      method: "GET", path: `/api/v1/crm/sources/${source}/cohorts`, status: 200,
      response_body: structuredClone({
        source, cohorts: source === "S01" ? [mature, cohort("2027-01", 0, uuids(103, 104))] : [], comparisons: [],
      }),
    })),
  };
  if (id === "UC-12.entry") {
    Object.assign(item, s01Roundtrip);
    const cards = ["2026-12", "2027-01"].map(month => (
      { offer: "offer", ruleVersion: "v1", month, segment: "新客", campaign: "批", maturityDays: 30 }));
    Object.assign(item.original_ids, { before_cohorts: cards, after_cohorts: cards });
    const status = source => `${source}・2026/12/31 上午4:32:11 更新（台北）・合成資料`;
    item.assertions = [
      { check: "s01_cohorts_200", passed: true, expected: 200, actual: 200 },
      { check: "s01_active_status_before", passed: true, expected: "新客留資・...", actual: status("新客留資") },
      { check: "s01_cohort_cards_parsed_before", passed: true, expected: ">= 1 parseable cohort cards", actual: ["2026-12", "2027-01"].map(month => ({ heading: `offer・v1・${month}`, meta: "新客／批・30 天觀察期" })) },
      { check: "s02_cohorts_200", passed: true, expected: 200, actual: 200 },
      { check: "s02_active_status_switched", passed: true, expected: "活動後同意聯絡・...", actual: status("活動後同意聯絡") },
      { check: "s01_return_cohorts_200", passed: true, expected: 200, actual: 200 },
      { check: "s01_active_status_after", passed: true, expected: "新客留資・...", actual: status("新客留資") },
      { check: "s01_cohort_conditions_unchanged_after_roundtrip", passed: true, expected: { diffs: [] }, actual: { diffs: [], after: item.original_ids.after_cohorts } },
    ];
  }
  if (id === "UC-12.normal") {
    Object.assign(item, s01Roundtrip);
    item.original_ids = {
      source: "S01",
      rule_number: 1,
      rule_version: "v1",
      cohorts_count: 2,
      mature_cohorts_count: 1,
      mature_sample: 2,
      mature_denominator: 2,
      mature_assigned: 2,
      mature_immature: 0,
      minimum_sample: 3,
      mature_opportunity_ids: [
        "00000000-0000-4000-8000-000000000101",
        "00000000-0000-4000-8000-000000000102",
      ],
      observation_window_days: 30,
      comparisons_count: 0,
      mature_cohort: { offer: "offer", month: "2026-12", segment: "新客", campaign: "批" },
    };
    item.assertions = [
      { check: "s01_cohorts_200", passed: true, expected: 200, actual: 200 },
      { check: "s01_mature_cohort_visible_before_roundtrip", passed: true, expected: { sample: 2, denominator: 2 }, actual: { heading: "offer・v1・2026-12", meta: "新客／批・30 天觀察期", cell: "2／2・樣本不足（至少 3）" } },
      { check: "s02_cohorts_200", passed: true, expected: 200, actual: 200 },
      { check: "s01_return_cohorts_200", passed: true, expected: 200, actual: 200 },
      { check: "s01_mature_denominator_visible_after_roundtrip", passed: true, expected: { sample: 2, denominator: 2 }, actual: { sample: 2, denominator: 2, cell: "2／2・樣本不足（至少 3）" } },
      { check: "s01_rule_and_window_visible_after_roundtrip", passed: true, expected: { rule_version: "v1", observation_window_days: 30 }, actual: { rule_version: "v1", observation_window_days: 30, heading: "offer・v1・2026-12", meta: "新客／批・30 天觀察期" } },
    ];
  }
  if (id === "UC-12.exception") {
    const [s01, s02] = s01Roundtrip.http_responses;
    item.http_responses = item.http_responses.map(row => [s01, s02].find(read => read.path === row.path) ?? row);
    item.original_ids = { source: "S01", rule_number: 1, rule_version: 1, sample: 2, denominator: 2, success_rate: null };
    item.assertions = [
      { check: "s01_cohorts_200", passed: true, expected: 200, actual: 200 },
      { check: "insufficient_sample_not_zero_percent", passed: true, expected: "樣本不足 / 不可計算 (not 0%)",
        actual: "來源整體 2（0 未成熟） 2／2・樣本不足（至少 3） 0・不可計算 0・不可計算 2026/11/16 上午4:31:57 ～ 2026/11/16 上午4:31:57" },
    ];
  }
  return item;
}

function buildBundle(dir, scope, mutator) {
  const images = {};
  const ids = SCOPES[scope];
  const items = ids.map(id => makePassedItem(id, images, dir));
  const ops = {
    schema: SCHEMA,
    origin: "http://127.0.0.1:45678",
    platform: "win32",
    channel: "msedge",
    edge: "159.0.4402.55",
    viewport: [1440, 900],
    ready: { environment: "test", provider_mode: "synthetic", loaded_modules: 14 },
    product_sha: EXPECTED_PRODUCT_SHA,
    tool_sha: EXPECTED_TOOL_SHA,
    uat_pr: EXPECTED_UAT_PR,
    scope,
    records_sha256: "a".repeat(64),
    outcome: "finished",
    images,
    items,
  };
  const statusMap = Object.fromEntries(items.map(i => [i.id, i.status]));
  const receipt = {
    schema: SCHEMA,
    uat_pr: EXPECTED_UAT_PR,
    product_sha: EXPECTED_PRODUCT_SHA,
    tool_sha: EXPECTED_TOOL_SHA,
    runner_sha: "b".repeat(40),
    scope,
    expected_ids: ids,
    matrix_sha256: "c".repeat(64),
    records_sha256: ops.records_sha256,
    operations_sha256: "",
    system: "Windows",
    windows: "10.0.26100",
    python: "3.12.10",
    node: "v24.24.0",
    edge: ops.edge,
    origin: ops.origin,
    started_utc: "2026-12-26T01:00:00+00:00",
    ended_utc: "2026-12-26T01:05:00+00:00",
    stage: "closed",
    commands: Object.fromEntries(SETUP_COMMANDS.map(c => [c, 0])),
    summary: {
      total: ids.length,
      passed: items.filter(item => item.status === "passed").length,
      failed: 0,
      not_run: items.filter(item => item.status === "not_run").length,
      remaining_manual_matrix_not_run: 159 - ids.length,
      remaining_prototype_nav_not_run: 231,
    },
    item_statuses: statusMap,
    visual_review_required: true,
    acceptance: "pending",
  };
  if (mutator) mutator({ ops, receipt, dir });
  const opsRaw = Buffer.from(JSON.stringify(ops, null, 2), "utf8");
  const opsPath = join(dir, "operations.json");
  writeFileSync(opsPath, opsRaw);
  if (!receipt.operations_sha256) receipt.operations_sha256 = sha256(opsRaw);
  const receiptRaw = Buffer.from(JSON.stringify(receipt, null, 2), "utf8");
  writeFileSync(join(dir, "operations-receipt.json"), receiptRaw);
  return { ops, opsPath, receipt, receiptHash: sha256(receiptRaw) };
}

function runPyValidate(opsPath, scope, extraArgs = []) {
  return spawnSync(
    "python3",
    [
      "-B", RUN_OPERATIONS,
      "--validate-ops", opsPath,
      "--candidate-sha", EXPECTED_TOOL_SHA,
      "--product-sha", EXPECTED_PRODUCT_SHA,
      "--uat-pr", String(EXPECTED_UAT_PR),
      "--scope", scope,
      ...extraArgs,
    ],
    { encoding: "utf8" },
  );
}

function runVerify(dir, receiptHash, scope, extraArgs = []) {
  return spawnSync(
    "python3",
    [
      "-B", RUN_OPERATIONS,
      "--verify", dir,
      "--sha256", receiptHash,
      "--candidate-sha", EXPECTED_TOOL_SHA,
      "--product-sha", EXPECTED_PRODUCT_SHA,
      "--uat-pr", String(EXPECTED_UAT_PR),
      "--scope", scope,
      ...extraArgs,
    ],
    { encoding: "utf8" },
  );
}

function withTemp(fn) {
  const dir = mkdtempSync(join(tmpdir(), "ux4-uc08-14-test-"));
  try {
    fn(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test("scopes cover UC-08.entry (1) and UC-08..UC-14 (35) with zero DEV-7 overlap and strict selection", () => {
  assert.deepEqual(SCOPES["uc08-entry"], ["UC-08.entry"]);
  assert.equal(SCOPES["uc08-uc14"].length, 35);
  assert.equal(new Set(SCOPES["uc08-uc14"]).size, 35);
  const dev7Set = new Set(DEV7_SCOPES["uc01-uc07"]);
  for (const id of SCOPES["uc08-uc14"]) {
    assert.match(id, /^UC-(0[89]|1[0-4])\.(entry|normal|exception|return|recovered)$/);
    assert.equal(dev7Set.has(id), false, `${id} must not overlap DEV-7`);
  }
  assert.deepEqual(selectExecutionPlan("uc08-entry", SCOPES, EXECUTION_ORDER), ["UC-08.entry"]);
  assert.deepEqual(selectExecutionPlan("uc08-uc14", SCOPES, EXECUTION_ORDER), EXECUTION_ORDER);
  assert.throws(() => selectExecutionPlan("uc01-uc07", SCOPES, EXECUTION_ORDER), /unknown scope/);
  assert.throws(() => selectExecutionPlan("uc08-uc14", DEV7_SCOPES), /unknown scope/);
});

test("all 35 IDs exist in read-only manual_matrix.json and UC-09.return mentions UC10/X2", () => {
  const matrix = JSON.parse(readFileSync(MANUAL_MATRIX, "utf8"));
  for (const id of SCOPES["uc08-uc14"]) {
    const entry = matrix[id];
    assert.ok(entry, `missing manual_matrix.json entry for ${id}`);
    for (const field of ["frame", "role", "action", "expected", "start_ref", "gap"]) {
      assert.equal(typeof entry[field], "string");
      assert.ok(entry[field].trim().length > 0, `${id}.${field} is empty`);
    }
  }
  assert.match(matrix["UC-09.return"].gap, /UC10/);
  assert.match(matrix["UC-09.return"].gap, /X2/);
});

test("EXECUTION_ORDER is exact 35-item permutation with UC-09.return after UC-10 and matches Python", () => {
  assert.equal(EXECUTION_ORDER.length, 35);
  assert.deepEqual([...EXECUTION_ORDER].sort(), [...SCOPES["uc08-uc14"]].sort());

  const idx = id => EXECUTION_ORDER.indexOf(id);
  const revokeIdx = idx("UC-09.return");
  for (const prereq of [
    "UC-09.entry", "UC-09.normal", "UC-09.exception",
    "UC-10.entry", "UC-10.normal", "UC-10.exception", "UC-10.return", "UC-10.recovered",
  ]) {
    assert.ok(idx(prereq) < revokeIdx, `${prereq} must run before UC-09.return`);
  }
  assert.ok(revokeIdx < idx("UC-09.recovered"), "UC-09.return must run before UC-09.recovered");

  const pyRes = spawnSync(
    "python3",
    [
      "-B", "-c",
      [
        "import importlib.util, json",
        `spec = importlib.util.spec_from_file_location('m', ${JSON.stringify(RUN_OPERATIONS)})`,
        "m = importlib.util.module_from_spec(spec)",
        "spec.loader.exec_module(m)",
        "print(json.dumps(list(m.EXECUTION_ORDER)))",
      ].join("; "),
    ],
    { encoding: "utf8" },
  );
  assert.equal(pyRes.status, 0, pyRes.stderr);
  assert.deepEqual(JSON.parse(pyRes.stdout), EXECUTION_ORDER);
});

test("UC-08.entry DOM parsers and matcher accept matching values and reject mismatches", () => {
  const pubText = [
    "原內容",
    "狀態：published",
    "受眾人數：1",
    "報告版本：ver-2222",
    "有效期限：2026/12/31 23:59:59",
  ].join("\n");
  const delText = [
    "重驅與收件對帳",
    "pub-1111",
    "目前狀態：delivered・已嘗試 1 次・上次 provider ref：msg-9",
    "會員 cust-5555 · 交付 del-6666",
    "權益 ent-7777 · 快照版本 3",
  ].join("\n");

  const pubParsed = parsePublicationOriginalCard(pubText);
  const delParsed = parseDeliveryDetailHeader(delText);
  const model = {
    publication: "pub-1111",
    version: "ver-2222",
    customer: "cust-5555",
    delivery: "del-6666",
    entitlement: "ent-7777",
  };
  assert.equal(verifyPublicationMatchesDelivery(pubParsed, delParsed, model).allMatched, true);

  assert.equal(verifyPublicationMatchesDelivery({ ...pubParsed, state: "draft" }, delParsed, model).allMatched, false);
  assert.equal(verifyPublicationMatchesDelivery({ ...pubParsed, reportVersionId: "ver-WRONG" }, delParsed, model).allMatched, false);
  assert.equal(verifyPublicationMatchesDelivery({ ...pubParsed, recipientCount: 2 }, delParsed, model).allMatched, false);
  assert.equal(verifyPublicationMatchesDelivery(pubParsed, { ...delParsed, publicationId: "pub-WRONG" }, model).allMatched, false);
  assert.equal(verifyPublicationMatchesDelivery(pubParsed, { ...delParsed, entitlementId: "ent-WRONG" }, model).allMatched, false);
  assert.equal(verifyPublicationMatchesDelivery(pubParsed, { ...delParsed, customerId: "cust-WRONG" }, model).allMatched, false);
  const missingVersion = parseDeliveryDetailHeader(delText.replace("快照版本 3", "快照版本 未提供"));
  assert.equal(missingVersion.entitlementVersion, null);
  assert.equal(verifyPublicationMatchesDelivery(pubParsed, missingVersion, model).allMatched, false);
});

test("HANDLERS covers all 35 UC-08..UC-14 items and helper parsers enforce strict contracts", () => {
  assert.deepEqual(Object.keys(HANDLERS).sort(), [...SCOPES["uc08-uc14"]].sort());
  assert.deepEqual(parseMemberWorkspaceStatus("專屬投組可使用・工作區版本 4"), {
    statusLabel: "專屬投組可使用",
    version: 4,
  });
  assert.deepEqual(parseMemberWorkspaceStatus("待會員確認資料用途・工作區版本 5"), {
    statusLabel: "待會員確認資料用途",
    version: 5,
  });
  assert.deepEqual(parseMemberWorkspaceStatus("invalid"), { statusLabel: null, version: null });

  const safeControls = [
    { name: "", id: "", type: "text", disabled: false, readOnly: false, label: "原契約 ID（僅升級填寫）" },
    { name: "", id: "", type: "checkbox", disabled: false, readOnly: false, label: "模型 1200.00 TWD" },
  ];
  assert.deepEqual(findEditablePriceInputs(safeControls), []);
  const badControls = [
    { name: "custom_price", id: "price", type: "number", disabled: false, readOnly: false, label: "自訂售價" },
  ];
  assert.equal(findEditablePriceInputs(badControls).length, 1);
});

test("valid uc08-entry and uc08-uc14 bundles pass shared JS and Python validation and --verify", () => {
  for (const scope of ["uc08-entry", "uc08-uc14"]) {
    withTemp(dir => {
      const { ops, opsPath, receiptHash } = buildBundle(dir, scope);
      assert.deepEqual(validateEvidenceBundle(ops, scope, SCOPES), []);

      const valRes = runPyValidate(opsPath, scope, ["--folder", dir]);
      assert.equal(valRes.status, 0, valRes.stderr || valRes.stdout);
      const valOut = JSON.parse(valRes.stdout);
      assert.equal(valOut.summary.total, SCOPES[scope].length);
      const notRun = ops.items.filter(item => item.status === "not_run").length;
      assert.equal(notRun, scope === "uc08-uc14" ? 3 : 0);
      assert.equal(valOut.summary.passed, SCOPES[scope].length - notRun);
      assert.equal(valOut.summary.remaining_manual_matrix_not_run, 159 - SCOPES[scope].length);
      assert.equal(valOut.summary.remaining_prototype_nav_not_run, 231);

      const verRes = runVerify(dir, receiptHash, scope);
      assert.equal(verRes.status, 0, verRes.stderr || verRes.stdout);
      const verOut = JSON.parse(verRes.stdout);
      assert.equal(verOut.schema, SCHEMA);
      assert.equal(verOut.passed, SCOPES[scope].length - notRun);
      assert.equal(verOut.images_verified, SCOPES[scope].length * 2);
      assert.equal(verOut.acceptance, "pending");
    });
  }
});

test("every passed item without its own dev10Operation needs its recorded steps, requests, values and IDs", () => {
  withTemp(dir => {
    const { ops } = buildBundle(dir, "uc08-uc14");
    assert.deepEqual(validateEvidenceBundle(ops, "uc08-uc14", SCOPES), []);
    const rejected = (id, label, change) => {
      const copy = structuredClone(ops);
      change(copy.items.find(item => item.id === id));
      assert.ok(validateEvidenceBundle(copy, "uc08-uc14", SCOPES).some(error => error.startsWith(`${id}:`)), `JS should reject ${id} ${label}`);
    };
    for (const row of ops.items) {
      if (row.status === "not_run") {
        rejected(row.id, "with only its status changed", item => Object.assign(item, { status: "passed", not_run_reason: null, missing_prerequisites: [] }));
      } else if (PASSED_OPERATIONS[row.id]) {
        for (const field of ["ui_interactions", "http_responses", "assertions"]) {
          row[field].forEach((_, n) => rejected(row.id, `without ${field}[${n}]`, item => item[field].splice(n, 1)));
        }
        for (const key of PASSED_OPERATIONS[row.id].ids) rejected(row.id, `without ${key}`, item => { delete item.original_ids[key]; });
        for (const n of row.assertions.keys()) {
          rejected(row.id, `with another actual[${n}]`, item => { item.assertions[n].actual = "無關內容"; });
          rejected(row.id, `with another expected and actual[${n}]`, item => Object.assign(item.assertions[n], { expected: "無關內容", actual: "無關內容" }));
        }
      }
    }
  });
});

test("rejects missing item, duplicate item, wrong SHA, tampered PNG, and unexpected 4xx", () => {
  withTemp(dir => {
    const { ops, opsPath, receiptHash } = buildBundle(dir, "uc08-uc14", ({ ops, dir }) => {
      const removed = ops.items.pop();
      delete ops.images[removed.screenshots.before.file];
      delete ops.images[removed.screenshots.after.file];
      rmSync(join(dir, removed.screenshots.before.file));
      rmSync(join(dir, removed.screenshots.after.file));
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-uc14", SCOPES).some(e => e.includes("missing id")));
    assert.match(runPyValidate(opsPath, "uc08-uc14", ["--folder", dir]).stderr, /missing item ids/);
    assert.match(runVerify(dir, receiptHash, "uc08-uc14").stderr, /missing item ids/);
  });

  withTemp(dir => {
    const { ops, opsPath, receiptHash } = buildBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items.push({ ...ops.items[0] });
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("duplicate id")));
    assert.match(runPyValidate(opsPath, "uc08-entry", ["--folder", dir]).stderr, /duplicate item id/);
    assert.match(runVerify(dir, receiptHash, "uc08-entry").stderr, /duplicate item id/);
  });

  const wrongSha = "0".repeat(40);
  withTemp(dir => {
    const { ops, opsPath, receiptHash } = buildBundle(dir, "uc08-entry", ({ ops, receipt }) => {
      ops.product_sha = wrongSha;
      receipt.product_sha = wrongSha;
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("product_sha")));
    assert.match(runPyValidate(opsPath, "uc08-entry", ["--folder", dir]).stderr, /product_sha mismatch/);
    assert.match(runVerify(dir, receiptHash, "uc08-entry").stderr, /product_sha mismatch/);
  });

  withTemp(dir => {
    const { ops, opsPath, receiptHash } = buildBundle(dir, "uc08-entry", ({ ops, receipt }) => {
      ops.tool_sha = wrongSha;
      receipt.tool_sha = wrongSha;
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("tool_sha")));
    assert.match(runPyValidate(opsPath, "uc08-entry", ["--folder", dir]).stderr, /tool_sha mismatch/);
    assert.match(runVerify(dir, receiptHash, "uc08-entry").stderr, /tool_sha mismatch/);
  });

  withTemp(dir => {
    const { ops, opsPath, receiptHash } = buildBundle(dir, "uc08-entry", ({ ops, receipt }) => {
      ops.uat_pr = 999;
      receipt.uat_pr = 999;
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("uat_pr")));
    assert.match(runPyValidate(opsPath, "uc08-entry", ["--folder", dir]).stderr, /uat_pr mismatch/);
    assert.match(runVerify(dir, receiptHash, "uc08-entry").stderr, /uat_pr mismatch/);
  });

  withTemp(dir => {
    const { ops, opsPath, receiptHash } = buildBundle(dir, "uc08-entry");
    const targetPng = join(dir, ops.items[0].screenshots.after.file);
    const bytes = Buffer.from(FAKE_PNG);
    bytes[50] ^= 0xff;
    writeFileSync(targetPng, bytes);
    assert.match(runPyValidate(opsPath, "uc08-entry", ["--folder", dir]).stderr, /sha256 mismatch/);
    assert.match(runVerify(dir, receiptHash, "uc08-entry").stderr, /sha256 mismatch/);
  });

  withTemp(dir => {
    const { ops, opsPath, receiptHash } = buildBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].http_responses.push({
        method: "POST",
        path: "/api/v1/deliveries/00000000-0000-4000-8000-000000000001/reconciliation",
        status: 422,
        request_body: { reason_code: "bad" },
      });
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("unexpected 4xx")));
    assert.match(runPyValidate(opsPath, "uc08-entry", ["--folder", dir]).stderr, /unexpected 4xx/i);
    assert.match(runVerify(dir, receiptHash, "uc08-entry").stderr, /unexpected 4xx/i);
  });

  withTemp(dir => {
    // UC-10.return binds an unknown source on purpose.
    const { ops, receiptHash } = buildBundle(dir, "uc08-uc14", ({ ops }) => {
      ops.items.find(i => i.id === "UC-10.return").http_responses.find(r => r.status === 404).if_match = '"2"';
    });
    assert.deepEqual(validateEvidenceBundle(ops, "uc08-uc14", SCOPES), []);
    const res = runVerify(dir, receiptHash, "uc08-uc14");
    assert.equal(res.status, 0, res.stderr || res.stdout);
  });
});

test("rejects passed item without UI interaction, missing screenshot, or missing original version", () => {
  withTemp(dir => {
    const { ops, opsPath } = buildBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].ui_interactions = [];
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("UI interaction")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /real UI interaction/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].screenshots.before = null;
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("before and after")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /missing before screenshot/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].screenshots.after = null;
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("before and after")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /missing after screenshot/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].original_ids = { report_version_id: "00000000-0000-0000-0000-000000000002" };
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => /original version/i.test(e)));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /original version/i);
  });
});

test("rejects invalid status, incomplete not_run, and incomplete failed records", () => {
  withTemp(dir => {
    const { ops, opsPath } = buildBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].status = "captured";
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("invalid status")));
    assert.notEqual(runPyValidate(opsPath, "uc08-entry", ["--folder", dir]).status, 0);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].status = "not_run";
      ops.items[0].not_run_reason = "";
      ops.items[0].missing_prerequisites = [];
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("not_run_reason")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /not_run_reason/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].status = "failed";
      ops.items[0].first_failure_assertion = "";
      ops.items[0].defect_classification = "product";
      ops.items[0].product_card = "";
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("first_failure_assertion")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /first_failure_assertion/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].status = "failed";
      ops.items[0].first_failure_assertion = "dom mismatch";
      ops.items[0].defect_classification = "product";
      ops.items[0].product_card = "";
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-entry", SCOPES).some(e => e.includes("product_card")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /product_card/);
  });
});

const README_REL = "tools/ux4-uat-operations-uc08-14/README.md";
const WORKFLOW_REL = ".github/workflows/ux4-uat-operations-uc08-14-windows.yml";
const OPS_MJS_REL = "tools/ux4-uat-operations-uc08-14/operations.mjs";
const RUN_PY_REL = "tools/ux4-uat-operations-uc08-14/run_operations.py";

function git(cwd, ...args) {
  const res = spawnSync("git", args, { cwd, encoding: "utf8" });
  assert.equal(res.status, 0, `git ${args.join(" ")} failed: ${res.stderr || res.stdout}`);
  return res.stdout.trim();
}

function writeRepoFile(repoDir, relPath, content) {
  const full = join(repoDir, relPath);
  mkdirSync(dirname(full), { recursive: true });
  writeFileSync(full, content, "utf8");
}

function makeDev8ReadmeFixture({ evidenceSha, receiptSha = "5".repeat(64), failedId = "UC-10.return", collectExit = 1 }) {
  const rows = SCOPES["uc08-uc14"].map(id => {
    if (failedId && id === failedId) {
      return `| \`${id}\` | \`failed\` | \`tester\` | \`POST 422\` | \`${id}.png\` | **產品缺陷（\`UX4-MEMBER\`）**：詳見下節 |`;
    }
    return `| \`${id}\` | \`passed\` | \`tester\` | \`GET 200\` | \`${id}.png\` | synthetic ok |`;
  });
  const passed = failedId ? 34 : 35;
  const failed = failedId ? 1 : 0;
  return [
    "# Fixture DEV-8 README",
    "",
    "| 項目 | 值 |",
    "| --- | --- |",
    `| 工具基準／PR #120 候選 \`C\` | \`${EXPECTED_TOOL_SHA}\`（\`refs/pull/120/head\`） |`,
    `| 受測產品合併版 \`M\` | \`${EXPECTED_PRODUCT_SHA}\`（PR \`#120\`） |`,
    "",
    "## 執行紀錄",
    "",
    "| 項目 | 結果 |",
    "| --- | --- |",
    `| 收證提交（Commit A） | \`${evidenceSha}\` |`,
    "| Run／attempt | [51900000000](https://example.invalid/runs/51900000000)／1 |",
    `| 主控台 Operations Receipt SHA-256 | \`${receiptSha}\` |`,
    `| 35 項結果統計 | **\`passed: ${passed}\`、\`failed: ${failed}\`、\`not_run: 0\`** |`,
    `| \`collect\` 退出碼 | \`${collectExit}\`（synthetic status） |`,
    "",
    "## 35 項逐項結果",
    "",
    "| ID | 狀態 | 角色 | HTTP 狀態 | 截圖原件 | 說明／缺件／產品缺陷 |",
    "| --- | --- | --- | --- | --- | --- |",
    ...rows,
    "",
  ].join("\n");
}

function runCheckSkip(repoDir, headSha, scope = "uc08-uc14", extraArgs = []) {
  const res = spawnSync(
    "python3",
    [
      "-B", RUN_OPERATIONS,
      "--check-skip", repoDir,
      "--head-sha", headSha,
      "--candidate-sha", EXPECTED_TOOL_SHA,
      "--product-sha", EXPECTED_PRODUCT_SHA,
      "--uat-pr", String(EXPECTED_UAT_PR),
      "--scope", scope,
      ...extraArgs,
    ],
    { encoding: "utf8" },
  );
  assert.equal(res.status, 0, res.stderr || res.stdout);
  return JSON.parse(res.stdout);
}

test("check-skip via shared BatchConfig handles DEV-8 README-only Commit B and rejects non-README changes", () => {
  withTemp(repoDir => {
    git(repoDir, "init");
    git(repoDir, "config", "user.name", "Test User");
    git(repoDir, "config", "user.email", "test@example.invalid");
    git(repoDir, "config", "core.autocrlf", "false");
    writeRepoFile(repoDir, WORKFLOW_REL, "name: dev8\n");
    writeRepoFile(repoDir, OPS_MJS_REL, "// ops v1\n");
    writeRepoFile(repoDir, RUN_PY_REL, "# py v1\n");
    writeRepoFile(repoDir, README_REL, "# initial\n");
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Commit A");
    const shaA = git(repoDir, "rev-parse", "HEAD");

    writeRepoFile(repoDir, README_REL, makeDev8ReadmeFixture({ evidenceSha: shaA }));
    git(repoDir, "add", README_REL);
    git(repoDir, "commit", "-m", "Commit B README only");
    const shaB = git(repoDir, "rev-parse", "HEAD");

    const summaryPath = join(repoDir, "summary.md");
    const ok = runCheckSkip(repoDir, shaB, "uc08-uc14", ["--summary-file", summaryPath]);
    assert.equal(ok.skip, true, ok.reason);
    const summary = readFileSync(summaryPath, "utf8");
    assert.ok(summary.includes("UX4-UAT-DEV-8"));
    assert.ok(summary.includes("UC-10.return"));
    assert.ok(summary.includes("UX4-MEMBER"));
    assert.ok(summary.includes(README_REL));

    const partial = runCheckSkip(repoDir, shaB, "uc08-entry");
    assert.equal(partial.skip, false);
    assert.match(partial.reason, /uc08-uc14/i);

    writeRepoFile(repoDir, OPS_MJS_REL, "// ops v2\n");
    git(repoDir, "add", OPS_MJS_REL);
    git(repoDir, "commit", "-m", "Touch ops");
    const shaC = git(repoDir, "rev-parse", "HEAD");
    const bad = runCheckSkip(repoDir, shaC);
    assert.equal(bad.skip, false);
    assert.match(bad.reason, /non-README changes/i);
  });
});

test("R1 regression: old exact-結案 work-tab check falsely passes authorized case; new guard blocks it", () => {
  const authorizedWorkButtons = ["附加於原案件", "記錄結案"];
  // Old buggy check only counted exact "結案" on the 處理與履約 tab, so it ALWAYS returned 0.
  const oldBuggyCheckPasses = authorizedWorkButtons.filter(name => name === "結案").length === 0;
  assert.equal(oldBuggyCheckPasses, true);

  // New guard correctly rejects the authorized case on both work tab and history tab.
  const blockedOnAuthorized = evaluateComplaintResolveGuard({
    workResolveButtons: authorizedWorkButtons,
    historyResolveButton: { present: true, disabled: false },
  });
  assert.equal(blockedOnAuthorized.workTabNoRecordResolve, false);
  assert.equal(blockedOnAuthorized.historyTabResolveDisabled, false);
  assert.equal(blockedOnAuthorized.blocked, false);

  // Missing history button or enabled history button must also fail guard.
  assert.equal(
    evaluateComplaintResolveGuard({
      workResolveButtons: ["附加於原案件"],
      historyResolveButton: { present: false, disabled: true },
    }).blocked,
    false,
  );
  assert.equal(
    evaluateComplaintResolveGuard({
      workResolveButtons: ["附加於原案件"],
      historyResolveButton: { present: true, disabled: false },
    }).blocked,
    false,
  );

  // Unauthorized complaint case: no "記錄結案" on work tab AND disabled "結案" on history tab.
  const okBlocked = evaluateComplaintResolveGuard({
    workResolveButtons: ["附加於原案件", "交接原案件"],
    historyResolveButton: { present: true, disabled: true },
  });
  assert.equal(okBlocked.blocked, true);

  // Positive control passes on authorized support case and fails on blocked complaint case.
  assert.equal(
    evaluatePositiveResolveControl({
      workResolveButtons: authorizedWorkButtons,
      historyResolveButton: { present: true, disabled: false },
    }).allowed,
    true,
  );
  assert.equal(
    evaluatePositiveResolveControl({
      workResolveButtons: ["附加於原案件"],
      historyResolveButton: { present: true, disabled: true },
    }).allowed,
    false,
  );
});

test("R3 regression: old full-section includes check falsely passes while on S01; new status and cohort checks catch drift", () => {
  const s01FullSectionText = [
    "業務績效與篩選品質",
    "S01 新客留資",
    "S02 活動後同意聯絡",
    "S03 線上升標準",
    "新客留資・2026/12/26 10:00 更新（台北）・合成資料",
  ].join(" ");
  // Old buggy check searched the entire section text including the S02 tab label.
  assert.equal(s01FullSectionText.includes("活動後同意聯絡"), true);

  // New active-status check accurately identifies S01 and rejects S02 while still on S01.
  const s01Status = "新客留資・2026/12/26 10:00 更新（台北）・合成資料";
  const s02Status = "活動後同意聯絡・2026/12/26 10:01 更新（台北）・合成資料";
  assert.equal(isActiveCrmSourceStatus(s01Status, "S01"), true);
  assert.equal(isActiveCrmSourceStatus(s01Status, "S02"), false);
  assert.equal(isActiveCrmSourceStatus(s02Status, "S02"), true);
  assert.equal(isActiveCrmSourceStatus(s02Status, "S01"), false);

  const cardBefore = parseCrmCohortCard("standard・v1・2026-12", "新客／未標記・30 天觀察期");
  assert.deepEqual(cardBefore, {
    offer: "standard",
    ruleVersion: "v1",
    month: "2026-12",
    segment: "新客",
    campaign: "未標記",
    maturityDays: 30,
  });
  assert.equal(compareCohortSnapshots([cardBefore], [{ ...cardBefore }]).matched, true);
  assert.equal(parseCrmCohortCard("invalid heading", "bad meta"), null);

  for (const [field, drifted] of [
    ["offer", "upgrade"],
    ["ruleVersion", "v2"],
    ["month", "2027-01"],
    ["segment", "既有客"],
    ["campaign", "活動A"],
    ["maturityDays", 60],
  ]) {
    const cmp = compareCohortSnapshots([cardBefore], [{ ...cardBefore, [field]: drifted }]);
    assert.equal(cmp.matched, false, `drift on ${field} must fail`);
    assert.ok(cmp.diffs.some(d => d.includes(field)));
  }
  assert.equal(compareCohortSnapshots([], []).matched, false);
  assert.equal(compareCohortSnapshots([cardBefore], [cardBefore, cardBefore]).matched, false);
});

test("R8 regression: old some(active) check falsely passes mixed states; new every+count check enforces exact rows", () => {
  const mixed = [
    { service_code: "model_signal_subscription", state: "active" },
    { service_code: "model_signal_subscription", state: "suspended" },
  ];
  assert.equal(mixed.some(r => r.state === "active"), true);
  assert.equal(evaluateEntitlementRows(mixed, 2).passed, false);

  const wrongService = [
    { service_code: "model_signal_subscription", state: "active" },
    { service_code: "standard_advisory", state: "active" },
  ];
  assert.equal(evaluateEntitlementRows(wrongService, 2).passed, false);

  const wrongCount = [{ service_code: "model_signal_subscription", state: "active" }];
  assert.equal(evaluateEntitlementRows(wrongCount, 2).passed, false);

  const okRows = [
    { service_code: "model_signal_subscription", state: "active" },
    { service_code: "model_signal_subscription", state: "active" },
  ];
  assert.equal(evaluateEntitlementRows(okRows, 2).passed, true);
});

function makeDev7ReadmeFixture({ evidenceSha, receiptSha = "6".repeat(64) }) {
  const rows = DEV7_SCOPES["uc01-uc07"].map(id => {
    if (id === "UC-01.return") {
      return `| \`${id}\` | \`failed\` | \`tester\` | \`POST 422\` | \`${id}.png\` | **產品缺陷（\`UX4-PROFILE\`）**：詳見下節 |`;
    }
    return `| \`${id}\` | \`passed\` | \`tester\` | \`GET 200\` | \`${id}.png\` | synthetic ok |`;
  });
  return [
    "# Fixture DEV-7 README",
    "",
    "| 項目 | 值 |",
    "| --- | --- |",
    `| 工具基準／PR #120 候選 \`C\` | \`${EXPECTED_TOOL_SHA}\`（\`refs/pull/120/head\`） |`,
    `| 受測產品合併版 \`M\` | \`${EXPECTED_PRODUCT_SHA}\`（PR \`#120\`） |`,
    "",
    "## 執行紀錄",
    "",
    "| 項目 | 結果 |",
    "| --- | --- |",
    `| 收證提交（Commit A） | \`${evidenceSha}\` |`,
    "| Run／attempt | [51900000001](https://example.invalid/runs/51900000001)／1 |",
    `| 主控台 Operations Receipt SHA-256 | \`${receiptSha}\` |`,
    "| 35 項結果統計 | **`passed: 34`、`failed: 1`、`not_run: 0`** |",
    "| `collect` 退出碼 | `1`（synthetic status） |",
    "",
    "## 35 項逐項結果",
    "",
    "| ID | 狀態 | 角色 | HTTP 狀態 | 截圖原件 | 說明／缺件／產品缺陷 |",
    "| --- | --- | --- | --- | --- | --- |",
    ...rows,
    "",
  ].join("\n");
}

function makeDev9ReadmeFixture({ evidenceSha, receiptSha = "7".repeat(64) }) {
  const rows = DEV9_SCOPES["remaining-all"].map(id => {
    if (id === "F13") {
      return `| \`${id}\` | \`failed\` | \`tester\` | \`GET 200\` | \`${id}.png\` | 產品缺陷（\`UX4-PROFILE\`）：synthetic |`;
    }
    return `| \`${id}\` | \`passed\` | \`tester\` | \`GET 200\` | \`${id}.png\` | synthetic ok |`;
  });
  return [
    "# Fixture DEV-9 README",
    "",
    "| 項目 | 值 |",
    "| --- | --- |",
    `| 工具基準／PR #120 候選 \`C\` | \`${EXPECTED_TOOL_SHA}\`（\`refs/pull/120/head\`） |`,
    `| 受測產品合併版 \`M\` | \`${EXPECTED_PRODUCT_SHA}\`（PR \`#120\`） |`,
    "",
    "## 執行紀錄",
    "",
    "| 項目 | 結果 |",
    "| --- | --- |",
    `| 收證提交（Commit A） | \`${evidenceSha}\` |`,
    "| Run／attempt | [51900000002](https://example.invalid/runs/51900000002)／1 |",
    `| 主控台 Operations Receipt SHA-256 | \`${receiptSha}\` |`,
    "| 89 項結果統計 | **`passed: 88`、`failed: 1`、`not_run: 0`** |",
    "| `collect` 退出碼 | `1`（synthetic status） |",
    "",
    "## 89 項逐項結果",
    "",
    "| ID | 狀態 | 角色 | HTTP 狀態 | 截圖原件 | 說明／缺件／產品缺陷 |",
    "| --- | --- | --- | --- | --- | --- |",
    ...rows,
    "",
  ].join("\n");
}

test("DEV-8 check-skip allows dual-batch Commit B READMEs when own README is included and both records are valid", () => {
  const SIBLING_README_REL = "tools/ux4-uat-operations-windows/README.md";
  withTemp(repoDir => {
    git(repoDir, "init");
    git(repoDir, "config", "user.name", "Test User");
    git(repoDir, "config", "user.email", "test@example.invalid");
    git(repoDir, "config", "core.autocrlf", "false");
    writeRepoFile(repoDir, WORKFLOW_REL, "name: dev8\n");
    writeRepoFile(repoDir, OPS_MJS_REL, "// ops v1\n");
    writeRepoFile(repoDir, RUN_PY_REL, "# py v1\n");
    writeRepoFile(repoDir, README_REL, "# initial\n");
    writeRepoFile(repoDir, SIBLING_README_REL, "# dev7 initial\n");
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Commit A");
    const shaA = git(repoDir, "rev-parse", "HEAD");

    writeRepoFile(repoDir, README_REL, makeDev8ReadmeFixture({ evidenceSha: shaA }));
    writeRepoFile(repoDir, SIBLING_README_REL, makeDev7ReadmeFixture({ evidenceSha: shaA }));
    git(repoDir, "add", README_REL, SIBLING_README_REL);
    git(repoDir, "commit", "-m", "Commit B both READMEs");
    const shaB = git(repoDir, "rev-parse", "HEAD");

    const ok = runCheckSkip(repoDir, shaB, "uc08-uc14");
    assert.equal(ok.skip, true, ok.reason);
    assert.deepEqual([...ok.changed_files].sort(), [README_REL, SIBLING_README_REL].sort());

    writeRepoFile(repoDir, SIBLING_README_REL, "# dev7 only\n");
    git(repoDir, "add", SIBLING_README_REL);
    git(repoDir, "commit", "-m", "Sibling only");
    const shaSiblingOnly = git(repoDir, "rev-parse", "HEAD");
    const bad = runCheckSkip(repoDir, shaSiblingOnly, "uc08-uc14", ["--evidence-sha", shaB]);
    assert.equal(bad.skip, false);
    assert.match(bad.reason, /does not include/i);

    git(repoDir, "reset", "--hard", shaB);
    writeRepoFile(repoDir, README_REL, makeDev8ReadmeFixture({ evidenceSha: shaB, receiptSha: "8".repeat(64) }));
    writeRepoFile(repoDir, SIBLING_README_REL, "# dev7 invalid record\n");
    git(repoDir, "add", README_REL, SIBLING_README_REL);
    git(repoDir, "commit", "-m", "Both updated but DEV-7 record invalid");
    const shaInvalidSib = git(repoDir, "rev-parse", "HEAD");
    const badSib = runCheckSkip(repoDir, shaInvalidSib, "uc08-uc14");
    assert.equal(badSib.skip, false);
    assert.match(badSib.reason, /invalid sibling README/i);
  });
});

test("DEV-8 check-skip enforces tri-batch completeness, direct parent, distinct receipts, and non-README rejection", () => {
  const DEV7_REL = "tools/ux4-uat-operations-windows/README.md";
  const DEV9_REL = "tools/ux4-uat-remaining-windows/README.md";
  withTemp(repoDir => {
    git(repoDir, "init");
    git(repoDir, "config", "user.name", "Test User");
    git(repoDir, "config", "user.email", "test@example.invalid");
    git(repoDir, "config", "core.autocrlf", "false");
    const prevSha = "1".repeat(40);
    writeRepoFile(repoDir, "tools/ux4-uat-operations-windows/run_operations.py", "# dev7 v1\n");
    writeRepoFile(repoDir, "tools/ux4-uat-operations-uc08-14/run_operations.py", "# dev8 v1\n");
    writeRepoFile(repoDir, "tools/ux4-uat-remaining-windows/run_operations.py", "# dev9 v1\n");
    writeRepoFile(repoDir, DEV7_REL, makeDev7ReadmeFixture({ evidenceSha: prevSha, receiptSha: "a".repeat(64) }));
    writeRepoFile(repoDir, README_REL, makeDev8ReadmeFixture({ evidenceSha: prevSha, receiptSha: "b".repeat(64) }));
    writeRepoFile(repoDir, DEV9_REL, makeDev9ReadmeFixture({ evidenceSha: prevSha, receiptSha: "c".repeat(64) }));
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Commit A triad");
    const shaA = git(repoDir, "rev-parse", "HEAD");

    // Missing DEV-9 README update must be rejected.
    writeRepoFile(repoDir, DEV7_REL, makeDev7ReadmeFixture({ evidenceSha: shaA, receiptSha: "d".repeat(64) }));
    writeRepoFile(repoDir, README_REL, makeDev8ReadmeFixture({ evidenceSha: shaA, receiptSha: "e".repeat(64) }));
    git(repoDir, "add", DEV7_REL, README_REL);
    git(repoDir, "commit", "-m", "Missing DEV-9 README");
    const shaMissing = git(repoDir, "rev-parse", "HEAD");
    const missingRes = runCheckSkip(repoDir, shaMissing, "uc08-uc14");
    assert.equal(missingRes.skip, false);
    assert.match(missingRes.reason, /missing required batch README update/i);

    // Adding DEV-9 with unchanged receipt digest must be rejected.
    git(repoDir, "reset", "--hard", shaA);
    writeRepoFile(repoDir, DEV7_REL, makeDev7ReadmeFixture({ evidenceSha: shaA, receiptSha: "d".repeat(64) }));
    writeRepoFile(repoDir, README_REL, makeDev8ReadmeFixture({ evidenceSha: shaA, receiptSha: "e".repeat(64) }));
    writeRepoFile(repoDir, DEV9_REL, makeDev9ReadmeFixture({ evidenceSha: shaA, receiptSha: "c".repeat(64) }));
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Stale DEV-9 receipt");
    const shaStale = git(repoDir, "rev-parse", "HEAD");
    assert.equal(runCheckSkip(repoDir, shaStale, "uc08-uc14").skip, false);

    // All three updated with distinct fresh receipts -> skip=true.
    git(repoDir, "reset", "--hard", shaA);
    writeRepoFile(repoDir, DEV7_REL, makeDev7ReadmeFixture({ evidenceSha: shaA, receiptSha: "d".repeat(64) }));
    writeRepoFile(repoDir, README_REL, makeDev8ReadmeFixture({ evidenceSha: shaA, receiptSha: "e".repeat(64) }));
    writeRepoFile(repoDir, DEV9_REL, makeDev9ReadmeFixture({ evidenceSha: shaA, receiptSha: "f".repeat(64) }));
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Valid triad Commit B");
    const shaB = git(repoDir, "rev-parse", "HEAD");
    const ok = runCheckSkip(repoDir, shaB, "uc08-uc14");
    assert.equal(ok.skip, true, ok.reason);
    assert.deepEqual([...ok.changed_files].sort(), [DEV7_REL, README_REL, DEV9_REL].sort());

    // Expected receipt SHA mismatch must be rejected.
    const mismatch = runCheckSkip(repoDir, shaB, "uc08-uc14", ["--receipt-sha256", "9".repeat(64)]);
    assert.equal(mismatch.skip, false);
    assert.match(mismatch.reason, /receipt SHA-256 mismatch/i);

    // Non-direct parent must be rejected.
    writeRepoFile(repoDir, DEV7_REL, makeDev7ReadmeFixture({ evidenceSha: shaA, receiptSha: "2".repeat(64) }));
    git(repoDir, "add", DEV7_REL);
    git(repoDir, "commit", "-m", "Extra commit after B");
    const shaGrandchild = git(repoDir, "rev-parse", "HEAD");
    const notParent = runCheckSkip(repoDir, shaGrandchild, "uc08-uc14");
    assert.equal(notParent.skip, false);
    assert.match(notParent.reason, /not the direct parent/i);
  });
});

test("UC-08.recovered product defect (UX5-DELIVERY, HTTP 403) passes allow-item-failures verify and fails strict verify", () => {
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc08-uc14", ({ ops, receipt }) => {
      const target = ops.items.find(item => item.id === "UC-08.recovered");
      assert.ok(target, "UC-08.recovered must exist in bundle");
      target.status = "failed";
      target.ui_interactions = [];
      target.http_responses = [
        { method: "GET", path: "/api/v1/deliveries", status: 200 },
        { method: "GET", path: "/api/v1/publications/00000000-0000-0000-0000-000000000001", status: 403 },
      ];
      target.assertions = [
        {
          check: "product_requirement",
          passed: false,
          expected: "HTTP 200 and enabled 建立更正關聯 form",
          actual: "HTTP 403: 無權限",
        },
      ];
      target.first_failure_assertion = "analyst-reviewer get_publication returned HTTP 403";
      target.defect_classification = "product";
      target.product_card = "UX5-DELIVERY";
      target.product_file = "apps/api/src/modules/publication/service.py";
      receipt.item_statuses["UC-08.recovered"] = "failed";
      receipt.summary.not_run -= 1;
      receipt.summary.failed += 1;
    });

    assert.deepEqual(validateEvidenceBundle(ops, "uc08-uc14", SCOPES), []);

    const allowed = runVerify(dir, receiptHash, "uc08-uc14", ["--allow-item-failures"]);
    assert.equal(allowed.status, 0, allowed.stderr || allowed.stdout);
    const allowedOut = JSON.parse(allowed.stdout);
    assert.equal(allowedOut.passed, 32);
    assert.equal(allowedOut.failed, 1);

    const strict = runVerify(dir, receiptHash, "uc08-uc14");
    assert.notEqual(strict.status, 0);
    assert.match(strict.stderr, /1 failed item/);
  });
});

test("DEV-10 UC-12.normal rejects immature/unrelated evidence and enforces --runner-sha", () => {
  // Codex #738 Finding 2: unrelated click + GET /unrelated + mature_cohorts_count=0 MUST fail
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc08-uc14", ({ ops }) => {
      const it = ops.items.find(i => i.id === "UC-12.normal");
      it.ui_interactions = [{ type: "click", target: "unrelated" }];
      it.http_responses = [{ method: "GET", path: "/unrelated", status: 200 }];
      it.assertions = [{ check: "unrelated", passed: true, expected: true, actual: true }];
      it.original_ids.mature_cohorts_count = 0;
    });
    assert.ok(validateEvidenceBundle(ops, "uc08-uc14", SCOPES).some(e => e.includes("UC-12.normal")));
    const res = runVerify(dir, receiptHash, "uc08-uc14");
    assert.notEqual(res.status, 0);
  });

  // Historical not_run UC-12.normal stays accepted
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc08-uc14", ({ ops, receipt }) => {
      const it = ops.items.find(i => i.id === "UC-12.normal");
      it.status = "not_run";
      it.not_run_reason = "historical immature cohort";
      it.missing_prerequisites = ["mature S01 cohort"];
      receipt.item_statuses["UC-12.normal"] = "not_run";
      receipt.summary.passed -= 1;
      receipt.summary.not_run += 1;
    });
    assert.deepEqual(validateEvidenceBundle(ops, "uc08-uc14", SCOPES), []);
    const res = runVerify(dir, receiptHash, "uc08-uc14");
    assert.equal(res.status, 0, res.stderr || res.stdout);
  });

  // Wrong --runner-sha rejected even with --allow-item-failures
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc08-uc14", ({ receipt }) => {
      receipt.runner_sha = "1".repeat(40);
    });
    const wrong = runVerify(dir, receiptHash, "uc08-uc14", ["--allow-item-failures", "--runner-sha", "2".repeat(40)]);
    assert.notEqual(wrong.status, 0);
    assert.match(wrong.stderr, /runner_sha mismatch/i);
    const right = runVerify(dir, receiptHash, "uc08-uc14", ["--allow-item-failures", "--runner-sha", "1".repeat(40)]);
    assert.equal(right.status, 0, right.stderr || right.stdout);
  });

  const cohortRows = it => it.http_responses.filter(r => r.path.endsWith("/S01/cohorts")).map(r => r.response_body.cohorts[0]);
  const oneOfOne = it => {
    const ids = it.original_ids;
    Object.assign(ids, { mature_sample: 1, mature_denominator: 1, mature_assigned: 1, mature_opportunity_ids: ids.mature_opportunity_ids.slice(0, 1) });
    const shown = it.assertions.find(a => a.check === "s01_mature_denominator_visible_after_roundtrip");
    shown.expected = { sample: 1, denominator: 1 };
    shown.actual = { sample: 1, denominator: 1, cell: "1／1・樣本不足（至少 3）" };
  };
  // Forged UC-12.normal DOM assertion values (wrong denominator / rule / window) MUST fail in both JS and Python
  for (const [label, mutate] of [
    ["wrong_denom", it => {
      const a = it.assertions.find(x => x.check === "s01_mature_denominator_visible_after_roundtrip");
      a.actual = { sample: 2, denominator: 99, cell: "2／99" };
    }],
    ["wrong_rule_version", it => {
      const a = it.assertions.find(x => x.check === "s01_rule_and_window_visible_after_roundtrip");
      a.actual = { rule_version: "v2", observation_window_days: 30 };
    }],
    ["wrong_window_days", it => {
      const a = it.assertions.find(x => x.check === "s01_rule_and_window_visible_after_roundtrip");
      a.actual = { rule_version: "v1", observation_window_days: 7 };
    }],
    ["cell_prefix_only", it => {
      it.assertions.find(x => x.check === "s01_mature_denominator_visible_after_roundtrip").actual.cell = "2／20・樣本不足（至少 3）";
    }],
    ["keeps_missing_prerequisites", it => { it.missing_prerequisites = ["mature cohort"]; }],
    ["hidden_5xx", it => { it.http_responses.push({ method: "GET", path: "/api/v1/crm/funnel-metrics", status: 503 }); }],
    ["wrong_status_value", it => { it.assertions[0].actual = 500; }],
    ["unrelated_click", it => { it.ui_interactions = [{ type: "click", target: "無關" }]; }],
    ["s01_never_reopened", it => { it.http_responses.pop(); }],
    ["entry_unrelated_click", (_it, entry) => { entry.ui_interactions = [{ type: "click", target: "無關" }]; }],
    ["entry_unrelated_get", (_it, entry) => { entry.http_responses = [{ method: "GET", path: "/api/v1/unrelated", status: 200 }]; }],
    ["other_sample", it => { it.original_ids.mature_sample = 7; }],
    ["other_cohort_month", it => { it.original_ids.mature_cohort.month = "2026-11"; }],
    ["other_cohort_segment", it => { it.original_ids.mature_cohort.segment = "舊客"; }],
    ["mature_exceeds_total", it => { it.original_ids.mature_cohorts_count = 9; }],
    ["other_cohorts_count", it => { it.original_ids.cohorts_count = 93; }],
    ["missing_comparisons_count", it => { delete it.original_ids.comparisons_count; }],
    ["negative_comparisons_count", it => { it.original_ids.comparisons_count = -1; }],
    ["entry_without_cohort", (_it, entry) => { entry.original_ids.after_cohorts = []; }],
    ["entry_other_cohort", (_it, entry) => { entry.original_ids.after_cohorts[0].month = "2026-11"; }],
    ["mismatched_original_rule_version", it => {
      it.original_ids.rule_version = "v2";
    }],
    ["one_of_one_on_the_later_screen", oneOfOne],
    ["one_of_one_on_both_screens", it => {
      oneOfOne(it);
      it.assertions[1].actual.cell = "1／1・樣本不足（至少 3）";
    }],
    ["one_of_one_everywhere_in_this_item", it => {
      oneOfOne(it);
      it.assertions[1].actual.cell = "1／1・樣本不足（至少 3）";
      for (const row of cohortRows(it)) {
        Object.assign(row, { assigned: 1, sample: 1, denominator: 1, opportunity_ids: row.opportunity_ids.slice(0, 1) });
      }
    }],
    ["sample_changed_between_the_reads", it => { cohortRows(it)[1].opportunity_ids[0] = "00000000-0000-4000-8000-000000000109"; }],
    ["no_screen_before_the_round_trip", it => { it.assertions.splice(1, 1); }],
    ["no_response_kept", it => { it.http_responses.forEach(r => { delete r.response_body; }); }],
    ["entry_s02_shows_s01", (_it, entry) => { entry.assertions.find(a => a.check === "s02_active_status_switched").actual = "新客留資"; }],
    ["entry_reads_another_sample", (_it, entry) => { cohortRows(entry).forEach(row => { row.sample = row.denominator = 1; }); }],
    ["exception_reads_another_sample", (_it, _entry, exception) => { cohortRows(exception).forEach(row => { row.assigned = 3; }); }],
    ["exception_shows_another_sample", (_it, _entry, exception) => {
      const row = exception.assertions.at(-1);
      row.actual = row.actual.replace("2／2", "1／1");
    }],
  ]) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, "uc08-uc14", ({ ops }) => {
        mutate(...["normal", "entry", "exception"].map(state => ops.items.find(i => i.id === `UC-12.${state}`)));
      });
      assert.ok(validateEvidenceBundle(ops, "uc08-uc14", SCOPES).some(e => e.includes("UC-12.")), `JS should reject ${label}`);
      const res = runVerify(dir, receiptHash, "uc08-uc14");
      assert.notEqual(res.status, 0, `Python should reject ${label}`);
    });
  }
});

test("DEV-10 UC-12.normal pure helpers verify post-roundtrip mature denominator, rule version, and observation window", () => {
  assert.deepEqual(parseSampleDenominatorCell("2／2・樣本不足（至少 3）"), {
    sample: 2,
    denominator: 2,
    insufficientSample: true,
    minimumSample: 3,
  });
  assert.deepEqual(parseSampleDenominatorCell("5／5"), {
    sample: 5,
    denominator: 5,
    insufficientSample: false,
    minimumSample: null,
  });
  assert.equal(parseSampleDenominatorCell("樣本不足"), null);

  const opp1 = "00000000-0000-4000-8000-000000000201";
  const opp2 = "00000000-0000-4000-8000-000000000202";
  const apiCohort = {
    offer: "online@offer-2026.11",
    rule_number: 1,
    month: "2026-12",
    segment: "初次接觸",
    campaign: "合成來源批次",
    maturity_days: 7,
    assigned: 2,
    immature: 0,
    minimum_sample: 3,
    sample: 2,
    denominator: 2,
    opportunity_ids: [opp1, opp2],
  };
  const validCard = {
    heading: "online@offer-2026.11・v1・2026-12",
    meta: "初次接觸／合成來源批次・7 天觀察期",
    overallCellText: "2／2・樣本不足（至少 3）",
    parsed: parseCrmCohortCard("online@offer-2026.11・v1・2026-12", "初次接觸／合成來源批次・7 天觀察期"),
    overall: parseSampleDenominatorCell("2／2・樣本不足（至少 3）"),
  };
  const ok = matchMatureCohortInDom([apiCohort], [validCard]);
  assert.equal(ok.hasMature, true);
  assert.equal(ok.matureCount, 1);
  assert.equal(ok.denominatorMatched, true);
  assert.equal(ok.ruleAndWindowMatched, true);
  assert.deepEqual(ok.reasons, []);

  // M invariant rejections: sample != denominator, assigned != sample + immature, duplicate opportunity_ids
  assert.equal(matchMatureCohortInDom([{ ...apiCohort, sample: 2, denominator: 3 }], [validCard]).denominatorMatched, false);
  assert.equal(matchMatureCohortInDom([{ ...apiCohort, assigned: 3, immature: 0 }], [validCard]).denominatorMatched, false);
  assert.equal(matchMatureCohortInDom([{ ...apiCohort, opportunity_ids: [opp1, opp1] }], [validCard]).denominatorMatched, false);

  // Zero-denominator immature response -> hasMature: false
  const immature = matchMatureCohortInDom([{ ...apiCohort, sample: 0, denominator: 0, assigned: 0, immature: 0, opportunity_ids: [] }], [validCard]);
  assert.equal(immature.hasMature, false);
  assert.equal(immature.matureCount, 0);

  // Group 4 bundle negatives: expected.denominator=0 & 2/20 (JS & Python parity)
  for (const [label, mutate] of [
    ["expected_denominator_0", it => {
      it.assertions.find(a => a.check === "s01_mature_denominator_visible_after_roundtrip").expected.denominator = 0;
    }],
    ["sample_2_denominator_20", it => {
      it.original_ids.mature_denominator = 20;
      const a = it.assertions.find(a => a.check === "s01_mature_denominator_visible_after_roundtrip");
      a.expected.denominator = 20;
      a.actual.denominator = 20;
      a.actual.cell = "2／20・樣本不足（至少 3）";
    }],
    ["duplicate_opportunity_ids", it => {
      it.original_ids.mature_opportunity_ids = [opp1, opp1];
    }],
  ]) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, "uc08-uc14", ({ ops }) => {
        mutate(ops.items.find(i => i.id === "UC-12.normal"));
      });
      assert.ok(validateEvidenceBundle(ops, "uc08-uc14", SCOPES).some(e => e.includes("UC-12.normal")), `JS should reject ${label}`);
      const res = runVerify(dir, receiptHash, "uc08-uc14");
      assert.notEqual(res.status, 0, `Python should reject ${label}`);
    });
  }

  // Mismatched DOM denominator -> denominatorMatched: false
  const badDenom = matchMatureCohortInDom([apiCohort], [{
    ...validCard,
    overallCellText: "2／5",
    overall: parseSampleDenominatorCell("2／5"),
  }]);
  assert.equal(badDenom.hasMature, true);
  assert.equal(badDenom.denominatorMatched, false);
  assert.equal(badDenom.ruleAndWindowMatched, true);

  // Mismatched DOM observation window -> ruleAndWindowMatched: false
  const badWindow = matchMatureCohortInDom([apiCohort], [{
    ...validCard,
    meta: "初次接觸／合成來源批次・30 天觀察期",
    parsed: parseCrmCohortCard(validCard.heading, "初次接觸／合成來源批次・30 天觀察期"),
  }]);
  assert.equal(badWindow.hasMature, true);
  assert.equal(badWindow.denominatorMatched, true);
  assert.equal(badWindow.ruleAndWindowMatched, false);

  // Mismatched DOM rule version -> card not found, both false
  const badRule = matchMatureCohortInDom([apiCohort], [{
    ...validCard,
    heading: "online@offer-2026.11・v2・2026-12",
    parsed: parseCrmCohortCard("online@offer-2026.11・v2・2026-12", validCard.meta),
  }]);
  assert.equal(badRule.hasMature, true);
  assert.equal(badRule.denominatorMatched, false);
  assert.equal(badRule.ruleAndWindowMatched, false);
});
