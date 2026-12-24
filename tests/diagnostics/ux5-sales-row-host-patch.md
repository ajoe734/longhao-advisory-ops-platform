# UX5-ATTRIBUTION-DEV-10 業務工作列與詳情頁回歸

母卡 UX5-ATTRIBUTION，接回 S12.1 的 M10 工作列及詳情更新入口。只交付[替換補丁](../../project/ux-v5-evidence/UX5-ATTRIBUTION/sales-row-host.patch)、[隔離測試](./ux5-sales-row-host-patch.test.mjs)與本文。正式工作樹未套用，母卡候選、FOUNDATION／OPPORTUNITY 相依與外部驗收保留。

## 版本與重跑

- 本輪 git fetch origin 後 fast-forward 至 origin/dev `593d15abe76e1d1dad681184af57789ed136bd7f`。git merge-base --is-ancestor 分別核對 DEV-9 `90a5117d93fd14afa86fa371d5d6d3234b2a0e9e` 與 OPPORTUNITY-DEV-2 `a9f945c2d7dd306fbdc261352c1fbd0aab16ba5e`，均退出 0。後者的 S06 分流與 S05 續約不變。
- 修正版為上述基準加 SHA-256 `b7019bd19b8ebad6ac5d0bee3bb3cba7794b31b192d80079a329e3c49013c0f4` 的補丁。候選完整 Git SHA 由本分支 codex2/ux5-attribution-dev-10 的 handoff 與 PR head 記錄。該 SHA 同時指向本文、測試和補丁。
- Node v22.23.5，需本機具備基準物件、Git、tar 與 apps/admin/node_modules。從任務根目錄執行以下命令。第一行針對未套用產品，預期退出 1。第二行先重跑舊七案，限定失敗編號和四筆 ERR_ASSERTION，才在 git archive 暫存目錄 git apply --check、git apply --whitespace=error，重跑原七案及宿主。

```sh
node --test tests/diagnostics/ux5-sales-row-concurrency.test.mjs
node --test tests/diagnostics/ux5-sales-row-host-patch.test.mjs
git diff 593d15abe76e1d1dad681184af57789ed136bd7f HEAD --check
```

舊七案 3 過、4 敗，退出 1。隔離測試 20 過、0 敗、0 略過，退出 0，含原七案全過及 tsc -p tsconfig.app.json（build info 放在暫存目錄）。差異檢查退出 0。建置初期缺 tsconfig.node.json 及子程序繼承 Vite 模式的失敗已修正，未計入舊版重現。

## 逐項證據

正式路徑皆相對 apps/admin/src。screens/index.ts 的 UI-19、UI-20 掛載 screens/operations.tsx。React DOM 在 jsdom 操作實際按鈕和表單，Vite 記憶體編譯，使用正式 features/crm/api.ts 的 FetchM10Api。只在 fetcher 回傳合成 Response，依序控制完成時間。下表 GET／POST 計清單、商機、source-case 及 next-actions，含刷新。旁支 SourceWorkbench 的 S01 查詢固定回合成 403，排除於計數外。逐案路徑見測試 TAP diagnostic。

| 觸發與位置 | 舊版依據 | 修正版實測 |
| --- | --- | --- |
| features/crm/SalesWorkbench.tsx 的 claim 與按鈕 | [DEV-9](./ux5-sales-row-concurrency.md) 案 1、2 任一先完成均可重送另一列。案 3、5 同步連點各送兩次 | features/crm/usePendingActions.ts 同步保留 token，依 actor、tenant、工作 ID 分列，finally 比對持有者。兩列同時顯示處理中，任一先完成僅恢復該列。案 4、6 拒絕後重試，案 7 禁用均保留 |
| WorklistScreen → WorklistSession.assign | 舊宿主每次回呼皆 GET 再 POST，DEV-9 未測 HTTP | A、B 各同步連點兩次，兩種完成順序皆 GET 5（初載、兩次商機、兩次刷新）／POST 2。首列成功刷新後另一列仍鎖。未指派使用登入 actor，已指派保留 owner，照送 action_type、due_at、claimed_from_workbench |
| 列權限、關聯與版本 | 舊版僅依按鈕限制，直接使用 GET 的 ETag | 無權與無關聯 1／0。商機撤權、403、缺 ETag 合計 4／0。412 顯示錯誤，A 重試帶新 If-Match 及新 Idempotency-Key，B 保持等待至拒絕，合計 5／2。宿主消化已顯示的錯誤，元件回呼拒絕仍由 finally 解鎖 |
| App.tsx 身分、工作目標與明確重載 | 舊 assign 未在 GET 後核對畫面是否仍有效 | 同 key 換 actor 後舊 GET 不送 POST，5／1。舊 POST 成功或失敗均不刷新、報錯或解開新列，5／2。利用另一列失敗後按重載並比較，三案各 6／1、6／2、6／2。登出 3／0。一般成功刷新保留同一批鎖，明確重載建立新一代 |
| OpportunityRoute → OpportunityForms.withEtag → features/crm/OpportunityDetail.tsx | 舊 withBusy 共用單一欄位，未同步拒絕第二次 submit | 同商機依表單動作鎖定。來源案件以版本 7 送出，404 備援重新讀 ETag。撤權隱藏表單各 1／0、2／0。兩路雙送、412、雙送重試各 2／2、5／2。備援換人 6／1，詳情明確重載後舊 POST 不干擾新表單 2／3 |

## 接回限制

api/openapi.yaml 的 next-actions、NextActionRequest、後端 crm/service.py 的 set_next_action 授權、版本及冪等責任不變。無 API、事件、資料表、migration、正式設定或佣金歸屬變更。已送出的 POST 仍可能在伺服器完成，畫面隔離無法撤銷寫入。未執行真實後端、PG、瀏覽器、截圖、跨用戶端競爭或外部整合。活動、認領轉換與裁定共用的等待顯示有型別檢查，未驗其業務流程。

交 Claude2 依同一 SHA 獨審，必要 CI 與 merge 待 lifecycle 收錄。診斷須另跑第二行，不以一般 CI 代替。待共享檔正式准入後由唯一作者核對當時基準與四個補丁路徑，在產品分支檢查並接回，按接回後版本重新跑七案、宿主及正式環境驗收。此診斷固定讀上述 SHA，單獨執行不能驗證未來產品分支。
