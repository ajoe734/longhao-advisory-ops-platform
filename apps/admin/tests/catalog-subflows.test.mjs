// UC-02-A, UC-02-B and UC-02-C walked through S02.1 and S02.2 against the real service.
import assert from "node:assert/strict";
import test from "node:test";
import { mount, until } from "./catalog-host.mjs";

const id = number => "00000000-0000-0000-0000-" + number.toString(16).padStart(12, "0");
const text = element => element?.textContent ?? "";

/** Confirms one S02.2 decision and waits until the list was read again. */
async function decide(ui, model, action, values = {}, version) {
  await ui.choose(model, action, version);
  await ui.set(ui.review, values);
  await confirmed(ui, action === "評估暫停影響" ? "確認限制範圍" : "確認" + action);
}

async function confirmed(ui, label) {
  const sent = ui.server.posts("/reviews").length;
  const reads = () => ui.server.calls.filter(call => call.url.pathname.endsWith("/portfolios")).length;
  const before = reads();
  await ui.click(label, ui.review);
  await until(() => ui.server.posts("/reviews").length === sent + 1 && reads() > before && ui.rows().length);
}

const body = call => JSON.parse(call.body);

/** Read the model and snapshot shown in S02.1, independent of the internal published version. */
async function showView(ui, view) {
  const select = ui.document.querySelector('[aria-label="型錄篩選"] select');
  select.value = view;
  select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
  await new Promise(resolve => ui.window.requestAnimationFrame(resolve));
  assert.equal(select.value, view);
  return ui.rows().map(row => {
    const model = row.cells[0].querySelector("small").textContent.split(" · ").at(-1);
    const snapshot = row.cells[4].textContent.split("／")[0];
    return [model, Number(snapshot.slice(1))];
  }).sort();
}

test("UC-02-A-N01 a new model goes from source check to approval, and is visible only after the sync receipt", async t => {
  const ui = await mount(t, { prepare: 'source("model-a")' });
  await ui.open("model-a");
  for (const field of ["Portfolio／Agent／Pool ID", "資金持有法人", "策略與投資範圍", "風險指標／資料時點",
    "績效性質／期間／費用口徑", "資料與展示權利", "目前新訂閱／既有交付狀態"]) {
    assert.ok([...ui.details().querySelectorAll("dt")].some(dt => dt.textContent.startsWith(field)), field);
  }
  assert.match(text(ui.details()), /另一投資公司的資金，不是本公司或會員資產/);
  assert.match(text(ui.state("pending-review")), /待審.*產品營運.*必要資料齊備/);

  // Steps 1 and 2: the source is complete, so the revision can be frozen and handed over.
  await ui.click("送出上架審查", ui.details);
  await until(ui.review);
  await confirmed(ui, "確認送出上架審查");
  await until(ui.review);
  assert.match(text(ui.state("denied")), /只顯示審查摘要.*研究主管/);
  assert.ok(!ui.button("確認研究核對完成"));

  // Steps 3 and 4 belong to other people.
  await ui.as("research");
  await decide(ui, "model-a", "研究核對完成");
  await ui.as("compliance");
  await ui.choose("model-a", "核定此版本");
  assert.match(text(ui.review()), /新模型，沒有前一核准版可比對/);
  assert.match(text(ui.review()), /每次對客建議仍須分析師確認/);
  await confirmed(ui, "確認核定此版本");
  assert.deepEqual(ui.server.posts("/reviews").map(call => [call.headers.authorization, body(call).action]), [
    ["product", "product_verified"], ["research", "research_verified"], ["compliance", "compliance_approved"],
  ]);

  // Step 5: approval is stored, but nothing proves that customers can see it.
  await ui.open("model-a");
  assert.match(text(ui.state("sync-unknown")), /核定已保存，外部是否更新待查/);
  assert.match(text(ui.details()), /待同步；尚無會員可見的證明/);
  assert.deepEqual(await ui.server.run("result = public()"), []);
  await ui.click("查原目錄同步", ui.details);
  await until(() => /結果未知，對外目錄尚無回執/.test(text(ui.state("sync-unknown"))));
  await ui.server.run('h.sync.result = "accepted"');
  await ui.click("查原目錄同步", ui.details);
  await until(() => /對外目錄已接收；會員可見/.test(text(ui.details())));
  assert.ok(!ui.state("sync-unknown"));
  assert.deepEqual(await ui.server.run("result = public()"), [["model-a", 1, "description-v1"]]);
  assert.equal(ui.server.posts("/reviews").length, 3, "a lookup never approves again");
});

test("S02.2 host reports the single loaded module in the synthetic catalogue", async t => {
  const ui = await mount(t, { prepare: 'source()' });
  assert.equal(text(ui.document.querySelector(".status.loaded")), "1/14 已載入・本機降級模式");
});

test("S02.2 denied summary stays read-only after submission and on reopening", async t => {
  const ui = await mount(t, { prepare: "source()" });
  await decide(ui, "model-a", "送出上架審查");
  for (const entry of ["submitted", "reopened"]) {
    if (entry === "reopened") await ui.click("查看上架審查", ui.details);
    await until(ui.review);
    assert.match(text(ui.review()), /權限不足，只顯示審查摘要.*研究主管/);
    assert.match(text(ui.review()), /變更前後描述及揭露差異/);
    assert.deepEqual([...ui.review().querySelectorAll("button")].map(text), ["取消"], entry);
    assert.equal(ui.review().querySelectorAll("form,input,select,textarea").length, 0);
    await ui.click("取消", ui.review);
  }
  assert.deepEqual(ui.server.posts("/reviews").map(call => body(call).action), ["product_verified"]);
  // The summary is read-only. The first listing still has a separate, authorized workflow pause.
  await ui.click("評估暫停影響", ui.details);
  await until(ui.review);
  assert.match(text(ui.review()), /首次核定前.*暫停.*審查/);
  assert.doesNotMatch(text(ui.review()), /限制在伺服器接受時立即生效/);
});

test("S02.2 sync unknown looks up the same saved decision without another review", async t => {
  const ui = await mount(t, { prepare: "approved()" });
  await ui.open("model-a");
  await ui.click("查原目錄同步", ui.details);
  await until(() => text(ui.details()).includes("結果未知"));
  await ui.click("查看上架審查", ui.details);
  await until(ui.review);
  assert.match(text(ui.review()), /同步未知.*核定已保存.*結果未知，對外目錄尚無回執/);
  await ui.click("查原目錄同步", ui.review);
  await until(() => !ui.button("查原目錄同步", ui.review())?.disabled && ui.server.posts("/sync-checks").length === 2);
  assert.deepEqual(await ui.server.run("result = public()"), []);
  await ui.server.run('h.sync.result = "accepted"');
  await ui.click("查原目錄同步", ui.review);
  await until(() => text(ui.review()).includes("對外目錄已接收；會員可見"));
  assert.doesNotMatch(text(ui.review()), /同步未知|查原目錄同步/);
  assert.deepEqual(await ui.server.run("result = public()"), [["model-a", 1, "description-v1"]]);
  const checks = ui.server.posts("/sync-checks");
  assert.equal(checks.length, 3);
  assert.equal(new Set(checks.map(c => c.url.pathname)).size, 1);
  assert.deepEqual(checks.map(c => c.headers["if-match"]), ['"4"', '"4"', '"4"']);
  assert.equal(ui.server.posts("/reviews").length, 0);
  assert.equal(await ui.server.run('result = len(payloads("portfolio.catalog_approved"))'), 1);
});

const nextFrame = ui => new Promise(resolve => ui.window.requestAnimationFrame(resolve));

