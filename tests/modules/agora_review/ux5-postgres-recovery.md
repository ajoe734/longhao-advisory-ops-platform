# UX5-RESEARCH-DEV-12 驗證與接回紀錄

原卡是 [UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md)，接回 W02 與 W06。原卡的交付、相依與外部驗收不變。欄位對照、錯誤碼與限制見[持久化契約](../../../database/proposals/ux-v5/research/agora-review-persistence-contract.md)。

## 版本

| 項目 | 內容 |
| --- | --- |
| 起點 | `5ef8e6da3d406d4ac774777fe2d6d86fa8d51022`（Antigravity2 的紅燈測試），保留原提交與尾註。 |
| 同步 | `7fa164766590e9693bcf60f411629727c0f38954`，一般合併 `origin/dev@fb86910a`。這是第一個推送，遠端與本機 SHA 相同。 |
| 實作 | `c203f33d4328e60de0b421d622827f8e4ade4c27`：repository、SQL 與 PostgreSQL 案例。產品碼與 SQL 其後未再修改。 |
| 候選 | 其後補一個角色反例、契約與本文件。完整候選 SHA 以 handoff 紀錄為準。 |

開工前與交審前都查過全部本地與遠端分支，沒有其他 `agora_review/postgres_repository.py`。

## 驗收對照

實作在 [postgres_repository.py](../../../apps/api/src/modules/agora_review/postgres_repository.py)，案例在 [test_ux5_postgres_recovery.py](test_ux5_postgres_recovery.py)。原紅燈測試的兩個案例名稱保留，並補齊其餘驗收反例。實作前該檔因缺少 `postgres_repository` 模組而無法載入，這是預期的失敗原因。

| 驗收項 | 案例 | 結果 |
| --- | --- | --- |
| `is_fake` 為 False，沿用 atomic 與 read | `test_repository_keeps_the_existing_contract_and_production_guard`、`test_every_state_collection_and_field_is_mapped`、`test_existing_behaviour_is_unchanged_on_postgresql`（28 組） | 正式環境守門接受本 repository。既有 UAT 與退修回歸案例直接改以 PostgreSQL 執行，結果相同。 |
| 重啟後狀態、版本、原回應與 ETag 一致 | `test_restart_readback_replays_original_receipt_and_etag`、`test_rework_supersede_and_draft_records_survive_restart`、`test_reused_conversation_keeps_its_version_and_etag`、`test_outbox_lease_retry_dead_letter_and_dispatch_survive_restart`、`test_terminal_cases_and_closed_conversations_stay_closed_after_restart` | 寫入、讀回與重送使用不同作業系統程序，整份狀態相等。四種命令重送都回原回應與原 ETag，稽核、outbox 與收據筆數不變，也沒有再呼叫 Servant。 |
| 同鍵異內容、過期版本、並行首次寫入 | `test_reused_key_with_other_content_conflicts_after_restart`、`test_missing_and_stale_versions_keep_their_errors_after_restart`、`test_parallel_*`（4 案） | 分別回 `idempotency_conflict`、412 `stale_version` 與 428。四條連線同時首次寫入，事件與四種命令都只成立一筆。四個並行回呼的 outbox 序號不重複。 |
| nonce 重啟後拒絕重送，過期才清除 | `test_webhook_nonce_replay_is_rejected_after_restart`、`test_nonce_is_only_cleared_after_its_retention`、`test_nonce_stays_recorded_when_the_command_after_it_fails`、`test_parallel_deliveries_of_one_nonce_admit_one` | 新程序重送回 `webhook_nonce_replay`。剛好 600 秒時仍保留並拒絕，多 1 微秒才清除。repository 拒絕提早刪除。 |
| 失敗整筆回滾，失敗稽核獨立留存 | `test_failed_audit_or_outbox_write_rolls_everything_back`（outbox 與稽核各一）、`test_refused_commands_leave_an_independent_audit_and_no_business_change`、`test_conversation_call_runs_outside_the_transaction_and_is_revalidated` | 在 COMMIT 時製造失敗，並用不隨交易回滾的 sequence 證明確實到達。業務列、收據與 outbox 無殘留，只多一筆 `denied` 稽核，原鍵隨後可成功。 |
| 跨租戶與不可用時拒絕 | `test_cross_tenant_access_is_refused_by_service_repository_and_rls`、`test_same_flow_in_two_tenants_stays_separate`、`test_new_tables_force_rls_with_least_privilege`、`test_unavailable_database_role_or_grant_fails_closed_without_a_memory_fallback` | 服務、repository 與 RLS 分別驗證，RLS 查詢刻意不帶租戶條件。執行中撤銷角色、權限、強制 RLS 或登入，讀寫都回 503，復原後同一命令仍是首次執行。 |
| 其他一致性 | `test_unmappable_state_is_refused_and_rolled_back`、`test_database_refuses_to_rewrite_review_evidence`、`test_snapshot_does_not_mix_commits_between_tables`、`test_missing_upstream_rows_*`、`test_rows_from_before_the_proposal_*`、`test_outbox_key_reused_by_another_analyst_is_a_conflict` | 九種無法保存的變更全部回滾。資料庫直接拒絕改寫證據。 |

