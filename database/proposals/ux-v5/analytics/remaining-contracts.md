# UX5-KPI-DEV-29 共享契約與宿主接回提案

原卡為 `UX5-KPI`。本次交付 [十檔補丁](remaining-contracts.patch) 與 [模組交接契約](improvement-handoff-contract.json)。基準為 `dev@d19c46b186d32c8309926b79bd62725393971951`，含 DEV-28 合併 `cd2aae3afd514c33dc0ace52c0a6bfc90af3cece`。正式宿主、公開契約與生成物仍由原唯一寫入者接回。模組預設沿用 v4。

## 1. 變更與相容性

| 唯一寫入者的接回位置 | 與已發布版的差異 |
| --- | --- |
| API steward，`api/build_contracts.py` | 13 → 17 個指標，加入客訴、一次解決、義務完成及留存。概覽與下鑽新增三項選填篩選，概覽可帶 `handoff`。明細增加 outcome/context，帳務增加直接與共用成本、核定狀態、客戶實績與獨立預測。登錄 4 個 POST、兩期證據、工作摘要及只查回標頭。 |
| 授權 steward，`config/rbac-matrix.csv` | 4 列 M14 路由權限按 tenant_and_scope。模組另逐筆核對指標明細權、財務權及工作歸屬，目標端核對承辦人及寫入權。 |
| 平台宿主，`apps/api/src/longhao_platform/http.py` | 既有 `create_app(runtime, *, analytics_bindings=...)` 同時配置 ModuleFacts、AnalyticsService 的 UX5_EXTENDED_POLICY 與 app.state.analytics_bindings。不傳供應端時沒有工作清單、版本或寫入能力。 |
| QA steward，`qa/test_ux_v4_analytics.py` | 宿主切換後核對 ALL_DEFINITIONS 的 17 個指標，保留來源、期間、公式與授權原件的檢查。 |
| DEV-28 工具維護者，`tools/ux5-kpi-evidence/run_kpi.py` | compare_control 用 preview 所回母體摘要與規則版本組裝原工作，保留異長期間反例。 |
| 同一工具維護者，`tools/ux5-kpi-evidence/test_kpi.mjs` | 使用現行 HTTP port。所有 POST 一律帶 Idempotency-Key，移除舊標頭選項。 |
| 來源測試持有者，`tests/modules/analytics/test_ux5_{ledger_source_cutoff,sample_source_identity,source_cutoff}.py` | 測試注入的時鐘與合成 adapter 接受宿主傳入的 policy。對照的直接呼叫使用同一份 UX5_EXTENDED_POLICY，保留原數值與完整物件比對。 |
| DEV-25 行為測試持有者，`tests/modules/analytics/test_ux5_analytics_subflow_behavior.py` | 兩個時鐘替身傳遞宿主設定，改善核對、提交與重播皆使用必要標頭。過期新鍵在 v4 不接觸目標端，在擴充版只增加一次 lookup，兩版都不新增工作。保留 strict xfail，由持有者依正式接回版檢查。 |

公開 v4 對物件欄位與陣列上限有限制。接回時須一起產生及核對 `api/openapi.yaml`、`api/operation-catalog.json`、`api/schema-index.json`、`mocks/fixtures.json`，再讓宿主採用擴充契約。舊版僅保存純量的工作不得推算或回填新摘要。既有歷史觀察測試仍以原政策與原斷言執行，契約切換時由持有者核對，不能將嚴格 xfail 算成通過。

## 2. 暫定名稱與待治理核定項目

本提案沿用 DEV-25 §4.1 暫定名稱，正式核定前均維持 `draft` / `TBD`，不得視為公司已核准政策：

