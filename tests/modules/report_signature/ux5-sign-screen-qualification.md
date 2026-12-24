# UX5-RESEARCH-DEV-16 簽署畫面改用後端核定資格

**尚未達到交審條件。** 產品碼與本卡測試已完成，但有兩個既有測試檔需要同步調整，且都在本卡 write_scopes 之外。原檔未改，[待授權的修改](#待授權的兩處測試調整)附精確差異與副本驗證結果。

首輪實作，無前輪退修。基準 `eb30f0aa`。接回 [DEV-4 診斷](../../diagnostics/ux5-sign-screen-preview.md)的 W03、W04 兩個缺陷，依 [PEOPLE-DEV-9 契約](../../../database/proposals/ux-v5/people/signing-qualification-contract.md)取用資格。

## 改了什麼

- [signingQualification.ts](../../../apps/admin/src/features/report_signature/signingQualification.ts)：查詢 `GET /api/v1/people/work-items?report_version_id=`。只有本人、租戶、報告版本、修訂號、ETag、角色、用途、分類與期限全部相符才算合格。其他回覆、斷線與 10 秒逾時都轉成停用原因。
- [research.tsx](../../../apps/admin/src/screens/research.tsx) 的 `SignScreen`：輸入憑證 ID 不再等於合格，須按「查詢本人簽署資格」。輸入的 ID 與後端核定的不同時停用。送出的憑證取自後端回覆，ETag、兩份摘要與覆核 ID 取自已閱讀的版本。
- 按下確認後先重讀版本並重查資格。版本或內容有任何差異就停止，須重載、重查並重新勾選。換人、換版本、登出或到期都清除資格與勾選。
- 簽署回覆遺失時鎖定畫面，只能查詢原筆，沿用既有 `recoverSignatureRequest`。
- [SignatureConfirmation.tsx](../../../apps/admin/src/features/report_signature/SignatureConfirmation.tsx)：顯示停用原因、資格期限與範圍。未新增樣式或顏色。

後端另有 `POST /report-versions/{id}/signing-preview`，由畫面傳入憑證 ID 再驗證。驗收要求使用後端回覆的憑證，因此採用由後端提供憑證的 PEOPLE 查詢。

## 驗收對照

「舊版」是 `eb30f0aa` 的畫面加上本卡測試檔，61 例全敗。首例顯示輸入 `id(2)` 後出現「資格有效」。修正版 61 例全過。

| 驗收項 | 本卡測試 | 結果 |
| --- | --- | --- |
| 未核定的憑證 ID 不顯示有效，停用並顯示原因 | `typing an ID…`、`an unapproved ID…` | 過 |
| 後端對本人與該版本回覆合格才可簽，並用後端憑證 | `the approved credential…`、15 例 `a positive answer for…`、`server reason…` | 過 |
| 403、404、503、逾期時清除合格狀態，可重查 | `repeat lookup clears…`、`lookup at confirmation stops…`、`…deadline withdraws…`、`…times out…` | 過 |
| 送出內容固定為已閱讀版本，變更後須重讀確認 | 7 例 `a change to…`、`412 at dispatch…`、`a change only visible…` | 過 |
| 診斷 15 例全過且不改斷言 | 原檔 6 過 9 敗，補替身後的副本 15 過 | **未達成，待授權** |
| 既有 report_signature、admin 測試及 build | 見下表。DEV-10 宿主測試失敗 | **未達成，待授權** |

替身範圍：身分、HTTP 與時鐘為合成，畫面、API client、確認元件與原筆恢復都是正式程式。合格回覆的欄位已與 [PeopleService._signing_qualification](../../../apps/api/src/modules/people/service.py) 逐欄核對。

## 待授權的兩處測試調整

### 1. 診斷的 HTTP 替身

`tests/diagnostics/ux5-sign-screen-preview.test.mjs` 的替身只接受報告 GET 與簽署 POST，其他請求一律判為錯誤，也沒有任何核定資格的來源。第 7 例又要求輸入 `id(3)` 後可以送出。畫面若不查後端就放行，會違反前兩項驗收，所以原檔無法只靠產品碼全過。

[DEV-4 紀錄](../../diagnostics/ux5-sign-screen-preview.md)已預期此情形，指示補合成邊界。以下差異只補資格回覆與一次查詢點擊，斷言未動：

```diff
@@ -120,6 +120,15 @@ async function mount(t, { first = original, roles = identity.roles, afterClick =
         reads.push(read);
         return Response.json(current, { headers: { ETag: read.etag } });
       }
+      if (method === "GET" && url === "/api/v1/people/work-items?report_version_id=" + original.id) {
+        // The backend approves only controlCredential, for this person and this version.
+        return Response.json({ items: [], policy: {}, signing_qualification: {
+          qualified: true, blocking_reason: null, tenant_id: current.tenant_id, actor_id: actor.actor_id,
+          report_version_id: current.id, report_revision: current.version, credential_id: controlCredential,
+          valid_until: original.valid_until, service_scope: { role: "analyst_signer", purpose: "analyst_report",
+            classification: "research_confidential", resource_id: current.id },
+        } });
+      }
       assert.equal(method, "POST");
       assert.equal(url, resource + "/signature");
       const body = JSON.parse(init.body);
@@ -153,6 +162,8 @@ async function enter(value) {
     input.dispatchEvent(new window.Event("input", { bubbles: true }));
   });
   assert.equal(input.value, value);
+  const lookup = [...document.querySelectorAll("button")].find(b => /^(重新)?查詢(本人)?簽署資格$/.test(b.textContent));
+  if (value && lookup) await act(() => lookup.click());
 }

 function inspect(trace) {
```

### 2. DEV-10 宿主測試

`tests/modules/report_signature/ux5-sign-screen-host.test.mjs` 每次都把舊的 `sign-screen-host.patch` 套到現行 `research.tsx`。畫面改寫後 `git apply --check` 失敗。CI 的 `ux5-uat` 會執行這個檔案，不處理就會是紅燈。

[DEV-10 紀錄](ux5-sign-screen-host.md)要求接回時固定舊版來源。`ux5-uat` 是淺層 checkout，不能用 `git show` 取舊版，因此把舊畫面存成證據檔：

```sh
git show 2730a11cf12bb520bf14ed604cb1e2854e2649f2:apps/admin/src/screens/research.tsx \
  > project/ux-v5-evidence/UX5-RESEARCH/sign-screen-host.before.tsx
# SHA-256 ba36660a176a74fa5032b842e2980b0c123c5963427f1b849c713879e3b9c673
```

```diff
@@ -22,6 +22,9 @@
 after(() => rm(tree, { recursive: true, force: true }));
 const root = join(tree, "apps/admin");
 await cp(fileURLToPath(new URL("src", admin)), join(root, "src"), { recursive: true });
+// The live screen no longer matches this patch. Keep the pair on the source it was written for.
+await cp(fileURLToPath(new URL("../../../project/ux-v5-evidence/UX5-RESEARCH/sign-screen-host.before.tsx", import.meta.url)),
+  join(root, "src/screens/research.tsx"));
 await symlink(fileURLToPath(new URL("node_modules", admin)), join(root, "node_modules"), "dir");
 const patch = fileURLToPath(new URL("../../../project/ux-v5-evidence/UX5-RESEARCH/sign-screen-host.patch", import.meta.url));

```

需要加入 write_scopes 的路徑：

- `tests/diagnostics/ux5-sign-screen-preview.test.mjs`
- `tests/modules/report_signature/ux5-sign-screen-host.test.mjs`
- `project/ux-v5-evidence/UX5-RESEARCH/sign-screen-host.before.tsx`

## 檢查結果

產品碼與測試版本 `3626391817b638524c3b896e56243f00f69cd218`，其後只新增本檔。Node 22、專案 `.venv`。Node 測試以 `node --test` 執行，且 `python3` 須指向該 `.venv`。

| 檢查 | 退出碼 | 結果 |
| --- | ---: | --- |
| `ux5-sign-screen-qualification.test.mjs` | 0 | 61 過 |
| 同檔，舊版畫面 `eb30f0aa` | 1 | 61 敗 |
| 診斷原檔，舊版畫面 | 1 | 9 過 6 敗 |
| 診斷原檔，修正版畫面 | 1 | 6 過 9 敗 |
| 診斷副本，套用上列差異 | 0 | 15 過 |
| DEV-10 宿主原檔，修正版畫面 | 1 | 補丁套不上，31 例未執行 |
| DEV-10 宿主副本，套用上列差異 | 0 | 31 過 |
| report_signature 其餘 6 個 Node 檔 | 0 | 124 過 |
| admin 前端與會載入研究畫面、App 的模組測試（不含 `analytics/ux5-cost-*`） | 0 | 335 過、1 略過（需 hosted Chrome） |
| `pytest tests/modules/report_signature` | 0 | 127 過 |
| `pytest tests/modules/people/test_ux5_signing_qualification.py` | 0 | 12 過 |
| `pytest qa/test_ux_v4_recovery.py -k signature` | 0 | 8 過、8 未選取 |
| admin `typecheck`、`build` | 0 | 過 |
| 公開儲存庫檢查、`git diff --check` | 0 | 過 |

## 未驗項

- CI 同款 Node 全量測試在本機 25 分鐘逾時，沒有完整結果，待 hosted CI。
- `analytics/ux5-cost-conservation.test.mjs` 在本機因 Node 記憶體不足中止，`eb30f0aa` 也一樣，與本卡無關。
- 未執行瀏覽器、PostgreSQL、真實身分與簽署供應商。資格查詢在正式環境未配置時回 503，畫面會停用簽署。
- `report_version_id` 查詢參數與 `signing_qualification` 尚未寫入 `api/openapi.yaml`，由 API steward 依 PEOPLE 契約處理。
