import assert from "node:assert/strict";
import {mkdirSync, readFileSync, writeFileSync, copyFileSync} from "node:fs";
import {join} from "node:path";
import test from "node:test";
import {assess,hash,names,plan,rebuild,verify,report} from "./attribution.mjs";

const actor="00000000-0000-4000-8000-000000000001";
const role="sales-supervisor";
const ids=Array.from({length:6},(_,i)=>String(i+1).padStart(8,"0")+actor.slice(8));
const text="6／6 指派時間 下鑽 6 筆機會 v1 "+ids.map(id=>id.slice(0,8)).join(" ");
function mature() {
  const roles=["sales_supervisor"];
  return {scene:"mature",errors:[],people:[{key:role,actor_id:actor,roles}],
    fixture:{rows:ids.map(opportunity_id=>({opportunity_id}))},
    shots:[{path:"/crm/funnel",role,anchor:"指派時間",text,x:120,y:250,exposed:true,through:1,
      nativeMessage:"請填寫這個欄位。",locale:"zh-TW",lang:"zh-Hant",zone:"Asia/Taipei",enabled:[]}],
    calls:[{via:"ui",role,roles,actor,path:"/api/v1/crm/sources/S01/cohorts",method:"GET",headers:{},status:200,
      raw:JSON.stringify({cohorts:[{rule_number:1,denominator:6,assigned:6,immature:0,successes:0,
        assigned_from:"2030-01-10",assigned_through:"2030-01-10",opportunity_ids:ids}]})}]};
}
const row=plan.find(x=>x.id==="S12.3-state-1");
function fixture(dir) {
  const {meta,target}=JSON.parse(readFileSync(join(dir,"run.json")));
  const write=(file,obj)=>writeFileSync(join(dir,file),JSON.stringify(obj));
  for(const channel of target.channels) {
    mkdirSync(join(dir,channel));
    write(channel+"/browser.json",{meta,os:"win32",languageFlags:["--lang=zh-TW"],executable:channel+".exe",version:"123.0.0.0"});
    for(const scene of names) {
      const t=scene==="mature"?mature():{scene,shots:[],calls:[],error:"離線測試未啟動瀏覽器"};
      for(const [i,s] of t.shots.entries()) {
        s.file=scene+"-"+i+".png";
        const src=join(dir,channel+".png");
        copyFileSync(src,join(dir,channel,s.file));
        s.sha256=hash(readFileSync(src));
        s.binding=hash(JSON.stringify([meta,channel,scene,i,s.sha256,s.path,s.role,s.through,s.text]));
      }
      write(channel+"/"+scene+".json",{meta,channel,...t});
    }
  }
  const receipt=rebuild(dir,meta);
  write("receipt.json",receipt);
  writeFileSync(join(dir,"report.md"),report(receipt));
  verify(dir,meta);
}
if(process.argv[2]==="fixture") fixture(process.argv[3]);
else {
  test("六流程與四畫面清單不重複",()=>{
    assert.equal(plan.length,new Set(plan.map(x=>x.id)).size);
    for(const [key,count] of Object.entries({step:32,exception:20,action:15,state:21,expect:7}))
      assert.equal(plan.filter(x=>x[key]).length,count);
  });
  test("成熟分母需要畫面、整批物件、角色與規則版本",()=>{
    assert.equal(assess(row,mature()).status,"passed");
    for(const change of [
      t=>t.shots[0].text="指派時間", t=>t.shots[0].exposed=false,t=>t.shots[0].path="/",
      t=>t.calls[0].actor="unknown",t=>t.calls[0].role="marketing",t=>t.calls[0].via="probe",
      t=>t.calls[0].raw=t.calls[0].raw.replace("rule_number\":1","rule_number\":2"),
      t=>t.fixture.rows.pop(),t=>t.calls[0].status=403,t=>t.shots[0].locale="en-US",t=>t.shots[0].lang="zh-Hans",
    ]) {
      const t=mature(); change(t);
      assert.equal(assess(row,t).status,"failed",String(change));
    }
  });
  test("未啟動不列入執行，無法僅靠成功 API 認列其他項",()=>{
    assert.equal(assess(row,{...mature(),error:"未安裝"}).status,"not_run");
    for(const item of plan.filter(x=>x.scene!=="mature"))
      assert.notEqual(assess(item,{...mature(),scene:item.scene}).status,"passed");
  });
}

