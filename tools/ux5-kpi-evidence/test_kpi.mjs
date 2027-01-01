import test from "node:test";
import assert from "node:assert/strict";
import { comparisonSelector, comparisonMissing, checkGroup, checkReplay, checkHeaders, dispatchGap, propose, recover } from "./kpi.mjs";

test("maturity keeps the entire denominator and the source", () => {
  const group = { key: "S01／online@offer-2026.11／1／2026-12／初次接觸／合成來源批次",
    observations: 6, pending: 0, numerator: "0", denominator: "6", state: "complete" };
  checkGroup(group, false);
  for (const change of [{observations:5}, {denominator:"5"}, {key:"S04"}, {pending:1}])
    assert.throws(() => checkGroup({...group,...change}, false));
  assert.throws(() => checkGroup(group, true));
});

test("unknown recovery must preserve original wire request", () => {
  const request = {lookup:null,method:"POST", path:"/api/v1/analytics/improvements/submit",
    key:"kpi-original-001", match:'"1"', body:'{"expected_version":1,"idempotency_key":"kpi-original-001"}'};
  const replay = {...request,lookup:"true"};
  checkReplay(request,replay);
  assert.throws(()=>checkReplay(request,request));
  for (const field of Object.keys(replay)) {
    assert.throws(() => checkReplay(request, {...replay,[field]:"changed"}));
    assert.throws(() => checkReplay({...request,[field]:null}, {...replay,[field]:null}));
  }
});

