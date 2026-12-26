# UX5-KPI-DEV-26｜UC-21-H 剩餘產品工程與契約交接證據（G1–G14 / W01–W06）

原母卡：[UX5-KPI](../../../project/ux-v5-workpackets/UX5-KPI.md)（保留原交付、上游依賴、共享整合、Windows Edge 及兩項 `required_acceptance`：`operational_acceptance_sha`、`ux_v5_acceptance_report`）。
前序基礎：DEV-24（`34f2011683ef9021d52144928b956b812893b918`，正式成本清冊 port 與來源隔離，保留不重寫）、DEV-25（`02c6a215126cddad372fc3928d8f5f6ef63e5b35`，W01–W06 診斷與 21 項 `SpecGap` xfail + 5 項無契約紀錄）。
契約提案：[remaining-contracts.md](../../../database/proposals/ux-v5/analytics/remaining-contracts.md) 與 [remaining-contracts.patch](../../../database/proposals/ux-v5/analytics/remaining-contracts.patch)（**local proposal，非已發布契約**）。

## 1. 基準、分支與架構約束

| 項目 | 值 |
| --- | --- |
| 分支／目標 | `antigravity2/ux5-kpi-dev-26` → `dev` |
| 基準 `origin/dev` | `e72cfeef` |
| 執行環境 | Linux VM、Python `3.12.3`（主工作區 `.venv`）、Node `v22.23.5`（jsdom）、記憶體儲存與合成 provider |
| 嚴格寫入邊界 | 僅修改本卡 `write_scopes` 內 20 檔；**未修改** `api/*`、`config/rbac-matrix.csv`、`apps/api/src/longhao_platform/http.py`、`qa/test_ux_v4_analytics.py`、`tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py`（`SUBSCRIPTION` 持有）、`tests/modules/analytics/test_ux5_improvement_handoff_http.py`、`apps/admin/src/screens/*` 或任何其他模組 |

### 單一正式路徑與 `AnalyticsPolicy` 契約切換

為了在不破壞既有已鎖定 v4 OpenAPI schema（`additionalProperties: false`、`maxItems: 13`、`policy_state: enum: ['TBD']`）及既有鎖定測試（`qa/test_ux_v4_analytics.py`、`test_ux5_renewal_cohort_conflicts.py`、`test_ux5_improvement_handoff_http.py`）的前提下完成全部離線產品工程，模組內保留**單一正式分析／改善／缺口派工路徑**，由不可變版本化 `AnalyticsPolicy`（`apps/api/src/modules/analytics/domain.py`）控制：

- `DEFAULT_POLICY`（`contract_profile="v4_published"`、`renewal_minimum_sample_scope="none"`、`economics_policy_state="TBD"`、`retention_policy_approved=False`）：預設即啟用全部相容 v4 契約的修正（**G5a–c、G7、G9a、G10a–b、G14**，以及獨立端點 **G4** `POST /data-gaps/dispatch` 與 **G13a** `POST /improvements/compare`）。
- `UX5_EXTENDED_POLICY`（`contract_profile="ux5_extended"`）：在同一條程式碼路徑上啟用擴充欄位與指標（**G1、G2、G3、G6a–c、G8、G9b–c、G12a–d、G13b**），已於 `test_ux5_remaining_product_gaps.py` 驗證兩側政策開關，並於 `remaining-contracts.patch` 提交共享組裝切換交接。

## 2. W01–W06 與 G1–G14 完整處置表

