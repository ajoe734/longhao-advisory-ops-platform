# UX5-SERVICE-DEV-13 同案時間線分頁與未送出草稿

合併後接回 [UX5-SERVICE](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 S14.2「處理與履約」。原卡交付、候選及外部驗收維持原狀。Codex2 實作，Antigravity 獨審。

- 同步 origin/dev 基準 `476be57c5fba9fd23e0b05ad5089ed38ca6738f8`。包含 DEV-11 原回執次序 #334 `0f046e42cfcf984c9f27c15c65347b083e8b8933`、DEV-12 成本顯示 #341 `ba51d3cbede0720fa703d7b687f9a04ad7ebfc43`。本卡沿用兩者，未修改回執查詢、成本、訂閱草稿或外部專案。
- 修前診斷提交 `d9fae76714a71213ead9b3383dd714570491bf4c` 只加入指定反例。修後程式與測試 head `2c0eb1b723dac94e527c98e2a4992e0b1018a049`。交審提交只再加入本文件，完整候選 SHA 以 UX5-SERVICE-DEV-13 handoff 及 PR head 核對。
- 正式入口 apps/admin/src/screens/serviceWorkspace.tsx 的 ServiceWorkspaceCaseScreen。修改 apps/admin/src/features/service/ServiceFulfillmentWorkbench.tsx。CaseWorkbench 在任一 usePager 位置變更時重讀四項資料，snapshot 清空或 loadError 讓整個 fieldset 卸載。原先 DOM 與子元件狀態一同消失。
- useWorkspaceDrafts 在載入分支之上沿用 shell/drafts.ts 的 useDraft。App.tsx 依 identity 建立 Drafts 與 fetcher。以 fetcher 對應的 session.id 和 caseId 分隔，重讀後比對 tenant_id、customer_id、案件 id，只還原有權顯示的表單。編輯時記錄變更，換頁前再讀實際表單，避免漏掉尚未觸發 change 的值。離開工作頁沿用 shell 保留提示。沒有持久化到磁碟或新增表單、命令、樣式。
- 原 service/api.ts、service_cases/types.ts 的分頁、allowed_actions、版本與 API 不變。run 在送出前排除該表單，其他未送出欄位獨立保留。待查只由 session.pending、replayBlock、retry 處理。無事件、資料庫或 migration 變動。

## 逐項驗證

Node v22.23.5，從倉庫根目錄執行。新增同目錄 ux5-unsent-draft-pagination.test.mjs 透過 Vite 掛載正式畫面與 Drafts.Provider，React DOM 和 JSDOM 操作，合成 fetch，保留提示模擬選擇保留。測試入口只額外匯出既有 context。

| 觸發／驗收 | 位置及結果 | 證據及限制 |
|---|---|---|
| 履約摘要後翻互動下一頁 | 修前 GET 含 cursor=25、零 POST、摘要空字串。修後相同讀取與 POST 數，摘要為「尚未送出的合成履約摘要」 | 下列診斷 1 例，修前 exit 1，修後 exit 0，均零略過 |
| 互動、履約、回覆下一頁及回首頁 | InteractionForm、FulfillmentForm、ResponseFlow 三例核對 cursor、as_of、零寫入、時間、分鐘、成果、清空預填值、內部筆記與回覆來源。再送互動驗證 internal、phone 與摘要，履約及回覆保留 | 新測試前三例，合成 HTTP |
| 讀取失敗與重試 | 回覆頁 503 顯示重新整理，重讀恢復最後一次修改及分鐘，零 POST | failed page |
| 切案、換登入與權限 | 別案空白，原案可取回，換登入空白。撤權無表單，改客戶不帶入 | retained draft、revoked permission |
| 成功清除、未知鎖定 | 成功後翻頁和重新進入均空白。503 後表單禁用，重讀無舊輸入，只可按原路徑、If-Match、body、冪等鍵重播 | success、unknown 及既有 workspace-command-recovery |
| 同一次卸載的其他欄位 | ResponseFlow 覆核按草稿 id／版本，排程按核准清單 id／版本隔離。CaseHandoff 交接與指派同名 reason 各自還原 | review and dispatch、handoff and assignment |
| 獨審、CI、合併與接回 | 待 Antigravity 及 GitHub bus 核對同一候選 | 本機未執行瀏覽器、PG、外部整合或真實訊息發送。母卡授權環境驗收仍待辦 |

## 重跑命令

```bash
T=tests/modules/service_cases
N=$T/ux5-unsent-draft-pagination.test.mjs
# 修前診斷提交執行，失敗 1
node --test "$N"
# 修後重跑原探針，只將 stdin 的模組位置指向原測試路徑，通過 1
git show d9fae767:$N | sed "s|import.meta.url|'file://$PWD/$N'|" | node --input-type=module
# 修後 exit 0，通過 43，失敗 0，取消 0，略過 0，todo 0
node --test "$T"/ux5-{unsent-draft-pagination,workspace-command-recovery,response-receipt-order,cost-render-validation}.test.mjs
# 均 exit 0
npm --prefix apps/admin run typecheck
git diff --check origin/dev
```

具名案例分組為新增 10、命令恢復 20、回執次序 10、成本顯示 3。TypeScript 執行 tsc -b。