// Let the real sync handler finish, but hold its response at the fetch boundary.
// Fault cases replace an unknown (non-writing) receipt with an HTTP or transport error.
async function deferSync(ui, view, result, model = "model-a") {
  await ui.open(model);
  await until(() => text(ui.details()).includes(model));
  if (view === "review") await ui.click("查看上架審查", ui.details);
  const gate = Promise.withResolvers();
  const receipt = result === "accepted" || result === "rejected" ? result : "unknown";
  await ui.server.run(`h.sync.result = ${receipt === "unknown" ? "None" : JSON.stringify(receipt)}`);
  let answer;
  ui.server.after = async (call, response) => {
    if (!call.url.pathname.endsWith("/sync-checks")) return;
    answer = await response.clone().json();
    await gate.promise;
    if (result === "offline") throw new TypeError("offline");
    if (typeof result === "number") return Response.json({ status: result, code: "sync_error" }, { status: result });
  };
  await ui.click("查原目錄同步", ui[view]);
  await until(() => answer);
  ui.server.after = undefined;
  assert.equal(answer.portfolio_ref, model);
  assert.equal(answer.sync_check.result, receipt);
  assert.ok(ui.button("查原目錄同步", ui[view]()).disabled);
  return async () => {
    gate.resolve();
    await nextFrame(ui);
  };
}

for (const view of ["details", "review"]) {
  test(`late sync from ${view} cannot reopen a closed panel or leave an error on the next visit`, async t => {
    const ui = await mount(t, { prepare: "approved()" });
    for (const result of [401, 404, 409, 412, "offline", "unknown", "rejected"]) {
      const release = await deferSync(ui, view, result);
      if (view === "review") await ui.click("取消", ui.review);
      await ui.click("關閉詳情", ui.details);
      const calls = ui.server.calls.length;
      await release();
      assert.equal(ui.server.calls.length, calls);
      assert.ok(!ui.details() && !ui.review() && ui.row("model-a"));
      assert.equal(ui.document.querySelector("[role=alert]"), null);
      await ui.open("model-a");
      assert.doesNotMatch(text(ui.details()), /最後查詢|查詢中|對外目錄拒收/);
      await ui.click("關閉詳情", ui.details);
    }
    assert.equal(ui.server.posts("/reviews").length, 0);
  });

  test(`late sync from ${view} cannot clear a newer lookup on another model or a reopened panel`, async t => {
    const ui = await mount(t, { prepare: 'approved()\napproved("model-b")' });
    const first = await deferSync(ui, view, "offline");
    const second = await deferSync(ui, view, "unknown", "model-b");
    await first();
    assert.ok(ui.button("查原目錄同步", ui[view]()).disabled);
    assert.match(text(ui[view]()), /model-b.*查詢中/s);
    await ui.click("核對詳情", () => ui.row("model-b"));
    const third = await deferSync(ui, view, "rejected", "model-b");
    await second();
    assert.ok(ui.button("查原目錄同步", ui[view]()).disabled);
    await third();
    await until(() => text(ui[view]()).includes("對外目錄拒收這筆上架決定"));
    assert.match(text(ui[view]()), /model-b/);
    assert.equal(ui.server.posts("/sync-checks").length, 3);
    assert.equal(ui.server.posts("/reviews").length, 0);
  });

  for (const result of ["accepted", "rejected", "unknown", 403]) {
    for (const action of ["退回修正", "評估暫停影響"]) {
      test(`late sync from ${view} (${result}) preserves model B ${action}`, async t => {
        const ui = await mount(t, { as: "supervisor", prepare: 'approved()\nh.accept(approved("model-b"))' });
        const releaseSync = await deferSync(ui, view, result);
        const pause = action === "評估暫停影響";
        const impact = [];
        const recheck = Promise.withResolvers();
        ui.server.after = async (call, response) => {
          if (!call.url.pathname.endsWith("/service-impact")) return;
          impact.push([response.status, (await response.clone().json()).preview_sha256]);
          if (impact.length === 2) await recheck.promise;
        };
        await ui.choose("model-b", action);
        const note = "B 待補風險揭露";
        await ui.set(ui.review, { note });
        if (pause) {
          await until(() => ui.button("重新查證服務影響", ui.review()));
          await ui.set(ui.review, { new_subscriptions: "stop", existing_services: "keep_active" });
          await ui.click("確認限制範圍", ui.review);
          await until(() => impact.length === 2);
          assert.equal(impact[0][0], 200);
          assert.match(impact[0][1], /^[a-f0-9]{64}$/);
          assert.deepEqual(impact[1], impact[0]);
        }
        const calls = ui.server.calls.length;
        await releaseSync();
        assert.equal(ui.server.calls.length, calls, "no reload or version read for A");
        assert.match(text(ui.review()), /model-b/);
        assert.equal(ui.review().querySelector("[name=note]").value, note);
        assert.equal(ui.document.querySelector("[role=alert]"), null);
        assert.equal(ui.server.posts("/reviews").length, 0);
        if (!pause) return;

        recheck.resolve();
        await until(() => text(ui.row("model-b")).includes("已暫停"));
        const posts = ui.server.posts("/reviews");
        assert.equal(posts.length, 1);
        const sent = body(posts[0]);
        assert.equal(sent.action, "pause");
        assert.equal(sent.service_impact_sha256, impact[0][1]);
        assert.deepEqual(sent.pause_scope, { new_subscriptions: "stop", existing_services: "keep_active" });
        const events = await ui.server.run('result = payloads("portfolio.catalog_paused")');
        assert.deepEqual(events.map(event => event.portfolio_ref), ["model-b"]);
        assert.deepEqual(await ui.server.run("result = public()"),
          result === "accepted" ? [["model-a", 1, "description-v1"]] : []);
      });
    }
  }
}

test("current sync still reports transport, conflict and access failures without a new approval", async t => {
  const ui = await mount(t, { prepare: "approved()" });
  const offline = await deferSync(ui, "details", "offline");
  await offline();
  await until(() => text(ui.details()).includes("對外目錄暫時無法查詢"));
  await ui.click("關閉詳情", ui.details);
  const conflict = await deferSync(ui, "review", 409);
  await conflict();
  await until(() => ui.screen().includes("sync_error"));
  await ui.server.run('h.accept(h.list_staff().json()["items"][0])');
  await ui.click("查原目錄同步", ui.review);
  await until(() => ui.state("changed"));
  assert.match(text(ui.state("changed")), /v4.*v5/);
  await ui.click("重新載入並核對新版");
  await ui.open("model-a");
  assert.match(text(ui.details()), /對外目錄已接收；會員可見/);
  await ui.server.run('approved("model-b")');
  await ui.reload();
  const denied = await deferSync(ui, "review", 403, "model-b");
  await denied();
  await until(() => ui.state("denied"));
  assert.equal(ui.rows().length, 0);
  assert.equal(ui.server.posts("/reviews").length, 0);
});

test("late sync leaves the same model's review summary, correction and description drafts alone", async t => {
  const ui = await mount(t, { prepare: "approved()" });
  const summary = await deferSync(ui, "details", "unknown");
  await ui.click("查看上架審查", ui.details);
  await summary();
  assert.doesNotMatch(text(ui.review()), /最後查詢/);
  await ui.click("核對詳情", () => ui.row("model-a"));

  const correction = await deferSync(ui, "review", "offline");
  await ui.click("選擇退回修正", ui.review);
  await ui.set(ui.review, { note: "確認使用的快照" });
  await correction();
  assert.doesNotMatch(text(ui.details()), /最後查詢/);
  assert.equal(ui.review().querySelector("[name=note]").value, "確認使用的快照");
  assert.ok(!ui.button("查原目錄同步", ui.details()));
  await ui.click("取消", ui.review);
  await ui.click("關閉詳情", ui.details);

  const revision = await deferSync(ui, "details", "accepted");
  await ui.click("建立說明新版", ui.details);
  await ui.set(ui.revision, { version: "new-copy", text: "保留未送出的內容" });
  await revision();
  assert.equal(ui.revision().querySelector("[name=version]").value, "new-copy");
  assert.equal(ui.revision().querySelector("[name=text]").value, "保留未送出的內容");
  assert.equal(ui.server.posts("/description-revisions").length, 0);
});

