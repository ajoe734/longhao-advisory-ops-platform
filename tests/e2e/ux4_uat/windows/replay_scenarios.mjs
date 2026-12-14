// Only UI observations leave this module. Never serialize page text, requests or Playwright errors.
import assert from "node:assert/strict";

const clean = text => text.replace(/\s+/g, " ").trim();
const uuid = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/;
const amount = value => {
  assert.match(value, /^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$/);
  return Number(value.replaceAll(",", ""));
};

export function period(snapshot, total, lines, times, payments) {
  const [, start, end, zone] = clean(snapshot).match(
    /^(\d{4}-\d\d-\d\d) 至 (\d{4}-\d\d-\d\d)（不含） · (Asia\/Taipei) · 快照 /);
  const rows = lines.map(clean).filter(line => line.startsWith("實收 ")).map(line => {
    const [prefix, source, time] = line.split(" · ");
    const [, chain, price] = prefix.match(/^實收 (線上訂閱|標準會員|親帶會員) ([\d,.]+)$/);
    const [, id] = source.match(/^M14 confirmed_payment ([\da-f-]+)$/);
    const index = payments.findIndex(row => row.id === id);
    assert.ok(index >= 0 && uuid.test(id));
    const { formatted, local } = times[index];
    return { id, chain, amount: amount(price), local: clean(formatted) === time ? local : null };
  });
  const order = row => payments.findIndex(item => item.id === row.id);
  return { start, end, zone, total: amount(total), payments: rows.sort((a, b) => order(a) - order(b)) };
}

export function costs(headings) {
  const result = {};
  for (const line of headings) {
    const [, key, price] = clean(line).match(/^(共用研究|AI|資料|人工|履約) ([\d,.]+)$/);
    assert.ok(!Object.hasOwn(result, key));
    result[key] = amount(price);
  }
  return result;
}

export function revenue(title, summary, indexes) {
  const id = title.replace(/^批次 /, "");
  assert.ok(uuid.test(id));
  const [, state, total, count] = clean(summary).match(
    /^(calculated|posted) · 政策 .+ · 未稅認列 (\d+(?:\.\d+)?) TWD · 預收餘額 .+ · (\d+) 筆$/);
  const journals = indexes.flatMap(line => line.replace(/^總帳索引 /, "").split("、"));
  assert.ok(journals.every(key => uuid.test(key)));
  return { id, state, count: Number(count), total, journals: journals.length };
}

export function recorder(plan, evidence, save, screenshot) {
  return async (key, read) => {
    assert.ok(Object.hasOwn(plan, key) && !Object.hasOwn(evidence, key));
    const item = evidence[key] = { state: "running" };
    save();
    try {
      item.observed = await read(status => {
        item.observed = { status };
        save();
      });
      assert.deepEqual(item.observed, plan[key]);
      await screenshot(key);
      item.state = "passed";
    } catch {
      item.state = "failed";
      save();
      await screenshot(key).catch(() => {});
      throw Error("Replay failed at " + key);
    } finally {
      save();
    }
  };
}

async function finance(page, visit, ledger, step, screenshot) {
  const book = page.locator(".analytics-economics");
  for (const [i, key] of ["before", "after", "midnight"].entries()) {
    await step(key, async () => {
      await visit(key);
      const a = ledger.dates[i === 1 ? 1 : 0], b = ledger.dates[i === 0 ? 1 : 2];
      const snapshot = page.locator(".analytics > p").filter({ hasText: a + " 至 " + b });
      await snapshot.waitFor();
      await snapshot.scrollIntoViewIfNeeded();
      await screenshot(key + "-snapshot");
      await book.locator("summary").click();
      const entries = book.locator("details[open] > ul > li");
      await entries.first().waitFor();
      const collected = book.getByRole("rowheader", { name: "實收", exact: true });
      const total = await collected.locator("..").locator("td").first().innerText();
      await collected.scrollIntoViewIfNeeded();
      await screenshot(key + "-total");
      const times = await page.evaluate(payments => {
        const fmt = new Intl.DateTimeFormat("zh-TW", {
          timeZone: "Asia/Taipei", dateStyle: "short", timeStyle: "medium",
        });
        return payments.map(({ at }) => ({
          formatted: fmt.format(new Date(at)),
          local: new Date(Date.parse(at) + 8 * 3600000).toISOString().slice(0, 19).replace("T", " "),
        }));
      }, ledger.payments);
      await entries.filter({ hasText: /^實收/ }).first().scrollIntoViewIfNeeded();
      return period(await snapshot.innerText(), total, await entries.allInnerTexts(), times, ledger.payments);
    });
  }
  await step("costs", async () => {
    const headings = book.locator("details[open] > section > h4");
    await headings.first().scrollIntoViewIfNeeded();
    await screenshot("costs-start");
    await headings.last().scrollIntoViewIfNeeded();
    return costs(await headings.allInnerTexts());
  });
  const runs = [...ledger.trials.map(row => row.id), ledger.approved];
  for (const [i, id] of runs.entries()) {
    await step(i === 3 ? "posted" : "trial-" + (i + 1), async () => {
      if (!i) await visit("revenue");
      const panel = page.locator("section.panel").filter({ has: page.getByLabel("認列批次 ID") });
      await panel.getByLabel("認列批次 ID").fill(id);
      await panel.getByRole("button", { name: "查詢", exact: true }).click();
      const title = panel.getByRole("heading", { name: "批次 " + id, exact: true });
      await title.scrollIntoViewIfNeeded();
      return revenue(await title.innerText(), await panel.locator("h3 + p").innerText(),
        await panel.locator("p").filter({ hasText: /^總帳索引/ }).allInnerTexts());
    });
  }
}

