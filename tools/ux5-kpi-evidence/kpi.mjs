// The only product controls used here are those mounted by FunnelScreen.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

export const comparisonSelector = 'section[aria-label="既有改善觀察期比較"] > div[aria-live="polite"]';
export function comparisonMissing(python, text, result) {
  // Use the receipt verifier itself so that collection and replay agree on unknown fields.
  return JSON.parse(execFileSync(python,[fileURLToPath(new URL("./run_kpi.py",import.meta.url)),"--comparison-missing"],
    {input:JSON.stringify([text,result ?? {}]),encoding:"utf8"}));
}

const group = "S01／online@offer-2026.11／1／2026-12／初次接觸／合成來源批次";
const api = "/api/v1/analytics/";
const supervisor = "sales-supervisor", finance = "finance-operator";
const metric = "rule_conversion_rate";

export function checkGroup(row, early) {
  assert.equal(row.key, group);
  assert.equal(row.observations, 6);
  assert.equal(row.pending, early ? 6 : 0);
  assert.equal(row.state, early ? "unavailable" : "complete");
  if (early) assert.equal(row.value, null);
  else assert.deepEqual([row.numerator, row.denominator], ["0", "6"]);
}

export function checkHeaders(request) {
  const body = JSON.parse(request.body);
  assert.ok(request.match, "缺少 If-Match");
  assert.ok(Number.isSafeInteger(body.expected_version) && body.expected_version >= 0);
  assert.equal(request.match, '"'+body.expected_version+'"', "If-Match 與 expected_version 不符");
  assert.ok(request.key, "缺少 Idempotency-Key");
  assert.equal(request.key, body.idempotency_key, "Idempotency-Key 不符");
}

export function checkReplay(first, next) {
  checkHeaders(first);
  checkHeaders(next);
  assert.equal(first.lookup,null);
  assert.equal(next.lookup,"true");
  for (const field of ["method", "path", "key", "match", "body"]) {
    assert.ok(first[field]);
    assert.equal(first[field], next[field]);
  }
  assert.equal(first.method, "POST");
  assert.equal(first.path, api+"improvements/submit");
}

export async function dispatchGap(ui, owner) {
  await ui.click("查資料缺口");
  await ui.show('section[aria-label="資料缺口"] li', "服務成本與貢獻");
  await ui.requireButton("派補資料來源");
  await ui.select("gap_target","economics");
  await ui.fill({gap_owner_id:owner,gap_summary:"補同期成本清冊"});
  await ui.click("派補資料來源");
  await ui.show(".analytics-gap-dispatch [role=status]", "已建立補件工作");
}

export async function propose(ui, owner, step) {
  if (step !== "N01-4") await ui.click("關閉提案");
  // Keep the original target for the stale write. Reload the authorized
  // snapshot and reselect the same cohort only for the next independent write.
  if (step === "unknown") await ui.refresh();
  await ui.click("提出改善");
  await ui.fill({owner_id:owner, problem:"未聯絡案件", measure:"檢查指派流程",
    target:"0.5", observe_from:"2026-12-19",observe_until:"2026-12-20"});
  await ui.show('form[aria-label="改善提案"]', "改善措施");
  await ui.requireButton("核對改善來源");
  await ui.click("核對改善來源");
  await ui.click("送出改善提案");
  await ui.show('form[aria-label="改善提案"] [role=status]',
    step==="conflict" ? "版本或來源不一致" : step==="unknown" ? "結果未知" : "已確認改善工作");
}

export async function recover(ui) {
  await ui.click("以原提案查回並續辦");
  await ui.show('form[aria-label="改善提案"] [role=status]', "已確認改善工作");
}