test("late sync preserves the resume draft and a changed version still blocks a fresh readiness check", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: `
record = approved()
paused = h.review(record["id"], record["version"], cases.SUPERVISOR, "pause",
                  extra={"pause_scope": {"new_subscriptions": "pause", "existing_services": "keep_active"}}).json()
assert h.confirm_resume_risk(paused).status_code == 200` });
  const release = await deferSync(ui, "review", 403);
  await ui.click("查看恢復條件", () => ui.row("model-a"));
  await ui.set(ui.resume, { reason_code: "checked_risk" });
  await release();
  assert.equal(ui.resume().querySelector("[name=reason_code]").value, "checked_risk");
  await ui.click("關閉", ui.resume);
  await ui.click("關閉詳情", ui.details);

  // A definite receipt already advanced the server version before its response arrived.
  const changed = await deferSync(ui, "details", "rejected");
  await ui.click("查看恢復條件", () => ui.row("model-a"));
  await until(() => text(ui.resume()).includes("請重新載入型錄"));
  await changed();
  assert.match(text(ui.resume()), /請重新載入型錄/);
  assert.ok(!ui.resume().querySelector("form"));
  assert.equal(ui.server.posts("/resumes").length, 0);
});

test("late sync after an identity switch cannot request details as the former actor", async t => {
  const ui = await mount(t, { prepare: "approved()" });
  const release = await deferSync(ui, "review", 412);
  await ui.as("research");
  await ui.choose("model-a", "退回修正");
  await ui.set(ui.review, { note: "研究補件" });
  const calls = ui.server.calls.length;
  await release();
  assert.equal(ui.server.calls.length, calls);
  assert.equal(ui.review().querySelector("[name=note]").value, "研究補件");
});

for (const failRead of [false, true]) {
  test(`late sync 412 cannot replace a new draft when the detail read ${failRead ? "fails" : "succeeds"}`, async t => {
    const ui = await mount(t, { prepare: 'approved()\napproved("model-b")' });
    await ui.open("model-a");
    await ui.server.run('h.accept(next(r for r in h.list_staff().json()["items"] if r["portfolio_ref"] == "model-a"))');
    const gate = Promise.withResolvers();
    let status, latest;
    ui.server.after = async (call, response) => {
      if (call.url.pathname.endsWith("/sync-checks")) status = response.status;
      if (call.method === "GET") {
        latest = await response.clone().json();
        await gate.promise;
        if (failRead) throw new TypeError("offline");
      }
    };
    await ui.click("查原目錄同步", ui.details);
    await until(() => latest);
    assert.equal(status, 412);
    assert.deepEqual([latest.portfolio_ref, latest.version], ["model-a", 5]);
    await ui.choose("model-b", "退回修正");
    await ui.set(ui.review, { note: "保留乙案" });
    gate.resolve();
    await nextFrame(ui);
    assert.equal(ui.review()?.querySelector("[name=note]")?.value, "保留乙案");
    assert.equal(ui.server.posts("/reviews").length, 0);
  });
}

for (const stage of ["draft", "pending", "synced"]) {
  test(`S02.2 wrong revision cannot start a model pause from any entry (${stage})`, async t => {
    const update = stage === "draft" ? 'source("model-a", 2, risk_level="high")'
      : 'approved("model-a", 2, display_name="更名")';
    const ui = await mount(t, { prepare: `h.accept(approved())
${stage === "synced" ? `h.accept(${update})` : update}` });
    const [target, wrong] = stage === "draft" ? [1, 2] : [2, 1];
    assert.ok(!ui.button("評估暫停影響", ui.row("model-a", wrong)));
    await ui.open("model-a", wrong);
    assert.ok(ui.button("評估暫停影響", ui.details()).disabled);
    assert.ok(text(ui.details()).includes("最新核定版 v" + target));
    await ui.click("查看上架審查", ui.details);
    await until(ui.review);
    assert.ok(!ui.button("選擇評估暫停影響", ui.review()));
    assert.ok(text(ui.review()).includes("最新核定版 v" + target));
    await ui.click("取消", ui.review);
    await decide(ui, "model-a", "評估暫停影響", { new_subscriptions: "stop", existing_services: "keep_active" }, target);
    assert.deepEqual(await ui.server.run("result = public()"), []);
    const [event] = await ui.server.run('result = payloads("portfolio.catalog_paused")');
    assert.equal(event.snapshot_version, target);
    assert.equal(ui.server.posts("/reviews").length, 1);
  });
}

test("S02.2 stale emergency pause reloads the new approval without retrying the command", async t => {
  const ui = await mount(t, { prepare: "h.accept(approved())" });
  // Another reviewer approves v2 after the list loads. The v1 ETag has not changed.
  await ui.server.run('approved("model-a", 2, display_name="更名")');
  await ui.choose("model-a", "評估暫停影響", 1);
  await until(() => text(ui.review()).includes("來源或服務影響已變更"));
  await ui.set(ui.review, { new_subscriptions: "stop", existing_services: "keep_active", emergency: "yes" });
  await ui.click("確認限制範圍", ui.review);
  await until(() => ui.screen().includes("本次限制未生效") && text(ui.details()).includes("最新核定版 v2"));
  assert.ok(ui.button("評估暫停影響", ui.details()).disabled);
  assert.ok(ui.button("評估暫停影響", ui.row("model-a", 2)));
  assert.deepEqual(ui.server.posts("/reviews").map(call => body(call).action), ["pause"]);
  assert.deepEqual(await ui.server.run('result = payloads("portfolio.catalog_paused")'), []);
  assert.deepEqual(await ui.server.run("result = public()"), [["model-a", 1, "description-v1"]]);
});

test("UC-02-A-E01 a return without its fee basis or trade evidence cannot be submitted or claimed", async t => {
  const ui = await mount(t, { prepare: 'source("model-a", evidence=False)' });
  await ui.open("model-a");
  assert.match(text(ui.state("source-unverified")), /來源未驗證.*展示權利依據、績效費用口徑、績效交易證據.*禁止送審/);
  assert.match(text(ui.details()), /未驗證，禁止以實績宣稱/);
  assert.match(text(ui.details()), /未提供依據，不推定已授權/);
  assert.match(text(ui.details()), /展示權利依據缺漏.*績效費用口徑缺漏.*績效交易證據缺漏/);
  assert.match(text(ui.row("model-a")), /來源／績效隔離/);
  assert.ok(ui.button("送出上架審查", ui.details()).disabled && !ui.button("送出上架審查", ui.row("model-a")));

  // The source sends the evidence as a new revision. The incomplete one stays as it was received.
  await ui.server.run('source("model-a", 2)');
  await ui.reload();
  await ui.open("model-a", 1);
  assert.ok(ui.state("source-unverified") && ui.button("送出上架審查", ui.details()).disabled);
  await ui.open("model-a", 2);
  assert.ok(!ui.state("source-unverified") && !ui.button("送出上架審查", ui.details()).disabled);
  assert.equal(ui.server.posts().length, 0);
});

test("performance unavailable: the last reliable time is shown and never a zero return", async t => {
  const ui = await mount(t, { prepare: 'approved("model-a")\nsource("model-a", 2, risk_level="high", perf_as_of="2026-12-19T08:30:00Z")' });
  ui.server.after = async (call, response) => {
    if (!call.url.pathname.endsWith("/portfolios")) return;
    const page = await response.json();
    page.items.find(row => row.snapshot_version === 2).performance_return_bps = null;
    return Response.json(page);
  };
  await ui.reload();
  await ui.open("model-a", 2);
  const reliable = new Date("2026-12-19T08:00:00Z").toLocaleString("zh-TW", { timeZone: "Asia/Taipei" });
  assert.match(text(ui.state("performance-unavailable")), /來源資料載入失敗.*不以零報酬或零持倉代替/);
  assert.ok(text(ui.state("performance-unavailable")).includes(`最後可靠時點 ${reliable}`));
  assert.doesNotMatch(text(ui.details()), /來源報酬0%/);
  assert.ok(ui.button("送出上架審查", ui.details()).disabled);
});

