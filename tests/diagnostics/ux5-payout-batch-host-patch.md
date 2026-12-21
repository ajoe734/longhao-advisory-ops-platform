# UX5-BONUS-DEV-5 發放批次查詢隔離與核定原件綁定修復補丁

獨立開發卡，不代行 UX5-BONUS 外部驗收，不改原卡候選。接回點為
[ux5-payout-batch-binding.md](ux5-payout-batch-binding.md)（UX5-BONUS-DEV-4，commit `7fa6fd08`）
記錄的 10 項案例（7 失敗、3 通過）。基線 origin/dev 完整 head `b70946a130429136c7cf75d9d01f04a08ffb3912`（已含
DEV-4）。派工時核對 `project/ux-v5-evidence/UX5-BONUS/` 與全庫，未找到既存同目標
`payout-batch-host.patch`。

## 補丁摘要

[payout-batch-host.patch](../../project/ux-v5-evidence/UX5-BONUS/payout-batch-host.patch) 只改
[PayoutPanel.tsx](../../apps/admin/src/features/commissions/PayoutPanel.tsx)（`git apply --numstat`：
`39 12 apps/admin/src/features/commissions/PayoutPanel.tsx`），不改 `CommissionWorkbench.tsx`、
`api.ts`、`types.ts`、`viewState.ts` 或任何正式產品、契約、資料庫檔。沒有新增支付操作；呼叫端仍是
`M12Api.getCommissionPayoutBatch` / `approveCommissionPayoutBatch`，簽章與回傳型別未變。

| 接回點（DEV-4 診斷） | 修正位置 | 做法 |
| --- | --- | --- |
| 1–3：`refresh` 無條件以回應寫 `batchId`/`batchState`，晚到回應覆寫較新查詢 | `refresh` | 加入單調遞增的 `requestSeqRef` 序號；成功與失敗兩條路徑在寫入前都核對自己的序號仍是最新，不是最新即整批（含 `batchId`）捨棄，不寫入畫面。失敗分支改用 `setBatchState(prev => ...)` 讀當下 `prev.value` 當 `failedState` 的 `previous`，不用呼叫當下已過期的閉包值。 |
| 4–8：核定表單只存決定與理由，送出用送出當下的 `currentBatch`（即畫面當下顯示的批次），切換查詢後會誤用新批次的 id/version 或誤將已失權批次當作可送出 | `DecisionForm` 型別、`onStartDecision`、`submitDecision` | 開表時把 `currentBatch.id`／`currentBatch.version` 一併存進 `decisionForm.targetId`／`targetVersion`，之後查詢切換不會改動這個綁定；送出一律用這組原件版本組 `If-Match`，不會沿用畫面上新批次的 id/version。送出前另外核對**當下顯示批次**的 `allowed_actions` 是否仍含 `approve_commission_payout_batch`；失權（含換成另一個沒有核定權限的批次）即直接不送出，不消耗命令。第 7 例維持原設計：只要當下顯示批次仍有核定權限，保留的表單即可用原綁定的原件版本送出（不是改為切換即撤銷；若之後要改為撤銷設計，需另外在這份產品決策上新增測項與行為切換，非本補丁默默變更）。 |
| 9–10：`submitDecision` 每次進入都重新產生 idempotency key 且沒有同步防重入闖關 | `submitDecision` | 新增 `submittingRef`（非 state 的同步旗標），在任何 `await` 之前先檢查並鎖定；第二次同步或處理中的重入呼叫在產生 key、呼叫 API 前就直接返回。`finally` 區塊於成功或失敗後解鎖，允許下一次真正獨立的送出。 |

成功、失敗路徑在回應抵達時都改用 `setBatchState(prev => ...)` / `setDecisionForm(prev => ...)`
依當下即時狀態比對 `targetId`（或 `prev.targetId`/`targetVersion`）後才決定是否寫入，避免用送出當下
捕捉到、事後已過期的 `currentBatch` 閉包覆寫画面或表單，不悄改其餘診斷判準（canApprove 的計算方式、
是否顯示「開始核定」按鈕、表單欄位本身的呈現邏輯都未變動）。

## 套用檢查

於暫存複本核對（未改動庫內正式檔）：

```text
$ git apply --numstat project/ux-v5-evidence/UX5-BONUS/payout-batch-host.patch
39      12      apps/admin/src/features/commissions/PayoutPanel.tsx
$ git apply --check project/ux-v5-evidence/UX5-BONUS/payout-batch-host.patch
（無輸出，可乾淨套用）
```

型別檢查（本機套用補丁後，於 `apps/admin` 執行，驗後已還原庫內正式檔，`git status` 確認無殘留差異）：

```text
$ npx tsc -b --force
（無輸出，退出碼 0）
```

## 舊版反例與補丁版完整結果

命令（庫根目錄，Node `v22.23.5`，使用 `apps/admin` 已安裝相依套件；`node --test` 不含瀏覽器、HTTP
或伺服器授權，純 jsdom + 正式 PayoutPanel 元件）：

