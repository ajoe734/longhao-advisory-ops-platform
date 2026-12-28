# UX5-KPI-DEV-26 共享契約與組裝增量提案（Steward 交接）

> [!NOTE]
> 本提案屬 **local contract proposal**，不是已發布契約，也不得將提案副本驗證算成共享契約整合通過。
> 原母卡：`UX5-KPI`。本卡（`UX5-KPI-DEV-26`）不直接修改 `api/`、`config/rbac-matrix.csv`、`apps/api/src/longhao_platform/http.py`、`qa/test_ux_v4_analytics.py`、`test_ux5_renewal_cohort_conflicts.py`（由 `SUBSCRIPTION` 持有）或其他模組檔案。

## 1. 變更摘要與受影響檔案

對應補丁：[remaining-contracts.patch](remaining-contracts.patch)。

從倉庫根目錄執行：

```bash
git apply --check database/proposals/ux-v5/analytics/remaining-contracts.patch
```

補丁涵蓋四個共享檔案：

| 檔案 | 變更內容 | 對應缺口 |
| --- | --- | --- |
| `api/build_contracts.py` | 擴充 `METRIC_ID` 至 17 項與 `AnalyticsOverview.metrics.maxItems: 17`；`GET /analytics/metrics` 與 `GET /analytics/metrics/{metric_id}/records` 新增選填查詢參數 `source`、`service`、`rule_version`（`GET /analytics/service-economics` 不接收此三篩選，畫面明示維持全期間母體）；`AnalyticsRecord` 新增可空 `outcome`、`context`；`AnalyticsChainEconomics` 與 `AnalyticsEconomics` 新增可空 `direct_cost`、`shared_cost`；`AnalyticsEconomics` 新增含 `currency` 欄位的 `customer_results`、`forecast` 並將 `policy_state` 列舉擴充為 `['TBD', 'approved']`；新增 4 個 POST 操作 `/analytics/improvements/{preview,submit,compare}` 與 `/analytics/data-gaps/dispatch`（`AnalyticsDataGapRequest.scope` 支援 `metric`、`economics`、`customer_results`、`forecast`，並支援選填可空 `group`、`source`、`service`、`rule_version`，與前端可見群組、財務子缺口及篩選上下文一致），明確對齊 `api/build_contracts.py:1716` 必填 `Idempotency-Key` 標頭語意（`submit` / `dispatch` 本文 `idempotency_key` 選填，提供時須與標頭一致） | G2、G3、G4、G5a–c、G6a–c、G8、G9b–c、G10a–b、G11b、G12a–d、G13a–b |
| `config/rbac-matrix.csv` | 補齊 4 個 POST 操作的 RBAC 列（`M14`、`tenant_and_scope`、各操作對應授權範圍） | G4、G11b、G13a |
| `apps/api/src/longhao_platform/http.py` | 將宿主組裝的 `AnalyticsService` / `ModuleFacts` 切換至 `UX5_EXTENDED_POLICY`，啟用單一正式路徑上的擴充欄位與指標 | G2、G3、G6、G8、G9b–c、G12、G13b |
| `qa/test_ux_v4_analytics.py` | `test_all_thirteen_have_period_formula_source_version_and_authorized_reference` 的指標數量斷言自 `len(DEFINITIONS) == 13` 改為 `len(ALL_DEFINITIONS) == 17` | G12a–d |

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

### 3.1 預設宿主 Ports 接線（`apps/api/src/longhao_platform/http.py`）

本模組僅定義 Read/Command Ports，不自行建立其他模組寫入或預設 fallback：

