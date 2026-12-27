# UX5-KPI-DEV-25｜UC-21-H 同口徑經營分析、來源下鑽與改善驗證逐案行為驗證與缺口對照

> [!NOTE]
> **UX5-KPI-DEV-26 更新摘要**：已於單一正式分析／改善／缺口派工路徑修復 **8 項相容既有 v4 契約的缺口並移除其 `strict xfail`**（**G5a、G5b、G5c、G7、G9a、G10a、G10b、G14**），本測試檔現為 **14 passed / 13 strict xfail / 0 failed / 0 skipped**。其餘 13 項 xfail（G1、G2、G3、G6a、G6b、G8、G9b、G9c、G11a、G11b、G12a–c）與原 §4.2 五項缺口（G4、G6c、G12d、G13a、G13b）已於 `AnalyticsPolicy`（`UX5_EXTENDED_POLICY`）／獨立端點實作並以 [test_ux5_remaining_product_gaps.py](test_ux5_remaining_product_gaps.py)（17 passed）與 [ux5-remaining-product-gaps.test.mjs](ux5-remaining-product-gaps.test.mjs)（4 passed）驗證，完整對照與共享契約提案見 [ux5-remaining-product-gaps.md](ux5-remaining-product-gaps.md) 與 [remaining-contracts.md](../../../database/proposals/ux-v5/analytics/remaining-contracts.md)。以下保留 DEV-25 原診斷紀錄。

UC-21-H 的 **N01（步驟 1 至 5）、E01、E02** 都已對應到測試或可重現的缺口紀錄。產品**尚未完整符合 UC-21-H**。

[test_ux5_analytics_subflow_behavior.py](test_ux5_analytics_subflow_behavior.py) 共 **27 項測試**：**6 項通過，21 項是待修缺口**，0 失敗、0 略過。缺口以限定 `SpecGap(AssertionError)` 的 `strict xfail` 標示，不算通過。另有 5 項缺口沒有可呼叫的契約，只在 §4.2 記錄重現方式。

最需要先處理的缺口：

- **G14**：M14 已過帳的 `earned_reversal_amount` 沒有從已認列收入與淨貢獻扣除，合成案例高估 `100.00` TWD。
- **G1**：S05 續約率沒有套用 `minimum_sample`，只有 1 筆也顯示 `complete`／`"0"`。修正前須先裁定門檻的適用範圍，見 §4.4。
- **G7**：轉換遭退款沖回後，查詢退款前的時點看不到當時已核准的轉換。
- **G11a、G11b**：預設宿主沒有接上改善交接的目標模組，OpenAPI 也沒有登錄這些路由。
- **G2、G3**：回應沒有說明客戶實績未知，也沒有與已實現數字分開的預測。

本卡接回 [UX5-KPI](../../../project/ux-v5-workpackets/UX5-KPI.md) 第 4 節 UC-21-H、第 5 節特別驗收及 W01 至 W06。差異只有本文件與測試檔，未改產品程式、既有測試、共用契約產生檔、`events/registry.json` 或 `ci.yml`。

## 1. 版本、環境與實跑結果

| 項目 | 值 |
| --- | --- |
| PR 與分支 | PR #548，遠端分支 `antigravity2/ux5-kpi-dev-25`，目標 `dev` |
| 前一候選 | `94b5cefb7070857a12efd3402ff842eb3111fac5`（Antigravity2 實作，Claude 獨審退回 F1 至 F5） |
| 本輪修訂 | Claude2，在前一候選之上新增提交，未改寫已發布歷史 |
| 已併入的 `origin/dev` | `6ab5e3f1`（含 `34f2011683ef9021d52144928b956b812893b918` UX5-KPI-DEV-24）。自 DEV-24 起 `apps/api/src/modules/analytics` 沒有變動 |
| 測試實跑版 SHA | `acf1f766ef2e92cfa92aa3e45a9d6a9d08234660` |
| 候選 SHA | 實跑版之後只改本文件。完整 SHA 見 PR head 與 `ai-status.sh show UX5-KPI-DEV-25` |
| 執行環境 | Python `3.12.3`、倉庫 `.venv`、Linux VM。記憶體儲存、合成身分與合成測資，不連 PostgreSQL |

### 1.1 實跑命令與退出碼

```bash
export PYTHONPATH=.:apps/api/src
PY=.venv/bin/python

# 1. 新增子流程行為驗證
$PY -m pytest -q -rs tests/modules/analytics/test_ux5_analytics_subflow_behavior.py
# 2. 缺口重現（全部停在 SpecGap，預期退出 1）
$PY -m pytest -q --runxfail --tb=line tests/modules/analytics/test_ux5_analytics_subflow_behavior.py -k gap
# 3. analytics 其餘 Python 測試與 UX v4 基線
$PY -m pytest -q -rs tests/modules/analytics --ignore=tests/modules/analytics/test_ux5_analytics_subflow_behavior.py qa/test_ux_v4_analytics.py
# 4. 儲存測試登錄檢查
$PY -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
# 5. 文件、公開倉庫安全與空白檢查
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git diff --check origin/dev...HEAD
```

命令 1 與 3 合起來就是 `tests/modules/analytics` 全套加 `qa/test_ux_v4_analytics.py`，分兩段跑。

| 命令 | 退出碼 | 通過 | 缺口（`strict xfail`） | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1. 本檔 | 0 | 6 | 21 | 0 | 0 |
| 2. 本檔 `-k gap --runxfail` | 1 | 0 | 0 | 21（全為 `SpecGap`） | 0 |
| 3. analytics 其餘測試與 `qa/test_ux_v4_analytics.py` | 0 | 343 | 0 | 0 | 0 |
| 4. `covers_all_storage` | 0 | 1 | 0 | 0 | 0 |
| 5. 兩支檢查腳本與 `git diff --check` | 0 | — | — | — | — |

