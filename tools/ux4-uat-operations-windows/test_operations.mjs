import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import {
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  SCHEMA,
  SCOPES,
  normalizeText,
  sanitizeHttpPath,
  validateEvidenceBundle,
} from "./operations.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const RUN_OPERATIONS = join(HERE, "run_operations.py");

const SETUP_COMMANDS = [
  "node", "npm", "product", "archive", "venv",
  "dependencies", "admin", "build", "fixture", "browser",
];

// Minimal valid 1440x900 PNG signature/IHDR/IEND satisfying strict receipt checks.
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
  return {
    id,
    frame: "F13",
    role: "cms-operator",
    roles_used: ["cms-operator"],
    action: "synthetic action",
    expected: "synthetic expected",
    start_ref: "registration.0.customer",
    status: "passed",
    ui_interactions: [{ type: "click", target: "搜尋" }],
    assertions: [{ check: "dom_ok", passed: true, expected: "ok", actual: "ok" }],
    http_responses: [{ method: "GET", path: "/api/v1/customers", status: 200 }],
    original_ids: { customer_id: "00000000-0000-0000-0000-000000000001", version: 1 },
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
  };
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
    started_utc: "2026-12-25T10:00:00+00:00",
    ended_utc: "2026-12-25T10:05:00+00:00",
    stage: "closed",
    commands: Object.fromEntries(SETUP_COMMANDS.map(c => [c, 0])),
    summary: {
      total: ids.length,
      passed: ids.length,
      failed: 0,
      not_run: 0,
      remaining_manual_matrix_not_run: 159 - ids.length,
      remaining_prototype_nav_not_run: 231,
    },
    item_statuses: statusMap,
    visual_review_required: true,
    acceptance: "pending",
  };
  if (mutator) mutator({ ops, receipt, dir });
  const opsRaw = Buffer.from(JSON.stringify(ops, null, 2), "utf8");
  writeFileSync(join(dir, "operations.json"), opsRaw);
  if (!receipt.operations_sha256) receipt.operations_sha256 = sha256(opsRaw);
  const receiptRaw = Buffer.from(JSON.stringify(receipt, null, 2), "utf8");
  writeFileSync(join(dir, "operations-receipt.json"), receiptRaw);
  return { ops, receipt, receiptHash: sha256(receiptRaw) };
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
  const dir = mkdtempSync(join(tmpdir(), "ux4-ops-test-"));
  try {
    fn(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test("scope sizes match UC-01 (5) and UC-01..UC-07 (35)", () => {
  assert.equal(SCOPES.uc01.length, 5);
  assert.equal(SCOPES["uc01-uc07"].length, 35);
  assert.equal(new Set(SCOPES["uc01-uc07"]).size, 35);
  assert.equal(normalizeText("  a \n b\t c  "), "a b c");
  assert.equal(sanitizeHttpPath("http://127.0.0.1:8080/api/v1/test?foo=bar#baz"), "/api/v1/test");
});

test("valid uc01 and uc01-uc07 bundles pass offline verification", () => {
  for (const scope of ["uc01", "uc01-uc07"]) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, scope);
      assert.deepEqual(validateEvidenceBundle(ops, scope), []);
      const res = runVerify(dir, receiptHash, scope);
      assert.equal(res.status, 0, res.stderr || res.stdout);
      const out = JSON.parse(res.stdout);
      assert.equal(out.schema, SCHEMA);
      assert.equal(out.passed, SCOPES[scope].length);
      assert.equal(out.acceptance, "pending");
      assert.equal(out.visual_review_required, true);
    });
  }
});

test("rejects missing item ID", () => {
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops }) => {
      const removed = ops.items.pop();
      delete ops.images[removed.screenshots.before.file];
      delete ops.images[removed.screenshots.after.file];
      rmSync(join(dir, removed.screenshots.before.file));
      rmSync(join(dir, removed.screenshots.after.file));
    });
    assert.ok(validateEvidenceBundle(ops, "uc01-uc07").some(e => e.includes("missing id")));
    const res = runVerify(dir, receiptHash, "uc01-uc07");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /missing item ids/);
  });
});

test("rejects duplicate item ID", () => {
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01", ({ ops }) => {
      ops.items.push({ ...ops.items[0] });
    });
    assert.ok(validateEvidenceBundle(ops, "uc01").some(e => e.includes("duplicate id")));
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /duplicate item id/);
  });
});

test("rejects wrong product SHA and wrong tool SHA", () => {
  const wrongSha = "0".repeat(40);
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      ops.product_sha = wrongSha;
      receipt.product_sha = wrongSha;
    });
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /product_sha mismatch/);
  });
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      ops.tool_sha = wrongSha;
      receipt.tool_sha = wrongSha;
    });
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /tool_sha mismatch/);
  });
});

