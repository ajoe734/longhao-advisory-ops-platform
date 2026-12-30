// Windows Edge prototype navigation collector for UX4-UAT-DEV-9 (231 nav items).
// Safety guarantees:
// - Never reads credentials, cookies, tokens, or performs login / paid actions.
// - Without --cdp-url (e.g. hosted GitHub windows-latest), performs an unauthenticated
//   Edge environment probe only and marks every selected ID honestly as `not_run`.
// - With --cdp-url http://127.0.0.1:<port>, attaches only to an existing authorized
//   local Edge tab displaying Figma file GSwi3e3SsSYtPKmw8ISYVe and verifies file key,
//   version, auth/CAPTCHA/paywall gates, per-ID source/hotspot/destination frame, and
//   1440x900 PNG screenshots.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { existsSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

export const SCHEMA = "UX4-UAT-Prototype-Windows/1";
export const EXPECTED_PRODUCT_SHA = "7253c90065bbc2c5591360c4e25bb14255fe3efa";
export const EXPECTED_TOOL_SHA = "6d0f8743eeb086827dec7559f3f8f829a19edeec";
export const EXPECTED_UAT_PR = 120;
export const EXPECTED_PROTOTYPE_FILE_KEY = "GSwi3e3SsSYtPKmw8ISYVe";
export const PROTOTYPE_DOC_REF = "0931ca7e4a5a62f2fe278617810eb6d373ec976d:docs/ux-v4/05-prototype-map-and-coverage.md";
export const FIGMA_NODE_ID_RE = /^\d+:\d+$/;

const FIGMA_FILE_URL_RE = new RegExp(
  `^https://www\\.figma\\.com/(?:design|proto|file)/${EXPECTED_PROTOTYPE_FILE_KEY}(?:[/?#]|$)`,
);
const LOOPBACK_CDP_RE = /^http:\/\/127\.0\.0\.1:([1-9][0-9]{0,4})$/;
const LOOPBACK_WS_RE = /^ws:\/\/127\.0\.0\.1:([1-9][0-9]{0,4})\/.+$/;

const COVERAGE = JSON.parse(
  readFileSync(new URL("../../tests/e2e/ux4_uat/windows/coverage.json", import.meta.url), "utf8"),
);

const STATE_LABEL = {
  index: "索引",
  entry: "入口",
  normal: "正常",
  exception: "例外",
  return: "退回",
  recovered: "恢復",
};

export function expectedRolesForNav(ucNum, navKey) {
  const uc = `UC-${String(ucNum).padStart(2, "0")}`;
  const nextUc = ucNum < 21 ? `UC-${String(ucNum + 1).padStart(2, "0")}` : null;
  switch (navKey) {
    case "index":
      return { expected_source_role: "00:索引", expected_dest_role: `${uc}:入口` };
    case "01":
      return { expected_source_role: `${uc}:入口`, expected_dest_role: `${uc}:正常` };
    case "02":
      return { expected_source_role: `${uc}:入口`, expected_dest_role: `${uc}:例外` };
    case "03":
      return { expected_source_role: `${uc}:例外`, expected_dest_role: `${uc}:退回` };
    case "04":
      return { expected_source_role: `${uc}:退回`, expected_dest_role: `${uc}:恢復` };
    case "05":
      return { expected_source_role: `${uc}:正常`, expected_dest_role: `${uc}:入口` };
    case "06":
      return {
        expected_source_role: `${uc}:正常`,
        expected_dest_role: nextUc ? `${nextUc}:入口` : "INDEX_OR_ANY_UC_NOT_UC-21_NORMAL",
      };
    case "07":
      return { expected_source_role: `${uc}:恢復`, expected_dest_role: `${uc}:入口` };
    case "08":
      return {
        expected_source_role: `${uc}:恢復`,
        expected_dest_role: nextUc ? `${nextUc}:入口` : "INDEX_OR_ANY_UC_NOT_UC-21_RECOVERED",
      };
    case "09":
    case "10":
      return {
        expected_source_role: `${uc}:ANY`,
        expected_dest_role: "VALID_FRAME_DIFFERENT_FROM_SOURCE",
      };
    default:
      throw new Error(`unknown navKey: ${navKey}`);
  }
}

const NAV_ORDER = ["index", "01", "02", "03", "04", "05", "06", "07", "08", "09", "10"];

