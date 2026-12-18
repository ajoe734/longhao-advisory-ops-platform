# UX5-SERVICE-DEV-6｜S14.3 原案成本明細與重查

[UX5-SERVICE W05](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 從 `/support/:id` 的「處理與履約」接回。開案、履約、結案與重開沿用原流程。使用者點「查看成本明細」才查成本，切換案件或離開工作分頁後須重新查詢。原卡的公開接線、實機與 UC-14 驗收保留。

## 版本與重現

- 分支 `codex/ux5-service-dev-6`，基準 `48efab84a1150222bafcce0ac9623f37096e3ff4`。已用 `git merge-base --is-ancestor` 核對包含 DEV-5 [#252](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/252) 的 `51e21caaa790bed497977e84343edb037b6ad8ca`。活動工作範圍、dev 歷史及開啟的 PR 未見其他成本工作頁實作。舊 UX4 PR #66 有工作頁，沒有此成本功能。本卡初次交審，無前輪退修。
- 程式與測試 head `96a4f0a3e2b39079df1ee8a0c0c42b35a4f11721`。其後僅補本文。完整交審 SHA 以 PR head 及同一分支 handoff 的 `CANDIDATE_SHA` 為準。四檔為下表的兩個工作頁元件、[專測](ux5-cost-workbench.test.mjs)與本文。
- 下表的重現皆在對應提交用 Node 22.23.5 跑 `node --test tests/modules/service_cases/ux5-cost-workbench.test.mjs`。首筆用 `git archive` 匯出該版 `apps/admin` 與專測至臨時目錄，連到相同依賴。第三筆加 `--test-reporter=spec --test-name-pattern="mismatched|case reload|verified zero|unlinked"`。三次失敗退出 1，修正後退出 0，均 0 略過。

| 觸發與重現提交 | 觀察結果 | 修正與窄測 |
| --- | --- | --- |
| `34d78ef70b5531ee5c5a2a07cc1c3a783fec1b4b` 原案已載入且能記錄履約 | 0 過 1 敗。找不到可用的「查看成本明細」。與基準比對 `apps` 無差異 | `e44a6f8e474a4fb9fed8910fb2eaba1229d33f16` 掛上獨立讀取區後 1 過 |
| `319a2fc84c8ca812467c19149ebac38925784304` 回應標為 actual 卻沒有總額 | 3 過 1 敗。仍顯示「實際成本」與幣別 | `7133995af4a331e206d1de6687de25c130ac1622` 顯示前核對金額字串、明細、費率、缺件及分攤欄位。4 過 |
| `3952504924508b4c1c5e72ad982fb17fa0eb5c13` 案號與客戶吻合但履約來自其他契約 | 3 過 1 敗。未進入局部失敗狀態 | `96a4f0a3e2b39079df1ee8a0c0c42b35a4f11721` 依原案關聯契約與已指定的契約服務列核對每筆明細。4 過 |

## 驗收對照

[ServiceWorkspaceCaseScreen](../../../apps/admin/src/screens/serviceWorkspace.tsx) 的正式工作分頁掛載 [ServiceFulfillmentWorkbench](../../../apps/admin/src/features/service/ServiceFulfillmentWorkbench.tsx) 及 [ServiceCostEvidence](../../../apps/admin/src/features/service/ServiceCostEvidence.tsx)。專測用 Vite 編譯、React 和 jsdom 操作實際按鈕、下拉選單與表單。僅在 fetch 邊界注入合成回應，沒有替換 UI、查詢 client 或重作成本算法。

| 驗收或觸發情境 | 正式依據與操作 | 專測證據及邊界 |
| --- | --- | --- |
| 同案按需讀取 | 工作頁以 `getCaseWithClosure` 取得原案，沿用 [ServiceWorkspaceApi.cases](../../../apps/admin/src/features/service/api.ts) 與 [FetchM13Api.getServiceCosts](../../../apps/admin/src/features/service_cases/api.ts) | `work tab reads` 驗初始 0 次成本預載，點擊後同源 GET `/api/v1/service-cases/{id}/costs`，無本文、無自訂標頭、`no-store`。顯示財會版本 7、幣別和完整成本摘要。 |
| 實際金額及來源 | [ServiceCosts](../../../apps/admin/src/features/service_cases/types.ts) → `CostSummary`、`CostItem` | `work tab reads` 驗 77.510031 TWD、人工 67.50003、每分鐘 2.250001、履約與登錄時間、費率起訖、服務列、權益、費率來源與版本、政策、原費用 30.030003、權重 1/3、份額 10.010001 及分攤摘要。保留原小數字串。 |
| 無原件、缺來源及恢復 | `hasCostEvidence`、`gaps` 對應 [CostEvidence.query](../../../apps/api/src/modules/service_cases/costs.py) 的六種缺件 | `unlinked`、`verified zero`、`missing finance`、`inconsistent success` 涵蓋無摘要、部分有版、空人工及分攤、未知轉實際再轉未知。只有來源明示的零金額顯示實際零。矛盾回應可重查。 |
| 拒讀與失聯 | `failure` 使用 `M13ApiError.problem` 及共用 `StatePanel`。讀取期間與失敗後清除舊金額 | `a … failure` 六例分驗 401、403、404、409、503 及網路中斷。保留可用的關聯碼，隱藏問題細節。履約分鐘與結案摘要的 DOM 和輸入不變。明確重查才恢復。 |
| 既有操作與副作用 | `InteractionForm` 和 `CaseDecision` 仍受原案授權控制 | `denied cost access` 在 403 後實際送出唯一的合成互動 POST，核對原案路徑、If-Match、冪等鍵及本文。所有成本請求皆為 GET，成本 POST 為 0。 |
| 當前與指定歷史 | `read(selected)` 僅記住本次工作頁核對過的摘要。當前省略 revision，歷史傳入原摘要 | `only observed snapshots` 驗當前與指定版本標示、404、回錯版、403、原摘要重試與主動切回當前。拒讀時清除其他選項，只保留使用者指定的查詢值。未把財會版或案件 ETag 當成本摘要。 |
| 撤權、切案與卸載 | 工作頁 `snapshot.api` 與案號隔離，`read` 序號及卸載清理擋掉失效回應。App 依身分建立 fetcher | `a slow current`、`mismatched`、`denied case reload`、`changing case/fetcher/tab` 核對歷史與當前競態、重讀拒絕、跨案及身分切換、工作分頁卸載後遲到回應。新案不沿用舊選項或金額。 |
| 獨審、CI 與外部驗收 | 本分支交 Antigravity2 獨審，GitHub bus 收錄同候選的 CI 及合併結果 | 本機驗證不涵蓋獨審、hosted CI、合併或外部驗收。母卡仍須驗證下列接線缺項。 |

## 可重跑檢查

程式與測試 head 使用 Python 3.12.3、pytest 9.2.0、Node 22.23.5、npm 10.9.9、React 19.3.1、jsdom 26.1.0、TypeScript 7.0.2、Vite 8.3.8。為隔離共用依賴的建置快取，npm 兩項在該 head 的 `git archive HEAD apps/admin` 臨時副本中使用相同依賴的獨立拷貝執行。

```bash
set -e
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
node --test --test-reporter=spec tests/modules/service_cases/ux5-cost-workbench.test.mjs
node --test --test-reporter=spec tests/modules/service_cases/ux5-cost-http.test.mjs
node --test --test-reporter=spec tests/modules/service_cases/ux5-closure-evidence.test.mjs
npm run typecheck --prefix apps/admin
npm run build --prefix apps/admin
python3 -B -m pytest --tb=short -rs -p no:cacheprovider tests/modules/service_cases
python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_service.py qa/test_ui_registry.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/check_public_repository.py
base=48efab84a1150222bafcce0ac9623f37096e3ff4
git diff --exit-code "$base" HEAD -- api events database config apps/api apps/admin/src/screens apps/admin/src/features/service_cases apps/admin/src/features/service/api.ts
git diff --check "$base"...HEAD
```

| 96a4f0a3 的最終程式與測試 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| 工作頁合成 HTTP | 19 | 0 | 0 | 0 |
| DEV-5 成本 client | 10 | 0 | 0 | 0 |
| 原案結案及重開 jsdom | 19 | 0 | 0 | 0 |
| M13 模組，含成本與結案 | 192 | 0 | 0 | 0 |
| 既有 UX4 服務及 UI 註冊 | 14 | 0 | 0 | 0 |

合計 254 過、0 敗、0 略過。typecheck、build、契約、公開倉庫定向檢查與差異檢查均退出 0。Vite 轉換 225 個模組，主 JS 961.78 kB，觸發 500 kB 提示。Starlette 提示 TestClient 的 httpx 相依將棄用。契約檢查涵蓋 240 個操作、407 個 schema、64 個事件、447 個正例與 475 個反例。

## 接回限制

- [DEV-5](ux5-cost-http.md) 的模組查詢與 client 契約維持原狀。[ServiceCaseService.get_service_costs](../../../apps/api/src/modules/service_cases/service.py) 以可信 staff 身分、主管角色、`service_cost:read`、同租戶及案件權限授權。工作頁沿用傳入的 fetcher，不從畫面自行補權限。未新增公開路由、RBAC、身分、事件、資料表或 migration。無資料回填或回滾腳本需求。
- [成本證據契約提案](../../../database/proposals/ux-v5/service/cost-evidence-contract.md) 的公開 GET、可信 scope 映射、正式 M14 費率及活動分攤來源與 PG 持久化仍待各負責人接線。合成回應不能證明這些項目可用。
- VM 禁止啟動服務、瀏覽器測試及 Docker Compose。未跑實機、PG、外部提供端或完整 UC-14。母卡接回後須實測權限撤銷、同案版本及恢復、不同寬度與放大、鍵盤及讀屏，另留實機畫面證據。
