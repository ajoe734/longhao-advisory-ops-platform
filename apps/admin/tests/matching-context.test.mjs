// UI-02 and UI-04 use their real navigation, as do the direct and unbound UI-08 routes.
// Only the HTTP provider is simulated. An ignored abort is intentional in the race cases.
import assert from "node:assert/strict";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { button, customer, noMatch, other, path, receipt, record, startMatching, until } from "./matching-host.mjs";

const application = "00000000-0000-0000-0000-00000000002a";
const original = { id: noMatch.assessment_ref, customer_id: customer, application_id: application,
  version: 2, state: "suitable", questionnaire_version: "questionnaire-a", rule_version: "rules-a",
  conditions: [], allowed_actions: [], assessed_at: noMatch.evaluated_at };
const second = { ...original, id: original.id.slice(0, -1) + "b", customer_id: other, questionnaire_version: "questionnaire-b" };
const route = row => "/suitability/assessments/" + row.id;
const detail = row => "/api/v1/suitability-assessments/" + row.id;
const assessment = row => Response.json(row, { headers: { ETag: '"' + row.version + '"' } });
const refused = () => Response.json({ code: "forbidden", status: 403, correlation_id: "denied" }, { status: 403 });

function start(t, hash, respond = () => undefined, as) {
  const ui = startMatching(t, request => {
    const { url, method } = request;
    const reply = respond(request);
    if (reply !== undefined) return reply;
    if (url === "/api/v1/customers/" + customer + "/360") return Response.json({
      customer: { id: customer, tenant_id: "00000000-0000-0000-0000-000000000001", display_name: "合成甲", version: 1, allowed_actions: [], updated_at: original.assessed_at },
      sources: [{ source: "profile", source_status: "available", items: [{ assessment_id: original.id }] }],
    });
    if (url === "/api/v1/applications/" + application + "/suitability-assessments") return Response.json({ items: [original] });
    for (const row of [original, second]) {
      if (url === detail(row)) return assessment(row);
      const id = row.customer_id;
      if (url === path(id)) return Response.json({ ...noMatch, assessment_ref: row.id, version: id === customer ? 11 : 15 });
      if (url === path(id) + "/clarification") return Response.json({ ...record, customer_id: id, version: id === customer ? 11 : 15 });
    }
    return method === "POST" ? receipt({ ...noMatch, version: 12, clarification_requested: true }) : refused();
  }, { hash, as });
  const find = label => ui.panel() && button(ui.panel(), label);
  const input = () => ui.panel()?.querySelector("input");
  const edit = value => ui.fill(input(), value);
  const ready = () => until(() => find("請求釐清") && !find("請求釐清").disabled);
  return { ...ui, find, input, edit, ready };
}

for (const source of ["360", "申請"]) {
  test(source + " → S03.1 從評估帶入客戶，改查乙再填回甲不可沿用舊結果，重查後只寫甲", async t => {
    const ui = start(t, source === "360" ? "/customers/" + customer : "/applications/" + application);
    const opener = source === "360" ? "開啟適合度評估" : "查看評估";
    if (source === "申請") {
      await until(() => button(ui.document, "處理公司承接決定"));
      button(ui.document, "處理公司承接決定").click();
    }
    await until(() => button(ui.document, opener));
    button(ui.document, opener).click();
    await until(() => ui.input() && ui.document.querySelector("#conditions"));
    assert.equal(ui.window.location.hash, "#" + route(original));
    assert.equal(ui.input().value, customer);
    await ui.ready();
    assert.equal(ui.posts().length, 0);
    assert.match(ui.panel().textContent, /評估 4/);
    ui.edit(other);
    await until(() => !ui.find("請求釐清"));
    assert.ok(ui.find("查詢").disabled);
    ui.input().form.requestSubmit();
    ui.edit(customer);
    await until(() => !ui.find("查詢").disabled);
    assert.ok(!ui.find("請求釐清") && !ui.find("重新評估") && !ui.find("檢視評估依據"));
    assert.equal(ui.requests.some(row => row.url.startsWith(path(other))), false);
    assert.equal(ui.posts().length, 0);
    ui.find("查詢").click();
    await ui.ready();
    ui.find("請求釐清").click();
    await until(() => ui.panel().textContent.includes("已登記釐清"));
    assert.deepEqual(ui.posts().map(r => [r.url, r.headers.get("If-Match"), JSON.parse(r.body)]),
      [[path(customer) + "/evaluations", '"11"', { action: "request_clarification" }]]);
  });
}

test("獨立查詢改字立即清除抽屜草稿，遲到結果與拒絕均不能恢復舊操作", async t => {
  const late = Promise.withResolvers();
  let reads = 0;
  const ui = start(t, "/suitability/assessments/synthetic-id", ({ url }) => {
    if (url === path(other)) return ++reads === 1 ? late.promise : refused();
  });
  await until(ui.input);
  ui.edit(customer);
  ui.find("查詢").click();
  await ui.ready();
  await ui.judge("explain", "只限甲的合成說明");
  button(ui.dialog(), "關閉").click();
  await until(() => !ui.dialog());
  ui.edit(other);
  await delay(10);
  ui.find("請求釐清")?.click();
  await delay(10);
  assert.equal(ui.posts().length, 0);
  ui.find("查詢").click();
  await until(() => reads === 1);
  ui.edit(customer);
  await delay(10);
  late.resolve(Response.json({ ...noMatch, assessment_ref: second.id }));
  await delay(20);
  assert.ok(!ui.find("請求釐清"));
  ui.edit(other);
  ui.find("查詢").click();
  await until(() => ui.panel().querySelector('[data-state="denied"]'));
  assert.ok(!ui.find("請求釐清"));
  ui.edit(customer);
  ui.find("查詢").click();
  await ui.ready();
  assert.equal((await ui.open()).querySelector("textarea").value, "");
  assert.equal(ui.posts().length, 0);
});

