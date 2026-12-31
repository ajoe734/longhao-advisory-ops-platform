// #755 acceptance, request 42b99448795c4191ad2296daef60ef61. Real App and handler, synthetic inputs.
import assert from "node:assert/strict";
import test from "node:test";
import { mount, until } from "./catalog-host.mjs";

const A = "model-a", B = "model-b";
const approved = 'h.accept(approved())\nh.accept(approved("model-b"))';
const higher = 'source("model-a", 2, risk_level="high", risk_disclosure_version="risk-disclosure-v2", description_text="高風險新版")';
const copy = { text: "僅甲舊版", version: "copy-A", risk_disclosure_version: "risk-A", reason_code: "update_A" };
const read = (scope, name) => scope().querySelector(`[name="${name}"]`).value;
const values = (scope, expected) => {
  for (const [name, value] of Object.entries(expected)) assert.equal(read(scope, name), value, name);
};
function prompts(ui, keep = true) {
  const messages = [];
  ui.window.confirm = message => { messages.push(message); return keep; };
  return messages;
}
async function revise(ui, version = 1) {
  await ui.open(A, version);
  await ui.click("建立說明新版", ui.details);
  await until(ui.revision);
}
async function save(ui) {
  await ui.click("存成新版草稿", ui.revision);
  await until(() => ui.rows().length === 3 && ui.details());
  return ui.server.run('result=next([r["risk_disclosure_version"],r["change_classification"]] for r in h.list_staff().json()["items"] if r["description_version"]=="copy-A")');
}

for (const mode of ["direct", "keep", "v2", "return", "pause"]) {
  test(`#755 ${mode}`, async t => {
    const review = ["return", "pause"].includes(mode);
    const ui = await mount(t, { as: review ? "supervisor" : "product", prepare: approved });
    const asked = prompts(ui);
    if (review) {
      const choose = () => ui.choose(A, mode === "pause" ? "評估暫停影響" : "退回修正");
      await choose();
      await ui.set(ui.review, { note: "補正A" });
      await ui.open(B);
      await choose();
      assert.equal(read(ui.review, "note"), "補正A");
      assert.equal(asked.length, 1);
      assert.equal(ui.server.posts("/reviews").length, 0);
      return;
    }
    await revise(ui);
    await ui.set(ui.revision, copy);
    if (mode !== "direct") {
      await ui.open(B);
      if (mode === "v2") {
        await ui.server.run(higher);
        await ui.reload();
        await revise(ui, 2);
        assert.equal(read(ui.revision, "text"), "高風險新版");
        return;
      }
      await revise(ui);
      await ui.set(ui.revision, { version: "copy-A" });
    }
    assert.deepEqual(await save(ui), ["risk-A", "material_change"]);
    assert.equal(asked.length, mode === "direct" ? 0 : 1);
    const { client_description, reason_code } = JSON.parse(ui.server.posts("/description-revisions")[0].body);
    assert.deepEqual({ ...client_description, reason_code }, copy);
  });
}

const pause = { reason_code: "pause_A", note: "限制甲", new_subscriptions: "stop", existing_services: "keep_active",
  contract_basis_ref: "synthetic://basis", notification_plan_ref: "synthetic://notice", follow_up_owner: "合成主管" };
const stopped = `
record = approved()
paused = h.review(record["id"], record["version"], cases.SUPERVISOR, "pause",
                  extra={"pause_scope": {"new_subscriptions": "pause", "existing_services": "keep_active"}}).json()
approved("model-b")
links("model-a", ("active_service", 1))`;
const ready = stopped + '\nassert h.confirm_resume_risk(paused).status_code == 200';
const service = "service:00000000-0000-0000-0000-000000000001";
const resume = { note: "核對恢復甲", reason_code: "checked_risk", evidence_ref: "synthetic://resume",
  source_recovery_evidence_ref: "synthetic://recovery", source_freshness_valid_until: "2099-01-01T08:00",
  data_freshness: "synthetic://freshness", display_rights: "synthetic://rights" };
async function conditions(ui) {
  await ui.click("查看恢復條件", () => ui.row(A));
  await until(() => ui.resume()?.querySelector("[name=reason_code]"));
}

