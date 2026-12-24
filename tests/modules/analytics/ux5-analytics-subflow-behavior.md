# UX5-KPI-DEV-25｜UC-21-H 同口徑經營分析、來源下鑽與改善驗證逐案行為驗證與缺口對照

UC-21-H 的 **N01（步驟 1 至 5）、E01、E02** 均已對應實際測試識別碼或可重現的缺口紀錄，但產品**尚未完整符合 UC-21-H**。[test_ux5_analytics_subflow_behavior.py](test_ux5_analytics_subflow_behavior.py) 新增 **20 項測試**：**6 項通過、14 項缺口（G1 至 G14）、0 項失敗、0 項略過**。缺口以限定 `SpecGap(AssertionError)` 的 `strict xfail` 標示並另計，不算通過。

最需要先處理的缺口如下：

- **G14**（需修改）：M14 已確認並過帳之 `earned_reversal_amount` 退款沖回未從 `AnalyticsService.economics()` 的已認列收入與淨貢獻扣除，導致全體與 `standard_advisory` 淨貢獻雙雙高估 `100.00` TWD。
- **G1**（需修改）：`ModuleFacts._renewal()` 未設定 `Sample.minimum_sample`，導致 S05 到期續約率在僅 1 筆樣本（低於合成規則門檻 3 筆）時仍回傳 `complete`／`"0"`，未擋下能力比較。
- **G7**（需修改）：`ModuleFacts._assigned()` 只讀取 `conversions` 當下 `decision_status`，轉換於成熟後遭退款沖回時，查詢退款前歷史 `as_of` 會遺失當時已核准的轉換。
- **G11**（缺／需修改）：預設宿主 `http.py` 未注入任何 `improvement_ports`（預設回傳 `not_connected`），且中央 `api/openapi.yaml` 尚未登錄 `/api/v1/analytics/improvements/*` 路徑。
- **G2 / G3**（缺）：分析讀取模型缺客戶已實現投資績效／可信度欄位（與 pool 績效區隔），且 `AnalyticsEconomics` 缺預測／預期貢獻欄位與已實現口徑分離。

本卡接回 [UX5-KPI](../../../project/ux-v5-workpackets/UX5-KPI.md) 第 4 節 UC-21-H、第 5 節特別驗收及 W01 至 W06。差異僅新增本說明文件與 `test_ux5_analytics_subflow_behavior.py` 兩檔，未修改產品程式、既有測試、共用契約產生檔、`events/registry.json` 或 `ci.yml`。

## 1. 版本、環境與實跑結果

| 項目 | 值 |
| --- | --- |
| 分支 | `antigravity2/ux5-kpi-dev-25` |
| 開工基準 | `b799d46aef3394e50c0016e3355b88009b116f8a`（已含 `34f2011683ef9021d52144928b956b812893b918` UX5-KPI-DEV-24 與 `#358`） |
| `origin/dev` 檢查點 | `b6e802fe55aaae57e93d9c9aae2c5d161d998947`（僅含 PR #535，未影響 `analytics`） |
| 測試實跑版 SHA | `a9968f61825fe8ffcb6c23cc4d4d895e983e8d13`（含 `4f2741bf`、`30952fe6`、`3c2b6f96` 與本輪測試補齊） |
| 候選 SHA | 測試實跑版之後僅新增本文；最終完整 SHA 見 `ai-status.sh show UX5-KPI-DEV-25` 與交接紀錄 |
| 執行環境 | Python `3.12.3`、倉庫 `.venv`、Linux VM（不連 PostgreSQL、記憶體儲存、合成身分與合成測資） |
| 推送狀態 | 本環境無 GitHub 推送憑證，依 Task Brief 第 8 點未執行 `git push`；請 Supervisor 安排 `Claude2` 沿同分支核對推送並改派未參與實作與推送的獨立審查者 |

### 1.1 前景實跑命令與退出碼