| 工作包 | 缺口 | 狀態 | 修改位置與主要符號 | `test_ux5_analytics_subflow_behavior.py` 狀態 | `test_ux5_remaining_product_gaps.py` / Node 覆蓋 | 未解／外部依賴 |
| --- | --- | --- | --- | --- | --- | --- |
| W01/W02 | **G1** S05 `minimum_sample` | 模組已實作（可配置） | `domain.py:AnalyticsPolicy`、`module_facts.py:_renewal` | 保留 strict xfail（預設 `scope="none"` 守住鎖定測試） | `test_g1_renewal_minimum_sample_policy_both_sides`、`test_g1_missing_s05_rule_respects_fail_closed_vs_unthresholded` | 需治理裁定 `all_expiring`/`assigned_only`；若改 `all_expiring`，由 `SUBSCRIPTION` 協調更新 `test_ux5_renewal_cohort_conflicts.py` 與 `qa/test_ux_v4_analytics.py:571` |
| W03/W04 | **G2** 客戶實績未知不冒用 pool | 模組已實作（`ux5_extended`） | `domain.py:CustomerResultSnapshot/Port`、`module_facts.py:_read_customer_results`、`service.py:economics`、`AnalyticsWorkbench.tsx` | 保留 strict xfail（`v4_published` 鎖定 `additionalProperties:false`） | `test_g2_customer_results_unavailable_never_uses_pool_and_validates_purpose`、Node test 1 | 需 `UX5-MEMBER` 正式 `internal_business_analysis` 來源與 steward 套用 `remaining-contracts.patch` |
| W03/W04 | **G3** 獨立預測與已實現分離 | 模組已實作（`ux5_extended`） | `domain.py:ForecastSnapshot/Port`、`module_facts.py:_read_forecast`、`service.py:economics`、`AnalyticsWorkbench.tsx` | 保留 strict xfail（`v4_published` 鎖定） | `test_g3_forecast_changes_never_alter_realized_and_reject_ledger_reuse`、Node test 1 | 需 `UX5-PRICING` 正式預測來源與 steward 套用提案 |
| W05 | **G4** 缺資料責任派工 | 已完成（預設路由已啟用） | `improvement_handoff.py:DataGapHandoff`、`http.py:/data-gaps/dispatch`、`AnalyticsDataGaps.tsx` | 原 DEV-25 §4.2 無測試紀錄 → 已新增正式契約與測試 | `test_g4_data_gap_dispatch_idempotent_unknown_recovery_and_guards`、Node test 2 | 需目標模組實作持久化 `DataGapCommandPort` 與 steward 發布 OpenAPI |
| W01 | **G5a/b/c** `source`/`service`/`rule_version` 篩選 | **已修復並移除 xfail** | `http.py`、`service.py:_parse_filters/_matches_filters`、`module_facts.py:_service_chain_for`、`AnalyticsWorkbench.tsx` | **PASSED（3/3 移除 `@product_gap`）** | `test_g5_filters_zero_sample_and_invalid_values`、Node test 1 | steward 登錄 OpenAPI 查詢參數（見提案） |
| W01/W02 | **G6a** 指派六態結果 | 模組已實作（`ux5_extended`） | `module_facts.py:_assigned`、`service.py:records`、`AnalyticsWorkbench.tsx` | 保留 strict xfail（`v4_published` 鎖定） | `test_g6_g7_g9_extended_outcomes_context_and_timezone_equivalence`、Node test 1 | steward 套用提案發布 `outcome` |
| W01/W02 | **G6b** 到期未續約標示流失 | 模組已實作（`ux5_extended`） | `module_facts.py:_renewal`、`service.py:records` | 保留 strict xfail（`v4_published` 鎖定） | `test_g6b_g6c_renewal_lost_and_list_price_context` | steward 套用提案發布 `outcome` |
| W01/W02 | **G6c** 原價續約識別與價格基準 | 模組已實作（可配置） | `domain.py:renewal_list_price_reference`、`module_facts.py:_renewal` | 原 DEV-25 §4.2 無測試紀錄 → 已補測試 | `test_g6b_g6c_renewal_lost_and_list_price_context` | 需 `UX5-ATTRIBUTION` 提供正式原價／折扣欄位與治理核定 |
| W01/W02 | **G7** 指派群組退款前歷史快照 | **已修復並移除 xfail** | `module_facts.py:_prior_conversion_version/_assigned` | **PASSED（移除 `@product_gap`）** | `test_g6_g7_g9_extended_outcomes_context_and_timezone_equivalence`（含 UTC/Taipei 等價與換序） | 無（預設路徑已生效） |
| W03/W04 | **G8** 直接／共用成本分類與守恆 | 模組已實作（可配置） | `domain.py:CostClassificationPolicy`、`service.py:economics`、`AnalyticsWorkbench.tsx:checkCosts` | 保留 strict xfail（`v4_published` 鎖定） | `test_g8_direct_and_shared_cost_conservation_both_classifications`、Node test 1 | AI／資料／人工歸類待治理核定，目前 `approved=False` |
| W01 | **G9a** 逐案商機連結 | **已修復並移除 xfail** | `module_facts.py:_assigned`（`link`/`link_roles`） | **PASSED（移除 `@product_gap`）** | `test_g6_g7_g9_extended_outcomes_context_and_timezone_equivalence`、Node test 1 | 無（預設路徑已生效） |
| W01 | **G9b/c** 負責人與需求訊號上下文 | 模組已實作（`ux5_extended`） | `module_facts.py:_assigned`、`service.py:records`、`AnalyticsWorkbench.tsx` | 保留 strict xfail（`v4_published` 鎖定） | `test_g6_g7_g9_extended_outcomes_context_and_timezone_equivalence`、Node test 1 | steward 套用提案發布 `context` |
| W05 | **G10a/b** 未分組指標交接（M06/M14） | **已修復並移除 xfail** | `improvement_handoff.py:OWNERS/Selection/preview/submit`、`AnalyticsImprovementHandoff.tsx` | **PASSED（2/2 移除 `@product_gap`）** | Node test 3（M06 `group: null` 送出與比較） | 無（模組與 HTTP 路徑已生效） |
| W05 | **G11a** 預設宿主接線 `improvement_ports` | 受鎖定契約與他卡限制 | `http.py:improvement_ports()` 保留空 dict | 保留 strict xfail（守住 `test_ux5_improvement_handoff_http.py::test_submit_without_target`） | `test_n01_step4_...` 以注入合成 port 驗證完整委派與防重 | 需 M10/M13/M06/M14 提供持久化 `CommandPort` 並更新 `http.py` |
| W05 | **G11b** OpenAPI 登錄改善路由 | 已提交 steward 提案 | `remaining-contracts.patch` | 保留 strict xfail（`api/openapi.yaml` 非本卡寫入範圍） | scratch-copy `build_contracts.py`（285 ops）＋ `validate_contracts.py` rc 0 | 待 API steward 正式合併產生檔 |
| W06 | **G12a/b/c** 客訴／一次解決／義務完成 | 模組已實作（`ux5_extended`） | `domain.py:EXTENDED_DEFINITIONS`、`module_facts.py:_complaints/_first_contact_resolution/_obligations` | 保留 strict xfail（`v4_published` 鎖定 13 指標 enum） | `test_g12_service_quality_and_reopen_history`（含重開後再結案仍計重開，且 `sla_events` 保留首次解決時間）、`test_g12c_obligation_completion_pre_and_post_fulfillment` | 需 `UX5-SERVICE` 正式來源與 steward 套用提案 |
| W06 | **G12d** 期間留存率 | 模組已實作（治理閘門預設關閉） | `domain.py:retention_window_days/retention_policy_approved`、`module_facts.py:_retention` | 原 DEV-25 §4.2 無測試紀錄 → 已補兩側測試 | `test_g12d_retention_rate_both_policy_sides` | 留存母體與觀察期天數待治理核定，預設維持 `unavailable` |
| W05/W06 | **G13a** 觀察期改善比較 | 已完成（預設路由已啟用） | `improvement_handoff.py:ImprovementWorkPort/compare`、`http.py:/improvements/compare`、`AnalyticsImprovementHttpPort.ts` | 原 DEV-25 §4.2 無測試紀錄 → 已補測試 | `test_g13a_improvement_compare_immature_not_connected_and_comparable`、Node test 3 | 需目標模組實作 `ImprovementWorkPort` |
| W04/W06 | **G13b** `policy_state` 核定狀態 | 模組已實作（兩側驗證） | `domain.py:economics_policy_state`、`service.py:economics`、`AnalyticsComparison.tsx` | 原 DEV-25 §4.2 無測試紀錄 → 已補測試 | `test_g13b_policy_state_only_approved_with_all_governance_gates`（`mock_reconciliation` 恆為 `TBD`） | 待正式政策核定決議 |
| W03/W04 | **G14** 已認列退款沖回扣除不重扣 | **已修復並移除 xfail** | `module_facts.py:_ledger`（僅 `earned_reversal_amount > 0` 沖回 `recognized`，`unearned_amount` 不動） | **PASSED（移除 `@product_gap`）** | `test_g14_earned_reversal_pre_refund_snapshot_and_unearned_only_refund`（含退款前後快照、webhook 重送、UTC/Taipei 等價與純預收不扣認列） | 無（預設路徑已生效） |

