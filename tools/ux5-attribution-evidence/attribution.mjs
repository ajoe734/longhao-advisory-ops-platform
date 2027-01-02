// The ledger supplies the obligations. Only observations with a replayable oracle can pass.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve, win32 } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual as same } from "node:util";

const source = "/api/v1/crm/sources/S01", pool = "/api/v1/ownership/company-pool";
const manager = "sales-supervisor", board = "/crm/worklists", funnel = "/crm/funnel";
const origin = "https://attribution.invalid", save = "儲存聯絡結果";
const read = path => JSON.parse(readFileSync(path, "utf8"));
const write = (path, obj) => writeFileSync(path, JSON.stringify(obj, null, 2), {flag:"wx"});
export const hash = data => createHash("sha256").update(data).digest("hex");
const ledger = name => read(new URL("../../project/reviews/2026-12-15-ux5/" + name + "-acceptance.json", import.meta.url));
const scenes = {
  A: "preview preview assign contact departure departure capacity preview",
  B: "contact miss contact contact early stop promise miss",
  C: "deal deal dispute award award dispute payment refund",
  D: "mature mature mature mature mature mature mature small",
  E: "mature small rule rule schedule small sample schedule",
  F: "self coverage draftPool restricted claim claim award coverage draftPool restricted race claim",
};
const screens = {
  "S12.1": "preview assign departure contact preview capacity departure preview outage",
  "S12.2": "deal dispute dispute award payment dispute dispute refund deal undecided",
  "S12.3": "mature small rule mature early mature small mature",
  "S12.4": "draftPool coverage claim claim self draftPool coverage restricted race",
};
export const plan = [];
for (const flow of ledger("flow").flows.filter(x => scenes[x.flow_id.slice(-1)] && x.flow_id.startsWith("UC-12-"))) {
  const map = scenes[flow.flow_id.at(-1)].split(" ");
  for (const step of flow.expected_steps)
    plan.push({id:flow.normal_case.case_id+"-"+step.step, scene:map.shift(), step, normal:flow.normal_case});
  for (const item of flow.exception_cases)
    plan.push({id:item.case_id, scene:map.shift(), exception:item});
  assert.equal(map.length,0);
}
for (const row of ledger("screen").screens.filter(x => screens[x.screen_id])) {
  const map = screens[row.screen_id].split(" ");
  for (const [kind,items] of [["action",row.actions],["state",row.specific_states]])
    items.forEach((item,i) => plan.push({id:row.screen_id+"-"+kind+"-"+(i+1), scene:map.shift(), [kind]:item, fields:row.fields}));
  assert.equal(map.length,0);
}
assert.equal(plan.length,88);
for (const [scene,expect] of Object.entries({
  denied:"非承辦讀寫均拒絕，原案未變", tenant:"他租戶讀寫均拒絕，原案未變",
  unknown:"其他視窗先寫，舊版衝突後重新套入，斷線查原筆僅新增一次",
  claim:"由可用版本認領一次，歷史只有一位承辦且不計獎", race:"舊頁認領被拒，保留勝方及歷史",
  assign:"同批六筆各派一次，零成交且未計獎", rule:"新版試算保留原規則且未分派",
})) plan.push({id:"probe-"+scene,scene,expect});
export const names = [...new Set(plan.map(x=>x.scene))];
assert.ok(!names.includes(undefined));