const forms = [
  ["說明", "product", approved, revise, "revision", copy],
  ["退修", "supervisor", approved, ui => ui.choose(A, "退回修正"), "review", { note: "補正甲", reason_code: "correct_A" }],
  ["暫停", "supervisor", approved, ui => ui.choose(A, "評估暫停影響"), "review", pause],
  ["研究", "research", stopped, conditions, "resume", { note: "核對風險甲", reason_code: "checked_risk" }],
  ["恢復", "supervisor", ready, conditions, "resume", resume],
];
for (const [label, as, prepare, open, scope, inputs] of forms) {
  for (const keep of [true, false]) {
    test(`離開${label}表單後${keep ? "保留" : "捨棄"}所有輸入，決定與受眾須重新確認`, async t => {
      const ui = await mount(t, { as, prepare });
      const asked = prompts(ui, keep);
      const panel = ui[scope];
      await open(ui);
      const initial = Object.fromEntries(Object.keys(inputs).map(name => [name, read(panel, name)]));
      await ui.set(panel, inputs);
      if (inputs === resume) {
        await ui.set(panel, { existing_services: "resume_verified", [service]: "resume" });
        await ui.click("核對恢復內容", panel);
        assert.ok(ui.button("確認恢復訂閱"));
      }
      assert.ok(unloadBlocked(ui));
      await ui.open(B);
      assert.equal(asked.length, 1);
      assert.match(asked[0], /保留草稿/);
      await open(ui);
      values(panel, keep ? inputs : initial);
      if (inputs === resume) {
        assert.equal(read(panel, "existing_services"), "");
        assert.ok(!ui.button("確認恢復訂閱"));
        await ui.set(panel, { existing_services: "resume_verified" });
        assert.equal(read(panel, service), "");
      }
      if (scope === "resume") assert.equal(ui.server.calls.filter(c => c.url.pathname.endsWith("/resume-readiness")).length, 2);
      assert.equal(ui.server.posts().length, 0);
    });
  }
}

for (const name of ["version", "risk_disclosure_version", "reason_code", "text"]) {
  test(`單獨編輯 ${name} 即提示，重新載入後保留原值（含清空）`, async t => {
    const ui = await mount(t, { prepare: approved });
    const asked = prompts(ui);
    await revise(ui);
    const value = name === "text" ? "" : copy[name];
    await ui.set(ui.revision, { [name]: value });
    await ui.reload();
    assert.equal(asked.length, 1);
    await revise(ui);
    assert.equal(read(ui.revision, name), value);
    if (name === "risk_disclosure_version") {
      await ui.set(ui.revision, { version: copy.version });
      assert.deepEqual(await save(ui), ["risk-A", "material_change"]);
    }
  });
}

test("不同紀錄與快照先比較，採用須另按，原紀錄的草稿不變", async t => {
  const ui = await mount(t, { prepare: approved });
  prompts(ui);
  await revise(ui);
  await ui.set(ui.revision, copy);
  await ui.open(B);
  await ui.click("建立說明新版", ui.details);
  assert.equal(read(ui.revision, "version"), "");
  assert.doesNotMatch(ui.revision().textContent, /比較草稿/);
  await ui.server.run(higher);
  await ui.reload();
  await revise(ui, 2);
  values(ui.revision, { version: "", text: "高風險新版", risk_disclosure_version: "risk-disclosure-v2" });
  const apply = "採用已比較的草稿欄位";
  assert.ok(!ui.button(apply));
  const compare = [...ui.revision().querySelectorAll("button")].find(b => b.textContent.startsWith("比較草稿"));
  compare.click();
  await until(() => ui.button(apply));
  assert.match(ui.revision().textContent, /風險等級.*高.*僅甲舊版.*高風險新版/);
  assert.equal(read(ui.revision, "version"), "");
  await ui.click(apply, ui.revision);
  values(ui.revision, copy);
  prompts(ui, false);
  await ui.open(B);
  await revise(ui);
  values(ui.revision, copy);
  assert.equal(ui.server.posts().length, 0);
});

