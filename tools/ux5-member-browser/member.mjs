import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

const hash = bytes => createHash("sha256").update(bytes).digest("hex");
const viewport = { width: 1440, height: 900 };
const list = "/api/v1/member-portfolio-workspaces";
const consent = ["member_portfolio_analysis", "member_execution_reporting"];
const reason = "合成持倉時點需重新確認";
const difference = "合成成交疑似重複";
const correction = "已向來源核對新快照";
const privacy = "會員明示申請刪除可刪歷史資料";

export function checkAdoption(headers, body, version) {
  assert.equal(headers["if-match"], '"' + version + '"');
  assert.ok(headers["idempotency-key"]?.trim());
  assert.deepEqual(body, { adoption: "adopted", executed_at: null });
}

// Validate before continuing the route. No free-form mutation, signature or publication endpoint.
export function checkCommand(name, path, headers, body, version, s) {
  const root = list + "/" + s.contract;
  const decision = "/decisions/" + s.decision;
  const source = { source_snapshot_id: s.source, advisor_id: s.advisor };
  const auth = scopes => ({ scopes, policy_version: s.policy_version, policy_sha256: s.policy_sha256 });
  const commands = {
    grant: ["/authorization", auth(consent)],
    withdraw: ["/authorization", auth([])],
    privacy: ["/privacy-requests", { kind: "delete", reason: privacy }],
    create: ["/reference-requests", { advisor_id: s.advisor }],
    lost: ["/reference-requests", { advisor_id: s.advisor }],
    reconcile: ["/reference-requests/" + s.request + "/reconcile", {}],
    bind: ["/portfolio", source],
    resolve: ["/portfolio", { ...source, conflict_resolution_reason: correction }],
    update: ["/data-requests", { reason, source_snapshot_id: s.snapshot }],
    clarify: ["/data-requests", { reason: "退回資料釐清：來源矛盾待確認", source_snapshot_id: s.snapshot }],
    adopt: [decision + "/adoption-reports", { adoption: "adopted", executed_at: null }],
    selfReport: [decision + "/adoption-reports", { adoption: "adopted", executed_at: s.execution }],
    difference: [decision + "/discrepancies", { reason: difference, evidence_ref: s.evidence, evidence_version: 1 }],
  };
  assert.ok(Object.hasOwn(commands, name));
  const [suffix, expected] = commands[name];
  assert.equal(path, root + suffix);
  assert.equal(headers["if-match"], '"' + version + '"');
  assert.ok(headers["idempotency-key"]?.trim());
  assert.deepEqual(body, expected);
  if (name === "adopt") checkAdoption(headers, body, version);
}

export function checkOutcome(name, result, s) {
  assert.equal(result.decision_id, s.decision);
  const commercial = ["commercial", "purposeDenied"].includes(name);
  assert.equal(result.purpose, commercial ? "internal_business_analysis" : "service");
  if (commercial) {
    assert.equal(result.adoption_status, "unknown");
    assert.equal(result.execution_status, "unknown");
  }
  if (["unknown", "unverified", "purposeDenied"].includes(name)) {
    assert.equal(result.unavailable, "access_denied");
    if (!commercial) {
      assert.equal(result.adoption_status, "adopted");
      assert.equal(result.execution_status, name === "unknown" ? "unknown" : "member_reported");
    }
    for (const field of ["verified_execution", "net_profit_minor", "member_return_bps", "evidence_ref"])
      assert.equal(result[field], null);
    return "沒有權限查閱此成交證據";
  }
  assert.equal(result.verified_execution, true);
  assert.equal(result.unavailable, null);
  assert.equal(result.source_kind, "verified_member_statement");
  assert.ok(result.period_start && result.period_end && result.observed_at && result.method);
  assert.equal(result.version, ["corrected", "completed"].includes(name) ? 2 : 1);
  if (name === "incomplete") {
    assert.deepEqual(result.gaps, ["cash_flow", "costs"]);
    assert.equal(result.net_profit_minor, null);
    assert.equal(result.member_return_bps, null);
    return "缺資料，不顯示精準總獲利";
  }
  assert.deepEqual(result.gaps, []);
  assert.equal(result.currency, "TWD");
  assert.equal(result.net_profit_minor, name === "corrected" ? -600 : 700);
  if (name === "corrected") {
    assert.equal(result.original_net_profit_minor, 700);
    assert.equal(result.previous_version, 1);
    assert.equal(result.change_minor, -1300);
    assert.equal(result.correction_reason, "valuation_adjusted");
    return "原版與更正版對照";
  }
  if (name === "completed") assert.equal(result.previous_version, 1);
  if (name === "verified") {
    assert.equal(result.model_reference.kind, "model");
    assert.equal(result.pool_reference.kind, "pool");
    assert.equal(result.return_method_status, "TBD");
    assert.equal(result.member_return_bps, null);
    return "模型與投資公司 pool 參照（與本人實績分欄）";
  }
  return "TWD 7.00";
}