| 缺口 | 政策／契約項 | 目前模組預設行為（`DEFAULT_POLICY`） | 核定後調整方式 |
| --- | --- | --- | --- |
| **G1** | `S05` 的 `minimum_sample` 是否適用於全部到期權益 | `renewal_minimum_sample_scope="none"`（保留既有 `qa/test_ux_v4_analytics.py` 與 `test_ux5_renewal_cohort_conflicts.py` 斷言） | 裁定後切換為 `"all_expiring"` 或 `"assigned_only"`，並同步設定 `renewal_missing_rule_behavior`（`"fail_closed"`／`"unthresholded"`） |
| **G6c** | 原價續約的比較價格基準 | `renewal_list_price_reference="offer_amount"` | 若有獨立核定價目表，改由正式報價來源提供 |
| **G8** | AI、資料、人工三類成本歸屬（直接 vs 共用） | `CostClassificationPolicy(approved=False, direct={fulfilment, labor}, shared={shared_research, ai, data})` | 治理核定後更新分類並將 `approved=True` |
| **G12d** | 留存母體與觀察期天數 | `retention_window_days=90, retention_policy_approved=False`（回 `unavailable` 與治理缺口） | 核定後設為正式天數並將 `retention_policy_approved=True` |
| **G13b** | `AnalyticsEconomics.policy_state` 核定狀態 | 預設固定 `"TBD"`；`mock_reconciliation` 永遠 `"TBD"` | 僅當 `module_data`、`economics_policy_state="approved"`、`cost_classification.approved=True` 且正式 `CostStatementPort` 具備核定政策時回 `"approved"` |

## 3. 正式接線與其他模組交接清單

### 3.1 宿主注入與來源責任

在 `modules.analytics.http.AnalyticsBindings` 注入既有 ports，由平台組裝。未授權、身分不合或讀取失敗時，不得使用測試資料填補。

- `access(principal)` 提供同租戶與同操作者的 HandoffAccess。工作 ID 最多 100 筆，逐筆呼叫 `work.read` 後只回工作編號、指標與觀察期間。兩個可空版本分別由改善、派補承接端授權，缺版本仍可獨立回讀已授權工作。
- `improvements` 由 M10、M13、M06、M14 各自提供 CommandPort，`data_gaps` 另含 M02，使用 DataGapCommandPort。各端都實作 lookup、execute，執行端須同筆交易完成版本檢查、原鍵與摘要去重、工作、稽核與 outbox。查無原鍵且為查回請求時只回 unknown。
- `work` 由承接模組提供 ImprovementWorkPort，按 principal 與 work_id 讀原工作。execute 時保存 command.source 的完整 selection、population_digest、指標與來源版本、規則版本、基準值與分子分母、單位，以及 command.request 的責任人、目標與觀察期。不得接受 compare 提交的母體或來源。
- `costs` 接正式清冊與佣金，`customer_results` 限 internal_business_analysis 用途，`forecast` 接獨立固定報價預測，`annual_receipts` 接年度回顧回條。各自傳入 ModuleFacts 對應的唯讀來源。

### 3.2 跨卡片測試與提供端