test("原評估未回或拒絕、錯誤 ID 和版本都不能改走獨立查詢", async t => {
  for (const result of [refused(), assessment(second), assessment({ ...original, customer_id: "" }),
    Response.json(original, { headers: { ETag: '"7"' } })]) {
    const read = Promise.withResolvers();
    const ui = start(t, route(original), ({ url }) => url === detail(original) ? read.promise : undefined);
    await until(() => ui.requests.length);
    assert.equal(ui.panel(), null);
    read.resolve(result);
    await until(() => /無權限|資料載入失敗/.test(ui.document.body.textContent));
    assert.equal(ui.panel(), null);
    assert.deepEqual(ui.requests.map(row => row.url), [detail(original)]);
  }
});

test("非審查角色只讀授權評估，拒絕後不顯示，審查員的獨立入口保留說明", async t => {
  const row = { ...original, conditions: ["合成限制條件"], allowed_actions: ["assess_suitability"] };
  const reader = start(t, route(original), ({ url }) => url === detail(original) ? assessment(row) : undefined, "sales");
  await until(() => reader.document.querySelector("#conditions"));
  assert.ok(reader.document.body.textContent.includes("合成限制條件"));
  button(reader.document, "重新評估").click();
  await until(() => reader.document.body.textContent.includes("請從申請審查流程重新發起"));
  const blocked = start(t, route(original), refused, "sales");
  await until(() => blocked.document.body.textContent.includes("無權限"));
  assert.ok(!blocked.document.querySelector("#conditions"));
  for (const ui of [reader, blocked]) {
    assert.equal(ui.panel(), null);
    assert.deepEqual(ui.requests.map(r => [r.method, r.url]), [["GET", detail(original)]]);
  }
  const independent = start(t, "/suitability/assessments/synthetic-id");
  await until(() => independent.input() && independent.document.body.textContent.includes("請由申請或既有深連結開啟適合度評估"));
  assert.equal(independent.input().value, "");
  assert.equal(independent.requests.length, 0);
});

for (const stalled of [false, true]) {
  test(stalled ? "評估拒絕的正文未結束時仍立即顯示無權限" : "評估拒絕的正文須讀完，瀏覽器才能結束該次交換", async t => {
    let finished = false;
    const body = new TextEncoder().encode(JSON.stringify({ code: "forbidden", status: 403, detail: "不可顯示的合成細節" }));
    // No read-ahead: the body finishes only when the product reads it.
    const response = new Response(new ReadableStream({
      pull(controller) {
        if (controller.sent) {
          if (stalled) return new Promise(() => {});
          finished = true;
          return controller.close();
        }
        controller.sent = true;
        controller.enqueue(body);
      },
    }, { highWaterMark: 0 }), { status: 403, headers: { "Content-Type": "application/json" } });
    const ui = start(t, route(original), ({ url }) => url === detail(original) ? response : undefined, "sales");
    await until(() => ui.document.body.textContent.includes("無權限"));
    assert.ok(!ui.document.body.textContent.includes("不可顯示的合成細節"));
    assert.equal(ui.panel(), null);
    if (!stalled) await until(() => finished);
  });
}

test("切換原案時遲到的評估不能顯示，路由已變時舊按鈕不得送出", async t => {
  const late = Promise.withResolvers();
  const ui = start(t, route(original), ({ url }) => url === detail(original) ? late.promise : undefined);
  await until(() => ui.requests.length);
  ui.window.location.hash = route(second);
  await ui.ready();
  late.resolve(assessment(original));
  await delay(30);
  assert.equal(ui.input().value, other);
  assert.ok(!ui.requests.some(row => row.url === path(customer)));
  ui.window.location.hash = route(original);
  ui.find("請求釐清").click();
  await delay(50);
  assert.equal(ui.posts().length, 0);
});

test("同客戶查到其他適合度評估時不得沿用該次結果、重評或寫入判斷", async t => {
  for (const stale of [false, true]) {
    const ui = start(t, route(original), ({ url }) => url === path(customer)
      ? Response.json({ ...noMatch, assessment_ref: second.id, stale }) : undefined);
    await until(() => ui.panel()?.textContent.includes("與原案評估不符"));
    assert.ok(!ui.find("請求釐清") && !ui.find("重新評估") && !ui.find("檢視評估依據"));
    assert.ok(!ui.panel().textContent.includes(noMatch.profile_version));
    assert.equal(ui.posts().length, 0);
  }
});