async function main() {
  const {python, origin, folder, phase, clock, binding, profile, disabled, plan} = JSON.parse(readFileSync(0, "utf8"));
  assert.match(origin, /^http:\/\/127\.0\.0\.1:\d{4,5}$/);
  const load = createRequire(resolve("apps/admin/package.json"));
  const edge = binding.channel === "msedge";
  assert.equal(process.platform, edge ? "win32" : "linux");
  const read = async (path, actor) => {
    const response = await fetch(origin+path, {redirect:"error", signal:AbortSignal.timeout(15000),
      headers:actor ? {Authorization:actor.authorization} : {}});
    assert.equal(response.status, 200);
    return response.json();
  };
  const health = await read("/health/ready");
  assert.deepEqual([health.status,health.environment,health.provider_mode,health.loaded_modules],
    ["ready","test","synthetic",14]);
  const {items} = await read("/internal/platform/dev-identities");
  const actor = name => items.find(a => a.key === name);
  async function effects() {
    const admin = actor("platform-admin");
    const world = await read("/internal/platform/world", admin);
    const outbox = await read("/internal/platform/outbox", admin);
    return {tenant:world.tenant_id, events:world.relayed_events, assets:world.assets.length,
      pending:world.pending_retries.length, outbox:outbox.items.map(item => item.event_id)};
  }
  const browser = await load("playwright").chromium.launch({channel:binding.channel,headless:!edge,
    args:["--no-proxy-server","--lang=zh-TW"]});
  const trace = {binding,profile,phase,clock,platform:process.platform,headed:edge,rows:[],http:[],errors:[]};
  const save = () => writeFileSync(join(folder,phase+".json"), JSON.stringify(trace,null,2));
  try {
    const context = await browser.newContext({locale:"zh-TW",timezoneId:"Asia/Taipei",
      viewport:{width:1440,height:900},serviceWorkers:"block",acceptDownloads:false});
    let current;
    await context.routeWebSocket("**/*", ws => {trace.errors.push("websocket"); ws.close();});
    await context.route("**/*", async route => {
      const req = route.request(), url = new URL(req.url()), method = req.method();
      const path = url.pathname;
      if (url.origin !== origin || url.username || url.password ||
          (method !== "GET" && !(method === "POST" && path.startsWith(api)))) {
        trace.errors.push("blocked request");
        return route.abort();
      }
      if (!path.startsWith(api)) return route.continue();
      const headers = await req.allHeaders();
      const entry = {step:current.id,method,path,query:Object.fromEntries(url.searchParams),
        actor:items.find(a=>a.authorization===headers.authorization)?.key,
        lookup:headers["analytics-lookup-only"] ?? null,
        match:headers["if-match"] ?? null,key:headers["idempotency-key"] ?? null,body:req.postData()};
      trace.http.push(entry);
      try {
        const response = await route.fetch({maxRedirects:0,timeout:30000});
        entry.status = response.status();
        entry.response = await response.json();
        entry.correlation = response.headers()["x-correlation-id"];
        if (entry.step==="unknown" && path === api+"improvements/submit" && entry.status===200
            && entry.response.state==="confirmed" && !trace.http.some(r=>r.lost)) {
          entry.lost = true;
          return await route.abort("failed");
        }
        await route.fulfill({response});
      } catch (error) {
        entry.failure = error.name;
        await route.abort().catch(()=>{});
      } finally { save(); }
    });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    await page.clock.setFixedTime(new Date(clock));
    page.on("pageerror", error => trace.errors.push(error.name));
    const panel = page.locator(".panel.analytics");
    const button = name => panel.getByRole("button",{name,exact:true});
    const rule = panel.getByRole("row").filter({hasText:"規則整體成功率"});
    const cost = panel.getByRole("row").filter({hasText:"每戶服務成本"});
    const drill = panel.locator(".analytics-drill");
    const find = (suffix, role) => trace.http.findLast(r=>r.path===api+suffix && r.actor===role && r.status===200);
    const focus = async loc => loc.evaluate(el=>el.scrollIntoView({block:"center"}));
    async function open(role, mock=false) {
      const entry = origin+"/admin/?as="+role+"#/crm/funnel";
      if (page.url()===entry) await page.reload();
      else await page.goto(entry);
      await panel.waitFor();
      assert.equal(page.url(),entry);
      assert.equal(await page.locator(".identity select").inputValue(),role);
      trace.browser = await page.evaluate(async () => ({
        viewport:[innerWidth,innerHeight], locale:navigator.language,
        zone:Intl.DateTimeFormat().resolvedOptions().timeZone,
        brands:(await navigator.userAgentData.getHighEntropyValues(["fullVersionList"])).fullVersionList
      }));
      // A 403 is rendered without consuming the stream. Wait for the mounted
      // panel, since unrelated requests can keep the page busy indefinitely.
      if (role==="sales") await panel.getByRole("alert").waitFor();
      else await page.waitForLoadState("networkidle");
      await panel.getByLabel("資料模式").selectOption(mock?"mock_reconciliation":"module_data");
      await panel.getByLabel("分析起始日").fill(mock?"2026-12-01":"2026-12-10");
      await panel.getByLabel("分析結束日").fill(mock?"2027-01-01":"2026-12-11");
      await Promise.all([page.waitForResponse(r=>r.url().startsWith(origin+api+"metrics?")),
        button("套用").click()]);
      if (role==="sales") return panel.getByRole("alert").waitFor();
      await cost.waitFor();
      if (role===finance) await panel.locator(".analytics-economics table").first().waitFor();
      if (role===supervisor) {
        for (const [name,value] of [["source","S01"],["offer","online@offer-2026.11"],["rule","1"]]) {
          await panel.locator('select[name="'+name+'"]').selectOption(value);
        }
        const data = find("metrics",role).response;
        checkGroup(data.metrics.find(m=>m.id===metric).groups[0],phase==="early");
        await focus(rule);
      }
    }
    async function capture(name) {
      const png = await page.screenshot({path:join(folder,name+".png"),mask:[page.locator(".identity")]});
      return createHash("sha256").update(png).digest("hex");
    }
    async function step(id, action, skip) {
      current = {id,binding,assertions:plan[id],result:"not_run",reason:skip||"interrupted"};
      trace.rows.push(current);
      save();
      if (skip) return;
      try {
        current.before = await effects();
        await action();
        const write = trace.http.find(r=>r.step===id && /\/(submit|dispatch)$/.test(r.path));
        if (write) {
          checkHeaders(write);
          assert.equal(write.lookup,id==="recover" ? "true" : null);
        }
        current.result = "passed";
        delete current.reason;
      } catch (error) {
        current.result = "failed";
        current.reason = error.message.slice(0,400);
        const write = trace.http.find(r=>r.step===id && /\/(submit|dispatch)$/.test(r.path));
        if (write) {
          const absent = [!write.match && "If-Match",!write.key && "Idempotency-Key"].filter(Boolean);
          if (absent.length) current.reason = "缺少 "+absent.join("、")+"（"+id+"）";
        }
      } finally {
        current.after = await effects();
        current.text = await panel.innerText({timeout:3000}).catch(()=>"");
        current.controls = await panel.locator("button,select,input").evaluateAll(nodes =>
          nodes.map(n=>[n.name,n.innerText,n.value,n.disabled]));
        if (id==="N01-2") current.finance_table = (await panel.locator(".analytics-economics table").allInnerTexts())[0] ?? "";
        if (id==="N01-5") {
          current.comparison = (await summary.allInnerTexts()).join("\n");
          const response = trace.http.find(r=>r.step===id && r.path===api+"improvements/compare")?.response;
          current.missing = comparisonMissing(python,current.comparison,response);
        } else current.missing = plan[id].filter(s=>!current.text.includes(s));
        if (current.missing.length && current.result==="passed") {
          current.result="failed";
          current.reason=(id==="N01-5" ? "缺少比較實值 " : "缺少畫面文字 ")+current.missing.join("、");
        }
        current.png = await capture(id);
        save();
      }
    }
    const fill = async fields => {
      for (const [key,value] of Object.entries(fields)) await panel.locator('input[name="'+key+'"]').fill(value);
    };
    const summary = panel.locator(comparisonSelector).filter({hasText:/^可比較 · 基期/});
    const drillGroup = async ()=>{
      await rule.getByRole("button",{name:"查看分層來源"}).click();
      await drill.locator("tbody tr").nth(5).waitFor();
    };
    const ui = {
      click:name=>button(name).click(), fill,
      requireButton:async name=>assert.equal(await button(name).count(),1,"缺正式入口 "+name),
      select:(name,value)=>panel.locator('[name="'+name+'"]').selectOption(value),
      show:async (selector,text)=>{
        const target = panel.locator(selector).filter({hasText:text}).first();
        await target.waitFor();
        await focus(target);
      },
      refresh:async ()=>{ await open(supervisor); await drillGroup(); }
    };
    async function snapshot() {
      await ui.show("p","快照 2026/12/28");
      current.snapshot = await capture(current.id+"-snapshot");
    }
    if (phase==="early") {
      await step("E01", async ()=>{
        await open(supervisor);
        assert.equal(await button("提出改善").count(),0);
        assert.equal(await panel.getByRole("button",{name:/排名/}).count(),0);
      });
    } else if (phase==="mature") {
      await step("N01-1",()=>open(supervisor));
      await step("N01-3",async ()=>{
        await open(supervisor);
        await drillGroup();
        await drill.locator("table").evaluate(table=>{
          const top = table.closest(".analytics-drill").getBoundingClientRect().top;
          window.scrollBy(0, top - 50);
        });
        current.heading = await capture("N01-3-heading");
        await focus(drill.locator("tbody tr").nth(5));
        const data = find("metrics/"+metric+"/records",supervisor).response;
        assert.equal(data.total,6);
        const text = await drill.innerText();
        for (const row of data.records) for (const ref of row.sources)
          assert.ok(text.includes(ref.id) && text.includes(ref.version));
      });
      const submit = id=>propose(ui,actor(supervisor).actor_id,id);
      await step("N01-4",()=>submit("N01-4"));
      const created = find("improvements/submit",supervisor);
      const unavailable = created?.response?.state!=="confirmed" && "無已建立工作或可競爭版本";
      await step("conflict",()=>submit("conflict"),unavailable);
      await step("unknown",()=>submit("unknown"),unavailable);
      await step("recover",async ()=>{
        await recover(ui);
        checkReplay(trace.http.find(r=>r.lost),find("improvements/submit",supervisor));
      },!trace.http.some(r=>r.lost) && "沒有合法原請求");
      await step("E02",async ()=>{
        await open(finance);
        await focus(cost);
        assert.equal(find("service-economics",finance).response.contribution,null);
      });
      await step("dispatch",()=>dispatchGap(ui,actor(finance).actor_id));
      await step("control",async ()=>{
        await open(finance,true);
        await cost.getByText("124.175 元",{exact:true}).waitFor();
        await focus(cost);
      });
      await step("cost-drill",async ()=>{
        await cost.getByRole("listitem").filter({hasText:"online_model"}).getByRole("button").click();
        await drill.getByText("248.35 / 2",{exact:true}).waitFor();
        await focus(drill);
      });
      await step("restricted",async ()=>{
        await open("service-agent",true);
        await focus(cost);
        assert.equal(await cost.getByRole("button").count(),0);
        assert.equal(await panel.locator(".analytics-drill,.analytics-economics").count(),0);
      });
      await step("denied",async ()=>{
        await open("sales");
        await Promise.all([
          page.waitForResponse(r=>r.url().startsWith(origin+api+"metrics?") && r.status()===403),
          button("重試").click()
        ]);
        await panel.getByRole("alert").waitFor();
        await focus(panel.getByRole("alert"));
        assert.equal(await panel.locator("table,.analytics-drill,.analytics-economics").count(),0);
      });
    } else {
      await step("replenished",async ()=>{
        await open(finance);
        await snapshot();
        await focus(panel.locator(".analytics-economics"));
        if (profile==="v4_published") throw new Error(disabled);
        assert.equal(find("service-economics",finance).response.state,"complete","缺補件後正式來源");
      });
      await step("N01-2",async ()=>{
        await open(finance);
        await snapshot();
        await focus(panel.locator(".analytics-economics"));
        if (profile==="v4_published") throw new Error(disabled);
        const money = find("service-economics",finance).response;
        assert.equal(money.state,"complete","同期成本或來源不完整");
        assert.ok(money.entries.length && money.allocations.length);
      });
      await step("N01-5",async ()=>{
        await open(supervisor);
        await snapshot();
        await focus(rule);
        assert.equal(await button("比較觀察期結果").count(),1,"缺正式改善工作回讀入口");
        const mature = JSON.parse(readFileSync(join(folder,"mature.json"),"utf8"));
        const created = mature.http.find(r=>r.step==="N01-4" && r.path===api+"improvements/submit"
          && r.status===200 && r.response.state==="confirmed");
        assert.ok(created?.response.work_id,"缺同輪改善工作");
        await ui.select("improvement_work_id",created.response.work_id);
        await button("比較觀察期結果").click();
        await summary.waitFor();
        await focus(summary);
      });
    }
  } finally { await browser.close(); save(); }
}

if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) await main();
