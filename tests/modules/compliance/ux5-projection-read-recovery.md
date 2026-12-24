# UX5-COMPLIANCE-DEV-10 法遵投影讀取與恢復

本卡接回 UX5-COMPLIANCE 的 W01–W04，涵蓋 S18.1–S18.3 的素材明細、使用證據與制度工作頁。未修改母卡、既有候選或外部系統。

## 可重跑版本

- 原始 dev `0f046e42cfcf984c9f27c15c65347b083e8b8933` 包含 DEV-9 `712b7d251ca6dbff7ea5884c060b5f4c53dd0946`。修前測試錨點 `57416e20cdeafbf177777d6b260c0dbd896c771d` 僅新增最小案例。
- 同步 dev `41c725d3706d841fdb08538a49b6f7a9c8e71ad6` 後，實測程式與測試版本為 `33c0c8c5c1a49202ba437a45f251dea0d0cdab93`。後續僅新增本證據檔。最終完整 SHA 見同卡 handoff 與 PR head。
- Node v22.23.5。於各版本根目錄執行 `npm --prefix apps/admin run build`，兩次 exit 0。Vite 提醒主 bundle 超過 500 kB。以 jsdom 掛載 dist 的 App、身分選擇、路由及原生表單，只模擬 HTTP。未啟動服務。
- 修前執行 `node --test tests/modules/compliance/ux5-projection-read-recovery.test.mjs`，exit 1，0 通過、1 失敗、0 略過。修後可用同命令加上位於檔名前的 `--test-name-pattern="null policy line"` 單跑。新檔完整窄測 26 通過、0 失敗、0 略過，exit 0。
- 同步後執行 `node --test tests/modules/compliance/*.test.mjs`，exit 0，213 通過（既有 187、新增 26）、0 失敗、0 取消、0 略過、0 todo。含原鍵收據驗證、登入身分、撤回、草稿導覽、制度適用與命令恢復。

## 逐項核對

| 觸發情境 | 正式呼叫位置與修正 | 實測結果 |
| --- | --- | --- |
| 有效制度頂層、lines 含 null | apps/admin/src/features/compliance/forms.tsx 的 validRecord 在 useCommands.load 呼叫 observeVersion 前檢查列。Policies.tsx 的 Policies 會按 service_scope 篩選 | 修前 dist/index 對應 index-B246Ym2O.js 在 Array.filter 拋出 TypeError，Cannot read properties of null (reading 'service_scope')。修後同案顯示「無法取得原筆，請重新查詢。」按重新載入顯示修訂內容 |
| 制度與閘門 | validPolicyLine 檢查 DocumentLine、Asset、DecisionRecord 所讀結構，validRecord 檢查 service_gates.items 與布林值 | 異常列、證據、決定、物件文字及閘門可恢復。保留既有文件版本集合為 null 時 DocumentLine 的局部警示。合法空版本顯示待提出版本 |
| 素材、使用及來源統計 | Materials.tsx 的 MaterialDetail、UseEvidence 需非空版本、決定與使用證據、制度引用及統計列。validRecord 與 validUse 逐列檢查 | 假陣列、null 歷史列及巢狀異常均阻止顯示表單。異常版本 99 不阻擋有效版本 2。未知字串狀態與空引用可顯示使用位置 |
| 重查及拒絕 | useCommands 的原有錯誤與 restrict 分支 | 讀取恢復案例各有兩次目標 GET，所有 POST 含上傳均為零。401／403 轉無權畫面，無表單 |
| 覆核回應與衝突 | ActionForm.run、收據 lookupReceipt 的回呼與目前投影 GET 共用 validRecord。保留原 owner、版本、verifyResult 和權限核對 | 制度及素材各有完整 200 成功對照。僅破壞閘門或使用列時維持未知，異常及有效重查均顯示原鍵，未宣稱保存。412 遇異常重讀後手動查詢可比較 2 與 4。各案例只有一次附件與一次命令 |

測試位於同目錄 `ux5-projection-read-recovery.test.mjs`。沿用 api.ts 的 Material、PolicyBoard 與 ComplianceApi.get 身分來源，未新增狀態白名單或業務核定規則。未變更 API、資料庫、migration、版面或正式設定。無 PG、瀏覽器或外部供應商驗收。Antigravity 獨審、同 SHA CI、合併與接回由 candidate lifecycle 追蹤。母卡仍依賴 UX5-FOUNDATION、授權環境三寬驗收、operational_acceptance_sha、ux_v5_acceptance_report 與公司核定。
