# UX5-COMPLIANCE-DEV-5 法遵原鍵收據消費端

接回 [UX5-COMPLIANCE 工作包](../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md) 的 UC-18-A／B／C 和 S18.1–S18.3。入口為 `#/compliance`，沿用正式素材與制度表單和 `StatePanel`。母卡、母卡候選及外部驗收均未異動。

**本分支尚有 9 個舊 DOM 案例失敗。** 本卡六檔範圍未包含兩個需更新的舊套件。已用任務狀態回報 Supervisor。文末差異僅在記憶體試跑，等待依協作規範 §0.7 核對平行衝突及更新本卡範圍。未交審，無同候選 CI、merge 或驗收結論。

## 基準與責任

- 分支 `codex/ux5-compliance-dev-5` 由正常同步的 `origin/dev` 建立，base `2f599ef3cc37bb8b40ea926f97188ac4e1de694f`。再取回 `origin/dev` 到 `3d12389022f686350618fd5f19bc7afb23fd6c5c` 時核對兩側無本卡重疊變更，未重寫發布歷史。
- [DEV-4 #214](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/214) 的 `21af4727eeada451f1601af061d8663889d89f18` 與 base 比對 `longhao_platform/store.py`、`modules/compliance/service.py`、[測試](test_ux5_command_receipts.py)、[紀錄](ux5-command-receipts.md)及[收據契約提案](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md) 五檔均無差異。
- 實作與測試 head `c9bb1725d0a045b9a3e627ff1537d95e331c7246`。以下命令除個別指定外使用此版。另加本文件後的完整遠端 head 見本卡狀態。執行 owner Codex，提交訊息含 `LLM-Agent: codex`。共用 Git 設定的作者與提交者顯示為 Claude2。保留實際歷史，待 Codex2 依最終候選作者、提交訊息與原生准入重新核對獨審資格。未用別名代審。
- 改動在 [api.ts](../../../apps/admin/src/features/compliance/api.ts)、[forms.tsx](../../../apps/admin/src/features/compliance/forms.tsx)、[Materials.tsx](../../../apps/admin/src/features/compliance/Materials.tsx)、[Policies.tsx](../../../apps/admin/src/features/compliance/Policies.tsx)、[掛載測試](ux5-receipt-consumer.test.mjs)與本文。無後端、權限、共享畫面、樣式、鎖檔、migration 或設定變更。

## 查原條件和驗收對照

下表的 DOM 指 [ux5-receipt-consumer.test.mjs](ux5-receipt-consumer.test.mjs)。舊誤判由 owner 自行重現，無本卡前輪獨審退修。

| 驗收／觸發 | 程式與正式依據 | 舊版 → 實測 | 缺口 |
|---|---|---|---|
| 只有原鍵的完整受理收據才能解除未知。物件相似或新版均不足 | `useCommands` 的一般重讀只更新當前物件。「查詢原筆」才用 `ComplianceApi.lookupReceipt` 核對命令、事件、歷史證據，再讀當前物件 | 紅燈 `fc66b935d4b1807dcd1229315c74909c7ae1fcc1` 沿用 base 產品碼。DOM 首例 SUBMIT 失聯，只有相符 GET 即丟失原鍵，1 敗、退出 1。修正 `a4f67fba3b3c11625bb267dbba2096a4e325457d` 同案通過、退出 0 | 舊測試依賴失效查法，見下表 |
| 七命令原鍵、原本文、原版本、制度換算 | `ActionForm` 送出前保存操作、序列化本文、原鍵、送出時間、原始公開版及資源歸屬。`Draft`、`MaterialDetail`、`DocumentLine` 傳入正式 operation 及歷史結果核對函式。指紋沿用 `store.command_fingerprint`，UTF-8、排序緊湊 JSON，平坦欄位含整數與 null | DOM 的八個表單時序含 DECIDE 核准與撤回。CREATE 以原身分及鍵按 `http.py::_MATERIAL_NAMESPACE` 算 UUIDv5，版本 0。REVISE、SUBMIT、DECIDE、USE 沿原 ID 及 If-Match。PROPOSE、POLICY_DECIDE 以租戶作聚合 ID，原 If-Match 1／2 對應命令 0／1，收據聚合版 1／2，歷史公開版 2／3。11 筆 DEV-4 實例另驗互通 | 指紋核對 canonical command，無 HTTP 原始位元組保存主張 |
| 查詢無重送、無上傳 | `lookupReceipt` 僅向提案操作送唯讀 POST，鍵與本文放 JSON。查詢不附業務 Idempotency-Key／If-Match 或自報 actor／tenant。查後只允許授權 GET | 八例皆核對真實 POST 本文、鍵與版號。編輯原表單、再次觸發 submit、重複查詢後業務寫入仍各 1 次。附件 CREATE／REVISE／DECIDE／USE／POLICY_DECIDE 各 1，SUBMIT 0，PROPOSE 3 | 計數為 fake fetch 邊界。未驗查核 HTTP 路由的資料庫增量 |
| 未實作、異文、錯版、缺證、傳輸或查詢失敗 | 僅 200 且 accepted，命令全欄、原指紋、receipt 同一物件與下一聚合版、replayed、單一 UUID 事件、空歷史權限、`completeHistory` 和 `verifyResult` 必須一致 | DOM 測 202／404／405／409／412／422／500／501／503、斷線、壞 JSON、unknown、改鍵／異文／錯人／缺事件等，均保留原鍵。探測 `e886c4ecd621f87b9466eb5005a83310716ed61b` 另發現六種歷史缺證仍啟動 GET。補查版次摘要、建立／送審／決定時間、核准證據及文件唯一性，`0f1ace03bb8c075b6ff368a2de239e11a5f8902c` 全 35 過 | 鎖內跨快照一致性及當下角色仍由服務負責 |
| 換身分、撤權與跨租戶隔離 | `App` 按 identity 建立 fetcher 並切換掛載，`slotFor` 以 fetcher 和資源隔離，查詢有 AbortSignal 和原 attempt 比對。401／403 隱藏並清除暫存，未將憑證、命令或回應寫入瀏覽器儲存 | DOM 測收據及 GET 兩個時點換人、401／403、跨租戶、換頁、舊查詢晚回。探測 `2dc770acb3a91e0f038f20456b1af679eee85841` 發現普通 404 隱藏後清掉待查鍵，1 敗 1 過。實作 head 兩例過，404 後再授權仍鎖原鍵 | 缺本人或租戶的可信來源時維持未知，見下節 |
| 歷史受理與目前動作分離 | adapter 僅交出重讀路徑與公開版。`useCommands` 等原目標的授權 GET 成功且版本不倒退才解除待查。後續動作與 service gates 只取自 GET。命令 412 的 `Conflict` 仍須主動比較才允許套回文字 | DOM 暫扣 GET，確認沒有可送表單或歷史權限。舊版、缺 allowed_actions、傳輸失敗都未開放。新 GET 才依目前權限顯示提案。原 412 比較、撤權、附件清空回歸皆通過 | 尚無整頁恢復 |
| 同一候選獨審與 CI | 原生 candidate lifecycle | 待更新舊套件後重跑並交審。無核准、CI、merge 或母卡驗收 SHA | 不得沿用 DEV-4 的結果 |

## HTTP 模擬範圍與母卡接回

1. **正式 HTTP 尚未接通。** jsdom 載入 Vite 建置後的正式 App、路由、身分選單、表單與按鈕。fetch 合成 readiness、dev-identities、素材清單／明細、制度看板、附件登錄、失聯的業務 POST，以及提案 `POST /api/v1/compliance/command-receipts:lookup`。jsdom 補用 Node Web Crypto 與 TextEncoder，新增案例固定 UUID 以核對原 ID。未啟動伺服器。將來由平台 steward 經 authenticator、HR、角色與物件資格接回 `ComplianceService.lookup_command_receipt`，禁止 execute fallback。
2. **共享契約與身分來源待登錄。** 共享 `screens/compliance.tsx` 只給素材 canCreate、給制度 actorId，`PolicyBoard` 未含租戶。合成 adapter 在已授權 GET 的回應提供 `X-Actor-Id`、`X-Tenant-Id`，兩者為本地接線假設，現役 API 未提供。缺兩者時不向提案端點送本文，結果保持未知。未以本地選單、可改的儲存鍵或查回收據自身當作身分證明。請 steward 核定安全身分投影、查核操作、no-store、OpenAPI、catalog 及 RBAC。
3. **持久化待辦。** 只有同一身分工作階段的記憶體 attempt。沿用 DEV-4 的 `InMemoryAtomicStore._receipts`。未改 `0001_domains.sql` 的 `core.idempotency_record`，未驗 PG、RLS、跨程序、保存期限或密鑰治理。
4. **整頁及外部驗收待辦。** 母卡接回整頁／跨分頁恢復與清理、真實身分、1280／1440 瀏覽器、UC-18 全流程、E2E-06／07、通路撤下與申報原件、公司核定及合併後同版驗收。無真客戶、真通路或正式制度變更。

## 可重跑檢查

Node 22.23.5、Python 3.12.3，從工作樹根目錄執行。沿用預置依賴。表內測試均已結束，未跳過案例。

| 命令 | 實際結果 |
|---|---|
| `(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null && node_modules/.bin/vite build)` | 退出 0。Vite 8.3.8 提示主 JS 超過 500 kB |
| `node --test --test-reporter=spec tests/modules/compliance/ux5-receipt-consumer.test.mjs` | 37 過，退出 0。早期測試直接比較掛載中的 DOM 節點與 null，失敗時輸出耗用大量記憶體，一次中止、一次超時。改驗 fieldset 停用後重跑完成 |
| `node --test --test-concurrency=2 --test-reporter=spec tests/modules/compliance/ux5-*.test.mjs` | 68 例，59 過、9 敗，退出 1。command-recovery 7／15，withdrawal-impact 7／8，policy-applicability 8／8，新專項 37／37 |
| `node --test --test-reporter=spec apps/admin/tests/foundation.test.mjs` | 107 過，退出 0 |
| `export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:; "$ORCH_STATUS_ROOT/.venv/bin/python" -m pytest -q -p no:cacheprovider --tb=short tests/modules/compliance/ qa/test_ux_v4_compliance.py` | 39 過，退出 0。既有 FastAPI OpenTelemetry 和 Starlette httpx 棄用警告。執行於 `d3853819399a3f1229f9feb4805a44a9e9969669`，之後未改 Python |
| `git diff --check 2f599ef3..HEAD`，逐筆 `git show --format= --check` | 退出 0 |

以下 probe 於 `0f1ace03` 用正式合成命令及記憶體查核產出 11 筆結果。直接呼叫 TypeScript adapter 核對請求、指紋與回傳，11／11，退出 0。以函式替身連接 HTTP 傳輸及表單回呼。正式表單的各命令內容檢查另由 DOM 專項覆蓋。Node 有實驗性 TypeScript 警告。

```bash
set -o pipefail
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src:tests/modules/compliance LONGHAO_DECISION_SQLITE_PATH=:memory: "$ORCH_STATUS_ROOT/.venv/bin/python" -c '
import json, contextlib
import test_ux5_command_receipts as tests
with contextlib.contextmanager(tests.platform.__wrapped__)() as env:
    service = tests._lookup_service(env[1])
    for actor, op, obj, v, key, payload, _ in tests.committed_commands.__wrapped__(env):
        proof = tests._lookup_record(service, (actor, op, obj, v, key, payload, None))
        assert proof["kind"] == "accepted"
        print(json.dumps([payload,proof]))
' | node --experimental-transform-types --input-type=module -e '
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {ComplianceApi} from "./apps/admin/src/features/compliance/api.ts";
const rows = readFileSync(0,"utf8").trim().split("\n").map(line=>JSON.parse(line));
for (const [payload,proof] of rows) {
 const c=proof.command;
 const policy=c.aggregate_type==="compliance_policy", create=c.operation==="create_compliance_material";
 const adapter=new ComplianceApi(async (url,init)=>{
   if (!init.method) return Response.json({}, {headers:{"X-Tenant-Id":c.tenant_id,"X-Actor-Id":c.actor_id}});
   assert.equal(url,"/api/v1/compliance/command-receipts:lookup");
   assert.deepEqual(JSON.parse(init.body),{operation:c.operation,aggregate_id:c.aggregate_id,expected_version:c.expected_version,idempotency_key:c.idempotency_key,payload});
   return Response.json(proof);
 });
 await adapter.get(policy?"/policies":"/materials");
 const result=await adapter.lookupReceipt({principal:adapter.principal,operation:c.operation,body:JSON.stringify(payload),key:c.idempotency_key,version:create?undefined:c.expected_version+Number(policy),materialId:create||policy?undefined:c.aggregate_id},(view,actor)=>actor===c.actor_id&&view.version===proof.result.version,new AbortController().signal);
 assert.equal(result.kind,"accepted");
 console.log(c.operation,payload.decision??"",result.version);
}
assert.equal(rows.length,11);
'
```

## 待 Supervisor 擴範圍的兩檔提案

[command-recovery](ux5-command-recovery.test.mjs) 第 106、224、258、289、309、352 行起共 8 例，及 [withdrawal-impact](ux5-withdrawal-impact.test.mjs) 第 193 行起 1 例。舊替身沒有收據、身分投影或提案路由，仍等查詢按鈕發 GET、還原遭拒絕的舊鍵，或以相符紀錄解鎖。CI 的 `tests/modules/*/ux5-*.test.mjs` 會收進這些檔案。以下改用「重新載入」核對普通 GET 永遠不能證明原鍵，也將撤回測試的遲到讀取改成實際發 GET。原 412 及直接成功案例保留。收據查原由新專項掛載八個表單時序。

此差異未套用至工作樹。以兩份變更後的源碼分別從 `tests/modules/compliance` 經 stdin 執行 `node --input-type=module`，15 過及 8 過，皆退出 0。根目錄以 `git apply --check --unidiff-zero -` 唯讀檢查此段，退出 0。僅為修正提案驗證，不計入上述 68 例結果。

<details>
<summary>兩個舊套件的待套用差異</summary>

```diff
--- a/tests/modules/compliance/ux5-command-recovery.test.mjs
+++ b/tests/modules/compliance/ux5-command-recovery.test.mjs
@@ -136 +136 @@
-      await click(next === original ? "重新載入" : "查詢原筆");
+      await click("重新載入");
@@ -150 +150 @@
-    await click("查詢原筆");
+    await click("重新載入");
@@ -154,3 +154,4 @@
-    await click("查詢原筆");
-    await until(() => text().includes("已查到相符"));
-    assert.equal(find('[data-state="unknown"]'), null);
+    await click("重新載入");
+    await until(() => text().includes("asset-1"));
+    assert.ok(unknown());
+    assert.doesNotMatch(text(), /原命令已確認|已查到相符/);
@@ -233 +234 @@
-    await click("查詢原筆");
+    await click("重新載入");
@@ -239,2 +240,3 @@
-    await until(() => button("查詢原筆"));
-    assert.ok(text().includes(key));
+    if (!policy) await click(/^合成素材/);
+    await until(() => button(label));
+    assert.ok(!text().includes(key));
@@ -243 +245 @@
-    await click("查詢原筆");
+    await click("重新載入");
@@ -258 +260 @@
-test("use receipt must match the effective revision, original amounts, placement and evidence digest", async t => {
+test("even an exact use on a later GET cannot prove the original key", async t => {
@@ -262 +264 @@
-  const { model, submit, button, posts, uploads, click, text, find } = await mount(t, {
+  const { model, submit, button, posts, uploads, click, text, find, reads } = await mount(t, {
@@ -277,2 +279,3 @@
-    await click("查詢原筆");
-    await until(() => text().includes("use-1"));
+    const before = reads.length;
+    await click("重新載入");
+    await until(() => reads.length > before && text().includes("use-1"));
@@ -284 +287 @@
-  await until(() => text().includes("已查到相符"));
+  assert.ok(text().includes(posts[0].key) && button(label).matches(":disabled"));
@@ -289 +292 @@
-test("withdrawal recognized by appended evidence even after its form disappears", async t => {
+test("an appended withdrawal cannot resolve the original key when its form disappears", async t => {
@@ -299 +302 @@
-  await click("查詢原筆");
+  await click("重新載入");
@@ -304,2 +307,3 @@
-  await click("查詢原筆");
-  await until(() => text().includes("已查到相符"));
+  await click("重新載入");
+  await until(() => text().includes("asset-1"));
+  assert.ok(text().includes(posts[0].key));
@@ -309 +313 @@
-test("policy proposal requires the same service, document, actor and all three evidence references", async t => {
+test("even the same policy, actor and all three attachments cannot confirm the proposal key", async t => {
@@ -312 +316 @@
-  const { model, submit, click, posts, uploads, text, button } = await mount(t, {
+  const { model, submit, click, posts, uploads, text, button, reads } = await mount(t, {
@@ -326,3 +330,4 @@
-    await click("查詢原筆");
-    await until(() => text().includes("制度影響"));
-    if (Object.keys(update).length) assert.ok(button("查詢原筆"));
+    const before = reads.length;
+    await click("重新載入");
+    await until(() => reads.length > before && text().includes("制度影響"));
+    assert.ok(button("查詢原筆") && text().includes(posts[0].key));
@@ -330 +335 @@
-  await until(() => text().includes("已查到相符"));
+  assert.equal(uploads.length, 3);
@@ -352 +357 @@
-test("draft creation without returned ID checks only the selected authorized original, then rechecks revisions", async t => {
+test("selecting a similar draft cannot resolve CREATE or a later unknown SUBMIT", async t => {
@@ -369 +374 @@
-  await until(() => text().includes("請先從素材清單選擇"));
+  await until(() => button("查詢原筆") && text().includes(posts[0].key));
@@ -374 +379 @@
-  await until(() => !text().includes("請先從素材清單選擇") && button("查詢原筆"));
+  await until(() => button("查詢原筆") && text().includes("asset-9"));
@@ -377,2 +382,2 @@
-  await click("查詢原筆");
-  await until(() => text().includes("已查到相符") && text().includes("asset-1"));
+  await click("重新載入");
+  await until(() => text().includes("asset-1") && text().includes(posts[0].key));
@@ -379,0 +385,3 @@
+  const revised = { ...first, revision: 2, revision_sha256: "d".repeat(64), content: "新版", content_evidence: evidence(2) };
+  model[path] = { ...draft, version: 2, versions: [{ ...first, state: "superseded" }, revised] };
+  model.post = () => Response.json(model[path]);
@@ -381 +389 @@
-  await until(() => button("查詢原筆"));
+  await until(() => button("送審 v2"));
@@ -386,4 +394 @@
-  const revised = { ...first, revision: 2, revision_sha256: "d".repeat(64), content: "新版", content_evidence: evidence(2) };
-  model[path] = { ...draft, version: 2, versions: [{ ...first, state: "superseded" }, revised] };
-  await click("查詢原筆");
-  await until(() => button("送審 v2") && !button("查詢原筆"));
+  model.post = () => { throw new TypeError("lost response"); };
@@ -391 +396 @@
-  await until(() => button("查詢原筆"));
+  await until(() => posts.length === 3 && text().includes(posts[2].key));
@@ -397,2 +402,2 @@
-  await click("查詢原筆");
-  await until(() => !button("送審 v2") && button("查詢原筆"));
+  await click("重新載入");
+  await until(() => text().includes("待法遵覆核") && text().includes(posts[2].key));
@@ -401,2 +406,3 @@
-  await click("查詢原筆");
-  await until(() => !button("查詢原筆") && text().includes(sent.submitted_at));
+  await click("重新載入");
+  await until(() => text().includes(sent.submitted_at));
+  assert.ok(text().includes(posts[0].key) && text().includes(posts[2].key));
--- a/tests/modules/compliance/ux5-withdrawal-impact.test.mjs
+++ b/tests/modules/compliance/ux5-withdrawal-impact.test.mjs
@@ -193 +193 @@
-test("unknown withdrawal stays locked until the original decision and internal state agree", async t => {
+test("matching internal withdrawal and decision still cannot resolve the original key", async t => {
@@ -206 +206 @@
-  await click("查詢原筆");
+  await click("重新載入");
@@ -214 +214 @@
-  await click("查詢原筆");
+  await click("重新載入");
@@ -219,3 +219,4 @@
-  await click("查詢原筆");
-  await until(() => text().includes("已查到相符"));
-  assert.equal(find('[data-state="unknown"]'), null);
+  await click("重新載入");
+  await until(() => text().includes("內部核准已撤回"));
+  assert.ok(find('[data-state="unknown"]')?.textContent.includes(key));
+  assert.doesNotMatch(text(), /原命令已確認|已查到相符/);
@@ -298 +299 @@
-test("a late withdrawal lookup cannot publish the prior identity's evidence to a new reader", async t => {
+test("a late withdrawal reload cannot publish the prior identity's evidence to a new reader", async t => {
@@ -307 +308 @@
-  await click("查詢原筆");
+  await click("重新載入");
```

</details>
