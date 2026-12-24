# UX5-MATCH-DEV-21｜匹配資料來源不可用時統一回傳可重試 503

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) W02 與 UC-03-B-E02。缺口編號沿用 [DEV-19 缺口表](ux5-matching-subflow-behavior.md)。本卡為可獨立驗證的後端修正，不修改母卡 `UX5-MATCH`、原候選或外部驗收。

**選定 G10：上游資料來源讀取或訂閱確認來源失敗（`TimeoutError`、`ConnectionError`、`DependencyUnavailableError`）時，`MatchingService` 未攔截而回傳未處理 HTTP 500 或中斷整批背景重評，而非既有 OpenAPI `Error503`（`retryable: true`）。**

## 基準與 DEV-18 至 DEV-20 核對

- 分支：`antigravity2/ux5-match-dev-21`
- 基準：`origin/dev@4aaac81bdccbacface7ee36cf69439ae2d74a475`（`git merge-base --is-ancestor` 確認含 `4aaac81b`）
- 已合併子卡：
  - DEV-18（`16cd38f4`）：S03.2 `ContractImpactPanel.tsx` 顯示受影響契約與不受影響服務
  - DEV-19（`d845030e`）：新增 UC-03 三條子流程 25 項行為測試與 18 項缺口對照
  - DEV-20（`4aaac81b`）：修正 G6（無匹配結果可登記釐清），剩餘 17 項缺口

## 主線 4aaac81b 逐項重跑結果（DEV-19 剩餘 17 項缺口）

```bash
PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -p no:cacheprovider -q --runxfail --tb=line \
  tests/modules/matching/test_ux5_matching_subflow_behavior.py
```

實際結果：退出碼 `1`，`8 passed, 17 failed`（17 項全部精準停在 `SpecGap`，無前置錯誤）。G6 已由 DEV-20 修正並改列一般通過。

| 編號 | 測試名稱（省去 `test_`） | 4aaac81b `--runxfail` 實際輸出 | 能否於本卡核准範圍完整修正 |
|---|---|---|---|
| G1 | `a_n01_gap_a_short_horizon_changes_the_conclusion` | `{'model-a': ('eligible', 'meets_versioned_rules'), 'model-b': ('eligible', 'meets_versioned_rules')}` | 不能。需改 `kyc_suitability` 來源與正式適合度門檻（待核定） |
| G2 | `a_n01_gap_eligible_models_follow_the_stated_preference` | `['model-a', 'model-b']` | 不能。需改 `kyc_suitability` 投影偏好欄位與核定排序規則 |
| G3 | `a_n01_gap_sales_can_read_the_available_services` | `{'portfolio-matching': 403, '360': 403, '<customer_id>': 200}` | 不能。需改 `api/build_contracts.py`、`rbac-matrix.csv` 與業務投影 |
| G4 | `a_n01_gap_the_reviewer_sees_the_saved_deadline` | 回應 15 欄無資料期限 | 不能。`PortfolioMatchingStaffView` 封閉 schema 需改共用契約與 `apps/admin` |
| G5 | `a_n01_gap_the_reviewer_sees_when_the_profile_changed` | 回應 15 欄無更新時點 | 不能。同 G4，且須先決定以哪個來源時點為準 |
| G6 | `b_n01_gap_a_disputed_no_match_can_be_clarified` | 已通過（DEV-20 修正） | 已修，不重做（`apps/admin` 按鈕仍留在母卡） |
| G7 | `b_n01_gap_the_reviewer_can_confirm_that_nothing_is_suitable` | `matching_invalid_action` | 不能。需新命令／事件並改 `api/build_contracts.py`、`events/registry.json` |
| G8 | `b_n01_gap_the_open_website_correction_is_shown` | 回應 15 欄無網站更正案 | 不能。需 M01 讀取授權與 `api/build_contracts.py` |
| G9 | `b_e01_gap_a_rule_review_can_be_proposed_without_changing_the_result` | `matching_invalid_action` | 不能。同 G7，需共用契約與事件登錄 |
| **G10** | **`b_e02_gap_a_source_timeout_is_reported_as_unavailable`** | **`500`** | **能。OpenAPI 五條 matching 路由已宣告 `Error503`（`retryable: true`），只需修改 `apps/api/src/modules/matching/service.py`** |
| G11 | `b_e02_gap_a_no_match_caused_by_a_failed_sync_leaves_the_denominator` | `(0, 1)` | 不能。空目錄與未標記的同步失敗在目前契約無法區分，須先核定事後作廢依據 |
| G12 | `b_n01_gap_the_statistics_explain_why_nothing_matched` | 回應僅 8 個彙總欄位 | 不能。`PortfolioMatchingMetrics` 需改 `api/build_contracts.py` |
| G13 | `c_n01_gap_the_contract_source_is_connected` | `('unknown', 'unavailable')` | 不能。需改 `apps/api/src/modules/kyc_suitability/plugin.py` |
| G14 | `c_n01_gap_a_handling_can_be_proposed_for_an_affected_service` | `matching_invalid_action` | 不能。需新命令／事件並與 M02 協調 |
| G15 | `c_n01_gap_a_denial_for_another_service_leaves_the_running_one_active` | 原服務變 `suspended` | 不能。需改 `longhao_platform/synthetic_projections.py` 與 M02 |
| G16 | `c_n01_gap_a_service_resumes_once_the_customer_is_suitable_again` | 恢復適合後仍為 `suspended` | 不能。需改 `contracts_entitlements/service.py` |
| G17 | `c_e01_gap_the_member_is_told_when_the_profile_is_overdue` | 僅 `portfolio_matching.action_recorded: 1` | 不能。需新增通知事件與通知模組連動 |
| G18 | `c_e01_gap_the_statistics_show_an_overdue_reassessment` | 到期前後統計完全相同 | 不能。需改 `api/build_contracts.py` 擴充統計欄位 |

