// S00.1 take-over and transfer in the built App. Only HTTP is simulated: each
// fake module below keeps one versioned object and answers like its real API.
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
import { JSDOM } from "jsdom";

async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check) + "\n" + document.querySelector("#main")?.textContent);
}
const find = selector => document.querySelector(selector);
const button = text => [...document.querySelectorAll("button")].find(node => node.textContent === text);
const panel = () => find('[aria-label="責任指派"]');
const seen = text => document.querySelector("#main").textContent.includes(text);
const fill = (name, value) => {
  const field = find(`form [name="${name}"]`);
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, value);
  field.dispatchEvent(new Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
};
// The shared control rule in styles.css. A button it misses falls back to the browser's grey default.
const styled = readFileSync(new URL("../src/styles.css", import.meta.url), "utf8").match(/^(\.workbench :is\(button[^{]+)\{/m)[1].trim();
const unstyled = () => [...document.querySelectorAll("#main button")].filter(node => !node.matches(styled)).map(node => node.textContent);
const problem = (status, code) => Response.json({ status, code, detail: code }, { status });

async function mount(t, respond, keys = ["me"]) {
  const dist = new URL("../dist/", import.meta.url);
  const dom = new JSDOM(readFileSync(new URL("index.html", dist), "utf8"), {
    url: "https://example.invalid/admin/?as=me#/work", pretendToBeVisual: true,
  });
  t.after(() => dom.window.close());
  for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement",
    "Element", "AbortController", "FormData"]) globalThis[key] = dom.window[key];
  window.scrollTo = () => {};
  const actors = keys.map(key => ({ key, actor_id: key, roles: ["service_supervisor"], label: "合成人員 " + key, authorization: key }));
  globalThis.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ status: "ready",
      modules: ["M06", "M11", "M13"].map(module_id => ({ module_id, status: "loaded" })) });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: actors });
    if (url === "/internal/platform/world/assets") return Response.json({ asset_id: "synthetic-evidence" });
    return respond(url.replace("/api/v1", ""), init);
  };
  const script = new URL(find('script[type="module"]').src).pathname.replace("/admin/", "");
  await import(new URL(script + "?case=" + encodeURIComponent(t.name), dist));
  await until(() => find(".work-item") || find('[data-state="empty"]'));
}

const base = { title: "合成工作", source: "合成來源", reason: "合成原因", subject: "合成對象", work_type: "合成", workspace: "合成工作區",
  next_step: "核對交接脈絡", status: "in_progress", priority: "normal", due_at: null, open_path: "/support/s1" };