- `cost_statement_source`（DEV-24）：待 `UX5-LEDGER`／`UX5-BONUS` 提供正式 M14 成本清冊 provider。
- `customer_result_source`（G2）：待 `UX5-MEMBER` 提供 `internal_business_analysis` 用途之授權客戶實績摘要（嚴禁回退模型池績效）。
- `forecast_source`（G3）：待 `UX5-PRICING` 提供獨立預測來源（嚴禁引用已認列帳務紀錄）。
- `annual_review_receipt_source`（G12c）：待 `UX5-SERVICE`（M13）提供唯讀 `AnnualReviewReceiptPort.read(tenant, event_id, raw_payload_sha256) -> AnnualReviewReceiptEvidence | None`，用於驗證 UUID 大小寫／格式或超過 9 位小數秒等不可由 `canonical_hash(request)` 反推之收件證據。未接線或 `read(...)` 回 `None` 時不放寬核對：非標準表示（非小寫標準 UUID、超過 9 位小數秒）維持 `unavailable`（`OBLIGATION_CORRECTION_GAP`）；僅可由既有 M13 收據直接確證之標準表示（小寫標準 UUID 與 ≤9 位 RFC3339 時間）仍走 `_obligation_digest_matches` 確定性驗證。若 `read(...)` 拋錯或回傳無效／跨租戶／竄改／逾期／超界時間證據，則立即 fail-closed，絕不回退至 `_obligation_digest_matches`。
- `improvement_ports`（G11a）：待 M10、M13、M06、M14 各模組提供授權持久化 `CommandPort`（`lookup` + `execute`）。
- `improvement_work_port`（G13a）：待目標模組提供授權唯讀 `ImprovementWorkPort.read(principal, work_id)`。
- `data_gap_ports`（G4）：待 M02、M06、M10、M13、M14 提供授權 `DataGapCommandPort`。

### 3.2 跨卡片測試檔案交接

- **`tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py`（由 `SUBSCRIPTION` 持有，本卡未改）**：若 Governance 裁定 G1 採 `renewal_minimum_sample_scope="all_expiring"`，需由 `SUBSCRIPTION` 與 KPI steward 協調更新該檔 42 例低於 `minimum_sample` 的到期測試與 `qa/test_ux_v4_analytics.py:571`。
- **`tests/modules/analytics/test_ux5_improvement_handoff_http.py`（本卡未改）**：當宿主正式接線 `improvement_ports`（G11a）後，`test_submit_without_target` 需改為顯式注入 `app.dependency_overrides[improvement_ports] = lambda: {}`；切換 `UX5_EXTENDED_POLICY` 後，該檔 4 個 POST 測試需補齊 `Idempotency-Key` 標頭，且 `test_source_version_changed_after_preview`（第 88–94 行）與 `tests/modules/analytics/test_ux5_improvement_handoff.py`（第 130、137–166、229–232 行）在 `lookup_first` 模式下須區分「已受理原鍵查回」與「無收據新鍵檢查過期」。
- **`tests/modules/analytics/ux5-improvement-http-port.test.mjs`（本卡未改）**：第 133–135 行鎖定兩參數 `createImprovementHttpPort(fetcher, target)` 的 `preview`/`submit` 不帶額外標頭；宿主切換至 `UX5_EXTENDED_POLICY` 時應改傳 `createImprovementHttpPort(fetcher, target, { sendIdempotencyHeader: true })` 並同時注入 `createDataGapHttpPort(fetcher, target)`。
- **上游正式來源卡**：`UX5-ATTRIBUTION`（歸屬與原價續約／實際成交價）、`UX5-SERVICE`（服務品質／履約工時費率）、`UX5-LEDGER`（正式成本清冊／認列沖回）、`UX5-BONUS`（佣金成本）、`UX5-MEMBER`（已驗證客戶實績與幣別）、`UX5-PRICING`（獨立預測與幣別）。
- **M13 年度回顧義務更正時間戳與收件證據需求（`UX5-SERVICE`，G12c）**：
  - **收件表示與摘要驗證契約（R12）**：M13 `receive_annual_review_due` 對 `event_id`、`contract_id`、`obligation_id`、`cycle_id` 以 `require_uuid` 正規化並以 `_parse_time` 解析 `due_at`，但 `InboxReceipt.payload_sha256` 與 `IdempotencyReceipt.request_sha256` 保留原本文 `canonical_hash(request)` 且不保存原始字串；當呼叫端傳入非小寫／非標準格式 UUID 或超過 9 位等值小數秒時，M14 無法由回條反推原始字串。請 `UX5-SERVICE` 透過唯讀 `AnnualReviewReceiptPort.read(tenant, event_id, raw_payload_sha256)` 提供 `AnnualReviewReceiptEvidence`（含 `tenant`、`event_id`、`recorded_at`、`source_version`、`raw_payload_sha256`），並擇一或同時提供：(1) `raw_request`（精確原始 6 鍵 JSON 物件，可逐字重算並核對 `raw_payload_sha256` 且無次微秒非零截斷），或 (2) `canonical_version="m13-annual-review-canonical-v1"` 與 `canonical_sha256`（由 `domain.canonical_annual_review_digest_v1` 以四組小寫標準 UUID、UTC 微秒 `Z` 時間及正整數 `source_version` 計算並綁定 `raw_payload_sha256`；兩者皆提供時須同時通過）。M14 對每個 `(tenant, event_id)`（涵蓋開案、更正與重送，絕不跨不同 `event_id` 混同比較）強制核對 `inbox.payload_sha256` 與所有成功 `receive_annual_review_due` `idempotency.request_sha256` 完全一致且嚴格符合 64 字元小寫 hex `[0-9a-f]{64}`。宿主於 `apps/api/src/longhao_platform/http.py` 注入 `ModuleFacts(..., annual_review_receipt_source=...)`；未提供或 `read(...)` 回 `None` 時不放寬核對、不猜測——非標準表示維持 `OBLIGATION_CORRECTION_GAP`／`unavailable`，僅可由既有 M13 收據直接確證之標準表示仍通過 `_obligation_digest_matches` 確定性驗證；而查詢失敗、跨租戶、逾期（`recorded_at > as_of`）、超界時間（UTC 轉換 `OverflowError`）或竄改證據時一律立即 fail-closed，絕不回退。
  - **更正時間戳**：當後續異動覆寫 `ServiceCase.updated_at` 時，M13 目前未在 `AnnualReview.corrections` 保存第二份獨立的 mutating `applied_at`（`audit_events.recorded_at` 與 `idempotency.completed_at` 係於 `mutate` 後重新取時），因此 M14 對落於 `[inbox.applied_at, min(audit/idem/later_version))` 的歷史截止點採 fail-closed（`OBLIGATION_CORRECTION_GAP`）；若需在慢稽核視窗且後續已有異動時仍無歧義還原歷史分母，請 `UX5-SERVICE` 於 `AnnualReview.corrections` 持久化 mutating `applied_at`（或發出 `contract.annual_review_corrected` outbox 事件／於回應帶出 `applied_at`）。

