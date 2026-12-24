# UX5-MATCH-DEV-21｜匹配資料來源不可用時統一回傳可重試 503

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) W02 與 UC-03-B-E02。缺口編號沿用 [DEV-19 缺口表](ux5-matching-subflow-behavior.md)。本卡為可獨立驗證的後端修正，不修改母卡 `UX5-MATCH`、原候選或外部驗收。

**選定 G10：上游資料來源讀取或訂閱確認來源失敗（`TimeoutError`、`ConnectionError`、`DependencyUnavailableError`）時，`MatchingService` 未攔截而回傳未處理 HTTP 500 或中斷整批背景重評，而非既有 OpenAPI `Error503`（`retryable: true`）。**

## 版本與提交紀錄

- 實作分支：`antigravity2/ux5-match-dev-21`，由 Antigravity2 完成。接手與推送分支：`claude2/ux5-match-dev-21`，由 Claude2 以一般合併接入，原提交保持不變
- 基準：`origin/dev@4aaac81bdccbacface7ee36cf69439ae2d74a475`（`git merge-base --is-ancestor` 確認含 `4aaac81b`）
- 已合併子卡：
  - DEV-18（`16cd38f4`）：S03.2 `ContractImpactPanel.tsx` 顯示受影響契約與不受影響服務
  - DEV-19（`d845030e`）：新增 UC-03 三條子流程 25 項行為測試與 18 項缺口對照
  - DEV-20（`4aaac81b`）：修正 G6（無匹配結果可登記釐清），剩餘 17 項缺口
- 本卡提交鏈：
  - `8de5218e4de0721ef149e9ab51c7653656b72dd0`：`test(UX5-MATCH-DEV-21)` 選定 G10 並保留修正前最小重現
  - `ffb4f3be23ae1281abc6ab104070110df50ac990`：`fix(UX5-MATCH-DEV-21)` 統一透過 `_read_source`／`_read_subscribed` 攔截來源錯誤並回傳 503
  - `eda51c0cbf56d456ae9635a1920065d5df919fec`：`fix(UX5-MATCH-DEV-21)` 僅對 `matching_source_unavailable` 隔離單客重評與交接降級（避免吞掉儲存層 503），固定重拋首筆錯誤
  - `ea86b96a5650551c1c36ba9b791e8ef3788efc0f`：`docs(UX5-MATCH-DEV-21)` 固定單客隔離測試的失敗順序並補齊說明
  - `875a24b56d8d5e9dc839bf085d0170adbfb1c0ce`：`test(UX5-MATCH-DEV-21)` 移除 G10 的 strict xfail，補多筆來源失敗案例
  - 最終候選 SHA 記在 handoff 與 PR，請以 `git rev-parse HEAD`、遠端分支與 PR head 三方核對
- 「實跑結果」表是 Antigravity2 在接手前的紀錄，候選版本以「接手後的實跑結果」為準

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

## 修正內容與殘留引用核對

只修改 [service.py](../../../apps/api/src/modules/matching/service.py)：

1. 新增共用錯誤群組 `_SOURCE_UNAVAILABLE_ERRORS = (DependencyUnavailableError, TimeoutError, ConnectionError)`，並重用於 `contract_impact` 的 `contract_links.read` 降級判斷（維持原行為：契約來源失敗仍回 `200 unknown / unavailable`）。
2. 新增 `_read_source(self, subject)` 與 `_read_subscribed(self, tenant_id, handoff_id)`，統一攔截 `_SOURCE_UNAVAILABLE_ERRORS` 並拋出 `PlatformError(503, "matching_source_unavailable", ..., retryable=True)`，不洩漏內部例外訊息。
3. 模組內所有呼叫端均改經上述兩個 helper：
   - `_inputs`、`get`、`contract_impact`、`subscription_input`、`refresh_tracked`
   - `member_command`、`metrics`、`_close_handoff`
4. `subscription_input` 僅在 `exc.code == "matching_source_unavailable"` 時維持 fail-closed 回傳 `None`（讓既有訂閱入口回 `409 match_handoff_unavailable`），不吞掉其他 `PlatformError`。
5. `refresh_tracked` 僅在 `exc.code == "matching_source_unavailable"` 時隔離單一失敗客戶、繼續重評同租戶其餘客戶，並於迴圈結束後確定性重拋首筆 `matching_source_unavailable`；非來源類 `PlatformError`（例如儲存層 503 `M03_PERSISTENCE_UNAVAILABLE`）原樣往外拋出。
6. 執行 `grep -rn "sources\." apps/api/src/modules/matching/` 僅剩 `service.py` 第 99 行（`_read_source`）與第 107 行（`_read_subscribed`），無殘留未保護的直接呼叫或新舊兩套路徑。

