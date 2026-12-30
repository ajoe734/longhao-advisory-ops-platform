// UI-02 / UI-04 → UI-08 in the production App. Only HTTP responses are synthetic.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { cpSync, mkdtempSync, rmSync, symlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test, { after } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

// SERVICE owns the live screen. Build the real caller with its proposed change in
// an isolated admin tree. After integration the reverse check accepts that exact change.
const root = mkdtempSync(join(tmpdir(), "matching-ui-"));
after(() => rmSync(root, { recursive: true, force: true }));
const source = fileURLToPath(new URL("../../../apps/admin/", import.meta.url));
const admin = join(root, "apps/admin");
for (const name of ["src", "tests/matching-host.mjs", "index.html", "package.json", "vite.config.ts", "tsconfig.app.json"]) {
  cpSync(join(source, name), join(admin, name), { recursive: true });
}
symlinkSync(join(source, "node_modules"), join(admin, "node_modules"), "junction");
const patch = fileURLToPath(new URL("./handoff/revocation-host.patch", import.meta.url));
const apply = (...args) => execFileSync("git", ["apply", ...args, patch], { cwd: root, stdio: "pipe" });
// A live-host run must never repair the checkout before testing it.
if (process.env.MATCHING_LIVE_HOST === "1") {
  console.info("Testing the checked-out screen without applying the SERVICE patch");
} else {
  try {
    apply("--whitespace=error");
    console.info("Testing the proposed SERVICE patch in an isolated copy");
  } catch {
    apply("--reverse", "--check");
    console.info("Testing the checked-out screen with the SERVICE change already present");
  }
}
if (process.env.MATCHING_CHECK_TYPES === "1") {
  execFileSync(process.execPath, ["node_modules/typescript/bin/tsc", "-p", "tsconfig.app.json",
    "--noEmit", "--tsBuildInfoFile", join(root, "app.tsbuildinfo")], { cwd: admin, stdio: "inherit" });
}
const { button, customer, noMatch, other, path, receipt, record, startMatching, until } =
  await import(pathToFileURL(join(admin, "tests/matching-host.mjs")));

const application = "00000000-0000-0000-0000-00000000002a";
const original = { id: noMatch.assessment_ref, customer_id: customer, application_id: application,
  tenant_id: "00000000-0000-0000-0000-000000000001", kyc_submission_id: "00000000-0000-0000-0000-00000000003a",
  version: 2, state: "suitable", questionnaire_version: "questionnaire-a", rule_version: "rules-a",
  conditions: ["合成原案條件"], allowed_actions: ["assess_suitability"], assessed_at: noMatch.evaluated_at };
const route = "/suitability/assessments/" + original.id;
const detail = "/api/v1/suitability-assessments/" + original.id;
const matching = path(customer);
const draft = "限原案的合成判斷";
const denied = (status = 403) => Response.json({ status, code: "forbidden", correlation_id: "synthetic-revoked" },
  { status, headers: { "X-Correlation-Id": "synthetic-revoked" } });
const assessment = (fields = {}, etag = '"2"') => Response.json({ ...original, ...fields }, { headers: { ETag: etag } });

function start(t, respond, hash = route) {
  const ui = startMatching(t, request => {
    const reply = respond(request);
    if (reply !== undefined) return reply;
    const { url, method } = request;
    if (method !== "GET") return denied();
    if (url === "/api/v1/customers/" + customer + "/360") return Response.json({
      customer: { id: customer, tenant_id: original.tenant_id, display_name: "合成甲",
        version: 1, allowed_actions: [], updated_at: original.assessed_at },
      sources: [{ source: "profile", source_status: "available", items: [{ assessment_id: original.id }] }],
    });
    if (url === "/api/v1/applications/" + application + "/suitability-assessments") return Response.json({ items: [original] });
    if (url === detail) return assessment();
    if (url === matching) return Response.json(noMatch);
    if (url === matching + "/clarification") return Response.json(record);
    return denied();
  }, { hash });
  const find = label => ui.panel() && button(ui.panel(), label);
  const ready = (label = "請求釐清") => until(() => find(label) && !find(label).disabled);
  return { ...ui, find, ready };
}

