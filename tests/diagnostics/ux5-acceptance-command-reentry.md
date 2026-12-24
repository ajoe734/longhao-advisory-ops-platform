# UX5-SUBSCRIPTION-DEV-3｜公司承接決策重入

[母卡 W02、UC-04-A/B](../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 的 [S04.2](../../docs/ux-v5/text/S04_2.txt) 在同案重複點擊時會再次呼叫決策回呼。即使顯示處理中收據，三種決策也都能送出。依 [PR #323 固定版交接 §3–4](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/supervisor-handoff.md)，保留失敗斷言。此交付只新增[診斷](ux5-acceptance-command-reentry.test.mjs)與本文，產品缺陷仍在，母卡及其外部驗收仍待辦。

## 重跑與版本

- 開工時 origin/dev 為 `f057fb8a8a52718c4e8947019f12f8a698b13c82`。下列祖先檢查退出 0，包含 DEV-2。未重套 ProgressPanel 或兩份既有測試與證據。
- 診斷版 `d6ecb54622a8a0a3053001402f192dba641ddbcc`，產品與基準相同。交審版僅再加本文，完整 candidate SHA 與複跑結果記於[分支 PR](https://github.com/ajoe734/longhao-advisory-ops-platform/pulls?q=is%3Apr+head%3Acodex2%2Fux5-subscription-dev-3) 及同次 handoff。Antigravity 獨審與 CI 需核對相同候選，merge 與母卡驗收另記。
- Node v22.23.5、Vite 8.3.8、jsdom 26.1.0、React 19.3.1。於根目錄逐條執行，第二條退出 1，21 案中通過 10、失敗 11（均為 ERR_ASSERTION）、略過 0。第三條 DEV-2 回歸退出 0，13 案全過。現有 CI 的 tests/modules 通配不涵蓋本診斷，須另跑第二條。

```sh
git merge-base --is-ancestor f1dac532558f9cdf8c663de2aa1c6bceda7a38ac f057fb8a8a52718c4e8947019f12f8a698b13c82
node --test --test-reporter=tap tests/diagnostics/ux5-acceptance-command-reentry.test.mjs
node --test --test-reporter=tap tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs
```

Vite 在記憶體載入正式 [AcceptanceWorkbench](../../apps/admin/src/features/contracts_entitlements/AcceptanceWorkbench.tsx)。每案獨立 jsdom，從有客戶簽署及審查引用、付款 pending 的申請投影開始。以 input 事件填入帶空白的 CASE_CHECK，原生 click 觸發按鈕。合成 onDecide 每次立即記錄參數，回傳受控 Promise，不自行去重。逐一核對順序、決策及去空白後理由。下表與 TAP diagnostic 均按 **接受／拒絕／補件** 計回呼次數，未測 HTTP 或資料庫副作用。

| TAP | 操作或受控狀態 | 預期 | 實際 | 結果 |
|---|---|---|---|---|
| 1 | 接受 | 1/0/0 | 1/0/0 | 通過 |
| 2 | 同輪接受兩次 | 1/0/0 | 2/0/0 | 失敗 |
| 3 | 接受→拒絕→補件 | 1/0/0 | 1/1/1 | 失敗 |
| 4 | processing 接受 | 0/0/0 | 1/0/0 | 失敗 |
| 5 | 拒絕 | 0/1/0 | 0/1/0 | 通過 |
| 6 | 同輪拒絕兩次 | 0/1/0 | 0/2/0 | 失敗 |
| 7 | 拒絕→補件→接受 | 0/1/0 | 1/1/1 | 失敗 |
| 8 | processing 拒絕 | 0/0/0 | 0/1/0 | 失敗 |
| 9 | 補件 | 0/0/1 | 0/0/1 | 通過 |
| 10 | 同輪補件兩次 | 0/0/1 | 0/0/2 | 失敗 |
| 11 | 補件→接受→拒絕 | 0/0/1 | 1/1/1 | 失敗 |
| 12 | processing 補件 | 0/0/0 | 0/0/1 | 失敗 |
| 13 | 拒絕未結束，跨輪重繪同案再接受、補件 | 0/1/0 | 1/1/1 | 失敗 |
| 14 | 補件→處理中→回呼結束且恢復待決→接受 | 1/0/1 | 1/0/1 | 通過 |
| 15 | 已承接後嘗試三項 | 0/0/0 | 0/0/0 | 通過 |
| 16 | denied 顯示無權限且無按鈕 | 0/0/0 | 0/0/0 | 通過 |
| 17 | 空白理由嘗試三項 | 0/0/0 | 0/0/0 | 通過 |
| 18 | KYC 拒絕，嘗試接受→拒絕 | 0/1/0 | 0/1/0 | 通過 |
| 19 | KYC 拒絕，嘗試接受→補件 | 0/0/1 | 0/0/1 | 通過 |
| 20 | ready 無 allowed_actions，嘗試三項 | 0/0/0 | 0/0/0 | 通過 |
| 21 | 接受回呼結束但仍 processing，再拒絕、補件 | 1/0/0 | 1/1/1 | 失敗 |

## 產品修復接回點

1. [SubscriptionApplicationScreen](../../apps/admin/src/screens/subscriptions.tsx) 在非會員申請詳情掛載 [AcceptanceScreen](../../apps/admin/src/screens/onboarding.tsx)。其 decide 在第一次 await 讀 M01 申請前沒有同步鎖，每次可能另建冪等鍵並呼叫 [FetchM02Api.decideCompanyAcceptance](../../apps/admin/src/features/contracts_entitlements/api.ts)。目前載入為 empty 加申請投影，processing 是測試注入的合法 ViewState，未證明現行頁面會自行切入該狀態。
2. 取得共享檔原生唯一寫入准入後，正式回呼須在第一次 await 前同步防同案重入。AcceptanceWorkbench.submit 現只檢查理由，canDecide 未排除 processing。接受、拒絕、補件所有呼叫端須共用受保護路徑，移除原本無鎖送出行為。處理中禁用且不得送命令，回呼結束仍有處理中收據時繼續封鎖。核對原件、恢復可決策後再允許新操作。保留權限與審核控制，重跑全表並補正式頁面 GET/POST 次數與原收據恢復驗證。
3. [OpenAPI](../../api/openapi.yaml) 的 decide_company_acceptance 與 [RBAC](../../config/rbac-matrix.csv) 的 company_acceptor、版本及冪等要求不變。無 API、事件、migration 或正式設定變更。未啟動服務，未做瀏覽器、PG、真實承接、退款、外部串接或完整 UC 驗收。
