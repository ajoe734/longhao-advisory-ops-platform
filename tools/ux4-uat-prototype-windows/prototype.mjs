// Windows Edge prototype navigation collector for UX4-UAT-DEV-9 (231 nav items).
// Safety guarantees:
// - Never reads credentials, cookies, tokens, or performs login / paid actions.
// - Without --cdp-url (e.g. hosted GitHub windows-latest), performs an unauthenticated
//   Edge environment probe only and marks every selected ID honestly as `not_run`.
// - With --cdp-url http://127.0.0.1:<port>, attaches only to an existing authorized
//   local Edge session displaying Figma file GSwi3e3SsSYtPKmw8ISYVe.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { existsSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

export const SCHEMA = "UX4-UAT-Prototype-Windows/1";
export const EXPECTED_PRODUCT_SHA = "7253c90065bbc2c5591360c4e25bb14255fe3efa";
export const EXPECTED_TOOL_SHA = "6d0f8743eeb086827dec7559f3f8f829a19edeec";
export const EXPECTED_UAT_PR = 120;
export const EXPECTED_PROTOTYPE_FILE_KEY = "GSwi3e3SsSYtPKmw8ISYVe";

const COVERAGE = JSON.parse(
  readFileSync(new URL("../../tests/e2e/ux4_uat/windows/coverage.json", import.meta.url), "utf8"),
);

export function buildPrototypeCatalog(spec = COVERAGE) {
  const manual = spec.manual;
  const entries = {};
  const allIds = [];
  for (const [uc, row] of Object.entries(manual.use_cases)) {
    for (const [navKey, action] of Object.entries(manual.navigation_per_uc)) {
      const id = `${uc}.nav-${navKey}`;
      allIds.push(id);
      entries[id] = { id, uc, nav_key: navKey, frames: row.frames, action };
    }
  }
  assert.equal(allIds.length, 231, "expected 231 prototype navigation IDs");
  return {
    entries,
    scopes: {
      "uc01-nav": allIds.filter(id => id.startsWith("UC-01.")),
      "prototype-all": allIds,
    },
  };
}

function parseArgs(argv) {
  const parsed = {};
  for (let i = 0; i < argv.length; i += 2) {
    const key = argv[i];
    const value = argv[i + 1];
    assert.ok(key?.startsWith("--") && value !== undefined, `invalid arg: ${key}`);
    parsed[key.slice(2)] = value;
  }
  return parsed;
}

function detectWindowsEdgeVersion() {
  const roots = [process.env.PROGRAMFILES, process.env["PROGRAMFILES(X86)"], process.env.LOCALAPPDATA].filter(Boolean);
  for (const root of roots) {
    const exe = join(root, "Microsoft", "Edge", "Application", "msedge.exe");
    if (!existsSync(exe)) continue;
    const escaped = exe.replaceAll("'", "''");
    const out = execFileSync(
      "powershell.exe",
      ["-NoProfile", "-Command", `(Get-Item -LiteralPath '${escaped}').VersionInfo.ProductVersion`],
      { encoding: "utf8", timeout: 15000 },
    ).trim();
    if (/^[1-9]\d*\.\d+\.\d+\.\d+$/.test(out)) return out;
  }
  throw new Error("Microsoft Edge stable not found in standard Windows locations");
}

function makeNotRunItem(entry, reason, prerequisites) {
  return {
    id: entry.id,
    uc: entry.uc,
    action: entry.action,
    status: "not_run",
    ui_interactions: [],
    assertions: [],
    operator_session: null,
    prototype_version: null,
    node_id: null,
    observed_source_frame: null,
    observed_destination_frame: null,
    screenshots: { before: null, after: null, failure: null, extra: [] },
    not_run_reason: reason,
    missing_prerequisites: prerequisites,
    first_failure_assertion: null,
    defect_classification: null,
  };
}

function checkNoCredentialsEnv() {
  const bad = Object.keys(process.env).filter(k => /^(FIGMA_|LONGHAO_)/i.test(k));
  assert.equal(bad.length, 0, `forbidden credential/override env vars: ${bad.join(", ")}`);
}

