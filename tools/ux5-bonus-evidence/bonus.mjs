import { createHash } from "node:crypto";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve, join } from "node:path";
import { fileURLToPath } from "node:url";

const texts = {
  preview: ["逐筆拆分", "試算不可付款", "品質", "規則軌跡"],
  dispute: ["逐筆拆分", "attribution_disputed", "品質"],
  refund: ["原批次", "原分錄", "已追調", "政策"],
  unknown: ["發放尚有未知列，禁止重送", "查原發放", "reconciliation_required"],
  draft: ["版本與期間", "draft", "未核定", "base_pool_rate"],
  comparison: [
    "共同快照",
    "試算不可付款",
    "分拆差額",
    "公司留存",
    "獎金池差額",
  ],
  returned: ["版本與期間", "returned", "未核定", "補正事項", "base_pool_rate"],
  effective: ["版本與期間", "approved", "衰減與品質", "核定附件"],
  denied: ["沒有權限執行試算"],
};
const roles = (state) =>
  state === "unknown"
    ? "payroll-operator"
    : state === "denied"
      ? "sales"
      : "commission-operator";
const isTrial = (s) =>
  ["preview", "dispute", "comparison", "denied"].includes(s);

// Executed inside the page immediately before capture. Keep other panels as
// potential occluders, but never as evidence for the selected panel.
function measure(panel) {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const layout = [];
  for (let node; (node = walker.nextNode()); ) {
    const el = node.parentElement;
    // Chromium returns rectangles even for the hidden direct text of details.
    const closed = el.closest("details:not([open])");
    if (closed && !closed.querySelector(":scope > summary")?.contains(node))
      continue;
    if (
      !node.data.trim() ||
      el.closest("select,script,style") ||
      !el.checkVisibility({ opacityProperty: true, visibilityProperty: true })
    )
      continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const boxes = Array.from(range.getClientRects(), (r) => [
      r.left,
      r.top,
      r.right,
      r.bottom,
    ]).filter(([l, t, r, b]) => l < r && t < b);
    if (!boxes.length) continue;
    const field =
      el.closest(".m12-dl div")?.querySelector("dt")?.innerText || "";
    layout.push({
      value: node.data,
      target: panel.contains(node),
      field,
      boxes,
    });
  }
  return layout;
}

function readability(row, result) {
  const { layout, case: state } = row;
  if (
    !Array.isArray(layout) ||
    !layout.length ||
    layout.some(
      (n) =>
        typeof n.value !== "string" ||
        typeof n.target !== "boolean" ||
        typeof n.field !== "string" ||
        !Array.isArray(n.boxes) ||
        !n.boxes.length ||
        n.boxes.some(
          (b) =>
            !Array.isArray(b) ||
            b.length !== 4 ||
            !b.every(Number.isFinite) ||
            b[0] >= b[2] ||
            b[1] >= b[3],
        ),
    )
  )
    throw Error("invalid text ranges");
  const problems = new Set();
  function inspect(nodes, label, every = false) {
    const causes = nodes.map((node) => {
      const reasons = new Set();
      for (const [l, t, r, b] of node.boxes) {
        if (l < 0 || t < 0 || r > 1440 || b > 900) reasons.add("超出視窗");
        if (
          layout.some(
            (other) =>
              other !== node &&
              other.boxes.some(
                ([x, y, u, v]) => x < r && u > l && y < b && v > t,
              ),
          )
        )
          reasons.add("重疊");
      }
      return reasons;
    });
    if (!every && causes.some((c) => !c.size)) return;
    if (!nodes.length) problems.add("無文字範圍：" + label);
    for (const cause of causes)
      for (const reason of cause) problems.add(reason + "：" + label);
  }
  const panel = layout.filter((n) => n.target);
  const policy = ["draft", "returned", "effective"].includes(state);
  function token(value, label = value) {
    if (value && row.text.includes(value))
      inspect(
        panel.filter((n) => (!policy || n.field) && n.value.includes(value)),
        label,
      );
  }
  for (const word of texts[state]) token(word);
  if (policy) {
    for (const key of [
      "版本與期間",
      "衰減與品質",
      "state",
      "base_pool_rate",
      ...(state === "returned" ? ["補正事項"] : []),
    ])
      inspect(
        panel.filter((n) => n.field === key),
        key,
        true,
      );
    token(row.seed.policy, "政策識別");
    token(result.decision_evidence_asset_id, "核定依據");
    if (state !== "effective") token("未核定");
  } else if (state === "comparison") token(result.delta?.amount, "差額");
  else if (state === "unknown") token(row.seed.ref, "原支付識別");
  else if (state === "refund") {
    token(row.seed.batch, "原批次識別");
    for (const item of result.items || []) {
      token(item.original_entry_id, "原分錄識別");
      token(item.proposed_adjustment?.amount, "追調金額");
    }
  } else if (["preview", "dispute"].includes(state)) {
    for (const line of result.lines || []) {
      token(line.recognition_id, "認列識別");
      if (state === "preview") {
        token(line.contract_id, "原契約");
        token(line.salesperson_id, "促成者");
      }
    }
  }
  return [...problems].sort();
}

