# UX5-RESEARCH-DEV-11 驗證與接回紀錄

原卡：[UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md)，接回 W05 與 UC-07 的原筆恢復。原卡的交付、相依與外部驗收不變。欄位對照、錯誤碼與限制見[儲存契約](../../../database/proposals/ux-v5/research/report-signature-persistence-contract.md)。

- 基準：`origin/dev@ce66a284514d8e95d59e5084e64d71901b612ec5`。開工時已核對遠端分支、開啟中的 PR 與全部歷史，沒有同功能實作或其他寫入者。
- 程式與測試版本：`726f9dd4be0217821fe628d3be19666600a15c93`。其後只加本文件與契約文件；候選 SHA 以 PR head 與 handoff 為準。
- 新增檔案共五個，未改任何既有檔案。

## 驗收對照

案例都在 [test_ux5_postgres_recovery.py](test_ux5_postgres_recovery.py)，實作在 [postgres_repository.py](../../../apps/api/src/modules/report_signature/postgres_repository.py)。

| 驗收項 | 案例 | 結果 |
| --- | --- | --- |
| 完整實作 atomic 與 read，`is_fake` 為 False | `test_repository_is_real_*`、`test_every_state_collection_reads_back_exactly_*`、`test_state_that_cannot_be_stored_exactly_is_refused`（15 組） | 每次命令後以新連線讀回，與服務產生的狀態逐欄相同，涵蓋 11 個集合。`audit_events` 只讀回原簽署請求那一筆，原因見契約。無法無損保存的狀態一律拒絕，資料不變。 |
| 重啟後讀回報告、覆核、簽署請求、簽署與撤銷 | `test_unknown_signature_is_recovered_across_processes_*` | 三個獨立程序依序執行，由第四個程序核對。含一筆已解除的退修，順序保留。 |
| 結果未知時查回原請求，不產生第二筆簽署 | 同上，另有 `test_lost_commit_acknowledgement_*`、`test_expiry_reconciliation_survives_restart`、`test_process_local_control_*` | 原鍵回原請求，關聯 ID 與 provider 編號相同，重啟後未再開 session。換鍵被拒。回呼兩次只有一筆簽章。對照組：記憶體版重啟後找不到原請求。 |
| 同鍵並行只有一筆，凍結版本不可改寫 | `test_concurrent_*`（4 案）、`test_frozen_signed_and_original_request_rows_*` | 以 Barrier 同步獨立連線，簽署請求、凍結與回呼各只成立一筆。直接下 SQL 改 11 個凍結欄位與 4 個原請求欄位均被拒。 |
| 交易失敗全部回復，跨租戶遭拒 | `test_commit_failure_rolls_back_*`（凍結、回呼、撤銷）、`test_callback_exception_*`、`test_database_signature_gate_*`、`test_tenants_are_isolated_*` | 在 COMMIT 階段注入失敗，以 sequence 證明確實到達。業務列、成功稽核、收據與 outbox 筆數不變，原鍵重試成功。隔離另以不帶租戶條件的 SQL 驗證 RLS。 |
| 實跑零略過，既有回歸通過 | 下表 | 通過。 |

## 命令與結果

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver 的暫存 PostgreSQL 16 叢集（僅 Unix socket，不讀外部 DSN）。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -ra --tb=short tests/modules/report_signature
```

| 項目 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| 開工前 `tests/modules/report_signature` | 71 | 0 | 0 |
| 本版同目錄 | 111 | 0 | 0 |
| 其中新增的 PostgreSQL 案例 | 40 | 0 | 0 |

`validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`check_public_repository.py` 均退出 0。`validate_sql.py` 不含提案目錄，兩份提案另由上述測試實際套用。

逐一破壞實作以確認案例有效，每次都還原：

| 破壞 | 失敗案例 |
| --- | --- |
| 移除提交前的讀回比對 | 12 |
| 移除租戶鎖的效果 | 4 個並行案例全部 |
| 讀取改為 READ COMMITTED | 1（跨表快照） |
| 覆核不依寫入順序載入 | 1（跨程序恢復） |
| 原請求關聯 ID 存錯 | 1（跨程序恢復） |

## 模擬範圍與未驗項

- 簽署 provider、資格登錄、案件與候選查詢是合成替身。物件儲存替身會以 `longhao_m07` 身分寫入真實的 `core.object_asset`，讓外鍵生效。
- 到期對帳、事件消費與 outbox 發送使用正式 worker 程式，搭配本地 bus。
- 同版 CI 由 handoff 觸發，結果以 GitHub bus 紀錄為準。CI 沒有 pgserver，會改用 runner 的 PostgreSQL 16+；若找不到會明示略過，審查時請確認略過數為 0。
- 未做容量、災難復原、正式部署或真實 provider 驗證。

## 剩餘工作

1. 正式組裝：由宿主提供 DSN、租戶、保留期間與正式 port，並在 `plugin.py` 注入 repository。目前仍使用記憶體版。
2. 提案提升為正式 migration，先處理契約列出的四項前置決定。
3. `InboxReceipt` 補齊 envelope 欄位後，將 `report.consumer_receipt` 併回 `core.inbox`。
4. 提交失敗時 provider 端的無主 session，須調整 `service.py` 的呼叫順序。
