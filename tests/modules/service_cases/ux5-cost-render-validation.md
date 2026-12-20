# UX5-SERVICE-DEV-12 原案成本明細與重查

合併後接回 UX5-SERVICE 的 UC-14、S14.3 成本證據。正式操作入口為 S14.2 同案工作頁「處理與履約」的「查看成本明細」。原卡、原候選與 subscriptions 草稿未變動。年度履約分流、FOUNDATION 和授權環境畫面驗收仍由原卡追蹤。

## 依據與邊界

- 同步後的 origin/dev 為 `380b6ce11dcbcc4e2e43d3d26faf5a7af81457c9`，包含 DEV-11 `0f046e42cfcf984c9f27c15c65347b083e8b8933`。Codex2 實作，Antigravity 唯讀獨審。兩者原生 provider 均 verified、auth_ready，容量分別為 3、2，本卡只有一個寫入 worker。既有 admin 依賴連結未納入提交。
- `apps/admin/src/screens/serviceWorkspace.tsx` 的 ServiceWorkspaceCaseScreen 經 ServiceFulfillmentWorkbench 掛載 `features/service/ServiceCostEvidence.tsx`。沿用 FetchM13Api.getServiceCosts 的同源 GET、案件／客戶／指定摘要比對及請求序號。依 `features/service_cases/types.ts`、`apps/api/src/modules/service_cases/costs.py` 和 `database/proposals/ux-v5/service/cost-evidence-contract.md` 核對欄位。伺服器仍負責授權與計算。未改 API、資料表、migration、金額或設計樣式。
- 僅在 hasCostEvidence 核對 CostSummary、CostItem 使用的摘要、履約、費率及分攤。錯誤沿用 failed StatePanel，驗證通過才記入歷史。符合 docs/10-ui-ux.md 局部錯誤保留其他操作的規範。

## 可重跑證據

Node v22.23.5，Vite 8.3.8。新測試用 Vite 編譯正式畫面，React DOM 在 JSDOM 操作，只模擬 HTTP。修前提交 `0d0da47d6a00f417985419268e61e4741dbe5b22` 僅新增測試，修後程式及測試提交 `067bbc80a8705347b5a6ed5e5de8db0359c6a5ec`。交審提交僅再加入本文件，完整候選 SHA 以 handoff 和 PR head 為準。

| 觸發或驗收 | 修前與修後結果 |
| --- | --- |
| 合法 actual 僅將 fulfillment_id 換為物件 | 修前點擊後 React 拋出 `Objects are not valid as a React child (found: object with keys {invalid})`。修後局部錯誤，無金額及歷史選項。 |
| 合法 actual 僅將 rate.valid_until 換為物件 | 修前同一 React 錯誤。修後同樣可重新載入。兩案均保留原案標題、原工時輸入節點與 45 分鐘草稿、可用的履約按鈕。每次只查一次當前版本，合成回應恢復 77.510031 TWD 和原件、截止時間，選項僅當前及有效摘要。零 POST。 |
| 其他必要欄位與巢狀列 | 第三案逐次拒絕 29 種異常，含 null 列、非字串識別與摘要、錯誤型別或缺失的時間、版本、金額、權重及共享旗標，最後可讀取 unknown。 |
| 既有讀取與隔離 | ux5-cost-workbench 與 ux5-cost-http 覆蓋空集合、未知與明確零、歷史重查、401/403/404、版本及歸屬錯配、晚到回應、切案與撤權。 |

| 命令 | 結果 |
| --- | --- |
| `node --test tests/modules/service_cases/ux5-cost-render-validation.test.mjs` | 修前退出 1，通過 0、失敗 2、略過 0。修後退出 0，通過 3、失敗 0、略過 0。 |
| `node --test tests/modules/service_cases/*.test.mjs` | 修後退出 0，通過 99（既有 96、新增 3）、失敗 0、取消 0、略過 0。 |
| `npm --prefix apps/admin run build` | 退出 0，tsc 與 Vite 成功。Vite 提示壓縮後 JS chunk 超過 500 kB。 |

本機未啟動服務、瀏覽器或 PG，未驗證外部整合或正式環境。Antigravity 同候選獨審、必要 CI 與合併結果由候選流程另記。
