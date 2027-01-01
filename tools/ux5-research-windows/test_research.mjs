import assert from "node:assert/strict";
import test from "node:test";
import { createHash, randomUUID } from "node:crypto";
import { plan, judge, exactPackage, checkSigning } from "./research.mjs";

test("one inventory includes all eight normal flows, ten exceptions and 5/4/4/4 unique states",()=>{
  const flows=["06-A","06-B","06-C","06-D","07-A","07-B","07-C","07-D"];
  for(const flow of flows) for(const suffix of ["","-E01",...(["06-B","06-C"].includes(flow)?["-E02"]:[])])
    assert.ok(plan.some(s=>s.flow==="UC-"+flow+suffix));
  for(const [screen,n] of Object.entries({"S06.1":5,"S06.2":4,"S07.1":4,"S07.2":4}))
    assert.equal(new Set(plan.filter(s=>s.screen===screen&&s.state).map(s=>s.state)).size,n);
  assert.equal(new Set(plan.map(s=>s.id)).size,51);
});

function sample() {
  const caseId=randomUUID(), spec=plan[0], path="/api/v1/review-cases/"+caseId+"/research-workbench";
  return {caseId,caseVersion:2,versionId:null,id:spec.id,role:"analyst",entry:"/admin/?as=analyst#/reviews/"+caseId,
    assertions:[...spec.expected],focus:"原稿可用",text:spec.expected.join("\n"),inViewport:true,width:1440,
    viewport:[1440,900,"zh-TW","zh-Hant","Asia/Taipei"],counts:[0,0,0],
    http:[{path,url:path,method:"GET",status:200,actor:"analyst",actorId:randomUUID(),
      result:{stage:"original_available",review_case_id:caseId,case_version:2,report:null}}]};
}
test("read-only original binds visible evidence, role, case, version and real HTTP status",()=>{
  judge(plan[0],sample());
  for(const change of [
    r=>r.http=[],r=>r.assertions.pop(),r=>r.focus="",r=>r.inViewport=false,r=>r.text="原稿可用",
    r=>r.http[0].status=403,r=>r.http[0].actor="analyst-signer",r=>r.caseVersion++,r=>r.entry="/admin/",
    r=>r.http[0].result.stage="closed",r=>r.counts=[1,0,0],r=>r.viewport[2]="en-US",
    r=>r.http.push({...r.http[0],method:"POST",body:{},key:null}),
  ]) {
    const r=sample();
    change(r);
    assert.throws(()=>judge(plan[0],r));
  }
});

const sum = value=>createHash("sha256").update(value).digest("hex");
function bundle() {
  const report="合成報告",body="合成訊號",id=randomUUID(),report_id=randomUUID(),ref=randomUUID();
  const policy={policy_version:"1",service_codes:["test"]};
  const message={channel:"legendflow",template_version:"v1",body};
  return [
    {id,report_id,version:4,report_content_sha256:sum(report),bundle_manifest_sha256:sum("bundle"),
      recommendation_version_ids:[ref],required_review_ids:[randomUUID()],
      channel_texts:[{...message,body_sha256:sum(body),recommendation_version_ids:[ref]}],
      audience_policy:{...policy,audience_policy_sha256:sum(JSON.stringify(policy))}},
    {report_version_id:id,report_id,version:4,report_text:report,signing_method:{synthetic:true},blockers:[],
      decisions:[{recommendation_version_id:ref,action:"entry",rationale:"合成理由",messages:[message]}]},
  ];
}
test("reject changed report, advice, channel text, audience, version, absent review and non-synthetic method",()=>{
  exactPackage(...bundle());
  for(const change of [
    (v,p)=>p.report_text+="!", v=>v.version++,v=>v.required_review_ids=[],
    (v,p)=>p.decisions[0].recommendation_version_id=randomUUID(),v=>v.channel_texts[0].body+="!",
    v=>v.audience_policy.service_codes.push("extra"), (v,p)=>p.signing_method.synthetic=false,
    (v,p)=>p.decisions[0].messages[0].template_version="v2", (v,p)=>p.blockers.push({code:"newer_version"}),
  ]) {
    const pair=bundle(); change(...pair); assert.throws(()=>exactPackage(...pair));
  }
});

test("a retry requires its own preview between two successful qualification reads by the signer",()=>{
  const [v,pack]=bundle(), actorId=randomUUID(), credential_id=randomUUID();
  const root="/api/v1/report-versions/"+v.id;
  const get=(path,result)=>({path,url:path,actorId,method:"GET",status:200,result});
  const qualify=()=>get("/api/v1/people/work-items?report_version_id="+v.id,{signing_qualification:{
    qualified:true,actor_id:actorId,report_version_id:v.id,report_revision:v.version,credential_id,
  }});
  const attempt=()=>[get(root,v),qualify(),get(root+"/signing-package",pack),qualify(),
    {path:root+"/signature",method:"POST",actor:"analyst-signer",actorId,version:'"4"',
      body:{...v,credential_id,signing_intent_confirmed:true}}];
  checkSigning([...attempt(),...attempt()]);
  for (const change of [
    a=>a.splice(1,3),a=>a.splice(2,1),a=>a.splice(3,1),a=>a[1].status=403,
    a=>a[3].actorId=randomUUID(),a=>a[2].actorId=randomUUID(),a=>a.splice(1,0,...a.splice(2,1)),
  ]) {
    const retry=attempt();
    change(retry);
    assert.throws(()=>checkSigning([...attempt(),...retry]));
  }
});

test("transfer binds the supervisor's case version and available assignee to the following GET",()=>{
  const spec=plan.find(s=>s.id==="assign");
  const r=sample();
  Object.assign(r,{role:spec.role,id:spec.id,entry:"/admin/?as=research-supervisor#/reviews/"+r.caseId,
    assertions:spec.expected,text:spec.expected.join("\n"),focus:spec.expected[0],alternate:randomUUID(),versionId:randomUUID()});
  const before={...r.http[0],actor:spec.role,actorId:randomUUID(),result:{case_version:1,
    eligibility:{available_analysts:[{actor_id:r.alternate}]}}};
  const path="/api/v1/review-cases/"+r.caseId+"/assignment";
  r.http.push(before,{...before,path,url:path,method:"POST",version:'"1"',body:{assignee_id:r.alternate},
    key:"assign-once",result:{assignee_id:r.alternate}},
    {...before,result:{review_case_id:r.caseId,case_version:2,report:{current_version_id:r.versionId},
      takeover:{required:true},allowed_publication_scope:false}});
  judge(spec,r);
  for(const change of [
    a=>a.http[2].version='"2"',a=>a.http[2].body.assignee_id=randomUUID(),
    a=>a.http[1].result.eligibility.available_analysts=[],a=>a.http.pop(),a=>a.http[3].result.takeover.required=false,
  ]) {
    const copy=structuredClone(r);
    change(copy);
    assert.throws(()=>judge(spec,copy));
  }
});