function hidden(ui, ...sensitive) {
  const { document } = ui;
  assert.ok(!document.querySelector("#conditions, .m03-stack, dialog[open], #evaluation-facts-title"));
  assert.equal(ui.panel().querySelector("form, input, textarea, select, a"), null);
  assert.ok(!ui.find("以原鍵重播") && !ui.find("請求釐清") && !ui.find("重新評估"));
  const values = [...document.querySelectorAll("input, textarea, select")].map(field => field.value);
  const attrs = [...document.body.querySelectorAll("*")].flatMap(el => [...el.attributes].map(attr => attr.value));
  for (const value of [customer, other, original.id, original.questionnaire_version, original.rule_version,
    ...original.conditions, noMatch.profile_version, noMatch.candidates[0].name, draft, ...sensitive]) {
    assert.ok(!document.body.textContent.includes(value), "case text");
    assert.ok(!attrs.some(attr => attr.includes(value)), "case attribute");
    assert.ok(!values.some(input => input.includes(value)), "case input value");
  }
}

async function refused(ui, ...sensitive) {
  await until(() => ui.panel()?.querySelector('[data-state="denied"]'));
  assert.match(ui.panel().textContent, /無權限或找不到評估/);
  assert.ok(ui.panel().textContent.includes("synthetic-revoked"));
  hidden(ui, ...sensitive);
}

for (const source of ["360", "申請"]) {
  test(source + " → S03.1 拒絕後隱藏原案與草稿，重新讀取評估及匹配後才顯示", async t => {
    const retry = Promise.withResolvers();
    let reads = 0;
    const ui = start(t, ({ url }) => {
      if (url === matching) {
        if (++reads === 2) return denied();
        if (reads === 3) return retry.promise;
      }
      if (url === detail && reads === 2) return assessment({ conditions: ["重新取得的合成條件"] });
    }, source === "360" ? "/customers/" + customer : "/applications/" + application);
    assert.equal(ui.document.documentElement.lang, "zh-Hant");
    assert.deepEqual([ui.window.innerWidth, ui.window.innerHeight], [1440, 900]);
    const open = async label => {
      await until(() => button(ui.document, label));
      button(ui.document, label).click();
    };
    if (source === "申請") await open("處理公司承接決定");
    await open(source === "360" ? "開啟適合度評估" : "查看評估");
    await ui.ready();
    assert.ok(ui.document.querySelector("#conditions") && ui.panel().querySelector("input").value === customer);
    await ui.judge("explain", draft);
    button(ui.dialog(), "關閉").click();
    await until(() => !ui.dialog());
    ui.find("查詢").click();
    await refused(ui);
    const before = ui.requests.length;
    ui.find("查詢").click();
    await until(() => reads === 3);
    assert.deepEqual(ui.requests.slice(before).map(r => r.url), [detail, matching]);
    hidden(ui);
    retry.resolve(Response.json(noMatch));
    await ui.ready();
    assert.equal(ui.panel().querySelector("input").value, customer);
    assert.ok(ui.document.body.textContent.includes("重新取得的合成條件"));
    assert.equal((await ui.open()).querySelector("textarea").value, "");
    assert.equal(ui.posts().length, 0);
  });
}