## 3. §0.7 驗證與交接證據表

所有 Python 指令使用 `PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python` 與 `PYTHONPATH=.:apps/api/src`。

| 檢查／驗收項 | 舊版（`e72cfeef`）→ 新版結果 | 實際命令、退出碼與結果 | 未驗項／限制 |
| --- | --- | --- | --- |
| 基線 `--runxfail` 辨識缺口 | 21 項 `@product_gap` 全停在 `SpecGap`（exit 1） | `$PY -m pytest -q --runxfail --tb=line tests/modules/analytics/test_ux5_analytics_subflow_behavior.py -k gap` → 21 failed（全 `SpecGap`）, 6 deselected | 無 |
| 子流程回歸（8 項移除 xfail） | 6 passed / 21 xfailed → **14 passed / 13 xfailed / 0 failed / 0 skipped** | `$PY -m pytest -q -rs tests/modules/analytics/test_ux5_analytics_subflow_behavior.py`（與 `test_ux5_remaining_product_gaps.py` 合併執行）→ 子流程 27 項：14 passed, 13 xfailed, 0 failed | 13 項保留 xfail 全因鎖定 `v4_published` OpenAPI／他卡檔案／治理待核定 |
| 剩餘缺口兩側測試（G1–G14 全涵蓋） | 新增 → **17 passed, 0 failed, 0 skipped**（首輪 15 passed / 2 failed，修 `_first_contact_resolution` SLA 首次解決時間與 `Contract` 測試建構子後 2/2 passed） | 合併執行 + `-k "g12_service_quality or g12d_retention"` 重跑（exit 0，2 passed in 21.69s） | 記憶體儲存與合成 ports；PG 持久性與跨模組正式來源未驗 |
| 既有 analytics 全套 + `qa/test_ux_v4_analytics.py` | 無退步 → **343 passed, 0 failed, 0 skipped**（含鎖定 `test_ux5_renewal_cohort_conflicts.py` 與 `test_ux5_improvement_handoff_http.py`） | `$PY -m pytest -q -rs tests/modules/analytics --ignore=...subflow... --ignore=...remaining... qa/test_ux_v4_analytics.py` → exit 0, 343 passed in 1046.78s | 無 |
| 前端 TypeScript 與建置 | 通過 | `(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null && npm run build)` → exit 0（`dist/` built in 3.92s） | 未啟動瀏覽器／dev server |
| 新增 S21.4 DOM 行為測試 | 新增 → **4 passed, 0 failed** | `PATH="$VENV/bin:$PATH" node --test tests/modules/analytics/ux5-remaining-product-gaps.test.mjs`（合併執行）→ 4/4 passed（filters/outcome/context/cost split/customer_results/forecast、data-gap unknown recovery、M06 null-group handoff+compare、403 清除） | jsdom 不量測視覺排版與像素；真實操作待 Windows Edge |
| 既有 15 支 `.test.mjs` | 全 16 支一次跑：1117 passed / 6 failed（含舊版 `ux5-remaining-product-gaps.test.mjs` 打包問題 4 項，已改 IIFE harness 並 4/4 passed） | 另跑 11 支（排除 handoff/query/remaining）：1051 passed / 1 failed（`ux5-cost-conservation.test.mjs` 於 486/486 全過後 `SIGABRT`）；單跑 `ux5-improvement-handoff-ui.test.mjs` test 2 在 `console.log` 調試下 1/1 passed，但在高負載並行時曾因測試本身固定 `await delay(10)` 出現競態（test 2 與 test 8） | **誠實記錄**：本機單程序跑完 487 項 jsdom 案例觸發 Node 預設記憶體上限 `SIGABRT`；高負載下既有 `ux5-improvement-handoff-ui.test.mjs` `delay(10)` 有時序抖動，未修改該既有測試檔 |
| 共享契約提案驗證（非已發布） | 新增 → exit 0 | `git apply --check database/proposals/ux-v5/analytics/remaining-contracts.patch` → OK；暫存副本 `build_contracts.py`（285 ops, 539 schemas, 74 events）+ `validate_contracts.py` → exit 0 | 僅暫存副本驗證，不代表共享契約已整合 |
| 既有文件／契約／parity／空白檢查 | 通過 | `validate_docs.py`（exit 0）、`validate_contracts.py`（exit 0，281 ops）、`check_contract_generator_parity.py`（exit 0）、`git diff --check`（exit 0） | `check_public_repository.py` 僅回報工作樹既有未追蹤 symlink `apps/admin/node_modules`（未改未 stage）；本卡 20 檔確認無 symlink |

