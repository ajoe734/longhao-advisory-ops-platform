import assert from "node:assert/strict";
import test from "node:test";
import { button, customer, mount, noMatch, path, receipt, record, until } from "./matching-host.mjs";

test("S03.1／S03.2 1440×900 繁中，結果未知後權限被撤銷，恢復後才能重播原判斷", async t => {
  let authorized = true;
  const ui = await mount(t, ({ url, method }) => {
    if (!authorized && url === path(customer)) return new Response(null, { status: 403 });
    if (method === "POST") return ui.posts().length === 1 ? new Response(null, { status: 503 }) : receipt(record, "true");
    return Response.json(url.endsWith("/clarification") ? record : noMatch);
  });
  assert.equal(ui.document.documentElement.lang, "zh-Hant");
  assert.match(ui.panel().textContent, /目前無可提供的合適組合/);
  (await ui.judge("confirm_no_match", "合成排除理由")).click();
  await until(() => button(ui.panel(), "查詢原筆"));
  assert.match(ui.panel().textContent, /結果未知/);
  button(ui.panel(), "查詢原筆").click();
  await until(() => button(ui.panel(), "以原鍵重播"));

  // A permitted lookup does not authorize a subsequent replay.
  const beforeReplay = ui.requests.length;
  authorized = false;
  button(ui.panel(), "以原鍵重播").click();
  await until(() => ui.panel().querySelector('[data-state="denied"]'));
  assert.deepEqual(ui.requests.slice(beforeReplay).filter(row => row.url === path(customer)).map(row => row.method), ["GET"]);
  assert.equal(ui.posts().length, 1);
  assert.equal(ui.dialog(), null);
  assert.doesNotMatch(ui.panel().textContent, /合成排除理由|合成模型甲|以原鍵重播/);

  authorized = true;
  button(ui.panel(), "查詢").click();
  await until(() => button(ui.panel(), "以原鍵重播"));
  assert.equal(ui.posts().length, 1);
  button(ui.panel(), "以原鍵重播").click();
  await until(() => ui.panel().textContent.includes("已保存：確認無可提供方案"));
  assert.equal(ui.posts().length, 2);
  const [original, replay] = ui.posts();
  assert.equal(original.url, path(customer) + "/clarification");
  assert.equal(replay.url, original.url);
  assert.deepEqual(JSON.parse(original.body), { action: "confirm_no_match", reason: "合成排除理由" });
  assert.equal(replay.body, original.body);
  for (const header of ["If-Match", "Idempotency-Key"]) {
    assert.ok(original.headers.get(header));
    assert.equal(replay.headers.get(header), original.headers.get(header));
  }
  assert.equal(ui.window.sessionStorage.length, 0);
});
