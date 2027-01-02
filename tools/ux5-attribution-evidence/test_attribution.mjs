import assert from "node:assert/strict";
import {mkdirSync, readFileSync, writeFileSync, copyFileSync} from "node:fs";
import {join} from "node:path";
import test from "node:test";
import {assess,hash,names,plan,rebuild,verify} from "./attribution.mjs";

const actor="00000000-0000-4000-8000-000000000001";
const role="sales-supervisor";
const ids=Array.from({length:6},(_,i)=>String(i+1).padStart(8,"0")+actor.slice(8));
const text="6／6 指派時間 下鑽 6 筆機會 v1 "+ids.map(id=>id.slice(0,8)).join(" ");
function mature() {
  const roles=["sales_supervisor"];
  return {scene:"mature",errors:[],people:[{key:role,actor_id:actor,roles}],
    fixture:{rows:ids.map(opportunity_id=>({opportunity_id}))},
    shots:[{path:"/crm/funnel",role,anchor:"指派時間",text,x:120,y:250,exposed:true,through:1,
      locale:"zh-TW",lang:"zh-TW",zone:"Asia/Taipei",enabled:[]}],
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
    write(channel+"/browser.json",{meta,os:"win32",executable:channel+".exe",version:"123.0.0.0"});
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
  write("receipt.json",rebuild(dir,meta));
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
      t=>t.fixture.rows.pop(),t=>t.calls[0].status=403,t=>t.shots[0].locale="en-US",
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
