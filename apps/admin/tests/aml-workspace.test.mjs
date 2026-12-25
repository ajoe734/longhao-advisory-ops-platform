// S17.1 to S17.3 in the production bundle (jsdom). Only the HTTP boundary is synthetic.
import assert from "node:assert/strict";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";
import { build } from "vite";
import { CASE, CONDITION, DECLINED_TEXT, FILING_TEXT, HIT, IDENTITY, answer, identities, uid } from "./aml-fixture.mjs";

const [bundle] = await build({
  root: fileURLToPath(new URL("../", import.meta.url)), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const RESTRICTED = /\/aml\/(cases|screenings|filings)/;
const APPLICATION = uid(250);

async function until(check, detail = () => "") {
  for (let i = 0; i < 400; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(`${check}\n${detail()}`);
}

const problem = (status, code) => Response.json(
  { status, code, detail: "合成拒絕", correlation_id: uid(991), retryable: status >= 500 }, { status });

async function mount(t, as, hash, post = () => assert.fail("unexpected command")) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: `https://example.invalid/admin/?as=${as}#${hash}`, runScripts: "outside-only", pretendToBeVisual: true });
  t.after(() => window.close());
  const gets = [], posts = [], dialogs = [];
  const ui = { window, gets, posts, dialogs, post, accept: true };
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M04", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    const headers = new Headers(init.headers);
    const role = headers.get("Authorization")?.replace("synthetic-", "");
    const { pathname, searchParams } = new URL(url, "https://example.invalid");
    if (init.method === "POST") {
      const command = { role, path: pathname, body: JSON.parse(init.body), key: headers.get("Idempotency-Key"), match: headers.get("If-Match") };
      posts.push(command);
      return ui.post(command, posts.length);
    }
    gets.push(url);
    const { status, body, version } = answer(role, pathname.replace("/api/v1", ""), searchParams);
    return Response.json(body, { status, headers: version ? { ETag: `"${version}"` } : {} });
  };
  Object.defineProperty(window, "crypto", { value: globalThis.crypto });
  window.TextEncoder = TextEncoder;
  window.confirm = message => { dialogs.push(message); return ui.accept; };
  window.eval(script);
  const main = () => window.document.getElementById("main");
  const text = () => main()?.textContent ?? "";
  const all = selector => [...main()?.querySelectorAll(selector) ?? []];
  const button = label => all("button").find(node => node.textContent === label);
  const field = label => all("label").find(node => node.textContent.startsWith(label))?.querySelector("input, select, textarea");
  const set = (label, value) => {
    const node = field(label);
    const event = node.tagName === "SELECT" ? "change" : "input";
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(node), "value").set.call(node, value);
    node.dispatchEvent(new window.Event(event, { bubbles: true }));
  };
  const click = async label => {
    await until(() => button(label) && !button(label).disabled);
    button(label).click();
  };
  const choose = (group, ...values) => {
    const box = all("fieldset").find(node => node.querySelector("legend")?.textContent.startsWith(group));
    values.forEach(value => box.querySelector(`input[value="${value}"]`).click());
  };
  const go = path => { window.location.hash = path; };
  const shows = value => until(() => text().includes(value), () => `${value}\n${text()}`);
  return Object.assign(ui, { main, text, all, button, field, set, click, choose, go, shows });
}