const detail = f => "/crm/opportunities/"+f.opportunity_id;
const endpoint = f => "/api/v1"+detail(f)+"/source-case";
const history = f => "/api/v1/customers/"+f.customer+"/ownership-history";
function locationFor(scene,f) {
  if (["early","mature","small"].includes(scene)) return [manager,funnel];
  if (["claim","race","self","draftPool","coverage","restricted"].includes(scene))
    return [["claim","race","restricted"].includes(scene)?"sales":manager,"/ownership/pool"];
  if (scene==="departure") return [manager,"/ownership/transfers"];
  if (f.opportunity_id) return [
    scene==="denied"?f.other:scene==="tenant"?"other-tenant":
    ["dispute","award","refund"].includes(scene)?manager:f.seller, detail(f)];
  return [scene==="schedule"?"sales-supervisor-2":manager,board];
}
const uuid = value => typeof value==="string" && /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i.test(value);
const response = call => JSON.parse(call.raw);
const body = call => JSON.parse(call.body);
const unchanged = call => same(call.before,call.after);
const noAward = c => c.before.M12===c.after.M12;
const textAt = (shot,...words) => words.every(word=>shot.text.includes(word));
const checksFor = {
  "UX5-UC-12-B-N01-3":"contact", "S12.1-action-4":"contact",
  "S12.3-state-1":"mature", "S12.4-action-3":"claim",
  "S12.4-state-5":"race", "S12.1-state-5":"outage",
};
export function assess(item,t) {
  const checks = [];
  function check(label,test) {
    let ok = false;
    try { ok = Boolean(test()); } catch { /* absent observation fails */ }
    checks.push({label,ok});
  }
  const {scene,fixture:f,calls,shots} = t;
  const shot = shots.at(-1);
  const result = (status,reason) => ({id:item.id,scene,status,reason,checks});
  if (t.error || !shot) return result("not_run",t.error || "未取得畫面");
  const [role,path] = locationFor(scene,f);
  const ui = calls.filter(c=>c.via==="ui");
  const posts = calls.filter(c=>c.method==="POST");
  const reads = (path,who=role,via="ui") => calls.filter(c=>c.path===path && c.role===who &&
    c.method==="GET" && c.status===200 && c.via===via);
  const last = (...args)=>response(reads(...args).at(-1));
  const visible = (...words)=>textAt(shot,...words);
  check("同一角色、路由與可見錨點",()=>shot.role===role && shot.path===path && shots.every(s=>
    s.locale==="zh-TW" && s.lang==="zh-TW" && s.zone==="Asia/Taipei" && s.exposed &&
    s.anchor.trim() && s.text.includes(s.anchor) && s.x>=0 && s.x<1440 && s.y>=0 && s.y<900 &&
    s.through>0 && s.through<=calls.length));
  check("畫面 HTTP 與身分",()=>ui.some(c=>c.role===role) && calls.every(c=>uuid(c.actor) &&
    t.people.some(p=>p.key===c.role && p.actor_id===c.actor && same(p.roles,c.roles) && c.roles.length) &&
    Number.isInteger(c.status) && typeof c.raw==="string" && c.headers));
  check("寫入原件與副作用快照",()=>posts.every(c=>c.key && c.match && body(c) &&
    ["M10","M11","M12"].every(k=>[c.before,c.after].every(x=>/^[a-f0-9]{64}$/.test(x[k])))));
  check("畫面無例外",()=>!t.errors.length && !t.failure);
  const mode = item.expect ? scene : checksFor[item.id];
  if (!mode) {
    const required = item.step?.action || item.action?.label || item.state?.state || item.exception.trigger;
    const expected = item.step?.assertion || item.action?.postcondition || item.state?.recovery || item.exception.recovery_and_terminal_assertion;
    check(required,()=>visible(required));
    const missing = !visible(required);
    return result(missing?"failed":"not_run", (missing?"畫面未見「":"尚無完整讀回可核實「")+required+"」；待核 "+expected);
  }
  const [a,b,c,d] = posts;
  const version = (row,v) => row.opportunity.id===f.opportunity_id && row.opportunity.version===v &&
    row.opportunity.owner_id===t.people.find(p=>p.key===f.seller).actor_id;
  const writeCase = (row,v,status) => row.path===endpoint(f) && row.role===f.seller && row.via==="ui" &&
    row.match==='"'+v+'"' && row.status===status && body(row).action==="record_outcome" &&
    (status!==200 || version(response(row),v+1));
  if (mode==="denied" || mode==="tenant") {
    check("阻擋畫面及無編輯權",()=>visible("此資源超出你的授權範圍") && !shot.enabled.includes(save));
    check("原角色與隔離身分",()=>role!==f.seller && (mode!=="tenant" || (uuid(f.tenant) && f.tenant!==t.tenant)));
    check("拒絕讀寫且無事件",()=>posts.length===1 && a.via==="probe" && a.role===role &&
      a.path===endpoint(f) && a.match==='"1"' && body(a).action==="record_outcome" &&
      [403,404].includes(a.status) && response(a).code && unchanged(a) &&
      ui.some(r=>r.path===a.path && r.role===role && r.method==="GET" && [403,404].includes(r.status)));
    check("原承辦讀回原版",()=>version(last(endpoint(f),f.seller,"probe"),1) &&
      !last(endpoint(f),f.seller,"probe").contacts.length && calls.indexOf(a)<calls.indexOf(reads(endpoint(f),f.seller,"probe").at(-1)));
  } else if (mode==="unknown") {
    check("衝突比較及未寫入",()=>posts.length===4 && writeCase(a,1,200) && writeCase(b,1,412) &&
      response(b).code==="stale_version" && unchanged(b) && textAt(shots[0],"他人已修改此物件","另一視窗已記錄") &&
      shots[0].through>calls.indexOf(b) && shots[0].through<=calls.indexOf(c));
    check("結果未知且停送",()=>writeCase(c,2,200) && c.lost && b.body===c.body &&
      textAt(shots[1],"結果未知","查詢沿用原操作編號") && !shots[1].enabled.includes(save) &&
      shots[1].enabled.includes("查詢原筆") && shots[1].through>calls.indexOf(c) && shots[1].through<=calls.indexOf(d));
    check("原鍵查詢及唯一結果",()=>writeCase(d,2,200) && c.key===d.key && c.body===d.body &&
      new Set([a.key,b.key,c.key]).size===3 && same(response(c),response(d)) && unchanged(d) &&
      d.headers["idempotency-replayed"]==="true" && visible("明天再撥","另一視窗已記錄","聯絡紀錄") &&
      version(last(endpoint(f),role,"probe"),3) &&
      same(last(endpoint(f),role,"probe").contacts.map(x=>x.next_step),["明天再撥","另一視窗已記錄"]));
  } else if (mode==="contact") {
    check("暫緩與原案約定",()=>posts.length===1 && writeCase(a,1,200) && body(a).outcome==="deferred" &&
      visible("等客戶回覆","約定時間","客戶約定下週再談") && version(last(endpoint(f)),2) &&
      last(endpoint(f)).next_step==="客戶約定下週再談" &&
      Date.parse(body(a).next_step_due_at)===Date.parse(last(endpoint(f)).next_step_due_at));
  } else if (mode==="mature") {
    check("成熟整批下鑽",()=>!posts.length && visible("6／6","指派時間","下鑽 6 筆機會","v1") &&
      last(source+"/cohorts").cohorts.some(r=>r.rule_number===1 && r.denominator===6 && r.assigned===6 &&
        r.immature===0 && r.successes===0 && r.assigned_from && r.assigned_through &&
        new Set(r.opportunity_ids).size===6 && f.rows.length===6 &&
        f.rows.every(x=>r.opportunity_ids.includes(x.opportunity_id) && visible(x.opportunity_id.slice(0,8)))));
  } else if (mode==="assign") {
    check("六筆唯一分派",()=>posts.length===1 && a.via==="ui" && a.path===source+"/generations" &&
      a.role===manager && a.status===201 && a.match==='"1"' && body(a).number===1 &&
      visible("已處理 6 筆，分派 6 筆") && noAward(a) && response(a).decisions.length===6 &&
      new Set(response(a).decisions.map(r=>r.opportunity_id)).size===6 &&
      response(a).decisions.every(r=>uuid(r.owner_id) && uuid(r.opportunity_id) && r.rule_number===1 && r.assigned_at));
    check("批次零成交讀回",()=>last(source+"/cohorts",manager,"probe").cohorts.some(r=>
      r.assigned===6 && !r.successes && r.rule_number===1 && response(a).decisions.every(x=>r.opportunity_ids.includes(x.opportunity_id))));
  } else if (mode==="rule") {
    check("試算草稿且不派案",()=>posts.length===2 && [a,b].every((r,i)=>r.via==="ui" && r.role===manager &&
      r.path===source+"/rules" && r.status===200 && r.match==='"1"' && body(r).number===2 &&
      body(r).action===["draft","simulate"][i] && response(r).revision===i+1 && response(r).maker_id===r.actor) &&
      visible("試算結果","沒有分派") && response(b).status==="simulated" &&
      last(source,manager,"probe").active_rule===1 && !last(source,manager,"probe").decisions.length);
  } else if (mode==="outage") {
    check("讀取失敗停送並恢復",()=>!posts.length && textAt(shots[0],"候選數不可計算","待派 不可計算") &&
      !shots[0].enabled.includes("產生名單並公平分派") && response(reads(source)[0]).feed_state==="unavailable" &&
      visible("可分派 6 筆","待派 6") && last(source).preview.length===6 && last(source).active_rule===1);
  } else {
    const entry = ()=>response(ui.find(r=>r.path.split("?")[0]===pool && r.role==="sales")).items.find(x=>x.customer_id===f.customer);
    check("原可用版本及唯一認領",()=>posts.length===(mode==="race"?2:1) && entry().state==="available" &&
      a.via==="ui" && a.role==="sales" && a.status===201 && a.match==='"'+entry().version+'"' &&
      a.path==="/api/v1/ownership/pool-entries/"+entry().id+"/claim" && body(a).salesperson_id===a.actor &&
      response(a).source_pool_entry_id===entry().id && response(a).commission_entitlement_granted===false &&
      noAward(a) && textAt(shots[0],"首次聯絡期限","認領","先點不代表先得獎金"));
    check("歷史保留勝方",()=>last(history(f),manager,"probe").items.filter(r=>r.state==="active").length===1 &&
      last(history(f),manager,"probe").items.some(r=>r.state==="active" && r.salesperson_id===a.actor) &&
      calls.indexOf(reads(history(f),manager,"probe").at(-1))>calls.indexOf(posts.at(-1)));
    if (mode==="race") check("另一視窗舊版拒絕並提示更新",()=>b.role==="sales-2" && b.via==="ui" &&
      b.path===a.path && b.status===412 && b.match===a.match && b.key!==a.key && unchanged(b) && visible("重新整理"));
    else check("重新載入不再可領",()=>!shot.enabled.includes("認領") &&
      ui.some(r=>calls.indexOf(r)>calls.indexOf(a) && r.path.split("?")[0]===pool && r.status===200 &&
        !response(r).items.some(x=>x.customer_id===f.customer && x.state==="available")));
  }
  const failed = checks.filter(x=>!x.ok);
  return result(failed.length?"failed":"passed",failed.map(x=>x.label).join("、") || "可見結果及原件一致");
}