function example(scene) {
  const t=mature();
  t.scene=scene;
  t.tenant=ids[5];
  t.fixture={seller:"sales",other:"sales-2",customer:ids[2],opportunity_id:ids[3],tenant:ids[4]};
  const ledger={M10:"a".repeat(64),M11:"b".repeat(64),M12:"c".repeat(64),inbox:"d".repeat(64),conversions:"e".repeat(64),
    counts:{entries:0,runs:0,payout_batches:0,payout_lines:0,adjustments:0,pending_adjustment_drafts:0,conversions:0}};
  t.calls=[];
  for(const [i,key] of ["sales","sales-2","other-tenant"].entries())
    t.people.push({key,roles:["sales"],actor_id:ids[i]});
  function call(role,path,status,raw,data) {
    const p=t.people.find(x=>x.key===role);
    const c={role,path,via:"ui",method:data?"POST":"GET",actor:p.actor_id,roles:p.roles,status,
      raw:JSON.stringify(raw),headers:{},...(data?{body:JSON.stringify(data),match:'"1"',key:ids[0],
        before:{...ledger},after:{...ledger}}:{})};
    t.calls.push(c);
    return c;
  }
  const shot=t.shots[0];
  if(scene==="claim") {
    const path="/api/v1/ownership/company-pool";
    call("sales",path,200,{items:[{customer_id:ids[2],state:"available",id:ids[1],version:1}]});
    call("sales","/api/v1/ownership/pool-entries/"+ids[1]+"/claim",201,
      {source_pool_entry_id:ids[1],commission_entitlement_granted:false},{salesperson_id:ids[0]}).after.M11="e".repeat(64);
    t.calls[1].after.inbox="9".repeat(64);
    call("sales",path,200,{items:[{id:ids[1],customer_id:ids[2],version:2,claimed_by:ids[0],state:"claimed",allowed_actions:[]}]});
    call(role,"/api/v1/customers/"+ids[2]+"/ownership-history",200,
      {items:[{state:"active",salesperson_id:ids[0]}]}).via="probe";
    Object.assign(shot,{role:"sales",path:"/ownership/pool",text:"首次聯絡期限 認領 先點不代表先得獎金",anchor:"首次聯絡期限"});
    t.shots.push({...shot,through:3,text:ids[2]+" claimed",anchor:"claimed"});
  } else {
    const who=scene==="tenant"?"other-tenant":"sales-2";
    const status=scene==="tenant"?404:403;
    const raw={code:scene==="tenant"?"resource_not_found":"opportunity_not_owned"};
    const path="/crm/opportunities/"+ids[3],url="/api/v1"+path+"/source-case";
    call(who,url,status,raw);
    call(who,url,status,raw,{action:"record_outcome",outcome:"unreachable",next_step:"明天再撥"}).via="probe";
    call("sales",url,200,{opportunity:{id:ids[3],owner_id:ids[0],version:1},contacts:[]}).via="probe";
    Object.assign(shot,{role:who,path,text:"此資源超出你的授權範圍",anchor:"此資源超出你的授權範圍"});
  }
  return t;
}
if(process.argv[2]!=="fixture") for(const scene of ["claim","denied","tenant"]) {
  test(scene+" 的業務副作用、身分及讀回必須一致",()=>{
    const item=plan.find(x=>x.id==="probe-"+scene);
    const good=assess(item,example(scene));
    assert.equal(good.status,"passed",good.reason);
    const mutations=[t=>t.calls.pop(),t=>t.calls[1].match='"3"',t=>t.calls[1].after.M12="f".repeat(64),
      t=>t.calls[1].key=null,t=>t.shots[0].text="空白",t=>t.calls[1].actor=ids[5]];
    if(scene==="tenant") mutations.push(t=>t.fixture.tenant=t.tenant);
    if(scene==="claim") mutations.push(t=>t.shots[1].text="認領處理中",t=>t.calls[2].raw=t.calls[0].raw,t=>t.calls[1].after.counts.entries=1,t=>t.calls[1].after.conversions="8".repeat(64),t=>t.calls[1].raw=t.calls[1].raw.replace("false","true"));
    for(const change of mutations) {
      const t=example(scene);change(t);
      assert.equal(assess(item,t).status,"failed",String(change));
    }
  });
}