export function privateRow(data, s) {
  assert.equal(data.contract_id, s.contract);
  assert.equal(data.customer_id, s.customer);
  assert.equal(data.portfolio.source_snapshot_id, s.snapshot);
  assert.equal(data.decisions.length, 1);
  const [row] = data.decisions;
  assert.equal(row.decision_id, s.decision);
  assert.equal(row.report_version_id, s.report);
  assert.equal(row.publication_id, s.publication);
  return row;
}

export async function inspectEmpty(panel, name, s, current) {
  const empty = panel.getByText("目前沒有可檢視的親帶契約。", { exact: true });
  await empty.waitFor();
  const withdrawal = 'section[aria-labelledby="member-withdrawal-heading"]';
  if (name === "noService") {
    const retained = panel.locator(withdrawal + " li p")
      .filter({ hasText: `契約 ${s.contract} · 授權第 ${s.authorization_version} 版` });
    await retained.waitFor();
    current.withdrawal = await retained.innerText();
    const revoke = panel.locator(withdrawal + " li button").filter({ hasText: "撤回這筆授權" });
    await revoke.waitFor();
    assert.ok(await revoke.isEnabled());
    assert.equal(await panel.locator(".member-table, .member-back, .member-decision").count(), 0);
    return empty;
  }
  assert.equal(name, "denied");
  await panel.locator(withdrawal + " p").filter({ hasText: "本頁清單未列出可撤回的資料授權" }).waitFor();
  const shown = await panel.innerText();
  for (const id of [s.contract, s.decision, s.snapshot, s.report].filter(Boolean))
    assert.ok(!shown.includes(id));
  return empty;
}

export async function sourceLabel(page, state) {
  const labels = { changed: "來源綁定已變更", expired: "來源已過期", withdrawn: "來源已撤銷" };
  assert.ok(Object.hasOwn(labels, state), "expected a blocked source");
  const target = page.locator('.decision-detail [aria-label="來源現況與對客影響"] dd')
    .filter({ hasText: labels[state] });
  await target.waitFor();
  return target;
}

export function checkComparison(shown, s) {
  for (const value of [s.revision_base.external_id, s.revision_result.external_id,
    "修訂狀態：completed", "重大差異，待人工接受", ...s.diff_summary])
    assert.ok(shown.includes(value), "missing original, revision or diff");
}

