# UX5-DELIVERY-DEV-9 驗證與接回紀錄

本卡交付 M08 發布、更正與撤回的 PostgreSQL repository、SQL 提案與重啟驗證。成果接回 UX5-DELIVERY 的 W04，原卡狀態、相依與外部驗收均不變。欄位對應、錯誤碼與接線條件見[持久化契約](../../../database/proposals/ux-v5/delivery/publication-persistence-contract.md)。

## 版本

| 項目 | 內容 |
| --- | --- |
| 基準 | `origin/dev@ce66a284514d8e95d59e5084e64d71901b612ec5`。遠端分支沒有其他 `publication/postgres_repository.py`。 |
| 實作 | `7f0ea69264e26f57e956826ab35eb01596dd8326`：repository、SQL 與 PostgreSQL 測試。 |
| 補測 | `17436b3f`：守門規則拒絕後的恢復路徑。產品碼與 SQL 自 `7f0ea692` 起未再修改。 |
| 候選 | 最後一筆提交只新增本文件與契約。完整候選 SHA 以 handoff 紀錄為準。 |

## 驗收對照

實作均在 [postgres_repository.py](../../../apps/api/src/modules/publication/postgres_repository.py)，案例均在 [test_ux5_postgres_recovery.py](test_ux5_postgres_recovery.py)。本卡為新增功能，沒有前版退修項目。

| 驗收項 | 案例 | 結果與限制 |
| --- | --- | --- |
| 完整實作 atomic 與 read，`is_fake` 為 False | `test_repository_keeps_the_existing_contract_and_production_guard`、`test_every_domain_field_is_stored_or_explicitly_derived`、`test_unmappable_state_is_refused_and_rolled_back`、`test_rows_from_before_the_proposal_are_refused_not_guessed` | 正式環境守門接受本 repository，拒絕記憶體版。每個領域欄位不是已儲存就是明列為推導，七種無法對應的變更全部回滾。 |
| 重啟後讀回相同版本、發布、快照與收件人 | `test_restart_reads_back_the_same_version_publication_audience_and_recipients`、`test_member_scoped_audience_survives_restart_and_stays_readable`、`test_commands_replay_the_original_response_after_restart`、`test_outbox_lease_retry_and_publish_state_survive_restart`、`test_job_retry_and_event_projections_survive_restart` | 寫入與讀回使用不同作業系統程序，整份狀態相等。三位候選中兩位收件、一位停用者保留排除原因，快照雜湊可由讀回的候選重算。 |
| 同一簽署事件重送或並行只發布一次 | `test_resent_signature_event_publishes_once_across_processes`、`test_parallel_signature_events_and_workers_publish_once`、`test_parallel_withdrawals_keep_one_result` | 兩個新程序重送均為 duplicate。四條連線同時收件並處理同一工作，只有一筆發布、一份快照與一筆 `publication.created`。 |
| 更正與撤回後仍可追溯原發布與收件人 | `test_correction_and_withdrawal_keep_the_original_publication_and_recipients`、`test_database_refuses_to_rewrite_published_evidence`、`test_early_revocation_and_dead_letter_redrive_survive_restart` | 更正由另一程序執行，原發布轉為 corrected 並連到替代版，建議版本、快照與收件人不變。資料庫直接拒絕改寫收件人、快照、候選與更正連結。 |
| 失敗時業務、稽核與 outbox 全部回滾 | `test_commit_failure_rolls_back_business_rows_audit_and_outbox_together`、`test_baseline_publication_gate_blocks_revoked_evidence_until_the_event_arrives` | 以延後 trigger 在 COMMIT 時製造失敗，並用不隨交易回滾的 sequence 證明確實走到該處。發布與撤回均無殘留，排除故障後原鍵可成功。撤回失敗後，服務依原行為以另一筆交易記錄拒絕稽核。 |
| 跨租戶存取遭拒 | `test_cross_tenant_access_is_refused_by_service_repository_and_rls`、`test_same_publication_flow_in_two_tenants_stays_separate`、`test_new_tables_force_rls_with_least_privilege`、`test_wrong_role_missing_grant_and_dead_connection_fail_closed` | 服務、repository 與 RLS 三層分別驗證。RLS 查詢刻意不帶租戶條件。執行中撤銷角色、表權限或強制 RLS 都會立即拒絕。 |
| 其他一致性 | `test_snapshot_does_not_mix_commits_between_tables`、`test_outbox_key_reused_by_another_actor_is_a_conflict` | 讀取途中插入撤回提交，仍得到單一版本的快照。不同操作者撞鍵時回 409，換鍵後成功。 |