if(process.argv[2]!=="fixture") {
  test("缺操作與選單文字不能冒充業務結果",()=>{
    const t=mature();
    t.shots[0].text+=" 樣本不足 規則版本比較";
    t.shots[0].identityMenu="獎金試算員 承諾";
    for(const id of ["S12.3-state-4","UX5-UC-12-C-N01-5","S12.2-action-4","S12.1-state-5",
      "UX5-UC-12-B-N01-2","UX5-UC-12-B-N01-3","S12.4-action-3"]) {
      const item=plan.find(x=>x.id===id);
      const r=assess(item,{...t,scene:item.scene});
      assert.equal(r.status,"not_run",id);
      assert.doesNotMatch(r.reason,/缺少樣本不足|缺少規則版本比較/);
    }
    t.shots[0].dateControl="datetime-local";
    t.shots[0].nativeDate=["mm","/","dd","/","yyyy","AM"];
    assert.equal(assess(row,t).status,"passed");
    t.shots[0].nativeDate=["年","月","日","上午"];
    assert.equal(assess(row,t).status,"passed");
    t.shots[0].nativeMessage="Please fill out this field.";
    assert.equal(assess(row,t).status,"failed");
  });
  test("未跑分支不可假借其他情境的通過",()=>{
    const t=example("claim");
    assert.equal(assess(plan.find(x=>x.id==="probe-claim"),t).status,"passed");
    assert.equal(assess(plan.find(x=>x.id==="S12.4-action-3"),t).status,"not_run");
  });
  // The historical capture predates native validation logging. Supply a synthetic
  // locale observation for mutation isolation only. Never reissue its receipt.
  if(process.env.ATTRIBUTION_REPLAY) for(const scene of [
    "unknown","race","assign","capacity","payment","miss","contact","sample","schedule","outage","rule"
  ]) test("原件突變 "+scene,()=>{
    const t=JSON.parse(readFileSync(join(process.env.ATTRIBUTION_REPLAY,scene+".json")));
    for(const s of t.shots) s.nativeMessage??="請填寫此欄位";
    const item={id:"mutation-"+scene,expect:scene};
    if(scene==="outage") {
      assert.equal(assess(item,t).status,"not_run");
      return;
    }
    if(scene==="race") t.shots.at(-1).text+=" 重新整理";
    const good=assess(item,t);
    assert.equal(good.status,"passed",good.reason);
    for(const [i,c] of t.calls.entries()) if(c.method==="POST") {
      for(const field of ["M12","conversions","status","role","match"]) {
        const changed=structuredClone(t),r=changed.calls[i];
        if(field==="M12" || field==="conversions") r.after[field]="f".repeat(64);
        else r[field]=field==="status"?500:null;
        assert.notEqual(assess(item,changed).status,"passed",scene+" "+i+" "+field);
      }
    }
  });
}

if(process.argv[2]!=="fixture") {
  test("原批重載必須保留草稿與同六筆來源事件",()=>{
    const t=mature();
    t.scene="outage";
    const preview=ids.map(signal_id=>({signal_id}));
    t.calls=["ready","unavailable","ready"].map(feed_state=>({...t.calls[0],path:"/api/v1/crm/sources/S01",
      raw:JSON.stringify({feed_state,active_rule:1,preview:feed_state==="ready"?preview:[]})}));
    t.shots=["可分派 6 筆 待派 6","候選數不可計算 待派 不可計算","可分派 6 筆 待派 6"].map((text,i)=>({
      ...t.shots[0],path:"/crm/worklists",text,anchor:text,through:i+1,enabled:i===1?[]:["產生名單並公平分派"]}));
    const item=plan.find(x=>x.id==="S12.1-state-5");
    assert.equal(assess(item,t).status,"passed");
    const broken=structuredClone(t); broken.shots[2].enabled=[];
    const why=assess(item,broken).reason;
    assert.match(why,/sales-supervisor .*worklists.*恢復後預覽確認鍵.*HTTP 200/);
    assert.doesNotMatch(why,/故障時停用|待派不可計算/);
    for(const mutate of [t=>t.shots[2].enabled=[],t=>t.calls[2].raw=t.calls[2].raw.replace(ids[1],ids[0]),
      t=>t.shots[1].enabled=t.shots[0].enabled,t=>t.shots.shift()]) {
      const changed=structuredClone(t);mutate(changed);
      assert.notEqual(assess(item,changed).status,"passed");
    }
  });
  test("可見樣本不足不誤報缺字，未展開不算執行",()=>{
    const t=mature(),item=plan.find(x=>x.id==="S12.3-state-4");
    t.scene="small";
    t.shots[0].text+=" 樣本不足";
    assert.equal(assess(item,t).status,"not_run");
    assert.doesNotMatch(assess(item,t).reason,/缺少樣本不足/);
  });
}