test("S17.1 keeps its restricted view on return and puts verified data beside the candidate", async t => {
  const ui = await mount(t, "aml-officer", "/aml/cases");
  await ui.shows("全部受限案件・共 8 筆");
  await ui.click("新命中");
  await ui.shows("新命中・共 1 筆");
  assert.ok(ui.gets.at(-1).includes("view=new_match"));
  await ui.click(CASE.match);
  await ui.shows("命中候選");
  const [verified, candidate] = ui.all(".m04-compared").map(node => node.textContent);
  assert.ok(verified.includes("客戶核實資料") && verified.includes(IDENTITY) && !verified.includes(HIT));
  assert.ok(candidate.includes("命中候選") && candidate.includes(HIT) && !candidate.includes(IDENTITY));
  assert.ok(ui.text().includes("名稱相似不代表確認命中") && ui.text().includes("list-v18") && ui.text().includes("policy-v2"));
  assert.equal(ui.button("命中比對").getAttribute("aria-pressed"), "true");

  // A recommendation needs a named disposition. It is sent as a recommendation, not a decision.
  ui.set("調查動作", "escalate");
  await until(() => ui.field("建議處置"));
  ui.set("調查或處置理由", "synthetic_birth_year_differs");
  ui.choose("本次調查引用的受限筆記", uid(702));
  await until(() => ui.field("調查或處置理由").value);
  assert.ok(ui.button("送出調查作業").disabled);
  ui.set("建議處置", "exclude_match");
  await until(() => !ui.button("送出調查作業").disabled);
  assert.ok(ui.text().includes("建議不是核決，關係狀態不變"));
  ui.accept = false;
  ui.go("/aml/cases");
  await ui.shows("新命中・共 1 筆");
  await until(() => ui.window.document.activeElement.textContent === CASE.match);
  assert.equal(ui.posts.length, 0);
});

test("S17.1 an unfinished check is never a pass, and a lost recheck stays bound to its original key", async t => {
  const ui = await mount(t, "aml-officer", "/aml/cases");
  await ui.shows("全部受限案件");
  await ui.click("未完成檢核");
  await ui.shows("供應商中斷，檢核未完成");
  assert.ok(ui.text().includes("未完成檢核不代表無命中") && !ui.text().includes("已通過"));
  await ui.click("查原檢核");
  await ui.shows("由新到舊");
  await until(() => ui.all("tbody tr").length === 2);
  assert.ok(ui.text().includes("list-v17"), "the earlier clean check stays in the history");
  ui.set("目前有效的政策版本", "policy-v3");
  await until(() => ui.field("目前有效的政策版本").value);
  ui.set("重新檢核理由", "provider_recovered");

  // A refusal changes nothing and gives the input back.
  ui.post = () => problem(422, "invalid_request");
  await ui.click("重新檢核");
  await until(() => ui.field("重新檢核理由")?.value === "provider_recovered" && !ui.field("重新檢核理由").disabled);
  assert.ok(!ui.text().includes("結果未知"));

  ui.post = (_command, n) => {
    if (n === 2) throw new TypeError("lost receipt");
    return Response.json({ id: uid(413), application_id: APPLICATION, customer_id: uid(150), policy_version: "policy-v3" }, { status: 202 });
  };
  await ui.click("重新檢核");
  await ui.shows("結果未知");
  assert.ok(ui.field("重新檢核理由").disabled, "no second check while the first is unknown");
  await ui.click("例外案件");
  await ui.click("未完成檢核");
  await ui.click("核對原請求");
  await ui.shows("已送出新檢核");
  assert.deepEqual(ui.posts[2], ui.posts[1]);
  assert.deepEqual(ui.posts[1].body, {
    application_id: APPLICATION, customer_id: uid(150), kyc_submission_id: uid(650), scope: ["sanctions"],
    restricted_identity_asset_id: uid(701), screening_policy_version: "policy-v3", reason_code: "provider_recovered",
  });
});