for (const legacy of [true, false]) {
  test((legacy ? "固定歷史的未決釐清" : "重評回應遺失") + " → 預查拒絕、復權查原筆、明示重播前再預查", async t => {
    const scope = JSON.stringify(["portfolio-matching:v1", "reviewer", matching]);
    const old = { ...noMatch, stale: true, reason: "evaluation_stale" };
    const current = { ...noMatch, assessment_ref: other, version: 12, evaluation_version: 5 };
    const history = matching + "?evaluation_version=" + (legacy ? 3 : 4);
    const prior = legacy ? { ...noMatch, evaluation_version: 3, version: 10 } : noMatch;
    let blocked = false;
    const ui = start(t, ({ url, method }) => {
      if (method === "POST") {
        if (!legacy && ui.posts().length === 1) throw new TypeError("lost response");
        return receipt(legacy ? { ...prior, version: 11, clarification_requested: true } : current, "true");
      }
      if (blocked && url === (legacy ? history : matching)) return denied();
      if (url === matching) return Response.json(legacy || ui.posts().length ? current : old);
      if (url === history) return Response.json(prior);
      if (url === matching + "/clarification") return Response.json({ ...record, stale: true });
    });
    let key = "portfolio-matching:00000000-0000-0000-0000-0000000000de";
    if (legacy) {
      ui.window.sessionStorage.setItem(scope, JSON.stringify({ scope, key, kind: "unknown",
        action: "request_clarification", sent: noMatch.evaluated_at, evaluation: 3, version: 10 }));
    } else {
      await ui.ready("重新評估");
      ui.find("重新評估").click();
      await ui.ready("查詢原筆");
      key = ui.posts()[0].headers.get("Idempotency-Key");
      ui.find("查詢原筆").click();
    }
    const count = legacy ? 0 : 1;
    await ui.ready("以原鍵重播");
    blocked = true;
    ui.find("以原鍵重播").click();
    await refused(ui, key);
    assert.equal(ui.posts().length, count);
    assert.equal(ui.window.sessionStorage.length, 1);
    blocked = false;
    const before = ui.requests.length;
    ui.find("查詢").click();
    await ui.ready("以原鍵重播");
    assert.deepEqual(ui.requests.slice(before).map(r => r.url), [detail, matching, history]);
    assert.equal(ui.posts().length, count);
    assert.ok(ui.panel().textContent.includes(key));
    ui.find("以原鍵重播").click();
    await until(() => ui.panel().textContent.includes("已核對原命令收據"));
    assert.deepEqual(ui.requests.slice(before + 3).map(r => r.url), [matching, history, matching + "/evaluations"]);
    assert.equal(ui.posts().length, count + 1);
    for (const post of ui.posts()) {
      assert.equal(post.headers.get("Idempotency-Key"), key);
      assert.equal(post.headers.get("If-Match"), legacy ? '"10"' : '"11"');
      assert.equal(post.body, JSON.stringify({ action: legacy ? "request_clarification" : "evaluate" }));
    }
    assert.equal(ui.window.sessionStorage.length, 0);
  });
}

test("原案重讀 404、客戶或版本不符及匹配 503 均維持遮蔽，不能改查其他客戶", async t => {
  let reread;
  let result;
  const ui = start(t, ({ url }) => {
    if (url === detail) return reread?.();
    if (url === matching) return result?.();
  });
  await ui.ready();
  result = () => denied(401);
  ui.find("重新整理").click();
  await refused(ui);
  for (const [read, state] of [
    [() => denied(404), "denied"],
    [() => assessment({ id: other }), "failed"],
    [() => assessment({ customer_id: other }), "failed"],
    [() => assessment({ application_id: other }), "failed"],
    [() => assessment({ tenant_id: other }), "failed"],
    [() => assessment({ kyc_submission_id: other }), "failed"],
    [() => assessment({ version: 3 }, '"3"'), "failed"],
    [() => assessment({}, '"7"'), "failed"],
  ]) {
    const pending = Promise.withResolvers();
    reread = () => pending.promise;
    const before = ui.requests.length;
    ui.find("查詢").click();
    await until(() => ui.panel().querySelector('[data-state="loading"]'));
    hidden(ui);
    assert.ok(ui.find("查詢").disabled);
    pending.resolve(read());
    await until(() => ui.panel().querySelector('[data-state="' + state + '"]'));
    assert.deepEqual(ui.requests.slice(before).map(r => r.url), [detail]);
    hidden(ui);
  }
  reread = () => assessment();
  result = () => new Response(null, { status: 503, headers: { "X-Correlation-Id": "matching-down" } });
  ui.find("重新載入").click();
  await until(() => ui.panel().textContent.includes("matching-down"));
  hidden(ui);
  result = undefined;
  ui.find("重新載入").click();
  await ui.ready();
  assert.deepEqual(ui.requests.slice(-5).map(r => r.url), [detail, matching, detail, matching, matching + "/clarification"]);
  assert.equal(ui.posts().length, 0);
});

