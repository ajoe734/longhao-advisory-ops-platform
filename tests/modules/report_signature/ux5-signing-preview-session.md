# UX5-RESEARCH-DEV-9 簽前會話

接回 UX5-RESEARCH W03/W04、BUS-20-03、S07.1。Codex2 在指定隔離樹 codex2/ux5-research-dev-9 接手，start 後 show 為 in_progress。git fetch origin 後 git merge --ff-only origin/dev 至基準 `99e319ce1f463cae770209a0259631201502eb54`。git merge-base --is-ancestor f057fb8a8a52718c4e8947019f12f8a698b13c82 HEAD 退出 0。程式與測試 head `d09cc93befe29282495e60e6994761924bb11e3c`。後續只補此證據，最終完整 head 見本卡 handoff CANDIDATE_SHA 與 PR head。由 Codex 獨審，同 SHA hosted CI、合併待確認。

## 依據與結果

基準搜尋 apps/admin/src 的 previewSigning 僅見 report_signature/api.ts 介面與 FetchM07Api，沒有既存會話控制器。新增 apps/admin/src/features/report_signature/signingPreviewSession.ts。原宿主的實際反例見 [既有診斷](../../diagnostics/ux5-sign-screen-preview.md) 測試版 83dd5226e6b96a9f028ccbc6360a87b304e17da1。本輪未重跑該診斷。下表新結果限於同目錄 ux5-signing-preview-session.test.mjs，以 Vite 記憶體建置正式控制器和 FetchM07Api，JSDOM 提供分頁儲存，只有合成身分與 fake fetcher，無真實簽署、發布。

| 觸發與舊行為 | 正式路徑及新測試 | 實跑結果及邊界 |
| --- | --- | --- |
| W03 非空 ID 被當成合格 | SigningPreviewSession.preview → DEV-8 FetchM07Api.previewSigning，invalid、unknown、failed refresh | 只接受 valid，核對本人、憑證、版本和原 ETag。資格無效、未知、離線、412、異人異版無送簽。失敗不保留前次資格。 |
| 切案、舊查詢晚到 | generation、active，late、same case、in-place | 晚到成功或失敗均回 null，不能覆蓋新案。重查同版亦廢止舊回呼。 |
| W04 已閱包或身分改變 | snapshot、SigningReview.submit，invalidate on 系列 | 逐項變更本人、API、憑證、路由、租戶、版次、ETag、摘要、建議、通路文案與關聯、受眾、決策、期限、覆核或授權，只有資格查詢，還原後仍須重查。 |
| W04 宿主重抓代換、連點 | explicit consent、preflight、412，沿用 signatureRequestRecovery.ts 的 requestSignature | 未確認零送簽。連點一筆預覽、一筆原有 target GET、一筆簽署，核對原 If-Match、五欄本文與 key。GET 見新版零送簽。POST 412 原錯誤上拋、無重送、確認失效。 |
| 回覆遺失 | lost receipt，SignatureRequestUnknown、recoverSignatureRequest | 只留一筆既有紀錄，核對原本文、key、ETag 和 correlation。重查資格再送仍被攔截，查原筆在版本未前進時仍待查。完整恢復分支另由既有 request-recovery 套件覆蓋。 |

在倉庫根目錄使用 Node v22.23.5。程式與測試 head 上結果如下，退出碼均為 0。

- `node --test tests/modules/report_signature/ux5-signing-preview-session.test.mjs` 37 過、0 敗、0 略過。
- `node --test tests/modules/report_signature/ux5-*.test.mjs` 共 117 過、0 敗、0 略過，含前述 37。
- `apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.app.json --tsBuildInfoFile /tmp/ux5-dev9.tsbuildinfo` 通過。
- `git diff --check origin/dev...HEAD` 通過。

## 正式宿主接回要求

在 apps/admin/src/screens/research.tsx 的 SignScreen 一次更新讀取、signer 與 sign 呼叫端。移除 credentialId 非空即 qualified 及 sign 重抓最新版代換兩項行為，不保留雙路徑。