### 1.2 `strict xfail` 能證明什麼

- 只有 `SpecGap` 會計入 `xfail`。匯入、準備步驟或前置斷言出錯都會直接失敗。
- 每項缺口測試只驗一個條件。產品補齊該條件後會出現 `XPASS(strict)`，提醒移除標記；只修一半或只加空欄位仍是 `XFAIL`。兩者都已在模擬修正版上逐項驗過，見 §4.3。
- 規格沒有定名的欄位使用暫定名稱，見 §4.1。產品若採用別的名稱，測試仍會是 `XFAIL`，須先改測試裡的名稱。

## 2. 主線盤點：從 `ux5-snapshot-evidence.md` 更新至 `UX5-KPI-DEV`～`DEV-24`

以 [ux5-snapshot-evidence.md](ux5-snapshot-evidence.md)（DEV 第 3 輪）的舊對照表為起點，盤點主線至 `b799d46a`（含 `34f20116` UX5-KPI-DEV-24）的 24 筆合併差異：

- **後端與契約強化**：
  - `DEV`（`32222c6c` #165）：摘要授權、成本完整性與微秒快照核對。
  - `DEV-2`（`a4e343f0` #196）：合成清冊缺必要成本時停算每戶服務成本。
  - `DEV-3`（`5bc60528` #261）、`DEV-4`（`ca89fd80` #287）、`DEV-5`（`3d123890` #289）：快照截止後來源拒算、缺證財務紀錄隔離、缺證成本停止分攤。
  - `DEV-16`（`b3bf3807` #336）、`DEV-17`（`19c8d8d1` #339）：樣本缺少識別／版本與資料集缺少來源版本時停用摘要與明細。
  - `DEV-18`（`476be57c` #342）、`DEV-20`（`8eb6ca21` #348）：新增 `ImprovementHandoff` adapter 及 `/api/v1/analytics/improvements/{preview,submit}` HTTP 邊界與來源授權。
  - `DEV-23`（`83027a6b` #384）：按到期權益核對 S05 判定並揭露衝突（`m02/m10-expiry-s05-v2`）。
  - `DEV-24`（`34f20116` #415）：新增 `CostStatementPort` 正式讀取契約與 `SyntheticWorldCostStatementPort` 隔離，預設宿主不注入來源、不 fallback 合成世界。
- **前端 S21.4 工作台強化**（`apps/admin/src/features/analytics/`）：
  - `DEV-6`（`6969e939` #295 `AnalyticsComparison.tsx`）：雙期並列比較與差額。
  - `DEV-7`（`d4525bf5` #297 `AnalyticsCohortFilter.tsx`）：前端依來源／方案版本／規則篩選指派群組並保留完整母體。
  - `DEV-8`（`0089d728` #299 `AnalyticsDataGaps.tsx`）：雙期資料缺口集中查閱。
  - `DEV-9/10/11`（`1b7513e5`/`7007f388`/`836b57f3`）：來源返回恢復雙期與下鑽、捲動位置還原、草稿保存與身分隔離。
  - `DEV-12..15`（`723698e8`..`6f257a06`）：成本分攤總表守恆、跨頁累積、契約時間與十進位等價核對。
  - `DEV-19/21/22`（`fc17fafb`/`8a91663e`/`2418d977`）：改善提案 UI、同源 HTTP port、跨查詢重掛保留原請求與冪等鍵。

**舊表敘述已被主線取代之處**：

1. **N01 步驟 4**：舊表稱「不在本 feature 範圍」；主線已於 `DEV-18`～`DEV-22` 實作來源綁定 `ImprovementHandoff` 與 `/improvements/preview|submit`（但仍留有 G10a、G10b、G11a、G11b 缺口）。
2. **N01 步驟 1 與步驟 5（前端）**：主線已於 `DEV-6`/`DEV-7` 具備前端群組篩選與雙期並列，但後端仍忽略查詢前 `source`、`service`、`rule_version` 篩選（G5a 至 G5c），也缺品質指標（G12a 至 G12d）、改善前後比較（G13a）與可核定的 `policy_state`（G13b）。
3. **E02（成本清冊來源）**：舊表僅測 `mock_reconciliation`；主線 `DEV-24` 已導入 `CostStatementPort` 顯式注入與隔離，`module_data` 在無注入時保持 `unavailable` 而不回退合成數值。

## 3. UC-21-H 逐案／逐步對照表

狀態定義：**已符合**（通過之測試已證實）、**需修改**（已有功能但行為與規格不符）、**缺**（尚無該功能或欄位）、**未驗**（受上游模組／環境／政策未核定限制）。