```bash
export PYTHONPATH=.:apps/api/src
PY=.venv/bin/python

# 1. 新增子流程行為驗證
$PY -m pytest -q -rs tests/modules/analytics/test_ux5_analytics_subflow_behavior.py
# 2. 缺口重現（全部須嚴格失敗於 SpecGap，預期退出 1）
$PY -m pytest -q --runxfail --tb=line tests/modules/analytics/test_ux5_analytics_subflow_behavior.py -k gap
# 3. analytics 目錄 Python 全套
$PY -m pytest -q -rs tests/modules/analytics
# 4. UX v4 基線分析驗證
$PY -m pytest -q -rs qa/test_ux_v4_analytics.py
# 5. 儲存測試登錄檢查
$PY -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
# 6. 文件、公開倉庫安全與空白檢查
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git diff --check origin/dev...HEAD
```

| 命令 | 退出碼 | 通過 | 缺口（`strict xfail`） | 失敗 | 略過 | 耗時／備註 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `test_ux5_analytics_subflow_behavior.py`（獨立全跑） | 0 | 6 | 14 | 0 | 0 | `127.91s` |
| `test_ux5_analytics_subflow_behavior.py -k gap --runxfail --tb=line` | 1 | 0 | 0 | 14（全為 `SpecGap`） | 0 | `223.69s`（`6 deselected`） |
| `tests/modules/analytics`（Python 全套） | 0 | 327 | 14 | 0 | 0 | `790.57s`（含本檔 6 過 + 14 xfail） |
| `qa/test_ux_v4_analytics.py` | 0 | 22 | 0 | 0 | 0 | `167.67s` |
| `test_ci_integration.py -k covers_all_storage` | 0 | 1 | 0 | 0 | 0 | `9.76s`（`45 deselected`；本檔未列入未登錄清單） |
| `scripts/validate_docs.py` | 0 | — | — | — | — | `PASS documentation: 14 parallel modules, 240 API operations traced, 224 acceptance cases, 182 trace rows` |
| `scripts/check_public_repository.py` | 0 | — | — | — | — | `PASS targeted public-repository checks: 2297 files` |
| `git diff --check origin/dev...HEAD` | 0 | — | — | — | — | 無空白或衝突標記問題 |

> 只有 `SpecGap` 會被 `@product_gap` 計入 `xfail`。任何 fixture／匯入／準備步驟錯誤，或缺口修正後意外通過（`XPASS`），均會使測試套組失敗。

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

1. **N01 步驟 4**：舊表稱「不在本 feature 範圍」；主線已於 `DEV-18`～`DEV-22` 實作來源綁定 `ImprovementHandoff` 與 `/improvements/preview|submit`（但仍留有 G10、G11 缺口）。
2. **N01 步驟 1 與步驟 5（前端）**：主線已於 `DEV-6`/`DEV-7` 具備前端群組篩選與雙期並列，但後端仍忽略查詢前 `source/service/rule_version` 篩選（G5），且缺品質／客訴指標（G12）與改善觀察期比較端點／核定 `policy_state`（G13）。
3. **E02（成本清冊來源）**：舊表僅測 `mock_reconciliation`；主線 `DEV-24` 已導入 `CostStatementPort` 顯式注入與隔離，`module_data` 在無注入時保持 `unavailable` 而不回退合成數值。

## 3. UC-21-H 逐案／逐步對照表

狀態定義：**已符合**（通過之測試已證實）、**需修改**（已有功能但行為與規格不符）、**缺**（尚無該功能或欄位）、**未驗**（受上游模組／環境／政策未核定限制）。