### 3.1 PR #632（`a7ff628c`）CI 退修紀錄

CI run `52005769012` 在 `a7ff628c` 出現兩項可於本卡 `write_scopes` 內根治的失敗（不改 `tests/e2e/ux5_uat/revenue.mjs`、`receipt.py`，不與 PR #589 衝突）：

1. **S15.2 `deniedText` 不符**（`ux5-uat` job `160796267138`：`tests/e2e/ux5_uat/test_revenue.py` 91 errors；`ux5-browser-evidence (ubuntu-latest, chrome, diagnostics)` job `160796267176`：1280/1440/1600 寬度 6 處差異）。
   - 根因：`AnalyticsWorkbench.tsx` 原先將「來源代碼／服務鏈／規則版本」三個輸入框直接放在頂端無條件渲染的 `<form className="analytics-controls">` 內，導致 `sales` 收到 HTTP 403（`ANALYTICS_ACCESS_DENIED`）時仍洩漏篩選標籤，違反 `design/component-contracts.md` 權限邊界並與 `AnalyticsCohortFilter.tsx` 的「來源代碼」標籤重複。
   - 修正：頂端 `<form className="analytics-controls">` 恢復原有 5 個控制項並於 `submit` 比較模式保留維度條件；新增 `AnalyticsServerFilter`（`<div role="group">` 非 `<form>`、無 `role="note"`，標籤為「查詢來源／服務鏈／規則版本」，支援 Enter、`套用來源篩選`、`清除來源篩選`）並僅於 `Results` 已取得授權回應或非 403 錯誤恢復時顯示（loading 與 401/403 隱藏）。同步於 `ux5-remaining-product-gaps.test.mjs` 更新套用／清除斷言、補上 403 不洩漏檢查，以及新增 400 錯誤保留篩選並可清除恢復案例。