test("匹配評次與原案釐清資料不符或未回覆時禁止送出", async t => {
  const facts = Promise.withResolvers();
  const ui = start(t, route(original), ({ url }) => url.endsWith("/clarification") ? facts.promise : undefined);
  await until(() => ui.requests.some(row => row.url.endsWith("/clarification")));
  assert.ok(ui.find("請求釐清").disabled);
  facts.resolve(Response.json({ ...record, evaluation_version: 3 }));
  await until(() => ui.panel().textContent.includes("匹配資料已更新"));
  ui.find("請求釐清").click();
  assert.ok(ui.find("請求釐清").disabled);
  assert.equal(ui.posts().length, 0);
});

test("重評沿用匹配版本，輸入清空期間禁止重評，評次更新後不能帶入上一評次的判斷", async t => {
  let current = noMatch;
  const ui = start(t, route(original), ({ url, method }) => {
    if (method === "POST") {
      current = { ...noMatch, version: 12, evaluation_version: 5 };
      return receipt(current);
    }
    if (url === path(customer)) return Response.json(current);
    if (url.endsWith("/clarification")) return Response.json({ ...record, version: current.version,
      evaluation_version: current.evaluation_version, stale: current.stale });
  });
  await ui.ready();
  ui.edit("");
  await until(() => !ui.find("重新評估"));
  ui.find("帶回原案客戶").click();
  await until(() => ui.input().value === customer);
  ui.find("查詢").click();
  await ui.ready();
  await ui.judge("explain", "僅供評次四");
  button(ui.dialog(), "關閉").click();
  await until(() => !ui.dialog());
  current = { ...current, stale: true, reason: "evaluation_stale" };
  ui.find("重新整理").click();
  await until(() => ui.find("重新評估") && !ui.find("重新評估").disabled);
  ui.find("重新評估").click();
  await until(() => ui.panel().textContent.includes("評估 5"));
  await ui.ready();
  assert.deepEqual(ui.posts().map(r => [r.url, r.headers.get("If-Match"), JSON.parse(r.body)]),
    [[path(customer) + "/evaluations", '"11"', { action: "evaluate" }]]);
  assert.equal((await ui.open()).querySelector("textarea").value, "");
});

test("S03.2 未知結果不跨客戶或同客戶的另一評估，恢復前再次核對引用及原鍵", async t => {
  let current = original;
  let fail = true;
  const next = { ...original, id: original.id.slice(0, -1) + "c", version: 3 };
  const ui = start(t, route(original), ({ url, method }) => {
    if (method === "POST") {
      if (fail) throw new TypeError("response lost");
      return receipt({ ...record, version: 12 }, "true");
    }
    if (url === detail(next)) return assessment(next);
    if (url === path(customer)) return Response.json({ ...noMatch, assessment_ref: current.id });
  });
  await ui.ready();
  (await ui.judge("confirm_no_match", "限合成甲本次判斷")).click();
  await until(() => ui.find("查詢原筆"));
  const [first] = ui.posts();
  const key = first.headers.get("Idempotency-Key");
  assert.match(key, /^portfolio-matching:[a-f0-9-]{36}$/);
  for (const row of [second, next]) {
    current = row;
    ui.window.location.hash = route(row);
    await ui.ready();
    assert.equal(ui.input().value, row.customer_id);
    assert.ok(!ui.find("以原鍵重播") && !ui.panel().textContent.includes(key));
    assert.equal((await ui.open()).querySelector("textarea").value, "");
    button(ui.dialog(), "關閉").click();
    await until(() => !ui.dialog());
    current = original;
    ui.window.location.hash = route(original);
    await until(() => ui.find("以原鍵重播") && !ui.find("以原鍵重播").disabled);
    assert.ok(ui.panel().textContent.includes(key));
  }
  current = next;
  ui.find("以原鍵重播").click();
  await until(() => ui.panel().textContent.includes("與原案評估不符"));
  assert.equal(ui.posts().length, 1);
  fail = false;
  current = original;
  ui.find("查詢").click();
  await until(() => ui.find("以原鍵重播") && !ui.find("以原鍵重播").disabled);
  ui.find("以原鍵重播").click();
  await until(() => ui.panel().textContent.includes("已保存：確認無可提供方案"));
  assert.equal(ui.posts().length, 2);
  for (const post of ui.posts()) {
    assert.equal(post.url, path(customer) + "/clarification");
    assert.equal(post.headers.get("Idempotency-Key"), key);
    assert.equal(post.headers.get("If-Match"), '"11"');
    assert.equal(post.body, first.body);
  }
  assert.equal(ui.window.sessionStorage.length, 0);
});

test("S03.2 重讀中及回覆不同評次時，抽屜不可提交判斷或請求釐清", async t => {
  let reads = 0;
  const pending = Promise.withResolvers();
  const ui = start(t, route(original), ({ url }) => {
    if (url.endsWith("/clarification") && ++reads > 1) return pending.promise;
  });
  await ui.ready();
  ui.find("檢視評估依據").click();
  await until(() => reads === 2);
  assert.ok(!button(ui.dialog(), "請求釐清") || button(ui.dialog(), "請求釐清").disabled);
  pending.resolve(Response.json({ ...record, evaluation_version: 5 }));
  await until(() => ui.dialog()?.textContent.includes("匹配資料已更新"));
  assert.equal(ui.dialog().querySelector("form"), null);
  assert.ok(!button(ui.dialog(), "請求釐清") || button(ui.dialog(), "請求釐清").disabled);
  assert.equal(ui.posts().length, 0);
});