export async function inspectResearch(page, name, s, current) {
  const data = current.request.result;
  if (name === "researchDenied") {
    assert.equal(current.request.status, 403);
    assert.equal(data.code, "DECISION_ACCESS_DENIED");
    const denied = page.locator('.decision-detail [data-state="denied"][role="alert"]');
    await denied.waitFor();
    const message = await denied.innerText();
    assert.ok(message.includes("需要有效研究職務及其授權範圍。") && message.includes("請洽授權人員接手。"));
    assert.ok(data.correlation_id && message.includes(data.correlation_id));
    const shown = await page.locator("body").innerText();
    for (const id of [s.snapshot, s.customer, s.decision])
      assert.ok(!shown.includes(id) && !JSON.stringify(data).includes(id));
    assert.equal(await page.locator(".decision-detail .decision-command, .decision-detail .decision-facts").count(), 0);
    return denied;
  }
  assert.equal(current.request.status, 200);
  assert.equal(data.id, s.case);
  assert.equal(data.event.event_id, s.decision);
  assert.equal(data.member_binding.customer_id, s.customer);
  assert.equal(data.member_binding.profile_version, s.profile);
  if (name === "unsupported") {
    assert.deepEqual(data.formal_research, []);
    assert.ok(data.allowed_actions.includes("supplement"));
    assert.equal(await page.locator('.decision-command select option[value="link_research"]').count(), 0);
    await page.getByLabel("選擇操作").selectOption("supplement");
    await page.getByLabel("操作原因").fill("原報告方向或假設已不適用，需補足個別分析");
    await page.getByText(/目前沒有完整支持本次決策的正式研究/).waitFor();
    const excluded = current.source.result.excluded_research.find(row => row.report_version_id === s.shared_report);
    assert.ok(excluded?.reasons.includes("方向與本次決策相反"), "missing excluded research");
    await page.getByText(/同標的但不適用的報告/).waitFor();
    return page.locator(".decision-detail details[open] li")
      .filter({ hasText: excluded.title + " v" + excluded.version_number + "：方向與本次決策相反" });
  }
  if (name === "changed") {
    const target = await sourceLabel(page, current.source.result.source.state);
    assert.ok(!data.allowed_actions.includes("supplement") && !data.allowed_actions.includes("link_research"),
      "stale decision still offers research handoff");
    assert.equal(await page.locator('.decision-command option[value="supplement"], .decision-command option[value="link_research"]').count(), 0);
    return target;
  }
  if (name === "revision") {
    assert.ok(s.revision && s.review && data.review_case_id === s.review);
    assert.equal(data.candidate_id, s.revision_base.external_id);
    // S10.1 must actually surface the M06 comparison for this decision.
    const compare = page.locator('.decision-detail [aria-labelledby="revision-compare-title"]');
    await compare.waitFor();
    checkComparison(await compare.innerText(), s);
    return compare;
  }
  assert.equal(data.member_binding.source_snapshot_id, s.snapshot);
  if (name === "snapshot") {
    await page.getByText("會員資料快照", { exact: true }).waitFor();
    return page.locator("dd").filter({ hasText: s.snapshot });
  }
  assert.equal(name, "supported");
  return inspectSupported(page, s, data);
}

export async function inspectSupported(page, s, data) {
  const report = data.formal_research.find(r => r.report_version_id === s.shared_report);
  assert.ok(report?.support?.direction === "long" && report.support.supported_decision_types.includes(data.event.decision_type),
    "missing applicable shared version");
  assert.ok(data.allowed_actions.includes("link_research"));
  await page.getByLabel("選擇操作").selectOption("link_research");
  await page.getByLabel("正式研究版本").selectOption(s.shared_report);
  await page.locator('.decision-detail a[href="#/report-versions/' + s.shared_report + '/sign"]').waitFor();
  return page.getByText(/引用不代表已簽署本次決策/);
}

export function fallbackTargets(step, { page, panel, drawer, card }) {
  const candidates = [];
  if (step.screen === "S10.1") {
    if (step.name === "snapshot" || step.name === "supported") {
      candidates.push(page.locator(".decision-detail .decision-facts"));
    } else if (step.name === "changed" || step.name === "unsupported") {
      candidates.push(page.locator('.decision-detail [aria-label="來源現況與對客影響"]'));
    }
    candidates.push(page.locator(".decision-detail"));
  } else if (step.screen === "S10.2") {
    candidates.push(card, panel);
  } else if (step.screen === "S09.2") {
    candidates.push(drawer, panel);
  } else {
    candidates.push(panel);
  }
  candidates.push(page.locator("main"), page.locator("body"));
  return candidates;
}