// Re-evaluate real UI writes after collection, including scenes with independent
// product failures. A failing locale or a missing prompt must not mask mutations.
if(process.env.ATTRIBUTION_CAPTURE) {
  const loadTrace=name=>JSON.parse(readFileSync(join(process.env.ATTRIBUTION_CAPTURE,name+".json")));
  for(const scene of ["unknown","race","assign","capacity","payment","miss","contact","sample","schedule",
    "outage","rule","interested","decline","entries","refund","dispute"]) {
    test("本輪原件 "+scene+" 的角色、版本與副作用",()=>{
      const trace=loadTrace(scene);
      const item={id:"mutation-"+scene,expect:scene};
      const evaluate=t=>assess(scene==="dispute"?plan.find(x=>x.id==="S12.2-action-3"):item,t);
      const good=evaluate(trace);
      const has=(r,label)=>r.checks.some(x=>x.label.includes(label) && x.ok);
      assert.ok(has(good,"寫入原件"),good.reason);
      if(scene==="outage") {
        assert.equal(trace.shots.length,3);
        trace.shots.shift();
        assert.equal(evaluate(trace).status,"not_run");
        return;
      }
      const writes=trace.calls.filter(c=>c.method==="POST");
      assert.ok(writes.length);
      for(const c of writes) {
        const key=c.key;
        c.key="m12-invalid";
        assert.ok(!has(evaluate(trace),"寫入原件"));
        c.key=key;
        const role=c.role;
        c.role="missing";
        assert.ok(!has(evaluate(trace),"畫面 HTTP"));
        c.role=role;
        if(["entries","refund"].includes(scene)) {
          c.key=ids[0];
          assert.ok(!has(evaluate(trace),"寫入原件"));
          c.key=key;
        } else {
          const valid=c.match;
          c.match=null;
          assert.ok(!has(evaluate(trace),"寫入原件"));
          c.match=valid;
        }
        if(["entries","refund","dispute"].includes(scene)) {
          const label="第 "+(writes.indexOf(c)+1)+" 次寫入";
          for(const suffix of ["後再次讀取帳冊摘要","分錄與付款計數","成交摘要"])
            assert.ok(has(good,label+suffix),good.reason+" "+suffix);
          for(const field of Object.keys(c.after.counts)) {
            c.after.counts[field]++;
            assert.ok(!has(evaluate(trace),label+"分錄與付款計數"),field);
            c.after.counts[field]--;
          }
        }
        for(const name of ["M12","conversions"]) {
          const saved=c.after[name];
          c.after[name]="f".repeat(64);
          const bad=evaluate(trace);
          assert.notDeepEqual(bad.checks,good.checks,scene+" "+name);
          assert.notEqual(bad.status,"passed");
          if(scene==="payment") assert.ok(!has(bad,"不可提前核准"));
          c.after[name]=saved;
        }
      }
    });
  }
  test("本輪空白試算與非零但錯認列均不合格",()=>{
    const item=plan.find(x=>x.id==="S12.2-action-4"),t=loadTrace("entries");
    const preview=t.calls.find(x=>x.method==="POST"),value=JSON.parse(preview.raw);
    const valid=()=>assess(item,t).checks.some(x=>x.label==="非零試算含原認列" && x.ok);
    assert.ok(valid());
    for(const lines of [[],[{recognition_id:ids[1]}]]) {
      preview.raw=JSON.stringify({...value,lines});
      assert.ok(!valid());
    }
    preview.raw=JSON.stringify({...value,control_total:{amount:"0"}});
    assert.ok(!valid());
  });
  test("衝突提示缺失不得連帶誤報草稿或拒絕",()=>{
    const item=plan.find(x=>x.id==="S12.4-state-5"),t=loadTrace("race");
    t.shots[2].text=t.shots[2].text.replaceAll("重新整理","");
    const verdict=assess(item,t);
    assert.match(verdict.reason,/提示重新整理.*實際為.*stale_version.*race-2.png/);
    assert.equal(assess(plan.find(x=>x.id==="probe-race"),t).status,"passed");
    assert.doesNotMatch(verdict.reason,/保留首次聯絡期限|舊版拒絕/);
  });
  test("本輪缺分支與改動裁定必須被拒",()=>{
    for(const [id,missing] of [["UX5-UC-12-B-N01-2","interested"],["UX5-UC-12-B-N01-3","decline"],["S12.4-action-3","race"]]) {
      const item=plan.find(x=>x.id===id),traces={interested:loadTrace("interested")};
      delete traces[missing];
      assert.equal(assess(item,loadTrace(item.scene),traces).status,"not_run");
    }
    const item=plan.find(x=>x.id==="S12.2-action-3"),trace=loadTrace("dispute");
    const decided=trace.calls.filter(c=>c.method==="POST").at(-1);
    decided.match='"1"';
    assert.ok(assess(item,trace).checks.some(x=>x.label.includes("逐版裁定") && !x.ok));
  });
}