| 流程／步驟 | 對應測試識別碼（新測／引用既有） | 已符合 | 需修改 | 缺 | 未驗 |
| --- | --- | --- | --- | --- | --- |
| **N01 步驟 1**（選來源、服務、規則版本、期間與成熟 cohort；全名單含成功、拒絕、未接觸、原價續約、流失） | 新：`test_n01_step1_full_population_keeps_success_refused_uncontacted_unreachable_churn_and_refund_in_denominator`<br>引用：`qa/test_ux_v4_analytics.py::test_m10_generation_uses_assigned_cohort_and_maturity_cutoff`、`test_ux5_renewal_cohort_conflicts.py`（26 項） | 同成熟 S01 六態母體（含核准後退款、拒絕、未接通、申辦失敗、未接觸、已聯絡）全數留分母（`denominator=6`），下鑽含 `source_generation`/`source_assignment` 與版本；401/403/400 邊界生效 | G5a、G5b、G5c、G7 | G6a、G6b、G6c | 正式 `UX5-ATTRIBUTION` 產出與原價續約完整實機資料；S21.4 瀏覽器操作 |
| **N01 步驟 2**（分列固定收入、收現、退款、直接成本及共用分攤；預測與已實現分開） | 新：`test_n01_step2_and_step3_drill_down_cross_checks_cases_costs_and_isolation`<br>引用：`qa/test_ux_v4_analytics.py::test_three_service_chains_conserve_one_replayed_shared_research_cost`、`test_module_three_chain_postings_reconcile_to_one_cost_statement`、`test_ux5_ledger_source_cutoff.py` | 財務角色分列應收／收現／認列／退款／缺口（`refund` webhook 重送不重複計入 `refunded="100"`），五類成本守恆；`service-supervisor` 讀 `/service-economics` 回 403 | G14 | G3、G8 | 正式成本提供端與分攤政策核定（`UX5-LEDGER`、`UX5-BONUS`） |
| **N01 步驟 3**（從差異下鑽具體案件及成本，檢查名單分配、需求、缺口，不直接認定業務能力） | 新：`test_n01_step2_and_step3_drill_down_cross_checks_cases_costs_and_isolation`<br>引用：`qa/test_ux_v4_analytics.py::test_all_thirteen_have_period_formula_source_version_and_authorized_reference`、`test_ux5_snapshot_consistency.py`、`test_ux5_sample_source_identity.py` | 摘要與下鑽共用 `period`/`metric_version`/`source_version`，跨角色權限隔離（財務不可下鑽 CRM、服務不可讀經濟明細），且全程零寫入（M10/M13/M14/audit/outbox 不變） | — | G9a、G9b、G9c | 正式 `UX5-SERVICE` 履約工時費率與跨模組案件連結頁面 |
| **N01 步驟 4**（建立連既有模組的改善措施與觀察期，各自有責任人） | 新：`test_n01_step4_real_module_facts_improvement_handoff_delegates_idempotently_and_rejects_unauthorized_or_stale`<br>引用：`test_ux5_improvement_handoff.py`（10 項）、`test_ux5_improvement_handoff_http.py`（13 項） | 真實 `ModuleFacts` 成熟群組可 `preview`/`submit` 並透過合成 target port 委派 `M10` 一次；同鍵重送只建立一筆；沒有任何目標 port 時回 `not_connected`（測試明確注入空 ports，不依賴預設宿主）；未授權角色 403、過期 `expected_version` 409、M10 規則過期 ETag 412、來源變動 409 均遭拒 | G10a、G10b、G11a | G11b | 正式 M10/M13 target port 實作、核定觀察期天數與 `UX5-SERVICE`/`UX5-ATTRIBUTION` 接線 |
| **N01 步驟 5**（成熟後比較同口徑結果與品質：留存、客訴、退款、淨貢獻） | 新：`test_n01_step5_post_maturity_two_period_like_for_like_comparison_at_shared_as_of`<br>引用：`test_ux5_source_cutoff.py`（7 項）、`test_ux5_dataset_version.py`（3 項） | 雙期在單一 `as_of` 與 `Asia/Taipei` 半開期間及相同 `metric_version`/`source_version` 下各自獨立、加入後期資料不污染基期 | G13b | G12a、G12b、G12c、G12d、G13a | `UX5-SERVICE` 客訴／一次解決／重開／義務完成率正式來源；核定淨貢獻政策 |
| **E01**（分母不成熟／樣本不足 → 僅供觀察，停用能力排名，不刪失敗名單） | 新：`test_e01_partial_maturity_is_observation_only_and_retains_full_cohort_until_mature`<br>引用：`qa/test_ux_v4_analytics.py::test_grouped_cohorts_and_duration_keep_unmatched_or_pending_separate` | S01 部分成熟（`partial`：觀測 6、待 3、分母 3）保留拒絕／未接通並擋下 `improvements/preview`（409）；S02（`maturity_days=10, minimum_sample=3`）於未成熟（`pending=1, denominator="0"`）及成熟仍低於門檻（`pending=0, denominator="1"`）皆維持 `unavailable`、保留失敗名單可下鑽並擋基線鎖定；回應無能力排名欄位且按字典序排列而非依轉換率排序 | G1 | — | S05 正式核定門檻值與觀察期；前端 S21.4 視覺化警示（未跑瀏覽器） |
| **E02**（缺正式成本或客戶實績 → 不可計算與缺口，不補零不fallback合成，新來源到達後更新且不重複計入） | 新：`test_e02_missing_official_cost_shows_unavailable_without_mock_fallback_and_recovers_without_double_count`<br>引用：`test_ux5_authoritative_cost_statement.py`（29 項）、`test_ux5_cost_completeness.py`（4 項）、`test_ux5_cost_source_evidence.py`（6 項） | 預設宿主缺 `CostStatementPort` 時維持 `unavailable`、`total_cost/contribution=None`、`service_cost_per_customer` 為 `unavailable` 且不補零不 fallback `MOCK`；付款 webhook 重送不重複計入；新成本清冊到達後 `service-economics` 與 `service_cost_per_customer` 摘要／明細均更新為 `synthetic-e02-v1`（三鏈 `300.01`/`300`/`300`），舊 `as_of` 快照仍維持 `unavailable`；M14 repository/audit/outbox 零寫入 | G14 | G2、G3、G4 | 正式 M14 成本提供端與客戶授權實績來源（`UX5-LEDGER`、`UX5-BONUS`） |
| **負向與邊界**（未登入、越權、跨租戶標頭、過期版本／ETag） | 併於上述 N01 步驟 1、3、4 測試與 `test_ux5_improvement_handoff_http.py` | 401（無憑證）、403（`marketing`/`finance-operator`/`service-supervisor`/`member-a` 越權）、400（`X-Tenant-Id` 不信任標頭）、409（`VERSION_CONFLICT`／`IMPROVEMENT_SOURCE_CHANGED`）、412（M10 規則過期 ETag） | — | — | 跨程序 PostgreSQL 並行版本競爭 |

