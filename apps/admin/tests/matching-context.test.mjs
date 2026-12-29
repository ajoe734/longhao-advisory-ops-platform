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

function start(t, hash, respond = () => undefined) {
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
  }, { hash });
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