test("approvable: only the person whose turn it is may decide from the review summary", async t => {
  const ui = await mount(t, { prepare: 'source("model-a")' });
  await ui.open("model-a");
  await ui.click("查看上架審查", ui.details);
  await until(ui.review);
  assert.match(text(ui.state("approvable")), /可審查.*核對差異與影響後決定/);
  assert.ok(ui.button("選擇送出上架審查", ui.review()) && ui.button("選擇退回修正", ui.review()));
  await ui.as("compliance");
  await ui.open("model-a");
  await ui.click("查看上架審查", ui.details);
  await until(ui.review);
  assert.ok(!ui.state("approvable") && !ui.button("選擇核定此版本", ui.review()));
  assert.match(text(ui.state("denied")), /只顯示審查摘要.*產品營運/);
  assert.equal(ui.server.posts().length, 0);
});

test("UC-02-A-E02 a returned description is corrected as a new version without rebuilding the pool", async t => {
  const ui = await mount(t, { prepare: 'source("model-a")' });
  await decide(ui, "model-a", "送出上架審查");
  await ui.as("research");
  await ui.choose("model-a", "退回修正");
  await ui.click("確認退回修正", ui.review);
  assert.match(text(ui.state("invalid")), /請填寫具體退修項目/);
  assert.equal(ui.server.posts("/reviews").length, 1);
  await ui.set(ui.review, { note: "第二段「穩健」沒有來源依據" });
  await confirmed(ui, "確認退回修正");

  await ui.as("product");
  await ui.open("model-a");
  assert.match(text(ui.state("returned")), /第二段「穩健」沒有來源依據.*產品營運.*建立說明新版/);
  await ui.click("建立說明新版", ui.details);
  await until(ui.revision);
  await ui.click("存成新版草稿", ui.revision);
  assert.match(text(ui.state("invalid")), /請填寫新的說明版本/);
  await ui.set(ui.revision, { version: "description-v1b", text: "修正後說明。會員自行決定是否採納。" });
  await ui.click("存成新版草稿", ui.revision);
  await until(() => ui.rows().length === 2 && ui.details());

  // It opens the new draft, on the same source snapshot and pool.
  assert.match(text(ui.state("pending-review")), /v1・說明第 2 版/);
  assert.match(text(ui.details()), /pantheon-pool-model-a/);
  assert.match(text(ui.details()), /修正後說明/);
  const rows = await ui.server.run('result = [[r["listing_state"], r["source_refs"], r["client_description"]] for r in h.list_staff().json()["items"]]');
  assert.deepEqual(rows.map(([state]) => state), ["pending_product", "changes_requested"]);
  assert.deepEqual(rows[0][1], rows[1][1]);
  assert.notEqual(rows[0][2], rows[1][2]);
});

const affected = `approved("model-a")
approved("model-b", display_name="保守模型")
links("model-a", ("active_service", 1), ("pending_signature", 2), ("pending_delivery", 3), ("contract_terminated", 4))
links("model-b", ("active_service", 5))
`;
const riskier = 'source("model-a", 2, risk_level="high", risk_disclosure_version="risk-disclosure-v2")';
const plan = { plan_existing: "manual_review", plan_applications: "reassess",
  contract_basis_ref: "synthetic://contract/1", notification_plan_ref: "synthetic://notice/1" };

test("UC-02-B-N01 a material change is approved with a plan and names only the affected customers", async t => {
  const ui = await mount(t, { prepare: affected + riskier });
  await decide(ui, "model-a", "送出上架審查", {}, 2);
  await ui.as("research");
  await ui.choose("model-a", "研究核對完成", 2);
  assert.match(text(ui.review()), /系統比對為重大變更，變更欄位：風險等級、風險揭露版本/);
  assert.match(text(ui.review()), /風險等級（已變更）中高/);
  const classes = [...ui.review().querySelector('[name="change_classification"]').options].map(option => option.value);
  assert.deepEqual(classes, ["", "material_change"], "a recorded risk change cannot be called a text correction");
  await confirmed(ui, "確認研究核對完成");

  await ui.as("compliance");
  await ui.choose("model-a", "核定此版本", 2);
  await until(() => /待交付建議 1 件/.test(text(ui.review())));
  for (const number of [1, 2, 3, 4]) assert.ok(text(ui.review()).includes(id(number)));
  assert.ok(!text(ui.review()).includes(id(5)), "another model's customer is not affected");
  assert.match(text(ui.review()), /系統不會把客戶移到其他模型/);
  await ui.click("確認核定此版本", ui.review);
  assert.match(text(ui.state("invalid")), /有 4 個欄位需要修正/);
  await ui.set(ui.review, plan);
  await confirmed(ui, "確認核定此版本");

  const [handoff, ...others] = await ui.server.run('result = payloads("portfolio.catalog_reassessment_required")');
  assert.equal(others.length, 0);
  assert.deepEqual([handoff.affected_service_refs, handoff.affected_application_refs], [[id(1)], [id(2)]]);
  assert.deepEqual([handoff.previous_risk_level, handoff.risk_level], ["moderate", "high"]);
  await until(() => ui.row("model-a", 1));
  assert.match(text(ui.row("model-a", 1)), /已核准・非現行上架/);
});

test("UC-02-B-E01 a name or text correction updates the version without reassessing anyone", async t => {
  const ui = await mount(t, { prepare: affected });
  await ui.open("model-a");
  await ui.click("建立說明新版", ui.details);
  await until(ui.revision);
  await ui.set(ui.revision, { version: "description-v1b", text: "只修正錯字。會員自行決定是否採納。" });
  await ui.click("存成新版草稿", ui.revision);
  await until(() => ui.rows().length === 3 && ui.details());
  assert.match(text(ui.details()), /變更分類系統計算說明修正/);
  assert.match(text(ui.row("model-b")), /已核准上架/);

  const draft = () => ui.rows().find(row => /待/.test(row.cells[3].textContent));
  for (const [who, action] of [["product", "送出上架審查"], ["research", "研究核對完成"], ["compliance", "核定此版本"]]) {
    await ui.as(who);
    await until(() => ui.rows().length === 3 && draft());
    ui.button(action, draft()).click();
    await until(ui.review);
    await confirmed(ui, "確認" + action);
  }
  assert.equal(body(ui.server.posts("/reviews").at(-1)).treatment_plan, undefined);
  assert.ok(!(await ui.server.run("result = events()")).includes("portfolio.catalog_reassessment_required"));
});

test("UC-02-B-E02 an undecided plan keeps the change out, and new recommendations can be paused meanwhile", async t => {
  const ui = await mount(t, { prepare: affected + riskier });
  await decide(ui, "model-a", "送出上架審查", {}, 2);
  await ui.as("research");
  await decide(ui, "model-a", "研究核對完成", {}, 2);
  await ui.as("supervisor");
  await decide(ui, "model-a", "評估暫停影響", { new_subscriptions: "pause", existing_services: "manual_review" }, 1);
  await ui.open("model-a", 1);
  assert.match(text(ui.state("new-subscriptions-limited")), /暫停新訂閱.*待人工評估.*沒有終止全部契約/);

  await recheckAfterPause(ui, 2);
  // Approving the new version ends that pause, so it also has to say which services reopen.
  await ui.as("compliance");
  await ui.choose("model-a", "核定此版本", 2);
  await until(() => /此模型目前限制中/.test(text(ui.review())) && ui.review().querySelector('[name="resume_existing"]'));
  await ui.click("確認核定此版本", ui.review);
  assert.match(text(ui.state("invalid")), /既有訂閱處理/);
  await ui.set(ui.review, { ...plan, resume_existing: "resume_verified", ["service:" + id(1)]: "pending_individual_review" });
  await confirmed(ui, "確認核定此版本");
  const [resumed] = await ui.server.run('result = payloads("portfolio.catalog_resumed")');
  assert.deepEqual([resumed.resumed_service_refs, resumed.replay_stale_signals], [[], false]);
  assert.deepEqual(resumed.non_resumable_services.map(row => [row.service_ref, row.reason]),
    [[id(1), "pending_individual_review"], [id(4), "contract_terminated"]]);
  const history = await ui.server.run('result = [r["listing_state"] for r in h.list_staff().json()["items"] if r["portfolio_ref"] == "model-a"]');
  assert.deepEqual(history, ["approved", "paused"], "the earlier version stays on record");
});