`rules.py`、`domain.py`、`http.py`、共用契約、`apps/admin`、`kyc_suitability`、`longhao_platform`、`ci.yml` 與其他領域模組均未修改。

## 驗收對照表（`AI_COLLABORATION_GUIDE.md` §0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
|---|---|---|---|---|
| 既有缺口逐項重現與選定理由 | `tests/modules/matching/ux5-matching-subflow-behavior.md`、本檔缺口表 | `4aaac81b` 重跑 25 案：8 通過、17 `SpecGap`；G6 已由 DEV-20 修正，選定唯一範圍內可完修的 G10 | `PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -p no:cacheprovider -q --runxfail --tb=line tests/modules/matching/test_ux5_matching_subflow_behavior.py`；退出 1（8 pass, 17 fail at `SpecGap`） | G1–G5、G7–G9、G11–G18 屬範圍外或政策待核定，留在 UX5-MATCH |
| 修正前從正式 HTTP／服務入口重現失敗 | `service.py` `_inputs`、`get`、`member_command`、`metrics`、`_close_handoff`、`refresh_tracked` | `4aaac81b`：6 組 HTTP 來源故障案例全得 `AssertionError: (500, 'Internal Server Error')`；`refresh_tracked` 拋未攔截 `TimeoutError`（`service.py:236`） | `test_ux5_reevaluation_gap_fix.py` 於 Commit `8de5218e` 前：退出 1（6 fail `500 == 503` + `refresh_tracked` 單跑退出 1 `TimeoutError`） | 採 `TestClient(raise_server_exceptions=False)` 與合成資料 |
| 修正後終態、版本、稽核紀錄與副作用次數 | `service.py` `_read_source`、`_read_subscribed`、`subscription_input`、`refresh_tracked` | `eda51c0c`：所有讀取與命令回 `503 application/problem+json`（通過 OpenAPI `Problem` schema、`retryable: true`、`X-Correlation-Id` 一致、不洩漏內部訊息）；故障期間零寫入（版本、runs、pending handoff、audit、outbox、receipts、business、services 皆不變）；恢復後同 `Idempotency-Key` 重送 `200`（`Idempotency-Replayed: false`），再重送 `Idempotency-Replayed: true` 零增寫 | `test_ux5_reevaluation_gap_fix.py`：退出 0（8 passed, 0 skipped）；移除標記前 `test_ux5_matching_subflow_behavior.py -k source_timeout` 退出 1（`[XPASS(strict)] G10`），移除後全檔退出 0 | 無 |
| 來源不可得／同步失敗不得判為 `no_match`；真正不適合者不能覆蓋 | `rules.py` `_evaluate`、`service.py` `_read_source`、`_read_subscribed`、`subscription_input` | 故障期間 `subscription_input` 回 `None`、訂閱申辦回 `409 match_handoff_unavailable`；`listings=None` 回 `needs_review / source_unavailable` 且 `valid_evaluation=False`；真正 `no_match` 遭 `sales` 403 與非法負載 422 拒絕 | `test_authorization_stale_version_and_no_match_protection_hold_across_source_outage`、`test_source_read_failures_return_retryable_503_and_never_become_no_match` | G11（事後校正空目錄分母）仍待正式標記依據 |
| 歷史評估、規則版本與會員原選擇不被覆寫 | `service.py` `_update`、`_view`、`refresh_tracked` | 故障前後與恢復後 `assert_unchanged` 確認 `evaluated_at`、`rule_version`、`state`、`reason`、`candidates`、`assessment_ref`、`profile_version` 完整一致；有效 `handoff_id` 於故障恢復後維持原值，觸發 `_update` 關閉時才移入 `closed_handoffs` | `test_ux5_reevaluation_gap_fix.py`（前 3 組測試函數全通過） | 未涵蓋外部 LegendFlow 會員前台 |
| 未授權角色、過期版本遭拒與冪等不重複寫入 | `http.py` `_staff`/`_member`/`_command`、`service.py` `_command` | 故障期間仍先回 `403 matching_staff_required`、`403 matching_member_required`、`403 COMPANY_CAPABILITY_NOT_APPROVED`、`422 matching_invalid_action`、`428 matching_version_required`；恢復後過期 `If-Match` 回 `412 matching_version_conflict`；同鍵重送回 `Idempotency-Replayed: true` 零增寫 | `test_ux5_reevaluation_gap_fix.py` 退出 0（8 passed, 0 skipped） | 同上 |
| 移除被取代判斷、無新舊兩套路徑 | `service.py` `_SOURCE_UNAVAILABLE_ERRORS`、`_read_source`、`_read_subscribed` | 模組內僅剩 helper 內兩處直接 `self.sources.*` 呼叫；`contract_impact` 重用 `_SOURCE_UNAVAILABLE_ERRORS` | `grep -rn "sources\." apps/api/src/modules/matching/` 僅 2 處 | 無 |
| 模組 Python 全套與 `qa/test_ux_v4_matching.py`、新增案例零略過 | `tests/modules/matching/`、`qa/test_ux_v4_matching.py` | 新增 9 例全通過、0 略過；DEV-19 行為檔 9 passed、16 xfailed；其餘 13 個 Python 檔共 266 passed、12 既有 PG skipped；`qa/test_ux_v4_matching.py` 8 passed、0 skipped；Node 165 passed、0 skipped；`covers_all_storage` 1 passed | 見「接手後的實跑結果」 | 12 項 PostgreSQL 案例以同版 hosted CI 為準 |
| 範圍與衛生檢查、同版 CI 與獨立審查 | `git diff --name-only origin/dev...HEAD` | 僅含核准 5 檔；`validate_contracts.py`、`check_public_repository.py`、`git diff --check` 皆退出 0 | 見「接手後的實跑結果」；同版 CI 記在 PR | 獨立審查由 Codex 執行。Antigravity2 與 Claude2 不得審查本卡 |