test("S17.2 shows each gap, the new supplement and a neutral customer notice", async t => {
  const receipt = { ...answer("aml-officer", `/aml/cases/${CASE.returned}`).body, version: 5, restricted_evidence_ids: [uid(700), uid(703)] };
  const ui = await mount(t, "aml-officer", `/aml/cases/${CASE.returned}`, () => Response.json(receipt, { headers: { ETag: '"5"' } }));
  await ui.shows("退回補正");
  assert.ok(ui.text().includes("synthetic_decision_request_information（資金來源說明）"));
  assert.ok(ui.text().includes("客戶第 2 版補件已到") && ui.text().includes("尚未引用"));
  assert.ok(ui.text().includes("建議限制特定範圍") && ui.text().includes("範圍：收款與退款"), "the earlier recommendation is kept");

  ui.set("調查動作", "request_information");
  await until(() => ui.text().includes("要求補充的項目（必選）"));
  ui.choose("要求補充的項目", "source_of_funds", "payment_account_ownership");
  ui.set("補件期限", "2099-01-31");
  ui.set("調查或處置理由", "synthetic_gap");
  ui.choose("本次調查引用的受限筆記", uid(703));
  await until(() => !ui.button("送出調查作業").disabled);
  const notices = ui.all(".m04-notice p").map(node => node.textContent);
  assert.ok(notices.some(value => value.includes("資金來源說明、付款或收款帳戶持有證明") && value.includes("2099")));
  notices.forEach(value => assert.doesNotMatch(value, /命中|可疑|申報|AML|洗錢|限制/));
  await ui.click("送出調查作業");
  await ui.shows("作業已記錄");
  assert.deepEqual(ui.posts.map(({ path, match, body }) => [path, match, body]), [[`/api/v1/aml/cases/${CASE.returned}/actions`, '"4"', {
    action: "request_information", reason_code: "synthetic_gap", restricted_note_asset_id: uid(703),
    due_at: "2099-01-31T15:59:59.000Z", requested_items: ["source_of_funds", "payment_account_ownership"],
  }]]);
  assert.deepEqual(ui.dialogs, [], "a sent command is not an unsent draft");
});

test("S17.2 a restriction names scope and release conditions, and a refusal keeps the supervisor's input", async t => {
  const ui = await mount(t, "aml-supervisor", `/aml/cases/${CASE.escalated}`, () => problem(422, "invalid_request"));
  await ui.shows("無法完成審查，結論尚未成立，不等於通過");
  assert.ok(!ui.field("調查動作"), "a supervisor does not investigate");
  ui.set("核定或退回理由", "synthetic_unverified_payer");
  ui.choose("本次核決引用的受限證據", uid(700));
  await until(() => !ui.button("核定解除").disabled);
  assert.ok(ui.button("核定限制").disabled && ui.button("退回補正").disabled);
  ui.choose("限制範圍", "payment_refund");
  await until(() => ui.all('fieldset input[value="payment_refund"]')[0].checked);
  assert.ok(ui.button("核定限制").disabled, "a restriction without release conditions is refused");
  ui.set("解除條件", `${CONDITION}\n\n合成條件：資金來源有原件`);
  await until(() => !ui.button("核定限制").disabled);
  ui.accept = false;
  await ui.click("核定限制");
  assert.equal(ui.posts.length, 0);
  assert.match(ui.dialogs.at(-1), new RegExp(`${CASE.escalated}[\\s\\S]*版本：4[\\s\\S]*限制範圍：收款與退款`));
  ui.accept = true;
  await ui.click("核定限制");
  await until(() => ui.posts.length === 1 && ui.field("核定或退回理由")?.value === "synthetic_unverified_payer");
  assert.deepEqual(ui.posts[0].body, {
    decision: "deny", risk_level: "high", reason_code: "synthetic_unverified_payer", restricted_evidence_ids: [uid(700)],
    restriction_scope: ["payment_refund"], release_conditions: [CONDITION, "合成條件：資金來源有原件"],
  });
  assert.ok(ui.text().includes("已還原未送出的內容，證據須重新選取"));
  assert.equal(ui.field("解除條件").value, `${CONDITION}\n\n合成條件：資金來源有原件`);
  assert.ok(ui.button("核定限制").disabled, "evidence is chosen again");
});

test("UC-17-D a linked review shows the original restriction, and delivery is separate from the decision", async t => {
  const ui = await mount(t, "aml-officer", `/aml/cases/${CASE.review}`);
  await ui.shows("原核決：核定限制");
  assert.ok(ui.text().includes(CONDITION) && ui.text().includes("範圍：收款與退款") && ui.text().includes("業務端可見狀態：不通過"));
  assert.ok(ui.all("a").some(node => node.getAttribute("href") === `#/aml/cases/${CASE.restricted}`));
  ui.go(`/aml/cases/${CASE.restricted}`);
  await ui.shows("同步失敗，業務端尚未更新");
  assert.ok(ui.text().includes("重播原事件，不需重新核決"));
  assert.deepEqual([...ui.field("調查動作").options].map(node => node.textContent), ["以新證據建立關聯複核", "完成受限結案"]);
});