### 3.3 呼叫端同步範圍

本卡已同步 `apps/admin/src/features/analytics/` 全部相關元件（`AnalyticsWorkbench.tsx`、`AnalyticsComparison.tsx`、`AnalyticsDataGaps.tsx`、`AnalyticsImprovementHandoff.tsx`、`AnalyticsImprovementHttpPort.ts`、`AnalyticsImprovementSession.ts`、`analytics.css`）。共享 `apps/admin/src/screens/` 呼叫端維持原有 `fetcher` 介面相容，後續宿主接線時傳入：

- `improvementPort={createImprovementHttpPort(fetcher, improvementTarget, { sendIdempotencyHeader: true, works, listWorks })}`（`works`／`listWorks` 供成熟日後重返介面直接選取既有 `work_id` 進行觀察期比較，無須重新送出提案）
- `dataGapPort={createDataGapHttpPort(fetcher, dataGapTarget)}`（內建 `recover` 供承接版本變動時仍以原鍵原摘要查回，同時禁止以舊版本新增）

## 4. 暫存副本驗證方式（非正式整合通過）

```bash
PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
R=$(mktemp -d)
trap 'rm -rf "$R"' EXIT
cp -r api events mocks scripts "$R/"
mkdir -p "$R/config" "$R/apps/api/src/longhao_platform" "$R/qa"
cp config/rbac-matrix.csv "$R/config/"
cp apps/api/src/longhao_platform/http.py "$R/apps/api/src/longhao_platform/"
cp qa/test_ux_v4_analytics.py "$R/qa/"
cp database/proposals/ux-v5/analytics/remaining-contracts.patch "$R/"
(cd "$R" && git init -q && git apply remaining-contracts.patch && "$PY" api/build_contracts.py && "$PY" scripts/validate_contracts.py)
```