export async function collectObservation(target, fallbacks, { page, folder, file, current, mask }) {
  let chosen = null;
  if (target) {
    await target.waitFor();
    chosen = target;
  } else {
    for (const candidate of fallbacks) {
      const locator = typeof candidate.first === "function" ? candidate.first() : candidate;
      const visible = await locator.waitFor({ state: "visible", timeout: 2000 }).then(() => true, () => false);
      if (visible) {
        chosen = locator;
        break;
      }
    }
  }
  if (chosen) {
    await chosen.evaluate(el => {
      const block = el.getBoundingClientRect().height > window.innerHeight * 0.85 ? "start" : "center";
      el.scrollIntoView({ block });
    }).catch(err => {
      if (target) throw err;
    });
    const visible = await chosen.evaluate(el => {
      const value = el.innerText;
      return /[一-鿿]/u.test(value) ? value : (el.parentElement?.innerText ?? value);
    }).catch(err => {
      if (target) throw err;
      return null;
    });
    if (typeof visible === "string" && visible.trim()) current.visible = visible;
  }
  const bytes = await page.screenshot({
    path: join(folder, file),
    mask,
    animations: "disabled",
  }).catch(() => null);
  if (bytes) Object.assign(current, { image: file, sha256: hash(bytes) });
  return Boolean(bytes);
}

async function original(response) {
  const req = response.request();
  const bytes = await response.body();
  const result = JSON.parse(bytes);
  const record = { method: req.method(), path: req.url().slice(new URL(req.url()).origin.length),
    status: response.status(), correlation: await response.headerValue("x-correlation-id"),
    response_sha256: hash(JSON.stringify(result)), version: result.version, result };
  if (req.method() === "POST") {
    const headers = await req.allHeaders();
    Object.assign(record, { body: req.postDataJSON(), if_match: headers["if-match"],
      key_sha256: hash(headers["idempotency-key"]) });
  }
  return record;
}