```sh
node --test tests/diagnostics/ux5-payout-batch-binding.test.mjs
node --test tests/diagnostics/ux5-payout-batch-host-patch.test.mjs
```

`ux5-payout-batch-binding.test.mjs`（DEV-4 既有診斷，直接掛載庫內未改動的正式 `PayoutPanel.tsx`，
用於確認本卡派工時基線仍重現相同缺陷分布）：退出碼 1，10 例中 3 通過、7 失敗，與 DEV-4 記錄一致
（未改動該檔案本身）。

`ux5-payout-batch-host-patch.test.mjs`（本卡新增；同一組 vite 建置＋jsdom 掛載手法，於暫存複本分別建置
`before`＝未套補丁之正式檔、`after`＝套用 `payout-batch-host.patch` 後之正式檔，兩者跑同一組斷言）：
退出碼 0，20 例全通過（`before` 10 例、`after` 10 例）。

| DEV-4 案例 | before 斷言（舊版反例，命中既有缺陷） | after 斷言（補丁版） |
| --- | --- | --- |
| 1 先回 B 再回 A | 晚到的 A 覆寫 B：`screen()` 退回 `ready(A)` | 保留 B：`screen()` 維持 `ready(B)` |
| 2 先回 A 再回 B | 中途畫面直接顯示 A（`ready(A)`），未保持載入中 | 中途畫面維持載入中（`status: "載入中…"`，`id: undefined`），查詢欄已是 B |
| 3 B 成功後 A 拒絕 Promise | B 的結果被清空，顯示 `失敗：ui_unexpected_error（unknown）` | 晚到的 A 失敗被忽略，畫面維持 `ready(B)` 不變 |
| 4 初查 A 無允許動作 | 不顯示核定入口，0 筆（原本就通過，補丁後維持通過） | 同左 |
| 5 開 A 後取消 | 關表並保留 A，0 筆（原本就通過，補丁後維持通過） | 同左 |
| 6 單次核准 | A / `"3"` / approve 一筆，核准後顯示「批次已核准」（原本就通過，補丁後維持通過） | 同左 |
| 7 開 A 選拒絕後查 B | 表單保留 reject／CHECK_A，但送出改用當下畫面的 B，送出 `B / "8" / reject` 一筆 | 表單保留 reject／CHECK_A，送出仍綁定開表原件 A，送出 `A / "3" / reject` 一筆 |
| 8 開 A 後查無核定權限的 B | 「開始核定」按鈕消失，但舊表單仍可送出 `B / "8" / approve` 一筆 | 「開始核定」按鈕消失，送出前核對當下顯示批次（B，`allowed_actions: []`）無核定權限，直接不送出，0 筆 |
| 9 同一 act 同步點兩次 | 兩次點擊之間無防重入旗標，送出相同內容 2 筆、2 個不同 idempotency key | 同步防重入旗標攔下第二次點擊，僅送出 1 筆、1 個 key |
| 10 首筆未回應，畫面處理中再點 | 處理中狀態不阻擋重入，分開的第二次點擊再送 1 筆，共 2 筆、2 個 key | 同一旗標在首筆未解決前持續鎖定，第二次點擊被擋下，仍是 1 筆、1 個 key |

`check()` 的 TAP 診斷輸出（`screen`／`count`／`distinctKeys`／`actual`）保留在兩份測試檔的執行紀錄中，
可用上列 `node --test` 命令重新產生；本文件不複製整段 TAP，只摘要斷言結果。

## 未驗項與限制

- 本補丁與測試止於 `M12Api`（`FetchM12Api` 對應方法）呼叫邊界；未啟動伺服器、瀏覽器或任何服務，未驗
  [OpenAPI](../../api/openapi.yaml) `approve_commission_payout_batch` 的 `If-Match`／`IdempotencyKey`／
  `commission_approver` 於真實 HTTP 層的行為，也未驗伺服器端去重、實際發放或回執，與 DEV-4 診斷相同
  邊界。
- 未修改 `CommissionWorkbench.tsx` 或其他呼叫端、`api.ts`、`types.ts`、OpenAPI、資料庫或 migration；未
  新增支付操作。
- 測型別檢查（`npx tsc -b --force`）於套用補丁後的本機工作樹執行並確認退出碼 0；驗後已還原庫內
  `PayoutPanel.tsx` 為套用前內容，`git status` 確認無殘留差異，正式檔交回原交付線接回。
- 本卡不代表 UX5-BONUS 母卡 S15.4／S15.5 完整驗收；母卡仍保留 FOUNDATION、ATTRIBUTION、LEDGER 相依與
  REQ-M12-011 職責分離、回執等既有驗收項，尚未因本卡完成而視為通過。
- 待 Antigravity 對本候選獨立審查及 CI 通過後，由具寫入權的 UX5-BONUS 原交付線正常接回並重驗。