test("舊版未決命令從歷史評次核對來源，原案一致才能原鍵重播", async t => {
  const old = { ...noMatch, evaluation_version: 3, version: 10 };
  const key = "portfolio-matching:00000000-0000-0000-0000-0000000000dd";
  const scope = JSON.stringify(["portfolio-matching:v1", "reviewer", path(customer)]);
  const history = path(customer) + "?evaluation_version=3";
  let wrongRun = true;
  const ui = start(t, route(original), ({ url, method }) => {
    if (url === history) return Response.json(wrongRun ? noMatch : old);
    if (method === "POST") return receipt({ ...old, version: 11, clarification_requested: true }, "true");
  });
  ui.window.sessionStorage.setItem(scope, JSON.stringify({ scope, key, kind: "unknown", action: "request_clarification",
    sent: old.evaluated_at, evaluation: old.evaluation_version, version: old.version }));
  await until(() => ui.panel()?.querySelector('[data-state="failed"]'));
  assert.ok(!ui.panel().textContent.includes(key) && !ui.find("以原鍵重播"));
  wrongRun = false;
  ui.find("重新載入").click();
  await until(() => ui.find("以原鍵重播") && !ui.find("以原鍵重播").disabled);
  ui.find("以原鍵重播").click();
  await until(() => ui.posts().length && ui.window.sessionStorage.length === 0);
  assert.deepEqual(ui.posts().map(r => [r.url, r.headers.get("Idempotency-Key"), r.headers.get("If-Match")]),
    [[path(customer) + "/evaluations", key, '"10"']]);
});

// A and B belong to the same customer. Only the authorized original route can
// reconcile A after B becomes current. A new document gets only the tab's storage.
const newer = { ...original, id: original.id.slice(0, -1) + "c", version: 3 };
const nextView = { ...noMatch, assessment_ref: newer.id, profile_version: "新案專用" };
const legacyScope = JSON.stringify(["portfolio-matching:v1", "reviewer", path(customer)]);
const legacyKey = "portfolio-matching:00000000-0000-0000-0000-0000000000de";
const legacyRow = JSON.stringify({ scope: legacyScope, key: legacyKey, kind: "unknown",
  action: "request_clarification", sent: noMatch.evaluated_at, evaluation: 3, version: 10 });

function reload(t, ui, respond) {
  const entries = Object.entries(ui.window.sessionStorage);
  const hash = ui.window.location.hash.slice(1);
  ui.window.close();
  const fresh = start(t, hash, respond);
  for (const [key, value] of entries) fresh.window.sessionStorage.setItem(key, value);
  return fresh;
}

async function usableNewCase(ui, key) {
  await until(() => ui.panel()?.textContent.includes(newer.id) &&
    (ui.find("請求釐清") && !ui.find("請求釐清").disabled || ui.panel().querySelector('[data-state="failed"]')));
  assert.ok(ui.panel().textContent.includes("新案專用"), ui.panel().textContent);
  assert.ok(!ui.find("以原鍵重播") && !ui.panel().textContent.includes(key));
  assert.equal(ui.find("請求釐清").disabled, false);
}

async function originalReplay(ui, key) {
  await until(() => ui.panel()?.textContent.includes(original.id) &&
    (ui.find("以原鍵重播") || /與原案評估不符|MATCHING_READ/.test(ui.panel().textContent)));
  assert.ok(ui.panel().textContent.includes(key), ui.panel().textContent);
  assert.ok(!ui.panel().textContent.includes("新案專用"));
  assert.ok(!ui.find("重新評估") && !ui.find("請求釐清") && !ui.find("檢視評估依據"));
  await until(() => ui.find("以原鍵重播") && !ui.find("以原鍵重播").disabled);
}

const commandParts = request => [request.url, request.headers.get("Idempotency-Key"),
  request.headers.get("If-Match"), request.body];

// The unknown state shows the random key, which may itself contain "412".
async function versionConflict(ui) {
  await until(() => [...ui.panel().querySelectorAll('[role="alert"]')]
    .some(node => node.textContent.includes("匹配版本衝突（412）")) &&
    ui.find("重新整理") && !ui.find("重新整理").disabled);
}