1. 保存 getReportVersion 的完整 Versioned 和原 ETag。每個畫面維持一個 SigningPreviewSession，current 從即時 ref 讀取登入身分綁定的 api、identity.actor_id、signerDisplayName、credentialId、路由 reportVersionId 和畫面已閱 reviewed。非 ready 或登出回 null。切案、改憑證、切身分、重載、內容改變或卸載時立即 invalidate 並清掉舊勾選，即使切回相同值亦然。
2. 查詢前先停用。preview 回 null 不套用舊結果，失敗保持停用。只有目前 review.qualification 為 valid 才映射 qualified。保留 DEV-7 SignatureConfirmation 的已閱勾選與另按確認，按每次新預覽重設元件確認。只在該次 onConfirmSign 呼叫所捕獲的 review.submit(true, idempotencyKey("request_analyst_signature"))。切案後勿將前案收據或錯誤套入新畫面。
3. 412 交 failedState(failure, previous) 顯示衝突，重載比較後重新查詢及確認。未知結果沿用原 api.recoverSignatureRequest 查原筆，不自動重送。伺服器仍負責命令時授權與版本核驗。

未改中央契約、DB、migration 或設定，無資料回滾。正式資格來源及供應商仍待外部驗收。本輪未執行瀏覽器、PG 或外部 E2E，宿主與母卡均未驗收。

## PR #382 首輪退修 · 快照不變但已達報告期限

Codex 獨審的舊候選 `cdd9c5cd3dc26e2079ae283ede0c0283b97413e8`，base `99e319ce1f463cae770209a0259631201502eb54`。修復程式與測試 `7601d577a491687bc00dc82aad03860a6f4d5081`，後續只補本文件。最終候選完整 SHA 及同版重跑結果見本卡 handoff。下列測試沿用上表正式路徑與模擬邊界，Node v22.23.5 僅模擬 Date，固定起點為已閱 valid_until 前 1000 ms。

| 觸發情境 | 原始碼依據與修正 | 舊候選重現 → 修正後 |
| --- | --- | --- |
| ETag 與內容不變，資格回應抵達時恰好到期 | M07 service.py 驗簽隔離 signed_at >= version.valid_until。SigningPreviewSession.preview 從已閱副本取得期限，active 在回應時再核對 | 舊版回傳可送簽的 review，探針送出 1 次。新版回 null，僅 1 次 preview，無 GET 或送簽 |
| 收到 valid 後等待 1000 或 1001 ms，直接確認 | active 於 submit 交付 requestSignature 前核對時間並廢止該次確認 | 舊版各送 1 次。新版皆拒絕、資格 unknown，無 GET、送簽或儲存 |
| 到期只讀資格、到期前 1 ms 確認 | qualification getter 同用 active | 到期時 valid → unknown。到期前兩版都正常送出 1 次，核對原 ETag、本文與 key |
| 起查時已到期或日期無法解析 | preview 先檢查時間與有限數值 | 新增兩案均回 null，零網路請求 |

倉庫根目錄執行。舊版在修改控制器前加入同檔五個 unchanged valid_until 案例。上述探針額外對晚到的非空 review 呼叫 submit(true, key()) 並檢視 server.calls。

- `node --test --test-reporter=spec --test-name-pattern='unchanged valid_until' tests/modules/report_signature/ux5-signing-preview-session.test.mjs` 舊版退出 1，1 過、4 敗。修復後退出 0，5 過。
- `node --test --test-reporter=spec tests/modules/report_signature/ux5-signing-preview-session.test.mjs` 44 過。上表 W03/W04、身分、憑證、內容、原版本送簽、防重與未知結果恢復一併回歸。
- `node --test --test-reporter=spec tests/modules/report_signature/ux5-*.test.mjs` 124 過含上述 44。兩套皆退出 0，0 敗、0 略過。
- `apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.app.json --tsBuildInfoFile /dev/null`、`git diff --check 99e319ce1f463cae770209a0259631201502eb54 HEAD` 均退出 0。

本機時間只供畫面防護，未新增資格 TTL。交給 requestSignature 後仍走既有非同步 GET、防重與恢復，控制器無法撤銷已交付的命令。伺服器授權、驗簽、契約與 migration 未改。SignScreen 尚待母卡依上節替換，屆期應重繪停用並清除勾選。未跑瀏覽器、PG 或真實供應商。新候選獨審、hosted CI、合併及外部驗收仍待確認。