test("UC-02-C-N01 a pause limits new sales and existing services separately, for one model only", async t => {
  const ui = await mount(t, { prepare: affected + `
for record in h.list_staff().json()["items"]:
    h.accept(record)` });
  assert.deepEqual(await showView(ui, "open"), [["model-a", 1], ["model-b", 1]]);
  await showView(ui, "all");
  await ui.open("model-a");
  await ui.click("評估暫停影響", ui.details);
  await until(() => /待交付建議 1 件/.test(text(ui.review())));
  assert.match(text(ui.review()), /既有服務 1 件.*待簽申辦 1 件.*待交付建議 1 件/);
  assert.match(text(ui.review()), new RegExp(id(4) + "（v1・契約已終止，不可恢復）"));
  await ui.set(ui.review, { new_subscriptions: "stop", existing_services: "stop_new_advice" });
  await ui.click("確認限制範圍", ui.review);
  assert.match(text(ui.state("invalid")), /契約依據/);
  await ui.set(ui.review, { existing_services: "keep_active", follow_up_owner: "合成產品主管" });
  await confirmed(ui, "確認限制範圍");
  const sent = body(ui.server.posts("/reviews")[0]);
  assert.deepEqual(sent.pause_scope, { new_subscriptions: "stop", existing_services: "keep_active", follow_up_owner: "合成產品主管" });
  assert.match(sent.service_impact_sha256, /^[a-f0-9]{64}$/);
  assert.match(text(ui.row("model-a")), /已暫停/);
  assert.match(text(ui.row("model-b")), /已核准上架/);
  await ui.open("model-a");
  assert.match(text(ui.details()), /新訂閱：停止；既有服務：依核定範圍續行；後續責任人 合成產品主管/);

  // The list views separate a stopped model that still serves customers from an open one.
  assert.deepEqual(await showView(ui, "existing"), [["model-a", 1]]);
  assert.deepEqual(await ui.server.run("result = public()"), [["model-b", 1, "description-v1"]]);
  assert.deepEqual(await showView(ui, "open"), [["model-b", 1]]);
  assert.deepEqual(await showView(ui, "pending"), []);
  await ui.click("清除篩選");
  assert.equal(ui.rows().length, 2);
});

test("S02.1 views follow the member catalogue and the current pause without losing history", async t => {
  const ui = await mount(t, { prepare: `
for model in ("model-a", "model-b"):
    record = h.accept(approved(model))
    pause = h.review(record["id"], record["version"], cases.SUPERVISOR, "pause",
                     extra={"pause_scope": {"new_subscriptions": "pause", "existing_services": "keep_active"}})
    assert pause.status_code == 200, pause.text
h.accept(approved("model-a", 2, display_name="復售"))
rejected = approved("model-c")
h.sync.result = "rejected"
assert h.check_sync(rejected).json()["sync_check"]["result"] == "rejected"
h.accept(approved("model-d"))
approved("model-d", 2, display_name="更名")
approved("model-e")
h.sync.result = None` });
  await ui.open("model-e");
  await ui.click("查原目錄同步", ui.details);
  await until(() => text(ui.state("sync-unknown")).includes("結果未知，對外目錄尚無回執"));

  const members = await ui.server.run("result = sorted(public())");
  assert.deepEqual(members, [["model-a", 2, "description-v2"], ["model-d", 1, "description-v1"]]);
  assert.deepEqual({
    open: await showView(ui, "open"),
    paused: await showView(ui, "paused"),
    existing: await showView(ui, "existing"),
  }, {
    open: members.map(([model, version]) => [model, version]),
    paused: [["model-b", 1]],
    existing: [["model-b", 1]],
  });
  assert.deepEqual(await showView(ui, "all"), [
    ["model-a", 1], ["model-a", 2], ["model-b", 1], ["model-c", 1], ["model-d", 1], ["model-d", 2], ["model-e", 1],
  ]);
  assert.match(text(ui.row("model-a", 1)), /已暫停/);

  // Both A revisions now have a pause, but only the second decision is in force.
  await decide(ui, "model-a", "評估暫停影響", { new_subscriptions: "pause", existing_services: "manual_review" }, 2);
  assert.deepEqual(await showView(ui, "paused"), [["model-a", 2], ["model-b", 1]]);
  assert.deepEqual(await showView(ui, "existing"), [["model-b", 1]]);
  assert.deepEqual(await showView(ui, "open"), [["model-d", 1]]);
});

test("S02.1 views retain a pause before the first approval without implying existing services", async t => {
  const ui = await mount(t, { prepare: `
record = source()
paused = h.review(record["id"], record["version"], cases.SUPERVISOR, "pause")
assert paused.status_code == 200 and "service_restriction" not in paused.json(), paused.text` });
  assert.deepEqual(await showView(ui, "paused"), [["model-a", 1]]);
  assert.deepEqual(await showView(ui, "existing"), []);
  assert.deepEqual(await showView(ui, "open"), []);
});

test("UC-02-C-E01 a recovered source stays restricted until research confirms and compliance sets the scope", async t => {
  const ui = await mount(t, { as: "supervisor", prepare: affected });
  await decide(ui, "model-a", "評估暫停影響", { new_subscriptions: "pause", existing_services: "manual_review" });
  await ui.click("查看恢復條件", () => ui.row("model-a"));
  await until(() => /尚未滿足恢復條件，暫停限制仍在/.test(text(ui.resume())));
  assert.ok(!ui.button("記錄風險確認"), "only research may clear the risk");

  await ui.as("research");
  await ui.click("查看恢復條件", () => ui.row("model-a"));
  await until(() => ui.button("記錄風險確認"));
  await ui.click("記錄風險確認", ui.resume);
  assert.match(text(ui.state("invalid")), /已核對的風險/);
  await ui.set(ui.resume, { note: "風險等級、資料時點與展示權利已核對" });
  await ui.click("記錄風險確認", ui.resume);
  await until(() => ui.server.posts("/resume-risk-confirmations").length === 1 && ui.details());
  assert.match(text(ui.row("model-a")), /已暫停/, "a confirmation is not a release");

  await ui.as("supervisor");
  await ui.click("查看恢復條件", () => ui.row("model-a"));
  await until(() => ui.resume()?.querySelector("form"));
  await ui.set(ui.resume, { existing_services: "resume_verified", ["service:" + id(1)]: "resume",
    reason_code: "synthetic_resume", evidence_ref: "synthetic://resume", source_recovery_evidence_ref: "synthetic://recovery",
    source_freshness_valid_until: "2099-01-01T08:00", data_freshness: "synthetic://freshness", display_rights: "synthetic://rights" });
  await ui.click("核對恢復內容", ui.resume);
  await ui.click("確認恢復訂閱", ui.resume);
  await until(() => /恢復完成/.test(text(ui.resume())));
  // UC-02-C-E02: the ended contract is listed as not restored, although nobody excluded it by hand.
  assert.match(text(ui.resume()), new RegExp(`既有服務 1 件 ${id(1)}・仍停止：${id(4)}（契約已終止）`));
  assert.match(text(ui.resume()), /過時訊號不補發/);
});

