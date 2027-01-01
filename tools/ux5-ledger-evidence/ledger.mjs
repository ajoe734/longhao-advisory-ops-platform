import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { once } from "node:events";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { inflateSync, crc32 } from "node:zlib";

const maker = "finance-operator",
  checker = "finance-checker";
const base = "/api/v1/finance/";
const routes = ["reconciliation", "close", "expenditure"];
const empty = ["此狀態沒有差異", "尚無任何期間", "尚無預算"];
const common = [
  "初次載入",
  "真正空清單",
  "載入失敗",
  "必填／跨欄錯誤",
  "權限不足",
  "他人已修改",
  "外部處理中",
  "結果未知",
  "退回補正",
  "恢復完成",
  "不採用／撤回／終止",
];
const specific = [
  ["待處理", "無差異／載入失敗", "結果未知", "版本衝突"],
  ["可覆核", "政策待核定", "關帳後更正", "外部入帳未知"],
  ["待補憑證", "超預算／帳戶變更", "出款未知", "已付款／重複憑證"],
];
// Each cell references actual observations. A missing fixture cannot satisfy a state.
const mapping = [
  [
    "conflict reapplied",
    "pending",
    "lost",
    "resolved",
    "resolved",
    "",
    "pending payer",
    "empty error",
    "lost resolved",
    "conflict reapplied",
  ],
  [
    "",
    "export",
    "export",
    "returned",
    "ack signed",
    "",
    "self review posted",
    "policy",
    "locked adjust restated",
    "export query ack rejected reexport",
  ],
  [
    "conflict compared",
    "rail",
    "batch-lost",
    "returned",
    "batch-back paid resent",
    "disposed refunded",
    "draft",
    "budget blocked account changed",
    "rail inquiry paid unexecuted resent",
    "duplicate original paid",
  ],
];
const missing = {
  "1-不採用／撤回／終止": "Differences 沒有撤回差異決定的入口。退回查明仍在處理中。",
  "2-他人已修改": "CloseWorkspace 缺比較他人關帳版次及重套的入口。",
  "2-不採用／撤回／終止": "Run 沒有撤回或終止批次的操作。契約終止日只影響履約區間。",
  "2-政策待核定": "NewRun 固定 dry_run=false。僅驗未核定版本遭拒，缺保存已知方法試算的畫面入口。",
};
// Separate from the 45 screen states. A payable comparison or a disposal says nothing about a batch.
export const batchGaps = [
  { screen: "S15.3", state: "付款批次版本競爭", status: "not_run", reason: "BatchDetail 缺比較與重套入口。" },
  {
    screen: "S15.3",
    state: "付款批次撤回／終止",
    status: "not_run",
    reason: "BatchDetail 僅可退回補正，沒有撤回或終止批次入口。",
  },
];
export function states(rows) {
  return routes.flatMap((_, i) =>
    [...common, ...specific[i]].map((state, j) => {
      const refs = ["loading", "empty", "error", "required cross", "denied", ...mapping[i]][j];
      const shots = refs ? refs.split(" ").map((x) => i + 1 + "-" + x) : [];
      const reason = missing[i + 1 + "-" + state];
      const status = reason
        ? "not_run"
        : shots.length && shots.every((id) => rows.some((r) => r.id === id && r.status === "passed"))
          ? "passed"
          : "failed";
      return {
        screen: "S15." + (i + 1),
        kind: j < common.length ? "common" : "specific",
        state,
        shots,
        status,
        ...(reason ? { reason } : {}),
      };
    }),
  );
}
const sha = (data) => createHash("sha256").update(data).digest("hex");
export function png(bytes) {
  assert.equal(bytes.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
  let pos = 8,
    end = false;
  const parts = [];
  while (pos < bytes.length) {
    assert(!end);
    const size = bytes.readUInt32BE(pos),
      type = bytes.toString("ascii", pos + 4, pos + 8);
    const data = bytes.subarray(pos + 8, pos + 8 + size);
    assert.equal(crc32(bytes.subarray(pos + 4, pos + 8 + size)), bytes.readUInt32BE(pos + 8 + size));
    if (pos === 8) {
      assert.equal(type, "IHDR");
      assert.deepEqual([data.readUInt32BE(), data.readUInt32BE(4), data[8]], [1440, 900, 8]);
      assert([2, 6].includes(data[9]));
    }
    if (type === "IDAT") parts.push(data);
    end = type === "IEND";
    pos += 12 + size;
  }
  assert(end);
  const raw = inflateSync(Buffer.concat(parts), { maxOutputLength: 5200000 });
  assert.equal(raw.length, 900 * (1 + 1440 * (bytes[25] === 2 ? 3 : 4)));
  const colors = new Set();
  for (const value of raw.subarray(0, 500000)) {
    colors.add(value);
    if (colors.size > 8) return;
  }
  assert.fail("uniform PNG");
}

export function replay(calls, suffix, effects) {
  const attempts = calls.filter((c) => c.method === "POST" && c.path.startsWith(base));
  assert.equal(attempts.length, 2);
  const [a, b] = attempts;
  assert(a.path.endsWith(suffix) && a.key && a.body && a.version && a.lost && !b.lost);
  assert(a.status >= 200 && a.status < 300);
  assert.deepEqual({ ...a, lost: false }, b);
  assert.equal(effects, 1);
}

export const checks = {
  "1-pending": /短收或溢收.*-50 TWD.*待銀行結算.*須由匯入人以外/,
  "1-required": /差異理由代碼/,
  "1-conflict": /他人已修改.*competing_review/,
  "1-reapplied": /查明中.*verify_original.*第 3 版/,
  "1-payer": /付款人待核對.*核實前不入帳。此頁不顯示檢核內容.*轉受限檢核/,
  "1-cross": /操作失敗.*reconciliation_payment_mismatch/,
  "1-lost": /結果未知.*不可重送/,
  "1-resolved": /查明中/,
  "2-required": /認列政策版本/,
  "2-cross": /操作失敗.*validation_failed.*period_end must be after period_start/,
  "2-policy": /操作失敗.*recognition_policy_not_approved/,
  "2-self": /待覆核.*尚未入帳.*分錄預覽/,
  "2-review": /分錄預覽.*483 TWD/,
  "2-terminated": /終止生效 2026-01-16/,
  "2-posted": /控制總額 借方 483 TWD.*貸方 483 TWD/,
  "2-returned": /· 已退回/,
  "2-locked": /原期間已鎖定/,
  "2-adjust": /關帳後補認列.*分錄預覽/,
  "2-restated": /已重編.*調整 1000 TWD，入帳 2026-02-03/,
  "2-export": /外部接收結果未知/,
  "2-query": /相同分錄不會重新匯出/,
  "2-ack": /待覆核關帳版本/,
  "2-signed": /已關帳.*原期間已鎖定（第 1 版）.*第 1 版 · 關帳/,
  "2-rejected": /會計拒收，可重新匯出/,
  "2-reexport": /已送出，待外部回執/,
  "3-cross": /操作失敗.*SPENDING_INPUT_INVALID/,
  "3-conflict": /應付案件已變版，請查詢原筆並比較差異/,
  "3-compared": /他人已修改.*第 1 版.*第 2 版.*請依上方最新原件重新判斷.*送核請款/,
  "3-account": /核准後帳戶已變更/,
  "3-changed": /核准後帳戶已變更.*建立批次後收款帳戶已變更.*PAYMENT_ACCOUNT_CHANGED/,
  "3-unexecuted": /確認未執行.*以原指令重送/,
  "3-resent": /已付款（送出 2 次）.*銀行 bank-2/,
  "3-disposed": /合成資產 · 已處分.*資產處分 · 核准.*外部證明/,
  "3-refunded": /合成保證金 · 已全數退回.*保證金退回 · 核准.*52500.00 TWD → 0.00 TWD · 外部證明/,
  "3-budget": /超出核定預算。獨立核准調整前/,
  "3-blocked": /超出核定預算.*PAYMENT_OVER_BUDGET/,
  "3-duplicate": /操作失敗.*PAYABLE_DUPLICATE_VOUCHER/,
  "3-original": /已付款\s*原批次/,
  "3-required": /具體用途/,
  "3-draft": /待補憑證或驗收.*待歸集/,
  "3-batch-lost": /結果未知.*不可重送/,
  "3-batch-back": /建立付款批次/,
  "3-maker": /等待非製單人/,
  "3-returned": /付款批次 .* · 已退回/,
  "3-rail": /出款結果未知.*不可再次付款/,
  "3-inquiry": /出款未知/,
  "3-paid": /已付款（送出 1 次）.*銀行 bank-77/,
  "3-cost": /待歸集，缺依據.*未分攤 12000/,
  "3-approved": /12000.00 TWD · 已核准.*歷次方法 1/,
};
for (let n = 1; n <= 3; n++) {
  checks[n + "-loading"] = /載入中/;
  checks[n + "-error"] = /操作失敗/;
  checks[n + "-empty"] = new RegExp(empty[n - 1]);
  checks[n + "-denied"] = n === 3 ? /支出與應付僅限財會角色/ : /操作失敗/;
}

const lists = ["reconciliation-items", "period-closes", "budgets"];
const periodKey = "2026-01-01:2026-02-01";
const closePath = "period-closes/" + encodeURIComponent(periodKey);
const policy = "service_period_straight_line_v1";
const assetPath = "/internal/platform/world/assets";
const checkerRows = new Set([
  "1-required",
  "1-cross",
  "1-conflict",
  "1-reapplied",
  "1-lost",
  "1-resolved",
  "1-payer",
  "2-review",
  "2-terminated",
  "2-returned",
  "2-posted",
  "2-restated",
  "2-signed",
  "3-budget",
  "3-approved",
  "3-returned",
  "3-account",
  "3-changed",
  "3-rail",
  "3-inquiry",
  "3-paid",
  "3-unexecuted",
  "3-resent",
  "3-disposed",
  "3-refunded",
]);

export function scopeFor(id) {
  if (id.endsWith("-loading")) return 'p[role="status"]';
  if (id.endsWith("-denied")) return id === "3-denied" ? '[data-state="denied"]' : ".action-error";
  if (id.endsWith("-empty") || id.endsWith("-error")) return "section.panel";
  if (id.startsWith("1-")) return '[aria-label="收款差異明細"]';
  if (/^2-(required|policy|cross)$/.test(id)) return 'form:has(input[name="policy"])';
  if (/^2-(self|review|terminated|returned|adjust)$/.test(id)) return '[aria-label="關帳檢核"] article';
  if (id === "2-query" || id === "2-rejected") return '[aria-label="匯出批次明細"]';
  if (id === "2-reexport") return "tr:has(button)";
  if (id.startsWith("2-")) return '[aria-label="關帳檢核"]';
  if (/^3-(draft|original)$/.test(id)) return 'tr[aria-selected="true"]';
  if (/^3-(conflict|compared)$/.test(id)) return '[aria-label="應付案件核對與覆核"]';
  if (/^3-(batch-lost|batch-back|blocked)$/.test(id)) return 'section.panel:has(input[name="date"])';
  if (id === "3-cross") return 'form:has(input[name="center"])';
  if (/^3-(required|duplicate|budget|cost|approved|disposed|refunded)$/.test(id)) return "article.work-item";
  return '[aria-label="付款批次明細"]';
}

export function observationTarget(page, id, focus) {
  const n = Number(id[0]),
    scope = scopeFor(id);
  let target = page.locator(scope);
  if (id === "3-duplicate") target = target.filter({ hasText: "PAYABLE_DUPLICATE_VOUCHER" });
  if (id === "2-adjust") target = target.filter({ hasText: "分錄預覽" });
  if (id === "2-reexport") target = target.filter({ hasText: focus });
  if (id.endsWith("-error")) target = target.filter({ has: page.locator(".action-error") });
  if (id.endsWith("-empty")) target = target.filter({ hasText: empty[n - 1] });
  if (id.endsWith("-loading") || id.endsWith("-denied") || id === "3-required") target = target.first();

  return target;
}

// Run inside the page. Only rendered text nodes count, including summaries but never folded details.
export function visibleText(root) {
  const doc = root.ownerDocument;
  const walker = doc.createTreeWalker(root, doc.defaultView.NodeFilter.SHOW_TEXT);
  const words = [];
  while (walker.nextNode()) {
    const node = walker.currentNode,
      el = node.parentElement;
    if (el.closest("option,select,script,style,[hidden],[aria-hidden=true]")) continue;
    const folded = el.closest("details:not([open])");
    if (folded && !folded.querySelector(":scope > summary")?.contains(el)) continue;
    if (!el.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
    words.push(node.textContent);
  }
  return words
    .join("")
    .replace(/\s+/g, " ")
    .replace(/ ([，。）、：／（])/g, "$1");
}

// Keep the fields needed to replay the assertions. Never serialize identity headers.
export function outcome(body) {
  const r = body.item ?? body;
  const fields = [
    "id",
    "payable_id",
    "version",
    "state",
    "status",
    "code",
    "field_errors",
    "current_version",
    "reason_code",
    "allowed_actions",
    "close_version",
    "locked",
    "restated",
    "accounting_date",
    "payment_status",
    "payment_batch_id",
    "case_handoff",
    "difference_type",
    "calculation_manifest_sha256",
    "control_sha256",
    "asset_id",
    "acknowledgement_ref",
    "dry_run",
  ];
  const result = Object.fromEntries(fields.filter((k) => Object.hasOwn(r, k)).map((k) => [k, r[k]]));
  if (r.items) {
    result.count = r.items.length;
    if (r.items.length === 1 && r.items[0].instruction_key) {
      const {
        instruction_key,
        payable_id,
        attempts,
        status,
        supplier_version,
        account_changed_since_approval,
        bank_line_ref,
      } = r.items[0];
      result.payment = {
        instruction_key,
        payable_id,
        attempts,
        status,
        supplier_version,
        account_changed_since_approval,
        bank_line_ref,
      };
    }
  }
  return result;
}

function subset(actual, expected, label) {
  for (const [key, value] of Object.entries(expected))
    assert.deepEqual(actual?.[key], value, label + " " + key);
}
function identifier(value) {
  assert.match(value, /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i, "record ID");
  return value;
}

export function behavior(row) {
  const { id, text, calls, effects, actor } = row;
  assert.equal(
    actor,
    id.endsWith("-denied") ? "sales" : checkerRows.has(id) ? checker : maker,
    id + " actor",
  );
  assert.equal(row.scope, scopeFor(id), id + " scope");
  assert.match(text, checks[id], id + " visible result");
  const n = Number(id[0]),
    list = lists[n - 1];
  const posts = calls.filter((c) => c.method === "POST" && c.path.startsWith(base));
  const reads = calls.filter((c) => c.method === "GET");
  const listReads = reads.filter((c) => c.path.startsWith(base + list + "?"));
  const query = new URLSearchParams(row.search);
  const item = query.get("item");
  if (id.endsWith("-denied")) {
    const paths = n === 3 ? [] : n === 1 ? [list] : [list, "period-corrections", "accounting-exports"];
    assert.deepEqual(
      calls.map((c) => c.path.split("?")[0]).sort(),
      paths.map((p) => base + p).sort(),
      id + " denied paths",
    );
    for (const c of calls) subset(c, { actor, method: "GET", status: 403, lost: false }, id);
    assert.equal(effects, 0);
    return;
  }
  if (id.endsWith("-loading")) return assert.deepEqual(calls, []);
  for (const c of calls) {
    assert([maker, checker].includes(c.actor), id + " request actor");
    if (c.method === "GET") {
      assert(c.path.startsWith(base));
      assert.equal(c.status, 200, id + " read status");
      assert.equal(
        c.lost,
        (id.endsWith("-error") || id.endsWith("-empty")) && c === listReads[0],
        id + " lost read",
      );
    } else {
      assert.equal(c.method, "POST");
      if (!c.path.startsWith(base))
        subset(c, { path: assetPath, status: 201, lost: false }, id + " attachment");
    }
  }
  const read = (path, who = actor) => {
    const call = reads.findLast((c) => c.path === base + path && c.actor === who);
    assert(call, id + " GET " + path);
    return call.result;
  };
  const count = (expected) => assert.equal(posts.length, expected, id + " POST count");
  const post = (index, who, path, status, body, result, version, lost = false) => {
    const c = posts[index];
    subset(
      c,
      {
        actor: who,
        path: base + path,
        status,
        lost,
        version: version === undefined ? undefined : '"' + version + '"',
      },
      id + " POST " + index,
    );
    assert(c.key && c.body, id + " command");
    const payload = JSON.parse(c.body);
    subset(payload, body, id + " body");
    subset(c.result, result, id + " result");
    return payload;
  };
  const uploaded = (value, c) => {
    identifier(value);
    assert(
      calls
        .slice(0, calls.indexOf(c))
        .some((a) => a.path === assetPath && a.actor === c.actor && a.result.asset_id === value),
      id + " evidence",
    );
  };
  if (id.endsWith("-empty") || id.endsWith("-error")) {
    const emptyPage = id.endsWith("-empty");
    assert.deepEqual(
      listReads.map((c) => c.lost),
      emptyPage ? [true, false] : [true],
    );
    assert(calls.every((c) => c.method === "GET" && c.actor === actor));
    if (emptyPage) {
      assert.equal(listReads[0].path, listReads[1].path);
      assert.equal(listReads[1].result.count, 0);
    } else assert(!text.includes(empty[n - 1]));
    return;
  }
  if (id.endsWith("-required")) {
    const field = ["reason", "policy", "purpose"][n - 1];
    assert(
      calls.length &&
        calls.every((c) => c.method === "GET" && (c.actor === actor || (n === 1 && c.actor === maker))),
    );
    assert.equal(effects, 0);
    subset(row.validation, { event: "invalid", name: field, valueMissing: true }, id);
    assert(row.validation.validationMessage?.trim(), id + " validationMessage");
    if (n === 1) read("reconciliation-items/" + identifier(item) + "/source");
    else
      assert(
        reads.some((c) => c.path.startsWith(base + (n === 2 ? "period-closes" : "payable-vouchers") + "?")),
      );
    return;
  }
  if (n === 1) {
    const path = "reconciliation-items/" + identifier(item);
    const current = read(path + "/source");
    assert.equal(current.id, item);
    assert(text.includes(item), id + " target");
    if (id === "1-pending" || id === "1-payer") {
      count(0);
      assert.equal(effects, 0);
      if (id === "1-payer") {
        subset(current, { difference_type: "third_party_payer", case_handoff: "aml_payer_check" }, id);
        assert(!text.includes("synthetic-other-payer"));
      } else {
        assert(!current.allowed_actions.includes("resolve_reconciliation_item"));
        assert(!text.includes("提交處理決定"));
      }
      return;
    }
    const cross = id === "1-cross",
      conflict = id === "1-conflict" || id === "1-reapplied";
    const again = id === "1-reapplied" || id === "1-resolved";
    count(again ? 2 : 1);
    const body = {
      decision: cross ? "match" : "reject",
      reason_code: cross ? "try_match" : "verify_original",
    };
    const saved = { id: item, state: "investigating", version: 2, reason_code: "verify_original" };
    const command = post(
      0,
      checker,
      path + "/resolution",
      cross ? 409 : conflict ? 412 : 200,
      body,
      cross
        ? { code: "reconciliation_payment_mismatch" }
        : conflict
          ? { code: "stale_version", current_version: 2 }
          : saved,
      1,
      !cross && !conflict,
    );
    uploaded(command.evidence_asset_id, posts[0]);
    if (cross) identifier(command.payment_id);
    if (again) {
      if (conflict) {
        saved.version = 3;
        post(1, checker, path + "/resolution", 200, command, saved, 2);
        assert.notEqual(posts[0].key, posts[1].key);
      } else replay(calls, "/resolution", effects);
      subset(current, saved, id + " refreshed");
    } else if (conflict) subset(current, { version: 2, reason_code: "competing_review" }, id);
    else assert.equal(current.version, 1);
    assert.equal(effects, cross || id === "1-conflict" ? 0 : 1);
    return;
  }
  const dates = { period_start: "2026-01-01", period_end: "2026-02-01" };
  if (n === 2) {
    const run = {
      ...dates,
      recognition_policy_version: policy,
      cutoff_at: "2026-02-01T00:00:00Z",
      dry_run: false,
    };
    if (id === "2-policy" || id === "2-cross") {
      count(1);
      const cross = id === "2-cross";
      post(
        0,
        maker,
        "revenue-runs",
        cross ? 422 : 409,
        cross
          ? { ...run, period_start: "2026-03-01" }
          : { ...run, recognition_policy_version: "not-approved" },
        { code: cross ? "validation_failed" : "recognition_policy_not_approved" },
      );
      if (cross) assert.equal(posts[0].result.field_errors[0].field, "period_end");
      assert.equal(effects, 0);
      return;
    }
    assert.equal(query.get("period"), periodKey);
    const close = read(closePath);
    if (id === "2-locked") {
      count(0);
      subset(close, { locked: true, close_version: 1 }, id);
      return;
    }
    if (/^2-(export|query|ack|signed|rejected|reexport)$/.test(id)) {
      const signed = id === "2-signed",
        resent = id === "2-reexport";
      count(resent || signed ? 2 : 1);
      const batch = identifier(posts[0].result.id);
      const sent = post(
        0,
        maker,
        "accounting-exports",
        202,
        { ...dates, account_mapping_version: "synthetic-accounts", export_format: "csv_v1" },
        { state: "prepared" },
      );
      assert(sent.journal_ids.length > 0 && sent.tax_mapping_version);
      sent.journal_ids.forEach(identifier);
      const lookups = reads.filter((c) => c.path.startsWith(base + "accounting-exports/"));
      assert.equal(
        lookups.length,
        id === "2-export" ? 0 : id === "2-query" ? 2 : resent ? 2 : id === "2-rejected" ? 1 : 3,
        id + " original reads",
      );
      for (const c of lookups) subset(c, { actor: maker, path: base + "accounting-exports/" + batch }, id);
      if (lookups.length) {
        const acknowledged = signed || id === "2-ack";
        const state = acknowledged ? "acknowledged" : id === "2-query" ? "prepared" : "failed";
        subset(lookups.at(-1).result, { id: batch, state }, id);
        if (acknowledged) assert(lookups.at(-1).result.acknowledgement_ref);
      }
      assert.equal(effects, resent ? 2 : 1);
      if (resent) {
        post(1, maker, "accounting-exports", 202, sent, { state: "prepared" });
        assert.notEqual(identifier(posts[1].result.id), batch);
        assert.notEqual(posts[1].key, posts[0].key);
        assert(text.includes(posts[1].result.id));
      } else if (signed) {
        const locked = { state: "closed", locked: true, close_version: 1 };
        const body = post(
          1,
          checker,
          closePath + "/approval",
          200,
          { reason_code: "checked", disclosures: [] },
          locked,
        );
        uploaded(body.review_evidence_id, posts[1]);
        assert.match(body.control_sha256, /^[a-f0-9]{64}$/);
        subset(close, locked, id);
      } else if (id === "2-ack") {
        assert.equal(close.state, "approval_pending");
        assert(!/外部接收結果未知|待外部回執/.test(text));
      } else if (id === "2-export") assert.equal(close.state, "export_pending");
      return;
    }
    const decided = ["2-returned", "2-posted", "2-restated"].includes(id);
    const adjustment = id === "2-adjust" || id === "2-restated";
    count(decided ? 2 : 1);
    const created = post(0, maker, "revenue-runs", 202, run, {
      state: "review_pending",
      version: 1,
      dry_run: false,
    });
    const rid = identifier(posts[0].result.id);
    if (adjustment) {
      assert.equal(close.locked, true);
      assert.equal(created.adjustment.reason_code, "late_invoice");
      uploaded(created.adjustment.evidence_asset_id, posts[0]);
    } else assert(!created.adjustment);
    const record = read("revenue-runs/" + rid);
    assert.equal(record.id, rid);
    assert(text.includes(rid), id + " run");
    if (!decided) {
      assert.equal(record.state, "review_pending");
      assert.equal(record.allowed_actions.includes("approve_revenue_run"), actor === checker);
      if (id === "2-self") {
        assert(!text.includes("送出認列覆核"));
        assert.equal(effects, 0);
      }
    } else {
      const reject = id === "2-returned";
      const manifest = posts[0].result.calculation_manifest_sha256;
      assert.match(manifest, /^[a-f0-9]{64}$/);
      const approved = { id: rid, state: reject ? "failed" : "posted", version: 2 };
      const review = post(
        1,
        checker,
        "revenue-runs/" + rid + "/approval",
        200,
        {
          decision: reject ? "reject" : "approve",
          reason_code: adjustment ? "verified" : "reviewed",
          calculation_manifest_sha256: manifest,
          ...(adjustment ? { accounting_date: "2026-02-03" } : {}),
        },
        approved,
        1,
      );
      uploaded(review.review_evidence_id, posts[1]);
      subset(record, approved, id + " refreshed");
      if (adjustment) subset(close, { locked: true, restated: true, close_version: 2 }, id);
    }
    return;
  }
  spendingBehavior({ row, posts, read, post, count, uploaded, item, query });
}

function spendingBehavior({ row, posts, read, post, count, uploaded, item, query }) {
  const { id, actor, text, effects, calls } = row;
  if (id === "3-cross") {
    count(1);
    const sent = post(
      0,
      maker,
      "budgets",
      422,
      { period_start: "2026-02-01", period_end: "2026-01-01", reason_code: "annual" },
      { code: "SPENDING_INPUT_INVALID" },
      0,
    );
    uploaded(sent.evidence_asset_id, posts[0]);
    assert.equal(effects, 0);
    return;
  }
  if (["3-draft", "3-duplicate", "3-original"].includes(id)) {
    count(1);
    const draft = id === "3-draft";
    const body = post(
      0,
      maker,
      "payables",
      draft ? 201 : 409,
      { voucher_version: 1, purpose: draft ? "合成資料授權" : "舊頁再次請款" },
      draft
        ? { status: "draft", version: 1, payable_id: identifier(item) }
        : { code: "PAYABLE_DUPLICATE_VOUCHER" },
      0,
    );
    identifier(body.voucher_id);
    assert.equal(effects, 1);
    if (id !== "3-duplicate") {
      const p = read("payables/" + identifier(item));
      subset(
        p,
        {
          payable_id: item,
          status: draft ? "draft" : "approved",
          payment_status: draft ? "not_initiated" : "paid",
        },
        id,
      );
      if (!draft) assert.equal(row.originalBatch, identifier(p.payment_batch_id));
    }
    return;
  }
  if (id === "3-conflict" || id === "3-compared") {
    count(1);
    const path = "payables/" + identifier(item);
    const body = post(
      0,
      maker,
      path + "/verification",
      412,
      { voucher_version: 1, acceptance_version: 1 },
      { code: "STALE_AGGREGATE_VERSION" },
      1,
    );
    identifier(body.acceptance_id);
    const versions = calls
      .filter((c) => c.path === base + path && c.actor === maker && c.method === "GET")
      .map((c) => [c.result.payable_id, c.result.version, c.result.status]);
    const expected = [[item, 1, "draft"]];
    if (id === "3-compared") expected.push([item, 2, "verified"]);
    assert.deepEqual(versions, expected, id + " versions");
    assert.equal(effects, 0);
    return;
  }
  if (id === "3-disposed" || id === "3-refunded") {
    count(2);
    const asset = id === "3-disposed",
      kind = asset ? "assets" : "deposits";
    assert.equal(query.get("tab"), kind);
    const key = identifier(posts[0].result.id),
      path = kind + "/" + key;
    const change = post(
      0,
      maker,
      path + "/changes",
      200,
      {
        change: asset ? "dispose" : "return",
        reason_code: "lease_end",
        ...(!asset ? { amount: "52500.00" } : {}),
      },
      { status: "change_pending" },
      2,
    );
    uploaded(change.evidence_asset_id, posts[0]);
    const approval = post(
      1,
      checker,
      path + "/approval",
      200,
      { decision: "approve", reason_code: "checked" },
      { id: key, status: asset ? "disposed" : "refunded", version: 4 },
      3,
    );
    uploaded(approval.external_proof_id, posts[1]);
    assert(text.includes(approval.external_proof_id));
    assert.equal(effects, 1);
    return;
  }
  if (id === "3-cost" || id === "3-approved") {
    const approved = id === "3-approved";
    count(approved ? 3 : 1);
    assert.equal(query.get("tab"), "costs");
    const basis = {
      basis_code: "usage",
      substitute: false,
      shares: [
        { target: "signals", quantity: "2" },
        { target: "portfolio", quantity: null },
      ],
    };
    const made = post(
      0,
      maker,
      "cost-allocations",
      201,
      { ...basis, evidence_asset_id: null },
      { status: "basis_missing" },
      0,
    );
    identifier(made.payable_id);
    if (approved) {
      const key = identifier(posts[0].result.id),
        path = "cost-allocations/" + key;
      basis.shares[1].quantity = "1";
      const fix = post(1, maker, path + "/revision", 200, basis, { id: key, status: "review_pending" }, 1);
      uploaded(fix.evidence_asset_id, posts[1]);
      post(
        2,
        checker,
        path + "/approval",
        200,
        { decision: "approve", reason_code: "basis_checked" },
        { id: key, status: "approved" },
        2,
      );
    }
    return;
  }
  if (id === "3-budget" || id === "3-blocked") {
    count(id === "3-budget" ? 2 : 3);
    const sent = post(
      0,
      maker,
      "budgets",
      201,
      { amount: "100.00", reason_code: "annual" },
      { status: "review_pending" },
      0,
    );
    uploaded(sent.evidence_asset_id, posts[0]);
    const key = identifier(posts[0].result.id);
    post(
      1,
      checker,
      "budgets/" + key + "/approval",
      200,
      { decision: "approve", reason_code: "reviewed" },
      { id: key, status: "active" },
      1,
    );
    if (id === "3-budget") return;
    const denied = post(
      2,
      maker,
      "payment-batches",
      409,
      { planned_payment_date: "2026-12-31" },
      { code: "PAYMENT_OVER_BUDGET" },
      0,
    );
    identifier(denied.payable_ids[0]);
    assert.equal(effects, 0);
    assert.deepEqual(row.submissions, []);
    return;
  }
  assert.equal(query.get("tab"), "batches");
  const replaying = ["3-batch-lost", "3-batch-back"].includes(id);
  const returned = id === "3-returned",
    changed = id === "3-changed",
    account = id === "3-account" || changed;
  const inquired = ["3-inquiry", "3-paid", "3-unexecuted", "3-resent"].includes(id);
  const final = id === "3-paid" || id === "3-resent",
    resend = id === "3-resent" || id === "3-unexecuted";
  const expected = {
    "3-batch-lost": 1,
    "3-batch-back": 2,
    "3-maker": 1,
    "3-account": 1,
    "3-changed": 2,
    "3-returned": 2,
    "3-rail": 2,
    "3-inquiry": 3,
    "3-paid": 4,
    "3-unexecuted": 3,
    "3-resent": 4,
  };
  count(expected[id]);
  const sent = post(
    0,
    maker,
    "payment-batches",
    201,
    { planned_payment_date: "2026-12-31", distinct_from: [] },
    { status: "review_pending", version: 1 },
    0,
    replaying,
  );
  assert.equal(sent.payable_ids.length, 1);
  const payable = identifier(sent.payable_ids[0]);
  const batch = posts[0].result,
    key = identifier(batch.id),
    path = "payment-batches/" + key;
  const instruction = identifier(batch.payment.instruction_key);
  subset(
    batch.payment,
    {
      payable_id: payable,
      attempts: 0,
      account_changed_since_approval: account,
      supplier_version: account ? 2 : 1,
    },
    id,
  );
  if (replaying) {
    assert.equal(effects, 1);
    if (id === "3-batch-back") replay(calls, "/payment-batches", effects);
    return;
  }
  assert.equal(item, key, id + " target");
  assert(text.includes("付款批次 " + key + " · "), id + " batch heading");
  if (id === "3-maker") assert(!text.includes("送出批次決定"));
  if (["3-rail", "3-inquiry"].includes(id)) assert(!/送出批次決定|以原指令重送/.test(text));
  if (account) assert.deepEqual(row.accountVersions, changed ? [2, 3] : [2]);
  let status = "review_pending",
    version = 1;
  if (posts.length >= 2) {
    if (!changed) {
      status = returned ? "returned" : "unknown";
      version = returned ? 2 : 3;
    }
    post(
      1,
      checker,
      path + "/approval",
      changed ? 409 : 200,
      { decision: returned ? "return" : "approve", reason_code: "reviewed" },
      changed ? { code: "PAYMENT_ACCOUNT_CHANGED" } : { id: key, status, version },
      1,
    );
  }
  if (inquired) {
    status = resend ? "repair_required" : "unknown";
    version = 5;
    const body = post(2, checker, path + "/inquiry", 200, {}, { id: key, status, version }, 3);
    assert.deepEqual(body, {});
    subset(
      posts[2].result.payment,
      { instruction_key: instruction, status: resend ? "not_executed" : "unknown", attempts: 1 },
      id,
    );
  }
  if (final) {
    status = "paid";
    version = 7;
    const body = post(
      3,
      checker,
      path + (resend ? "/resubmission" : "/inquiry"),
      200,
      resend ? { payable_id: payable, reason_code: "rail_no_action" } : {},
      { id: key, status, version },
      5,
    );
    if (resend) uploaded(body.evidence_asset_id, posts[3]);
    else assert.deepEqual(body, {});
  }
  const detail = read(path);
  subset(detail, { id: key, status, version }, id + " detail");
  const attempts = returned || account || id === "3-maker" ? 0 : id === "3-resent" ? 2 : 1;
  subset(
    detail.payment,
    {
      instruction_key: instruction,
      payable_id: payable,
      attempts,
      account_changed_since_approval: account,
      ...(final ? { bank_line_ref: resend ? "bank-2" : "bank-77", status: "confirmed" } : {}),
    },
    id + " instruction",
  );
  assert.deepEqual(row.submissions, Array(attempts).fill(instruction), id + " rail");
  assert.equal(effects, attempts);
}
export function original(out, row) {
  const bytes = readFileSync(join(out, row.id + ".png"));
  assert.equal(sha(bytes), row.sha256, row.id + " PNG digest");
  png(bytes);
}

export function inventory(rows) {
  assert.deepEqual(rows.map((r) => r.id).sort(), Object.keys(checks).sort());
}

export function verifyObservations(out, data, expected) {
  assert.deepEqual(data.context, expected, "run binding");
  assert.deepEqual(data.failures, [], "scenario failures");
  assert.equal(data.rows.length, 61, "observation count");
  assert(data.edge && data.ua?.includes("Edg/" + data.edge.split(".")[0] + "."), "Edge version");
  assert.match(data.ua, /Windows NT.*Edg\/\d+/, "Windows Edge UA");
  assert.equal(data.lang, "zh-TW");
  verifyRows(data.rows);
  for (const row of data.rows) original(out, row);
  assert.deepEqual(data.states, states(data.rows), "design recomputation");
  assert.deepEqual(data.batchGaps, batchGaps, "batch gaps");
  assert.deepEqual(data.summary, summary(data.rows, data.states));
  assert.deepEqual(data.summary.design, { passed: 41, failed: 0, not_run: 4 }, "unexpected design gap");
  const gaps = [...data.states.filter((s) => s.status === "not_run"), ...data.batchGaps];
  assert.equal(gaps.length, 6, "known gaps only");
  assert(gaps.every((s) => s.status === "not_run" && s.reason?.trim()), "missing gap reason");
  return gaps;
}

export function verifyRows(rows) {
  inventory(rows);
  for (const [before, after] of [
    ["1-conflict", "1-reapplied"],
    ["3-conflict", "3-compared"],
    ["3-account", "3-changed"],
    ["1-lost", "1-resolved"],
    ["3-batch-lost", "3-batch-back"],
    ["2-export", "2-query"],
    ["2-query", "2-ack"],
    ["2-ack", "2-signed"],
    ["2-rejected", "2-reexport"],
    ["3-rail", "3-inquiry"],
    ["3-inquiry", "3-paid"],
    ["3-unexecuted", "3-resent"],
  ]) {
    const earlier = rows.find((r) => r.id === before).calls;
    const later = rows.find((r) => r.id === after).calls;
    assert.deepEqual(later.slice(0, earlier.length), earlier, before + " continuity");
  }
  for (const row of rows) {
    assert.equal(row.status, "passed", row.id + " observation status");
    behavior(row);
  }
}

export function verify(out, data, expected) {
  verifyObservations(out, data, expected);
  assert(
    data.states.every((s) => s.status === "passed"),
    "required design states missing",
  );
  assert.equal(data.batchGaps.length, 0, "unverified batch operations");
}

export function summary(rows, design) {
  const count = (items) =>
    Object.fromEntries(
      ["passed", "failed", "not_run"].map((status) => [
        status,
        items.filter((r) => r.status === status).length,
      ]),
    );
  return { observations: count(rows), design: count(design) };
}

export async function bundle() {
  const root = resolve("apps/admin"),
    require = createRequire(join(root, "package.json"));
  const entry = "ledger-entry.js";
  const [result] = await require("vite").build({
    root,
    configFile: false,
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [
      {
        name: "ledger-mount",
        resolveId(id) {
          if (id.endsWith(entry)) return join(root, "ledger-entry.js").replaceAll("\\", "/");
        },
        load(id) {
          if (id.endsWith("/ledger-entry.js"))
            return `
          import {createRoot} from "react-dom/client";
          import {createElement} from "react";
          import "./src/styles.css";
          import {FinanceReconciliationScreen,FinanceCloseScreen,FinanceExpenditureScreen} from "./src/screens/finance.tsx";
          window.mount = ({index,identity,path,search})=>{
            const screen=[FinanceReconciliationScreen,FinanceCloseScreen,FinanceExpenditureScreen][index];
            createRoot(document.querySelector("main")).render(createElement(screen,{
              fetcher:window.fetch.bind(window),identity,path,template:path,search
            }));
          };`;
        },
      },
    ],
    build: { write: false, lib: { entry, formats: ["iife"], name: "ledger" } },
  });
  return {
    require,
    script: result.output.find((x) => x.type === "chunk").code,
    css: result.output.find((x) => x.fileName.endsWith(".css")).source,
  };
}

export function bridge() {
  const child = spawn(
    process.env.LEDGER_PYTHON ?? (process.platform === "win32" ? "python" : "python3"),
    ["-B", "-u", fileURLToPath(new URL("./run_ledger.py", import.meta.url)), "bridge"],
    {
      stdio: ["pipe", "pipe", "inherit"],
    },
  );
  const closed = once(child, "close");
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let pending = Promise.resolve();
  function rpc(message) {
    return (pending = pending.then(async () => {
      child.stdin.write(JSON.stringify(message) + "\n");
      const line = await lines.next();
      assert(!line.done, "ledger_bridge exited");
      return JSON.parse(line.value);
    }));
  }
  return {
    rpc,
    async close() {
      child.stdin.end();
      assert.equal((await closed)[0], 0);
    },
  };
}

async function capture(out, context) {
  assert.equal(process.platform, "win32");
  const { require, script, css } = await bundle();
  const { chromium } = require("playwright");
  const browser = await chromium.launch({ channel: "msedge", headless: false });
  const bridgeHost = bridge(),
    { rpc } = bridgeHost;
  const data = { context, rows: [], failures: [], edge: browser.version() };
  const save = () => {
    data.states = states(data.rows);
    data.batchGaps = batchGaps;
    data.summary = summary(data.rows, data.states);
    writeFileSync(join(out, "results.json"), JSON.stringify(data, null, 2));
  };
  async function scenario(n, name, run) {
    const page = await browser.newPage({
      locale: "zh-TW",
      viewport: { width: 1440, height: 900 },
      deviceScaleFactor: 1,
    });
    page.setDefaultTimeout(7000);
    const calls = [],
      errors = [];
    let actor, drop, hold, release, people, search;
    // The document can already be idle when a later form starts its request.
    // Wait through the response and React's follow-up reads before switching identities.
    const pending = new Set();
    page.on("request", (request) => pending.add(request));
    page.on("requestfinished", (request) => pending.delete(request));
    page.on("requestfailed", (request) => pending.delete(request));
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("dialog", (d) => d.accept());
    const button = (label, scope = page) => scope.getByRole("button", { name: label, exact: true });
    const field = (key, scope = page) => scope.locator('[name="' + key + '"]');
    const wait = async () => {
      const deadline = Date.now() + 7000;
      let idleFrames = 0;
      while (idleFrames < 3) {
        assert(Date.now() < deadline, name + " did not settle");
        await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => done())));
        idleFrames = pending.size ? 0 : idleFrames + 1;
      }
      assert.deepEqual(errors, []);
    };
    const click = async (label, scope) => {
      await button(label, scope).click();
      await wait();
    };
    const fill = async (values, scope) => {
      for (const [key, value] of Object.entries(values)) {
        const el = field(key, scope);
        if ((await el.evaluate((e) => e.tagName)) === "SELECT") await el.selectOption(value);
        else await el.fill(value);
      }
    };
    const open = async (who, query = "", pause = false) => {
      actor = who;
      search = query;
      await page.goto("about:blank");
      const path = "/finance/" + routes[n - 1];
      if (pause)
        hold = new Promise((done) => {
          release = done;
        });
      await page.goto("https://synthetic.invalid/admin/#" + path + "?" + query);
      await page.addStyleTag({ content: css });
      await page.addScriptTag({ content: script });
      const { authorization, ...identity } = people[who];
      await page.evaluate((args) => window.mount(args), { index: n - 1, identity, path, search });
      if (pause) await page.getByText("載入中…", { exact: true }).first().waitFor();
      else await wait();
    };
    const shot = async (label, effects, focus, extra = {}) => {
      const id = n + "-" + label;
      const scope = scopeFor(id);
      const target = observationTarget(page, id, focus);
      await target.waitFor();
      const anchor = focus ? target.getByText(focus, { exact: false }).first() : target;
      await anchor.scrollIntoViewIfNeeded();
      assert.equal(await page.locator("html").getAttribute("lang"), "zh-TW");
      const text = await target.evaluate(visibleText);
      const bytes = await page.screenshot({ path: join(out, id + ".png"), fullPage: false });
      const row = {
        id,
        actor,
        search,
        scope,
        ...extra,
        text,
        effects,
        calls: structuredClone(calls),
        sha256: sha(bytes),
        status: "failed",
      };
      data.rows.push(row);
      behavior(row);
      row.status = "passed";
      save();
    };
    const api = async (path, body, version, who = checker) => {
      const headers = { Authorization: people[who].authorization, "Content-Type": "application/json" };
      if (body)
        Object.assign(headers, {
          "Idempotency-Key": "setup-" + randomUUID(),
          "If-Match": '"' + version + '"',
        });
      const r = await rpc({
        method: body ? "POST" : "GET",
        path: base + path,
        headers,
        body: JSON.stringify(body),
      });
      assert(r.status >= 200 && r.status < 300, path + " " + r.status);
      return body ? r.body : r.body.items;
    };
    try {
      const world = await rpc({ start: true });
      const identities = await rpc({ method: "GET", path: "/internal/platform/dev-identities", headers: {} });
      people = Object.fromEntries(identities.body.items.map((p) => [p.key, p]));
      await page.route("**/*", async (route) => {
        try {
          const req = route.request(),
            url = new URL(req.url());
          assert.equal(url.origin, "https://synthetic.invalid");
          if (url.pathname === "/admin/")
            return await route.fulfill({
              contentType: "text/html",
              body: '<!doctype html><html lang="zh-TW"><meta charset="utf-8"><main></main></html>',
            });
          if (url.pathname === "/favicon.ico") return await route.abort();
          assert(
            url.pathname.startsWith(base) || url.pathname === "/internal/platform/world/assets",
            url.pathname,
          );
          if (hold) await hold;
          const method = req.method(),
            path = url.pathname + url.search,
            headers = req.headers(),
            body = req.postData() ?? undefined;
          const answer = await rpc({
            method,
            path,
            body,
            headers: { ...headers, Authorization: people[actor].authorization },
          });
          const lost = !!drop?.(method, path);
          if (lost) drop = null;
          calls.push({
            actor,
            method,
            path,
            key: headers["idempotency-key"],
            version: headers["if-match"],
            body,
            status: answer.status,
            result: outcome(answer.body),
            lost,
          });
          if (lost) return await route.abort("failed");
          await route.fulfill({
            status: answer.status,
            json: answer.body,
            headers: Object.fromEntries(
              ["etag", "idempotency-replayed"]
                .filter((k) => answer.headers[k])
                .map((k) => [k, answer.headers[k]]),
            ),
          });
        } catch (e) {
          errors.push(String(e));
          await route.abort().catch(() => {});
        }
      });
      data.ua = await page.evaluate(() => navigator.userAgent);
      data.lang = await page.evaluate(() => navigator.language);
      await run({
        world,
        makerId: people[maker].actor_id,
        proof: async () => {
          const r = await rpc({
            method: "POST",
            path: assetPath,
            headers: { Authorization: people[maker].authorization, "Content-Type": "application/json" },
            body: JSON.stringify({ label: "setup", classification: "internal" }),
          });
          assert.equal(r.status, 201);
          return r.body.asset_id;
        },
        page,
        api,
        button,
        click,
        field,
        fill,
        open,
        shot,
        wait,
        calls,
        drop: (fn) => {
          drop = fn;
        },
        resume: async () => {
          release();
          hold = null;
          await wait();
        },
      });
      assert.deepEqual(errors, []);
    } catch (e) {
      console.error(name, e);
      const failure = { name, error: String(e), calls, errors };
      data.failures.push(failure);
      try {
        const file = "failed-" + name + ".png";
        failure.sha256 = sha(await page.screenshot({ path: join(out, file) }));
        failure.file = file;
      } catch (error) {
        failure.screenshotError = String(error);
      }
    } finally {
      release?.();
      await page.close();
      save();
    }
  }
  try {
    await scenarios(scenario, rpc);
    for (const id of Object.keys(checks)) {
      if (!data.rows.some((r) => r.id === id))
        data.rows.push({ id, status: "not_run", reason: "see scenario failures" });
    }
    save();
  } finally {
    await browser.close();
    await bridgeHost.close();
  }
}

