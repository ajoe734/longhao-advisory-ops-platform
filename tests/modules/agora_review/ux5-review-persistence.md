# UX5-RESEARCH-DEV-14 驗收對照與回滾補測

原卡是 [UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md)，接回 UC-06 退修、再次覆核與舊版留存。原卡的交付、相依與外部驗收不變。

**實作來自 UX5-RESEARCH-DEV-12**（PR #440，合併提交 `838c2afc70a173878213838f6ae7bd55af5c25e7`），包含 [postgres_repository.py](../../../apps/api/src/modules/agora_review/postgres_repository.py)、[SQL 提案](../../../database/proposals/ux-v5/research/agora-review-persistence.sql)與[持久化契約](../../../database/proposals/ux-v5/research/agora-review-persistence-contract.md)。本卡開工時發現已有等價實作，因此只補測試與本文件，不改產品碼。卡片列出的 `review-persistence.sql` 與 `review-persistence-contract.md` 也不另建，以免同一份結構有兩個版本。

## DEV-12 的回滾涵蓋與本卡補測

DEV-12 的 `test_failed_audit_or_outbox_write_rolls_everything_back` 在 COMMIT 時拒絕 outbox 或稽核列，只測請求退修與接收結果兩個命令。

| 失敗情境 | DEV-12 | 本卡新增 |
| --- | --- | --- |
| inbox（`review.event_receipt`）寫入失敗 | 無 | 建立案件、標記過期、延後事件補套用，共三種事件 |
| 事件的稽核寫入失敗，inbox 須一併回滾 | 無 | 同上三種事件 |
| 冪等收據寫入失敗 | 無 | `core.idempotency_record` 與 `review.command_response` 各測四個命令 |
| COMMIT 時資料庫拒絕 | 請求退修、接收結果 | 三種事件（inbox 與稽核各測一次），以及派案、開啟對話 |
| COMMIT 時連線中斷 | 無 | 三種事件（inbox 與稽核各測一次）與四個命令 |

案例在 [test_ux5_review_postgres_store.py](test_ux5_review_postgres_store.py)，共 10 案：事件 6 案、命令 4 案。每一步都重建 repository 與服務，並依序確認：

1. 失敗確實發生在指定的表。計數用的 sequence 不隨交易回滾，驅動層的錯誤類型也須相符。
2. 重建後讀回的整份狀態與失敗前相同。另以管理連線逐列比對 M06 可寫的全部 13 張表，不經 RLS 與 repository。
3. 以原冪等鍵（事件則為原 envelope）重送，成立一次，每張表增加的列數符合預期。
4. 再送一次，得到重送結果，不再增加業務列、稽核、outbox、inbox 或收據。

命令失敗後會留下兩種列，它們都屬於另外提交的交易，不是殘留：

- 一筆 `denied` 稽核，原因為 `review_persistence_unavailable`。失敗的命令沒有留下成功稽核。
- 接收結果時，已驗簽回呼的 nonce。它先行提交，重送必須使用新的 nonce。

事件消費失敗時沒有這兩種列，13 張表完全不變。

**新案例沒有揭露實作缺陷。**

## 驗收對照

下表未註明的案例都在 DEV-12 的 [test_ux5_postgres_recovery.py](test_ux5_postgres_recovery.py)。

| 驗收項 | 案例 |
| --- | --- |
| 重建後讀回案件、候選投影、對話、退修要求與結果，原稿及舊版本不變 | `test_restart_readback_replays_original_receipt_and_etag`、`test_rework_supersede_and_draft_records_survive_restart`、`test_database_refuses_to_rewrite_review_evidence` |
| 同鍵只寫一次，同鍵異內容遭拒，nonce 重啟後仍阻擋重放 | `test_restart_readback_replays_original_receipt_and_etag`、`test_reused_key_with_other_content_conflicts_after_restart`、`test_webhook_nonce_replay_is_rejected_after_restart` |
| 案件、稽核、outbox、inbox 與收據同一交易提交，失敗全部回滾 | `test_failed_audit_or_outbox_write_rolls_everything_back`；本卡的 `test_failed_inbox_or_audit_write_leaves_no_trace_of_the_event` 與 `test_failed_receipt_write_or_commit_leaves_no_trace_of_the_command` |
| 並行更新同一案件版本只有一筆成功 | `test_parallel_commands_with_different_keys_admit_one_version`：一筆得到 ETag `"2"`，另一筆得到 `stale_version` |
| 強制 RLS 下無法讀寫其他租戶資料 | `test_cross_tenant_access_is_refused_by_service_repository_and_rls`、`test_new_tables_force_rls_with_least_privilege`、`test_same_flow_in_two_tenants_stays_separate` |
| PostgreSQL 專測零略過，既有測試通過 | 見「執行結果」 |
| 候選 SHA、可重現命令、同版 CI、Claude2 獨審 | 命令見「執行結果」。候選 SHA、CI 與審查結論以 handoff 及 GitHub bus 的紀錄為準，撰寫本文件時尚未產生 |