test("固定歷史 A 的舊鍵與 B 自己的未決判斷並存，B 只核對自己的收據", async t => {
  const posts = [];
  function respond(request) {
    if (request.url === detail(newer)) return assessment(newer);
    if (request.url === path(customer) + "?evaluation_version=3") return Response.json({ ...noMatch, evaluation_version: 3 });
    if (request.url === path(customer)) return Response.json(nextView);
    if (request.method === "POST") {
      posts.push(commandParts(request));
      if (posts.length === 1) throw new TypeError("lost response");
      return receipt({ ...record, version: 12 }, "true");
    }
  }
  let ui = start(t, route(newer), respond);
  ui.window.sessionStorage.setItem(legacyScope, legacyRow);
  await usableNewCase(ui, legacyKey);
  (await ui.judge("confirm_no_match", "僅限新案判斷")).click();
  await until(() => ui.find("查詢原筆"));
  assert.equal(ui.window.sessionStorage.length, 2);
  ui = reload(t, ui, respond);
  await until(() => ui.find("以原鍵重播") && !ui.find("以原鍵重播").disabled);
  const key = posts[0][1];
  assert.notEqual(key, legacyKey);
  assert.ok(ui.panel().textContent.includes(key) && !ui.panel().textContent.includes(legacyKey));
  ui.find("以原鍵重播").click();
  await usableNewCase(ui, legacyKey);
  assert.deepEqual(posts[0], [path(customer) + "/clarification", key, '"11"',
    JSON.stringify({ action: "confirm_no_match", reason: "僅限新案判斷" })]);
  assert.deepEqual(posts, [posts[0], posts[0]]);
  assert.deepEqual(Object.entries(ui.window.sessionStorage), [[legacyScope, legacyRow]]);
});

test("固定歷史 A 的 v1 未決釐清不阻擋 B，重載及切換不移交命令，回 A 才能核對", async t => {
  const history = path(customer) + "?evaluation_version=3";
  const prior = { ...noMatch, evaluation_version: 3, version: 10 };
  const posts = [];
  let denied = false;
  function respond(request) {
    if (request.url === detail(newer)) return assessment(newer);
    if (request.url === history) return denied ? refused() : Response.json(prior);
    if (request.url === path(customer)) return Response.json(nextView);
    if (request.method === "POST") {
      posts.push(commandParts(request));
      return receipt({ ...prior, version: 11, clarification_requested: true }, "true");
    }
  }
  let ui = start(t, route(newer), respond);
  ui.window.sessionStorage.setItem(legacyScope, legacyRow);
  await usableNewCase(ui, legacyKey);
  assert.ok(ui.requests.some(row => row.url === history));
  ui = reload(t, ui, respond);
  await usableNewCase(ui, legacyKey);
  assert.equal(ui.window.sessionStorage.getItem(legacyScope), legacyRow);
  ui.window.location.hash = route(original);
  await originalReplay(ui, legacyKey);
  ui.window.location.hash = route(newer);
  await usableNewCase(ui, legacyKey);
  ui.window.location.hash = route(original);
  await originalReplay(ui, legacyKey);
  denied = true;
  ui.find("以原鍵重播").click();
  await until(() => ui.panel().querySelector('[data-state="denied"]'));
  assert.ok(!ui.panel().textContent.includes(legacyKey));
  assert.deepEqual(posts, []);
  denied = false;
  ui = reload(t, ui, respond);
  await originalReplay(ui, legacyKey);
  ui.find("以原鍵重播").click();
  await until(() => ui.panel().textContent.includes("已核對原命令收據"));
  assert.deepEqual(posts, [[path(customer) + "/evaluations", legacyKey, '"10"', '{"action":"request_clarification"}']]);
  assert.equal(ui.window.sessionStorage.length, 0);
});

test("重評 A 回應遺失後現行為 B，查詢、重載、403 復權後只重播 A 原鍵原版原內容", async t => {
  const old = { ...noMatch, stale: true, reason: "evaluation_stale" };
  const current = { ...nextView, version: 12, evaluation_version: 5 };
  const posts = [];
  let denied = false;
  function respond(request) {
    if (request.url === detail(newer)) return assessment(newer);
    if (request.url === path(customer)) return denied ? refused() : Response.json(posts.length ? current : old);
    if (request.url === path(customer) + "?evaluation_version=4") return Response.json(noMatch);
    if (request.method === "POST") {
      posts.push(commandParts(request));
      if (posts.length === 1) throw new TypeError("lost response");
      return receipt(current, "true");
    }
    if (request.url.endsWith("/clarification")) return Response.json(posts.length
      ? { ...record, version: 12, evaluation_version: 5 } : { ...record, stale: true });
  }
  let ui = start(t, route(original), respond);
  await until(() => ui.find("重新評估") && !ui.find("重新評估").disabled);
  ui.find("重新評估").click();
  await until(() => ui.find("查詢原筆"));
  const key = posts[0][1];
  assert.deepEqual(posts[0], [path(customer) + "/evaluations", key, '"11"', '{"action":"evaluate"}']);
  ui.find("查詢原筆").click();
  await originalReplay(ui, key);
  ui.window.location.hash = route(newer);
  await usableNewCase(ui, key);
  ui = reload(t, ui, respond);
  await usableNewCase(ui, key);
  ui.window.location.hash = route(original);
  await originalReplay(ui, key);
  ui = reload(t, ui, respond);
  await originalReplay(ui, key);
  denied = true;
  ui.find("以原鍵重播").click();
  await until(() => ui.panel().querySelector('[data-state="denied"]'));
  assert.equal(posts.length, 1);
  assert.ok(!ui.panel().textContent.includes(key));
  assert.equal(ui.window.sessionStorage.length, 1);
  denied = false;
  ui.find("查詢").click();
  await originalReplay(ui, key);
  ui.find("以原鍵重播").click();
  await until(() => ui.panel().textContent.includes("已核對原命令收據"));
  assert.deepEqual(posts, [posts[0], posts[0]]);
  assert.equal(ui.window.sessionStorage.length, 0);
  assert.ok(!ui.find("以原鍵重播") && !ui.find("請求釐清") && !ui.panel().textContent.includes("新案專用"));
});