## 4. 缺口紀錄

### 4.0 有測試的缺口（21 項）

單項重現（預期退出碼 1，停在 `SpecGap`）：

```bash
PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q --runxfail --tb=line \
  "tests/modules/analytics/test_ux5_analytics_subflow_behavior.py::<測試識別碼>"
```

程式位置若未寫目錄，都在 `apps/api/src/modules/analytics/`。參數化測試的識別碼尾端以 `[...]` 標示。

| 編號 | 測試識別碼 | 規格要求與測試核對的內容 | 目前實際輸出 | 程式位置與建議修正範圍 |
| --- | --- | --- | --- | --- |
| **G1** 需修改 | `test_gap_g1_e01_renewal_rate_ignores_s05_minimum_sample_threshold` | E01：S05 只有 1 筆，低於合成門檻 3 筆，須為 `unavailable`、無數值並說明缺口 | `('complete', '0', '1', [])` | `module_facts.py:746` 的 `Sample` 沒帶 `minimum_sample`（對照 `:650`）。會牽動既有測試，見 §4.4 |
| **G2** 缺 | `test_gap_g2_e02_unknown_customer_results_are_stated_and_never_filled_from_pool_performance` | 步驟 2、E02：先經 HTTP 收入一筆已驗證的 pool 績效。沒有獲授權的客戶實績時，須明示 `unavailable`、`null` 與缺口，且來源為空，不得引用 pool | 沒有 `customer_results` | `service.py:273-283`、`api/openapi.yaml`。須先定授權投影契約，接 `UX5-MEMBER` |
| **G3** 缺 | `test_gap_g3_n01_step2_forecast_is_separate_and_never_changes_realized_contribution` | 步驟 2、第 5 節：預測要有自己的狀態。未知時說明缺口；有值時須有來源，且不得沿用已認列帳務的來源。已認列 `104000`、淨貢獻 `103099.99` 與三鏈淨貢獻都不得改變 | 沒有 `forecast`；已實現數字正確 | `service.py:273-283`、`api/openapi.yaml`。須先定預測來源（`pricing/assessment.py` 目前是獨立試算，沒有交給 analytics） |
| **G5a**、**G5b**、**G5c** 需修改 | `test_gap_g5_n01_step1_metrics_query_filters_before_reading[source]`、`[service]`、`[rule_version]` | 步驟 1：先用無篩選查詢證明有 4 組，再逐一篩選。結果須與無篩選時的對應組完全相同，包含數值，空結果不算通過 | 三項都回傳全部 4 組 | `http.py:22-25`、`service.py:152` 沒有接收這三個參數。API 負責人須先更新 OpenAPI |
| **G6a** 缺 | `test_gap_g6_n01_step1_each_assigned_record_states_its_own_outcome` | 步驟 1：退款、拒絕、未接通、申辦失敗、未接觸、已聯絡六筆，逐筆核對結果，並都留在分母 | 六筆都沒有 `outcome`，皆為 `('0', '1')` | `module_facts.py:607-651`、`service.py:190-194`。M10 的 `SourceAssignment.outcome` 與轉換狀態可作來源 |
| **G6b** 缺 | `test_gap_g6_n01_step1_expired_service_without_renewal_is_stated_as_lost` | 步驟 1：到期未續約須標為流失並留在分母 | `outcome` 為 `None`，`('0', '1')` | `module_facts.py:654-747` |
| **G7** 需修改 | `test_gap_g7_n01_step1_assigned_cohort_historical_snapshot_loses_pre_refund_approval` | 步驟 1：退款前的 `as_of` 分子為 1，退款後為 0，分母都是 6 | 退款前已是 `('0', '6', 'complete')` | `module_facts.py:610-613` 只看目前的 `decision_status`。可比照 `_renewal` 重建歷史版本 |
| **G8** 缺 | `test_gap_g8_n01_step2_direct_and_shared_cost_add_up_to_total_cost` | 步驟 2：全體與三鏈的直接加共用都等於總成本，三鏈合計等於全體。直接成本至少含履約，共用成本至少含共用研究。缺成本時兩者為 `null`，不補零 | 沒有這兩個欄位 | `service.py:249-283`、`api/openapi.yaml`。AI、資料、人工的歸類是未核定政策，測試不判定 |
| **G9a** 缺 | `test_gap_g9_n01_step3_each_assigned_record_links_to_its_own_case` | 步驟 3：8 筆指派各自連回自己的商機 | 沒有任何連結 | `module_facts.py:642-643` 的 `Evidence` 沒帶 `link` 與 `link_roles` |
| **G9b**、**G9c** 缺 | `test_gap_g9_n01_step3_assigned_records_carry_the_facts_to_check_first[assignment]`、`[demand]` | 步驟 3：每筆的負責人，以及需求訊號識別碼、條件與客群，須與 M10 產生名單時的回應一致 | 沒有 `context` | `module_facts.py:607-651`、`service.py:190-194` |
| **G10a**、**G10b** 需修改 | `test_gap_g10_n01_step4_improvement_reaches_the_owner_of_each_source[research]`、`[reconciliation]` | 步驟 4：用真實已發布研究與真實結算匯入得到完整指標，預覽須與畫面數值、版本和證據一致，送出兩次只建立一次 | 兩項預覽都回 `422 IMPROVEMENT_INVALID` | `improvement_handoff.py:18-23,31,63` 只開放 M10、M13。這兩個指標沒有分組，`:130-132` 也須支援整體指標 |
| **G11a** 需修改 | `test_gap_g11_n01_step4_default_host_delivers_the_improvement_once` | 步驟 4：不替換任何設定，由現有主管送出，須得到 `confirmed` 與工作編號，重送得到同一筆 | `not_connected` | `http.py:14-16` 的 `improvement_ports()` 回傳 `{}`。須等 M10、M13 提供正式 adapter |
| **G11b** 缺 | `test_gap_g11_n01_step4_improvement_routes_are_published_in_openapi` | 步驟 4：宿主提供的每條改善路由都須登錄操作代號、請求本文與 200 回應結構 | `preview`、`submit` 都未登錄 | `api/build_contracts.py`、`api/openapi.yaml`，由契約負責人更新 |
| **G12a** 缺 | `test_gap_g12_n01_step5_service_quality_counts_every_case_from_m13[complaint_rate]` | 步驟 5、W06：3 件 M13 案件都在分母，只有客訴案進分子，逐筆引用案件版本 | 沒有此指標 | `domain.py:41-68`、`module_facts.py`。正式事件須等 `UX5-SERVICE` |
| **G12b** 缺 | 同上 `[first_contact_resolution_rate]` | 步驟 5、W06：結案 2 件，重開的那件留在分母但不算一次解決 | 沒有此指標 | 同 G12a |
| **G12c** 缺 | `test_gap_g12_n01_step5_obligation_counts_before_and_after_it_is_fulfilled` | 步驟 5、W06：年度回顧履約前為 0/1，履約後為 1/1 並引用履約紀錄 | 沒有此指標 | 同 G12a |
| **G14** 需修改 | `test_gap_g14_e02_confirmed_earned_refund_reversal_not_deducted_from_recognized_or_contribution` | E02、第 5 節：已確認的已認列退款沖回須扣除，全體 `102999.99`、`standard_advisory` `33885.71` | 全體 `103099.99`、`standard_advisory` `33985.71` | `module_facts.py:1043-1049` 沒有區分 `earned_reversal_amount`；`finance_control/service.py` 已過帳借方 `service_revenue`。須避免重複扣除 |

