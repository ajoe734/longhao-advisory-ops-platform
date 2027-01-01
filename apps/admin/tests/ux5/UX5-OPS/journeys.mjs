import assert from "node:assert/strict";

export async function exercise(name, page, origin, delivery, capture) {
  const root = page.locator(".screen");
  const button = label => root.getByRole("button", { name: label, exact: true });
  const row = text => root.locator(".recovery-link").filter({ hasText: text }).click();
  const see = async text => {
    const target = root.getByText(text, { exact: false }).first();
    await target.waitFor();
    await capture(target, text);
  };
  async function open(actor, mode) {
    await page.goto(origin + "/admin/?as=" + actor + "#/operations/jobs");
    await page.locator(`.identity select option[value="${actor}"]:checked`).waitFor({ state: "attached" });
    assert.equal(await page.locator(".identity select").inputValue(), actor);
    if (mode) await button(mode).click();
  }
  async function act(label, action) {
    const [response] = await Promise.all([
      page.waitForResponse(r => r.request().method() === "POST"),
      button(label).click(),
    ]);
    assert.equal(response.request().postDataJSON().action, action);
    assert.equal(response.status(), 200);
    return response.json();
  }
  const drill = "備份與復原演練";
  const request = async index => {
    await root.locator('[name="drill-point"]').nth(index).check();
    const receipt = await act("送核隔離復原演練", "request");
    await see("待異人核定 · v" + receipt.version);
    await open("compliance-supervisor", drill);
    await row(receipt.drill_id);
    return receipt.drill_id;
  };
  switch (name) {
    case "denied": {
      const denied = page.waitForResponse(r => new URL(r.url()).pathname === "/api/v1/operations/recovery" && r.status() === 403);
      await open("sales");
      assert.equal((await (await denied).json()).code, "RECOVERY_ACCESS_DENIED");
      await see("此身分沒有原業務的恢復權限");
      assert.equal(await root.locator(".recovery-link, .recovery-detail").count(), 0);
      const incident = page.waitForResponse(r =>
        new URL(r.url()).pathname === "/api/v1/operations/security-incidents" && r.status() === 403);
      await button("資安事件").click();
      const refusal = await (await incident).json();
      assert.equal(refusal.code, "INCIDENT_ACCESS_DENIED");
      assert.ok(!("items" in refusal));
      await see("此身分沒有可查的資安事件清單");
      assert.equal(await root.locator(".recovery-link").count(), 0);
      assert.equal(await button("查閱受限調查").count(), 0);
      await button("返回恢復清單").click();
      await button("個資請求").click();
      await see("此區內容需要授權角色");
      await root.getByText(/PRIVACY_ACCESS_DENIED/).waitFor();
      assert.equal(await root.locator("#privacy-id, .recovery-link").count(), 0);
      assert.equal(await button("受理原案").count(), 0);
      break;
    }
    case "delivery": {
      await open("delivery-operator");
      await row(delivery);
      await see("訊號投遞 · 結果未知");
      const result = await act("查詢原始結果", "query_original");
      assert.equal(result.id, delivery);
      assert.equal(result.state, "succeeded");
      assert.equal(result.provider_ref, "synthetic-ops-original");
      await see("訊號投遞 · 已成功");
      await open("delivery-supervisor");
      await row(delivery);
      await root.getByLabel(/^根因/).selectOption("callback_lost");
      await root.getByLabel(/^後續工作/).selectOption("provider_improvement");
      const closed = await act("驗證結果並結案", "close");
      assert.equal(closed.resolution.closure.current, true);
      await see("原業務成立 1 次");
      break;
    }
    case "vendor": {
      let engagementId;
      let version = 0;
      async function vendorAction(label, action) {
        const receipt = await act(label, action);
        if (action === "submit") {
          assert.ok(receipt.engagement_id);
          engagementId = receipt.engagement_id;
        }
        assert.equal(receipt.engagement_id, engagementId, action + " engagement_id");
        version += 1;
        assert.equal(receipt.version, version, action + " version");
      }
      const waitForGet = path => page.waitForResponse(r =>
        r.request().method() === "GET" && new URL(r.url()).pathname === path);
      for (const [actor, label, action, status] of [
        ["contract-operator", "送審供應商方案", "submit", "待異人核定 · v1"],
        ["contract-supervisor", "核定本版方案", "approve", "已核定 · v2"],
        ["contract-operator", "啟動退出查證", "begin_exit", "退出查證中 · v3"],
      ]) {
        await open(actor, "供應商風險與合約");
        if (action === "begin_exit") {
          const path = "/api/v1/operations/vendor-engagements/" + engagementId;
          const [detail] = await Promise.all([waitForGet(path), row("合成文件儲存")]);
          assert.equal(detail.status(), 200);
          const { scope, target, version: currentVersion } = await detail.json();
          assert.equal(scope.engagement_id, engagementId);
          assert.equal(currentVersion, version);
          await root.getByText("取用資格尚未查核").waitFor();
          assert.equal(await button("啟動退出查證").count(), 0);
          const [eligibility] = await Promise.all([
            waitForGet(path + "/eligible"),
            button("查核本版取用資格").click(),
          ]);
          const query = new URL(eligibility.url()).searchParams;
          assert.deepEqual(query.getAll("revision"), [String(target.revision)]);
          assert.deepEqual(query.getAll("digest"), [target.digest]);
          assert.equal(eligibility.status(), 200);
          assert.equal((await eligibility.json()).eligible, true);
          await root.getByText("本次查核符合取用資格").waitFor();
        } else {
          await row("合成文件儲存");
        }
        await vendorAction(label, action);
        await see(status);
      }
      await vendorAction("查證未完成項目", "check_exit");
      await see("僅已停付");
      break;
    }
    case "incident":
      await open("platform-admin", "資安事件");
      await row("監控");
      await button("查閱受限調查").click();
      await act("記錄影響評估", "assess");
      await act("記錄圍堵證明", "contain");
      await see("已有圍堵證明");
      await act("記錄保全證明", "preserve");
      await see("原範圍已圍堵，新範圍待補");
      break;
    case "privacy":
      await open("cms-operator", "個資請求");
      await row("更正 · 待受理");
      await act("受理原案", "receive");
      await see("本人驗證，暫停資料交付");
      await act("重查補正資料", "refresh");
      await see("更正 · 待評估");
      break;
    case "returned":
      await open("platform-admin", drill);
      await request(0);
      await root.getByLabel("退回原因").selectOption("scope_unclear");
      await act("退回補正", "return");
      await see("退回補正 · v2");
      break;
    case "drill": {
      await open("platform-admin", drill);
      let id;
      for (const index of [0, 1]) {
        const current = await request(index);
        if (index) assert.equal(current, id);
        id = current;
        await act("核定隔離演練", "approve");
        await see("已核定，待隔離執行 · v");
        await open("platform-admin", drill);
        await row(id);
        await act("執行核准演練", "run");
        await see(index ? "還原完成，待獨立驗證 · v6" : "演練未通過 · v3");
        const effects = root.locator("article:visible dl div:visible").filter({ hasText: "新增外部動作" });
        assert.equal(await effects.locator("dd").innerText(), "0 筆");
        if (index) {
          await see("目標未核定，不判定達標");
        } else {
          const integrity = root.getByRole("row", { name: /備份批次完整性/ });
          assert.equal(await integrity.locator("td").first().innerText(), "不符");
          await capture(integrity, "備份批次完整性不符");
        }
      }
      assert.equal(await button("驗證通過").count(), 0);
      await open("finance-checker", drill);
      await row(id);
      await act("驗證通過", "verify");
      await see("本範圍已驗證可恢復 · v7");
      break;
    }
    default: throw Error("Unknown OPS case");
  }
}