test("原案核對時版本倒退不發送，無重播證明不解鎖，412 明確比較後仍不能對新案操作", async t => {
  let version = 13;
  const ui = start(t, route(original), request => {
    if (request.url === path(customer)) return Response.json({ ...nextView, version });
    if (request.url === path(customer) + "?evaluation_version=3") return Response.json({ ...noMatch, evaluation_version: 3 });
    if (request.method === "POST") {
      if (ui.posts().length === 1) return receipt({ ...noMatch, evaluation_version: 3 }, "false");
      if (ui.posts().length === 2) return receipt(nextView, "true"); // wrong assessment and run
      return new Response(null, { status: 412 });
    }
  });
  ui.window.sessionStorage.setItem(legacyScope, legacyRow);
  await originalReplay(ui, legacyKey);
  version = 12;
  ui.find("以原鍵重播").click();
  await until(() => ui.panel().querySelector('[data-state="failed"]'));
  assert.equal(ui.posts().length, 0);
  version = 13;
  ui.find("重新載入").click();
  await originalReplay(ui, legacyKey);
  for (const count of [1, 2]) {
    ui.find("以原鍵重播").click();
    await until(() => ui.find("查詢原筆") && !ui.find("以原鍵重播"));
    assert.equal(ui.posts().length, count);
    assert.equal(JSON.parse(ui.window.sessionStorage.getItem(legacyScope)).kind, "unknown");
    ui.find("查詢原筆").click();
    await originalReplay(ui, legacyKey);
  }
  ui.find("以原鍵重播").click();
  await versionConflict(ui);
  assert.equal(JSON.parse(ui.window.sessionStorage.getItem(legacyScope)).kind, "changed");
  ui.find("重新整理").click();
  await until(() => ui.find("比較差異"));
  assert.ok(!ui.find("以原鍵重播") && !ui.find("已核對最新版本"));
  ui.find("比較差異").click();
  await until(() => ui.find("已核對最新版本"));
  ui.find("已核對最新版本").click();
  await until(() => ui.panel().textContent.includes("與原案評估不符"));
  assert.ok(!ui.find("請求釐清") && !ui.find("重新評估"));
  assert.equal(ui.window.sessionStorage.length, 0);
  assert.deepEqual(ui.posts().map(commandParts), Array(3).fill([path(customer) + "/evaluations",
    legacyKey, '"10"', '{"action":"request_clarification"}']));
});

test("S03.2 原案判斷核對期間改開新案，遲到的歷史讀取不得觸發 POST，回原案可核對", async t => {
  let current = noMatch;
  const late = Promise.withResolvers();
  let historyReads = 0;
  const ui = start(t, route(original), request => {
    if (request.url === detail(newer)) return assessment(newer);
    if (request.url === path(customer)) return Response.json(current);
    if (request.url === path(customer) + "?evaluation_version=4") {
      return ++historyReads === 2 ? late.promise : Response.json(noMatch);
    }
    if (request.method === "POST") {
      if (ui.posts().length === 1) {
        current = { ...nextView, version: 13, evaluation_version: 5 };
        throw new TypeError("lost response");
      }
      return receipt({ ...record, version: 12 }, "true");
    }
    if (request.url.endsWith("/clarification")) return Response.json({ ...record,
      evaluation_version: current.evaluation_version, version: current.version });
  });
  await ui.ready();
  (await ui.judge("confirm_no_match", "原案說明")).click();
  await until(() => ui.find("查詢原筆"));
  const first = commandParts(ui.posts()[0]);
  ui.find("查詢原筆").click();
  await originalReplay(ui, first[1]);
  ui.find("以原鍵重播").click();
  await until(() => historyReads === 2);
  ui.window.location.hash = route(newer);
  await usableNewCase(ui, first[1]);
  late.resolve(Response.json(noMatch));
  await delay(30);
  assert.equal(ui.posts().length, 1);
  assert.ok(!ui.panel().textContent.includes("原案說明"));
  ui.window.location.hash = route(original);
  await originalReplay(ui, first[1]);
  ui.find("以原鍵重播").click();
  await until(() => ui.panel().textContent.includes("已核對原命令收據"));
  assert.deepEqual(ui.posts().map(commandParts), [first, first]);
  assert.equal(ui.window.sessionStorage.length, 0);
});

const independent = "/suitability/assessments/synthetic-id";
const incomplete = { ...noMatch, version: 2, evaluation_version: 1, state: "needs_review",
  reason: "profile_incomplete", assessment_ref: null, profile_version: null, candidates: [] };
const supplied = { ...incomplete, version: 5, evaluation_version: 3, assessment_ref: newer.id,
  profile_version: "新案專用", reason: "source_unavailable" };
const historyOne = path(customer) + "?evaluation_version=1";
const reconcileOne = "核對第 1 次評估的原命令";

async function lookup(ui) {
  await until(() => ui.input() && !ui.panel().textContent.includes("原案客戶"));
  ui.edit(customer);
  ui.find("查詢").click();
}