### 4.1 暫定契約名稱

下列名稱只供測試使用，不是核定契約。正式名稱確定後，請同步修改測試。

| 編號 | 暫定名稱與內容 | 待裁定事項 |
| --- | --- | --- |
| G2 | `service-economics.customer_results = {state, value, gaps, sources}` | 放在哪個回應、誰可查閱、授權實績的單位 |
| G3 | `service-economics.forecast = {state, expected_contribution, gaps, sources}` | 預測來源與期間口徑 |
| G5a 至 G5c | 查詢參數 `source`、`service`、`rule_version`。`service` 使用已發布的服務鏈代號，`rule_version` 使用證據版本，例如 `S01@1.1` | 參數名稱與多值格式 |
| G6a、G6b | `record.outcome`，值為 `refunded`、`declined`、`unreachable`、`application_failed`、`uncontacted`、`contacted`、`lost` | 列舉值 |
| G8 | 全體與各鏈的 `direct_cost`、`shared_cost` | AI、資料、人工成本的歸類 |
| G9b、G9c | `record.context = {owner_id, signal_id, condition, segment}`，沿用 M10 的欄位名稱 | 可查閱角色 |
| G10a、G10b | `selection.group = null` 代表整體指標；研究交給 `M06`，對帳交給 `M14` | 目標模組與未分組指標的選取方式 |
| G11a | `expected_version` 使用 S01 規則目前的 `revision` | 目標模組以哪個物件版本核對 |
| G12a 至 G12c | `complaint_rate`＝客訴案 ÷ 期間受理案件；`first_contact_resolution_rate`＝未重開 ÷ 已結案件；`obligation_completion_rate`＝已履約 ÷ 期間應履行義務 | 指標名稱與正式分母 |

### 4.2 沒有測試的缺口（5 項）

這 5 項沒有可呼叫的請求或核定規則。硬寫測試只能猜路徑，所以改記重現方式。

| 編號 | 規格要求 | 目前狀態 | 為何不寫測試 | 建議修正範圍 |
| --- | --- | --- | --- | --- |
| **G4** 缺 | E02：缺正式成本時，可派資料責任人補來源 | 指標為 `unavailable` 且沒有分組；改善預覽回 `409 IMPROVEMENT_SOURCE_CHANGED`；沒有資料缺口派工路由 | 改善交接要求成熟基準，不應放寬來收缺資料。派工的請求內容與接收模組都未定 | 另設資料缺口派工契約，並補測試：派工一次、重送不重複、補來源後指標更新 |
| **G6c** 缺 | 步驟 1：全名單可看出原價續約 | `module_facts.py:736-737` 只保留是否續約，紀錄沒有價格或結果欄位（欄位清單見 G6b 的 `record_keys`） | 原價以哪個版本的報價比較尚未定義 | 確認比較基準後，在續約紀錄加上結果與報價版本 |
| **G12d** 缺 | 步驟 5：比較留存 | 沒有留存指標。最接近的是到期續約率，它只看當期到期的權益 | 留存的母體與觀察期尚未核定 | 核定定義後新增指標與 M02 來源 |
| **G13a** 缺 | 步驟 5：改善工作完成觀察期後，與原基準比較 | 只能用兩次查詢比較（`test_n01_step5_...` 已驗同口徑），沒有綁定改善工作的比較 | 沒有工作讀回契約，只驗路由存在會是空殼 | 目標模組可讀回工作後，再設計比較查詢 |
| **G13b** 需修改 | 步驟 5：淨貢獻依核定政策計算，並標示政策狀態 | `service.py:274` 固定回 `TBD`，OpenAPI 列舉也只有 `TBD`。即使注入視為已核定分攤的合成來源，回應仍是 `TBD` | 沒有政策核定入口，測試無法建立已核准狀態。未核定時回 `TBD` 是正確的，`qa/test_ux_v4_analytics.py:126` 也這樣要求 | 由治理設定提供狀態並擴充列舉；mock 對帳維持 `TBD` |