import { createRequire } from "node:module";
import { resolve } from "node:path";
import { readFileSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";

// run_kpi.py supplies fresh TestClient reads from the pinned product checkout.
// Build in memory. Only transport, target version and server replies are fixtures.
if (process.argv.includes("--component")) {
  const data = JSON.parse(readFileSync(0,"utf8"));
  const load = createRequire(resolve("apps/admin/package.json"));
  const {JSDOM} = load("jsdom");
  const {build} = load("vite");
  // Vite resolves lib.entry with the native separator before resolveId.
  const entry = resolve("apps/admin/src/kpi-probe.tsx").replaceAll("\\","/");
  const isEntry = id=>id.replaceAll("\\","/")===entry;
  const output = await build({
    root:resolve("apps/admin"), configFile:false, logLevel:"error",
    define:{"process.env.NODE_ENV":'"production"'},
    plugins:[{name:"component-probe", resolveId:id=>isEntry(id) ? entry : null,
      load:id=>isEntry(id) ? `
        import { createRoot } from "react-dom/client";
        import { useEffect } from "react";
        import { AnalyticsWorkbench } from "./features/analytics/AnalyticsWorkbench";
        import { createImprovementHttpPort, createDataGapHttpPort } from "./features/analytics/AnalyticsImprovementHttpPort";
        import { AnalyticsImprovementComparison } from "./features/analytics/AnalyticsImprovementHandoff";
        import { ImprovementSession } from "./features/analytics/AnalyticsImprovementSession";
        window.mountComparison = (result, compare) => new Promise(ready => {
          const view = {column:{data:{period:{as_of:result.as_of},metrics:[],can_view_economics:!!result.baseline.accounting}}};
          const port = {works:[{work_id:result.work_id,selection:result.selection}],compare};
          function Probe() {
            useEffect(()=>{ ready(); },[]);
            return <AnalyticsImprovementComparison
              view={view} port={port} session={new ImprovementSession()} />;
          }
          createRoot(document.querySelector("main")).render(<Probe />);
        });
        window.mount = (fetcher, expected_version) => {
          const target = {expected_version};
          const port = createImprovementHttpPort(fetcher, target);
          createRoot(document.querySelector("main")).render(<AnalyticsWorkbench fetcher={fetcher}
            improvementPort={port} dataGapPort={createDataGapHttpPort(fetcher,target)} />);
        };` : null}],
    build:{write:false, lib:{entry,formats:["iife"],name:"Probe"}}
  });
  const code = [output].flat()[0].output.find(o=>o.type==="chunk").code;
  for (const complete of [false,true]) {
    test("existing work comparison with "+(complete ? "values" : "unknown outcomes"), async t=>{
      const result = structuredClone(data.comparison);
      assert.equal(result.contribution_delta,null);
      for (const period of [result.baseline,result.followup]) {
        assert.equal(period.accounting,null);
        assert.deepEqual(period.quality,[]);
        if (complete) {
          period.accounting = {currency:"TWD",statement_version:"cost-v1",policy_state:"approved",
            evidence_digest:"a".repeat(64),gaps:[],recognized:"104000",collected:"109200",refunded:"0",
            direct_cost:"360",shared_cost:"540.01",total_cost:"900.01",commission_paid:"0",contribution:"103099.99"};
          period.quality = ["complaint_rate","retention_rate"].map((metric,i)=>({metric,group:null,
            source_version:"quality-v1",numerator:i?"8":"1",denominator:"10",value:i?"0.8":"0.1"}));
        }
      }
      if (complete) result.contribution_delta="0";
      const dom = new JSDOM("<main></main>",{runScripts:"outside-only"});
      const w = dom.window;
      t.after(()=>w.close());
      w.eval(code);
      const requests = [];
      await w.mountComparison(result,async (...args)=>{ requests.push(args); return result; });
      async function find(selector) {
        for (let n=0;n<100;n++) {
          const el = w.document.querySelector(selector);
          if (el) return el;
          await delay(10);
        }
        assert.fail(selector+" "+w.document.body.textContent);
      }
      (await find("button")).click();
      const panel = await find(comparisonSelector);
      assert.deepEqual(requests,[[result.work_id,result.as_of]]);
      assert.match(panel.textContent,/^可比較 · 基期/);
      // jsdom has no innerText. Use visible block boundaries and closed detail summaries.
      const text = [...panel.querySelectorAll("h5,p,summary")]
        .filter(el=>el.tagName==="SUMMARY" || !el.closest("details")).map(el=>el.textContent).join("\n");
      const missing = comparisonMissing(data.python,text,result);
      assert.equal(missing.length,complete ? 0 : 9,JSON.stringify(missing));
      assert.equal(text.split("分子 / 分母 0 / 6").length,3);
      if (complete) {
        assert.match(text,/淨服務貢獻 103,099.99 TWD/);
        assert.deepEqual(comparisonMissing(data.python,text.replace("已退款 0 TWD","已退款 未知"),result),["基期已退款"]);
        result.followup.quality=[];
        assert.deepEqual(comparisonMissing(data.python,text,result),["觀察期留存率","觀察期客訴率"]);
      } else assert.match(text,/客訴率 未知/);
    });
  }
  const owner = "c7b09a9f-7a1f-56f5-9f27-000000000001";
  test("wired AnalyticsWorkbench opens gaps, submits stale and refreshed drafts, and replays", async t=>{
    const posts = [];
    let version = 1, lost;
    async function mount(finance) {
      const dom = new JSDOM("<main></main>",{runScripts:"outside-only",url:"http://localhost/admin/"});
      t.after(()=>dom.window.close());
      const w = dom.window;
      Object.assign(w,{AbortSignal, Response, TextEncoder, TextDecoder, structuredClone});
      w.HTMLElement.prototype.scrollIntoView = ()=>{};
      w.eval("Date.now=()=>Date.parse('2026-12-18T06:00:00Z')");
      const formatter = w.Intl.DateTimeFormat.prototype;
      const parts = formatter.formatToParts;
      formatter.formatToParts = function(date=w.Date.now()) { return parts.call(this,date); };
      w.eval(code);
      w.mount(async (url,init={})=>{
        const path = new URL(url,w.location.href).pathname;
        if (!init.body) return Response.json(path.endsWith("/records") ? data.records :
          path.endsWith("/service-economics") ? data.economics : finance ? data.finance : data.summary);
        const body = JSON.parse(init.body);
        if (path.endsWith("/preview")) {
          const rec = data.records;
          const row = rec.records.find(r=>r.id===body.record_id);
          return Response.json({selection:body,metric_version:rec.metric_version,source_version:rec.source_version,
            rule_versions:["S01@1.1"],value:"0",numerator:"0",denominator:"6",unit:"ratio",
            fingerprint:"a".repeat(64),evidence:row.sources.map(({module,resource,id,version,at})=>({module,resource,id,version,at}))});
        }
        const h = new Headers(init.headers);
        const post = {lookup:h.get("analytics-lookup-only"),path,method:init.method,body:init.body,match:h.get("if-match"),key:h.get("idempotency-key")};
        posts.push(post);
        const receipt = id=>Response.json({state:"confirmed",work_id:id});
        if (finance) return receipt("gap");
        if (lost?.key===post.key) return receipt("work-2");
        if (body.expected_version!==version) return Response.json({code:"CONFLICT"},{status:409});
        if (version++===1) return receipt("work-1");
        lost = post;
        throw new TypeError("lost response");
      },version);
      const all = selector=>[...w.document.querySelectorAll(selector)];
      const buttons = label=>all("button").filter(b=>b.textContent.trim()===label);
      async function wait(find, label) {
        for (let n=0;n<150;n++) {
          const node = find();
          if (node) return node;
          await delay(10);
        }
        assert.fail(label+" "+all("[role=status],[role=alert]").map(el=>el.textContent));
      }
      async function set(el,value) {
        Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),"value").set.call(el,value);
        el.dispatchEvent(new w.Event(el.tagName==="SELECT"?"change":"input",{bubbles:true}));
        await delay(0);
      }
      const ui = {
        click:async label=>{
          (await wait(()=>buttons(label).find(b=>!b.disabled),label)).click();
          await delay(0);
        },
        show:(selector,text)=>wait(()=>all(selector).find(el=>el.textContent.includes(text)),text),
        requireButton:label=>assert.equal(buttons(label).length,1,label),
        select:(key,value)=>set(all("select[name="+key+"]")[0],value),
        fill:async fields=>{
          for (const [key,value] of Object.entries(fields)) await set(all("input[name="+key+"]")[0],value);
        },
        refresh:async ()=>Object.assign(ui,await mount(false))
      };
      await wait(()=>all("input[type=date]")[0],"dates");
      await set(all("input[type=date]")[0],"2026-12-10");
      await set(all("input[type=date]")[1],"2026-12-11");
      await ui.click("套用");
      if (finance) {
        await ui.show(".analytics-economics","服務貢獻");
        assert.equal(buttons("派補資料來源").length,0);
      } else {
        await ui.click("查看分層來源");
        await wait(()=>buttons("提出改善")[0],"drill");
      }
      return ui;
    }
    await dispatchGap(await mount(true),owner);
    assert.equal(JSON.parse(posts[0].body).scope,"economics");
    const ui = await mount(false);
    for (const id of ["N01-4","conflict","unknown"]) await propose(ui,owner,id);
    await recover(ui);
    for (const post of posts.slice(1)) {
      const body = JSON.parse(post.body);
      assert.deepEqual([body.module,body.observe_from,body.observe_until],["M10","2026-12-19","2026-12-20"]);
      assert.equal(body.selection.group,data.records.records[0].group);
    }
    assert.deepEqual(posts.map(p=>JSON.parse(p.body).expected_version),[1,1,1,2,2]);
    assert.equal(new Set(posts.slice(1).map(p=>p.key)).size,3);
    assert.deepEqual(posts[4],{...lost,lookup:"true"});
    assert.deepEqual(posts.map(p=>p.lookup),[null,null,null,null,"true"]);
    for (const post of posts) {
      assert.ok(post.key);
      checkHeaders(post);
      assert.throws(()=>checkHeaders({...post,match:null}),/If-Match/);
    }
    checkReplay(lost,posts[4]);
  });
}
