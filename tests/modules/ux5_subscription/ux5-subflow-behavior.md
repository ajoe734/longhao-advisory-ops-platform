# UX5-SUBSCRIPTION-DEV-6　UC-04 申辦四條子流程逐案行為驗證與缺口對照

接回母卡 [UX5-SUBSCRIPTION](../../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 第 4 節的 UC-04-A 至 UC-04-D（對應 W01 至 W04）及差異表；規格另據 [UC_04.txt](../../../docs/ux-v5/text/UC_04.txt)。本卡只新增兩個指定檔案（本文件與 [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)），未修改任何產品程式、既有測試、`qa/`、`tests/modules/subscriptions/`、`tests/modules/contracts_entitlements/` 或 CI。

**13 個案例（4 個正常、9 個例外）均有具名實跑測試，對照規格仍有 9 項產品缺口（G1 至 G9，皆以 `strict xfail` 標示並另計，不算作通過）。** 原卡 `UX5-SUBSCRIPTION` 的狀態、候選、瀏覽器畫面證據、`UX5-FOUNDATION` 前置及外部驗收全部保留；專用工作區的 `ProgressPanel` 草稿不屬本次交付，未重套。

## 1. 基準核對與既有測試引用（不重寫）

初次在 `origin/dev@e90f23f6779e2350612c4190952bce7114540a62`、接續時再於 `origin/dev@756f85fe8504bfbd969621a65d7b43502b3f8430`、送審前於 `origin/dev@9f242240df8eeb9b8d04905d643dabf1c0956235` 上，以 `git log --grep="UX5-SUBSCRIPTION-DEV"` 與 `git show --stat` 核對先前交付，並確認 **`origin/dev` 尚無等價的 UC-04 逐案行為驗證套件**（`tests/modules/ux5_subscription/` 為新建目錄）。以下既有測試與診斷直接在第 3 節引用，不重寫其斷言：

| 來源／提交 | 既有檔案 | 既有覆蓋重點（直接引用） |
| --- | --- | --- |
| DEV-2 `f1dac532558f9cdf8c663de2aa1c6bceda7a38ac`（#364） | [ux5-progress-load-recovery.test.mjs](../contracts_entitlements/ux5-progress-load-recovery.test.mjs) | S04.1 `ProgressPanel` 首次載入 503 後唯讀重查原案、403/404 分流、晚回覆隔離 |
| DEV-3 `e7142e7a461221e8caac233fdce4fdd8adf4b254`（#379） | [ux5-acceptance-command-reentry.test.mjs](../../diagnostics/ux5-acceptance-command-reentry.test.mjs) | S04.2 `AcceptanceWorkbench` 決策重入與 `processing` 仍可送出之 21 案診斷 |
| DEV-4 `18ddd44fa49d4af7a3cc3ba24efa424ca5aac6b1`（#390） | [ux5-acceptance-host-patch.test.mjs](../../diagnostics/ux5-acceptance-host-patch.test.mjs)、[acceptance-host.patch](../../../project/ux-v5-evidence/UX5-SUBSCRIPTION/acceptance-host.patch) | S04.2 正式入口防重補丁與 37 案宿主隔離回歸（尚未整合進產品主線） |
| DEV-5 `fb86910af55b843ac3507e2c6fe2b0bcbe64eff4`（#431） | [test_ux5_subscription_persistence.py](../../diagnostics/test_ux5_subscription_persistence.py) | PG16 四表儲存提案 12 案：`test_concurrent_same_tenant_handoff_binds_only_one_application`、`test_same_request_key_same_content_replays_different_content_rejected`、`test_unknown_activation_sync_preserves_key_across_reconnect_without_second_submission`、`test_two_workers_reserve_and_submit_activation_only_once`、`test_transaction_abort_and_deferred_fk_leave_zero_partial_bindings`、`test_cross_tenant_read_and_write_denied_by_rls`、`test_terms_digest_exposes_application_change_after_binding`、`test_activation_sync_scope_and_receipt_must_match_the_binding`、`test_connection_lost_before_commit_leaves_no_binding_and_original_key_can_retry` 等 |
| v4 基線 | [test_ux_v4_subscriptions.py](../../../qa/test_ux_v4_subscriptions.py) | `test_fixed_catalog_and_checkout_use_actual_m01`、`test_model_signal_payment_and_receipt`（`delayed=False/True`）、`test_reject_upgrade`、`test_disabled_and_other_tenant` |
| M02 基線 | [test_uat.py](../contracts_entitlements/test_uat.py)、[test_contract_worker_http.py](../contracts_entitlements/test_contract_worker_http.py) | `test_uat_m02_001` 至 `test_uat_m02_012`、`test_regression_f2` 至 `f6`、`test_http_get_contract_exposes_invoiceable_services_without_relaxing_access`、`test_consumer_*`、`test_entitlement_recheck_worker_evaluates_existing_contract` |

另 `f1a83913ca8fbf06055d6e2a60c9ea3d2fd6dfcc`（#187）為 DEV-2 前身診斷腳本。

## 2. 版本、環境與實跑結果

- **分支／基底**：`claude2/ux5-subscription-dev-6`，基底 `origin/dev@9f242240df8eeb9b8d04905d643dabf1c0956235`（PR #494），以一般合併 `dc09fbcd` 同步。Antigravity2 的三筆原提交（`82e6a13a`、`780c3cc8`、`9c596f93`）以一般合併 `52a8003a` 保留原 SHA 接入，未改寫；原本機分支 `antigravity2/ux5-subscription-dev-6` 未更動。`e90f23f6..756f85fe` 只改型錄前端與其測試，`756f85fe..9f242240` 只改 `.github/workflows/ci.yml` 與 `tests/e2e/ux5_uat/README.md`，皆未觸及本文引用的程式。
- **測試實跑版（`TEST_RUN_SHA`）**：`dc09fbcd9cfbf11ddad68c7497511dddd4e67757`（第 2 節各命令均在此版重跑）。測試檔與 `b0a22588` 相同，筆數與前次一致；`b0a22588` 相對原測試版 `82e6a13a` 只替 G3、G6、G8 的斷言加上實測值訊息，判定條件不變。後續提交僅更新本文，最終候選完整 SHA 記於 PR head 與 handoff `CANDIDATE_SHA`。
- **環境**：Linux、Python `3.12.3`、pytest `9.2.0`。全用合成資料、替身 provider 與記憶體儲存；未啟動產品伺服器、瀏覽器、Playwright 或 Docker Compose。
- **自包含性**：不匯入 `qa/` 或其他目錄的 `conftest.py`；檔首比照 `contracts_entitlements/conftest.py` 將倉庫根目錄與 `apps/api/src` 放入 `sys.path`，故無須 `PYTHONPATH` 即可直接以 `python -m pytest` 收集與執行；fixture 內設定 `LONGHAO_DECISION_SQLITE_PATH=:memory:`。

```bash
# T：本卡新增 21 案（12 passed + 9 strict xfailed）
PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider -rs -rx --tb=short tests/modules/ux5_subscription

# G：缺口重現（展開所有 strict xfail，驗證 9 例皆於規格斷言失敗，而非 fixture/import 錯誤）
PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider --runxfail --tb=short tests/modules/ux5_subscription -k gap_g

# R1：既有 contracts_entitlements 模組回歸
PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider tests/modules/contracts_entitlements

# R2：既有 v4 訂閱回歸（單獨執行，避免與 contracts_entitlements 的 conftest.py 衝突）
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1 \
  python -m pytest -q -p no:cacheprovider qa/test_ux_v4_subscriptions.py

# C：共用 CI 的 PG16 儲存測試登錄檢查（須先通過才送審）
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage

# S：靜態文件與公開倉庫檢查
python scripts/validate_docs.py
python scripts/check_public_repository.py
```

| 命令 | 退出碼 | `passed` | `xfailed`（缺口，另計） | `failed` | `skipped` | 備註 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| T（`tests/modules/ux5_subscription`） | 0 | 12 | 9 | 0 | 0 | 429.28s，2 則既有 FastAPI/Starlette 棄用警告 |
| G（`--runxfail -k gap_g`） | 1 | 0 | 0 | 9 | 0 | 266.12s，G1 至 G9 全於規格斷言失敗，無 fixture／import 錯誤 |
| R1（`tests/modules/contracts_entitlements`） | 0 | 42 | 0 | 0 | 0 | 28.59s |
| R2（`qa/test_ux_v4_subscriptions.py`） | 0 | 5 | 0 | 0 | 0 | 208.86s，2 則既有棄用警告 |
| C（`test_ci_integration.py -k covers_all_storage`） | 0 | 1 | 0 | 0 | 0 | 24.60s，另 45 deselected |

> CI 現況：前一候選 `5304d69c` 的 `ux5-uat`（[run 51461305404](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51461305404)）只因 `test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests` 失敗；未登錄的是 `tests/modules/agora_review/test_ux5_agora_review_host.py` 與 `tests/modules/compliance/test_ux5_subflow_behavior.py`，不含本卡檔案。PR #494（`9f242240`）已補登兩檔，同步後 C 為 `1 passed`。本卡未修改 `ci.yml`；新候選的完整 CI 以其 PR 執行結果為準。
>
> 注意：`xfailed` 的 9 例代表產品行為缺口，**嚴格不計入通過數**。同一候選的 GitHub CI 與 Claude 獨立審查結果由候選生命週期紀錄，本文不預填。

## 3. UC-04 十三案逐案對照表

測試名稱皆位於 [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)。`PASS` 表示該測試之已實作防線皆通過；`XFAIL (G#)` 表示該案對應規格仍有缺口並以 `strict xfail` 鎖定重現。

| 案例 ID | 設計步驟（UX5-SUBSCRIPTION.md §4） | 本卡測試名稱 | 引用的既有測試（不重寫） | 結果 | 對應程式位置 | 缺口重現命令 |
| --- | --- | --- | --- | --- | --- | --- |
| `UX5-UC-04-A-N01` | 步驟 1 簽署≠承接≠啟用；步驟 2 授權確認；步驟 3 收款依契約政策；步驟 4 並行獨立權益；步驟 5 前台回執 | `test_uc04_a_n01_new_subscription_separates_signing_acceptance_payment_activation_and_sync`、`test_uc04_a_n01_gap_g1_contract_policy_payment_not_required_still_hardcodes_payment_gate` | v4 `test_model_signal_payment_and_receipt[False]`；`test_uat_m02_001`、`002`、`003`、`010`；DEV-5 `test_concurrent_same_tenant_handoff_binds_only_one_application` | `PASS` + `XFAIL (G1)` | `subscriptions/service.py` `create`(L183)、`progress`(L286)、`_active_ids`(L360–368)、`sync_active`(L370–395)；`contracts_entitlements/service.py` `decide_company_acceptance`(L349)、`_compute_target`(L1077–1096) | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g1` |
| `UX5-UC-04-A-E01` | 簽署缺失／版本錯誤維持待查，不可成立；查原簽署並重簽後保留原事件 | `test_uc04_a_e01_missing_or_mismatched_signature_blocks_and_recovers_with_history`、`test_uc04_a_e01_gap_g2_failed_signature_session_not_distinguished_or_queryable` | `test_uat_m02_006`、`008`；`test_regression_f2_package_hash_mismatch_persists_session_failure`、`test_regression_f6_create_customer_signature_replay_does_not_duplicate_provider_session` | `PASS` + `XFAIL (G2)` | `contracts_entitlements/service.py` `create_customer_signature`(L215)、`receive_customer_signature`(L268)；`contracts_entitlements/http.py` `ROUTES`(L171–184)；`subscriptions/service.py` `progress`(L319–320) | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g2` |
| `UX5-UC-04-A-E02` | 服務起始日期未到不提前開通；到期自動重驗條件後啟用 | `test_uc04_a_e02_future_start_date_holds_eligible_without_early_activation_and_rechecks_gates`、`test_uc04_a_e02_gap_g3_no_automatic_due_start_activation_worker_or_waiting_start_state` | `test_regression_f4_evaluate_entitlements_suspends_when_live_gates_fail`、`test_regression_f4_evaluate_entitlements_rejects_evaluation_before_acceptance` | `PASS` + `XFAIL (G3)` | `contracts_entitlements/service.py` `_compute_target`(L1090–1091)；`subscriptions/service.py` `progress`(L332)；`workers/tasks/contracts_entitlements/tasks.py` `EntitlementRecheckWorker`(L223) | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g3` |
| `UX5-UC-04-B-N01` | 步驟 1 中性限制（不露 AML 細節）；步驟 2 補正／不承接；步驟 3–4 重評或結束；步驟 5 保留原契約 | `test_uc04_b_n01_neutral_aml_block_request_changes_remediation_and_reject_preserves_existing_contract` | v4 `test_reject_upgrade`；DEV-2 `ux5-progress-load-recovery.test.mjs`；DEV-3/DEV-4 承接工作台重入與宿主補丁 | `PASS` | `subscriptions/service.py` `progress`(L321–328)；`contracts_entitlements/service.py` `decide_company_acceptance`(L349–488) | 無（已測範圍通過；UI 抽屜與防重整合留母卡與 DEV-4） |
| `UX5-UC-04-B-E01` | 補正期間變更服務選項／評估版本，原版不可直接核准；延續原案版本鏈重簽 | `test_uc04_b_e01_terms_change_during_remediation_blocks_approving_old_version`、`test_uc04_b_e01_gap_g4_cannot_revise_and_resign_service_selection_on_same_application_chain` | `test_uat_m02_007`；`test_regression_f3_decide_company_acceptance_rejects_mismatched_package_version`；DEV-5 `test_terms_digest_exposes_application_change_after_binding` | `PASS` + `XFAIL (G4)` | `subscriptions/service.py` `guard_terms`(L255–284)；`contracts_entitlements/service.py` `create_customer_signature`(L229–230)；`customer_identity_application/service.py` | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g4` |
| `UX5-UC-04-B-E02` | 已付款但不承接：顯示不承接與原款項處理中，不改不承接結論、保留原有服務 | `test_uc04_b_e02_paid_but_rejected_retains_payment_link_queues_refund_review_and_keeps_existing_service`、`test_uc04_b_e02_gap_g5_pre_acceptance_m14_payment_not_linked_or_refundable_without_contract` | `test_uat_m02_004_rejecting_an_already_paid_application_queues_refund_not_payout` | `PASS` + `XFAIL (G5)` | `contracts_entitlements/service.py` `decide_company_acceptance`(L394–397)；`subscriptions/service.py` `matches_payment`(L397–416)；`longhao_platform/synthetic_projections.py` `project_payment_condition`(L242–249)；`finance_control/service.py` `_refund_request`(L1183–1187) | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g5` |
| `UX5-UC-04-C-N01` | 步驟 1 內部權益與前台分欄；步驟 2–3 未知先查原結果並回補證據；步驟 4 安全重試；步驟 5 核對可用 | `test_uc04_c_n01_unknown_activation_recovers_original_receipt_without_duplicate_subscription`、`test_uc04_c_n01_gap_g6_no_backfill_timestamp_or_authorized_safe_retry_when_confirmed_not_executed` | v4 `test_model_signal_payment_and_receipt[True]`；DEV-5 `test_unknown_activation_sync_preserves_key_across_reconnect_without_second_submission`、`test_two_workers_reserve_and_submit_activation_only_once` | `PASS` + `XFAIL (G6)` | `subscriptions/service.py` `sync_active`(L370–395)；`subscriptions/http.py` | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g6` |
| `UX5-UC-04-C-E01` | 查原結果仍未知：維持等待來源確認與查詢計畫，查明前禁止另一筆開通或收款 | `test_uc04_c_e01_persistent_unknown_blocks_second_activation_and_preserves_original_event`、`test_uc04_c_e01_gap_g7_unknown_sync_omits_event_id_next_poll_schedule_and_incident_escalation` | DEV-5 `test_unknown_activation_sync_preserves_key_across_reconnect_without_second_submission`、`test_same_request_key_same_content_replays_different_content_rejected` | `PASS` + `XFAIL (G7)` | `subscriptions/service.py` `create`(L183–199)、`progress`(L334)、`sync_active`(L386–392) | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g7` |
| `UX5-UC-04-C-E02` | 恢復前契約已終止：停止舊重試，不重啟舊約，新訂閱須新申辦 | `test_uc04_c_e02_terminated_contract_before_recovery_blocks_reactivation_and_requires_new_application`、`test_uc04_c_e02_gap_g8_progress_still_reports_unknown_and_locked_after_contract_terminated` | `test_uat_m02_011`、`012`；DEV-5 `test_activation_sync_scope_and_receipt_must_match_the_binding` | `PASS` + `XFAIL (G8)` | `subscriptions/service.py` `create`(L200–203)、`progress`(L332–334)、`_active_ids`(L360–368)、`sync_active`(L370–381) | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g8` |
| `UX5-UC-04-D-N01` | 步驟 1–2 並行獨立契約與續約；步驟 3–4 指定終止保留其他契約；步驟 5 停止未履約認列 | `test_uc04_d_n01_parallel_addon_renewal_and_targeted_termination_isolate_contracts_and_stop_revenue` | `test_uat_m02_005`、`009`、`012`；`test_regression_f4_terminate_contract_records_entitlement_decision`、`test_regression_f6_create_contract_amendment_processes_all_selections_and_bumps_contract_version` | `PASS` | `contracts_entitlements/service.py` `create_contract_amendment`(L536–601)、`terminate_contract`(L603–696)；`finance_control/service.py` `create_invoice`(L226–228)、`run_revenue_recognition`(L803–806) | 無 |
| `UX5-UC-04-D-E01` | 客戶不同意新價或升級：新申辦拒絕／撤回，原有效契約不變 | `test_uc04_d_e01_customer_declines_upgrade_leaves_original_contract_intact` | v4 `test_fixed_catalog_and_checkout_use_actual_m01` | `PASS` | `customer_identity_application/service.py` `withdraw_application`(L573–614)；`subscriptions/service.py` `progress`(L332、L335) | 無 |
| `UX5-UC-04-D-E02` | 退費執行待查：契約已終止與退款待查兩條時間線獨立，查明僅更新財務不改終止日 | `test_uc04_d_e02_unknown_refund_preserves_termination_date_and_confirmation_updates_finance_only` | `test_regression_f5_refund_confirmed_enqueues_and_runs_an_entitlement_recheck` | `PASS` | `contracts_entitlements/service.py` `terminate_contract`(L633–637)；`finance_control/service.py` `execute_refund`(L1419–1526)、`receive_refund_webhook`(L1528–1578)、`_finalize_refund_confirmed`(L1580–1644) | 無（`UX5-REFUND` 與 S04.3 跨模組讀模型協調見第 4 節） |
| `UX5-UC-04-D-E03` | 新約服務期有空窗或重疊：顯示日期差異與重複價金影響，不靜默改日期 | `test_uc04_d_e03_gap_g9_overlapping_or_gapped_service_period_silently_rewrites_or_accepts_without_consent` | `test_uat_m02_009`（僅驗不提前開通） | `XFAIL (G9)` | `contracts_entitlements/service.py` `create_contract_amendment`(L575–576) | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g9` |

## 4. 缺口清單（G1–G9）與 Supervisor 寫入順序協調

以下 9 項均已於測試實跑版 `dc09fbcd9cfbf11ddad68c7497511dddd4e67757` 透過 `--runxfail` 實證在規格斷言失敗（`9 failed, 12 deselected`，退出碼 `1`）。交回 Supervisor 協調 `UX5-PRICING` 與 `UX5-REFUND` 之寫入順序後再排修：

| 缺口 | 受影響案例 | 觸發輸入 | 實際輸出（實跑觀測） | 規格預期 | 應修檔案／symbol | 寫入順序協調 |
| --- | --- | --- | --- | --- | --- | --- |
| **G1** | `A-N01` 步驟 3 | 以 `payment_condition_version="payment-not-required-v1"` 承接並執行 `POST /contracts/{id}/entitlement-evaluations`（無付款） | `contract["state"] == "accepted"`（未生效） | 依契約付款條件判斷，非一律硬寫付款才生效 | `apps/api/src/modules/contracts_entitlements/service.py` `_compute_target`(L1094)；`apps/api/src/modules/subscriptions/service.py` `_active_ids`(L362) | **協調 `UX5-PRICING`**：先定案契約付款條件欄位與 `quote-lifecycle.sql` 交接契約，再改 M02/subscriptions 聚合 |
| **G2** | `A-E01` | 簽署回呼 `document_sha256` 不符後查 `GET /subscriptions/applications/{id}` 與 `GET /applications/{id}/customer-signature` | `customer_signature.state == "pending"`（且 `id=None`）；GET 端點回 `405 Method Not Allowed` | 簽署狀態須區分待簽／待查／失敗，且可唯讀查原簽署會話 | `apps/api/src/modules/subscriptions/service.py` `progress`(L319–320)；`apps/api/src/modules/contracts_entitlements/http.py` `ROUTES`(L171–184) | `UX5-SUBSCRIPTION` 內（若新增 HTTP 路徑須先經 API steward 審核 OpenAPI） |
| **G3** | `A-E02` | 未來 `intended_effective_at` 已付款，推進時鐘後僅執行 `world.tick()`（不手動呼叫 `evaluate_entitlements`） | 起始日前 `progress.entitlement.state == "locked"`（M02 實際為 `eligible`）；到期後不會自動生效 | 起始日前顯示「已完成前置／等待起始」，到期由背景工作自動重驗條件並啟用 | `apps/api/src/modules/subscriptions/service.py` `progress`(L332)；`workers/tasks/contracts_entitlements/tasks.py` `EntitlementRecheckWorker`(L223) | `UX5-SUBSCRIPTION` 內 |
| **G4** | `B-E01` | `request_changes` 將申辦轉 `review_in_progress` 後，呼叫 `POST /applications/{id}/customer-signature` 重簽 | `409 application_not_signable`；M01 亦無更新原案 `service_selections` 之端點 | 原案版本鏈可補正並產生新版條款、重驗適合度／價格並重新簽署 | `apps/api/src/modules/contracts_entitlements/service.py` `create_customer_signature`(L229–230)；`apps/api/src/modules/customer_identity_application/service.py` | **協調 `UX5-PRICING`**：新報價／條款版本鏈須與 `PRICING` 交接協議對齊，避免兩卡同時改 `subscriptions` |
| **G5** | `B-E02` | 未承接前經 M14 `POST /finance/payment-intents`（無 `invoice_id`）+ `POST /webhooks/payments` 付款成功，再 `decide_company_acceptance(decision="reject")` | M02 `refund_review` 工作數為 `0`（因 `matches_payment` 在 `contract is None` 回 `False`，投影丟棄款項）；M14 付款雖為 `paid`，但 `invoice_id=None` 且掛在 `_placeholder_customer_id`(L295) 的佔位客戶上，以真實客戶送 `POST /finance/refunds/preview` 得 `422 customer_id does not match the original payment`(L1179–1180)；依讀碼，即使客戶相符仍會因 `payment_invoice_not_found`(L1183–1184) 拒收。此退款拒收由一次性探針觀測，不在 `gap_g5` 斷言內 | 已付款不承接必須保留原款項關聯並建退款追蹤（不另建第二筆應收） | `apps/api/src/modules/subscriptions/service.py` `matches_payment`(L397–416)；`apps/api/src/longhao_platform/synthetic_projections.py` `project_payment_condition`(L242–249)；`apps/api/src/modules/finance_control/service.py` `create_payment_intent`(L295)、`_refund_request`(L1179–1187) | **協調 `UX5-REFUND`**：先對齊無契約預收款之 M14 退款契約與寫入順序，再接回 `matches_payment` 與 M02 投影 |
| **G6** | `C-N01` 步驟 3–4 | 外部完成開通後 `lookup()` 回補成功；並嘗試呼叫 `POST /subscriptions/applications/{id}/activation-sync/retry` | `progress.legendflow` 僅有 `state` 與 `receipt`（無獨立本地 `backfilled_at`）；重試路由回 `404`（`gap_g6` 失敗訊息同時列出欄位與狀態碼） | 保留外部完成時點與本地回補時點；確認未執行且仍有效時提供授權安全重試命令 | `apps/api/src/modules/subscriptions/service.py` `sync_active`(L392)；`apps/api/src/modules/subscriptions/http.py` | `UX5-SUBSCRIPTION` 內（若新增端點須先經 API steward 審核 OpenAPI） |
| **G7** | `C-E01` | 開通結果持續 `unknown` 時查詢 `GET /subscriptions/applications/{id}` | `progress.legendflow` 僅 `{"state": "unknown", "receipt": None}` | 顯示原開通事件識別、下次查詢計畫與升級故障狀態 | `apps/api/src/modules/subscriptions/service.py` `progress`(L334)、`sync_active`(L386–392) | `UX5-SUBSCRIPTION` 內；故障升級與 `UX5-OPS` 協調 |
| **G8** | `C-E02` | 開通 `unknown` 期間終止契約並撤銷權益後查詢 `GET /subscriptions/applications/{id}` | `legendflow.state == "unknown"`、`entitlement.state == "locked"`（M02 實際為 `revoked`） | 顯示「不可恢復：權益已失效／停止舊重試」，不得混淆為待付 `locked` | `apps/api/src/modules/subscriptions/service.py` `progress`(L332–334) | `UX5-SUBSCRIPTION` 內 |
| **G9** | `D-E03` | `POST /contracts/{id}/amendments` 分別傳入重疊期（`starts_at + 10d`）與空窗期（`ends_at + 10d`） | 兩者皆靜默回傳 `201`（重疊時 `service.py:575` 靜默改寫為 `max(effective_at, predecessor.ends_at)`） | 顯示日期差異與重複價金影響並阻擋未經客戶同意之靜默改期 | `apps/api/src/modules/contracts_entitlements/service.py` `create_contract_amendment`(L575–576) | **協調 `UX5-PRICING`**：續約／換期價金與同意版次須與 `PRICING` 協調後再改 |

### 額外觀測到的非阻斷細節（未單獨列 xfail）

1. **`decide_company_acceptance` 的 CAS 與冪等順序**：`apps/api/src/modules/contracts_entitlements/service.py:369` 在 `_run_command` 檢查冪等鍵之前先執行 `_cas(application.version, expected_version)`。因承接成功後 `world.relay()` 會把 `application.version` 加一（如 `5 -> 6`），客戶端若帶舊 `ETag` 重送同鍵會獲 `412 stale_version`（不會建第二份契約），改帶新 `ETag` 重送同鍵才會回 `200` + `Idempotency-Replayed: true`。已在 `test_uc04_a_n01` 一併驗證。
2. **`synthetic_projections.py:535` 的 dev 投影遺漏**：`application.company_decided` 投影為 `(project_application_to_m02, project_company_decision_to_m03)`，未同步更新 M03 快取的已簽申辦版本；導致 `request_changes` 後若再送 `suitability-assessments` 會回 `412 stale_version`。屬測試／開發投影層細節，非產品服務邏輯缺口；本卡未修改 `synthetic_projections.py`。
3. **跨模組退款待查投影**：`D-E02` 雙時間線已在 M02/M14 各自端點驗證成立，但 S04.3／`subscriptions` 進度摘要尚無直接顯示 `refund_state` 之欄位，建議後續與 `UX5-REFUND` 及母卡 S04.3 UI 整合時一併補齊。

## 5. `AI_COLLABORATION_GUIDE.md` §0.7 驗收對照表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 13 案皆有具名測試或可重現缺口 | [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)（12 行為測試 + 9 `strict xfail` 缺口測試）；本文 §3–§4 | `origin/dev@9f242240` 無 UC-04 逐案測試 → 13 案全覆蓋 | T 退出碼 `0`（`12 passed, 9 xfailed, 0 failed, 0 skipped`）；G 退出碼 `1`（`9 failed`）；實跑版 `dc09fbcd` | G1–G9 為產品缺口，未修產品碼，不得算作通過 |
| 正式 API／服務入口並核對終態、版本、原件關聯與副作用筆數 | 經 `PlatformRuntime.bootstrap` + `create_app` 的 `/api/v1` 路由與 `world.tick()`；唯讀檢查 M01/M02/M14 repository 快照 | 不適用（新增測試）→ 每案驗證終態、版本遞增、原件／收據引用與 `contracts`/`entitlements`/`acceptance_decisions`/`sessions`/`outbox`/`jobs`/`payments`/`refunds`/`submissions` 筆數 | 同上；實跑版 `dc09fbcd` | 外部供應商為 synthetic/fake；PG16 跨重啟與交易回滾引用 DEV-5（[test_ux5_subscription_persistence.py](../../diagnostics/test_ux5_subscription_persistence.py)） |
| 含越權遭拒、同鍵重送不重複建契約或權益、開通未知不另建訂閱 | `test_uc04_a_n01`、`b_n01`、`c_n01`、`c_e01`、`d_n01` | 不適用 → `sales`/`member-b`/`contract-operator`/`member-a` 越權皆 `403`/`404`；同鍵與同 `handoff_id` 重送回 `Idempotency-Replayed: true`；未知期間 `submissions_for(app_id)` 恆為 `1` | T 退出碼 `0`；實跑版 `dc09fbcd` | `decide_company_acceptance` 需新 `ETag` 才會進冪等重播（見 §4 細節 1） |
| 已符合案例零略過，缺口 `strict xfail` 另計 | 同上，全文零 `pytest.skip` | 不適用 → `12 passed, 9 xfailed, 0 failed, 0 skipped` | T 退出碼 `0`；G `--runxfail -k gap_g` 退出碼 `1`（`9 failed`） | Hosted CI 與 Claude 獨審待候選交接後收錄 |
| 對照文件逐案列步驟、測試名、結果、程式位置與重現命令 | 本文 §3–§4 | 不適用 → 13 案與 G1–G9 全數列出 | `python scripts/validate_docs.py`（見提交前檢查） | 絕對路徑已排除 |
| `ux5_subscription` 與既有 `contracts_entitlements` 皆退出 0 | [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)；既有 `tests/modules/contracts_entitlements/` | 基線 `contracts_entitlements` 42 過；新增 `ux5_subscription` 12 過 9 xfailed | T 退出碼 `0`；R1 退出碼 `0`（42 passed, 0 skipped）；R2 退出碼 `0`（5 passed, 0 skipped） | `tests/modules/contracts_entitlements` 與 `qa/` 須分開執行（各自 `conftest.py`） |
| 差異僅含兩個指定檔案、同版 CI 與 Claude 獨審 | `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py`、`tests/modules/ux5_subscription/ux5-subflow-behavior.md` | 不適用 → 兩檔新增，無產品／既有測試／`qa/`／CI 修改 | `git diff --name-only origin/dev...HEAD`；同版 CI 與獨審由 candidate lifecycle 記錄 | 瀏覽器證據、`UX5-FOUNDATION` 前置與母卡 `UX5-SUBSCRIPTION` 最終驗收全部保留 |

## 6. 保留給原卡 `UX5-SUBSCRIPTION`

- 瀏覽器畫面證據（S04.1、S04.2、S04.3）、`UX5-FOUNDATION` 前置整合與母卡最終驗收。
- DEV-4 [acceptance-host.patch](../../../project/ux-v5-evidence/UX5-SUBSCRIPTION/acceptance-host.patch) 之正式接回與 DEV-5 PostgreSQL repository 替換。
- G1–G9 的產品修復（須依 §4 由 Supervisor 協調 `UX5-PRICING`、`UX5-REFUND` 與 API steward）。
- 真實 LegendFlow、電子簽章、金流與 KYC/AML 外部整合契約測試。