export async function scenarios(scenario, rpc) {
  const period = "period=" + periodKey;
  const dates = { start: "2026-01-01", end: "2026-02-01", policy };
  const proof = "登錄合成附件";
  const form = (button, label) => button(label).locator("xpath=ancestor::form");
  for (const n of [1, 2, 3]) {
    await scenario(n, "list-" + n, async (u) => {
      const list = lists[n - 1];
      u.drop((m, path) => path.startsWith(base + list + "?"));
      await u.open(maker, n === 3 ? "tab=budgets" : "", true);
      await u.shot("loading");
      await u.resume();
      await u.shot("error");
      await u.click(
        "重新整理",
        u.page
          .locator("section")
          .filter({ has: u.page.locator('[role="alert"]') })
          .last(),
      );
      await u.shot("empty");
    });
    await scenario(n, "denied-" + n, async (u) => {
      await u.open("sales");
      await u.shot("denied", 0);
    });
  }
  for (const payer of [true, false])
    await scenario(1, payer ? "third-party" : "amount-mismatch", async (u) => {
      await rpc({ receipt: payer ? "1050" : "1000", payer });
      const [item] = await u.api("reconciliation-items");
      await u.open(checker, "item=" + item.id);
      if (payer) return u.shot("payer", 0, "核實前不入帳");
      await u.fill({ decision: "match", reason: "try_match" });
      await u.click(proof);
      await u.click("提交處理決定");
      await u.shot(
        "cross",
        (await u.api("reconciliation-items"))[0].version - item.version,
        "reconciliation_payment_mismatch",
      );
    });
  for (const conflict of [false, true])
    await scenario(1, conflict ? "competition" : "resolution", async (u) => {
      await rpc({ receipt: conflict ? "1100" : "1000" });
      const [row] = await u.api("reconciliation-items"),
        query = "item=" + row.id;
      const submit = "提交處理決定";
      if (!conflict) {
        await u.open(maker, query);
        assert.equal(await u.button(submit).count(), 0);
        await u.shot("pending", 0, "待銀行結算");
      }
      await u.open(checker, query);
      if (!conflict) await required(u, submit);
      await u.fill({ decision: "reject", reason: "verify_original" });
      await u.click(proof);
      if (conflict) await rpc({ decide: "reject" });
      else u.drop((m, path) => path.endsWith("/resolution"));
      await u.click(submit);
      if (conflict) {
        await u.click("比較差異");
        assert.equal(await u.field("reason").inputValue(), "verify_original");
        await u.shot("conflict", 0, "competing_review");
        await u.click("重新套入仍有效內容");
        await u.click(submit);
        const [updated] = await u.api("reconciliation-items");
        assert.equal(updated.version, 3);
        await u.shot("reapplied", updated.version - 2, "第 3 版");
      } else {
        assert(await u.button(submit).isDisabled());
        const [saved] = await u.api("reconciliation-items");
        assert.equal(saved.reason_code, "verify_original");
        await u.shot("lost", saved.version - row.version, "不可重送");
        await u.click("查詢原筆");
        assert.deepEqual(await u.api("reconciliation-items"), [saved]);
        await u.shot("resolved", saved.version - row.version);
      }
    });
  await scenario(2, "period-order", async (u) => {
    await u.open(maker);
    await u.fill({ ...dates, start: "2026-03-01" });
    await u.click("試算並送核");
    await u.shot("cross", (await u.api("period-closes")).length, "validation_failed");
  });
  await scenario(2, "policy", async (u) => {
    await u.open(maker);
    await u.fill({ start: dates.start, end: dates.end });
    await required(u, "試算並送核");
    await u.fill({ ...dates, policy: "not-approved" });
    await u.click("試算並送核");
    await u.shot("policy", (await u.api("period-closes")).length);
  });
  for (const reject of [false, true])
    await scenario(2, reject ? "return-run" : "recognition", async (u) => {
      const { invoice } = await rpc({ receipt: "1050", ended: "2026-01-16T00:00:00Z" });
      await u.open(maker);
      await u.fill(dates);
      await u.click("試算並送核");
      if (!reject) {
        await u.open(maker, period);
        assert.equal(await u.button("送出認列覆核").count(), 0);
        await u.shot("self", 0, "分錄預覽");
      }
      await u.open(checker, period);
      const label = "送出認列覆核",
        scope = form(u.button, label);
      if (!reject) {
        assert((await u.page.locator("article").textContent()).includes(invoice));
        await u.shot("terminated", undefined, "終止生效");
        await u.shot("review", undefined, "分錄預覽");
      }
      await u.fill({ decision: reject ? "reject" : "approve", reason: "reviewed" }, scope);
      await u.click(proof, scope);
      await u.click(label);
      await u.shot(reject ? "returned" : "posted", undefined, reject ? "已退回" : "借貸相符");
    });
  await scenario(2, "adjustment", async (u) => {
    await rpc({ closed: true });
    await u.open(maker, period);
    await u.shot("locked", undefined, "原期間已鎖定");
    const label = "送核關帳後補認列",
      scope = form(u.button, label);
    await u.fill({ policy: dates.policy, reason: "late_invoice" }, scope);
    await u.click(proof, scope);
    await u.click(label);
    await u.shot("adjust", undefined, "分錄預覽");
    await u.open(checker, period);
    const review = "送出認列覆核",
      reviewForm = form(u.button, review);
    await u.fill({ date: "2026-02-03", reason: "verified" }, reviewForm);
    await u.click(proof, reviewForm);
    await u.click(review);
    await u.shot("restated", undefined, "調整 1000 TWD");
  });
  for (const rejected of [true, false])
    await scenario(2, rejected ? "reexport" : "export", async (u) => {
      const { journals, tax } = await rpc({ posted: true });
      await u.open(maker, period);
      const send = "匯出 " + journals.length + " 筆分錄";
      await u.fill({ accounts: "synthetic-accounts", tax }, form(u.button, send));
      await u.click(send);
      const [batch] = await u.api("accounting-exports");
      assert.equal(await u.button(send).count(), 0);
      if (rejected) {
        const failed = await rpc({ reject_export: batch.id, journals });
        assert.equal(failed.state, "failed");
        await u.click(batch.id);
        await u.shot("rejected", (await u.api("accounting-exports")).length, "會計拒收");
        await u.fill({ accounts: "synthetic-accounts", tax }, form(u.button, send));
        await u.click(send);
        const batches = await u.api("accounting-exports");
        const again = batches.find((r) => r.id !== batch.id);
        await u.shot("reexport", batches.length, again.id);
        return;
      }
      await u.shot("export", (await u.api("accounting-exports")).length, "外部接收結果未知");
      await u.click(batch.id);
      const detail = u.page.locator('[aria-label="匯出批次明細"]');
      await u.click("查詢原筆", detail);
      await u.shot("query", (await u.api("accounting-exports")).length, "相同分錄不會重新匯出");
      const receipt = await rpc({ accept_export: batch.id, journals });
      await u.click("查詢原筆", detail);
      assert((await detail.textContent()).includes(receipt.acknowledgement_ref));
      const batches = await u.api("accounting-exports");
      assert.deepEqual(batches, [receipt]);
      await u.shot("ack", batches.length, "待覆核關帳版本");
      await u.open(checker, period);
      const label = "核准並鎖定關帳版本",
        sign = form(u.button, label);
      await u.fill({ reason: "checked" }, sign);
      await u.click(proof, sign);
      await u.click(label, sign);
      await u.shot("signed", (await u.api("accounting-exports")).length, "原期間已鎖定");
    });
  await spending(scenario, rpc);
}
async function required(u, label) {
  const submit = u.button(label).first();
  await submit.evaluate((button) => {
    button.form.addEventListener(
      "invalid",
      (event) => {
        const field = event.target;
        button.validation = {
          event: event.type,
          name: field.name,
          validationMessage: field.validationMessage,
          valueMissing: field.validity.valueMissing,
        };
      },
      { capture: true, once: true },
    );
  });
  await submit.click();
  const validation = await submit.evaluate((button) => button.validation);
  await u.wait();
  await u.shot("required", 0, undefined, { validation });
}