/** One module object with a version, CAS and idempotency receipts. */
function module(operation, overrides = {}) {
  const state = { version: 3, holder: null, allowed: true, people: [{ id: "me", name: "本人" }, { id: "peer", name: "合成同事" }],
    offers: ["assign_review_case", "claim_pool_customer"].includes(operation) ? ["take_over"] : ["take_over", "transfer"], condition: "合成條件", history: [], posts: [], reads: 0, receipts: new Map(), fault: null, ...overrides };
  const kinds = {
    assign_service_case: {
      path: "/service-cases/s1", command: "/service-cases/s1/assignment", target: body => body.assignee_id,
      view: () => ({ id: "s1", version: state.version, assignee_id: state.holder, state: "assigned",
        allowed_actions: state.allowed ? ["assign_service_case"] : [], first_response_due_at: "2027-01-02T00:00:00Z", resolution_due_at: null,
        ...(state.people && { eligible_handlers: state.people.map(row => ({ actor_id: row.id, label: row.name })) }) }),
    },
    assign_review_case: {
      path: "/review-cases/s1", command: "/review-cases/s1/assignment", target: body => body.assignee_id,
      view: () => ({ id: "s1", version: state.version, assignee_id: state.holder, state: "queued", pending_revision_ids: ["r"],
        allowed_actions: state.allowed ? ["assign_review_case"] : [] }),
    },
    change_people_work_item: {
      path: "/people/work-items", command: "/people/work-items/s1/actions", target: body => body.assignee_id,
      view: () => ({ report_version_id: "s1", revision: state.version, assignee_id: state.holder, state: "ready_to_sign",
        expires_at: "2027-01-02T00:00:00Z", allowed_actions: state.allowed ? ["assign"] : [], history: state.history,
        eligible_assignees: state.people.map(row => ({ staff_id: row.id, name: row.name })) }),
      list: true,
    },
    claim_pool_customer: {
      path: "/ownership/company-pool?limit=200", command: "/ownership/pool-entries/s1/claim", target: body => body.salesperson_id,
      view: () => ({ id: "s1", version: state.version, claimed_by: state.holder, state: state.holder ? "claimed" : "available",
        allowed_actions: state.allowed && !state.holder ? ["claim_pool_customer"] : [] }),
      list: true, status: 201,
    },
  };
  const kind = kinds[operation];
  const item = () => ({ ...base, work_item_id: "w1", assignee: state.holder ?? "待指派",
    ...(state.holder && { assigned_to_other: state.holder !== "me" }),
    assignment: { condition: state.condition, operation, object_id: "s1", offers: state.offers } });
  const respond = (url, init = {}) => {
    if (url === "/work-items") return Response.json({ items: [item()] });
    if (init.method === "POST") {
      assert.equal(url, kind.command, "only the module's own assignment command may write");
      const version = init.headers.get("If-Match"), key = init.headers.get("Idempotency-Key");
      state.posts.push({ version, key, body: init.body, actor: init.headers.get("Authorization") });
      if (state.fault === "before") { state.fault = null; throw new TypeError("network"); }
      const target = kind.target(JSON.parse(init.body));
      const receipt = state.receipts.get(key);
      if (receipt) return Response.json(receipt, { status: kind.status ?? 200 });
      if (!state.allowed) return problem(403, "forbidden");
      if (version !== `"${state.version}"`) return problem(412, "stale_version");
      state.version++;
      state.holder = target;
      const saved = operation === "claim_pool_customer" ? { salesperson_id: target } : kind.view();
      state.receipts.set(key, saved);
      if (state.fault === "after") { state.fault = null; return problem(504, "gateway_timeout"); }
      return Response.json(saved, { status: kind.status ?? 200 });
    }
    if (url.startsWith("/service-cases/s1/responses")) return Response.json({ next_cursor: null, items: [
      { id: "d", record_type: "draft", draft: { state: "drafted" } }, { id: "r", record_type: "response", response: { state: "unknown" } }] });
    if (url === kind.path) {
      state.reads++;
      return Response.json(kind.list ? { items: [kind.view()], next_cursor: null, as_of: "now" } : kind.view());
    }
    return problem(404, "not_found");
  };
  return { state, respond, item };
}

const required = { assign_service_case: [], assign_review_case: [],
  change_people_work_item: [["reason", "原承辦休假"], ["evidence", "e1"]], claim_pool_customer: [["due", "2027-01-02T10:30"]] };
const expected = {
  assign_service_case: { assignee_id: "me", reason_code: "self_assigned" },
  assign_review_case: { assignee_id: "me", reason_code: "self_assigned" },
  change_people_work_item: { action: "assign", assignee_id: "me", reason: "原承辦休假", evidence_id: "e1" },
  claim_pool_customer: { salesperson_id: "me", first_contact_due_at: "2027-01-02T10:30:00+08:00", reason_code: "pool_claim" },
};
async function takeOver(operation, confirm = true) {
  await until(() => button("接手"));
  button("接手").click();
  await until(() => button("確認接手"));
  for (const [name, value] of required[operation]) fill(name, value);
  if (confirm) button("確認接手").click();
}

for (const operation of Object.keys(required)) {
  test("take over uses the module command once and refreshes the holder: " + operation, async t => {
    const { state, respond } = module(operation);
    await mount(t, respond);
    await takeOver(operation, false);
    assert.match(find("form").textContent, /未完項目.*下一步：核對交接脈絡/s);
    assert.deepEqual(unstyled(), []);
    assert.equal(state.posts.length, 0, "nothing is sent before confirmation");
    button("確認接手").click();
    button("確認接手")?.click();
    await until(() => seen("接手已完成") && find(".work-item").textContent.includes("負責人me"));
    assert.equal(state.posts.length, 1);
    assert.deepEqual(JSON.parse(state.posts[0].body), expected[operation]);
    assert.equal(state.posts[0].version, '"3"');
    assert.match(state.posts[0].key, new RegExp("^" + operation + ":.+"));
    await until(() => seen("此工作已有承辦人"));
    assert.equal(button("接手"), undefined);
    button("知道了").click();
    await until(() => !seen("接手已完成"));
  });

  test("lost race shows the current holder and never overwrites: " + operation, async t => {
    const { state, respond } = module(operation);
    await mount(t, respond);
    await takeOver(operation, false);
    state.version = 4;
    state.holder = "rival";
    button("確認接手").click();
    await until(() => seen("接手未成立"));
    assert.match(find('[data-assignment="conflict"]').textContent, /v3.*v4.*rival/);
    await until(() => seen("此工作已有承辦人"));
    assert.equal(state.holder, "rival");
    assert.equal(state.posts.length, 1);
    assert.equal(button("接手"), undefined);
  });
}

