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
  A: "preview preview assign contact release departure capacity correct",
  B: "contact miss contact contact early stop promise miss",
  C: "deal deal dispute award entries rival payment refund",
  D: "mature mature mature mature mature mature mature small",
  E: "compare sampling rule rule schedule compare sample schedule",
  F: "self coverage draftPool restricted claim redevelop redevelop coverage draftPool restricted race claim",
};
const screens = {
  "S12.1": "preview excluded release returnList excluded capacity departure correct outage",
  "S12.2": "dispute reject dispute entries payment dispute reject refund deal undecided",
  "S12.3": "mature compare rule mature early mature small mature",
  "S12.4": "draftPool coverage claim existing self draftPool coverage restricted race",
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
const dependencies = {
  "UX5-UC-12-D-N01-1":["correct"],
  "UX5-UC-12-C-N01-5":["refund"],
  "UX5-UC-12-B-N01-2":["interested"],
  "UX5-UC-12-B-N01-3":["interested","decline"],
  "S12.4-action-3":["race"],
};
export const names = [...new Set(plan.flatMap(x=>[x.scene,...dependencies[x.id]??[]]))];
assert.ok(!names.includes(undefined));

const detail = f => "/crm/opportunities/"+f.opportunity_id;
const endpoint = f => "/api/v1"+detail(f)+"/source-case";
const history = f => "/api/v1/customers/"+f.customer+"/ownership-history";
function locationFor(scene,f) {
  if (["early","mature","small","compare"].includes(scene)) return [manager,funnel];
  if (["existing","claim","race","self","draftPool","coverage","restricted"].includes(scene))
    return [["existing","claim","race","restricted"].includes(scene)?"sales":manager,"/ownership/pool"];
  if (["refund","undecided"].includes(scene)) return ["commission-operator","/commissions"];
  if (scene==="correct") return [manager,detail(f)];
  if (scene==="entries") return ["commission-approver","/commissions/"+f.month?.entries?.[0]?.id];
  if (["release","departure"].includes(scene)) return [manager,"/ownership/transfers"];
  if (f.opportunity_id) return [
    scene==="denied"?f.other:scene==="tenant"?"other-tenant":
    f.seller, detail(f)];
  return [scene==="schedule"?"sales-supervisor-2":manager,board];
}
const uuid = value => typeof value==="string" && /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i.test(value);
// FetchM12Api uses viewState.newIdempotencyKey, unlike the UUID suffix
// used by the CRM source command and the direct synthetic probes.
function commandKey(call) {
  if(call.via==="ui" && call.path==="/api/v1/commissions/adjustments") return call.key?.startsWith("finance:") && uuid(call.key.slice(8));
  if(call.via==="ui" && call.path.startsWith("/api/v1/commissions/"))
    return /^m12-[0-9a-f]{32}$/.test(call.key);
  return uuid(call.key?.split(":").at(-1));
}
const response = call => JSON.parse(call.raw);
const body = call => JSON.parse(call.body);
const unchanged = call => same(call.before,call.after);
const noAward = c => c.before.M12===c.after.M12 && c.before.conversions===c.after.conversions &&
  [c.before,c.after].every(s=>["entries","adjustments","runs","payout_batches","payout_lines",
    "pending_adjustment_drafts","conversions"].every(key=>s.counts[key]===0));
const textAt = (shot,...words) => words.every(word=>shot.text.includes(word));
const checksFor = {
  "S12.3-action-3":"rule","UX5-UC-12-E-N01-2":"sampling",
  "S12.2-action-1":"submit","S12.2-state-6":"undecided",
  "UX5-UC-12-C-N01-5":"commission","UX5-UC-12-F-E04":"race",
  "UX5-UC-12-D-N01-1":"cohort","UX5-UC-12-E-N01-4":"simulation",
  "UX5-UC-12-E-N01-1":"compare","UX5-UC-12-F-N01-4":"restricted",
  "UX5-UC-12-B-N01-4":"todo","UX5-UC-12-F-E05":"unearned",
  "UX5-UC-12-A-N01-4":"takeover","UX5-UC-12-C-E03":"refund","S12.2-state-4":"refund",
  "UX5-UC-12-D-E03":"small","S12.3-state-4":"small","UX5-UC-12-B-N01-5":"outcomes",
  "UX5-UC-12-B-N01-1":"context","UX5-UC-12-B-N01-2":"miss","UX5-UC-12-C-E02":"payment","S12.2-state-1":"payment",
  "S12.1-state-1":"exclusion","S12.1-action-2":"partial",
  "UX5-UC-12-C-N01-3":"decision","S12.2-action-3":"decision","S12.2-state-2":"decision",
  "UX5-UC-12-C-N01-4":"ownership","S12.2-action-4":"entries",
  "UX5-UC-12-A-N01-3":"allocation","UX5-UC-12-B-E01":"stop",
  "UX5-UC-12-E-E01":"compare","S12.3-action-2":"compare",
  "UX5-UC-12-F-E03":"restricted","S12.4-state-4":"restricted",
  "S12.3-state-2":"early",
  "UX5-UC-12-A-E02":"capacity","S12.1-state-2":"capacity",
  "UX5-UC-12-E-E02":"sample","UX5-UC-12-E-N01-5":"schedule",
  "UX5-UC-12-B-N01-3":"contact", "S12.1-action-4":"contact",
  "S12.3-state-1":"mature", "S12.4-action-3":"claim",
  "S12.4-state-5":"race", "S12.1-state-5":"outage",
};
// Cross-scene obligations are re-evaluated from original traces, never saved verdicts.
export function assess(item,t,traces={}) {
  const checks = [];
  function check(label,test,index=-1,observe=s=>s.anchor) {
    let ok = false;
    try { ok = Boolean(test()); } catch { /* absent observation fails */ }
    const screen=shots.at(index);
    let actual;
    if(!ok && screen) {
      try { actual=observe(screen); } catch { /* missing detail */ }
      actual=String(actual || screen.anchor || "未取得欄位").slice(0,300);
    }
    checks.push({label,ok,file:screen?.file??"未取得畫面",...(!ok && {actual:actual??"未取得畫面"})});
  }
  const {scene,fixture:f,calls,shots} = t;
  const shot = shots.at(-1);
  const result = (status,reason) => {
    if(status==="failed") {
      const screens=[...new Set(shots.map(s=>s.role+" "+s.path))];
      const writes=calls.filter(c=>c.method==="POST");
      const http=(writes.length?writes:calls.slice(-1)).map(c=>c.role+" "+c.method+" "+c.path+" HTTP "+c.status);
      const failures=checks.filter(x=>!x.ok).map(x=>"未見「"+x.label+"」，實際為「"+x.actual+"」（"+x.file+"）");
      reason=[screens.join("、"),reason,...failures,http.join("、")].filter(Boolean).join("。");
    }
    return {id:item.id,scene,status,reason,checks};
  };
  if (t.error || !shot) return result("not_run",t.error || "未取得畫面");
  const decisionScene=["dispute","award","reject"].includes(scene);
  const [role,path] = scene==="race"?["sales-2","/ownership/pool"]:decisionScene?[manager,detail(f)]:locationFor(scene,f);
  const ui = calls.filter(c=>c.via==="ui");
  const posts = calls.filter(c=>c.method==="POST");
  const reads = (path,who=role,via="ui") => calls.filter(c=>c.path===path && c.role===who &&
    c.method==="GET" && c.status===200 && c.via===via);
  const last = (...args)=>response(reads(...args).at(-1));
  const visible = (...words)=>textAt(shot,...words);
  check("同一角色、路由與可見錨點",()=>(shot.role===role || scene==="refund" && shot.role===manager || scene==="rival" && shot.role===f.other || scene==="redevelop" && shot.role===manager) && (shot.path===path || ["assign","refund","schedule"].includes(scene) && shot.path===funnel || scene==="returnList" && shot.path===board) && shots.every((s,i)=>
    (s.path===path || scene==="refund" && (i===2 && s.path===path+"/"+f.adjustment.entry || i===3 && s.path===funnel) ||
      scene==="schedule" && i>=6 && s.path===funnel || scene==="rule" && i===0 && s.path===funnel || (scene==="release" || scene==="departure") && s.path===detail(f) ||
      scene==="correct" && s.path===funnel || scene==="contact" && s.path===board ||
      scene==="mature" && i===2 && f.rows.some(row=>detail(row)===s.path) ||
      scene==="entries" && s.path==="/commissions" || scene==="assign" && s.path===funnel ||
      (scene==="early" && i<2 && s.path===detail(f.rows[i])) || (scene==="returnList" && s.path===board)) &&
    s.role===(scene==="refund" && i===3?manager:scene==="rival" && i===3?f.other:scene==="redevelop" && i===4?manager:scene==="entries" && i===0?"commission-operator":scene==="early" && i<2?f.sellers[i]:decisionScene && i<3?f.seller:(scene==="schedule" && i<4)?manager:(scene==="race" && i<2)?"sales":role) &&
    (i===0 || s.through>=shots[i-1].through) &&
    s.locale==="zh-TW" && s.lang==="zh-Hant" && s.zone==="Asia/Taipei" && s.exposed &&
    s.anchor.trim() && s.text.includes(s.anchor) && s.x>=0 && s.x<1440 && s.y>=0 && s.y<900 &&
    s.through>0 && s.through<=calls.length));
  check("原生瀏覽器繁中驗證訊息",()=>shots.every(s=>/請.*(填|輸入)/.test(s.nativeMessage)));
  check("畫面 HTTP 與身分",()=>ui.some(c=>c.role===role) && calls.every(c=>uuid(c.actor) &&
    (c.role===manager || c.role==="sales-supervisor-2" ? c.roles.includes("sales_supervisor") :
      !["sales","sales-2","other-tenant"].includes(c.role) || c.roles.includes("sales")) &&
    t.people.some(p=>p.key===c.role && p.actor_id===c.actor && same(p.roles,c.roles) && c.roles.length) &&
    Number.isInteger(c.status) && typeof c.raw==="string" && c.headers));
  check("寫入原件與副作用快照",()=>posts.every(c=>commandKey(c) &&
    (c.match || ["/api/v1/ownership/pool-evaluations","/api/v1/commissions/adjustments","/api/v1/commissions/previews"].includes(c.path)) && body(c) &&
    ["M10","M11","M12","inbox","conversions"].every(k=>[c.before,c.after].every(x=>/^[a-f0-9]{64}$/.test(x[k])))));
  check("畫面無例外",()=>!t.errors.length && !t.failure);
  if (["sampling","contact","miss","unknown","rule","schedule","sample","assign","capacity","outage",
       "interested","decline","correct","stop","returnList","race","claim","restricted"].includes(scene))
    check("每次寫入前後 M12 與成交摘要、筆數不變且零計獎",()=>posts.every(noAward));
  if(["deal","reject","rival","redevelop","promise","departure","release","coverage"].includes(scene)) {
    for(const [i,r] of posts.entries()) {
      const index=shots.findIndex(s=>s.through>calls.indexOf(r));
      check("第 "+(i+1)+" 次寫入未計獎",()=>r.before.M12===r.after.M12 &&
        [r.before,r.after].every(s=>Object.entries(s.counts).every(([k,n])=>k==="conversions" || n===0)) &&
        (r.status<400 || r.before.conversions===r.after.conversions),index,()=>JSON.stringify(r.after.counts));
    }
  }
  if(["award","dispute","entries","refund","undecided"].includes(scene)) {
    const conversion=decisionScene;
    for(const [i,r] of posts.entries()) {
      const prefix="第 "+(i+1)+" 次寫入";
      check(prefix+"後再次讀取帳冊摘要",()=>same(r.after,calls[calls.indexOf(r)+1].before));
      check(prefix+"分錄與付款計數",()=>{
        const counts={...r.before.counts};
        if(scene==="refund") counts.adjustments++;
        if(conversion && !i) counts.conversions++;
        return same(r.after.counts,counts) && (!conversion ||
          Object.entries(counts).every(([key,n])=>n===(key==="conversions"?1:0)));
      });
      check(prefix+"成交摘要",()=>conversion ? r.before.conversions!==r.after.conversions : r.before.conversions===r.after.conversions);
      if(conversion) {
        check(prefix+"獎金帳冊未變",()=>r.before.M12===r.after.M12);
        check(prefix+"收件摘要",()=>i ? r.before.inbox!==r.after.inbox : r.before.inbox===r.after.inbox);
      } else check(prefix+"收件未變",()=>r.before.inbox===r.after.inbox);
    }
  }
  const mode = item.expect ? scene : checksFor[item.id];
  const key=item.id.replace("UX5-UC-12-","");
  const required=item.step?.action || item.action?.label || item.state?.state || item.exception?.trigger || item.expect;
  const expected=item.step?.assertion || item.action?.postcondition || item.state?.recovery || item.exception?.recovery_and_terminal_assertion;
  const pending=why=>result("not_run",required+"，"+why+"。待核 "+expected);
  if(t.failure) return pending(t.failure);
  for(const other of dependencies[item.id]??[]) {
    const linked=traces[other];
    if(!linked || !linked.shots.length || linked.error || linked.failure) return pending("未完成 "+other);
    const outcome=assess({expect:other,id:"branch-"+other},linked);
    if(outcome.status==="not_run") return pending(outcome.reason);
    if(outcome.status==="failed") {
      const failures=outcome.checks.filter(x=>!x.ok);
      if(failures.length) checks.push(...failures.map(x=>({...x,label:other+" 分支 "+x.label})));
      else checks.push({label:other+" 分支",ok:false,file:linked.shots.at(-1).file,actual:outcome.reason});
    } else check(other+" 分支",()=>true);
  }
  const [a,b,c,d] = posts;
  const version = (row,v) => row.opportunity.id===f.opportunity_id && row.opportunity.version===v &&
    row.opportunity.owner_id===t.people.find(p=>p.key===f.seller).actor_id;
  const writeCase = (row,v,status) => row.path===endpoint(f) && row.role===f.seller && row.via==="ui" &&
    row.match==='"'+v+'"' && row.status===status && body(row).action==="record_outcome" &&
    (status!==200 || version(response(row),v+1));
  const needsWrite=["unknown","assign","allocation","capacity","contact","takeover","miss","rule","schedule",
    "sample","payment","claim","race","simulation","todo","unearned","denied","tenant"];
  if(needsWrite.includes(mode) && !posts.length) return pending("未送出對應請求");
  const blocked=why=>result("failed",why+"。待核 "+expected);
  if(mode==="correct") {
    if(!a || !shots.some(x=>x.path===funnel)) return pending("更正後未回績效頁");
    check("主管更正成功",()=>a.role===manager && a.status===200 && a.via==="ui" && body(a).action==="reclassify" &&
      last(endpoint(f),role,"probe").reclassified && visible("分類已更正"));
    check("更正後同批六筆含一筆誤分類",()=>last(source+"/cohorts").cohorts.some(x=>x.assigned===6 && x.misclassified===1 &&
      x.opportunity_ids.includes(f.opportunity_id)));
    check("績效表列出更正筆數",()=>shots.some(s=>s.path===funnel && s.cohorts.some(x=>/更正|誤分類/.test(x.text) && /1/.test(x.text))),1,s=>s.cohorts[0].columns.join("／"));
  } else if(!mode) {
    if(scene==="mature" && shots.some(s=>s.cohorts?.some(x=>x.open && x.links.length===6)) &&
       reads(source+"/cohorts").length) {
      const table=shot.cohorts.find(x=>x.open);
      if(table && !table.editors && table.columns.length===6) {
        if(["D-N01-4","D-N01-5"].includes(key))
          return pending("sales-supervisor /crm/funnel 已看整批下鑽及經營分析的查資料缺口，差異歸類及改善工作另接 UX5-KPI-DEV-31");
        if(key==="D-N01-2" || key==="S12.3-action-1") return blocked("下鑽明細只列機會編號，沒有個案結果分布欄");
        if(key==="D-N01-3" && shots.some(s=>s.path.startsWith("/crm/opportunities/")))
          return blocked("主管原案及批次未分列實收、認列及履約成本。finance-operator 經營分析另接 UX5-KPI-DEV-31");
        if(key==="S12.3-state-5") return pending("尚未取得跨來源合計的正式資料");
        if(["D-E01","D-E02","S12.3-state-3"].includes(key))
          return pending("sales-supervisor /crm/funnel 查資料缺口僅呈現主管範圍，財會成本貢獻及實績補齊回測接 UX5-KPI-DEV-31");
      }
    }
    if(scene==="self" && ui.some(r=>r.path.split("?")[0]===pool && r.status===200 &&
       response(r).items.some(x=>x.customer_id===f.customer && x.entry_reason==="unassigned_web")) &&
       visible(f.customer,"unassigned_web") && reads(history(f),manager,"probe").length && !shot.controls.some(x=>x.href?.includes("/contracts/")))
      return blocked("公司名單只列 unassigned_web，無有效契約或現行服務連結");
    if(scene==="self" && ui.some(r=>r.path.split("?")[0]===pool && r.status===200 &&
       !response(r).items.some(x=>x.customer_id===f.customer)) && reads(history(f),manager,"probe").length)
      return pending("自助客戶未列於 Pool，未取得服務正常及公司歸屬的可見原案");
    if(scene==="redevelop") {
      if(!a || !b) return pending("尚未完成合成訪談與第二份契約的認領");
      const second=t.setup.find(x=>x.control==="renewal")?.value;
      check("新承辦訪談先於新約認領，舊約及計獎不變",()=>a.path==="/api/v1"+detail(f)+"/activities" &&
        a.via==="ui" && a.status===201 && a.role===f.seller && a.match==='"1"' &&
        body(a).activity_evidence_asset_id===f.notes && body(a).customer_response_evidence_id===f.reply &&
        response(a).qualifies_for_attribution && a.before.M12===a.after.M12 && a.before.conversions===a.after.conversions &&
        b.via==="ui" && b.path==="/api/v1"+detail(f)+"/conversion-claims" && b.status===201 &&
        b.role===f.seller && b.match==='"2"' && body(b).sales_activity_ids.includes(response(a).id) &&
        body(b).contract_id===second.contract_service_id && second.contract_id!==f.previous &&
        body(b).finance_transaction_ref===second.payment_id && b.before.M12===b.after.M12 &&
        last(history(f),manager,"probe").items.some(x=>x.state==="active" && x.salesperson_id===a.actor));
      if(key==="F-N01-6" && shots[1].controls.some(x=>x.value===f.reply) && !shots[2].text.includes(response(a).id))
        return blocked("訪談送出後原案未顯示活動證據編號及合格判斷");
      if(key==="F-N01-7" && ui.some(r=>r.role===manager && r.path===endpoint(f) && r.status===404) &&
         !shot.decision) return blocked("主管讀再開發原案 source-case HTTP 404，機會頁沒有裁定表單");
      return pending("再開發尚未完成活動可見回讀及財會歸屬");
    }
    if(scene==="deal" && key==="S12.2-state-5" && a?.status===201 && visible("目前狀態或角色不允許裁定") &&
       !shot.enabled.includes("送出裁定") && !shot.decision?.includes("轉交"))
      return blocked("業務裁定區僅提示迴避，未指明轉交對象");

    if(scene==="rival" && a?.status===201 && shots.at(-1).role===f.other &&
       ui.some(r=>r.role===f.other && r.path===endpoint(f) && r.status===403))
      return blocked("第二位業務 "+f.other+" 讀原案 HTTP 403，未能提出競爭認領");
    if(["release","departure"].includes(scene) && reads(history(f),manager,"probe").length &&
       shots.some(s=>textAt(s,"維護責任時間軸")) && shots.some(s=>s.path===detail(f))) {
      const next=posts.find(r=>r.path.endsWith("/next-actions"));
      if(next?.status===409 && response(next).code==="source_assignment_fixed" && unchanged(next))
        return blocked("指定下一步改承辦 HTTP 409 source_assignment_fixed，原歸屬未變");
      if(!shots.some(s=>s.controls?.some(x=>x.name==="owner_id")) && !last(endpoint(f),manager,"probe").allowed_actions.includes("transfer"))
        return blocked("時間軸無指定接手人，原案亦未提供 transfer");
      return pending("已查時間軸及指定下一步，未完成新承辦核准");
    }
    if(scene==="preview" && !posts.length && reads(source).length && visible("可分派 6 筆") &&
      shot.enabled.includes("產生名單並公平分派") && !last(source).workloads &&
      !shot.controls?.some(x=>x.name==="capacity"))
      return blocked("分派預覽無承辦容量輸入，來源回應無 workloads");
    if(scene==="miss" && posts.length===3 && posts.every(r=>r.status===200 && body(r).outcome==="unreachable") &&
       last(endpoint(f),role,"probe").contacts.length===3 && last(endpoint(f),role,"probe").attempt_limit==null &&
       last(endpoint(f),role,"probe").attempt_cooldown_days==null)
      return blocked("三次未接通後原案未提供上限及冷卻天數");
    if(scene==="rule" && a?.status===200 && b?.status===200 && body(b).action==="simulate" &&
       !("hypothesis" in body(a)) && shots[1].controls && !shots[1].controls.some(x=>x.name==="hypothesis") &&
       key==="E-N01-3")
      return blocked("規則草稿表單與送出本文沒有假設欄位");
    if(scene==="schedule" && posts.length===6 && textAt(shots[5],"生效規則 v2") &&
       !last(source,role,"probe").allowed_actions.includes("stop") && !shots[5].controls.some(x=>x.name==="stop"))
      return blocked("新版已生效，管理頁及 allowed_actions 未提供停派操作");
    if(scene==="coverage" && a?.via==="ui" && a.role===manager && a.status===403 &&
       a.path==="/api/v1/ownership/pool-evaluations" && visible("沒有權限執行政策預演"))
      return key==="S12.4-action-2"?pending("預演 403 後未執行確認回收"):blocked("政策預演 HTTP 403");
    if(scene==="draftPool" && ui.some(c=>c.status===404 && c.path.endsWith("/company-pool-policies/current")) &&
       visible("沒有權限讀取目前公司 Pool 政策")) return blocked("讀取政策 HTTP 404，畫面誤示沒有權限，預演不可用");
    if(scene==="deal" && a?.status===201 && a.via==="ui" && shots.some(s=>
      ["contract_id","finance_transaction_ref","sales_activity_ids"].every(name=>s.inputs?.some(x=>x.name===name && x.editable))))
      return key==="S12.2-state-5"?pending("尚未驗證裁定轉交"):blocked("認領表單要求手填交易、財務與活動編號");
    if(scene==="promise" && a?.path==="/api/v1"+detail(f)+"/activities" && body(a).promise_review==="compliance" &&
      shot.controls?.some(x=>x.name==="activity_type") && !shot.controls.some(x=>x.name==="promise_review"))
      return blocked("記錄活動表單無 promise_review，合規送審 API 回 "+a.status);
    if(scene==="reject" && b?.status===200 && response(b).state==="rejected" &&
       shots[3]?.controls?.some(x=>x.name==="decision") && visible("已駁回"))
      return blocked("裁定只有核准、駁回、列爭議，駁回後未進補證");
    if(scene==="existing" && t.setup?.[0]?.http?.some(r=>r.method==="POST" && r.status===201 &&
       r.path==="/api/v1/crm/opportunities" && response(r).id===f.existing && body(r).customer_id===f.customer &&
       body(r).type==="reactivation" && body(r).reason_code==="pool_redevelopment") &&
       last("/api/v1/crm/opportunities",role,"probe").items.some(x=>x.id===f.existing && x.customer_id===f.customer) &&
       visible(f.customer,"claimed") &&
      shot.controls && !shot.controls.some(x=>x.href?.includes("/crm/opportunities") || x.name.includes("開啟機會")))
      return blocked("認領後公司名單沒有連至原案或新機會的控制項");
    if(scene==="correct" && a?.status===200 && body(a).action==="reclassify" &&
       last(endpoint(f),role,"probe").reclassified && !shot.enabled.includes("送更正覆核"))
      return blocked("更正分類直接生效，未經獨立覆核");
    return pending("未取得 "+scene+" 的完整操作與回讀，原件 "+scene+".json");
  } else if (mode==="interested") {
    if(!a) return pending("未送出需求");
    check("實際回覆時間、通路及需求",()=>writeCase(a,1,200) && body(a).channel==="phone" &&
      body(a).outcome==="interested" && Date.parse(body(a).contacted_at) && response(a).need_confirmed &&
      body(a).need_summary==="客戶要求投資評估" && textAt(shots[1],body(a).need_summary));
    check("送需求評估並回讀",()=>posts.length===2 && b.role===role && b.via==="ui" && b.path===endpoint(f) &&
      b.status===200 && b.match==='"2"' && body(b).action==="request_assessment" && visible("已送需求評估") &&
      version(last(endpoint(f),role,"probe"),3) && last(endpoint(f),role,"probe").assessment_requested_at);
  } else if (mode==="decline" || mode==="stop") {
    if(!a) return pending("未送出結案");
    const row=()=>last(endpoint(f),role,"probe");
    check("拒絕或撤回結案",()=>posts.length===1 && a.via==="ui" && a.role===role && a.path===endpoint(f) &&
      a.status===200 && a.match==='"1"' && body(a).action==="close_failed" && version(response(a),2) &&
      body(a).outcome===(mode==="stop"?"withdrawn":"declined") && row().failure_reason===body(a).outcome &&
      row().opportunity.state==="lost" && visible(mode==="stop"?"客戶撤回要求":"客戶拒絕") && !shot.enabled.includes(save));
    if(mode==="stop") check("撤回時間與停止聯絡，重給同意保留原拒絕",()=>textAt(shots[1],"客戶要求停止聯絡") &&
      !shots[1].enabled.includes(save) && t.setup.filter(x=>x.control==="consent").map(x=>x.args[1]).join()==="false,true" &&
      response(reads(endpoint(f),role,"probe")[0]).failure_reason==="withdrawn" && row().withdrawn_at &&
      Date.parse(body(a).withdrawn_at)===Date.parse(row().withdrawn_at));
  } else if(["decision","ownership","submit"].includes(mode)) {
    if(!b) return pending("未執行主管裁定");
    const dispute=scene==="dispute";
    check("原案業務提出來源與事前活動",()=>a.role===f.seller && a.via==="ui" && a.status===201 &&
      a.path==="/api/v1"+detail(f)+"/conversion-claims" && body(a).application_id===f.application_id &&
      a.match==='"'+response(reads(endpoint(f),f.seller)[0]).opportunity.version+'"' &&
      response(a).opportunity_id===f.opportunity_id && body(a).contract_id===f.contract_service_id &&
      new Set(posts.map(x=>x.key)).size===posts.length &&
      body(a).finance_transaction_ref===f.payment_id && body(a).sales_activity_ids.includes(f.activity_id) &&
      body(a).claimed_salesperson_id===a.actor && response(a).state==="claimed" &&
      response(reads(endpoint(f))[0]).conversion.allowed_actions.includes("decide_conversion") && textAt(shots[3],"已認領","送出裁定"));
    if(mode!=="submit") {
      const decisions=dispute?["dispute","approve"]:["approve"];
      check("同一主管逐版裁定與讀回",()=>posts.length===1+decisions.length && decisions.every((action,i)=>{
        const r=posts[i+1],state=action==="approve"?"approved":"disputed";
        const row=response(reads(endpoint(f),manager,"probe")[i]);
        return r.via==="ui" && r.role===manager && r.actor!==a.actor && r.status===200 &&
          r.path==="/api/v1/crm/conversions/"+response(a).id+"/decision" && r.match==='"'+(i+1)+'"' &&
          body(r).decision===action && body(r).causality_evidence_asset_id===f.ruling.causality_evidence_asset_id &&
          response(r).state===state && response(r).id===response(a).id && response(r).version===i+2 &&
          response(r).finance_transaction_ref===f.payment_id && row.conversion.finance_transaction_ref===f.payment_id &&
          row.conversion.id===response(a).id && row.conversion.state===state &&
          calls.indexOf(r)<shots[i+4].through && shots[i+4].through<=calls.indexOf(reads(endpoint(f),manager,"probe")[i]) &&
          response(reads(endpoint(f))[i]).conversion.allowed_actions.includes("decide_conversion") &&
          row.conversion.version===i+2 && r.before.M12===r.after.M12 && textAt(shots[i+4],i===0 && dispute?"有爭議":"已核准");
      }));
      check("歸屬與促成人",()=>last(endpoint(f)).opportunity.state==="converted" &&
        last(endpoint(f)).facilitator_id===a.actor && visible("核准歸因："+a.actor.slice(0,8)));
      if(mode==="ownership") {
        check("保留舊任歷史",()=>{
        const [old,current]=reads(history(f),manager,"probe").map(response);
        return old.items.length && old.items.every(x=>current.items.some(y=>y.id===x.id));
        });
        check("現任歸屬有效",()=>last(history(f),manager,"probe").items.some(x=>x.salesperson_id===a.actor && x.state==="active"),
          4,s=>s.text.match(/承辦／維護人\s+.+/)?.[0]+"，有效維護人 "+last(history(f),manager,"probe").items
            .filter(x=>x.state==="active").map(x=>x.salesperson_id.slice(0,8)).join("、"));
        for(const field of ["促成人","承辦"]) check("原案列出"+field,()=>visible(field));
      }
      if(key==="S12.2-action-3") check("財會收件及核准版本與交易來源",()=>posts.at(-1).before.inbox!==posts.at(-1).after.inbox &&
        last(endpoint(f)).conversion.approved_salesperson_id===a.actor && last(endpoint(f)).conversion.version===3 &&
        last(endpoint(f)).conversion.finance_transaction_ref===f.payment_id && visible("已核准","促成人"));
      else if(dispute) check("可見爭議計獎凍結",()=>textAt(shots[4],"凍結") && b.after.counts.entries===0,4,s=>s.text.match(/狀態：有爭議.*/)?.[0]);
    }
  } else if(mode==="partial" || mode==="exclusion") {
    if(!a || !shots[2]) return pending("未展開排除或送分派");
    check("排除清單列出事件",()=>response(reads(source)[0]).preview.some(x=>x.signal_id===f.excluded &&
      x.reason!=="eligible") && textAt(shots[2],f.excluded.slice(0,8)));
    check("抽屜顯示排除原因",()=>textAt(shots[2],"沒有依據"));
    for(const field of ["必要條件","排除條件"]) check("規則顯示"+field,()=>textAt(shots[3],field));
    if(mode==="partial") check("六筆分派及一筆未派理由與凍結批次",()=>a.via==="ui" && a.path===source+"/generations" &&
      a.role===manager && a.match==='"1"' && body(a).number===1 && a.status===201 && noAward(a) &&
      visible("已處理 7 筆，分派 6 筆。") && response(a).decisions.some(x=>x.signal_id===f.excluded && !x.opportunity_id && x.reason!=="eligible") &&
      last(source+"/cohorts",manager,"probe").cohorts.some(x=>x.assigned===6 && response(a).decisions.filter(r=>r.opportunity_id).every(r=>x.opportunity_ids.includes(r.opportunity_id))));
    else check("預覽可分派及排除數",()=>textAt(shots[0],"可分派 6 筆","排除或暫緩 1 筆") &&
      shots[0].enabled.includes("產生名單並公平分派"),0);
  } else if(mode==="compare") {
    if(reads(source+"/cohorts").length<2) return pending("尚未取得同條件的第二批");
    check("改價與活動同變時排除比較",()=>!response(reads(source+"/cohorts")[0]).comparisons.length &&
      textAt(shots[2],"新活動","目前缺少相同方案"));
    check("同月方案客群活動與觀察期",()=>last(source+"/cohorts").comparisons.some(x=>x.baseline_number===1 &&
      x.current_number===2 && visible(x.month,x.segment,x.campaign,"v1 → v2") &&
      [1,2].every(n=>last(source+"/cohorts").cohorts.some(r=>r.rule_number===n && !r.immature &&
        ["month","segment","campaign","offer"].every(k=>r[k]===x[k])))));
    if(key==="S12.3-action-2") for(const field of ["價格","分派差異"]) check("比較表顯示"+field,()=>visible(field),3,s=>s.text.match(/.*v1 → v2.*/)?.[0]);
    if(key==="E-N01-1" && !last(source+"/cohorts").comparisons.some(x=>x.review_required))
      return pending("已建同條件 v1／v2，未觸發全體成功率同步下降");
  } else if(mode==="entries" || mode==="commission") {
    if(!ui.some(r=>r.path.includes("/commissions/entries"))) return pending("明細未查詢");
    if(!a) return pending("未執行試算");
    check("獎金試算沿用月結政策及期間且不可付款",()=>{
      const basis=body(t.setup[0].http.find(r=>r.path==="/api/v1/commissions/runs" && r.method==="POST"));
      return a.via==="ui" && a.role==="commission-operator" && a.path==="/api/v1/commissions/previews" &&
        a.status===201 && ["period_start","period_end","policy_id"].every(k=>basis[k]===body(a)[k]) &&
        response(a).live_payable===false && textAt(shots[0],"試算不可付款") && f.month.batch==="approval_pending";
    });
    check("明細連原批次、收受人及金額",()=>ui.some(r=>r.status===200 && r.path.includes("/commissions/entries") &&
      response(r).items.some(x=>x.id===f.month.entries[0].id && x.run_id===f.month.run && visible(x.id,x.run_id,x.amount.amount))));
    for(const title of ["試算（純比較","月結批次","退款調整","發放批次"])
      check("工作台區塊 "+title,()=>textAt(shots[0],title));
    for(const state of ["calculated","approved","exported","adjusted"])
      check("明細狀態篩選 "+state,()=>shot.controls.some(x=>x.name.split("\n").includes(state)));
    check("非零試算含原認列",()=>response(a).lines.some(x=>x.recognition_id===f.month.recognition) &&
      Number(response(a).control_total.amount)>0 && textAt(shots[0],f.month.recognition,"control_total："+response(a).control_total.amount));
  } else if(mode==="undecided") {
    if(!c) return pending("未取得並排試算及核准回應");
    check("月結原批次與比較政策一致",()=>{
      const run=last("/api/v1/commissions/runs/"+f.month.run,role,"probe");
      return run.id===f.month.run && run.entry_count>0 && run.policy_id===body(b).compare_policy_id &&
        [a,b].every(r=>body(r).period_start===run.period_start && body(r).period_end===run.period_end &&
          Date.parse(body(r).revenue_cutoff_at)>=Date.parse(run.revenue_cutoff_at));
    });
    check("未核定政策拒絕核准",()=>c.role==="commission-approver" && c.via==="probe" &&
      c.path==="/api/v1/commissions/policies/"+f.policy.id+"/approval" && body(c).decision==="approve" &&
      c.match==='"'+f.policy.version+'"' && c.status===409 && response(c).code==="policy_unresolved_rules" && unchanged(c));
    check("試算 A 原認列",()=>a.status===201 && body(a).policy_id===f.policy.id && response(a).live_payable===false &&
      response(a).lines.some(x=>x.recognition_id===f.month.recognition) && textAt(shots[1],f.month.recognition,"試算不可付款"));
    check("A/B 同一收入與促成業務",()=>[a,b].every(x=>x.via==="ui" && x.role===role && x.path==="/api/v1/commissions/previews") &&
      b.status===201 && body(b).policy_id===f.policy.id && body(b).compare_policy_id===body(t.setup[0].http.find(r=>r.path==="/api/v1/commissions/runs" && r.method==="POST")).policy_id &&
      response(b).snapshot.rows.some(x=>x.recognition_id===f.month.recognition && x.conversion_id===f.decision.id &&
        x.salesperson_id===f.decision.approved_salesperson_id && visible(x.recognition_id,x.conversion_id,x.salesperson_id,x.basis.amount)));
    check("並排顯示差額且不可付款",()=>response(b).live_payable===false && visible("試算不可付款","獎金池差額",response(b).delta.amount,f.policy.id,body(b).compare_policy_id));
  } else if(mode==="restricted") {
    if(!b) return pending("未完成解除後認領");
    check("限制中拒絕且未變更",()=>a.via==="probe" && a.role===role && a.status===409 && unchanged(a) &&
      a.path===b.path && response(a).code==="pool_entry_not_available" && !response(reads(history(f),manager,"probe")[0]).items.length);
    check("受限時不可領，解除再查可領",()=>!shots[0].enabled.includes("認領") && textAt(shots[0],f.customer,"受限") &&
      shots[1].controls.some(x=>x.name==="認領" && !x.disabled) && b.status===201 && b.via==="ui" && b.role==="sales" && noAward(b) &&
      body(b).salesperson_id===b.actor && response(b).commission_entitlement_granted===false &&
      last(history(f),manager,"probe").items.some(x=>x.salesperson_id===b.actor && x.state==="active") && visible(f.customer,"claimed"));
    for(const field of ["聯絡目的","服務狀態"]) check("解除後顯示"+field,()=>textAt(shots[1],field),1,s=>s.text.split("可重新開發的公司客戶池").at(-1));
  } else if(mode==="refund") {
    if(!a) return pending("未送調整");
    const adj=f.adjustment,trace="/api/v1/commissions/refunds/"+adj.refund+"/trace";
    check("退款回連原分錄、收入認列及收受人",()=>a.via==="ui" && a.role===role && a.status===201 &&
      a.path==="/api/v1/commissions/adjustments" && body(a).original_entry_id===adj.entry &&
      body(a).refund_id===adj.refund && body(a).attributable_recognition_id===adj.recognition &&
      body(a).evidence_asset_id===adj.evidence && response(a).original_recipient_id===adj.recipient &&
      response(a).amount.amount===adj.amount && Number(adj.amount)<0 && textAt(shots[1],response(a).id,"approved",adj.entry));
    check("原批次調整前顯示擬調整",()=>textAt(shots[0],adj.entry,f.month.run,adj.recipient,adj.amount,"建立原批次調整") &&
      response(reads(trace)[0]).items.some(x=>x.original_entry_id===adj.entry && !x.adjustment));
    check("原批次調整後再查",()=>["ui","probe"].every(v=>reads(trace,role,v).length===2 &&
      last(trace,role,v).items.some(x=>x.original_entry_id===adj.entry && x.adjustment.id===response(a).id)) &&
      textAt(shots[1],f.month.run));
    check("原分錄已調整",()=>
      last("/api/v1/commissions/entries",role,"probe").items.some(x=>x.id===adj.entry && x.state==="adjusted" && x.run_id===f.month.run));
    if(key==="C-E03") {
      if(!shots[3]) return pending("未開啟原明細及績效頁");
      const original=f.month.entries.find(x=>x.id===adj.entry);
      const net=(Number(original.amount)+Number(adj.amount)).toFixed(2);
      check("原明細金額與已調整狀態",()=>textAt(shots[2],adj.entry,"adjusted",original.amount) &&
        last("/api/v1/commissions/entries",role).items.some(x=>x.id===adj.entry && x.state==="adjusted" &&
          x.amount.amount===original.amount && x.run_id===f.month.run),2);
      check("原批次淨額 "+net+"，接 BONUS、LEDGER",()=>shots.slice(1,3).some(s=>textAt(s,adj.entry,"淨額",net)),
        2,()=>original.amount+"，調整 "+adj.amount+"（"+shots[1].file+"），淨額欄 "+shots[2].text.includes("淨額"));
      check("調整回寫原績效，接 BONUS、LEDGER",()=>last(source+"/cohorts",manager).cohorts.some(x=>
        x.opportunity_ids.includes(f.opportunity_id) && x.adjustment_id===response(a).id) &&
        shot.cohorts.some(x=>x.links.includes("#"+detail(f)) && x.text.includes(adj.amount)),3,()=>shot.cohorts[0].columns.join("／"));
    }
    check("原績效保留成交",()=>last(endpoint(f),manager,"probe").conversion.id===f.decision.id &&
      last(source+"/cohorts",manager,"probe").cohorts.some(x=>x.opportunity_ids.includes(f.opportunity_id)));
  } else if(mode==="small") {
    if(reads(source+"/cohorts").length<2) return pending("尚未補齊可比樣本");
    const batch=i=>response(reads(source+"/cohorts")[i]).cohorts.find(x=>x.segment==="既有客戶");
    if(key==="S12.3-state-4") check("樣本限制的拆分建議",()=>shots[1].cohorts.some(x=>x.open && x.text.includes("拆分")),1,s=>s.cohorts.find(x=>x.open).text);
    check("兩筆不足時不排名，成熟六筆後同批重算",()=>batch(0).sample===2 && batch(0).success_rate===null &&
      batch(0).data_completeness==="insufficient_sample" && textAt(shots[1],"2／2","樣本不足","不可計算") &&
      batch(1).sample===6 && batch(1).success_rate===0 && batch(1).data_completeness==="sufficient" &&
      batch(0).opportunity_ids.every(id=>batch(1).opportunity_ids.includes(id)) && visible("既有客戶","6／6"));
  } else if(mode==="early" || mode==="outcomes") {
    if(posts.length!==2) return pending("尚未記錄同批未接通及拒絕");
    check("同批未接通、拒絕與四筆未聯絡",()=>posts.every((r,i)=>r.via==="ui" && r.role===f.sellers[i] &&
      r.match==='"1"' && r.status===200 && r.path===endpoint(f.rows[i]) && body(r).outcome===["unreachable","declined"][i] &&
      response(r).opportunity.id===f.rows[i].opportunity_id && response(r).opportunity.version===2 &&
      same(response(r),last(r.path,r.role,"probe")) && noAward(r) && textAt(shots[i],i?"客戶拒絕":"同批未接通")) &&
      f.rows.slice(2).every((row,j)=>last(endpoint(row),f.sellers[j+2],"probe").contacts.length===0));
    if(mode==="outcomes") for(const field of ["未接通","拒絕","未聯絡"]) check("下鑽列出"+field,()=>textAt(shots[3],field),3,s=>s.cohorts.find(x=>x.open).text.split("下鑽").at(-1));
    if(mode==="early") for(const field of ["預計成熟","已觀察"]) check("批次顯示"+field,()=>shots[2].cohorts.some(x=>x.text.includes(field)),2,s=>s.cohorts[0].text);
    check("未成熟批次不作最終排名",()=>last(source+"/cohorts").cohorts.some(x=>x.immature===6 && x.success_rate===null &&
      x.successes===0 && f.rows.every(y=>x.opportunity_ids.includes(y.opportunity_id))) && visible("不可計算","觀察期"));
  } else if (mode==="context") {
    check("入選事實及上次互動",()=>textAt(shots[0],"入選依據","需求與服務差距","上次聯絡","尚未聯絡","待聯絡") &&
      shots[0].anchor.includes("待聯絡") && version(response(reads(endpoint(f))[0]),1) &&
      !response(reads(endpoint(f))[0]).contacts.length && response(reads(endpoint(f))[0]).sources.length &&
      reads(endpoint(f))[0].actor===response(reads(endpoint(f))[0]).opportunity.owner_id &&
      calls.indexOf(reads(endpoint(f))[0])<shots[0].through && shots[0].through<=calls.indexOf(a));
  } else if (mode==="payment") {
    const contract=()=>reads("/api/v1/contracts/"+f.contract_id,"contract-operator","probe").map(response);
    const before=()=>response(reads(endpoint(f))[0]), after=()=>last(endpoint(f));
    check("付款未明，契約與歸屬保留",()=>textAt(shots[0],"公司承接已確認","收款待確認") &&
      before().conversion.id===f.claim.id && before().conversion.version===1 && before().conversion_progress.paid===false &&
      contract().length===2 && contract()[0].state==="accepted" && contract()[0].company_accepted_at &&
      contract()[0].company_accepted_at===contract()[1].company_accepted_at);
    check("不可提前核准計獎",()=>posts.length===1 && a.role===manager && a.via==="probe" && a.status===409 &&
      a.match==='"1"' && a.path==="/api/v1/crm/conversions/"+f.claim.id+"/decision" && body(a).decision==="approve" &&
      response(a).code==="source_conversion_not_effective" && unchanged(a) &&
      last(endpoint(f),role,"probe").conversion.state==="claimed");
    check("查明後接續同一交易",()=>visible("收款已確認","權益已確認") &&
      after().conversion.id===f.claim.id && after().conversion.finance_transaction_ref===f.payment_id &&
      after().conversion_progress.paid && after().conversion_progress.active && t.setup.filter(x=>x.control==="pay").length===1);
  } else if (mode==="denied" || mode==="tenant") {
    check("阻擋畫面及無編輯權",()=>(visible("此資源超出你的授權範圍") ||
      (mode==="tenant" && (visible("resource_not_found") || visible("此機會不存在")))) && !shot.enabled.includes(save));
    check("原角色與隔離身分",()=>role!==f.seller && (mode!=="tenant" || (uuid(f.tenant) && uuid(t.tenant) && f.tenant!==t.tenant)));
    check("拒絕讀寫且無事件",()=>posts.length===1 && a.via==="probe" && a.role===role &&
      a.path===endpoint(f) && a.match==='"1"' && body(a).action==="record_outcome" &&
      a.status===(mode==="tenant"?404:403) && response(a).code===(mode==="tenant"?"resource_not_found":"opportunity_not_owned") && unchanged(a) &&
      ui.some(r=>r.path===a.path && r.role===role && r.method==="GET" && r.status===a.status && response(r).code===response(a).code));
    check("原承辦讀回原版",()=>version(last(endpoint(f),f.seller,"probe"),1) &&
      !last(endpoint(f),f.seller,"probe").contacts.length && calls.indexOf(a)<calls.indexOf(reads(endpoint(f),f.seller,"probe").at(-1)));
  } else if (mode==="unknown") {
    check("衝突比較及未寫入",()=>posts.length===4 && writeCase(a,1,200) && writeCase(b,1,412) &&
      response(b).code==="stale_version" && unchanged(b) && textAt(shots[1],"他人已修改此物件","另一視窗已記錄") &&
      shots[1].through>calls.indexOf(b) && shots[1].through<=calls.indexOf(c));
    check("結果未知且停送",()=>writeCase(c,2,200) && c.lost && b.body===c.body &&
      textAt(shots[2],"結果未知","查詢沿用原操作編號") && !shots[2].enabled.includes(save) &&
      shots[2].enabled.includes("查詢原筆") && shots[2].through>calls.indexOf(c) && shots[2].through<=calls.indexOf(d));
    check("原鍵查詢及唯一結果",()=>writeCase(d,2,200) && c.key===d.key && c.body===d.body &&
      new Set([a.key,b.key,c.key]).size===3 && same(response(c),response(d)) && unchanged(d) &&
      d.headers["idempotency-replayed"]==="true" && visible("明天再撥","另一視窗已記錄","聯絡紀錄") &&
      version(last(endpoint(f),role,"probe"),3) &&
      same(last(endpoint(f),role,"probe").contacts.map(x=>x.next_step),["明天再撥","另一視窗已記錄"]));
  } else if (mode==="capacity") {
    check("容量不足原批待派",()=>posts.length===2 && a.status===409 && response(a).code==="no_assignee" &&
      unchanged(a) && textAt(shots[1],"目前沒有可承接的業務","待派 6") && last(source,manager,"probe").decisions.length===0);
    check("同六筆恢復並只派一次",()=>[a,b].every(r=>r.path===source+"/generations" && r.via==="ui" &&
      r.role===manager && r.match==='"1"' && body(r).number===1) && b.status===201 && a.key!==b.key && noAward(b) &&
      visible("已處理 6 筆，分派 6 筆。","已分派 6 筆") && new Set(response(b).decisions.map(r=>r.opportunity_id)).size===6 &&
      same(last(source,manager,"probe").preview.map(x=>x.signal_id),response(b).decisions.map(x=>x.signal_id)) &&
      last(source+"/cohorts",manager,"probe").cohorts[0].assigned===6);
  } else if (mode==="sample" || mode==="schedule") {
    const actions=mode==="sample"?["draft","simulate","submit","revise","simulate"]:["draft","simulate","submit","approve"];
    const rules=posts.filter(r=>r.path===source+"/rules");
    check("逐次版本、角色與指令",()=>posts.length===(mode==="sample"?5:6) && new Set(posts.map(r=>r.key)).size===posts.length &&
      actions.every((action,i)=>{
        const r=rules[i];
        return r.via==="ui" && r.status===200 && r.role===(action==="approve"?role:manager) &&
          r.path===source+"/rules" && body(r).number===2 && body(r).action===action &&
          r.match==='"'+Math.max(i,1)+'"' && response(r).revision===i+1 && response(r).number===2;
      }));
    if(mode==="sample") {
      check("誤判樣本退回再試算",()=>textAt(shots[2],"抽樣不合格","客戶只索取簡章") &&
        response(c).status==="sample_failed" && body(c).sample[0].finding==="misjudged" &&
        response(c).sample_review.rows[0].signal_id===body(c).sample[0].signal_id &&
        body(d).settings.minimum_signals===2 && response(d).simulation===null &&
        visible("試算結果") && response(posts[4]).status==="simulated" &&
        last(source,manager,"probe").active_rule===1 && !last(source,manager,"probe").decisions.length);
    } else {
      const approval=posts[4],run=posts[5];
      if(!run || !shots[7]) return pending("未完成兩次分派及績效下鑽");
      check("異人核准未來生效",()=>textAt(shots[2],"已送覆核") && textAt(shots[4],"已核准，待生效") &&
        response(approval).maker_id===a.actor && response(approval).checker_id===approval.actor && a.actor!==approval.actor &&
        response(approval).status==="approved" && textAt(shots[5],"生效規則 v2"),4);
      check("生效前已分派舊版",()=>textAt(shots[3],"生效規則 v1","已處理 6 筆，分派 6 筆。") &&
        d.role===manager && d.match==='"1"' && shots[3].through>calls.indexOf(d) && shots[3].through<=calls.indexOf(approval),3);
      check("新版僅分派新增事件",()=>run.role===role && run.match==='"4"' && response(run).decisions[0].signal_id===t.event &&
        last(source,role,"probe").active_rule===2 && textAt(shots[5],"已處理 1 筆，分派 1 筆。"),5);
      for(const [i,post] of [d,run].entries()) {
        const count=i?1:6,version=i+1,picture=shots[6+i];
        check("績效下鑽原批次 v"+version,()=>{
          const rows=response(post).decisions;
          const panel=picture.cohorts.find(x=>x.open && x.text.includes("・v"+version+"・"));
          return post.via==="ui" && post.status===201 && post.path===source+"/generations" && body(post).number===version &&
            rows.length===count && panel.links.length===count && rows.every(x=>x.rule_number===version && uuid(x.opportunity_id) &&
              panel.links.includes("#"+detail(x)) && panel.text.includes(x.opportunity_id.slice(0,8))) &&
            ["ui","probe"].every(v=>last(source+"/cohorts",role,v).cohorts.some(x=>x.rule_number===version &&
              x.assigned===count && rows.every(r=>x.opportunity_ids.includes(r.opportunity_id))));
        },6+i);
      }
    }
  } else if (mode==="miss") {
    check("未接通只累計嘗試，原指派不變",()=>posts.length===3 && new Set(posts.map(x=>x.key)).size===3 &&
      posts.every((r,i)=>writeCase(r,i+1,200) && body(r).outcome==="unreachable" && !body(r).need_summary &&
        !body(r).contacted_at && !response(r).need_confirmed && response(r).contacts.length===i+1 &&
        response(r).assigned_at===response(reads(endpoint(f))[0]).assigned_at &&
        textAt(shots[i+1],"未接通","第 "+(i+1)+" 次未接")) &&
      version(last(endpoint(f),role,"probe"),4) && last(endpoint(f),role,"probe").contacts.length===3 &&
      last(source+"/cohorts",manager,"probe").cohorts.some(x=>x.rule_number===1 && x.assigned===6 &&
        x.opportunity_ids.includes(f.opportunity_id) && x.valid_demand===0 && x.successes===0));
  } else if (mode==="contact" || mode==="takeover" || mode==="todo") {
    if(mode==="todo") check("只有原案約定工作",()=>last("/api/v1/crm/worklists",role,"probe").items.filter(x=>x.opportunity_id===f.opportunity_id).length===1 &&
      visible("客戶約定下週再談","約定時間") && body(a).next_step_due_at);
    if(mode==="todo") check("S12.1 原案待辦連結",()=>shots.some(s=>s.path===board &&
      s.controls.some(x=>x.href==="#"+path)) && ui.some(r=>r.path.startsWith("/api/v1/crm/worklists?") &&
        r.role===f.seller && r.status===200 && response(r).items.some(x=>x.opportunity_id===f.opportunity_id)));
    if(mode==="takeover") check("承辦與維護人分列且未改派",()=>visible("承辦／維護人") &&
      t.people.some(p=>p.key===f.other && p.actor_id!==a.actor && uuid(p.actor_id) &&
        [response(reads(endpoint(f))[0]),last(endpoint(f)),last(endpoint(f),role,"probe")].every(x=>x.current_maintenance_owner_id===p.actor_id) &&
        [shots[0],shot].every(s=>textAt(s,a.actor.slice(0,8)+"／"+p.actor_id.slice(0,8)))) &&
      a.before.M11===a.after.M11);
    if(scene==="returnList") {
      if(!a) return pending("未從清單開啟原案");
      check("從清單開啟並返回同一列",()=>shots[0].path===board && shots[1].path===path && shot.path===board &&
        [shots[0],shot].every(s=>s.controls.some(x=>x.href==="#"+path)) && reads(source).length>=2);
    }
    check("暫緩與原案約定",()=>posts.length===1 && writeCase(a,1,200) && body(a).outcome==="deferred" &&
      textAt(scene==="returnList"?shots[2]:shot,"等客戶回覆","約定時間","客戶約定下週再談") && version(last(endpoint(f)),2) &&
      last(endpoint(f)).next_step==="客戶約定下週再談" &&
      Date.parse(body(a).next_step_due_at)===Date.parse(last(endpoint(f)).next_step_due_at));
  } else if (mode==="mature" || mode==="cohort") {
    if(mode==="cohort" && !shot.cohorts?.some(x=>x.open)) return pending("未展開原批");
    if(mode==="cohort") check("同批下鑽六筆",()=>shot.cohorts.some(x=>x.open && x.links.length===6));
    check("成熟整批下鑽",()=>!posts.length && visible("6／6","指派時間","下鑽 6 筆機會","v1") &&
      last(source+"/cohorts").cohorts.some(r=>r.rule_number===1 && r.denominator===6 && r.assigned===6 &&
        r.immature===0 && r.successes===0 && r.assigned_from && r.assigned_through &&
        new Set(r.opportunity_ids).size===6 && f.rows.length===6 &&
        f.rows.every(x=>r.opportunity_ids.includes(x.opportunity_id) && visible(x.opportunity_id.slice(0,8)))));
  } else if (mode==="assign" || mode==="allocation") {
    check("六筆唯一分派",()=>posts.length===1 && a.via==="ui" && a.path===source+"/generations" &&
      a.role===manager && a.status===201 && a.match==='"1"' && body(a).number===1 &&
      textAt(shots[1],"已處理 6 筆，分派 6 筆。","已分派 6 筆") && noAward(a) && response(a).decisions.length===6 &&
      new Set(response(a).decisions.map(r=>r.opportunity_id)).size===6 &&
      response(a).decisions.every(r=>uuid(r.owner_id) && uuid(r.opportunity_id) && r.rule_number===1 && r.assigned_at));
    if(mode==="allocation") check("S12.3 核對同一批分母",()=>shot.path===funnel && visible("下鑽 6 筆機會","樣本／分母") &&
      last(source+"/cohorts").cohorts.some(x=>x.assigned===6 && x.immature+x.denominator===6 &&
        response(a).decisions.every(y=>x.opportunity_ids.includes(y.opportunity_id) && visible(y.opportunity_id.slice(0,8)))));
    check("批次零成交讀回",()=>calls.indexOf(a)<shot.through && calls.indexOf(reads(source+"/cohorts",manager,"probe").at(-1))>calls.indexOf(a) && last(source+"/cohorts",manager,"probe").cohorts.some(r=>
      r.assigned===6 && !r.successes && r.rule_number===1 && response(a).decisions.every(x=>r.opportunity_ids.includes(x.opportunity_id))));
  } else if(mode==="sampling") {
    if(!c || !shots[4]) return pending("未完成兩筆抽樣送審");
    check("草稿試算與送審版本",()=>posts.length===3 && new Set(posts.map(r=>r.key)).size===3 &&
      posts.every((r,i)=>r.role===manager && r.via==="ui" && r.path===source+"/rules" && r.status===200 &&
        r.match==='"'+[1,1,2][i]+'"' && body(r).number===2 && body(r).action===["draft","simulate","submit"][i] &&
        response(r).revision===i+1) && last(source,manager,"probe").active_rule===1);
    for(const [i,finding] of ["misjudged","data_missing"].entries()) {
      check(i?"排除抽樣資料缺漏":"命中抽樣誤派",()=>{
        const row=body(c).sample.find(x=>x.finding===finding);
        const candidate=response(b).simulation.candidates.find(x=>x.signal_id===row.signal_id);
        return (i?candidate.reason!=="eligible" && row.signal_id===f.excluded:candidate.reason==="eligible") &&
          row.reason===(i?"同意紀錄漏傳":"屬原服務問題") && shots[2+i].controls.some(x=>x.value===finding) &&
          response(c).sample_review.rows.some(x=>x.signal_id===row.signal_id && x.finding===finding && x.reason===row.reason) &&
          visible("抽樣紀錄",candidate.customer_id.slice(0,8),i?"資料缺漏":"誤判",row.reason);
      });
    }
  } else if (mode==="rule" || mode==="simulation") {
    if(mode==="simulation") {
      for(const [field,title] of [["baseline","生效版本 v1"],["draft","這個版本"]])
        check(title+"符合條件筆數",()=>visible(title+"：符合條件 "+response(b).simulation[field].find(x=>x.reason==="eligible").count));
      check("試算標示僅供審閱",()=>visible("僅供審閱","沒有分派"));
      check("試算未宣稱成效",()=>!/證實有效|證明有效|成效提升|新規則有效/.test(shot.text));
    }
    if(key==="S12.3-action-3") {
      check("績效頁連回來源規則",()=>shots[0].path===funnel && shots[0].controls.some(x=>x.href==="#"+board &&
        x.name.includes("查看來源規則與候選")),0);
      check("新草稿保留歷史版本",()=>textAt(shots[2],"v2・草稿","生效規則 v1") &&
        same(response(reads(source)[0]).rules.find(x=>x.number===1),last(source,manager,"probe").rules.find(x=>x.number===1)),2);
    }
    check("試算草稿且不派案",()=>posts.length===2 && [a,b].every((r,i)=>r.via==="ui" && r.role===manager &&
      r.path===source+"/rules" && r.status===200 && r.match==='"1"' && body(r).number===2 &&
      body(r).action===["draft","simulate"][i] && response(r).revision===i+1 && response(r).maker_id===r.actor) &&
      visible("試算結果","沒有分派") && response(b).status==="simulated" &&
      last(source,manager,"probe").active_rule===1 && !last(source,manager,"probe").decisions.length);
  } else if (mode==="outage") {
    if(shots.length<3) return pending("未操作故障前分派草稿或恢復");
    const confirm="產生名單並公平分派";
    check("故障前預覽確認鍵可用",()=>shots[0].enabled.includes(confirm));
    check("故障時待派不可計算",()=>textAt(shots[1],"候選數不可計算","待派 不可計算") && response(reads(source)[1]).feed_state==="unavailable");
    check("故障時停用分派確認鍵",()=>!shots[1].enabled.includes(confirm));
    check("未送分派",()=>posts.every(r=>r.path===source+"/rules" && r.status===200 && r.role===manager && body(r).action==="draft"));
    check("恢復後預覽確認鍵可用",()=>shot.enabled.includes(confirm),2,s=>JSON.stringify(s.enabled));
    check("恢復原六筆預覽",()=>visible("可分派 6 筆","待派 6") && last(source).preview.length===6 && last(source).active_rule===1 &&
      same(response(reads(source)[0]).preview.map(x=>x.signal_id),last(source).preview.map(x=>x.signal_id)));
  } else {
    if(mode==="unearned") check("未成交前無計獎依據",()=>!last("/api/v1/commissions/entries","commission-operator","probe").items.length &&
      textAt(shots[0],"先點不代表先得獎金") && response(a).commission_entitlement_granted===false);
    if(mode==="race" && !item.expect) {
      check("衝突畫面保留首次聯絡期限",()=>shots[2].controls.some(x=>x.value===body(b).first_contact_due_at.slice(0,16)),2);
      check("重讀後畫面顯示目前負責人",()=>visible(a.actor.slice(0,8)),-1,s=>s.text.split("可重新開發的公司客戶池").at(-1));
      check("重讀名單為勝方",()=>
      ui.some(r=>calls.indexOf(r)>calls.indexOf(b) && r.role==="sales-2" && r.path.split("?")[0]===pool &&
        response(r).items.some(x=>x.customer_id===f.customer && x.claimed_by===a.actor)));
    }
    if(mode==="claim" && !item.expect) {
      check("認領回傳機會編號",()=>uuid(response(a).opportunity_id),1,()=>"opportunity_id="+String(response(a).opportunity_id));
      check("名單提供機會連結",()=>shot.controls.some(x=>x.href==="#/crm/opportunities/"+response(a).opportunity_id),-1,s=>"可見連結 "+JSON.stringify(s.controls.filter(x=>x.href).map(x=>x.href)));
      check("名單顯示負責人",()=>visible(a.actor.slice(0,8)),-1,s=>s.text.split("可重新開發的公司客戶池").at(-1));
    }
    const entry = ()=>response(ui.find(r=>r.path.split("?")[0]===pool && r.role==="sales")).items.find(x=>x.customer_id===f.customer);
    check("原可用版本及唯一認領",()=>posts.length===(mode==="race"?2:1) && entry().state==="available" &&
      a.via==="ui" && a.role==="sales" && a.status===201 && a.match==='"'+entry().version+'"' &&
      a.path==="/api/v1/ownership/pool-entries/"+entry().id+"/claim" && body(a).salesperson_id===a.actor &&
      response(a).source_pool_entry_id===entry().id && response(a).commission_entitlement_granted===false &&
      noAward(a) && textAt(shots[0],"首次聯絡期限","認領","先點不代表先得獎金"));
    check("歷史保留勝方",()=>last(history(f),manager,"probe").items.filter(r=>r.state==="active").length===1 &&
      last(history(f),manager,"probe").items.some(r=>r.state==="active" && r.salesperson_id===a.actor) &&
      calls.indexOf(reads(history(f),manager,"probe").at(-1))>calls.indexOf(posts.at(-1)));
    if (mode==="race") {
      check("舊版拒絕",()=>b.role==="sales-2" && b.via==="ui" &&
      b.path===a.path && b.status===412 && b.match===a.match && b.key!==a.key && unchanged(b));
      if(!item.expect) check("衝突後提示重新整理",()=>textAt(shots[2],"重新整理"),2);
    }
    else check("重新載入不再可領",()=>!shot.enabled.includes("認領") && visible(f.customer,"claimed") &&
      ui.some(r=>calls.indexOf(r)>calls.indexOf(a) && r.path.split("?")[0]===pool && r.status===200 &&
        response(r).items.some(x=>x.customer_id===f.customer && x.id===entry().id && x.state==="claimed" &&
          x.version===entry().version+1 && x.claimed_by===a.actor && !x.allowed_actions.includes("claim_pool_customer"))));
  }
  if(mode==="stop") return pending("撤回與恢復同意已操作，履約必要通知依據及重啟聯絡尚未驗，接 OPPORTUNITY");
  if(mode==="unearned") return pending("只驗未成交分支，正常自動續訂與認領後獎金基礎尚未驗，接 SUBSCRIPTION、BONUS");
  if(key==="E-E01") check("比較頁明示多重變動不可歸因",()=>/多重變動|同時變更/.test(shots[2].text) && /不可直接歸因|無法歸因/.test(shots[2].text),2,s=>s.text.match(/目前缺少相同.*/)?.[0]);
  const failed = checks.filter(x=>!x.ok);
  return result(failed.length?"failed":"passed",failed.length?"":"可見結果及原件一致");
}

const target = {os:"win32",channels:["chrome","msedge"],width:1440,height:900,locale:"zh-TW",zone:"Asia/Taipei"};
const product = "72ec973a42b4e3a4f9af4533e1ce490bb896a286";
export function summarize(traces) {
  const results = plan.map(item=>{
    const t=traces[item.scene];
    return {...assess(item,t,traces),trace:item.scene+".json",
      evidence:[item.scene,...dependencies[item.id]??[]].map(name=>{
        const {shots,calls,setup}=traces[name];
        return {name,preparation:setup?.map(s=>s.control)??[],screens:shots.map(s=>[s.role,s.path,s.anchor]),
          http:calls.map(c=>[c.via,c.role,c.method,c.path,c.match??null,c.status])};
      }),pictures:[item.scene,...dependencies[item.id]??[]].flatMap(name=>traces[name].shots.map(s=>s.file))};
  });
  const count = status=>results.filter(x=>x.status===status).length;
  const totals = {total:results.length,executed:count("passed")+count("failed"),
    passed:count("passed"),failed:count("failed"),not_run:count("not_run")};
  const toolErrors=Object.values(traces).filter(x=>x.error).map(x=>({scene:x.scene,error:x.error}));
  const dateLimits=Object.values(traces).flatMap(t=>t.shots).filter(s=>s.dateControl && (!s.nativeDate?.length ||
    s.nativeDate.some(x=>/^(mm|dd|yyyy|am|pm)$/i.test(x.trim())))).map(s=>({file:s.file,fields:s.nativeDate??[]}));
  return {results,totals,toolErrors,dateLimits};
}
function channelIndex(dir,meta,channel) {
  const browser = read(join(dir,"browser.json")), files={}, traces={};
  assert.deepEqual(browser.meta,meta);
  assert.equal(browser.executable,channel+".exe");
  assert.equal(browser.os,target.os);
  assert.deepEqual(browser.languageFlags,["--lang=zh-TW"]);
  assert.match(browser.version,/^\d+\.\d+\.\d+\.\d+$/);
  function include(name) {
    assert.ok(!Object.hasOwn(files,name));
    return files[name]=hash(readFileSync(join(dir,name)));
  }
  include("browser.json");
  for (const scene of names) {
    const name=scene+".json";
    include(name);
    const t=traces[scene]=read(join(dir,name));
    assert.deepEqual(t.meta,meta);
    assert.equal(t.scene,scene);
    assert.equal(t.channel,channel);
    assert.ok(t.error || t.shots.length);
    for(const [i,s] of t.shots.entries()) {
      assert.equal(s.file,scene+"-"+i+".png");
      assert.equal(s.sha256,include(s.file));
      assert.equal(s.binding,hash(JSON.stringify([meta,channel,scene,i,s.sha256,s.path,s.role,s.through,s.text])));
    }
  }
  assert.deepEqual(readdirSync(dir).sort(),Object.keys(files).sort());
  return {browser,files,...summarize(traces)};
}
export function rebuild(root,meta) {
  assert.equal(meta.product,product);
  assert.match(meta.tool,/^[a-f0-9]{40}$/);
  assert.notEqual(meta.tool,product);
  for(const key of ["run","attempt"]) assert.match(meta[key],/^[1-9]\d*$/);
  assert.deepEqual(read(join(root,"run.json")),{meta,target});
  const channels={};
  for(const channel of target.channels) channels[channel]=channelIndex(join(root,channel),meta,channel);
  return {meta,target,plan,channels};
}
export function verify(root,meta) {
  const expected = rebuild(root,meta);
  assert.ok(same(read(join(root,"receipt.json")),expected),"收據與原件重算不符");
  assert.equal(readFileSync(join(root,"report.md"),"utf8"),report(expected));
  return expected;
}

function bridge(python) {
  const child = spawn(python,["-B",fileURLToPath(new URL("./run_attribution.py",import.meta.url)),"bridge"],
    {stdio:["pipe","pipe","inherit"],env:{...process.env,PYTHONUTF8:"1"}});
  let queue=Promise.resolve(),error;
  child.on("error",e=>error=e);
  child.stdin.on("error",e=>error=e);
  const closed=new Promise(done=>child.once("close",done));
  const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  function send(message) {
    const pending=queue.then(async()=>{
      if (error) throw error;
      child.stdin.write(JSON.stringify(message)+"\n");
      const line=await lines.next();
      if(line.done) throw new Error("正式 TestClient 提前結束");
      return JSON.parse(line.value);
    });
    queue=pending.catch(()=>{});
    return pending;
  }
  return {send,async close(){await queue;child.stdin.end();assert.equal(await closed,0);}};
}
async function exercise(browser,python,dir,t) {
  const api=bridge(python), pages=[], scene=t.scene;
  let page,people,drop=false;
  const control=async(control,...args)=>{
    const record=await api.send({control,args});
    t.setup.push({control,args,...record});
    if(record.error) throw new Error(record.error);
    return record.value;
  };
  async function http(via,path,method,headers,body) {
    const request={path,method,headers,body,readback:method==="GET" && t.calls.at(-1)?.method==="POST"};
    if(!path.startsWith("/api/v1/")) return api.send(request);
    const person=people.find(x=>x.authorization===headers.authorization);
    const call={via,path,method,body,role:person?.key,actor:person?.actor_id,roles:person?.roles,
      match:headers["if-match"]??null,key:headers["idempotency-key"]??null};
    t.calls.push(call);
    Object.assign(call,await api.send(request));
    return call;
  }
  async function probe(role,path,data,version) {
    const headers={authorization:people.find(p=>p.key===role).authorization};
    if(data) Object.assign(headers,{"content-type":"application/json","idempotency-key":randomUUID(),"if-match":'"'+version+'"'});
    return http("probe",path,data?"POST":"GET",headers,data?JSON.stringify(data):null);
  }
  async function open(role,path) {
    const tab=await browser.newPage({viewport:{width:1440,height:900},locale:target.locale,timezoneId:target.zone,serviceWorkers:"block"});
    pages.push(tab);
    tab.setDefaultTimeout(9000);
    tab.on("pageerror",e=>t.errors.push(String(e)));
    await tab.route("**/*",async route=>{
      const req=route.request(),url=new URL(req.url());
      try {
        assert.equal(url.origin,origin);
        if(url.pathname.startsWith("/admin/"))
          return await route.fulfill({path:join(resolve("apps/admin/dist"),url.pathname.slice(7)||"index.html")});
        const c=await http("ui",url.pathname+url.search,req.method(),req.headers(),req.postData());
        if(drop && c.method==="POST" && c.path===endpoint(t.fixture)) {
          c.lost=true; drop=false;
          return await route.abort("connectionfailed");
        }
        await route.fulfill({status:c.status,headers:c.headers,body:c.raw});
      } catch(e) {
        t.error=String(e);
        await route.abort().catch(()=>{});
      }
    });
    await tab.goto(origin+"/admin/?as="+role+"#"+path,{waitUntil:"networkidle"});
    return tab;
  }
  // Read Chromium's rendered native edit fields without modifying the page.
  async function nativeDate(tab) {
    const cdp=await tab.context().newCDPSession(tab);
    try {
      const {root}=await cdp.send("DOM.getDocument",{depth:-1,pierce:true});
      const values=[];
      function walk(node,inside=false) {
        const date=node.nodeName==="INPUT" && node.attributes?.some((attr,i,arr)=>
          attr==="type" && ["datetime-local","date"].includes(arr[i+1]));
        if(inside && node.nodeName==="#text") values.push(node.nodeValue);
        for(const child of node.shadowRoots??[]) walk(child,inside || date);
        for(const child of node.children??[]) walk(child,inside);
      }
      walk(root);
      return values;
    } finally {await cdp.detach();}
  }
  async function capture(tab,anchor,retries=2) {
    await tab.evaluate(()=>document.fonts.ready.then(()=>true));
    const index=t.shots.length, file=scene+"-"+index+".png";
    const business=tab.locator(".screen");
    await business.getByText("維護責任時間軸載入中…",{exact:true}).waitFor({state:"hidden"});
    const dialog=business.locator("dialog[open]");
    const scope=await dialog.count()?dialog:business;
    const loc=anchor && scope.getByText(anchor,{exact:false}).first();
    const element=loc && await loc.isVisible()?loc:tab.locator(".screen h1,.screen h2,.screen [role=alert],.screen h3").first();
    const chosen=await element.isVisible()?element:business;
    const observe=()=>chosen.evaluate(el=>{
      el.scrollIntoView({block:"center",behavior:"instant"});
      const r=el.getBoundingClientRect();
      let x=r.x+r.width/2,y=r.y+r.height/2;
      for(const fraction of [0.5,0.25,0.75,0.05]) {
        const point=r.x+r.width*fraction;
        if(el.contains(document.elementFromPoint(point,y))) {x=point;break;}
      }
      const root=document.querySelector(".screen");
      const region=root.querySelector("dialog[open]")??root;
      const date=root.querySelector('input[type="datetime-local"],input[type="date"]');
      const validation=document.createElement("input");
      validation.required=true;
      return {
        decision:region.querySelector('[aria-labelledby="decision-form"]')?.innerText??null,
        cohorts:[...region.querySelectorAll('[aria-label="原型 07 業務績效與篩選品質"] section')].filter(x=>x.querySelector("details"))
          .map(x=>({open:x.querySelector("details").open,text:x.innerText,editors:x.querySelectorAll("form,button,input").length,
            columns:[...x.querySelectorAll("thead th")].map(y=>y.innerText),links:[...x.querySelectorAll("details a")].map(y=>y.hash)})),
        nativeMessage:validation.validationMessage,dateControl:date?.type??null,
        controls:[...region.querySelectorAll("button,a,input,select,textarea")].filter(b=>b.getClientRects().length)
          .map(b=>({name:b.name||b.innerText.trim(),href:b.getAttribute("href"),disabled:b.disabled,value:b.value})),
        x,y,exposed:el.contains(document.elementFromPoint(x,y)),anchor:el.innerText.trim(),
        text:region.innerText,role:document.querySelector(".identity select")?.value??null,
        path:location.hash.slice(1),locale:navigator.language,lang:document.documentElement.lang,
        zone:Intl.DateTimeFormat().resolvedOptions().timeZone,
        inputs:[...region.querySelectorAll("input[name]")].filter(b=>b.getClientRects().length).map(b=>({name:b.name,type:b.type,editable:!b.disabled&&!b.readOnly})),
        enabled:[...region.querySelectorAll("button:enabled")].filter(b=>b.getClientRects().length).map(b=>b.innerText.trim())};
    });
    const obs=await observe();
    if(obs.dateControl) obs.nativeDate=await nativeDate(tab);
    const through=t.calls.length;
    const png=await tab.screenshot({animations:"disabled"});
    const after=await observe();
    for(const key of ["text","anchor","role","path","controls"]) {
      if(same(after[key],obs[key])) continue;
      // Discard the in-memory image. Re-resolve the anchor on the settled page.
      if(!retries) throw new Error(file+" 截圖期間變動 "+key);
      await tab.waitForLoadState("networkidle");
      return capture(tab,anchor,retries-1);
    }
    writeFileSync(join(dir,file),png,{flag:"wx"});
    const sha256=hash(png);
    const binding=hash(JSON.stringify([t.meta,t.channel,scene,index,sha256,obs.path,obs.role,through,obs.text]));
    t.shots.push({...obs,file,through,sha256,binding});
  }
  const click=(root,name)=>root.getByRole("button",{name,exact:true}).click();
  const see=(root,label)=>root.getByText(label,{exact:false}).first().waitFor();
  const taipei=days=>new Date(Date.now()+(days*24+8)*3600000).toISOString().slice(0,16);
  async function submit(tab,area,name) {
    const sent=tab.waitForResponse(r=>r.request().method()==="POST").catch(()=>null);
    await click(area,name);
    const res=await sent;
    if(!res) throw new Error(name+" 未取得 POST");
    await res.finished();
    await tab.waitForLoadState("networkidle");
  }
  async function closeCase(tab,outcome) {
    const area=tab.locator('form[aria-label="結束本次機會"]');
    await area.locator("select").selectOption(outcome);
    if(outcome==="withdrawn") await area.locator("input").fill(taipei(0));
    await click(area,"檢查結束機會");
    await submit(tab,tab,"確認結束本次機會");
  }
  try {
    const f=t.fixture=await control("prepare",scene);
    const info=response(await api.send({method:"GET",path:"/internal/platform/dev-identities",headers:{},body:null}));
    people=info.items;
    t.tenant=info.tenant_id;
    t.people=people.map(({key,roles,actor_id})=>({key,roles,actor_id}));
    const [role,path]=locationFor(scene,f);
    if(scene==="early") {
      for(const [i,row] of f.rows.slice(0,2).entries()) {
        page=await open(f.sellers[i],detail(row));
        if(i===0) {
          const form=page.locator('[aria-label="聯絡結果"]');
          await form.locator("select").first().selectOption("unreachable");
          await form.getByLabel(/^下一步/).fill("同批未接通");
          await submit(page,form,save);
        } else await closeCase(page,"declined");
        await capture(page,i?"客戶拒絕":"同批未接通");
        await probe(f.sellers[i],endpoint(row));
      }
      for(let i=2;i<f.rows.length;i++) await probe(f.sellers[i],endpoint(f.rows[i]));
    }
    page=await open(scene==="schedule"?manager:role,scene==="rule"?funnel:scene==="returnList"?board:path);
    if(["assign","preview","capacity","outage","excluded"].includes(scene)) {
      const area=page.locator('[aria-label="機會來源清單"]');
      if(scene==="preview") await area.getByLabel("規則版本").selectOption("1");
      if(scene==="outage") {
        await click(area,"預覽可分派名單");
        await capture(page,"可分派 6 筆");
        await control("feed",true);
        await click(page,"建立下一版草稿");
        const draft=page.locator("form.m10-source-form");
        await draft.locator('[name="effective_from"]').fill(taipei(2));
        await submit(page,draft,"儲存草稿");
        await see(area,"候選數不可計算");
        await capture(page,"候選數不可計算");
        await control("feed",false);
        await click(area,"重新載入");
      }
      if(scene!=="outage") {
        await click(area,"預覽可分派名單");
        await see(area,"可分派 6 筆");
      } else await see(area,"待派 6");
      await capture(page,scene==="outage"?"待派 6":"可分派 6 筆");
      if(scene==="excluded") {
        await click(area,"查看排除原因");
        const drawer=page.getByRole("dialog");
        await capture(page,"排除與暫緩原因");
        const group=drawer.locator("button[aria-expanded]").first();
        if(await group.isVisible()) {
          await group.click();
          await capture(page,f.excluded.slice(0,8));
        }
        await click(drawer,"關閉");
        await area.getByRole("button",{name:"篩選說明"}).first().click();
        await capture(page,"規則與觀察窗口");
        await click(drawer,"關閉");
        await submit(page,area,"產生名單並公平分派");
        await see(area,"已分派 6 筆");
        await capture(page,"已處理 7 筆");
        await probe(manager,source+"/cohorts");
      }
      if(scene==="capacity") {
        await click(area,"產生名單並公平分派");
        await see(page,"目前沒有可承接的業務");
        await capture(page,"目前沒有可承接的業務");
        await probe(manager,source);
        await control("staffing",true);
        await page.reload({waitUntil:"networkidle"});
        await click(area,"預覽可分派名單");
      }
      if(scene==="assign" || scene==="capacity") {
        await click(area,"產生名單並公平分派");
        // SourceBoard renders the status immediately before the list, not inside it.
        try {
          await page.getByText("已處理 6 筆，分派 6 筆。",{exact:true}).waitFor();
          await see(area,"已分派 6 筆");
          await capture(page,"已處理 6 筆，分派 6 筆。");
        } finally {
          await probe(manager,source+"/cohorts");
        }
      }
      if(scene==="assign") {
        page=await open(manager,funnel);
        await page.locator('[aria-label="原型 07 業務績效與篩選品質"] summary').first().click();
        await capture(page,"下鑽 6 筆機會");
      }
    } else if(scene==="denied" || scene==="tenant") {
      await capture(page,scene==="tenant"?"此機會不存在":"此資源超出你的授權範圍");
      await probe(role,endpoint(f),{action:"record_outcome",outcome:"unreachable",next_step:"明天再撥"},1);
      await probe(f.seller,endpoint(f));
    } else if(["contact","miss","unknown","promise","interested","decline","stop","correct","returnList"].includes(scene)) {
      const form=tab=>tab.locator('[aria-label="聯絡結果"]');
      const fill=async(tab,msg,outcome="unreachable")=>{
        const area=form(tab);
        await area.locator("select").first().selectOption(outcome);
        await area.getByLabel(/^下一步/).fill(msg);
      };
      if(scene==="returnList") {
        const link=page.locator('a[href="#'+path+'"]').first();
        await capture(page,"開啟 "+f.opportunity_id.slice(0,8));
        if(!await link.isVisible()) return;
        await link.click();
        await see(page,"儲存聯絡結果");
      }
      await capture(page,scene==="promise"?"記錄活動":"待聯絡");
      if(scene==="unknown") {
        await fill(page,"明天再撥");
        const other=await open(role,path);
        await fill(other,"另一視窗已記錄");
        await click(form(other),save);
        await see(other,"另一視窗已記錄");
        await click(form(page),save);
        await click(page,"比較差異");
        await capture(page,"他人已修改此物件");
        await click(page,"重新套入仍有效內容");
        drop=true;
        await click(form(page),save);
        await see(page,"結果未知");
        await capture(page,"結果未知");
        await click(page,"查詢原筆");
        await page.getByRole("button",{name:"查詢原筆"}).waitFor({state:"hidden"});
        await see(page,"明天再撥");
        await capture(page,"明天再撥");
      } else if(scene==="interested") {
        await fill(page,"安排評估","interested");
        await form(page).getByLabel(/^聯絡時間/).fill(taipei(0));
        await form(page).getByLabel(/^通路/).selectOption("phone");
        await form(page).getByLabel(/^主要需求/).fill("客戶要求投資評估");
        await submit(page,form(page),save);
        await capture(page,"客戶要求投資評估");
        if(await page.getByRole("button",{name:"送需求評估"}).isEnabled()) {
          await submit(page,page,"送需求評估");
          await capture(page,"已送需求評估");
        }
      } else if(scene==="decline" || scene==="stop") {
        if(scene==="stop") {
          await control("consent",f.customer,false);
          await page.reload({waitUntil:"networkidle"});
          await capture(page,"客戶要求停止聯絡");
        }
        await closeCase(page,scene==="stop"?"withdrawn":"declined");
        await page.reload({waitUntil:"networkidle"});
        await capture(page,scene==="stop"?"客戶撤回要求":"客戶拒絕");
        if(scene==="stop") {
          await probe(role,endpoint(f));
          await control("consent",f.customer,true);
          await page.reload({waitUntil:"networkidle"});
          await capture(page,"客戶撤回要求");
        }
      } else if(scene==="correct") {
        const correction=page.locator('form[aria-label="更正分類"]');
        if(await correction.isVisible()) {
          await correction.locator("select").selectOption("source_corrected");
          await correction.locator("input").fill("重複來源事件");
          await click(correction,"檢查更正分類");
          await submit(page,page,"確認結束本次機會");
          const performance=await open(manager,funnel);
          await see(performance,"樣本／分母");
          await capture(performance,"樣本／分母");
          await capture(page,"分類已更正");
          await probe(manager,source+"/cohorts");
        }
      } else if(scene==="contact" || scene==="returnList") {
        await fill(page,"客戶約定下週再談","deferred");
        await form(page).getByLabel(/^約定再接洽時間/).fill(taipei(7));
        await click(form(page),save);
        await see(page,"等客戶回覆");
        await page.reload({waitUntil:"networkidle"});
        if(scene==="contact") await capture(await open(role,board),"開啟 "+f.opportunity_id.slice(0,8));
        await capture(page,"客戶約定下週再談");
      } else if(scene==="miss") {
        for(let i=1;i<=3;i++) {
          const msg="第 "+i+" 次未接";
          await fill(page,msg);
          await click(form(page),save);
          await see(page,msg);
          await capture(page,msg);
        }
        await probe(manager,source+"/cohorts");
      } else {
        await probe(role,"/api/v1"+detail(f)+"/activities",{
          activity_type:"meeting",occurred_at:new Date().toISOString(),activity_evidence_asset_id:f.evidence,
          customer_response_evidence_id:f.evidence,needs_summary:"超出報價的承諾",next_action:"覆核",
          next_action_due_at:new Date(Date.now()+86400000).toISOString(),outcome:"proposal_requested",promise_review:"compliance"
        },1);
      }
      await probe(role,endpoint(f));
      if(scene==="contact") await probe(role,"/api/v1/crm/worklists");
      if(scene==="returnList") {
        await page.getByRole("link",{name:"返回業務機會中心"}).click();
        await page.locator('[aria-label="機會來源清單"]').waitFor();
        await capture(page,"開啟 "+f.opportunity_id.slice(0,8));
      }
    } else if(["rule","sample","sampling","schedule"].includes(scene)) {
      if(scene==="rule") {
        const link=page.getByRole("link",{name:"查看來源規則與候選"});
        await link.waitFor();
        await capture(page,"查看來源規則與候選");
        await link.click();
        await page.waitForURL("**#/crm/worklists");
      }
      await click(page,"建立下一版草稿");
      const form=page.locator("form.m10-source-form"), article=page.locator('article[aria-label="規則 v2"]');
      await form.locator('[name="effective_from"]').fill(scene==="sampling"?"2030-01-12T10:00":taipei(2));
      if(scene==="rule") await capture(page,"使用的資料欄位");
      await click(form,"儲存草稿");
      await see(article,"v2・草稿");
      await capture(page,"v2・草稿");
      await click(article,"試算這個版本");
      await see(article,"試算結果");
      await capture(page,"試算結果");
      if(scene==="sampling") {
        const form=article.locator('[aria-label="抽樣與送覆核"]');
        for(const [reason,value,note] of [["符合條件","misjudged","屬原服務問題"],["缺少有效聯絡同意","data_missing","同意紀錄漏傳"]]) {
          const row=form.locator("tbody tr").filter({hasText:reason}).first();
          await row.locator("select").selectOption(value);
          await row.locator("input").fill(note);
          await capture(page,reason);
        }
        await form.locator("textarea").fill("命中與排除各一");
        await submit(page,form,"送規則覆核");
        await see(article,"抽樣紀錄");
        await capture(page,"抽樣紀錄");
      } else if(scene!=="rule") {
        const sample=article.locator('[aria-label="抽樣與送覆核"]');
        await sample.locator("select").first().selectOption(scene==="sample"?"misjudged":"valid");
        if(scene==="sample") await sample.locator("input").first().fill("客戶只索取簡章");
        await sample.locator("textarea").fill("合成人工核對");
        await click(sample,"送規則覆核");
        await see(article,scene==="sample"?"抽樣不合格":"已送覆核");
        if(scene==="schedule") {
          await capture(page,"已送覆核");
          await click(page,"預覽可分派名單");
          await submit(page,page,"產生名單並公平分派");
          await see(page,"已分派 6 筆");
          await capture(page,"已處理 6 筆");
          page=await open(role,path);
          await click(articleFor(page),"核准生效排程");
          await see(page,"已核准，待生效");
          await capture(page,"已核准，待生效");
          const approval=t.calls.filter(c=>c.method==="POST").at(-1);
          t.event=await control("next_batch",response(approval).effective_from);
          await page.reload({waitUntil:"networkidle"});
          await see(page,"生效規則 v2");
          await click(page,"預覽可分派名單");
          await click(page,"產生名單並公平分派");
          await see(page,"已處理 1 筆，分派 1 筆。");
          await probe(role,source+"/cohorts");
        }
        await capture(page,scene==="sample"?"抽樣不合格":"生效規則 v2");
        if(scene==="schedule") {
          page=await open(role,funnel);
          for(const count of [6,1]) {
            const label="下鑽 "+count+" 筆機會";
            await page.locator("summary").filter({hasText:label}).first().click();
            await capture(page,label);
          }
        }
        if(scene==="sample") {
          await click(article,"修改草稿");
          await form.locator('[name="minimum_signals"]').fill("2");
          await click(form,"儲存修改");
          await see(article,"v2・草稿");
          await click(article,"試算這個版本");
          await see(article,"試算結果");
          await capture(page,"試算結果");
        }
      }
      await probe(role,source);
    } else if(["mature","early","small","compare"].includes(scene)) {
      const report=page.locator('[aria-label="原型 07 業務績效與篩選品質"]');
      await see(report,"樣本／分母");
      await capture(page,"樣本／分母");
      await report.locator("summary").filter({hasText:scene==="small"?"下鑽 2":"下鑽"}).first().click();
      await capture(page,"下鑽");
      if(scene==="mature") {
        const original=report.locator("details[open] a").first();
        await original.click();
        await see(page,"入選依據");
        await capture(page,"入選依據");
        await page.goBack();
        await see(report,"樣本／分母");
        await report.locator("summary").first().click();
        const analysis=await open(manager,funnel);
        await click(analysis,"查資料缺口");
        await see(analysis,"關閉資料缺口");
        await capture(analysis,"關閉資料缺口");
      }
      await capture(page,"規則版本比較");
      if(scene==="small") {
        await control("grow_sample");
        await page.reload({waitUntil:"networkidle"});
        await capture(page,"既有客戶");
      }
      if(scene==="compare") {
        await control("comparable");
        await page.reload({waitUntil:"networkidle"});
        await capture(page,"v1 → v2");
      }
    } else if(scene==="existing") {
      await see(page,f.customer);
      await capture(page,"claimed");
      await probe(role,"/api/v1/crm/opportunities");
    } else if(["claim","race"].includes(scene)) {
      const second=scene==="race"?await open("sales-2",path):null;
      await capture(page,"首次聯絡期限");
      for(const tab of pages) {
        await tab.getByLabel("首次聯絡期限").first().fill(taipei(5));
        await click(tab,"認領");
        if(tab===second) {
          await tab.getByText(/stale_version|名單版本已更新/).first().waitFor();
          await capture(tab,await tab.getByText("stale_version",{exact:false}).count()?"stale_version":"名單版本已更新");
          await tab.reload({waitUntil:"networkidle"});
          await capture(tab,f.customer);
        } else {
          await tab.getByRole("row").filter({hasText:f.customer}).getByText("claimed",{exact:true}).waitFor();
          await capture(tab,"claimed");
        }
      }
      await probe(manager,history(f));
      if(scene==="claim") {
        await probe("commission-operator","/api/v1/commissions/entries");
        await probe("sales","/api/v1/crm/opportunities");
      }
    } else if(["coverage","draftPool"].includes(scene)) {
      await capture(page,"政策預演");
      await page.getByLabel(/^評估時間/).fill(taipei(0));
      const button=page.getByRole("button",{name:"預演（dry_run）"});
      if(await button.isEnabled()) {
        await button.click();
        await page.getByText(/預演政策版本|沒有權限執行政策預演|forbidden|讀取失敗|無法確認預演結果/).first().waitFor();
      }
      await capture(page,scene==="coverage"?"沒有權限執行政策預演":"沒有權限讀取目前公司 Pool 政策");
      await probe(manager,history(f));
    } else {
      if(scene==="redevelop") {
        const activity=page.locator('[aria-labelledby="activity-form"]');
        await capture(page,"記錄業務活動");
        await activity.locator('[name="activity_type"]').selectOption("meeting");
        await activity.locator('[name="outcome"]').selectOption("proposal_requested");
        for(const [name,value] of Object.entries({occurred_at:taipei(0),activity_evidence_asset_id:f.notes,
          customer_response_evidence_id:f.reply,needs_summary:"客戶要求重新評估",next_action:"依需求提案",next_action_due_at:taipei(2)}))
          await activity.locator('[name="'+name+'"]').fill(value);
        await capture(page,"客戶需求摘要");
        await submit(page,activity,"記錄活動");
        await page.reload({waitUntil:"networkidle"});
        await capture(page,"記錄業務活動");
        const activityCall=t.calls.find(x=>x.method==="POST");
        if(activityCall?.status!==201) return;
        const second=await control("renewal");
        const claim=page.locator('[aria-labelledby="claim-form"]');
        if(!await claim.locator("select").isVisible()) return;
        await claim.locator("select").selectOption("reactivation");
        for(const [name,value] of Object.entries({application_id:second.application_id,contract_id:second.contract_service_id,
          finance_transaction_ref:second.payment_id,sales_activity_ids:response(activityCall).id,
          claimed_salesperson_id:activityCall.actor,reason_code:"synthetic_claim"}))
          await claim.locator('[name="'+name+'"]').fill(value);
        await capture(page,"提出轉換認領");
        await submit(page,claim,"提出認領");
        await probe(manager,history(f));
        page=await open(manager,path);
        await capture(page,"提出轉換認領");
        return;
      }
      if(scene==="entries") {
        const original=body(t.setup[0].http.find(r=>r.path==="/api/v1/commissions/runs" && r.method==="POST"));
        const operator=await open("commission-operator","/commissions");
        const area=operator.locator("form").filter({hasText:"試算 A"}).first();
        for(const [label,value] of [["policy_id",original.policy_id],["期間起",original.period_start],["期間迄",original.period_end],
          ["收入截止時間",new Date(Date.parse(original.revenue_cutoff_at)+60000+8*3600000).toISOString().slice(0,16)]])
          await area.getByLabel(label).fill(value);
        await submit(operator,area,"試算 A");
        await capture(operator,"試算不可付款");
        await click(page,"重新查詢");
        await page.waitForLoadState("networkidle");
        await capture(page,f.month.entries[0].id);
        await probe("commission-operator","/api/v1/commissions/runs/"+f.month.run);
        return;
      }
      if(scene==="refund") {
        const a=f.adjustment,trace="/api/v1/commissions/refunds/"+a.refund+"/trace";
        await probe(role,trace);
        await page.getByLabel("已確認退款 ID").fill(a.refund);
        await click(page.locator("form").filter({hasText:"已確認退款 ID"}),"查詢");
        const row=page.locator('[aria-label="退款與原獎金明細"] tbody tr').filter({hasText:a.entry});
        await row.locator('[name="reason"]').fill("confirmed_refund");
        await row.locator('[name="evidence"]').fill(a.evidence);
        await capture(page,"建立原批次調整");
        await submit(page,row,"建立原批次調整");
        await see(row,"approved");
        await capture(page,"approved");
        await probe(role,trace);
        await probe(role,"/api/v1/commissions/entries");
        await probe(manager,endpoint(f));
        await probe(manager,source+"/cohorts");
        page=await open(role,path+"/"+a.entry);
        await see(page,"adjusted");
        await capture(page,"adjusted");
        page=await open(manager,funnel);
        await see(page,"樣本／分母");
        await page.locator("summary").filter({hasText:"下鑽 6"}).first().click();
        await capture(page,"下鑽 6");
        return;
      }
      if(scene==="undecided") {
        const area=page.locator("form").filter({hasText:"試算 A"}).first();
        const run=body(t.setup[0].http.find(r=>r.path==="/api/v1/commissions/runs" && r.method==="POST"));
        for(const [label,value] of [["policy_id",f.policy.id],["期間起",run.period_start],
          ["期間迄",run.period_end],["收入截止時間",new Date(Date.parse(run.revenue_cutoff_at)+60000+8*3600000).toISOString().slice(0,16)]])
          await area.getByLabel(label).fill(value);
        await probe(role,"/api/v1/commissions/runs/"+f.month.run);
        await capture(page,"試算 A");
        await submit(page,area,"試算 A");
        await capture(page,"試算不可付款");
        await area.getByLabel("政策 B").fill(run.policy_id);
        await submit(page,area,"執行 A/B 並排試算");
        const evidence=page.getByText("來源與責任證據").first();
        if(await evidence.isVisible()) await evidence.click();
        await capture(page,"共同收入與歸因");
        await probe("commission-approver","/api/v1/commissions/policies/"+f.policy.id+"/approval",{
          decision:"approve",policy_sha256:f.policy.policy_sha256,approved_base_pool_rate:"0.03",
          parameter_decision_evidence_asset_id:f.evidence,effective_from:f.policy.effective_from,
          reason_code:"synthetic_check"
        },f.policy.version);
        await probe(role,"/api/v1/commissions/entries");
        return;
      }
      if(["release","departure"].includes(scene)) {
        await page.locator('[name="customer"]').fill(f.customer);
        await click(page.locator("form.lookup").filter({has:page.locator('[name="customer"]')}),"查詢");
        await see(page,"維護責任時間軸");
      }
      await capture(page,["release","departure"].includes(scene)?"維護責任時間軸":scene==="payment"?"收款待確認":f.opportunity_id?"提出轉換認領":"公司");
      if(scene==="release" || scene==="departure") {
        const original=await open(manager,detail(f));
        const next=original.locator('[aria-labelledby="next-action-form"]');
        await capture(original,"指定下一步");
        if(await next.locator('[name="owner_id"]').isVisible()) {
          for(const [name,value] of Object.entries({owner_id:people.find(x=>x.key===f.other).actor_id,
            due_at:taipei(2),reason_code:"handoff",note:"交接未完需求"}))
            await next.locator('[name="'+name+'"]').fill(value);
          await submit(original,next,"指定下一步");
          await capture(original,"指定下一步");
        }
        await probe(manager,endpoint(f));
        await capture(page,"維護責任時間軸");
      }
      if(scene==="release") {
        await probe(manager,history(f));
        const release=page.getByRole("button",{name:"釋出維護關係"}).first();
        if(await release.isVisible() && await release.isEnabled()) {
          await submit(page,page,"釋出維護關係");
          await capture(page,"維護責任時間軸");
          await probe(manager,history(f));
        }
      }
      if(["deal","dispute","reject","award","rival"].includes(scene)) {
        const form=page.locator('[aria-labelledby="claim-form"]');
        if(await form.locator('[name="application_id"]').isVisible()) {
          const seller=people.find(x=>x.key===role).actor_id;
          for(const [name,value] of Object.entries({application_id:f.application_id,contract_id:f.contract_service_id,
            finance_transaction_ref:f.payment_id,sales_activity_ids:f.activity_id,claimed_salesperson_id:seller,reason_code:"synthetic_claim"}))
            await form.locator('[name="'+name+'"]').fill(value);
          await form.locator("select").selectOption("new_subscription");
          await capture(page,"申辦編號");
          await click(form,"提出認領");
          await see(page,"申辦查核");
          await capture(page,"申辦查核");
          if(scene==="rival") {
            const other=await open(f.other,path);
            await capture(other,"此資源超出你的授權範圍");
            return;
          }
          if(scene!=="deal") {
            page=await open(manager,path);
            await capture(page,"轉換歸因裁定");
            await probe(manager,history(f));
            for(const decision of scene==="dispute"?["dispute","approve"]:scene==="reject"?["reject"]:["approve"]) {
              const area=page.locator('[aria-labelledby="decision-form"]');
              if(!await area.locator("select").isVisible()) break;
              await area.locator("select").selectOption(decision);
              for(const [name,value] of Object.entries(f.ruling))
                if(name!=="decision" && (decision!=="reject" || name!=="approved_salesperson_id"))
                  await area.locator('[name="'+name+'"]').fill(value);
              await submit(page,area,"送出裁定");
              await page.reload({waitUntil:"networkidle"});
              await capture(page,"轉換歸因裁定");
              await probe(manager,endpoint(f));
            }
          }
        }
      }
      if(scene==="payment") {
        const contract="/api/v1/contracts/"+f.contract_id;
        await probe("contract-operator",contract);
        await probe(manager,"/api/v1"+f.decision_path,f.ruling,f.claim.version);
        await probe(role,endpoint(f));
        await control("pay");
        await probe("contract-operator",contract);
        await page.reload({waitUntil:"networkidle"});
        await capture(page,"收款已確認");
      }
      if(scene==="restricted") {
        const entry=response(t.calls.find(x=>x.path.split("?")[0]===pool)).items.find(x=>x.customer_id===f.customer);
        await probe(role,"/api/v1/ownership/pool-entries/"+entry.id+"/claim",{
          salesperson_id:people.find(x=>x.key===role).actor_id,first_contact_due_at:new Date(Date.now()+432000000).toISOString(),
          reason_code:"pool_claim"},entry.version);
        await probe(manager,history(f));
        await control("restrict",f.customer,false);
        await page.reload({waitUntil:"networkidle"});
        const row=page.getByRole("row").filter({hasText:f.customer});
        if(await row.getByRole("button",{name:"認領"}).isVisible()) {
          await row.getByLabel("首次聯絡期限").fill(taipei(5));
          await capture(page,f.customer);
          await submit(page,row,"認領");
          await capture(page,"claimed");
        }
      }

      if(f.opportunity_id) await probe(manager,"/api/v1"+detail(f));
      if(f.customer) await probe(manager,history(f));
    }
  } catch(e) {
    if(page && e.name==="TimeoutError") t.failure=e.message;
    else t.error=String(e);
    if(page) await capture(page).catch(err=>t.error=String(err));
  } finally {
    for(const tab of pages) await tab.close().catch(err=>t.error=String(err));
    await api.close().catch(err=>t.error=String(err));
  }
}
function articleFor(page) {return page.locator('article[aria-label="規則 v2"]');}

export function report(receipt) {
  const {product,tool,run,attempt}=receipt.meta;
  const lines=["# UC-12 / S12", "", "產品 "+product, "工具 "+tool, "Run "+run+" / attempt "+attempt];
  for(const [channel,{totals:t,results,toolErrors,dateLimits}] of Object.entries(receipt.channels)) {
    lines.push("", "## "+channel, "", "實跑 "+t.executed+"/"+t.total+"，通過 "+t.passed+"，失敗 "+t.failed+
      "，未跑 "+t.not_run+"，工具異常情境 "+toolErrors.length, "",
      "| 項目 | 結果 | 原因 | HTTP 與畫面 | 原圖 |", "|---|---|---|---|---|");
    const dates=dateLimits.length;
    if(dates) lines.splice(lines.length-2,0,"原生日期欄繁中未確認，涉及 "+dates+" 張原圖。瀏覽器環境限制另列，繁中驗收未完成。"+dateLimits.map(x=>x.file+" "+x.fields.join("")).join("、"),"");
    const link=file=>"["+file+"]("+channel+"/"+file+")";
    for(const r of results) lines.push("| "+[r.id,r.status,r.reason.replaceAll("|","／").replaceAll("\n"," "),
      r.evidence.map(x=>link(x.name+".json")).join(" "),r.pictures.map(link).join(" ")].join(" | ")+" |");
  }
  return lines.join("\n")+"\n";
}

async function collect(root,python) {
  assert.equal(process.platform,"win32");
  assert.equal(process.env.GITHUB_ACTIONS,"true");
  const {chromium}=createRequire(resolve("apps/admin/package.json"))("playwright");
  const {meta}=read(join(root,"run.json"));
  for(const channel of target.channels) {
    const dir=join(root,channel);
    mkdirSync(dir);
    let browser;
    try {
      browser=await chromium.launch({channel,args:["--lang=zh-TW"]});
      const cdp=await browser.newBrowserCDPSession();
      const args=await cdp.send("Browser.getBrowserCommandLine");
      const executable=win32.basename(args.arguments[0]).toLowerCase();
      assert.equal(executable,channel+".exe");
      write(join(dir,"browser.json"),{meta,executable,os:process.platform,version:browser.version(),languageFlags:args.arguments.filter(x=>x.startsWith("--lang="))});
      for(const scene of names) {
        const t={meta,channel,scene,setup:[],calls:[],shots:[],errors:[]};
        try {await exercise(browser,python,dir,t);} catch(e) {t.error=String(e);}
        write(join(dir,scene+".json"),t);
        console.log(channel,scene,t.error||t.failure||t.shots.length);
      }
    } catch(e) {
      write(join(dir,"failure.json"),{meta,error:String(e)});
      console.error(channel,String(e));
      for(const scene of names) if(!readdirSync(dir).includes(scene+".json"))
        write(join(dir,scene+".json"),{meta,channel,scene,shots:[],calls:[],error:String(e)});
    } finally {await browser?.close();}
  }
  const receipt=rebuild(root,meta);
  write(join(root,"receipt.json"),receipt);
  writeFileSync(join(root,"report.md"),report(receipt));
  for(const channel of target.channels) console.log(channel,receipt.channels[channel].totals);
}
if(process.argv[1] && resolve(process.argv[1])===fileURLToPath(import.meta.url)) {
  const [, ,action,root,arg]=process.argv;
  if(action==="collect") await collect(root,arg);
  else {
    assert.equal(action,"verify");
    try {
      assert.equal(hash(readFileSync(join(root,"receipt.json"))),process.argv[5],"缺少或不符本輪主控台摘要");
      const {channels}=verify(root,JSON.parse(arg));
      if(Object.values(channels).some(x=>x.dateLimits.length || x.totals.total!==x.totals.passed)) process.exitCode=1;
    } catch(e) {
      console.error(String(e).slice(0,500));
      process.exitCode=2;
    }
  }
}