async function spending(scenario, rpc) {
  await scenario(3, "voucher", async (u) => {
    await u.open(maker);
    await required(u, "建立請款草稿");
    const card = u.page.locator("article").first();
    await u.fill({ purpose: "合成資料授權" }, card);
    await u.click("建立請款草稿", card);
    const [p] = await u.api("payables");
    assert.equal(p.purpose, "合成資料授權");
    await u.open(maker, "item=" + p.payable_id);
    await u.shot("draft", (await u.api("payables")).length);
  });
  async function approved(u, index) {
    const voucher = (await u.api("payable-vouchers")).find((r) => r.voucher_id === u.world.vouchers[index]);
    const p = await u.api(
      "payables",
      { voucher_id: voucher.voucher_id, voucher_version: 1, purpose: "合成用途 " + index },
      0,
      maker,
    );
    const path = "payables/" + p.payable_id;
    await u.api(
      path + "/verification",
      { voucher_version: 1, acceptance_id: voucher.acceptance.acceptance_id, acceptance_version: 1 },
      1,
      maker,
    );
    await u.api(path + "/submission", {}, 2, maker);
    await u.api(path + "/approval", {}, 3);
    return p.payable_id;
  }
  await scenario(3, "duplicate", async (u) => {
    // Keep the original list open while a second session pays the same voucher.
    await u.open(maker);
    const card = u.page.locator("article").filter({ hasText: "data ·" });
    await u.fill({ purpose: "舊頁再次請款" }, card);
    const id = await approved(u, 0);
    const batch = await u.api(
      "payment-batches",
      { payable_ids: [id], planned_payment_date: "2026-12-31" },
      0,
      maker,
    );
    await u.api(
      "payment-batches/" + batch.id + "/approval",
      { decision: "approve", reason_code: "reviewed" },
      1,
    );
    await u.click("建立請款草稿", card);
    const originals = await u.api("payables");
    assert.equal(originals[0].payable_id, id);
    await u.shot("duplicate", originals.length, "PAYABLE_DUPLICATE_VOUCHER");
    await u.open(maker, "item=" + id);
    const link = await u.page.getByRole("link", { name: "原批次", exact: true }).first().getAttribute("href");
    assert(link.endsWith("item=" + batch.id));
    await u.shot("original", (await u.api("payment-batches")).length, undefined, { originalBatch: batch.id });
  });
  await scenario(3, "budget", async (u) => {
    const id = await approved(u, 0);
    const [p] = await u.api("payables");
    await u.open(maker, "tab=budgets");
    await u.fill({
      center: p.cost_center,
      category: p.expense_category,
      start: p.period_start,
      end: p.period_end,
      amount: "100.00",
      reason: "annual",
    });
    await u.click("登錄合成附件");
    await u.click("送核預算");
    await u.open(checker, "tab=budgets");
    await u.fill({ reason: "reviewed" });
    await u.click("送出覆核決定");
    await u.shot("budget");
    await u.open(maker, "tab=batches");
    await u.field("pay:" + id).check();
    await u.fill({ date: "2026-12-31" });
    await u.click("建立付款批次並送覆核");
    const { submissions } = await rpc({ rail: { status: "unknown" } });
    assert.equal(submissions.length, 0);
    await u.shot("blocked", (await u.api("payment-batches")).length, "PAYMENT_OVER_BUDGET", { submissions });
  });
  await scenario(3, "budget-order", async (u) => {
    await u.open(maker, "tab=budgets");
    await u.fill({
      center: "research",
      category: "data",
      start: "2026-02-01",
      end: "2026-01-01",
      amount: "100.00",
      reason: "annual",
    });
    await u.click("登錄合成附件");
    await u.click("送核預算");
    await u.shot("cross", (await u.api("budgets")).length, "SPENDING_INPUT_INVALID");
  });
  await scenario(3, "stale-payable", async (u) => {
    const [v] = await u.api("payable-vouchers");
    const p = await u.api(
      "payables",
      { voucher_id: v.voucher_id, voucher_version: 1, purpose: "合成競爭" },
      0,
      maker,
    );
    await u.open(maker, "item=" + p.payable_id);
    const verification = {
      voucher_version: 1,
      acceptance_id: v.acceptance.acceptance_id,
      acceptance_version: 1,
    };
    await u.page.getByLabel("驗收 ID", { exact: true }).fill(verification.acceptance_id);
    await u.page.getByLabel("驗收版次", { exact: true }).fill("1");
    await u.api("payables/" + p.payable_id + "/verification", verification, 1, maker);
    await u.click("核對憑證與驗收");
    await u.shot("conflict", 0, "應付案件已變版");
    await u.click("查詢原筆");
    assert.equal(await u.button("送核請款").count(), 0);
    await u.click("比較差異");
    await u.shot("compared", 0, "請依上方最新原件重新判斷");
  });
  for (const asset of [true, false])
    await scenario(3, asset ? "asset" : "deposit", async (u) => {
      const kind = asset ? "assets" : "deposits",
        tab = "tab=" + kind;
      const made = await u.api(
        kind,
        {
          payable_id: await approved(u, 2),
          name: asset ? "合成資產" : "合成保證金",
          custodian_id: u.makerId,
          ...(asset ? { useful_life_months: null } : { maturity_date: "2027-01-31" }),
          reason_code: "register",
          evidence_asset_id: await u.proof(),
        },
        0,
        maker,
      );
      await u.api(kind + "/" + made.id + "/approval", { decision: "approve", reason_code: "reviewed" }, 1);
      await u.open(maker, tab);
      const card = u.page.locator("article").first();
      await card.getByText("申請異動").click();
      if (asset) await card.locator("select").selectOption("dispose");
      await u.fill({ reason: "lease_end", ...(!asset ? { amount: "52500.00" } : {}) }, card);
      await u.click("登錄合成附件", card);
      await u.click("送核異動", card);
      await u.open(checker, tab);
      await u.fill({ reason: "checked" }, card);
      await u.click("登錄合成附件", card);
      await u.click("送出覆核決定", card);
      await card.getByText("歷次事件").click();
      const [final] = await u.api(kind);
      await u.shot(
        asset ? "disposed" : "refunded",
        final.events.filter((e) => e.action === (asset ? "dispose" : "return") && e.decision === "approve")
          .length,
        "外部證明",
      );
    });
  for (const mode of ["lost", "return", "rail", "resend", "account"])
    await scenario(3, mode, async (u) => {
      const id = await approved(u, 2);
      const [p] = await u.api("payables");
      const accountVersions = [];
      const rotate = async () =>
        accountVersions.push((await rpc({ change_account: p.supplier_id })).supplier_version);
      if (mode === "account") await rotate();
      await u.open(maker, "tab=batches");
      await u.field("pay:" + id).check();
      await u.fill({ date: "2026-12-31" });
      const create = "建立付款批次並送覆核",
        decide = "送出批次決定";
      if (mode === "lost") u.drop((method) => method === "POST");
      await u.click(create);
      if (mode === "lost") {
        assert(await u.button(create).isDisabled());
        await u.shot("batch-lost", (await u.api("payment-batches")).length, "不可重送");
        await u.click("查詢原筆");
        assert.equal(await u.page.locator('[data-state="unknown"]').count(), 0);
        await u.shot("batch-back", (await u.api("payment-batches")).length);
        return;
      }
      const [batch] = await u.api("payment-batches"),
        search = "tab=batches&item=" + batch.id;
      if (mode === "rail") {
        await u.open(maker, search);
        assert.equal(await u.button(decide).count(), 0);
        await u.shot("maker", 0, "等待非製單人", await rpc({ rail: { status: "unknown" } }));
      }
      await u.open(checker, search);
      if (mode === "account") {
        await u.shot("account", 0, "核准後帳戶已變更", {
          accountVersions: [...accountVersions],
          ...(await rpc({ rail: { status: "unknown" } })),
        });
        await rotate();
      }
      await u.fill({ decision: mode === "return" ? "return" : "approve", reason: "reviewed" });
      await u.click(decide);
      if (mode === "account") {
        const { submissions } = await rpc({ rail: { status: "unknown" } });
        await u.shot("changed", submissions.length, "PAYMENT_ACCOUNT_CHANGED", {
          submissions,
          accountVersions,
        });
        return;
      }
      if (mode === "return") {
        const { submissions } = await rpc({ rail: { status: "unknown" } });
        assert.equal(submissions.length, 0);
        await u.shot("returned", submissions.length, "已退回", { submissions });
        return;
      }
      assert.equal((await u.button(decide).count()) + (await u.button("以原指令重送").count()), 0);
      if (mode === "resend") {
        const first = await rpc({ rail: { status: "not_executed" } });
        await u.click("查原出款");
        await u.shot("unexecuted", first.submissions.length, "確認未執行", first);
        await u.fill({ reason: "rail_no_action" });
        await u.click("登錄合成附件");
        await rpc({
          rail: { status: "confirmed", reference: "r-2", bank_line_ref: "bank-2", settled_on: "2026-12-31" },
        });
        await u.click("以原指令重送");
        const after = await rpc({ rail: { status: "unknown" } });
        await u.shot("resent", after.submissions.length, "銀行 bank-2", after);
        return;
      }
      const rail = await rpc({ rail: { status: "unknown" } });
      await u.shot("rail", rail.submissions.length, "不可再次付款", rail);
      await u.click("查原出款");
      const confirmed = {
        status: "confirmed",
        reference: "r-1",
        bank_line_ref: "bank-77",
        settled_on: "2026-12-31",
      };
      const first = await rpc({ rail: confirmed });
      assert.equal(first.submissions.length, 1);
      await u.shot("inquiry", first.submissions.length, "不可再次付款", first);
      await u.click("查原出款");
      const after = await rpc({ rail: confirmed });
      assert.deepEqual(first.submissions, after.submissions);
      await u.shot("paid", after.submissions.length, "銀行 bank-77", after);
    });
  await scenario(3, "cost", async (u) => {
    const id = await approved(u, 0);
    await u.open(maker, "tab=costs");
    await u.page.locator("select").last().selectOption(id);
    await u.fill({ basis: "usage", target0: "signals", quantity0: "2", target1: "portfolio" });
    await u.click("建立分攤並送核");
    await u.shot("cost", undefined, "待歸集，缺依據");
    const card = u.page.locator("article").first();
    await card.getByText("補來源並重算").click();
    await u.fill({ quantity1: "1" }, card);
    await u.click("登錄合成附件", card);
    await u.click("另立方法版本", card);
    assert.match(await card.textContent(), /8000.00 TWD.*4000.00 TWD/);
    await u.open(checker, "tab=costs");
    await u.fill({ reason: "basis_checked" });
    await u.click("送出分攤決定");
    await u.shot("approved", undefined, "歷次方法");
  });
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const [action, out, context] = process.argv.slice(2);
  if (action === "capture") await capture(out, JSON.parse(context));
  else if (action === "bundle") {
    const { script, css } = await bundle();
    assert(css.length && script.includes("window.mount"));
    assert(!script.includes("process.env.NODE_ENV"));
  } else {
    const data = JSON.parse(readFileSync(join(out, "results.json")));
    if (action === "integrity") {
      console.log(JSON.stringify(verifyObservations(out, data, JSON.parse(context))));
    } else {
      assert.equal(action, "verify");
      verify(out, data, JSON.parse(context));
    }
  }
}
