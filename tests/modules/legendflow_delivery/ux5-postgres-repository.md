# UX5-DELIVERY-DEV-11 驗證與接回紀錄

M09 的 PostgreSQL 儲存已由 DEV-8 交付，本卡直接沿用，只補兩件事：派送與事件轉送在單筆租約遺失時繼續處理同批其他項目，以及會員更新通道證明後的版本一致。成果接回 [UX5-DELIVERY](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的 W02、W03，原卡狀態、相依、S08.1 與 S08.2 差異表及全部驗收均不變。

## 版本與既有交付

| 項目 | 內容 |
| --- | --- |
| 基準 | `6abba3101cc0e71685b43c39a29284e967701f22` |
| 已有的儲存 | `d35864a0`（DEV-8，#414）。`postgres_repository.py`、`repository.py`、`automation.py`、`consumer.py` 與[提案 SQL](../../../database/proposals/ux-v5/delivery/persistence.sql) 都來自該版，本卡未修改。 |
| 缺少的隔離 | 基準的 `DispatchWorker.run_once` 與 `OutboxPublisher.run_once` 遇到 `worker_lease_lost` 即中止整批。DEV-10（#442）只修正 M08。 |
| 反例 | `2fdc4392`，只有測試，產品碼與基準相同。 |
| 實作 | `88b2bbe6`，修改 `service.py`、`tasks.py` 與測試。之後只新增本文件，完整候選 SHA 以 handoff 為準。 |

**與任務說明不同之處：** 卡片寫明 `plugin.py` 的正式組裝留待後續，但 DEV-8 已將 `plugin.register` 接上 `register_configured`。本卡沒有修改組裝，也沒有重新驗收正式入口。

**沒有新增 SQL。** 逐欄核對後沒有缺少的結構，因此未建立 `legendflow-persistence.sql` 與 `legendflow-persistence-contract.md`，以免與 DEV-8 的提案並存兩份來源。交易與身分規則仍以 [DEV-8 契約](../../../database/proposals/ux-v5/delivery/persistence-contract.md)為準。

## StoreState 的權威來源

「提案」指 DEV-8 的 `persistence.sql`，它已包含 `M09/001_legendflow_delivery.sql` 的三項內容，兩份不可疊加套用。

| StoreState 欄位 | 儲存位置 | 來源與寫入限制 |
| --- | --- | --- |
| `deliveries`、`delivery_by_idempotency_key` | `delivery.message` | 0001 加提案欄位。M09 為權威，依版本更新，索引在載入時重建。 |
| `attempts` | `delivery.attempt` | 0001，只能新增。 |
| `receipts`、`receipt_index` | `delivery.receipt` | 0001 加提案欄位，只能新增。 |
| `channel_bindings`、`binding_index` | `delivery.channel_binding` | 0001 加提案的遮罩目的地。依版本更新。 |
| `preferences`、`preference_index` | `delivery.communication_preference` | 提案，外鍵指向 `customer.consent`。 |
| `jobs`、`job_by_message`、`provider_pending` | `delivery.dispatch_job` | 提案。送出意圖的三個欄位須同時存在或同時為空。 |
| `publications`、`entitlements` | `delivery.publication_projection`、`entitlement_projection` | M08、M02 事件的投影，權威在來源模組。 |
| `consents`、`suppressions`、`identity_links` | `delivery.consent_projection`、`suppression`、`identity_link` | M01、M10 事件的投影。 |
| `terminated_customers`、`revoked_signatures`、`correction_links` | 同名的單數資料表 | M02、M07、M08 事件的投影，只能新增。 |
| `webhook_nonces` | `delivery.webhook_nonce` | 提案，只能新增。 |
| `automation_runs`、`automation_reviews` | `delivery.automation_run`、`automation_review` | 提案，只能新增。 |
| `audit_events` | `core.audit_event` 與 `delivery.audit_link` | M09 對前者只有新增權限，雜湊鏈位置存於後者。 |
| `outbox`、`inbox`、`idempotency` | `core.outbox`、`core.inbox`、`core.idempotency_record` | 0001 共用表，限 M09 的 producer 與 consumer。 |

`updated_at` 在更新時由資料庫寫入，工作列的 `version` 與事件的 `sequence_no` 也由資料庫決定。

租戶由 `Scope` 明確傳入，命令另帶操作者。PostgreSQL 的呼叫端都已提供租戶，缺少租戶時 repository 會拒絕。`OutboxPublisher.run_once` 的 `tenant_id` 仍可省略，只有記憶體版的既有測試使用這個形式，而該測試檔不在本卡範圍。

## 修正內容

- **單筆隔離：** 兩個 worker 只接住代碼為 `worker_lease_lost` 的 `ConflictError`，計入新增的 `lease_lost` 後繼續。其他衝突代碼、儲存錯誤與程式錯誤照常拋出。
- **逐筆續租：** 同批項目的租約同時到期，首筆太慢時其餘也會過期。現在每筆在呼叫外部之前重新取得 30 秒，前提是沒有其他 worker 接手。
- **以租約時點辨識持有者：** 原本 outbox 只比對 worker 名稱，重啟後沿用同名的 worker 會被舊程序覆寫。現在完成、失敗與續租都核對 `lease_until`，`DispatchWorker` 也將自己取得的時點傳給 `process_job`。
- **通道證明版本：** 會員以新證明重新綁定同一目的地時，資料列已更新為版本 2，服務卻回傳版本 1。現在證明內容改變也會遞增版本。

## 驗收對照

案例均在 [test_ux5_postgres_repository.py](test_ux5_postgres_repository.py)。

| 驗收項 | 案例 | 修正前 → 修正後 |
| --- | --- | --- |
| 重建後讀回，內容與版本一致 | `rebuilt_repository_reads_back_every_stored_record`、`renewed_channel_proof_keeps_the_returned_version` | 前者前後皆過：另一個作業系統程序讀回的內容，與每次提交時服務寫入的內容逐欄相同，並核對稽核鏈與回傳版本。後者回傳版本 1、儲存為 2 → 一致。 |
| 跨租戶拒絕 | `other_tenant_cannot_read_change_or_lease_deliveries` | 前後皆過。讀取、對帳、領取、轉送與偽造寫入都無效，原租戶資料不變。 |
| 交易失敗全部回滾 | `failed_receipt_commit_leaves_no_partial_write`（2 項） | 前後皆過。在提交時注入錯誤，訊息、回執、nonce、稽核、事件與冪等收據都不變，重送後各只增加一筆。 |
| 兩個實例只產生一筆邏輯訊息 | `two_instances_repeating_one_command_or_event_have_one_effect`、`two_workers_racing_for_the_same_jobs_send_each_message_once`（2 項） | 前後皆過。每個原鍵只送出一次，結果未知時只查詢原筆、不再送出。 |
| 派送首筆租約遺失 | `job_taken_over_before_processing`（4 項）、`job_taken_over_during_the_send`、`jobs_cancelled_after_leasing`、`slow_first_send` | 中止整批 → 其餘完成。新持有者的工作列與訊息逐欄不變。 |
| 轉送首筆租約遺失 | `event_taken_over_before_publishing`（2 項）、`event_taken_over_while_publishing`（6 項）、`every_event_is_published_under_a_full_lease` | 不同名時中止整批，同名時覆寫新租約 → 其餘完成，新租約不變。已被接手的事件不會由舊持有者送出。 |
| 其他錯誤仍須顯露 | `storage_failure_during_a_batch`、`other_errors_still_stop_the_batch`（5 項） | 前後皆拋出。前者在批次途中撤銷資料庫權限。 |

## 執行結果

環境為 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9 與 pgserver 0.1.4 的 PostgreSQL 16.2。資料庫是暫存目錄內的叢集，用畢刪除。依序套用 `database/migrations/` 全部 SQL 與 DEV-8 提案，M09 以非特權角色連線。缺少 PostgreSQL 工具時測試會失敗，不會略過。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -p no:cacheprovider --tb=short -rfEs <範圍>
```

| 範圍（均為 `88b2bbe6`） | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| `tests/modules/legendflow_delivery` 全部 | 258 | 0 | 0 |
| 其中本卡測試檔 | 30 | 0 | 0 |
| `tests/e2e/ux5_uat/test_delivery.py` | 82 | 0 | 0 |
| `qa` 全部 | 285 | 0 | 0 |

本卡 30 項中有 25 項使用 PostgreSQL，其餘 5 項為記憶體版的錯誤類型檢查。

**修正前對照：** 將最終測試檔放入基準版本的獨立工作樹，30 項為 **17 失敗、13 通過**，失敗項目正是上表標示有變化的案例。該次在 30 項全部跑完後、列印摘要前，工作樹被外部移除，因此只有進度列而沒有摘要。較早一版測試直接在基準產品碼上執行時有完整輸出，為 15 失敗、12 通過，其中 14 項是上述缺陷，1 項是測試本身的筆數預期錯誤，已更正。

`validate_sql.py`、`validate_contracts.py`、`validate_docs.py` 與 `check_public_repository.py` 均退出 0，差異沒有空白錯誤。

**CI：** `ci.yml` 對每個 `tests/modules/*/` 執行 pytest，會自動選入本卡測試。`requirements-dev.txt` 沒有 pgserver，CI 使用執行環境內建的 PostgreSQL。候選的 CI 結果由候選流程記錄。

## 限制與剩餘工作

1. 通路、權益、發布、報告、金鑰與 broker 都是合成替身，沒有連接外部服務。上游發布與收件人資料由測試直接建立。
2. 送出途中失去租約的事件會由新持有者再送一次，兩次使用相同的 `event_id`，正式 broker 或消費端須以此去重。
3. 單筆外部呼叫若超過 30 秒仍可能被接手。原結果不會覆寫新持有者，派送則改以原鍵查詢，不會重送。
4. 逐筆續租讓每個事件多一次資料列更新，正式流量下的鎖等待與容量仍待量測。
5. `RUNBOOK.md` 不在本卡範圍，尚未說明 `lease_lost`。該值持續偏高時，應檢查外部呼叫耗時與 worker 數量。
6. 正式 migration、存量回填、正式 adapter 與母卡的外部驗收依原卡處理。Antigravity2 獨審、同候選 CI 與合併由候選流程記錄。