G4、G12d、G13a、G13b 的重現命令。它只使用合成資料與記憶體儲存：

```bash
PYTHONPATH=.:apps/api/src .venv/bin/python - <<'E'
from datetime import timedelta
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder
from longhao_platform.synthetic_world import existing_world
from longhao_platform import http as host
from longhao_platform.app import PlatformRuntime
from fastapi.testclient import TestClient
from modules.analytics.domain import utc_now
from qa.test_ux_v4_analytics import PATH, auth, index, live_period, read, response_contract
from tests.modules.analytics import test_ux5_analytics_subflow_behavior as t

runtime = PlatformRuntime.bootstrap()
app = host.create_app(runtime)
client, world, period = TestClient(app), existing_world(runtime), live_period()
posted = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
services, _, _ = t._seed_three_chain_postings(Seeder(client, world), world, posted)

overview = read(client, "/metrics", "finance-operator", **period)
cost = index(overview)["service_cost_per_customer"]
print("G4", cost["state"], cost["groups"], cost["gaps"])
answer = client.post(f"{PATH}/improvements/preview", headers=auth("finance-operator"), json={
    "metric": "service_cost_per_customer", "group": "standard_advisory", "record_id": "standard_advisory",
    "start": period["period_start"], "end": period["period_end"], "as_of": overview["period"]["as_of"]})
print("G4", answer.status_code, answer.json()["code"])
print("G4 G13a", sorted(path for path in app.openapi()["paths"] if path.startswith(PATH)))
print("G12d", [row["id"] for row in overview["metrics"] if "retention" in row["id"]])

service = t._service_with_synthetic_costs(runtime, world, services, period, posted, "synthetic-g13-v1")
econ = service.economics(PERSONAS_BY_KEY["finance-operator"].principal(), *period.values(), None)
print("G13b", service.adapters["module_data"].policy_approved, econ["state"], econ["policy_state"])
print("G13b", response_contract().schema["components"]["schemas"]["AnalyticsEconomics"]["properties"]["policy_state"])
E
```

實際輸出：

```text
G4 unavailable [] ['尚缺完整成本清冊及可核對的同期有效服務戶。']
G4 409 IMPROVEMENT_SOURCE_CHANGED
G4 G13a ['/api/v1/analytics/improvements/preview', '/api/v1/analytics/improvements/submit', '/api/v1/analytics/metrics', '/api/v1/analytics/metrics/{metric_id}/records', '/api/v1/analytics/service-economics']
G12d []
G13b True complete TBD
G13b {'type': 'string', 'enum': ['TBD']}
```

### 4.3 模擬修正版驗證

目的只是確認測試的判別力，不是產品方案。做法是以 `git archive` 解出實跑版到 `/tmp` 副本，套上可逐項切換的替身修正，再對副本跑同一份測試檔。候選與產品程式都沒有改動。副本放寬了分析回應的 OpenAPI 結構，讓各種變體能走到測試斷言。

**完整修正**：21 項全部 `XPASS(strict)`，本檔 6 項通過案例仍通過。關閉所有模擬時為 21 項 `XFAIL`。

**只修一半或只加空欄位**：下表每個變體都維持 `XFAIL`。

| 編號 | 仍為 `XFAIL` 的變體 |
| --- | --- |
| G1 | 門檻寫死為 1 |
| G2 | 欄位為 `null`；各欄位皆空；填入 pool 績效；狀態正確但引用 pool 來源 |
| G3 | 欄位為 `null`；各欄位皆空；把預測加進已實現淨貢獻；複製已實現數字與來源 |
| G5a、G5b、G5c | 只實作另外兩個篩選之一；`service` 回傳空結果；`rule_version` 只比對來源代號 |
| G6a、G6b | 欄位為 `null`；直接照抄 M10 原始代碼；流失標成續約 |
| G7 | 退款後仍顯示核准 |
| G8 | 欄位為 `null`；全部算直接成本；只有全體沒有各鏈；缺成本時補 `0` |
| G9a、G9b、G9c | 所有紀錄共用列表連結；負責人固定值；有條件與客群但沒有訊號識別碼 |
| G10a、G10b | 只放寬指標名稱；預覽可用但目標模組仍受限 |
| G11a | adapter 不去重，重送產生第二筆；只接 M13 |
| G11b | 只登錄 `submit`；兩條路徑都在但沒有內容 |
| G12a、G12b、G12c | 指標存在但沒有資料；沿用服務成本資料；分母只留客訴；剔除重開案件；把重開算成一次解決；未履約義務不進分母 |
| G14 | 只扣全體，未扣所屬服務鏈 |

**拆開的條件互不影響**：分批只啟用同組中的一項，例如只啟用 G5b、G6a、G9a、G10a、G11a、G12a，該項 `XPASS`，同組其餘仍為 `XFAIL`。G3 另驗過「有值且來源獨立」的完整修正，同樣 `XPASS`。

G3 目前沒有正式預測輸入，所以只能驗證欄位與已實現數字分開。接上真正的預測來源後，須補一項「改變預測值，已實現數字不變」的測試。

### 4.4 修正時會衝突的既有斷言

在完整模擬版上跑 `tests/modules/analytics`、`qa/test_ux_v4_analytics.py` 與 `qa/test_ux_v4_uat.py` 得到下列衝突。這次執行早於最後一次併入 `dev`；併入的差異沒有動到 analytics 程式或這些測試檔。這些測試目前都通過，修正產品時須一併處理。