test("同一紀錄版本前進，先阻擋過期清單，再比較退修理由", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: 'source()\nsource("model-b")' });
  prompts(ui);
  await ui.choose(A, "退回修正");
  await ui.set(ui.review, { note: "核對甲" });
  await ui.open(B);
  await ui.server.run('record = next(r for r in h.list_staff().json()["items"] if r["portfolio_ref"] == "model-a")\nassert h.review(record["id"], record["version"], cases.PRODUCT, "product_verified").status_code == 200');
  await ui.click("退回修正", () => ui.row(A));
  await until(() => ui.screen().includes("無法確認草稿版本"));
  assert.ok(!ui.review() && !ui.screen().includes("核對甲"));
  await ui.reload();
  await ui.choose(A, "退回修正");
  assert.equal(read(ui.review, "note"), "");
  assert.match(ui.review().textContent, /比較草稿/);
  assert.equal(ui.server.posts().length, 0);
});

test("同一筆換動作與同角色換身分不帶入草稿", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: approved });
  prompts(ui);
  await ui.choose(A, "退回修正");
  await ui.set(ui.review, { note: "限前一身分" });
  await ui.choose(A, "評估暫停影響");
  assert.equal(read(ui.review, "note"), "");
  assert.doesNotMatch(ui.review().textContent, /比較草稿/);
  await ui.choose(A, "退回修正");
  assert.equal(read(ui.review, "note"), "限前一身分");
  await ui.as("unscoped");
  await ui.choose(A, "退回修正");
  assert.equal(read(ui.review, "note"), "");
  await ui.as("supervisor");
  await ui.choose(A, "退回修正");
  assert.equal(read(ui.review, "note"), "");
  assert.equal(ui.server.posts().length, 0);
});

for (const failure of ["forbidden", "action", "tenant", "id", "snapshot"]) {
  test(`重開草稿須查原件，${failure} 不得揭露或送出`, async t => {
    const ui = await mount(t, { as: "supervisor", prepare: approved });
    prompts(ui);
    await ui.choose(A, "退回修正");
    await ui.set(ui.review, { note: "限原件" });
    await ui.open(B);
    let checked = 0;
    ui.server.after = async (call, response) => {
      if (!/\/portfolios\/[^/]+$/.test(call.url.pathname)) return;
      checked++;
      if (failure === "forbidden") return Response.json({ status: 403, code: "forbidden" }, { status: 403 });
      const edits = { action: { allowed_actions: [] }, tenant: { tenant_id: "other" }, id: { id: "other" },
        snapshot: { source_snapshot_sha256: "b".repeat(64) } };
      return Response.json({ ...await response.json(), ...edits[failure] });
    };
    await ui.click("退回修正", () => ui.row(A));
    await until(() => ui.screen().includes("無法確認草稿版本"));
    assert.equal(checked, 1);
    assert.ok(!ui.review() && !ui.screen().includes("限原件"));
    ui.server.after = undefined;
    await ui.choose(A, "退回修正");
    assert.equal(read(ui.review, "note"), "限原件");
    assert.equal(ui.server.posts().length, 0);
  });
}

test("保留暫停範圍，重新查證變動的受眾並送出當下摘要", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: approved + '\nlinks("model-a", ("active_service", 1))' });
  const asked = prompts(ui);
  await ui.choose(A, "評估暫停影響");
  await until(() => ui.review().textContent.includes(service.slice(8)));
  await ui.set(ui.review, pause);
  await ui.open(B);
  await ui.server.run('links("model-a", ("active_service", 2))');
  await ui.choose(A, "評估暫停影響");
  const updated = service.slice(8, -1) + "2";
  await until(() => ui.review().textContent.includes(updated));
  assert.ok(!ui.review().textContent.includes(service.slice(8)));
  values(ui.review, pause);
  await ui.click("確認限制範圍", ui.review);
  await until(() => ui.row(A)?.textContent.includes("已暫停"));
  const [post] = ui.server.posts("/reviews");
  const body = JSON.parse(post.body);
  assert.equal(body.pause_scope.new_subscriptions, "stop");
  assert.equal(body.pause_scope.existing_services, "keep_active");
  const last = ui.server.calls.filter(c => c.url.pathname.endsWith("/service-impact")).at(-1);
  assert.equal(body.service_impact_sha256, last.url.searchParams.get("expected_preview_sha256"));
  assert.equal(asked.length, 1);
});

