# M04 AML/CFT worker 操作手冊

本手冊只適用本機／測試 provider；不得用來啟動真實名單查詢、通報或外部 production 存取。

## 告警與判讀

- `m04_screening_dispatch_manual_required`：`ScreeningDispatchWorker` 呼叫名單 provider 逾時／失敗；screening 已標記 `error`，`manual_required=true`，job 已 dead-letter。禁止直接把 screening 標成 `clear`；officer 必須另外發起新的 `start_aml_screening`。告警只含 provider 名稱，不含客戶個資。
- `m04_outbox_oldest_age_seconds > 30`：先確認 DB 可用、lease 是否過期、worker clock offset，再看 `last_error_code`。`aml.case_changed` 與 `business_clearance.changed` 都只含安全摘要欄位，重送不會洩漏案情。
- `m04_inbox_sequence_gap`：保留 retry receipt，等待前序事件或由權威來源（M01/M02/M03）重建；不可直接把 sequence 標成 applied。
- 到期複核：`ReviewDueWorker` 只就同一關係最新主管核決案登錄的日期開案。已有進行中的複核，或舊案已由後續核決取代時，不開案。
- legal hold：`RetentionSweeper` 對 `legal_hold=true` 的案件一律回報 `skipped_hold`，不嘗試刪除或解除限制；只有新的核定動作可以解除 hold。

## 合成故障恢復演練

1. 呼叫 `start_aml_screening` 建立一筆 screening；將 `FakeScreeningProvider.failure_mode` 設為 `"timeout"`。
2. 執行 `ScreeningDispatchWorker.run_once("m04-drill")`；確認 screening 變為 `state=error`、`manual_required=true`，dispatch job 變為 `dead_letter`。
3. 確認 `get_business_clearance` 回傳 `decision=pending`（不是 `approved`），且 telemetry 的 `dependency_failure("screening_provider")` 計數增加。
4. 清空 failure mode 後，officer 另發一次 `start_aml_screening`（新的 idempotency key），確認新 screening 可正常 dispatch。
5. 對帳 screening／case／clearance 數量與 audit correlation；將演練結果標示為 `FAKE_PROVIDER`。

## 還原後啟動

還原環境先停 `OutboxPublisher`／`ScreeningDispatchWorker`，核對 inbox/outbox、screening 狀態與 provider lookup。只有確認未知結果後才恢復排程；真實名單 provider 尚未接線時維持 `NOT_CONNECTED`。

## DEV-9 持久化組裝與隔離演練

以下設定交部署與資料 steward 核對。不得在營運資料庫執行測試、授權或自動套用提案。

1. API 和 worker 安裝相同的 psycopg 3 版本。由秘密管理服務提供 `LONGHAO_M04_DATABASE_URL`，使用專屬、非 superuser、無 BYPASSRLS、可切換至 longhao_m04 的登入。禁止將值寫入 log、命令列或 Git。正式配置關閉 synthetic providers。
2. 核對 0001–0004、M04/001、M04/002 和 DEV-8 SQL 及 [未核定差異](../../../tests/modules/aml_cft/ux5-persistence-recovery.md)。M04 需 SELECT/INSERT 受限表，僅篩檢、案件及聲明需要 UPDATE。core.audit_event 僅 INSERT。連線、ACL 或 RLS 不符會拒絕建立 repository。每次交易設定 LOCAL ROLE 與 app.tenant_id，提交後不沿用上下文。
3. 在 `PlatformRuntime.bootstrap(..., discover_modules=False)` 後、`runtime.discover_modules()` 前，由可信組裝端注入 `runtime.aml_adapters = AmlAdapters(archive, screening, evidence, applications, original_payments)`。正式申報通路仍關閉。缺少必要設定時 register 拋錯，平台 discovery 將 M04 標為 broken，readiness 503。不可忽略或另掛測試 router。只有明確的 test 或 development 合成測試環境能使用記憶體 fixture。
4. archive 的 put/get 必須提供租戶隔離、物件版本、KMS key_ref、保留政策及逐字內容，seal/unseal 綁 tenant 和 action_id。qualification 和 receipt_original 必須供應可追溯原件，空值拒絕。失敗回滾不會提交物件索引，外部預寫的孤立物件交保全流程對帳，禁止逕刪。一般冪等資料預設不自動過期，保留政策待核定。不可清掉已完成 dispatch 的 checkpoint 或原意圖。
5. worker 從受信任訂閱取得 tenant_id，建立 `configured_workers(tenant_id, archive, screening, publisher)`，排程呼叫 `run_once(worker_id)`。consumer.consume 拒絕不符訂閱的租戶。直接呼叫獨立 dispatcher 或 publisher 的 run_once 須傳 tenant_id。只接收已驗證來源的事件。先確認 SYSTEM_ACTOR_ID 及各執行人已由負責模組合法對應，禁止代建人員或用管理連線執行 worker。

### 申報失聯與回復

停新送件，保留案件鎖版及原始請求。以仍具權限的原提交者查受限申報，對照提交意圖、案件版、成功 audit、M04 outbox 和冪等紀錄。以原租戶、鍵、If-Match 及完整本文重播。意圖已提交時僅 lookup，取得原回執會另筆提交。查無、通路不符或無法驗證時維持 202，由專責追查。已存回執直接讀回。禁止換鍵重送、從歷史 action 回填、改寫版本或人工解除限制。偵測原件或收據定位異常時停寫並核對原件、摘要及保留狀態。

僅在隔離測試環境執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_persistence_recovery.py`。測試自行建立臨時 Unix socket 叢集，不取用外部 DSN。未安裝 pgserver 或可用的本機 PG16+ 時，PG 案例會標示 skip，不能據此通過。通路、物件、資格及身分均為合成，真實申報仍為 NOT_CONNECTED。
