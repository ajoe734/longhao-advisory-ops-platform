// The full inventory is also the offline verifier's contract. No pilot or optional rows.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { createInterface } from "node:readline";
import { pathToFileURL } from "node:url";

const analyst = "analyst", reviewer = "analyst-reviewer", supervisor = "research-supervisor", signer = "analyst-signer";
const bench = "research-workbench", outcome = "signing-outcome", query = "signature-query";
export const plan = [];
function row(group, id, flow, screen, state, role, title, detail, endpoint, status = 200) {
  plan.push({group, id, flow:"UC-" + flow, screen:"S" + screen, state, role, expected:[title,detail], endpoint,status});
}
row("original","source-ready","06-A","06.1","原稿可用",analyst,"原稿可用","直接採用原稿",bench);
row("original","adopt","06-A","06.1","需第二覆核",analyst,"需第二覆核","直接採用原稿","adopt-source",201);
row("original","professional","06-A","06.1",null,reviewer,"已記錄 v1 的確認","需第二覆核","review",201);
row("original","scope","06-A","06.1",null,analyst,"需第二覆核","正式簽章包","publication-scope",201);
row("original","freeze","06-A","07.1",null,analyst,"簽署確認","將簽的精確版本","freeze");
row("original","ready","07-A","07.1","準備簽署",signer,"整包預覽","目前為合成供應商","signing-package");
row("original","accepted","07-A","07.2",null,signer,"簽署處理中","未發布，待簽署結果","signature",202);
row("original","published","07-A","07.2","簽署成功",signer,"正式報告已可讀","簽署成功，已核驗",outcome);
row("policy","one-review","06-A","06.1",null,reviewer,"待確認發布範圍","已記錄 v1 的確認","review",201);
row("source","insufficient","06-A-E01","06.1","來源不足",analyst,"來源不足","缺少營收依據","return-to-source",201);
row("source","supplemented","06-A-E01","06.1",null,analyst,"已解決的問題","需第二覆核","adopt-source",201);
row("edit","download","06-B","06.2",null,analyst,"下載範圍","不追蹤個人工具內容","research-artifacts");
row("edit","parse","06-B-E01","06.2","檔案解析失敗",analyst,"無法讀取編修文件","UTF-8",bench);
row("edit","private","06-B-E01","06.2","私密資料範圍不符",analyst,"共用研究不可含會員個人資料","去識別後重新上傳","research-versions",422);
row("edit","unchanged","06-B","06.2","無實質變更",analyst,"無實質變更","未建立新版","research-versions",409);
row("edit","base","06-B-E02","06.2","基底版本過舊",analyst,"基底版本過舊","重新套入仍有效內容","research-versions",412);
row("edit","diff","06-B","06.2",null,analyst,"重要變更","數值、方向、來源、風險、結論與假設","research-versions",201);
row("edit","recheck","06-B","06.1",null,reviewer,"已記錄 v3 的確認","需第二覆核","review",201);
row("issues","return","06-C","06.1",null,reviewer,"退修問題（未解決 1","請補風險來源","review",201);
row("issues","irrelevant","06-C-E01","06.1",null,reviewer,"問題未逐項解決","僅修正標題",bench);
row("issues","again","06-C-E01","06.1",null,reviewer,"再次退回","補件與風險無關","review",201);
row("issues","answer","06-C","06.2",null,analyst,"已送回原覆核點","新版第 1 行","issue-responses",201);
row("issues","resolved","06-C","06.1",null,reviewer,"已解決的問題","已記錄 v2 的確認","review",201);
row("end","closed","06-C-E02","06.1",null,analyst,"關聯決策已同步停止","沒有發布","not-adopt",201);
row("change","changed","06-D","06.1","版本被更新",analyst,"審查依據已改變","來源更正後的理由",bench);
row("change","revised","06-D","06.1",null,analyst,"需第二覆核","依更正後資料重寫","research-versions",201);
row("transfer","conflict","06-D","06.1","資格／衝突阻擋",analyst,"資格或利益衝突阻擋","利益衝突，尚未解除",bench);
row("transfer","assign","06-D","06.1",null,supervisor,"已改派","待接手確認","assignment");
row("transfer","takeover","06-D","06.1",null,"analyst-2","已確認接手目前版本","待確認發布範圍","takeover-confirmation",201);
row("transfer","denied","06-D","06.1",null,analyst,"您目前不能開啟此研究案","研究工作頁",bench,404);
row("waiting","no-analyst","06-D-E01","06.1",null,supervisor,"待合格人員","不會簽署或交付",bench);
row("revoke","identity","07-A","07.1","本人驗證失敗",signer,"輸入的憑證未經核定","資格未確認","work-items");
row("revoke","revoked","07-A","07.1","資格或必要覆核不足",signer,"簽署憑證尚未確認","資格未確認","work-items");
row("stale","superseded","07-A-E01","07.1","版本已變更",signer,"此報告版本目前不可簽署","資格未確認","work-items");
row("stale","new-review","07-A-E01","06.1",null,analyst,"需第二覆核","來源更正",bench);
row("stale","reconfirm","07-A-E01","07.1",null,signer,"整包預覽","合成修訂","signing-package");
row("lost","unknown","07-B","07.2","簽署未知",signer,"結果未知","查明前不發布","signature",503);
row("lost","unsettled","07-B","07.2",null,signer,"查詢原筆：仍未知","結果未知",query);
row("lost","established","07-B","07.2",null,signer,"供應商已確認簽署，待核驗證據","未發布，待簽署結果",query);
row("lost","recovered","07-B","07.2",null,signer,"正式報告已可讀","與報告版本一致",outcome);
row("retry","failed","07-B","07.2","明確失敗／取消",signer,"明確失敗","返回簽署重試",query);
row("retry","retried","07-B","07.2",null,signer,"正式報告已可讀","簽署成功，已核驗",outcome);
row("mismatch","isolated","07-B-E01","07.2",null,signer,"核驗不符，已隔離","不能人工改為成功",outcome);
row("hold","blocked","07-C","07.2","發布阻塞",signer,"發布阻塞","已簽署，報告尚不可讀",outcome);
row("hold","repaired","07-C","07.2",null,signer,"正式報告已可讀","會員端連結：可讀",outcome);
row("replace","replaced","07-C-E01","07.2",null,signer,"發布阻塞","會員端連結：尚不可讀",outcome);
row("replace","replacement","07-C-E01","07.2",null,signer,"正式報告已可讀","與報告版本一致",outcome);
row("batch","select","07-D","07.1",null,signer,"本次共簽署 3 件","具體方向","signing-candidates");
row("batch","invalidated","07-D-E01","07.1",null,signer,"整批未送出","其他項目不受影響","signing-candidates");
row("batch","exclude","07-D","07.2",null,signer,"排除 1 件","本次批次（2 件）","signing-batches",202);
row("batch","partial","07-D","07.2",null,signer,"本次批次（2 件）","明確失敗",outcome);