| 流程／步驟 | 對應測試識別碼（新測／引用既有） | 已符合 | 需修改 | 缺 | 未驗 |
| --- | --- | --- | --- | --- | --- |
| **N01 步驟 1**（選來源、服務、規則版本、期間與成熟 cohort；全名單含成功、拒絕、未接觸、原價續約、流失） | 新：`test_n01_step1_full_population_keeps_success_refused_uncontacted_unreachable_churn_and_refund_in_denominator`（行 1077）<br>引用：`qa/test_ux_v4_analytics.py::test_m10_generation_uses_assigned_cohort_and_maturity_cutoff`、`test_ux5_renewal_cohort_conflicts.py`（26 項） | 同成熟 S01 六態母體（含核准後退款、拒絕、未接通、申辦失敗、未接觸、已聯絡）全數留分母（`denominator=6`），下鑽含 `source_generation`/`source_assignment` 與版本；401/403/400 邊界生效 | G5、G7 | G6 | 正式 `UX5-ATTRIBUTION` 產出與原價續約完整實機資料；S21.4 瀏覽器操作 |
| **N01 步驟 2**（分列固定收入、收現、退款、直接成本及共用分攤；預測與已實現分開） | 新：`test_n01_step2_and_step3_drill_down_cross_checks_cases_costs_and_isolation`（行 1195）<br>引用：`qa/test_ux_v4_analytics.py::test_three_service_chains_conserve_one_replayed_shared_research_cost`、`test_module_three_chain_postings_reconcile_to_one_cost_statement`、`test_ux5_ledger_source_cutoff.py` | 財務角色分列應收／收現／認列／退款／缺口（`refund` webhook 重送不重複計入 `refunded="100"`），五類成本守恆；`service-supervisor` 讀 `/service-economics` 回 403 | G14 | G3、G8 | 正式成本提供端與分攤政策核定（`UX5-LEDGER`、`UX5-BONUS`） |
| **N01 步驟 3**（從差異下鑽具體案件及成本，檢查名單分配、需求、缺口，不直接認定業務能力） | 新：`test_n01_step2_and_step3_drill_down_cross_checks_cases_costs_and_isolation`（行 1195）<br>引用：`qa/test_ux_v4_analytics.py::test_all_thirteen_have_period_formula_source_version_and_authorized_reference`、`test_ux5_snapshot_consistency.py`、`test_ux5_sample_source_identity.py` | 摘要與下鑽共用 `period`/`metric_version`/`source_version`，跨角色權限隔離（財務不可下鑽 CRM、服務不可讀經濟明細），且全程零寫入（M10/M13/M14/audit/outbox 不變） | — | G9 | 正式 `UX5-SERVICE` 履約工時費率與跨模組案件連結頁面 |
| **N01 步驟 4**（建立連既有模組的改善措施與觀察期，各自有責任人） | 新：`test_n01_step4_real_module_facts_improvement_handoff_delegates_idempotently_and_rejects_unauthorized_or_stale`（行 1371）<br>引用：`test_ux5_improvement_handoff.py`（10 項）、`test_ux5_improvement_handoff_http.py`（13 項） | 真實 `ModuleFacts` 成熟群組可 `preview`/`submit` 並透過合成 target port 委派 `M10` 一次；同鍵重送只建立一筆；預設未接線回 `not_connected`；未授權角色 403、過期 `expected_version` 409、M10 規則過期 ETag 412、來源變動 409 均遭拒 | G11（預設宿主未接線） | G10、G11（OpenAPI 未登錄） | 正式 M10/M13 target port 實作、核定觀察期天數與 `UX5-SERVICE`/`UX5-ATTRIBUTION` 接線 |
| **N01 步驟 5**（成熟後比較同口徑結果與品質：留存、客訴、退款、淨貢獻） | 新：`test_n01_step5_post_maturity_two_period_like_for_like_comparison_at_shared_as_of`（行 1546）<br>引用：`test_ux5_source_cutoff.py`（7 項）、`test_ux5_dataset_version.py`（3 項） | 雙期在單一 `as_of` 與 `Asia/Taipei` 半開期間及相同 `metric_version`/`source_version` 下各自獨立、加入後期資料不污染基期 | G13（`policy_state` 硬寫 `TBD`） | G12、G13（無比較端點） | `UX5-SERVICE` 客訴／一次解決／重開／義務完成率正式來源；核定淨貢獻政策 |
| **E01**（分母不成熟／樣本不足 → 僅供觀察，停用能力排名，不刪失敗名單） | 新：`test_e01_partial_maturity_is_observation_only_and_retains_full_cohort_until_mature`（行 336）<br>引用：`qa/test_ux_v4_analytics.py::test_grouped_cohorts_and_duration_keep_unmatched_or_pending_separate` | S01 部分成熟（`partial`：觀測 6、待 3、分母 3）保留拒絕／未接通並擋下 `improvements/preview`（409）；S02（`maturity_days=10, minimum_sample=3`）於未成熟（`pending=1, denominator="0"`）及成熟仍低於門檻（`pending=0, denominator="1"`）皆維持 `unavailable`、保留失敗名單可下鑽並擋基線鎖定；回應無能力排名欄位且按字典序排列而非依轉換率排序 | G1 | — | S05 正式核定門檻值與觀察期；前端 S21.4 視覺化警示（未跑瀏覽器） |
| **E02**（缺正式成本或客戶實績 → 不可計算與缺口，不補零不fallback合成，新來源到達後更新且不重複計入） | 新：`test_e02_missing_official_cost_shows_unavailable_without_mock_fallback_and_recovers_without_double_count`（行 576）<br>引用：`test_ux5_authoritative_cost_statement.py`（29 項）、`test_ux5_cost_completeness.py`（4 項）、`test_ux5_cost_source_evidence.py`（6 項） | 預設宿主缺 `CostStatementPort` 時維持 `unavailable`、`total_cost/contribution=None`、`service_cost_per_customer` 為 `unavailable` 且不補零不 fallback `MOCK`；付款 webhook 重送不重複計入；新成本清冊到達後 `service-economics` 與 `service_cost_per_customer` 摘要／明細均更新為 `synthetic-e02-v1`（三鏈 `300.01`/`300`/`300`），舊 `as_of` 快照仍維持 `unavailable`；M14 repository/audit/outbox 零寫入 | G4、G14 | G2、G3 | 正式 M14 成本提供端與客戶授權實績來源（`UX5-LEDGER`、`UX5-BONUS`） |
| **負向與邊界**（未登入、越權、跨租戶標頭、過期版本／ETag） | 併於上述 N01 步驟 1、3、4 測試與 `test_ux5_improvement_handoff_http.py` | 401（無憑證）、403（`marketing`/`finance-operator`/`service-supervisor`/`member-a` 越權）、400（`X-Tenant-Id` 不信任標頭）、409（`VERSION_CONFLICT`／`IMPROVEMENT_SOURCE_CHANGED`）、412（M10 規則過期 ETag） | — | — | 跨程序 PostgreSQL 並行版本競爭 |

