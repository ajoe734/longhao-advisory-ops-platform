# UX5-BONUS-DEV-4 發放批次查詢與核定診斷

接回 UX5-BONUS 的 UC-15／S15.4。基線 origin/dev 為 `99e319ce1f463cae770209a0259631201502eb54`。
測試提交 `1892227ec8d0fdeb150f66925b96f123358499c9`，後續只新增本紀錄。候選完整 SHA 以同分支 PR head 與 handoff 為準。
既有 #192 測政策比較，#365 測試算快照，#377 測退款追調。派工時未找到重複的在途批次診斷。

## 重跑

使用 apps/admin 已安裝的相依套件，Node v22.23.5，從庫根目錄執行。

```sh
node --test --test-name-pattern='control:' tests/diagnostics/ux5-payout-batch-binding.test.mjs
node --test tests/diagnostics/ux5-payout-batch-binding.test.mjs
```

控制組退出 0，3 通過。全套退出 1，10 例中 3 通過、7 失敗、0 跳過、0 取消、0 todo。下表按 TAP 順序記錄。保留失敗斷言，沒有產品修正版可對照。

Vite 以 write:false 打包正式 [PayoutPanel](../../apps/admin/src/features/commissions/PayoutPanel.tsx)，jsdom 掛載 React，操作原生欄位及按鈕。正式呼叫端為同目錄 CommissionWorkbench.tsx 的 PayoutPanel。僅替換 api.ts 的 M12Api 讀取與核定方法，依 types.ts 的 PayoutBatch 與 Versioned 回傳合成資料。每次呼叫各有獨立 Promise，核定在入口即記錄參數，TAP 輸出畫面、次數、不同鍵數和命令內容。未決命令於觀察後卸載元件，只有單次成功控制組回傳 approved。

A、B 的 UUID 尾碼分別為 01、02，版本 3、8。核定表單本身沒有 ID 或版本，開表時核對查詢欄與結果欄皆為 A。送出前再看結果及表單值。以下理由均為 `CHECK_A`，ETag 含雙引號。

| 案例 | 預期 | 實測 |
| --- | --- | --- |
| 1 先回 B 再回 A | 保留 B | 失敗。B 曾正確顯示，之後查詢欄與結果都退回 A |
| 2 先回 A 再回 B | B 回來前維持 B 載入中 | 失敗。中途顯示 A，最終正確回到 B，僅檢查終態會漏報 |
| 3 B 成功後 A 拒絕 Promise | B 無警示 | 失敗。查詢欄仍是 B，結果消失，顯示 ui_unexpected_error |
| 4 初查 A 無允許動作 | 不顯示核定入口 | 通過。無表單，0 筆 |
| 5 開 A 後取消 | 關表並保留 A | 通過。0 筆 |
| 6 單次核准 | A / "3" / approve 一筆 | 通過。回應版本 4，關表並顯示已核准，仍共 1 筆 |
| 7 開 A 選拒絕後查 B | 已開的決定只對 A / "3" / reject 一筆 | 失敗。畫面變 B，保留原拒絕及理由，送 B / "8" / reject 一筆 |
| 8 開 A 後查無核定權限的 B | 0 筆 | 失敗。開始核定按鈕已消失，舊表單仍送 B / "8" / approve 一筆 |
| 9 同一 act 同步點兩次 | A / "3" / approve 一筆 | 失敗。兩次 click 間無 await，送出相同內容 2 筆，2 個鍵 |
| 10 首筆未回應，畫面處理中再點 | 維持首筆 | 失敗。分開 act 確認處理中及首筆後重入，A / "3" / approve 共 2 筆，2 個鍵 |

## 正式修復接回點

- 1–3 對應 PayoutPanel.refresh。成功時直接寫 batchId 與 batchState，失敗時直接寫 failedState。兩條回應路徑均須核對最新查詢，回歸要保留中間畫面檢查。
- 4–8 對應 PayoutResult.canApprove、onStartDecision、decisionForm 與 submitDecision。表單只存決定與理由，命令使用送出時的 currentBatch。核定應明示並綁定開表原件及版本，切換時防止沿用，送出再核對權限。第 7 例固定檢查保留表單時的原件契約，若正式設計改為切換即撤銷，須另驗撤銷與重新確認。
- 9–10 對應 submitDecision。processing 仍帶 value，每次進入重新產生鍵。應在呼叫前同步阻擋重入，等待期間停用送出，並驗證成功與失敗後的解除行為。

[OpenAPI](../../api/openapi.yaml) 的 approve_commission_payout_batch 要求 If-Match、IdempotencyKey 與 commission_approver。本診斷止於 FetchM12Api 對應方法的呼叫邊界。沒有修改契約、產品、資料庫或 migration。沒有啟動服務、瀏覽器或外部介接，未驗 HTTP、伺服器授權、去重、實際付款或回執。待 Antigravity 同候選獨審及 CI。母卡保留 FOUNDATION、ATTRIBUTION、LEDGER 相依與 S15.4、S15.5 完整驗收，含 REQ-M12-011 職責分離與回執。