if(process.env.ATTRIBUTION_CAPTURE) {
  const load=name=>JSON.parse(readFileSync(join(process.env.ATTRIBUTION_CAPTURE,name+".json")));
  const evaluate=(id,t)=>assess(plan.find(x=>x.id===id),t);
  test("每項失敗保留當時畫面及觀察值",()=>{
    assert.match(evaluate("S12.2-state-2",load("dispute")).reason,/未見.*實際為.*有爭議.*dispute-4.png/);
    assert.match(evaluate("UX5-UC-12-C-N01-4",load("award")).reason,/有效維護人 e6627c56.*award-4.png/);
  });
  for(const scene of ["deal","reject","rival","redevelop","promise","departure","release","coverage"]) {
    test(scene+" 每次寫入都核對獎金",()=>{
      const t=load(scene),item=plan.find(x=>x.scene===scene);
      const posts=t.calls.filter(r=>r.method==="POST");
      assert.ok(posts.length);
      posts.forEach((r,i)=>{
        const valid=()=>assess(item,t).checks.find(x=>x.label==="第 "+(i+1)+" 次寫入未計獎")?.ok;
        assert.ok(valid());
        const saved=r.after.M12;
        r.after.M12="f".repeat(64);
        assert.equal(valid(),false);
        r.after.M12=saved;
        r.after.counts.entries++;
        assert.equal(valid(),false);
        r.after.counts.entries--;
      });
    });
  }
  test("抽樣、歷史草案、舊版批次與預覽須有畫面",()=>{
    for(const [id,scene,index] of [["UX5-UC-12-E-N01-2","sampling",4],["S12.3-action-3","rule",0],
      ["UX5-UC-12-E-N01-5","schedule",6],["S12.1-state-1","excluded",0]]) {
      const t=load(scene),good=evaluate(id,t);
      assert.equal(good.status,"passed",good.reason);
      const shot=t.shots[index];
      shot.text=shot.anchor;
      shot.cohorts=[];
      shot.controls=[];
      shot.enabled=[];
      assert.notEqual(evaluate(id,t).status,"passed",id);
    }
  });
  test("原批次調整不等於績效回寫",()=>{
    const t=load("refund");
    assert.equal(evaluate("S12.2-state-4",t).status,"passed");
    const result=evaluate("UX5-UC-12-C-E03",t);
    assert.ok(result.checks.find(x=>x.label.includes("原明細金額"))?.ok,result.reason);
    assert.match(result.reason,/淨額 26.32.*refund-2.png.*調整回寫原績效.*refund-3.png/);
  });
}