test("access: other roles see no catalogue data, and a missing scope never reads as no impact", async t => {
  const ui = await mount(t, { as: "outsider", prepare: affected });
  assert.match(ui.screen(), /沒有此型錄工作區權限/);
  assert.doesNotMatch(ui.screen(), /model-a|平衡模型/);

  await ui.as("product");
  assert.ok(!ui.button("核定此版本") && !ui.button("研究核對完成"));
  await ui.as("unscoped");
  await ui.open("model-a");
  assert.ok(ui.button("建立說明新版", ui.details()).disabled);
  await ui.choose("model-a", "評估暫停影響");
  await until(() => /無法檢視服務影響，請確認權限/.test(text(ui.review())));
  assert.doesNotMatch(text(ui.review()), /\d+ 件/);
  await ui.set(ui.review, { new_subscriptions: "pause", existing_services: "manual_review" });
  await ui.click("確認限制範圍", ui.review);
  assert.match(text(ui.state("invalid")), /影響尚未查證/);
  await ui.set(ui.review, { emergency: "yes" });
  await confirmed(ui, "確認限制範圍");
  const [paused] = await ui.server.run('result = payloads("portfolio.catalog_paused")');
  assert.equal(paused.affected_service_refs, null, "the record says the audience was not checked");
});

test("source changed: a decision on the older revision is refused and its reason is kept", async t => {
  const ui = await mount(t, { prepare: 'source("model-a")' });
  await decide(ui, "model-a", "送出上架審查");
  await ui.as("research");
  await ui.choose("model-a", "研究核對完成");
  await ui.set(ui.review, { note: "已核對風險文件" });
  await ui.server.run(riskier);
  await ui.click("確認研究核對完成", ui.review);
  await until(() => /catalog_source_changed/.test(ui.screen()));
  assert.match(text(ui.row("model-a")), /待研究核對/);
  // The same version keeps what was typed. A new version would not.
  await ui.choose("model-a", "研究核對完成");
  assert.equal(ui.review().querySelector('[name="note"]').value, "已核對風險文件");
  await ui.reload();
  assert.ok(!ui.button("研究核對完成", ui.row("model-a", 1)));
  await ui.open("model-a", 1);
  await ui.click("查看上架審查", ui.details);
  await until(ui.review);
  assert.match(text(ui.review()), /送審後來源已變更.*不能核定/);
});

for (const [name, answer] of [["the answer is lost", () => { throw new TypeError("offline"); }],
  ["the gateway fails", () => Response.json({ status: 503, code: "upstream", correlation_id: "trace" }, { status: 503 })]]) {
  test(`unknown result: ${name}, then the original is found and replayed with its own key`, async t => {
    const ui = await mount(t, { prepare: 'source("model-a")' });
    ui.server.after = call => call.url.pathname.endsWith("/reviews") ? answer() : undefined;
    await ui.choose("model-a", "送出上架審查");
    await ui.click("確認送出上架審查", ui.review);
    await until(() => ui.state("unknown"));
    assert.match(text(ui.state("unknown")), /結果未知.*審查・model-a v1.*確認未成立前不可重送/);
    assert.ok([...ui.row("model-a").querySelectorAll(".catalog-actions button")].every(button => button.disabled));
    assert.doesNotMatch(ui.screen(), /待研究核對/);
    await ui.click("查詢原筆");
    await until(() => /目前為 v2・待研究核對。請以原鍵重送/.test(ui.screen()));

    ui.server.after = undefined;
    await ui.click("以原鍵重送");
    await until(() => !ui.state("unknown") && /待研究核對/.test(text(ui.row("model-a"))));
    const [first, second] = ui.server.posts("/reviews");
    assert.equal(second.headers["idempotency-key"], first.headers["idempotency-key"]);
    assert.equal(second.body, first.body);
    assert.equal(await ui.server.run('result = len(h.list_staff().json()["items"][0]["reviews"])'), 1);
  });
}

test("unknown result: an unsent-looking draft stays blocked until the original answers", async t => {
  const ui = await mount(t, { prepare: 'source("model-a")' });
  ui.server.after = call => call.url.pathname.endsWith("/description-revisions") ? (() => { throw new TypeError("offline"); })() : undefined;
  await ui.open("model-a");
  await ui.click("建立說明新版", ui.details);
  await until(ui.revision);
  await ui.set(ui.revision, { version: "description-v1b", text: "修正後說明" });
  await ui.click("存成新版草稿", ui.revision);
  await until(() => ui.state("unknown"));
  // The base revision keeps its version, so a reload alone cannot clear the doubt.
  await ui.reload();
  assert.equal(ui.rows().length, 2);
  assert.ok(ui.state("unknown"));
  ui.server.after = undefined;
  await ui.click("以原鍵重送");
  await until(() => !ui.state("unknown") && ui.rows().length === 2);
  assert.equal(await ui.server.run('result = len(h.list_staff().json()["items"])'), 2);
});

const stopAdvice = {
  new_subscriptions: "pause", existing_services: "stop_new_advice", follow_up_owner: "合成主管",
  contract_basis_ref: plan.contract_basis_ref, notification_plan_ref: plan.notification_plan_ref,
};

async function reviewCopy(ui, number, snapshot = 1) {
  const count = ui.rows().length;
  await ui.as("product");
  await ui.open("model-a", snapshot);
  await ui.click("建立說明新版", ui.details);
  await ui.set(ui.revision, { version: "copy-v" + number, text: "只修正錯字第 " + number + " 版" });
  await ui.click("存成新版草稿", ui.revision);
  await until(() => ui.rows().length === count + 1 && text(ui.details()).includes("copy-v" + number));
  await decide(ui, "model-a", "送出上架審查", {}, snapshot);
  await ui.as("research");
  await decide(ui, "model-a", "研究核對完成", {}, snapshot);
  await ui.as("compliance");
}

test("lineage: a quarantined source blocks approval of a copy until v3 is verified and acknowledged", async t => {
  const ui = await mount(t, { prepare: affected });
  await decide(ui, "model-a", "評估暫停影響", stopAdvice);
  await ui.server.run(`bad = cases._snapshot("model-a", source_version=2)
del bad["display_rights"]
assert h.ingest(bad).status_code == 202`);
  await ui.reload();
  assert.match(text(ui.row("model-a", 2)), /missing_display_rights/);
  await reviewCopy(ui, 2);
  const sent = ui.server.posts("/reviews").length;
  if (ui.button("核定此版本", ui.row("model-a", 1))) {
    // Reproduce the original leak all the way through the real sync-check route.
    await decide(ui, "model-a", "核定此版本", {}, 1);
    await ui.server.run('h.sync.result = "accepted"');
    await ui.open("model-a", 1);
    await ui.click("查原目錄同步", ui.details);
    await until(() => text(ui.details()).includes("會員可見"));
  }
  assert.deepEqual(await ui.server.run("result = public()"), []);
  assert.equal(ui.server.posts("/reviews").length, sent);
  await ui.open("model-a", 1);
  assert.match(text(ui.details()), /來源隔離.*v2.*展示權利.*不能核定/);
  await ui.click("查看上架審查", ui.details);
  await until(ui.review);
  assert.match(text(ui.review()), /來源隔離.*v2.*展示權利.*不能核定/);
  assert.ok(!ui.state("approvable") && !ui.button("選擇核定此版本", ui.review()));
  assert.ok(ui.button("選擇退回修正", ui.review()));
  assert.deepEqual(await ui.server.run('result = payloads("portfolio.catalog_resumed")'), []);

  await ui.server.run('source("model-a", 3)');
  await ui.as("product");
  await decide(ui, "model-a", "送出上架審查", {}, 3);
  await ui.as("research");
  await decide(ui, "model-a", "研究核對完成", {}, 3);
  await ui.as("compliance");
  assert.ok(!ui.button("核定此版本", ui.row("model-a", 1)));
  await decide(ui, "model-a", "核定此版本", { resume_existing: "resume_verified", ["service:" + id(1)]: "resume" }, 3);
  await ui.open("model-a", 3);
  await ui.click("查原目錄同步", ui.details);
  await until(() => /結果未知/.test(text(ui.state("sync-unknown"))));
  assert.deepEqual(await ui.server.run("result = public()"), []);
  await ui.server.run('h.sync.result = "accepted"');
  await ui.click("查原目錄同步", ui.details);
  await until(() => text(ui.details()).includes("對外目錄已接收；會員可見"));
  assert.match(text(ui.details()), /既有服務：依核定範圍續行/);
  assert.deepEqual(await ui.server.run("result = public()"), [["model-a", 3, "description-v3"]]);
  const resumes = await ui.server.run('result = payloads("portfolio.catalog_resumed")');
  assert.deepEqual(resumes.map(r => [r.resumed_service_refs, r.replay_stale_signals]), [[[id(1)], false]]);
});