2. **空白檢查失敗**（`contracts-and-documentation` 的 `Check tracked whitespace`：`git show --format= --check HEAD`）。
   - 根因：`database/proposals/ux-v5/analytics/remaining-contracts.patch` 第 126、136 行（`apps/api/src/longhao_platform/http.py` hunk 空白上下文行）含單一尾端空格（`b' \n'`）。
   - 修正：移除該兩行多餘空格為空行 `""`，保留完整 patch 語意與對 `origin/dev`（`11b71a98`）的乾淨套用。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版（`a7ff628c`）→ 修正版結果 | 命令、退出碼與證據 | 未驗項／限制 |
| --- | --- | --- | --- | --- |
| S15.2 `deniedText`（job `160796267138`、`160796267176`） | `AnalyticsWorkbench.tsx:AnalyticsServerFilter/Results/AnalyticsWorkbench`、`ux5-remaining-product-gaps.test.mjs` | `test_revenue.py -k test_mounted_app_and_receipt` exit 1（`deniedText` 含「來源代碼服務鏈規則版本」）→ 全檔 **92 passed, 0 failed, 0 errors, 0 skipped** | `PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: $PY -B -m pytest -p no:cacheprovider -q --tb=short tests/e2e/ux5_uat/test_revenue.py`（exit 0，49.45s）；`test_analytics.py`（exit 0，**54 passed, 0 failed, 0 skipped**，46.33s） | 合成 HTTP 與 jsdom；真機 Chrome／Edge 1280/1440/1600 待 push 後 hosted CI 重跑 |
| `remaining-contracts.patch` 尾端空白 | `database/proposals/ux-v5/analytics/remaining-contracts.patch:126,136` | `git show --format= --check HEAD` exit 2 → 工作樹 `git diff --check` exit 0 且 commit 後 `git show --format= --check HEAD` exit 0（`git apply --check` 對本分支與 `origin/dev` `11b71a98` 均 exit 0） | `validate_docs.py`（exit 0，281 ops）、`validate_contracts.py`（exit 0，281 ops / 529 schemas / 74 events） | 提案仍為 local proposal，非已發布契約 |
| 受影響前端與 analytics Python 回歸 | `AnalyticsWorkbench.tsx`、`ux5-remaining-product-gaps.test.mjs` | 通過（無退步） | `tsc --noEmit && npm run build`（exit 0，3.33s）；6 支 DOM 測試（`remaining-product-gaps`、`query-draft`、`cohort-filter`、`navigation-context`、`period-comparison`、`improvement-http-port`）**111 passed, 0 failed, 0 skipped**（56.34s）；`test_ux5_analytics_subflow_behavior.py` + `test_ux5_remaining_product_gaps.py` **31 passed, 13 xfailed, 0 failed, 0 skipped**（498.22s） | 記憶體與合成 ports；母卡 `UX5-KPI` 保留上游、共享整合、PG、Windows Edge 與 `required_acceptance` |

## 4. 未驗項目與母卡 `UX5-KPI` 接回邊界

本子卡完成所有可離線實作與契約提案，**不代表母卡 `UX5-KPI` 驗收通過**。母卡仍保留：

1. 上游正式來源交付：`UX5-ATTRIBUTION`、`UX5-SERVICE`、`UX5-LEDGER`、`UX5-BONUS`。
2. 共享契約與組裝實際整合（依 [remaining-contracts.md](../../../database/proposals/ux-v5/analytics/remaining-contracts.md) 由唯一寫入者套用，並同步 `test_ux5_renewal_cohort_conflicts.py`／`test_ux5_improvement_handoff_http.py`）。
3. 具名治理決議：S05 `minimum_sample` 範圍（G1）、原價續約基準（G6c）、AI／資料／人工成本分類（G8）、留存母體與天數（G12d）、正式經濟政策狀態（G13b）。
4. 同版完整 hosted CI、PostgreSQL 持久化與並行版本競爭、Windows Edge 1440×900 實機瀏覽器驗收。
5. 母卡兩項 `required_acceptance`：`operational_acceptance_sha` 與 `ux_v5_acceptance_report`。