for (const source of ["釐清抽屜", "統計", "歷史評次", "契約影響", "僅契約來源"]) {
  test(source + "拒絕依授權範圍撤下資料，零 POST", async t => {
    const metrics = Promise.withResolvers();
    const history = [{ evaluation_version: 3, evaluated_at: noMatch.evaluated_at, rule_version: "prior", state: "no_match" }];
    let drawer = false;
    const ui = start(t, ({ url }) => {
      if (url === matching) return Response.json({ ...noMatch, history, cohort: source === "統計" ? "sample" : null });
      if (url === matching + "/clarification" && drawer) return denied(404);
      if (url.includes("/metrics?")) return metrics.promise;
      if (url === matching + "?evaluation_version=3") return denied(404);
      if (url.includes("/contract-impact?")) return source === "僅契約來源"
        ? Response.json({ code: "matching_contract_access_denied" }, { status: 403 }) : denied();
    });
    await ui.ready();
    assert.ok(ui.document.querySelector("#conditions"));
    if (source === "釐清抽屜") {
      drawer = true;
      ui.find("檢視評估依據").click();
    } else if (source === "統計") metrics.resolve(denied(401));
    else if (source === "歷史評次") ui.find(/^第 3 次/).click();
    else ui.find("查詢受影響契約").click();
    if (source === "僅契約來源") {
      await until(() => ui.panel().textContent.includes("無權限讀取客戶契約"));
      assert.ok(ui.document.querySelector("#conditions") && !ui.find("請求釐清").disabled);
      assert.ok(!ui.find("提出處理建議"));
    } else await refused(ui);
    assert.equal(ui.posts().length, 0);
  });
}

// All three requestScope callers must conceal the bound assessment if the roster cannot verify the actor.
for (const [label, operation, status] of [
  ["原案重新查詢", "查詢", 403],
  ["送出釐清前", "請求釐清", 401],
  ["重播前", "以原鍵重播", 403],
  ["契約影響複核", "查詢受影響契約", 403],
  ["名冊不存在", "查詢", 404],
  ["名冊暫時無法取得", "查詢", 503],
  ["角色欄位格式錯誤", "請求釐清", 200],
]) {
  test(label + "，無法核實審查員身分時撤下原案並阻止送出", async t => {
    const { evaluation_version, evaluated_at, state, rule_version, reason, assessment_ref, profile_version } = noMatch;
    const latest = { evaluation_version, evaluated_at, state, rule_version };
    const prior = { ...latest, evaluation_version: 3, rule_version: "prior" };
    const basis = run => ({ ...run, reason, assessment_ref, profile_version });
    let current = { ...noMatch, history: [latest, prior] };
    const ui = start(t, ({ url, method }) => {
      if (method === "POST") {
        if (ui.posts().length === 1) {
          current = { ...current, version: 12, clarification_requested: true };
          throw new TypeError("lost response");
        }
        return receipt(current, "true");
      }
      if (url === matching) return Response.json(current);
      if (url === matching + "/clarification") return Response.json({ ...record, version: current.version });
      if (url.includes("/contract-impact?")) return Response.json({
        customer_id: customer, previous: basis(prior), current: basis(latest), is_latest: true, stale: false, portfolios: [],
        status: "unknown", reason: "unavailable", association_snapshot: null, affected_contracts: null,
        unaffected_contracts: null, other_contracts: null, ended_contracts: null, upgrade_requests: null,
      });
    });
    await ui.ready();
    const replay = operation === "以原鍵重播";
    if (replay) {
      ui.find("請求釐清").click();
      await ui.ready("查詢原筆");
      ui.find("查詢原筆").click();
      await ui.ready(operation);
    }
    const keys = ui.posts().map(post => post.headers.get("Idempotency-Key"));
    const fetcher = ui.window.fetch;
    let checks = 0;
    ui.window.fetch = async (url, init) => {
      if (url !== "/internal/platform/dev-identities") return fetcher(url, init);
      checks++;
      if (status !== 200) return new Response(null, { status });
      const { items } = await (await fetcher(url, init)).json();
      return Response.json({ items: [{ ...items[0], roles: "suitability_reviewer" }] });
    };
    ui.find(operation).click();
    await until(() => checks && (ui.posts().length > keys.length ||
      ui.panel().querySelector('[data-state="denied"],[data-state="failed"]')));
    assert.equal(checks, 1);
    assert.equal(ui.posts().length, replay ? 1 : 0);
    assert.equal(ui.window.sessionStorage.length, keys.length);
    hidden(ui, ...keys);
    assert.match(ui.panel().textContent, /MATCHING_IDENTITY/);
    ui.window.fetch = fetcher;
    const before = ui.requests.length;
    ui.find("查詢").click();
    await ui.ready(replay ? operation : "請求釐清");
    assert.deepEqual(ui.requests.slice(before, before + 2).map(r => r.url), [detail, matching]);
    assert.equal(ui.posts().length, keys.length);
    if (replay) {
      // The read already shows the clarification. Only the replay receipt releases the key.
      assert.ok(ui.panel().textContent.includes("已登記釐清"));
      assert.equal(ui.window.sessionStorage.length, 1);
      ui.find(operation).click();
      await until(() => ui.posts().length === 2 && !ui.find(operation) && ui.panel().textContent.includes("已登記釐清"));
      assert.equal(ui.posts().length, 2);
      const [first, second] = ui.posts();
      for (const name of ["Idempotency-Key", "If-Match"]) assert.equal(second.headers.get(name), first.headers.get(name));
      assert.equal(second.url, first.url);
      assert.equal(second.body, first.body);
      assert.equal(ui.window.sessionStorage.length, 0);
    }
  });
}

