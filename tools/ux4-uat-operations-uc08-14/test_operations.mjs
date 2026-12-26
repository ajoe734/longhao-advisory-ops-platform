import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import {
  EXECUTION_ORDER,
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  SCHEMA,
  SCOPES,
  parseDeliveryDetailHeader,
  parsePublicationSnapshotBlock,
  validateUc08To14Bundle,
  verifyPublicationMatchesDelivery,
} from "./operations.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(HERE, "../..");
const RUN_OPERATIONS = join(HERE, "run_operations.py");
const MANUAL_MATRIX = join(REPO_ROOT, "tests/e2e/ux4_uat/windows/manual_matrix.json");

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
    frame: "F11",
    role: "service-agent",
    roles_used: ["service-agent"],
    action: "synthetic action",
    expected: "synthetic expected",
    start_ref: "model.delivery",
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
  };
}

function buildOpsBundle(dir, scope, mutator) {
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
  if (mutator) mutator({ ops, dir });
  const opsPath = join(dir, "operations.json");
  writeFileSync(opsPath, JSON.stringify(ops, null, 2), "utf8");
  return { ops, opsPath };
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

function withTemp(fn) {
  const dir = mkdtempSync(join(tmpdir(), "ux4-uc08-14-test-"));
  try {
    fn(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test("scopes cover UC-08.entry (1) and UC-08..UC-14 (35) with zero DEV-7 overlap", () => {
  assert.deepEqual(SCOPES["uc08-entry"], ["UC-08.entry"]);
  assert.equal(SCOPES["uc08-uc14"].length, 35);
  assert.equal(new Set(SCOPES["uc08-uc14"]).size, 35);
  for (const id of SCOPES["uc08-uc14"]) {
    assert.match(id, /^UC-(0[89]|1[0-4])\.(entry|normal|exception|return|recovered)$/);
  }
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
  const snapHash = "a".repeat(64);
  const pubText = [
    "pub-1111 簽署與受眾快照",
    "報告版本 ver-2222",
    "簽署 sig-3333",
    "快照 aud-4444",
    `audience-rule-v1 · ${snapHash}`,
    "符合 1 人 · 停止 0",
  ].join("\n");
  const delText = [
    "重驅與收件對帳",
    "pub-1111",
    "目前狀態：delivered・已嘗試 1 次・上次 provider ref：msg-9",
    "會員 cust-5555 · 交付 del-6666",
    "權益 ent-7777 · 快照版本 3",
  ].join("\n");

  const pubParsed = parsePublicationSnapshotBlock(pubText);
  const delParsed = parseDeliveryDetailHeader(delText);
  const model = {
    version: "ver-2222",
    signature: "sig-3333",
    audience: "aud-4444",
    snapshot_sha256: snapHash,
    customer: "cust-5555",
    delivery: "del-6666",
    entitlement: "ent-7777",
  };
  assert.equal(verifyPublicationMatchesDelivery(pubParsed, delParsed, model).allMatched, true);

  assert.equal(verifyPublicationMatchesDelivery({ ...pubParsed, signatureId: "sig-WRONG" }, delParsed, model).allMatched, false);
  assert.equal(verifyPublicationMatchesDelivery({ ...pubParsed, snapshotSha256: "b".repeat(64) }, delParsed, model).allMatched, false);
  assert.equal(verifyPublicationMatchesDelivery(pubParsed, { ...delParsed, entitlementId: "ent-WRONG" }, model).allMatched, false);
  assert.equal(verifyPublicationMatchesDelivery(pubParsed, { ...delParsed, customerId: "cust-WRONG" }, model).allMatched, false);
  const missingVersion = parseDeliveryDetailHeader(delText.replace("快照版本 3", "快照版本 未提供"));
  assert.equal(missingVersion.entitlementVersion, null);
  assert.equal(verifyPublicationMatchesDelivery(pubParsed, missingVersion, model).allMatched, false);
});

test("valid uc08-entry and uc08-uc14 bundles pass JS and shared Python validation", () => {
  for (const scope of ["uc08-entry", "uc08-uc14"]) {
    withTemp(dir => {
      const { ops, opsPath } = buildOpsBundle(dir, scope);
      assert.deepEqual(validateUc08To14Bundle(ops, scope), []);
      const res = runPyValidate(opsPath, scope, ["--folder", dir]);
      assert.equal(res.status, 0, res.stderr || res.stdout);
      const out = JSON.parse(res.stdout);
      assert.equal(out.summary.total, SCOPES[scope].length);
      assert.equal(out.summary.passed, SCOPES[scope].length);
      assert.equal(out.summary.remaining_manual_matrix_not_run, 159 - SCOPES[scope].length);
      assert.equal(out.summary.remaining_prototype_nav_not_run, 231);
    });
  }
});

test("rejects missing item, duplicate item, wrong SHA, and tampered PNG bytes", () => {
  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-uc14", ({ ops, dir }) => {
      const removed = ops.items.pop();
      delete ops.images[removed.screenshots.before.file];
      delete ops.images[removed.screenshots.after.file];
      rmSync(join(dir, removed.screenshots.before.file));
      rmSync(join(dir, removed.screenshots.after.file));
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-uc14").some(e => e.includes("missing id")));
    const res = runPyValidate(opsPath, "uc08-uc14", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /missing item ids/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items.push({ ...ops.items[0] });
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => e.includes("duplicate id")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /duplicate item id/);
  });

  const wrongSha = "0".repeat(40);
  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.product_sha = wrongSha;
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => e.includes("product_sha")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /product_sha mismatch/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.tool_sha = wrongSha;
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => e.includes("tool_sha")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /tool_sha mismatch/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.uat_pr = 999;
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => e.includes("uat_pr")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /uat_pr mismatch/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry");
    const targetPng = join(dir, ops.items[0].screenshots.after.file);
    const bytes = Buffer.from(FAKE_PNG);
    bytes[50] ^= 0xff;
    writeFileSync(targetPng, bytes);
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /sha256 mismatch/);
  });
});

test("rejects passed item without UI interaction, missing screenshot, or missing original version", () => {
  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].ui_interactions = [];
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => e.includes("UI interaction")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /real UI interaction/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].screenshots.before = null;
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => e.includes("before and after")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /missing before screenshot/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].screenshots.after = null;
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => e.includes("before and after")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /missing after screenshot/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].original_ids = { report_version_id: "00000000-0000-0000-0000-000000000002" };
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => /original version/i.test(e)));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /original version/i);
  });
});

test("rejects invalid status, incomplete not_run, and incomplete failed records", () => {
  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].status = "captured";
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => e.includes("invalid status")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].status = "not_run";
      ops.items[0].not_run_reason = "";
      ops.items[0].missing_prerequisites = [];
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => e.includes("not_run_reason")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /not_run_reason/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].status = "failed";
      ops.items[0].first_failure_assertion = "";
      ops.items[0].defect_classification = "product";
      ops.items[0].product_card = "";
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => e.includes("first_failure_assertion")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /first_failure_assertion/);
  });

  withTemp(dir => {
    const { ops, opsPath } = buildOpsBundle(dir, "uc08-entry", ({ ops }) => {
      ops.items[0].status = "failed";
      ops.items[0].first_failure_assertion = "dom mismatch";
      ops.items[0].defect_classification = "product";
      ops.items[0].product_card = "";
    });
    assert.ok(validateUc08To14Bundle(ops, "uc08-entry").some(e => e.includes("product_card")));
    const res = runPyValidate(opsPath, "uc08-entry", ["--folder", dir]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /product_card/);
  });
});