const sum = data => createHash("sha256").update(data).digest("hex");
const uuid = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/;
const hash = /^[\da-f]{64}$/;
const last = (events, suffix) => events.findLast(e => e.path.endsWith("/" + suffix));
const posts = (events, suffix) => events.filter(e => e.method === "POST" && e.path.endsWith("/" + suffix));
const byVersion = (http, id) => last(http, "report-versions/" + id)?.result;

export function exactPackage(v, pack) {
  assert.match(v.id, uuid);
  assert.equal(v.id, pack.report_version_id);
  assert.equal(v.version, pack.version);
  assert.equal(v.report_id, pack.report_id);
  assert.equal(v.report_content_sha256, sum(pack.report_text));
  assert.match(v.bundle_manifest_sha256, hash);
  assert.deepEqual(pack.blockers, []);
  assert.ok(pack.signing_method.synthetic && v.required_review_ids.length && pack.decisions.length);
  assert.deepEqual(pack.decisions.map(d => d.recommendation_version_id), v.recommendation_version_ids);
  const {audience_policy_sha256, ...policy} = v.audience_policy;
  assert.equal(audience_policy_sha256, sum(JSON.stringify(policy,Object.keys(policy).sort())));
  assert.ok(v.channel_texts.length);
  for (const ch of v.channel_texts) {
    assert.equal(ch.body_sha256, sum(ch.body));
    assert.deepEqual(ch.recommendation_version_ids,v.recommendation_version_ids);
  }
  for (const d of pack.decisions) {
    assert.ok(d.rationale && d.action);
    assert.deepEqual(d.messages, v.channel_texts.map(({channel,body,template_version}) => ({channel,body,template_version})));
  }
}