// #733 phase 8: two lost S03.2 decisions in one tab, reconciled newest first.
test("同客戶兩筆確認無方案遭拒後重載，依各自的評估、版本、理由與鍵倒序核對", async t => {
  const newer = { ...original, id: other, version: 3 };
  const writes = [];
  let revoked = false;
  let current = noMatch;
  function respond(request) {
    const { url, method, headers, body } = request;
    if (method === "POST") {
      writes.push([url, headers.get("Idempotency-Key"), headers.get("If-Match"), body]);
      if (writes.length <= 2) {
        current = { ...current, version: current.version + 1 };
        throw new TypeError("lost response");
      }
      const first = writes.length === 4;
      return receipt({ ...record, version: first ? 12 : 14, evaluation_version: first ? 4 : 5 }, "true");
    }
    if (url === "/api/v1/suitability-assessments/" + newer.id) return assessment(newer, '"3"');
    if (url === matching && revoked) return denied();
    if (url === matching + "?evaluation_version=4") return Response.json({ ...noMatch, version: 12 });
    if (url === matching) return Response.json(current);
    if (url === matching + "/clarification") return Response.json({ ...record, version: current.version,
      evaluation_version: current.evaluation_version });
  }
  let ui = start(t, respond);
  async function lose(reason) {
    await ui.ready();
    (await ui.judge("confirm_no_match", reason)).click();
    await ui.ready("查詢原筆");
    ui.find("查詢原筆").click();
    await ui.ready("以原鍵重播");
    const [url, key, match, body] = writes.at(-1);
    assert.equal(url, matching + "/clarification");
    assert.equal(match, writes.length === 1 ? '"11"' : '"13"');
    assert.deepEqual(JSON.parse(body), { action: "confirm_no_match", reason });
    assert.ok(ui.panel().textContent.includes(key));
    return key;
  }
  const firstKey = await lose(draft);
  current = { ...noMatch, version: 13, evaluation_version: 5, assessment_ref: newer.id };
  ui.window.location.hash = "/suitability/assessments/" + newer.id;
  const nextReason = "限新版的合成判斷";
  const secondKey = await lose(nextReason);
  assert.notEqual(firstKey, secondKey);
  revoked = true;
  ui.find("以原鍵重播").click();
  await refused(ui, firstKey, secondKey, nextReason);
  assert.equal(writes.length, 2);
  const storage = Object.entries(ui.window.sessionStorage);
  assert.equal(storage.length, 2);
  ui.window.close();

  revoked = false;
  const resume = Promise.withResolvers();
  let reloading = true;
  ui = start(t, request => reloading && request.url === matching ? resume.promise : respond(request),
    "/suitability/assessments/" + newer.id);
  for (const [key, value] of storage) ui.window.sessionStorage.setItem(key, value);
  await until(() => ui.requests.some(r => r.url === matching));
  hidden(ui, firstKey, secondKey, nextReason);
  reloading = false;
  resume.resolve(Response.json(current));
  await ui.ready("以原鍵重播");
  assert.equal(writes.length, 2);
  assert.ok(ui.panel().textContent.includes(secondKey) && !ui.panel().textContent.includes(firstKey));
  ui.find("以原鍵重播").click();
  await until(() => ui.panel().textContent.includes("已保存：確認無可提供方案"));
  assert.equal(ui.window.sessionStorage.length, 1);
  ui.window.location.hash = route;
  await ui.ready("以原鍵重播");
  assert.ok(ui.panel().textContent.includes(firstKey) && !ui.panel().textContent.includes(secondKey));
  ui.find("以原鍵重播").click();
  await until(() => ui.panel().textContent.includes("已核對原命令收據"));
  assert.deepEqual(writes, [writes[0], writes[1], writes[1], writes[0]]);
  assert.equal(ui.window.sessionStorage.length, 0);
});
