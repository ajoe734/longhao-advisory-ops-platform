# UX5-DECISION-DEV-7｜M05 研究候選收件持久化驗證

母卡 [UX5-DECISION](../../../project/ux-v5-workpackets/UX5-DECISION.md) 的交付、相依與外部驗收不變。本卡補上 [DEV-6](../decision/ux5-host-registration.md) 留下的候選儲存缺口。接回位置是 `runtime.pantheon_repository`，裝配條件與欄位對應見[儲存契約](../../../database/proposals/ux-v5/decision/pantheon-intake-persistence-contract.md)。

## 版本與範圍

- 基準為 `origin/dev@ce66a284514d8e95d59e5084e64d71901b612ec5`。開工時查過該版本、所有遠端分支與開啟中的 PR，沒有同功能實作。
- 受測的產品碼、SQL 與測試為 `5b9ef98d`，後續提交只加文件。候選完整 SHA 以 PR head 與 handoff 為準。Claude 為 owner，Antigravity2 獨審。
- 只新增五個檔案：[repository](../../../apps/api/src/modules/pantheon_intake/postgres_repository.py)、[SQL 提案](../../../database/proposals/ux-v5/decision/pantheon-intake-persistence.sql)、儲存契約、[測試](test_ux5_postgres_recovery.py)與本文。未改既有服務、註冊、合成模式、OpenAPI 或正式 migration。

## 逐項驗收

案例均在上述測試檔。這是新功能，沒有舊版缺陷可重現。

| 驗收項 | 案例 | 實測結果 |
| --- | --- | --- |
| 完整實作 `atomic`、`read`，`is_fake` 為 False | `test_constructor_rejects_wrong_role_connection_and_arguments`，另有 22 個既有 M05 案例改以 PostgreSQL 執行 | `is_fake` 為 False。既有服務、HTTP controller、consumer 與 worker 未修改即可使用。 |
| 兩個獨立程序重啟後讀回 | `test_every_collection_survives_a_restart_in_a_separate_process` | 兩個不同 PID 讀到相同狀態，涵蓋候選、證據、去重指紋、收據、outbox、inbox、工作、自動化草稿與安全收據。原鍵重播回原結果，原衝突也重播為相同錯誤。稽核依平台權限只寫不讀，不在比對內。 |
| 重送不新增資料，同編號異內容衝突 | `test_resend_adds_no_rows_and_a_changed_payload_still_conflicts`、`test_concurrent_first_ingest_creates_one_candidate` | 原鍵重送時七張表筆數不變。換新鍵重送同一事件只增加該命令的收據、回應與稽核，候選、證據與 outbox 不變。異內容回 `event_payload_conflict`，同鍵異內容回 `idempotency_conflict`。 |
| 中途失敗全部回復 | `test_fault_rolls_back_business_audit_and_outbox_then_allows_retry`、`test_callback_exception_leaves_nothing_behind` | 分別在 outbox 提交時、稽核寫入與私有回應寫入注入失敗，並以不回滾的 sequence 證明已觸發。首次收件與新版取代都完整回復，原鍵重試成功。服務事後另記的失敗稽核分開計算。 |
| 跨租戶遭拒 | `test_cross_tenant_reads_and_writes_are_refused` | 寫入與清單 403，單筆 404，筆數不變。另以不帶租戶條件的 SQL 核對 RLS，只見本戶資料，跨戶新增遭拒。 |
| 連線、角色或結構異常明確失敗 | `test_role_or_schema_damage_fails_closed_on_a_live_repository`、`test_candidate_written_before_the_proposal_is_refused_not_guessed` | 撤銷角色、撤銷權限、關閉強制 RLS、欄位更名或刪表後，新建構拒絕，既有 repository 回 503。缺必要欄位的舊列也回 503。 |
| 無法對應的內容明確拒絕 | `test_state_the_schema_cannot_hold_is_refused`、`test_input_the_schema_cannot_hold_is_refused_through_the_service` | 13 種無法保存的狀態與版本溢位均回 422，資料不變。未登記快照回 `snapshot_asset_not_found`。 |
| DecisionHost 非合成正式入口 | `test_decision_host_serves_candidates_from_postgres_across_outage_and_restart`、`test_synthetic_mode_still_refuses_an_injected_repository` | 經 `plugin.register` 掛載，簽章收件 202。斷線時清單與重播均 503，復原後原鍵重播。另一程序重建宿主後讀回相同候選。合成模式仍拒絕注入。 |