for (const [name, overrides, text] of [
  ["held by someone", { holder: "rival", offers: ["take_over"], people: null }, "此工作已有承辦人"],
  ["viewer not on the eligible list", { people: [{ id: "peer", name: "合成同事" }] }, "您目前不符合接手條件"],
  ["permission withdrawn after listing", { allowed: false }, "目前沒有合資格的接手人"],
  ["nobody else eligible", { holder: "me", people: [{ id: "me", name: "本人" }] }, "目前沒有合資格的接手人"],
]) test("no button when " + name, async t => {
  const { state, respond } = module("assign_service_case", overrides);
  await mount(t, respond);
  await until(() => seen(text));
  assert.equal(button("接手"), undefined);
  if (name !== "viewer not on the eligible list") assert.equal(button("轉派"), undefined);
  assert.equal(state.posts.length, 0);
});

test("complaint explains why take over is missing and can still be transferred", async t => {
  const { state, respond } = module("assign_service_case", { offers: ["transfer"], condition: "投訴案件未提供接手",
    people: [{ id: "peer", name: "合成同事" }] });
  await mount(t, respond);
  await until(() => button("轉派"));
  assert.equal(button("接手"), undefined);
  assert.match(panel().textContent, /目前承辦人：待指派.*不可接手：投訴案件未提供接手/s);
  assert.ok(!seen("您目前不符合接手條件"), "the viewer's own qualification was never checked");
  button("轉派").click();
  await until(() => find("form"));
  fill("target", "peer");
  fill("reason", "獨立複查");
  button("確認轉派").click();
  await until(() => seen("轉派已完成，負責人為 合成同事") && seen("不可接手：此工作已有承辦人"));
  assert.deepEqual(state.posts.map(row => JSON.parse(row.body)), [{ assignee_id: "peer", reason_code: "獨立複查" }]);
});

test("unsupported source shows its reason, no button and reads nothing", async t => {
  const reads = [];
  await mount(t, url => {
    reads.push(url);
    return Response.json({ items: [{ ...base, work_item_id: "w1", assignee: "交付作業員",
      assignment: { condition: "交付回執沒有接手命令", operation: null, object_id: null, offers: [] } }] });
  });
  assert.match(panel().textContent, /不提供接手或轉派：交付回執沒有接手命令/);
  assert.equal(button("接手") ?? button("轉派"), undefined);
  assert.deepEqual(reads, ["/work-items"]);
});

test("original that cannot be read offers nothing until it is checked again", async t => {
  const { respond } = module("assign_service_case");
  let down = true;
  await mount(t, (url, init) => down && url === "/service-cases/s1" ? problem(503, "down") : respond(url, init));
  await until(() => button("重新核對"));
  assert.equal(button("接手") ?? button("轉派"), undefined);
  down = false;
  button("重新核對").click();
  await until(() => button("接手") && button("轉派"));
});

for (const operation of ["assign_service_case", "change_people_work_item"]) {
  test("transfer confirms the target, open work and history: " + operation, async t => {
    const { state, respond } = module(operation, { holder: "first", history: [{ action: "assign", at: "2026-12-01T00:00:00Z",
      previous_assignee_id: null, assignee_id: "first", reason: "初次指派" }] });
    await mount(t, respond);
    await until(() => button("轉派"));
    assert.equal(button("接手"), undefined);
    button("轉派").click();
    await until(() => find("form"));
    assert.ok(document.activeElement.textContent.startsWith("確認轉派"));
    assert.deepEqual([...find("form select").options].map(row => row.value), ["", "me", "peer"]);
    const text = find("form").textContent;
    assert.match(text, /目前承辦人：first/);
    assert.match(text, operation === "assign_service_case" ? /待覆核草稿 1 件・尚未確認送達的回覆 1 件.*前任承辦紀錄/s
      : /原責任歷史.*待安排 → first・初次指派/s);
    button("確認轉派").click();
    await delay(20);
    assert.equal(state.posts.length, 0, "target and reason are required");
    fill("target", "peer");
    fill("reason", "工作量調整");
    if (operation === "change_people_work_item") {
      button("建立合成證據").click();
      await until(() => find('[name="evidence"]').value === "synthetic-evidence");
    }
    button("確認轉派").click();
    await until(() => seen("轉派已完成，負責人為 合成同事") && find(".work-item").textContent.includes("負責人peer"));
    assert.deepEqual(JSON.parse(state.posts[0].body), operation === "assign_service_case"
      ? { assignee_id: "peer", reason_code: "工作量調整" }
      : { action: "assign", assignee_id: "peer", reason: "工作量調整", evidence_id: "synthetic-evidence" });
    assert.equal(state.posts.length, 1);
  });
}