test("S17.3 a filing without a receipt is not done, and closing says what is missing", async t => {
  const ui = await mount(t, "aml-officer", "/aml/cases", () => problem(409, "filing_unresolved"));
  await ui.shows("全部受限案件");
  await ui.click("受限申報");
  await ui.shows("等待外部結果的申報不算完成");
  await ui.click("待回執");
  await until(() => ui.all("tbody tr").length === 1);
  await ui.click(CASE.restricted);
  await ui.shows("第 1 版・等待外部結果");
  assert.ok(ui.text().includes(uid(801)) && ui.text().includes(FILING_TEXT) && !ui.text().includes("原申報回執 "));
  ui.set("調查動作", "close_case");
  await until(() => ui.field("下次覆核日"));
  ui.set("調查或處置理由", "synthetic_close");
  ui.choose("本次調查引用的受限筆記", uid(700));
  await until(() => ui.field("調查或處置理由").value);
  assert.ok(ui.button("送出調查作業").disabled, "closing needs the next review date");
  ui.set("下次覆核日", "2099-01-31");
  await ui.click("送出調查作業");
  assert.match(ui.dialogs.at(-1), /結案不解除限制/);
  await ui.shows("申報尚未取得收件回執，也沒有有效的不申報決定，不能結案");
  assert.deepEqual(ui.posts[0].body, {
    action: "close_case", reason_code: "synthetic_close", restricted_note_asset_id: uid(700), due_at: "2099-01-31T15:59:59.000Z" });

  ui.accept = false;
  ui.go(`/aml/cases/${CASE.closed}`);
  await ui.shows("已受限結案，紀錄仍保留");
  await ui.click("受限申報");
  await ui.shows("原申報回執 synthetic-receipt-1");
  assert.ok(ui.text().includes("到覆核日會自動建立關聯複核"));
  assert.deepEqual([...ui.field("調查動作").options].map(node => node.value), ["open_related_review"]);

  // A decision not to file is a filing matter: listed and shown in S17.3, absent from the case page.
  ui.go("/aml/cases");
  await ui.click("受限申報");
  await ui.click("後續監測");
  await until(() => ui.all("tbody tr").length === 2);
  assert.ok(ui.text().includes("主管決定不申報") && ui.text().includes("尚未建稿"));
  await ui.click(CASE.declined);
  await ui.shows(DECLINED_TEXT);
  assert.ok(ui.text().includes("不申報，改採其他處置・有效") && ui.text().includes("主管已決定不申報。") && !ui.button("決定不申報"));
  await ui.click("返回案件明細");
  await until(() => ui.text().includes("處理紀錄"));
  assert.ok(!ui.text().includes(DECLINED_TEXT) && !ui.text().includes("不申報，改採"));
});

test("S17.3 a decided case waits for a filing judgement, and only a named reason and evidence settle it", async t => {
  const ui = await mount(t, "aml-supervisor", "/aml/cases", () => problem(409, "filing_unresolved"));
  await ui.shows("全部受限案件");
  await ui.click("受限申報");
  await ui.click("待核決");
  await until(() => ui.all("tbody tr").length === 1 && ui.text().includes("尚無申報判斷"));
  await ui.click(CASE.undecided);
  await ui.shows("適用標準待法遵核定（TBD）");
  ui.set("不申報的理由", DECLINED_TEXT);
  await until(() => ui.field("不申報的理由").value === DECLINED_TEXT);
  assert.ok(ui.button("決定不申報").disabled, "a reason alone is not a basis");
  ui.choose("本次判斷依據", uid(700));
  ui.accept = false;
  await ui.click("決定不申報");
  assert.equal(ui.posts.length, 0);
  assert.match(ui.dialogs.at(-1), new RegExp(`${CASE.undecided}[\\s\\S]*尚未建稿[\\s\\S]*關係狀態不變`));
  ui.accept = true;
  await ui.click("決定不申報");
  await until(() => ui.posts.length === 1 && ui.text().includes("申報版本或證據不符"));
  assert.deepEqual(ui.posts.map(({ path, match, body }) => [path, match, body]), [[`/api/v1/aml/cases/${CASE.undecided}/filing`, '"4"',
    { action: "no_filing", reason: DECLINED_TEXT, restricted_evidence_ids: [uid(700)] }]]);
  ui.accept = false;
});

