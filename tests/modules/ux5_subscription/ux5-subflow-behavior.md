# UX5-SUBSCRIPTION-DEV-6　UC-04 申辦四條子流程逐案行為驗證與缺口對照

接回母卡 [UX5-SUBSCRIPTION](../../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 第 4 節的 UC-04-A 至 UC-04-D（對應 W01 至 W04）及差異表；規格另據 [UC_04.txt](../../../docs/ux-v5/text/UC_04.txt)。本卡只新增兩個指定檔案（本文件與 [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)），未修改任何產品程式、既有測試、`qa/`、`tests/modules/subscriptions/`、`tests/modules/contracts_entitlements/` 或 CI。

**本文件第 1 至 6 節保留 DEV-6 當時的基準、命令與結果。G3、G6a、G7、G8 之後已由母卡修復，修復紀錄見[第 7 節](#7-母卡修復紀錄g3g6ag7g8-與-checkout-一般錯誤)，現況與差異表見[第 8 節](#8-差異表uc-04-與-s041-至-s043)。原 G4 案例 `gap_g4_cannot_revise_*` 修復後改名為 `b_e01_a_returned_signature_can_be_signed_again_*`。**

**13 個案例（4 個正常、9 個例外）均有具名實跑測試，對照規格仍有 9 項產品缺口（G1 至 G9，其中 G6 拆為 G6a、G6b，共 10 個 `strict xfail`，另計且不算作通過）。`B-E02` 的通過測試只涵蓋注入付款條件後的 M02 反應，原款項關聯與退款完成未驗證（見第 3 節與 5.1）。** 原卡 `UX5-SUBSCRIPTION` 的狀態、候選、瀏覽器畫面證據、`UX5-FOUNDATION` 前置及外部驗收全部保留；專用工作區的 `ProgressPanel` 草稿不屬本次交付，未重套。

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
- **測試實跑版（`TEST_RUN_SHA`）**：`9f19af0b9ea733c67393ec1ffab7281bfa5b7ad2`（第 2 節各命令均在此版重跑）。相對前一候選 `9090c16b`，只改測試檔以修復獨審退修（第 5.2 節）；後續提交僅更新本文，最終候選完整 SHA 記於 PR head 與 handoff `CANDIDATE_SHA`。
- **環境**：Linux、Python `3.12.3`、pytest `9.2.0`。全用合成資料、替身 provider 與記憶體儲存；未啟動產品伺服器、瀏覽器、Playwright 或 Docker Compose。直接寫入替身的項目逐項列於 5.1。本機沒有 `python` 別名，實際以倉庫 `.venv` 的 Python 執行下列命令。
- **自包含性**：不匯入 `qa/` 或其他目錄的 `conftest.py`；檔首比照 `contracts_entitlements/conftest.py` 將倉庫根目錄與 `apps/api/src` 放入 `sys.path`，故無須 `PYTHONPATH` 即可直接以 `python -m pytest` 收集與執行；fixture 內設定 `LONGHAO_DECISION_SQLITE_PATH=:memory:`。

```bash
# T：本卡新增 22 案（12 passed + 10 strict xfailed）
PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider -rs -rx --tb=short tests/modules/ux5_subscription

# G：缺口重現（展開所有 strict xfail，驗證 10 例皆於規格斷言 SpecGap 失敗，而非 fixture/import 錯誤）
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
| T（`tests/modules/ux5_subscription`） | 0 | 12 | 10 | 0 | 0 | 508.62s，2 則既有棄用警告 |
| G（`--runxfail -k gap_g`） | 1 | 0 | 0 | 10 | 0 | 173.09s，全部停在 `SpecGap` 規格斷言，無 fixture／import／前置條件錯誤 |
| R1（`tests/modules/contracts_entitlements`） | 0 | 42 | 0 | 0 | 0 | 11.20s |
| R2（`qa/test_ux_v4_subscriptions.py`） | 0 | 5 | 0 | 0 | 0 | 160.73s，2 則既有棄用警告 |
| C（`test_ci_integration.py -k covers_all_storage`） | 0 | 1 | 0 | 0 | 0 | 20.29s，另 45 deselected |

> CI：本卡未修改 `ci.yml`；新候選的完整 CI 以 PR #495 對應該 SHA 的執行結果為準，前一候選 `9090c16b` 的結果不沿用。
>
> 注意：`xfailed` 的 10 例代表產品行為缺口，**嚴格不計入通過數**。每個 xfail 都設 `raises=SpecGap`：只有最後的規格斷言可記為 `xfailed`；前置條件失敗或非預期 HTTP 狀態會直接讓測試失敗。同一候選的 GitHub CI 與 Claude 獨立審查結果由候選生命週期紀錄，本文不預填。

## 3. UC-04 十三案逐案對照表

測試名稱皆位於 [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)。`PASS` 表示該測試之已實作防線皆通過；`XFAIL (G#)` 表示該案對應規格仍有缺口並以 `strict xfail` 鎖定重現。

| 案例 ID | 設計步驟（UX5-SUBSCRIPTION.md §4） | 本卡測試名稱 | 引用的既有測試（不重寫） | 結果 | 對應程式位置 | 缺口重現命令 |
| --- | --- | --- | --- | --- | --- | --- |
| `UX5-UC-04-A-N01` | 步驟 1 簽署≠承接≠啟用；步驟 2 授權確認；步驟 3 收款依契約政策；步驟 4 並行獨立權益；步驟 5 前台回執 | `test_uc04_a_n01_new_subscription_separates_signing_acceptance_payment_activation_and_sync`、`test_uc04_a_n01_gap_g1_contract_policy_payment_not_required_still_hardcodes_payment_gate` | v4 `test_model_signal_payment_and_receipt[False]`；`test_uat_m02_001`、`002`、`003`、`010`；DEV-5 `test_concurrent_same_tenant_handoff_binds_only_one_application` | `PASS` + `XFAIL (G1)` | `subscriptions/service.py` `create`(L183)、`progress`(L286)、`_active_ids`(L360–368)、`sync_active`(L370–395)；`contracts_entitlements/service.py` `decide_company_acceptance`(L349)、`_compute_target`(L1077–1096) | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g1` |
| `UX5-UC-04-A-E01` | 簽署缺失／版本錯誤維持待查，不可成立；查原簽署並重簽後保留原事件 | `test_uc04_a_e01_missing_or_mismatched_signature_blocks_and_recovers_with_history`、`test_uc04_a_e01_gap_g2_failed_signature_session_not_distinguished_or_queryable` | `test_uat_m02_006`、`008`；`test_regression_f2_package_hash_mismatch_persists_session_failure`、`test_regression_f6_create_customer_signature_replay_does_not_duplicate_provider_session` | `PASS` + `XFAIL (G2)` | `contracts_entitlements/service.py` `create_customer_signature`(L215)、`receive_customer_signature`(L268)；`contracts_entitlements/http.py` `ROUTES`(L171–184)；`subscriptions/service.py` `progress`(L319–320) | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g2` |
| `UX5-UC-04-A-E02` | 服務起始日期未到不提前開通；到期自動重驗條件後啟用 | `test_uc04_a_e02_future_start_date_holds_eligible_without_early_activation_and_rechecks_gates`、`test_uc04_a_e02_due_start_activates_automatically_once_and_syncs_the_website`、`test_uc04_a_e02_due_start_does_not_activate_when_aml_was_denied_while_waiting` | `test_regression_f4_evaluate_entitlements_suspends_when_live_gates_fail`、`test_regression_f4_evaluate_entitlements_rejects_evaluation_before_acceptance` | `PASS`（G3 已修，見第 7 節） | `contracts_entitlements/service.py` `_compute_target`(L1090–1091)；`subscriptions/service.py` `progress`(L332)；`workers/tasks/contracts_entitlements/tasks.py` `EntitlementRecheckWorker`(L223) | 無 |
| `UX5-UC-04-B-N01` | 步驟 1 中性限制（不露 AML 細節）；步驟 2 補正／不承接；步驟 3–4 重評或結束；步驟 5 保留原契約 | `test_uc04_b_n01_neutral_aml_block_request_changes_remediation_and_reject_preserves_existing_contract` | v4 `test_reject_upgrade`；DEV-2 `ux5-progress-load-recovery.test.mjs`；DEV-3/DEV-4 承接工作台重入與宿主補丁 | `PASS` | `subscriptions/service.py` `progress`(L321–328)；`contracts_entitlements/service.py` `decide_company_acceptance`(L349–488) | 無（已測範圍通過；AML 命中、調查、核准均走 M04 正式 API；UI 抽屜與防重整合留母卡與 DEV-4） |
| `UX5-UC-04-B-E01` | 補正期間變更服務選項／評估版本，原版不可直接核准；延續原案版本鏈重簽 | `test_uc04_b_e01_terms_change_during_remediation_blocks_approving_old_version`、`test_uc04_b_e01_gap_g4_cannot_revise_and_resign_service_selection_on_same_application_chain` | `test_uat_m02_007`；`test_regression_f3_decide_company_acceptance_rejects_mismatched_package_version`；DEV-5 `test_terms_digest_exposes_application_change_after_binding` | `PASS` + `XFAIL (G4)` | `subscriptions/service.py` `guard_terms`(L255–284)；`contracts_entitlements/service.py` `create_customer_signature`(L229–230)；`customer_identity_application/service.py` | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g4` |
| `UX5-UC-04-B-E02` | 已付款但不承接：顯示不承接與原款項處理中，不改不承接結論、保留原有服務 | `test_uc04_b_e02_reject_with_injected_payment_condition_queues_one_refund_review_and_keeps_existing_service`、`test_uc04_b_e02_gap_g5_pre_acceptance_m14_payment_not_linked_or_refundable_without_contract` | `test_uat_m02_004_rejecting_an_already_paid_application_queues_refund_not_payout` | `PASS`（限注入範圍）+ `XFAIL (G5)`。`PASS` 只證明：M02 付款條件已存在時，不承接會建 1 筆 `refund_review`、0 份新契約，且原契約仍有效。該條件由測試直接寫入替身，M14 並無此款項；正式路徑在無契約時 `matches_payment` 回 `False`，到不了此狀態。**未驗**：原款項關聯（G5 缺口）、退款完成後不承接結論不變（被 G5 阻擋） | `contracts_entitlements/service.py` `decide_company_acceptance`(L394–397)；`subscriptions/service.py` `matches_payment`(L397–416)；`longhao_platform/synthetic_projections.py` `project_payment_condition`(L242–249)；`finance_control/service.py` `_refund_request`(L1183–1187) | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g5` |
| `UX5-UC-04-C-N01` | 步驟 1 內部權益與前台分欄；步驟 2–3 未知先查原結果並回補證據；步驟 4 安全重試；步驟 5 核對可用 | `test_uc04_c_n01_unknown_activation_recovers_original_receipt_without_duplicate_subscription`、`test_uc04_c_n01_recovered_receipt_keeps_provider_and_local_backfill_times`、`test_uc04_c_n01_receipt_returned_by_the_submission_is_not_a_backfill`、`test_uc04_c_n01_gap_g6b_no_authorized_retry_for_unexecuted_activation_with_valid_entitlement` | v4 `test_model_signal_payment_and_receipt[True]`；DEV-5 `test_unknown_activation_sync_preserves_key_across_reconnect_without_second_submission`、`test_two_workers_reserve_and_submit_activation_only_once` | `PASS`（G6a 已修，見第 7 節）+ `XFAIL (G6b)` | `subscriptions/service.py` `sync_active`(L370–395)；`subscriptions/http.py` | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g6` |
| `UX5-UC-04-C-E01` | 查原結果仍未知：維持等待來源確認與查詢計畫，查明前禁止另一筆開通或收款 | `test_uc04_c_e01_persistent_unknown_blocks_second_activation_and_preserves_original_event`、`test_uc04_c_e01_unknown_sync_shows_original_event_next_check_and_escalation`、`test_uc04_c_e01_unanswered_lookup_blocks_the_first_submission` | DEV-5 `test_unknown_activation_sync_preserves_key_across_reconnect_without_second_submission`、`test_same_request_key_same_content_replays_different_content_rejected` | `PASS`（G7 已修，見第 7 節） | `subscriptions/service.py` `create`(L183–199)、`progress`(L334)、`sync_active`(L386–392) | 無 |
| `UX5-UC-04-C-E02` | 恢復前契約已終止：停止舊重試，不重啟舊約，新訂閱須新申辦 | `test_uc04_c_e02_terminated_contract_before_recovery_blocks_reactivation_and_requires_new_application`、`test_uc04_c_e02_progress_stops_activation_after_contract_terminated` | `test_uat_m02_011`、`012`；DEV-5 `test_activation_sync_scope_and_receipt_must_match_the_binding` | `PASS`（G8 已修，見第 7 節） | `subscriptions/service.py` `create`(L200–203)、`progress`(L332–334)、`_active_ids`(L360–368)、`sync_active`(L370–381) | 無 |
| `UX5-UC-04-D-N01` | 步驟 1–2 並行獨立契約與續約；步驟 3–4 指定終止保留其他契約；步驟 5 停止未履約認列 | `test_uc04_d_n01_parallel_addon_renewal_and_targeted_termination_isolate_contracts_and_stop_revenue` | `test_uat_m02_005`、`009`、`012`；`test_regression_f4_terminate_contract_records_entitlement_decision`、`test_regression_f6_create_contract_amendment_processes_all_selections_and_bumps_contract_version` | `PASS` | `contracts_entitlements/service.py` `create_contract_amendment`(L536–601)、`terminate_contract`(L603–696)；`finance_control/service.py` `create_invoice`(L226–228)、`run_revenue_recognition`(L803–806) | 無 |
| `UX5-UC-04-D-E01` | 客戶不同意新價或升級：新申辦拒絕／撤回，原有效契約不變 | `test_uc04_d_e01_customer_declines_upgrade_leaves_original_contract_intact` | v4 `test_fixed_catalog_and_checkout_use_actual_m01` | `PASS` | `customer_identity_application/service.py` `withdraw_application`(L573–614)；`subscriptions/service.py` `progress`(L332、L335) | 無 |
| `UX5-UC-04-D-E02` | 退費執行待查：契約已終止與退款待查兩條時間線獨立，查明僅更新財務不改終止日 | `test_uc04_d_e02_unknown_refund_preserves_termination_date_and_confirmation_updates_finance_only` | `test_regression_f5_refund_confirmed_enqueues_and_runs_an_entitlement_recheck` | `PASS` | `contracts_entitlements/service.py` `terminate_contract`(L633–637)；`finance_control/service.py` `execute_refund`(L1419–1526)、`receive_refund_webhook`(L1528–1578)、`_finalize_refund_confirmed`(L1580–1644) | 無（`UX5-REFUND` 與 S04.3 跨模組讀模型協調見第 4 節） |
| `UX5-UC-04-D-E03` | 新約服務期有空窗或重疊：顯示日期差異與重複價金影響，不靜默改日期 | `test_uc04_d_e03_gap_g9_overlapping_or_gapped_service_period_silently_rewrites_or_accepts_without_consent` | `test_uat_m02_009`（僅驗不提前開通） | `XFAIL (G9)` | `contracts_entitlements/service.py` `create_contract_amendment`(L575–576) | `python -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k gap_g9` |

## 4. 缺口清單（G1–G9）與 Supervisor 寫入順序協調

以下 9 項（10 個測試）均已於測試實跑版 `9f19af0b9ea733c67393ec1ffab7281bfa5b7ad2` 透過 `--runxfail` 實證在規格斷言失敗（`10 failed, 12 deselected`，退出碼 `1`）。交回 Supervisor 協調 `UX5-PRICING` 與 `UX5-REFUND` 之寫入順序後再排修：

| 缺口 | 受影響案例 | 觸發輸入 | 實際輸出（實跑觀測） | 規格預期 | 應修檔案／symbol | 寫入順序協調 |
| --- | --- | --- | --- | --- | --- | --- |
| **G1** | `A-N01` 步驟 3 | 以 `payment_condition_version="payment-not-required-v1"` 承接並執行 `POST /contracts/{id}/entitlement-evaluations`（無付款） | `contract["state"] == "accepted"`（未生效） | 依契約付款條件判斷，非一律硬寫付款才生效 | `apps/api/src/modules/contracts_entitlements/service.py` `_compute_target`(L1094)；`apps/api/src/modules/subscriptions/service.py` `_active_ids`(L362) | **協調 `UX5-PRICING`**：先定案契約付款條件欄位與 `quote-lifecycle.sql` 交接契約，再改 M02/subscriptions 聚合 |
| **G2** | `A-E01` | 簽署回呼 `document_sha256` 不符後查 `GET /subscriptions/applications/{id}` 與 `GET /applications/{id}/customer-signature` | `customer_signature.state == "pending"`（且 `id=None`）；GET 端點回 `405 Method Not Allowed` | 簽署狀態須區分待簽／待查／失敗，且可唯讀查原簽署會話 | `apps/api/src/modules/subscriptions/service.py` `progress`(L319–320)；`apps/api/src/modules/contracts_entitlements/http.py` `ROUTES`(L171–184) | `UX5-SUBSCRIPTION` 內（若新增 HTTP 路徑須先經 API steward 審核 OpenAPI） |
| **G3**（已修，第 7 節） | `A-E02` | 未來 `intended_effective_at` 已付款，推進時鐘後僅執行 `world.tick()`（不手動呼叫 `evaluate_entitlements`） | 起始日前 `progress.entitlement.state == "locked"`（M02 實際為 `eligible`）；到期後不會自動生效 | 起始日前顯示「已完成前置／等待起始」，到期由背景工作自動重驗條件並啟用 | `apps/api/src/modules/subscriptions/service.py` `progress`(L332)；`workers/tasks/contracts_entitlements/tasks.py` `EntitlementRecheckWorker`(L223) | `UX5-SUBSCRIPTION` 內 |
| **G4** | `B-E01` | `request_changes` 將申辦轉 `review_in_progress` 後，呼叫 `POST /applications/{id}/customer-signature` 重簽 | `409 application_not_signable`；M01 亦無更新原案 `service_selections` 之端點 | 原案版本鏈可補正並產生新版條款、重驗適合度／價格並重新簽署 | `apps/api/src/modules/contracts_entitlements/service.py` `create_customer_signature`(L229–230)；`apps/api/src/modules/customer_identity_application/service.py` | **協調 `UX5-PRICING`**：新報價／條款版本鏈須與 `PRICING` 交接協議對齊，避免兩卡同時改 `subscriptions` |
| **G5** | `B-E02` | 未承接前經 M14 `POST /finance/payment-intents`（無 `invoice_id`）+ `POST /webhooks/payments` 付款成功，再 `decide_company_acceptance(decision="reject")` | M02 `refund_review` 工作數為 `0`（因 `matches_payment` 在 `contract is None` 回 `False`，投影丟棄款項）；M14 付款雖為 `paid`，但 `invoice_id=None` 且掛在 `_placeholder_customer_id`(L295) 的佔位客戶上，以真實客戶送 `POST /finance/refunds/preview` 得 `422 customer_id does not match the original payment`(L1179–1180)；依讀碼，即使客戶相符仍會因 `payment_invoice_not_found`(L1183–1184) 拒收。此退款拒收由一次性探針觀測，不在 `gap_g5` 斷言內 | 已付款不承接必須保留原款項關聯並建退款追蹤（不另建第二筆應收） | `apps/api/src/modules/subscriptions/service.py` `matches_payment`(L397–416)；`apps/api/src/longhao_platform/synthetic_projections.py` `project_payment_condition`(L242–249)；`apps/api/src/modules/finance_control/service.py` `create_payment_intent`(L295)、`_refund_request`(L1179–1187) | **協調 `UX5-REFUND`**：先對齊無契約預收款之 M14 退款契約與寫入順序，再接回 `matches_payment` 與 M02 投影 |
| **G6a**（已修，第 7 節） | `C-N01` 步驟 3 | 開通 `unknown` 後，外部完成原開通，`lookup()` 查得原回執並由 `world.tick()` 回補 | 狀態轉 `acknowledged`、`receipt.received_at` 保留，但 `progress.legendflow` 只有 `state`、`receipt` 兩欄 | 同時保留外部完成時點與本地回補時點（測試暫以 `backfilled_at` 為欄位名） | `apps/api/src/modules/subscriptions/service.py` `sync_active`(L392)、`progress`(L334) | `UX5-SUBSCRIPTION` 內 |
| **G6b** | `C-N01` 步驟 4 | 維持 `unknown`、`lookup()` 為 `None`、契約 `effective` 且權益 `active`，以 `contract-operator` 呼叫 `POST /subscriptions/applications/{id}/activation-sync/retry` | `404`；原命令重送 0 次，狀態仍為 `unknown`；`submissions` 維持 1 筆，契約與付款筆數不變 | 恢復前重驗契約與權益有效後，以同一業務命令重送 1 次並取得回執，不另建訂閱、契約或付款 | `apps/api/src/modules/subscriptions/http.py`；`apps/api/src/modules/subscriptions/service.py` `sync_active`(L386–392) | `UX5-SUBSCRIPTION` 內（新增端點須先經 API steward 審核 OpenAPI） |
| **G7**（已修，第 7 節） | `C-E01` | 開通結果持續 `unknown` 時查詢 `GET /subscriptions/applications/{id}` | `progress.legendflow` 僅 `{"state": "unknown", "receipt": None}` | 顯示原開通事件識別、下次查詢計畫與升級故障狀態 | `apps/api/src/modules/subscriptions/service.py` `progress`(L334)、`sync_active`(L386–392) | `UX5-SUBSCRIPTION` 內；故障升級與 `UX5-OPS` 協調 |
| **G8**（已修，第 7 節） | `C-E02` | 開通 `unknown` 期間終止契約並撤銷權益後查詢 `GET /subscriptions/applications/{id}` | `legendflow.state == "unknown"`、`entitlement.state == "locked"`（M02 實際為 `revoked`） | 顯示「不可恢復：權益已失效／停止舊重試」，不得混淆為待付 `locked` | `apps/api/src/modules/subscriptions/service.py` `progress`(L332–334) | `UX5-SUBSCRIPTION` 內 |
| **G9** | `D-E03` | `POST /contracts/{id}/amendments` 分別傳入重疊期（`starts_at + 10d`）與空窗期（`ends_at + 10d`） | 兩者皆靜默回傳 `201`（重疊時 `service.py:575` 靜默改寫為 `max(effective_at, predecessor.ends_at)`） | 顯示日期差異與重複價金影響並阻擋未經客戶同意之靜默改期 | `apps/api/src/modules/contracts_entitlements/service.py` `create_contract_amendment`(L575–576) | **協調 `UX5-PRICING`**：續約／換期價金與同意版次須與 `PRICING` 協調後再改 |

G6b 的限制：

- 替身沒有「確認未執行」回覆，`lookup() is None` 只代表查無回執，不能證明外部確定未執行。正式修復仍須定義確認未執行的來源證據。
- 替身會忽略重複鍵，因此測試把 `submit` 包一層，模擬「原命令重送後外部執行成功」；外部端是否真能以原鍵冪等執行未驗。
- 重試路徑、`contract-operator` 角色與 `backfilled_at` 都是測試暫用名稱，產品契約定案後須同步改測試，否則 xfail 不會自動提醒缺口已修。
- 已完成或契約失效時應拒絕重試，因端點不存在而未驗，須隨 G6b 修復補測。

### 額外觀測到的非阻斷細節（未單獨列 xfail）

1. **`decide_company_acceptance` 的 CAS 與冪等順序**：`apps/api/src/modules/contracts_entitlements/service.py:369` 在 `_run_command` 檢查冪等鍵之前先執行 `_cas(application.version, expected_version)`。因承接成功後 `world.relay()` 會把 `application.version` 加一（如 `5 -> 6`），客戶端若帶舊 `ETag` 重送同鍵會獲 `412 stale_version`（不會建第二份契約），改帶新 `ETag` 重送同鍵才會回 `200` + `Idempotency-Replayed: true`。已在 `test_uc04_a_n01` 一併驗證。
2. **`synthetic_projections.py:535` 的 dev 投影遺漏**：`application.company_decided` 投影為 `(project_application_to_m02, project_company_decision_to_m03)`，未同步更新 M03 快取的已簽申辦版本；導致 `request_changes` 後若再送 `suitability-assessments` 會回 `412 stale_version`。屬測試／開發投影層細節，非產品服務邏輯缺口；本卡未修改 `synthetic_projections.py`。
3. **跨模組退款待查投影**：`D-E02` 雙時間線已在 M02/M14 各自端點驗證成立，但 S04.3／`subscriptions` 進度摘要尚無直接顯示 `refund_state` 之欄位，建議後續與 `UX5-REFUND` 及母卡 S04.3 UI 整合時一併補齊。

## 5. `AI_COLLABORATION_GUIDE.md` §0.7 驗收對照表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 13 案皆有具名測試或可重現缺口 | [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)（12 行為測試 + 10 `strict xfail` 缺口測試）；本文 §3–§4 | `origin/dev@9f242240` 無 UC-04 逐案測試 → 13 案全覆蓋 | T 退出碼 `0`（`12 passed, 10 xfailed, 0 failed, 0 skipped`）；G 退出碼 `1`（`10 failed`）；實跑版 `9f19af0b` | G1–G9 為產品缺口，未修產品碼，不得算作通過 |
| 正式 API／服務入口並核對終態、版本、原件關聯與副作用筆數 | 業務命令經 `PlatformRuntime.bootstrap` + `create_app` 的 `/api/v1` 路由，背景作業經 `world.tick()`，結果另以 M01/M02/M14 repository 快照核對。**另有直接寫入替身、包裝方法與改時鐘，逐項列於 5.1** | 不適用（新增測試）→ 每案驗證終態、版本遞增、原件／收據引用與 `contracts`/`entitlements`/`acceptance_decisions`/`sessions`/`outbox`/`jobs`/`payments`/`refunds`/`submissions` 筆數 | 同上；實跑版 `9f19af0b` | `B-E02` 通過測試的付款條件為注入值，不算正式路徑證據；5.1 各項未驗範圍同列為限制。外部供應商為 synthetic/fake；PG16 跨重啟與交易回滾引用 DEV-5（[test_ux5_subscription_persistence.py](../../diagnostics/test_ux5_subscription_persistence.py)） |
| 含越權遭拒、同鍵重送不重複建契約或權益、開通未知不另建訂閱 | `test_uc04_a_n01`、`b_n01`、`c_n01`、`c_e01`、`d_n01` | 不適用 → `sales`/`member-b`/`contract-operator`/`member-a` 越權皆 `403`/`404`；同鍵與同 `handoff_id` 重送回 `Idempotency-Replayed: true`；未知期間 `submissions_for(app_id)` 恆為 `1` | T 退出碼 `0`；實跑版 `9f19af0b` | `decide_company_acceptance` 需新 `ETag` 才會進冪等重播（見 §4 細節 1） |
| 已符合案例零略過，缺口 `strict xfail` 另計 | 同上，全文零 `pytest.skip` | 不適用 → `12 passed, 10 xfailed, 0 failed, 0 skipped` | T 退出碼 `0`；G `--runxfail -k gap_g` 退出碼 `1`（`10 failed`） | Hosted CI 與 Claude 獨審待候選交接後收錄 |
| 對照文件逐案列步驟、測試名、結果、程式位置與重現命令 | 本文 §3–§4 | 不適用 → 13 案與 G1–G9 全數列出 | `python scripts/validate_docs.py`（見提交前檢查） | 絕對路徑已排除 |
| `ux5_subscription` 與既有 `contracts_entitlements` 皆退出 0 | [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)；既有 `tests/modules/contracts_entitlements/` | 基線 `contracts_entitlements` 42 過；新增 `ux5_subscription` 12 過 10 xfailed | T 退出碼 `0`；R1 退出碼 `0`（42 passed, 0 skipped）；R2 退出碼 `0`（5 passed, 0 skipped） | `tests/modules/contracts_entitlements` 與 `qa/` 須分開執行（各自 `conftest.py`） |
| 差異僅含兩個指定檔案、同版 CI 與 Claude 獨審 | `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py`、`tests/modules/ux5_subscription/ux5-subflow-behavior.md` | 不適用 → 兩檔新增，無產品／既有測試／`qa/`／CI 修改 | `git diff --name-only origin/dev...HEAD`；同版 CI 與獨審由 candidate lifecycle 記錄 | 瀏覽器證據、`UX5-FOUNDATION` 前置與母卡 `UX5-SUBSCRIPTION` 最終驗收全部保留 |

### 5.1 模擬範圍與直接寫入點

下列寫入都不經 HTTP。「共用」指 fixture 或 onboarding 協助函式，影響全部案例。

| 注入點 | 受影響案例 | 用途 | 因此未驗 |
| --- | --- | --- | --- |
| `SyntheticApprovalAuthority.approve` | 共用 | 核定服務可顯示與啟用 | 公司核定的取得、撤回與到期 |
| M14 `tax_mappings.approve`、M02 `webhook.register_key` | 共用 | 登錄稅務對應與簽章回呼金鑰 | 稅務對應核定流程、真實簽章驗證 |
| M01 `identity_provider.register`、`world.link_customer`、`world.register_asset` | 共用 | 提供已驗證身分、會員連結與原件 | 真實身分驗證、會員綁定、檔案上傳與掃描 |
| M03 `matching_inputs.set_catalog` | 所有建立 `model_signal` 申辦的案例；`B-E01` 另用來改價與改版 | 提供模型清單與報價 | 型錄與報價的正式發布；`B-E01` 只驗舊條款被擋，未驗價格如何變更 |
| M03 `matching_inputs.set_profile_facts` | 同上 | 以正式適合度評估的 ID、版本補上允許風險 | 風險屬性由評估答案推導的過程 |
| M02 `payments.set_condition` | 僅 `B-E02` 通過測試 | 寫入不存在於 M14 的付款參照 | 原款項關聯、正式付款投影、退款完成 |
| LegendFlow 替身 `mode = "unknown"` | `C-N01`、`C-E01`、`C-E02`、G6a、G6b、G7、G8 | 送出後無回覆 | 真實逾時、斷線與錯誤回覆 |
| LegendFlow 替身 `acknowledge` | `C-N01`、`C-E02`、G6a；G6b 在重送時呼叫 | 模擬外部完成原開通 | 真實外部完成時點與回執內容 |
| `monkeypatch` 包裝替身 `submit` | 僅 G6b | 記錄重送並模擬外部執行 | 外部端對原鍵的冪等處理 |
| `monkeypatch` 改 M02 `_clock` 與 `subscriptions.service.utc_now` | `A-E02`、G3 | 推進到服務起始日後 | 其他模組時鐘未同步推進，未驗真實排程到期 |
| M14 `refund_provider.register(..., "timeout")` | 僅 `D-E02` | 讓退款執行結果未知 | 真實金流逾時與查詢 |

簽署、AML 篩檢、付款與退款回呼走正式 webhook 路由，內容為合成資料。`A-E02` 的起始日前 AML 拒絕與 `B-N01` 的 AML 補正，現在都經 M04 篩檢、`/aml/cases/{id}/actions` 與 `/aml/cases/{id}/decision`，再由事件投影更新 M02，不再直接寫入 `gates.set_clearance`。該投影是合成環境的替身接線，正式環境 M02 改讀資料庫的部分未驗。

### 5.2 獨審 `9090c16b` 退修對照

| Finding | 修改位置 | 舊版重現 → 修正版結果 | 證據 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| F1：G6 在已完成後才要求重試 | `_unknown_activation`、`gap_g6a`、`gap_g6b`、`SpecGap` | 用暫時的模擬修復（回補時點，加上只允許未完成且有效時重試、已完成回 `409`）比較：`9090c16b` 的 `gap_g6` 仍記 `1 xfailed`，未提醒缺口已修；修正版兩例都報 `XPASS(strict)`。改用只回 `202` 而不重送的空端點時，修正版維持 `2 xfailed` | `-k gap_g6` 加暫時外掛；模擬修復未提交，產品碼未改 | 第 4 節 G6b 限制 |
| F2：`B-E02` 通過範圍過大 | `test_uc04_b_e02_reject_with_injected_payment_condition_queues_one_refund_review_and_keeps_existing_service`；第 3 節 | 舊版宣稱保留款項關聯，並以 `None` 代表退款完成 → 改名、註明注入點與正式路徑不可達，刪除退款完成段落 | T 通過；G5 仍為 `XFAIL` | 原款項關聯與真實退款待 G5 修復 |
| F3：未揭露直接寫入 | 5.1；`screen_aml`、`resolve_aml_case` | 舊版 `A-E02`、`B-N01` 直接寫 `set_clearance` → 兩案改走 M04 正式 API；`B-N01` 另驗補正前 `422`、舊 clearance `412` | T 通過 | 5.1「因此未驗」欄 |
| 建議：`D-N01` 續約期間狀態 | `test_uc04_d_n01_*` | 註解誤稱 `eligible` → 斷言新期間為 `locked`，且起日等於原期間迄日 | T 通過 | 新期間到期啟用未驗 |
| 建議：`C-E02` 新申辦 | `test_uc04_c_e02_terminated_contract_*` | 只驗負向 → 另驗不帶原契約可建立新申辦 `201`，舊契約仍為 `terminated`，未增加契約或開通 | T 通過 | 新申辦後續簽署與承接由 `A-N01` 類流程涵蓋，本案未走完 |

## 6. 保留給原卡 `UX5-SUBSCRIPTION`

- 瀏覽器畫面證據（S04.1、S04.2、S04.3）、`UX5-FOUNDATION` 前置整合與母卡最終驗收。
- DEV-4 [acceptance-host.patch](../../../project/ux-v5-evidence/UX5-SUBSCRIPTION/acceptance-host.patch) 之正式接回與 DEV-5 PostgreSQL repository 替換。
- G1–G9 的產品修復（須依 §4 由 Supervisor 協調 `UX5-PRICING`、`UX5-REFUND` 與 API steward）。
- 真實 LegendFlow、電子簽章、金流與 KYC/AML 外部整合契約測試。

## 7. 母卡修復紀錄：G3、G6a、G7、G8 與 Checkout 一般錯誤

基準 `origin/dev@6ab5e3f14b9d442e9295eb003ec03da0298d4741`。修復前先在該版本的獨立匯出目錄以 `--runxfail -k gap_g` 重跑 G1 至 G9：10 案全部停在 `SpecGap`，沒有 fixture 或前置條件錯誤。

### 7.1 逐項結果

| Finding | 修改位置 | 舊版重現 → 修正版結果 | 測試 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| **G8** 契約終止後仍顯示待查與待付 | `subscriptions/service.py` `_entitlement_state`、`_activation`；`ProgressPanel.tsx` `ActivationNotice` | `('unknown', 'locked')`，M02 為 `revoked` → `stopped`、`revoked`，畫面顯示「不可恢復：權益已失效」。遲到的回執與逾時查詢都不會恢復或升級 | `test_uc04_c_e02_progress_stops_activation_after_contract_terminated`；畫面 9、10、11 | 終止後若外部其實已開通，尚無關閉網站權限的命令 |
| **G6a** 回補沒有本地時點 | `sync_active` | 只有 `receipt`、`state` → 外部完成時點 `receipt.received_at` 與本地 `backfilled_at` 並存，之後重跑不改動。送出當下就取得的回執不算回補 | `test_uc04_c_n01_recovered_receipt_*`、`test_uc04_c_n01_receipt_returned_*`；畫面 12 | 時點存在記憶體，持久化待 DEV-5 儲存結構接回，該提案尚無 `backfilled_at`、`next_check_at`、`escalation_required_at` 欄 |
| **G7** 待查沒有原事件與查詢計畫 | `sync_active`、`_activation`、`RECHECK_INTERVAL` | `{'state': 'unknown', 'receipt': None}` → 內部人員可見原事件識別、送出、最後查詢、下次查詢與須升級的時點 | `test_uc04_c_e01_unknown_sync_*`、`test_uc04_c_e01_unanswered_lookup_*`；畫面 5 至 8 | 15 分鐘間隔是合成值，正式值 **TBD**。只標示須升級，**不會**自動通知資訊維運或開立事故，須與 `UX5-OPS` 接線 |
| **G3** 起始日不會自動啟用 | `workers/tasks/contracts_entitlements/tasks.py` `DueStartWorker`；`contracts_entitlements/plugin.py` | `('locked', 'accepted')` → 起始日前為 `eligible`，到期自動重驗並啟用一次。等待期間 AML 被拒則轉 `suspended`，不送出開通 | `test_uc04_a_e02_due_start_*` 兩案；畫面 13 | 續約期間不自動啟用，付款條件待 G1、G9。正式排程未接 |
| **Checkout** 一般錯誤看不到 | `Checkout.tsx` | 錯誤顯示在方案清單上方，送出後焦點遺失 → 顯示在送出按鈕旁並移入焦點與捲動；使用者已移到區塊外則不搶焦點。斷線或非 JSON 回應說明結果未確認，重送沿用原識別碼。方案清單失敗可原地重載 | 畫面 1 至 4 | jsdom 沒有版面，只驗捲動要求與焦點；1440×900 可視範圍待 Windows 驗收環境 |

「畫面 n」指 [subscription-states.test.mjs](../../../apps/admin/tests/subscription-states.test.mjs) 的第 n 案。同一檔案放進修復前版本執行，13 案全部失敗。

契約 `SubscriptionProgress` 只新增列舉值與選填欄位：`entitlement.state` 加 `eligible`、`suspended`、`expired`、`revoked`，`legendflow.state` 加 `stopped`。原事件、查詢計畫與回補時點只回給內部人員，會員仍只收到 `state` 與 `receipt`。

查詢來源無回應時的行為也一併改變：尚未送出者不會送出，因為無法排除先前已送出；已送出者保留最後一次有回覆的查詢時間並照計畫升級。原本單一查詢例外會中斷其他申辦的同步。

### 7.2 其餘缺口的處理

G1、G2、G5（M02 部分）、G6b、G9、G10 在提交 `f4e4be36` 修復，原 `strict xfail` 改為一般測試。第 3、4 節保留 DEV-6 當時的觀測，現況以第 8 節為準。實跑結果見 8.6。

## 8. 差異表：UC-04 與 S04.1 至 S04.3

對照基準是已合併的 `UX4-SUBSCRIPTION`。「原狀」是 v4 的情形，「現況」是本分支。測試檔縮寫：

- **P**：[test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)
- **Q**：[test_ux_v5_subscriptions.py](../../../qa/test_ux_v5_subscriptions.py)
- **D**：[subscription-change.test.mjs](../../../apps/admin/tests/subscription-change.test.mjs)
- **S**：[subscription-states.test.mjs](../../../apps/admin/tests/subscription-states.test.mjs)
- **L**：[subscription-layout.test.mjs](../../../apps/admin/tests/subscription-layout.test.mjs)，1440×900 與 1280×800 真實 Chrome，只在託管 CI 執行

### 8.1 子流程步驟

| 步驟 | 原狀 | 現況 | 測試 |
| --- | --- | --- | --- |
| A-1 驗證簽署、方案、評估與版本 | 已符合 | 沿用 | P `a_n01`、`a_e01` |
| A-2 自動彙總承接條件，需人工才開 S04.2 | 需修改：唯一可承接的 `company_acceptor` 讀不到申辦（M01 回 404），抽屜無法使用 | 已補：M02 新增唯讀 `get_company_acceptance_review`，提供命令所需的版本與引用 | Q `test_the_acceptor_reads_*`；D 承接案例只用 `company_acceptor` |
| A-3 收款條件依契約 | 需修改（G1） | 依契約條件，另核對首期與續期的原發票，錯期或錯服務不開通（§11.10） | P `a_n01_payment_is_a_condition_only_*`、`d_e03_*`，Q `test_first_payment_*` |
| A-4 每份契約獨立權益 | 已符合 | 沿用，另列同客戶其他有效契約 | P `a_n01`、`d_n01`；Q |
| A-5 同步並取得可用回執 | 需修改，續約沿用舊期回執（R1） | 已補當期權益與組合比對，缺回執列為網站待查 | P `a_n01`、`review_r1_*`、Q `test_a_case_always_shows_*` |
| B-1 定位阻塞項，一般角色只見中性限制 | 需修改：只有分欄，沒有阻塞項與清單，須自行輸入申辦 ID | 已補：`waiting_on`、案件摘要與依下一處理人分類的清單。清單給契約營運與承接人，客戶作業員沿用 M01 申請佇列 | Q；D 案件摘要、清單 |
| B-2 判斷補正或不承接，列明修正項 | 缺：只有理由代碼 | 已補：退回必須列補正項目，每項有負責人 | Q；D `a return names *` |
| B-3 確認對客內容與已收款處理 | 缺 | 已補：對客說明預覽、原款項編號與處理原則 | D |
| B-4 補正後回原案重評，或結束並連原款項 | 需修改（G4、G5、G11） | 已補：更正要求由 M01 向客戶提出，新版核對後在原案承接；條款或簽署退回後可在原案改選、重評並重簽（8.4）。G5 已補 M02 部分 | P `b_n01_*`、`b_e01_*`、`b_e02_*`；D |
| B-5 回覆結果與未受影響服務 | 缺 | 已補：會員進度頁顯示公司回覆與其他有效契約。**尚無主動通知** | Q；D |
| C-1 內部權益與前台分欄 | 已符合 | 沿用 | P `c_n01`；S |
| C-2 查原開通事件 | 需修改（G7） | 已補原事件識別與自動查詢計畫。人工只能經「恢復原開通事件」查來源：有回執就回補，未確認未執行就拒絕重送 | P `c_e01_*`；S |
| C-3 回補證據，保留兩個時點 | 需修改（G6a） | 查回後核對當期權益與回執。過期或回執不符時不回補 | P `c_n01_recovered_*`、S、Q、§11.13、§11.17 |
| C-4 確認未執行且仍有效才恢復同一命令 | 缺（G6b） | 來源查詢期間若契約或權益版本改變，先停止。重讀後仍有效才能繼續原事件 | P `c_n01_retry_*`、D、Q、§11.17 |
| C-5 核對可用並說明服務異常 | 已符合：分開顯示網站可用狀態 | 沿用。補償依 UC-14 原案處理 | P；S |
| D-1 選定契約與關係 | 需修改：續約、終止沒有關係選擇 | 已補 | D |
| D-2 核對新條件與客戶同意 | 需修改（G9、R2、R3） | 伺服器核對核定方案及會員本人同意文件，來源限制見 §9 | P `d_e03_*`、`review_r2_*`、`review_r3_*`、D |
| D-3 確認生效日與權益影響 | 需修改（G10） | 已補：到約定生效日才截止 | P `d_n01_future_*`；D |
| D-4 生效日調整並重新彙總權益 | 已符合 | 沿用 | P `d_n01` |
| D-5 履約截止與退款分別追蹤 | 需修改：退款沒有出現在契約畫面 | 已補兩條時間線與原退款連結 | P `d_e02`；D |

### 8.2 例外

| 例外 | 現況 | 測試 |
| --- | --- | --- |
| A-E01 簽署缺失或版本錯誤 | 已符合：區分待簽、待查、未成立，可查原簽署 | P `a_e01_*`；D |
| A-E02 起始日未到 | 已符合：到期自動重驗後啟用一次 | P `a_e02_*`；S |
| B-E01 補正期間改服務 | 已符合：原案改版後須重評適合度並重簽；前版簽署、評估、版本與遲到結果都不能用於新版（8.4） | P `b_e01_*`；D `a member chooses other terms *` |
| B-E02 已付款但不承接 | 已符合 M02 範圍：保留原款項並建立一筆退款評估。無契約款項的 M14 退款仍受 `payment_invoice_not_found` 阻擋，須由 `UX5-REFUND` 處理 | P `b_e02_*`；D |
| C-E01 查原結果仍未知 | 查明前不重送。首次查詢斷線也排程。升級故障只標示，未接 `UX5-OPS` | P `c_e01_*`、S、L、Q、§11.13 |
| C-E02 恢復前契約已終止 | 已補。首次查詢、人工和自動恢復跨過有效期均停止，保留原紀錄 | P `c_e02_*`、S、Q、§9.3、§11.13 |
| D-E01 客戶不同意新價 | 已符合：可取消新價，原約不變 | P `d_e01`；D |
| D-E02 退費執行待查 | 已符合：查明只更新財務結果 | P `d_e02`；D |
| D-E03 空窗或重疊 | 已符合：顯示相差天數並阻擋，不改日期 | P `d_e03_*`；D；L |

### 8.3 畫面狀態

| 畫面／狀態 | 現況 | 測試 |
| --- | --- | --- |
| S04.1 正常自動推進 | 已符合：九列條件各有狀態、依據、責任與下一步，只有阻塞項標示 | D；L |
| S04.1 款項待查 | 首期與續期顯示唯一相符的待查交易，提示勿再次付款。多筆相符不猜編號，已收款但明細不符保留原款 | D、Q、§11.5、§11.10、§11.13 |
| S04.1 簽署結果未知 | 已符合：顯示原事件與最後查詢時間，不提供重簽 | D |
| S04.1 前台未開通 | 首查中斷顯示阻塞與查詢安排，會員不顯示內部編號。續期未取得新回執仍待查 | P `review_r1_*`、S、L、Q、§11.13 |
| S04.1 資料載入錯誤 | 已符合：保留最後成功時點，不顯示為待簽或未付款。清單失敗也不顯示為無案件 | [ux5-progress-load-recovery.test.mjs](../contracts_entitlements/ux5-progress-load-recovery.test.mjs)；D |
| S04.2 待決定 | 逐項核對服務。未評估、待重評或否決都阻擋承接，S04.1 與承接抽屜顯示同一申辦的待重評狀態 | D、L、P、Q、§11.18 |
| S04.2 客戶更新條件 | 已符合：版本衝突保留草稿，重看新版後再決定。客戶改版後，原簽署不再可選，待重簽 | P `b_e01_revised_*`；D |
| S04.2 暫無合格容量 | 已補：沒有可行安排時不可承接。延後起始須附客戶同意證據，伺服器核對歸屬及文件摘要（§9）。**容量來源與最早可承接日期未核定（TBD）**，由承接人判斷 | P `b_n01_without_capacity_*`；Q；D |
| S04.2 無權限 | **部分符合**：顯示待授權承接人處理，財會收款不能替代。現有工作項目沒有承接的轉派命令，其他承接人可由「待公司決定」視圖接手 | Q；D |
| S04.3 等待客戶同意 | 改價或改日期時清除先前填入的同意證據，伺服器仍須核對公司條件 | P `d_e03_*`、D |
| S04.3 終止已生效，退款待查 | 已符合：兩行並列 | D |
| S04.3 續約尚未開始 | 已符合 | D |
| S04.3 原契約仍並行 | 已符合：分列受影響與保留的權益。**待發內容未列**，須由 `UX5-DELIVERY` 提供讀取介面 | D；L |

S04.1 的 KYC、適合度阻塞項只顯示負責人。這兩項原工作的讀取權限不含可看申辦進度的角色，因此不提供連結。處理期限未核定，一律標示待核定。

### 8.4 G4 與 G11：原案改版、重簽與更正要求（已修）

**修正前重現**，版本 `bb5b18daee5376c152ab99b2c2015006669f40f9`：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider --runxfail tests/modules/ux5_subscription -k "gap_g4 or customer_data_question"
```

退出碼 1，2 failed、1 passed，兩項都停在 `SpecGap`：

| 缺口 | 修正前 | 修正後 |
| --- | --- | --- |
| G4 | 以 `contract_terms` 退回後重簽：`409 application_not_signable` | `202`。原案可改選、重評、重簽並承接 |
| G11 | 以 `customer_data` 退回、取消、另開申辦後承接：`200`，成立契約 | `422 gate_not_satisfied`，直到客戶送出資料並經人員核對 |

兩項的 `xfail` 標記已移除，斷言沒有放寬，G11 另加上核對後承接成立。`54554eb6` 時本套件已沒有 `xfail`；之後新增的三例屬 `UX5-MATCH`，見 8.4.4。

#### 更正要求（G11）

| 步驟 | 位置 | 行為 |
| --- | --- | --- |
| 讀項目 | M01 `get_company_return_items`；M02 `customer_data.py` `M01CustomerData.at` | 只回代碼與名稱，不含答案。以決定當下的收件版本計算，承接命令與 M01 用同一時點，不會因途中收到新版而對不上 |
| 分辨三種結果 | `RegistrationItems.state` | `available`、`no_registration`（網站尚無收件）、`unknown`（讀不到）。讀不到一律擋下送出 |
| 作成決定 | `_check_requested_fields` | 有收件而未選項目回 `422`。沒有收件時送空清單，決定保留 `no_items_reason: no_registration` |
| 送達 | `CompanyReturnWorker` | 每次先以決定編號查 M01（`get_company_return`），查無才送出，因此回覆遺失或租約逾期都不會重複要求。M01 明確拒絕時停下等人處理 |
| 送達前 | `_kyc_held` | M01 確認前，同一人（含已合併的客戶紀錄）的新承接視為 KYC 待更新。只影響新承接，不改變已生效的契約 |
| 顯示 | S04.2「客戶資料更正」 | 待確認、已提出、保留疑點及原因、未被接受 |

M01 讀取入口只給契約服務身分。公司承接人經 S04.2 取得項目，仍讀不到收件內容。

#### 原案改版與重簽（G4）

| 步驟 | 位置 | 行為 |
| --- | --- | --- |
| 判斷可否改版或重簽 | M02 `signature_returned` | 只有目前簽署因契約條款或簽署被退回時可以。重簽、改版與承接共用這一條規則 |
| 會員改選 | `POST /subscriptions/applications/{id}/revision`；`Subscriptions.revise` | 限本人，須帶 `If-Match`。價格與模型由 `_terms` 取自公司目前條款，客戶不能自填價格或改前約。前一版保留於 `replaced` |
| 原案換新條件 | M01 `revise_application` | 申辦編號、客戶、用途與前約不變，版本加一並回到待簽署。清除簽署與適合度，**保留 KYC 與 AML** |
| 通知 | 新事件 `application.revised` | M02 更新條件並移除舊適合度 |
| 內容不變只重簽 | M01 consumer | 新簽署取代被退回的簽署，審查結果沿用 |
| 前版遲到的評估 | M01 consumer | 不套用，事件不失敗 |
| 前版簽署頁的遲到回呼 | `SignatureSession.replaced_in` | 保留簽署證據，不成為有效簽署 |
| 承接 | `decide_company_acceptance` | 只認 M01 記錄的目前簽署，其他回 `409 customer_signature_superseded` |

實作中另發現一項問題並已修正：兩個模型的服務與價格可以完全相同，只比對條件內容會把舊模型的簽署當成新版有效。因此改以「簽署頁於退回後開啟，而申辦已回到待簽署」判斷。

#### 原訂五類案例

| 案例 | 測試（P） |
| --- | --- |
| 退回、改選、重評、重簽、承接，只成立一份契約，並走到收款與網站開通 | `b_e01_revised_terms_are_assessed_signed_and_accepted_as_one_contract` |
| 內容不變只重簽，M01 與 M02 目前簽署一致（已審查與未審查） | `b_e01_unchanged_terms_can_be_signed_again_and_accepted` |
| 舊簽署、舊評估、舊版本與遲到回呼 | 上述第一案、`b_e01_late_results_of_the_earlier_version_*` |
| 未退回、已承接、已不承接、已取消、非本人、其他角色 | `b_e01_a_revision_is_refused_without_a_trace`、`b_e01_a_decided_application_cannot_be_revised` |
| 既有有效契約與權益不變 | 上述第一案逐欄比對 |

更正要求另有：`b_n01_a_corrected_and_checked_version_*`、`b_n01_an_unknown_result_*`（M01 已記錄與未記錄兩種）、`b_n01_a_return_m01_refuses_*`、`b_n01_without_a_website_receipt_*`。M01 端為 `c_e02_the_contract_service_reads_item_names_but_no_answers`、`c_e02_a_return_before_the_first_receipt_needs_no_item`，以及 PostgreSQL 的 `test_revised_terms_and_the_next_signature_are_persistent`。

#### 對照 UX5-PROFILE 退修項 N2

| 案例 | 結果 | 測試 |
| --- | --- | --- |
| 更正未結，客戶在原案改版 | 可以改版與重簽，但疑點不解除，承接仍被擋 | `b_e01_a_customer_question_stays_open_while_the_terms_are_revised` |
| 更正未結，取消後另開申辦 | 新申辦不可承接，核對新版後才可 | `b_n01_customer_data_question_outlives_the_withdrawn_application[customer_data]` |
| 其他退回原因 | 不擋下一件申辦 | 同上 `[service_capacity]` |
| 已有有效契約 | 不受影響 | 同上，以及 M01 `c_e02_a_company_return_holds_*` |

#### 尚未涵蓋

- **資料庫限制須由 UX5-PROFILE 的提案放寬**：`database/proposals/ux-v5/profile/registration-review.sql` 的 `customer.company_return.item_codes` 要求 1 至 20 項，與「沒有收件時可留空」不符。該檔不在本卡範圍，未修改。使用 PostgreSQL 時，空清單的退回會被資料庫拒絕，工作重試後停在待處理，新承接維持被擋；記憶體組合不受影響。須改為：只有 `held_reason = 'no_registration'` 時允許 0 項。
- 改版各版的 PostgreSQL 保存已寫入儲存提案並實跑（[儲存驗證 §7](../../diagnostics/ux5-subscription-persistence.md#7-原案改版)），服務尚未接上。

#### 8.4.1 已退回重簽的原簽署仍可承接（已修）

- **重現**：申辦完成簽署與審查後，承接人以 `contract_terms` 或 `customer_signature` 退回補正，接著用同一份簽署送出承接。`77266e17` 回 `200` 並建立契約，等於略過補正。
- **原因**：`decide_company_acceptance` 只核對簽署屬於本申辦與契約包版本，沒有核對先前的退回決定。原有 `b_e01` 測試同時更換了報價，因此只驗到條款不符。
- **修正**：`contracts_entitlements/service.py` 對這兩種退回所指的簽署回 `409 customer_signature_superseded`，之後再以其他項目退回也不會解除。S04.2 顯示「已退回，待重新簽署」並停用承接，退回補正與不承接仍可用。契約檔未變更，`409` 原已列在此命令的回應中。
- **不受影響**：退回項目不需重簽時（例如服務容量），仍可用原簽署承接。適合度與客戶資料退回後，由承接人依目前審查結果重新判斷。
- **後續**：客戶可在原案改版或重簽，見 8.4。

#### 8.4.2 公司退回後無法重評適合度（已修）

- **重現**：審查完成後，承接人以 `suitability` 退回，適合度審查人以申辦目前版本重評。`2dc88d3b` 一律回 `412 stale_version`，重新整理也相同，原案無法補正。以 `customer_data` 退回後重評也一樣。
- **原因**：每次公司決定都使 M01 申辦版本加一，但 M03 保存的申辦版本沒有更新。
- **修正**：`synthetic_projections.py` 的 `project_company_decision_to_m03` 一併更新 M03 的申辦版本。契約檔未變更。
- **測試**：P `b_n01_a_suitability_return_is_reassessed_*` 走完退回、重評、拒絕舊評估、以新評估承接並成立契約。
- **與 G4 的關係**：改版後的重驗適合度也依賴這項修正。

#### 8.4.3 客戶資料退回時帶出更正項目（第一段紀錄）

以下為第一段當時的紀錄。其中「M01 尚未提供讀取入口」與「沒有程式送出這項工作」已由 8.4 取代。

第一段修正，產品碼版本 `2a5772077ecc88ead9d21596d686fa4741251e19`，已合併含 PR #558 的 `origin/dev@8bc15462`。沒有修改 M01。

**修正前重現**（`05ee884c`，正式 API）：

| 送出內容 | 修正前 | 修正後 |
| --- | --- | --- |
| `customer_data` 加 `requested_fields` | `422 validation_failed`，`unsupported fields: requested_fields` | `200`，決定與待送要求各一筆 |
| `customer_data`，不帶項目 | `200`，決定已成立，但沒有項目，也沒有待送要求 | `422 validation_failed`，沒有副作用 |
| S04.2 選「客戶基本資料」 | 沒有項目可選，直接送出 | 須先選 1 至 20 項 |

- **項目來源**：M02 只透過 `RegistrationItemsPort` 取得代碼與名稱，M02 與前端都沒有寫死清單。M01 尚未提供讀取入口，所以正式組合目前一律是「未知」，**以客戶資料退回會被擋下**，其他退回原因不受影響。測試中的清單由注入點提供，不代表 M01 已接通。
- **讀不到清單**：S04.2 顯示「可更正的項目未知」並停用送出，可重新讀取，草稿保留。伺服器回 `422 registration_items_unknown`。清單是空的也不能送出。
- **保存**：決定與 `company_return_correction` 工作在同一交易寫入，工作帶原 `decision_id` 與決定時間。**目前沒有程式送出這項工作**，由第二段接到 M01。
- **資料庫**：項目存於既有的 `contract.acceptance_decision.evidence_snapshot`（`jsonb`），沒有新增欄位或提案。
- **重送**：同一命令以目前版本重送，回原結果，之後讀不到項目清單也一樣。以舊版本重送仍回 `412`，沿用既有斷言；[API 文件 §5.2](../../../docs/09-api-events.md) 對同鍵重送沒有這項例外，屬既有差異，本次未改。兩種情況都只有一筆決定與一筆要求。
- **權限**：項目清單只回給公司承接人，契約營運讀同一份資料時沒有這個欄位。

| 要求 | 案例 |
| --- | --- |
| 命令、儲存與讀回 | P `b_n01_a_customer_data_return_names_the_items_to_correct` |
| 重送只有一筆；同鍵不同內容拒絕 | P `b_n01_sending_the_same_return_again_records_one_request` |
| 未知、未帶、格式錯誤、不在清單內都拒絕且無副作用 | P `b_n01_a_return_without_checked_items_is_refused_without_a_trace` |
| 過期版本與越權拒絕 | P `b_n01_a_return_is_refused_for_an_old_version_or_another_role` |
| 其他退回原因不受影響 | P `b_n01_other_returns_do_not_need_the_items` |
| S04.2 選擇、切換原因、伺服器拒絕、清單未知／缺漏／空白 | D，6 案 |


#### 8.4.4 兩項服務的適合度與承接結果

S04.1、S04.2 與承接命令讀同一個 M02 適合度關卡。S04.2 不會顯示通過、送出後才被拒絕。每例都比對畫面狀態、承接回應與契約數。

| 評估情形（申辦含 `RESEARCH_ACCESS`、`leveraged_fx` 兩項） | S04.2 與承接一致 | 該不該承接 |
| --- | --- | --- |
| 兩項都適合 | 一致，承接 | 符合 |
| 合評否決其中一項 | 一致，拒絕 | 符合 |
| 先後分別評估，都適合 | 一致，承接 | 符合 |
| 否決一項後，只重評另一項為適合 | 一致，保留原否決，拒絕 | 符合 |
| 只評估第一項，或只評估第二項 | 一致，待評估，拒絕 | 兩例符合 |

以下為 #588 歷史紀錄。#613 的單檔交接見 §11.9，三個預期失敗標記均已移除。#607 本次接入的四檔及合成環境複驗見 §11.18。

- **不符合的三例**屬 `UX5-MATCH` 退回項 R2 與「從未評估仍可承接」，由 PR #588（`868db241`）修正，本卡不重複修改。修正前，兩項服務的申辦只要最近一次評估適合就能承接。本卡販售的方案都只含一項服務，不受影響。
- **與 PR #588 合併時須處理**：兩邊都改 `synthetic_projections.py` 的 `project_suitability_gate`，會有衝突。單獨採用 #588 的版本時，原案改版後的舊評估會重新生效：改選新方案後，只要有人評估任一其他服務，S04.2 就顯示前版的「適合」。解法是逐服務計算時略過改版前的評估（M01 `_assessed_before_revision`）。以暫時探針載入 #588 的兩個函式實測：上表六例都符合，但改版案例失敗；加上述處理後，六例、改版與遲到評估案例共 12 項全部通過。探針未提交。#588 尚未推送的後續修正 `b04424f6` 依讀碼已不會因評估其他服務而觸發這個問題，但仍會把改版前的評估算進去，所以合併時要保留本分支「M01 未採用的評估不改關卡」的判斷，並略過改版前的評估；這一版沒有實測。後合併的一方應移除三個 `needs_match` 標記，並確認 `b_e01_assessing_another_service_*` 仍通過。
- **測試**：P `b_the_decision_sheet_agrees_with_acceptance_for_two_services`、`b_e01_assessing_another_service_does_not_bring_back_the_earlier_assessment`；D `a case whose suitability is *`。暫時讓 S04.2 忽略適合度時，D 的兩案都失敗。

### 8.5 契約變更

| 項目 | 內容 | 相容性 |
| --- | --- | --- |
| `list_subscription_applications` | 新增，依下一處理人分類並分頁，限內部角色 | 新增 |
| `get_company_acceptance_review` | 新增，限公司承接人與契約營運 | 新增 |
| `CompanyAcceptanceRequest` | 新增 `correction_items`、`service_capacity`、`start_consent_evidence_id`。必填欄位改為與伺服器一致，不承接與補正不再要求三項審查引用 | **`request_changes` 必須帶 `correction_items`**，未帶回 `422` |
| `CompanyAcceptanceRequest`、`CompanyAcceptance` | 新增 `requested_fields` | **`correction_items` 含 `customer_data` 時必填**，其他情況帶入則回 `422` |
| `CompanyAcceptanceReview` | 新增 `registration_items`（`available`／`unknown`），只回給公司承接人 | 新增欄位，選填 |
| `SubscriptionProgress` | 新增阻塞項、公司決定、服務期間、關係、方案名稱與其他有效契約。理由代碼只回內部人員 | 新增欄位 |
| `revise_subscription_application`、`SubscriptionRevision` | 新增，限會員本人，須帶 `If-Match` | 新增 |
| `application.revised` | 新增事件，M01 發出、M02 接收 | 新增。M10 原本訂閱 M01 申辦事件的全部，現在是部分訂閱，不要求序號連續 |
| `RegistrationItems.state` | 新增 `no_registration` | 新增列舉值 |
| `requested_fields` | 可為空清單，但只限網站尚無收件 | 有收件時仍須 1 至 20 項 |
| `CompanyAcceptance.no_items_reason`、`CompanyAcceptanceReview.customer_data_return` | 新增 | 新增欄位 |
| `SubscriptionProgress.can_revise` | 新增，只對會員為真 | 新增欄位 |
| `SubscriptionProgress.as_of` | 只有 GET 回傳。命令重送必須得到相同內容 | 選填 |

### 8.6 實跑結果

**修改前基準** `7eb38685ec6bafc1673bceec8ed9910829cb653f`（錨點 `071d8ab9` 合併當時的 `origin/dev`）。以 `PYTHONPATH=.:apps/api/src` 執行，避免載入另一個工作樹的套件。

| 命令 | 退出碼 | 結果 |
| --- | ---: | --- |
| `pytest tests/modules/ux5_subscription` | 0 | 31 passed、1 xfailed（G4） |
| `pytest tests/modules/contracts_entitlements` | 0 | 42 passed |
| `pytest tests/modules/customer_identity_application` | 0 | 219 passed、22 xfailed（屬 `UX5-PROFILE`） |
| `pytest tests/modules/finance_control` | 0 | 53 passed |
| `validate_contracts.py`、`validate_sql.py`、`check_public_repository.py`、`npm run build` | 0 | 通過 |
| `validate_docs.py` | **1** | `get_customer_signature`、`retry_subscription_activation` 沒有 UAT 對應。本卡造成，已補 `UAT-UX5-SUBSCRIPTION-01`、`-02` |
| CI 的 DOM 測試命令 | **1** | 3 項失敗都在 `tests/modules/analytics`：`ux5-cost-conservation` 以 SIGABRT 中止，`ux5-improvement-handoff-ui` 兩案失敗。本卡未改該模組，以下方託管結果為準 |
| `pytest qa` | 未完成 | 主機負載過高，約 55% 時停止。當時的失敗只有 `test_catalog_counts.py`，與 `validate_docs` 同因 |

**修改後，窄範圍**：

| 命令 | 退出碼 | 結果 |
| --- | ---: | --- |
| `pytest qa/test_ux_v5_subscriptions.py qa/test_ux_v4_subscriptions.py` | 0 | 8 passed |
| `pytest tests/modules/ux5_subscription -k "capacity or b_n01 or b_e01"` | 0 | 3 passed、1 xfailed（G4） |
| `node --test apps/admin/tests/subscription-change.test.mjs` | 0 | 16 passed |
| `node --test apps/admin/tests/subscription-states.test.mjs` | 0 | 13 passed |
| `validate_contracts.py`、`validate_docs.py`、`tsc -b` | 0 | 通過 |

`subscription-layout.test.mjs` 在開發機回報 skip，不算通過。

**託管 CI**（以 `workflow_dispatch` 執行既有 `ci.yml`）：

| Run／SHA | 結果 |
| --- | --- |
| [51697309387](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51697309387)／`f43097741c7baad051e80372c0872d72468a440b` | DOM 3447 passed、2 failed：S04.3 抽屜在兩種寬度都橫向捲動。`qa` 305 passed、1 failed：`test_ui_registry.py` 的承接狀態介面。兩項都已修正 |
| [51700107168](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51700107168)／`c34a937ce2b7021748e1cbd3d150af63263a6f12` | `ux5-uat`、PG16 與瀏覽器收證 job 通過。DOM 3449 passed、0 failed、0 skipped，含 S04.1 至 S04.3 的 1440×900 與 1280×800。`qa` 通過。模組套件 3 failed，見下 |
| [51719362607](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51719362607)／`22dd6d1775d7247804d327b426f38e47473f7745` | 六個 job 全部通過，含 `origin/dev@d273b389`。`ux5-uat` pytest 1182 passed；DOM 3449 passed、0 failed、0 skipped，含 S04.1 至 S04.3 的 1440×900；`qa` 306 passed；PG16 共 1486 項、0 skipped。模組套件無失敗：`ux5_subscription` 32 passed、1 xfailed（G4）；`contracts_entitlements` 42 passed；`refund` 19 passed、21 xfailed（屬 `UX5-REFUND`）；`customer_identity_application` 219 passed、22 xfailed（屬 `UX5-PROFILE`） |
| [51747986570](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51747986570)（attempt 1）／`2dc88d3be7e7212da9de34f2ea5420adb55f23c2` | 六個 job 全部通過，含 `origin/dev@4a331bb4`。`ux5-uat` pytest 1182 passed；DOM 3465 passed、0 failed、0 skipped；`qa` 332 passed；PG16 共 1487 項、0 skipped。模組套件無失敗：`ux5_subscription` 35 passed、1 xfailed（G4）；`contracts_entitlements` 42 passed；`refund` 19 passed、21 xfailed；`customer_identity_application` 219 passed、22 xfailed |
| [51769670150](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51769670150)（attempt 1）／`3d91f89f608aa4ae29fe0ca84f0a39b584dd0ed5` | 六個 job 全部通過，含 `origin/dev@0f73cebd` 與 8.4.2 的修正。`ux5-uat` pytest 1182 passed；DOM 3480 passed、0 failed、0 skipped，含 S04.1 至 S04.3 的 1440×900；`qa` 341 passed；PG16 共 1492 項、0 skipped。模組套件無失敗：`ux5_subscription` 37 passed、2 xfailed（G4、G11）；`contracts_entitlements` 42 passed；`refund` 19 passed、21 xfailed；`kyc_suitability` 34 passed；`customer_identity_application` 219 passed、22 xfailed |
| [51785787986](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51785787986)／`15bb8c3e363f7260f0a37e538518873ea9471c20` | 六個 job 全部通過，含 `origin/dev@a52606bf`。**案例數與略過數未讀取**：查詢時 GitHub REST 額度受限，log 無法下載。此版與 `3d91f89f` 之間本卡只改儲存提案、診斷測試與文件，其餘來自合併 `dev`；診斷測試不在此 run 內 |
| [51829074479](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51829074479)／`54554eb6bbdf5468023551b8abed0ccf625c4bac` | 六個 job 全部通過，涵蓋 G4、G11 的修正，含 PR #558。**案例數與略過數未讀取** |

`c34a937c` 的 3 項模組失敗，都已在 `22dd6d17` 消除：

- `customer_identity_application/test_ui_contract.py::test_application_queue_failure_retry_and_customer_context`：客戶作業員同時看到 M01 佇列與新清單。已改為只給契約營運與承接人，本機重跑 20 passed。
- `refund/test_ux5_refund_subflow_behavior.py::test_gap_a_e02_the_original_request_time_is_kept`：缺口 G6 已由本卡修復，`strict xfail` 因此回報 XPASS。
- `refund/test_ux5_refund_subflow_behavior.py::test_gap_a_n01_a_future_end_date_keeps_the_service_until_then`：缺口 G1 已由本卡修復，但前置斷言仍要求登記當下 `terminated_at` 等於未來日期。正確值在 `termination_effective_at`，到期後才寫入 `terminated_at`。

後兩項在寫入範圍補上後，由 `3be43fdb` 改為驗證正確終態，見[退款子流程文件的修復紀錄](../refund/ux5-refund-subflow-behavior.md#修復紀錄g1g6)。

**同步 dev 與 8.4.1 修正後，本機**：`9ce3ca67`，已合併 `origin/dev@4a331bb4`（含 #563、#570）。以 `PYTHONPATH=.:apps/api/src` 執行。同內容的託管結果見上表 51747986570。

| 命令 | 退出碼 | 結果 |
| --- | ---: | --- |
| 修正前 `77266e17` 放入新測試，`pytest tests/modules/ux5_subscription -k "returned_for_signing or needs_no_new_signature"` | 1 | 2 failed（承接回 `200`）、1 passed（不需重簽的對照案例） |
| 修正前 `77266e17` 放入新測試，`node --test apps/admin/tests/subscription-change.test.mjs` | 1 | 16 passed、1 failed（只有新增案例） |
| `pytest tests/modules/ux5_subscription` | 0 | 35 passed、1 xfailed（G4） |
| `pytest tests/modules/contracts_entitlements` | 0 | 42 passed |
| `pytest tests/modules/refund` | 0 | 19 passed、21 xfailed（屬 `UX5-REFUND`） |
| `pytest qa/test_ux_v5_subscriptions.py qa/test_ux_v4_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py qa/test_ux_v5_decision.py` | 0 | 56 passed |
| `node --test apps/admin/tests/subscription-*.test.mjs tests/modules/contracts_entitlements/*.test.mjs` | 0 | 43 passed、2 skipped（不算通過） |
| `validate_contracts.py`、`validate_docs.py`、`validate_sql.py`、`tsc -b` | 0 | 通過 |
| `check_public_repository.py`（乾淨 clone） | 0 | 通過。工作樹內直接執行會因未追蹤的本機 `apps/admin/node_modules` 連結失敗 |

合併時 `api/openapi.yaml`、`api/schema-index.json` 由產生器重建，`openapi.yaml` 與兩側逐項比對 690 個操作與元件，沒有遺失。`qa/test-catalog.json` 的模組案例數改為合併後實際的 214。

**8.4.2 修正後，本機**：產品與測試為 `ef542f45`，其後只改本文件。以 `PYTHONPATH=.:apps/api/src` 執行，這項修正的託管結果見上表 51769670150。

| 命令 | 退出碼 | 結果 |
| --- | ---: | --- |
| 修正前 `2dc88d3b` 放入新測試，`pytest tests/modules/ux5_subscription -k suitability_return` | 1 | 1 failed（重評回 `412 stale_version`） |
| `pytest tests/modules/ux5_subscription` | 0 | 36 passed、1 xfailed（G4） |
| `pytest tests/modules/contracts_entitlements` | 0 | 42 passed |
| `pytest tests/modules/refund` | 0 | 19 passed、21 xfailed（屬 `UX5-REFUND`） |
| `pytest tests/modules/kyc_suitability` | 0 | 34 passed |
| `pytest tests/modules/customer_identity_application` | 0 | 219 passed、22 xfailed（屬 `UX5-PROFILE`） |
| `pytest qa/test_ux_v5_subscriptions.py qa/test_ux_v4_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py qa/test_ux_v5_decision.py qa/test_ux_v4_profile.py` | 0 | 69 passed |
| `validate_contracts.py`、`validate_docs.py` | 0 | 通過 |

**8.4.3 客戶資料退回的更正項目，本機**：`c9b7f922968bf634ff9a6df4af9e156a180ba53b`，已合併 `origin/dev@8bc15462`（含 PR #558），其後只改本文件。以 `PYTHONPATH=.:apps/api/src` 執行。這一版**沒有跑託管 CI**，也不是送審候選。

| 命令 | 退出碼 | 結果 |
| --- | ---: | --- |
| 修正前 `05ee884c` 的畫面，`node --test apps/admin/tests/subscription-change.test.mjs` | 1 | 17 passed、5 failed（都是新增案例；「伺服器拒絕」一案後來才加，未在舊版執行） |
| `pytest tests/modules/ux5_subscription` | 0 | 42 passed、2 xfailed（G4、G11） |
| `pytest tests/modules/contracts_entitlements` | 0 | 42 passed |
| `pytest qa/test_ux_v5_subscriptions.py qa/test_ux_v4_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py qa/test_ux_v5_decision.py qa/test_ux_v4_profile.py qa/test_synthetic_world.py` | 0 | 112 passed |
| `node --test apps/admin/tests/subscription-*.test.mjs tests/modules/contracts_entitlements/*.test.mjs` | 0 | 49 passed、2 skipped（需真實 Chrome，不算通過） |
| `check_contract_generator_parity.py`、`validate_contracts.py`、`validate_docs.py`、`validate_sql.py` | 0 | 通過 |
| `pytest tests/modules/customer_identity_application`（合併後、修正前的 `05ee884c`） | 1 | **285 passed、2 failed**，見下 |

M01 套件的兩項失敗：

- `c_e02_a_company_return_holds_*`：可重現，由本分支的契約造成，見 8.7。
- `c_e02_a_supplement_waits_until_the_original_request_is_confirmed`：單獨重跑通過。它的重試間隔以真實時鐘計，自 2 秒起；當時主機負載約 12。推定為時間敏感，沒有進一步證實。M01 檔案與 `origin/dev` 相同。

**G4、G11 修正後，本機全套回歸**：`54554eb6bbdf5468023551b8abed0ccf625c4bac`，以 `PYTHONPATH=.:apps/api/src` 分目錄執行，退出碼都是 0。

| 命令 | 結果 |
| --- | --- |
| `pytest tests/modules/ux5_subscription` | 59 passed，沒有 xfail |
| `pytest tests/modules/customer_identity_application` | 291 passed（8.4.3 所列的兩項失敗都已消除） |
| `pytest tests/modules/contracts_entitlements` | 42 passed |
| `pytest tests/modules/kyc_suitability` | 34 passed |
| `pytest tests/modules/refund` | 19 passed、21 xfailed（屬 `UX5-REFUND`） |
| `pytest qa/test_ux_v5_subscriptions.py qa/test_ux_v4_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py qa/test_ux_v5_decision.py qa/test_ux_v4_profile.py qa/test_synthetic_world.py qa/test_event_ordering.py` | 123 passed |

**送審前，本機**：`f21e23428fee73b9380eb09ccfaa6e2c09f5f819`，已合併 `origin/dev@998b0ce5`，其後只改本文件。以 `PYTHONPATH=.:apps/api/src` 執行。同版託管 CI 由送審後的 PR 觸發。

| 命令 | 退出碼 | 結果 |
| --- | ---: | --- |
| `pytest tests/modules/ux5_subscription` | 0 | 63 passed、3 xfailed（屬 `UX5-MATCH`，8.4.4） |
| `pytest tests/modules/customer_identity_application` | 0 | 291 passed |
| `pytest tests/modules/contracts_entitlements` | 0 | 42 passed |
| `pytest tests/modules/kyc_suitability` | 0 | 34 passed |
| `pytest tests/modules/refund` | 0 | 19 passed、21 xfailed（屬 `UX5-REFUND`） |
| 上表 `qa` 八個檔案 | 0 | 123 passed |
| `node --test apps/admin/tests/subscription-*.test.mjs tests/modules/contracts_entitlements/*.test.mjs` | 0 | 58 passed、2 skipped（1440×900 與 1280×800 需真實 Chrome，不算通過，由託管 CI 執行） |
| `validate_contracts.py`、`validate_docs.py`、`validate_sql.py`、`check_contract_generator_parity.py`、`tsc -b` | 0 | 通過 |
| `check_public_repository.py` | **1** | 只有一項：未追蹤的本機 `apps/admin/node_modules` 連結，不在提交內。以託管 CI 結果為準 |

### 8.7 尚未完成

- 已在 §11.29 同步 #613，逐服務判斷沿用 M03，撤權沿用 M02。

- `customer.company_return.item_codes` 的資料庫限制，見 8.4「尚未涵蓋」。檔案為 `database/proposals/ux-v5/profile/registration-review.sql`，不在本卡範圍。
- DEV-3 診斷 `ux5-acceptance-command-reentry.test.mjs` 有 21 案失敗，修改前後相同。它仍用 S04.2 改版前的按鈕文字，CI 不執行；防重行為由 D 與 `ux5-acceptance-host-patch.test.mjs` 驗證。
- 無契約款項的 M14 退款（`UX5-REFUND`）、開通故障升級（`UX5-OPS`）、待發內容（`UX5-DELIVERY`）、主動對客通知。
- §11.29 已接入合成環境可選的 SQLite 儲存。未設定時仍在記憶體。DEV-5 的 PostgreSQL 提案尚未成為正式 migration 或正式服務的儲存路徑，仍缺 §11.13 的首次查詢未回應排程。
- 服務容量來源、處理期限、查詢間隔與對客文案均為 TBD。
- `operational_acceptance_sha`、`ux_v5_acceptance_report` 兩項正式驗收證據為缺件。

#### 8.7.1 DEV-5 儲存提案與現行服務的差異（提案已補齊）

以下依 `3d91f89f` 的 `subscriptions/service.py` 與 `subscription-persistence.sql` 靜態核對列出。五項都已在提案補齊，並在本機 PostgreSQL 16 實跑，證據見[儲存驗證 §6](../../diagnostics/ux5-subscription-persistence.md#6-查詢排程升級補登與重送)。

| 現行服務 | 補齊前的提案 | 當時列出的須補內容 |
| --- | --- | --- |
| `next_check_at`、`escalation_required_at` | 沒有欄位 | 兩個時間欄。升級時間寫入後不可清除或改寫 |
| `backfilled_at` | 沒有欄位，無法分辨回執是送出當下取得還是事後查回 | 一個時間欄，只能隨回執一起寫入 |
| 先查到回執而從未送出：第一次就補登，沒有 `submitted_at` | 回執相符時可以保存（`submission_count = 0`）。回執內容不符時服務停在 `unknown` 且沒有送出時間，現有 `CHECK` 會拒絕 | 允許這種未送出的 `unknown`，並保留待查 |
| `retry_activation`：來源提出未執行證據後，以原事件重送 | 沒有 `retried_at`、`not_executed_ref`。契約文件 2.2 也寫明不提供重送 | 兩欄同時有值或同時為空；沒有證據不得寫入重送。`sync_idempotency_key`、送出範圍與首次送出時間維持不可變 |
| `sync_retries`：重送命令的防重紀錄 | 沒有對應資料表 | 以 `core.idempotency_record` 的 `retry_subscription_activation` 收據綁定申辦 |

實作與上表有一處不同：`retried_at`、`not_executed_ref` 沒有加在同步列，而是與防重紀錄一起放在只能新增的 `contract.subscription_activation_retry`，避免第二次重送覆蓋第一次的證據。`ci.yml` 不執行這份測試，須由 Claude2 在同一 SHA 重跑。G4 的分版保存已加入同一份提案，見[儲存驗證 §7](../../diagnostics/ux5-subscription-persistence.md#7-原案改版)。

## 9. PR #592 退修與新候選核對

Claude2 於 2026-12-26 01:36 UTC 退回 [#592](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/592) 的 `f8351572fbb2d40ab29b1da894830aae6611d1ee`，原 generation 為 `14dced1668f446d798eea68cc0e193a3`。本機、遠端與 PR 原本同版。指定分支 `codex/ux5-subscription` 從 `origin/dev@3bd10f83811dbc146a53e1306f5d64f53e6737c3` 出發，合併提交 `a881d442ad03e3ea35ccf8e8841cfbd7eb794b63` 保留原分支歷史。新候選完整 SHA 由本輪 PR head 及原生 handoff 記錄。§8.1–8.3 保留逐步對照，§8.4–8.7 保留前輪修正及未驗項。

### 9.1 舊版重現

以 `git archive` 匯出原提交，僅帶入新增 HTTP 探針。下列命令的 7 案皆在進入產品邏輯後失敗，退出碼 1，沒有前置資料或套件錯誤。測試錨點 `c30ed861f9f7df80644092696adca1e2fcdcc2f0` 另含一案跨期恢復，重現指令只挑原先跑的七案。

```bash
old=$(mktemp -d)
git archive f8351572fbb2d40ab29b1da894830aae6611d1ee | tar -x -C "$old"
probe=tests/modules/ux5_subscription/test_ux5_subflow_behavior.py
git show "c30ed861f9f7df80644092696adca1e2fcdcc2f0:$probe" > "$old/$probe"
(cd "$old" && PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider "$probe" -k 'review_r and not old_unknown' --tb=short)
```

### 9.2 修正與證據

程式路徑相對於 `apps/api/src/modules/`，測試 P、Q、D、L 見 §8。HTTP 使用 FastAPI TestClient、合成會員和合成網站、金流與核定資料。拒絕案例比對 M02 完整狀態（包含版本、服務、權益、命令收據、工作和 outbox）、M14 付款及網站送件。既有 `_audit_failure` 仍記錄安全拒絕，沒有業務寫入。

| 退修或驗收 | 原始碼與操作 | 舊版實際結果 → 修正後 | 版本、命令、退出碼 | 限制 |
| --- | --- | --- | --- | --- |
| R1 續期回執與恢復 | `subscriptions/service.py` 的 `_period_sync`、`_matches_receipt` 供 `progress`、`sync_active`、`retry_activation` 共用。合成來源以租戶、申辦和當期排序後權益查詢及送出，回執另核對組合。 | 舊版新期仍顯示已確認，回執屬舊權益，2 failed → P 的當期直接確認、待查補登、舊期未知轉新期恢復皆通過。每期只初送一次，保留舊期資料。 | `b7416328067241841a0e34b1f70fee8702fa0230`，P `-k review_r1`，3 passed，0。另見[儲存診斷 §8](../../diagnostics/ux5-subscription-persistence.md#8-每期開通事件與恢復隔離) | 尚無正式 LegendFlow provider 驗證。合成同步仍在記憶體。 |
| R2 自訂續約條件 | `contracts_entitlements/service.py#create_contract_amendment` 先核對授權、版本、期間與前一服務。`subscriptions/http.py#install` 接入 `Subscriptions.guard_renewal`，固定方案比對 PLANS，模型另用 M03 現行清單及有效報價。 | 會員改價為 1 回 201 → 409。變更幣別、版本、數量、週期、稅務對應或契約包也拒絕。改送其他變更類別仍受限。相同條件可續約，調價須有核定來源。 | `0a8b092d54a5f3c3345a0d78f8765d47579b4c5e`，P `-k 'review_r2 or d_e03_overlap_gap'`，2 passed，0 | 無訂閱目錄綁定的既有契約只接受原承接條件。公司價格政策及正式報價交接 TBD。 |
| R3 延後起始與續約同意 | `contracts_entitlements/plugin.py` 保留 `register_asset` 的客戶與文件摘要。`ports.py#FakeEvidenceStore.confirms` 和服務的 `_verify_consent` 共同核對。決定快照及 `domain.py#AmendmentRecord` 保存證據引用與摘要。 | 他人或本人隱私同意，承接回 200、變更回 201，共 4 failed → 422。缺歸屬、拒絕、錯日期、錯簽署、錯契約及錯價均拒絕。本人正確文件可承接或續約。 | `722a49f60619c2d94d4ee81323019dfb80456dfb`，P `-k 'review_r3 or d_e03_overlap_gap or b_n01_without_capacity'`，6 passed，0 | 僅合成文件驗證。正式來源限制見下文。 |
| `operational_acceptance_sha` | 實際合併後，依合併 SHA 重跑訂閱、權限、付款、退款、MATCH 及恢復案例 | 待合併 | 尚無 merge SHA | 不採用退修候選的 CI。 |
| `ux_v5_acceptance_report` | 合併版 PR 證據須含 UC-04-A 至 D、九項例外及 S04.1–S04.3，包含 1440×900 繁中瀏覽器收證 | 待驗 | 尚無合併後報告 | 本 VM 不啟動瀏覽器或產品服務。 |

`SyntheticWorld.register_asset` 沒有獨立的同意用途、撤回狀態或本人簽驗欄位。M01 的一般同意投影只提供歸屬及通用內容，無法證明本人同意本次條件，兩個新欄位都拒用。合成正例由測試登錄確切文件，服務以 `canonical_hash` 核對完整文件，包含 `granted=true` 及下列用途。未提供相符摘要時不依標籤猜測。正式同意提供者、本人簽驗及撤回查詢仍待串接。

- `later_start` 綁定申辦、契約包、本人簽署版本、起始時點與付款條件版本。
- `contract_amendment` 綁定契約、變更類別、契約包、起始時點與完整服務選擇。P 的調價正例在合成核定方案及 M03 報價都改為相同條件後才成功。

HTTP 路徑、請求欄位、事件、RBAC 及正式 migration 均沿用 #592。S04.2 `AcceptanceWorkbench` 與 S04.3 `ContractChangePanel` 保留既有送件入口，編輯條件時清除失效的證據引用。驗證仍由服務執行。

### 9.3 撤權後顯示回執與查詢途中到期

在 `codex/ux5-subscription` 驗證。#592 的分支仍是 `claude/ux5-subscription`，保留該次退修的歷史。下列命令須在表列版本執行，舊版可按 §9.1 匯出該 SHA 再執行，毋須切換現用分支。兩項都使用正式 HTTP 入口及 M02 worker。網站、付款、公司核定與測試身分均為合成資料。

| 情境 | 呼叫與修正 | 重現版本及結果 | 修正版本及結果 | 限制 |
| --- | --- | --- | --- | --- |
| S04.1 直接收到或事後補登回執，再撤回服務核定 | `subscriptions/http.py#get_progress` 呼叫 `Subscriptions.progress`。以 `_period_and_active_ids` 區分當期權益與允許啟用的範圍，僅以當期權益找回執，並依顯示權限移除組合引用。 | `582c9892139300d3b94add14c748b05732c5730d`，下方第一行 2 failed，退出碼 1。兩案都在既有 v4 測試第 319 行讀到空回執。 | `c93be9135ec37496aa6df93fe144f98ff9b53d4e`，兩案於八檔 QA 中通過。續期後的相同條件另由 P `review_r1_renewal_requires_*` 核對，要求可用狀態回到 `pending`、可用權益及組合清空、舊期與當期原始回執不變。 | 只有顯示經遮蔽的當期證據，不授予開通及重送資格。 |
| UC-04-C 首次查詢期間權益到期 | M02 的 `legendflow_subscription` worker 呼叫 `Subscriptions.sync_active`。查詢返回後重新讀取契約與有效權益，兩次集合不一致時停止，不保留首次送出紀錄。 | `3c0bdc7c532b5744e9812f96793d80d0735bcccb`，第二行 1 failed，退出碼 1。合成網站回覆時把時鐘推至 `valid_until`，仍送出一筆。 | `bcb2f93e4604fb621f5425b2b67d528232dcf9fa`，第三行 2 passed，退出碼 0。到期後零送件、零可用權益、網站顯示 `stopped`。另一案查詢中斷後仍在有效期內，只送出一筆。 | 時鐘模擬查詢延遲，未連接真實網站。 |

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -v -p no:cacheprovider --tb=short qa/test_ux_v4_subscriptions.py::test_model_signal_payment_and_receipt
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k period_ends_during_the_first_activation_lookup
PYTHONPATH=.:apps/api/src python3 -m pytest -v --tb=short tests/modules/ux5_subscription -k 'period_ends_during_the_first_activation_lookup or unanswered_lookup_blocks_the_first_submission'
```

到期測試與修正由 Codex 執行。`3c0bdc7c` 和 `bcb2f93e` 沿用了共用 Git 設定的作者名 Claude2，提交內的 `LLM-Agent: codex` 與任務板記錄標明實作者。Claude2 仍須獨立審查新候選。

### 9.4 受影響回歸

Python 測試均以 `PYTHONPATH=.:apps/api/src` 執行。產品與測試版本為 `bcb2f93e4604fb621f5425b2b67d528232dcf9fa`，其他版本另註明。

| 檢查 | 退出碼 | 結果及限制 |
| --- | ---: | --- |
| `python3 -m pytest -q --tb=short tests/diagnostics/test_ux5_subscription_persistence.py` | 0 | PostgreSQL 16 暫存資料庫 24 passed，0 skipped。正式 schema 加儲存提案，範圍見[儲存診斷 §8](../../diagnostics/ux5-subscription-persistence.md#8-每期開通事件與恢復隔離)。 |
| `python3 -m pytest -q --tb=short tests/modules/contracts_entitlements` | 0 | 42 passed |
| `npm run build --prefix apps/admin` | 0 | TypeScript 與 Vite 通過。Vite 提示部分輸出檔較大。 |
| `node --test --test-concurrency=1 apps/admin/tests/subscription-*.test.mjs tests/modules/contracts_entitlements/*.test.mjs` | 0 | 58 passed，2 skipped。1440×900、1280×800 的 Chrome 版面與鍵盤操作待託管驗證。 |
| `python3 -m pytest -q --tb=short tests/modules/kyc_suitability` | 0 | 34 passed |
| `python3 -m pytest -v --tb=short tests/modules/ux5_subscription qa/test_ux_v4_subscriptions.py -k 'review_r1 or unknown_sync_shows_original_event or retry_resends_the_original_event or recovered_receipt_keeps_provider or test_model_signal_payment_and_receipt'` | 0 | 8 passed，涵蓋 §9.3 的兩個撤權案例、R1 三案、未知回執升級、核實後重送及回補時間。 |
| `python3 scripts/validate_docs.py`、`python3 scripts/validate_sql.py`、`python3 scripts/validate_contracts.py`、`python3 scripts/check_contract_generator_parity.py`、`python3 scripts/check_public_repository.py` | 各 0 | `ebd952f9c12ad024325f4f1755e730f95f28df89` 相對產品版只補本文件。255 個操作、455 個 schema、65 個事件契約，重建一致。公開檔案檢查在乾淨的本地 clone 執行，涵蓋 2401 個檔案，未提交工作樹的依賴連結。 |
| `python3 -m pytest -v --tb=short tests/modules/ux5_subscription` | 0 | `c93be9135ec37496aa6df93fe144f98ff9b53d4e`，71 passed、3 xfailed，見 §8.4.4 的 MATCH #588。此輪尚未加入查詢途中到期案例。 |
| `python3 -m pytest -v --tb=short qa/test_ux_v4_subscriptions.py qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py qa/test_ux_v5_decision.py qa/test_ux_v4_profile.py qa/test_synthetic_world.py qa/test_event_ordering.py` | 0 | `c93be913`，123 passed，涵蓋原本回執為空的兩案。 |
| `python3 -m pytest -q --tb=short tests/modules/customer_identity_application` | 1 | 290 passed、1 failed。更正草稿測試的 Node 子程序超過 30 秒。加上 `-p no:cacheprovider` 並指定 `tests/modules/customer_identity_application/test_ui_contract.py::test_correction_draft_validation_cancel_and_technical_checksum_block` 單跑，1 passed，退出碼 0。 |
| `python3 -m pytest -q --tb=short tests/modules/refund` | 0 | 19 passed、21 xfailed，見[退款驗收文件](../refund/ux5-refund-subflow-behavior.md)。 |

### 9.5 同步 dev 後的複驗

`60202b05b3e6eaf5995a919682ed0e08a209e9b1` 合併 `8815e257ea053930a862af3d7ef9deb4ea9855a1` 與 `dev@a09d2b272a502c25292be47d94101ee0f60a0622`。此為工作分支同步，對 dev 的正式合併仍待審查。#564 的 OPS 新契約與本分支在 OpenAPI、schema 索引及測試清單產生衝突。使用合併版 `python3 api/build_contracts.py` 產生前兩檔，按 `level` 重算清單，保留 223 個模組及 14 個端到端案例。以共同基準 `3bd10f83` 逐鍵比對兩側的操作、schema、事件、fixtures 和案例內容，合併結果完整保留兩邊新增及修改的項目。M01、M02 與訂閱程式及對應測試未因同步而更動。

以下 Python 測試使用 `PYTHONPATH=.:apps/api/src`。候選 SHA 由 PR 及 handoff 鎖定，提交驗收紀錄後沿用本節的產品與測試內容。

| 命令 | 退出碼 | 實際結果 |
| --- | ---: | --- |
| `python3 scripts/validate_docs.py`、`python3 scripts/validate_sql.py`、`python3 scripts/validate_contracts.py`、`python3 scripts/check_contract_generator_parity.py` | 各 0 | 271 個操作、500 個 schema、69 個事件契約，493 個正例、510 個反例。產生器一致。 |
| `python3 -m pytest -q --tb=short tests/diagnostics/test_ux5_subscription_persistence.py` | 0 | 24 passed，0 skipped，範圍同 §9.4。 |
| `npm run build --prefix apps/admin`、§9.4 的 Node 測試 | 各 0 | 建置通過，58 passed、2 skipped，未在本 VM 執行瀏覽器。 |
| `python3 -m pytest -q --tb=short tests/modules/customer_identity_application/test_ui_contract.py` | 1 | 19 passed、1 failed。這次是 `test_queued_request_is_not_delivery_or_resubmitted_on_return` 的 Node 子程序超過 30 秒。 |
| `python3 -m pytest -v --tb=short --durations=4 tests/modules/customer_identity_application/test_ui_contract.py` | 0 | 同檔重跑 20 passed，含上述兩次逾時的案例。保留 30 秒限制，最慢的測試本體為 16.00 秒。未改 M01 畫面測試，也未在此版重跑全部 291 項。 |
| `python3 -m pytest -v --tb=short tests/modules/ux5_subscription -k 'review_r or period_ends_during_the_first_activation_lookup or unanswered_lookup_blocks_the_first_submission or b_n01_without_capacity or d_e03_overlap_gap'` | 0 | 12 passed，含 R1 至 R3、查詢途中到期與正常恢復、容量及價金同意正反例。 |
| `python3 -m pytest -v --tb=short qa/test_ux_v4_subscriptions.py::test_model_signal_payment_and_receipt qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py` | 0 | 18 passed，含直接回執與延後補登的撤權案例、申辦工作與案件存取、測試清單計數。 |

§8.7 及 §9.2 的依賴和兩個合併後驗收鍵仍保留。託管 PR 檢查、合併 SHA、實際瀏覽器及外部供應商驗證各依其原始結果判定。

## 10. PR #598 合併後退修，UC-04-D 與 S04.3

Antigravity2 於 2026-12-26 依複核申請 `24324b9bf95b43f6b5ec87f6b2dd75a0` 退回[原候選 `113584a440f1ef5d637b45c2dc6da927a90de709`](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/598)，合併版為 `93cdef4056ff2fac92eb9fb517bc2ecacca5194e`。沿用 §8 的 UX4 差異表、§9 的 R1–R3 與外部限制。此次補充 D 的步驟 2–5、D-E02 及抽屜的載入、拒絕、結果未知與重查。S04.1 和 S04.2 原流程沿用。

分支 `codex/ux5-subscription` 已正常合併 `dev@bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`。重現版 `b6b839a2aa433c7417d7b16bfd3d1028f7ea70f5` 僅對兩份測試加入新案例，該範圍的產品程式與原候選相同。修正版檢查點 `ce2570953d8e5ac8c3ad4cc1f08d658e049c66d4` 已推送。以下 SHA 是工作分支檢查點，待跨模組測試修復及交審後另記新候選。

### 10.1 §0.7 驗收對照

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 1　本人 privacy、別人或別約的通知也能終止 | `apps/api/src/modules/contracts_entitlements/service.py` 的 `terminate_contract` 在 CAS 後以 `Contract` 的租戶、客戶與契約核對 `EvidencePort.confirms`，`domain.py` 保存通知 ID 及摘要。 | 8 種無效文件均獲 HTTP 200 → 各 422 `termination_notice_mismatch`。比對 M02 快照、M14 付款、開通外送、契約與退款讀回，除拒絕稽核外不變。跨租戶文件不可用。合法立即、未來到期、重播、他約保留、退款獨立通過。 | §10.2 A，舊 1 → 新 0。B–E 驗證正常路徑、前輪修復及 M01、退款入口。 | §10.3 尚需協調七份測試。未接正式原件庫或 PostgreSQL。 |
| 2　終止後把舊退款讀值當成沒有案件 | `apps/admin/src/screens/onboarding.tsx` 的 `ContractCase` 依本次契約讀回重新查詢申辦，核對申辦及契約 ID。`features/subscriptions/CaseDrawer.tsx` 於重整保留抽屜，`ContractChangePanel` 可獨立查退款。 | 原進度只查一次，未顯示退款待查 → 終止後第 2 次查詢顯示待查，第 3 次確認退回。載入、503、缺欄、異約顯示目前無法確認。僅明確 null 代表沒有案件。 | §10.2 F，舊 1 → 新 0。另有不完整回執的 G。 | JSDOM 只模擬 HTTP 及 dialog，未送實際退款。 |
| 3　回覆遺失後續約／終止可換鍵重送 | `features/contracts_entitlements/{commandReservation,acceptanceCommand,contractCommand,api}.ts` 與 `ContractCase.change`。兩類命令共用契約鎖，送出前保留操作鍵、身分、命令、版本與時間。 | 續約及終止各可送兩筆 → 各一筆。重查、換版本、關閉重開或換人都無法繞過。其他操作人看不到原鍵。明確拒絕可修正，可信回執配合新版讀回才能結束該次成功操作。 | §10.2 F，舊 1 → 新 0。測 409、503、202、錯誤 201、回應遺失及確認。 | 與 S04.2 同為單分頁 sessionStorage 保護，不存理由、文件、憑證或請求本文。GET 不提供逐鍵回執，未知需交契約營運查原紀錄，不能僅以版本前進解除。 |
| 4　權益 503 顯示兩種空清單 | `ContractCase` 將完整 `ViewState<Entitlement[]>` 與重試傳至 `features/contracts_entitlements/ContractChangePanel.tsx` 的 `EntitlementImpact`。 | 503 誤稱兩處空白 → 載入、拒絕、失敗維持不可確認，重查恢復本契約與並行權益。分頁使用原 as_of，次頁失敗不推論其餘權益為空。 | §10.2 F，舊 1 → 新 0。 | 實際瀏覽器見 H。 |
| `operational_acceptance_sha` | 新候選合併後，以該合併 SHA 重跑。 | 舊版已退修，待驗。 | 無新版合併 SHA，未執行。 | 跨模組回歸、獨審、同版 CI 與合併待辦。 |
| `ux_v5_acceptance_report` | §8 差異表及本節逐項對照，合併後連結該版報告。 | 尚未產生新版正式報告。 | §10.2 H，Chrome 兩個尺寸略過。 | 待託管 Chrome 與 Windows 驗收，未沿用舊 PR 結論。 |

### 10.2 可重現檢查

在對應提交的乾淨副本根目錄執行，Python 使用 `PYTHONPATH=.:apps/api/src`。合成 TestClient 呼叫正式 API 與 worker。DOM 用 Vite 記憶體建置掛載正式元件，僅替換網路回覆、確認對話框及 JSDOM 缺少的 modal 行為。沒有真實客戶、供應商或金流。以下版本可用 `git rev-parse <短碼>` 取得完整 SHA。

| 編號 | 命令 | 版本、退出碼及實際觀察 |
| --- | --- | --- |
| A | `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/ux5_subscription -k termination_notice --tb=short` | `b6b839a2` 退出 1，8 failed。套用 `ac2624872688125e17ef6c0e81fbcf2619762e1e` 的服務及領域修正，退出 0，8 passed，75 deselected。D 另於提交後涵蓋這 8 項。 |
| B | `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/contracts_entitlements` | `ce257095` 退出 0，42 passed。UAT-M02-012 加驗跨租戶、拒絕稽核及同鍵修正後保存通知。 |
| C | `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/customer_identity_application/test_ux5_followup_gap_fix.py::test_the_same_case_is_merged_after_one_side_is_settled` | `ac262487` 退出 0，1 passed。 |
| D | `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'uc04_c_e02 or uc04_d or review_r'` | `ac262487` 退出 0，26 passed，57 deselected。含 A、C-E02 及 D 的立即／未來生效、R1–R3。 |
| E | `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/refund/test_ux5_refund_subflow_behavior.py -k 'test_a_ or test_gap_a_'` | `ac262487` 退出 0，7 passed，7 xfailed，22 deselected。原退款缺口仍按[原驗收](../refund/ux5-refund-subflow-behavior.md)分列。 |
| F | `node --test --test-name-pattern='S04\.3 ' apps/admin/tests/subscription-change.test.mjs` | `b6b839a2` 退出 1，4 failed。分組修復後 `a835eff0` 退款 2、`18a732d6` 命令及日期拒絕 8、`f8f7d059` 權益及終止狀態 4，均退出 0。完整重跑見 H。 |
| G | `node --test --test-name-pattern='incomplete termination receipt' apps/admin/tests/subscription-change.test.mjs` | 將 `c9f83e59` 新案例套至 `f8f7d059`，退出 1，缺少「退款待查」。`c9f83e59` 以 `incomplete termination receipt\|a termination sends\|S04.3 lost` 篩選，退出 0，4 passed。 |
| H | `npm run build --prefix apps/admin` 及 `node --test --test-concurrency=1 apps/admin/tests/subscription-*.test.mjs tests/modules/contracts_entitlements/*.test.mjs` | `ce257095` 各退出 0。建置有 chunk 超過 500 kB 警告，71 passed，0 failed，2 skipped。VM 未啟動服務或 Chrome。託管 `subscription-layout.test.mjs` 增列 1440×900、1280×800 繁中抽屜終止回應遺失及整頁重載後禁止再送。 |
| I | `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short qa/test_ux_v4_subscriptions.py qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py` | `f8f7d059` 退出 0，30 passed。 |

`git diff --quiet ac262487..ce257095 -- apps/api/src/ tests/modules/ux5_subscription/ tests/modules/refund/ tests/modules/customer_identity_application/` 退出 0。後續更新未改 C–E 所測服務與案例。未將選跑結果視為全模組通過。

### 10.3 證據契約與呼叫端盤點

`api/openapi.yaml` 的 `TerminationRequest` 五欄、M02 路由、權限、事件和 SQL 未變。M02 的 `plugin.py` 把合成來源的 `customer_id` 與內容 SHA-256 傳入 `FakeEvidenceStore`。本地的終止通知格式為 `purpose=contract_termination`、`contract_id`、`requested_at`、`effective_at`、`reason_code`、`refund_evaluation_required`。時間按 `wire_time` 正規化，摘要依 `canonical_hash`，用途與新購同意分開。來源必須屬於同租戶及契約上的客戶。受理時在 M02 記憶體保存證據 ID 及摘要，排程依已核對的條件生效。正式網站原件格式、儲存對應及供應商契約測試仍未確認，沒有新增正式 migration 或宣告 PG 通過。

`git grep -n -E '/termination|terminate_contract\(' -- '*.py' '*.tsx' '*.ts' '*.mjs'` 盤點到 M02 controller 及管理端 `FetchM02Api`。已更新 `tests/modules/contracts_entitlements/{termination,test_uat}.py`、`tests/modules/ux5_subscription/test_ux5_subflow_behavior.py`、`tests/modules/refund/test_ux5_refund_subflow_behavior.py` 和 `tests/modules/customer_identity_application/test_ux5_followup_gap_fix.py`。獨立的 M14 退款申請用途未變。

### 10.4 需 Supervisor 協調的跨模組測試

`ce257095` 上，以下七個指定案例退出 1，7 failed。分析模組的 `expiry_history.exercise` 直接將無客戶、無摘要的文件交給 M02，觸發 `ValidationError`。其餘六個透過 HTTP 送出只有一般內容或無歸屬的合成文件，無法作為指定契約的通知。七檔都尚未列入本卡 `write_scopes`，已依 §0.7 透過 `ai-status.sh progress` 逐檔提出。未更動這些檔案，也未加入舊格式例外。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short \
  'tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py::test_gap_f_e04_refusing_renewal_can_only_be_filed_as_immediate_termination' \
  'tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py::test_m02_expiry_history[False-False]' \
  'tests/modules/legendflow_delivery/test_ux5_delivery_subflow_behavior.py::test_uc08_d_e01_terminated_member_access_denied_while_staff_retains_evidence' \
  'tests/modules/matching/test_ux5_matching_subflow_behavior.py::test_c_n01_a_terminated_contract_cannot_be_continued' \
  'tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py::test_uc09_c_e02_consent_cannot_restart_a_terminated_service_but_a_new_contract_can' \
  'tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py::test_c_e03_refund_and_termination_only_add_an_adjustment' \
  'tests/modules/service_cases/test_ux5_service_subflow_behavior.py::test_d_e03_termination_takes_effect_while_the_refund_is_still_unknown'
```

對照 `git archive bf405c5f` 的隔離副本，上列前兩項退出 1（1 passed、1 failed）。分析原先通過。機會診斷在基線已因第 541 行期待立即終止而失敗，當時實際仍為 `effective`。它是[舊缺口 F-E04 的重現](../../diagnostics/ux5-opportunity-subflow-exceptions.md)，這次在第 537 行就因無效文件回 422。應將這一項轉成到期日前仍有效、到期後停止的回歸，保留取消自動續訂功能的原缺口，不得把未來日期改成立即生效。其餘五項在基線另行執行，退出 0，5 passed。合計六項由通過轉為失敗。

範圍更新後，HTTP 案例可沿用 `tests/modules/contracts_entitlements/termination.py` 的 `termination_request`，傳入該客戶、契約以及同一組受理條件。分析案例按 `test_uat_m02_012_termination_preserves_contract_and_signature_evidence` 設定正確歸屬與摘要。需回歸上述入口的所有使用者，包括交付的三個案例、歸屬的兩個案例及分析的參數組。測試僅限此 operations-platform 內的合成資料。

`ce257095` 的 `python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/check_contract_generator_parity.py` 均退出 0。271 個操作、500 個 schema、69 個事件契約，493 正例及 510 反例。SQL 僅檢查 14 檔 2819 條語法，未執行資料庫遷移或 RLS。

在 `1c547fbb0b62feda5c7defea1096c61ed937af02` 的乾淨本地 clone 執行 `python3 scripts/validate_docs.py` 和 `python3 scripts/check_public_repository.py` 各退出 0，涵蓋 14 模組、237 個驗收案例與 2437 個檔案。隔離工作樹原有的 `apps/admin/node_modules` 外部依賴連結未納入提交。

### 10.5 S04.3 終止通知、退款與權益的追加回歸

延續 §10.1 同一組退修。前次檢查點 `959944c746a16c6f6f9332778a25ba009b7cc824` 可重現以下邊界情境。產品及測試檢查點為 `0abc341ec6fc033d4256c56449c7d3b581126e8e`，仍待原卡協調 §10.6。這兩版之間沒有變更後端產品碼、API、事件、SQL、RBAC 或供應商介面。採用既有 `AnalyticsTime.instantMicros` 純函式解析時區與小數秒，不讀分析資料。

| 對應 finding | 原始碼依據與本輪修改 | 舊版重現 → 修正版結果 | 檢查與未驗事項 |
| --- | --- | --- | --- |
| 1、3　通知時間和回執精度 | M02 `wire_time` 保留六位小數秒。`ContractChangePanel` 可選臺北時間至秒或貼上含時區的原通知時間。`ContractCase.change` 用 `sameInstant` 核對兩個時間。 | 客戶請求時間含秒時出現 `Invalid time value`，一微秒之差卻判為已收回執 → 跨日換算正確，保留原通知六位精度，七位禁止送出。等值 UTC 回執可確認，差一微秒仍鎖定原操作。 | J 的三項 `notice time`。舊版缺少貼上模式，該項僅證明缺少控制項。K 另驗 M02。 |
| 1　原通知不要求退款評估 | `TerminationRequest.refund_evaluation_required` 為必要布林值。原畫面固定送 true。現在沿用預設勾選，依原通知取消勾選會清掉舊證據並更新確認內容。 | 原本無法提交 false → 送出 false 並攜新證據。後端拒絕變造旗標或相差一微秒的時間，正確通知可終止且無評估工作。 | J 的 `a notice without` 模擬 HTTP 422，驗拒絕後可補正。K 以正式服務驗證 false 和 true。此欄不核准或執行退款。 |
| 2　同一申辦的舊退款資料 | `Subscriptions.progress` 回傳 `contract_state`、`termination_effective_at`。`ContractCase` 對照 M02 的 `terminated_at`，`ContractChangePanel.refundStatus` 依 `SubscriptionProgress` 與 M14 確認紀錄顯示。 | 舊進度誤顯示無退款案件，拒絕也標成待查 → 同案未終止、終止時點不符或缺確認時間均顯示目前無法確認，可重查。拒絕及失敗分別顯示不予退款、退款失敗。 | J 的 `a stale progress`、`refund rejection`，另由 L 重跑 503、重查與退款確認。M14 仍為合成環境。 |
| 4　不完整權益分頁 | `api/openapi.yaml` 的 `EntitlementPage` 必填 `items`、`as_of`、`next_cursor`。`ContractCase` 逐頁驗證相同時點，終頁必須明確回 null。 | 缺游標誤報兩份權益均空 → 缺欄、次頁時點不同均保留重查，恢復後列出兩份契約權益。 | J 的 `incomplete rights metadata`。送出前權限收回的 `access withdrawn` 兩版皆通過，續期、終止均無確認框與 POST。 |

**J　同一套測試比對。** 用 `git archive 959944c7 apps/admin` 解至獨立暫存目錄，連結相同版本的本機管理端依賴，只用 `git show 0abc341e:apps/admin/tests/subscription-change.test.mjs` 取代其中的測試。兩版分別在各自根目錄執行以下命令。舊版退出 1，1 passed、7 failed。新版退出 0，8 passed。首次重現時間與退款三案的提交為 `bc2bdc9f8a1a2078253247b72486b7307113110a`，該版產品與舊檢查點一致。

```bash
node --test --test-name-pattern='S04.3 (notice time|a notice without|a stale progress|refund rejection|incomplete rights metadata|access withdrawn)' apps/admin/tests/subscription-change.test.mjs
```

**K　正式服務。** `aefd28a9b79800b102fca4656e552e2e6d4ab064` 依 §10.2 B 執行，退出 0，42 passed。`test_regression_f4_terminate_contract_records_entitlement_decision` 以 UTC+08:00 送出含小數秒的通知，核對 UTC 回執、撤銷決策、事件及沒有退款評估工作。`test_uat_m02_012_termination_preserves_contract_and_signature_evidence` 仍驗證需評估時只有一筆工作。與 `0abc341e` 的 M02 測試及後端無差異。

**L　建置及管理端回歸。** `0abc341e` 以 Node v22.23.5 重跑 §10.2 H 兩條命令，均退出 0。建置有超過 500 kB 的 chunk 警告。81 項中 79 passed、0 failed、2 skipped。託管 Chrome 的 1440×900 案例增加含時區及六位小數秒的原通知和 false 的實際 POST 檢查，1280×800 保留臺北時間與 true。兩個尺寸在本 VM 均未執行，待同一候選託管檢查。未使用真實客戶、外部網站或金流。兩項合併後驗收仍按 §10.1 辦理。

### 10.6 七份跨模組檔案的完整呼叫端

在 `a4a5630e1daedcdb5d5b6730bf0fb5c955bb5040` 擴大 §10.4 的選跑，退出 1，23 failed、216 deselected。這些是同一批七處呼叫的參數組和不同使用場景。與 `0abc341e` 比對，七檔及 M02 後端均無差異。以下列出需由 Supervisor 核對並加入原卡的檔案，均未更動。只有傳入 M02 的正向合成通知需更新，保留原核對、歸屬隔離、金流與歷史斷言。舊缺口 F-E04 的斷言另見 §10.4。

| 檔案 | 失敗項數 | 受影響入口與通知歸屬 |
| --- | ---: | --- |
| `tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py` | 1 | `test_gap_f_e04_*` 依 `member` 的客戶、指定契約與已付期間結束日，旗標 false。到期前後分開核對並保留自動續訂功能缺口。 |
| `tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py` | 14 | `expiry_history.exercise` 包括 3 組到期歷史與 11 組無法核實的歷史。以 `z.CUSTOMER_ACTOR` 及當下兩個時間的文件摘要登記 `m["evidence"]`，保留事件損壞的負向測試。 |
| `tests/modules/legendflow_delivery/test_ux5_delivery_subflow_behavior.py` | 3 | `_terminate_contract` 從 `current.body` 取得客戶，保留原版 ETag、送達阻擋及歷史閱讀檢查。 |
| `tests/modules/matching/test_ux5_matching_subflow_behavior.py` | 1 | `test_c_n01_a_terminated_contract_cannot_be_continued` 使用 `desk.seeder`、`desk.customer`、原有效契約與 false。 |
| `tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py` | 1 | `terminate` 取 `self.entry` 的客戶與契約，維持 false，原服務不可重開。 |
| `tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py` | 2 | `Desk.terminate` 依所讀契約客戶核對，生效時間只取一次，保留歸因調整及年度契約到期檢查。 |
| `tests/modules/service_cases/test_ux5_service_subflow_behavior.py` | 1 | `test_d_e03_*` 取 `profile` 的客戶與契約，保留同一原款退款查詢與截止日。 |

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=line \
  tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py \
  tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py \
  tests/modules/legendflow_delivery/test_ux5_delivery_subflow_behavior.py \
  tests/modules/matching/test_ux5_matching_subflow_behavior.py \
  tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py \
  tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py \
  tests/modules/service_cases/test_ux5_service_subflow_behavior.py \
  -k 'test_gap_f_e04_refusing or test_m02_expiry_history or test_m02_unverified_history or terminated_member or test_c_n01_a_terminated or test_uc09_c_e02_consent or test_c_e03_refund_and_termination or test_f_e01_an_active_annual or test_d_e03_termination'
```

### 10.7 範圍內完整套件結果與待驗項

分支的共同基準為 `bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`。本輪檢查時遠端 dev 前進至 `01f62376173121fdb15d0e66d9116bfbe045e28f`，中間的 #597、#595 未改到本次 17 檔或 §10.6 七檔。以下結果只涵蓋本分支的受測版本。此時尚無新 PR 或已鎖定候選。

第一次將所有路徑交給同一個 pytest 程序，因 M02 的 `from conftest import APPLICATION_A` 讀到 `qa/conftest.py` 而在收集時退出 2。改依模組分開啟動，無收集失敗。執行時設 `export PYTHONPATH=.:apps/api/src`。從 `a4a5630e` 開始跑，期間只改管理端、M02 UAT 及本文件。M02 UAT 修改後已於 `aefd28a9` 重跑。其餘 Python 套件及產品碼至 `c2ce9f89ae852d617cc47a3cebf2b0f2fd69f513` 均無差異。

| 命令 | 結果 | 範圍 |
| --- | --- | --- |
| `python3 -m pytest -q --tb=short tests/modules/contracts_entitlements` | 退出 0，42 passed | 包含 K 的正向與拒絕情境 |
| `python3 -m pytest -q --tb=short tests/modules/ux5_subscription` | 退出 0，80 passed、3 xfailed | UC-04-A 至 D 與前輪退修。3 項為 §8.4.4 的多服務適合度缺口 |
| `python3 -m pytest -q --tb=short tests/modules/refund` | 退出 0，19 passed、21 xfailed | 既有退款缺口見[退款驗收](../refund/ux5-refund-subflow-behavior.md)，未把預期失敗列為通過 |
| `python3 -m pytest -q --tb=short tests/modules/customer_identity_application/test_ux5_followup_gap_fix.py` | 退出 0，38 passed | 包含 §10.2 C 的原案結清 |
| `python3 -m pytest -q --tb=short qa/test_ux_v4_subscriptions.py qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py` | 退出 0，30 passed | 申辦條件、承接、清單及註冊資料檢查 |

以上合計 209 passed、24 xfailed，另有 Starlette TestClient 使用 httpx 的棄用警告。與 §10.6 的 23 failed 分列。在 `c2ce9f89` 的乾淨本地 clone 依序執行 `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py`、`python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/check_contract_generator_parity.py`，均退出 0。文件 237 項驗收案例、公開檢查 2437 檔，其他計數同 §10.4。未執行 PG、實際瀏覽器或外部整合。§10.6 修正、同版獨審及 CI、合併與兩項合併後驗收仍待辦。

### 10.8 終止通知的時間與生效邊界

延續 Antigravity2 的 §10.1 第 1、2、4 項。前一檢查點 `7d43d4a421ed55b80df620d5789dc055c225ff38`。本輪產品與測試檢查點 `e0278e28f1ee9c8419196f741d1a3cc7351ade8d`。共同基準仍為 `bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`。下列重現用的提交各自只修改測試，均在 `codex/ux5-subscription` 的連續歷史上，可用 `git rev-parse` 展開短碼。

| 觸發情境 | 正式路徑與處理 | 相鄰版本的重現與結果 | 核對範圍 |
| --- | --- | --- | --- |
| 第 1 項，請求或生效時間比原通知多 0.1 微秒 | `contracts_entitlements/service.py` 的 `_terms_time` 在 Python 截短時間前驗證精度，亦套用至客戶確認的延後起始與續約。S04.3 `ContractChangePanel.noticeTime` 保留小數秒，跨日偏移轉 UTC 才送出。 | M、N 在 `f9b96a0d` 退出 1，M 兩案都回 200，N 有 1 failed、2 passed，原請求保留了 +08:00。改為 `4a49b769` 後各退出 0，M 2 passed、83 deselected，N 3 passed。 | `TerminationRequest` 兩欄依 `api/openapi.yaml` 的 UTC Z、至多六位。錯誤欄位回 422，業務快照不變，同鍵修正可成功。仍接受既有後端呼叫的等值時區。 |
| 第 1、2 項，指定終止時點已到、worker 尚未執行 | `Contract.for_read`、M02 `get_contract`、`list_customer_entitlements`、`suspend_entitlement`、`Subscriptions.progress` 以當下的截止日期判斷。核實後 `_limit_scheduled_rights` 只縮短跨過截止日的權益，保留原始服務列及費用，原子寫入版本、keep 決策和 `entitlement.changed`。 | O 在 `7badb189` 退出 1，1 failed、85 deselected。原申辦權益已撤，但契約仍有效、清單仍 active，`publication.audience.availability` 仍允許。改為 `f9defb84`，連同 `future_termination` 退出 0，2 passed、84 deselected。 | 截止前一微秒仍能使用。到點即使分頁沿用舊 as_of 也不得列為 active。GET 不提交終止，worker 只結算一次，無退款評估時不建工作。使用正式授權判斷和合成 TestClient，未送出任何報告。 |
| 第 4 項，已終止仍收到 active 或殘缺的明細，續期恰好從截止時點開始 | `screens/onboarding.tsx` 的 `readableEntitlement` 及跨頁 ID 核對保留重試。S04.3 `beforeCutoff` 以微秒區分有效期間與終止後不會啟用的期間。 | P 在 `f1e15204` 退出 1，2 failed。舊版同時顯示終止已生效與使用中，另把零長度期間列作等待起始。改為 `00335e39` 退出 0，2 passed。 | 合成回應含終態衝突、漏狀態、漏契約、重複 ID。重新查詢後列出已失效與並行契約。全程沒有 POST。 |

下列命令於各提交根目錄執行。M 至 P 皆沿用 §10.2 的測試邊界。

```bash
# M
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'cannot_truncate'
# N
node --test --test-name-pattern='S04.3 notice time' apps/admin/tests/subscription-change.test.mjs
# O
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'scheduled_cutoff'
# P
node --test --test-name-pattern='S04.3 (stale or incomplete|renewal at the termination)' apps/admin/tests/subscription-change.test.mjs
# Q
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'scheduled_cutoff or future_termination or cannot_truncate or without_capacity_a_later_start or d_e03_overlap or d_n01_parallel or d_e02_unknown or c_e02_progress_stops or c_e02_retry_is_refused'
```

加驗契約主管於截止點暫停服務時，Q 在 `685adf5b` 退出 1，9 passed、1 failed、76 deselected。409 拒絕正確，測試在 POST **之後**才查詢唯讀階段的儲存狀態。`longhao_platform/http.py` 的 `correlation_middleware` 對這個 POST 仍會執行 `world.tick()`，故已落地終止。於 `e0278e28` 將唯讀斷言移到 POST 前，另驗 409 後的終止與再次 tick 無重複事件。O 重跑退出 0，1 passed、85 deselected。

### 10.9 七檔的平行變更與 F-E04 探查

2026-12-26 09:42 UTC 以 `gh pr list --state open --limit 100 --json number,headRefName,headRefOid,files` 比對 33 個開啟中的 PR。§10.6 七檔有三檔重疊，逐一用 `git show <sha>:<path>` 核對 POST，三處呼叫內容皆與本分支相同。這些比較供 Supervisor 核對，未變更其他分支或自行擴大寫入範圍。

| 原卡列出的範圍 | 重疊位置 |
| --- | --- |
| UX5-OPPORTUNITY 及 UX5-ATTRIBUTION | [#567](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/567) `ff325063b730c2349d9a7e95f6314bf5075155fd` 同時更動機會診斷與歸屬檔。F-E04 第 537 行對應該版第 593 行，`Desk.terminate` 仍在第 211 行。 |
| UX5-SERVICE | [#575](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/575) `f37bd10f5d41b6e609904091b07c448640bd6561` 同檔第 704 行對應本版第 705 行。 |
| UX5-MATCH、UX5-DELIVERY、UX5-MEMBER、UX5-KPI | 四份對應測試檔在當下開啟的 PR 未見重疊。UX5-MATCH 仍在進行中。 |

`origin/dev@2e94ae10e62dfd48aa2bf3ff6a0bf4be040c53d3` 自共同基準起未異動本次 18 檔及 §10.6 七檔。原卡仍列 62 項，未包含七檔。跨模組失敗仍按 §10.6 分列。未將其他 PR 的舊測試複製到本分支。

在 `e0278e28` 使用 F-E04 原有的申辦與原件讀取函式，控制 M02 時鐘並在執行時建立符合受理內容的合成通知。以下獨立探查退出 0。已付期滿前一微秒權益不變，期滿時已不可使用，排程執行後終止時間為原期末。自動續訂欄位與操作仍缺。這項探查未修改、也未取代七檔回歸。

```bash
PYTHONPATH=.:apps/api/src:tests/diagnostics python3 -B - <<'PY'
from contextlib import contextmanager
from datetime import timedelta
import pytest
import test_ux5_opportunity_subflow_exceptions as t
from tests.modules.contracts_entitlements.termination import termination_request

with pytest.MonkeyPatch.context() as patch, contextmanager(t.s.__wrapped__)(patch) as s:
    member = t.enrol(s, patch, "standard")
    contract, items = t.originals(s, member)
    assert "auto_renew" not in str(contract) and not any("renew" in name for name in t.published(s))
    path = "/contracts/" + member["contract_id"]
    rights = "/customers/" + member["customer_id"] + "/entitlements"
    def read(route):
        return t.call(s, "contract-operator", "GET", route)
    end = t.ends_at(items)
    body = termination_request(s, member["customer_id"], member["contract_id"],
        requested_at=t.iso(s.now), effective_at=contract["service_ends_at"],
        reason_code="customer_no_renewal", refund_evaluation_required=False)
    result = t.call(s, "contract-operator", "POST", path + "/termination", body, read(path).etag).body
    assert result["state"] == "effective" and result["terminated_at"] is None
    now = end - timedelta(microseconds=1)
    patch.setattr(s.service("M02", "service"), "_clock", lambda: now)
    s.world.tick()
    assert t.originals(s, member)[1] == items
    now = end
    assert read(rights).body["items"][0]["state"] == "revoked"
    s.world.tick()
    final = read(path).body
    assert final["state"] == "terminated" and final["terminated_at"] == contract["service_ends_at"]
    assert [row["state"] for row in read(rights).body["items"]] == ["revoked"]
    print("F-E04: active before end, revoked at end, terminated after tick. Auto-renewal gap remains.")
PY
```

### 10.10 本輪檢查與待驗項

以下檢查點均在本分支。§10.7 的完整結果屬較早版本，本輪依實際受影響的範圍重跑，Python 分程序執行。

| 檢查 | 版本、結果與限制 |
| --- | --- |
| §10.8 Q | `e0278e28` 退出 0，10 passed、76 deselected。含公司延後起始同意、續約重疊與價格、拒絕恢復已終止權益、並行契約、未來終止、未知退款及精度。 |
| `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/contracts_entitlements` | `e0278e28` 退出 0，42 passed。 |
| `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short qa/test_ux_v4_subscriptions.py qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py` | `e0278e28` 退出 0，30 passed。與 Q 都有 Starlette TestClient 的 httpx 棄用警告。三組合計 82 passed，未計入較早的重複選跑。 |
| `npm run build --prefix apps/admin`、`node --test --test-concurrency=1 apps/admin/tests/subscription-*.test.mjs tests/modules/contracts_entitlements/*.test.mjs` | `00335e39` 兩者退出 0。建置有超過 500 kB 的 chunk 警告。81 passed、0 failed、2 skipped。至 `e0278e28` 管理端無差異。未啟動 Chrome 或伺服器。 |
| `python3 scripts/validate_contracts.py && python3 scripts/validate_sql.py && python3 scripts/check_contract_generator_parity.py` | `e0278e28` 退出 0，271 operations、500 schemas、69 events、493 正例、510 反例。14 檔、2819 條 SQL 語法通過。沿用原 API、事件與 RBAC，無 migration。未執行 PostgreSQL、RLS 或供應商驗收。 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 尚未交審或合併。待 Supervisor 協調 §10.6、修正測試後重跑整體回歸，再以同一候選進行 Antigravity2 獨審、CI、瀏覽器與合併後驗收。正式原件儲存與 LegendFlow 仍未接線。 |

### 10.11 七份合成通知的修正提案與平行檔案核對

2026-12-26 以 `codex/ux5-subscription@f0212917e91a902c83bd6526b39e1bc940e564a8` 重跑 §10.6 原命令，退出 1，**23 failed、216 deselected**。14 個分析案例由 `terminate_contract` 拒絕文件，其他 9 個 HTTP 案例未通過通知核對。正式核對維持 §10.3。以下為協調用探查，七檔未修改，正式失敗仍保留。

同版以 Python 3.12.3、pytest 9.2.0 在記憶體編譯七個測試模組副本。使用 §10.6 相同路徑及 `-k` 條件，透過 `pytest_pycollect_makemodule` 載入下表的副本，執行 `pytest.main(["-q", "--tb=short", "-s", "-p", "no:cacheprovider", *args], plugins=[Proposal()])`，退出 0，**23 項探查通過、216 deselected**。沒有替換產品邏輯、HTTP 處理器或證據核對。此結果只表示下列合成輸入足以走到原後續斷言。仍需 Supervisor 協調原檔，再跑不帶探查程式的 §10.6 和受影響套件。

| §10.6 順序、原檔行號 | 在副本採用的輸入與核對 |
| --- | --- |
| 機會 534–544 | 按 §10.9 使用本人與原契約，保留前兩個自動續訂缺口斷言。另驗登記回傳的 `termination_effective_at` 為原到期日，原有效期仍超過 300 天，到期前一微秒不撤權、到期時停權，tick 後終止。 |
| 分析 617–622 | 用原有兩個時點、原因與退款旗標組 `terms`。以 `z.CUSTOMER_ACTOR` 及 `z.canonical_hash({"purpose": "contract_termination", "contract_id": contract, **terms})` 呼叫 `m["evidence"].add`，傳入同一組 terms 與原件 ID。保留 3 組歷史與 11 組歷史異常案例。 |
| 交付 242–256 | `termination_request(seed, current.body["customer_id"], contract_id, ...)`，同一次 `iso(utc_now())`，保留 `customer_requested` 與 true。 |
| 匹配 967–971 | `termination_request(desk.seeder, desk.customer, desk.active["contract_id"], ...)`，`iso(desk.now)`、`synthetic_termination` 與 false。 |
| 會員 141–145 | `termination_request(self.seeder, self.entry["customer_id"], self.entry["contract_id"], ...)`，沿用 now、`customer_request` 與 false。 |
| 歸屬 211–214 | `termination_request(self, contract.body["customer_id"], deal["contract_id"], ...)`，受理用 `iso(self.now)`，生效用一次 `iso(datetime.now(timezone.utc))`，`customer_withdrawal` 與 true。 |
| 客服 705–708 | `termination_request(s, profile["customer_id"], profile["contract_id"], ...)`，`iso(s.now)`、`complaint_termination` 與 true。原申訴證據及退款查詢不變。 |

HTTP 原件均用 `tests/modules/contracts_entitlements/termination.py`，保留原角色、版本及路由。10:17 UTC 用 §10.9 的 `gh pr list` 命令核對 34 個開啟中的 PR，七檔仍只有 #567 及 #575 的三個重疊位置，兩者 head 同 §10.9。#592 是前輪獨審退修分支。同期本分支只查到已合併的 #598。工作分支相對 `origin/dev@2e94ae10e62dfd48aa2bf3ff6a0bf4be040c53d3` 的共同基準仍為 `bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`。自共同基準起至該 dev，以下分支差異 20 檔及七份待協調測試均未在 dev 異動。

### 10.12 UC-04-D 續期及首次開通的時間邊界

沿用 §10.1 的第 1、2、4 項及 D-E03。檢查點依序為 `5ecaaf0384d5220219f4915c3628af5a553bf432`、`c08155420dee77b7418b6eb4221abb224aabf072`、`ad8b78efdcb1f070faf1ccb202d1aca5fb412133`、`dcb9eee22a8fdaf9f7d9abc02f7fecb34d274ade`、`c59b46807d8978fd67eada4a1d2bcaa01d02c31a`、`c35529efca95a3b1716393e156f54ea877f1ec6e`、`85de365330ead60921febad8f9f31c695a198231`。以下根目錄命令沿用 §10.2 的合成資料、正式 HTTP 與 React 元件邊界。原契約及服務列不因查詢而變更。

| 觸發 | 來源及修正 | 舊版重現 → 修正版 |
| --- | --- | --- |
| S04.3 臺北時間手選的起日比原約到期早一微秒 | `ContractChangePanel.periodDifference` 對齊 M02 的 `_require_adjacent_period`，用 `instantMicros` 比較，按鈕與表單共用判斷。 | R 於 `5ecaaf03` 退出 1，1 failed、2 passed，原本可送出。於 `c0815542` 加選 `unreadable renewal boundary`，退出 0，4 passed。重疊不能提交，接續原期間只送一次且保留六位小數。無法解析的截止日禁止送出。 |
| 續期已預建，終止恰好落在續期開始 | `Entitlement.for_read` 供 `get_contract`、`list_customer_entitlements` 與 `Subscriptions._customer_contracts` 使用。`Subscriptions.progress` 只彙總截止前有服務的期間。 | S 於 `ad8b78ef` 退出 1，1 failed、86 deselected，本案顯示 2028 年而契約在 2027 年截止，續期仍列 eligible。於 `dcb9eee2` 退出 0，1 passed、86 deselected。本案及另一申辦都顯示同一截止日，原期 active、續期 locked，查詢不送事件，保留原價與原期。截止時不再列入並行權益。 |
| 已付費，終止早於首次起始一微秒 | `Subscriptions.progress`、`_activation`、`_waiting_on` 依契約期間決定是否停止開通。S04.1 `ProgressPanel`、S04.3 `ContractChangePanel` 及 `ContractEntitlementDetail` 區分預定終止與仍在服務。 | T、U 於 `c59b4680` 各退出 1。Python 1 failed、87 deselected，原列等待起始。DOM 1 failed、1 passed，原稱服務繼續。於 `c35529ef` 各退出 0，Python 1 passed、87 deselected，DOM 2 passed。契約到點才終止，開通已停止，財會仍追原款，另一契約維持 active。最後 `85de3653` 讓待辦直接採用內部判斷，網站回執不決定退款工作。 |

```bash
# R
node --test --test-name-pattern='a renewal one microsecond early|a renewal is blocked|date refusal' apps/admin/tests/subscription-change.test.mjs
# S
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k scheduled_cutoff_excludes
# T
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k scheduled_cutoff_before_first_start
# U
node --test --test-name-pattern='cutoff before first service|registered, ended' apps/admin/tests/subscription-change.test.mjs
# V
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'scheduled_cutoff or future_termination or cannot_truncate or without_capacity_a_later_start or d_e03_overlap or d_n01_parallel or d_e02_unknown or c_e02_progress_stops or c_e02_retry_is_refused or d_e03_unpaid or d_e01_customer'
# W
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'scheduled_cutoff or due_start_activates_automatically or d_e02_unknown'
```

### 10.13 本輪驗證與未驗項

| 執行版本、命令 | 實際結果與限制 |
| --- | --- |
| `dcb9eee2` 啟動 V | 退出 0，13 passed、74 deselected。包含續約重疊、指定終止、拒絕恢復、其他契約與未知退款。 |
| `dcb9eee2` 設定 `PYTHONDONTWRITEBYTECODE=1`、`PYTHONPATH=.:apps/api/src` 後依序執行 `python3 -m pytest -q --tb=short tests/modules/contracts_entitlements && python3 -m pytest -q --tb=short qa/test_ux_v4_subscriptions.py qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py` | 兩次退出 0，M02 42 passed，QA 30 passed。V 與 QA 皆在後續修改前收集，不能當作最後一版全套回歸。 |
| `85de3653` 執行 W | 退出 0，5 passed、83 deselected。三項截止情境、正常起始啟用、退款待查與確認。各組不累加，TestClient 有既有 httpx 棄用警告。 |
| `c35529ef` 的 `npm run build --prefix apps/admin`、`node --test --test-concurrency=1 apps/admin/tests/subscription-*.test.mjs tests/modules/contracts_entitlements/*.test.mjs` | 兩者退出 0。建置有 chunk 超過 500 kB 警告，Node 22.23.5 共 84 passed、0 failed、2 skipped。至 `85de3653` 管理端未修改。1440×900 與 1280×800 需要託管 Chrome，本 VM 沒有啟動瀏覽器或任何伺服器。 |
| `dcb9eee2` 啟動 `python3 scripts/validate_contracts.py && python3 scripts/validate_sql.py && python3 scripts/check_contract_generator_parity.py` | 退出 0，271 個操作、500 個 schema、69 個事件、493 正例與 510 反例。14 檔 2819 條 SQL 僅檢查語法。沿用 `SubscriptionProgress` 的可空期間及原有狀態列舉。API、事件、RBAC 及 migration 未改，未執行 PostgreSQL、RLS 或外部供應商驗收。 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 兩項待驗。§10.11 原檔失敗尚待修正，無新候選、同版獨審、CI、正式瀏覽器或合併結果。沿用 §8 差異表，待合併後重跑並記錄對應 SHA 及 PR 報告。 |

## 11. #607 接手後的重驗

[草稿 PR #607](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/607) 沿用 §8 的 UX4 差異表、§9 的 R1–R3 與 §10 的四項退修。共同基準 `bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`，接手時本機與遠端同為 `0892253d27517d7b29e9ad24873db2107de074c2`，含 `85de365330ead60921febad8f9f31c695a198231`。原 worker 已結束，同卡只有本次 owner 租約。工作樹既有的 `apps/admin/node_modules` 是相依套件連結，未納入提交。以下版本為檢查點，未鎖定候選。

### 11.1 七檔原命令與雙服務承接

兩版均於根目錄執行 §10.6 完整命令，直接收集七個原檔。沒有替換測試模組或產品邏輯。§10.11 的記憶體探查不列入結果。

| 觸發與入口 | 原始碼與核對 | 舊版 `0892253d` → `85b3f739ff066d379216e349a7769d372b3e6875` |
| --- | --- | --- |
| 分析 `expiry_history.exercise` | 原先只登記 ID。現在以 `z.CUSTOMER_ACTOR`、指定契約、`contract_termination` 與同次讀鐘的四項條件登錄摘要。M02 原 `terminate_contract` 仍檢查版本 2、操作鍵及歸屬。 | 14 failed → 14 passed。含 3 組到期快照和 11 組無法核實歷史的負向斷言。 |
| 交付 `_terminate_contract` | GET 讀取本約客戶及 ETag，透過 `tests/modules/contracts_entitlements/termination.py` 建本人文件，原因 `customer_requested`，要求評估退款。 | 3 failed → 3 passed。停指定會員送件、保留更正歷史、拒絕終止後閱讀且員工可查紀錄。 |
| 會員 `terminate` | 同一 `entry` 的本人與契約，沿用 `termination_request`，原因 `customer_request`，不要求評估退款。 | 1 failed → 1 passed。原同意不得重啟服務，新契約可重新開始。 |
| §10.6 全部 | 三檔的終止呼叫均已核對。HTTP 仍由契約營運以原版本送件。無修改正式授權、版本、付款、退款、歷史或拒絕斷言。 | 退出 1，23 failed、216 deselected → 退出 1，18 passed、5 failed、216 deselected。 |
| §10.11 其餘四檔 | 機會 F-E04 及歸屬 C-E03、F-E01 由 UX5-OPPORTUNITY 處理，匹配 C-N01 由 UX5-MATCH 處理，客服 D-E03 由 UX5-SERVICE 處理。 | 5 案仍在 HTTP 422 `termination_notice_mismatch`，未到後續斷言。保留 §10.11 的精確輸入、原款查詢與分工。待正式納入 dev 後同步並重跑 §10.6。 |

- `0892253d` 執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q --runxfail --tb=short tests/modules/ux5_subscription -k decision_sheet_agrees_with_acceptance_for_two_services`，退出 1，3 passed、3 failed、82 deselected。§8.4.4 的 `one_denied_then_the_other_reassessed`、`second_never_assessed`、`first_never_assessed` 仍回 `suitable`，實際已承接。MATCH 的 `b3df259b5aa38243c38183e1cd2d0c5c6c4c2018` 含逐服務判斷，但未進入本版或當時的 dev。保留三個 `needs_match`，正式整合後須重跑六例和改版前、遲到評估，再轉為一般測試。
- `a03e6d6b3ff0ba328a2d23b4681ced42d1a3ae6b` 重跑 §10.9 的 F-E04 正式 HTTP 探查，退出 0。按已付期末登記時契約仍有效，前一微秒權益不變，到點 GET 回 revoked，tick 後終止日期為原期末。未發現自動續訂欄位或操作。此探查不取代機會原檔的失敗結果。

### 11.2 S04.1 與 S04.3 退款證據

§10.1 第 2 項重查時發現，S04.1 的 `EndedNotice` 曾把缺欄當作免評估，或直接顯示未附確認時點的成功狀態。S04.3 對任意非空編號都產生原退款連結。兩處現在共用 `features/subscriptions/refund.ts#refundDisplay` 及 `Progress["refund"]`，沿用 OpenAPI `SubscriptionProgress.refund` 的列舉、UUID 和 UTC 時間。只有明示 null 表示沒有案件。缺欄、確認缺時間、錯誤編號或失敗卻附成功時間均顯示無法確認，保留契約截止，待原筆查回後再顯示退款時間與連結。已移除舊的兩份判斷、重複型別及 M02 無呼叫端的 `newIdempotencyKey`。承接與契約變更仍經 `commandReservation.reserve` 及共用 `shell/runtime.idempotencyKey`。

| 版本 | 根目錄命令 | 結果 |
| --- | --- | --- |
| `911a72878f2d87dab2d573676f563d26fb175ec7` 僅增測試 | `node --test --test-name-pattern="recover the original refund" apps/admin/tests/subscription-change.test.mjs` | 退出 1，4 failed。正式畫面分別誤報不需評估、已確認退回、可連至錯誤編號及退款失敗附確認日期。 |
| `bed1cc7c3f0e5b766e220e756ecedef04b5b0f60` | `node --test --test-name-pattern="recover the original refund\|refund rejection\|stale progress\|termination refreshes\|paid case\|reload drops stale" apps/admin/tests/subscription-change.test.mjs` | 退出 0，9 passed。四案均在兩個畫面用原案 GET 恢復，12 月 21 日終止、22 日退回，無 POST。 |
| `85b3f739`、`a03e6d6b`、`bed1cc7c` | `npm run build --prefix apps/admin`，再執行 `node --test --test-concurrency=1 apps/admin/tests/subscription-*.test.mjs tests/modules/contracts_entitlements/*.test.mjs` | 各退出 0，依序 84、84、88 passed，各 2 skipped，皆為兩個 Chrome 尺寸。建置有 chunk 超過 500 kB 警告。 |

`a03e6d6b` 的 `subscription-layout.test.mjs` 在原有鍵盤、草稿、回覆遺失、重載防重與並行契約案例上增加兩項檢查。契約營運開 S04.2 時只能看到「待授權承接人處理」，沒有決定控制項。S04.3 權益來源回 503 時不得顯示兩個空清單，重查後恢復本契約及指定的另一份契約，無寫入。瀏覽器載入建置後的 App，攔截網路回應使用合成資料。

### 11.3 初次 hosted 與靜態檢查

[Run 51937335603](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937335603) 的 head 為 `a03e6d6b3ff0ba328a2d23b4681ced42d1a3ae6b`。五個工作成功、一個失敗。三個 refund／diagnostics 瀏覽器工作不計入申辦驗收。

- [ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937335603/job/160579780921) 的 expected 及 checkout 均為上述 head。[TAP 證據](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937335603/artifacts/17908895602) 第 217、218 案實際使用 Chrome，1440×900、1280×800 均通過。各十個畫面時點的頁寬等於視窗寬度。全工作 Node 3556 passed、0 failed、0 skipped。這一版尚未包含 §11.2 的退款缺欄修復。
- [PG16](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937335603/job/160579780934) 與[契約及文件](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937335603/job/160579780933) checkout 為 PR 測試合併 `06737c6fd04cebf352000743453213f04efb8938`，base `bbf3943ec4b0f4f7c337aa195a81c73bf6b945a2`。PG16 通過 56 檔 1524 案，含 M01 組合 11 及 repository 21。契約及文件工作在 `tests/test_run_module_tests.py:121` 找不到 `('end', 'unknown')`，退出 1，13 passed、1 failed，未進入模組測試。本機 `bed1cc7c` 執行 `python3 -m pytest -q tests/test_run_module_tests.py` 退出 0，14 passed。未修改排程器或 CI。
- `a03e6d6b` 乾淨副本分別執行 `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py`、`python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/check_contract_generator_parity.py`，各退出 0。237 項驗收定義，公開檢查 2437 檔，271 操作、500 schemas、69 事件、493 正例、510 反例，SQL 14 檔 2819 條語法通過。無 API、事件、權限或 migration 變更。
- `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` 退出 0，1 passed、48 deselected。該檢查及 PG16 工作只覆蓋登錄模組，未執行 `tests/diagnostics/test_ux5_subscription_persistence.py`。已在本卡請 Supervisor 與 CI steward 協調受控入口。申辦與開通同步仍由記憶體服務提供，SQL 提案不等同正式儲存接線。

### 11.4 上輪 CI 結案與續期交界回歸

本輪從 `codex/ux5-subscription@acfd3c4bc452b53706a2e9c6b81ca88108e5cc56` 接續。共同基準仍為 `bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`。核對 `AI_COLLABORATION_GUIDE.md` §0.7、複核申請 `24324b9bf95b43f6b5ec87f6b2dd75a0`、UC-04-D 第 2–5 步、D-E02、D-E03、S04.1 收款與服務期間、S04.3 續約尚未開始及 UC-11-F 原交易要求。§8 至 §11.3 其他缺口保留。

[Run 51939078179](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51939078179) 已結束，5 個 job 成功、1 個失敗。

- [ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51939078179/job/160585258129) 使用上列 `acfd3c4b` 的 PR head，[託管證據](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51939078179/artifacts/17908353740) 共 3560 passed、0 failed、0 skipped。含繁中 Chrome 1440×900、1280×800 及 §11.2 的四種退款恢復。其他三個瀏覽器 job 為退款或診斷。
- [PG16](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51939078179/job/160585258120) 及[模組 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51939078179/job/160585257883) checkout 為測試合併 `db3ce9d2f0f92b5a61fde5c37af27232b2bdb843`，base `bbf3943ec4b0f4f7c337aa195a81c73bf6b945a2`。PG16 56 檔 1524 passed，未執行 `tests/diagnostics/test_ux5_subscription_persistence.py`，仍需 CI steward 提供受控入口。
- 契約、文件及排程器測試通過後，`python scripts/run_module_tests.py qa` 退出 1。M02 42 passed，申辦 85 passed、3 xfailed，QA 439 passed。§11.1 的匹配 C-N01（326 passed、2 xfailed、1 failed）、歸屬 C-E03／F-E01（242 passed、2 failed）、客服 D-E03（335 passed、1 failed）皆在 /termination 得到 422 `termination_notice_mismatch`。機會 F-E04 在 diagnostics，沒有列入這四項。以上為上輪結果，未涵蓋以下續約修復。

### 11.5 本輪逐項修復與重現

以下命令從根目錄執行，Python 3.12 設 `PYTHONDONTWRITEBYTECODE=1` 及 `PYTHONPATH=.:apps/api/src`。短 SHA 可由 `git rev-parse <短碼>` 展開。命令 A、B、E 使用合成身分和掛載的正式 HTTP handlers，付款由 M14 開發用發票、付款意圖及 webhook 處理。C 以固定時鐘和 fake gates、payment、evidence 走 M02 正式命令與查詢。D 使用正式畫面與模擬 HTTP，未收取真實款項。

| 觸發與位置 | 原件、修復與驗證 | 舊版 → 修正版 |
| --- | --- | --- |
| 續約已付款或未付款皆顯示首期交易。S04.1 `apps/api/src/modules/subscriptions/service.py` 的 `Subscriptions.progress`、`_payment` | 核對 `SubscriptionProgress.fixed_total`、`payment` 及 `waiting_on`。依已開始且未被終止排除的服務期選取合約明細與 `PaymentPort.period_ref`。提前付款不切換當期，起始時才切換成交價和原款。年約合成准入在 180 天後逾期，仍優先交權益查核。月約門檻有效而未付款時才交財會。 | A 於 `801a9fd4afdbd5935eebece47f68fdc2707f5e62` 退出 1，2 failed。初修後年約誤期望只待付款，1 passed、1 failed。核對 M04 期限後另加月約，`c8a740e1f40b84993b054fe8838a452758b33521` 退出 0，3 passed、86 deselected。 |
| 待查款項缺原交易 ID，發票截止日晚一天也可開通。同檔 `_renewal_lines`、`renewed_periods_paid` | M14 付款、發票及每行的客戶、申辦、契約、服務 ID、代碼、UTC 期間、數量、稅別版本、幣別及總額共用核對。依 `InvoiceLine` 的 date 和 M02 的 UTC 服務起迄日期比對。只引用唯一待查交易，不推測多筆中哪一筆已收。財會查回同筆 pending → paid，契約營運查明細仍 403。錯期或異服務無新權益及網站送件。 | B 於 `85dfc02da842e680a9c7130411edb39d6a64bea1` 退出 1，2 failed → `533aeec383d4d263463d742d4625c984dd7eee0f` 退出 0，2 passed、88 deselected。 |
| S04.3 續約後明細仍顯示首期截止，到期到排程間可見舊權益，遲到重評後終止重發截止事件。M02 `domain.py` 的 `Entitlement.for_read` 與 `service.py` 的 `_contract_view`、`suspend_entitlement`、`evaluate_entitlements`、`_compute_target`、`_land_termination` | GET 及終止回應使用各期合約最晚約定日，保留簽署快照及獨立終止時間。到期前一微秒仍有效，到點後舊 as_of 也不傳回 active，禁止暫停失效權益。重評遲一天時，`contract.service_ended.ended_at` 仍為期末，`occurred_at` 為處理時間。後續僅截止未結期間，撤權版本歷史仍完整。 | C 於 `3b8ae1297c846d885bcc0396e91d558698368ff8` 退出 1，3 failed、1 passed → `41520e38a89b812706a77f1e94ff79ee351fdfd6` 退出 0，4 passed、41 deselected。該版另跑 `tests/modules/contracts_entitlements` 45 passed、`tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py` 88 passed，分別用 `python3 -m pytest -q --tb=short`，均退出 0。 |
| 款項已有原交易仍只顯示待處理。S04.1 `apps/admin/src/features/subscriptions/ProgressPanel.tsx` 的 `conditions` | 提示財會查核原筆及避免再付。兼具財會角色才顯示既有收款對帳入口，於該頁以原付款 ID 查詢。重查後同一編號顯示已確認，無 POST。 | D 於 `fdc928210dd3bef4a4112fd22a9006f87bbda129` 退出 1，1 failed → `aa263b0960127a5a1fadc78ba90e88ffe1eb70cb` 退出 0，1 passed。該版 `npm run build --prefix apps/admin` 退出 0，有大於 500 kB 的 chunk 警告。F 退出 0，89 passed、0 failed、2 skipped（Chrome 尺寸）。 |

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
# A
python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'uc04_d_e03'
# B
python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'unpaid_monthly_renewal or renewal_requires_the_invoiced'
# C
python3 -m pytest -q --tb=short tests/modules/contracts_entitlements -k 'renewal_window or m02_009'
# D
node --test --test-name-pattern='same unanswered renewal payment' apps/admin/tests/subscription-change.test.mjs
# E
python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'uc04_d_e03 or uc04_d_scheduled_cutoff or uc04_d_n01 or review_r1 or uc04_d_e02 or uc04_a_n01_payment_is_a_condition'
# F
node --test --test-concurrency=1 apps/admin/tests/subscription-*.test.mjs tests/modules/contracts_entitlements/*.test.mjs
```

### 11.6 已續期仍有銷售工作

`aa263b09` 執行下列探查退出 1。正式會員入口建立同約下一期，M14 確認續期款，M02 按期啟用且網站有回執。第一次查詢、期末前一微秒、到期後各有一個 `('renewal_offer', 'open')`。M10 仍保存首期末，M02 明細已為下期末。這是會員自助續期，`auto_renew` 仍為 false。不得據此宣告已有自動授權或零銷售工作。

- 目前 `apps/api/src/modules/crm/service.py#sweep_worklists` 依初次 `contract.effective` 的 `service_ends_at` 排工作。已付款續期不應再發一次契約成立事件。請 UX5-OPPORTUNITY 核對同契約的下一期與該期有效付款，已續期則不再派案並結束同週期舊工作。其 `ff325063` 的 `_renewal_needs_no_offer` 另查 `SyntheticSourceInputs.renewal`，僅有自動設定或不同契約的 successor 仍不足以證明同約續期。該工作線未在此版執行。
- F-E04 請 API／RBAC steward 協調客戶本人設定與取消逐期授權。現行 `AmendmentRequest` 只建立指定的一期，`ContractServiceRead` 沒有設定欄位，`contract.contract_service.auto_renew` 預設 false。建議授權原件綁本人、契約、服務鏈、固定方案版本、費用、週期與適用期間，撤回後停止後期排程。每期核對原件、當期版本、已登記終止與核定條件，異動須重新取得同意。未知只查原件。不得默認既有會員同意、重送收款、以取消自動續訂代表即刻終止，或在 M02 回寫 CRM 工作。正式政策及外部接線待核定。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src:tests/modules/ux5_subscription python3 - <<'PY'
from contextlib import contextmanager
from datetime import timedelta
import pytest
import test_ux5_subflow_behavior as t

with pytest.MonkeyPatch.context() as patch, contextmanager(t.harness.__wrapped__)(patch) as h:
    customer, app, cid, terms = t._monthly_renewal(h)
    contract = "/contracts/" + cid
    case = t.SUB_APPS + "/" + app
    def sales():
        rows = h.call("sales-supervisor", "GET", "/crm/worklists?limit=200&as_of=2099-01-01T00:00:00Z").body["items"]
        return [(r["action_type"], r["state"]) for r in rows if r["customer_id"] == customer and r["worklist"] == "renewal"]
    print("prior sales", sales())
    h.call("member-a", "POST", contract + "/amendments", terms, etag='"2"')
    period = next(r for r in h.m02_state().contract_services.values() if r.contract_id == cid and r.predecessor_service_id)
    paid = h.pay_contract(customer, app, cid, total="1200.00", service_ids=(period.id,))
    crm = h.service("M10", "service")
    first_end = crm.repository.snapshot().contracts[h.world.tenant_id, cid].service_ends_at
    print("renewal auto, M10 first end, M02 renewed end", period.auto_renew, first_end == period.starts_at,
          h.call("contract-operator", "GET", contract).body["service_ends_at"] == t.wire_time(period.ends_at))
    t._advance_clock(patch, h, period.starts_at - timedelta(microseconds=1))
    crm.sweep_worklists(h.world.tenant_id, as_of=h.now)
    print("before start", sales())
    t._advance_clock(patch, h, period.starts_at)
    h.world.tick()
    now = h.call("member-a","GET",case).body
    assert now["payment"]["id"] == paid["payment_id"] and now["entitlement"]["state"] == "active"
    assert now["waiting_on"] is None
    crm.sweep_worklists(h.world.tenant_id, as_of=h.now)
    print("after start", sales())
    assert not sales(), "renewed contract still gets a renewal offer"
PY
```

### 11.7 修正版回歸與相容性

命令 E 於 `fdc928210dd3bef4a4112fd22a9006f87bbda129` 啟動，15 passed、75 deselected，退出 0。其後 `aa263b09` 只改 S04.1 前端，後端及 Python 測試相同。含未付款與待查恢復、錯期負例、跨期啟用、預定截止排除新期、指定終止、原審查回歸。合成 HTTP 回應與事件不代表外部供應商已驗收。

`aa263b09` 依序執行 `python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/check_contract_generator_parity.py` 均退出 0。271 操作、500 schemas、69 事件、493 正例、510 反例，SQL 14 檔 2819 條語法通過。沿用既有 API、事件、RBAC 與資料表，無新增 migration。未在此 VM 啟動瀏覽器、服務或資料庫。兩項驗收仍待驗。

### 11.8 期末無續期款的排程與跨模組原件

S04.1 於首期到點後已不再顯示可用，但財會收到的已結束服務清單是空的。M02 `plugin.py` 註冊的 `DueStartWorker.run_once` 只挑可開通的新期，且 `_compute_target` 優先保留暫停狀態。未付款或暫停時，沒有其他事件觸發的契約可能永遠收不到原期截止事件。

| 原件及程式定位 | 舊版重現 → 修正版 | 未驗範圍 |
| --- | --- | --- |
| `tests/modules/contracts_entitlements/test_uat.py` 的 `test_renewal_window_worker_ends_first_period_even_without_next_payment`、M02-011。正式 `workers/tasks/contracts_entitlements/tasks.py` 呼叫 M02 `service.py` 的 `evaluate_entitlements`。 | G 於 `4ff5b9be487dff4881994ed9f4c9c360718f9a69`，到點兩案 processed 都是 0，退出 1，2 failed、1 passed。於 `d6cc1dc9d4da43dc9163a5ba10c41a4f5ed4de51` 退出 0，3 passed、44 deselected。重跑不重複，第二期全程未付，遲一天執行仍依第二期末截止。H 退出 0，47 passed。 | 合成付款、准入及原件 port，固定時鐘。未接 production 排程。 |
| `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py` 的 `test_uc04_d_e03_unpaid_monthly_renewal_goes_to_finance_and_recovers_once`。正式 HTTP、world.tick、跨模組消費者，查 M14 `ended_services`、M10 `contract_service_to_contract`、M11 `service_ends` 及 M02 outbox。 | 以 `git archive 4ff5b9be` 的暫存副本，只換入 `git show 1c75cc2e:tests/modules/ux5_subscription/test_ux5_subflow_behavior.py` 的該檔。I 退出 1，1 failed、89 deselected，M14 為空。相同案例在 `1c75cc2e197e7ea808cbcaf923fee7048e50184f` 退出 0，1 passed、89 deselected。未付時只截止原期。補款重查後仍只有原期一筆截止事件，新期有自己的權益及網站回執。 | 此處核對 M10 服務歸屬，§11.6 的銷售工作仍未解。網站與金流使用合成 provider。 |

每個租戶、每份契約每輪最多一次評估。自然到期用獨立的 `worker-due-end` 冪等鍵，既有 `worker-due-start` 鍵維持相容。首期截止與下期起始相同時由同一命令重驗，所有啟用均保留逐期付款與准入檢查。已到登記終止日仍交 `DueTerminationWorker` 處理。操作說明見 `workers/tasks/contracts_entitlements/RUNBOOK.md`。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
# G
python3 -m pytest -q --tb=short tests/modules/contracts_entitlements -k 'renewal_window_worker or m02_011'
# H
python3 -m pytest -q --tb=short tests/modules/contracts_entitlements
# I
python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'unpaid_monthly_renewal'
# J
python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'due_start or period_ends_during or uc04_d_e03 or uc04_d_scheduled_cutoff or future_termination'
# K
python3 -m pytest -q --tb=short tests/modules/ux5_subscription
# L
python3 -m pytest -q --tb=short qa/test_ux_v4_subscriptions.py qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py
```

J 在 `d6cc1dc9` 啟動，退出 0，11 passed、79 deselected。含到期前等候、准入撤回、查詢中到期、未付款續期與補款、已付續期、終止優先。其後只有測試與文件差異，新增的三方讀回另以 I 驗證。

K、H、L 另一次從 `acfd3c4b` 起依序跑，三個程序皆退出 0。K 收集舊版 88 案，85 passed、3 xfailed（§11.1 雙服務），H 收集 45 案，45 passed，L 共 30 passed。執行期間工作樹有更新，不能當作單一新 SHA 的完整回歸。新版 K 共 90 案，最新整套結果待託管工作。Python 的 HTTP 案例有 Starlette TestClient 的 httpx 棄用警告。此輪 `8e89c41a` 執行 `python3 scripts/validate_docs.py`（237 項）和本地乾淨副本 `python3 scripts/check_public_repository.py`（2438 檔）均退出 0。

| 驗收鍵 | 證據及限制 |
| --- | --- |
| `operational_acceptance_sha` | 待驗。尚無本輪獨審、同版完整 CI 或合併 SHA。§11.1 四檔及 §11.6 需跨線協作，PG16 尚無申辦持久化診斷結果。 |
| `ux_v5_acceptance_report` | 待驗。§8 差異表、§11.4 上輪 Chrome、§11.5–11.8 本輪重現及回歸可供核對。尚需本輪兩種尺寸、跨模組及合併後正式驗收。§8–10 的其他未解項保留。 |

### 11.9 PR #607 與 MATCH #613 的雙服務承接

2026-12-26 原工作樹 `codex/ux5-subscription`、遠端與 PR #607 均從 `65b91884088426cfd87627bbc6e01721a5146e77` 接續，與 dev 共同基準 `bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`。原卡僅本次 Codex owner 執行，Antigravity2 獨審。既有未追蹤的 `apps/admin/node_modules` 連結未動。以下均為檢查點。

| 觸發與來源 | 原版及修正後實跑 | 差異與未驗項 |
| --- | --- | --- |
| S04.2 兩服務只評一項，或其中一項被否決後只重評另一項 | MATCH `7742b6ff08ee517fc0ac4a1ddef0ab0f197b4729` 原檔三項均為 XPASS(strict)，退出 1，3 failed、72 deselected。在同一份 `git archive` 只移除標記後，普通 pytest 退出 0，8 passed、67 deselected。 | MATCH 的 `synthetic_projections.py` 用 `_suitability_by_service` 逐服務取結論，`project_suitability_gate` 保留 M01 未採用評估的防護。六例、改版前評估及遲到事件均通過。未推送 MATCH 分支。 |
| 本卡 [獨立測試提交](https://github.com/ajoe734/longhao-advisory-ops-platform/commit/9b87d1d0820ab9d6fd2b45591fdc9fd38fb15ea9) `9b87d1d0820ab9d6fd2b45591fdc9fd38fb15ea9` | 相同八案退出 1，5 passed、3 failed、82 deselected。上述三案仍顯示 `suitable`，POST 接受且各建一約，於 P 的 `_require_spec` 失敗。 | 本卡 `get_company_acceptance_review` 與 `decide_company_acceptance` 同讀最新適合度，尚無 MATCH 逐服務判斷。不得以 MATCH 結果代替本卡結果。 |

只改 P 一檔，+3/−4。刪除唯一的 `needs_match` 宣告與 `one_denied_then_the_other_reassessed`、`second_never_assessed`、`first_never_assessed` 的 `marks=needs_match`。原六組輸入、預期、GET/POST、契約數、拒絕代碼與所有斷言保留。兩版原始 `TWO_SERVICES` 至該測試結尾逐位元相同。重建 MATCH 原檔後，對獨立提交執行 `git apply --check` 及實套均成功，產生的檔案與實測副本一致（blob `e1f522b1adac8b07b3a316f2fe66fdbc447fecb7`）。**本卡自該提交起已釋放 P 的後續寫入**，由 Supervisor 原生交接單檔範圍。其他本卡測試及終止通知 helper 維持本卡寫入。

```bash
# 在本卡根目錄匯出 MATCH 原版，檢查其原標記，再套單檔差異。兩個預期退出 1 的命令分別讀取結果。
F=tests/modules/ux5_subscription/test_ux5_subflow_behavior.py
M=7742b6ff08ee517fc0ac4a1ddef0ab0f197b4729
T=9b87d1d0820ab9d6fd2b45591fdc9fd38fb15ea9
K='decision_sheet_agrees_with_acceptance_for_two_services or b_e01_assessing_another_service or b_e01_late'
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
D=$(mktemp -d)
git archive "$M" | tar -x -C "$D"
(cd "$D" && python3 -m pytest -q --tb=short "$F" -k 'one_denied_then_the_other_reassessed or second_never_assessed or first_never_assessed')
git diff "$T^" "$T" -- "$F" | (cd "$D" && git apply --check)
git diff "$T^" "$T" -- "$F" | (cd "$D" && git apply)
(cd "$D" && python3 -m pytest -q -v --tb=short "$F" -k "$K")
python3 -m pytest -q -v --tb=short "$F" -k "$K"
```

### 11.10 UC-04-A 首期發票與啟用

首期與續期都由 `longhao_platform/synthetic_projections.py#project_payment_condition` 接收 M14 付款。舊版 `Subscriptions.matches_payment` 比對本人、申辦、契約、服務 ID 集合與價金，未核對明細的服務代碼、日期及稅別版本。以合成會員、真實申辦、承接、發票、付款意圖與 webhook 路徑重現。金流和網站回執是合成來源。錯一日的首期款在 `9b87d1d0` 使權益變為 active 並送出一次開通。

| 觸發與原始碼 | 只增回歸的 `fbd708f322fe1fb4828bfe7a4eeb87880d791078` | 修正後 `7d442631ed53ca0f9d7cedf744729ab05068e442` |
| --- | --- | --- |
| Q `test_first_payment_requires_the_invoiced_service_and_period_to_match`。M02 服務時間為 UTC，M14 `InvoiceLine` 為 date。 | 發票截止晚一天，預期原筆 `received`，實得 `confirmed`。命令 M 退出 1，1 failed、3 deselected。 | `apps/api/src/modules/subscriptions/service.py` 讓首期、續期、待查款共用 `_invoice_periods`，首期仍需完整覆蓋原選項與權益。錯期與錯服務各保留 M14 原交易 paid，申辦待財會，無開通。相符交易才開通一次。M 退出 0，1 passed、3 deselected。 |
| D `unmatched receipt`。S04.1 已承接、已收款、尚未滿足契約收款條件。 | 財會收款列 `data-blocking=false` 且仍提示承接。N 退出 1，1 failed。 | `apps/admin/src/features/subscriptions/ProgressPanel.tsx#conditions` 標出待核對契約明細與原交易，提示勿重付。契約營運看不到財會操作。O 退出 0，3 passed，含待查續期與不承接。 |

```bash
# M
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k first_payment
# N、O
node --test --test-name-pattern='unmatched receipt' apps/admin/tests/subscription-change.test.mjs
node --test --test-name-pattern='unmatched receipt|same unanswered renewal payment|paid case' apps/admin/tests/subscription-change.test.mjs
```

沒有更改免付款或未核定政策分支。例外款的財會核銷仍由原交易處理，本案不發起扣款或自動退款。

### 11.11 跨線交付與驗收邊界

- `9b87d1d0` 和 `7d442631` 均直接跑 §10.6 七檔原命令，退出 1，18 passed、5 failed、216 deselected。分析 14、交付 3、會員 1 通過。下表四檔均在終止入口 422 `termination_notice_mismatch`，尚未走到後續斷言。沒有替換模組或改成略過。
- `tests/modules/contracts_entitlements/termination.py` 來源 [`ac2624872688125e17ef6c0e81fbcf2619762e1e`](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/ac2624872688125e17ef6c0e81fbcf2619762e1e/tests/modules/contracts_entitlements/termination.py)，blob `13952a40b46308f0030ba5313bf70d39838bc014`。該提交另含產品程式。由 Supervisor 協調原件交付，原卡版本實際包含該檔後才能匯入。缺檔時可依 §10.3、§10.11 在各自測資產生同格式的合成通知。不得把一般附件當通知，或放寬 M02 的身份、用途、指定契約、摘要、時間精度及版本核對。
- 核對 `origin/dev@ba4395ebee7faac5c295f98ecfe0f125a1219f93` 及以下遠端版本，均無該 helper。四檔仍由原卡寫入。正式交付進入 dev 後，本卡正常合併並重跑 §10.6、受影響套件及 §11.9。

| 原卡與讀碼版本 | 入口與交付所需原件 |
| --- | --- |
| MATCH #613 `7742b6ff08ee517fc0ac4a1ddef0ab0f197b4729` | C-N01 將 `desk.customer`、原契約、同一時點、`synthetic_termination` 與 false 綁定，保留終止後不得續行。 |
| OPPORTUNITY #567 `ff325063b730c2349d9a7e95f6314bf5075155fd` | 歸屬 `Desk.terminate` 的 C-E03、F-E01 綁定讀回的本人與當次生效時間，保留歸屬與收回限制。機會 F-E04 使用已付期末，仍需改正「登記即撤權」預期，依 §10.9 驗前一微秒、到點及排程後三個狀態。 |
| SERVICE #575 `f37bd10f5d41b6e609904091b07c448640bd6561` | D-E03 綁定 `profile` 的客戶與契約、`complaint_termination` 及 true，保留申訴原件和同筆退款待查。 |

在 `7d442631` 執行 §10.9 原命令退出 0，確認已付期末前有效、到點撤權、排程後終止。此獨立探查不抵 F-E04 原檔。M02 `ContractService.auto_renew` 與 `database/migrations/0001_domains.sql` 都預設 false。`create_contract_amendment` 只建立指定期，並無授權及取消逐期自動續訂的 API。此項依 UC-11-F-E04 交 OPPORTUNITY 與 API、RBAC steward 確認，不能由本次續一期推定客戶同意後續扣款。

同版執行 §11.6 原命令退出 1。續期交易正確、權益 active、網站回執已確認，M10 首期末仍等於第二期起點。續期前、第二期前一微秒及開始後均有一筆 open 的 `renewal_offer`。OPPORTUNITY 上列版本的 `SyntheticSourceInputs.renewal` 取最晚到期權益，`_renewal_needs_no_offer` 另看既有案件、自動模式或 successor 契約，仍需由原卡核對同約服務鏈、續期付款和舊工作結案。該分支僅讀碼。

### 11.12 回歸與收證位置

在 `7d442631ed53ca0f9d7cedf744729ab05068e442` 用 Python 3.12.3、pytest 9.2.0、Node 22.23.5。§11.8 H、L 均退出 0，M02 47 passed，QA 31 passed。§11.5 F 退出 0，90 passed、2 skipped，兩個尺寸均須 hosted Chrome。`npm run build --prefix apps/admin` 退出 0，有 chunk 超出 500 kB 的警告。網站、簽署、發票及付款均使用合成資料，未對外發送。

- `python3 scripts/validate_docs.py`、`python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/check_contract_generator_parity.py` 均退出 0。237 項驗收定義，271 操作、500 schemas、69 事件、493 正例、510 反例。14 檔 2819 條 SQL 語法通過。從 HEAD 匯出乾淨副本，以本工作樹的 Git 索引執行 `python3 scripts/check_public_repository.py` 退出 0，2438 檔。相對 `65b91884` 沒有 API、事件、fixtures、RBAC 或 migration 變更。
- `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` 退出 0，1 passed、48 deselected。該檔 `discover_module_postgres_test_files` 只掃 `tests/modules`。`PYTHONPATH=.:apps/api/src python3 -m pytest --collect-only -q tests/diagnostics/test_ux5_subscription_persistence.py` 退出 0，收集 24 項，執行 0 項。需 CI steward 協調選案、PG16 JUnit 及重啟讀回。既有 [PG16 job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51956044827/job/160638503369) 用的是 `9b87d1d0` 與 `fd6ec34f` 的測試合併 `a8bdc0cafd2445d95d12a9406ef959df30b6312e`，PG 16.16 共 56 檔 1524 項，未含該診斷，也未含 §11.10 修正。
- 完整申辦套件用 §11.8 K，Chrome、PG16 及受影響模組由既有 PR 工作流程執行。最終結果按每輪 head、測試合併 SHA、job 與 artifact 記在 [PR #607](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/607)。本卡維持草稿，不以舊版成功或未執行項目抵驗收。

| 驗收鍵 | 未完成條件 |
| --- | --- |
| `operational_acceptance_sha` | §11.9、§11.11 仍有失敗。跨卡正式整合後，須同版完整 CI、Antigravity2 獨審、合併及以實際合併版重驗。 |
| `ux_v5_acceptance_report` | §8–11 全部未解項保留。最後候選須對應繁中 Chrome 1440×900、1280×800 的原件與實跑數，列出 PG16 未選案、網站與外部原件未接線、容量、時限及對客政策待核定。 |

### 11.13 首期待查與跨期開通

PR #607 的上一版是 `29ccd8f5ddc080d254588c38df1be3a9de3d0e82`。本輪仍在 `codex/ux5-subscription`，共同基準 `bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`。§10 四個退修項目與 §11.9、§11.11 的跨卡缺口繼續追蹤。以下重現版只新增測試，修正版均為檢查點。Q 使用合成身分、M14 合成付款及網站替身，透過 TestClient 呼叫正式路由。畫面用 JSDOM 掛載正式 ProgressPanel，只有 HTTP 資料為合成。

| 觸發情境與依據 | 修正、原件與拒絕路徑 | 舊版 → 修正版 |
| --- | --- | --- |
| A-3、S04.1 首期付款待查。財會已建立唯一相符的付款意圖，進度卻缺原交易，畫面無法提示勿重付。 | `apps/api/src/modules/subscriptions/service.py` 的 `_payment`、`_pending_payment`、`_initial_periods` 共用原 `_invoice_periods` 核對本人、契約、期間、服務及價金。首期必須完整涵蓋全部首期服務。錯服務或多筆可能的交易不猜編號。契約營運只能看到編號，讀付款明細仍為 403。財會查回同筆 pending → paid，交易數不變、網站只送一次。 | A 在 `65039e27351fa7c09d7d48b584c0003c9eaacad9` 退出 1，1 failed，編號為 null。於 `bf675b78084409e383a97509135b22cd38c9c631` 退出 0，1 passed、4 deselected。 |
| C-3、C-E02 查詢期間權益到期，舊回執仍寫入 M03。 | 同檔 `sync_active`、`retry_activation` 均在查詢後重查當期權益，`_confirm` 另保護直接送出後才返回的回執。測試只讓合成網站查詢跨過到期時點。核對 M03 尚未確認、原開通保留待查紀錄、會員端已到期且停止開通、無重送與成功回補稽核。 | B 在 `9ead7a4f0c08cbbd2abbbb1311fab16312b80cb3` 退出 1，2 failed。自動路徑記為已訂閱 model-a，人工路徑回 202。於 `e7f89d0f15941e7b698de9dad680fdfb4c5382db` 退出 0，2 passed、5 deselected，人工路徑回 409 `activation_not_recoverable`。 |
| C-E01、S04.1 首次查詢即斷線，系統一直待處理，沒有原事件與下次查詢計畫。 | `sync_active` 保留原事件與排程。無回應不填送出或查回時間，不允許人工重送。到期仍無回應才標示需升級。來源恢復先查原件，已完成只回補，未找到才首次送出。員工從 `apps/admin/src/features/subscriptions/ProgressPanel.tsx` 看到阻塞、時點及維運提示，會員不收到內部追蹤資料。 | C、D 在 `06652b1fc283023d977aa749f85e48d5963e4ba0` 均退出 1，各 2 failed。API 無事件識別，畫面未標阻塞也無會員提醒。於 `cd7f1dc91a2832c86c9799a3625b4dcd8879c0dc` 均退出 0，C 2 passed、7 deselected，D 2 passed。C 的時間斷言改用正式 wire_time 格式，保留六位小數秒。 |

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
# A
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k first_payment_tracks
# B
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k expiring_during
# C
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k first_activation_lookup
# D
node --test --test-name-pattern='first lookup' apps/admin/tests/subscription-states.test.mjs
```

沿用 `SubscriptionProgress.legendflow` 的 pending、可空時間及內部查詢欄位。首次查詢排程只在合成服務記憶體中，未送出前不代表已有外送或回執。SQL 提案的 `contract.subscription_activation_sync` 只接受 unknown 與 acknowledged 且要求 last_checked_at。未回應的首次計畫尚不能靠此表跨重啟保存。未調整授權、契約產生器、事件、fixtures 或 migration。排程間隔與升級時限仍待核定，無正式外部通知或付款。

### 11.14 MATCH #613 隔離整合探查

`git merge-tree` 發現兩檔三處衝突。以 §11.13 的修正版及 MATCH `7742b6ff08ee517fc0ac4a1ddef0ab0f197b4729` 產生暫存副本，不更動任一分支。僅在該副本的 `apps/api/src/modules/contracts_entitlements/` 解決以下衝突。

1. `domain.py` 的 Entitlement 同時保留本卡的 `for_read` 與 MATCH 的 `held`。
2. `service.py` 的 `suspend_entitlement` 先依本卡實際時間判斷終態，再用 MATCH 既有的「同原因已暫停」判斷。不同原因仍能新增主管保留。
3. 同檔 `_compute_target` 保留本卡的 revoked、expired、terminated 和到期優先順序。之後改用 `if entitlement.held or not gates_ok:` 判斷暫停。如此才能在條件恢復後解除條件暫停，又不會讓主管暫停阻擋到期。

```bash
S=cd7f1dc91a2832c86c9799a3625b4dcd8879c0dc
M=7742b6ff08ee517fc0ac4a1ddef0ab0f197b4729
D=$(mktemp -d)
tree=$(git merge-tree --write-tree --name-only "$S" "$M" | head -1)
git archive "$tree" | tar -x -C "$D"
cd "$D"
# 僅在暫存目錄依上列三項解決衝突
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
python3 -m pytest -q --tb=short tests/modules/contracts_entitlements
python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'decision_sheet_agrees_with_acceptance_for_two_services or b_e01_assessing_another_service or b_e01_late'
```

兩組均退出 0，M02 54 passed，六種雙服務判斷與改版、遲到評估 8 passed、82 deselected。正式整合時須再驗證這三處，尤其不可留下 `entitlement.status == "suspended" or not gates_ok`，否則條件恢復仍無法解除暫停。這次沒有改 P，與本卡 `9b87d1d0` 的 P 同為 blob `55737aaea88b83d33263c21ade99c58cddc748d7`。此結果不抵兩張卡的 CI、四檔五案終止測試或任何 acceptance。

### 11.15 本機回歸與上一版 hosted 原件

§11.13 的 `cd7f1dc91a2832c86c9799a3625b4dcd8879c0dc` 使用 §11.12 同版工具。以下命令由儲存庫根目錄各自執行。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/contracts_entitlements
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short qa/test_ux_v4_subscriptions.py qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py
npm run build --prefix apps/admin && node --test --test-concurrency=1 apps/admin/tests/subscription-*.test.mjs tests/modules/contracts_entitlements/*.test.mjs
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'uc04_c_ or review_r1 or unpaid_monthly_renewal or renewal_requires_the_invoiced or uc04_a_n01_payment_is_a_condition or uc04_b_e02 or decision_sheet_agrees_with_acceptance_for_two_services'
```

| 範圍 | 本機結果 |
| --- | --- |
| M02、申辦 QA 與共用目錄 | 分別退出 0，47 passed、36 passed。TestClient 有 httpx 棄用警告。 |
| 管理端 | 建置退出 0，有超過 500 kB 的 chunk。Node 退出 0，92 passed、2 skipped。1440×900 與 1280×800 交 hosted Chrome。 |
| P 選跑 | 退出 1，25 passed、3 failed、62 deselected。仍是 §11.9 的 `one_denied_then_the_other_reassessed`、`second_never_assessed`、`first_never_assessed` 在第 1431 行讀到 suitable。 |
| §10.6 七檔 | 退出 1，18 passed、5 failed、216 deselected。F-E04、C-N01、C-E03、F-E01、D-E03 仍在原通知核對時回 422 `termination_notice_mismatch`。 |
| §11.12 靜態與相容性 | 文件 237 項，271 操作、500 schemas、69 事件、493 正例、510 反例。SQL 14 檔 2819 句，契約產生器一致性、乾淨副本 2438 檔公開檢查及 `git diff --check bf405c5f..HEAD` 均退出 0。 |

上一版 `29ccd8f5ddc080d254588c38df1be3a9de3d0e82` 的 [run 51957690576](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51957690576) 僅供追溯，未含 §11.13。測試合併 `22869caead794459483a78e942ea18a5e8d559ac` 的 base 是 `b19df358093968a407275f5c086b87f4f0b10c24`。

- [Chrome](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51957690576/job/160643760924) 直接檢出上一版 head，TAP 3562 passed、0 failed、0 skipped。第 223、224 項涵蓋條件矩陣、承接及變更抽屜兩種尺寸與鍵盤。見 [原件 17915389879](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51957690576/artifacts/17915389879)。
- [PG16](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51957690576/job/160643761200) 使用測試合併，56 檔 1524 項通過。仍缺 §11.12 的申辦持久化 24 案。
- [完整模組](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51957690576/job/160643761206) 使用測試合併，`python scripts/run_module_tests.py qa` 退出 1。M02 47 passed、qa 452 passed、P 87 passed 及 3 failed，另有 MATCH C-N01、歸屬 C-E03、F-E01、SERVICE D-E03 共 4 failed。F-E04 診斷需另跑。

### 11.16 OPPORTUNITY 同約續期與到期讀回

以下只在暫存副本檢查。OPPORTUNITY 工作中提交尚未整合到本卡。樹 `4e510f9d86bc9e0fa69633de795356ecd988008e` 沒有衝突。

```bash
set -e
S=cd7f1dc91a2832c86c9799a3625b4dcd8879c0dc
O=af44819fddc07941eead4f36080ed0bc0698350d
D=$(mktemp -d)
tree=$(git merge-tree --write-tree "$S" "$O")
echo "$D" "$tree"
git archive "$tree" | tar -x -C "$D"
cd "$D"
set +e
# 在此目錄分別執行 §10.6、§11.6 和以下命令
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k test_gap_f_e04_
```

- §10.6 退出 1，20 passed、2 failed、218 deselected。歸屬 C-E03、F-E01 通過，MATCH C-N01 及 SERVICE D-E03 原通知仍被拒。§10.6 原篩選 `test_gap_f_e04_refusing` 不再命中改名的 F-E04。上列補跑退出 1，1 failed、18 deselected。通知已受理，期末前一微秒仍有效。到點但尚未執行排程時，第 610 行預期 active，本卡依 §10.9 讀到 revoked。正式整合請原卡依新行為保留前一微秒、到點與排程後終止三項斷言，後續選跑改用 `test_gap_f_e04_`。逐期自動授權仍缺。
- §11.6 原命令退出 1。原探查要求清單為空，但清單也保留已完成歷史。續期前是單筆 open，第二期前一微秒及開始後均只剩單筆 completed。用原命令在 `print("before start", sales())` 後及原末行改驗 `assert sales() == [("renewal_offer", "completed")]`，兩次均通過，退出 0。新斷言保留付款、當期權益與開通核對，也會攔截重複派案、遺失歷史及仍在處理的銷售工作。本卡原分支仍未含該修正。

以上未改其他工作線。完整新一輪 CI、實際測試合併、畫面和待驗項隨版本記在 [PR #607](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/607)。未交審。兩項驗收仍依 §11.12 保留。

### 11.17 UC-04-C 回執格式與查詢期間的版本變動

PR #607 上輪 head 為 `1a788baa67d363200b31dad9f5b09d6b825d3e0d`，與 dev 共同基準 `bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`。下列檢查點都在原分支，保留 §10 的四項退修與 §11.13 的到期回歸。Q 以合成會員、合成金流與 `SyntheticLegendFlow` 執行正式申辦、查款、排程及 HTTP 恢復。未寄信、扣款或連線外部網站。

| 觸發與核對 | 舊版重現 | 修改與結果 | 證據邊界 |
| --- | --- | --- | --- |
| A。權益有效但原事件回執時間為 2 月 30 日 | `2ea6ffe9b2c087f4f37c03267db3b3695e96ea13` 退出 1，2 failed。排程顯示 acknowledged，人工回 202 | `7398eefcbaa5902d7b4aa714edb744a9f2af0974` 的 `Subscriptions._matches_receipt` 依 `api/build_contracts.py` 的 `SubscriptionLegendFlowReceipt` 核對欄位、組合、當期權益、合成來源、非空引用及 UTC 日期。B 退出 0，6 passed。 | 兩條路徑另測無時區、空白或過長引用、錯誤 adapter、多餘內部欄位與非物件回執。未確認時會員看不到原件，M03 不記訂閱。原事件補回合法回執後不增加開通筆數。外部 adapter 尚未驗。 |
| C。查詢中已登記未來終止，權益 ID 仍相同 | `3863cb9da24129dbae1aec28913d9e60020690f2` 退出 1，2 failed。排程補登舊判斷，人工實際再送一次 | `f4041665a5aa280687dc8513cbd27d612c34069b` 的 `Subscriptions._activation_snapshot` 保存 M02 契約快照與當期權益版本。排程、人工重查及直返回執均再次核對。C 退出 0，2 passed。 | 在合成來源查詢時呼叫正式 `terminate_contract`，以原版本、合法通知及原操作者登記。人工回 409，沒有重送或重送稽核。重讀新版後可依原證據繼續同一事件。這是同一程序內的時序測試。 |

首版 C 嘗試在持有合成世界鎖時再從另一執行緒進入 TestClient，已停止該次卡住的檢查（143），改用同執行緒的正式終止命令後才取得上表重現。修正過程中另一次選跑 3 passed、1 failed，HTTP middleware 在拒絕後仍執行排程，令 `last_checked_at` 前進。C 允許這個時間單調前進，其餘欄位、原事件與實際外送數仍逐一核對。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
# A
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k invalid_activation_receipt
# B
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k 'invalid_activation_receipt or expiring_during or first_activation_lookup'
# C
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k lookup_rechecks_contract_version
```

### 11.18 UC-04-B 逐項承接與 KYC 更新

`f52f7dcd726d7c4eff90c085e98e13e6b850df4f` 接用 [MATCH #613](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/613) 在 `7742b6ff08ee517fc0ac4a1ddef0ab0f197b4729` 的四個檔案。只在本卡範圍接入 S04.2 所需的 M02 與合成投影，未提交其他工作線、M03 實作或其資料庫提案。P 仍是 §11.9 的原檔。沒有再修改三個案例的標記或斷言。

| 項目 | 依據與結果 |
| --- | --- |
| 同案兩項服務只有一項合格 | §11.15 的三個失敗發生在最後一份適合評估覆蓋其他服務時。合成投影 `_suitability_by_service` 依 M01 已採用的申辦和改版後簽署時間，逐服務讀 M03 原評估。`SuitabilityStatus.acceptance_status` 與 `ready_for_acceptance` 分別供抽屜與命令使用。D、E 在隔離副本退出 0，54 passed、8 passed。 |
| 已有服務遭否決、條件恢復、人工暫停、到期或終止 | M02 `Entitlement.held` 保留主管暫停，`_compute_target` 優先處理撤銷、已到期及終止。D 含 `test_ux5_matching_service_scope.py` 七案。合成環境不代表正式庫已能保存多個暫停原因。 |
| KYC 更新後，S04.2 待重評且承接回 422，S04.1 卻仍顯示通過 | F 在 `ed9ddda3ff77b28a3ea2c53749e7e2abc800ae18` 退出 1，1 failed，讀到 passed。`053dadf4299efcef9b1d41088dca369a9751416e` 在承接前令 `Subscriptions.progress` 採相同的 `acceptance_status()`。F 退出 0，1 passed。以 `POST /customers/{id}/due-diligence-refreshes` 觸發，營運與會員都讀到 pending，重評同服務後原案可承接。 |

隔離副本以 `git archive f4041665` 建立，從 `git merge-tree --write-tree --name-only f4041665 7742b6ff` 所得樹 `389643501e0d7297568935355ae5928927efd1ac` 只取下列四檔。兩個 M02 檔案按 §11.14 的三處順序解決衝突。D、E 通過後逐檔 `cmp` 與 `f52f7dcd` 一致。可直接在該提交重跑。若與原 #613 再合併，原共同基準仍會令 Git 標示兩檔衝突。整合時核對 §11.14 與下列版本，避免回退已到期權益或解除主管保留。

```bash
git ls-tree f52f7dcd -- apps/api/src/longhao_platform/synthetic_projections.py \
  apps/api/src/modules/contracts_entitlements/{domain,service}.py \
  tests/modules/contracts_entitlements/test_ux5_matching_service_scope.py
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
# D
python3 -m pytest -q --tb=short tests/modules/contracts_entitlements
# E
python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'decision_sheet_agrees_with_acceptance_for_two_services or b_e01_assessing_another_service or b_e01_late'
# F
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k reassessment_due_blocks
```

### 11.19 回歸、跨模組驗證與交接

本機使用 Python 3.12.3、pytest 9.2.0、Node 22.23.5、npm 10.9.9。產品與測試的最後提交為 `053dadf4299efcef9b1d41088dca369a9751416e`，其後只補本證據文件。從儲存庫根目錄執行。所有 TestClient 檢查的外部網站、簽署、原件及金流均為合成環境。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
# G
python3 -m pytest -q --tb=short tests/modules/ux5_subscription -k 'uc04_c_ or review_r1 or decision_sheet_agrees_with_acceptance_for_two_services'
# H
python3 -m pytest -q --tb=short qa/test_ux_v4_subscriptions.py qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py
# I
python3 scripts/validate_docs.py && python3 scripts/validate_contracts.py && python3 scripts/validate_sql.py && python3 scripts/check_contract_generator_parity.py && python3 -m longhao_platform.main --check
# J
npm run build --prefix apps/admin && node --test --test-concurrency=1 apps/admin/tests/subscription-*.test.mjs tests/modules/contracts_entitlements/*.test.mjs
git diff --check bf405c5f..HEAD
```

| 項目 | 版本、退出碼與讀回 | 邊界 |
| --- | --- | --- |
| D、G、H | D、H 在 `f4041665` 分別 47、40 passed。接入 MATCH 後 G 在 `f52f7dcd` 21 passed、69 deselected。D、H 在 `053dadf4` 分別 54、41 passed。均退出 0。 | G 含雙服務六案、回執查回、獨立續期與重送防重。FastAPI TestClient 有 httpx 棄用警告。 |
| I、J | `053dadf4` 均退出 0。237 驗收項、271 操作、500 schemas、69 事件、493 正例、510 反例。正式 SQL 14 檔 2819 句語法通過，契約產生器一致，14 個模組載入。建置通過，有超過 500 kB 的 chunk。Node 92 passed、2 skipped。 | 沿用 API、事件及 RBAC，無 migration。未在 VM 啟動服務。1440×900、1280×800 Chrome 交 hosted 執行。 |
| 七檔原通知 | `053dadf4` 依 §10.6 原命令，僅將 `test_gap_f_e04_refusing` 改為 `test_gap_f_e04_`，退出 1，18 passed、5 failed、216 deselected。 | MATCH C-N01、SERVICE D-E03、歸屬 C-E03 與 F-E01、機會 F-E04 仍使用無法核對的終止原件，HTTP 422 `termination_notice_mismatch`。四檔不在本卡寫入範圍。各原件欄位及 helper 見 §10.11、§11.11。 |
| `operational_acceptance_sha` | 未取得，PR #607 草稿，待 Antigravity2 同版獨審、CI 及實際合併。 | §10.1 四項仍以同一分支的實際回歸結果核對。前輪合併及測試合併不作本輪驗收。 |
| `ux_v5_acceptance_report` | 未取得。§8 差異表及 §11.17–19 是開發證據。 | 仍需合併版驗證。§8.7、§11.11、§11.13 的外部回執、授權、自動續訂、PG 儲存及制度核定限制保留。 |

[OPPORTUNITY #619](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/619) 的交審版另以唯讀合併樹 `b47370d320b06a02df68ecab114fe48c9eb74b42` 檢查，沒有改動任一分支。以下退出 1，2 passed、1 failed、38 deselected。歸屬 C-E03、F-E01 已通過。F-E04 的原通知也已核實，測到期時點第 610 行仍預期 active，實際讀回 revoked。原線整合時保留截止前一微秒仍有效、到點即撤權與排程後終止的驗證，見 §10.9。此結果不抵本卡七檔失敗。

```bash
D=$(mktemp -d)
tree=$(git merge-tree --write-tree 053dadf4299efcef9b1d41088dca369a9751416e 402a370c7debd48a35bab03221cf2400bd7ccb8c)
git archive "$tree" | tar -x -C "$D"
cd "$D"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short \
  tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py \
  tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py \
  -k 'test_gap_f_e04_ or test_c_e03_refund_and_termination or test_f_e01_an_active_annual'
```

### 11.20 上輪 PR #607 的 hosted 結果

[Run 51963546532](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51963546532) 的 PR head 是 `1a788baa67d363200b31dad9f5b09d6b825d3e0d`。六個工作均已結束，五個成功，一個失敗。此版早於 §11.17–19 的修改。

- [ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51963546532/job/160662043077) 直接檢出該 head，離線 1185 passed，TAP 3564 passed、0 failed、0 skipped。第 223、224 項為申辦矩陣、承接及變更抽屜的 1440×900、1280×800 繁中鍵盤操作。[原件 17918951645](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51963546532/artifacts/17918951645)。
- [PG16](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51963546532/job/160662043032) 在測試合併 `07ba1a3a3e54cd57347568c9a9584c67e93a00d9`（base `63967ad1e6b3ffa1c912bcd569de1517384bf50f`）執行，16.16 共 56 檔 1524 passed。未含申辦儲存診斷。
- [完整模組](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51963546532/job/160662042984) 於同一測試合併執行 `python scripts/run_module_tests.py qa` 退出 1。M02 47 passed、QA 457 passed、P 87 passed 與 §8.4.4 三項 failed。另有 MATCH C-N01、歸屬 C-E03 與 F-E01、SERVICE D-E03 的四項通知失敗。診斷 F-E04 另跑，詳見 §11.19。

本輪提交的實際 head、CI checkout、失敗及原件連結記在 [PR #607](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/607)。兩項驗收仍待獨立審查及合併後執行。

### 11.21 S04.1 跨期恢復、未執行證據與稽核回滾

接續 [PR #607](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/607) 的 `e2f451c0a8135305f9ef6c9a38968f0b8e888e44`。該版 [run 51970316225](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51970316225) 五個工作成功、一個失敗。head 的 UAT 1185 passed，Node／Chrome 3564 passed、0 skipped，含兩個尺寸的繁中鍵盤操作，[原件](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51970316225/artifacts/17921711951)。測試合併 `ace84c7243ca4576d356ca9ae6e30f74a03766da` 的 PG16 共 56 檔 1524 passed，未含申辦診斷。[完整模組](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51970316225/job/160683474136) 退出 1，申辦 90 passed、M02 54 passed、QA 462 passed。§11.18 雙服務三項已清除，§10.11 的四項通知及 MATCH G16 的 XPASS(strict) 留待整合。本輪沒有改動這些其他工作線的測試與標記。

**重現舊頁跨期**。在 `e2f451c0` 執行下列原畫面送出的請求。以正式 HTTP 建立兩期、付款、進入新期。新一期已有獨立的未執行證據，操作人仍看首期。結果 `response 202 retried_new_period True evidence_intact False`，退出 1。合成來源按各期分開查詢，錯在畫面未表明使用者所見的期別。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 - <<'PY'
import contextlib, pytest
from datetime import timedelta
import tests.modules.ux5_subscription.test_ux5_subflow_behavior as t
with pytest.MonkeyPatch.context() as m, contextlib.contextmanager(t.harness.__wrapped__)(m) as h:
    customer, app, contract, body = t._monthly_renewal(h, mode="unknown")
    path = f"{t.SUB_APPS}/{app}"
    before = h.call("contract-operator", "GET", path).body
    h.call("contract-operator", "POST", f"/contracts/{contract}/amendments", body, etag='"2"')
    period = next(row for row in h.m02_state().contract_services.values() if row.contract_id == contract and row.predecessor_service_id)
    h.pay_contract(customer, app, contract, total="1200.00", service_ids=(period.id,))
    t._advance_clock(m, h, period.starts_at + timedelta(seconds=1))
    h.world.tick()
    current = h.call("contract-operator", "GET", path).body
    assert current["legendflow"]["event_ref"] != before["legendflow"]["event_ref"]
    scope = (h.world.tenant_id, app, tuple(current["entitlement"]["active_ids"]))
    provider = h.service("M02", "legendflow_subscriptions")
    provider.not_executed[scope] = "not-executed-new"
    provider.mode = "acknowledged"
    response = h.call("contract-operator", "POST", path + "/activation-sync/retry",
                      {"reason_code":"provider_confirmed_not_executed"}, expect=(409, 202))
    print("response", response.status, "retried_new_period", response.body.get("legendflow",{}).get("event_ref") == current["legendflow"]["event_ref"], "evidence_intact", scope in provider.not_executed)
    assert response.status == 409 and scope in provider.not_executed
PY
```

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、版本與退出碼 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| UC-04-C 步驟 2、4，舊頁恢復新期 | `apps/admin/src/features/subscriptions/ProgressPanel.tsx` 的 `LoadedProgress` 回送進度的 `legendflow.event_ref`。缺值僅可重查。`apps/api/src/modules/subscriptions/http.py` 的 `ActivationRetry` 接收，`service.py` 的 `retry_activation` 在鎖內核對申辦與排序後當期權益。 | 上述舊 UI 送出 202。加上識別後舊 API 回 422。修正後回 409 `activation_event_changed`，保留新期證據。重看新期再送一次 202，原鍵重播不重送，換事件沿用已消耗鍵回 409，會員無權操作。 | A、B 在 `2cf4cc292f1af0ef142af568e96ca04c700c1109` 退出 1，API 1 failed、DOM 2 failed。在 `37c0900f7d1c15cd4c99928a9e7ac68474274adc` 分別 1、2 passed，退出 0。 | 給 API steward 的相容增補見 `api/build_contracts.py` 與所產生的 `api/openapi.yaml`。舊呼叫端省略識別仍依執行當下的權益處理，無法還原操作者曾看哪一期。S04.1 一律帶入。 |
| UC-04-C-E01 原事件未取得有效未執行證據 | 依儲存提案 `contract.subscription_activation_retry.not_executed_ref` 上限 256 與同申辦唯一條件，`retry_activation` 拒絕非字串、空白、不可列印字元、首尾空白、過長與重複證據。 | 257 字舊版會送出並回 202 → 新版 409。256 字可送出一次。重用、附空白都不重送，核對 provider.submit 實際次數及稽核。 | C 在 `3ca2bdbda5e2a86cc4c5ee7d3381f65e02f612f2` 退出 1，三項皆失敗。於 `b3a90074d287df2402462dc28366f5a14c121c00` 3 passed，退出 0。 | 合成 LegendFlow。正式來源引用格式、重查間隔與升級時限待核定。 |
| UC-04-C 步驟 3、4，稽核提交失敗 | 同檔 `_audit_retry` 先於消耗證據、重送、`_record_confirmation` 及 M03 訂閱投影。C 用 M02 真正的 `InMemoryRepository.atomic`，在寫入稽核後、提交工作副本前注入 I/O 失敗。 | 舊版已改動排程或記為 acknowledged。新版原排程、證據、M03 與稽核保持原狀，恢復後同鍵可執行並重播，僅一筆成功稽核。 | 同 C，分別測重送和查回已完成。 | 驗證程序內回滾。跨程序中斷、PG 持久化及真實外送仍未驗，§11.13 的首次未答排程限制保留。 |

B 第一次因 Node 展開整個 DOM 物件耗用大量記憶體，已停止該子程序。改為只比較有無按鈕後重跑舊產品，取得表內兩項完整失敗。A 後續另覆蓋明傳 null、空字串及超長識別的 422。沿用原 `reason_code`、角色與路由，事件、原 fixtures、RBAC、正式 migration 無異動。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
# A
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k activation_retry_is_bound
# B
node --test --test-reporter=spec --test-name-pattern='recovery is offered|missing original activation' apps/admin/tests/subscription-change.test.mjs
# C
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k 'non_execution_reference or audit_commit_fails'
```

### 11.22 UC-04-A-E01、B-E01 原簽署待查與退回重簽

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、版本與退出碼 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| 客戶補簽失敗仍顯示已核驗 | `Subscriptions.progress` 區分 M01 留存的退回簽署與 M02 本次重簽結果。 | 回呼 failed 時仍見前一份 ID、日期與 verified → 會員和營運均見 failed，不帶舊簽署 ID 或時間，原件保留，拒絕承接。原案補簽成功後可承接。 | D 於 `2f790f4eee73515f572a9aac50631b15e39acee5` 退出 1，2 failed。於 `a0af9c52956103360218404c552f038fff92e2e3` 退出 0，2 passed。 | 使用正式 webhook 路徑與合成簽署來源。 |
| 來源已確認未簽仍顯示未知 | `apps/api/src/modules/contracts_entitlements/service.py` 的 `get_customer_signature` 以 `SignatureProviderPort.lookup` 結果區分 failed、expired 與待查。 | 未答、只稱 signed 仍須等核驗。失敗或已逾期可重新簽署。三角色查詢均未建立或修改 session，建立命令會再查原件。 | 同 D。 | 沒有連線外部簽署系統。核定簽署方式仍待公司確認。 |
| 首次、退回畫面在簽署待查時仍提供重簽 | `ProgressPanel.tsx` 的 `matchesSignature`、`LoadedProgress` 讓本人與具查詢權員工核對原案、事件與查詢時點。 | 舊版兩種會員狀態仍可按簽署。新版拒絕他案讀回，待查與仍處理中不提供第二次送出，查明逾期後才恢復。另測建立回覆遺失。 | E 在 `2f790f4e` 退出 1，3 passed、2 failed。F 在 `2adb5b7a040eaff220c9610bebf80c61dc0de3e9` 退出 0，6 passed。 | JSDOM 掛載正式畫面，以合成 HTTP 回覆核對送出內容。原 session 是否結束仍由伺服器判斷。 |

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
# D
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k 'failed_replacement_signature or signature_lookup_reports'
# E
node --test --test-reporter=spec --test-name-pattern='unknown customer signature|unknown signature is looked up|signs the unchanged|chooses other terms' apps/admin/tests/subscription-change.test.mjs
# F
node --test --test-reporter=spec --test-name-pattern='customer signature|unknown signature is looked up|signs the unchanged|chooses other terms' apps/admin/tests/subscription-change.test.mjs
```

### 11.23 本機回歸與共用契約核對

Python 3.12.3、pytest 9.2.0、Node 22.23.5、npm 10.9.9。本輪產品與測試在 `2adb5b7a040eaff220c9610bebf80c61dc0de3e9`，之後兩次提交只補原證據文件。共同基準 `bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`。原 #598 四項退修對照見 §10.1，本次未改動終止核對規則、命令保留或退款讀回。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
# G
python3 -m pytest -q --tb=short qa/test_ux_v4_subscriptions.py qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py
# H
python3 -m pytest -q --tb=short tests/modules/contracts_entitlements
# I
npm run build --prefix apps/admin
node --test --test-concurrency=1 apps/admin/tests/subscription-{change,states}.test.mjs tests/modules/contracts_entitlements/*.test.mjs
# J
python3 scripts/validate_docs.py && python3 scripts/validate_contracts.py && python3 scripts/validate_sql.py
python3 scripts/check_contract_generator_parity.py && python3 -m longhao_platform.main --check
git diff --check bf405c5f..HEAD
# K
D=$(mktemp -d)
git clone -q --shared --no-checkout "$PWD" "$D/clean"
git -C "$D/clean" checkout -q --detach "$(git rev-parse HEAD)"
python3 "$D/clean/scripts/check_public_repository.py"
# L
tree=$(git merge-tree --write-tree 2adb5b7a 45780a12)
mkdir "$D/combined"
git archive "$tree" api events mocks scripts/check_contract_generator_parity.py | tar -x -C "$D/combined"
python3 "$D/combined/scripts/check_contract_generator_parity.py"
```

| 驗收項 | 版本、結果與限制 |
| --- | --- |
| G、H | G 於 `2adb5b7a` 47 passed，TestClient 有 httpx 棄用警告。H 於 `92b1c44fa920b0f367cd2c77dff9521e7475efe4` 54 passed。均退出 0。 |
| I | 建置通過，Vite 提示有大於 500 kB 的 chunk。96 passed、0 failed、0 skipped，均退出 0。本機只跑 JSDOM，Chrome 兩個尺寸交 hosted。 |
| J、K | J 退出 0。237 驗收案例、271 操作、500 schemas、69 事件、493 正例、510 反例。正式 SQL 14 檔 2819 句語法通過，契約產生器一致，14 模組載入。工作樹直接執行公開檔檢查因原有未追蹤的 `apps/admin/node_modules` 絕對路徑連結退出 1。保留該連結，不加入提交。K 於 `2adb5b7a` 乾淨副本退出 0，2439 檔。 |
| L | 與 `dev@45780a121279f1521a0f1c13a322b7e811650ea7` 的隔離合併樹 `8fbfccb95fe6b7ef4d1d773499c9efb83b0a0fb1` 產生器一致，退出 0。未修改任一分支。 |
| 跨卡通知與 G16 | `MATCH@7742b6ff` 的 C-N01 與 `SERVICE@20ad7a9e` 的 D-E03 仍傳一般文件。歸屬 C-E03、F-E01 及機會 F-E04 見 §11.19，`OPPORTUNITY@c1650baa` 的 F-E04 仍把到期瞬間預期為 active。請各原線依 §10.11、§11.18 修正與整合。保留原失敗。 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 兩項均待交審、同版 CI、合併與合併後重跑。最新草稿 head、測試合併、各 job 及畫面原件由 [PR #607](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/607) 對應。§8.7 和 §11.11 的外部限制及制度待定項保留。 |

### 11.24 S04.3 抽屜的鍵盤操作與原筆查詢

接續 [PR #607](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/607) 及 §10.1 的第 3、4 項。前一版 `e966c2cf3e75d9083fcbb2d2eb5b6e950e8e198b` 的 [run 51978786938](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51978786938) 已結束，四個工作成功、兩個失敗。

- [UAT 160710213217](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51978786938/job/160710213217) 檢出該 head，離線 1185 passed。Node 與 Chrome 3567 passed、1 failed、0 skipped。[TAP 17924899417](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51978786938/artifacts/17924899417) 第 227 案於 1440×900 等待抽屜內的 `rights_unavailable` 逾時，原行號 180。第 228 案 1280×800 通過。
- [完整模組 160710213007](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51978786938/job/160710213007) 檢出測試合併 `1014d55be219f795bff3ae23e247aad443401c85`。申辦 90、M02 54、QA 468 passed。模組命令退出 1。§10.11 的 MATCH C-N01、SERVICE D-E03、歸屬 C-E03、F-E01 共四項仍因一般文件被拒。MATCH G16 恢復已成功，原標記造成 XPASS(strict)。[PG16 160710212809](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51978786938/job/160710212809) 於同一測試合併執行，56 檔 1524 passed，未選申辦儲存診斷。

以下以 Node 22.23.5、Python 3.12.3、pytest 9.2.0 在根目錄執行。§10.1 的退修來源、§8 差異表與 §11.18–23 的前輪修復繼續適用。四項測試失敗的重現版 `f5299777a8869a314816ff6fc6d34b52cbd137b0` 與前版只差測試。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、版本與退出碼 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| S04.3 載入較慢，鍵盤未打開抽屜 | `ContractCase` 將契約 ready 狀態交給 `CaseDrawer.available`，按鈕載入中已在頁面上但停用。抽屜關閉時內容仍掛載。 | 舊版 Chrome 第 227 案失敗。A 延後契約 GET，確認停用時點擊無效。啟用後聚焦開啟，權益 503 不宣稱空白，重查兩約恢復，零寫入。`subscription-layout.test.mjs` 限定啟用的原按鈕按 Enter，先核對抽屜可見，保留原提示與所有後續斷言。 | `ecb23fc531eec13f054242bbcd9daa77cb6f79de` A 退出 0，1 passed。§11.23 I 的 96 項亦過。 | JSDOM 只代替原生 modal 與 HTTP 回覆。真正鍵盤行為以 hosted Chrome 的兩個尺寸為準。 |
| 已完成續約或終止但回覆遺失，查原筆仍看不到回執 | M02 `http.py`、`service.py` 的 `get_contract` 與 `domain.IdempotencyReceipt`。與命令結果一起記錄契約版本。續期的回應是申辦，不能用申辦版本代替。 | B、C 原本各 1 failed。新版以原 tenant、actor、操作與鍵讀同一契約的成功回執。相同鍵分別查回續約版本 3 及終止版本 4。未帶參數不附回執，同客他約、別人及查無鍵均不揭露。另驗未登入、失權、跨租戶、會員及不完整參數。讀取只留稽核。 | B、C 在重現版各退出 1，於 `fcef0fb4d708c1ffde28b7d409fb3a07b24b35f1` 各 1 passed、退出 0。 | `get_contract` 的兩個可選 header 成對使用，限契約營運本人。無新增角色或操作。現行 M02 為記憶體 repository。正式 `core.idempotency_record.redacted_response` 的版本對應待持久化整合。 |
| 抽屜重讀新版後仍無法判斷原操作 | `onboarding.tsx` 的 `ContractCase`、`contracts_entitlements/{types,api,contractCommand}.ts`。以 Web Crypto 計算 M02 對契約與實際送出本文的摘要。只在「查詢原筆」提供原操作與鍵。 | D 舊版兩案都未送辨識資訊。新版驗證原人、操作、鍵、契約下一版、請求摘要及本次讀回 ETag，全部符合才解除。查無回執或任一不符繼續阻擋。查回後焦點回到結果，原終止與退款分開追蹤。 | D 舊版退出 1，於 `ffb7396cb0f6acb121e473720f3c0681ea3584bb` 連同四項防重測試共 6 passed。於 `721ef69b1938cef8054ed1692aa15841e862a630` 加驗焦點，D 2 passed。兩次退出 0。 | 沿用單分頁保留，不保存請求原文。原操作沒有摘要、未取得成功回執或無法驗證時仍須由契約營運查原件。不自動重送。 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 本卡仍沿用 §8、§10.1 及後續回歸。 | 尚未交審，無本次合併結果。 | [PR #607](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/607) 依實際 head 記錄後續 hosted 工作及原件。 | 待跨卡四檔、同版獨審、CI、合併後驗收及 Windows 實機。外部網站、原件與金流皆為合成來源。 |

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
# A
node --check apps/admin/tests/subscription-layout.test.mjs
node --test --test-name-pattern='S04.3 unavailable rights' apps/admin/tests/subscription-change.test.mjs
# B
python3 -m pytest -q --tb=short tests/modules/contracts_entitlements -k change_receipt
# C
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py -k contract_change_receipt
# D
node --test --test-name-pattern='looks up only the original' apps/admin/tests/subscription-change.test.mjs
```

### 11.25 接到 TestClient 的原操作查回

於 `721ef69b` 將 S04.3 的真實畫面、FetchM02Api、FastAPI 及 M02 repository 接在同一條測試路徑。使用標準輸入輸出，沒有啟動伺服器。僅在命令成功後丟棄回覆。第一次探查把原鍵和測試驅動器的隨機預設鍵同時送出，未進入第二筆操作，退出 1。改由驅動器的 `key` 參數傳入畫面唯一原鍵後，1 passed、退出 0。續約 201、終止 200，兩筆皆以 GET 200 讀回原回執。只建立一筆續期、一筆終止事件和一筆退款評估工作。

<details>
<summary>重跑畫面至 API 的探查，使用 721ef69b 的測試夾具與合成身分</summary>

```bash
(cd apps/admin/tests
export PYTHONPATH=../../..:../../../apps/api/src
{ sed -n '1,93p' subscription-change.test.mjs | sed 's/i < 150/i < 1200/'
cat <<'JS'
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
test("S04.3 committed changes with lost HTTP replies",async t=>{
 const proc=spawn("python3",["-Bu","-c",`
import contextlib, json, pytest, sys
import tests.modules.ux5_subscription.test_ux5_subflow_behavior as s
from modules.contracts_entitlements.domain import wire_time
from tests.modules.contracts_entitlements.termination import termination_request
with pytest.MonkeyPatch.context() as m, contextlib.contextmanager(s.harness.__wrapped__)(m) as h:
    customer,app,cid,_ = s._monthly_renewal(h)
    stamp=wire_time(h.now)
    notice=termination_request(h,customer,cid,requested_at=stamp,effective_at=stamp,reason_code="customer_request",refund_evaluation_required=True)
    actor="contract-operator"
    print(json.dumps([customer,app,cid,stamp,notice["customer_request_evidence_id"],str(s.PERSONAS_BY_KEY[actor].id)]))
    for line in sys.stdin:
        method,path,headers,body=json.loads(line)
        result=h.call(actor,method,path,body,key=headers.pop("idempotency-key", None),headers=headers)
        print(method,path.rsplit("/",1)[-1] if method=="POST" else "read",result.status,"receipt" if "change_receipt" in result.body else "",file=sys.stderr)
        print(json.dumps([result.body,result.etag,result.status]))
    state=h.m02_state()
    assert len(state.amendments)==1
    assert sum(e.event_type=="contract.terminated" for e in state.outbox.values())==1
    assert sum(j.kind=="refund_review" for j in state.jobs.values())==1
`],{stdio:["pipe","pipe","inherit"]})
 const exit=new Promise(ok=>proc.on("close",ok))
 const lines=createInterface({input:proc.stdout})[Symbol.asyncIterator]()
 const read=async()=>JSON.parse((await lines.next()).value)
 try {
  const [customer,app,cid,time,evidence,actor_id]=await read()
  const root="/contracts/"+cid, routes={}, writes=[]
  for(const path of [root,"/customers/"+customer+"/entitlements","/subscriptions/applications/"+app,root+"/amendments",root+"/termination"]){
    const method=path.startsWith(root+"/")?"POST":"GET"
    routes[method+" /api/v1"+path]=async(n,headers)=>{
      proc.stdin.write(JSON.stringify([method,path,Object.fromEntries(headers),method==="POST"?ui.posts.at(-1).body:null])+"\n")
      const [row,etag,status]=await read()
      if(method==="POST"){writes.push(status);throw TypeError("reply lost")}
      return Response.json(row,{headers:{ETag:etag}})
    }
  }
  const ui=mount(t,"ContractScreen",root,"/contracts/:id",routes,{...staff,actor_id})
  await until(()=>!ui.button("契約變更、續期與終止").disabled,"contract")
  ui.button("契約變更、續期與終止").click()
  ui.button("接續目前期間").click()
  async function send(label){
    await until(()=>!ui.button(label).disabled,label)
    ui.button(label).click()
    await ui.waitFor("結果尚未確認")
    ui.button("查詢原筆").click()
    await ui.waitFor("已核對原操作回執")
  }
  await send("確認變更")
  await ui.waitFor("續約尚未開始")
  ui.pick("單約終止")
  await ui.waitFor("貼上原通知時間")
  ui.pick("貼上原通知時間")
  await ui.waitFor("保留原通知的時區")
  for(const [label,value] of [["客戶請求收到時間",time],["契約核定終止生效時間",time],["原因代碼","customer_request"],["終止通知證據 ID",evidence]])ui.type(label,value)
  await send("登記終止生效")
  await ui.waitFor("退款待查")
  assert.deepEqual(writes,[201,200])
  assert.equal(ui.posts.length,2)
 } catch (e) { console.error(e.message);throw e } finally {proc.stdin.end();assert.equal(await exit,0)}
})
JS
} | node --input-type=module)
```

</details>

### 11.26 同步 dev 與契約型別

於 `721ef69b1938cef8054ed1692aa15841e862a630` 執行 §11.23 的 G–K，全部退出 0。申辦與目錄 QA 48 passed，M02 55 passed，管理端建置通過，JSDOM 98 passed、0 skipped。TestClient 提示 httpx 棄用，Vite 提示 chunk 大於 500 kB。公開檔檢查在乾淨副本通過 2439 檔。原工作樹的未追蹤相依連結未加入提交。

本分支單獨通過產生器核對。但 §11.23 L 換成 `git merge-tree --write-tree 721ef69b cee8d164` 得到樹 `bc167027a68b3a48505bb82bfdcb753ad6ef5bdb`，Git 沒有標衝突，產生器核對卻退出 1。API 的 YAML 別名已重排，`contract_version` 指向摘要字串，`request_sha256` 指向分析查詢參數。前輪 CI 已結束，未鎖候選。在原分支合併 `origin/dev@cee8d164daae97ce22281425637b6d55ffc498a4` 並執行 `python3 api/build_contracts.py`，相對自動合併僅重建兩個別名。提交 `4843bb2b848dd17ac639f3b8183a21c9f0f8a65c` 恢復正整數版本與 64 位小寫十六進位摘要，保留上游其他操作與結構。

- §11.23 H、I 與 §11.24 A 的語法檢查及 C 在同步後皆退出 0。M02 55 passed，建置通過，DOM 98 passed、0 skipped，C 1 passed、20 deselected，包含用同步後的 OpenAPI 驗證實際回應。未把同步前的 48 項當成同步後重跑。
- `python3 scripts/check_contract_generator_parity.py`、`python3 scripts/validate_docs.py` 退出 0，追蹤 281 個 API 操作、241 個驗收案例。兩項可選查詢 header 和可選回執連同 §11.21 的開通事件識別在本 PR 提請 API steward 核對。沒有新增事件、RBAC、fixtures 或正式 migration。
- §10.11 四檔不在本卡寫入範圍，同步時未從 dev 收到修復。MATCH #613 仍可單取 `9b87d1d0` 的申辦測試檔，與本版同一 blob `55737aaea88b83d33263c21ade99c58cddc748d7`。保留 §11.14、§11.18–19 的相容處理。完整託管執行與同版證據見 [PR #607](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/607)。
- 同版執行 §11.23 J 的契約、SQL、載入指令及 `git diff --check origin/dev...HEAD` 均退出 0。529 schemas、74 事件、513 正例、533 反例，正式 SQL 14 檔 2819 句語法通過，合成環境 14 模組均可載入。

### 11.27 Codex2 接手 #607，核對六案與四檔

[Run 51987392382](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51987392382) 的 head 為 `af189c7ab336177598935e248ca4d4b89a83d3ad`。六個工作中五個成功。[完整模組 160737508135](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51987392382/job/160737508135) 在測試合併 `fd4ee073a51f590de1337b626b3e3d0e00fe5d3f`（base `cee8d164daae97ce22281425637b6d55ffc498a4`）執行 `python scripts/run_module_tests.py qa` 退出 1。M02 55、申辦 90、QA 469 passed，均無跳過。下表前五案是全部 FAILED。第六案只在另跑診斷時出現。

[UAT 160737507750](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51987392382/job/160737507750) 離線 1185 passed，Node／Chrome 3612 passed、0 skipped，含第 256、257 案、S04.3 鍵盤及原筆查回。[PG16 160737508160](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51987392382/job/160737508160) 56 檔 1524 passed，未含申辦持久化診斷。這些結果只對應舊 run。

原工作樹已不在 git worktree 清單，無該路徑的活動程序。原本地與遠端 Codex 分支、#607 的 head 一致。指定的 `codex2/ux5-subscription` 由 `origin/dev@e72cfeef5146d271e76280a784ae54355ba84c32` 建立，普通合併上述 #607 head 得 `511b3f260355b1ea2767db5b31e6bdcef5849644`，再執行 `git merge origin/dev` 已同步。#607 的來源分支仍為 `codex/ux5-subscription`，新分支未鎖候選。

| §10.11 檔案（相對 tests/）及案例 | 511b3f26 實測 | 責任卡與唯讀核對 |
| --- | --- | --- |
| modules/matching/test_ux5_matching_subflow_behavior.py · `test_c_n01_a_terminated_contract_cannot_be_continued` | 422，尚未驗到拒絕續用 | UX5-MATCH #613，7742b6ff 仍用一般文件，應依 §10.11 綁定原件。 |
| 同檔 · `test_c_n01_gap_a_service_resumes_once_the_customer_is_suitable_again` | G16 恢復成功，XPASS(strict) | UX5-MATCH #613，7742b6ff 已移除 G16 標記並保留 active 斷言。 |
| modules/ownership_pool/test_ux5_attribution_subflow_behavior.py · `test_c_e03_refund_and_termination_only_add_an_adjustment` | 422，未到歸因調整 | UX5-OPPORTUNITY #619，c1650baa 的 Desk.terminate 已用 termination_request，尚未進 dev。 |
| 同檔 · `test_f_e01_an_active_annual_contract_blocks_reclaim_until_every_service_ended` | 422，未到年度服務結束檢查 | UX5-OPPORTUNITY #619，同一入口，兩案整合探查見 §11.19。 |
| modules/service_cases/test_ux5_service_subflow_behavior.py · `test_d_e03_termination_takes_effect_while_the_refund_is_still_unknown` | 422，未到原款查詢 | UX5-SERVICE #575，dd8e855a 仍用一般合成聲明，須保留終止與退款分線斷言。 |
| diagnostics/test_ux5_opportunity_subflow_exceptions.py · `test_gap_f_e04_refusing_renewal_can_only_be_filed_as_immediate_termination` | 422，未到截止日 | UX5-OPPORTUNITY #619，c1650baa 已換通知並改名為 `test_gap_f_e04_no_auto_renewal_control_and_cutoff_requires_tick`，但第 610 行仍期待到點 active。須保留到期前一微秒有效、到點即 revoked、排程後 terminated 及自動續訂缺口。 |

重現使用 Python 3.12.3、pytest 9.2.0。§10.6 原命令把 `test_gap_f_e04_refusing` 改成 `test_gap_f_e04_` 兼容改名，並使用 `--tb=short`，退出 1，18 passed、5 failed、216 deselected。本卡分析 14、交付 3、會員 1 均通過。G16 另以 `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/matching/test_ux5_matching_subflow_behavior.py::test_c_n01_gap_a_service_resumes_once_the_customer_is_suitable_again` 退出 1，1 failed。五個 422 均為 `termination_notice_mismatch`。保留 M02 service.py 的 `terminate_contract` 對租戶、本人及指定契約通知摘要的核對，及 `list_customer_entitlements` 經 domain.py 的 `Entitlement.for_read`、`Contract.termination_due` 於截止瞬間撤權。

#613 先合併，本卡在後。已釋放 `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py` 供 MATCH 取用 `9b87d1d0820ab9d6fd2b45591fdc9fd38fb15ea9` 的三項標記移除，與 M02 逐服務修正一併交付。接手未再修改該檔，blob 仍為 `55737aaea88b83d33263c21ade99c58cddc748d7`。G16 是另一個標記。

### 11.28 同步後本卡回歸與未驗項

測試啟動於 §11.27 的 `511b3f260355b1ea2767db5b31e6bdcef5849644`。後續 `e79ca05f` 與本節只補此驗收文件，產品及測試未變。Python 3.12.3、pytest 9.2.0、Node 22.23.5，環境與命令見 §11.23 G–J。

| 檢查 | 結果與邊界 |
| --- | --- |
| G、H、另跑 `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ux5_subscription` | 各退出 0，QA 48、M02 55、申辦 90 passed，無跳過。TestClient 有 httpx 棄用警告。合成供應商，不證明外部串接。跨卡六案另見 §11.27。 |
| I | 建置退出 0，有 chunk 超過 500 kB 的警告。S04.1–S04.3 JSDOM 共 98 passed、0 failed、0 skipped，退出 0。未啟動 VM 預覽、瀏覽器或資料庫服務。 |
| J | 各退出 0。文件 241 個驗收案例，281 操作、529 schemas、74 事件、513 正例、533 反例，產生器一致，合成環境載入成功。正式 SQL 14 檔 2819 句語法通過。接手未新增 migration 或修改契約。 |
| operational_acceptance_sha | 待 #613、#619、#575 整合後同步，核對分支與 PR head，再交 Antigravity2 獨審，取得同版 CI 及合併驗收。 |
| ux_v5_acceptance_report | 待同版 hosted Chrome 1440×900、1280×800、PG16 與合併版驗證。申辦持久化診斷仍需單驗。§8 差異表、外部回執、授權及制度核定限制沿用。 |

### 11.29 Codex2 同步 #613、#575、#619、#654 後的差異與重驗

接續 §10.1 Antigravity2 退修及 §11.27，沿用 §8.1–3 的 UX4 逐步對照。原分支、遠端皆為 `f26c8a12fbdc89ecb78e62deb4fa9794ec079f37`，無已追蹤修改，保留既有 node_modules 連結。普通合併 `origin/dev@9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6` 為 `6cdb3789543073ca21bdbb23f9553a96f39a1aed`。#607 仍為 codex/ux5-subscription，沒有引用該分支的 CI。以下均為檢查點。

| 項目 | 本輪判斷與實作依據 | 驗證或缺件 |
| --- | --- | --- |
| UC-04-A、B，S04.1–2 | 已符合的流程沿用。合併時保留 #613 的 `standing_assessments_by_service` 與雙服務測試準備函式。合成投影與 dev 相同。簽名後重評仍依新版簽名截斷。停售由 M03 交接、`Subscriptions._sale_inputs`、`guard_terms` 核對，續訂授權亦查現行銷售資格。 | 建單、送簽、承接及退回後換單見 catalog sales。雙服務與截止例外見下表。未另加 xfail。 |
| UC-04-C、A/B 改版 | 需修改，合成接線已補。`subscriptions/http.install` 讀取 `LONGHAO_SYNTHETIC_SUBSCRIPTIONS_PATH`，指定可寫入的獨立 SQLite 檔案。每租戶一份版本化狀態。建立、改版、輪詢與人工恢復經交易重讀，送往假供應商前先提交原鍵與未知狀態，保留歷次條件、交接、未執行原件、每期回執及重試鍵。 | `tests/modules/subscriptions/test_restart.py` 以原 HTTP 建單，重建 Subscriptions，保留原 M01/M02 與假供應商。兩案通過。首版測試缺審計 purpose，改用正式 ActorContext。未驗整機重啟、跨庫原子性或正式 PG。 |
| UC-04-D 本人與指定原件 | 合併版已符合。`terminate_contract` 於 CAS 後，缺件回 evidence_not_found，另以 `confirms` 核對本人、用途、契約、兩時點、原因與退款要求。失敗僅留拒絕稽核。 | §10.3 呼叫端盤點重跑，另含 CRM、客服、商機、歸屬、媒合的 dev 原件。§10.6 與 G16 重驗見下表。 |
| S04.3 退款、遺失回覆、權益來源失敗 | 合併版已符合。沿用 §10.1 的退款重查、原命令與原鍵鎖、讀取失敗及重試。新增授權與拒絕共用原操作回執。 | DOM 110 過。Chrome 測試增加可拒絕與無權代登兩種 paid 狀態，兩種尺寸均只查語法，缺 hosted 截圖。 |
| F-E04 | 需修改。M02 `record_renewal_instruction` 限 contract_operator，以 If-Match、原件、服務期及原鍵登錄付款前授權或明示拒絕。明示拒絕保留已付期間。獨立終止到時由 `Entitlement.for_read` 即時拒絕，背景再落帳。人工停權無法延長期限。 | M02 78 過，含期末前 1 微秒、到時、舊分頁及 worker 重跑。M10/M14 消費與舊診斷仍需各卡接回。 |
| API 與資料 | 新增 POST /contracts/{contract_id}/renewal-instructions、服務意願欄位、查回操作選項、RBAC、contract.renewal_instruction_recorded v1、範例及 UAT-M02-015（NOT_RUN）。 | 產生器與契約通過。既有客戶端可省略新增的選用欄位。訂閱事件的接收端仍有差異。pglast 語法檢查兩份提案 108、38 句。未變更正式 migration。 |

#### 修前與同步後的同名測試輸出

在 `git archive b6b839a2aa433c7417d7b16bfd3d1028f7ea70f5` 的乾淨副本（連結本機管理端依賴）及同步版 `6cdb3789543073ca21bdbb23f9553a96f39a1aed` 分別跑 §10.2 A、F。前者為當時僅加反例的版本。接手時已有修正，沒有還原工作樹。以下節錄實測標準輸出。

```text
E   AssertionError: assert (200, None) == (422, 'termin...ice_mismatch')
FAILED tests/modules/ux5_subscription/test_ux5_subflow_behavior.py::test_uc04_d_termination_notice_rejects_unrelated_evidence_without_side_effects[privacy]
FAILED tests/modules/ux5_subscription/test_ux5_subflow_behavior.py::test_uc04_d_termination_notice_rejects_unrelated_evidence_without_side_effects[owner]
FAILED tests/modules/ux5_subscription/test_ux5_subflow_behavior.py::test_uc04_d_termination_notice_rejects_unrelated_evidence_without_side_effects[unowned]
FAILED tests/modules/ux5_subscription/test_ux5_subflow_behavior.py::test_uc04_d_termination_notice_rejects_unrelated_evidence_without_side_effects[contract]
FAILED tests/modules/ux5_subscription/test_ux5_subflow_behavior.py::test_uc04_d_termination_notice_rejects_unrelated_evidence_without_side_effects[requested_at]
FAILED tests/modules/ux5_subscription/test_ux5_subflow_behavior.py::test_uc04_d_termination_notice_rejects_unrelated_evidence_without_side_effects[effective_at]
FAILED tests/modules/ux5_subscription/test_ux5_subflow_behavior.py::test_uc04_d_termination_notice_rejects_unrelated_evidence_without_side_effects[reason_code]
FAILED tests/modules/ux5_subscription/test_ux5_subflow_behavior.py::test_uc04_d_termination_notice_rejects_unrelated_evidence_without_side_effects[refund_evaluation_required]
8 failed, 75 deselected, 1 warning in 125.11s (0:02:05)
not ok 1 - S04.3 termination refreshes the refund separately and can recheck the original payment
not ok 2 - S04.3 lost amendments response keeps the original operation locked
not ok 3 - S04.3 lost termination response keeps the original operation locked
not ok 4 - S04.3 unavailable rights are not empty and both contracts recover on retry
# fail 4
10 passed, 81 deselected, 1 warning in 106.56s (0:01:46)
ok 4 - S04.3 termination refreshes the refund separately and can recheck the original payment
ok 5 - S04.3 lost amendments response keeps the original operation locked
ok 6 - S04.3 lost termination response keeps the original operation locked
ok 9 - S04.3 unavailable rights are not empty and both contracts recover on retry
# pass 32
# fail 0
```

舊版 A、F 各退出 1，合併版各退出 0。A 多兩項精度案例。重跑 §10.6 時把 `test_c_n01_gap` 加進 -k，六個舊失敗中的 F-E04 已更名，另跑 `tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py tests/modules/matching/test_ux5_matching_subflow_behavior.py -k 'test_gap_f_e04 or test_c_n01'`。合併版前組 23 過、222 未選，後組 13 過、1 敗、46 未選。唯一失敗為舊診斷第 639 行 `assert ['revoked'] == ['active']`。原診斷還要求不存在自動續訂功能，已將兩項斷言的替換一併交接。未修改其他寫入者持有的測試。

#### 本輪命令、版本與邊界

Python 3.12、pytest 9.2、Node 22。本機合成回歸使用下列命令，部分全組採 PyYAML C 版 SafeLoader 縮短解析時間，未替換產品函式。各列均列實際啟動版本，不將不同版次相加冒充同版驗收。

```bash
export PYTHONPATH=.:apps/api/src
subscription_tests() {
  python3 -c 'import sys,yaml,pytest;yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=line --disable-warnings "$@"
}
subscription_tests tests/modules/contracts_entitlements
subscription_tests tests/modules/subscriptions
subscription_tests tests/modules/ux5_subscription
subscription_tests qa/test_ux_v4_subscriptions.py qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py tests/modules/catalog/test_ux5_catalog_sales.py
npm run build --prefix apps/admin
node --test --test-concurrency=1 apps/admin/tests/subscription-{change,states}.test.mjs tests/modules/contracts_entitlements/*.test.mjs
node --check apps/admin/tests/subscription-layout.test.mjs
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
python3 -m longhao_platform.main --check
python3 -c 'from pglast import parse_sql;from pathlib import Path;print([(p.name,len(parse_sql(p.read_text()))) for p in Path("database/proposals/ux-v5/subscriptions").glob("*.sql")])'
git diff --check origin/dev...HEAD
```

| 實跑版 | 結果 |
| --- | --- |
| `d3c0dbdf1d26fc3366fe5e6bf3f9425e124a0e6e` | M02 78 過，QA 與停售 62 過。建置含 tsc -b，退出 0，有大於 500 kB 的警告。DOM 110 過、0 略過。產生器 parity、契約、14 模組載入退出 0。322 操作、635 schemas、77 事件、587 正例、602 反例。validate_docs 起初退出 1，缺 record_renewal_instruction UAT。 |
| `c9b56de2042107c583906a59abe34d940c21b36d` | 加入 UAT-M02-015，validate_docs 退出 0，254 案、182 追溯列。跨卡文件與 trace 列見 trace.patch。後續另跑 counts 與 registry 22 過。 |
| `ecbf7ca8c01126ce429ce8b5947859619db5b28e` | §10.6 加 G16 再跑，23 過，222 未選，退出 0。沒有 XPASS。資料來源為正式 TestClient 與合成供應商。 |
| `7afdef5579fa0a537c9b455833540c6333e2ec61` | S04.3 兩種視窗的新增案例 node --check 退出 0。未啟動瀏覽器。 |
| `1cf5da64bb410522e83933c8bf50c279e5e73b7a` | 重啟 2 過。未套交接補丁另跑下列 CRM consumer，3 過、1 敗，原測試預期 22 種事件，registry 已為 23。財務 worker HTTP 的 -k 'consumer or event' 3 過。原商機診斷 -k test_gap_f_e04 仍 1 敗，現於第 618 行舊欄位斷言失敗。 |
| `f6975f4508533c7852e0f74b24d86474466cb9e0` → `bbb108102a90fadd940fbdf7e79d95ddc3be4f8c` | M02 的 -k missing_or_stopped 原先 2 敗、1 過。售賣來源未接仍可授權、逾時拋出 TimeoutError。現由 _renewal_offer_available 和 _renewal_review_ready 統一讀寫檢查，缺件不授權，已核實的拒絕不依賴在售。全組 81 過，退出 0。 |

#### 交接補丁及共享檔順序

四份補丁放在 `tests/modules/contracts_entitlements/handoff/`，基準 `ecbf7ca8c01126ce429ce8b5947859619db5b28e`。對照第 18、19、21、23 輪的逐檔差異，保留 #619 最終版的已啟用歷史與終止時點。沒有將舊整合包、收入認列預期或跨卡實作套入本分支。各責任卡接回前須對照自己的新版本。

- attribution.patch 交 CRM 與歸屬卡，含 S05、事件收件、F-E04 新舊診斷與付款查證。finance.patch 交財務，僅收通知及驗證事件順序，不發動扣款。
- clock.patch 交 LEDGER 持有的申辦測試，固定重試排程的前一微秒、到時與第二次輪詢。trace.patch 交文件與 QA steward。各補丁的完整目的路徑可用 `git apply --stat` 列出。
- `git merge-tree --write-tree HEAD origin/codex2/ux5-ledger` 及對 `origin/antigravity/ux5-research` 的同項比對，在 e28a71a21b7c2ac234467c693f70cbad5f051019、0606ab5957c3b5bd863f676fbd3ca65fa142ca88 均發現 api/openapi.yaml、api/schema-index.json、qa/test-catalog.json 衝突。已用 progress 請 Supervisor 協調合併順序，之後按合併後的產生器重建、保留三卡 UAT 與執行 parity。未修改他卡工作樹。

以下僅在匯出的隔離副本驗證，不能替代本分支整合結果。以 `git archive` 匯出對應 SHA，切入副本根目錄後執行。

```bash
git apply --check tests/modules/contracts_entitlements/handoff/*.patch
git apply tests/modules/contracts_entitlements/handoff/*.patch
subscription_tests tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py qa/test_ux_v5_opportunity.py -k 'f_e04 or h2_decline or j1_decline'
subscription_tests tests/modules/crm/test_crm_contract_worker_http.py -k consumer
subscription_tests tests/modules/crm/test_ux5_renewal_{instruction,inbox,refresh}.py tests/modules/crm/test_ux5_paid_renewal.py
subscription_tests tests/modules/finance_control/test_m14_contract_worker_http.py -k renewal_instruction
```

在 ecbf7ca8 的隔離副本，CRM 先發現 38 案 fixture 缺 payment_condition_ref，補後剩 1 案申訴優先順序錯誤。修正交接補丁至 `81dab1560ca5ed8ee83f4188000ff9963d7afd2f` 後，四個 CRM 檔 62 過，consumer 4 過，F-E04、H2、J1 共 4 過。財務通知 23 過。上述通過均退出 0。原卡仍須整合並重跑。

#### 交審前仍待接回

- `d3c0dbdf1d26fc3366fe5e6bf3f9425e124a0e6e` 啟動申辦全組，91 passed，1 warning，758.88 秒，退出 0，無 skip、xfail 或 XPASS。涵蓋 UC-04-A 至 D、原款追蹤、改版重簽、開通未知與查回、立即及未來終止。執行期間另有儲存接線與續訂來源修正，這 91 項不能算最終候選的同版驗收。
- `bbb108102a90fadd940fbdf7e79d95ddc3be4f8c` 另匯出隔離副本，按上節套用四份已提交補丁，再驗 F-E04、H2、J1 共 4 過、122 未選，CRM 事件消費 4 過、17 未選。這些改動未進入責任卡前，原分支兩項跨卡失敗仍列缺件。完整模組 CI 未跑。
- VM 限制下未啟動產品、預覽、Chrome 或 PG 服務。Windows、PG16、同版 hosted Chrome 1440×900 與 1280×800、正式外部供應商均未驗。服務容量來源、期限、查詢間隔、對客文案仍為 TBD。
- 等 Supervisor 排定共享產物的接合順序及其他卡接回後，普通合併並重驗，再以 codex2/ux5-subscription 的遠端與 PR 完整同版 SHA 交 Antigravity2 一輪列全缺口。尚未指定 review candidate。operational_acceptance_sha 和 ux_v5_acceptance_report 均待實際合併版重跑及獨審，未登錄。

### 11.30 UC-04-B 補正回覆遺失與跨卡整合重驗

基準 dev `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6`。測試修正前 `617f39f3a1ae584fbef4ebdaed00d2c9789b2651`，修正後 `a6af6cd5eb908cf2cb72f011736dfb48b0b2d310`。沿用 §11.29 Python 環境及 subscription_tests。未改產品、HTTP 契約、DB 或畫面。

- `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py` 的 ReturnCase.accept 會經 HTTP 推進 worker。`workers/tasks/contracts_entitlements/tasks.py` 的 lease_jobs 在 next_attempt_at 到時即可取件。未固定時鐘時，測試若在裝上第二次送件計數前跨過兩秒，未登錄分支只觀測到一次送件。下列 probe 只延遲承接操作，沿用正式 worker、M01 handler 和原合成斷線。舊版退出 1，False 敗、True 過。新版退出 0，2 過，兩次均 89 未選及一個 TestClient 棄用警告。
- 已接回並移除 handoff/clock.patch。LEDGER 本機 908b7abb 同檔修改位於 import 和 UC-04-D，本次只改 UC-04-B。固定 M02 及申辦讀取時間，核對重試前一微秒仍待查、到點先查原件、已登錄不重送、未登錄只補送一次，再輪詢仍只有各一份原件與工作。
- `subscription_tests tests/modules/contracts_entitlements tests/modules/subscriptions` 退出 0，83 過，一個警告。`subscription_tests tests/modules/crm/test_crm_contract_worker_http.py tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k 'consumer or test_gap_f_e04'` 退出 1，3 過、2 敗、36 未選。第 256 行仍預期 22 種事件而 registry 為 23，第 618 行仍斷言不含 auto_renew。兩檔均在範圍外。剩餘 attribution、finance、trace 三份補丁 `git apply --check tests/modules/contracts_entitlements/handoff/*.patch` 退出 0，尚未整合。未將副本結果計入本分支。

```bash
PYTHONPATH=.:apps/api/src python3 - <<'PY'
import time, pytest, yaml
yaml.SafeLoader=yaml.CSafeLoader
class Delay:
    def pytest_collection_modifyitems(self, items):
        case=items[0].module.ReturnCase
        accept=case.accept
        def delayed(*a,**kw):
            time.sleep(2.5)
            return accept(*a,**kw)
        case.accept=delayed
raise SystemExit(pytest.main(['-q','--tb=short','tests/modules/ux5_subscription/test_ux5_subflow_behavior.py','-k','n01_an_unknown_result'],plugins=[Delay()]))
PY
```

#### 共享檔接合預演

以 a6af6cd5 分別對下列 ref 跑 `git merge-tree --write-tree HEAD "$ref"`，兩次退出 1。取首行 tree 以 `git archive "$tree" | tar -x -C "$dir"` 匯出不同空目錄。僅在各副本跑 `python3 api/build_contracts.py`、`python3 scripts/check_contract_generator_parity.py`、`python3 scripts/validate_contracts.py`。qa/test-catalog.json 唯一衝突是 module_case_count，保留兩邊所有 tests，核對 id 集合等於兩個原版聯集且無重複，以總數減 14 個 E2E 更新計數，跑 `PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_catalog_counts.py --tb=line`。兩副本以上四命令各退出 0。

| 比對分支與 SHA | 衝突 | 契約驗證 | 目錄 |
| --- | --- | --- | --- |
| 本機 LEDGER 908b7abb1b9e5f0036371c9291839bb0133dad75 | api/schema-index.json、qa/test-catalog.json | 359 操作、703 schemas、83 事件、656 正例、669 反例 | 246 + 14，13 過 |
| RESEARCH 0606ab5957c3b5bd863f676fbd3ca65fa142ca88 | 同上及 api/openapi.yaml | 336 操作、655 schemas、77 事件、610 正例、618 反例 | 244 + 14，13 過 |

LEDGER 遠端 e28a71a2 仍有 §11.29 三檔衝突。908b7abb 與 0606ab59 彼此另有 api/build_contracts.py 和 config/rbac-matrix.csv 衝突，兩兩副本不能證明三方整合。請 Supervisor 協調兩卡先整合 generator 和 RBAC，再由本卡併入 dev 重建。未動其他工作樹。尚無新 PR 或候選。operational_acceptance_sha、ux_v5_acceptance_report 仍待同版合併後驗收。PG16、Windows、瀏覽器、完整 CI 與供應商未驗，政策待定同 §11.29。

### 11.31 LEDGER #665 與 M02 續訂通知接合

共同基準 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6，origin/dev 585325920c8e4d5ee404c2b9a28dc3a7c94e13b5。訂閱 61cc1b2e964b287f6bff00172f877a8a8bd915f5 → 125fc06056f48c2b955a3fd1cca4e9fca004848a，LEDGER 47f269f87b19efbbdc9067bf7fb76c2dd2c86e2d。只改 tests/modules/contracts_entitlements/handoff/ 交接檔，未動正式模組、畫面、migration 或其他工作樹。以下為 §11.29 環境。

| 情境 | 依據與修改 | 結果與限制 |
| --- | --- | --- |
| 兩版 M14 的 import、授權交易入口不同 | finance.patch 保留各版原有 repository、辨識政策及 atomic 呼叫 | 舊補丁在 #665 合成 tree 的 service.py:1 退出 1，新版原分支及副本 git apply --check 均 0 |
| 新收件匣寫入 | InboxReceipt 新增 aggregate_version，#665 的 _Unit._flush_messages 透過 _columns 與 _source_event 重複送入。僅 #665 合成版再套 ledger-inbox.diff，核對來源版本、保留來源欄位並拒絕更新變更版本 | 下方探針補充前退出 1，TypeError multiple values for keyword argument 'aggregate_version'。補後退出 0，1 insert、2 conflicts。替代 DB.execute，未連 PG。M14 仍須補 StoreState.renewal_notices 持久化與重啟讀回，_load_messages 只讀 outbox、inbox，未載入通知。不得直接部署補丁 |
| CRM 與 F-E04 | 原分支 125fc060 用 §11.30 跨卡命令退出 1，3 過 2 敗，仍是 22/23 與 auto_renew。兩檔超出範圍 | 副本套三份 patch 後 consumer 4 過，原篩選漏掉已更名 F-E04，另以 f_e04 兩案皆過。M14 36 過，目錄 13 過，UC-04-D 並行增購續約與指定終止 1 過，各退出 0。初次把 M14 與 qa 一起跑，conftest 的 NOW 匯入衝突退出 2，改分開跑。再套 ledger-inbox.diff 後 M14 36 過，退出 0 |
| operational_acceptance_sha、ux_v5_acceptance_report | #665、#656 仍開啟，後者顯示 DIRTY。待 Supervisor 協調責任卡接回及共用檔合併順序 | 未鎖候選，未驗同版 CI、PG16、Windows、1440×900 Chrome、外部供應商或合併版驗收。政策待定同 §11.29 |

重跑用 §11.29 的 subscription_tests。原副本從 61cc1b2e 匯出後換入 125fc060 的補丁，以下可直接由後者重建。merge-tree 預期退出 1，兩處衝突依 §11.30 重建。

```bash
tree=$(git merge-tree --write-tree 125fc060 47f269f8 | head -1)
dir=$(mktemp -d)
git archive "$tree" | tar -x -C "$dir"
cd "$dir"
git apply --check tests/modules/contracts_entitlements/handoff/*.patch
git apply tests/modules/contracts_entitlements/handoff/*.patch
sed -i '/^<<<<<<< /,/^>>>>>>> /c\  "module_case_count": 246,' qa/test-catalog.json
python3 api/build_contracts.py
subscription_tests tests/modules/finance_control/test_m14_contract_worker_http.py
subscription_tests qa/test_catalog_counts.py
subscription_tests tests/modules/crm/test_crm_contract_worker_http.py tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k 'consumer or test_gap_f_e04'
subscription_tests tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k f_e04
subscription_tests tests/modules/ux5_subscription -k test_uc04_d_n01_parallel_addon
# 此處先跑下方探針，再套用並重跑探針
git apply tests/modules/contracts_entitlements/handoff/ledger-inbox.diff
subscription_tests tests/modules/finance_control/test_m14_contract_worker_http.py
```

```bash
PYTHONPATH=.:apps/api/src python3 - <<'PY'
from modules.finance_control.postgres_repository import _Unit, StoreState, InboxReceipt
from pathlib import Path
import json
e=json.loads(Path('events/examples/contract.renewal_instruction_recorded.v1.json').read_text())
class Source:
    def execute(self,query,args):
        if not isinstance(query,str):
            assert query.as_string().count('"aggregate_version"')==1
            self.writes+=1
            return
        assert 'FROM core.outbox' in query
        return [e]
state=StoreState()
state.inbox[e['tenant_id'],'M14','M02',e['event_id']]=InboxReceipt(
    e['tenant_id'],'M14','M02',e['event_id'],e['event_type'],e['payload_sha256'],
    e['aggregate_id'],e['sequence_no'],'applied','applied',None,e['aggregate_version'])
from dataclasses import replace
from modules.finance_control.domain import ConflictError
db=Source()
db.writes=0
unit=_Unit(db,e['tenant_id'])
unit._flush_messages(StoreState(),state)
key=next(iter(state.inbox))
changed=StoreState()
changed.inbox[key]=replace(state.inbox[key],aggregate_version=e['aggregate_version']+1)
for before in (StoreState(),state):
    try: unit._flush_messages(before,changed)
    except ConflictError as exc: assert exc.code=='source_event_mismatch'
    else: raise AssertionError
assert db.writes==1
print("1 insert, 2 conflicts")
PY
```

### 11.32 M14 續訂通知重啟交接（UC-04-D）

接續 §11.31。dev 585325920c8e4d5ee404c2b9a28dc3a7c94e13b5，訂閱 454605595e8074603bec82d3b1bb908326d73179 → 492294d67c21e43a5bbbe050259fd5c1ed8e8b96，#665 47f269f87b19efbbdc9067bf7fb76c2dd2c86e2d，#656 a28486e31e4b2f3bf22dfb22c3ed129142378ed2 仍開啟。只改 tests/modules/contracts_entitlements/handoff/{ledger-renewal.diff,ledger_renewal_probe.py} 及本文件。正式 M14、API、事件、畫面及 migration 未變。沿用 §11.29 環境。

| 觸發情境／驗收 | 原始碼依據及交接修正 | 版本、命令、結果與限制 |
| --- | --- | --- |
| M02 先於生效登錄意願，M14 下次交易只讀到收件 | #665 的 postgres_repository._Unit._flush_messages、_load_messages 與 StoreState.renewal_notices。補丁在 ledger SQL 提案新增 finance.renewal_notice，租戶 RLS、禁止異動、收件複合外鍵、契約版次唯一。與 inbox 同交易，讀回核對已套用且非 stale 的集合及版本，缺件阻擋。已有收件須由 M14 先依原件回填，不可直接上線。 | 45460559 合成版套 §11.31 四檔後，執行下方 probe 退出 1，AssertionError: lost renewal notice。最初探針解析逗點錯誤已排除。492294d6 再套第五檔後退出 0，讀回一致、重刷不新增、缺件及版本錯誤均拒絕。只替代 DB.execute，未執行 SQL。§11.31 單測收件的探針限於第四檔，之後須成對寫入。 |
| 重啟、重播與客戶歸屬 | test_renewal_notice_survives_restart_before_contract_activation 走 #665 Durable、Checked 及正式 repository，先授權、重送、拒絕，再拒收不同客戶並確認無殘留 | 下列合成版 SQL 經 pglast 解析 93 statements，pytest 收集 1、未選 27，均退出 0。另在開發副本以 Scenario 記憶體替身略過 publish 與 restart 試跑案例退出 0。VM 禁啟服務，PG16 實跑、RLS 及重啟均待 hosted。 |
| CRM 22/23 與 F-E04 | 原分支 45460559 依 §11.30 跨卡命令退出 1，3 過 2 敗。兩個舊斷言均在範圍外 | 下方 492294d6 隔離副本 merge-tree 兩處衝突沿用 §11.31 處理。各命令退出 0，M14 36 過、目錄 13 過、CRM 4 過、F-E04 2 過。未接回原分支。 |
| #665 舊診斷 | 補丁補列續訂集合、收件版本、租戶檢查及診斷讀回。未修關帳規則 | 下方兩條診斷分別於純 #665 archive 和補後開發副本執行，均退出 1。集合檢查兩版同缺 period_closes、period_corrections，補前混合版另缺 renewal_notices。scenario 在 create_accounting_export 兩版同遇 period_close_blocked / reconciliation_open。請 LEDGER 處理。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 待 Supervisor 協調 CRM／機會、M14、文件 QA 接回及 #665、#656 共用檔整合 | 未鎖候選，未跑完整 CI、Windows、1440×900 Chrome、外部供應商與合併後驗收。政策仍依 §11.29。 |

重建使用 §11.29 的 PYTHONPATH 與 subscription_tests。重現舊版時在套 ledger-renewal.diff 前跑同一探針。

```bash
tree=$(git merge-tree --write-tree 492294d6 47f269f8 | head -1)
dir=$(mktemp -d)
git archive "$tree" | tar -x -C "$dir"
cd "$dir"
set -e
h=tests/modules/contracts_entitlements/handoff
git apply "$h"/*.patch
git apply "$h/ledger-inbox.diff"
git apply --check "$h/ledger-renewal.diff"
git apply "$h/ledger-renewal.diff"
sed -i '/^<<<<<<< /,/^>>>>>>> /c\  "module_case_count": 246,' qa/test-catalog.json
python3 api/build_contracts.py
python3 "$h/ledger_renewal_probe.py"
python3 -c 'from pglast import parse_sql; print(len(parse_sql(open("database/proposals/ux-v5/ledger/finance-control-persistence.sql").read())))'
subscription_tests tests/modules/finance_control/test_ux5_postgres_persistence.py --collect-only -k renewal
subscription_tests tests/modules/finance_control/test_m14_contract_worker_http.py
subscription_tests qa/test_catalog_counts.py
subscription_tests tests/modules/crm/test_crm_contract_worker_http.py -k consumer
subscription_tests tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k f_e04
```

舊診斷分開執行。

```bash
subscription_tests tests/diagnostics/test_ux5_finance_control_persistence.py -k contract_lists_every_collection
python3 -c 'from tests.diagnostics.test_ux5_finance_control_persistence import scenario; scenario.__wrapped__()'
```

### 11.33 UC-04-D 付款查詢逾時仍能核對契約及登錄不續約

本輪 dev 33f6414aef08e5eddf109443161a2f0ce262981f，分支共同基底 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6。舊版 b7a53d966a4962b30460a8303c9d17e21ff71e2f，修正版 a9ec6f8a6afaba110e1e4d9cb13232dad24e0f4e。沿用 §11.29 的環境與 subscription_tests。

| 情境 | 正式路徑及修正邊界 | 實測 |
| --- | --- | --- |
| S04.3 付款條件、條件憑據或收款明細查詢逾時 | apps/api/src/modules/contracts_entitlements/service.py 的 get_contract → _contract_detail 與 record_renewal_instruction 共用 _can_authorize_renewal。只在付款查詢遇 DomainError 或 OSError 時停用授權，仍須通過專責檢查及本人原件驗證才可登錄拒絕。未更動付款條件、生效或權益計算。ContractChangePanel.tsx 依 renewalInstruction.ts 的 canRecord 分別控制兩個選項。 | tests/modules/contracts_entitlements/test_renewal_instructions.py 新案例僅令 PaymentPort 的 required、condition_ref 或 received_refs 拋 TimeoutError。舊版加同一測試以 -k payment_timeout 跑出 3 敗，皆在讀契約失敗。修正後整檔 26 過，確認拒絕授權且無意願紀錄、可另送不續約、恢復後仍保留拒絕且不會自動授權。 |
| 訂閱回歸 | 兩個模組 86 過、1 警告，Node DOM 110 過、零略過。 | 未變更 API、事件、DB、migration、畫面或供應者設定。未對正式外部服務送件。 |

```bash
subscription_tests tests/modules/contracts_entitlements/test_renewal_instructions.py
subscription_tests tests/modules/contracts_entitlements tests/modules/subscriptions
node --test --test-concurrency=1 apps/admin/tests/subscription-{change,states}.test.mjs tests/modules/contracts_entitlements/*.test.mjs
subscription_tests tests/modules/ux5_subscription
subscription_tests qa/test_ux_v4_subscriptions.py qa/test_ux_v5_subscriptions.py qa/test_catalog_counts.py qa/test_ui_registry.py tests/modules/catalog/test_ux5_catalog_sales.py
subscription_tests tests/modules/crm/test_crm_contract_worker_http.py tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k 'consumer or f_e04'
git apply --check tests/modules/contracts_entitlements/handoff/*.patch
git diff --check origin/dev...HEAD
```

#### 與 UX5-OPPORTUNITY 的隔離副本

22906e99d00c927935a8514b2883833a5db21254 與修正版合成樹 901bcb920105f04f9d4d8379be463e2fc0ef2efa。merge-tree 退出 1，僅 api/schema-index.json 衝突，由產生器重建。只接 attribution.patch，CRM 選取組 83 過，但 F-E04 1 過 1 敗，診斷第 677 行同事件仍有失敗收件。再接 finance.patch，F-E04 2 過，確認 M10、M14 均 applied 且原帳單、付款未變。副本結果不能計入本分支。

```bash
tree=$(git merge-tree --write-tree a9ec6f8a 22906e99 | sed -n '1p')
copy=$(mktemp -d)
git archive "$tree" | tar -x -C "$copy"
cd "$copy"
git apply tests/modules/contracts_entitlements/handoff/attribution.patch
python3 api/build_contracts.py
subscription_tests tests/modules/crm/test_ux5_{paid_renewal,renewal_inbox,renewal_instruction,renewal_refresh}.py tests/modules/crm/test_crm_contract_worker_http.py
subscription_tests tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k f_e04
git apply tests/modules/contracts_entitlements/handoff/finance.patch
subscription_tests tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k f_e04
subscription_tests qa/test_ux_v5_opportunity.py
subscription_tests tests/modules/crm --tb=line
```

#### 結果與提前終止的修正

- a9ec6f8a 原分支子流程 91 過、QA 組 62 過，均退出 0。跨卡組 3 過 2 敗、36 未選，退出 1。tests/modules/crm/test_crm_contract_worker_http.py:256 仍預期 22 種、registry 為 23，tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py:618 仍要求不含 auto_renew。兩檔及 CRM、M14 正式碼未獲本卡寫入範圍。三份 patch 的 apply --check 及分支 diff --check 退出 0。
- 上述舊副本整份機會 QA 101 過 4 敗，退出 1。test_l1_stop_survives_worker 的 early=True 四組在第 1082 或 1086 行收到 contract_dates_conflict，預期 non_renewal_registered。M02 的 _limit_scheduled_rights 會截短權益 valid_until，保留契約服務 ends_at。CRM SyntheticSourceInputs.renewal 卻用截短時間找原期、比對訊號與下一期發票。
- de8046246929cef4389d2787c587838493c6315f 僅更動交接提案 attribution.patch 及本文件。若同租戶契約、服務、起日相符且權益截止正好是期內登記的終止時間，提案改用原期末查續期事實，未延長任何權益。以另設 GIT_INDEX_FILE 在上列合成樹套新版 attribution.patch 與 finance.patch，cmp 確認 synthetic_sources.py 與測試副本一致。
- 在前述副本換成新版提案後，以下第一組 19 過、86 未選，涵蓋上述四組、期末終止、已續約與取消。未重跑其餘 86 項。CRM 全組修正前後各 251 過、1 略過（副本缺 jsdom），F-E04 2 過、19 未選，均退出 0。

```bash
subscription_tests qa/test_ux_v5_opportunity.py -k 'l1_stop or l2_next or l_control or m1_cancel'
subscription_tests tests/modules/crm -rs
subscription_tests tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k f_e04
# 以工作樹既有 apps/admin/node_modules 的實體路徑在副本同位置建立軟連結後
subscription_tests tests/modules/crm/test_ux5_opportunity_screens.py -rs
```

結束前 dev 已至 b922c77ee17be4fad2eca39dbaf1cd60c9a6e480（#666）。merge-tree 無衝突、無共同改檔，未合併。#665 衝突為 api/schema-index.json 及 qa/test-catalog.json，#656 另含 api/openapi.yaml。仍需 Supervisor 協調他卡接回、共用檔順序與 §11.32 LEDGER 診斷。未鎖候選，operational_acceptance_sha、ux_v5_acceptance_report 皆待驗，未跑 Windows、1440×900 Chrome、PG16、完整 CI 或真實外部驗收。

補跑結果：副本的 test_opportunity_screens 以 jsdom 與 stdio 呼叫合成 API，1 過，退出 0，耗時 212.42 秒。

### 11.34 UX5-SUBSCRIPTION ｜F-E04 與 #665 重建

本輪起點 af2ecaa46b518f8e35431609f4237274e4e9d7d8，分支與 #665 的 dev 共同基準 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6。遠端 f26c8a12fbdc89ecb78e62deb4fa9794ec079f37 在起點之前 52 筆，已先普通推送。驗證版 b670f88cff12fdb63d11baedd8b127e08c58d79a 含 ff5b0d33、dc305ac2。未修改 #665 或 CRM 工作樹，未開 PR、沿用 #607 或送審。

#### 缺陷與邊界

- 舊 F-E04 在第 618 行要求契約沒有 auto_renew。原 de804624 的兩檔差異實際在 attribution.patch，trace.patch 只含三份模組文件和 qa/traceability.csv。現直接提交 tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py 與同目錄 ux5-opportunity-subflow-exceptions.md，兩檔不再出現在任何補丁。以 Python ast.dump 核對 af2ecaa4，E-E03、F-E01、F-E02 三個 test_gap 函式未變。B-E02 依 Subscriptions.renewal_review_clear 核對 resolved 尚未 closed 時精確少一個 record_renewal_instruction 操作，其他契約欄位、權益及單一機會仍逐項相等。
- 以原 de804624 診斷在 #665 合成樹只接 CRM，第一個失敗在第 677 行 `assert not any(f.get("event_id") == event_id for f in s.world.failures)`。不續約與同鍵重送已成功。M02 record_renewal_instruction → _run_command 寫入契約意願與 outbox → SyntheticWorld.tick → relay → _deliver → workers/tasks/finance_control/consumer.py 的 M14EventConsumer.consume → _validate_envelope 拒絕 contract.renewal_instruction_recorded，unsupported_event_type，ValidationError: event type is not consumed by M14。與付款前置資料無關。finance.patch 增加接收與 apply_renewal_instruction_recorded，檢查 M10、M14 各一筆 applied、通知內容及原發票與付款不變。
- 客戶原件綁定客戶、指定契約、服務及版本。錯客戶或錯契約得 422 renewal_notice_mismatch，過期 ETag 新鍵得 412 stale_version。M02 _run_command 會執行 _audit_failure，故每次拒絕只准新增一筆動作、結果及原因相符的拒絕稽核，其餘完整快照不變。同鍵重送連稽核也不增加。期末前 1 微秒仍 active，自然屆期在讀取時 expired，另行終止才 revoked，兩者排程後一致。
- #665 已有關帳控制。ledger-renewal.diff 讓舊診斷先驗證未解差異阻擋匯出，再經覆核處理時差、部分回執、核准一月關帳及請求更正。補上 period_closes、period_corrections 的契約與讀寫、RLS 集合。依正式 repository 將 entries、exceptions 一起存入 calculation_detail。檢查已接受的分錄即使匯出失敗仍不能轉移，遭退回的分錄才能重送。另核對服務排程版本、兩位操作人相同鍵及匯入去重，再刻意造成各種唯一鍵衝突，保留資料庫拒絕斷言。只改交接提案，不改正式關帳規則或核心 migration。

#### 接回順序與重建

1. #665 UX5-LEDGER 合併後，由財務端依序接 finance.patch、ledger-inbox.diff、ledger-renewal.diff。三份已用獨立 index 從 e5ce2ebc25372f4ebb2bb04b52c110e1c08bed42 依序 git apply --cached 核對。
2. UX5-ATTRIBUTION-DEV-16 交付並釋出檔案後接 attribution.patch，保留 de8046246929cef4389d2787c587838493c6315f 的接收端與事件數測試。另接 renewal-regressions.patch 保留原 CRM 測試及機會 QA 全組。
3. 最後本卡同步 dev、接 trace.patch、重建契約及核對案例聯集。#656 是 UX5-RESEARCH 的 antigravity/ux5-research（核對 a28486e31e4b2f3bf22dfb22c3ed129142378ed2），共同改動 api/build_contracts.py、api/openapi.yaml、api/operation-catalog.json、api/schema-index.json、config/rbac-matrix.csv、mocks/fixtures.json、qa/test-catalog.json。merge-tree 衝突在 openapi.yaml、schema-index.json、test-catalog.json。本次隔離驗證不含 #656 或尚未釋出的 DEV-16。

以下重建限指定版本。merge-tree 預期退出 1，只有 schema-index.json、test-catalog.json 衝突。246 僅適用此聯集，正式接回依當時案例重算。各模組分行執行以隔離同名 conftest。Python 3.12、Node 22.23.5、pgserver PostgreSQL 16.2，暫存 PG 僅本地 Unix socket。

```bash
tree=$(git merge-tree --write-tree b670f88cff12fdb63d11baedd8b127e08c58d79a e5ce2ebc25372f4ebb2bb04b52c110e1c08bed42 | head -1)
test "$tree" = 5ab61f9f73eea3c062bcbf4c601be0f76b1c57dd || exit 1
d=$(mktemp -d)
git archive "$tree" | tar -xC "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
cd "$d" || exit 1
h=tests/modules/contracts_entitlements/handoff
for p in finance.patch ledger-inbox.diff ledger-renewal.diff attribution.patch renewal-regressions.patch trace.patch; do
  git apply --check "$h/$p" && git apply "$h/$p" || exit 1
done
sed -i '/^<<<<<<< /,/^>>>>>>> /c\  "module_case_count": 246,' qa/test-catalog.json
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
subscription_tests() {
  python3 -c 'import sys,yaml,pytest;yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=line --disable-warnings -rs "$@"
}
python3 api/build_contracts.py
python3 "$h/ledger_renewal_probe.py"
for name in contracts_entitlements subscriptions ux5_subscription crm finance_control; do
  subscription_tests "tests/modules/$name"
done
subscription_tests tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py --tb=short
TMPDIR=/dev/shm subscription_tests tests/diagnostics/test_ux5_finance_control_persistence.py --tb=short
subscription_tests qa/test_ux_v5_subscriptions.py
subscription_tests qa/test_ux_v5_opportunity.py
subscription_tests qa/test_catalog_counts.py
node --test --test-concurrency=1 apps/admin/tests/subscription-{change,states}.test.mjs tests/modules/contracts_entitlements/*.test.mjs
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
```

#### 實跑與失敗紀錄

最終合成副本共 **879 過、0 敗、0 錯誤、0 略過**。分組如下，不重複計算定位時執行的子集。前置副本用 af2ecaa4 與 #665 產生 6b0a01d90fbd0430b8346d310476a364b8664457，再更新診斷與交接檔。以 b670f88c 依上列順序另建乾淨副本，逐一 cmp 全部補丁目標、機會診斷及產生器，內容與實跑版相同。未在原分支合入其他卡。

| 組別 | 過 | 補充 |
|---|---:|---|
| contracts_entitlements、subscriptions、ux5_subscription | 84、2、91 | UC-04 全組及重啟 |
| crm、qa/test_ux_v5_opportunity.py | 252、105 | 含 jsdom 與 stdio，完整 105 項含前次未選 86 項 |
| finance_control、財務持久化診斷 | 104、76 | PG16.2，正式 repository 測試 test_renewal_notice_survives_restart_before_contract_activation 驗證重啟、重送、錯客戶及拒收後讀回。另測全集合強制停止與重啟 |
| 機會例外診斷 | 21 | F-E04 兩項與其他 19 項。三個 test_gap 通過仍表示原缺口可重現 |
| 申辦 QA、目錄數 | 21、13 | QA 目錄 246 模組案例加 14 條 E2E |
| 申辦 DOM | 110 | jsdom，0 取消 |

另跑 ledger_renewal_probe、契約產生器 parity、validate_contracts、validate_docs 均退出 0。14 模組、359 操作、703 schemas、83 事件、656 正例、669 反例，260 驗收案例、183 追溯列。僅合約及本機合成驗證。

定位與修正紀錄，以下非最終成績。

- 只套 attribution.patch 與 renewal-regressions.patch，重建後執行機會例外診斷加 `-k f_e04 --tb=short`。b670f88c 第 707 行 assert not failures，M14 拒收，1 敗 1 過 19 未選。最初機會全檔開發副本 18 過 3 敗，分別為 B-E02 操作列、試改暫時誤插 F-E01 的區塊造成 NameError（提交前已清除）、F-E04 誤把拒絕稽核當成業務寫入。修正後全檔 21 過。
- 最初 M02、M14、subscriptions 與 QA 共用一個 pytest 行程，qa/conftest.py 遮蔽模組同名檔，收集 8 錯，分行重跑。PG 舊診斷修正關帳後首輪 5 過 23 敗 48 錯，主要為 revenue_run.entries 欄位映射。修正後以 -x 定位分錄轉移，45 過 1 敗。再跑 74 過 2 敗，舊斷言期待有效排程碰撞與重送匯入兩次。改驗合法路徑及刻意碰撞後，兩項定向測試通過，完整 PG 診斷 76 過。
- 待 CRM 與財務釋出、合入後同步 dev、重建與正式候選獨審。Antigravity2 首輪請一次列完所有問題。暫存 PG16.2 只證明所列 M14 路徑，正式 PG16 驗收、Windows、1440×900 繁中 Chrome、完整 CI、真實外部整合、operational_acceptance_sha 與 ux_v5_acceptance_report 均待驗。沒有啟動產品、預覽或瀏覽器伺服器。

### 11.35 UC-04-D 指定契約終止與 #655 發布復原相容性

分支 4d31a2ef59c8d907f6c8c2e18155aac28e24682d 與 dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480 的共同基準為 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6。dev 新增 #655 的 M08 發布與復原變更，故在無衝突合成樹單驗 M02 終止對 M08、M09 的影響。未合入 dev、#665 或 §11.34 六份補丁。

```bash
tree=$(git merge-tree --write-tree 4d31a2ef59c8d907f6c8c2e18155aac28e24682d b922c77ee17be4fad2eca39dbaf1cd60c9a6e480)
test "$tree" = 785797b7999b97ae28fec91f8491fd7252788f8f || exit 1
d=$(mktemp -d)
git archive "$tree" | tar -xC "$d"
cd "$d" || exit 1
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -m pytest -q tests/modules/legendflow_delivery/test_ux5_delivery_subflow_behavior.py -k terminated_member --tb=short
```

Python 3.12，退出 0，3 過、0 敗、0 略過、11 未選，1 項 Starlette TestClient 的 httpx 棄用警告。由 delivery_host 啟動行程內 TestClient，_terminate_contract 以客戶原件及 ETag 呼叫正式終止端點。UC-08-A-E01 驗證排隊後終止只阻擋該會員，另一有效會員仍可收件及讀取。C-E03 驗證更正保留歷史且不恢復投遞。D-E01 驗證終止後拒絕讀取，客服仍可查原回執和發布證據。合成通路未接真實 LegendFlow。無產品碼、契約或 migration 變動。§11.34 的財務與 CRM 接回、正式候選、operational_acceptance_sha 和 ux_v5_acceptance_report 仍待完成。

### 11.36 UC-04-D 終止後部分退款與歸屬 G14

對照三份獨立 `git archive` 副本。A 為 dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480。B 為申辦 b07666886e3cd3f56211a247cdf066f2671bfc4e 與 A 的合成樹。C 為同一申辦版與 #665 c1fe12e65abaefa108af65c4320450ae910574b8 的合成樹，另套 §11.34 六份提案並重建。#665 相對 e5ce2ebc 只改 tests/modules/finance/ux5-ledger-difference.md。C 未包含 A 的後續變更，三者均使用合成資料與行程內 TestClient。

```bash
s=b07666886e3cd3f56211a247cdf066f2671bfc4e
a=b922c77ee17be4fad2eca39dbaf1cd60c9a6e480
b=$(git merge-tree --write-tree "$s" "$a")
c=$(git merge-tree --write-tree "$s" c1fe12e65abaefa108af65c4320450ae910574b8 | head -1)
test "$b" = 4497df9b6a121b09430d0a8d8703e91c495c816a || exit 1
test "$c" = e47593fcd89412873adc105493e40933fc915425 || exit 1
for tree in "$a" "$b" "$c"; do
  d=$(mktemp -d)
  git archive "$tree" | tar -xC "$d"
  (
    cd "$d" || exit 1
    if [ "$tree" = "$c" ]; then
      h=tests/modules/contracts_entitlements/handoff
      for p in finance.patch ledger-inbox.diff ledger-renewal.diff attribution.patch renewal-regressions.patch trace.patch; do
        git apply "$h/$p" || exit 1
      done
      sed -i '/^<<<<<<< /,/^>>>>>>> /c\  "module_case_count": 246,' qa/test-catalog.json
      python3 api/build_contracts.py || exit 1
    fi
    export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
    sed -n '175,484p' tests/modules/ownership_pool/ux5-attribution-subflow-behavior.md > gaps.py
    python3 -m pytest -q --tb=short gaps.py -k g14
    echo gap=$?
    python3 -m pytest -q --tb=short tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py -k 'c_e03 or f_e01'
    echo positive=$?
    if [ "$tree" = "$b" ]; then
      PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -c 'import sys,yaml,pytest;yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k 'uc04_d_n01 or uc04_d_e02 or uc04_d_termination_notice'
    fi
  )
done
```

M02 的 _land_termination 發出 contract.service_ended。workers/tasks/crm/consumer.py 收到後透過 record_contract_service_ended 建立服務與契約對照。之後 finance.refund_confirmed 只傳契約識別碼等資訊給 apps/api/src/modules/crm/service.py 的 reverse_conversion_for_refund，該函式將對應已核可成交全部改為 reversed。crm/ux_sources.py 的 _source_case 與 _kpi 只採 approved，故促成人與成功數一起消失。G14 已列於 UX5-ATTRIBUTION-DEV-16，應由歸屬端核對退款分攤與原裁決，保留兩種先後順序的回歸。本卡維持正式終止事件與時間，不調換事件或省略服務對照。

C 副本另執行以下兩組。只在臨時副本同步變更 G14 的請求、已賺取沖回及回執金額，保留原始 500 元失敗紀錄。

```bash
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -c 'import sys,yaml,pytest;yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k f_e04
sed '/^def test_g14_/,/^def test_g15_/s/500/1/g' gaps.py > small.py
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -c 'import sys,yaml,pytest;yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short small.py -k g14
```

| 檢查 | 依據 | Python 3.12.3 實跑與退出碼 | 限制 |
|---|---|---|---|
| G14 先終止再退 500 元 | 上述 M10 事件路徑、gaps.py | A、B 各 1 敗 28 未選，退出 1。第 184 行預期 approved、原促成人、1，實得 reversed、None、0 | dev 已存在 |
| G14 退款來源與最小重現 | M14 finance_control/traceability.py:96–100、small.py | C 原案例 1 敗 28 未選，退出 1，第 179 行 preview 回 409 refund_allocation_exceeds_source，未到歸屬斷言。改為 1 元後 1 敗 28 未選，退出 1，第 184 行與 A、B 相同 | 保留財務餘額檢查，1 元為合成測值 |
| C-E03 先退款再終止、F-E01 仍有有效年約 | ownership_pool 的 desk.terminate | A、B、C 各 2 過 20 未選，退出 0 | 不涵蓋 G14 |
| UC-04-D 指定終止、退款未知、通知原件 | test_ux5_subflow_behavior.py | B 共 13 過 78 未選，退出 0 | 限所選案例 |
| F-E04 | §11.34 的 M10、M14 接收路徑 | C 契約重建退出 0，703 schemas、359 operations、83 events。F-E04 兩過 19 未選，退出 0 | 六份提案尚未正式接回 |
| operational_acceptance_sha、ux_v5_acceptance_report | §11.34–35 | 均待驗 | 尚無正式候選、完整 CI、PG16 與 1440×900 瀏覽器驗收 |

各 pytest 行程均有一項 TestClient 的 httpx 棄用警告，無略過。此輪僅新增驗證紀錄，未變更產品、契約或 migration。

### 11.37 UC-04-D 舊退款已拒絕，後續終止仍須評估

基準 51b58b79b9c7b0a326f144cfd6c8401a86ee73df，修正 babaf9d8185a97e7605a15427023bead59df3466。S04.1、S04.3 共用的進度查詢原先取同租戶、同契約最新退款。若前次帳務爭議已拒絕，後續終止要求評估退款，舊案號與 rejected 會使 _waiting_on 判為無待辦。

- apps/api/src/modules/subscriptions/service.py 的 _refund 依 M02 驗證通知後保存的 termination_requested_at 和 M14 Refund.updated_at 排除通知前已確認、已調帳或已拒絕的退款。尚未結案及同時點紀錄仍可查。沒有適用案件時沿用原評估旗標。這是時間界線，M14 未提供逐筆通知關聯鍵，無法區分通知後同契約多筆退款的用途。未變更 API、事件、migration 或財務寫入。
- tests/modules/ux5_subscription/test_ux5_subflow_behavior.py 透過正式申辦、收款、退款預覽與核決、終止及查詢路由，驗證舊案不變、終止已生效、新評估仍待辦且無舊案號。合成身分與行程內 TestClient，另一例沿用合成退款商逾時及回執。

```bash
s=babaf9d8185a97e7605a15427023bead59df3466
f=tests/modules/ux5_subscription/test_ux5_subflow_behavior.py
run_subscription_cases() {
  PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -c 'import sys,yaml,pytest;yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short "$f" -k "$1"
}
# 舊版重現可在基準 archive 置入 git show "$s:$f" 的測試檔
run_subscription_cases prior_rejected_refund
run_subscription_cases uc04_d_e02
run_subscription_cases 'refund or termination or uc04_d_n01'
tree=$(git merge-tree --write-tree "$s" b922c77ee17be4fad2eca39dbaf1cd60c9a6e480)
d=$(mktemp -d)
git archive "$tree" | tar -xC "$d"
(cd "$d" && run_subscription_cases uc04_d_e02)
```

Python 3.12.3。修前先加案例，prior_rejected_refund 一敗 91 未選，退出 1，實得 rejected 和舊 UUID，預期 review_pending 和空案號。修正並補同角色舊案前後比較後，uc04_d_e02 兩過 90 未選，擴大範圍 16 過 76 未選。dev 合成樹 301741abb153c36191aa4e694683ef8a0d14ba13 兩過 90 未選。三次退出 0，均無略過，各有一項 httpx 棄用警告。未含 #665。§11.34–36 跨卡補丁與 G14 仍待接回。operational_acceptance_sha、ux_v5_acceptance_report 待正式候選的完整 CI、PG16、Windows 與 1440×900 瀏覽器驗收。

### 11.38 UC-04-D 同一契約多筆部分退款，較新拒絕不可遮蔽未結案

基準 b6844781206f1ecbee398181333d5fdbbd77229f，修正 1316609a350645cbbb7db89d8b0e311012d5440f。M14 finance_control/service.py 依原收款扣除已申請金額，容許餘額內多筆申請。S04.1、S04.3 的單一退款連結原本只取最新建立案件。apps/api/src/modules/subscriptions/service.py 的 Subscriptions._refund 現在先取未結案，同組沿用建立時間、案號排序，與 _waiting_on 共用既有結案狀態。保留租戶、契約及 §11.37 通知時間篩選。沒有改動 API、事件、migration 或退款核決。仍只顯示一筆，通知與退款的關聯限制同 §11.37。

tests/modules/ux5_subscription/test_ux5_subflow_behavior.py 使用合成身分、行程內正式 HTTP 路由。收款 1200 元，終止後依序申請退 100、50 元。拒絕後筆時應連回前筆且保留退款待辦，再拒絕前筆才清除待辦，全程契約維持終止。

以下在修正提交執行，沿用 §11.37 的 run_subscription_cases 函式和 f 測試路徑。

```bash
s=1316609a350645cbbb7db89d8b0e311012d5440f
old=$(mktemp -d)
git archive b6844781206f1ecbee398181333d5fdbbd77229f | tar -xC "$old"
git show "$s:$f" > "$old/$f"
(cd "$old" && run_subscription_cases new_rejection)
run_subscription_cases uc04_d_e02
run_subscription_cases 'refund or termination or uc04_d_n01'
tree=$(git merge-tree --write-tree "$s" b922c77ee17be4fad2eca39dbaf1cd60c9a6e480)
d=$(mktemp -d)
git archive "$tree" | tar -xC "$d"
(cd "$d" && run_subscription_cases uc04_d_e02)
```

Python 3.12.3。基準先加測試實跑 1 敗 92 未選，退出 1，實得 rejected 與後筆案號，預期 approval_pending 與前筆案號。修後定向 3 過 90 未選，相關回歸 17 過 76 未選。dev 合成樹 2a7cbc3209448e09c4ac54c929c264071fc589fc 定向 3 過 90 未選。三次退出 0，各次均無略過，有一項 httpx 棄用警告。未含 #665，§11.34–36 跨卡補丁與 G14 未結。operational_acceptance_sha、ux_v5_acceptance_report 待候選、完整 CI、PG16、Windows 與 1440×900 瀏覽器驗收。

### 11.39 UC-04-D-E02 原退款案號與查閱權限

分支起點 2917d6d6ba35d228e7a3a34c5c5f6ae524d6ec7b，修正 a38691f546be3ab630c6f8d5d6b92ed16935b91c，dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480，共同基準 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6。

| 項目 | 依據與修改 | 結果與限制 |
| --- | --- | --- |
| S04.1、S04.3 連到無權查閱的退款 | UI-29 的 screens/finance.tsx FinanceRefundScreen → RefundDetails → M14 get_refund。config/rbac-matrix.csv 與 finance_control/service.py 一致。apps/admin/src/features/subscriptions/refund.ts 的 canReadRefund 取人工角色 finance_operator、finance_checker、service_agent。ProgressPanel.tsx 的 EndedNotice 及 screens/onboarding.tsx 的 ContractScreen → ContractCase → features/contracts_entitlements/ContractChangePanel.tsx 依權限呈現原案連結，其餘保留案號與時間線。會員也不提供退款清單入口。 | apps/admin/tests/subscription-change.test.mjs 實際元件與合成 HTTP 回覆。舊版 2 過 2 敗，退出 1，會員及一般契約人員得到財務 href。修後 8 過，含客服、財務及覆核角色的原案恢復，無寫入。兩組畫面回歸 99 過，型別檢查通過，dev 合成樹 7e3b1490015c6fb68859c4fcb1dd5ccfcd80ba4a 定向 8 過。修後均退出 0，無略過。未改伺服器授權、契約、事件或 migration。 |
| operational_acceptance_sha、ux_v5_acceptance_report | §11.34–38 依賴仍在，#665 尚未合併，UX5-ATTRIBUTION-DEV-16 已 in_progress | 未鎖候選。JSDOM 未涵蓋實際瀏覽器與後端聯測，正式 PG16、Windows、1440×900、完整 CI 與合併後驗收待辦。 |

Node v22.23.5，在修正提交從工作樹根目錄執行。匯出目錄只使用現有管理端依賴。

```bash
f=apps/admin/tests/subscription-change.test.mjs
pattern='original refund navigation|recover the original refund'
old=$(mktemp -d)
git archive HEAD^ apps/admin | tar -xC "$old"
cp "$f" "$old/$f"
ln -s "$(realpath apps/admin/node_modules)" "$old/apps/admin/node_modules"
node --test --test-name-pattern='original refund navigation' "$old/$f"
node --test --test-name-pattern="$pattern" "$f"
(cd apps/admin && node --test tests/subscription-change.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
(cd apps/admin && node_modules/.bin/tsc -b --pretty false)
tree=$(git merge-tree --write-tree HEAD b922c77ee17be4fad2eca39dbaf1cd60c9a6e480)
d=$(mktemp -d)
git archive "$tree" apps/admin | tar -xC "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
node --test --test-name-pattern="$pattern" "$d/$f"
```

### 11.40 UC-04-D S04.1 原契約查閱權

起點 92b3f9553f3c1af5eab692a67dd89ef245d5adc5，修正 a04e621cef4ca69b2adb452b02d4b35b18096684，dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480，共同基準 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6。

- subscriptions/http.py 的進度查詢允許 company_acceptor、cms_operator。依 config/rbac-matrix.csv 與 contracts_entitlements/service.py 的 get_contract，契約另限本人或 contract_operator。SubscriptionApplicationScreen 傳入會員身分與角色，ProgressPanel.tsx 的 LoadedProgress 原先無條件連到 preceding_contract_id。原契約、conditions 目前契約與 CaseSummary 並行契約現共用 canReadContract，無權者仍看得到原案號。未更動 API、事件、授權服務或 migration。
- Node v22.23.5。apps/admin/tests/subscription-change.test.mjs 在 JSDOM 掛載正式畫面，模擬進度及承接 HTTP 回覆。舊版僅加測試，2 過 2 敗，退出 1，承接與 CMS 人員多出原契約 href。修後 4 過，會員與契約營運可開啟三種連結，四者均無寫入。兩組回歸 103 過，tsc 通過，dev 合成樹 d8e9af810ce9405fca96f2934f54c3c66ec4c68a 定向 4 過。修後均退出 0，無略過。
- §11.34–36 財務與歸屬跨卡修補、G14 仍待接回。未鎖候選，operational_acceptance_sha、ux_v5_acceptance_report 待正式 PG16、Windows、1440×900 瀏覽器、完整 CI 及合併後驗收。未啟動服務。

在修正提交根目錄重跑，首個 node 指令預期失敗。

```bash
f=apps/admin/tests/subscription-change.test.mjs
old=$(mktemp -d)
git archive HEAD^ apps/admin | tar -xC "$old"
cp "$f" "$old/$f"
ln -s "$(realpath apps/admin/node_modules)" "$old/apps/admin/node_modules"
node --test --test-name-pattern='S04.1 contract navigation' "$old/$f"
node --test --test-name-pattern='S04.1 contract navigation' "$f"
(cd apps/admin && node --test tests/subscription-change.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
(cd apps/admin && node_modules/.bin/tsc -b --pretty false)
set -eo pipefail
tree=$(git merge-tree --write-tree HEAD b922c77ee17be4fad2eca39dbaf1cd60c9a6e480)
echo "$tree"
d=$(mktemp -d)
git archive "$tree" apps/admin | tar -xC "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
node --test --test-name-pattern='S04.1 contract navigation' "$d/apps/admin/tests/subscription-change.test.mjs" | tail -10
```

### 11.41 UC-04-D S04.3 送出前核對證據 ID 格式

起點 a9c45cf3fdfb01cd4e54d947e1ce86d98f3f305a，修正 a828e3d509c3a9cedbc4ef076b772c92c52b594f，dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480，共同基準 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6。

| 項目 | 依據與修改 | 驗證及限制 |
| --- | --- | --- |
| 終止、原價續約或改價續約填入 notice-61 仍可按送出 | api/build_contracts.py 的 TerminationRequest.customer_request_evidence_id 必填、AmendmentRequest.customer_consent_evidence_id 有填時須為 UUID。contracts_entitlements/service.py 使用 require_uuid。ContractChangePanel.tsx 沿用 renewalInstruction.ts 的 evidenceUuid，按鈕與表單提交共用判斷，提示更正。screens/onboarding.tsx 的 change 仍送去除前後空白的原 ID。 | Node v22.23.5，subscription-change.test.mjs 掛載 ContractScreen。舊版三例均在按鈕未停用失敗，退出 1。修後三例通過，直接觸發 submit 也無確認或 POST，更正後各送一次正確欄位。HTTP 回應模擬 422，僅驗送件格式，歸屬與摘要仍由伺服器核對。兩組畫面回歸 106 過，tsc 通過，dev 合成樹 3f28ea58aea2eeed5e3328642d0960271e9f6537 定向 3 過。修後均退出 0，無略過。無契約、事件或 migration 變動。 |
| operational_acceptance_sha、ux_v5_acceptance_report | §11.34–36 財務、歸屬及 G14 跨卡變更仍待協調，#665 OPEN，UX5-ATTRIBUTION-DEV-16 in_progress | 尚未鎖候選。JSDOM 不含實際瀏覽器，待 PG16、Windows、1440×900、完整 CI 與合併後驗收。 |

於修正提交根目錄重跑，第一個 node 預期退出 1。

```bash
f=apps/admin/tests/subscription-change.test.mjs
old=$(mktemp -d)
git archive HEAD^ apps/admin | tar -xC "$old"
cp "$f" "$old/$f"
ln -s "$(realpath apps/admin/node_modules)" "$old/apps/admin/node_modules"
node --test --test-name-pattern='rejects malformed evidence' "$old/$f"
node --test --test-name-pattern='rejects malformed evidence' "$f"
(cd apps/admin && node --test tests/subscription-change.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
(cd apps/admin && node_modules/.bin/tsc -b --pretty false)
tree=$(git merge-tree --write-tree HEAD b922c77ee17be4fad2eca39dbaf1cd60c9a6e480)
d=$(mktemp -d)
git archive "$tree" apps/admin | tar -xC "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
node --test --test-name-pattern='rejects malformed evidence' "$d/$f"
```

### 11.42 UC-04-D S04.3 固定費用格式與重新同意

起點 1251f61e4ac3bbeb0c5b072d92afe72d1a7ec795，修正 3c49bc10d1291f25265f11b844743c7937d48876，dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480，共同基準 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6。

| 項目 | 依據與修改 | 結果與界線 |
| --- | --- | --- |
| 固定費用填 10% 並附有效格式的同意 ID 仍能確認 | api/build_contracts.py 的 Money.amount 使用 DEC。apps/admin/src/features/contracts_entitlements/ContractChangePanel.tsx 的 canRenew 在按鈕和表單提交前共用格式檢核。screens/onboarding.tsx 的 change 保留金額字串。 | Node v22.23.5，舊版按鈕斷言失敗，退出 1。修後 apps/admin/tests/subscription-change.test.mjs 掛載 ContractScreen，百分比、指數、前導零、整數超過 14 位、小數超過 6 位均不確認、不送件。更正後清除舊證據，補新證據只送一次，六位小數完整。模擬 HTTP 422，核價與同意驗證仍在伺服器。畫面 107 過，0 略過，tsc 通過，dev 合成樹 d5f7a2e477d681850ddbeae29b95bf8ed8600d1a 定向 1 過，均退出 0。無 API、事件或 migration 變更。 |
| operational_acceptance_sha、ux_v5_acceptance_report | §11.34–36 的財務、歸屬及 G14 仍待接回。#665 OPEN，UX5-ATTRIBUTION-DEV-16 in_progress。 | 尚無候選。正式 PG16、Windows、1440×900 瀏覽器、完整 CI 與合併後驗收未驗。 |

於修正提交重跑，第一個 node 預期退出 1。

```bash
f=apps/admin/tests/subscription-change.test.mjs
old=$(mktemp -d)
git archive HEAD^ apps/admin | tar -xC "$old"
cp "$f" "$old/$f"
ln -s "$(realpath apps/admin/node_modules)" "$old/apps/admin/node_modules"
node --test --test-name-pattern='malformed fixed fees' "$old/$f"
(cd apps/admin && node --test tests/subscription-change.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
(cd apps/admin && node_modules/.bin/tsc -b --pretty false)
tree=$(git merge-tree --write-tree HEAD b922c77ee17be4fad2eca39dbaf1cd60c9a6e480)
d=$(mktemp -d)
git archive "$tree" apps/admin | tar -xC "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
node --test --test-name-pattern='malformed fixed fees' "$d/$f"
```

### 11.43 UC-04-A／B S04.2 切換容量與延後起始同意

本輪 owner 自查。舊版 bef77b45fadb73db08298e728a6787f8b0c7ec70，修正 138625cf83160c0844d113ec991140f435b45fba。依 S04_2「暫無合格容量」及 api/build_contracts.py 的 start_consent_evidence_id UUID。apps/admin/src/screens/onboarding.tsx 只在有 consentId 時送證據，未填日期採承接時刻。後端 modules/contracts_entitlements/service.py 仍驗 UUID 及同意證據歸屬。此輪未改 API、DB 或 migration。

| 觸發 | apps/admin/src/features/contracts_entitlements/AcceptanceWorkbench.tsx | apps/admin/tests/subscription-change.test.mjs 舊 → 新 |
|---|---|---|
| 延後起始切回已確認容量 | 切換時清除日期及證據，未選或無安排時起始欄唯讀 | 舊保留 2027-02-01T09:00 → 重新選延後須重新取得證據，確認容量留空送承接時刻且無證據欄。關閉重開同一草稿仍保留已填日期 |
| 輸入 invalid | ready 共用 evidenceUuid，格式不符提示更正 | 舊可按確認 → 阻擋且零 POST，改合法 UUID 後可送，日期再變仍須新證據 |

Node v22.23.5，正式 React 抽屜、模擬 HTTP。修正提交執行下列命令，舊版兩項失敗退出 1，畫面 108 過、0 跳過，tsc 與 dev 合成樹定向 3 過均退出 0。

```bash
f=apps/admin/tests/subscription-change.test.mjs
old=$(mktemp -d)
git archive bef77b45fadb73db08298e728a6787f8b0c7ec70 apps/admin | tar -xC "$old"
cp "$f" "$old/$f"
ln -s "$(realpath apps/admin/node_modules)" "$old/apps/admin/node_modules"
node --test --test-name-pattern='switching capacity|without capacity' "$old/$f"
(cd apps/admin && node_modules/.bin/tsc -b --pretty false)
(cd apps/admin && node --test tests/subscription-change.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
tree=$(git merge-tree --write-tree HEAD b922c77ee17be4fad2eca39dbaf1cd60c9a6e480)
d=$(mktemp -d)
git archive "$tree" apps/admin | tar -xC "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
node --test --test-name-pattern='switching capacity|without capacity|company acceptor alone' "$d/$f"
```

§11.34、§11.36 跨範圍接回仍待財務 #665、歸屬 #678 與 Supervisor 協調。未鎖候選。operational_acceptance_sha 與 ux_v5_acceptance_report 待整合後 hosted 驗收，含正式 PG16、Windows、1440×900。此 VM 禁啟預覽與瀏覽器服務。

### 11.44 UC-04-D S04.3 手動續約與 DEV-16 接回

本輪 owner 自查，前版 8c23a60de70e179d3573e32991027a99bc84014f，UI 修正 49e323367deec263397c71a417bbc09e3c1a0204，交接提案 8ced35ad403519390e613af2373a01ba7709cb77。dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480。API、事件與資料庫未更動，無 migration。以下為階段證據。

| 觸發 | 正式依據與修正 | 重現及結果 |
|---|---|---|
| 最新期缺列、選定服務不同 | M02 service.py 的 _contract_view 以最大 ends_at 給 service_ends_at。apps/admin/src/features/contracts_entitlements/renewalInstruction.ts 抽出 latestServices，手動與自動續訂共用期末、服務項目、UUID 及期別核對，意願欄另驗 | 舊可選接續。ContractChangePanel.tsx 現提示重讀並擋送單，仍可準備單約終止 |
| 相鄰截止時間差一微秒且最新列在前 | 同抽屜取消 Date.parse 排序，取精確期末對應的費用，終止截止另判。screens/onboarding.tsx 的 change 送出 effective_at 及 service_selections | 舊帶入 36000.00，新送 42000.00 與正確微秒。人工極短測試期間只驗日期精度，不表示產品核准此期間 |
| #678 接收續訂意願 | 舊 attribution.patch 在 580fe6a5c5964ddc82082c5283398b519593c382 的 crm/service.py、synthetic_sources.py、workers/tasks/crm/consumer.py 套用失敗，退出 1。tests/modules/contracts_entitlements/handoff/attribution-dev16.patch 保留 DEV-16 的負責人、申訴、claim、收件檢查，整合不續訂及付款查證 | 新提案在獨立 index 套用比對一致。#678 用新版取代舊版，兩者勿疊套。§11.34 舊版重現仍保留原補丁。未修改 CRM 或財務正式檔 |
| operational_acceptance_sha、ux_v5_acceptance_report | #665、#678 仍 OPEN，待 Supervisor 協調跨卡接回、trace.patch 與案例聯集 | 尚未鎖候選。PG16、Windows、1440×900、完整 CI、外部串接及合併驗收待驗 |

Node 22.23.5、TypeScript 7.0.2，apps/admin/tests/subscription-change.test.mjs 掛載正式元件、模擬 HTTP。舊版三敗退出 1，dev 合成樹三過退出 0。3d47ff32 首次 tsc 退出 1，嚴格索引未縮窄第一列，49e32336 補守衛後 tsc 及兩檔 111 過、零跳過，均退出 0。

```bash
set -eo pipefail
f=apps/admin/tests/subscription-change.test.mjs
for rev in 8c23a60de70e179d3573e32991027a99bc84014f $(git merge-tree --write-tree 49e323367deec263397c71a417bbc09e3c1a0204 b922c77ee17be4fad2eca39dbaf1cd60c9a6e480); do
  d=$(mktemp -d)
  git archive "$rev" apps/admin | tar -xC "$d"
  cp "$f" "$d/$f"
  ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
  node --test --test-name-pattern='manual renewal' "$d/$f" | grep -E 'not ok|# pass|# fail|actual:' || echo "exit=$?"
done
(cd apps/admin && node_modules/.bin/tsc -b --pretty false && node --test tests/subscription-change.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
```

Python 3.12.3，隔離副本與合成事件。A 以 #678 與本卡合成，套新提案與 renewal-regressions.patch。首次另試 finance.patch 因缺 #665 在 finance_control/service.py:5 退出 1，A 不含財務補丁。CRM 289 過 1 跳過退出 0。副本缺 node_modules，連入後單跑 stdio 與 JSDOM 畫面 1 過退出 0。

B 以 #665 c1fe12e65abaefa108af65c4320450ae910574b8 與本卡合成，覆入 A 的 CRM、測試及 synthetic_seed。原 merge-tree 退出 1，僅 api/schema-index.json 與 qa/test-catalog.json 衝突。前者用產生器重建，後者未供此診斷使用，仍待整合。三份財務補丁套用退出 0。F-E04 2 過 19 未選，整檔 21 過，均退出 0。§11.36 G14 原 500 元在預覽 409 refund_allocation_exceeds_source 退出 1，未到歸屬判斷。small.py 只改該案金額為 1 元，先終止再部分退款保留裁決、促成人與成功數，1 過 28 未選退出 0。兩案不可互代。以上未代表正式合併。

```bash
d=$(mktemp -d)
h=tests/modules/contracts_entitlements/handoff
a=$(git merge-tree --write-tree 49e32336 580fe6a5)
b=$(git merge-tree --write-tree 49e32336 c1fe12e6 | head -1)
mkdir "$d/run" "$d/combo"
git archive "$a" | tar -xC "$d/run"
git archive "$b" | tar -xC "$d/combo"
git archive "$a" apps/api/src/modules/crm workers/tasks/crm tests/modules/crm apps/api/src/longhao_platform/synthetic_seed.py | tar -xC "$d/combo"
cp "$h/attribution-dev16.patch" "$d/new.patch"
subscription_tests() {
  PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -c 'import sys,yaml,pytest;yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short "$@"
}
(cd "$d/run" && git apply "$d/new.patch" && git apply "$h/renewal-regressions.patch" && subscription_tests tests/modules/crm -x)
ln -s "$(realpath apps/admin/node_modules)" "$d/run/apps/admin/node_modules"
(cd "$d/run" && subscription_tests tests/modules/crm/test_ux5_opportunity_screens.py)
cd "$d/combo" || exit 1
for p in finance.patch ledger-inbox.diff ledger-renewal.diff renewal-regressions.patch; do git apply "$h/$p" || exit 1; done
git apply "$d/new.patch" && python3 api/build_contracts.py
subscription_tests tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k f_e04
subscription_tests tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -rs
sed -n '175,484p' tests/modules/ownership_pool/ux5-attribution-subflow-behavior.md > gaps.py
sed '/^def test_g14_/,/^def test_g15_/s/500/1/g' gaps.py > small.py
subscription_tests gaps.py -k g14
subscription_tests small.py -k g14
```

### 11.45 S04.3 手動續約送出前再次核對

Owner 自查 UC-04-D 步驟 2、例外 3。分支共同基底 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6，前版 bfa62ff40eb8786b10f9464ae828ef54605eeba4，修正 27d363001a66628abac871c1b9fe306eecc9b7cf，dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480。Node 22.23.5、TypeScript 7.0.2。無 API、事件或 migration 差異。

| 觸發與依據 | 修改與證據 | 待驗 |
|---|---|---|
| apps/admin/src/screens/onboarding.tsx 的 ContractCase.change 以重讀的 package_version_id 和 ServiceSelection 組成 AmendmentRequest。相同 ETag 下，方案、計費週期、最新費用、服務 ID、不續訂意願或終止時間任一變動，舊版仍跳出確認。api/build_contracts.py 定義契約，M02 service.py 仍負責服務期與同意證據判定。 | apps/admin/src/features/contracts_entitlements/renewalInstruction.ts 的 matchesManualRenewal 核對指定單項服務與完整方案欄位。條件不同要求重新載入，沒有確認及 POST。apps/admin/tests/subscription-change.test.mjs 掛載正式 ContractScreen，以合成 HTTP 模擬讀值不同，未假設正式 DB 會產生相同版本差異。舊 6 敗退出 1，新 6 過退出 0，dev 合成樹 03f29d18dec8426ccfee67ee338a9b46a8349795 亦 6 過退出 0。 | 尚無瀏覽器結果。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 實作版 tsc 退出 0，兩檔 117 過、0 跳過退出 0，包括原價、變價同意後送單、終止及續訂意願。 | §11.44 跨範圍接回尚缺，#678、#665 仍 OPEN。本卡無 PR，gh run list 遭 HTTP 403 流量限制。待 PG16、Windows、1440×900、完整 CI 與合併驗收。 |

在修正版根目錄執行以下命令。

```bash
set -eo pipefail
f=apps/admin/tests/subscription-change.test.mjs
for rev in bfa62ff40eb8786b10f9464ae828ef54605eeba4 27d363001a66628abac871c1b9fe306eecc9b7cf $(git merge-tree --write-tree 27d36300 b922c77e); do
  d=$(mktemp -d)
  git archive "$rev" apps/admin | tar -xC "$d"
  cp "$f" "$d/$f"
  ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
  node --test --test-name-pattern='manual renewal rechecks' "$d/$f" || echo "exit=$?"
done
(cd apps/admin && node_modules/.bin/tsc -b --pretty false && node --test tests/subscription-change.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
```

### 11.46 S04.3 續約計費週期

Owner 核對 UC-04-D 步驟 2、3。共同基底 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6，舊版 a6f63d8e480df7f2e6dc8d375c0602e738c64145，實作 b261b385cf2eec696edbafa38a4f96cc9069212b，回歸版 284bd4351bbbd81f61b4de319ce90fe4e74bcc16，dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480。Node 22.23.5。沒有變更 API、事件、角色或 migration。

| 情境與原始碼 | 驗證 | 限制 |
|---|---|---|
| api/build_contracts.py 的 ServiceSelection 接受 one_time。M02 service.py 的 _contract_actions 可提供變更操作，但 create_contract_amendment 只接受 month、year。apps/admin/src/features/contracts_entitlements/renewalInstruction.ts 的 renewalBillingLabel、matchesManualRenewal 及 ContractChangePanel.tsx 只開放單項月繳、年繳直接續約。apps/admin/src/screens/onboarding.tsx 的 ContractCase.change 在確認金額前列出週期。 | apps/admin/tests/subscription-change.test.mjs 掛載 ContractScreen，合成 HTTP。舊版一次性服務出現確認，月繳與年繳確認均只列金額，3 敗退出 1。實作版 3 過退出 0，一次性無確認、無 POST、可填單約終止，月繳與年繳核實確認文字及送出內容。 | 未啟動網站或實際扣款。 |
| 多服務自動續訂意願 | 實作版兩檔 117 過 3 敗退出 1，三例等待不適用的手動續約按鈕。改等意願選項，保留原命令與權限斷言。回歸版與 dev 合成樹 08cb6e57f4bc0a105cfd6c6aea9f00ecdf3fe894 各 15 過退出 0。回歸版 tsc 及兩檔 120 過、0 跳過，退出 0。 | 合成樹只驗指定案例。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 尚未交審。§11.44 跨範圍接回仍待協調，#678 與 #665 均 OPEN。 | 待 PG16、Windows、1440×900、完整 CI、合併與驗收。 |

在回歸版根目錄執行以下命令。

```bash
set -eo pipefail
f=apps/admin/tests/subscription-change.test.mjs
for rev in a6f63d8e 284bd435 $(git merge-tree --write-tree 284bd435 b922c77e); do
  d=$(mktemp -d)
  git archive "$rev" apps/admin | tar -xC "$d"
  cp "$f" "$d/$f"
  ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
  pattern='UC-11 F-E04|renewal billing interval'
  if [ "$rev" = a6f63d8e ]; then pattern='renewal billing interval'; fi
  node --test --test-name-pattern="$pattern" "$d/$f" || echo "exit=$?"
done
(cd apps/admin && node_modules/.bin/tsc -b --pretty false && node --test tests/subscription-change.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
```

### 11.47 UC-04-D 先終止再部分退款，保留 500 元已認列沖回

Owner 續查 §11.44。共同基底 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6，dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480，前版 7a0bc6f224a6ccded7241242de985858fcbb019a，交接提案 fb3bc7ab66ba728df6c5972f9f6f180f793728b7。未更動產品、API、事件或 migration。

| 情境與依據 | 證據 | 接回限制 |
|---|---|---|
| #678 的 tests/modules/crm/test_ux5_attribution_crm_flows.py 正式 G14 以 desk.month_close 取當月認列。§11.44 的歷史示例另印 entries[0]["calculation"]["basis"] 得 TWD 156。M14 traceability.validate_refund_allocations 拒絕對原認列沖回 500。 | 合成樹的正式 G14 在 approve_and_send 預覽回 409 refund_allocation_exceeds_source，1 敗 21 未選，退出 1。歷史示例另試已認列 1、預收 499 與 C-E03，2 過 49 未選，退出 0。拆分僅供定位。 | 不修改財務餘額檢查。原曆月可認列金額隨日期變化，月底可重現。 |
| tests/modules/contracts_entitlements/handoff/attribution-ledger-g14.patch 僅在 G14 月結套用 #665 qa.test_ux_v4_finance.earned_refund_window 的四週合成期間，沿用 C-E03 作法。保留原 500 已認列、500 回呼、裁決、促成人、成功數、追調 ID 與淨成功數斷言。 | G14、相反順序 C-E03、五種日期的期間復原共 7 過 48 未選，退出 0。另驗兩例 40 天認列，2 過 127 未選，退出 0，#665 已含 0d7bdc7365cf11ba975e06502cb3aac5e9ed5154。 | #678 單獨缺該 helper。由 Supervisor 在 #665 與 #678 同時具備後協調套用，勿單套至 #678。僅提交提案，未修改他卡檔案。 |

Python 3.12.3，合成資料、TestClient 與假金流。沿用 §11.44 的 subscription_tests 及合成方式。A 為 be2847dcfece899f4e1ab2437b96e9521ffb378d，B 為 3646a6d92833a25365aa867e8599ab40a9a74f9a。B 的 merge-tree 退出 1，api/schema-index.json 重建，qa/test-catalog.json 仍待聯集。重跑時在提案版根目錄執行。

```bash
d=$(mktemp -d)
h=tests/modules/contracts_entitlements/handoff
p=$PWD/$h/attribution-ledger-g14.patch
a=$(git merge-tree --write-tree 7a0bc6f2 580fe6a5c5964ddc82082c5283398b519593c382)
b=$(git merge-tree --write-tree 7a0bc6f2 c1fe12e65abaefa108af65c4320450ae910574b8 | head -1)
git archive "$b" | tar -xC "$d"
git archive "$a" apps/api/src/modules/crm workers/tasks/crm tests/modules/crm apps/api/src/longhao_platform/synthetic_seed.py | tar -xC "$d"
cd "$d" || exit 1
for file in finance.patch ledger-inbox.diff ledger-renewal.diff renewal-regressions.patch attribution-dev16.patch; do git apply "$h/$file" || exit 1; done
python3 api/build_contracts.py
f=tests/modules/crm/test_ux5_attribution_crm_flows.py
o=tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py
subscription_tests "$f" -k g14
sed -n '175,484p' tests/modules/ownership_pool/ux5-attribution-subflow-behavior.md > gaps.py
sed '/^def test_g14_/,/^def test_g15_/s/earned=500/earned=1, unearned=499/' gaps.py > split.py
subscription_tests split.py "$o" -k 'g14 or c_e03'
git apply "$p" || exit 1
subscription_tests "$f" "$o" qa/test_ux_v4_finance.py -k 'g14 or c_e03 or earned_refund_window'
subscription_tests "$f" -x
subscription_tests tests/modules/ux5_subscription/test_ux5_subflow_behavior.py tests/modules/refund/test_ux5_refund_subflow_behavior.py -k 'uc04_d_n01_parallel or a_e03_a_disputed'
```

正式 CRM 歸屬測試整檔 22 過，退出 0。上述各組無跳過，各有一項 httpx 棄用警告。operational_acceptance_sha 與 ux_v5_acceptance_report 尚待跨卡接回、trace.patch、契約與案例聯集、PR 快檢及獨審、完整 CI、合併後 PG16、Windows 與 1440×900 繁中瀏覽器驗收。合成測試不代表外部提供者已通過。

### 11.48 S04.1 重查資料損壞後仍阻擋舊版草稿

Owner 自查。共同基底 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6，dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480，前版 c13bc48cf81a24648779f81c34ab19514407bcc5，修正 55efb234df41bcb66a7d3cb7f780b58b3ceaf1d2。Node v22.23.5、Vite 記憶體建置、JSDOM 掛載正式 ProgressPanel，僅以合成回應取代 HTTP。沿用 api/build_contracts.py 的 SubscriptionProgress，無 API、事件、RBAC、資料庫或 migration 異動。

| 觸發情境 | 原始碼與結果 | 驗證界線 |
|---|---|---|
| 已讀承接 v3，下一次缺 checks 或 JSON 截斷，再收到草稿 v2 | apps/admin/src/features/subscriptions/ProgressPanel.tsx 原先清空最後成功紀錄，v2 再開放客簽及放棄。修正後同來源保留時間與版本，拒絕 v2，只能重查，v4 可恢復 | screens/subscriptions.tsx 的身分與案件隔離、拒絕和查無資料分流仍有回歸 |
| 回應含空模型列、字串補正清單、非字串權益 ID、字串 can_revise 或缺 service_codes | 同檔 matchesApplication 在 LoadedProgress 掛載前擋下。前版三例拋出 TypeError，另兩例顯示操作。修後五例均可重查，無寫入 | 僅檢查本輪所涉欄位，未宣稱完整 schema 驗證 |
| 純文字 HTTP 403 | apps/admin/src/features/subscriptions/api.ts 的 request 原先遺失狀態。查詢保留拒絕狀態並清空摘要，命令沿用原錯誤流程 | 回歸逐筆檢查同案 GET，無寫入標頭或 body |
| operational_acceptance_sha、ux_v5_acceptance_report | §11.47 的跨卡接回仍待 Supervisor 協調。trace.patch 在修正版 git apply --check 退出 0，尚未套用 | 未鎖候選。完整 CI、PG16、Windows、1440×900 繁中實機及合併驗收待驗。未呼叫外部提供者 |

在修正版根目錄執行。前版定向 8 敗退出 1，修正版 tsc 退出 0、三檔 143 過退出 0，dev 合成樹 8719fc9cff6e48e8b294401018e0d0b5ffd7f286 單檔 21 過退出 0，均無跳過。

```bash
set -eo pipefail
f=tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs
for rev in c13bc48c $(git merge-tree --write-tree 55efb234 b922c77e); do
  d=$(mktemp -d)
  git archive "$rev" apps/admin | tar -xC "$d"
  mkdir -p "$d/$(dirname "$f")"
  cp "$f" "$d/$f"
  ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
  if [ "$rev" = c13bc48c ]; then
    node --test --test-name-pattern='refresh with' "$d/$f" || echo "exit=$?"
  else
    node --test "$d/$f"
  fi
done
git apply --check tests/modules/contracts_entitlements/handoff/trace.patch
(cd apps/admin && node_modules/.bin/tsc -b --pretty false && node --test tests/subscription-{change,states}.test.mjs "../../$f")
```

### 11.49 S04.1 重新查詢申辦時保留未查明的客簽

Owner 自查 UC-04-A/B。共同基底 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6，dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480，前版 85c05bb71d6d4b661b040ef998a9c89b623f7dd3，修正 bd3f9d7540f953665e3c08501610a1fe15bcdcdc、224829a31d19ce405f3efe62ea1955db16b821e5。沿用 SubscriptionProgress、get_customer_signature 與既有命令。無 API、事件、RBAC 或 migration 異動。

| 觸發情境 | 依據與修正 | 驗證及限制 |
|---|---|---|
| 客簽 POST 回應遺失，或原事件仍 pending，再按「重新查詢」 | apps/admin/src/features/subscriptions/ProgressPanel.tsx 在讀取期間卸載 LoadedProgress，先前遺失鎖定。改由 ProgressPanel 依資料來源和契約包版本保留。 | apps/admin/tests/subscription-change.test.mjs 舊版重現按鈕重新出現，修正後兩次重查均不開放，原事件 failed 後恢復，全程一筆 POST。 |
| 首讀 unknown，同版本重查只回 pending | 同一元件收到 unknown 也保留鎖定，沿用 M02 service.py 的 get_customer_signature 查原事件。 | 前版再次開放，修正後維持待查，verified 後正常顯示已驗證，零 POST。範圍限同一畫面內重查，未新增跨頁或瀏覽器重啟儲存。 |
| operational_acceptance_sha、ux_v5_acceptance_report | §11.47 跨卡接回仍待協調，trace.patch 僅檢查可套用。 | 未鎖候選，PG16、Windows、1440×900 繁中實機、完整 CI 及合併驗收待驗。 |

Node v22.23.5、JSDOM、Vite 記憶體建置正式畫面，以合成 HTTP 模擬回應。前版定向 2 過 2 敗退出 1，dev 合成樹 0af84c93530ca192fce9cceac7aee1299956f18b 定向 4 過退出 0，修正版套用檢查與 tsc 退出 0，三檔 144 過退出 0，均無跳過。

```bash
set -eo pipefail
for rev in 85c05bb7 $(git merge-tree --write-tree 224829a3 b922c77e); do
  d=$(mktemp -d)
  git archive "$rev" apps/admin | tar -xC "$d"
  git show 224829a3:apps/admin/tests/subscription-change.test.mjs > "$d/apps/admin/tests/subscription-change.test.mjs"
  ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
  node --test --test-name-pattern='customer signature' "$d/apps/admin/tests/subscription-change.test.mjs" || echo "exit=$?"
done
git apply --check tests/modules/contracts_entitlements/handoff/trace.patch
(cd apps/admin && node_modules/.bin/tsc -b --pretty false && node --test tests/subscription-{change,states}.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
```

### 11.50 UC-04-A E01 查詢原客簽期間建立新事件

Owner 自查 S04.1。共同基底 9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6，dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480，舊版 d09486009b1959097c11612598d391d0ad214160，修正 e809247ba00df33a47620e718094fa573fedbb3f。沿用 API、事件、RBAC 與資料表，無 migration。

| 情境 | 依據與修正 | 驗證及限制 |
|---|---|---|
| GET 查原事件時客戶剛建立簽署 | apps/api/src/modules/contracts_entitlements/service.py 的 get_customer_signature 先取 session，再經 signature_state 重讀。兩次讀取跨過 POST 時，ProgressPanel.matchesSignature 無法核對回應。改由 _session_state 依第一次取得的事件判斷，訂閱總覽共用相同逾期規則。 | test_ux5_subflow_behavior.py 的 one_session_snapshot 用真實 POST 前取得的快照重播第一次讀取，其後讀取走正式 repository。舊版 pending 搭配空事件，1 敗退出 1。修正後第一次 not_started，下一次 pending 且事件 ID 正確。含他人查詢、重簽拒絕、逾期與恢復共 4 過。 |
| operational_acceptance_sha、ux_v5_acceptance_report | §11.47 跨卡接回待協調，#678 580fe6a5 與 #665 c1fe12e6 仍開啟。trace.patch 僅檢查可套用。 | 未鎖候選。PG16、Windows、1440×900 繁中實機、完整 CI、合併及外部驗收待驗。 |

Python 3.12.3，TestClient、合成身分與假簽署商。首次三套合跑因 qa/conftest.py 遮蔽契約 fixture，收集錯誤 4 項。分行程重跑契約 84、訂閱 2、QA 21 均通過。連同定向 4 項共 111 過，無略過。dev 合成樹 07a8296be36ffbcda52b4f4f2fd0bd038e3e3352 另跑定向 4 過。各成功命令退出 0，TestClient 有 httpx 棄用警告。

```bash
set -eo pipefail
subscription_checks() {
  PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -c 'import sys,yaml,pytest;yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short "$@"
}
f=tests/modules/ux5_subscription/test_ux5_subflow_behavior.py
subscription_checks "$f" -k uc04_a_e01
for suite in tests/modules/contracts_entitlements tests/modules/subscriptions qa/test_ux_v5_subscriptions.py; do
  subscription_checks "$suite"
done
git apply --check tests/modules/contracts_entitlements/handoff/trace.patch
for rev in d0948600 $(git merge-tree --write-tree e809247b b922c77e); do
  d=$(mktemp -d)
  git archive "$rev" | tar -xC "$d"
  git show e809247b:"$f" > "$d/$f"
  if [ "$rev" = d0948600 ]; then
    (cd "$d" && subscription_checks "$f" -k one_session_snapshot) || echo "exit=$?"
  else
    (cd "$d" && subscription_checks "$f" -k uc04_a_e01)
  fi
done
```

### 11.51 UX5-SUBSCRIPTION 本輪交付差異表

本表更新 §8 的現況，保留歷史重現與命令。UX4 #71 `8b10394d6412afa239a148e10d076c04565c6c02`，設計 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2` 的 UC_04、S04_1–3。共同基底 `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6`，dev `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。原分支 codex2/ux5-subscription 的產品與測試截至 `ed4b3c5aa95c20066dbf59fad1a4e2b19ffe2018`，三份文件 `080500327e251e7c32b447bec8719c6de6364ed2`。#607 是舊 codex 分支，僅作歷史參照。

「原狀」按 §8 比較 UX4。「已符合」限該列行為，「已修」為作者修正。全部仍待同版獨審、CI 與實機驗收。P、Q、D、S、L 沿用 §8 的檔案鍵，P 的 a–d 對應 test_uc04_*。畫面 1、2、3 分別為 S04.1、S04.2、S04.3。

|步驟|畫面|原狀|本版判斷、動作及終態|依據|
|---|---|---|---|---|
|A-1|1|已符合|沿用方案、版本、評估與客簽核驗，未知查回已修|P a_e01、§11.49–50|
|A-2|1→2|需修改|已修，自動彙總，人工才查 get_company_acceptance_review|Q、D|
|A-3|1|需修改|已修，按契約決定收款條件，分列效力，核對原期發票|P a_n01、§11.10|
|A-4|1|已符合|在有效期按契約建權益，並行保留|P a_n01、d_n01|
|A-5|1|需修改|已修，僅當期組合回執可宣告可用，否則進 C|P review_r1、Q|
|B-1|1|需修改|已修，CaseList 按責任定位，限制資訊中性顯示|Q、D|
|B-2|2|缺|已修，退回列出項目與責任人，不可補正可不承接|AcceptanceWorkbench、D|
|B-3|2|缺|已修，預覽說明及原款去向，收款不能代替決定|D、P b_e02|
|B-4|1|需修改|已修原案補正重評與結案建退款評估，出款待接合|P b_e01、b_e02、§11.30|
|B-5|1|缺|已補會員查結果與其餘服務，缺主動通知|ProgressPanel、Q、D|
|C-1|1|已符合|內部有效與網站可用分列，禁止靠重簽或重扣恢復|P c_n01、S|
|C-2|1|需修改|已修，查原事件，未知排程續查|P c_e01、§11.13|
|C-3|1|需修改|已修，回補符合當期的回執，分存完成及回補時點|P c_n01_recovered、S|
|C-4|1|缺|已修，確認未執行且版本與效期重驗成功才恢復原命令|P c_n01_retry、§11.17|
|C-5|1|已符合|確認回執才顯示可用，補償交原案，不延長其他契約|P、S|
|D-1|3|需修改|已修，指定原契約及並行、取代或下期關係|ContractChangePanel、D|
|D-2|3|需修改|已修，核對本人同意、價金、週期及服務，改價重取同意|P review_r2、review_r3、§11.41–46|
|D-3|3|需修改|已修，核驗終止原件與生效日，到日才截止|P d_n01_future、§10.1|
|D-4|1|已符合|按期重算指定契約，保留其他來源權益|P d_n01|
|D-5|3|需修改|已修雙時間線，原退款獨立查回，G14 沖回待接合|P d_e02、§11.37–39、47|

|例外|畫面|本版差異及恢復邊界|證據|
|---|---|---|---|
|A-E01|1|已修，缺件或錯版阻擋成立，先查原客簽，核實新版才重評|P、D、§11.49–50|
|A-E02|1|已符合，等待起始，排程到期重驗一次|P、S|
|B-E01|2→1|已修，阻擋舊版，原案改選重估價格、適合度並重簽|P、D、§8.4|
|B-E02|2→1|已修先付與遲到款均留原款，只建一次評估，不新增應收。無契約出款待驗|P、§8.2|
|C-E01|1|已修，未知不重送，保留查詢安排。缺 OPS 升級接線|P、Q、§11.13|
|C-E02|1|已修，恢復前終止或逾期即停，保留原事件|P、S、§11.17|
|D-E01|3|已符合，可取消不同意的新價，原服務續行|P、D|
|D-E02|3|已修，待查不恢復服務，查明只動財務，拒絕案不遮蔽未結案|P、D、§11.37–39|
|D-E03|3|已修，列空窗或重疊天數，阻擋至重新確認正確期間|P、D、L|

|畫面與狀態|本版差異、欄位及可操作範圍|證據|
|---|---|---|
|S04.1 正常自動推進|已符合，九列列依據、時點、責任及下一步，客簽、承接、效力、收款、權益、開通各自判斷|ProgressPanel、D、L|
|S04.1 款項待查|已修，唯一交易交財會，多筆不猜、不開人工入帳|Q、D、§11.10|
|S04.1 簽署結果未知|已修，顯示事件與查詢時點，重查不解鎖重簽|§11.49–50|
|S04.1 前台未開通|已修，列原事件及查詢安排，當期回執待查不影響內部權益|S、Q、P|
|S04.1 資料載入錯誤|已修，保留最後成功時點，拒絕清摘要，壞資料禁止沿用草稿，可重查|§11.48|
|S04.2 待決定|已修，逐服務核對，缺評估阻擋，可具體退回|D、Q、§11.18|
|S04.2 客戶更新條件|已修，保留草稿，提示改版，重看再確認|D、P b_e01|
|S04.2 暫無合格容量|已修，無安排禁承接，延後須新同意。容量來源與最早日期待核定|D、§11.43|
|S04.2 無權限|需修改，待授權人由清單接手，財會不可替代。缺明確轉派命令|Q、D、§8.3|
|S04.3 等待客戶同意|已修，原服務續行，改價改日清舊同意，可取消新案|P、D、§11.42|
|S04.3 終止已生效，退款待查|已修，截止與退款並列，僅查原退款|D、§11.39|
|S04.3 續約尚未開始|已符合，分列新舊起訖，依期啟用|P、D、§11.46|
|S04.3 原契約仍並行|已修，列保留權益，讀取失敗可重查。缺待發內容來源|D、L、§10.1|

共用狀態沿用 Foundation。載入、空、失敗、錯誤、權限由清單與抽屜分辨，衝突保留草稿，處理中與未知鎖原操作，退回、恢復、終態分別見 B、C、D。KYC 與適合度維持原權限，無權不提供深連結。處理時限、查詢間隔、容量及對客文案仍待核定。LegendFlow 與原件供應商僅測替身。

#### 同輪退修與接合清單

|項目|作者回覆與邊界|舊版及修後證據|
|---|---|---|
|#598-1 終止誤收一般文件|已修，terminate_contract 核本人、租戶、契約與通知摘要|§10.1–2 A，八例 200 → 422，合法及重播保留|
|#598-2 舊退款誤判無案|已修，ContractCase 重讀原申辦，只有明確 null 才是無案|§10.2 F、§11.37–39，一次讀取 → 待查再確認|
|#598-3 未知換鍵重送|已修，commandReservation 共鎖，原人原鍵核摘要與版本，單分頁限制仍在|§10.2 F、§11.24–25，兩筆 → 一筆，後版已提供逐鍵查回|
|#598-4 權益 503 誤報空|已修，EntitlementImpact 保留不可確認，重查後分列|§10.2 F，兩處假空 → 可恢復|
|§11.47 G14|待接合，原月結 156 不足沖回 500，保留 409 上限。兩端到位後驗原認列 500、回呼 500、追調、成功數及淨額守恆|合成定位結果不計正式通過|
|§11.48 壞回應|已修，matchesApplication 阻擋舊操作及錯型別|c13bc48c 八敗 → 55efb234 三檔 143 過|
|§11.49 重查遺失客簽|已修，保留待查與原事件，拒絕重簽|85c05bb7 → bd3f9d75、224829a3，命令與結果見原節|
|§11.50 查詢跨新事件|已修，get_customer_signature 共用一次快照與 _session_state|d0948600 一敗 → e809247b 定向四過，歷史 111 過限作者證據|

#### 文件與跨卡交付

- [trace.patch](../contracts_entitlements/handoff/trace.patch) 來源 `f31728bd461c2a25acf581b158e4171589315956`，blob `c0aaaef84925c25dc5b54195d52e7aa865825053`。逐段核對三份起始 blob 與 patch index 相符，限 docs/modules 套用並反向檢查成功，再補上消費端限制。M02 命令對照 OpenAPI、RBAC 與 service.py 的 record_renewal_instruction，事件列對照 _emit 和 registry，UAT-M02-015 對照 get_contract、create_contract_amendment 與 test_renewal_instructions.py。M10、M14 各一列僅記 registry 的接收契約。
- UX5-UAT 尚缺 qa/traceability.csv 的 UC-11-F-E04 → M02 → UAT-M02-015（NOT_RUN），原 blob `e91b1ec5fd594abe154659f64182043bbedc8c80`，提案 `f07909fa461de10fb5f3ac80b862b9204420b4c8`。三操作 record_renewal_instruction、get_contract、list_customer_entitlements 對應 contract.contract、contract.contract_service、contract.entitlement。完整列見上述補丁末段。僅執行 `git apply --check --include='qa/traceability.csv' tests/modules/contracts_entitlements/handoff/trace.patch`，退出 0。CSV 與 handoff 原件相對 ed4b3c5a 均無差異。
- UX5-ATTRIBUTION-DEV-16 #678 `580fe6a5c5964ddc82082c5283398b519593c382` 負責 attribution-dev16.patch、renewal-regressions.patch。舊 attribution.patch 僅保留歷史。UX5-LEDGER #665 `c1fe12e65abaefa108af65c4320450ae910574b8` 依序處理 finance.patch、ledger-inbox.diff、ledger-renewal.diff。這兩個 head 的 CRM 與財務模組及 worker 均未找到本續訂事件字串。
- #665 的 qa/test_ux_v4_finance.py 有 earned_refund_window，#678 的 test_g14_a_partial_refund_after_termination_keeps_the_original_ruling 仍直接 month_close。dev 尚無該 helper。兩端正式合入後才核對 attribution-ledger-g14.patch，先查上游是否已涵蓋。原裁決 approved、促成人不變、成功 1、追調 ID 等於原退款、淨成功 0 與 500 元沖回均須保留，並與 C-E03 及財務來源餘額對帳。依 §11.47 正式路徑補驗，移除已取代的內部引用，不建雙讀。未對他卡套補丁。
- #684 `2d24d8892db2a7c31d044fce3899b69f085b7898` 尚未進上述 dev。待合入再 fetch，核候選狀態後普通 merge origin/dev。依當時正式樹重建契約、聯集案例並重跑受影響模組，避免混收 qa/conftest.py 與模組 fixture。原分支草稿保留全量差異，未鎖候選。新 head 快檢成功後交 Antigravity2 首輪列完全部問題，作者逐項回覆，同版核准後跑必要完整 CI。

#### 本輪檢查

在 08050032 啟動，後續僅更新本文件。使用 §11.50 的 subscription_checks 定義，每套獨立行程。TestClient、合成身分、假供應商與 JSDOM，無真實對外操作。TestClient 有 httpx 棄用警告。

|命令|結果|
|---|---|
|python3 scripts/validate_docs.py|退出 0，14 模組、322 操作、254 案、182 追溯列，CSV 缺列另列如上|
|python3 scripts/validate_contracts.py|退出 0，635 schema、77 事件、587 正向與 602 負向|
|subscription_checks tests/modules/contracts_entitlements|退出 0，84 過|
|subscription_checks tests/modules/subscriptions|退出 0，2 過|
|subscription_checks qa/test_ux_v5_subscriptions.py|退出 0，21 過|
|cd apps/admin && node_modules/.bin/tsc -b --pretty false && node --test tests/subscription-{change,states}.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs|退出 0，144 過，0 略過|
|subscription_checks tests/modules/ux5_subscription/test_ux5_subflow_behavior.py|退出 0，94 過，307.12 秒|

以下在 `2f8836b01424eb42a8e15eb9d0ec9dee3f6e76e4` 檢查。python3 scripts/check_contract_generator_parity.py 在暫存副本重建比對退出 0。python3 scripts/validate_sql.py 退出 0，14 檔 2819 句，未包含提案。另以 pglast.parse_sql 解析 database/proposals/ux-v5/subscriptions 下 subscription-persistence.sql 108 句、renewal-instructions.sql 38 句，退出 0。未新增或執行正式 migration，未驗 PG16 持久化、重啟及 RLS。

對上述 dev 做逐筆內容、唯一鍵與增量檢查，退出 0。操作 321 → 322、schema 634 → 635、事件 76 → 77、案例 253 → 254，增量各一。此結果不含尚未合入的跨卡版本。根目錄重現命令如下。

```bash
python3 - <<'PY'
import json,subprocess
for path,root,key in [('api/operation-catalog.json',None,'operation_id'),('api/schema-index.json','schemas',None),('events/registry.json',None,'event_type'),('qa/test-catalog.json','tests','id')]:
 def load(ref):
  d=json.loads(subprocess.check_output(['git','show',ref+':'+path]))
  rows=d[root] if root else d
  result={r[key] if key else r:r for r in rows}
  assert len(result)==len(rows)
  return result
 dev,head=map(load,['b922c77e','HEAD'])
 assert all(head[k]==v for k,v in dev.items())
 print(path,len(dev),len(head),sorted(head.keys()-dev.keys()))
PY
```

|待驗項|本輪狀態|必要證據|
|---|---|---|
|operational_acceptance_sha|缺，未交審或合併|正式合併 SHA 對應的營運實測與恢復收據|
|ux_v5_acceptance_report|缺，VM 未啟動服務、瀏覽器或容器|同版 PG16 正式儲存路徑、Windows、1440×900 繁中及 1280×800 的 L、權限拒絕、未知、重查與恢復證據。託管環境依 §8 的 subscription-layout.test.mjs 執行並記錄 SHA、run、job、原件與略過項|

歷次合成樹與舊候選的測試不作這兩項登錄。新一輪僅變更 docs/modules/M02-contracts_entitlements.md、M10-crm.md、M14-finance_control.md 及本交付文件。可用 `git diff --name-status 9cc5ed18...HEAD` 查整體交付路徑。

### 11.52 UC-04-D 生效前終止與 M11 缺序（未解）

#688 的 `3d1c8952f2d3218cbb2344e671030dec319f290a`，對照 dev `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。使用合成身分、記憶體儲存及既有 HTTP 測試，保留正式命令、outbox、派送與消費者。以下探測只讀取案例執行後的紀錄。

|觸發條件|實際結果|修復邊界與必要回歸|
|---|---|---|
|兩項服務承接後，付款及生效前即終止。M02 的 `terminate_contract` → `_land_termination`，正常 `SyntheticWorld.relay`。|兩項權益撤銷。M11 已記兩筆獨立的 `contract.service_ended`。contract 流只有序號 1 的 `contract.terminated`。M09、M10、M14 applied，M11 的 `M11EventConsumer._apply` 找不到服務期間而拋 NotFoundError，`_deliver` 記 failed，待重試 0。|完整訂閱仍無前一筆生效事件可補。須可稽核地接收合法終止且重放無副作用，不得虛構生效期間、建立歸屬或吞掉未知契約。|
|續訂授權、生效、撤回、終止依序為 1 至 4。前輪 dispatch 的 M02 outbox 探測刻意反向交付。|目前 registry 僅讓 M11 收到 2、4。順送皆 applied。反送 4 failed，2 applied，M11 的 terminated_at 仍空。|M11 須驗證並記錄 1、3 的序號與稽核，保留服務、歸屬及 outbox。缺序先 retry，補送後驗終止時間、重放及 PG16。|

第一列重現命令如下。原案例 1 過、93 未選，額外派送斷言得到 `['failed']`，整體退出 1。

```bash
PYTHONPATH=apps/api/src:. python3 - <<'PY'
import pytest
class Check:
    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self,item):
        yield
        w=item.funcargs["harness"].world
        print([(e["event_type"],e["sequence_no"]) for e in w.events if e["aggregate_type"]=="contract"])
        print([(d.event_type,d.target,d.status,d.code) for d in w.deliveries if d.event_type.startswith("contract.")])
        print("retries",len(w._retries))
        self.results=[d.status for d in w.deliveries if d.event_type=="contract.terminated" and d.target=="M11"]
check=Check()
result=pytest.main(["-qs","tests/modules/ux5_subscription/test_ux5_subflow_behavior.py","-k","two_service_termination_before_payment"],plugins=[check])
if result:
    raise SystemExit(result)
assert check.results==["applied"], check.results
PY
```

`PYTHONPATH=apps/api/src:. python3 -m pytest -q tests/modules/ownership_pool/test_consumer.py -k 'sequence_gap or terminated_event_for_unknown_contract'` 退出 1，1 敗、1 過、11 未選。序號 5 得 applied，預期 retry。部分訂閱令 `longhao_platform.event_ordering.is_sequence_gap` 放行。未知契約測試明確要求序號 1 拋 NotFoundError。其 fixture 與合法生效前終止都可在沒有服務期間時送來相同結構的事件。`api/build_contracts.py` 的終止 payload 沒有生效歷史欄位。不可只依序號 1 一律放行。

請 Supervisor 協調 M11 owner 及事件 steward 確認如何辨識合法生效前終止，保留未知契約負向測試。若變更 payload，須同步核對所有訂閱端的欄位驗證與歷史重放。M11 consumer、測試及模組文件目前不在本卡寫入範圍。此輪只補證據，沒有修改契約或 migration。§11.51 兩項合併版驗收均仍缺。

### 11.53 UC-04-B S04.2 結案後不得再次決定

原版 #688 `225e276f8ffb71d8266121b65b810f46dd9f47a8`，修正版 `671d2627bc89a764b9657faa8471b0d264305cf7`，共同基底 `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6`。設計同 §11.51。以下為本輪作者發現與修正，保留 §11.51 的退修與 §11.52 的未解項。

`AcceptanceWorkbench.canDecide` 已限制申辦狀態。直接呼叫 `POST /applications/{application_id}/company-acceptance` 時，原 `ContractsEntitlementsService.decide_company_acceptance` 只在承接分支查既有契約。M01 `withdraw_application` 不發申辦事件，原合成投影也可能保留撤回前的版本。沿用正式 HTTP、M01 與 M02 命令、記憶體交易、合成身分與假供應商。沒有呼叫外部網站或實際收付款。

|觸發|原版加本輪測試|修正版|
|---|---|---|
|已承接或已拒絕，再拒絕或退回條款補正|四例均收到 200，可覆寫申辦結論|在 M02 的 mutate 內對三種決定共用既有契約與終態檢查，均 409。原鍵拒絕重放仍回原決定|
|已拒絕再承接、已承接再承接|前者因方案不可用回 409，後者已擋|前者明確回 application_terminal，後者保留 contract_already_exists|
|已簽署再撤回，重讀決策抽屜並嘗試三種決定|三例讀到 customer_signed，停在讀取斷言，未推定舊版 POST 結果|M02 plugin 對已投影申辦透過 FakeApplicationSource.get 和 synthetic_projections.current_application_snapshot 重讀同租戶 M01 版本與狀態，抽屜讀到 withdrawn，三種命令均 409|
|已收款並拒絕，M01 尚未收到決定，改用新鍵承接|M02-004 未拋 ConflictError，退出 1|交易內查同租戶同申辦的拒絕紀錄，保留原退款工作，不建契約，不增加決定或 outbox|

Python 3.12.3、pytest 9.2.0。重現原版時在原碼上只加兩個測試檔的差異。首次試探的 customer_data 未指定欄位得到 422，已換成有效的 contract_terms，僅以下正式案例列入結果。

```bash
export PYTHONPATH=apps/api/src:.
f=tests/modules/ux5_subscription/test_ux5_subflow_behavior.py
python3 -m pytest -q tests/modules/contracts_entitlements/test_uat.py -k m02_004 --tb=short
python3 -m pytest -q "$f" -k closed_application_cannot --tb=short
```

原版分別 1 敗 33 未選、8 敗 1 過 94 未選，均退出 1。修正版分別 1 過 33 未選、9 過 94 未選，均退出 0。檢查決定、契約、權益、工作及 outbox 未變。重放仍須通過既有權限與版本檢查。

修正版回歸均退出 0。M02 84 過、subscriptions 2 過、UX4 5 過。其餘 UC-04 與 QA 分批 30、25、30、30 過，合計 115，連同上列九例共 124。M02-004 已含於 84。TestClient 的 httpx 棄用警告仍在。Node 22.23.5 的 DOM 測試 144 過、0 略過。契約驗證涵蓋 322 操作、635 schema、77 事件、587 正向與 602 負向，未改 API、事件或 migration。

```bash
export PYTHONPATH=apps/api/src:.
python3 -m pytest -q tests/modules/contracts_entitlements
python3 -m pytest -q tests/modules/subscriptions
python3 -m pytest -q qa/test_ux_v4_subscriptions.py --tb=short
64675
(cd apps/admin && node --test tests/subscription-{change,states}.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
python3 scripts/validate_contracts.py
git diff --check 225e276f 671d2627
```

§11.51 的 operational_acceptance_sha 和 ux_v5_acceptance_report 均缺。尚未驗跨模組並發撤回、正式持久化與 PG16 重啟、Windows 及 1440×900 繁中訂閱畫面。§11.52 的 M11 兩項仍須協調 owner 與事件 steward，未修改該模組。G14 的原 500 沖回、DEV-16 與 LEDGER 事件接合、主動通知仍待驗或未接合。

原版 [run 52211992213](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52211992213) 已結束，4 過 2 敗。job 161457813620 在 analytics G6/G9 的 source-case 收到 422，M10 訂閱清單不符，M11 缺序兩例失敗，qa/test_ux_v5_opportunity.py 自動續約一例及不續約四例失敗。job 161457814103 的 PG16 M11 重啟案例同樣預期 retry 卻收到 applied，45 過 1 敗。其餘工作為 UX5 UAT、退款兩個瀏覽器及診斷一個瀏覽器，均不替代訂閱畫面驗收。此 run 不涵蓋 671d2627。原版以 gh run view 52211992213 --json jobs,headSha,status,conclusion 及 gh api repos/ajoe734/longhao-advisory-ops-platform/actions/jobs/{job_id}/logs 核讀。

### 11.54 #688 同步 #684、#687 後的來源事件重放

舊版 `b5a9435c0292e41e038d9463be4de721de243624` 的 [run 52218780607](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52218780607) 已結束，四項成功、兩項失敗。job 161479535717、161479535852 重現 §11.53 末段各敗例。草稿無在跑候選，普通合併 dev `2a3368bcf5ddd06321de397378f39c1f663351a5` 得 `d86a0548a3b0c9dec2a39cb7b8397c351d156947`（下稱合併樹）。測試版 `cc440139061fd1edd035f1943b3c7951083a0d0f` 僅加 M02 重放回歸。未改產品、API、事件、migration、其他卡或共享入口。

|觸發／驗收|依據與位置|重現與本輪結果|版本、命令與退出碼|未解|
|---|---|---|---|---|
|G6/G9 source-case|analytics/test_ux5_remaining_product_gaps.py|舊版 422 → 1 過|合併樹 A，0|限原案例|
|M10 事件清單及收件|crm/test_crm_contract_worker_http.py:256，M10EventConsumer、M14EventConsumer 的 _validate_envelope|仍預期 22、實際 23。下方探測中兩端都拒收 1、3，均為 unsupported_event_type|合併樹 B，1。測試版探測|須接合兩端實際 dispatch 及 inbox，僅改數量不足|
|M11 缺序與未生效終止|ownership_pool/test_consumer.py:127、M11EventConsumer.consume、_apply|缺序仍 applied，未知契約拒絕通過。重跑 §11.52 原探測，兩服務終止主例過，M11 收序號 1 失敗 NotFoundError，零重試|合併樹 C，1 過 1 敗退出 1。§11.52 探測退出 1|保留未知契約拒絕及生效前合法終止的區別，PG16 未重跑|
|自動續約、登記不續約|qa/test_ux_v5_opportunity.py:366、1010|仍 5 敗 4 過。首例先取快照再直接寫 auto_renew，服務欄不相等。四例 automatic=True 得 contract_dates_conflict，預期 non_renewal_registered|合併樹 D，1|跨卡正式命令與日期判斷待接合|
|終止後再送原事件|test_renewal_instructions.py::test_contract_source_replay_after_publish_timeout、OutboxPublisher.run_once|合併樹原檔 26 過，新例 1 過，授權、生效、撤回、終止依序 1 至 4，逐筆符合 v1 schema 及原始 envelope，重跑無新發送|測試版 E，0|外部 bus 為 LocalEventBus，授權前置採本檔合成來源。未證明接收端成功|
|M11 反序與重送|下方正式來源探測，沿用 §11.52|順序 2、4 applied，再送均 duplicate。先送 4 得 NotFoundError，補 2 後終止時間空，人工再送 4 才登記，之後均 duplicate|測試版探測退出 1，預期首次反序 retry|M11 未訂閱 1、3。無歸屬政策的記憶庫僅驗契約期間，未驗歸屬及自動恢復|
|operational_acceptance_sha、ux_v5_acceptance_report|§11.51 差異表與 §11.52–53|兩者仍缺|無合併驗收 SHA|DEV-FIX-2B0E7D8C6C906E9E 尚 blocked。待正式移交、跨卡接合、PG16、Windows 1440×900 繁中訂閱畫面、新候選獨審與合併驗收。VM 未啟動服務|

分開執行各模組。首次混收因同名 conftest 的 SALES_A 匯入失敗退出 4，不計業務結果。E 的 M02 85 過、訂閱 SQLite 重啟 2 過、Node DOM 144 過，契約檢查 322 操作、635 schema、77 事件、587 正向、602 負向，均退出 0。TestClient 有 httpx 棄用警告。

```bash
export PYTHONPATH=apps/api/src:.
# A–D
python3 -m pytest -q --tb=short tests/modules/analytics/test_ux5_remaining_product_gaps.py -k g6_g9_historical_crm
python3 -m pytest -q --tb=short tests/modules/crm/test_crm_contract_worker_http.py -k consumer_applies_every
python3 -m pytest -q --tb=short tests/modules/ownership_pool/test_consumer.py -k "sequence_gap or terminated_event_for_unknown_contract"
python3 -m pytest -q --tb=short qa/test_ux_v5_opportunity.py -k 'test_f_n01 or test_l1_stop'
# E
python3 -m pytest -q --tb=short tests/modules/contracts_entitlements/test_renewal_instructions.py
python3 -m pytest -q tests/modules/contracts_entitlements --tb=short
python3 -m pytest -q tests/modules/subscriptions --tb=short
(cd apps/admin && node --test tests/subscription-{change,states}.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
python3 scripts/validate_contracts.py
```

跨模組探測直接用 M02 outbox，僅在本機合成環境呼叫消費者。M10、M14 輸出為診斷，最後斷言檢查 M11 首次反序結果。

```bash
LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONPATH=apps/api/src:. python3 - <<'PY'
import pytest
from modules.ownership_pool.repository import InMemoryRepository
from modules.ownership_pool.ports import FakeRestrictionPort
from workers.tasks.ownership_pool.consumer import M11EventConsumer
class Check:
    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self, item):
        yield
        m = item.funcargs["m02"]
        from longhao_platform.app import PlatformRuntime
        from longhao_platform.contracts import PlatformConfig
        from longhao_platform.synthetic_world import existing_world
        runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
        world = existing_world(runtime)
        for row in m["repository"].snapshot().outbox.values():
            if row.event_type != "contract.renewal_instruction_recorded":
                continue
            for target in ("M10", "M14"):
                consumer = world.modules[target].consumer
                try:
                    print(target, row.sequence_no, consumer.consume(row.envelope()))
                except Exception as exc:
                    print(target, row.sequence_no, type(exc).__name__, getattr(exc, "code", None))
        events = [e.envelope() for e in m["repository"].snapshot().outbox.values()
                  if e.event_type in ("contract.effective", "contract.terminated")]
        assert [e["sequence_no"] for e in events] == [2, 4]
        for indices in ((0,1,0,1), (1,0,1,0,1)):
            repo = InMemoryRepository()
            worker = M11EventConsumer(repo, FakeRestrictionPort(), clock=m["clock"])
            for i in indices:
                try:
                    result = worker.consume(events[i]).status
                except Exception as exc:
                    result = type(exc).__name__
                print(events[i]["sequence_no"], result, [w.terminated_at for w in repo.snapshot().contracts.values()])
                if indices[0] == 1 and not hasattr(self, "first"):
                    self.first = result
check = Check()
code = pytest.main(["-qs","tests/modules/contracts_entitlements/test_renewal_instructions.py","-k","contract_source_replay"], plugins=[check])
if code:
    raise SystemExit(code)
assert check.first == "retry", check.first
PY
```

### 11.57 UC-04-A、D 同一請求鍵啟用及終止，生效歷史對帳

#688 前版 `80a7441330ab311e29fb7ae030fd6a1d16050784` 的 [run 52226061048](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52226061048) 四過兩敗，已結束。PG16 job 161502830897 的 M11 test_every_commit_reads_back_identically_in_a_new_repository 預期 retry 卻得 applied。job 161502830937 另有 M10 清單、M11 缺序與重啟、商機五例。§11.55–56 在 #688 PR 本文。因 #678 直接影響 M10 收件與商機回歸，普通合併 dev `e387f25eb416adcd5584625d7ddde341617442c0` 得 `61dbcae4f3dbbef32ff7b3e3489368a3fca49230`。後續 #671 僅匹配驗收工具，未併入。

|觸發或驗收|正式依據與修正|結果與限制|
|---|---|---|
|兩項服務付款啟用後終止，兩命令共用 shared-01|M02 service.py 的 _run_command 依 tenant、actor、operation、key 去重，database/migrations/0001_domains.sql 的 core.outbox 卻要求 tenant、producer、key 唯一。_emit 改用 m02、aggregate_type、aggregate_id、sequence_no，保留續訂及預定截止的既有專用鍵。未改已儲存事件、HTTP 鍵或命令收據。|測試版 10 筆只有 8 鍵，修正版 10 筆 10 鍵。兩筆 active、兩筆 revoked，重送原終止命令 outbox 不變。記憶庫實測，未執行 PG。|
|128 字元合法命令鍵|原有權益後綴令事件鍵超過 v1 的 160 字元。涵蓋 _land_termination 立即及排程入口、評估、暫停、簽署及決定的 _emit 呼叫調整。|測試版 schema 拒絕，修正版啟用與終止案例全數事件通過正式 schema。未改 API、事件定義或 migration。|
|§11.52 合法生效前終止及生效後終止|test_ux5_subflow_behavior.py 的 _assert_termination_history 以 contract-operator 查 get_contract，對 M02 outbox 核對 tenant、contract、customer、version、terminated_at。|兩服務未付款終止時 effective_at 為空且無生效事件。並行增購終止時仍保留原生效時間，與唯一生效事件相符。兩例通過。|
|§11.52、56 消費端|沿用原探測，使用下方記憶庫環境及 CSafeLoader。兩個來源主例各 1 過，額外斷言各退出 1。|生效前終止 M11 failed / NotFoundError，重試 0。逆序 4 到 1 後三次 relay，M10、M14 對 3、1 ValidationError，2、4 持續 retry。M11 對 4 NotFoundError，僅套用 2。|
|operational_acceptance_sha、ux_v5_acceptance_report|均缺。未鎖候選。|仍需接合 M10、M11、M14、事件 steward，重驗 PG16、Windows 繁中 1440×900 訂閱畫面、獨審、CI 與合併驗收。未啟動 VM 服務。|

M11 仍須完整訂閱並驗證續訂事件，保留未知契約拒絕。可由 M02 對確切終止事件提供最小範圍的驗證結果供 M11 辨識未生效終止，須先協調授權及正式介面。config/rbac-matrix.csv 的 get_contract 不授予 M11 營運身分。Contract.for_read 可在到期時先呈現終止，不能單憑狀態當作 worker 已提交。不可用序號、請求鍵或代入營運身分放行。本輪未改消費端。

Python 3.12.3、pytest 9.2.0。測試版 `798949a24fb602692e41fb3ed4f981f5fd88a84e` 僅加第一組回歸，2 敗退出 1。修正版 `76cbc9606284b0c461fb0102e38b10c419adf891` 2 過，含於 M02 87 過。訂閱 2 過，Node 22.23.5 DOM 144 過無跳過，契約 322 操作、635 schema、77 事件、587 正向及 602 負向，均退出 0。新增對帳版 `f197bd2d3b88b983ec37af534b23534fef761025` 僅補最後一組測試，2 過退出 0。TestClient 有 httpx 棄用警告，合成身分與付款，不代表外部服務驗收。

```bash
export PYTHONPATH=apps/api/src:.
python3 -m pytest -q tests/modules/contracts_entitlements/test_renewal_instructions.py -k distinct_outbox --tb=short
python3 -m pytest -q tests/modules/contracts_entitlements --tb=short
export LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q tests/modules/subscriptions
(cd apps/admin && node --test tests/subscription-{change,states}.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
python3 scripts/validate_contracts.py
f=tests/modules/ux5_subscription/test_ux5_subflow_behavior.py
python3 -m pytest -q --tb=short "$f" -k 'termination or scheduled_cutoff or parallel_addon'
# §11.54 A–D 各自執行
python3 -c 'import sys,yaml,pytest;yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short "$f" -k 'two_service_termination_before_payment or parallel_addon'
git diff --check e387f25e f197bd2d
```

修正版終止及並行案例 18 過、85 未選，退出 0。§11.54 A 1 過退出 0，B 仍 23 對 22，1 敗退出 1。C 缺序 applied、未知契約拒絕，1 敗 1 過退出 1。D 自動續約一例及不續約四例失敗，5 敗 4 過退出 1。合併 #678 後，git apply --check tests/modules/contracts_entitlements/handoff/attribution-dev16.patch 退出 0，finance.patch 對本樹 finance_control/service.py 仍無法直接套用，須與 #665 協調。未將提案套入產品。

### 11.58 UC-04-D 已合併財務版與 M11 終止驗證提案

[草稿 #688](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/688) 前版 `55fbe5e1374459e5bfa0bdc119f36007e3af149a` 的 [run 52235340669](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52235340669) 已結束，4 過 2 敗。job 161532263098 在 PG16 的 test_every_commit_reads_back_identically_in_a_new_repository 得 applied，預期 retry。161532263199 同案、M11 缺序、M10 事件清單、商機五例共八敗。成功的瀏覽器工作是退款和診斷。

#665 已進 dev `64e71ab37992415c4fefa7ef52a0a13a6b97f50a`。普通合併得 `a4e81f251aaf1e8ce7e1d9ee6194d6f0f1451ae7`。synthetic_projections.py 保留 ApplicationSnapshot 與 OpenLedger，qa/test-catalog.json 兩側 ID 聯集 246 模組加 14 E2E。python3 api/build_contracts.py 重建 schema-index.json，修正 openapi.yaml 自動合併時三處錯指的 YAML 引用。未更動消費者、RBAC 或 migration。探測與提案版 `a7503a0d1477d6799b06527aeae6e6f9e5466c73`，下表「副本」只在隔離目錄套用提案。原差異表及未解項沿用 §11.51–57。

|觸發及正式路徑|合併樹|副本結果與接合邊界|
|---|---|---|
|§11.54 A–D，CRM、歸屬及商機|A 1 過，B 23 對 22 失敗，C 1 過 1 敗，D 4 過 5 敗。退出依序 0、1、1、1|B 1 過，M11 test_consumer 全檔 13 過，含未知契約拒絕、缺序等待。商機更新後以 F-E04 及 L1 篩選，9 過。皆退出 0。初次誤用 test_f_n01_or_no 未選案例退出 5，不計入。|
|contract_relay_probe.py，使用 §11.57 正式 M02 命令與 outbox，SyntheticWorld 逆序派送與三輪 relay|來源測試 1 過，探測退出 1。M10、M14 各拒 1、3，2、4 持續 retry。M11 只套用 2，4 NotFoundError|只接 CRM、財務時 §11.56 探測兩端已依序套用，M11 仍缺 4。加 ownership-renewal.patch 後新探測退出 0，三端皆套用 1–4，重送 duplicate，M11 終止時間與來源相同，四筆稽核無重複。|
|§11.52 生效前合法終止與曾生效並行契約|前版 M11 對前者 NotFoundError，§11.57 仍未解|副本兩案 2 過退出 0。M02 termination_before_effect 在綁定租戶內核對 outbox 原事件、契約版本、客戶與落地時間，僅回傳布林。改租戶、事件、版本、契約、序號、客戶及曾生效均拒絕。M11 無服務期間時僅憑此驗證記收件與稽核，重放無變化，沒有新增期間及歸屬。|
|operational_acceptance_sha、ux_v5_acceptance_report|均缺，未鎖候選|待 Supervisor 協調事件 steward 及 M10、M11、M14，重跑正式 PG16、訂閱 Windows 繁中 1440×900、獨審、CI、合併及驗收。|

ownership-renewal.patch 只供協調。api/build_contracts.py 提議 M11 完整訂閱 contract 流，v1 payload 不變。M11EventConsumer 使用 EventCatalog 驗證續訂與終止，續訂只記收件與稽核。驗證器只在合成組裝接線，未配置時仍拒絕未知契約。正式接合須確認 M11 接收續訂資料的權限、原事件保留期間、正式來源可用性和 PG 重啟，不能以營運角色讀取整份契約。財務 ledger_renewal_probe.py 退出 0，僅驗 SQL 綁定與讀回，未連 DB。未啟動 VM 服務或呼叫真實供應商。

Python 3.12.3、pytest 9.2.0、Node 22.23.5。合併樹按 §11.57 跑 M02 87 過、訂閱 2 過、DOM 144 過，契約 359 操作、703 schema、83 事件、656 正向及 669 負向，均退出 0。整輪使用 LONGHAO_DECISION_SQLITE_PATH=:memory:，Python 跨卡案例可用下方 run_cases 分開執行，TestClient 有 httpx 棄用警告。以下從探測版執行，副本已核對六份提案依序可套用及生成 registry 相同。

```bash
export PYTHONPATH=apps/api/src:. LONGHAO_DECISION_SQLITE_PATH=:memory:
h=tests/modules/contracts_entitlements/handoff
run_cases() {
  python3 -c 'import sys,yaml,pytest;yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short "$@"
}
python3 "$h/contract_relay_probe.py"  # 合併樹預期退出 1
d=$(mktemp -d)
git archive a7503a0d | tar -xC "$d"
cd "$d" || exit 1
for p in finance.patch ledger-inbox.diff ledger-renewal.diff renewal-regressions.patch attribution-dev16.patch ownership-renewal.patch; do
  git apply "$h/$p" || exit 1
done
python3 api/build_contracts.py
python3 "$h/ledger_renewal_probe.py"
python3 "$h/contract_relay_probe.py"
run_cases tests/modules/ownership_pool/test_consumer.py
run_cases tests/modules/crm/test_crm_contract_worker_http.py -k consumer_applies_every
run_cases qa/test_ux_v5_opportunity.py -k 'test_f_n01 or test_l1_stop or test_f_e04'
run_cases tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k 'two_service_termination_before_payment or parallel_addon'
```

合併樹另跑 run_cases tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k 'termination or scheduled_cutoff or parallel_addon'，18 過、85 未選，退出 0。

### 11.59 UC-04-D 生效前終止的 M02 來源核對與 M11 缺序復驗

#688 草稿基底 64e71ab37992415c4fefa7ef52a0a13a6b97f50a。舊版 aa77d2584749f5858aed1aed2d33a569214930f9 的 [run 52244645483](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52244645483) 3 過 3 敗。161561791625 中 ux5_subscription 103 過，CRM 2 敗、M11 2 敗、商機 5 敗。161561791225 的 PG16 唯一失敗為 M11 缺序。161561791821 在退款候選測試套用舊 patch 失敗，三個成功的瀏覽器工作僅涵蓋退款與診斷。dev 04403c090d633c0a865cdd1f23fa7d3928461351 僅變更 CI 與相關文件、測試，未同步。

本輪程式版 95ea6882c13750693873134d1bc336d02dfedfdc。apps/api/src/modules/contracts_entitlements/plugin.py 僅對 SyntheticWorld 綁定 verify_termination。termination_evidence.py 在單一 repository.read 比對租戶、原始 outbox 完整事件、契約與客戶、終止版本及時間、從未生效，僅回布林。未新增 HTTP、跨模組資料表存取、migration 或更動 v1 事件。tests/modules/contracts_entitlements/handoff/ownership-renewal.patch 已移除本輪落地部分，保留 M11、事件登錄和下游收件斷言供協調。

|觸發／驗收|原始碼與測試|舊版 → 本輪|命令與退出碼|未解|
|---|---|---|---|---|
|兩服務付款前終止、並行契約生效後終止|test_ux5_subflow_behavior.py 的 _assert_termination_history 和上述 M02 來源|舊版加本輪斷言兩例均缺介面。再套舊提案 M02 部分，陣列 event_id 觸發 TypeError。現兩例通過，含錯租戶、錯契約、錯客戶、版本、布林序號、錯來源拒絕|A 舊 1、舊提案只跑首例 1、本輪 0。B 89 過、C 18 過，均 0|未配置正式權限與持久來源，未授權營運角色讀取|
|M11 缺序|test_consumer.py:127、test_ux5_postgres_recovery.py:374，M11EventConsumer.consume|本輪 applied 而非 retry，隔離副本兩例過，pgserver PostgreSQL 16.2|D 分支 2 敗退出 1，副本 2 過退出 0|副本只驗這兩例，正式 M11 未接合|
|M10/M11/M14 逆序、G14|§11.58 探測與 §11.47 月結|分支 M10、M14 零套用，M11 只套用 2。副本三端皆補齊 1–4，兩項終止及 G14 通過|E 分支 1，副本 E、A、F 各 0|§11.54 商機五例、CRM 訂閱數與 G14 仍待跨卡接合，副本不計正式通過|
|退款 UAT|tests/modules/refund/ux5-refund-candidate.test.mjs 缺 pinned base 時套用 HEAD|分支 G 重現 finance.tsx:9 衝突，該檔與共同基底無差異|G 退出 1|請退款 owner 協調 shallow checkout 與提案版本|
|operational_acceptance_sha、ux_v5_acceptance_report|§11.51 差異表|均缺|無合併驗收 SHA|待正式跨卡接合、同版 CI、獨審、Windows 1440×900 繁中訂閱與合併驗收|

沿用 §11.58 的環境、h 與 run_cases。Python 3.12.3，pytest 9.2.0，TestClient 有 httpx 棄用警告。分支和隔離副本分開執行。

```bash
t=tests/modules/ux5_subscription/test_ux5_subflow_behavior.py
run_cases "$t" -k 'two_service_termination_before_payment or parallel_addon' # A
run_cases tests/modules/contracts_entitlements tests/modules/subscriptions # B
run_cases "$t" -k 'termination or scheduled_cutoff or parallel_addon' # C
run_cases tests/modules/ownership_pool/test_consumer.py tests/modules/ownership_pool/test_ux5_postgres_recovery.py -k 'sequence_gap or every_commit_reads' # D
python3 "$h/contract_relay_probe.py" # E
git apply --check --include='apps/admin/**' database/proposals/ux-v5/refund/refund-lifecycle.patch # G
d=$(mktemp -d)
git archive 95ea6882 | tar -xC "$d"
cd "$d" || exit 1
for p in finance.patch ledger-inbox.diff ledger-renewal.diff renewal-regressions.patch attribution-dev16.patch ownership-renewal.patch attribution-ledger-g14.patch; do
  git apply "$h/$p" || exit 1
done
python3 api/build_contracts.py
# 在副本重跑 E、D、A 後執行 F
run_cases tests/modules/crm/test_ux5_attribution_crm_flows.py -k g14_a_partial # F
```

### 11.60 UC-04-C 第 3、5 步 · S04.1 執行中服務未讀到另一實例的回補

分支與 dev 的共同基底 64e71ab37992415c4fefa7ef52a0a13a6b97f50a，觀察 dev 04403c090d633c0a865cdd1f23fa7d3928461351。前版 3189305caaeeb863bb97917d9c43d4d604cc31e8，本輪程式與測試 812d0d49b3e00baa5a7a3f3dd7715b0316069552。沿用 §11.51 差異表與 §11.59 未解項。

|觸發或驗收|原始碼依據與修改|舊版與修正結果|證據與限制|
|---|---|---|---|
|原開通未知，另一實例查得回執並提交，原 HTTP 服務仍顯示待查|apps/api/src/modules/subscriptions/http.py 的 get_progress、list_applications 呼叫 service.py 的 progress、applications。checkpoint.py 的 Checkpoint.snapshot 按租戶讀取已提交的 SQLite 資料，還原到獨立讀取副本，同頁共用一份訂閱資料，不覆寫寫入端|A 在前版加新測試退出 1，worker 已 acknowledged，GET 仍 unknown。本輪 A 退出 0，GET 已 acknowledged 且案件離開 technical 清單。B 退出 0，193 過、0 跳過，TestClient 的 httpx 棄用警告一則|tests/modules/subscriptions/test_restart.py 的 test_running_http_reader_sees_worker_confirmation。兩實例共用合成 M01、M02 與假 LegendFlow。HTTP 契約、事件與 migration 無變更，未驗正式 PG 與外站|
|跨卡接合|§11.59 七份提案及原修正邊界|前版 [快速檢查](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52253896619/job/161591346469) 訂閱 103 過，CRM 訂閱數、G14 退款預覽 409、M11 記憶庫與 PG 缺序共四敗，後四個工作跳過|未修改跨卡 consumer，仍待 Supervisor 協調。退款 shallow 衝突未重驗|
|operational_acceptance_sha、ux_v5_acceptance_report|兩者均缺|未鎖候選|待正式權限、持久化、跨卡接合、同版 CI、獨審、Windows 1440×900 繁中訂閱與合併驗收。VM 禁啟瀏覽器服務|

Python 3.12.3，pytest 9.2.0。使用 §11.58 的 export 與 run_cases。在前版隔離副本先從程式版取出上述 test_restart.py 再跑 A。

```bash
run_cases tests/modules/subscriptions/test_restart.py -k running_http_reader # A
run_cases tests/modules/contracts_entitlements tests/modules/subscriptions tests/modules/ux5_subscription # B
```

### 11.61 UC-04-A、D · 跨實例付款、承接與續約核對

共同基底 64e71ab37992415c4fefa7ef52a0a13a6b97f50a，觀察 dev 04403c090d633c0a865cdd1f23fa7d3928461351。前版 faf33cf08f14b75d99d2e5c2395cd4f453c78c69，程式 69784fe01096d92be2c6710695d9394349ceadb0，回歸版 1392e5f34d01b75442b114d310143914359ec57b。沿用 §11.51 差異表。未改 UI、HTTP、事件或 migration。

|觸發／驗收|來源與修改位置|前版 → 回歸版|限制|
|---|---|---|---|
|先啟動付款讀取端，另一實例才建立模型申辦|apps/api/src/longhao_platform/synthetic_projections.py 的 project_payment_condition 呼叫 apps/api/src/modules/subscriptions/service.py 的 matches_payment。改由 binding 讀取租戶已提交的選配|tests/modules/subscriptions/test_restart.py 的 running_payment，前版接受同客戶另一份契約的付款，修後僅本約付款通過|兩實例共用合成 SQLite、M01、M02、M14 與假網站。未模擬真實入帳|
|同條件下公司承接、續約|guard_terms、guard_renewal 和 _CatalogSales._application_available 改用 binding。M02 service.applications.get 提供 ApplicationSnapshot|running_decision 前版拒絕可承接選配，修後承接與續約皆允許，移除目錄後皆拒絕。69784fe0 首次測試直接傳 M01 物件造成誤敗，改用正式 M02 來源後重跑前後兩版|matching/synthetic.py、analytics/portfolio.py、publication/audience.py 仍直接讀 subscriptions.records 等欄位，跨實例更新待相應 owner 驗證，未改這三處|
|跨卡接合|§11.59 七份提案|[前版快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52264922969/job/161627511956) CRM 訂閱數、G14 退款預覽、M11 記憶庫及 PG 缺序四敗，後四工作跳過|待 M10、M11、M14 與事件 steward 接合，退款 shallow patch 衝突仍待 owner|
|operational_acceptance_sha、ux_v5_acceptance_report|均缺|未鎖候選|正式最小權限、持久化、同版快檢、獨審、完整 CI、Windows 1440×900 繁中與合併驗收待驗。VM 未啟動服務|

沿用 §11.58 的 export 和 run_cases。前版 git archive 副本僅覆入回歸版 test_restart.py 執行 A，退出 1，兩敗。B 包含 A，C 按收集順序輪流分四組。

```bash
run_cases tests/modules/subscriptions/test_restart.py -k 'running_payment or running_decision' # A
run_cases tests/modules/contracts_entitlements tests/modules/subscriptions tests/modules/catalog/test_ux5_catalog_sales.py # B
d=$(mktemp -d)
run_cases --collect-only tests/modules/ux5_subscription | grep '::' > "$d/list"
split -n r/4 "$d/list" "$d/group"
for file in "$d"/group*; do run_cases $(cat "$file"); done # C
```

回歸版 B 106 過，C 四組並行各 26、26、26、25 過，退出碼全為 0。共 209 過、0 跳過，各組一則 TestClient 的 httpx 棄用警告。

### 11.62 UC-04-C · 恢復開通命令與重播的員工權限

#688 共同基底 64e71ab37992415c4fefa7ef52a0a13a6b97f50a，dev 04403c090d633c0a865cdd1f23fa7d3928461351。舊版 6a858abe5bd0be71607f00d5a07421c732dc2751，程式與測試 6adb2cbf8920abfa682c131ad7bfb3d30e1cd847。沿用 §11.51 差異表與 §11.58 的 export、run_cases。未改畫面、事件、API、migration 或 RBAC。

|觸發／驗收|依據與修改|重現與結果|限制|
|---|---|---|---|
|直接要求恢復開通，或撤權後以相同身分與鍵重播|api/openapi.yaml retry_subscription_activation、config/rbac-matrix.csv 與 subscriptions/http.py 原有限制。apps/api/src/modules/subscriptions/service.py 的 retry_activation 在讀取重播紀錄前檢查 M02 ActorContext 的 staff 與 contract_operator|tests/modules/subscriptions/test_restart.py 的 A 在舊版加該例後，company_acceptor 未被拒絕，1 敗退出 1。修後 A 1 過退出 0。首次操作及 SQLite 重啟後重播均拒絕非作業員及 customer、service、integration。合法作業員成功且重播後仍僅一筆恢復稽核|測試用合成身分、假網站。未發現原 HTTP 入口可繞過授權|
|開通及持久化回歸|tests/diagnostics/test_ux5_subscription_persistence.py 的 _LiveSync.retry 改用正式角色物件|B 6、C 12、D 12、E 24，共 54 過，均退出 0，無跳過。C、D 分別篩除 9、91 例。B–D 各一則 TestClient 棄用警告|E 使用隔離 PG 與提案 SQL，未部署正式持久化。OpenAPI 稽核名稱 m02.retry_subscription_activation 與既有服務 m02.retry_activation_sync 不一致，待契約 steward 核對|
|跨卡與 operational_acceptance_sha、ux_v5_acceptance_report|[前版快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52283377787/job/161688819078)|M10 訂閱數與 G14 預覽 409、M11 記憶庫及 PG 缺序共四敗，四項後續工作跳過|§11.59 依賴仍在，兩驗收均缺。待同版快檢、獨審、完整 CI、Windows 1440×900 繁中與合併驗收|

```bash
run_cases tests/modules/subscriptions/test_restart.py -k requires_operator # A
run_cases tests/modules/subscriptions # B
run_cases qa/test_ux_v5_subscriptions.py -k activation # C
run_cases tests/modules/ux5_subscription -k uc04_c # D
run_cases tests/diagnostics/test_ux5_subscription_persistence.py # E
```

### 11.63 UC-04-C · 恢復開通的稽核與同鍵異內容

#688 共同基底 64e71ab37992415c4fefa7ef52a0a13a6b97f50a，dev 04403c090d633c0a865cdd1f23fa7d3928461351。沿用 §11.51 差異表與 §11.58 的 export、run_cases。以下 SHA 均為本分支檢查點，未鎖候選。

|觸發或驗收|依據與修改位置|重現 → 修正|限制|
|---|---|---|---|
|S04.1 依公開稽核名稱查不到恢復紀錄|api/openapi.yaml 的 x-audit-action、contracts_entitlements/service.py 的 _audit 會加 m02 前綴。apps/api/src/modules/subscriptions/service.py 的 _audit_retry 改用 retry_subscription_activation，B、C、D 改核對發布名稱|acfc2f0ccf78a0861eb60649973c4b21e1221cdd 僅替換 tests/modules/subscriptions/test_restart.py 的稽核名稱，A 看見 0 筆，1 敗退出 1。4e500b5f6475fa7d34330bcda3bea1ee353f1a31 看見 1 筆，1 過退出 0|保留歷史稽核原名。未更改 OpenAPI、RBAC、事件或畫面|
|同鍵改原因、移除或改變事件|OpenAPI IdempotencyKey、docs/09-api-events.md 第 70 行要求異內容 409。subscriptions/http.py 傳入原因與可選事件。service.py 的 retry_activation 在權限檢查後比對 activation_retry_digest，送出前保存摘要，補登亦保存。checkpoint.py v2 讀 v1 保留原事件，缺摘要拒絕重播|ed04715887ef3b68f3708eb46a701e313056d402 的 F 改原因仍回 202，SQLite 重啟後也未拒絕，2 敗退出 1。1efd91ddfe38a40a11b0351a2f202ff8da6a63ae 的 F 2 過退出 0。同內容可重播，異內容 409，未增加外送與稽核|合成網站與 SQLite。v1 升級後無摘要須查原結果，舊版程式不能讀 v2。未驗外部網站|
|重啟與 PG|f2596a32364bdaa9b6e617daa6b298523f3715e7 的 B 加 v1 升級。database/proposals/ux-v5/subscriptions/ 的 subscription-persistence.sql 僅更新欄位註解，subscription-persistence-contract.md §2.3 修正舊提案只看申辦的說明。E 使用正式摘要函式|B 6、C 12、D 12、E 24，共 54 過，均退出 0，無跳過。C、D 分別篩除 9、91 例，B–D 各一則 TestClient 棄用警告|E 為隔離 PG 提案驗證，未部署 migration。正式 repository、最小權限、稽核與保留跨庫原子性待整合|
|跨卡與 operational_acceptance_sha、ux_v5_acceptance_report|[acfc2f0c 快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52301780411/job/161750200719)|M10 訂閱數、G14 退款預覽 409、M11 記憶庫及 PG 缺序四敗，後四工作跳過|§11.59 七提案接合與退款 shallow patch 未解。兩驗收均缺，待同版快檢、獨審、完整 CI、Windows 1440×900 繁中與合併驗收|

```bash
run_cases tests/modules/subscriptions/test_restart.py -k requires_operator # A
run_cases tests/modules/subscriptions # B
run_cases qa/test_ux_v5_subscriptions.py -k activation # C
run_cases tests/modules/ux5_subscription -k uc04_c # D
run_cases tests/diagnostics/test_ux5_subscription_persistence.py # E
run_cases tests/modules/subscriptions/test_restart.py qa/test_ux_v5_subscriptions.py -k 'lost_activation or bound_to_the_event' # F
```

### 11.64 UC-04-C-E01 首次查詢網站無回應時保存查詢計畫

#688 共同基底 64e71ab37992415c4fefa7ef52a0a13a6b97f50a。前版 c3d9e593298d52a818c1b71ab23650f2e421933a，重現版 4c6bfa102da41d78d3470d498e563813f85dab1d，修正版 d5f29636b89c1e7a0dcdc055ee87724028893f8d。沿用 §11.51 差異表、§11.58 的 export 和 run_cases，另設 PYTHONDONTWRITEBYTECODE=1。

|觸發／驗收|位置與邊界|重現 → 修正與命令|限制|
|---|---|---|---|
|S04.1 首次查詢逾時，無最近回答時間|apps/api/src/modules/subscriptions/service.py 的 sync_active 留下 pending。database/proposals/ux-v5/subscriptions/ 下 subscription-persistence.sql 與 subscription-persistence-contract.md §2.2 補存排程、到期升級及首次送出保留。tests/diagnostics/test_ux5_subscription_persistence.py 的 _LiveSync、_store、_load 使用服務狀態與提案表|A 舊版兩例 last_checked_at 非空限制失敗，退出 1。修正後 A 兩過，退出 0。B 含 A 與 test_pending_first_send_rechecks_contract_after_outage 共 27 過，退出 0。未答期間零外送、拒絕人工重送，恢復後回補零送或首次一送，禁止倒退及改寫送出時間，終止後拒絕保留|隔離 PG 套用 0001..0010 與提案。測試橋接不等於正式 repository，外送數來自合成 provider。未部署 migration，正式 CAS、提交後派送、授權與稽核原子性待接合|
|訂閱重啟、開通|未變更 API、事件、畫面或實際服務|C 18 過，9 篩除，0 跳過，退出 0，TestClient 棄用警告 1|未驗外部網站|
|operational_acceptance_sha、ux_v5_acceptance_report|[前版快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52322892366/job/161821856249)|M10 訂閱數、G14 退款預覽 409、M11 記憶庫和 PG 缺序四敗，後四工作跳過|§11.59 跨卡提案和退款 patch 待協調，未鎖候選。兩驗收均缺，待同版快檢、獨審、完整 CI、Windows 1440×900 繁中及合併驗收|

```bash
run_cases tests/diagnostics/test_ux5_subscription_persistence.py -k initial_lookup_outage # A
run_cases tests/diagnostics/test_ux5_subscription_persistence.py # B
run_cases tests/modules/subscriptions qa/test_ux_v5_subscriptions.py -k 'restart or activation' # C
```

### 11.65 UC-04-A 至 D · 續約收件、終止查證與開通並行復原

#688 草稿接手版 `ce712d233869b07ca19c2b5b6300dbdca4b1a1bc`，共同基底 `64e71ab37992415c4fefa7ef52a0a13a6b97f50a`，抓取的 dev `04403c090d633c0a865cdd1f23fa7d3928461351`。本輪程式檢查點 `04cc7df516bf62e7c2849182184b4d13370d27e4`，保留全部祖先。§11.51 的 UX4 逐步、九例外及十三畫面狀態差異表沿用，以下更新其判斷及未驗範圍。未改 API、事件登錄、RBAC、正式 migration、前端、#692 四檔或財務程式。§11.59 的七份提案保留歷史用途，請勿在本版整包套用。

#### 實跑入口

Python 3.12.3、pytest 9.2.0、Node 22.23.5。使用 §11.58 的 `export`、`h` 和 `run_cases`。各行獨立執行。CRM 與 ownership_pool 有同名 conftest，92ea116b 一次混收匯入失敗，退出 2，分開重跑如下。表中僅計實際執行的測試，-k 排除者不列為略過。TestClient 和 telemetry 有棄用警告。

```bash
run_cases tests/modules/crm/test_crm_contract_worker_http.py tests/modules/ownership_pool/{test_consumer,test_ux5_postgres_recovery}.py -k 'officially_registered or sequence_gap_is or every_commit_reads' -rs # A 舊版
run_cases tests/modules/crm/test_crm_contract_worker_http.py -k officially_registered # B
run_cases tests/modules/ownership_pool/{test_consumer,test_ux5_postgres_recovery}.py -k 'sequence_gap_is or every_commit_reads' # C
run_cases tests/modules/crm/{test_crm_contract_worker_http,test_ux5_renewal_inbox,test_ux5_renewal_instruction,test_ux5_renewal_refresh,test_ux5_paid_renewal}.py # D
run_cases tests/modules/ownership_pool/{test_consumer,test_ux5_postgres_recovery}.py -k 'test_consumer or every_commit_reads or gap_filled or host_verifies' # E
run_cases tests/modules/ownership_pool # F
run_cases tests/modules/crm tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py # G
python3 "$h/contract_relay_probe.py" # H
run_cases tests/diagnostics/test_ux5_subscription_persistence.py # I
run_cases tests/diagnostics/test_ux5_subscription_persistence.py -k competing_activation_workers # J
run_cases tests/modules/contracts_entitlements tests/modules/subscriptions # K
run_cases tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k 'two_service_termination_before_payment or parallel_addon' # L
run_cases tests/modules/ux5_subscription qa/test_ux_v5_subscriptions.py # M
(cd apps/admin && node --test tests/subscription-{change,states}.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs) # N
python3 scripts/validate_contracts.py # O
run_cases tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k f_e04 # P
run_cases tests/modules/ownership_pool/{test_consumer,test_ux5_postgres_recovery}.py # Q
node --check apps/admin/tests/subscription-layout.test.mjs # R
```

|觸發與正式入口|重現與修正結果|範圍與交接|
|---|---|---|
|CRM 訂閱清單、M11 記憶體與 PG 跳序|ce712d23 A 退出 1，3 敗。CRM 實際 23 種卻斷言 22，兩個 M11 均 applied 而非 retry。280698aa B 1 過、C 2 過，均退出 0|CRM 逐一載入登錄例，使用各自的 repository 排除同號事件被忽略，逐筆確認重播。M11 直接收件與共享路由分開核對。|
|D-2、D-4 續約意願、已付款待啟用、不續約與終止|1d88f07f D 84 過，退出 0。workers/tasks/crm/consumer.py 的 M10EventConsumer 用 EventCatalog 取代手寫欄位與舊驗證器。通知只觸發重查，crm/synthetic_sources.py 依原期、服務鏈和各張發票重讀，source_policy.py 保留原 positional 欄位。service.py 與 ux_sources.py 共用結案寫入。|未明款、分期、客訴或其他權益不當成拒絕。明確拒絕只結束符合條件的續約商機，保留當期權益。CRM 驗證用合成來源，M14 正式收件待 LEDGER。|
|A-4、D-3 生效前終止、錯租戶與缺序|4da98cfc F 275 過。6a1614d8 E 17 過。280698aa L 2 過，均退出 0。M11EventConsumer 以既有收件、稽核交易記錄續約。逆序 3、2、1 後重啟回補 2、3，重播無副作用。未知契約無證據仍拒絕。|M11Host.consumer_for 驗證 host 與來源租戶。M02 termination_evidence.py 的 PostgresTerminationEvidence 以 longhao_m02 唯讀查自身契約與原始 outbox。比對版本、客戶、完整信封、摘要、未曾生效，終止時間取不可變事件。只回布林，不將權利義務終了日當終止日。M11 測試使用獨立來源替身，M02 本身用 PG 驗證，正式 host 接線待 MATCH。|
|C-2 至 C-5 送出前保留、首次查無回應、跨實例回補|25d23bf5 首跑一敗為例外訊息比對錯誤，改比錯誤碼。8f3e9a92 I 29 過。6a1614d8 I 31 過。280698aa I 30 過 1 敗，兩實例同時插入可能先碰主鍵，指定權益集合的衝突處理未涵蓋主鍵。04cc7df5 改用所有唯一鍵的衝突結果，I 31 過，退出 0。|Subscriptions.sync_active(repository=...) 直接呼叫 PostgresActivationRepository。首送前提交保留，版本衝突清除未提交快取，回執提交後通知。拒絕跨租戶、舊版覆寫及同時送出。測試以固定 M01/M02 權益、合成網站回應，沒有真實網站回執。|
|資料庫邊界|I 使用 PG16、0001–0010 與 subscription-persistence.sql 提案，另有定價共存測試。Q 使用正式 M11 PostgresRepository、0001–0010 與 M11 reason code 及 attribution 的 ownership-pool-persistence.sql 提案。|已移除測試自建的開通寫入與讀回 SQL。人工重送的收據、申辦綁定、稽核及部分歷史資料仍由 fixture 建立。正式 migration、人工重送交易與 HTTP 生產組裝未驗收。開通 repository 未取代合成 SQLite。|
|跨卡與退款|4da98cfc G 309 過 2 敗，退出 1。G14 預覽 409 refund_allocation_exceeds_source，F-E04 是 M14 拒收續約。04cc7df5 P 1 過 1 敗，明確終止成功，不續約仍卡 M14。|#692 未合併，保留 409 上限。合併後普通 merge origin/dev，再跑 G14 與退款候選測試。LEDGER 須裁決 M14 收件、付款反例及財務持久化。|
|契約及事件轉送|6a1614d8 O 退出 0，359 操作、703 schema、83 事件，656 正向與 669 負向。1d88f07f H 的來源測試 1 過，轉送斷言退出 1。M10 依序套用 1–4，M11 與 M14 均零套用。|MATCH 需在既有產生器將 M11 加入 contract.renewal_instruction_recorded 並再生登錄。現 M11 只收到 4、2，均等待 1、3。M14 收到 1、3 卻回 ValidationError。待兩側接合重跑 H，不能將直接收件測試計為端到端成功。|
|訂閱與所有權回歸|280698aa K 93 過。04cc7df5 J 獨立重跑三次各 1 過，Q 36 過，均退出 0。|M11 在兩實例間驗證重播與租戶隔離。來源未配置仍拒絕未知契約。重跑數不加總為新增案例。|
|S04.1 至 S04.3|4da98cfc N 144 過 0 略過。04cc7df5 R 語法退出 0。|DOM 驗證沿用原畫面及 Foundation。S04.1 簽署、承接、效力、收款、權益、開通分列，保留款項與簽署未知、失敗重查。S04.2 更新條件保留草稿，容量不足或無權限不得承接。S04.3 同意、未到期、並行及退款待查分列。尚缺實機原件。|
|待接合業務項|§11.51 B-4、B-5、C-E01、S04.2、S04.3|未驗無契約出款、主動通知、OPS 升級、容量權威來源與最早日期、明確轉派命令及待發內容來源。現有待授權人清單未提供轉派命令，不能私增共享契約或由財會代辦。LegendFlow 只測合成網站，外部可用性待供應端驗證。|
|operational_acceptance_sha、ux_v5_acceptance_report|兩者均缺|仍為草稿，待 #692、MATCH 與 LEDGER 接合後重新驗證，快檢通過才鎖候選交 Antigravity2 獨審。核准後同 SHA 完整 CI、合併、受控 Windows 1440×900 繁中行為與原生登錄未完成。VM 未啟動產品、瀏覽器伺服器或容器。|

#### 跨模組呼叫端複驗

- 04cc7df5 的 `run_cases tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py` 43 過 45 敗，退出 1。generated_batch 只建立權益與契約，缺少權益指向的 ContractService，來源無法證明續約期，因此沒有產生 S05 商機。02de52a2a92bb0f6e43bbddf3db48d008c6bee68 補原期服務資料，保留全部斷言及來源規則，同命令 88 過，退出 0。
- 04cc7df5 的 `run_cases tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py -k termin` 1 過，`run_cases tests/modules/legendflow_delivery/test_ux5_delivery_subflow_behavior.py -k termin` 3 過，均退出 0。僅驗終止權益隔離和合成投遞，未連外。
- 同版 `run_cases tests/modules/refund/test_ux5_refund_subflow_behavior.py -k termin` 1 xfail，未計通過。02de52a2 加 `--runxfail` 確認 G2 一敗，退出 1。M02 的 refund_review 為 pending，/finance/refunds、/finance/reconciliation-items、/finance/period-closes 均零筆。交 LEDGER 與退款流程接合。這是終止後財務清單探測，#692 後的退款候選測試仍待跑。
- 25d23bf53624566af0feea62023c26a27e6c6c36 啟動的 M 於 748.98 秒完成，124 過、零失敗、零略過，退出 0。涵蓋 UC-04-A 至 D 及 S04.1–3 合成 API 的權限、狀態未知與恢復。執行期間本工作樹另有後續提交，此數只作本機回歸，仍須在最後候選固定 SHA 上重驗。草稿推送衍生的快速檢查不計入本表。

### 11.66 UC-04-B · S04.2 延後起始已過與重新取得同意

接手 #688 草稿 `e17f08613569361fd11dd29ec28e69a6d33d6ab7`，共同基底及 origin/dev 同 §11.65。程式與案例 `c9f945fd251f7773992fb373e2b7f77ecc8c2f2b`。原稿 S04_2 暫無合格容量要求客戶接受新期間。M02 service.py 已對 later_start 要求 intended_effective_at 晚於伺服器現在時間，並查同意人、客簽與日期。onboarding.tsx 沿用原版本與冪等鍵送件。本次只修 apps/admin/src/features/contracts_entitlements/AcceptanceWorkbench.tsx，沒有改 API、權限、資料庫或事件。

- apps/admin/tests/subscription-change.test.mjs 在舊版加入過去日期與格式正確的 UUID 後，按鈕仍可送出，首行命令 1 敗，退出 1。新版在輸入時阻擋，若畫面開啟期間已到約定時刻，送出時也攔下並清除舊證據。測試先前誤調 Node 時鐘而未改到 JSDOM，退出 1，改在實際視窗調時，驗證零 POST。重新約定及更換證據後只有一筆 POST，臺北 2099-02-02 09:00 對應 01:00Z。畫面使用裝置時間，後端仍獨立驗證。已確認容量留空仍以承接時為準。
- 以下依序 1 過、144 過零略過（含首例）、型別檢查通過、1 過 102 未選，均退出 0。末行沿用 §11.58 環境及函式，有 TestClient 棄用警告。DOM 代替外部 HTTP 回應，後端另以合成申辦驗證。

```bash
(cd apps/admin && node --test --test-name-pattern='without capacity' tests/subscription-change.test.mjs)
(cd apps/admin && node --test tests/subscription-{change,states}.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
(cd apps/admin && node_modules/.bin/tsc -b)
run_cases tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k without_capacity
```

§11.65 其餘未解項保留，包括容量權威來源、最早安排、轉派、MATCH、LEDGER 與 #692 接合。尚無 Windows 1440×900 實機證據、operational_acceptance_sha 或 ux_v5_acceptance_report。此版為檢查點，未交審。

### 11.67 UC-04-C · S04.1 原事件重送與回補紀錄

#688 草稿前版 `642959fc18abfd6a51034dbb078ca8d05a9f3788`，與 origin/dev `04403c090d633c0a865cdd1f23fa7d3928461351` 共同基底 `64e71ab37992415c4fefa7ef52a0a13a6b97f50a`。修正及案例 `85bc2bcbdac1ef8b2d78a96d7d0e24ebb1ff37ef`。依 UC_04 C-2 至 C-5 及 S04_1 唯讀依據，核對 apps/api/src/modules/subscriptions/service.py 的 retry_activation、_record_confirmation、_activation 與 apps/admin/src/features/subscriptions/api.ts 的 Progress.legendflow。最近重送時間 retried_at 為職員欄位，不代表來源已執行。

|觸發與修改位置|舊版重現與修正結果|範圍|
|---|---|---|
|apps/admin/src/features/subscriptions/ProgressPanel.tsx 的 conditions 未呈現最近重送時點，收到回執後 ActivationNotice 不再顯示原事件|apps/admin/tests/subscription-states.test.mjs 首行案例加到前版，待查時缺最近重送，1 敗退出 1。修正後 1 過。待查保留原事件與下次查詢，回補後職員可核對事件、最近重送、來源回執與本地回補。會員即使收到多餘欄位也不顯示內部事件、重送與回補時間。|DOM 僅替代 HTTP 回應。沿用既有 API，未更改重送權限、命令、契約、事件或 migration。|
|回歸|以下四行在修正版均退出 0，依序 1 過、145 過含首例且零略過、型別檢查通過、12 過 91 未選及 TestClient 棄用警告。末行沿用 §11.58 環境及函式。|後端使用合成供應商，含無權限、重送後仍未知、已終止、查回及重播。|

```bash
(cd apps/admin && node --test --test-name-pattern='activation retry history' tests/subscription-states.test.mjs)
(cd apps/admin && node --test tests/subscription-{change,states}.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)
(cd apps/admin && node_modules/.bin/tsc -b)
run_cases tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k uc04_c_
```

§11.51、11.65–66 未解項保留。故障升級仍只有提示，未接 OPS 通知。#692 尚未合併。無 Windows 繁中 1440×900、operational_acceptance_sha 或 ux_v5_acceptance_report。前版 run 52365767644 不計入本版，未鎖候選。

### 11.68 UC-04-A 原簽署查回及 #692 退款接合

#688 草稿原版 `5b0fa20066d8f593f1371cfa4e48d6a0d7f86c80`，原共同基底見 §11.67。#692 已合併，普通 merge origin/dev `640649903569935fa3451967f363dddb0c3f2010` 得 `42c5aee9ab34c931f32258d9ab462d69bd02a6eb`，無衝突。客簽修正與案例 `2855e9667185043955b76960eb2d0e9d4664766f`。以下沿用 §11.58 的環境與 run_cases。

```bash
run_cases tests/modules/crm/test_ux5_attribution_{crm_flows,refund_periods}.py -k 'g14 or c_e03 or refund_periods' # A
node --test tests/modules/refund/ux5-refund-candidate.test.mjs # B
run_cases tests/modules/refund/test_ux5_refund_candidate.py # C
python3 tests/modules/contracts_entitlements/handoff/contract_relay_probe.py # D
run_cases tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k f_e04 # E
(cd apps/admin && node --test --test-name-pattern='known signature cannot' tests/subscription-change.test.mjs) # F
(cd apps/admin && node_modules/.bin/tsc -b) # G
(cd apps/admin && node --test tests/subscription-{change,states}.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs) # H
run_cases tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k 'e01_signature_lookup or e01_unknown_signature' # I
run_cases tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py -k c_e03 # J
python3 scripts/validate_contracts.py # K
```

|觸發情境與入口|重現、結果與退出碼|限制與下一步|
|---|---|---|
|G14 終止後沖回、C-E03 先退款再終止|§11.65 G14 預覽 409。42c5aee9 A 6 過 21 未選（含五例期間復原），2855e966 J 1 過 21 未選，均退出 0。沿用 #692 的 earned_refund_window，未放寬原認列上限。|合成期間與款項，G2 的財務清單及無契約出款仍待 LEDGER。|
|退款提案重建|42c5aee9 B 5 過、C 1 過，均退出 0。本機可讀固定基線 423b9079，臨時目錄驗證 patch、畫面與付款範圍。|未驗 hosted shallow 遠端下載或正式退款。|
|F-E04 及逆序投遞|42c5aee9 D 來源 1 過，轉送退出 1。M10 套用 1–4，M11 只收到 4、2，M14 拒收 3、1，兩者零套用。E 明確終止 1 過、不續約 1 敗、19 未選，退出 1。|api/build_contracts.py 的 contract.renewal_instruction_recorded 登錄仍只有 M10、M14。待 MATCH 與事件 steward 接 M11 路由及組裝，LEDGER 接 M14 收件及持久化，重跑 §11.65 G/H。|
|S04.1 簽署結果未知，重查進度變 pending 再查原件卻回 not_started|apps/admin/tests/subscription-change.test.mjs 的 F 加到 42c5aee9 後 1 敗退出 1，誤開建立客簽。修正 apps/admin/src/features/subscriptions/ProgressPanel.tsx 的 signatureHold 與 LoadedProgress，區分已有事件及僅請求失聯。F 1 過、G 通過，2855e966 H 147 過含 F、零略過，I 2 過 101 未選，均退出 0。|依 M02 service.py 的 _session_state、get_customer_signature、_settle_previous_signature 及 subscriptions/service.py 的 not_started 映射。同一畫面、身分與契約版本保持阻擋，確認逾期才重開。僅失聯且查無事件仍可恢復。DOM 替代 HTTP，後端合成 provider，部分 Python 測試有 TestClient 棄用警告。|
|契約相容性|2855e966 K 退出 0，14 模組、359 操作、703 schema、83 事件、656 正向及 669 負向。|本輪未改 API、事件、migration 或權限。契約檢查未覆蓋 D、E 的實際收件。|
|operational_acceptance_sha、ux_v5_acceptance_report|兩者均缺。原版 52367227754 為草稿自動快檢，不計新版。|保留 §11.51、11.65 未解項，包括容量與最早安排、轉派、主動通知及 OPS 升級、正式持久化和外部網站。待同版整合回歸、快檢、獨審、完整 CI、合併、Windows 繁中 1440×900 及原生驗收。|

### 11.69 S04.2 退回補正與不承接的理由

dev 基線 `640649903569935fa3451967f363dddb0c3f2010`，#688 草稿 `0cad6205b2e80b691e87e29a6e66f9e482744d03`，修正 `4ea66b8fc4e533c965bf6c5c9e187e8454410a44`。沿用 §11.65 的環境和 run_cases。

```bash
p=tests/modules/ux5_subscription/test_ux5_subflow_behavior.py
run_cases "$p" -k nonblank_reason --disable-warnings  # A，舊版加本節測試
run_cases "$p" -k 'nonblank_reason or a_return_that_needs_no_new_signature or a_signature_returned_for_signing_again' --disable-warnings  # B
run_cases "$p" -k uc04_b --disable-warnings  # C
run_cases tests/modules/contracts_entitlements --disable-warnings  # D
(cd apps/admin && node --test tests/subscription-{change,states}.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs)  # E
```

|觸發情境|正式依據與修正|重現與驗證|限制|
|---|---|---|---|
|UC-04-B 決定理由只有空格、Tab 與全形空白|S04_2 要求具體理由。AcceptanceWorkbench.submit 已檢查 trim。M02 http.py 交給 service.py 的 decide_company_acceptance，原本轉成字串後只驗長度。改在寫入前排除非字串與空白，保留原值及 80 字上限。|A 退出 1，2 敗、103 未選，兩種決定皆誤回 200。修正版 B 5 過、100 未選，含 A 的兩例均回 422，無決定及補正工作，同 ETag 補填後各僅存一筆。C 51 過、54 未選，D 87 過，E 147 過無跳過。B–E 均退出 0，B、C 各一則警告，重疊案例不累計。|CompanyAcceptanceRequest.reason_code 仍為必填字串，服務端拒絕純空白。0001_domains.sql 的 contract.acceptance_decision.safe_reason_code 為 text NOT NULL。未改 schema、migration、事件或權限。合成 HTTP 與 DOM，未驗真實網站。|
|operational_acceptance_sha、ux_v5_acceptance_report|兩者仍缺。保留 §11.51、§11.65、§11.68 未解項。|舊版 [快檢 52372599540](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52372599540) 不計新版。|待 M11 續約路由、M14 收件與持久化、同版回歸、快檢、獨審、完整 CI、合併及 Windows 繁中 1440×900 驗收。|

### 11.70 UC-04-A、B · S04.2 同版申辦的評估更新

dev 與共同基底 `640649903569935fa3451967f363dddb0c3f2010`，#688 前版 `6b97d1afa4f16226e98c5e0efc281b6772201fed` 的 [快檢 52386233371](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52386233371) 通過，四個完整工作跳過。修正 `98c09d57a652a94b7ce56d7ef084896330bbc53d`，含負向重載案例的測試版 `5ea970c459f0dd152bef453f535ce2043b9dd758`。

|觸發情境|依據與修改|結果及邊界|
|---|---|---|
|承接前重讀時，申辦版本仍為 7，適合度評估原件已換|M02 service.py 的 get_company_acceptance_review 分別查 applications.get 與 suitability.current。apps/admin/src/screens/onboarding.tsx 的 AcceptanceScreen.decide 原本把外部條件更新視為申辦升版。apps/admin/src/features/contracts_entitlements/acceptanceCommand.ts 的 reconcile 只在同一決定人重新讀取同案且版本相同時，額外解除送出前的 gatesOnly 標記。客簽、方案或申辦本身有異動仍須升版。|前版加 A 案例後退出 1，看到新評估仍無法再次確認。修正後未送出舊評估，保留理由，重載並手動確認後僅一筆 POST，If-Match 為原版本，使用新評估 ID。|
|POST 已回 412 或失去回應，重載同版也看到新評估|apps/admin/tests/subscription-change.test.mjs 實際渲染 AcceptanceWorkbench，替代 HTTP，檢查送出內容及按鈕。|B 3 過含 A，兩種已送出情境仍保留阻擋且無第二筆。C 編譯成功，D 148 過零略過。E 126 過一警告，使用合成來源。B–E 退出 0。未改 API、事件、權限或 migration。|
|operational_acceptance_sha、ux_v5_acceptance_report|兩者仍缺，保留 §11.51、11.65、11.68 未解項。|待 MATCH／事件 steward 協調 M11 路由與組裝、LEDGER 接 M14 F-E04 收件及持久化。待同版快檢、獨審、完整 CI、合併、Windows 繁中 1440×900 及外部驗證。|

以下 E 使用 §11.58 的環境及 run_cases。

```bash
(cd apps/admin && node --test --test-name-pattern='new assessment at' tests/subscription-change.test.mjs) # A
(cd apps/admin && node --test --test-name-pattern='new assessment at|^a changed case|^a lost response' tests/subscription-change.test.mjs) # B
(cd apps/admin && node_modules/.bin/tsc -b) # C
(cd apps/admin && node --test tests/subscription-{change,states}.test.mjs ../../tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs) # D
run_cases tests/modules/ux5_subscription qa/test_ux_v5_subscriptions.py --disable-warnings # E
```

### 11.71 UC-04-D 續約指示在 M11 的路由與 M14 隔離結果

#688 草稿，dev 基底 `640649903569935fa3451967f363dddb0c3f2010`，前版 `c6ef6df20456c51945cd05085496a477a5d706bf`，路由版 `fe479c4f56b09d3004bf8724e9d52f2077a82528`。沿用 §11.58 的環境與 run_cases，另加 --disable-warnings。使用合成身分，未啟動產品服務。

#### #711 協作邊界

兩檔接手時及本輪均無未提交修改。以下為 `git diff --numstat origin/dev c6ef6df2 --` 加對應路徑的結果。

|檔案與差異|保留用途|
|---|---|
|tests/modules/refund/test_ux5_refund_subflow_behavior.py +4 / −3|Desk.end 改用 termination_request 建立綁定客戶、契約、兩個時間與退款條件的終止原件。保留 #711 付款佈置。|
|tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py +124 / −10|B-E02 客訴已解決未結案時只移除續約操作。F-E04 分開不續約與明示終止，核對原件、拒絕稽核、版本、重放、收件、款項、原權益到期及終止在 tick 前即撤權。保留 G12。L709 精確清單仍只有 M10、M14，接合時須加 M11 applied，且保留 L707 零失敗與後續財務讀回。|

#### 重現與驗證

```bash
run_cases tests/modules/contracts_entitlements/test_renewal_instructions.py -k renewal_routed # A
python3 api/build_contracts.py && python3 scripts/validate_contracts.py # B
python3 "$h/contract_relay_probe.py" # C
run_cases tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k f_e04 # D
run_cases tests/modules/ownership_pool -rs # E
run_cases tests/modules/contracts_entitlements tests/modules/subscriptions -rs # F
```

|觸發情境|舊版與路由版、原始碼及限制|
|---|---|
|付款前授權，生效事件排在第二筆|前版加 A 退出 1，M11 收件為空。api/build_contracts.py 的 evt 補 M11，再生 events/registry.json。SyntheticWorld.relay 按登錄投遞，沿用 ownership_pool/plugin.py 的 _synthetic 與 workers/tasks/ownership_pool/consumer.py 的 M11EventConsumer。A 初測誤以為無政策也會分派，核對 _ensure_pool_baseline 後改驗無分派。A 1 過 29 未選，先收指示無期間，生效後才有正確客戶期間。B 退出 0，359 操作、703 schema、83 事件，656 正向及 669 負向。未改事件內容、權限或 migration。|
|C 逆序 4、3、2、1|前版 M11 只收到 4、2，零套用。路由版來源 1 過，M10、M11 依序套用 1–4，重播均 duplicate。另以同一 ReverseDelivery 掛入 contract_source_replay 單獨核對 probe.terminated 為真及 probe.audits 依序為指示、生效、指示、終止四筆，退出 0。C 整體退出 1，AssertionError: {'M10': [1, 2, 3, 4], 'M14': [], 'M11': [1, 2, 3, 4]}。M14 第 1、3 筆 failed/ValidationError，2、4 持續 retry/sequence_gap，生效和終止均受阻。|
|D F-E04|兩版各退出 1，明示終止 1 過，不續約 1 敗，19 未選。L707 world.failures 指向 M14，ValidationError: event type is not consumed by M14。未到達後續收件與到期斷言。M02 無法獨立合入，不交審。待 #711 合併後普通同步，重整既有 handoff/finance.patch，接同一收件與持久化路徑，重跑 C、D。|
|E、F 模組回歸|E 277 過，含 PG 16.2、重啟、缺序及跨租戶。F 94 過，含 A。各退出 0、一則警告，無跳過。PG 使用 §11.65 的測試組裝，未驗正式部署。|
|operational_acceptance_sha、ux_v5_acceptance_report|均缺。保留 §11.51、11.65、11.68 其餘未解項，UC-11-F 未通過。本輪無畫面變更，未執行瀏覽器或真實外部驗證。待同版獨審、完整 CI、合併及 1440×900 繁中驗收。|

### 11.73 UC-04-D 逆序與重播的收件證據

草稿 #688 基底 640649903569935fa3451967f363dddb0c3f2010，前版 7df6d43cddee4292f8e3760f438ca0ecea326d44，測試提交 42a299c350be289f128afc650a42b70c784f1fa6。沿用隔離提交 d82b9425b16f1c7a18d55038c60ca58e596f3f65 §11.72。未更改產品、事件契約、畫面或 migration。

原 tests/modules/contracts_entitlements/handoff/contract_relay_probe.py 的 ReverseDelivery 僅輸出先到的 4、3、2 的原因，並只核對最後一筆是否 duplicate。現在逐一檢查三個接收端先回 retry/sequence_gap、依序 applied 1–4、同事件及同接收端重送 duplicate，並從 SyntheticWorld.failures 核對這四個事件。保留 M11 截止期間與四筆稽核檢查。

從測試提交根目錄重跑，使用 §11.58 run_cases 及其環境。先在分支跑 C，再於隔離目錄套用 §11.72 七檔、M11 斷言與既有財務提案的其餘三檔。下列合併樹取自 git merge-tree --write-tree 7df6d43c 69042bb3，退出 1，唯一衝突在商機測試說明。#711 為 69042bb30e40da9ec57cec2dd67495cbe9141d49，含 origin/dev 287bdc8b1a5fb90ffef316f8f27e7a5f00068a04。

```bash
p=tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py
probe=$h/contract_relay_probe.py
check_relay() {
  python3 -c 'import yaml,runpy,sys;yaml.SafeLoader=yaml.CSafeLoader;runpy.run_path(sys.argv[1],run_name="__main__")' "$probe"
}
check_relay # C 分支預期退出 1
d=$(mktemp -d)
git archive ab7ad1f59be5581fd31369e4a034d952d19bb11c | tar -xC "$d"
git diff 7df6d43c d82b9425 -- . ':!tests/modules/ux5_subscription/ux5-subflow-behavior.md' > "$d/relay.patch"
cp "$probe" "$d/$probe"
cd "$d" || exit 1
sed -i '6d;8,10cThe remaining gap concerns M01. For the M14 payment
12d' "$p"
git apply --no-index relay.patch || exit 1
git apply --no-index --include='*/service.py' --include='*/consumer.py' --include='*/test_m14_contract_worker_http.py' "$h/finance.patch" || exit 1
check_relay # C 隔離
run_cases -rs tests/modules/finance_control tests/diagnostics/test_ux5_finance_control_persistence.py
run_cases -rs tests/modules/ownership_pool
run_cases -rs tests/modules/contracts_entitlements tests/modules/subscriptions tests/diagnostics/test_ux5_subscription_persistence.py
run_cases -rs tests/modules/ux5_subscription "$p"
```

本輪原始輸出位於工作樹 .artifacts/ux5-1127f9c2-regression/，目錄可能隨工作樹回收。隔離樹測試使用合成外部服務。

- red.log 分支 C 退出 1。來源 1 過、29 未選，M14EventConsumer 拒收 contract.renewal_instruction_recorded，錯誤為 ValidationError。before.log 是隔離版舊探針，green.log 是隔離版新探針，均退出 0，各 1 過、29 未選，三端逆序重送及 M11 稽核符合。
- suite.log 最初一次合跑退出 2，八項收集錯誤。多個 conftest 同名導致 M02 和 M14 讀到 M11 fixture。改依上列四個程序分開執行，未修改測試環境或跳過案例。
- finance_control.log 199 過，ownership_pool.log 277 過，contracts_entitlements.log 125 過，ux5_subscription.log 126 過。四組均退出 0，各一則警告，無略過。含 PostgreSQL 提案與重啟、F-E04 兩案。商機 test_gap_e_e03_the_member_cannot_withdraw_the_request_themselves 通過代表重現 M01 缺口。合計 727 過僅適用於上述組合。
- 保留 §11.71 未解項。#711 尚未合併，三檔仍待 Supervisor 協調單寫及範圍，未把財務提案帶入草稿。接合後須在實際分支重新驗證。未驗正式部署、外部服務及 1440×900 繁中瀏覽器。Antigravity2 獨審、同版 CI、合併、operational_acceptance_sha 和 ux_v5_acceptance_report 均待辦。

### 11.74 同步 CRM 診斷與 UC-04-D 逆序重送

草稿 #688，前版 1819c4adfcc785956f2c942dec95347eb50efd61 的 quick 52631168145/job/162869627295 已通過，M10 PG16 52631168166/job/162869626562 找不到測試檔，退出 4。普通合併 dev 287bdc8b1a5fb90ffef316f8f27e7a5f00068a04 得 68074e14b3dcef00521a85570c88a84ca99702ff，樹 db44d7b1b29287eced08fdaed58a1b2d6fd1c95c。合併取得整套 CRM 宿主提案、儲存 SQL、診斷與 workflow。本卡未修改 migration 或事件格式。

使用 §11.58 環境和 run_cases、§11.73 的 probe、check_relay 與 p。輸出在工作樹 .artifacts/ux5-68074e14/。以下為合併提交的本機檢查。

|項目|命令與結果|
|---|---|
|M10 測試入口|CANDIDATE_SHA=$(git rev-parse HEAD) python3 -m pytest -q -p no:cacheprovider --collect-only tests/diagnostics/test_ux5_crm_persistence.py 退出 0，crm_collect.log 收集 46 項，未執行 PG16。|
|契約相容|python3 scripts/validate_contracts.py 退出 0，validate.log 359 操作、703 schema、83 事件、656 正例及 669 負例。|
|S04 互動|node --test apps/admin/tests/subscription-{change,states}.test.mjs tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs 退出 0，ui.log 148 過，無略過。|
|申辦 QA|run_cases qa/test_ux_v5_subscriptions.py 退出 0，qa.log 21 過、無略過，1 則 TestClient 棄用警告。|
|UC-04-D|check_relay 退出 1，relay.log 來源 1 過，29 未選。workers/tasks/finance_control/consumer.py 的 M14EventConsumer._validate_envelope 在第 66 行拒收第 3、1 筆 contract.renewal_instruction_recorded，第 4、2 筆重試十次後仍有 sequence_gap。|

另以 git merge-tree --write-tree 68074e14 6c81f652b773ec62077f8b7bc5b0e1f0e6ca6d83 試接 #711，退出 1，樹 fdac31213e5d5093d4cf0c5e038c28f19cdff589。唯一衝突是 p 的開頭說明。沿用 §11.73 的隔離步驟，將 archive 的樹換成此樹。首次在工作樹下解包時 git apply 略過補丁，combined_relay.log 退出 1，中止該組，未採用其餘結果。重跑時在解包目錄執行 export GIT_CEILING_DIRECTORIES="$(dirname "$PWD")" 後才套兩份補丁，核對 M14 事件與 service.apply_renewal_instruction_recorded 接線。合成供應商，未接真實交易。

- green_relay.log 的 check_relay 退出 0，1 過、29 未選，M10、M14、M11 依序收件及重送通過。
- green_opportunity.log 的 run_cases "$p" -k 'b_e02 or f_e01 or f_e02 or f_e04' 退出 0，5 過、16 未選。
- memory_payments.log 的 run_cases tests/modules/finance_control/test_ux5_payment_collection.py -k 'not postgres' 退出 0，12 過、11 未選。

以上三項僅為隔離結果。保留 §11.71 至 §11.73 未解項。待 #711 交接及 Supervisor 補入 apps/api/src/modules/finance_control/service.py、workers/tasks/finance_control/consumer.py、tests/modules/finance_control/test_m14_contract_worker_http.py 後，按 §11.73 接回七檔、M11 斷言及三檔，重驗實際分支。尚缺同版 CI、Antigravity2 獨審、1440×900 繁中瀏覽器、operational_acceptance_sha 與 ux_v5_acceptance_report。

### 11.75 跨年 cohort、稽核轉介補丁及退款接手版

草稿 #688 前版 f1ad40686cc10fc59176c012f4673ca4b4529813，基底 287bdc8b1a5fb90ffef316f8f27e7a5f00068a04。GitHub quick 52642324978/job/162906941571 實際 checkout f1ad4068，退出 1，只有 audit 組失敗（358 過、23 略過、1 敗）。M10 PG16 52642324921/job/162906940668 成功。普通合併 dev b989815019f4606d9bb993c9b1b41913a5886f5d 得 ce845f29dc949fd18ae674bafeb819f7af95884e，僅帶入 #735 的 qa/test_ux_v4_crm.py。沿用 §11.58 環境與 run_cases，§11.73 的 check_relay。當輪工作樹暫存輸出 .artifacts/ux5-f1ad4068/，以下列出不依賴暫存目錄的重現方式。

|情境|檢查及結果|
|---|---|
|CRM 跨年，獨立於 quick 失敗|run_cases qa/test_ux_v4_crm.py 在前版退出 1，6 過、1 敗，test_rule_simulation_independent_approval_and_historic_cohorts 第一批分母 6，舊測試預期 7。合併後退出 0，8 過，兩版各 1 警告。見 crm.log、crm-merged.log。|
|S04 互動|ce845f29 依 §11.74 node --test 三檔，ui.log 148 過、無略過，退出 0。|
|UC-04-D|前版 check_relay 退出 1，relay.log 來源 1 過，29 未選。M14EventConsumer._validate_envelope 拒絕第 1、3 筆續約，第 2、4 筆十次重試後缺序。M10、M11 均依序套用。|
|稽核轉介|quick.log 的 tests/modules/audit/test_ux5_service_referral_integration.py::test_isolated_host 於 git apply --check 失敗。ce845f29 仍可重現。api/schema-index.json 新增 RenewalInstructionRequest，qa/test-catalog.json 新增 UAT-M02-015，轉介補丁兩個計數與原文不合。|

#### 隔離重現及修正邊界

只在 ce845f29 副本調整下列補丁。未改來源分支的轉介補丁、產品、migration 或公開契約。使用未套補丁的副本跑 test_isolated_host，該測試自行從 HEAD 解包再套用。另用獨立副本直接 git apply 檢查生成結果。

```bash
p=project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch
sed -i -e 's/^-  "schema_count": 702,/-  "schema_count": 703,/' \
  -e 's/^+  "schema_count": 715,/+  "schema_count": 716,/' \
  -e 's/^-  "module_case_count": 245,/-  "module_case_count": 246,/' \
  -e 's/^+  "module_case_count": 246,/+  "module_case_count": 247,/' "$p"
git apply --check "$p"
run_cases -rs -s tests/modules/audit/test_ux5_service_referral_integration.py::test_isolated_host
```

直接套用版 git apply、python3 api/build_contracts.py、cmp 重建前後 api/schema-index.json、python3 scripts/validate_contracts.py、python3 scripts/validate_docs.py 均退出 0。build.log、contracts.log、docs.log 記錄 367 操作、716 schema、85 事件、669 正例、681 負例、261 驗收案例。

退款 UX5-REFUND-DEV-6 已由 #745 承接 #711。git merge-tree --write-tree ce845f29 0d761b0f8b7aa1d2953d541824e0935fb35982be 退出 1，樹 bc738044be2fb3cbe490fdd219386a1b74b2b73f。唯一衝突是商機診斷檔開頭說明。以這棵樹替換 §11.73 的 archive，按 §11.74 設 GIT_CEILING_DIRECTORIES，沿用 §11.73 的 sed、relay.patch 與 finance.patch 三檔。check_relay 退出 0，1 過、29 未選。§11.74 商機篩選退出 0，5 過、16 未選、1 警告。見 combined.log、opportunity.log。

在此組合套用僅調整計數的轉介補丁時，git apply --check 仍退出 1，workers/tasks/finance_control/consumer.py:67 已多了 payload 字典檢查。以下在調整計數後保留這項驗證，兩種轉介通知仍走 validate_notice。僅限整合財務提案後的副本。

```bash
p=project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch
sed -i '/^@@ -67,7 +75,9 @@ class M14EventConsumer:/,/^diff --git /s/set(envelope\["payload"\]) != payload_fields/not isinstance(envelope["payload"], dict) or set(envelope["payload"]) != payload_fields/' "$p"
git apply --check "$p" && git apply "$p"
check_relay
run_cases -rs tests/modules/finance_control/test_m14_contract_worker_http.py
run_cases -rs tests/modules/audit/test_ux5_service_referral_integration.py
```

副本沿用 admin 依賴連結。套用及逆序退出 0，all_relay.log 1 過、29 未選。財務和稽核首次同程序收集因 conftest.NOW 衝突退出 2，見 all_worker.log。按上述命令分程序跑，各退出 0，test_m14_contract_worker_http.log 36 過，test_ux5_service_referral_integration.log 4 過、1 警告，均無略過。合成供應商，DOM 透過 ASGI，未啟動瀏覽器服務。

ce845f29 本機 clone 僅改轉介補丁兩組計數並連結 admin 依賴，重跑上述 test_isolated_host 退出 0。host.log 外層 1 過、1 警告，內層 45 過、1 略過、1 警告。test_ux5_service_referral_postgres.py:65 多連線 PG 需要授權 hosted runner。申辦 run_cases qa/test_ux_v5_subscriptions.py tests/modules/ux5_subscription 退出 0，sub.log 126 過、1 警告、無略過。此組在 f1ad4068 啟動，期間合併 #735 並提交本節 d9f1233f，兩次提交均未修改本組程式或案例，不算鎖版驗收。

保留 §11.71–74 未解項。待 Supervisor 協調 #745 單寫交接、§11.74 所列三檔及 project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch 範圍。接合後須依實際樹更新補丁與索引並重跑，現有草稿仍會在轉介套用與 M14 逆序失敗。尚缺同版 quick、Antigravity2 獨審、完整 CI、合併、1440×900 繁中瀏覽器、operational_acceptance_sha 和 ux_v5_acceptance_report。無正式外部整合或部署驗收。

### 11.76 UC-04-D 逆序重送後的財務狀態

草稿 #688 的 dev 基底 b989815019f4606d9bb993c9b1b41913a5886f5d，前版 258c9bead7cb93a8ecca64c81ffdf072e819c47f，探針 aa5588b1a631057d92ebc484e340b56af1267653。沿用 §11.58 的 h、環境及 run_cases、§11.73 的 check_relay。Python 3.12.3、Node 22.23.5。工作樹暫存記錄在 .artifacts/ux5-10ca7b59/。未變更產品、遷移或公開契約。

|項目|依據與重現|結果及限制|
|---|---|---|
|#688 轉介整合|258c9bea quick 52660365618/job/162966906400，test_isolated_host 在 api/schema-index.json:1、qa/test-catalog.json:2 套用失敗。|退出 1，358 過、1 敗、23 略過。M10 PG16 成功。下列副本已包含 #673 對 ServiceCaseService 的變更，沿用 §11.75 即可套用。|
|逆序、重送與退款分流|tests/modules/contracts_entitlements/handoff/contract_relay_probe.py 的 ReverseDelivery 和 check_finance。原探針只核對 M14 回執，現在核對合成世界內 M14 repository 第一次套用後和逐筆重送後兩份快照。要求同租戶同契約僅兩筆意願，原事件、客戶、服務、版本、時間和授權後拒續約順序一致。終止時間與退款待評估旗標須保留，發票、付款、退款各自與投遞前相同。|aa5588b1 check_relay 退出 1，codex2-ux5-subscription.log 記錄 M14EventConsumer 拒收 1、3，2、4 缺序。套用下列財務提案後，轉介補丁前後各退出 0，來源案例各 1 過、29 未選，三端重播及快照均符合。見 check.log、with-referral.log。|
|S04.1–3 互動與失敗恢復|aa5588b1 執行 node --test apps/admin/tests/subscription-{states,change}.test.mjs tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs|dom.log 退出 0，148 過，無略過。JSDOM 合成回應，未驗 1440×900 瀏覽器。|

#### 可重建的隔離輸入

從 258c9bea 和 #745 a2926d9bf0bfef5fd95fa1ea8e5065757b11913c 執行 git merge-tree --write-tree，退出 1，樹 d017d5af5b14e2208b5e0fb9ea24e61847c20101，唯一衝突是商機測試開頭說明。於獨立副本載入該樹，再套用 git diff --binary b9898150 10ca7b59a19625e9017e0179818c1dff90980d8d 的輸出。依 §11.73 修說明，以下依序重建財務提案，不依賴本機未發佈的 d82b9425。七檔與 d82b9425 比對無差異。

```bash
p=tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py
for f in finance.patch ledger-inbox.diff ledger-renewal.diff; do git apply "$h/$f" || exit 1; done
sed -i '/assert sorted(deliveries) == \[("M10", "applied"), ("M14", "applied")\]/s/("M14"/("M11", "applied"), ("M14"/' "$p"
```

依 §11.75 只調整轉介補丁兩組計數與 payload 字典檢查，git apply --check 成功，將未套轉介的組合存為副本 HEAD，樹 29e4f0b0b811284efff105293fa58368c41b29c6。連結 admin 依賴。探針使用 aa5588b1 的絕對路徑，第一次從副本跑，第二次在另行解包且直接套用轉介補丁的目錄跑。其餘檢查皆從未套轉介的副本分程序執行。

```bash
run_cases -rs -s tests/modules/audit/test_ux5_service_referral_integration.py::test_isolated_host
run_cases -rs tests/modules/ux5_subscription qa/test_ux_v5_subscriptions.py "$p"
run_cases -rs tests/modules/finance_control tests/diagnostics/test_ux5_finance_control_persistence.py
run_cases -rs tests/modules/ownership_pool
run_cases -rs tests/modules/contracts_entitlements tests/modules/subscriptions tests/diagnostics/test_ux5_subscription_persistence.py
```

host.log 退出 0，外層 1 過，內層 45 過、1 略過。test_ux5_service_referral_postgres.py:65 的多連線測試限 hosted runner。

其餘四組分別為 ux5_subscription.log 148 過（含商機）、finance_control.log 211 過、ownership_pool.log 277 過、contracts_entitlements.log 125 過。各退出 0，各 1 則 TestClient 棄用警告，共 761 過、無略過。test_gap_e_e03_the_member_cannot_withdraw_the_request_themselves 通過表示重現 M01 缺口。這些結果僅適用於隔離樹，未包含後續 dev 6eb2caec8fa13ac4345576ffcc0f17b4c2007bb3 的 #731。

保留 §11.71–75 未解項。#745 尚未交接，§11.75 所列財務三檔與轉介補丁仍待 Supervisor 補範圍。正式接合前須重新核對 dev、#745 及轉介補丁原文。草稿仍會拒收續約與轉介套用失敗。未交審，尚缺同版 quick、Antigravity2 獨審、完整 CI、合併、1440×900 繁中瀏覽器、operational_acceptance_sha 及 ux_v5_acceptance_report。未驗正式外部服務或部署。

### 11.77 續約先到時，生效與終止也須核對客戶

#688 以 b989815019f4606d9bb993c9b1b41913a5886f5d 為共同基底。前版 7f8929a656b76ea0f1e1a05cc377a2274eec7836，交接補丁版 96a4c217f87da2abb7a004e30f9b84f95e3ad25e。只改 tests/modules/contracts_entitlements/handoff/finance.patch 及本節，未套用到正式 M14、未改 API、事件或 migration。下列命令沿用 §11.58 的環境、h、run_cases 及 §11.73 的 p、check_relay。暫存輸出在工作樹 .artifacts/ux5-7f8929a6-isolated/。

|觸發情境|原始碼、重現與結果|
|---|---|
|先收到客戶甲的續約授權，再收到同租戶同契約客戶乙的生效或終止|原補丁只在 apply_renewal_instruction_recorded 檢查既有意願。兩種後續事件都能直接進入 _project_contract_effective 或 _project_contract_terminated。把同租戶同契約比對移入 FinanceControlService._apply_event 的交易，保留與已生效快照比對。拒收後整份 repository 快照不變，正確客戶同序號可套用，重送 duplicate。|
|舊補丁與新版比較|在 git archive 7f8929a6 副本套用舊 finance.patch，僅換上新版補丁的測試檔。t=tests/modules/finance_control/test_m14_contract_worker_http.py，run_cases "$t" -k renewal_customer_binds 退出 1，兩例均未拋 ConflictError，36 未選（red.log）。改套新版服務後 run_cases "$t" 退出 0，38 過（green.log）。git apply --check "$h/finance.patch"、git diff --check HEAD^ HEAD 均退出 0。|

另將前版與 #745 c79bbed87b5b3eec46e51759c4c1412ce4641b07 用 git merge-tree --write-tree 試合，退出 1，唯一衝突在商機測試說明。解包樹 9aecd1f005a6c599ef5221724b5cfe0d9fa591fc，套用 git diff --binary b9898150 ac3c20d09a1f813f62514fef631be71fffba56de，再用 96a4c217 的 finance.patch 及 §11.76 兩份 ledger diff，依 §11.73、76 修說明、保留 M11 applied。僅在副本執行，未套轉介補丁。

- run_cases "$t" "$p" 退出 0，60 過、1 則 TestClient 棄用警告（combo.log）。M01 的 test_gap 仍表示缺口可重現。
- check_relay 退出 0，1 過、29 未選（relay.log）。三端逆序缺序後依次套用 1–4，逐筆重送均 duplicate，M14 兩次讀回通過。
- 正式分支仍有 §11.76 的兩項阻擋。git apply --check project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch 退出 1，api/schema-index.json:1 和 qa/test-catalog.json:2 不合。M14 服務、消費端和測試仍待 Supervisor 協調 #745 及補範圍。正式接合須使用本節新版補丁。未驗正式 PG、外部服務、1440×900 繁中瀏覽器。尚缺同版 quick、Antigravity2 獨審、完整 CI、合併、operational_acceptance_sha 和 ux_v5_acceptance_report。

### 11.78 續約後的單項服務結束須核對客戶

共同基底 b989815019f4606d9bb993c9b1b41913a5886f5d，前版 8ab536e0c5937f451c64ff434f874fee5a5be0ee，交接修正版 f32f2c6d2df1cce135ea61226000095128fd7d72。本輪只改 tests/modules/contracts_entitlements/handoff/finance.patch 和本節。正式 M14、API、事件、migration 和畫面均未改動。

M02 service.py 的兩處 contract.service_ended 分別處理終止與到期，aggregate_id 是服務 ID。M14EventConsumer 經 apply_contract_service_ended 進入 FinanceControlService._apply_event，原提案只比對契約序列的客戶，另一客戶可用服務序列第 1 筆寫入該契約的 ended_services。修正沿用交易內的租戶、payload.contract_id 及續約客戶比對，在 _project_contract_service_ended 前拒收。新例 test_renewal_customer_binds_service_end_on_separate_stream 驗證拒收後整份快照不變，正確客戶同序號可套用、重送 duplicate，僅指定服務留下結束時間。

沿用 §11.58 的 h、run_cases 與 §11.73 的 check_relay。各 git archive 副本在工作樹內時須先設 GIT_CEILING_DIRECTORIES 為副本父目錄，避免 git apply 略過路徑。首次未隔離 Git，測試未選到案例（退出 5），不計入重現。紀錄在 .artifacts/ux5-8ab536e0-isolated/。

- 對 8ab536e0 解包套用該版 finance.patch，只加新版測試。t=tests/modules/finance_control/test_m14_contract_worker_http.py，run_cases "$t" -k renewal_customer_binds 退出 1，2 過，服務結束未拋 ConflictError，36 未選（red.log）。加入修正後 run_cases "$t" 退出 0，39 過（green.log）。
- git apply --check "$h/finance.patch" 和 git diff --check HEAD^ HEAD 於 f32f2c6d 均退出 0。另解包 f32f2c6d，依 §11.76 套用 finance.patch、ledger-inbox.diff、ledger-renewal.diff。cmp 確認服務與測試同上。run_cases -rs tests/modules/finance_control tests/diagnostics/test_ux5_finance_control_persistence.py 退出 0，183 過，1 則 TestClient 棄用警告（full.log）。check_relay 退出 0，1 過、29 未選，M10、M11、M14 逆序缺序後均依次套用 1–4（relay.log）。

本輪副本未併 #745 或 dev 4b74bc8795006fa30c5393fb1d1f9123e09cd70b。#745 c79bbed87b5b3eec46e51759c4c1412ce4641b07 已獨審，仍待整合。沿用 §11.75–77 四檔交接要求。正式樹 git apply --check project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch 退出 1，api/schema-index.json:1 和 qa/test-catalog.json:2 仍不合。未驗正式 PG、外部服務、1440×900 繁中瀏覽器，未交審，尚缺同版 quick、Antigravity2 獨審、完整 CI、合併、operational_acceptance_sha 和 ux_v5_acceptance_report。

### 11.79 合併 #745 後核對拒絕續約的三端投遞

草稿 #688 前版 24e1d668bfd8d8ee1ba7de7b7c6441b4ee79f59a 的 quick 52718110218/job/163156903341 退出 1，僅 audit 失敗（358 過、23 略過、1 敗，test_isolated_host 無法套用轉介補丁）。M10 PG16 52718110393/job/163156767100 通過。#745 已合併至 dev 42933338a2adff7d7d14cc52aeb3ff2252daabf8。普通合併得 49be97b9cdc3ae174ca86d519e65daa8d8d5bcf1，唯一手動衝突在下列商機診斷的檔頭，保留 M14 付款測試索引與目前唯一的 M01 gap。63ab982add4008af609740f8c6212e627ba2bdcf 補上 M11 applied 斷言。

沿用 §11.58 的環境、h 和 run_cases，p=tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py。以下紀錄在 .artifacts/ux5-63ab982a/，可由 63ab982a 的 git archive 副本重建。依 §11.76 順序套 finance.patch、ledger-inbox.diff、ledger-renewal.diff。依 §11.75 在副本更新轉介補丁兩組計數及 payload 字典檢查，git apply --check 通過，保持補丁未套用供測試自行解包。副本 git init 後加入全部解包檔案（排除 apps/admin/node_modules 依賴連結）並建立本地測試 HEAD，樹 c0da66acab9477e89579f18461085cd756df2d34。

|情境|正式分支證據|隔離副本與限制|
|---|---|---|
|UC-04-D 拒絕續約|49be97b9 run_cases "$p" -k f_e04 退出 1，1 過、1 敗、20 未選。test_f_e04_decline_is_not_a_termination_and_service_expires_normally 第 775 行，workers/tasks/finance_control/consumer.py 的 M14EventConsumer._validate_envelope 拒收 contract.renewal_instruction_recorded。M11 ownership_pool/consumer.py 已訂閱且處理，原兩端清單少了 M11。|§11.73 check_relay 退出 0，來源 1 過、29 未選，M10、M11、M14 均依序處理 1–4 且重送去重，relay.log。|
|S04.1–3|63ab982a 執行 node --test apps/admin/tests/subscription-{states,change}.test.mjs tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs 退出 0，148 過、無略過，dom.log。git diff --check origin/dev HEAD 退出 0。|JSDOM 合成回應，尚未驗 1440×900 繁中瀏覽器。|
|商機與財務持久化|正式分支未套財務提案。ledger 的 scenario 直接呼叫 apply_renewal_instruction_recorded，須與服務及消費端一起接合。|run_cases "$p" 退出 0，22 過（含 M01 test_gap，代表重現缺口），opp.log。run_cases -rs tests/modules/finance_control tests/diagnostics/test_ux5_finance_control_persistence.py 退出 0，214 過，finance.log。|
|稽核轉介|63ab982a 執行 git apply --check project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch 退出 1，api/schema-index.json:1、qa/test-catalog.json:2。|run_cases -rs -s tests/modules/audit/test_ux5_service_referral_integration.py::test_isolated_host 退出 0，外層 1 過，內層 45 過、1 項多連線 PostgreSQL 限授權 hosted runner 略過，audit.log。三組 Python 回歸均有 TestClient 棄用警告。|

待 Supervisor 增補上述轉介補丁、apps/api/src/modules/finance_control/service.py、workers/tasks/finance_control/consumer.py、tests/modules/finance_control/test_m14_contract_worker_http.py。正式分支本輪除合併外只改商機診斷與本節，無新增公開契約或 migration。未驗正式 PG、外部供應商與實際瀏覽器。尚缺同版 quick、Antigravity2 獨審、完整 CI、合併、operational_acceptance_sha 及 ux_v5_acceptance_report。

### 11.80 正式分支的續訂收件、服務歸屬與稽核轉介

草稿 [#688](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/688) 沿用 §11.51 的逐步差異表及 §11.79。共同基底 42933338a2adff7d7d14cc52aeb3ff2252daabf8，前版 48cf2f854913c324809633afe9ceff24239d0836。本輪未動 CATALOG 的 subscriptions/service.py 或共用宿主。下列短 SHA 均在該分支。重現使用 §11.58 的 run_cases、環境及 h，Python 3.12.3、Node 22.23.5。測試採合成資料，無真實收付款或網站呼叫。

|觸發與正式入口|前版重現及修復界線|複驗|
|---|---|---|
|M14EventConsumer → FinanceControlService.apply_renewal_instruction_recorded|48cf2f85 執行下方商機命令另加 -k f_e04 退出 1，1 過 1 敗 20 未選。第 775 行 M14 拒收。72472ee2 依序接入 finance.patch、ledger-inbox.diff、ledger-renewal.diff，保留 inbox 版本、缺序重試、租戶隔離與原事件查驗。df59897a 移除三份已接入的差異檔，歷史重現以 48cf2f85 取檔。|正式三端逆序探針驗 4→1 進件、1→4 套用、重送去重及終止、付款、退款快照。意願不建立契約或扣款。|
|M14 同期服務與跨契約事件|72472ee2 在 test_m14_contract_worker_http.py 加 -k renewal_period_binds 退出 1，少一項服務仍受理。df59897a 比較同一期完整集合，允許重排。d64fb6ab 加 -k cannot_move 退出 1，三例皆未拒收。c98e61b0 於 _validate_contract_binding 核對已知服務歸屬及服務結束事件 aggregate_id，診斷 fixture 改送 M02 實際使用的服務 ID。|c98e61b0 加 -k service_end_before_renewal 退出 1，服務先結束時未保留客戶。53911c22 於 _project_contract_service_ended 留存客戶，整檔 44 過，退出 0。首筆完整服務清單由 M02 驗，M14 只能交叉核對已收事實。|
|M02 record_renewal_instruction|d64fb6ab 補 test_consumed_renewal_evidence_cannot_be_rebound_to_another_decision。外部證據替身把舊 ID 改綁到符合第二次決定的文件。第一次測試誤要求拒收無稽核，退出 1。改驗僅增加一筆 renewal_notice_mismatch 稽核，業務快照不變。|同鍵重送不重複消費。新原件撤回成功且只增一筆 outbox，單例退出 0。|
|稽核轉介提案|48cf2f85 的 git apply --check 退出 1，兩處計數失配。接入財務後另重現 consumer.py:67。72472ee2 將 schema 703→716、模組案例 246→247，保留 payload 字典檢查。|正式樹檢查補丁適用性，test_isolated_host 依原設計只在 git archive 副本套用，未部署轉介宿主。|

在 53911c22afd8608a1a550a278f36cb4d946d69f4 分開執行下列指令。先前 df59897a 把 M02 與 qa 同程序收集，因同名 conftest 四項匯入錯誤退出 2，已拆開。歷史副本的 214 過不計入。

```bash
export CANDIDATE_SHA=$(git rev-parse HEAD)
git diff --check origin/dev...HEAD
git apply --check project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_sql.py
python3 "$h/ledger_renewal_probe.py"
run_cases -rs tests/modules/contracts_entitlements
run_cases -rs tests/modules/ownership_pool/test_consumer.py
run_cases -rs tests/modules/crm/test_ux5_{paid_renewal,renewal_inbox,renewal_instruction,renewal_refresh}.py
probe="$h/contract_relay_probe.py"
check_relay  # §11.73
run_cases -rs tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py
run_cases -rs tests/modules/finance_control tests/diagnostics/test_ux5_finance_control_persistence.py
run_cases -rs -s tests/modules/audit/test_ux5_service_referral_integration.py::test_isolated_host
run_cases -rs tests/modules/refund
run_cases -rs tests/modules/subscriptions tests/modules/ux5_subscription qa/test_ux_v5_subscriptions.py tests/diagnostics/test_ux5_subscription_persistence.py
node --test apps/admin/tests/subscription-{states,change}.test.mjs tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs
```

[前版 quick 52730145736](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52730145736/job/163197316092) 於 48cf2f85 退出 1，唯一失敗是 audit 的 test_isolated_host（358 過、1 敗、23 略過），兩處計數失配。該版 M10 PG16 成功。53911c22 的轉介測試外層 1 過、內層 45 過，1 項多連線 PostgreSQL 限 hosted runner 略過。退款 21 過、20 個既有 strict xfail，與前版相同。含 refund_candidate 固定基準的隔離驗證，不能據此宣稱正式 UC-16 的退費公式、試算退回、重複收款、部分退款未知及爭議處理已完成。

|原驗收項|53911c22 證據與限制|
|---|---|
|1 UX4 差異|保留 §11.51 的逐步表、DEV-5 持久化、DEV-6 子流程與 DEV-7 退款基準。本輪由正式 M14 consumer 收件，轉介仍為整合提案。|
|2 UC-04-A 至 D|A 於約定起日啟用，B 補正、拒收與付款追蹤，C 原事件查詢、重試與失效阻擋，D 並行、取消續訂、定時及即時終止與退款分流。逐例見同目錄 test_ux5_subflow_behavior.py。商機 22 過，含 M01 的 test_gap_e_e03，代表可重現客戶無法自行撤回，非已修。|
|3 S04.1–3|JSDOM 148 過、0 略，含權限、狀態未知與恢復。S04.1 的載入錯誤與開通待查、S04.2 的權限和容量、S04.3 的同意、並行及退款均保留。|
|4 條件矩陣|簽署、承接、生效、款項、權益與網站分欄，收款條件依核定版本。無公開 schema 變更。diff、補丁檢查、產生器一致性、SQL 語法（14 檔 2819 句）與 ledger 綁定探針皆退出 0。finance.renewal_notice 含租戶 RLS、inbox 外鍵與不可改寫觸發器，僅在 ledger SQL 提案，無編號 migration。M02 意願持久化提案亦未部署。|
|5 結果與隔離|M02 89 過、M11 14 過、CRM 62 過。三端逆序 1 過、30 未選。通知不產生付款或延長服務，客戶或服務不符拒收。真實供應商與正式政策未驗。|
|6 1440×900|本機禁啟動瀏覽器。授權環境在候選 checkout 執行下列命令，保留繁中 1440×900、1280×800 含權限、未知與恢復的 PNG 和 TAP。頁面使用合成回應，無外部驗收。完整 CI 的 ux5-uat 含此測試，預設上傳清單未列 S04 圖片。|

```bash
npm run build --prefix apps/admin
export SUBSCRIPTION_SCREENSHOTS="$(mktemp -d)/$(git rev-parse HEAD)"
mkdir -p "$SUBSCRIPTION_SCREENSHOTS"
set -o pipefail
node --test apps/admin/tests/subscription-layout.test.mjs | tee "$SUBSCRIPTION_SCREENSHOTS/layout.tap"
```

53911c22 以上回歸各組退出 0。訂閱、UC-04、QA 與開通持久化合跑 163 過。財務與持久化 219 過，含新增案件與重啟驗證。部分 Python 組別有 TestClient 棄用警告。舊版 df59897a 拆組重跑亦退出 0，申辦 163 過、財務 215 過。以新增本節後的 PR head 另跑同版回歸與 quick，結果附 #688，不以文件提交之前的結果代替。

**operational_acceptance_sha** 等候同版工程及操作原件後獨立驗收，本輪未登錄。**ux_v5_acceptance_report** 以本節和 §11.51 為對照底稿，尚缺同版畫面原件、獨審、完整 CI、合併及正式驗收。未更動正式環境或外部專案。

### 11.81 PR #688 完整 CI 的自動續約基準錯置

dev 基準 `42933338a2adff7d7d14cc52aeb3ff2252daabf8`，候選 `96e7a15cdbe424dc9f0fa393dfee5c30b5fd89bf`。[完整檢查](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52762916449/job/163307971716) 的 QA 648 過、1 失敗。以下提案只驗證於候選副本。原任務範圍缺少 qa/test_ux_v5_opportunity.py，待 Supervisor 協調。正式分支尚未套用。

|項目|依據與修正邊界|舊版與提案結果|驗證及限制|
|---|---|---|---|
|UC-11-F 一般自動續約，付款後轉客服|qa/test_ux_v5_opportunity.py 的 test_f_n01 先呼叫 tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py 的 originals 透過 GET 讀取契約，再把所有服務改為自動續約。apps/api/src/modules/contracts_entitlements/service.py 的 _contract_detail 如實回傳 auto_renew，故第 366 行比較到 False 與 True。|原版單案退出 1。提案只設定 tenant_id 和 contract_service_id 指定的既有合成服務，設定後才讀取基準並核對服務與旗標。保留付款待查、入帳、取消、無商機、完整契約與權益比對。副本單案 1 過，相關 9 過、94 未選，均退出 0。|下列 Python 3.12.3、pytest 9.2.0 命令。TestClient 有 httpx 棄用警告。合成上游與付款，未測新授權指令。無產品、API、migration、畫面或正式設定變更。|
|operational_acceptance_sha|沿用 §11.80|待驗|尚缺修正版候選、獨審與完整 CI。|
|ux_v5_acceptance_report|沿用 §11.80 的差異與畫面核對|待驗|本機未啟動服務或瀏覽器，待授權環境提供同版 1440×900 畫面與操作證據。|

提案 SHA256 為 `1be03b23d4754db1097896864736e1875c8bf537baee3e0516c887f35f536480`。git apply --check 與重套後對照受測檔案的 cmp 均退出 0。

```bash
p=$(mktemp)
git show c31849b3f6fb7801f76f9682f696b1ad3330f558:tests/modules/contracts_entitlements/handoff/automatic-renewal-baseline.patch > "$p" || exit 1
d=$(mktemp -d)
git archive 96e7a15cdbe424dc9f0fa393dfee5c30b5fd89bf | tar -xC "$d"
cd "$d" || exit 1
export PYTHONPATH=apps/api/src:. LONGHAO_DECISION_SQLITE_PATH=:memory:
one=qa/test_ux_v5_opportunity.py::test_f_n01_an_ordinary_automatic_renewal_never_reaches_sales
python3 -m pytest -q "$one" --tb=short  # 預期退出 1
git apply --check "$p" && git apply "$p" || exit 1
run_renewal_cases() {
  python3 -c 'import sys,yaml,pytest;yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short "$@"
}
run_renewal_cases "$one"
run_renewal_cases qa/test_ux_v5_opportunity.py -k 'test_f_ or renewal'
```

#### 11.81.1 自動續約提案全檔回歸

從 #688 的 `a7899b2730a3db57dc98683d0967f4134bffca82` 匯出隔離副本。此版與核對時的 dev `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 仍共用原 QA blob `7b8ac33c65a39b3d66cace21b51570c1be95001d`。沿用 §11.81 命令，將 git archive 版本換成上述 #688 版本，套用同一提案後執行 `run_renewal_cases qa/test_ux_v5_opportunity.py`。103 過、0 失敗、0 跳過，退出 0，408.31 秒，僅 Starlette TestClient 使用 httpx 的棄用警告。此結果涵蓋整份商機 QA，未變更正式工作樹的 QA。UX5-OPPORTUNITY 仍列此檔，待 Supervisor 核對寫入範圍。§11.81 兩項驗收仍待驗。

### 11.82 PR #688 自動續約基準與服務隔離

沿用 §11.51、§11.80 的 UX4 差異及 UC-04-A–D 步驟表。共同基底 42933338a2adff7d7d14cc52aeb3ff2252daabf8，前次完整檢查見 §11.81。原生租約核對時 UX5-OPPORTUNITY 為 blocked，執行中的任務僅本卡涵蓋該 QA。c31849b3f6fb7801f76f9682f696b1ad3330f558 與 §11.81.1 的原檔 blob 一致，補丁雜湊及 git apply --check 相符。已移除內部補丁，§11.81 改從歷史提交讀取。

|驗收／觸發情境|修改與依據|重現、結果及限制|
|---|---|---|
|2、5 一般自動續約|qa/test_ux_v5_opportunity.py 的 seed_automatic_renewal 在 originals 前以租戶與既有服務 ID 設定旗標。M02 的 _contract_detail 讀回 ID 與旗標，保留未知付款、入帳、取消轉客服、無商機、無轉換及契約與權益斷言。|c31849b3 按 §11.81 單例第 366 行失敗，退出 1。69488710e81b28946d369c0c7c65f72f55e8fd10 單例與隔離共 2 過，退出 0。對照組包含同租戶不同服務、不同租戶同服務 ID，檢查整份服務表只變更目標旗標。僅測合成佈置，未授予正式自動扣款權限。|
|2、5 同類搜尋及事件|以 git grep 搜尋 c31849b3 的 originals、atomic、auto_renew。另六處（523、569、685、769、845、942 行）皆已限定服務，未以設定前整份契約比對設定後結果，保留原意。|69488710 的 M02 89 過，§11.73 逆序探針 1 過、30 未選，M10、M11、M14 經缺序後依序套用與去重。ledger 探針通過，均退出 0。PG 重啟與全檔另列 PR 同版結果。|
|1、3、4、6 狀態及畫面|六欄與契約條件維持 §11.80，未改 API、正式行為、資料提案或 migration。subscription-layout.test.mjs 沿用完整 CI 的 ux5-uat checkout 核對與圖片收集規則，另設 pair/subscription-layout/work-S04*.png，與工作台收據分開。|69488710 的 §11.80 JSDOM 148 過、0 略，退出 0。新圖片路徑 node --check 退出 0。完整 CI 後須以 revisions.txt 核對候選並檢視 1440×900、1280×800 繁中原圖。VM 禁跑瀏覽器，合成畫面不證明外部開通。|
|operational_acceptance_sha|待同版獨審、完整 CI、合併後操作及持久化證據|未登錄。合併後交 UX5-OPPORTUNITY 核對 F-E01、F-E02、F-E04。|
|ux_v5_acceptance_report|沿用本表與 §11.80，候選完整 SHA、命令結果及檢查連結以 #688 同版記錄為準|待畫面原件及獨立驗收。正式政策、供應商契約、外部開通與稽核轉介限制仍依 §11.80。|

在候選根目錄沿用 §11.81 的環境與 run_renewal_cases，執行下列命令及 §11.80 的訂閱、M02、CRM、M14、逆序、ledger、JSDOM 各組。手動保留原圖的命令沿用 §11.80，僅限授權環境。

```bash
run_renewal_cases "$one"
run_renewal_cases qa/test_ux_v5_opportunity.py::test_automatic_renewal_seed_is_scoped_to_tenant_and_service
run_renewal_cases -rs qa/test_ux_v5_opportunity.py
run_renewal_cases -rs tests/modules/ownership_pool/test_{consumer,ux5_postgres_recovery}.py
node --check apps/admin/tests/subscription-layout.test.mjs
```

### 11.83 S04.2 無權限時轉派授權承接人

退修來源為 acceptance review `8d6473699568413fba0520e45a60a2b5`，候選 `d2a9d18f171290a4c7939493e2802b040c4a9193`，合併 `18fa6b77ae42e27f3bc12a7f709d011ba43b42c8`。Windows Chrome zh-TW 53049314545／18364438433 與 53003279591／18344469040 為前輪 12 過 1 敗。依設計 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2` 的 S04_2.txt 76–78、States.txt §2.2 及 screen-acceptance.json 修補 §8.3、§11.51、§11.65 的轉派缺口。UC-04-A 至 D 其餘步驟、例外及未解項沿用 §11.51 與 §11.80–82。

本輪 dev 基底 `c0fdbf2e05f36f2b6aa9fe16201359bbd4086915`。程式與測試提交 `3a01357a6de65766261014f6d47b2cbae57863cb`，最終含此紀錄的 SHA 見 PR head 與 handoff。Python 3.12.3、Node 22.23.5。下列路徑相對於儲存庫根目錄。

|觸發情境|正式路徑與修改|舊版重現與本版結果|限制|
|---|---|---|---|
|非承接人開啟 S04.2|apps/admin/src/screens/subscriptions.tsx → onboarding.tsx AcceptanceScreen → features/contracts_entitlements/AcceptanceWorkbench.tsx → StatePanel.transfer。contract_operator 開抽屜後才讀原案，保留「待授權承接人處理」及財會不可替代提示，無決定按鈕。|原候選加單一斷言的 c911b8cd 執行 D0 退出 1，missing 轉授權角色接手。修後 D0 與 D 通過。另一次合跑發現未開抽屜即多讀兩次，CaseDrawer 首開才掛載後 D 全過。|JSDOM 使用合成 HTTP，實際 React、FetchM02Api 與按鈕。|
|轉派與資格|apps/api/src/modules/contracts_entitlements/http.py 的 POST /applications/{application_id}/company-acceptance/transfers → service.py transfer_company_acceptance。只收 transfer_id，plugin.py 的同租戶人員名冊選首位合格 company_acceptor，排除本人、財會、條款製作與核准人。repository.py 以租戶、申辦、版本唯一記錄。|8ee79a13 加 P 的首例退出 1，路由 404。75656ab1 執行 P 通過，含 403、跨租戶、無合格人、已決案、428、412、重播、不同內容同鍵、稽核失敗回滾。無新增決策、契約。|沿用 M02 InMemoryRepository 與合成名冊。尚待正式有效職務目錄及持久化，無 migration 或 PG 驗收。|
|結果未知與失敗|useAcceptanceTransfer.tsx 用 commandReservation 保存原操作，403 明確拒絕，412 重讀版本，網路或 5xx 只 GET company-acceptance?transfer_id= 原筆，核對租戶、申辦、客戶、原版本、操作者與轉派 ID。|D 驗錯筆不解鎖、正確回執復原、連按只寫一次。P 驗查回及 application.acceptance_transferred 與 audit、receipt 同交易。|事件供 M02 原案查閱，未接外部通知。未查得回執時保留待查，不重送。|
|operational_acceptance_sha|見 PR 與候選生命週期|尚無本版合併及營運驗收 SHA|待同版獨審及完整 CI|
|ux_v5_acceptance_report|apps/admin/tests/subscription-layout.test.mjs，zh-TW 1440×900、1280×800，鍵盤轉派、成功、403、412、503 及斷線查回|L 僅語法通過|VM 禁止啟動瀏覽器與伺服器，待 hosted Chrome 及 Windows 驗收，不沿用前輪結果|

```bash
# D0 原版重現與新版窄測
node --test --test-name-pattern='without the acceptor role' apps/admin/tests/subscription-change.test.mjs
# P
python3 -m pytest -q tests/modules/ux5_subscription -k acceptance_transfer -x
# D
node --test apps/admin/tests/subscription-change.test.mjs tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs
# L
node --check apps/admin/tests/subscription-layout.test.mjs
npm run typecheck --prefix apps/admin
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
python3 -m pytest -q tests/modules/contracts_entitlements tests/modules/subscriptions
python3 -m pytest -q qa/test_ux_v5_subscriptions.py
# 以下僅供授權 hosted 環境
(cd apps/admin && npm run build && GITHUB_ACTIONS=true node --test tests/subscription-layout.test.mjs)
```

本版上述本機命令均退出 0。D0 1 過，P 2 過、105 未選，D 137 過。L、型別、產生器一致性、契約（360 操作、705 schemas、84 事件）、文件均過。新增操作、查詢參數及可選轉派回執，保留既有決策格式。產生器修改後、產物更新前一致性檢查曾指出 OpenAPI 及 registry 差異，重新產生後通過。模組與 QA 首次合跑因同名 conftest 匯入衝突退出 2，拆開後模組 95 過、QA 21 過，僅 TestClient 棄用警告。上述均無略過。

#### 11.83.1 PR #782 快檢回歸

`5801aa4762ab222c8d3a20d44bd52ffa488e9e29` 的 [53084961966／164383110750](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53084961966/job/164383110750) 退出 1，ux5_subscription 107 過，其他模組五敗。以下修正提交 `0470b3b3554eda6497566a8a87d89dd93ddab86a` 取代上節的程式提交，含紀錄的 SHA 見 PR head。

|失敗|定位及修正|本地重跑|
|---|---|---|
|CRM、M01 與 M01 PG 收到跳號卻 applied|event_ordering.requires_contiguous_sequence 依 registry 判定完整訂閱，轉派共用 application 會讓原訂戶變為部分訂戶。api/build_contracts.py 與 M02 service 改用 acceptance_transfer、轉派 ID、版本 1，保留原事件訂閱。|下列 CRM、M01 各 1 過，P 2 過含獨立序號。M01 PG 待 hosted。|
|稽核補丁無法套用|project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch 更新 schema-index.json 首段與新增兩個 schema 的計數。|git apply --check 及隔離整合測試 1 過。首次漏設 PYTHONPATH 匯入失敗，補上本工作樹路徑後通過。|
|M14 匯出預期 ready 實得 expired|最後一行在本機同樣退出 1。原 dev 測試固定到期日 2027-01-01T00:00:00Z，財會程式及測試相對 dev 零差異。#760 的 ea3c617c 改用相對日期，未合入 dev，test_m14_uat.py 不在本輪範圍。|已向 Supervisor 提報，沒有放寬過期判斷。|

除最後一行外以下均退出 0，另重跑 §11.83 的產生器一致性、契約及文件均退出 0。

```bash
python3 -m pytest -q tests/modules/crm/test_crm_contract_worker_http.py::test_consumer_holds_sequence_gap_for_retry
python3 -m pytest -q tests/modules/customer_identity_application/test_contract_worker_http.py::test_consumer_deduplicates_checks_hash_and_recovers_sequence_gap
git apply --check project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch
PYTHONPATH=apps/api/src:. python3 -m pytest -q tests/modules/audit/test_ux5_service_referral_integration.py::test_isolated_host
python3 -m pytest -q tests/modules/finance_control/test_m14_uat.py::test_uat_m14_010_evidence_export_manifest_traces_audit_chain
```

#### 11.83.2 同步 #760 後重驗

#782 原候選 `1304b06802f88a8d7d42c7c09907ad4db1fd86ac` 的[快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53092009007/job/164405446248)僅餘 M14 失敗。合入 dev `efd828345f0b1e9db5bf5160c37717c4bb167c79` 後程式提交為 `5f2a427166598b6082e161974b448e72865f83c5`。含本紀錄的候選與快檢見 #782 和 handoff。

|驗收項|定位與結果|限制|
|---|---|---|
|M14 匯出到期|§11.83.1 最後一行加 `--tb=short`，舊版 :679 expired ≠ ready，退出 1。#760 的 test_uat_m14_010_evidence_export_manifest_traces_audit_chain 改以 utc_now() 加一天建立合成測資，同例 1 過退出 0。本 PR 相對新 dev 未更動財會程式或測資。|未變更到期規則。|
|operational_acceptance_sha|以下同樹測試均通過，未新增 migration。|待本候選獨審、完整 CI、合併及營運驗收。|
|ux_v5_acceptance_report|§11.83 S04.2 轉派及 UC-04 回歸，保留前輪未驗項。|本 VM 未執行 PG、瀏覽器或外部接線，1440×900 繁中操作待 hosted 驗證。|

以 `git merge-tree --write-tree 1304b068 130ea4dd` 產生並用 git archive 解出，與 `git rev-parse 5f2a4271^{tree}` 同為 `8519d8932697095a639953e0678fb3ec2e6ee96f`。在解出目錄依序執行，各退出 0，123、95、21 過，無略過，僅 TestClient 棄用警告。

```bash
export PYTHONPATH="$PWD/apps/api/src:$PWD"
python3 -m pytest -q --tb=short tests/modules/finance_control/test_m14_uat.py tests/modules/ux5_subscription/test_ux5_subflow_behavior.py
python3 -m pytest -q --tb=short tests/modules/contracts_entitlements tests/modules/subscriptions
python3 -m pytest -q --tb=short qa/test_ux_v5_subscriptions.py
```

工作樹另重跑 §11.83 的 L、型別、產生器一致性、契約（360 操作、705 schemas、84 事件）、文件及 §11.83.1 的 git apply --check，均退出 0。

### 11.84 S04.2 無法承接時的對客預覽

驗收 e0c1c20c4fe648e1a8307ce5263a61c0，候選 `dcbe7e7096871a06adaf7421445219f296f5d53b`，合併 `23ea2716f75d9005f353707b8cdbd6fbc7df1f28`。Actions 53187262766/1，job 164704259722，artifact 18419933012 的 evidence/capacity-{1280,1440}-none.png 及兩份 JSON shots[0] 同時出現無法承接警示與可提供服務承諾。僅兩次 GET，未誤送。

沿用 §11.51 差異表。UC-04-A、B 的 S04.2 由需修改改為本機已修。dev `5f0687d5f4ccc0529e8927d68167ec2ec7a3a50d` 同步點 `a85ac268333590d26e56533fef12446ec972bcb7` 與舊候選的元件及測試相同。修復與測試 `489df7e5332ae31b0520551b90bb4888332dd610`。最終文件提交 SHA 見同一 PR head 與 handoff。

|驗收項|原始碼依據與修改位置|舊版重現 → 修正版|命令與證據|未驗項|
|---|---|---|---|---|
|company-acceptor 在 /applications/:id 選確認承接、CAPACITY、沒有可行的承接安排|screens/onboarding.tsx 傳入 review 與 gates。AcceptanceWorkbench.tsx 原先只依 decision 呼叫 work.ts 的 customerNotice，現在 accept 須 ready 且未鎖定才顯示承諾。ProgressPanel.tsx 已決定紀錄不變。|同步點只加新測試，未選容量、none、重簽、適合度 pending 及 not_suitable 均誤顯示承諾。修正後均停用送出、無承諾、零 POST。|N 舊 3 過 5 敗退出 1，新 8 過退出 0。JSDOM 操作正式畫面，HTTP 使用合成回應。|實機見下列驗收。|
|operational_acceptance_sha|subscription-change.test.mjs 核對 later_start 空白、過去、缺或無效同意、同意後起始與 POST、改期清除同意、confirmed 有無日期、補正、已付與未付拒絕。|保留原決策與送出契約、權限及收款規則。無 API、事件或 migration 異動。|下列本機回歸|待獨審、完整 CI、合併及營運驗收。|
|ux_v5_acceptance_report|依 S04_2 暫無合格容量重驗。|舊版工具 subscription.mjs:201–208 未斷言 none 文案。|合併後 Windows 重跑 1280 與 1440×900 繁中，逐張核對警示、無「公司可提供您申辦的服務」、按鈕停用與零 POST。|VM 禁止啟動瀏覽器服務，待 hosted 截圖及請求紀錄。核定文案與容量來源仍待定。|

```bash
# N
node --test --test-name-pattern='without capacity|switching capacity|company acceptor alone|a return names|signature returned|whose suitability' apps/admin/tests/subscription-change.test.mjs
node --test apps/admin/tests/subscription-change.test.mjs tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs
npm run typecheck --prefix apps/admin
PYTHONPATH="$PWD/apps/api/src:$PWD" python3 -m pytest -q qa/test_ux_v5_subscriptions.py
```

Node v22.23.5。修正版依序 8 過、137 過、型別通過、21 過，均退出 0，無略過。pytest 僅一則 Starlette TestClient 棄用警告。