## 反向故障注入驗證

對 `apps/api/src/modules/matching/service.py` 逐一暫時注入錯誤，確認新測試確實失敗後立即 `git checkout --` 還原（未提交任何注入）：

| 注入錯誤 | 目標測試 | 實際結果 |
|---|---|---|
| `_read_source` 移除 `except _SOURCE_UNAVAILABLE_ERRORS` | `test_source_read_failures_return_retryable_503_and_never_become_no_match[TimeoutError]` | 退出 1：`AssertionError: (500, 'Internal Server Error')` |
| `_read_subscribed` 失敗改回 `frozenset()` | `test_subscription_confirmation_source_failures_return_retryable_503_without_partial_writes[TimeoutError]` | 退出 1：`AssertionError: (200, '{"cohort":...}')` |
| `refresh_tracked` 移除單客隔離直接 `raise` | `test_refresh_tracked_isolates_failing_subject_and_raises_retryable_503`（改固定讓 `sorted(subjects)` 首位失敗） | 退出 1：`AssertionError: assert 2 == (2 + 1)`（第二位客戶未獲重評） |

註：首次執行 Fault 3 時因隨機 UUID 排序讓未失敗客戶先執行，已立即強化測試改固定選擇 `sorted(subjects)` 排第一位的客戶失敗，重跑後正常案退出 0、Fault 3 確定性失敗。

## 實跑結果

Python 3.12.3、pytest 9.2.0、Node 22.23.5。所有 Python 測試前設 `PYTHONPATH=.:apps/api/src` 並加 `-p no:cacheprovider -q -rs`，前景分段執行。