test("leaving asks about unsent text, keeps it for the same person only and never keeps evidence", async t => {
  const ui = await mount(t, "aml-officer", `/aml/cases/${CASE.match}`);
  const write = async value => {
    await until(() => ui.field("調查或處置理由"));
    ui.set("調查或處置理由", value);
    ui.choose("本次調查引用的受限筆記", uid(702));
    await until(() => !ui.button("送出調查作業").disabled);
  };
  await write("synthetic_kept");
  // Changing the working view is not leaving the case.
  await ui.click("調查與處置");
  await ui.click("受限申報");
  await ui.shows("尚未建稿");
  await ui.click("返回案件明細");
  await until(() => ui.field("調查或處置理由")?.value === "synthetic_kept");
  assert.deepEqual(ui.dialogs, []);
  ui.go("/aml/cases");
  await ui.shows("全部受限案件");
  assert.equal(ui.dialogs.length, 1);
  assert.match(ui.dialogs[0], /尚有未送出內容/);
  ui.go(`/aml/cases/${CASE.match}`);
  await ui.shows("已還原未送出的內容，證據須重新選取");
  assert.equal(ui.field("調查或處置理由").value, "synthetic_kept");
  assert.ok(ui.button("送出調查作業").disabled && !ui.all(".m04-evidence-selection input:checked").length);
  assert.deepEqual([ui.window.localStorage, ui.window.sessionStorage].map(store => JSON.stringify({ ...store }).includes("synthetic_kept")), [false, false]);

  ui.accept = false;
  ui.go("/aml/cases");
  await ui.shows("全部受限案件");
  ui.go(`/aml/cases/${CASE.match}`);
  await until(() => ui.field("調查或處置理由"));
  assert.equal(ui.field("調查或處置理由").value, "");

  // Even a kept draft is gone once another person has been signed in.
  ui.accept = true;
  await write("synthetic_first_person");
  const person = ui.window.document.querySelector(".identity select");
  for (const key of ["aml-supervisor", "aml-officer"]) {
    person.value = key;
    person.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
    await until(() => person.value === key && ui.text().includes("處理紀錄") && !!ui.field("調查動作") === (key === "aml-officer"));
    assert.ok(!ui.all("input, textarea").some(node => node.value === "synthetic_first_person"));
  }
  assert.equal(ui.field("調查或處置理由").value, "");
  assert.equal(ui.posts.length, 0);
});

test("a business role gets the neutral status only and a direct link reveals nothing", async t => {
  const ui = await mount(t, "sales", "/aml/cases");
  await ui.shows("申請檢核狀態");
  await until(() => ui.all("tbody tr").length === 1);
  assert.ok(ui.text().includes(uid(204)) && !ui.gets.some(url => RESTRICTED.test(url)));
  ui.go(`/aml/cases/${CASE.restricted}`);
  await delay(300);
  await until(() => ui.text().trim());
  for (const secret of [CONDITION, FILING_TEXT, DECLINED_TEXT, "收款與退款", "核定限制", uid(404)]) assert.ok(!ui.text().includes(secret), secret);
  assert.ok(!ui.all("form, select").length && ui.posts.length === 0);
  t.diagnostic(ui.text().slice(0, 200));
});