export function check(row) {
  const { case: s, seed: d, text, requests: r } = row;
  const missing = texts[s].filter((t) => !text.includes(t));
  const need = (ok, label) => {
    if (!ok) missing.push(label);
  };
  need(row.identity === roles(s), "工作身分");
  const first = r[0];
  if (!first) return [...missing, "沒有正式請求"];
  const path = "/api/v1/commissions/";
  const body = JSON.parse(first.body || "{}");
  const result = JSON.parse(first.result);
  need(r.length === (s === "unknown" ? 2 : s === "refund" ? 5 : 1), "請求次數");
  if (isTrial(s)) {
    need(
      first.path === path + "previews" &&
        first.method === "POST" &&
        first.headers["idempotency-key"] &&
        body.policy_id === d.policy &&
        body.period_start === d.start &&
        body.period_end === d.end,
      "試算契約",
    );
    need(first.status === (s === "denied" ? 403 : 201), "試算回應");
    if (s === "denied") need(!text.includes("control_total"), "禁止洩漏");
    else if (s === "comparison") {
      need(
        body.compare_policy_id === d.other &&
          d.other !== d.policy &&
          result.basis_sha256 &&
          result.a?.basis_sha256 === result.basis_sha256 &&
          result.b?.basis_sha256 === result.basis_sha256 &&
          result.snapshot?.rows?.length > 0 &&
          Number.isFinite(Number(result.delta?.amount)) &&
          Number(result.delta.amount) !== 0 &&
          text.includes(result.delta.amount) &&
          result.live_payable === false,
        "同源差額",
      );
    } else {
      need(
        result.lines?.some(
          (l) =>
            l.recognition_id &&
            text.includes(l.recognition_id) &&
            (s === "dispute"
              ? l.hold_reasons?.includes("attribution_disputed")
              : l.hold_reasons?.length === 0),
        ) && result.live_payable === false,
        "認列與保留",
      );
      if (s === "preview") {
        need(
          result.lines?.some(
            (l) =>
              l.policy_id === d.policy &&
              l.contract_id &&
              l.salesperson_id &&
              text.includes(l.contract_id) &&
              text.includes(l.salesperson_id),
          ),
          "實際促成者與原契約",
        );
      }
    }
  } else {
    need(first.method === "GET" && first.status === 200, "讀取原件");
    if (s === "refund") {
      const reads = [first, r[2], r[4]];
      const writes = [r[1], r[3]];
      need(
        reads.every(
          (q, i) =>
            q?.method === "GET" &&
            q.path === path + "refunds/" + d.refund + "/trace" &&
            q.status === 200 &&
            q.after.adjustments === i &&
            JSON.parse(q.result).items?.filter((x) => x.adjustment).length ===
              i,
        ),
        "原批次查回順序",
      );
      need(
        result.items?.length === 2 &&
          new Set(result.items.map((x) => x.original_entry_id)).size === 2 &&
          result.items
            .map((x) => x.proposed_adjustment.amount)
            .sort()
            .join(",") === "-15,-35" &&
          new Set(writes.map((q) => q?.headers?.["idempotency-key"])).size ===
            2 &&
          writes.every((q, i) => {
            if (
              q?.method !== "POST" ||
              q.path !== path + "adjustments" ||
              !q.headers["idempotency-key"] ||
              q.status !== 201
            )
              return false;
            const command = JSON.parse(q.body),
              created = JSON.parse(q.result);
            const x = result.items.find(
              (item) => item.original_entry_id === command.original_entry_id,
            );
            const saved = JSON.parse(reads[2].result).items.find(
              (item) => item.original_entry_id === command.original_entry_id,
            );
            return (
              x &&
              saved?.adjustment?.id === created.id &&
              created.id &&
              created.payroll_offset_allowed === false &&
              created.original_recipient_id === x.original_recipient_id &&
              created.original_payout_batch_id === d.batch &&
              command.refund_id === d.refund &&
              command.evidence_asset_id === d.receipt &&
              command.attributable_recognition_id === x.recognition_id &&
              command.adjustment_amount.amount ===
                x.proposed_adjustment.amount &&
              command.adjustment_amount.currency === "TWD" &&
              q.after.adjustments === i + 1 &&
              saved.original_policy_id === d.policy &&
              saved.original_payout_batch_id === d.batch &&
              text.includes(d.batch) &&
              text.includes(x.original_entry_id) &&
              text.includes(x.proposed_adjustment.amount)
            );
          }),
        "原批次追調",
      );
    } else if (s === "unknown") {
      const lookup = r[1];
      need(
        first.path === path + "payout-batches/" + d.batch &&
          result.external_batch_ref === d.ref &&
          result.state === "reconciliation_required" &&
          text.includes(d.ref),
        "顯示原支付識別",
      );
      need(
        row.blocked &&
          lookup?.path === first.path + "/status-lookup" &&
          lookup.method === "POST" &&
          lookup.headers["idempotency-key"] &&
          lookup.status === 200 &&
          JSON.parse(lookup.body).external_batch_ref === d.ref &&
          JSON.parse(lookup.result).lines?.length > 0 &&
          JSON.parse(lookup.result).lines.every((l) => l.result === "paid") &&
          row.restored?.includes("paid"),
        "只查原件並恢復",
      );
    } else {
      need(
        first.path === path + "policies/" + d.policy &&
          result.id === d.policy &&
          text.includes(d.policy) &&
          result.state ===
            { draft: "draft", returned: "returned", effective: "approved" }[
              s
            ] &&
          text.includes("v" + result.policy_version),
        "政策版本",
      );
      if (s === "returned")
        need(
          d.revision && result.decision_gaps?.some((g) => text.includes(g)),
          "具體補正缺項",
        );
      if (s === "effective")
        need(
          result.decision_evidence_asset_id &&
            text.includes(result.decision_evidence_asset_id) &&
            text.includes(result.effective_from),
          "核定依據",
        );
    }
  }
  return [...missing, ...readability(row, result)];
}

