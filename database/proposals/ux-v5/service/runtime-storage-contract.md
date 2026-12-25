# M13 可重啟交易儲存的 PostgreSQL 提案

本提案接回 UX5-SERVICE 的持久化工作包；原卡 UX5-SERVICE 保留原交付與外部驗收。驗證紀錄見
[tests/modules/service_cases/ux5-persistence-recovery.md](../../../../tests/modules/service_cases/ux5-persistence-recovery.md)。

## 適用條件

資料 steward 仍負責正式 migration、編號與衝突裁決。測試從空白 PostgreSQL 16 資料庫開始，依序套用
`database/migrations/` 全部 SQL（0001 至 0010），最後套用 [persistence.sql](persistence.sql)；此檔已
carry over 既有 `database/proposals/M13/001_service_cases.sql` 的全部內容，單獨套用 persistence.sql
即為完整 schema，兩者疊加也是冪等的（皆用 `IF NOT EXISTS`／`IF NOT EXISTS (SELECT ... pg_constraint)`）。
未改共用 migration、API、事件 schema 或其他模組的資料表。

現有非空資料庫需另做資料盤點與回填（例如 `case_file.intake_channel`／`subject`／`description` 由本提案
新增，既有列需先補值才能轉 `NOT NULL`）。本提案的 `NOT VALID` 約束需核對後 `VALIDATE CONSTRAINT`。

## 身分與組裝

- `apps/api/src/modules/service_cases/repository.py` 新增 `Repository` Protocol 與 `Scope`（僅帶
  `tenant_id`，無 per-area 局部載入）。`InMemoryRepository.atomic`/`.read` 的 `scope` 參數為選填並忽略，
  維持既有呼叫端（含既有未在本卡 write_scope 內的測試）相容；`PostgresRepository.atomic`/`.read` 的
  `scope` 為必填，`tenant_id` 必須是合法 UUID，否則拒絕。
- `apps/api/src/modules/service_cases/plugin.py` 的 `register()` 新增 `_resolve_repository(runtime)`：
  若 `runtime.m13_repository` 已是建好的 repository 則直接使用；否則若 `runtime.m13_database_url` 有值
  則建立 `PostgresRepository(dsn)`；都沒有時回落 `InMemoryRepository()`——與既有行為一致。這只是明確的
  宿主注入點，**不代表 M13 其他 port（object assets、knowledge base、channel binding、suppression、
  qualification、finance cost、annual review、refund/technical/contact 證據）已有正式來源**；
  `ServiceCaseService.__init__` 既有的 `environment == "production"` fake-adapter 守門維持不變，這些
  port 仍預設為合成假件，production 仍會在建構時被該守門拒絕（除非宿主也個別注入正式 port，這不在本卡
  write_scope 內）。
- `workers/tasks/service_cases/consumer.py`、`workers/tasks/service_cases/tasks.py` 的每個
  repository 呼叫點都改用 `scope=Scope(tenant_id)`。worker 的 `run_once(worker_id, limit=50, *,
  tenant_id=None)` 維持 `tenant_id` 選填，供 `InMemoryRepository`（忽略 scope，本來就是全租戶單一
  working set）既有測試沿用；對 `PostgresRepository` 呼叫時必須提供具體 `tenant_id`，否則在
  `require_uuid(None, ...)` 處明確拒絕——不存在「worker 不帶租戶也能連 Postgres 跨租戶掃描」的路徑。
  `plugin.py` 對 dev-world 的 wiring 已改為 `tenant_id=world.tenant_id`。
- login 必須是非 superuser、無 BYPASSRLS、可切換至 `longhao_m13` 的專用角色。每次建立連線都重新檢查
  `support.*` 與 `core.outbox`/`core.inbox`/`core.idempotency_record`/`core.audit_event` 的 RLS 強制
  及權限，交易內設定角色、時區、`lock_timeout` 與 `app.tenant_id`。RLS 防範受信租戶上下文內的跨戶存取；
  持有 DSN 的任意 SQL 執行者仍可自行設定 GUC，故 DSN 僅交受信主機。缺設定或錯誤角色在建構／連線時拒絕，
  連線問題一律回 `DependencyUnavailableError`（對應 HTTP 503），無記憶體回落、雙寫或雙讀。

## 交易、索引與復原

