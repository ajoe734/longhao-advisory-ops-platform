# UX5-ATTRIBUTION-DEV-9 業務工作列並行診斷

[UX5-ATTRIBUTION](../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) W01、UC-12-B／F 接回工作台認領與更新。基準 origin/dev 為 `f057fb8a8a52718c4e8947019f12f8a698b13c82`，已核對包含 DEV-8 `26429ff78c471e03d6cc8302ee11b73a61c33f2a`。測試提交 `2cc3fa05dc41d929a0db65ea56b53ddb034bfdd7`，交審 SHA 見同分支 PR head 與 handoff。僅新增本紀錄及[診斷測試](./ux5-sales-row-concurrency.test.mjs)，產品仍有下列缺陷。

## 重現

由 repo 根目錄執行，使用已安裝的 apps/admin 相依套件。本輪 Node 22.23.5、React 和 React DOM 19.3.1、Vite 8.3.8、jsdom 26.1.0。

```sh
node --check tests/diagnostics/ux5-sales-row-concurrency.test.mjs
node --test tests/diagnostics/ux5-sales-row-concurrency.test.mjs
node --test --test-name-pattern='releases|permission' tests/diagnostics/ux5-sales-row-concurrency.test.mjs
PYTHONPATH=apps/api/src:. python3 -B -m pytest -q -p no:cacheprovider tests/modules/crm/test_crm_ui_contract.py --tb=short
```

語法檢查退出 0。完整診斷退出 **1**，7 例中 4 失敗、3 通過、0 跳過。單跑恢復與權限對照 3/3 通過，退出 0。既有 CRM UI 契約回歸 8/8 通過，退出 0。獨立診斷保留正確行為的斷言，修復後完整命令應退出 0。

Vite 在記憶體編譯正式 [SalesWorkbench](../../apps/admin/src/features/crm/SalesWorkbench.tsx)，React DOM 掛載至 jsdom。使用正式 isAllowed 與 claim。mount 只在 onAssign 邊界為每次呼叫建立獨立 Promise，依工作 ID 計次、檢查原工作和完整 NextActionRequest。A 未指派，認領送登入 actor 及 call。B 已指派，更新保留原 owner 及 meeting。兩筆各保留 due_at 與 claimed_from_workbench。計數代表元件送出的指派請求，無 HTTP、資料庫寫入或成交證據。

## 實測與斷言

每例 TAP 診斷輸出逐步 disabled 和 counts，順序均為 A、B。兩序初始均可點，計數 [0,0]。點 A 後只有 A 禁用，計數 [1,0]。再點 B 後計數 [1,1]，應兩列禁用，實際只有 B 禁用。兩序均在第一筆完成後先讀狀態，再點仍未完成列，最後放行所有剩餘請求才比對整段紀錄。

| 情境 | 應有行為 | 基準實測 |
|---|---|---|
| A 先完成 | 只禁用 B，再點仍 [1,1] | 失敗。兩列皆可點，[1,1] 變 [1,2] |
| B 先完成 | 只禁用 A，再點仍 [1,1] | 失敗。兩列皆可點，[1,1] 變 [2,1] |
| A 同步連點 | 只禁用 A，[1,0] | 失敗。只禁用 A，送出 [2,0] |
| B 同步連點 | 只禁用 B，[0,1] | 失敗。只禁用 B，送出 [0,2] |
| A、B 各自失敗再成功 | 等待時只禁用該列，拒絕後恢復原按鈕，重試一次可完成 | 兩例通過。A [1,0] → [2,0]，B [0,1] → [0,2]，結束皆可點 |
| A 缺 set_next_action，B 無 opportunity_id | 兩列禁用，提示各自原因 | 通過。兩次點擊後 [0,0] |

同步連點在同一 act 中連續呼叫兩次 DOM click，中間沒有 await，另斷言按鈕收到兩個事件，避免測試環境吞掉第二次。失敗對照因 DOM 事件不回傳 Promise，僅該步從掛載按鈕的 React DOM 私有 __reactProps$ 讀取正式 onClick，先掛上 assert.rejects 再拒絕，確認同一錯誤。若 React 更改內部欄位，此步會明確失敗。重試走 DOM 點擊。

## 根因與接回

[SalesWorkbench.claim](../../apps/admin/src/features/crm/SalesWorkbench.tsx#L51) 的單一 pendingId 被第二列覆蓋，finally 的 setPendingId(null) 又在任一完成時全域解鎖。渲染前也沒有同步阻擋同列重入。取得 UX5-OPPORTUNITY 共享檔唯一寫入准入後，才由產品修復接回。按工作 ID 在事件入口同步檢查及取得鎖，渲染逐列反映等待狀態，成功與失敗只釋放本次取得的列，刪除全域清空。所有認領及更新呼叫端同步採用，保留權限、關聯商機、身分及版本檢查。

[WorklistScreen.assign](../../apps/admin/src/screens/operations.tsx#L65) 是現有工作列共用入口，先讀商機 ETag，再由 [FetchM10Api.setNextAction](../../apps/admin/src/features/crm/api.ts#L66) POST next-actions，成功重載，失敗顯示錯誤並重拋。另有 [OpportunityDetail.onSetNextAction](../../apps/admin/src/features/crm/OpportunityDetail.tsx#L140) 表單經 withEtag 呼叫同一 API，接回時一併核對更新入口。本測試未掛載父畫面或詳情表單，未驗重載、跨使用者競爭、後端授權、冪等或真實瀏覽器。

沿用 OPPORTUNITY [#189 診斷](./ux5-opportunity-source-order.md)及 [#362 分流交付](../modules/crm/ux5-annual-obligation.md)。未改母卡候選、既有交付、產品、CRM API、migration、設定或外部系統。母卡外部驗收保留。Antigravity 獨審、同 SHA CI 與合併待 lifecycle 收錄。[CI 的 Node 測試清單](../../.github/workflows/ci.yml#L239) 未涵蓋本獨立診斷，審查須另核對上述失敗結果。