for (const received of [true, false]) {
  test("缺 Profile 的釐清" + (received ? "已寫入" : "未送達") + "，補齊後新案獨立，原評次才可核對", async t => {
    const posts = [];
    let denyHistory = false;
    function respond(request) {
      const { url, method } = request;
      if (method === "POST") {
        posts.push(commandParts(request));
        if (posts.length <= 2) throw new TypeError("unknown outcome");
        if (posts.length === 3) return receipt({ ...supplied, version: 6, clarification_requested: true }, "true");
        return received ? receipt({ ...incomplete, version: 3, clarification_requested: true }, "true")
          : new Response(null, { status: 412 });
      }
      if (url === detail(newer)) return assessment(newer);
      const live = posts.length === 0 ? incomplete : posts.length === 1 ? supplied
        : { ...supplied, version: 6, clarification_requested: true };
      if (url === path(customer)) return Response.json(live);
      if (url === historyOne) return denyHistory ? refused() : Response.json({
        ...incomplete, version: live.version, clarification_requested: received });
      if (url.endsWith("/clarification")) return Response.json({ ...record, version: live.version,
        evaluation_version: live.evaluation_version, requirements: [] });
    }

    let ui = start(t, independent, respond);
    await lookup(ui);
    await ui.ready();
    ui.find("請求釐清").click();
    await until(() => ui.find("查詢原筆"));
    const [first] = posts;
    const oldKey = first[1];
    const saved = Object.entries(ui.window.sessionStorage);
    assert.deepEqual(first, [path(customer) + "/evaluations", oldKey, '"2"', '{"action":"request_clarification"}']);
    ui.find("查詢原筆").click();
    await until(() => ui.find("請求釐清") || ui.panel().querySelector('[data-state="failed"]'));
    assert.match(ui.panel().textContent, /新案專用/, ui.panel().textContent);
    assert.ok(!ui.find("請求釐清").disabled && ui.find(reconcileOne));
    assert.ok(!ui.find("以原鍵重播") && !ui.panel().textContent.includes(oldKey));
    assert.equal(posts.length, 1);

    ui.window.location.hash = route(newer);
    await usableNewCase(ui, oldKey);
    assert.ok(!ui.find(reconcileOne));
    ui.find("請求釐清").click();
    await until(() => ui.find("查詢原筆"));
    assert.equal(ui.window.sessionStorage.length, 2);
    const newKey = posts[1][1];
    assert.notEqual(newKey, oldKey);
    assert.deepEqual(posts[1], [first[0], newKey, '"5"', first[3]]);
    ui = reload(t, ui, respond);
    await until(() => ui.find("以原鍵重播") && !ui.find("以原鍵重播").disabled);
    assert.ok(ui.panel().textContent.includes(newKey) && !ui.panel().textContent.includes(oldKey));
    ui.find("以原鍵重播").click();
    await until(() => ui.find("重新整理") && !ui.find("以原鍵重播"));
    assert.deepEqual(posts, [first, posts[1], posts[1]]);
    assert.deepEqual(Object.entries(ui.window.sessionStorage), saved);

    ui.window.location.hash = independent;
    await lookup(ui);
    await until(() => ui.find(reconcileOne));
    ui = reload(t, ui, respond);
    await lookup(ui);
    await until(() => ui.find(reconcileOne));
    ui.find(reconcileOne).click();
    await until(() => ui.find("以原鍵重播"));
    assert.ok(ui.panel().textContent.includes(oldKey) && !ui.panel().textContent.includes("新案專用"));
    assert.ok(!ui.find("請求釐清") && !ui.find("重新評估"));
    denyHistory = true;
    ui.find("以原鍵重播").click();
    await until(() => ui.panel().querySelector('[data-state="denied"]'));
    assert.ok(!ui.panel().textContent.includes(oldKey));
    assert.equal(posts.length, 3);
    assert.equal(ui.window.sessionStorage.length, 1);

    denyHistory = false;
    ui.find("查詢").click();
    await until(() => ui.find(reconcileOne));
    ui.find(reconcileOne).click();
    await until(() => ui.find("以原鍵重播"));
    ui.find("以原鍵重播").click();
    if (received) {
      await until(() => ui.panel().textContent.includes("已核對原命令收據"));
    } else {
      await versionConflict(ui);
      ui.find("重新整理").click();
      await until(() => ui.find("比較差異"));
      ui.find("比較差異").click();
      await until(() => ui.find("已核對最新版本"));
      assert.match(ui.panel().textContent, /原評估 1 → 評估 3/);
      assert.equal(ui.window.sessionStorage.length, 1);
      ui.find("已核對最新版本").click();
    }
    await until(() => ui.panel().textContent.includes("新案專用"));
    assert.ok(!ui.find(reconcileOne) && !ui.find("以原鍵重播"));
    assert.equal(ui.window.sessionStorage.length, 0);
    assert.deepEqual(posts, [first, posts[1], posts[1], first]);
  });
}