| 受測 SHA | 命令對象 | 退出碼 | 結果 |
|---|---|---|---|
| `eda51c0c` + 決定性測試調整 | `tests/modules/matching/test_ux5_reevaluation_gap_fix.py -k test_refresh_tracked_isolates_failing_subject_and_raises_retryable_503` | 0 | 1 passed（0 skipped） |
| `eda51c0c` | `tests/modules/matching/test_ux5_reevaluation_gap_fix.py` | 0 | 8 passed（0 skipped，92.68s） |
| `eda51c0c` | `qa/test_ux_v4_matching.py` | 0 | 8 passed（0 skipped，111.11s） |
| `eda51c0c` | `tests/modules/matching/test_ux5_matching_subflow_behavior.py -k source_timeout` | 1 | `[XPASS(strict)] G10`（1 failed, 24 deselected，14.07s） |
| `eda51c0c` | `tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | 1 passed, 45 deselected（11.67s） |
| `ffb4f3be` | `tests/modules/matching` 批次 A（`contract_impact`、`contract_impact_http`、`denial_validity`、`equivalent_instants`、`evaluation_recovery`） | 0 | 215 passed（0 skipped，134.31s） |
| `ffb4f3be` | `tests/modules/matching` 批次 B（`http_preconditions`、`idempotency_headers`、`json_member_uniqueness`、`persistent_composition`、`recorded_gap_fix`、`validity_snapshot`） | 0 | 49 passed（0 skipped，443.28s） |
| `ffb4f3be` | `tests/modules/matching` 批次 C（`matching_migration`、`postgres_recovery`） | 0 | 2 passed, 12 skipped（14.47s） |
| `ffb4f3be` | `tests/modules/matching/test_ux5_matching_subflow_behavior.py`（未加 `--runxfail`） | 1 | 8 passed, 16 xfailed, 1 failed（僅 G10 `[XPASS(strict)]`，219.75s） |
| `ffb4f3be` | `node --test tests/modules/matching/*.test.mjs` | 0 | 165 passed, 0 failed, 0 skipped（33.4s） |
| `ffb4f3be` | `.venv/bin/python scripts/validate_contracts.py` | 0 | 14 modules, 240 operations, 407 schemas, 64 event_contracts, 447 pos, 475 neg |
| `ffb4f3be` | `.venv/bin/python scripts/check_public_repository.py` | 0 | PASS targeted public-repository checks: 2301 files |
| `ffb4f3be` | `git diff --check origin/dev...HEAD` | 0 | 無空白錯誤 |

### 既有略過項目（非本次新增，共 12 項，只在授權 hosted CI PostgreSQL job 執行）

- `tests/modules/matching/test_ux5_matching_migration.py`（4 項）：第 79 行（1 項）、第 114 行（2 項）、第 134 行（1 項）
- `tests/modules/matching/test_ux5_postgres_recovery.py`（8 項）：第 200 行（1 項）、第 248 行（2 項）、第 268 行（2 項）、第 296 行（1 項）、第 344 行（1 項）、第 393 行（1 項）

原因皆為 `multi-connection PostgreSQL runs in the authorized hosted module job`。

## 接手後的實跑結果

Claude2 接手後在 `875a24b56d8d5e9dc839bf085d0170adbfb1c0ce` 前景分段重跑，環境與參數同上。該版已含 `origin/dev@e00cba932ce4ab94b0f447d6cc9e3358052622b9`，之後只更新說明文件。

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| `test_ux5_reevaluation_gap_fix.py` | 0 | 9 通過、0 略過 |
| `test_ux5_matching_subflow_behavior.py` | 0 | 9 通過、16 xfail、0 略過 |
| `tests/modules/matching` 其餘 13 個 pytest 檔 | 各批 0 | 266 通過、12 略過（即上列既有項目） |
| `qa/test_ux_v4_matching.py` | 0 | 8 通過、0 略過 |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 165 通過、0 略過 |
| `tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | 1 通過、45 未選取 |

接手時複查的行為：

- **三種來源例外。** `TimeoutError`、`ConnectionError`、`DependencyUnavailableError` 在匹配的讀取、命令與統計路由都回 503 `matching_source_unavailable`，不含例外原文，也不產生新評估。
- **訂閱端。** `subscription_input` 在來源中斷時回 `None`。訂閱申辦因此回既有的 409 `match_handoff_unavailable`，簽署前的條款檢查則不通過。兩處都只拒絕當次操作，不會關閉交接或寫入失敗終態。
- **批次重評。** 原測試只有一位客戶失敗，無法證明回報的是首筆錯誤。新增 `test_refresh_tracked_reports_the_first_of_several_failures_and_still_tries_everyone`：第一位在交易內關閉交接時失敗，第二位在讀取時失敗。結果回報第一位的錯誤，第二位仍有嘗試，兩位的資料都不變，恢復後各重評一次。此案沒有另做反向注入。

沒有發現需要修改 `service.py` 的退步。

## DEV-19 測試與說明的更新

Supervisor 補入範圍後更新兩個檔案：

1. [test_ux5_matching_subflow_behavior.py](test_ux5_matching_subflow_behavior.py)：只刪除 G10 的 `@product_gap` 標記，斷言與其他缺口的 xfail 都不變。該案現在是一般回歸測試。
2. [ux5-matching-subflow-behavior.md](ux5-matching-subflow-behavior.md)：註明 G10 已修正，剩餘缺口更新為 16 項。

## 母卡接回

**母卡 `UX5-MATCH` 接回與保留項：**

- 剩餘 16 項缺口（G1–G5、G7–G9、G11–G18）及 DEV-20 遺留的 `apps/admin` 釐清按鈕，一併接回 `UX5-MATCH`。
- 母卡的 `UX5-FOUNDATION` 相依、S03.1 與 S03.2 畫面與全部正式驗收保留。
- 本機未啟動開發伺服器、Playwright、Docker Compose 或直接連 PostgreSQL；hosted CI PostgreSQL 12 例與獨立審查結果以同版 CI／獨審紀錄為準。