既有案例中有六個未改以 PostgreSQL 執行，原因列在測試檔的 `_IN_MEMORY_ONLY`：讀取 M06 無權讀取的稽核清單、使用非 UUID 的事件 ID，或不增加版本就直接改狀態。同樣的規則由本檔其他案例驗證。這六個仍在記憶體版執行並通過。

## 執行結果

環境為 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9 與 pgserver 0.1.4 的 PostgreSQL 16。資料庫是暫存目錄內的 Unix socket 叢集，用畢刪除，不讀取環境 DSN。

```bash
python3 -m pytest -q -p no:cacheprovider -ra tests/modules/agora_review
PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider -ra qa/test_ux_v4_research.py qa/test_cross_module_runtime.py qa/test_event_ordering.py qa/test_platform_runtime.py
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| `agora_review` 全部 | 110 | 0 | 0 |
| 其中既有案例 | 52 | 0 | 0 |
| 其中本卡新增 | 58 | 0 | 0 |
| 研究、跨模組、事件順序與平台 QA | 29 | 0 | 0 |

本卡 58 項中有 57 項使用 PostgreSQL，另一項是欄位對應的靜態檢查。`validate_docs.py`、`validate_contracts.py`、`validate_sql.py` 與 `check_public_repository.py` 均退出 0。`validate_sql.py` 不含提案，本提案由上述測試實際套用。

**託管 CI**：`contracts-and-documentation` 的 `tests/modules/agora_review/` 一組應為 110 passed、無 skipped。合併前的既有數是 52（PR #430 的同一組），增加的 58 項就是本卡案例。缺少 PostgreSQL 工具時，57 項會以錯誤結束，不會略過。實際結果以 GitHub bus 對同一候選的紀錄為準。

## 測試有效性

在 `c203f33d` 的暫存副本每次移除一項防護，重跑本卡案例。

| 移除的防護 | 失敗案例數 |
| --- | ---: |
| 租戶 advisory lock | 4，全部是並行案例 |
| 提交前重讀核對 | 1 |
| REPEATABLE READ，改為 READ COMMITTED | 1 |
| 租戶歸屬檢查 | 1 |
| nonce 提早刪除的檢查 | 1 |
| 保存 nonce | 9 |
| 寫入稽核 | 10 |
| outbox 鍵衝突檢查 | 1 |
| 還原原 ETag 版本 | 53 |
| 更新 `last_synced_at` 時不增加版本 | 1 |
| RLS 讀取條件 | 1 |
| 登入帳號的角色屬性檢查 | 0 |

最後一項當時沒有案例能抓到：superuser 先被擁有者檢查擋下。其後補上具 CREATEDB、但不擁有任何物件的登入帳號，現行版本會拒絕它。**補上後沒有再重跑移除檢查的對照**，因此這個新案例能否抓到該項破壞尚未實證。

## 提案相容性

- 與 M05、M07、M08、M09 及其他已能單獨套用的 `ux-v5` 提案，本提案排在前或後都能套用。catalog 與 customer-identity 兩份缺少各自的前置提案，在兩種順序下都無法套用，與本案無關。
- 合成種子在本提案之前或之後載入，`database/tests/` 三個檔案都通過。
- 沒有在其他提案已套用的資料庫上重跑本卡案例。M05 提案會新增候選必填值，本卡的合成候選不含這些值。

## 模擬範圍與未驗項

- Servant、差異比對、webhook 密鑰與事件匯流排是模組既有的本地替身。候選、人員與資產是直接寫入的合成列。
- 未連接真實 Agora 或 Servant，未做容量、備份還原或正式部署驗證。

## 剩餘工作

正式組裝、存量回填、退修說明的可見範圍，以及收據保留與容量，列於契約的「接回前尚須完成」，由母卡 UX5-RESEARCH 接續。