| 觸發操作 | 交易範圍與復原依據 |
| --- | --- |
| 讀取 | `Scope(tenant_id)` 取得單一租戶的完整 working set（無局部投影）；`read()` 用 `REPEATABLE READ READ ONLY`，callback 內的任何原地修改都不會寫回。 |
| 命令（`_run_command`） | `atomic()` 以 `READ COMMITTED` 寫入，先取得 `pg_advisory_xact_lock(hashtextextended('m13:'+tenant, 13))` 序列化同租戶寫入者。命令以 `(tenant, actor, operation, idempotency_key)` 及請求雜湊判定回放或 409；回放不重新寫入 `audit_events`／`idempotency`，只回傳原收據。資料列以舊版本 CAS（`core.touch_version()` 觸發器遞增 `version`）更新；版本不符拋 `StaleVersionError`。`support.job` 沒有網域版本欄位，由 `_Unit._job_versions` 在同一交易內私下追蹤（load 時記錄、flush 後遞增），對應 `support.response_draft`/`support.response_dispatch` 走一般 `version` CAS。 |
| 事件消費（`M13EventConsumer`） | 事件以 `(tenant, consumer='M13', producer, event_id)` 去重；`core.inbox` 要求 `schema_version`／`aggregate_type`／`aggregate_version` NOT NULL，repository.py 新增 `StoredInboxReceipt(InboxReceipt)` 攜帶這三個欄位，consumer 的 `_receipt()` 一律用這個子類別建構。同 `event_id` 不同 payload 雜湊一律拒絕（`ConflictError`），不視為可重播。 |
| UC-14 成本證據 | `cost_snapshots`／`cost_source_heads`／`cost_finance_versions`／`cost_memberships` 分別存到 `support.cost_snapshot`／`cost_source_head`／`cost_finance_watermark`／`cost_membership`。金額一律透過 `storage_codec.encode_decimal`/`decode_decimal`（`format(value,"f")`／`Decimal(text)`）保存為字串，不經過 float；`FinanceCosts`／`LaborRate`／`ActivityCost`／`AllocationWeight` 的完整巢狀結構連同 `schema_version` 一起存入 `support.cost_snapshot.snapshot` jsonb，讀回時拒絕不支援的 `schema_version`。`cost_snapshot` 為 append-only（同 revision 的重算用 `ON CONFLICT DO NOTHING`，代表確認既有結果而非新證據）；其餘三者在同一租戶鎖內用 `ON CONFLICT ... DO UPDATE` upsert，一致性檢查已在 `costs.py` 的應用層完成。 |
| 案件與年度回顧 | `ServiceCase.annual_review`（`AnnualReview` 巢狀物件：原始義務、修正歷史、約診紀錄）整個序列化進 `support.case_file.annual_review` jsonb（`storage_codec.encode_annual_review`/`decode_annual_review`，同樣帶 `schema_version`）。不可變業務鍵 `(tenant, contract, obligation, cycle) -> case_id` 另存 `support.annual_review_case_index`，案件結案後仍保留，重算/重開不會遺失原案件連結。`prior_assignees`（`set[str]`）序列化為排序後的 jsonb 陣列。 |
| 審計鏈 | `core.audit_event` 對 `longhao_m13` 僅有 INSERT 權限（經 `longhao_tenant_access`），無法讀回前一筆雜湊；`support.audit_link`（新表）保存 `(tenant, position) -> (id, event_hash)` 供同租戶鏈結查詢，與 `legendflow_delivery.audit_link` 同一手法。`AuditEvent.result` 為自由字串（含 consumer 的資訊性代碼，如 `"acknowledged_no_projection"`），目前映射規則是 `outcome = 'success' if result == 'succeeded' else 'denied'`，原始 `result`／`reason_code`／`purpose` 完整保留在 `redacted_changes` jsonb，供需要精確分類者查證；這是已知的簡化（見下方待確認事項），不影響交易原子性。 |
| outbox | 限 `producer='M13'`，序號依 `(tenant, producer, aggregate_type, aggregate_id)` 累加；`OutboxEvent.envelope()` 回傳的 `occurred_at`/`emitted_at` 是已轉成 wire 格式的字串（與 `legendflow_delivery` 的既有慣例一致），交由 PostgreSQL 對 `timestamptz` 欄位的文字輸入轉換處理。租約更新用 `lease_owner`/`lease_until` 做樂觀核對（`IS NOT DISTINCT FROM`），遺失租約回 `ConflictError`。 |

## 仍待正式整合

- `AuditEvent.outcome` 的 success/denied 二元映射是簡化版，未精確區分「業務性資訊代碼」與「真正拒絕」；
  若之後有稽核報表依賴 `core.audit_event.outcome` 的精確分類，需要 domain.py 層面先把 `result` 收斂成
  更小的集合（domain.py 不在本卡 write_scope）。
- `ServiceCaseService` 建構時其餘 port（object assets／knowledge base／channel binding／suppression／
  qualification／finance cost／annual review／refund／technical／contact evidence）仍是合成假件；
  本卡只解決 repository 這一個維度，`plugin.py` 的既有 production 守門因此仍會因為這些 port 是
  `is_fake=True` 而整體拒絕——這是既有、刻意保留的行為，不是本卡遺漏。
- `support.job`／`support.response_dispatch` 的 worker lease 迴圈（`ResponseDispatchSender`／
  `SuppressionJobRunner`／`OutboxPublisher`）只在單一已知 `tenant_id` 下對 `PostgresRepository` 驗證過；
  真正的多租戶排程（逐一列出租戶再個別呼叫 `run_once(..., tenant_id=...)`）屬平台排程框架的責任，不在
  本卡範圍。
- 正式 migration 晉升、`longhao_m13` 權限最終核發、`database/tools/verify_database.py` 全量驗收、RLS
  在真實連線使用者下的完整回歸，均由資料 steward 於 integration 階段另行確認。

## UX5-SERVICE 增補欄位

`persistence.sql` 第 3 節新增下列儲存內容，均由 `PostgresRepository` 讀寫，並在連線時檢查欄位是否存在。

| 位置 | 內容 | 資料庫約束 |
| --- | --- | --- |
| `support.service_activity` | 會員活動、預算、逐人出席與聯絡意願歷程 | 租戶 RLS、版本 CAS、取消須有原因 |
| `support.case_file` | 更正版引用、原交付追蹤、併入原案、來源活動、研究需求 | 併入原案者必為 `closed`；恢復時間不得早於受影響時間 |
| `support.sla_event` | 下一步與期限、受限標記 | 沿用只增不改 |
| `support.response_draft` | 所依據的正式研究 | 外鍵至 `publication.publication` |
| `support.fulfillment` | 工時來源、原始分鐘、校正理由與被取代的紀錄；行政工時可不連契約服務 | 每筆只能校正一次；同一來源紀錄只計一次 |

本檔仍是 proposal，併入 `database/migrations/` 與編號由資料負責人處理。