## 4. 缺口紀錄表（G1–G14）

單項重現命令模板（預期退出碼 1，皆停在 `SpecGap`）：

```bash
PYTHONPATH=.:apps/api/src .venv/bin/python \
  -m pytest -q --runxfail --tb=line tests/modules/analytics/test_ux5_analytics_subflow_behavior.py -k <TEST_NAME>
```

| 編號 | 類型 | 測試識別碼（省略 `test_`） | 實際 `SpecGap` 輸出（`--runxfail` 原文） | 規格要求 | 程式位置與建議修正範圍 |
| --- | --- | --- | --- | --- | --- |
| **G1** | 需修改 | `gap_g1_e01_renewal_rate_ignores_s05_minimum_sample_threshold` | `('complete', '0', '1', [])` | 續約率樣本不足 S05 `minimum_sample`（3 筆）時應回傳 `unavailable` 並帶缺口，停用比較 | `apps/api/src/modules/analytics/module_facts.py:746`（`_renewal` 建置 `Sample` 未帶 `minimum_sample`，對照 `_assigned:650`）；需補齊 S05 規則門檻傳遞與對應衝突處理 |
| **G2** | 缺 | `gap_g2_e02_customer_realized_performance_and_credibility_absent_from_analytics` | `{'metric_ids': ['audit_evidence_time', 'automatic_reconciliation_rate', 'eligible_match_rate', 'recommendation_acceptance_rate', 'refund_completion_time', 'renewal_rate', 'research_basis_completeness', 'rule_conversion_rate', 'same_source_upgrade_rate', 'service_cost_per_customer', 'signal_processing_time', 'unknown_resolution_time', 'valid_delivery_rate'], 'econ_keys': ['allocations', 'chains', 'close_state', 'consolidated', 'contribution', 'cost_totals', 'currency', 'entries', 'gaps', 'metric_version', 'mode', 'period', 'policy_state', 'state', 'total_cost']}` | E02 與步驟 2 要求區分客戶已實現投資績效與可信度，不得以 pool 績效代替 | `apps/api/src/modules/analytics/domain.py:41`、`service.py:199` 與 `api/openapi.yaml`；需先定授權投影契約（接 `UX5-MEMBER` 授權實績）再擴充 read model |
| **G3** | 缺 | `gap_g3_e02_expected_forecast_and_realized_contribution_not_separated` | `{'top_keys': ['allocations', 'chains', 'close_state', 'consolidated', 'contribution', 'cost_totals', 'currency', 'entries', 'gaps', 'metric_version', 'mode', 'period', 'policy_state', 'state', 'total_cost'], 'chain_keys': ['contribution', 'costs', 'flows', 'id', 'total_cost']}` | 步驟 2 與 §5 特別驗收要求預期／預測貢獻與已實現收入／淨貢獻分欄呈現，避免混淆獎金基準 | `apps/api/src/modules/analytics/service.py:262-283`、`api/openapi.yaml`；需新增預測欄位契約並維持與已認列帳務分離 |
| **G4** | 需修改 | `gap_g4_e02_data_gap_cannot_dispatch_owner_via_improvement_handoff` | `(409, 'IMPROVEMENT_SOURCE_CHANGED', ['尚缺完整成本清冊及可核對的同期有效服務戶。'])` | E02 成本資料缺失時應可派資料責任人補真實來源 | `apps/api/src/modules/analytics/improvement_handoff.py:18-23,130-132`（`preview` 阻擋非 `complete` 群組且 `OWNERS` 不含 `M14`）；需另設計資料缺口派工契約（不可混同成熟基線改善提案） |
| **G5** | 需修改 | `gap_g5_n01_step1_metrics_endpoint_ignores_pre_query_source_service_rule_filters` | `['S01／online@offer-2026.11／1／2026-12／初次接觸／合成來源批次', 'S02／online@offer-2026.11／1／2026-12／初次接觸／合成來源批次']` | 步驟 1 查詢前選取來源／服務／規則版本，後端應依條件篩選（不僅前端篩選） | `apps/api/src/modules/analytics/http.py:22-25`、`service.py:152`（未接受 `source`/`service`/`rule_version` 查詢參數）；需先由 API 負責人確認 OpenAPI |
| **G6** | 缺 | `gap_g6_n01_step1_full_list_does_not_classify_declined_uncontacted_full_price_churn` | `{'group_keys': ['denominator', 'gaps', 'key', 'numerator', 'observations', 'pending', 'state', 'value'], 'record_keys': ['at', 'denominator', 'group', 'id', 'numerator', 'sources', 'state'], 'distinct_states': [('0', '1', 'observed')]}` | 步驟 1 全名單須區分成功、拒絕、未接觸、未接通、原價續約與流失類別 | `apps/api/src/modules/analytics/module_facts.py:648-650`、`service.py:190-194`；需於 `Sample`/回應契約補分類維度（與 `denominator`/`state` 分離） |
| **G7** | 需修改 | `gap_g7_n01_step1_assigned_cohort_historical_snapshot_loses_pre_refund_approval` | `('0', '6', 'complete')` | 步驟 1 在退款沖回前的歷史 `as_of` 查詢同 cohort，應仍保留當時已核准的轉換（`numerator="1"`） | `apps/api/src/modules/analytics/module_facts.py:610-613`（`_assigned` 只檢查當下 `decision_status == "approved"`，未像 `_renewal:685-694` 回溯 outbox 歷史）；需比照 `_renewal` 實作歷史版本重建 |
| **G8** | 缺 | `gap_g8_n01_step2_economics_does_not_separate_direct_cost_from_shared_allocation` | `{'top_keys': ['allocations', 'chains', 'close_state', 'consolidated', 'contribution', 'cost_totals', 'currency', 'entries', 'gaps', 'metric_version', 'mode', 'period', 'policy_state', 'state', 'total_cost'], 'chain_keys': ['contribution', 'costs', 'flows', 'id', 'total_cost']}` | 步驟 2 需將直接履約成本與合理共同分攤分開列示 | `apps/api/src/modules/analytics/service.py:257-272`、`domain.py:169`；需在成本分類契約區分 `direct`／`shared` 歸屬並與財會核定口徑對齊 |
| **G9** | 缺 | `gap_g9_n01_step3_assigned_drill_records_omit_case_link_and_demand_context` | `{'links': [None, None, None, None, None, None, None, None, None, None, None, None], 'source_resources': ['source_assignment', 'source_generation']}` | 步驟 3 下鑽紀錄應連回具體案件，並提供需求／負責背景供主管檢查差異 | `apps/api/src/modules/analytics/module_facts.py:642-643`（`Evidence` 未附授權案件 `link` 與需求來源）；需於 `_assigned` 補 `link`（含 `link_roles`）與相關背景欄位 |
| **G10** | 需修改 | `gap_g10_n01_step4_improvement_handoff_rejects_research_and_finance_targets` | `{'research_basis_completeness': (422, 'IMPROVEMENT_INVALID'), 'automatic_reconciliation_rate': (422, 'IMPROVEMENT_INVALID')}` | 步驟 4 改善委派需涵蓋 UC-06/08 研究交付與 UC-15 對帳改善目標 | `apps/api/src/modules/analytics/improvement_handoff.py:18-23,31,63`（`OWNERS` 與 `Literal` 僅限 `M10`/`M13`）；需擴充目標模組清單與授權對應 |
| **G11** | 需修改／缺 | `gap_g11_n01_step4_default_host_has_no_wired_improvement_ports_and_unregistered_openapi` | `('not_connected', None, False)` | 步驟 4 預設宿主應接通實際目標 adapter，且 OpenAPI 須登錄改善路由 | `apps/api/src/modules/analytics/http.py:14-16`（`improvement_ports()` 預設回 `{}`）、`api/openapi.yaml`（無 `/analytics/improvements/submit`）；需宿主接線並經 steward 更新 OpenAPI |
| **G12** | 缺 | `gap_g12_n01_step5_complaint_and_service_quality_metrics_absent` | `{'metric_count': 13, 'metric_ids': ['audit_evidence_time', 'automatic_reconciliation_rate', 'eligible_match_rate', 'recommendation_acceptance_rate', 'refund_completion_time', 'renewal_rate', 'research_basis_completeness', 'rule_conversion_rate', 'same_source_upgrade_rate', 'service_cost_per_customer', 'signal_processing_time', 'unknown_resolution_time', 'valid_delivery_rate']}` | 步驟 5 與 W06 要求成熟後品質比較涵蓋客訴、一次解決／重開、完成義務與留存指標 | `apps/api/src/modules/analytics/domain.py:41-68`；需先等 `UX5-SERVICE` 提供權威事件來源後新增指標定義 |
| **G13** | 缺／需修改 | `gap_g13_n01_step5_no_improvement_observation_comparison_or_approved_policy_state` | `{'analytics_routes': ['/api/v1/analytics/improvements/preview', '/api/v1/analytics/improvements/submit', '/api/v1/analytics/metrics', '/api/v1/analytics/metrics/{metric_id}/records', '/api/v1/analytics/service-economics'], 'policy_state': 'TBD'}` | 步驟 5 需支援觀察期前後同口徑比較路由並具可配置之核定 `policy_state` | `apps/api/src/modules/analytics/http.py:19-57`、`service.py:274`（`policy_state` 硬寫 `"TBD"`）；需待政策核定後改由設定／治理狀態提供並設計比較端點 |
| **G14** | 需修改 | `gap_g14_e02_confirmed_earned_refund_reversal_not_deducted_from_recognized_or_contribution` | `{'consolidated_recognized': '104000', 'consolidated_refunded': '100', 'consolidated_contribution': '103099.99', 'standard_advisory_recognized': '34285.71', 'standard_advisory_contribution': '33985.71'}` | E02 與 §5 特別驗收要求已認列收入之退款沖回（M14 `earned_reversal_amount`，借方 `service_revenue` 已過帳）應反映於淨已認列收入與淨貢獻（預期全體 `102999.99`、`standard_advisory` `33885.71`） | `apps/api/src/modules/finance_control/service.py:1590-1597` 已過帳 `service_revenue` 沖回分錄，但 `apps/api/src/modules/analytics/module_facts.py:1037-1049` 未區分 `earned_reversal_amount`，且 `service.py:262,268` 直接以 `recognized - total_cost` 計算貢獻；需於 M14 讀取投影與 `economics()` 扣減已確認之已認列退款沖回（並避免重複扣除） |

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