實作期間發現一個缺口：未登記於 `core.actor` 的會員被拒時，拒絕稽核撞上外鍵，403 變成 503。`test_uat_m05_006_external_approval_never_reaches_customers` 改以 PostgreSQL 執行時失敗，修正後通過，並加上 `test_denial_of_an_unregistered_actor_is_audited_not_turned_into_an_outage`。

## 未改以 PostgreSQL 執行的既有案例

這些案例仍以記憶體版通過，未納入 PostgreSQL 重跑：

| 案例 | 原因 |
| --- | --- |
| `test_m05_producer_envelopes_validate_against_shared_json_schemas`、`test_wire_responses_validate_against_openapi_1_0` | 使用隨機且未登記的快照 ID，資料庫外鍵不允許。 |
| `test_reject_accepts_full_reason_request_and_persists_it_on_audit`、`test_only_the_right_principal_type_can_call_each_command` | 從狀態讀回稽核，M05 角色沒有這個權限。 |
| `test_consumer_deduplicates_checks_hash_and_recovers_sequence_gap`、`test_consumer_rejects_wrong_schema_and_isolates_tenant` | 使用不在 outbox 的人造事件，後者還跨租戶寫入。改以 `test_consumer_refuses_an_event_missing_from_its_own_outbox` 驗證拒絕與正常消費。 |
| `test_worker_does_not_crash_on_a_terminal_candidate_and_completes_the_job`、`test_worker_leases_only_its_own_kind_and_resolves_the_correct_tenant` | 使用非 UUID 的工作 ID，後者還跨租戶寫入。改以 `test_worker_leases_and_retry_state_survive_a_new_repository` 驗證租約與重試。 |
| `test_webhook_signature_gate_authenticates_the_pantheon_adapter_principal`、`test_production_automation_refuses_local_fake`、`test_all_5_openapi_operations_have_http_routes`、`test_production_composition_refuses_fake_repository` | 不使用儲存。 |

## 重跑與結果

環境為 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、FastAPI 0.165.0，以及 pgserver 0.1.4 的暫存 Unix socket 叢集。沿用 DEV-5 的叢集 fixture，依序套用全部正式 migrations、決策收件匣提案、M05/001 與本提案。每個案例使用獨立測試庫。未讀取外部 DSN。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -ra tests/modules/pantheon_intake/test_ux5_postgres_recovery.py
python3 -m pytest -q -ra tests/modules/pantheon_intake/
python3 -m pytest -q -ra tests/modules/decision
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| 本卡測試檔（新案例 39、既有案例 22） | 61 | 0 | 0 |
| `pantheon_intake` 全目錄（含上列 61） | 95 | 0 | 0 |
| `decision` 全目錄 | 127 | 0 | 0 |

契約、SQL 語法、文件連結與公開儲存庫檢查均退出 0。SQL 檢查不含提案檔，本提案由上述叢集實際套用。

## 未驗項目

- 同版 hosted CI、獨審與 merge 由原流程收錄。hosted CI 沒有 pgserver 時會改用系統 PostgreSQL 16 以上，兩者都沒有才會略過，審查時請核對略過數為 0。
- 身分、簽章金鑰、快照與研究服務都是合成替身。未連正式資料庫、Pantheon 或 Agora，未做部署與容量量測。
- catalog 儲存仍是測試替身，不在本卡範圍。
