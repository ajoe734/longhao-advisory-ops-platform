# UX5-DELIVERY-DEV-10 驗證與接回紀錄

本卡讓 M08 以明確的 host 接上 DEV-9 的 PostgreSQL repository，並讓批次工作在單筆租約遺失時繼續處理其他項目。成果接回 [UX5-DELIVERY](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的 W04，原卡狀態、相依與外部驗收均不變。儲存介面以 [DEV-9 契約](../../../database/proposals/ux-v5/delivery/publication-persistence-contract.md)為準，未修改 repository、`service.py`、SQL 或 migration。

## 版本

| 項目 | 內容 |
| --- | --- |
| 基準 | `origin/dev@356485ad1224f0443992f3b012274b245480b8c3`，已含 DEV-9 的 `29606ee5d2efe97417c6bfcf10a3a79cdc881996`。dev 上沒有既有的正式組裝或批次隔離。 |
| 重現 | `dae5fe08bfd71d69e51c4210e54a00c8ad7a6eee`：只有測試，產品碼與基準相同。 |
| 實作 | `9c4f498e7b6af70b254b61c8396d14cedb7b9338`：`plugin.py`、`tasks.py` 與最終測試。 |
| 候選 | 實作之後只新增本文件。完整候選 SHA 以 handoff 與 PR head 為準。 |

## 組裝方式

```python
runtime = PlatformRuntime.bootstrap(config, authenticator=verified, discover_modules=False)
runtime.m08_host = M08Host(repository, content_assets, evidence, report_bundles, audiences, bindings)
runtime.discover_modules()
```

- 正式組裝只在 `synthetic_providers=False` 且提供 `M08Host` 時成立。repository 須為 `PostgresPublicationRepository`，其餘介面須明確宣告 `is_fake = False` 並具備所需方法，身分驗證也不可為合成版。檢查全部通過後才建立服務與路由。
- 合成組裝只在 development 或 test、`synthetic_providers=True` 且沒有 host 時成立。其他組合一律拒絕註冊，module discovery 會將 M08 標為 broken。
- 一個 host 只服務 repository 綁定的租戶，其他租戶的身分在呼叫任何介面前即回 403 `TENANT_NOT_SERVED`。需要多租戶時，每個租戶各自組裝。
- 註冊後由 `runtime.m08_publication` 取得同一個服務，供事件消費者與 worker 使用。註冊本身不會啟動 worker 或對外發送。
- M08 路由只開放員工與服務身分。會員未綁定客戶時回 `CUSTOMER_BINDING_REQUIRED`，已綁定者仍依原規則回 `PRINCIPAL_NOT_ALLOWED`。

`WorkerResult` 新增 `lease_lost`，記錄已由其他 worker 接手的筆數，不計入已發布、重試或死信。兩個 worker 處理每筆之前都會先確認租約仍屬自己，因此不會送出別人持有的事件，也不會重做別人已完成或已排定重試的工作。

## 驗收對照

案例均在 [test_ux5_postgres_composition.py](test_ux5_postgres_composition.py)。舊版結果是以最終測試檔搭配 `356485ad` 的 `plugin.py` 與 `tasks.py` 執行。

| 驗收項 | 案例 | 舊版 → 修正版 |
| --- | --- | --- |
| 正式模式缺介面或傳入 Fake 時，掛載前拒絕 | `test_configured_mode_without_a_host_never_mounts`、`test_mixed_or_unknown_modes_never_mount`、`test_host_with_a_missing_or_fake_interface_never_mounts` | test 與 development 缺 host 時仍掛載記憶體版 → 全部拒絕且沒有路由。六個介面各試四種無效值（缺少、Fake、未宣告、無方法），production 與 test 各一次。 |
| 合成模式才使用記憶體版 | `test_memory_repository_is_only_used_by_the_explicit_synthetic_mode` 與上列拒絕案例 | 合成模式行為不變，前後皆通過。 |
| 重建 runtime 後讀回相同資料 | `test_rebuilt_runtime_reads_back_the_published_and_withdrawn_state` | 舊版沒有 `M08Host` → 兩個作業系統程序各自由 `plugin.register` 組裝。第一個經 HTTP 建立並撤回，發布由 worker 執行。第二個讀回的狀態、受眾快照、稽核與 outbox 完全相同，原鍵重送得到原回應。 |
| 另一租戶無法讀取或撤回 | `test_another_tenant_cannot_read_or_withdraw_the_publication`、`test_unusable_identities_are_refused_before_storage` | 舊版沒有 `M08Host` → 經原租戶 host 為 403。經另一租戶自己的 host 為 404，清單為空，原發布不變。 |
| 首筆工作租約遺失，其餘完成 | `test_lost_job_lease_does_not_stop_the_rest_of_the_batch`、`test_job_finished_by_another_worker_is_not_handled_again` | `worker_lease_lost` 中止整批 → 第二筆完成，首筆仍由接手者持有且未計為已發布，接手者可接續完成。 |
| outbox 租約遺失，其餘處理且不重複 | `test_lost_outbox_lease_does_not_stop_or_repeat_the_other_events` | `worker_lease_lost` 中止整批 → 三筆中，一筆在送出前、一筆在送出途中被接手，第三筆仍完成。重跑只處理前兩筆，不再送第三筆。 |
| 資料庫或程式錯誤不得吞掉 | `test_storage_failure_during_a_batch_is_not_a_lost_lease`、`test_other_errors_still_stop_the_batch` | 前後皆拋出。前者在批次途中撤銷資料庫權限，後者涵蓋其他衝突碼與程式錯誤。 |

在實作提交的暫存副本逐一移除防護後重跑本卡 24 項，未列出的案例均通過。副本已刪除。

| 移除的防護 | 失敗案例 |
| --- | --- |
| 工作處理前的租約確認 | `test_job_finished_by_another_worker_is_not_handled_again` |
| 事件送出前的租約確認 | `test_lost_outbox_lease_does_not_stop_or_repeat_the_other_events` |
| 錯誤碼比對，改為隔離所有 `ConflictError` | `test_other_errors_still_stop_the_batch` 其中 2 項 |
| 例外類型，改為隔離所有例外 | 上列案例 4 項全部，以及 `test_storage_failure_during_a_batch_is_not_a_lost_lease` |
| host 的租戶檢查 | `test_another_tenant_cannot_read_or_withdraw_the_publication` |
| host 的介面檢查 | `test_host_with_a_missing_or_fake_interface_never_mounts` |

## 執行結果

環境為 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9 與 pgserver 0.1.4 的 PostgreSQL 16.2。資料庫是暫存目錄內的 Unix socket 叢集，用畢刪除，不讀取環境 DSN。依序套用 `database/migrations/` 全部 SQL、`M08/001_publication.sql` 與 DEV-9 的 `publication-persistence.sql`。缺少 PostgreSQL 工具時測試會失敗，不會略過。

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -p no:cacheprovider --tb=short -rfEs <範圍>
```

下表均在實作提交 `9c4f498e` 執行，退出碼皆為 0。之後只新增本文件。

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| `tests/modules/publication` 全部 | 96 | 0 | 0 |
| 其中本卡 `test_ux5_postgres_composition.py` | 24 | 0 | 0 |
| `tests/modules/legendflow_delivery` | 228 | 0 | 0 |
| `tests/modules/service_cases` | 306 | 0 | 0 |
| `tests/modules/matching` | 83 | 0 | 12 |
| `qa` 全部 | 285 | 0 | 0 |

matching 的 12 項略過是該模組限定在 hosted CI 執行的 PostgreSQL 案例，與本卡無關。舊版重現為同一測試檔 17 失敗、7 通過，退出碼 1。

`validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`check_public_repository.py` 與 `python3 -m longhao_platform.main --check` 均退出 0。

**CI 選入情形：** `.github/workflows/ci.yml` 的 `contracts-and-documentation` 工作會對每個 `tests/modules/*/` 目錄執行 pytest，因此自動選入本卡 24 項。`requirements-dev.txt` 已固定 pgserver，PostgreSQL 案例在該工作內執行。`database-runtime-and-isolation` 工作不執行 pytest，也不套用提案 SQL，不能作為本卡證據。候選的 CI 結果由候選流程記錄。

## 模擬範圍

身分驗證、客戶綁定與撤回證據是測試內的固定宣告。內容資產、報告包與受眾介面讀寫同一個資料庫，上游會員、合約與已簽報告取自倉庫的合成種子。測試固定服務時鐘，因為合成報告只在特定時間有效。沒有連接真實會員、簽章服務、通路或 broker。

## 剩餘工作

1. **`publication_evidence_rejected` 仍會中止整批，正式啟用 worker 前必須處理。** 本卡規定只隔離租約遺失，其他例外照常拋出，DEV-9 的 `test_baseline_publication_gate_blocks_revoked_evidence_until_the_event_arrives` 也固定了這個行為。持續被資料庫守門規則拒絕的工作會一再擋住同租戶較晚的發布。需另行決定轉為有界重試或死信，並同步修改該測試。
2. **`service.py` 的租約檢查不完整。** `process_publish_job` 只拒絕由他人持有的租約，不拒絕已被他人完成並釋放的工作。本卡在 worker 端先行確認。確認與發布是兩筆交易，若兩者之間租約到期且接手者已處理完畢，仍可能重做。發布本身有唯一性保護，不會重複發布，但可能略過重試等待或死信重驅。徹底修正須改 `service.py`。
3. **送出途中失去租約的事件會再送一次。** 兩次使用同一個 `event_id`，正式 broker 或消費端須以此去重。
4. 正式 adapter、存量回填、保留期間與容量量測仍依 DEV-9 契約的「接回前尚須完成」處理。
5. Antigravity2 獨審、同候選 CI 與合併由候選流程記錄。母卡的外部與營運驗收未執行。