- **`tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py`（由 `SUBSCRIPTION` 持有，本卡未改）**：若 Governance 裁定 G1 採 `renewal_minimum_sample_scope="all_expiring"`，需由 `SUBSCRIPTION` 與 KPI steward 協調更新該檔 42 例低於 `minimum_sample` 的到期測試與 `qa/test_ux_v4_analytics.py:571`。
- **上游正式來源卡**：`UX5-ATTRIBUTION`（歸屬與原價續約／實際成交價）、`UX5-SERVICE`（服務品質／履約工時費率）、`UX5-LEDGER`（正式成本清冊／認列沖回）、`UX5-BONUS`（佣金成本）、`UX5-MEMBER`（已驗證客戶實績與幣別）、`UX5-PRICING`（獨立預測與幣別）。
- **M13 年度回顧義務更正時間戳與收件證據需求（`UX5-SERVICE`，G12c）**：
  - **收件表示與摘要驗證契約（R12）**：M13 `receive_annual_review_due` 對 `event_id`、`contract_id`、`obligation_id`、`cycle_id` 以 `require_uuid` 正規化並以 `_parse_time` 解析 `due_at`，但 `InboxReceipt.payload_sha256` 與 `IdempotencyReceipt.request_sha256` 保留原本文 `canonical_hash(request)` 且不保存原始字串；當呼叫端傳入非小寫／非標準格式 UUID 或超過 9 位等值小數秒時，M14 無法由回條反推原始字串。請 `UX5-SERVICE` 透過唯讀 `AnnualReviewReceiptPort.read(tenant, event_id, raw_payload_sha256)` 提供 `AnnualReviewReceiptEvidence`（含 `tenant`、`event_id`、`recorded_at`、`source_version`、`raw_payload_sha256`），並擇一或同時提供：(1) `raw_request`（精確原始 6 鍵 JSON 物件，可逐字重算並核對 `raw_payload_sha256` 且無次微秒非零截斷），或 (2) `canonical_version="m13-annual-review-canonical-v1"` 與 `canonical_sha256`（由 `domain.canonical_annual_review_digest_v1` 以四組小寫標準 UUID、UTC 微秒 `Z` 時間及正整數 `source_version` 計算並綁定 `raw_payload_sha256`；兩者皆提供時須同時通過）。M14 對每個 `(tenant, event_id)`（涵蓋開案、更正與重送，絕不跨不同 `event_id` 混同比較）強制核對 `inbox.payload_sha256` 與所有成功 `receive_annual_review_due` `idempotency.request_sha256` 完全一致且嚴格符合 64 字元小寫 hex `[0-9a-f]{64}`。宿主於 `apps/api/src/longhao_platform/http.py` 注入 `ModuleFacts(..., annual_review_receipt_source=...)`；未提供或 `read(...)` 回 `None` 時不放寬核對、不猜測——非標準表示維持 `OBLIGATION_CORRECTION_GAP`／`unavailable`，僅可由既有 M13 收據直接確證之標準表示仍通過 `_obligation_digest_matches` 確定性驗證；而查詢失敗、跨租戶、逾期（`recorded_at > as_of`）、超界時間（UTC 轉換 `OverflowError`）或竄改證據時一律立即 fail-closed，絕不回退。
  - **更正時間戳**：當後續異動覆寫 `ServiceCase.updated_at` 時，M13 目前未在 `AnnualReview.corrections` 保存第二份獨立的 mutating `applied_at`（`audit_events.recorded_at` 與 `idempotency.completed_at` 係於 `mutate` 後重新取時），因此 M14 對落於 `[inbox.applied_at, min(audit/idem/later_version))` 的歷史截止點採 fail-closed（`OBLIGATION_CORRECTION_GAP`）；若需在慢稽核視窗且後續已有異動時仍無歧義還原歷史分母，請 `UX5-SERVICE` 於 `AnnualReview.corrections` 持久化 mutating `applied_at`（或發出 `contract.annual_review_corrected` outbox 事件／於回應帶出 `applied_at`）。

### 3.3 呼叫端

`apps/admin/src/screens/operations.tsx` 的 FunnelScreen、SalesFunnel 及 `screens/finance.tsx` 的營收入口沿用授權 fetcher。AnalyticsWorkbench 依概覽建立同一組 HTTP ports。只讀時只建立 reader。改善核對與送出沿用來源、服務、規則篩選，財務派補與比較的帳務明示採整期。只有 POST submit、dispatch 接受單一 `Analytics-Lookup-Only: true`。未知保留原本文、原鍵及舊版號，送出按鈕不會充當查回。沒有新交易路由，也不把請求寫進網址或瀏覽器持久儲存。

## 4. 原生工作樹驗證

在已包含本卡模組提交的乾淨隔離工作樹執行。使用相同 Python 環境、Admin 依賴和 DEV-28 記載的離線依賴。保留未交接原稿。若僅取稀疏路徑，須包含 project 清單、tests/modules/audit 及 tests/modules/service_cases。

```sh
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
patch=database/proposals/ux-v5/analytics/remaining-contracts.patch
git apply --check "$patch"
git apply "$patch"
python api/build_contracts.py
python scripts/validate_contracts.py
python -B tools/ux5-kpi-evidence/run_kpi.py --sources --component
python -m pytest -q --tb=short qa/test_ux_v4_analytics.py tests/modules/analytics/test_ux5_improvement_handoff_http.py
git apply --reverse --check "$patch"
```

驗證結果與未驗範圍見 [DEV-29 差異表 §6](../../../../tests/modules/analytics/ux5-remaining-product-gaps.md)。採用補丁後，歷史嚴格 xfail 可能轉為 XPASS，例如已產生的 G11b 公開契約。由持有者逐項記錄實跑與確認正式切換條件。正式 PG、外部來源、畫面與母卡 acceptance 仍待相同驗收 SHA。