function checkSigning(http) {
  for (const [i,e] of http.entries()) {
    if (!e.path.endsWith("/signature") && !(e.path.endsWith("/signing-batches") && e.method === "POST")) continue;
    const before = http.slice(0,i), items = e.body.items ?? [e.body];
    const id = items[0].report_version_id ?? e.path.split("/").at(-2);
    const v = byVersion(before,id);
    assert.equal(e.actor,signer);
    assert.equal(e.body.signing_intent_confirmed,true);
    exactPackage(v,last(before,"signing-package").result);
    const checks = before.filter(a => a.path.endsWith("/work-items") && a.url.endsWith(id)).slice(-2);
    assert.equal(checks.length,2);
    for (const check of checks) {
      const q = check.result.signing_qualification;
      assert.ok(q.qualified && q.actor_id === e.actorId && q.report_version_id === id && q.report_revision === v.version);
      assert.equal(q.credential_id,e.body.credential_id);
    }
    if (!e.body.items) assert.equal(e.version,JSON.stringify(String(v.version)));
    for (const item of items) {
      const version = item.report_version_id ? last(before,"signing-candidates").result.items.find(a=>a.id===item.report_version_id) : v;
      if (item.report_version_id) assert.equal(item.version,version.version);
      for (const field of ["report_content_sha256","bundle_manifest_sha256","required_review_ids"]) {
        assert.deepEqual(item[field],version[field]);
      }
    }
  }
}