for (const unknown of [false, true]) {
  test(`說明草稿成功清除，${unknown ? "結果未知先查原筆並保留原鍵" : "直接儲存"}`, async t => {
    const ui = await mount(t, { prepare: approved });
    const asked = prompts(ui);
    await revise(ui);
    await ui.set(ui.revision, copy);
    await ui.open(B);
    await revise(ui);
    values(ui.revision, copy);
    if (unknown) ui.server.after = call => {
      if (call.url.pathname.endsWith("/description-revisions")) throw new TypeError("lost response");
    };
    await ui.click("存成新版草稿", ui.revision);
    if (unknown) {
      await until(() => ui.state("unknown"));
      await ui.reload();
      assert.ok(ui.state("unknown"));
      assert.equal(ui.server.posts("/description-revisions").length, 1);
      ui.server.after = undefined;
      await ui.click("查詢原筆");
      await until(() => ui.screen().includes("請求可能仍在處理"));
      const beforeReplay = ui.rows()[0];
      await ui.click("以原鍵重送");
      await until(() => !beforeReplay.isConnected && !ui.state("unknown") && ui.rows().length === 3);
      const [before, after] = ui.server.posts("/description-revisions");
      assert.equal(before.headers["idempotency-key"], after.headers["idempotency-key"]);
      assert.equal(before.body, after.body);
    } else await until(() => ui.rows().length === 3 && ui.details());
    assert.equal(asked.length, 1);
    const original = ui.rows().find(row => row.textContent.includes(A) && row.textContent.includes("已核准"));
    await ui.click("核對詳情", () => original);
    await ui.click("建立說明新版", ui.details);
    await until(ui.revision);
    assert.equal(read(ui.revision, "version"), "");
    assert.doesNotMatch(ui.revision().textContent, /比較草稿/);
  });
}

test("只保留核定理由與依據，不預填生效時間、處理方案或直接核定", async t => {
  const ui = await mount(t, { as: "compliance", prepare: approved + `
record = ${higher}
for who, action in [(cases.PRODUCT, "product_verified"), (cases.RESEARCH, "research_verified")]:
    record = h.review(record["id"], record["version"], who, action).json()
links("model-a", ("active_service", 1), ("pending_signature", 2))` });
  const asked = prompts(ui);
  await ui.choose(A, "核定此版本", 2);
  const safe = { note: "核定前須再確認", contract_basis_ref: "synthetic://contract", notification_plan_ref: "synthetic://notice" };
  await ui.set(ui.review, { ...safe, effective_at: "2099-01-01T08:00", plan_existing: "manual_review", plan_applications: "hold" });
  await ui.open(B);
  await ui.choose(A, "核定此版本", 2);
  await until(() => ui.review()?.querySelector("[name=plan_existing]"));
  values(ui.review, { ...safe, plan_existing: "", plan_applications: "", effective_at: "" });
  await ui.click("確認核定此版本", ui.review);
  assert.ok(ui.state("invalid"));
  assert.equal(asked.length, 1);
  assert.equal(ui.server.posts().length, 0);
});

test("同動作連點與取消也遵循保留／捨棄，不帶入已捨棄內容", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: approved });
  const kept = prompts(ui);
  await ui.choose(A, "退回修正");
  await ui.set(ui.review, { note: "補正甲" });
  await ui.choose(A, "退回修正");
  assert.equal(kept.length, 1);
  assert.equal(read(ui.review, "note"), "補正甲");
  const discarded = prompts(ui, false);
  await ui.click("取消", ui.review);
  await ui.choose(A, "退回修正");
  assert.equal(discarded.length, 1);
  assert.equal(read(ui.review, "note"), "");
  assert.equal(ui.server.posts().length, 0);
});

test("手動重查恢復條件保留證據，逐件決定、範圍及確認畫面不得重用", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: ready });
  await conditions(ui);
  await ui.set(ui.resume, { ...resume, existing_services: "resume_verified", [service]: "resume" });
  await ui.click("重新查詢恢復條件", ui.resume);
  await until(() => ui.resume()?.querySelector("[name=existing_services]"));
  values(ui.resume, { ...resume, existing_services: "" });
  await ui.set(ui.resume, { existing_services: "resume_verified" });
  assert.equal(read(ui.resume, service), "");
  await ui.click("核對恢復內容", ui.resume);
  assert.ok(!ui.button("確認恢復訂閱"));
  assert.equal(ui.server.posts().length, 0);
});