## 6. 驗收項逐條對照（依 `AI_COLLABORATION_GUIDE.md` §0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 本輪結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 1. N01 五步驟與 E01、E02 皆對應測試 ID 或缺口紀錄 | `test_ux5_analytics_subflow_behavior.py`（20 項）與本文 §3、§4 | 本輪新增並補齊 E01/E02/N01 步驟 2-3 及 G14 → 6 passed、14 xfailed | §1.1、`a9968f61` | 無 |
| 2. 既有測試已涵蓋步驟直接引用不重複撰寫 | 本文 §5 列出 11 支既有 Python 檔與 `qa/test_ux_v4_analytics.py` | 不適用（盤點對照） | §5 | 15 支 `.test.mjs` 本輪未重跑 |
| 3. 從正式 HTTP／服務入口操作，核對結果／版本／來源識別，不直接改寫儲存 | `test_ux5_analytics_subflow_behavior.py` 經 `TestClient`、`AnalyticsService`、`POST /webhooks/*` 與 M14/M10 正式 consumer；唯讀快照核對 M10/M13/M14/audit/outbox 零寫入 | 6 passed | §1.1、`a9968f61` | `SyntheticWorldCostStatementPort` 與 `_SyntheticImprovementPort` 屬測試注入替身 |
| 4. 全名單含成功、拒絕、未接觸、流失且退款與未接通留分母 | `test_n01_step1_...`（6 態留分母）、`test_e01_...`（S01/S02 拒絕與未接通留分母） | 通過；缺口 G6、G7 另計 | §1.1 | 原價續約完整正式來源待 `UX5-ATTRIBUTION` |
| 5. 樣本不足或分母未成熟僅供觀察且不產生能力排名 | `test_e01_...`（S01 partial、S02 未成熟／低門檻皆不可鎖基線、無排名欄位、按字典序排序） | 通過；S05 門檻漏設記為 **G1** | §1.1 | S05 正式核定門檻尚未批准 |
| 6. 缺正式成本或客戶實績顯示不可計算與缺口，不補零不fallback合成 | `test_e02_...`（`unavailable`/`None`/不補零不fallback `MOCK`） | 通過；客戶實績缺口記為 **G2**、預測分離記為 **G3**、缺口派工記為 **G4** | §1.1 | 正式成本提供端與合法客戶實績未接通 |
| 7. 新來源到達後指標更新，預測與已實現分開，不重複計入收入或成本 | `test_e02_...`（`service_cost_per_customer` 與 `service-economics` 更新為 `synthetic-e02-v1`、付款重送不重算）、`test_n01_step2_and_step3_...`（退款重送不重算） | 通過；預測分離缺口 **G3**、已認列退款沖回未扣除記為 **G14** | §1.1 | 正式預測模型與核定分攤政策待定 |
| 8. 改善交接只委派既有模組且重送不重複建立工作 | `test_n01_step4_...`（`port.calls == ["lookup", "execute", "lookup"]`、`len(port.writes) == 1`） | 通過；缺口 **G10**、**G11** | §1.1 | 預設宿主未注入真實 M10/M13 target port |
| 9. 包含越權遭拒與過期版本遭拒負向案例 | `test_n01_step1_...`（401/403/400）、`test_n01_step2_and_step3_...`（403）、`test_n01_step4_...`（403/409/412） | 通過 | §1.1 | PostgreSQL 並行競態未測 |
| 10. 已符合案例通過零略過，產品缺口以限定 `AssertionError` 的 `strict xfail` 標示另計 | `SpecGap(AssertionError)` + `pytest.mark.xfail(strict=True, raises=SpecGap)` | 6 passed、14 xfailed、0 skipped；`--runxfail` 14 failed 全為 `SpecGap` | §1.1 | 無 |
| 11. `tests/modules/analytics` Python 全套與 `qa/test_ux_v4_analytics.py` 退出 0 | §1.1 | `tests/modules/analytics` 327 passed, 14 xfailed（退出 0）；`qa/test_ux_v4_analytics.py` 22 passed（退出 0） | §1.1 | 無 |
| 12. 文件列版本、命令、逐步對照表並區分已符合／需修改／缺／未驗 | 本文 §1–§7 | 完成 | 本文件 | 無 |
| 13. 差異僅含兩指定檔，同版 CI 通過並由未參與實作與推送者獨審 | `git diff --name-only origin/dev...HEAD`（僅 2 檔） | 本機完成；待 `Claude2` 推送開 PR、跑 CI 並由第三者獨審 | 待推送後於 PR 核對 | 本環境無 GitHub 推送憑證 |

