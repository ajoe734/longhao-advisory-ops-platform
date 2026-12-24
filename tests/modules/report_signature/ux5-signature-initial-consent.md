# UX5-RESEARCH-DEV-7 · S07.1 首次簽署確認

母卡 UX5-RESEARCH，M07 #7。基準 `origin/dev` 為 `e7600e849ad9faebd792a4727ea44833315c8f75`，包含 DEV-6 合併 `42aa7dbc281aa33ba9c131a3e40472acf51ef5bc`。開工查詢 in_progress 僅本卡。分支 `codex2/ux5-research-dev-7`。程式與測試版本 `c923599e831648123a1ec0037ee39da41cd02ca2`，後續只加入本證據。最終 head 由本卡 handoff 的 CANDIDATE_SHA 與 PR head 共同識別，Antigravity 獨審及 hosted CI 須對應同一提交。

## 重現與修復

Node 22.23.5，Vite 載入正式 M07 匯出的 SignatureConfirmation，React DOM 與 JSDOM，合成資料及 fake callback。基準程式加上 `47a36d0055ba6cb16131978de8028cb83cc4c736` 的單案測試，執行 `node --test tests/modules/report_signature/ux5-signature-initial-consent.test.mjs`，退出 1，1 失敗。ready_to_sign、qualified 且含 request_analyst_signature 時首次點擊得到 checked undefined、disabled false、calls 1。修復後同命令 1 通過，退出 0。擴充後同檔 22 通過。

| 情境 | 程式與測試依據 | 修正後結果 |
| --- | --- | --- |
| 首次及重閱 | apps/admin/src/features/report_signature/SignatureConfirmation.tsx 的 showReview、reviewAction、confirmSign，ux5-signature-initial-consent.test.mjs | 共用原生勾選欄與單一按鈕。未勾選時停用並說明原因，回呼 0 次。勾選本身不送出，另按確認才呼叫 1 次。取消勾選再度停用。 |
| 原物件被更新 | types.ts 的 ViewState、ReportVersion 與 SigningCredential，previewKey 於渲染和點擊時比對 JSON 值 | 租戶、報告、版本 ID、版次、CAS、報告及訊息包摘要、期限、通路與文案、建議、受眾及政策摘要、必要覆核、憑證或姓名任一變更即阻擋。重新渲染後須重勾。新讀取亦清除舊確認。 |
| 資格及版本阻擋 | ux5-signature-conflict.test.mjs、首次測試，isAllowed、mustReload | 缺動作、未知資格、未完成覆核、stale、412、低於衝突版本均不可勾選解鎖。權限恢復、重載成功或切換報告均須確認。 |
| 鍵盤、同步重入與等待 | ux5-signature-confirm-inflight.test.mjs、首次測試，activeRequest、submission | Space 切換，Enter 或 Space 啟動按鈕。JSDOM 補送零細節 click。等待時停用兩控件，重入僅一次。未換預覽時拋錯或拒絕提示查詢原筆，舊請求拒絕不污染新預覽。 |
| 原筆結果未知 | ux5-signature-request-recovery.test.mjs | 原有復原測試一併通過，未調整復原流程。 |

## 本機整體驗證

上述程式與測試版本在工作樹根目錄執行下列命令，均退出 0。Node 61 通過，pytest 56 通過，均無失敗或跳過。型別、建置、差異與公開庫檢查通過。Vite 提醒主 JS 1,072.04 kB 超過 500 kB。

```sh
node --test --test-reporter=spec tests/modules/report_signature/*.test.mjs
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q tests/modules/report_signature --tb=short -rs
npm --prefix apps/admin run typecheck
npm --prefix apps/admin run build
git diff --check e7600e849ad9faebd792a4727ea44833315c8f75 HEAD
python3 scripts/check_public_repository.py
```

## 接回與未驗

合併後接回 UX5-RESEARCH 的 S07.1。沿用原生標籤與既有樣式，未改 props、無參數回呼、API、事件、資料庫或 migration。無新增生產設定。VM 未啟動瀏覽器、服務或 PG，無實機截圖。未連外部供應商，未簽署或發布。

未修改 apps/admin/src/screens/research.tsx。SignScreen 仍依輸入非空推定 qualified，須補權威資格查詢。sign 仍重新 getReportVersion 並用新讀取的 ETag、摘要及 required_review_ids 呼叫 requestSignature，可能送出未檢視的版本。元件只能核對傳入的身分與預覽，無法保證伺服器授權或送出版本一致。PREP 仍待完整產品修復及母卡外部驗收。