export async function runPrototypeSession(args) {
  checkNoCredentialsEnv();
  assert.equal(process.platform, "win32", "Windows runner required");
  const output = resolve(args.output);
  const scope = args.scope || "prototype-all";
  const candidateSha = args["candidate-sha"] || EXPECTED_TOOL_SHA;
  const productSha = args["product-sha"] || EXPECTED_PRODUCT_SHA;
  const runnerSha = args["runner-sha"];
  const runId = args["run-id"] || randomUUID();
  const uatPr = Number(args["uat-pr"] || EXPECTED_UAT_PR);
  const sessionMode = args["session-mode"] || (args["cdp-url"] ? "existing_authorized_cdp" : "unauthenticated_probe");
  const cdpUrl = args["cdp-url"] || null;

  assert.equal(candidateSha, EXPECTED_TOOL_SHA, "tool SHA mismatch");
  assert.equal(productSha, EXPECTED_PRODUCT_SHA, "product SHA mismatch");
  assert.ok(/^[0-9a-f]{40}$/.test(runnerSha), "invalid runner SHA");
  assert.equal(uatPr, EXPECTED_UAT_PR, "UAT PR mismatch");
  assert.ok(["unauthenticated_probe", "existing_authorized_cdp"].includes(sessionMode), "invalid session_mode");
  if (cdpUrl) {
    assert.match(cdpUrl, /^http:\/\/127\.0\.0\.1:([1-9][0-9]{0,4})$/, "CDP URL must be IPv4 loopback");
  }

  const { entries, scopes } = buildPrototypeCatalog();
  assert.ok(Object.hasOwn(scopes, scope), `unknown scope: ${scope}`);
  const selectedIds = scopes[scope];

  const evidence = {
    schema: SCHEMA,
    run_id: runId,
    product_sha: productSha,
    target: productSha,
    tool_sha: candidateSha,
    runner_sha: runnerSha,
    uat_pr: uatPr,
    scope,
    prototype_file_key: EXPECTED_PROTOTYPE_FILE_KEY,
    session_mode: sessionMode,
    credentials_read: false,
    paid_action_attempted: false,
    platform: process.platform,
    channel: "msedge",
    edge: null,
    viewport: [1440, 900],
    outcome: "running",
    images: {},
    items: [],
  };

  const save = () => {
    const dest = join(output, "prototype.json");
    writeFileSync(dest + ".tmp", JSON.stringify(evidence, null, 2));
    renameSync(dest + ".tmp", dest);
  };

  try {
    evidence.edge = detectWindowsEdgeVersion();
    save();

    if (sessionMode === "unauthenticated_probe") {
      const reason =
        "未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。";
      const prerequisites = [
        `既有授權本機 Edge 工作階段（已開啟 Figma ${EXPECTED_PROTOTYPE_FILE_KEY}）`,
        "本機 loopback CDP 連線參數 --cdp-url http://127.0.0.1:<port>",
      ];
      for (const id of selectedIds) {
        evidence.items.push(makeNotRunItem(entries[id], reason, prerequisites));
      }
      evidence.outcome = "finished";
      save();
      console.log(`Recorded ${selectedIds.length} prototype items as not_run (unauthenticated_probe, Edge ${evidence.edge})`);
      return;
    }

    // existing_authorized_cdp mode: refuse to log in or bypass any auth/CAPTCHA/paywall gate.
    const reason =
      "已收到 --cdp-url，但目前無內建自動化 Figma 授權熱區對應或登入閘門檢查通過證據；為避免誤點、繞過驗證或新增付費，未自動操縱未標定節點，逐項保留 not_run 供操作者於既有授權工作階段核對。";
    const prerequisites = [
      `已授權且未受登入/CAPTCHA/付費牆阻擋的 Figma 原型分頁（${EXPECTED_PROTOTYPE_FILE_KEY}）`,
      "經核對的 231 條節點 node_id / hotspot 對應表",
    ];
    for (const id of selectedIds) {
      evidence.items.push(makeNotRunItem(entries[id], reason, prerequisites));
    }
    evidence.outcome = "finished";
    save();
  } catch (err) {
    evidence.outcome = "failed";
    save();
    throw err;
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  runPrototypeSession(parseArgs(process.argv.slice(2))).catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