async function revocation(page, visit, x, step) {
  const recovery = "/api/v1/operations/recovery";
  const actions = recovery + "/" + x.signature + "/actions";
  const version = "/api/v1/report-versions/" + x.version;
  const metrics = "/api/v1/analytics/metrics";
  const row = page.locator("#recovery-signature-" + x.signature);
  const detail = page.locator(".recovery-detail");
  const query = detail.getByRole("button", { name: "查詢原始結果" });
  const back = detail.getByRole("button", { name: "返回佇列" });
  const drill = page.getByRole("button", { name: "查看Unknown 未解時間來源", exact: true });
  // A role switch can mount SignScreen before the new identity loads.
  const match = (path, method = "GET") => res =>
    new URL(res.url()).pathname === path && res.request().method() === method &&
    Boolean(res.request().headers().authorization);
  async function observe(path, action) {
    const [res] = await Promise.all([page.waitForResponse(match(path)), action()]);
    return res.status();
  }
  let history;
  async function facts() {
    const fields = detail.locator(".recovery-facts");
    await fields.waitFor();
    const value = label => fields.locator("dt").filter({ hasText: label }).locator("xpath=following-sibling::dd[1]").innerText();
    const list = detail.locator("details");
    await list.locator("summary").click();
    const lines = await list.locator("li").allInnerTexts();
    const lookup = await value("最後查詢觀察");
    const info = {
      original: await value("原物件 ID") === x.signature ? x.signature : null,
      related: await fields.locator("a").getAttribute("href") === "#/report-versions/" + x.version + "/sign",
      unknown: (await detail.locator("p strong").innerText()) === "分析師簽章 · 結果未知",
      timeout: lookup.startsWith("查詢服務暫時無法使用"),
      noReceipt: await value("最後原業務回執") === "未取得", history: lines.length,
    };
    await fields.scrollIntoViewIfNeeded();
    // Compare rendered history only in memory. Raw references are never evidence.
    const current = JSON.stringify([lookup, lines]);
    if (history) return { ...info, unchanged: history === current };
    history = current;
    return { ...info, queryEnabled: await query.isEnabled() };
  }

  await step("X6-disabled", async report => {
    const status = await observe(version, () => visit("X6"));
    report(status);
    const sign = page.locator(".m07-panel button").filter({ hasText: "確認簽署" });
    await sign.scrollIntoViewIfNeeded();
    return { status, version: (await page.locator(".m07-panel dd").first().innerText()).startsWith(x.version + "（") ? x.version : null,
      disabled: await sign.isDisabled() };
  });
  await step("X6-return", async () => {
    await page.getByRole("link", { name: "查詢分析師簽章原筆與安全恢復" }).click();
    await row.press("Enter");
    await query.waitFor();
    await back.press("Enter");
    await detail.waitFor({ state: "detached" });
    return row.evaluate(button => ({ sameRow: document.activeElement === button,
      focusVisible: button.matches(":focus-visible"), collapsed: button.getAttribute("aria-expanded") === "false" }));
  });
  await step("X6-original", async () => {
    await page.keyboard.press("Enter");
    return facts();
  });
  await step("X6-denied", async report => {
    let requests = 0;
    const count = request => {
      if (new URL(request.url()).pathname === actions && request.method() === "POST") requests++;
    };
    page.on("request", count);
    try {
      const [response] = await Promise.all([
        page.waitForResponse(match(actions, "POST")).then(res => {
          report(res.status());
          return res;
        }),
        page.waitForResponse(match(recovery)), query.click(),
      ]);
      const alert = detail.getByRole("alert");
      await alert.waitFor();
      await page.locator(".recovery-counts").waitFor();
      await alert.scrollIntoViewIfNeeded();
      return { status: response.status(), requests, alert: (await alert.innerText()).includes("找不到原業務物件"),
        rows: await row.count(), facts: await detail.locator(".recovery-facts").count(),
        actions: await detail.locator(".recovery-actions").count() };
    } finally {
      page.off("request", count);
    }
  });
  await step("X6-version", async report => {
    await back.press("Enter");
    await detail.waitFor({ state: "detached" });
    assert.equal(await row.count(), 0);
    const status = await observe(version, () => visit("X6"));
    report(status);
    const alert = page.getByText("無權限或版本不存在。", { exact: true });
    await alert.waitFor();
    return { status, denied: await alert.isVisible(), panels: await page.locator(".m07-panel").count() };
  });
  await step("X6-compliance", async report => {
    const status = await observe(metrics, () => visit("kpi"));
    report(status);
    const denied = page.locator(".analytics").getByText("目前身分無權查看此資料。", { exact: true });
    await denied.scrollIntoViewIfNeeded();
    return { status, denied: await denied.isVisible(), drill: await drill.count(),
      sources: await page.locator(".analytics-drill").count() };
  });
  await step("X6-reviewer", async report => {
    await visit("reviewer");
    const status = await observe(metrics + "/unknown_resolution_time/records", () => drill.click());
    report(status);
    const source = page.locator(".analytics-drill tbody tr").filter({ hasText: x.signature });
    await source.scrollIntoViewIfNeeded();
    return { status, original: clean(await source.innerText()).includes("M07 signature_unknown " + x.signature + " ·") ? x.signature : null,
      pending: await source.locator("td").nth(1).innerText() === "待結果" };
  });
  await step("X6-history", async () => {
    await visit("history");
    await row.press("Enter");
    return facts();
  });
}

export async function replay(page, visit, data, step, screenshot) {
  // Preserve independent results even if the first workflow fails.
  let failed = false;
  try { await finance(page, visit, data.midnight, step, screenshot); } catch { failed = true; }
  await revocation(page, visit, data.X6, step);
  assert.ok(!failed);
}