## 依任務查核順序評估與選定理由

1. **UC-03-B-E02（同步失敗仍顯示沒有合適組合）**：
   - 當 `MatchingInputs.read` 回傳 `listings=None` 或 `offers=None` 時，`rules.py` 已回 `needs_review / source_unavailable`（`valid_evaluation=False`），不會誤判為 `no_match`。
   - 但當上游 `sources.read(...)` 或 `sources.subscribed_portfolios(...)` 拋出 `TimeoutError`、`ConnectionError` 或 `DependencyUnavailableError` 時，`MatchingService` 未攔截而回未處理 `500`（或中斷整批 `refresh_tracked`），即 G10。
   - G11（事後將誤判的空目錄移出統計分母）缺乏來源標記契約，不在核准範圍內。
2. **UC-03-A-E01（目錄暫停後仍憑舊結果承接）**：DEV-19 `test_a_e01_a_pause_during_evaluation_keeps_the_other_model_and_voids_the_old_choice` 已於主線通過，無缺口。
3. **UC-03-C（重評波及不受影響服務或改寫歷史依據）**：matching 模組本身已隔離模型並保存歷史；剩餘缺口 G13–G16 均需修改 `kyc_suitability`、`longhao_platform`、`contracts_entitlements` 或共用契約，超出本卡範圍。
4. **UC-03-C-E01（資料恢復後補發過時結果）**：matching 模組於到期時關閉舊交接，恢復後不會復活舊交接；過時訊號不補發屬 UC-08；剩餘缺口 G17、G18 需修改事件登錄或共用契約。

因此選定 **G10**：唯一能完全在 `apps/api/src/modules/matching/service.py` 內修正、符合既有 `api/openapi.yaml` `Error503` 契約（不須修改任何共用契約產生檔或外部模組）、且直接消除來源暫時不可用時的未處理 `500` 與背景重評連鎖中斷。

## 修正前重現（基準 `4aaac81b`）

新測試檔：[test_ux5_reevaluation_gap_fix.py](test_ux5_reevaluation_gap_fix.py)（不直接連 PostgreSQL，全部 HTTP 呼叫經 `create_app` 與 `TestClient(raise_server_exceptions=False)`）。

```bash
PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -p no:cacheprovider -q -rs --tb=short \
  tests/modules/matching/test_ux5_reevaluation_gap_fix.py
```

- 前 6 例（`TimeoutError`、`ConnectionError`、`DependencyUnavailableError` × `sources.read` 與 `sources.subscribed_portfolios`）全數失敗於：
  ```text
  AssertionError: (500, 'Internal Server Error')
  assert 500 == 503
  ```
- `test_authorization_stale_version_and_no_match_protection_hold_across_source_outage` 通過（確認角色、格式、版本與公司核定檢查原本就早於來源讀取）。
- `test_refresh_tracked_isolates_failing_subject_and_raises_retryable_503` 修正 fixture（補上第二位客戶 KYC／適合度核准並依實際 seed 狀態確認 `eligible`）後單跑：
  ```bash
  PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -p no:cacheprovider -q -rs --tb=short \
    tests/modules/matching/test_ux5_reevaluation_gap_fix.py \
    -k test_refresh_tracked_isolates_failing_subject_and_raises_retryable_503
  ```
  退出碼 `1`，`1 failed, 7 deselected`，停於未攔截的例外：
  ```text
  apps/api/src/modules/matching/service.py:236: in refresh_tracked
      inputs = self.sources.read(*subject)
  E   TimeoutError: synthetic worker timeout
  ```
