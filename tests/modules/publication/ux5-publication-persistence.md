# UX5-DELIVERY-DEV-13 驗證與接回紀錄

M08 的 PostgreSQL 儲存已由 DEV-9 與 DEV-10 完成並合併，本卡不重做。經 Supervisor 於 2026-12-23 縮小範圍，本卡只補一項正式回歸：M08 收件交易在 COMMIT 失敗時的回滾與重送。成果接回 [UX5-DELIVERY](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的 UC-08-A 與 UC-08-C，母卡狀態、相依與外部驗收均不變。

## 版本

| 項目 | 內容 |
| --- | --- |
| 儲存實作 | UX5-DELIVERY-DEV-9，PR #430，候選 `aaf429c031b24ec9471c0e43e9223160862ce5bd`，合併 `29606ee5d2efe97417c6bfcf10a3a79cdc881996`。含 repository、SQL 提案與[持久化契約](../../../database/proposals/ux-v5/delivery/publication-persistence-contract.md)。 |
| 正式組裝 | UX5-DELIVERY-DEV-10，PR #442，候選 `caf3bfb9b3be356e673daaba5bedd02d6743cac1`，合併 `c1cc483b40efba4ac8677f58e3bde3130b1325b7`。含 `plugin.py` 的 host 與 worker 租約隔離。 |
| 本卡基準 | `origin/dev@66d522ca89edc8b5c0649b8a9c4c34b106a91537`。M08 模組、worker 與 SQL 提案自 DEV-10 合併後沒有變動。 |
| 本卡測試 | `ff1b46f5d25b3718c35ed26886a84bb6d216a2ca`：只新增 `test_ux5_publication_postgres_store.py`。 |
| 候選 | 測試之後只新增本文件。完整候選 SHA 以 handoff 與 PR head 為準。 |

產品碼、SQL、契約、`plugin.py` 與 migration 均未修改。

## 本次新增

DEV-9 的 COMMIT 失敗案例只涵蓋發布與撤回。收件是更早的另一筆交易，原先沒有對應案例。新案例以延後 trigger 在 COMMIT 時製造失敗，並由錯誤的 DETAIL 帶回交易當時已寫入的列，證明各類資料確實寫入後才回滾。

| 案例 | 失敗時已寫入 | 回滾後與重送結果 |
| --- | --- | --- |
| `test_signature_event_commit_failure_leaves_nothing_and_a_resend_publishes_once` | inbox 1 筆、待處理工作 1 筆、報告投影 1 筆、稽核 1 筆 | 全部消失，worker 無工作可做。兩個新程序先後收到同一事件，第一個完成發布，第二個為 duplicate。最後只有一筆發布與一筆 `publication.created`。 |
| `test_revocation_event_commit_failure_leaves_nothing_and_a_resend_blocks_publication` | inbox 1 筆、撤銷簽章 1 筆、稽核 1 筆；既有工作改為死信，既有報告投影改為已撤銷 | 既有列恢復原值，新增列消失。重送後只生效一次，新程序的 worker 不發布。 |

兩案都另外確認：

- 錯誤為可重試的 503，訊息不含資料庫內容。
- 重建的 repository 讀到的整份狀態與事件前相同。
- 同一 `event_id` 換成其他內容（雜湊正確）時回 `inbox_payload_mismatch`，資料不變。

收件交易本身不產生 outbox 事件，所以 outbox 在失敗前後都是 0。outbox 的回滾由發布與撤回案例驗證。

## 驗收對照

「DEV-9」指 [test_ux5_postgres_recovery.py](test_ux5_postgres_recovery.py)，「DEV-10」指 [test_ux5_postgres_composition.py](test_ux5_postgres_composition.py)，「本卡」指 [test_ux5_publication_postgres_store.py](test_ux5_publication_postgres_store.py)。

| 驗收項 | 案例 | 限制 |
| --- | --- | --- |
| 重建後讀回系列、版本、發布、受眾快照與收件人 | DEV-9 `test_restart_reads_back_the_same_version_publication_audience_and_recipients`；DEV-10 `test_rebuilt_runtime_reads_back_the_published_and_withdrawn_state` | 無 |
| 更正與撤回後仍可查得原事實；已撤銷簽章在重啟後仍阻擋發布 | DEV-9 `test_correction_and_withdrawal_keep_the_original_publication_and_recipients`、`test_early_revocation_and_dead_letter_redrive_survive_restart`；本卡撤銷案例 | 無 |
| 同鍵重送不產生第二筆發布或 outbox；同鍵異內容遭拒 | DEV-9 `test_commands_replay_the_original_response_after_restart`、`test_resent_signature_event_publishes_once_across_processes`；本卡兩案 | 命令以 `Idempotency-Key`、事件以 `event_id` 識別，兩者分別驗證。 |
| 發布、稽核、outbox、inbox、工作與冪等收據同交易提交，失敗時全部回滾 | 發布與撤回：DEV-9 `test_commit_failure_rolls_back_business_rows_audit_and_outbox_together`；收件：本卡兩案 | 收件、發布、撤回是三筆獨立交易，各自完整提交或回滾，不是六類資料共用一筆交易。 |
| 並行發布同一版本只有一筆成立 | DEV-9 `test_parallel_signature_events_and_workers_publish_once` | 四條連線並行。本卡的重送是先後執行，不作為並行證據。 |
| 非特權角色在強制 RLS 下無法讀寫其他租戶 | DEV-9 `test_new_tables_force_rls_with_least_privilege`、`test_cross_tenant_access_is_refused_by_service_repository_and_rls`；DEV-10 `test_another_tenant_cannot_read_or_withdraw_the_publication` | `revoked_signature` 與 `entitlement_projection` 已驗證強制 RLS，前者也驗證跨租戶寫入遭拒，但沒有逐表的跨租戶讀取案例。 |
| PostgreSQL 專測零略過，既有測試全部通過 | 見下節 | 無 |
| 候選 SHA、可重現命令、同版 CI 與 Claude 獨審 | 命令見下節 | CI 與獨審在 handoff 後由候選流程記錄，目前未完成。 |

## 執行結果

在 `ff1b46f5` 執行，環境為 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9 與 pgserver 0.1.4。

```bash
python3 -m pip install -r requirements-dev.txt -r requirements-db-local.txt -e apps/api
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -p no:cacheprovider -ra tests/modules/publication
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| `tests/modules/publication` 全部 | 98 | 0 | 0 |
| 其中本卡新增 | 2 | 0 | 0 |

`validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`check_public_repository.py` 與 `python3 -m longhao_platform.main --check` 均退出 0。

**CI：** `contracts-and-documentation` 工作會執行每個 `tests/modules/*/` 目錄，因此自動選入本卡案例。CI 只安裝 `requirements-dev.txt`，不含 pgserver，測試改用 runner 內建的 PostgreSQL。兩者都沒有時測試會失敗，不會略過。DEV-10 紀錄寫 pgserver 固定於 `requirements-dev.txt`，實際是在 `requirements-db-local.txt`。

## 測試有效性

現行產品碼沒有此缺陷，新案例在現版直接通過，因此沒有「舊版失敗」的紀錄。改在暫存副本逐一植入缺陷，重跑全部 98 項。當時的提交是 `e87427ba`，M08 程式與測試和 `ff1b46f5` 相同。未植入缺陷的副本 98 項全過。

| 植入的缺陷 | 本卡兩案 | 既有 96 項 |
| --- | --- | --- |
| 稽核改在另一筆交易寫入 | 皆失敗 | 全部通過，未能發現 |
| 移除同事件異內容的比對 | 皆失敗 | 全部通過，未能發現 |
| 寫入 inbox 前先行提交 | 皆失敗 | 5 項失敗 |
| 吞掉資料庫錯誤 | 皆失敗 | 3 項失敗 |
| 移除 inbox 去重 | 皆失敗 | 4 項失敗 |

## 模擬範圍

資料庫是暫存目錄內的叢集，套用正式 migration 與兩份 M08 提案，並以非特權登入角色執行正式 repository、consumer 與 worker。上游會員、合約與已簽報告取自倉庫的合成種子。報告包、受眾與依據內容介面是測試替身。沒有連接真實會員、簽章服務、通路或 broker，也沒有發送通知。

## 剩餘工作

- **`publication_evidence_rejected` 仍會中止 `PublicationWorker.run_once` 的整批工作，正式啟用 worker 前必須處理。** 本卡未改產品碼，建議另開卡，說明見 [DEV-10 紀錄](ux5-postgres-composition.md)的剩餘工作。
- 正式 adapter、存量回填、保留期間與容量量測依持久化契約的「接回前尚須完成」處理。
- 母卡的外部與營運驗收未執行。
