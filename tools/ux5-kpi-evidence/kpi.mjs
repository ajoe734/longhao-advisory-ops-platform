// The only product controls used here are those mounted by FunnelScreen.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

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

export function checkReplay(first, next) {
  for (const field of ["method", "path", "key", "match", "body"]) {
    assert.ok(first[field]);
    assert.equal(first[field], next[field]);
  }
  assert.equal(first.method, "POST");
  assert.equal(first.path, api+"improvements/submit");
  assert.equal(first.match, '"'+JSON.parse(first.body).expected_version+'"');
}

async function main() {
  const {origin, folder, phase, clock, binding, plan} = JSON.parse(readFileSync(0, "utf8"));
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
    args:["--no-proxy-server"]});
  const trace = {binding,phase,clock,platform:process.platform,headed:edge,rows:[],http:[],errors:[]};
  const save = () => writeFileSync(join(folder,phase+".json"), JSON.stringify(trace,null,2));
  try {
    const context = await browser.newContext({locale:"zh-TW",timezoneId:"Asia/Taipei",
      viewport:{width:1440,height:900},serviceWorkers:"block",acceptDownloads:false});
    let current, drop = false;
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
        match:headers["if-match"],key:headers["idempotency-key"],body:req.postData()};
      trace.http.push(entry);
      try {
        const response = await route.fetch({maxRedirects:0,timeout:30000});
        entry.status = response.status();
        entry.response = await response.json();
        entry.correlation = response.headers()["x-correlation-id"];
        if (drop && path === api+"improvements/submit") {
          drop = false;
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
      await page.goto(entry);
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
    async function step(id, action, skip) {
      current = {id,binding,assertions:plan[id],result:"not_run",reason:skip||"interrupted"};
      trace.rows.push(current);
      save();
      if (skip) return;
      try {
        current.before = await effects();
        await action();
        current.result = "passed";
        delete current.reason;
      } catch (error) {
        current.result = "failed";
        current.reason = error.message.slice(0,400);
      } finally {
        current.after = await effects();
        current.text = await panel.innerText({timeout:3000}).catch(()=>"");
        current.controls = await panel.locator("button,select,input").evaluateAll(nodes =>
          nodes.map(n=>[n.name,n.innerText,n.value,n.disabled]));
        current.missing = plan[id].filter(s=>!current.text.includes(s));
        if (current.missing.length && current.result==="passed") {
          current.result="failed";
          current.reason="缺少畫面文字 "+current.missing.join("、");
        }
        const png = await page.screenshot({path:join(folder,id+".png"),mask:[page.locator(".identity")]});
        current.png = createHash("sha256").update(png).digest("hex");
        save();
      }
    }
    const fill = async fields => {
      for (const [key,value] of Object.entries(fields)) await panel.locator('input[name="'+key+'"]').fill(value);
    };
    if (phase==="early") {
      await step("E01", async ()=>{
        await open(supervisor);
        assert.equal(await button("提出改善").count(),0);
        assert.equal(await panel.getByRole("button",{name:/排名/}).count(),0);
      });
    } else if (phase==="mature") {
      await step("N01-1",()=>open(supervisor));
      await step("N01-2",async ()=>{
        await open(finance);
        await focus(panel.locator(".analytics-economics"));
        const money = find("service-economics",finance).response;
        assert.equal(money.state,"complete","同期成本或來源不完整");
        assert.ok(money.entries.length && money.allocations.length);
      });
      await step("N01-3",async ()=>{
        await open(supervisor);
        await rule.getByRole("button",{name:"查看分層來源"}).click();
        await drill.locator("tbody tr").nth(5).waitFor();
        await focus(drill);
        const data = find("metrics/"+metric+"/records",supervisor).response;
        assert.equal(data.total,6);
        const text = await drill.innerText();
        for (const row of data.records) for (const ref of row.sources)
          assert.ok(text.includes(ref.id) && text.includes(ref.version));
      });
      const preview = async ()=>{
        assert.equal(await button("核對改善來源").count(),1,"缺正式改善承接入口");
        await button("核對改善來源").click();
        await button("送出改善提案").waitFor();
      };
      await step("N01-4",async ()=>{
        await button("提出改善").click();
        await fill({owner_id:actor(supervisor).actor_id, problem:"未聯絡案件", measure:"檢查指派流程",
          target:"0.5", observe_from:"2026-12-19",observe_until:"2026-12-26"});
        await focus(panel.getByRole("form",{name:"改善提案"}));
        await preview();
        await button("送出改善提案").click();
        await panel.getByText(/已確認改善工作/).waitFor();
      });
      const unavailable = !find("improvements/submit",supervisor) && "無已建立工作或可競爭版本";
      await step("conflict",async ()=>{
        await button("返回編輯").click();
        await preview();
        await button("送出改善提案").click();
        await panel.getByText(/版本或來源不一致/).waitFor();
      },unavailable);
      await step("unknown",async ()=>{
        await preview();
        drop=true;
        await button("送出改善提案").click();
        await button("以原提案查回並續辦").waitFor();
      },unavailable);
      await step("recover",async ()=>{
        await button("以原提案查回並續辦").click();
        await panel.getByText(/已確認改善工作/).waitFor();
        checkReplay(trace.http.find(r=>r.lost),find("improvements/submit",supervisor));
      },!trace.http.some(r=>r.lost) && "沒有合法原請求");
      await step("E02",async ()=>{
        await open(finance);
        await focus(cost);
        assert.equal(find("service-economics",finance).response.contribution,null);
      });
      await step("dispatch",async ()=>{
        assert.equal(await button("派補資料來源").count(),1,"缺正式派補入口");
        await panel.locator('[name=gap_target]').selectOption("economics");
        await fill({gap_owner_id:actor(finance).actor_id,gap_summary:"補同期成本清冊"});
        await button("派補資料來源").click();
        await panel.locator(".analytics-gap-dispatch [role=status]").waitFor();
      });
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
        await focus(panel.locator(".analytics-economics"));
        assert.equal(find("service-economics",finance).response.state,"complete","缺補件後正式來源");
      });
      await step("N01-5",async ()=>{
        await open(supervisor);
        assert.equal(await button("比較觀察期結果").count(),1,"缺正式改善工作回讀入口");
        await button("比較觀察期結果").click();
        await panel.getByText(/留存/).first().waitFor();
      });
    }
  } finally { await browser.close(); save(); }
}

if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) await main();