test("晚到的草稿重讀不會取代另一筆表單，也不消耗原草稿", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: approved });
  prompts(ui);
  await ui.choose(A, "退回修正");
  await ui.set(ui.review, { note: "只屬於甲" });
  await ui.open(B);
  const gate = Promise.withResolvers();
  let started = false;
  ui.server.after = async call => {
    if (/\/portfolios\/[^/]+$/.test(call.url.pathname)) {
      started = true;
      await gate.promise;
    }
  };
  await ui.click("退回修正", () => ui.row(A));
  await until(() => started);
  await ui.choose(B, "退回修正");
  assert.equal(read(ui.review, "note"), "");
  await ui.set(ui.review, { note: "乙的內容" });
  gate.resolve();
  await new Promise(resolve => ui.window.requestAnimationFrame(resolve));
  assert.equal(read(ui.review, "note"), "乙的內容");
  await ui.choose(A, "退回修正");
  assert.equal(read(ui.review, "note"), "只屬於甲");
  assert.equal(ui.server.posts().length, 0);
});

function unloadBlocked(ui) {
  const event = new ui.window.Event("beforeunload", { cancelable: true });
  ui.window.dispatchEvent(event);
  return event.defaultPrevented;
}

async function keepResume(ui) {
  const asked = prompts(ui);
  await conditions(ui);
  await ui.set(ui.resume, resume);
  await ui.open(B);
  assert.equal(asked.length, 1);
}

test("#765 延遲的恢復條件查詢尚未允許編輯，切列不攔截也不消耗草稿", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: ready });
  await keepResume(ui);
  const asked = prompts(ui, false);
  const gate = Promise.withResolvers();
  const started = Promise.withResolvers();
  ui.server.after = async call => {
    if (call.url.pathname.endsWith("/resume-readiness")) {
      started.resolve();
      await gate.promise;
    }
  };
  await ui.click("查看恢復條件", () => ui.row(A));
  await started.promise;
  assert.match(ui.resume().textContent, /查詢恢復條件中/);
  assert.equal(unloadBlocked(ui), false);
  await ui.open(B);
  assert.equal(asked.length, 0);
  ui.server.after = undefined;
  gate.resolve();
  await conditions(ui);
  values(ui.resume, resume);
});

const blockedReadings = [
  ["revoked_scope_403", 'actors["supervisor"] = cases.SUPERVISOR_NO_SCOPE', "權限不足",
    'actors["supervisor"] = cases.SUPERVISOR'],
  // Ingest v2 on a fork of the copy-on-write fixture. Reconnect the original
  // fixture afterwards to test the same v1 draft without rewriting any history.
  ["unmet_new_source", 'from copy import copy\nh.service.repository = copy(h.repository)\nsource("model-a", 2)',
    "須先處理來源快照 v2", "h.service.repository = h.repository"],
  ["links_unavailable", "h.links.read = lambda _: None", "尚未滿足恢復條件", "del h.links.read"],
];
for (const [scenario, block, message, restore] of blockedReadings) {
  test(`#765 ${scenario} 唯讀恢復條件不攔離開，關閉和切列都保留原草稿`, async t => {
    const ui = await mount(t, { as: "supervisor", prepare: ready });
    await keepResume(ui);
    await ui.server.run(block);
    const before = ui.server.calls.length;
    const exits = [];
    for (const close of [true, false]) {
      const asked = prompts(ui, close);
      await ui.click("查看恢復條件", () => ui.row(A));
      await until(() => ui.resume()?.textContent.includes(message));
      assert.ok(!ui.resume().querySelector("form") && !ui.screen().includes(resume.note));
      const blocked = unloadBlocked(ui);
      if (close) await ui.click("關閉", ui.resume);
      else await ui.open(B);
      await until(() => !ui.resume());
      exits.push({ blocked, prompts: asked.length });
    }
    const reads = ui.server.calls.slice(before).map(call => call.url.pathname.split("/").at(-1));
    await ui.server.run(restore);
    await conditions(ui);
    assert.deepEqual({ exits, reads, note: read(ui.resume, "note") }, {
      exits: [{ blocked: false, prompts: 0 }, { blocked: false, prompts: 0 }],
      reads: ["resume-readiness", "resume-readiness"], note: resume.note,
    });
    values(ui.resume, { ...resume, existing_services: "" });
    assert.ok(unloadBlocked(ui));
    assert.equal(ui.server.posts().length, 0);
  });
}