test("rejects tampered PNG bytes / screenshot digest mismatch", () => {
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01");
    const targetPng = join(dir, ops.items[0].screenshots.after.file);
    const bytes = Buffer.from(FAKE_PNG);
    bytes[50] ^= 0xff;
    writeFileSync(targetPng, bytes);
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /sha256 mismatch/);
  });
});

test("rejects passed item with no UI interactions (API-only / page-open-only)", () => {
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01", ({ ops }) => {
      ops.items[0].ui_interactions = [];
    });
    assert.ok(validateEvidenceBundle(ops, "uc01").some(e => e.includes("UI interaction")));
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /real UI interaction/);
  });
});

test("rejects passed item missing before or after screenshot", () => {
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops }) => {
      ops.items[0].screenshots.after = null;
    });
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /missing after screenshot/);
  });
});

test("rejects not_run item missing reason or prerequisites", () => {
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      ops.items[4].status = "not_run";
      ops.items[4].not_run_reason = "";
      ops.items[4].missing_prerequisites = [];
      receipt.item_statuses[ops.items[4].id] = "not_run";
      receipt.summary.passed -= 1;
      receipt.summary.not_run += 1;
    });
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /not_run_reason/);
  });
});

test("rejects invalid status and impersonated Edge/2 schema or acceptance=passed", () => {
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      ops.items[0].status = "captured";
      receipt.item_statuses[ops.items[0].id] = "captured";
    });
    assert.notEqual(runVerify(dir, receiptHash, "uc01").status, 0);
  });
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ receipt }) => {
      receipt.schema = "UX4-UAT-Edge/2";
    });
    assert.notEqual(runVerify(dir, receiptHash, "uc01").status, 0);
  });
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ receipt }) => {
      receipt.acceptance = "passed";
    });
    assert.notEqual(runVerify(dir, receiptHash, "uc01").status, 0);
  });
});

test("rejects unexpected extra file in sealed evidence folder", () => {
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01");
    writeFileSync(join(dir, "stray.txt"), "unexpected");
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /unexpected or missing files/);
  });
});

test("failed item fails strict verify, passes integrity verify with --allow-item-failures, and requires assertion", () => {
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      const target = ops.items[3];
      target.status = "failed";
      target.first_failure_assertion = "receipt missing from DOM";
      target.defect_classification = "product";
      target.product_card = "UX4-PROFILE";
      receipt.item_statuses[target.id] = "failed";
      receipt.summary.passed -= 1;
      receipt.summary.failed += 1;
      receipt.commands.browser = 1;
    });
    const strict = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(strict.status, 0);
    assert.match(strict.stderr, /1 failed item/);
    const integrity = runVerify(dir, receiptHash, "uc01", ["--allow-item-failures"]);
    assert.equal(integrity.status, 0, integrity.stderr);
    assert.equal(JSON.parse(integrity.stdout).failed, 1);
  });
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ receipt }) => {
      receipt.commands.browser = 1;
    });
    const res = runVerify(dir, receiptHash, "uc01", ["--allow-item-failures"]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /without recording a failed item/);
  });
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      const target = ops.items[3];
      target.status = "failed";
      target.first_failure_assertion = "";
      target.defect_classification = "product";
      target.product_card = "UX4-PROFILE";
      receipt.item_statuses[target.id] = "failed";
      receipt.summary.passed -= 1;
      receipt.summary.failed += 1;
    });
    const res = runVerify(dir, receiptHash, "uc01", ["--allow-item-failures"]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /first_failure_assertion/);
  });
});

test("rejects passed item missing original version in original_ids", () => {
  const invalidCases = [
    { label: "no version key", ids: { customer_id: "00000000-0000-0000-0000-000000000001" } },
    { label: "only *_version_id UUID", ids: { report_version_id: "00000000-0000-0000-0000-000000000002" } },
    { label: "version is 0", ids: { customer_id: "00000000-0000-0000-0000-000000000001", version: 0 } },
    { label: "version is empty string", ids: { customer_id: "00000000-0000-0000-0000-000000000001", version: "" } },
    { label: "version is boolean true", ids: { customer_id: "00000000-0000-0000-0000-000000000001", version: true } },
  ];
  for (const { label, ids } of invalidCases) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, "uc01", ({ ops }) => {
        ops.items[0].original_ids = ids;
      });
      assert.ok(
        validateEvidenceBundle(ops, "uc01").some(e => /original version/i.test(e)),
        `JS validator should reject case: ${label}`,
      );
      const res = runVerify(dir, receiptHash, "uc01");
      assert.notEqual(res.status, 0, `Python verifier should reject case: ${label}`);
      assert.match(res.stderr, /original version/i, `stderr mismatch for case: ${label}`);
    });
  }
});