## 執行結果

起點為 `origin/dev@1a0bc9fb`。環境為 pgserver 提供的暫存 PostgreSQL 16 叢集，不讀取環境 DSN，用畢刪除。

```bash
python3 -m pytest -q -ra tests/modules/agora_review
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| 起點，未加本卡案例 | 110 | 0 | 0 |
| 加入本卡 10 案 | 120 | 0 | 0 |

缺少 PostgreSQL 工具時，案例會以錯誤結束，不會略過。

### 測試有效性

在暫存副本把指定資料改由另一條連線、另一筆交易提交，再分別執行兩個測試檔。提交順序會影響結果，所以分開測：

- **先提交**：另一筆交易在主交易提交之前就已提交。主交易之後失敗，這些資料會殘留。
- **後提交**：主交易提交之後才寫入。這筆寫入失敗時，主交易的資料已經成立。

未改動的對照組為 10 與 58 案全部通過。下表是各檔失敗的案數。

| 拆出原交易的資料 | 順序 | 本卡（10 案） | DEV-12（58 案） |
| --- | --- | --- | --- |
| inbox | 先提交 | 3：稽核故障的事件案例 | 0 |
| inbox | 後提交 | 3：inbox 故障的事件案例 | 1：並行首次寫入 |
| 冪等收據 | 先提交 | 0 | 3：回滾 2 案、上游列缺少 1 案 |
| 冪等收據 | 後提交 | 4：全部命令案例 | 3：並行 2 案、無法保存的狀態 1 案 |
| 稽核 | 先提交 | 4：inbox 與命令收據在 COMMIT 失敗或斷線的案例 | 1：回滾（outbox 故障） |
| 稽核 | 後提交 | 3：稽核故障的事件案例 | 1：回滾（稽核故障） |

六種突變都至少有一個測試檔失敗。冪等收據先提交時，本卡沒有案例失敗，由 DEV-12 的 `test_failed_audit_or_outbox_write_rolls_everything_back` 兩案抓到。

## 退修紀錄

候選 `5723de39ab0b0120e4e19a28693e93244e9e2721` 由 Claude2 獨審退修，產品碼沒有發現缺陷。

| 項目 | 修改 | 舊候選 → 修正後 |
| --- | --- | --- |
| F1：只測了 inbox 自己失敗，沒測其他列失敗時 inbox 也回滾 | 事件案例增加 `core.audit_event` 故障，寫入拒絕、COMMIT 拒絕與斷線各一案，並依新範圍改名 | inbox 先提交的突變：舊測試檔 7 案全部通過，沒有抓到；修正後 3 案失敗。未突變的產品碼 10 案全部通過 |
| F2：「測試有效性」沒寫提交順序，部分結果與實際不符 | 改寫上一節，兩種順序都重新執行 | 文件更正，以上表取代舊表 |

## 正式組裝缺口

**[plugin.py](../../../apps/api/src/modules/agora_review/plugin.py) 尚未組裝 PostgreSQL 儲存。** `register()` 固定建立 `InMemoryRepository`、`FakeServant`、`FakeArtifactDiff` 與合成 webhook 密鑰，產品碼中沒有任何地方建立 `PostgresAgoraReviewRepository`。因此宿主目前的 M06 資料在重啟後會消失；正式環境設定下，服務會拒絕這些替身，M06 無法啟用。

依卡片範圍，本卡只回報這個缺口。合併後須另行續派正式宿主裝配，其餘接回事項見[持久化契約](../../../database/proposals/ux-v5/research/agora-review-persistence-contract.md)的「接回前尚須完成」。

## 模擬範圍與未驗項

- Servant、差異比對與 webhook 密鑰是模組既有的本地替身，候選、人員與資產是合成列。沒有連接外部服務。
- 失敗由測試用 trigger 注入。連線中斷是在交易提交前終止資料庫 session，**不含提交已成立、但確認訊息遺失的情況**。
- 開啟對話時會先在交易外呼叫 Servant。資料庫回滾不會撤回該外部呼叫，重送時以相同冪等鍵再次呼叫。真實 Servant 是否依該鍵去重，本卡未驗證。