test("#765 拒收提示和重開未完成原因都不攔離開，重查才還原已保留的佐證", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: ready });
  await keepResume(ui);
  const asked = prompts(ui, false);
  await conditions(ui);
  values(ui.resume, resume);
  await ui.set(ui.resume, { existing_services: "resume_verified", [service]: "resume" });
  await ui.click("核對恢復內容", ui.resume);
  await ui.server.run("h.links.read = lambda _: None");
  await ui.click("確認恢復訂閱", ui.resume);
  for (const close of [true, false]) {
    await until(() => ui.resume()?.textContent.includes("這筆請求未完成恢復"));
    assert.ok(!ui.resume().querySelector("form"));
    assert.equal(unloadBlocked(ui), false);
    if (close) await ui.click("關閉", ui.resume);
    else await ui.open(B);
    assert.equal(asked.length, 0);
    await ui.click("查看未完成原因", () => ui.row(A));
  }
  await ui.server.run("del h.links.read");
  await ui.click("重新查詢恢復條件", ui.resume);
  await until(() => ui.resume()?.querySelector("form"));
  values(ui.resume, { ...resume, existing_services: "" });
  await ui.set(ui.resume, { existing_services: "resume_verified" });
  assert.equal(read(ui.resume, service), "");
  assert.equal(ui.server.posts("/resumes").length, 1);
});

test("#765 編輯中重查被拒，隱藏期間不攔離開，恢復後保留本次佐證並重選決定", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: ready });
  await keepResume(ui);
  const asked = prompts(ui, false);
  await conditions(ui);
  await ui.set(ui.resume, { note: "本次更正", existing_services: "resume_verified", [service]: "resume" });
  await ui.server.run('actors["supervisor"] = cases.SUPERVISOR_NO_SCOPE');
  await ui.click("重新查詢恢復條件", ui.resume);
  await until(() => ui.resume()?.textContent.includes("權限不足"));
  assert.ok(!ui.resume().querySelector("form"));
  assert.equal(unloadBlocked(ui), false);
  await ui.server.run('actors["supervisor"] = cases.SUPERVISOR');
  await ui.click("重新查詢恢復條件", ui.resume);
  await until(() => ui.resume()?.querySelector("form"));
  values(ui.resume, { ...resume, note: "本次更正", existing_services: "" });
  assert.equal(asked.length, 0);
  assert.ok(unloadBlocked(ui));
  assert.equal(ui.server.posts().length, 0);
});

test("#765 切列後才收到恢復成功回執，下次暫停不列出已送出的草稿", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: ready });
  await keepResume(ui);
  const asked = prompts(ui);
  await conditions(ui);
  values(ui.resume, resume);
  await ui.set(ui.resume, { existing_services: "resume_verified", [service]: "resume" });
  await ui.click("核對恢復內容", ui.resume);
  const gate = Promise.withResolvers();
  ui.server.after = async call => {
    if (call.url.pathname.endsWith("/resumes")) await gate.promise;
  };
  await ui.click("確認恢復訂閱", ui.resume);
  await until(() => ui.button("查看恢復進度"));
  assert.equal(unloadBlocked(ui), false);
  await ui.open(B);
  assert.equal(asked.length, 0);
  gate.resolve();
  await until(() => ui.button("查看恢復收據"));
  assert.ok(ui.details().textContent.includes(B));
  assert.equal(ui.server.posts("/resumes").length, 1);
  await ui.server.run(`
record = h.accept(next(r for r in h.list_staff().json()["items"] if r["portfolio_ref"] == "model-a"))
links("model-a")
paused = h.review(record["id"], record["version"], cases.SUPERVISOR, "pause",
                  extra={"pause_scope": {"new_subscriptions": "pause", "existing_services": "keep_active"}}).json()
assert h.confirm_resume_risk(paused).status_code == 200`);
  await ui.reload();
  await conditions(ui);
  assert.equal(read(ui.resume, "note"), "");
  assert.doesNotMatch(ui.resume().textContent, /比較草稿/);
});