async function recheckAfterPause(ui, version) {
  await ui.as("compliance");
  assert.ok(!ui.button("核定此版本", ui.row("model-a", version)));
  await ui.open("model-a", version);
  assert.match(text(ui.state("pending-review")), /研究主管.*重新核對/);
  await ui.click("查看上架審查", ui.details);
  await until(ui.review);
  assert.match(text(ui.review()), /暫停後.*研究主管.*重新核對/);
  assert.ok(!ui.state("approvable") && !ui.button("選擇核定此版本", ui.review()));
  assert.ok(ui.button("選擇退回修正", ui.review()));
  assert.deepEqual(await ui.server.run('result = payloads("portfolio.catalog_resumed")'), []);
  await ui.as("research");
  await decide(ui, "model-a", "研究核對完成", { note: "暫停後重新核對風險、來源與展示權利" }, version);
  assert.equal(body(ui.server.posts("/reviews").at(-1)).action, "research_verified");
}

test("lineage: pre-pause research on a copy must be repeated before reopening", async t => {
  const ui = await mount(t, { prepare: affected });
  await reviewCopy(ui, 2);
  await ui.as("supervisor");
  const listed = () => ui.rows().find(row => /model-a/.test(text(row)) && /已核准上架/.test(text(row)));
  await ui.click("評估暫停影響", listed);
  await ui.set(ui.review, stopAdvice);
  await confirmed(ui, "確認限制範圍");
  await recheckAfterPause(ui, 1);
  assert.deepEqual(await ui.server.run("result = public()"), []);
  await ui.as("compliance");
  await decide(ui, "model-a", "核定此版本", { resume_existing: "resume_verified", ["service:" + id(1)]: "resume" });
  const [resume] = await ui.server.run('result = payloads("portfolio.catalog_resumed")');
  const checks = await ui.server.run('result = payloads("portfolio.catalog_research_verified")');
  assert.equal(checks.filter(row => row.portfolio_ref === "model-a").length, 3);
  assert.deepEqual(resume.resumed_service_refs, [id(1)]);
  await ui.server.run('h.sync.result = "accepted"');
  await ui.open("model-a");
  await ui.click("查原目錄同步", ui.details);
  await until(() => text(ui.details()).includes("會員可見"));
  assert.deepEqual(await ui.server.run("result = public()"), [["model-a", 1, "copy-v2"]]);
});

for (const stop of ["none", "pause", "request_changes"]) {
  test(`lineage: a scheduled baseline sets the earliest approval time for a correction in Taipei (${stop})`, async t => {
    const ui = await mount(t, { prepare: affected + riskier });
    await decide(ui, "model-a", "送出上架審查", {}, 2);
    await ui.as("research");
    await decide(ui, "model-a", "研究核對完成", {}, 2);
    await ui.as("compliance");
    const start = "2099-01-02T09:11";
    await decide(ui, "model-a", "核定此版本", { ...plan, effective_at: start }, 2);
    assert.match(text(ui.row("model-a", 2)), /尚未生效/);
    if (stop !== "none") {
      await ui.as("supervisor");
      if (stop === "pause") await decide(ui, "model-a", "評估暫停影響", stopAdvice, 2);
      else await decide(ui, "model-a", "退回修正", { note: "風險揭露修字" }, 2);
      assert.deepEqual(await ui.server.run("result = public()"), []);
    }
    await reviewCopy(ui, 3, 2);
    await ui.choose("model-a", "核定此版本", 2);
    const earliest = new Date("2099-01-02T01:11:00Z").toLocaleString("zh-TW", { timeZone: "Asia/Taipei" });
    assert.ok(text(ui.review()).includes("最早為 " + earliest));
    const before = ui.server.posts("/reviews").length;
    for (const effective_at of ["", "2099-01-02T09:10"]) {
      await ui.set(ui.review, { effective_at });
      await ui.click("確認核定此版本", ui.review);
      assert.match(text(ui.state("invalid")), /不得早於前一版的生效時間/);
      assert.equal(ui.server.posts("/reviews").length, before);
    }
    const later = stop === "request_changes";
    await ui.set(ui.review, { effective_at: later ? "2099-01-02T09:12" : start });
    await confirmed(ui, "確認核定此版本");
    assert.equal(body(ui.server.posts("/reviews").at(-1)).effective_at,
      later ? "2099-01-02T01:12:00.000Z" : "2099-01-02T01:11:00.000Z");
    if (stop === "none") assert.match(text(ui.row("model-a", 1)), /已核准上架/);
    else assert.deepEqual(await ui.server.run("result = public()"), []);
    assert.equal((await ui.server.run('result = payloads("portfolio.catalog_reassessment_required")')).length, 1);
  });
}

test("lineage: zero active services can release the pause without restarting ended contracts", async t => {
  const ui = await mount(t, { prepare: affected });
  await decide(ui, "model-a", "評估暫停影響", stopAdvice);
  await ui.server.run('links("model-a", ("member_unsubscribed", 1), ("contract_terminated", 4))');
  await reviewCopy(ui, 2);
  await ui.choose("model-a", "核定此版本");
  await until(() => /既有服務 0 件/.test(text(ui.review())));
  assert.match(text(ui.review()), /停止特定新建議.*後續責任人 合成主管/);
  assert.match(text(ui.review()), /已終止或退訂 2 件/);
  const scope = ui.review().querySelector('[name="resume_existing"]');
  assert.ok(scope, "verified zero is a known impact and permits a scope decision");
  assert.equal(scope.value, "", "preserve the original restriction by default");
  await ui.set(ui.review, { resume_existing: "resume_verified" });
  assert.equal(ui.review().querySelector('[name^="service:"]'), null);
  await confirmed(ui, "確認核定此版本");

  const command = body(ui.server.posts("/reviews").at(-1));
  assert.deepEqual(command.resume_scope, {
    new_subscriptions: "resume", existing_services: "resume_verified", replay_stale_signals: false,
  });
  assert.deepEqual(command.resumed_service_refs, []);
  assert.deepEqual(command.excluded_service_refs, []);
  const events = await ui.server.run('result = payloads("portfolio.catalog_resumed")');
  assert.equal(events.length, 1);
  assert.deepEqual(events[0].resumed_service_refs, []);
  assert.deepEqual(events[0].non_resumable_services.map(s => [s.service_ref, s.reason, s.resumable]),
    [[id(1), "member_unsubscribed", false], [id(4), "contract_terminated", false]]);
  await ui.open("model-a");
  assert.match(text(ui.details()), /新訂閱：開放.*既有服務：依核定範圍續行/);
  assert.doesNotMatch(text(ui.details()), /後續責任人 合成主管/);
});

test("lineage: two copy approvals preserve stopped advice and the responsible person on both screens", async t => {
  const ui = await mount(t, { prepare: affected });
  await decide(ui, "model-a", "評估暫停影響", stopAdvice);
  const observed = [];
  for (const number of [2, 3]) {
    await reviewCopy(ui, number);
    await ui.choose("model-a", "核定此版本");
    if (number === 2) await until(() => ui.review().querySelector('[name="resume_existing"]'));
    observed.push(text(ui.review()));
    await confirmed(ui, "確認核定此版本");
    assert.equal(body(ui.server.posts("/reviews").at(-1)).resume_scope, undefined);
    await ui.open("model-a");
    observed.push(text(ui.details()));
  }
  const resumes = await ui.server.run('result = payloads("portfolio.catalog_resumed")');
  assert.deepEqual(resumes.map(r => [r.resume_scope.existing_services, r.resumed_service_refs]), [["keep_paused", []]]);
  assert.deepEqual(await ui.server.run('result = payloads("portfolio.catalog_reassessment_required")'), []);
  assert.deepEqual(observed.map(screen => screen.match(/既有服務：(停止特定新建議|依核定範圍續行)/)?.[1]),
    Array(4).fill("停止特定新建議"));
  for (const screen of observed) assert.match(screen, /後續責任人 合成主管/);
  await ui.open("model-b");
  assert.match(text(ui.details()), /既有服務：依核定範圍續行/);
  assert.doesNotMatch(text(ui.details()), /合成主管/);
});