export function recordFailure(row, error, productFailure) {
  row.error = String(error);
  row.productFailure = productFailure === true;
}

async function capture(browser, meta, folder, python, script) {
  const s = meta.case;
  const row = { ...meta, version: browser.version(), requests: [], text: "" };
  const child = spawn(python, [script, "bridge", s], {
    stdio: ["pipe", "pipe", "inherit"],
  });
  const exit = once(child, "exit");
  const lines = createInterface({ input: child.stdout })[
    Symbol.asyncIterator
  ]();
  const next = async () => JSON.parse((await lines.next()).value);
  const page = await browser.newPage({
    viewport: { width: 1440, height: 900 },
    locale: "zh-TW",
    timezoneId: "UTC",
    serviceWorkers: "block",
  });
  const png = join(folder, s + ".png");
  let shot = false;
  try {
    await page.clock.setFixedTime(new Date(meta.clock));
    page.setDefaultTimeout(5000);
    const setup = await next();
    row.setup = setup.setup;
    row.seed = setup.seed;
    if (setup.error) recordFailure(row, setup.error, setup.productFailure);
    const d = row.seed;
    const origin = "https://bonus.invalid";
    await page.route("**/*", async (route) => {
      const req = route.request(),
        url = new URL(req.url());
      try {
        if (url.origin !== origin) return await route.abort();
        if (
          url.pathname === "/admin/" ||
          /^\/admin\/assets\/[\w.-]+$/.test(url.pathname)
        ) {
          return await route.fulfill({
            path: resolve(
              "apps/admin/dist",
              url.pathname === "/admin/" ? "index.html" : url.pathname.slice(7),
            ),
          });
        }
        const headers = req.headers();
        child.stdin.write(
          JSON.stringify({
            method: req.method(),
            url: url.pathname + url.search,
            headers,
            content: req.postData(),
          }) + "\n",
        );
        const reply = await next();
        if (url.pathname.includes("/commissions/")) row.requests.push(reply);
        await route.fulfill({
          status: reply.status,
          headers: reply.responseHeaders,
          contentType: "application/json",
          body: reply.result,
        });
      } catch (err) {
        row.transport = String(err);
        await route.abort().catch(() => {});
      }
    });
    await page.goto(origin + "/admin/#/commissions");
    const identity = page.locator(".identity select");
    await identity.selectOption(roles(s));
    row.identity = await identity.inputValue();
    await page.getByRole("heading", { name: "獎金政策、試算與月結" }).waitFor();
    if (setup.error) return;
    const region = isTrial(s)
      ? "preview"
      : s === "refund"
        ? "adjustment"
        : s === "unknown"
          ? "payout"
          : "policy";
    const panel = page.locator(
      'section[aria-labelledby="m12-' + region + '-title"]',
    );
    const click = (name) =>
      panel.getByRole("button", { name, exact: true }).click();
    const fill = (label, value, root = page) =>
      root.getByLabel(label).fill(value);
    if (isTrial(s)) {
      const form = page.getByRole("form", { name: "執行試算" });
      await fill("policy_id", d.policy, form);
      await fill("期間起", d.start, form);
      await fill("期間迄", d.end, form);
      const cutoff = new Date(Math.ceil(Date.parse(d.cutoff) / 60000) * 60000);
      await fill("收入截止時間", cutoff.toISOString().slice(0, 16), form);
      if (d.other) await fill("政策 B", d.other, form);
      await click(d.other ? "執行 A/B 並排試算" : "試算 A");
    } else if (s === "refund") {
      await fill("原退款編號", d.refund);
      await click("查原發放與追調");
      for (let i = 0; i < 2; i++) {
        await panel
          .getByRole("button", { name: "帶入原分錄", exact: true })
          .first()
          .click();
        await fill("理由代碼", "late_refund_clawback", panel);
        await fill("證據 asset id", d.receipt, panel);
        await click("建立調整");
        await panel.getByText("調整已建立。", { exact: true }).waitFor();
        await click("查原發放與追調");
      }
      await panel
        .getByText(/已追調/)
        .nth(1)
        .waitFor();
    } else if (s === "unknown") {
      await fill("查詢既有批次", d.batch);
      await click("查詢");
    } else {
      await page
        .getByRole("form", { name: "查詢政策" })
        .locator("input")
        .fill(d.policy);
      await click("查詢政策");
    }
    const target = panel.getByText(texts[s][0], { exact: false }).first();
    await target.waitFor();
    await target.evaluate((el) => el.scrollIntoView({ block: "center" }));
    await page.evaluate(() => document.fonts.ready);
    row.text = await panel.innerText();
    row.layout = await panel.evaluate(measure);
    await page.screenshot({ path: png });
    shot = true;
    if (s === "unknown") {
      row.blocked = await panel
        .getByRole("button", { name: /建立批次/ })
        .isDisabled();
      await click("查原發放");
      await panel
        .getByText(/· paid/)
        .first()
        .waitFor();
      row.restored = await panel.innerText();
    }
  } catch (err) {
    recordFailure(row, err, err.name === "TimeoutError" && !!row.seed);
  } finally {
    if (!shot) {
      row.text = await page.locator("body").innerText();
      row.layout = await page.locator("body").evaluate(measure);
      await page.screenshot({ path: png });
    }
    row.png = createHash("sha256").update(readFileSync(png)).digest("hex");
    row.locale = await page.evaluate(() => [
      document.documentElement.lang,
      navigator.language,
    ]);
    await page.close();
    child.stdin.end();
    const [code] = await exit;
    if (code !== 0 || row.transport) {
      recordFailure(row, row.transport || "bridge exit " + code, false);
    }
    writeFileSync(join(folder, s + ".json"), JSON.stringify(row, null, 2));
  }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  if (process.argv[2] === "verify") {
    for (const file of process.argv.slice(3))
      console.log(JSON.stringify(check(JSON.parse(readFileSync(file)))));
  } else {
    const [, , folder, raw, python, script, ...states] = process.argv;
    const meta = JSON.parse(raw);
    const { chromium } = createRequire(
      new URL("../../apps/admin/package.json", import.meta.url),
    )("playwright");
    const browser = await chromium.launch({ channel: meta.browser });
    try {
      for (const state of states) {
        try {
          await capture(
            browser,
            { ...meta, case: state },
            folder,
            python,
            script,
          );
        } catch (err) {
          console.error(state, err);
          process.exitCode = 1;
        }
      }
    } finally {
      await browser.close();
    }
  }
}