## 7. 模擬範圍、未驗項目與接回母卡 `UX5-KPI`

- **模擬與測試替身範圍**：
  - 所有顧客、付款、發票、成本清冊、門檻值（`maturity_days=7/10`、`minimum_sample=3`）、觀察期與改善目標均為明確合成資料，不代表公司已核定之正式門檻、分攤口徑或觀察期。
  - `test_e02_...` 與 `test_gap_g14_...` 顯式注入 `SyntheticWorldCostStatementPort`，係因 `module_facts.py:361` 目前僅對該測試替身設置 `policy_approved=True` 且預設宿主 `http.py` 未注入任何 `CostStatementPort`。
  - `test_n01_step4_...` 使用記憶體替身 `_SyntheticImprovementPort` 驗證 `ImprovementHandoff` 委派契約，不等同真實 M10/M13 持久化工作建立。
- **未驗項目**：
  - **跨模組正式上游**：`UX5-ATTRIBUTION`、`UX5-SERVICE`、`UX5-LEDGER`、`UX5-BONUS` 之正式實作與事件接線。
  - **跨程序持久化**：PostgreSQL 儲存與交易原子性、跨程序重啟後之成本版本與改善交辦一致性。
  - **瀏覽器 E2E**：S21.4 畫面算繪、真實點擊與截圖驗收（本 VM 依限制不啟動 dev server／Playwright）。
  - **政策與外部驗收**：正式成本提供端、共同成本分攤口徑、觀察期長度、授權客戶實績來源與 `policy_state` 核定。
- **接回母卡 `UX5-KPI`**：
  - 合併後將 §4 的 **G1–G14** 接回 `UX5-KPI` 的 W01–W06 工作項，由 Supervisor 依相依順序排程產品修正：
    - **W01 / W02**（口徑、分母與歷史快照）：G1、G5、G6、G7、G9。
    - **W03 / W04**（成本、預測分離與退款沖回）：G2、G3、G8、G14（建議與 `UX5-LEDGER` 協調）。
    - **W05 / W06**（改善交辦、品質指標與觀察期比較）：G4、G10、G11、G12、G13（建議與 `UX5-SERVICE`、API steward 協調）。
  - 母卡 `UX5-KPI` 的五項既有相依（`UX5-FOUNDATION`、`UX5-ATTRIBUTION`、`UX5-SERVICE`、`UX5-LEDGER`、`UX5-BONUS`）、S21.4 畫面及全部正式驗收保留不變。