test("lineage: quarantine arriving in an open approval refreshes the original review without retry", async t => {
  const ui = await mount(t, { prepare: affected });
  await decide(ui, "model-a", "評估暫停影響", stopAdvice);
  await reviewCopy(ui, 2);
  await ui.choose("model-a", "核定此版本");
  await until(() => ui.review().querySelector('[name="resume_existing"]'));
  await ui.server.run('source("model-a", 2, evidence=False)');
  await ui.click("確認核定此版本", ui.review);
  await until(() => /catalog_snapshot_quarantined/.test(ui.screen()));
  await until(ui.review);
  assert.ok(!ui.button("核定此版本", ui.row("model-a", 1)));
  assert.match(text(ui.review()), /來源隔離.*v2.*不能核定/);
  assert.equal(ui.server.posts("/reviews").filter(call => body(call).action === "compliance_approved").length, 1);
  assert.deepEqual(await ui.server.run('result = payloads("portfolio.catalog_resumed")'), []);
  assert.deepEqual(await ui.server.run("result = public()"), []);
});

test("lineage: correcting a material approval retains its plan and creates no second reassessment", async t => {
  const ui = await mount(t, { prepare: affected + riskier });
  await decide(ui, "model-a", "送出上架審查", {}, 2);
  await ui.as("research");
  await decide(ui, "model-a", "研究核對完成", {}, 2);
  await ui.as("compliance");
  await decide(ui, "model-a", "核定此版本", plan, 2);
  await reviewCopy(ui, 3, 2);
  await ui.choose("model-a", "核定此版本", 2);
  const reviewed = text(ui.review());
  await confirmed(ui, "確認核定此版本");
  await ui.open("model-a", 2);
  assert.match(text(ui.details()), /既有服務：待人工評估/);
  assert.match(reviewed, /既有服務：待人工評估/);
  const work = await ui.server.run('result = payloads("portfolio.catalog_reassessment_required")');
  assert.deepEqual(work.map(r => [r.affected_service_refs, r.affected_application_refs]), [[[id(1)], [id(2)]]]);
});

test("lineage: a pause during an open approval refreshes the same draft without retry", async t => {
  const ui = await mount(t, { prepare: affected });
  await reviewCopy(ui, 2);
  await ui.choose("model-a", "核定此版本");
  await ui.server.run(`prior = next(r for r in h.list_staff().json()["items"]
             if r["portfolio_ref"] == "model-a" and r["listing_state"] == "approved")
assert h.review(prior["id"], prior["version"], cases.SUPERVISOR, "pause").status_code == 200`);
  await ui.click("確認核定此版本", ui.review);
  await until(() => /catalog_resume_conditions_unmet/.test(ui.screen()));
  await until(() => /暫停後須由研究主管重新核對/.test(text(ui.review())));
  assert.ok(!ui.button("核定此版本", ui.row("model-a")));
  assert.ok(ui.button("選擇退回修正", ui.review()));
  assert.equal(ui.server.posts("/reviews").filter(call => body(call).action === "compliance_approved").length, 1);
  assert.deepEqual(await ui.server.run('result = payloads("portfolio.catalog_resumed")'), []);
  assert.deepEqual(await ui.server.run("result = public()"), []);
});

for (const existing of ["keep_paused", "resume_verified"]) {
  test(`UC-02-C scheduled direct resume respects the pause through the start time (${existing})`, async t => {
    const ui = await mount(t, { as: "supervisor", prepare: `
links("model-a", ("active_service", 1), ("contract_terminated", 4))
second, start = cases._scheduled_material_listing(h)
paused = h.review(second["id"], second["version"], cases.SUPERVISOR, "pause",
                  extra={"pause_scope": ${JSON.stringify(stopAdvice)}}).json()
assert h.confirm_resume_risk(paused).status_code == 200` });
    const row = () => ui.row("model-a", 2);
    await ui.click("查看恢復條件", row);
    await until(() => ui.resume()?.querySelector("form"));
    const prompt = text(ui.resume());
    // The listing starts in ten minutes. Evidence expiring in five is still valid at submission.
    const tooSoon = new Date(Date.now() + (8 * 60 + 5) * 60_000).toISOString().slice(0, 16);
    await ui.set(ui.resume, { existing_services: existing,
      ...(existing === "resume_verified" ? { ["service:" + id(1)]: "resume" } : {}),
      reason_code: "synthetic_resume", evidence_ref: "synthetic://resume", source_recovery_evidence_ref: "synthetic://recovery",
      source_freshness_valid_until: tooSoon, data_freshness: "synthetic://freshness", display_rights: "synthetic://rights" });
    await ui.click("核對恢復內容", ui.resume);
    assert.match(text(ui.resume()), /資料有效期限（台北時間）須晚於恢復生效時間/);
    assert.ok(!ui.button("確認恢復訂閱", ui.resume()));
    assert.equal(ui.server.posts("/resumes").length, 0);
    await ui.set(ui.resume, { source_freshness_valid_until: "2099-01-01T08:00" });
    await ui.click("核對恢復內容", ui.resume);
    await ui.click("確認恢復訂閱", ui.resume);
    await until(() => text(ui.resume()).includes("過時訊號不補發"));
    const receipt = text(ui.resume());
    assert.equal(body(ui.server.posts("/resumes")[0]).resume_scope.existing_services, existing);
    const early = existing === "keep_paused";
    if (early) await ui.server.run('h.accept(h.list_staff().json()["items"][0])');
    await ui.reload();
    await ui.open("model-a", 2);
    assert.deepEqual(await ui.server.run("result = public()"), []);
    assert.match(text(ui.details()), /新訂閱：暫停；既有服務：停止特定新建議；後續責任人 合成主管/);
    assert.match(prompt, /生效且確認同步後/);
    assert.match(receipt, /恢復已排程/);
    assert.doesNotMatch(receipt, /恢復完成/);
    assert.deepEqual(await showView(ui, "paused"), [["model-a", 2]]);
    assert.deepEqual(await showView(ui, "existing"), []);
    assert.match(prompt, /原核准生效時間.*後續責任人 合成主管/);
    assert.deepEqual(await showView(ui, "open"), []);
    await ui.click("清除篩選");
    await ui.server.run('RealClock.now = datetime.fromisoformat(payloads("portfolio.catalog_resumed")[0]["effective_at"])');
    await ui.reload();
    await ui.open("model-a", 2);
    if (!early) {
      assert.ok(ui.state("sync-unknown"));
      await ui.server.run("h.sync.result = None");
      await ui.click("查原目錄同步", ui.details);
      await until(() => text(ui.state("sync-unknown")).includes("結果未知，對外目錄尚無回執"));
      assert.deepEqual(await ui.server.run("result = public()"), []);
      assert.deepEqual(await showView(ui, "open"), []);
      await showView(ui, "all");
      await ui.server.run('h.sync.result = "accepted"');
      await ui.click("查原目錄同步", ui.details);
      await until(() => text(ui.details()).includes("對外目錄已接收；會員可見"));
    }
    assert.deepEqual(await ui.server.run("result = public()"), [["model-a", 2, "description-v2"]]);
    assert.deepEqual(await showView(ui, "paused"), []);
    assert.deepEqual(await showView(ui, "open"), [["model-a", 2]]);
    assert.equal(ui.server.posts("/resumes").length, 1);
    assert.match(text(ui.details()), existing === "keep_paused"
      ? /新訂閱：開放；既有服務：停止特定新建議；後續責任人 合成主管/ : /新訂閱：開放；既有服務：依核定範圍續行/);
  });
}
