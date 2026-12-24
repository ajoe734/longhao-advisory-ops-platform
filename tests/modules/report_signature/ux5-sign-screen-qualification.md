# UX5-RESEARCH-DEV-16 簽署畫面改用後端核定資格

**本機檢查全過，可交審。** 尚待 hosted CI，瀏覽器、PostgreSQL 與真實簽署供應商未驗，見[未驗項](#未驗項)。

首輪實作，無前輪退修。基準 `eb30f0aa`，已合併 `dev` 至 `d3cc6302`。接回 [DEV-4 診斷](../../diagnostics/ux5-sign-screen-preview.md)的 W03、W04 兩個缺陷，依 [PEOPLE-DEV-9 契約](../../../database/proposals/ux-v5/people/signing-qualification-contract.md)取用資格。

## 改了什麼

- [signingQualification.ts](../../../apps/admin/src/features/report_signature/signingQualification.ts)：查詢 `GET /api/v1/people/work-items?report_version_id=`。只有本人、租戶、報告版本、修訂號、ETag、角色、用途、分類與期限全部相符才算合格。其他回覆、斷線與 10 秒逾時都轉成停用原因。
- [research.tsx](../../../apps/admin/src/screens/research.tsx) 的 `SignScreen`：輸入憑證 ID 不再等於合格，須按「查詢本人簽署資格」。輸入的 ID 與後端核定的不同時停用。送出的憑證取自後端回覆，ETag、兩份摘要與覆核 ID 取自已閱讀的版本。
- 按下確認後先重讀版本並重查資格。版本或內容有任何差異就停止，須重載、重查並重新勾選。換人、換版本、登出或到期都清除資格與勾選。
- 報告沒有必要覆核時不能查詢資格，並顯示「缺任一必要覆核，暫不能簽署」。
- 簽署回覆遺失時鎖定畫面，只能查詢原筆，沿用既有 `recoverSignatureRequest`。
- [SignatureConfirmation.tsx](../../../apps/admin/src/features/report_signature/SignatureConfirmation.tsx)：顯示停用原因、資格期限與範圍。未新增樣式或顏色。

後端另有 `POST /report-versions/{id}/signing-preview`，由畫面傳入憑證 ID 再驗證。驗收要求使用後端回覆的憑證，因此採用由後端提供憑證的 PEOPLE 查詢。

## 驗收對照

「舊版」是 `eb30f0aa` 的畫面加上目前的測試檔。舊版在本卡 71 例全敗，首例顯示輸入 `id(2)` 後出現「資格有效」。修正版 71 例全過。

| 驗收項 | 測試 | 結果 |
| --- | --- | --- |
| 未核定的憑證 ID 不顯示有效，停用並顯示原因 | `typing an ID…`、`an unapproved ID…`、S07.1 App 診斷 | 過 |
| 後端對本人與該版本回覆合格才可簽，並用後端憑證 | `the approved credential…`、15 例 `a positive answer for…`、`server reason…` | 過 |
| 403、404、503、逾期時清除合格狀態，可重查 | `repeat lookup clears…`、`lookup at confirmation stops…`、`…deadline withdraws…`、`…times out…` | 過 |
| 送出內容固定為已閱讀版本，變更後須重讀確認 | 7 例 `a change to…`、`412 at dispatch…`、`a change only visible…` | 過 |
| 診斷 15 例全過且不改斷言 | `ux5-sign-screen-preview.test.mjs`，舊版 9 過 6 敗，修正版 15 過 | 過 |
| 既有 report_signature、admin 前端測試及 build | 見[檢查結果](#檢查結果) | 過，瀏覽器 1 例略過 |

替身範圍：身分、HTTP 與時鐘為合成，畫面、API client、確認元件與原筆恢復都是正式程式。合格回覆的欄位已與 [PeopleService._signing_qualification](../../../apps/api/src/modules/people/service.py) 逐欄核對。

## 既有測試的兩處調整

兩個檔案與舊版畫面證據檔已由 Supervisor 加入本卡 write_scopes。斷言都沒有改。

**[診斷](../../diagnostics/ux5-sign-screen-preview.test.mjs)。** 原替身只接受報告 GET 與簽署 POST，沒有核定資格的來源。第 7 例又要求輸入 `id(3)` 後可以送出，畫面若不查後端就放行，會違反前兩項驗收。[DEV-4 紀錄](../../diagnostics/ux5-sign-screen-preview.md)已預期此情形並指示補合成邊界。因此補上資格回覆，並讓 `enter` 在輸入後按一次查詢。

- 正式查詢不帶憑證 ID，所以替身不看輸入值，固定回覆後端核定的 `id(3)`。
- 補替身後，舊版畫面仍是同樣的 6 例失敗，替身沒有掩蓋原缺陷。
- 從畫面拿掉憑證比對後，診斷 W03 與本卡 `an unapproved ID…` 都會失敗。

**[DEV-10 宿主測試](ux5-sign-screen-host.test.mjs)。** 它把 `sign-screen-host.patch` 套到現行 `research.tsx`，畫面改寫後補丁套不上。依 [DEV-10 紀錄](ux5-sign-screen-host.md)固定舊版來源。`ux5-uat` 是淺層 checkout，不能用 `git show` 取舊版，因此存成 [sign-screen-host.before.tsx](../../../project/ux-v5-evidence/UX5-RESEARCH/sign-screen-host.before.tsx)，內容等於 `2730a11cf12bb520bf14ed604cb1e2854e2649f2` 的 `research.tsx`，SHA-256 `ba36660a176a74fa5032b842e2980b0c123c5963427f1b849c713879e3b9c673`。

此後宿主測試驗的是補丁與舊畫面，不再涵蓋現行畫面。它原有的切換版本、離開畫面、遲到回覆與原筆保存等保護，已改在本卡測試對現行 `SignScreen` 補測 10 例。

## 檢查結果

產品碼與測試版本 `2612a8fd9d34d3b260ed3256396d1b5f570329c0`，其後只更新本檔。Node 22.23.5、專案 `.venv`。Node 測試以 `node --test` 執行，且 `python3` 須指向該 `.venv`。pytest 須設 `PYTHONPATH=.:apps/api/src`。

| 檢查 | 退出碼 | 結果 |
| --- | ---: | --- |
| `ux5-sign-screen-qualification.test.mjs` | 0 | 71 過 |
| 同檔，舊版畫面 `eb30f0aa` | 1 | 71 敗 |
| `ux5-sign-screen-preview.test.mjs` | 0 | 15 過 |
| 診斷原檔與補替身後，各跑舊版畫面 | 1 | 皆 9 過 6 敗 |
| `ux5-sign-screen-host.test.mjs` | 0 | 31 過 |
| report_signature 其餘 6 個 Node 檔 | 0 | 124 過 |
| admin 前端與載入 App 或畫面的模組測試（不含 `analytics/ux5-cost-*`） | 0 | 1228 過、1 略過（需 hosted Chrome） |
| `python3 tests/e2e/ux5_uat/test_research.py`，S07.1 正式 App 離線診斷 | 0 | PASS，未核實 UUID 不顯示有效 |
| `pytest tests/e2e/ux5_uat/test_research.py qa/test_ui_registry.py` | 0 | 105 過 |
| `pytest tests/modules/report_signature` | 0 | 127 過 |
| `pytest tests/modules/people/test_ux5_signing_qualification.py` | 0 | 12 過 |
| `pytest tests/modules/shell` | 0 | 65 過 |
| `pytest qa/test_ux_v4_recovery.py -k signature` | 0 | 8 過、8 未選取 |
| admin `build`（含 `tsc -b`） | 0 | 過 |
| 公開儲存庫檢查、`git diff --check` | 0 | 過 |

## 未驗項

- CI 同款 Node 全量測試在本機 25 分鐘逾時，沒有完整結果，待 hosted CI。
- `analytics/ux5-cost-conservation.test.mjs` 在本機因 Node 記憶體不足中止，`eb30f0aa` 也一樣，與本卡無關。
- 未執行瀏覽器、PostgreSQL、真實身分與簽署供應商。資格查詢在正式環境未配置時回 503，畫面會停用簽署。
- `report_version_id` 查詢參數與 `signing_qualification` 尚未寫入 `api/openapi.yaml`，由 API steward 依 PEOPLE 契約處理。
- [UX5-UAT 說明](../../e2e/ux5_uat/README.md)的 S07.1 仍寫離線診斷為 FAIL。該檔不在本卡範圍，由 UX5-UAT 更新。