async function journey(page, origin, folder, { binding, case_id, steps, sample: s }, browserInfo) {
  const base = list + "/" + s.contract;
  const panel = page.getByRole("region", { name: "會員專屬 Portfolio", exact: true });
  const drawer = panel.locator(".member-drawer");
  const card = panel.locator(".member-decision").filter({ hasText: s.decision ?? "無決策" });
  const identity = page.locator(".identity select");
  const button = (name, scope = panel) => scope.getByRole("button", { name, exact: true });
  const text = (label, scope = panel) => scope.getByText(label, { exact: true });
  const wait = (path, method = "GET") => page.waitForResponse(res =>
    res.url() === origin + path && res.request().method() === method);
  const unexpected = [];
  let current, version = s.current, previous;
  page.on("pageerror", error => unexpected.push(error.name));
  await page.context().route("**/*", async route => {
    const req = route.request();
    try {
      const url = new URL(req.url());
      assert.equal(url.origin, origin);
      if (req.method() !== "GET") {
        assert.equal(req.method(), "POST");
        assert.equal(current.method, "POST");
        assert.equal(++current.writes, 1);
        checkCommand(current.step, url.pathname + url.search, await req.allHeaders(), req.postDataJSON(), version, s);
      }
    } catch {
      unexpected.push("blocked request");
      return route.abort();
    }
    return route.continue();
  });
  await page.context().routeWebSocket("**/*", ws => {
    unexpected.push("blocked websocket");
    return ws.close();
  });

  async function open(step) {
    const research = step.screen === "S10.1";
    const route = research ? "#/research/candidates/decision-inbox?case=" + s.case : "#/entitlements";
    const endpoint = research ? "/api/v1/decision-cases/" + s.case : list;
    const switchUser = previous && step.role !== previous && ["denied", "recovered"].includes(step.name);
    const [response] = await Promise.all([wait(endpoint), switchUser ? identity.selectOption(step.role)
      : page.goto(origin + "/admin/?as=" + step.role + "&probe=" + step.name + route)]);
    current.route = new URL(page.url()).hash;
    current.request = await original(response);
    assert.equal(current.route, route);
    assert.equal(await identity.inputValue(), step.role);
    current.role = await identity.inputValue();
    current.locale = await page.evaluate(() => navigator.language);
    current.language = await page.evaluate(() => document.documentElement.lang);
    current.viewport = Object.values(page.viewportSize());
    previous = step.role;
    if (research) return current.request.result;
    assert.equal(response.status(), 200);
    if (["denied", "noService"].includes(step.name)) {
      assert.deepEqual(current.request.result.items, []);
      return null;
    }
    const [detail] = await Promise.all([wait(base), button(s.contract).click()]);
    current.request = await original(detail);
    assert.equal(detail.status(), 200);
    const data = current.request.result;
    assert.equal(data.version, version);
    assert.equal(data.contract_id, s.contract);
    await panel.getByRole("heading", { name: "契約 " + s.contract, exact: true }).waitFor();
    await panel.getByText(new RegExp("工作區版本 " + version + "$")).waitFor();
    return data;
  }

  async function showDrawer() {
    if (!await drawer.isVisible()) await button("檢視啟用條件").click();
    await drawer.getByRole("heading", { name: "專屬服務啟用與授權變更抽屜" }).waitFor();
    await drawer.getByText(/無券商密碼、無交易執行權限/).waitFor();
    await drawer.getByText(/政策 待核定/).waitFor();
  }

  async function outcome(name) {
    const commercial = ["commercial", "purposeDenied"].includes(name);
    const path = base + "/decisions/" + s.decision + "/execution-outcome"
      + (commercial ? "?purpose=internal_business_analysis" : "");
    const [response] = await Promise.all([wait(path), button(commercial
      ? "檢視商業分析實績" : "檢視實績證據・決策 " + s.decision, card).click()]);
    current.request = await original(response);
    assert.equal(response.status(), 200);
    const result = current.request.result;
    const expected = checkOutcome(name, result, s);
    if (name === "unknown" || name === "unverified") {
      await text(name === "unknown" ? "已採納・執行狀態未知" : "已採納・會員已回報執行", card).waitFor();
    }
    if (name === "corrected") {
      await text("TWD -6.00", card).waitFor();
      await text("TWD 7.00", card).waitFor();
      await text("TWD -13.00", card).waitFor();
    }
    if (name === "verified") {
      assert.equal(await text("本人期間報酬率", card).count(), 0);
      await text("TWD 7.00", card).waitFor();
    }
    if (name === "incomplete") await card.getByText(/缺入出金、歷史成本/).waitFor();
    return text(expected, card);
  }

  async function submit(step, data) {
    const name = step.name;
    let control;
    switch (name) {
      case "grant":
        await panel.getByLabel("同時允許本人回報採納與執行狀態").check();
        assert.ok(!await panel.getByLabel(/另行同意內部商業分析用途/).isChecked());
        control = button("確認授權用途"); break;
      case "create": case "lost":
        await showDrawer();
        await drawer.getByLabel("負責分析師 ID").fill(s.advisor);
        control = button("確認資料並申請參照", drawer); break;
      case "reconcile":
        await showDrawer();
        assert.equal(data.reference_requests.at(-1).id, s.request);
        control = button("查原建立結果", drawer); break;
      case "bind": case "resolve":
        await panel.getByLabel("已驗證來源快照 ID").fill(s.source);
        await panel.getByLabel("指派顧問 ID").fill(s.advisor);
        if (name === "resolve") await panel.getByLabel("解除來源矛盾核定理由").fill(correction);
        control = button(name === "bind" ? "儲存來源與 Agent 關聯" : "核定解除矛盾並關聯來源"); break;
      case "update":
        await panel.getByLabel("請求資料更新原因").fill(reason);
        control = button("請求資料更新"); break;
      case "clarify":
        await showDrawer();
        control = button("退回資料釐清", drawer); break;
      case "withdraw": control = button("撤回資料授權"); break;
      case "privacy":
        await panel.getByLabel(/提出刪除歷史資料權利請求原因/).fill(privacy);
        control = button("提出刪除資料請求"); break;
      case "selfReport": case "adopt":
        privateRow(data, s);
        assert.ok(data.allowed_actions.includes("report_member_portfolio_adoption"));
        await card.getByLabel("採納結果").selectOption("adopted");
        if (name === "selfReport") await card.getByLabel(/本人執行時間/).fill(s.local_time);
        control = button("送出本人回報", card); break;
      case "difference":
        await (await outcome("verified")).waitFor();
        await card.getByLabel("資料差異說明").fill(difference);
        control = button("提出資料差異", card); break;
      default: assert.fail("unplanned command");
    }
    const path = step.path.replace(/\{(\w+)\}/g, (_, k) => s[k]);
    const refresh = wait(base).catch(() => null);
    const [response] = await Promise.all([wait(path, "POST"), control.click()]);
    current.request = await original(response);
    assert.equal(response.status(), 200);
    assert.equal(current.request.result.contract_id, s.contract);
    const next = version + (name === "create" ? 2 : 1);
    assert.equal(current.request.version, next);
    current.readback = await original(await refresh);
    assert.equal(current.readback.status, 200);
    const after = current.readback.result;
    assert.equal(after.version, next);
    assert.equal(after.contract_id, s.contract);
    await panel.getByText(new RegExp("工作區版本 " + next + "$")).waitFor();
    current.after = version = next;
    if (step.screen === "S09.2") await showDrawer();
    switch (name) {
      case "grant":
        assert.deepEqual([...after.authorization.scopes].sort(), [...consent].sort());
        return panel.getByText(/^待主管關聯來源與 Agent・工作區版本/);
      case "lost":
        assert.equal(after.status, "mapping_pending");
        assert.equal(after.reference_requests.at(-1).id, current.request.result.adoption_report_id);
        return text("映射待查");
      case "create": case "reconcile":
        assert.equal(after.status, "reference_confirmed");
        assert.equal(after.reference_requests.at(-1).id, name === "create"
          ? current.request.result.adoption_report_id : s.request);
        return drawer.getByText(/外部參照已確認，待關聯來源並確認啟用/);
      case "bind": case "resolve":
        assert.equal(after.portfolio.source_snapshot_id, s.source);
        assert.equal(after.portfolio.advisor_id, s.advisor);
        assert.equal(after.status, "active");
        return text("專屬投組可使用・工作區版本 " + next);
      case "update": case "clarify":
        assert.equal(after.data_requests.at(-1).status, "requested");
        assert.equal(after.data_requests.at(-1).reason, current.request.body.reason);
        return panel.getByText(/・requested/);
      case "withdraw":
        assert.deepEqual(after.authorization.scopes, []);
        assert.deepEqual(after.decisions, []);
        return text("尚無有效用途授權");
      case "privacy":
        assert.ok(current.request.result.adoption_report_id);
        return panel.getByText(/提出刪除歷史資料請求.*已儲存/);
      case "difference":
        assert.equal(after.discrepancies.at(-1).reason, difference);
        return panel.getByText(/合成成交疑似重複・open/);
      default:
        assert.equal(privateRow(after, s).adoption_status, "adopted");
        return text(name === "adopt" ? "已採納・執行狀態未知" : "已採納・會員已回報執行", card);
    }
  }

  async function inspect(step, data) {
    const name = step.name;
    if (step.method === "POST") return submit(step, data);
    if (step.path.includes("execution-outcome")) {
      privateRow(data, s);
      return outcome(name);
    }
    if (step.screen === "S10.1") {
      if (name === "unsupported" || name === "changed") {
        const statusPath = "/api/v1/decision-cases/" + s.case + "/source-status";
        await page.locator('.decision-detail [aria-label="來源現況與對客影響"] dd').first().waitFor();
        const [response] = await Promise.all([wait(statusPath),
          page.getByRole("button", { name: "重新查詢來源現況" }).click()]);
        current.source = await original(response);
        assert.equal(response.status(), 200);
        assert.equal(current.source.result.decision_case_id, s.case);
        assert.equal(current.source.result.case_version, data.version);
      }
      return inspectResearch(page, name, s, current);
    }
    if (name === "restricted") await button("檢視／限制資料使用").click();
    if (step.screen === "S09.2") await showDrawer();
    switch (name) {
      case "contract":
        assert.equal(data.portfolio, null);
        assert.deepEqual(data.decisions, []);
        assert.deepEqual(data.source_history, []);
        return text("契約 " + s.contract);
      case "active": {
        assert.equal(data.status, "active");
        assert.equal(data.portfolio.source_snapshot_id, s.source);
        await text(data.portfolio.agent_ref).waitFor();
        const asOf = panel.locator("dt").filter({ hasText: /^資料時點$/ }).locator("+ dd");
        await asOf.waitFor();
        assert.equal((await asOf.innerText()).trim(), data.portfolio.source_as_of);
        return text("專屬投組可使用・工作區版本 " + version);
      }
      case "unmapped":
        assert.equal(data.status, "source_required");
        await button("確認資料並申請參照", drawer).waitFor();
        return text("尚未申請參照", drawer);
      case "insufficient":
        assert.equal(data.status, "authorization_required");
        assert.equal(await button("確認資料並申請參照").count(), 0);
        return text("授權不足", drawer);
      case "pending":
        assert.equal(data.status, "mapping_pending");
        assert.equal(await button("確認資料並申請參照").count(), 0);
        await button("查原建立結果", drawer).waitFor();
        await panel.getByText(new RegExp("原建立請求 " + s.request)).waitFor();
        return text("建立結果未知", drawer);
      case "sourceNeeded":
        assert.equal(data.status, "source_required");
        return panel.getByText(/^待主管關聯來源與 Agent・工作區版本/);
      case "freshBlocked":
        assert.equal(data.fresh_source_notice.usable, false);
        assert.equal(data.status, "authorization_required");
        return text("資料新鮮但使用權限不足");
      case "stale": {
        assert.equal(data.status, "source_stale");
        assert.equal(data.portfolio.source_snapshot_id, s.snapshot);
        assert.deepEqual(data.decisions, []);
        const asOf = panel.locator("dt").filter({ hasText: /^資料時點$/ }).locator("+ dd");
        await asOf.waitFor();
        assert.equal((await asOf.innerText()).trim(), data.portfolio.source_as_of);
        return text("來源已到期，待更新・工作區版本 " + version);
      }
      case "conflict":
        assert.equal(data.status, "source_conflict");
        assert.deepEqual(new Set(data.source_conflict.source_snapshot_ids), new Set(s.conflict));
        for (const id of s.conflict) await panel.getByRole("alert").filter({ hasText: id }).waitFor();
        return text("來源矛盾，新建議已暫停");
      case "restricted": case "withdrawn":
        assert.equal(data.status, name === "withdrawn" ? "authorization_required" : "source_stale");
        assert.deepEqual(data.decisions, []);
        return drawer.getByText(/確認限制：新建議已立即限制/);
      case "remaining":
        assert.ok(data.remaining_reviews.some(r => r.reason === "member_withdrew_consent"));
        return text("剩餘服務評估");
      case "retained":
        assert.ok(data.authorization_history.length && data.source_history.length);
        await text("授權履歷").click();
        return panel.locator("details[open]").getByText(/版本 .*分析與回報/).first();
      case "terminated":
        assert.equal(data.status, "service_inactive");
        assert.ok(!data.allowed_actions.includes("bind_member_portfolio_source"));
        return panel.getByText(/沒有專屬服務：/);
      case "denied": case "noService": return inspectEmpty(panel, name, s, current);
      case "wrongRecipient":
        assert.deepEqual(data.decisions, []);
        assert.ok(!(await panel.innerText()).includes(s.wrong));
        return text("目前沒有可檢視的專屬決策。");
      case "private":
        privateRow(data, s);
        return text("私人補充分析（僅本人與授權人員可見）", card);
      case "recovered":
        assert.equal(privateRow(data, s).adoption_status, "adopted");
        return text("已採納・執行狀態未知", card);
      case "deliveryUnknown": {
        const row = privateRow(data, s);
        assert.equal(row.delivery_state, "unknown");
        assert.ok(row.delivery_id && !row.delivered_at && !row.read_at);
        await card.getByText(/請洽交付作業員查詢原交付，請勿重送/).waitFor();
        return text("已送達：交付結果未知（待查原交付）", card);
      }
      case "stages": case "unread": case "read": {
        const row = privateRow(data, s);
        assert.ok(row.delivery_state && row.delivery_id && row.accepted_at && row.delivered_at);
        assert.equal(row.delivered_at, s.delivered);
        const stages = card.getByLabel("交付分階回執");
        await text("已接受：" + row.accepted_at, stages).waitFor();
        await text("已送達：" + row.delivered_at, stages).waitFor();
        if (name === "read") {
          assert.ok(row.read_at);
          return text("已讀：" + row.read_at, stages);
        }
        assert.equal(row.read_at, null);
        assert.equal(row.adoption_status, "unknown");
        return text("送達未讀（非失敗）", stages);
      }
      default: assert.fail("unplanned observation");
    }
  }

  const errors = [];
  for (const step of steps) {
    const key = case_id + "." + step.name;
    const file = key + ".png";
    const fallbacks = fallbackTargets(step, { page, panel, drawer, card });
    const mask = [page.locator(".identity")];
    let target = null;
    let passed = false;
    current = { binding, case_id, step: step.name, screen: step.screen, method: step.method,
      kind: "browser", browser: browserInfo.browser, browser_version: browserInfo.browser_version,
      viewport: [viewport.width, viewport.height], locale: "zh-TW",
      status: "failed", contract: s.contract, before: version, after: version, writes: 0,
      expectedRole: step.role, expectedPath: step.path.replace(/\{(\w+)\}/g, (_, k) => s[k]) };
    try {
      const data = await open(step);
      current.initial = current.request;
      target = await inspect(step, data);
      passed = true;
    } catch (err) {
      current.error = String(err.message).slice(0, 600);
      errors.push(step.name);
    } finally {
      current.route ??= new URL(page.url()).hash;
      current.role ??= await identity.inputValue({ timeout: 500 }).catch(() => null);
      try {
        const captured = await collectObservation(passed ? target : null, fallbacks, { page, folder, file, current, mask });
        if (!captured) {
          passed = false;
          errors.push(file);
        }
        if (passed) {
          assert.match(current.visible, /[一-鿿]/);
          assert.deepEqual(unexpected, []);
          assert.equal(current.writes, Number(step.method === "POST"));
          current.status = "passed";
        }
      } catch (err) {
        current.status = "failed";
        current.error ??= String(err.message).slice(0, 600);
        if (!errors.includes(step.name)) errors.push(step.name);
        if (!current.image) {
          const captured = await collectObservation(null, fallbacks, { page, folder, file, current, mask });
          if (!captured) errors.push(file);
        }
      }
      writeFileSync(join(folder, key + ".json"), JSON.stringify(current, null, 2), { flag: "wx" });
    }
  }
  assert.deepEqual(unexpected, []);
  assert.deepEqual(errors, []);
}

