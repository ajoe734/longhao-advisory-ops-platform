# UX5-SERVICE-DEV-5 成本查詢模組與 client 驗證

本卡接回 [UX5-SERVICE W05](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 S14.3「查看成本明細」。成本查詢測到 M13 模組分派。client 另用合成回應測試。公開 HTTP、正式財會、工作頁和 UC-14 驗收仍留在母卡。

## 基準與重現

- 分支 `codex/ux5-service-dev-5`，base 為 `origin/dev` 的 `848e0e3baa067b5a76df39090d689dec351228a2`，已含 [DEV-4 #250](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/250)。開工時無本卡遠端分支、PR、候選或退修。核對活動任務、工作樹、Git 歷史及開啟的 PR，無等效交付或在途寫入。舊 PR #66 的 controller 早於 #194 結案標頭，UX4-SERVICE 已由 #74 交付。#133 未觸及本卡七檔。
- 重現提交 `cfe55db47516493396fdbc8fec22c6df2feba40c` 只加兩個測試。以下兩條測試命令各 1 失敗、0 略過、退出 1。合成權益、建案、履約、財會登錄及 Vite 編譯均成功。失敗點為 controller 回 422 `operation_not_found` 與 client 呼叫拋出 `api.getServiceCosts is not a function`。
- controller 修正 `a5fe9eceb13755bbd77c5f1b69c8f17b86cc31e1`，重現案例及 `test_m13_contract_worker_http.py` 共 17 通過。補負例後 `6d77f7ca6c5b29dea99971a6f8ce596b394c4ad3` 的 controller 專項 4 通過。client 修正 `7c2de81a36b702fe0b5cca4fa3bf5a687ac59a8a`，重現案例 1 通過，`npm run typecheck --prefix apps/admin` 退出 0。
- 程式與測試 head 為 `b90b75fa450d93159f8f2fb75353e6d21a8ebe91`。後續僅補本文及[契約提案](../../../database/proposals/ux-v5/service/cost-evidence-contract.md)。含文件的完整候選 SHA 記在 PR 及 handoff 的 `CANDIDATE_SHA`，需與同分支遠端、PR head 和獨審版本一致。

在重現提交的隔離工作樹，使用與下方回歸相同的依賴執行。

```bash
git diff --exit-code 848e0e3baa067b5a76df39090d689dec351228a2 cfe55db47516493396fdbc8fec22c6df2feba40c -- apps
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/service_cases/test_ux5_cost_http.py
node --test tests/modules/service_cases/ux5-cost-http.test.mjs
```

## 驗收對照

[controller 測試](test_ux5_cost_http.py) 直接呼叫 [M13Controller.handle](../../../apps/api/src/modules/service_cases/http.py)。前 3 例沿用 [DEV-4 work](test_ux5_cost_composition.py) 的模組註冊、合成身分與記憶體 repository。行程內 TestClient 僅供既有種子資料流程。原解析器給的主管缺成本 scope，測試只在傳入模組的 `ActorContext` 加入讀權。第 4 例用同模組的 `m13` fixture、合成契約與 `SyntheticFinanceCosts` 建立兩個客戶的案件。全程未補掛成本路由。

| 觸發與驗收 | 呼叫位置與測試 | 實跑結果與限制 |
| --- | --- | --- |
| 有權主管查當前成本 | `_dispatch` → [get_service_costs](../../../apps/api/src/modules/service_cases/service.py) → [CostEvidence.query](../../../apps/api/src/modules/service_cases/costs.py)，`test_controller_reads_registered_costs…` | 原 422 改為 200。30 分鐘人工 67.5 加分攤 10.01，合計 77.51 TWD。保留原件版、財會版 1、64 位摘要與關聯 ID。無命令回放標頭。 |
| 未認證、缺權限、無權物件、跨租戶 | `test_current_and_history…`，當前及歷史各比較既有案與隨機案號 | 無身分 401。撤銷 scope 的主管、只有 scope 的客服、本人會員與服務身分均 403。跨租戶 404。本文、查詢及標頭的授權或租戶宣告均無效。同一關聯 ID 下問題內容一致，不含成本、版本或案主資料。 |
| 跨案套用摘要及路徑錯誤 | `test_revision_cannot_select…`，`_fulfillment_rows` 與同租戶、同案版本鍵 | 他案使用有效摘要回 404，本文與查詢不能替換路徑案號。缺案號、格式錯誤均回 422。3 筆拒絕只增加稽核。 |
| 缺資料、失聯、歷史與更正 | `test_unknown_outage…`，既有合成來源及記憶體交易 | 未登錄回 200、`unknown`、空合計和空版本。失聯當前回可重試 503，指定原版可讀。空字串、大寫、查無摘要及非字串回 404。同版異價 409。升版後合計 100.01，原版仍 77.51。5 成功、6 拒絕、2 份快照。 |
| 稽核與副作用 | `work` 結束前比對 M13、M12、M14 與退款提供端，`assert_reads` 和個案稽核比對 | 無身分在服務前擋下，無領域稽核。授權失敗留下 `m13.get_service_costs` 拒絕與原因，無案件引用。成功記錄操作者、案號及關聯 ID。前 3 例各維持原 1 筆履約、2 筆冪等、2 筆 outbox、0 個 job。僅成本索引與讀取稽核可變。M12、M14 狀態不變，退款送出 0 次。 |
| client 的版本、未知狀態與錯誤 | [FetchM13Api.getServiceCosts](../../../apps/admin/src/features/service_cases/api.ts)、[ServiceCosts](../../../apps/admin/src/features/service_cases/types.ts)、[Node 測試](ux5-cost-http.test.mjs) | Vite 編譯正式 client，注入合成 fetch。保留小數字串、原件、費率、分攤、財會及成本版本。未知可有或無版本。驗路徑與查詢分開編碼、空字串、同源 GET、無本文、`no-store`。401、403、404、409、422、503 透過 `M13ApiError.problem` 傳遞，無自動重試或沿用前次金額。 |
| 模組與公開接線分界 | `M13Controller.handle`、`test_all_openapi_operations_have_http_routes`、`test_register_exposes_the_injected_synthetic_source` | 成本成功及問題回應均 `private, no-store`。既有 ROUTES 仍與 catalog 一致，合成註冊未掛成本路由。未驗公開 API、瀏覽器快取或正式身分。 |
| 受影響回歸、獨審與 CI | 下列命令、PR、candidate lifecycle | 本機結果如下。交 Antigravity2 獨審，同候選 CI、合併由 GitHub bus 收錄。本卡不取代母卡驗收。 |

## 實跑命令與結果

程式與測試 head 使用 Python 3.12.3、pytest 9.2.0、Node v22.23.5、npm 10.9.9、TypeScript 7.0.2、Vite 8.3.8。下列各命令退出 0，測試均無失敗或略過。

| 範圍 | 通過數 |
| --- | ---: |
| M13 全模組，含下列成本及結案專項 | 192 |
| 其中成本計算、交易、合成註冊、controller | 46、13、13、4 |
| 其中結案證據 | 66 |
| 既有 UX v4 服務與 UI 註冊 QA | 14 |
| 合成 fetch client | 10 |
| 既有結案 jsdom | 19 |

```bash
set -e
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -B -m pytest --tb=short -rs -p no:cacheprovider tests/modules/service_cases
python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_service.py qa/test_ui_registry.py
node --test tests/modules/service_cases/ux5-cost-http.test.mjs
node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs
npm run build --prefix apps/admin
python3 -B scripts/validate_contracts.py
python3 -B scripts/check_public_repository.py
base=848e0e3baa067b5a76df39090d689dec351228a2
git diff --exit-code "$base" HEAD -- api events database/migrations config/rbac-matrix.csv apps/api/src/longhao_platform apps/api/src/modules/service_cases/{costs,service,repository,ports,fulfillment,plugin,synthetic_costs}.py
git diff --check "$base"...HEAD
```

admin build 轉換 222 個模組，Vite 提醒 JS 超過 500 kB。TestClient 有 Starlette 對 httpx 的棄用警告。契約檢查涵蓋 240 個操作、407 個 schema、64 個事件、447 個正例和 475 個反例。公開倉庫定向檢查通過。無核心 migration、RBAC、產生器、身分、供應商或工作頁變更，未跑 PG、正式財會或瀏覽器測試。

母卡仍須由授權與契約負責人接上可信 scope、公開路由與正式 M14 證據來源，在 `ServiceWorkspaceApi.cases` 和 `ServiceFulfillmentWorkbench` 接回 S14.3，另驗無權、未知、失聯、舊版、恢復與完整 UC-14。