export function buildPrototypeCatalog(spec = COVERAGE) {
  const manual = spec.manual;
  const entries = {};
  const allIds = [];
  for (const [uc, row] of Object.entries(manual.use_cases)) {
    const ucNum = Number(uc.slice(3));
    for (const navKey of NAV_ORDER) {
      const action = manual.navigation_per_uc[navKey];
      const id = `${uc}.nav-${navKey}`;
      allIds.push(id);
      entries[id] = {
        id,
        uc,
        uc_num: ucNum,
        nav_key: navKey,
        frames: row.frames,
        action,
        ...expectedRolesForNav(ucNum, navKey),
      };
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

const VALID_INDEX_FRAME_RE = /^00[\s｜|·\-–—]+索引(?:[\s｜|·\-–—]+[^\s<>][^<>]{0,59})?$/;
const VALID_UC_STATE_FRAME_RE = /^(UC-(?:0[1-9]|1[0-9]|2[01]))[\s｜|·\-–—]+(入口|正常|例外|退回|恢復)(?:[\s｜|·\-–—]+[^\s<>][^<>]{0,59})?$/;

function isIndexFrame(frame) {
  return typeof frame === "string" && VALID_INDEX_FRAME_RE.test(frame.trim());
}

function isUcStateFrame(frame, uc, stateKey) {
  if (typeof frame !== "string") return false;
  const m = VALID_UC_STATE_FRAME_RE.exec(frame.trim());
  return Boolean(m && m[1] === uc && m[2] === STATE_LABEL[stateKey]);
}

function isAnyValidUcFrameFor(frame, uc) {
  if (typeof frame !== "string") return false;
  const m = VALID_UC_STATE_FRAME_RE.exec(frame.trim());
  return Boolean(m && m[1] === uc);
}

function isAnyValidUcFrame(frame) {
  return typeof frame === "string" && VALID_UC_STATE_FRAME_RE.test(frame.trim());
}

function isAnyValidPrototypeFrame(frame) {
  return isIndexFrame(frame) || isAnyValidUcFrame(frame);
}

export function validateGraphTransition(entry, observedSource, observedDest) {
  const errors = [];
  if (typeof observedSource !== "string" || !observedSource.trim()) {
    return { ok: false, errors: ["missing observed_source_frame"] };
  }
  if (typeof observedDest !== "string" || !observedDest.trim()) {
    return { ok: false, errors: ["missing observed_destination_frame"] };
  }
  const src = observedSource.trim();
  const dst = observedDest.trim();
  const { uc, uc_num: ucNum, nav_key: navKey } = entry;
  const nextUc = ucNum < 21 ? `UC-${String(ucNum + 1).padStart(2, "0")}` : null;

  switch (navKey) {
    case "index":
      if (!isIndexFrame(src)) errors.push(`source frame must be 00 索引, got ${src}`);
      if (!isUcStateFrame(dst, uc, "entry")) errors.push(`destination frame must be ${uc} 入口, got ${dst}`);
      break;
    case "01":
      if (!isUcStateFrame(src, uc, "entry")) errors.push(`source frame must be ${uc} 入口, got ${src}`);
      if (!isUcStateFrame(dst, uc, "normal")) errors.push(`destination frame must be ${uc} 正常, got ${dst}`);
      break;
    case "02":
      if (!isUcStateFrame(src, uc, "entry")) errors.push(`source frame must be ${uc} 入口, got ${src}`);
      if (!isUcStateFrame(dst, uc, "exception")) errors.push(`destination frame must be ${uc} 例外, got ${dst}`);
      break;
    case "03":
      if (!isUcStateFrame(src, uc, "exception")) errors.push(`source frame must be ${uc} 例外, got ${src}`);
      if (!isUcStateFrame(dst, uc, "return")) errors.push(`destination frame must be ${uc} 退回, got ${dst}`);
      break;
    case "04":
      if (!isUcStateFrame(src, uc, "return")) errors.push(`source frame must be ${uc} 退回, got ${src}`);
      if (!isUcStateFrame(dst, uc, "recovered")) errors.push(`destination frame must be ${uc} 恢復, got ${dst}`);
      break;
    case "05":
      if (!isUcStateFrame(src, uc, "normal")) errors.push(`source frame must be ${uc} 正常, got ${src}`);
      if (!isUcStateFrame(dst, uc, "entry")) errors.push(`destination frame must be ${uc} 入口, got ${dst}`);
      break;
    case "06":
      if (!isUcStateFrame(src, uc, "normal")) errors.push(`source frame must be ${uc} 正常, got ${src}`);
      if (nextUc) {
        if (!isUcStateFrame(dst, nextUc, "entry")) errors.push(`destination frame must be ${nextUc} 入口, got ${dst}`);
      } else if (!isAnyValidPrototypeFrame(dst) || isUcStateFrame(dst, "UC-21", "normal")) {
        errors.push(`UC-21.nav-06 destination must be valid index/UC frame other than UC-21 正常, got ${dst}`);
      }
      break;
    case "07":
      if (!isUcStateFrame(src, uc, "recovered")) errors.push(`source frame must be ${uc} 恢復, got ${src}`);
      if (!isUcStateFrame(dst, uc, "entry")) errors.push(`destination frame must be ${uc} 入口, got ${dst}`);
      break;
    case "08":
      if (!isUcStateFrame(src, uc, "recovered")) errors.push(`source frame must be ${uc} 恢復, got ${src}`);
      if (nextUc) {
        if (!isUcStateFrame(dst, nextUc, "entry")) errors.push(`destination frame must be ${nextUc} 入口, got ${dst}`);
      } else if (!isAnyValidPrototypeFrame(dst) || isUcStateFrame(dst, "UC-21", "recovered")) {
        errors.push(`UC-21.nav-08 destination must be valid index/UC frame other than UC-21 恢復, got ${dst}`);
      }
      break;
    case "09":
    case "10":
      if (!isAnyValidUcFrameFor(src, uc)) errors.push(`source frame must be valid ${uc} state frame, got ${src}`);
      if (!isAnyValidPrototypeFrame(dst)) errors.push(`destination frame must be valid prototype frame, got ${dst}`);
      if (dst === src) errors.push(`destination frame must differ from source frame (${src})`);
      break;
    default:
      errors.push(`unknown navKey: ${navKey}`);
  }
  return { ok: errors.length === 0, errors };
}

function sha256Hex(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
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
    observed_source_node_id: null,
    observed_destination_frame: null,
    observed_destination_node_id: null,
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

export async function connectCdp(wsUrl, { timeoutMs = 15000 } = {}) {
  const match = LOOPBACK_WS_RE.exec(String(wsUrl));
  assert.ok(match && Number(match[1]) >= 1024 && Number(match[1]) <= 65535, `CDP WebSocket URL must be IPv4 loopback: ${wsUrl}`);
  assert.equal(typeof globalThis.WebSocket, "function", "Node global WebSocket is required");

  const ws = new globalThis.WebSocket(wsUrl);
  let nextId = 1;
  const pending = new Map();

  const onMessage = event => {
    const raw = typeof event.data === "string" ? event.data : String(event.data);
    let msg;
    try {
      msg = JSON.parse(raw);
    } catch {
      return;
    }
    if (msg && typeof msg.id === "number" && pending.has(msg.id)) {
      const { resolve: res, reject: rej, timer } = pending.get(msg.id);
      clearTimeout(timer);
      pending.delete(msg.id);
      if (msg.error) rej(new Error(`CDP error ${msg.error.code ?? ""}: ${msg.error.message ?? JSON.stringify(msg.error)}`));
      else res(msg.result ?? {});
    }
  };

  const failAll = err => {
    for (const [id, entry] of pending) {
      clearTimeout(entry.timer);
      entry.reject(err);
      pending.delete(id);
    }
  };

  ws.addEventListener("message", onMessage);
  ws.addEventListener("error", () => failAll(new Error("CDP WebSocket error")));
  ws.addEventListener("close", () => failAll(new Error("CDP WebSocket closed")));

  await new Promise((res, rej) => {
    const timer = setTimeout(() => rej(new Error("CDP WebSocket open timeout")), timeoutMs);
    ws.addEventListener("open", () => { clearTimeout(timer); res(); }, { once: true });
    ws.addEventListener("error", () => { clearTimeout(timer); rej(new Error("CDP WebSocket open failed")); }, { once: true });
  });

  return {
    send(method, params = {}) {
      const id = nextId++;
      return new Promise((res, rej) => {
        const timer = setTimeout(() => {
          pending.delete(id);
          rej(new Error(`CDP command timeout: ${method}`));
        }, timeoutMs);
        pending.set(id, { resolve: res, reject: rej, timer });
        ws.send(JSON.stringify({ id, method, params }));
      });
    },
    close() {
      failAll(new Error("CDP connection closed by collector"));
      try {
        ws.close();
      } catch {
        // Ignore close race.
      }
    },
  };
}

async function fetchLoopbackJson(url, timeoutMs = 10000) {
  const res = await fetch(url, { redirect: "manual", signal: AbortSignal.timeout(timeoutMs) });
  assert.equal(res.status, 200, `CDP HTTP endpoint returned ${res.status}: ${url}`);
  return res.json();
}

async function evaluateJson(cdp, expression) {
  const res = await cdp.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (res.exceptionDetails) {
    const desc = res.exceptionDetails.exception?.description || res.exceptionDetails.text || "evaluate error";
    throw new Error(`CDP Runtime.evaluate failed: ${desc}`);
  }
  return res.result?.value;
}

const PROBE_PAGE_EXPRESSION = `(() => {
  const href = String(location.href || "");
  const pathname = String(location.pathname || "");
  const title = String(document.title || "");
  const bodyText = String(document.body?.innerText || "").slice(0, 4000);
  const authGate = Boolean(
    /^\\/(?:login|signin|sign-in|signup|auth|sso)(?:\\/|$)/i.test(pathname)
    || document.querySelector('[data-auth-gate="true"], input[type="password"]')
    || /log in to figma|sign in to continue|please log in|登入以檢視|需要登入/i.test(title + "\\n" + bodyText)
  );
  const captchaGate = Boolean(
    document.querySelector('[data-captcha="true"], iframe[src*="captcha" i], iframe[src*="recaptcha" i], iframe[src*="turnstile" i], iframe[src*="hcaptcha" i]')
    || /verify you are human|captcha|進行人機驗證/i.test(bodyText)
  );
  const paywallGate = Boolean(
    document.querySelector('[data-paywall="true"]')
    || /upgrade to pro|paywall|訂閱付費方案以繼續|requires a paid plan/i.test(bodyText)
  );
  const params = (() => {
    try { return new URLSearchParams(location.search || ""); } catch { return null; }
  })();
  const domVersion = (
    document.documentElement?.dataset?.prototypeVersion
    || document.querySelector('meta[name="prototype-version"]')?.getAttribute("content")
    || null
  );
  const urlVersion = params?.get("version-id") || null;
  const version = domVersion || urlVersion || null;
  const currentFrame = (
    document.documentElement?.dataset?.currentFrame
    || document.querySelector('[data-current-frame]')?.getAttribute("data-current-frame")
    || null
  );
  const domNodeId = (
    document.documentElement?.dataset?.currentNodeId
    || document.querySelector('[data-current-node-id]')?.getAttribute("data-current-node-id")
    || null
  );
  const rawUrlNode = params?.get("node-id") || null;
  const urlNodeId = rawUrlNode ? rawUrlNode.replace("-", ":") : null;
  const currentNodeId = domNodeId || urlNodeId || null;
  const observationSource = {
    version: domVersion ? "dom" : (urlVersion ? "url_query" : "missing"),
    frame: currentFrame ? "dom" : "missing",
    node_id: domNodeId ? "dom" : (urlNodeId ? "url_query" : "missing"),
  };
  return { href, title, authGate, captchaGate, paywallGate, version, currentFrame, currentNodeId, observationSource };
})()`;

function buildLocateHotspotExpression(itemId) {
  const keyJson = JSON.stringify(itemId);
  return `(() => {
    const key = ${keyJson};
    const el = document.querySelector('[data-prototype-id=' + JSON.stringify(key) + ']');
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    return {
      label: el.getAttribute("aria-label") || el.textContent?.trim() || key,
      node_id: el.getAttribute("data-node-id") || null,
      source_frame: el.getAttribute("data-source-frame") || document.documentElement?.dataset?.currentFrame || null,
      source_node_id: el.getAttribute("data-source-node-id") || null,
      x: Math.round(rect.left + rect.width / 2),
      y: Math.round(rect.top + rect.height / 2),
      width: rect.width,
      height: rect.height,
    };
  })()`;
}

function isTargetFileUrl(url) {
  return typeof url === "string" && FIGMA_FILE_URL_RE.test(url);
}

function savePngScreenshot(output, filename, base64Data, images) {
  assert.ok(typeof base64Data === "string" && base64Data.length > 0, `empty screenshot payload for ${filename}`);
  const png = Buffer.from(base64Data, "base64");
  assert.ok(png.length > 100, `screenshot too small for ${filename}`);
  writeFileSync(join(output, filename), png, { flag: "wx" });
  const digest = sha256Hex(png);
  images[filename] = digest;
  return { file: filename, sha256: digest };
}

function loadNodeMap(nodeMapPath) {
  if (!nodeMapPath) return null;
  const resolved = resolve(nodeMapPath);
  const raw = readFileSync(resolved, "utf8");
  const parsed = JSON.parse(raw);
  assert.ok(parsed && typeof parsed === "object" && !Array.isArray(parsed), "node map must be a JSON object");
  return parsed;
}

export async function runPrototypeSession(args, runtimeOverrides = {}) {
  checkNoCredentialsEnv();
  const activePlatform = runtimeOverrides.platform ?? process.platform;
  const detectEdge = runtimeOverrides.detectEdgeVersion ?? detectWindowsEdgeVersion;
  assert.equal(activePlatform, "win32", "Windows runner required");

  const output = resolve(args.output);
  const scope = args.scope || "prototype-all";
  const candidateSha = args["candidate-sha"] || EXPECTED_TOOL_SHA;
  const productSha = args["product-sha"] || EXPECTED_PRODUCT_SHA;
  const runnerSha = args["runner-sha"];
  const runId = args["run-id"] || randomUUID();
  const uatPr = Number(args["uat-pr"] || EXPECTED_UAT_PR);
  const sessionMode = args["session-mode"] || (args["cdp-url"] ? "existing_authorized_cdp" : "unauthenticated_probe");
  const cdpUrl = args["cdp-url"] || null;
  const expectedProtoVersion = args["prototype-version"] || null;
  const nodeMap = loadNodeMap(args["node-map"] || null);

  assert.equal(candidateSha, EXPECTED_TOOL_SHA, "tool SHA mismatch");
  assert.equal(productSha, EXPECTED_PRODUCT_SHA, "product SHA mismatch");
  assert.ok(/^[0-9a-f]{40}$/.test(runnerSha), "invalid runner SHA");
  assert.ok(runnerSha !== candidateSha && runnerSha !== productSha, "runner SHA must differ from C and M");
  assert.equal(uatPr, EXPECTED_UAT_PR, "UAT PR mismatch");
  assert.ok(["unauthenticated_probe", "existing_authorized_cdp"].includes(sessionMode), "invalid session_mode");
  if (sessionMode === "existing_authorized_cdp") {
    assert.ok(cdpUrl, "existing_authorized_cdp requires --cdp-url");
  }
  if (cdpUrl) {
    const match = LOOPBACK_CDP_RE.exec(cdpUrl);
    assert.ok(match && Number(match[1]) >= 1024 && Number(match[1]) <= 65535, "CDP URL must be IPv4 loopback port 1024..65535");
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
    prototype_version: null,
    operator_session: null,
    session_mode: sessionMode,
    credentials_read: false,
    paid_action_attempted: false,
    platform: activePlatform,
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

  let cdp = null;
  try {
    evidence.edge = detectEdge();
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

    // existing_authorized_cdp mode: attach strictly to an already-open authorized tab.
    await fetchLoopbackJson(`${cdpUrl}/json/version`);
    const targets = await fetchLoopbackJson(`${cdpUrl}/json/list`);
    assert.ok(Array.isArray(targets), "CDP /json/list must return an array");
    const target = targets.find(t => t?.type === "page" && isTargetFileUrl(t?.url) && typeof t?.webSocketDebuggerUrl === "string");

    if (!target) {
      const reason = `本機 CDP 工作階段中找不到已開啟目標檔案 ${EXPECTED_PROTOTYPE_FILE_KEY} 的既有授權分頁；依安全規範不自動開頁、不登入、不繞過驗證。`;
      const prerequisites = [
        `已授權且開啟 Figma ${EXPECTED_PROTOTYPE_FILE_KEY} 的本機 Edge 分頁`,
      ];
      for (const id of selectedIds) {
        evidence.items.push(makeNotRunItem(entries[id], reason, prerequisites));
      }
      evidence.outcome = "finished";
      save();
      console.log(`Recorded ${selectedIds.length} prototype items as not_run (target tab not found)`);
      return;
    }

    cdp = await connectCdp(target.webSocketDebuggerUrl);
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width: 1440,
      height: 900,
      deviceScaleFactor: 1,
      mobile: false,
    });

    const initialProbe = await evaluateJson(cdp, PROBE_PAGE_EXPRESSION);
    if (!initialProbe || !isTargetFileUrl(initialProbe.href)) {
      const reason = `已連線分頁實際網址不符目標檔案 ${EXPECTED_PROTOTYPE_FILE_KEY}（${initialProbe?.href ?? "unknown"}）；未進行任何操作。`;
      const prerequisites = [`已授權且開啟 Figma ${EXPECTED_PROTOTYPE_FILE_KEY} 的本機 Edge 分頁`];
      for (const id of selectedIds) {
        evidence.items.push(makeNotRunItem(entries[id], reason, prerequisites));
      }
      evidence.outcome = "finished";
      save();
      return;
    }

    const activeGates = [];
    if (initialProbe.authGate) activeGates.push("login/auth");
    if (initialProbe.captchaGate) activeGates.push("CAPTCHA");
    if (initialProbe.paywallGate) activeGates.push("paywall");
    if (activeGates.length > 0) {
      const reason = `目標分頁偵測到安全閘門（${activeGates.join(", ")}）；依安全規範不登入、不破解驗證、不新增付費，未操縱原型。`;
      const prerequisites = [`已通過授權且無 ${activeGates.join("/")} 閘門阻擋的 Figma 分頁（${EXPECTED_PROTOTYPE_FILE_KEY}）`];
      for (const id of selectedIds) {
        evidence.items.push(makeNotRunItem(entries[id], reason, prerequisites));
      }
      evidence.outcome = "finished";
      save();
      return;
    }

    const protoVersion = (initialProbe.version || "").trim() || null;
    if (!protoVersion) {
      const reason = "目標分頁未提供可核對的原型檔案版本（prototype_version）；為避免錯版收證，逐項保留 not_run。";
      const prerequisites = ["目標分頁可讀取之原型檔案版本（data-prototype-version 或 meta[name=prototype-version]）"];
      for (const id of selectedIds) {
        evidence.items.push(makeNotRunItem(entries[id], reason, prerequisites));
      }
      evidence.outcome = "finished";
      save();
      return;
    }

    if (expectedProtoVersion && protoVersion !== expectedProtoVersion) {
      const reason = `目標分頁版本不符（expected=${expectedProtoVersion}, actual=${protoVersion}）；未進行任何操作。`;
      const prerequisites = [`與 --prototype-version=${expectedProtoVersion} 相符的原型版本`];
      for (const id of selectedIds) {
        evidence.items.push(makeNotRunItem(entries[id], reason, prerequisites));
      }
      evidence.outcome = "finished";
      save();
      return;
    }

    evidence.prototype_version = protoVersion;
    const operatorSession = `cdp-target:${target.id}`;
    evidence.operator_session = operatorSession;
    const seenIndependentByUc = new Map();
    const seenStandardByUc = new Map();
    let abortedByGate = null;
    save();

    for (const id of selectedIds) {
      const entry = entries[id];
      if (abortedByGate) {
        evidence.items.push(makeNotRunItem(
          entry,
          `前項執行期間已偵測到安全閘門（${abortedByGate}），已中止後續點擊。`,
          [`無 ${abortedByGate} 閘門阻擋的授權 Figma 工作階段`],
        ));
        save();
        continue;
      }
      const item = {
        id: entry.id,
        uc: entry.uc,
        action: entry.action,
        status: "running",
        ui_interactions: [],
        assertions: [],
        operator_session: operatorSession,
        prototype_version: protoVersion,
        node_id: null,
        observed_source_frame: null,
        observed_source_node_id: null,
        observed_destination_frame: null,
        observed_destination_node_id: null,
        screenshots: { before: null, after: null, failure: null, extra: [] },
        not_run_reason: null,
        missing_prerequisites: [],
        first_failure_assertion: null,
        defect_classification: null,
      };
      const addCheck = (check, passed, expected, actual) => {
        item.assertions.push({ check, kind: "dom", passed: Boolean(passed), expected, actual });
        if (!passed && !item.first_failure_assertion) {
          item.first_failure_assertion = `${check}: expected=${JSON.stringify(expected)} actual=${JSON.stringify(actual)}`;
        }
      };

      try {
        const mapped = nodeMap && Object.hasOwn(nodeMap, id) ? nodeMap[id] : null;
        if (mapped?.source_url && isTargetFileUrl(mapped.source_url)) {
          await cdp.send("Page.navigate", { url: mapped.source_url });
        } else if (mapped?.source_node_id && FIGMA_NODE_ID_RE.test(String(mapped.source_node_id))) {
          const url = `https://www.figma.com/design/${EXPECTED_PROTOTYPE_FILE_KEY}?node-id=${encodeURIComponent(mapped.source_node_id)}`;
          await cdp.send("Page.navigate", { url });
        }

        const preProbe = await evaluateJson(cdp, PROBE_PAGE_EXPRESSION);
        const preGates = [
          preProbe?.authGate ? "login/auth" : null,
          preProbe?.captchaGate ? "CAPTCHA" : null,
          preProbe?.paywallGate ? "paywall" : null,
        ].filter(Boolean);
        if (preGates.length > 0) {
          abortedByGate = preGates.join(", ");
          evidence.items.push(makeNotRunItem(
            entry,
            `執行期間偵測到安全閘門（${abortedByGate}）；立即停止操作該項及後續項目。`,
            [`無 ${preGates.join("/")} 閘門阻擋的授權 Figma 工作階段`],
          ));
          save();
          continue;
        }

        if (!isTargetFileUrl(preProbe?.href) || (preProbe?.version || "").trim() !== protoVersion) {
          addCheck("file_key_matches", isTargetFileUrl(preProbe?.href), EXPECTED_PROTOTYPE_FILE_KEY, preProbe?.href ?? null);
          addCheck("prototype_version_matches", (preProbe?.version || "").trim() === protoVersion, protoVersion, preProbe?.version ?? null);
          item.screenshots.failure = savePngScreenshot(output, `${id}-fail.png`, (await cdp.send("Page.captureScreenshot", { format: "png" })).data, evidence.images);
          item.status = "failed";
          item.defect_classification = "environment";
          evidence.items.push(item);
          save();
          continue;
        }

        let hotspot = null;
        if (mapped && typeof mapped === "object") {
          hotspot = {
            label: mapped.label || id,
            node_id: mapped.node_id || null,
            source_frame: mapped.source_frame || null,
            source_node_id: mapped.source_node_id || null,
            x: Number(mapped.x),
            y: Number(mapped.y),
            width: Number(mapped.width ?? 10),
            height: Number(mapped.height ?? 10),
          };
        } else {
          hotspot = await evaluateJson(cdp, buildLocateHotspotExpression(id));
        }

        if (!hotspot || !hotspot.node_id || !Number.isFinite(hotspot.x) || !Number.isFinite(hotspot.y)) {
          evidence.items.push(makeNotRunItem(
            entry,
            `找不到 ${id} 的核定節點／熱區座標；未冒點或略過驗證。`,
            [`${id} 的 Figma node_id 與熱區座標（--node-map 或 [data-prototype-id="${id}"]）`],
          ));
          save();
          continue;
        }

        // Source frame & source node MUST come exclusively from live preProbe (node-map cannot replace observation).
        const liveSrcFrame = preProbe?.currentFrame ? String(preProbe.currentFrame).trim() : null;
        const liveSrcNode = preProbe?.currentNodeId ? String(preProbe.currentNodeId).trim() : null;
        if (!liveSrcFrame || !liveSrcNode || !FIGMA_NODE_ID_RE.test(liveSrcNode)) {
          evidence.items.push(makeNotRunItem(
            entry,
            `目前分頁未提供可觀測之來源畫面／節點（data-current-frame 與 data-current-node-id / URL node-id）；node-map 不可替代實測，未執行點擊。`,
            ["即時分頁可讀取之 data-current-frame 與 node_id（data-current-node-id 或 URL node-id）"],
          ));
          save();
          continue;
        }

        item.node_id = String(hotspot.node_id);
        item.observed_source_frame = liveSrcFrame;
        item.observed_source_node_id = liveSrcNode;

        // Verify live preProbe matches node-map & expected source role BEFORE clicking.
        if (mapped?.source_frame && String(mapped.source_frame).trim() !== liveSrcFrame) {
          addCheck("source_frame_matches_map", false, String(mapped.source_frame).trim(), liveSrcFrame);
        }
        if (mapped?.source_node_id && String(mapped.source_node_id).trim() !== liveSrcNode) {
          addCheck("source_node_matches_map", false, String(mapped.source_node_id).trim(), liveSrcNode);
        }
        const preTransition = validateGraphTransition(entry, liveSrcFrame, entry.nav_key === "09" || entry.nav_key === "10" ? (liveSrcFrame === "00 索引" ? "UC-01 入口" : "00 索引") : liveSrcFrame);
        const preSourceOk = !preTransition.errors.some(e => e.includes("source frame"));
        if (!preSourceOk) {
          addCheck("source_frame_matches_graph", false, entry.expected_source_role, liveSrcFrame);
        }
        if (item.assertions.some(a => !a.passed)) {
          item.screenshots.before = savePngScreenshot(output, `${id}-before.png`, (await cdp.send("Page.captureScreenshot", { format: "png" })).data, evidence.images);
          item.status = "failed";
          item.defect_classification = "operation";
          evidence.items.push(item);
          save();
          continue;
        }

        const beforeShot = await cdp.send("Page.captureScreenshot", { format: "png" });
        item.screenshots.before = savePngScreenshot(output, `${id}-before.png`, beforeShot.data, evidence.images);

        await cdp.send("Input.dispatchMouseEvent", {
          type: "mousePressed",
          x: hotspot.x,
          y: hotspot.y,
          button: "left",
          clickCount: 1,
        });
        await cdp.send("Input.dispatchMouseEvent", {
          type: "mouseReleased",
          x: hotspot.x,
          y: hotspot.y,
          button: "left",
          clickCount: 1,
        });
        item.ui_interactions.push({ type: "click", target: String(hotspot.label || id) });

        const postProbe = await evaluateJson(cdp, PROBE_PAGE_EXPRESSION);
        const afterShot = await cdp.send("Page.captureScreenshot", { format: "png" });
        item.screenshots.after = savePngScreenshot(output, `${id}-after.png`, afterShot.data, evidence.images);

        const postGates = [
          postProbe?.authGate ? "login/auth" : null,
          postProbe?.captchaGate ? "CAPTCHA" : null,
          postProbe?.paywallGate ? "paywall" : null,
        ].filter(Boolean);
        addCheck(
          "no_midrun_security_gate",
          postGates.length === 0,
          "none",
          postGates.length === 0 ? "none" : postGates.join(","),
        );
        if (postGates.length > 0) {
          abortedByGate = postGates.join(", ");
          item.status = "failed";
          item.defect_classification = "environment";
          evidence.items.push(item);
          save();
          continue;
        }

        item.observed_destination_frame = postProbe?.currentFrame ? String(postProbe.currentFrame).trim() : null;
        item.observed_destination_node_id = postProbe?.currentNodeId ? String(postProbe.currentNodeId).trim() : null;

        addCheck(
          "file_key_matches",
          isTargetFileUrl(postProbe?.href),
          EXPECTED_PROTOTYPE_FILE_KEY,
          postProbe?.href ?? null,
        );
        addCheck(
          "prototype_version_matches",
          (postProbe?.version || "").trim() === protoVersion,
          protoVersion,
          postProbe?.version ?? null,
        );
        addCheck(
          "node_id_valid",
          FIGMA_NODE_ID_RE.test(item.node_id),
          "Figma node_id (<digits>:<digits>)",
          item.node_id,
        );

        const transition = validateGraphTransition(entry, item.observed_source_frame, item.observed_destination_frame);
        const sourceOk = !transition.errors.some(e => e.includes("source frame"));
        const destOk = !transition.errors.some(e => e.includes("destination frame"));
        addCheck(
          "source_frame_matches_graph",
          sourceOk,
          entry.expected_source_role,
          item.observed_source_frame,
        );
        addCheck(
          "destination_frame_matches_graph",
          destOk,
          entry.expected_dest_role,
          item.observed_destination_frame,
        );
        const moved = Boolean(
          item.observed_destination_frame
          && item.observed_destination_frame !== item.observed_source_frame
          && item.observed_destination_node_id
          && FIGMA_NODE_ID_RE.test(item.observed_destination_node_id)
          && item.observed_destination_node_id !== item.observed_source_node_id,
        );
        addCheck(
          "frame_transition_occurred",
          moved,
          "destination frame and node_id must differ from source",
          `${item.observed_source_frame} (${item.observed_source_node_id}) -> ${item.observed_destination_frame} (${item.observed_destination_node_id})`,
        );

        const sig = `${item.node_id}|${item.observed_source_frame}|${item.observed_destination_frame}`;
        if (entry.nav_key === "09" || entry.nav_key === "10") {
          const usedStd = seenStandardByUc.get(entry.uc) ?? new Set();
          const usedInd = seenIndependentByUc.get(entry.uc) ?? new Set();
          const distinct = !usedStd.has(sig) && !usedInd.has(sig);
          addCheck("independent_transition_distinct", distinct, "distinct from nav-index..08 and sibling 09/10", sig);
          if (distinct) {
            usedInd.add(sig);
            seenIndependentByUc.set(entry.uc, usedInd);
          }
        } else {
          const usedStd = seenStandardByUc.get(entry.uc) ?? new Set();
          usedStd.add(sig);
          seenStandardByUc.set(entry.uc, usedStd);
        }

        if (item.assertions.every(a => a.passed)) {
          item.status = "passed";
        } else {
          item.status = "failed";
          item.defect_classification = "product";
        }
      } catch (err) {
        item.status = "failed";
        item.first_failure_assertion = err instanceof Error ? err.message : String(err);
        item.defect_classification = "operation";
        if (!item.screenshots.after && !item.screenshots.failure) {
          try {
            const failShot = await cdp.send("Page.captureScreenshot", { format: "png" });
            item.screenshots.failure = savePngScreenshot(output, `${id}-fail.png`, failShot.data, evidence.images);
          } catch {
            // Keep null if screenshot unavailable.
          }
        }
      }
      evidence.items.push(item);
      save();
    }

    evidence.outcome = "finished";
    save();
    if (evidence.items.some(i => i.status === "failed")) {
      process.exitCode = 1;
    }
  } catch (err) {
    evidence.outcome = "failed";
    save();
    throw err;
  } finally {
    cdp?.close();
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  runPrototypeSession(parseArgs(process.argv.slice(2))).catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
