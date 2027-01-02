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
const noAward = c => c.before.M12===c.after.M12 && c.before.conversions===c.after.conversions &&
  [c.before,c.after].every(s=>["entries","adjustments","runs","payout_batches","payout_lines",
    "pending_adjustment_drafts","conversions"].every(key=>s.counts[key]===0));
const textAt = (shot,...words) => words.every(word=>shot.text.includes(word));
const checksFor = {
  "UX5-UC-12-B-N01-1":"context","UX5-UC-12-B-N01-2":"miss","UX5-UC-12-C-E02":"payment","S12.2-state-1":"payment",
  "S12.1-state-1":"preview","S12.1-action-2":"assign",
  "UX5-UC-12-A-E02":"capacity","S12.1-state-2":"capacity",
  "UX5-UC-12-E-E02":"sample","UX5-UC-12-E-N01-5":"schedule",
  "UX5-UC-12-B-N01-3":"contact", "S12.1-action-4":"contact",
  "S12.3-state-1":"mature", "S12.4-action-3":"claim",
  "S12.4-state-5":"race", "S12.1-state-5":"outage",
};
// Necessary UI facts before the linked product owner can complete the transition.
// These are concrete fields or controls, never a match against the ledger sentence.
const prerequisite = {
  "A-N01-1":["需求分層","可用容量"], "A-N01-2":["承接數","難度"], "A-N01-3":["已分派","分母"],
  "A-N01-4":["未完成工作","承辦／維護人"], "A-N01-5":["轉交原因","未完事項"],
  "A-E01":["代理","交接清單"], "A-E03":["分母更正","重複"],
  "B-N01-4":["待辦","約定時間"], "B-N01-5":["未接通","未聯絡","拒絕"],
  "B-E01":["停止原因","必要通知"], "B-E02":["承諾","送審"], "B-E03":["冷卻期","上限"],
  "C-N01-1":["正式契約","財務交易"], "C-N01-2":["選取交易","活動證據"],
  "C-N01-3":["補證","裁定"], "C-N01-4":["促成人","前任"], "C-N01-5":["獎金試算","發放"],
  "C-E01":["申請者","爭議","凍結"], "C-E03":["原交易","調整金額"],
  "D-N01-1":["分母","排除更正"], "D-N01-2":["原價保留","退款","流失"],
  "D-N01-3":["實收","已認列","履約成本"], "D-N01-4":["價格","量能","資料缺漏"], "D-N01-5":["改善工作","負責人"],
  "D-E01":["暫估","成本"], "D-E02":["投資結果","未知"], "D-E03":["不可直接排名","觀察期"],
  "E-N01-1":["價格","季節","容量"], "E-N01-2":["抽查","排除樣本"], "E-N01-3":["假設","改進指標"],
  "E-N01-4":["試算結果","可比條件"], "E-E01":["多重變動","不可直接歸因"], "E-E03":["停止新派案","回復"],
  "F-N01-1":["自助","公司維護"], "F-N01-2":["月訂","年費","涵蓋"], "F-N01-3":["寬限","復訂"],
  "F-N01-4":["可聯絡依據","受限"], "F-N01-5":["認領","建立機會"], "F-N01-6":["需求訪談","活動證據"],
  "F-N01-7":["前任","獎金受領人"], "F-E01":["年費","涵蓋","中斷"], "F-E02":["模擬候選","寬限"],
  "F-E03":["受限","重新檢查"], "F-E04":["名單版本已更新","目前承辦"], "F-E05":["已接手","獎金基礎"],
  "S12.1-action-1":["分層","負荷"], "S12.1-action-3":["申請轉交","原因"],
  "S12.1-state-3":["舊承辦","新承辦","未完事項"], "S12.1-state-4":["原分母","修正分母"],
  "S12.2-action-1":["選取交易","選取活動"], "S12.2-action-2":["退回補證"], "S12.2-action-3":["裁定","核准歸因"],
  "S12.2-action-4":["獎金明細"], "S12.2-state-2":["爭議","凍結"], "S12.2-state-3":["缺件","補證"],
  "S12.2-state-4":["原批次","調整依據"], "S12.2-state-5":["轉交對象"], "S12.2-state-6":["未核定","試算差異"],
  "S12.3-action-1":["下鑽","未聯絡","退費"], "S12.3-action-2":["規則版本比較","可比限制"],
  "S12.3-action-3":["提案","假設"], "S12.3-state-2":["未成熟","預計成熟日"], "S12.3-state-3":["成本","不可計算"],
  "S12.3-state-4":["樣本不足","拆分建議"], "S12.3-state-5":["總收入","分來源"],
  "S12.4-action-1":["模擬候選","原因說明"], "S12.4-action-2":["確認回收"], "S12.4-action-4":["查看既有機會"],
  "S12.4-state-1":["公司維護","有效自助"], "S12.4-state-2":["僅供模擬","候選"], "S12.4-state-3":["月訂","年費"],
  "S12.4-state-4":["受限","解除後"],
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
  const [role,path] = scene==="race"?["sales-2","/ownership/pool"]:locationFor(scene,f);
  const ui = calls.filter(c=>c.via==="ui");
  const posts = calls.filter(c=>c.method==="POST");
  const reads = (path,who=role,via="ui") => calls.filter(c=>c.path===path && c.role===who &&
    c.method==="GET" && c.status===200 && c.via===via);
  const last = (...args)=>response(reads(...args).at(-1));
  const visible = (...words)=>textAt(shot,...words);
  check("同一角色、路由與可見錨點",()=>shot.role===role && shot.path===path && shots.every((s,i)=>
    s.path===path && s.role===((scene==="schedule" && i<3)?manager:(scene==="race" && i<2)?"sales":role) &&
    (i===0 || s.through>=shots[i-1].through) &&
    s.locale==="zh-TW" && s.lang==="zh-Hant" && s.zone==="Asia/Taipei" && s.exposed &&
    s.anchor.trim() && s.text.includes(s.anchor) && s.x>=0 && s.x<1440 && s.y>=0 && s.y<900 &&
    s.through>0 && s.through<=calls.length));
  check("畫面 HTTP 與身分",()=>ui.some(c=>c.role===role) && calls.every(c=>uuid(c.actor) &&
    (c.role===manager || c.role==="sales-supervisor-2" ? c.roles.includes("sales_supervisor") :
      !["sales","sales-2","other-tenant"].includes(c.role) || c.roles.includes("sales")) &&
    t.people.some(p=>p.key===c.role && p.actor_id===c.actor && same(p.roles,c.roles) && c.roles.length) &&
    Number.isInteger(c.status) && typeof c.raw==="string" && c.headers));
  check("寫入原件與副作用快照",()=>posts.every(c=>uuid(c.key?.split(":").at(-1)) &&
    (c.match || c.path==="/api/v1/ownership/pool-evaluations") && body(c) &&
    ["M10","M11","M12","inbox","conversions"].every(k=>[c.before,c.after].every(x=>/^[a-f0-9]{64}$/.test(x[k])))));
  check("畫面無例外",()=>!t.errors.length && !t.failure);
  const mode = item.expect ? scene : checksFor[item.id];
  if (!mode) {
    const required = item.step?.action || item.action?.label || item.state?.state || item.exception.trigger;
    const expected = item.step?.assertion || item.action?.postcondition || item.state?.recovery || item.exception.recovery_and_terminal_assertion;
    const key=item.id.replace("UX5-UC-12-","");
    const needed=prerequisite[key];
    assert.ok(needed,"未定義操作前提 "+key);
    // Absence of the concrete UI prerequisite blocks the rest of this operation.
    // Never infer success from the presence of the control alone.
    const observed=shots.some(s=>needed.every(token=>s.text.includes(token)));
    check("操作前提 "+needed.join("、"),()=>observed);
    if (scene==="deal") check("正式交易及活動引用不可手填",()=>!shots.some(s=>s.inputs?.some(x=>
      ["contract_id","finance_transaction_ref","sales_activity_ids"].includes(x.name) && x.editable)));
    const failures=checks.filter(c=>!c.ok);
    if(failures.length) return result("failed",required+" 缺少 "+failures.map(c=>c.label).join("、")+"。待核 "+expected);
    return result("not_run",required+" 缺少可驗證的正式後續操作或政策。待核 "+expected);
  }
  const [a,b,c,d] = posts;
  const version = (row,v) => row.opportunity.id===f.opportunity_id && row.opportunity.version===v &&
    row.opportunity.owner_id===t.people.find(p=>p.key===f.seller).actor_id;
  const writeCase = (row,v,status) => row.path===endpoint(f) && row.role===f.seller && row.via==="ui" &&
    row.match==='"'+v+'"' && row.status===status && body(row).action==="record_outcome" &&
    (status!==200 || version(response(row),v+1));
  if (mode==="context") {
    check("入選事實及上次互動",()=>textAt(shots[0],"入選依據","需求與服務差距","上次聯絡","尚未聯絡","待聯絡") &&
      shots[0].anchor.includes("待聯絡") && version(response(reads(endpoint(f))[0]),1) &&
      !response(reads(endpoint(f))[0]).contacts.length && response(reads(endpoint(f))[0]).sources.length &&
      reads(endpoint(f))[0].actor===response(reads(endpoint(f))[0]).opportunity.owner_id &&
      calls.indexOf(reads(endpoint(f))[0])<shots[0].through && shots[0].through<=calls.indexOf(a));
  } else if (mode==="preview") {
    check("待派數量及原版本",()=>!posts.length && visible("待派 6","可分派 6 筆","生效規則 v1") &&
      shot.enabled.includes("產生名單並公平分派") && last(source).active_rule===1 && last(source).preview.length===6 &&
      last(source).preview.every(x=>x.rule_number===1 && x.reason==="eligible") && !last(source).decisions.length);
    check("逐筆未派原因與容量調整",()=>visible("未分派原因","可用容量"));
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
    check("逐次版本、角色與指令",()=>posts.length===5 && new Set(posts.map(r=>r.key)).size===5 &&
      actions.every((action,i)=>{
        const r=posts[i];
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
      const run=posts[4];
      check("異人核准未來生效",()=>textAt(shots[2],"已送覆核") && textAt(shots[3],"已核准，待生效") &&
        response(d).maker_id===a.actor && response(d).checker_id===d.actor && a.actor!==d.actor &&
        response(d).status==="approved" && visible("生效規則 v2"));
      check("前後兩批原版本",()=>run.via==="ui" && run.role===role && run.status===201 &&
        run.path===source+"/generations" && run.match==='"4"' && body(run).number===2 &&
        response(run).decisions.some(x=>x.signal_id===t.event && x.rule_number===2 && uuid(x.opportunity_id)) &&
        last(source,role,"probe").active_rule===2 && [6,1].every((n,i)=>
          last(source+"/cohorts",role,"probe").cohorts.filter(x=>x.rule_number===i+1).reduce((sum,x)=>sum+x.assigned,0)===n));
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
      visible("已處理 6 筆，分派 6 筆。","已分派 6 筆") && noAward(a) && response(a).decisions.length===6 &&
      new Set(response(a).decisions.map(r=>r.opportunity_id)).size===6 &&
      response(a).decisions.every(r=>uuid(r.owner_id) && uuid(r.opportunity_id) && r.rule_number===1 && r.assigned_at));
    check("批次零成交讀回",()=>calls.indexOf(a)<shot.through && calls.indexOf(reads(source+"/cohorts",manager,"probe").at(-1))>calls.indexOf(a) && last(source+"/cohorts",manager,"probe").cohorts.some(r=>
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
    else check("重新載入不再可領",()=>!shot.enabled.includes("認領") && visible(f.customer,"claimed") &&
      ui.some(r=>calls.indexOf(r)>calls.indexOf(a) && r.path.split("?")[0]===pool && r.status===200 &&
        response(r).items.some(x=>x.customer_id===f.customer && x.id===entry().id && x.state==="claimed" &&
          x.version===entry().version+1 && x.claimed_by===a.actor && !x.allowed_actions.includes("claim_pool_customer"))));
  }
  const failed = checks.filter(x=>!x.ok);
  return result(failed.length?"failed":"passed",failed.map(x=>x.label).join("、") || "可見結果及原件一致");
}

const target = {os:"win32",channels:["chrome","msedge"],width:1440,height:900,locale:"zh-TW",zone:"Asia/Taipei"};
const product = "72ec973a42b4e3a4f9af4533e1ce490bb896a286";
export function summarize(traces) {
  const results = plan.map(item=>{
    const t=traces[item.scene];
    return {...assess(item,t),trace:item.scene+".json",pictures:t.shots.map(s=>s.file)};
  });
  const count = status=>results.filter(x=>x.status===status).length;
  const totals = {total:results.length,executed:count("passed")+count("failed"),
    passed:count("passed"),failed:count("failed"),not_run:count("not_run")};
  const toolErrors=Object.values(traces).filter(x=>x.error).map(x=>({scene:x.scene,error:x.error}));
  return {results,totals,toolErrors};
}
function channelIndex(dir,meta,channel) {
  const browser = read(join(dir,"browser.json")), files={}, traces={};
  assert.deepEqual(browser.meta,meta);
  assert.equal(browser.executable,channel+".exe");
  assert.equal(browser.os,target.os);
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
    const request={path,method,headers,body};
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
  async function capture(tab,anchor) {
    await tab.evaluate(()=>document.fonts.ready.then(()=>true));
    const index=t.shots.length, file=scene+"-"+index+".png";
    const loc=anchor && tab.getByText(anchor,{exact:false}).first();
    const element=loc && await loc.isVisible()?loc:tab.locator(".screen h1,.screen h2,.screen [role=alert],.screen h3").first();
    const chosen=await element.isVisible()?element:tab.locator("body");
    const obs=await chosen.evaluate(el=>{
      el.scrollIntoView({block:"center",behavior:"instant"});
      const r=el.getBoundingClientRect(), x=r.x+r.width/2,y=r.y+r.height/2;
      return {x,y,exposed:el.contains(document.elementFromPoint(x,y)),anchor:el.innerText.trim(),
        text:document.body.innerText,role:document.querySelector(".identity select")?.value??null,
        path:location.hash.slice(1),locale:navigator.language,lang:document.documentElement.lang,
        zone:Intl.DateTimeFormat().resolvedOptions().timeZone,
        inputs:[...document.querySelectorAll("input[name]")].filter(b=>b.getClientRects().length).map(b=>({name:b.name,type:b.type,editable:!b.disabled&&!b.readOnly})),
        enabled:[...document.querySelectorAll("button:enabled")].filter(b=>b.getClientRects().length).map(b=>b.innerText.trim())};
    });
    const through=t.calls.length;
    const sha256=hash(await tab.screenshot({path:join(dir,file),animations:"disabled"}));
    const binding=hash(JSON.stringify([t.meta,t.channel,scene,index,sha256,obs.path,obs.role,through,obs.text]));
    t.shots.push({...obs,file,through,sha256,binding});
  }
  const click=(root,name)=>root.getByRole("button",{name,exact:true}).click();
  const see=(root,label)=>root.getByText(label,{exact:false}).first().waitFor();
  const taipei=days=>new Date(Date.now()+(days*24+8)*3600000).toISOString().slice(0,16);
  try {
    const f=t.fixture=await control("prepare",scene);
    const info=response(await api.send({method:"GET",path:"/internal/platform/dev-identities",headers:{},body:null}));
    people=info.items;
    t.tenant=info.tenant_id;
    t.people=people.map(({key,roles,actor_id})=>({key,roles,actor_id}));
    const [role,path]=locationFor(scene,f);
    page=await open(scene==="schedule"?manager:role,path);
    if(["assign","preview","capacity","outage"].includes(scene)) {
      const area=page.locator('[aria-label="機會來源清單"]');
      if(scene==="outage") {
        await capture(page,"候選數不可計算");
        await control("feed",false);
        await click(area,"重新載入");
      }
      await click(area,"預覽可分派名單");
      await see(area,"可分派 6 筆");
      await capture(page,"可分派 6 筆");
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
    } else if(scene==="denied" || scene==="tenant") {
      await capture(page,scene==="tenant"?"此機會不存在":"此資源超出你的授權範圍");
      await probe(role,endpoint(f),{action:"record_outcome",outcome:"unreachable",next_step:"明天再撥"},1);
      await probe(f.seller,endpoint(f));
    } else if(["contact","miss","unknown","promise"].includes(scene)) {
      const form=tab=>tab.locator('[aria-label="聯絡結果"]');
      const fill=async(tab,msg,outcome="unreachable")=>{
        const area=form(tab);
        await area.locator("select").first().selectOption(outcome);
        await area.getByLabel(/^下一步/).fill(msg);
      };
      await capture(page,"待聯絡");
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
      } else if(scene==="contact") {
        await fill(page,"客戶約定下週再談","deferred");
        await form(page).getByLabel(/^約定再接洽時間/).fill(taipei(7));
        await click(form(page),save);
        await see(page,"等客戶回覆");
        await page.reload({waitUntil:"networkidle"});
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
        await probe(role,endpoint(f),{action:"recommend",terms:"加送專屬投組"},1);
      }
      await probe(role,endpoint(f));
    } else if(["rule","sample","schedule"].includes(scene)) {
      await click(page,"建立下一版草稿");
      const form=page.locator("form.m10-source-form"), article=page.locator('article[aria-label="規則 v2"]');
      await form.locator('[name="effective_from"]').fill(taipei(2));
      await click(form,"儲存草稿");
      await see(article,"v2・草稿");
      await capture(page,"v2・草稿");
      await click(article,"試算這個版本");
      await see(article,"試算結果");
      await capture(page,"試算結果");
      if(scene!=="rule") {
        const sample=article.locator('[aria-label="抽樣與送覆核"]');
        await sample.locator("select").first().selectOption(scene==="sample"?"misjudged":"valid");
        if(scene==="sample") await sample.locator("input").first().fill("客戶只索取簡章");
        await sample.locator("textarea").fill("合成人工核對");
        await click(sample,"送規則覆核");
        await see(article,scene==="sample"?"抽樣不合格":"已送覆核");
        if(scene==="schedule") {
          await capture(page,"已送覆核");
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
          await see(page,"已處理 7 筆，分派 7 筆。");
          await probe(role,source+"/cohorts");
        }
        await capture(page,scene==="sample"?"抽樣不合格":"生效規則 v2");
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
    } else if(["mature","early","small"].includes(scene)) {
      const report=page.locator('[aria-label="原型 07 業務績效與篩選品質"]');
      await see(report,"樣本／分母");
      await capture(page,"樣本／分母");
      await report.locator("summary").first().click();
      await capture(page,"下鑽");
      await capture(page,"規則版本比較");
    } else if(["claim","race"].includes(scene)) {
      const second=scene==="race"?await open("sales-2",path):null;
      await capture(page,"首次聯絡期限");
      for(const tab of pages) {
        await tab.getByLabel("首次聯絡期限").first().fill(taipei(5));
        await click(tab,"認領");
        if(tab===second) {
          await tab.getByText(/stale_version|名單版本已更新/).first().waitFor();
          await capture(tab,await tab.getByText("stale_version",{exact:false}).count()?"stale_version":"名單版本已更新");
        } else {
          await tab.getByRole("row").filter({hasText:f.customer}).getByText("claimed",{exact:true}).waitFor();
          await capture(tab,"claimed");
        }
      }
      await probe(manager,history(f));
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
      if(scene==="departure") {
        await click(page,f.customer);
        await see(page,"維護責任時間軸");
      }
      await capture(page,scene==="departure"?f.customer:scene==="payment"?"收款待確認":f.opportunity_id?"提出轉換認領":"公司");
      if(scene==="deal") {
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
        }
      }
      if(scene==="refund") await probe("commission-operator","/api/v1/commissions/refunds/"+f.adjustment.refund+"/trace");
      if(f.month) await probe("commission-operator","/api/v1/commissions/runs/"+f.month.run);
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
        await control("restrict",f.customer,false);
        await page.reload({waitUntil:"networkidle"});
        await capture(page,"公司");
      }
      if(scene==="stop") {
        await control("consent",f.customer,true);
        await page.reload({waitUntil:"networkidle"});
        await capture(page,"聯絡");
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
  for(const [channel,{totals:t,results,toolErrors}] of Object.entries(receipt.channels)) {
    lines.push("", "## "+channel, "", "實跑 "+t.executed+"/"+t.total+"，通過 "+t.passed+"，失敗 "+t.failed+
      "，未跑 "+t.not_run+"，工具異常情境 "+toolErrors.length, "",
      "| 項目 | 結果 | 原因 | HTTP 與畫面 | 原圖 |", "|---|---|---|---|---|");
    const link=file=>"["+file+"]("+channel+"/"+file+")";
    for(const r of results) lines.push("| "+[r.id,r.status,r.reason.replaceAll("|","／").replaceAll("\n"," "),
      link(r.trace),r.pictures.map(link).join(" ")].join(" | ")+" |");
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
      browser=await chromium.launch({channel});
      const cdp=await browser.newBrowserCDPSession();
      const args=await cdp.send("Browser.getBrowserCommandLine");
      const executable=win32.basename(args.arguments[0]).toLowerCase();
      assert.equal(executable,channel+".exe");
      write(join(dir,"browser.json"),{meta,executable,os:process.platform,version:browser.version()});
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
      if(Object.values(channels).some(x=>x.totals.total!==x.totals.passed)) process.exitCode=1;
    } catch(e) {
      console.error(String(e).slice(0,500));
      process.exitCode=2;
    }
  }
}