test("舊客戶鍵的歷史引用可為 null，錯評次、讀取失敗及非原筆收據均不解鎖", async t => {
  const saved = JSON.stringify({ ...JSON.parse(legacyRow), evaluation: 1, version: 2 });
  let history = refused;
  const confirmed = { ...incomplete, version: 3, clarification_requested: true };
  const ui = start(t, route(newer), request => {
    if (request.url === detail(newer)) return assessment(newer);
    if (request.url === path(customer)) return Response.json(supplied);
    if (request.url === historyOne) return history();
    if (request.method === "POST") return receipt(ui.posts().length === 1
      ? { ...confirmed, assessment_ref: newer.id } : confirmed, "true");
    if (request.url.endsWith("/clarification")) return Response.json({ ...record, version: 5, evaluation_version: 3 });
  });
  ui.window.sessionStorage.setItem(legacyScope, saved);
  await until(() => ui.panel()?.querySelector('[data-state="denied"]'));
  assert.ok(!ui.panel().textContent.includes(legacyKey) && !ui.find("請求釐清"));
  for (const read of [() => new Response(null, { status: 503 }), () => Response.json(supplied)]) {
    history = read;
    const startAt = ui.requests.length;
    ui.find("查詢").click();
    await until(() => ui.requests.slice(startAt).some(r => r.url === historyOne)
      && ui.panel().textContent.includes("MATCHING_READ"));
    assert.ok(!ui.find("以原鍵重播") && !ui.find("請求釐清"));
  }
  history = () => Response.json({ ...confirmed, version: 5 });
  ui.find("重新載入").click();
  await ui.ready();
  await usableNewCase(ui, legacyKey);
  assert.equal(ui.window.sessionStorage.getItem(legacyScope), saved);
  assert.equal(ui.posts().length, 0);
  ui.window.location.hash = independent;
  await lookup(ui);
  await until(() => ui.find(reconcileOne));
  ui.find(reconcileOne).click();
  await until(() => ui.find("以原鍵重播"));
  ui.find("以原鍵重播").click();
  await until(() => ui.find("查詢原筆") && !ui.find("以原鍵重播"));
  assert.equal(JSON.parse(ui.window.sessionStorage.getItem(legacyScope)).kind, "unknown");
  ui.find("查詢原筆").click();
  await until(() => ui.find("以原鍵重播"));
  ui.find("以原鍵重播").click();
  await until(() => ui.panel().textContent.includes("已核對原命令收據"));
  assert.equal(ui.window.sessionStorage.length, 0);
  assert.deepEqual(ui.posts().map(commandParts), Array(2).fill([path(customer) + "/evaluations",
    legacyKey, '"2"', '{"action":"request_clarification"}']));
});

test("尚無評次的首次評估在取得引用後仍須核對原鍵，不能查虛構歷史", async t => {
  const empty = { ...incomplete, version: 1, evaluation_version: null, evaluated_at: null, rule_version: null,
    reason: "evaluation_pending" };
  const first = { ...supplied, version: 2, evaluation_version: 1 };
  const ui = start(t, independent, request => {
    if (request.url === path(customer)) return Response.json(ui.posts().length ? first : empty);
    if (request.method === "POST") {
      if (ui.posts().length === 1) throw new TypeError("lost response");
      return receipt(first, "true");
    }
    if (request.url.endsWith("/clarification")) return Response.json({ ...record, version: 2, evaluation_version: 1 });
  });
  await lookup(ui);
  await until(() => ui.find("重新評估"));
  ui.find("重新評估").click();
  await until(() => ui.find("查詢原筆"));
  ui.find("查詢原筆").click();
  await until(() => ui.find("以原鍵重播"));
  assert.ok(!ui.find(reconcileOne) && ui.find("請求釐清").disabled);
  ui.find("以原鍵重播").click();
  await ui.ready();
  const sent = commandParts(ui.posts()[0]);
  assert.deepEqual(sent, [path(customer) + "/evaluations", sent[1], '"1"', '{"action":"evaluate"}']);
  assert.deepEqual(ui.posts().map(commandParts), [sent, sent]);
  assert.equal(ui.window.sessionStorage.length, 0);
  assert.ok(!ui.requests.some(r => r.url.includes("?evaluation_version=")));
});

test("無引用評次在重播前再次變更，須重查原評次，不能用同為空的引用當成同案", async t => {
  let live = incomplete;
  const ui = start(t, independent, request => {
    if (request.url === path(customer)) return Response.json(live);
    if (request.url === historyOne) return Response.json({ ...incomplete, version: live.version });
    if (request.method === "POST") throw new TypeError("unknown outcome");
    if (request.url.endsWith("/clarification")) return Response.json({ ...record, version: live.version,
      evaluation_version: live.evaluation_version });
  });
  await lookup(ui);
  await ui.ready();
  ui.find("請求釐清").click();
  await until(() => ui.find("查詢原筆"));
  ui.find("查詢原筆").click();
  await until(() => ui.find("以原鍵重播"));
  live = { ...incomplete, version: 3, evaluation_version: 2 };
  ui.find("以原鍵重播").click();
  await until(() => ui.find(reconcileOne) || ui.posts().length > 1);
  assert.equal(ui.posts().length, 1);
  await ui.ready();
  assert.ok(ui.panel().textContent.includes("評估 2") && !ui.find("以原鍵重播"));
  ui.find(reconcileOne).click();
  await until(() => ui.find("以原鍵重播"));
  assert.ok(ui.panel().textContent.includes(commandParts(ui.posts()[0])[1]));
  assert.equal(ui.posts().length, 1);
});