| 缺口 | 會失敗的既有測試 | 原因與需要的決定 |
| --- | --- | --- |
| **G1** | `qa/test_ux_v4_analytics.py::test_renewal_requires_expiry_and_not_just_assignment`（`:571` 要求 1 筆得到 0/1）；`test_ux5_renewal_cohort_conflicts.py` 42 例 | **請 Supervisor 裁定**：S05 的 `minimum_sample` 是否適用於全部到期權益。若適用，須更新這 43 例；若只適用於已指派名單，則 G1 應改寫或撤銷 |
| **G11a** | `test_ux5_improvement_handoff_http.py::test_submit_without_target`（`:50`） | 該測試把預設宿主的 `not_connected` 當成正確結果。接線後須改為明確注入空 ports，與本檔步驟 4 相同 |
| **G12a 至 G12c** | `qa/test_ux_v4_analytics.py::test_all_thirteen_have_period_formula_source_version_and_authorized_reference`（`:90`） | 指標總數固定為 13。新增指標時須更新，OpenAPI 的指標列舉與 `maxItems: 13` 也要一起改 |

G1 的 42 例已排除模擬本身的限制：部分測資沒有建立 S05 規則，模擬對這些測資不套門檻。正式修正須另外決定找不到規則時如何處理。其餘缺口在模擬版上沒有造成既有測試失敗。

## 5. 引用的既有測試（不重複撰寫）

| 檔案 | 本輪 Python 結果 | 支援的 UC-21-H 面向 |
| --- | --- | --- |
| `qa/test_ux_v4_analytics.py` | 通過（22 passed，退出 0） | 13 指標口徑／授權／租戶隔離、三鏈成本守恆、M14/M09/M10/M02/稽核/恢復即時對帳 |
| `tests/modules/analytics/test_ux5_authoritative_cost_statement.py`（29） | 全套通過 | E02 成本清冊 Port 隔離、版本／快取／Bloom 驅逐、未核定政策擋算 |
| `tests/modules/analytics/test_ux5_cost_completeness.py`（4） | 全套通過 | E02 缺一類成本即停算、截止後人工成本拒納、零成本需顯式證據 |
| `tests/modules/analytics/test_ux5_cost_source_evidence.py`（6） | 全套通過 | E02 成本證據完整性、重送去重與衝突、跨角色隔離 |
| `tests/modules/analytics/test_ux5_dataset_version.py`（3） | 全套通過 | 缺資料集來源版本停用摘要與明細 |
| `tests/modules/analytics/test_ux5_improvement_handoff.py`（10） | 全套通過 | N01 步驟 4 adapter 來源綁定、重送去重、未知恢復、拒絕條件 |
| `tests/modules/analytics/test_ux5_improvement_handoff_http.py`（13） | 全套通過 | N01 步驟 4 HTTP 邊界、授權、版本衝突、客戶端偽造欄位拒絕 |
| `tests/modules/analytics/test_ux5_ledger_source_cutoff.py`（11） | 全套通過 | N01 步驟 2 財務來源截止時間、缺證隔離、重送衝突 |
| `tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py`（26） | 全套通過 | N01 步驟 1 到期續約 S05 判定衝突與退款前歷史快照（`_renewal`） |
| `tests/modules/analytics/test_ux5_sample_source_identity.py`（6） | 全套通過 | 樣本來源識別／版本／時間驗證 |
| `tests/modules/analytics/test_ux5_snapshot_consistency.py`（5） | 全套通過 | 同 `as_of` 重放一致、缺成本歸零阻斷、微秒時區正規化 |
| `tests/modules/analytics/test_ux5_source_cutoff.py`（7） | 全套通過 | 截止後證據拒納、歷史早期引用保留、群組缺證停算 |
| `tests/modules/analytics/*.test.mjs`（15 檔） | **未於本輪重跑** | S21.4 前端元件互動（篩選、雙期比較、缺口清單、返回恢復、捲動、草稿、成本守恆／分頁／時間／十進位、改善交辦 UI/HTTP/重掛） |

G12a 至 G12c 重用 M13 測試的案件、通知、結案與年度回顧準備步驟（`qa/test_ux_v4_service.py`、`tests/modules/service_cases/test_ux5_service_subflow_behavior.py`），未修改這些檔案。

## 6. 退修與驗收對照（依 `AI_COLLABORATION_GUIDE.md` §0.7）

### 6.1 獨審 F1 至 F5

舊版指 `94b5cefb`，修正版指 `acf1f766`。舊版在模擬修正後的行為見獨審退回紀錄。

| Finding | 修改位置 | 舊版重現 → 修正版結果 | 證據 | 未驗與限制 |
| --- | --- | --- | --- | --- |
| **F1** 產品修好後不會轉綠 | G5、G10、G11a 測試；G4、G13 改記 §4.2 | 舊版 G4、G5、G10、G11、G13 在模擬修正後仍不轉綠 → G5a 至 G5c、G10a、G10b、G11a 皆 `XPASS(strict)` | §4.3 | G4、G13a、G13b 等契約確定後才能寫測試 |
| **F2** 一項綁多個條件 | G5、G6、G9、G10、G11、G12 拆開 | 舊版只修一半仍 `XFAIL` 或過早 `XPASS` → 每項單獨啟用時只有該項 `XPASS` | §4.3 | 無 |
| **F3** 只比對名稱 | G2、G3、G6a、G8、G12a 至 G12c 改驗數值、來源與分母 | 舊版加空欄位即 `XPASS` → 空欄位與錯誤內容都維持 `XFAIL` | §4.3 | 名稱為暫定，見 §4.1；留存改記 G12d |
| **F4** 與既有斷言衝突 | 步驟 4 測試明確注入空 ports；§4.4 列出其餘衝突 | 舊版步驟 4 在接線後失敗 → 完整模擬下通過 | §4.3、§4.4 | G1 門檻範圍待 Supervisor 裁定 |
| **F5** 文件未同步 | 本文件全文 | 不適用（文件核對） | §1、§3、§4、§6 | 無 |