## 測試有效性

在 `17436b3f` 的暫存副本每次移除一項防護，重跑 PostgreSQL 測試。副本已刪除，工作樹未改動。

| 移除的防護 | 失敗案例 |
| --- | --- |
| 租戶 advisory lock | 兩個 `test_parallel_*` |
| 提交前重讀核對 | `test_unmappable_state_is_refused_and_rolled_back` |
| REPEATABLE READ，改為 READ COMMITTED | `test_snapshot_does_not_mix_commits_between_tables` |
| 租戶歸屬檢查 | `test_cross_tenant_access_is_refused_by_service_repository_and_rls` |

## 執行結果

環境為 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pglast 8.9 與 pgserver 0.1.4 的 PostgreSQL 16.2。資料庫是暫存目錄內的 Unix socket 叢集，用畢刪除，不讀取環境 DSN。缺少 PostgreSQL 工具時測試會失敗，不會略過。

```bash
python -m pytest -q -p no:cacheprovider -ra tests/modules/publication
python -m pytest -q -p no:cacheprovider -ra tests/modules/publication/test_ux5_postgres_recovery.py
export PYTHONPATH=.:apps/api/src
python -m pytest -q -p no:cacheprovider -ra tests/modules/legendflow_delivery
python -m pytest -q -p no:cacheprovider -ra qa/test_ux_v4_delivery.py qa/test_ux_v4_research.py qa/test_cross_module_runtime.py qa/test_event_ordering.py qa/test_platform_runtime.py
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| publication 全部 | 72 | 0 | 0 |
| 其中本卡測試檔（PostgreSQL） | 23 | 0 | 0 |
| M09 `legendflow_delivery` | 228 | 0 | 0 |
| 研究、交付、事件順序與平台 QA | 31 | 0 | 0 |

`validate_docs.py`、`validate_contracts.py`、`validate_sql.py` 與 `check_public_repository.py` 均退出 0。`validate_sql.py` 不包含提案，本提案另以 pglast 解析，並由上述測試實際套用。

另以一次性腳本在同版 PostgreSQL 核對：

- M08 兩份提案在 M09 提案之前或之後套用均成功。
- 套用提案前後，`database/tests/` 三個檔案的斷言均全數通過（52、24、30）。種子資料在提案前或後載入，結果相同。

## 模擬範圍

上游會員、合約與已簽報告取自倉庫的合成種子，經正式 trigger 寫入。報告 bundle 與權益 port 是測試替身，但從同一資料庫讀取。依據內容、撤回證據與事件匯流排也是測試替身。沒有連接真實會員、簽章服務、通路或 broker。

## 剩餘工作

- **worker 需隔離單筆拒絕，正式啟用前必修。** 實測一筆簽章已撤銷但事件未到的工作，連續三輪都讓 `run_once` 中止，同批另一筆合法工作始終停在 `leased`。撤銷事件到達後，前者轉為死信，後者完成發布。其他持續性的資料不符不會自行恢復。修正位置在本卡範圍外的 `workers/tasks/publication/tasks.py` 或 `service.py`。
- `plugin.py` 仍使用記憶體 repository。正式組裝、依據資產 adapter、存量回填、保留期間與容量量測列於契約的「接回前尚須完成」。
- Antigravity2 獨審、同候選 CI 與合併由候選流程記錄。母卡的外部與營運驗收未執行。