async function main(origin, folder) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
  assert.equal(process.env.GITHUB_ACTIONS, "true");
  assert.equal(process.env.RUNNER_ENVIRONMENT, "github-hosted");
  assert.ok(["workflow_dispatch", "pull_request"].includes(process.env.GITHUB_EVENT_NAME));
  assert.equal(process.env.GITHUB_REPOSITORY, "ajoe734/longhao-advisory-ops-platform");
  const input = JSON.parse(readFileSync(0, "utf8"));
  const channel = input.binding?.browser;
  assert.ok(["chrome", "msedge"].includes(channel));
  assert.equal(process.platform, channel === "msedge" ? "win32" : "linux");
  for (let i = 0; i < 60; i++) {
    const status = await fetch(origin + "/health/ready", { redirect: "error", signal: AbortSignal.timeout(2000) })
      .then(res => res.json()).catch(() => null);
    if (status) {
      assert.equal(status.environment, "test");
      assert.equal(status.provider_mode, "synthetic");
      assert.equal(status.status, "ready");
      break;
    }
    assert.ok(i < 59, "test fixture unavailable");
    await delay(250);
  }
  const load = createRequire(join(process.cwd(), "apps/admin/package.json"));
  const browser = await load("playwright").chromium.launch({ channel, args: ["--no-proxy-server"] });
  try {
    const browserInfo = { browser: channel, browser_version: browser.version() };
    const page = await browser.newPage({ locale: "zh-TW", timezoneId: "Asia/Taipei",
      serviceWorkers: "block", viewport });
    page.setDefaultTimeout(10000);
    await journey(page, origin, folder, input, browserInfo);
  } finally {
    await browser.close();
  }
}

const sameEntry = (a, b) => process.platform === "win32" ? a.toLowerCase() === b.toLowerCase() : a === b;
if (process.argv[1] && sameEntry(resolve(fileURLToPath(import.meta.url)), resolve(process.argv[1]))) {
  await main(...process.argv.slice(2));
}