### 6.2 驗收項

| 驗收項 | 依據 | 結果 | 未驗項與具體限制 |
| --- | --- | --- | --- |
| 1. 五步驟與 E01、E02 對應測試或缺口紀錄 | §3、§4.0、§4.2 | 完成：27 項測試，加 5 項無測試的缺口紀錄 | 5 項缺口紀錄沒有自動轉綠機制，須人工追蹤 |
| 2. 既有測試直接引用、不重複撰寫 | §5 | 完成 | 15 支 `.test.mjs` 本輪未重跑 |
| 3. 從正式 HTTP 或服務入口操作，核對版本與來源，不直接改寫儲存 | 測試檔 | 完成。合成成本清冊、名單來源與對帳單經各模組的測試替身注入 | `SyntheticWorldCostStatementPort`、`_SyntheticImprovementPort` 是替身 |
| 4. 全名單含成功、拒絕、未接觸、流失，退款與未接通留分母 | `test_n01_step1_...`、`test_e01_...` | 通過；分類與歷史缺口記為 G6a 至 G6c、G7 | 原價續約待 `UX5-ATTRIBUTION` |
| 5. 樣本不足或未成熟只供觀察、不排名 | `test_e01_...` | 通過；續約門檻記為 G1 | S05 正式門檻未核定 |
| 6. 缺成本或客戶實績時顯示缺口，不補零、不用合成值 | `test_e02_...` | 成本部分通過；客戶實績記為 G2，派工記為 G4 | 正式成本與客戶實績來源未接通 |
| 7. 新來源到達後更新，預測與已實現分開，不重複計入 | `test_e02_...`、`test_n01_step2_and_step3_...` | 更新與重送通過；預測記為 G3，退款沖回記為 G14 | 預測來源與分攤政策未核定 |
| 8. 改善交接只委派既有模組，重送不重複建立 | `test_n01_step4_...` | 通過；缺口 G10a、G10b、G11a、G11b | 預設宿主沒有真實 M10、M13 目標 |
| 9. 越權與過期版本遭拒 | `test_n01_step1_...`、`test_n01_step2_and_step3_...`、`test_n01_step4_...` | 通過（400、401、403、409、412） | PostgreSQL 並行競爭未測 |
| 10. 已符合案例零略過，缺口以限定 `AssertionError` 的 `strict xfail` 另計 | §1.1、§1.2、§4.3 | 6 passed、21 xfailed、0 skipped；`--runxfail` 21 項全為 `SpecGap` | 暫定名稱與正式契約不同時不會自動轉綠；5 項無測試的缺口不在 `xfail` 內 |
| 11. analytics 全套與 `qa/test_ux_v4_analytics.py` 退出 0 | §1.1 命令 1、3 | 通過 | 無 |
| 12. 文件列版本、命令與對照表 | 本文件 | 完成 | 無 |
| 13. 差異僅兩檔、同版 CI、獨立審查 | `git diff --name-only origin/dev...HEAD` | 差異僅兩檔 | 同版 CI 與獨審在交接後取得，以 PR #548 為準 |

## 7. 模擬範圍、未驗項目與接回母卡 `UX5-KPI`

- **模擬與測試替身範圍**：
  - 所有顧客、付款、發票、成本清冊、門檻值（`maturity_days=7/10`、`minimum_sample=3`）、觀察期與改善目標均為明確合成資料，不代表公司已核定之正式門檻、分攤口徑或觀察期。
  - `test_e02_...` 與 `test_gap_g14_...` 顯式注入 `SyntheticWorldCostStatementPort`，係因 `module_facts.py:361` 目前僅對該測試替身設置 `policy_approved=True` 且預設宿主 `http.py` 未注入任何 `CostStatementPort`。
  - `test_n01_step4_...` 與 G10a、G10b 使用記憶體替身 `_SyntheticImprovementPort` 驗證 `ImprovementHandoff` 委派契約，不等同真實 M10/M13 持久化工作建立。
- **未驗項目**：
  - **跨模組正式上游**：`UX5-ATTRIBUTION`、`UX5-SERVICE`、`UX5-LEDGER`、`UX5-BONUS` 之正式實作與事件接線。
  - **跨程序持久化**：PostgreSQL 儲存與交易原子性、跨程序重啟後之成本版本與改善交辦一致性。
  - **瀏覽器 E2E**：S21.4 畫面算繪、真實點擊與截圖驗收（本 VM 依限制不啟動 dev server／Playwright）。
  - **政策與外部驗收**：正式成本提供端、共同成本分攤口徑、觀察期長度、授權客戶實績來源與 `policy_state` 核定。
- **接回母卡 `UX5-KPI`**：
  - 合併後將 §4 的 26 項缺口（21 項有測試、5 項只有紀錄）接回 `UX5-KPI` 的 W01–W06 工作項，由 Supervisor 依相依順序排程產品修正：
    - **W01、W02**（口徑、分母與歷史快照）：G1、G5a 至 G5c、G6a 至 G6c、G7、G9a 至 G9c。
    - **W03、W04**（成本、預測分離與退款沖回）：G2、G3、G8、G14，建議與 `UX5-LEDGER` 協調。
    - **W05、W06**（改善交接、品質指標與比較）：G4、G10a、G10b、G11a、G11b、G12a 至 G12d、G13a、G13b，建議與 `UX5-SERVICE` 及契約負責人協調。
  - 母卡 `UX5-KPI` 的五項既有相依（`UX5-FOUNDATION`、`UX5-ATTRIBUTION`、`UX5-SERVICE`、`UX5-LEDGER`、`UX5-BONUS`）、S21.4 畫面及全部正式驗收保留不變。