test("cancel sends nothing and keeps focus in the section", async t => {
  const { state, respond } = module("assign_service_case");
  await mount(t, respond);
  await takeOver("assign_service_case", false);
  button("取消").click();
  await until(() => button("接手"));
  assert.ok(document.activeElement === panel());
  assert.equal(state.posts.length, 0);
});

for (const operation of Object.keys(required)) {
  test("unknown result that was applied is settled by reading: " + operation, async t => {
    const { state, respond } = module(operation, { fault: "after" });
    await mount(t, respond);
    await takeOver(operation);
    await until(() => seen("接手結果未知"));
    assert.equal(button("以原請求重送") ?? button("接手") ?? button("轉派"), undefined, "query comes first");
    button("查詢原筆").click();
    await until(() => seen("不需重送"));
    assert.equal(state.posts.length, 1);
    assert.equal(state.version, 4);
  });

  test("unknown result that was not applied repeats the same request: " + operation, async t => {
    const { state, respond } = module(operation, { fault: "before" });
    await mount(t, respond);
    await takeOver(operation);
    await until(() => seen("接手結果未知"));
    assert.equal(button("以原請求重送"), undefined);
    button("查詢原筆").click();
    await until(() => button("以原請求重送"));
    button("以原請求重送").click();
    await until(() => seen("接手已完成"));
    assert.equal(state.posts.length, 2);
    assert.deepEqual(state.posts[0], state.posts[1]);
    assert.equal(state.version, 4);
  });
}

test("unknown result overtaken by someone else is never sent again", async t => {
  const { state, respond } = module("assign_service_case", { fault: "before" });
  await mount(t, respond);
  await takeOver("assign_service_case");
  await until(() => button("查詢原筆"));
  state.version = 5;
  state.holder = "rival";
  button("查詢原筆").click();
  await until(() => seen("不再重送"));
  assert.match(find('[data-assignment="conflict"]').textContent, /v3.*v5.*rival/);
  assert.equal(state.posts.length, 1);
});

test("resending after the original moved is refused, not overwritten", async t => {
  const { state, respond } = module("assign_service_case", { fault: "before" });
  await mount(t, respond);
  await takeOver("assign_service_case");
  await until(() => button("查詢原筆"));
  button("查詢原筆").click();
  await until(() => button("以原請求重送"));
  state.version = 4;
  state.holder = "rival";
  button("以原請求重送").click();
  await until(() => seen("接手未成立"));
  assert.equal(state.holder, "rival");
  assert.equal(state.posts[0].key, state.posts[1].key);
});

test("unknown result survives leaving, filtering and a failed list, but not another identity", async t => {
  const { state, respond } = module("assign_service_case", { fault: "before" });
  let down = false;
  await mount(t, (url, init) => url === "/work-items" && down ? problem(503, "down") : respond(url, init), ["me", "other"]);
  await takeOver("assign_service_case");
  await until(() => button("查詢原筆"));
  find(".work-item > button").click();
  await until(() => !find(".workbench"));
  location.hash = "/work";
  await until(() => find(".work-item") && button("查詢原筆"));
  assert.equal(button("接手"), undefined);
  const filter = find(".worklist-controls select");
  filter.value = "completed";
  filter.dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => find('[data-state="empty"]') && button("查詢原筆"));
  down = true;
  button("更新清單").click();
  await until(() => find('[data-state="failed"]') && button("查詢原筆"));
  assert.deepEqual(unstyled(), [], "recovery buttons keep the shared control style beside a failed list");
  down = false;
  const identity = find(".identity select");
  identity.value = "other";
  identity.dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => find(".work-item") && panel()?.textContent.includes("目前承辦人"));
  assert.equal(button("查詢原筆"), undefined);
  assert.equal(state.posts.length, 1);
});

test("refusal keeps the original and explains the condition", async t => {
  const { state, respond } = module("assign_service_case");
  await mount(t, respond);
  await takeOver("assign_service_case", false);
  state.allowed = false;
  button("確認接手").click();
  await until(() => seen("接手未成立（forbidden）"));
  await until(() => seen("不可接手"));
  assert.equal(button("接手") ?? button("轉派"), undefined);
  assert.equal(state.holder, null);
});