export function judge(spec, r) {
  const {id,role,screen,expected,endpoint,status} = spec;
  assert.equal(r.id,id);
  assert.equal(r.role,role);
  assert.match(r.caseId,uuid);
  assert.ok(Number.isInteger(r.caseVersion) && r.caseVersion > 0);
  const review = screen.startsWith("S06");
  const route = review ? "/reviews/"+r.caseId : "/report-versions/"+r.versionId+"/sign";
  assert.equal(r.entry,"/admin/?as="+role+"#"+route);
  assert.deepEqual(r.assertions,expected);
  for (const word of expected) assert.ok(r.text.includes(word), "visible text: " + word);
  assert.ok(r.focus.includes(expected[0]) && r.inViewport && r.width <= 1440);
  assert.deepEqual(r.viewport,[1440,900,"zh-TW","zh-Hant","Asia/Taipei"]);
  const {http,counts,controls} = r;
  assert.ok(http.length && http.every(e => e.actor && uuid.test(e.actorId) && Number.isInteger(e.status) &&
    e.url.split("?")[0] === e.path && e.path.startsWith("/api/v1/") && ["GET","POST"].includes(e.method)));
  for (const e of http.filter(e => e.method==="POST")) {
    assert.ok(e.key && e.body, "missing original key or payload");
    if (!/\/(signature-query|signing-batches)$/.test(e.path)) assert.ok(e.version, "missing If-Match");
  }
  const event = endpoint==="research-artifacts" ? http.find(e=>e.path.includes("/research-artifacts/")) : last(http,endpoint);
  assert.equal(event?.actor,role,endpoint);
  assert.equal(event.status,status,endpoint);
  const w = last(http,bench)?.result, value=event.result;
  if (review) {
    assert.equal(last(http,bench).path,"/api/v1/review-cases/"+r.caseId+"/research-workbench");
    if (status !== 404) {
      assert.equal(w.review_case_id,r.caseId);
      assert.equal(w.case_version,r.caseVersion);
      assert.equal(w.report?.current_version_id ?? null,r.versionId);
    }
  } else {
    assert.match(r.versionId,uuid);
    assert.ok(http.some(e=>e.actor===role && e.path==="/api/v1/report-versions/"+r.versionId && e.status===200));
  }
  checkSigning(http);
  if (id==="source-ready") assert.equal(w.stage,"original_available");
  if (["adopt","supplemented","one-review","freeze"].includes(id)) {
    const adopted=last(http,"adopt-source"), original=http.find(e=>e.path.endsWith("/"+bench)).result;
    assert.equal(adopted.body.source_digest,original.adoption.digest);
    assert.equal(adopted.result.versions[0].report_content_sha256,original.source_artifact.sha256);
    assert.equal(r.downloads,0);
    assert.equal(posts(http,"research-versions").length,0);
    assert.deepEqual(adopted.result.review_requirement.types,id==="one-review"?["professional"]:["professional","compliance"]);
    assert.ok(adopted.result.review_requirement.policy_version);
  }
  if (id==="professional") assert.deepEqual(value.review_requirement.missing,["compliance"]);
  if (id==="one-review") assert.deepEqual(value.review_requirement.missing,[]);
  if (id==="scope") assert.deepEqual(value.review_requirement.missing,["professional","compliance"]);
  if (id==="freeze") {
    assert.equal(value.id,r.versionId);
    assert.equal(value.state,"ready_to_sign");
    assert.equal(event.body.required_review_ids.length,2);
    assert.deepEqual(event.body.required_review_ids,value.required_review_ids);
  }
  if (id==="insufficient") assert.equal(value.stage,"source_insufficient");
  if (id==="supplemented") assert.equal(value.resolved_issues[0].rounds.at(-1).kind,"resolved");
  if (id==="download") {
    assert.equal(value.sha256,w.versions[0].artifact.sha256);
    assert.equal(r.downloads,1);
  }
  if (id==="parse") assert.equal(posts(http,"research-versions").length,0);
  if (id==="private") assert.equal(value.code,"RESEARCH_PRIVATE_CONTENT");
  if (id==="unchanged") assert.equal(value.code,"RESEARCH_UNCHANGED");
  if (id==="base") assert.notEqual(event.body.base_version_id,w.report.current_version_id);
  if (id==="diff") {
    assert.equal(event.body.base_version_id,w.versions[1].id);
    assert.equal(w.versions[0].reviews.length,0);
    const topics = w.comparison.lines.flatMap(l=>l.topics);
    for (const topic of ["figure","direction","source","risk","conclusion"]) assert.ok(topics.includes(topic));
    assert.ok(w.comparison.lines.some(l=>l.part==="signal"));
  }
  if (spec.group==="issues") {
    const issue = [...w.open_issues,...w.resolved_issues][0];
    assert.equal(issue.id,posts(http,"review")[0].result.open_issues[0].id);
    const rounds = ["raised","answered","returned","answered","resolved"];
    assert.deepEqual(issue.rounds.map(a=>a.kind),rounds.slice(0,["return","irrelevant","again","answer","resolved"].indexOf(id)+1));
  }
  if (id==="closed") assert.ok(w.stage==="closed" && w.closure.decision_state==="stopped" && !w.allowed_upload);
  if (id==="changed") assert.ok(!w.allowed_publication_scope && w.source_changes.fields.some(f=>f.field==="rationale" && f.before!==f.after));
  if (id==="revised") assert.ok(!w.source_changes && w.stage==="review_required");
  if (id==="conflict") assert.ok(!w.allowed_upload && w.eligibility.own_denial==="RESEARCH_INSTRUMENT_CONFLICT");
  if (id==="takeover") assert.ok(w.takeover.confirmed_at && w.allowed_publication_scope && event.body.report_version_id===r.versionId);
  if (id==="no-analyst") assert.ok(w.eligibility.awaiting_qualified_analyst && !w.eligibility.available_analysts.length);
  if (id==="identity") assert.ok(value.signing_qualification.qualified && r.signDisabled);
  if (["revoked","superseded"].includes(id)) {
    assert.ok(!value.signing_qualification.qualified && r.signDisabled);
    assert.equal(value.signing_qualification.blocking_reason,id==="revoked"?"credential_unverified":"version_unavailable");
  }
  if (["ready","reconfirm","select"].includes(id)) {
    const v=byVersion(http,r.versionId), pack=last(http,"signing-package").result;
    exactPackage(v,pack);
    assert.equal(pack.review_case_id,r.caseId);
    assert.ok(r.intent && !r.signDisabled);
    for (const text of [pack.report_text,v.report_content_sha256,v.bundle_manifest_sha256,...v.channel_texts.map(c=>c.body),
                        ...v.audience_policy.service_codes]) assert.ok(r.text.includes(text));
    if (id==="reconfirm") assert.notEqual(r.versionId,r.versions[0]);
  }
  if (["select","invalidated"].includes(id)) {
    assert.equal(posts(http,"signing-batches").length,0);
    if (id==="invalidated") assert.ok(r.signDisabled && controls.includes("batch-change"));
  }
  if (screen!=="S07.2") return assert.deepEqual(counts,[0,0,0]);
  const result=last(http,outcome).result, sig=result.signature, read=result.reading;
  assert.equal(result.review_case_id,r.caseId);
  assert.equal(result.report_version_id,r.versionId);
  assert.ok(r.signDisabled && r.facts===3);
  const expectedState = {accepted:"waiting",unknown:"unknown",unsettled:"unknown",established:"established",
    failed:"failed",isolated:"mismatch",exclude:"waiting"}[id] ?? "verified";
  assert.equal(sig.state,expectedState);
  const batch=spec.group==="batch", retry=id==="retried", replaced=id==="replacement";
  const n = batch||retry||replaced ? 2 : 1;
  const blocked=["blocked","replaced"].includes(id);
  const signed = expectedState==="verified";
  assert.deepEqual(counts,[n,signed?(replaced?2:1):0,signed&&!blocked?1:0]);
  if (batch) {
    const [request] = posts(http,"signing-batches");
    assert.deepEqual(request.body.items.map(a=>a.report_version_id),r.versions.slice(0,2));
    assert.equal(request.body.exclusions.length,1);
    assert.equal(request.body.exclusions[0].report_version_id,r.versions[2]);
    assert.ok(request.body.exclusions[0].reason_code);
  } else {
    const attempts=posts(http,"signature");
    assert.equal(attempts.length,n);
    assert.equal(new Set(attempts.map(a=>a.key)).size,n);
    if (retry) assert.deepEqual(sig.attempts.map(a=>a.state),["failed","verified"]);
    if (replaced) assert.notEqual(attempts[0].body.bundle_manifest_sha256,attempts[1].body.bundle_manifest_sha256);
    if (["lost","retry"].includes(spec.group)) {
      assert.equal(attempts[0].status,503);
      const detail=http.find(a=>a.path.endsWith("/recovery/"+sig.attempts[0].signature_request_id));
      assert.equal(detail.result.correlation_id,attempts[0].correlation);
      for (const q of posts(http,query)) assert.equal(q.body.signature_request_id,sig.attempts[0].signature_request_id);
    }
  }
  if (signed) {
    assert.ok(sig.evidence.matches_report);
    assert.equal(sig.evidence.content_sha256,result.report_content_sha256);
    assert.equal(sig.evidence.bundle_sha256,result.bundle_manifest_sha256);
  }
  if (signed && !blocked) {
    assert.ok(read.readable && read.published && read.report_stored && read.publication_ids.length===1);
    assert.equal(result.delivery.waiting_count,0);
  } else {
    assert.ok(!read.readable && !read.published && !r.text.includes("件已解除依據限制"));
    if (blocked) assert.ok(read.state==="blocked" && result.blocker && result.delivery.waiting_count>0);
    if (id==="replaced") assert.equal(result.blocker.code,"package_replaced");
    assert.equal(sig.can_retry,id==="failed");
  }
}
