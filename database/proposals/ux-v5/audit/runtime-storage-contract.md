# UC-20 稽核交易與恢復契約

接回 [UX5-AUDIT W01–W04](../../../../project/ux-v5-workpackets/UX5-AUDIT.md)。[執行證據](../../../../tests/modules/audit/ux5-audit-migration.md) 分列離線與 hosted 結果。正式資料庫尚未啟用。

## 宿主裝配

透過既有 `PlatformRuntime.bootstrap(config, authenticator=...)` 傳入 [AuditConfig](../../../../apps/api/src/modules/audit/repository.py)。繼承 PlatformConfig，明確傳入環境、可信驗證器及 AuditProviders，正式環境須停用 synthetic_providers 與 allow_missing_modules。無須更改共用 app.py。未裝配的非合成宿主驗證身分後回 503。已裝配但連線、權限、資料表或封存異常時拒絕請求，禁止切回合成路徑。合成平台維持既有測試 bus 與目錄以便舊 QA 觀察副作用。

- 連線使用非 superuser、無 BYPASSRLS 且具 longhao_m14 成員資格的獨立登入。每次交易設定 local role 和來源為已驗證 Principal 的 app.tenant_id，檢查強制 RLS。禁止給 M14 全域 audit_event 讀權。
- `directory(actor, owners=...)` 由人員權威提供現職可指派者，限同租戶，排除本人及平台管理員，回傳 id、label、responsible_unit。M14 來源須實作 [頁面、全母體聲明與撤權](population-lock-contract.md)。sampling_policy 由核准設定注入，未配置時沿用舊版不可鎖樣規則。
- `chain.lock_prior_hash(db, tenant)` 必須在同一連線鎖住該租戶共用稽核鏈直到提交，只能在確認空鏈時回 None。平台須提供受限實作。測試的 synthetic_prior 函式只適用隔離叢集。
- `archive.put(tenant, bytes)` 產生不可覆寫且版本唯一的加密物件，回傳 ObjectRef。get 應核對租戶、版本、金鑰與保存政策，未授權不得取得。每次提交前讀回核對。物件服務不參與 SQL 回滾，未被已提交 core.object_asset 引用的暫存物件禁止對外可見，後續由物件 steward 依保全政策清理。正式加密、保存、清理、來源驗證、逾時與容量上限均待部署驗證。

## 版本與授權

正式結構與授權由 [0007](../../../migrations/0007_audit.sql) 一次建立。依[升級程序](../../../migration-operations.md#9-uc-20-0007)從乾淨 0006 升級。缺少前版標記或已有 internal_audit 時停止，禁止附加提案、另補權限或以停用 RLS 來恢復服務。

`longhao_m14` 只有 internal_audit 的 USAGE 及八表 SELECT、INSERT，只有 plan 可 UPDATE。scope、sample、record、population、selection、sample_capture、sample_lock 均拒絕更新、刪除與截斷。一般稽核讀者與其他模組不取得此 schema 的存取權。這些權限不取代 HTTP 人員指派、來源調閱與獨立複查檢查。

## 提交與重播

[PostgresRepository](../../../../apps/api/src/modules/audit/postgres_repository.py) 的單一交易按租戶、actor、操作、鍵序列化收據，再按租戶與計畫鎖定版本。READ COMMITTED 在等待後重新查詢，先比對平台指紋再比對預期版本。處理器運行後以 CAS 更新 plan，由 core.touch_version 遞增。核定寫 approval，首樣先存 population 與排名再存 sample 和 capture，封包的 document 保存參與摘要的 pack、sources 及 sample_lock，底稿、缺失、改善、複查與報告依序追加 record。任何 deferred trigger 失敗都撤銷同交易的所有 SQL 增量。多頁來源與封存目前佔用計畫鎖，外接前須限制等待時間並核實快照水位。

每版物件 ID 為 UUIDv5(plan_id, `internal_audit/version/{version}`)，以租戶及 ID 定位 core.object_asset。依 plan.version 取得該版完整私有狀態及當次授權投影、event_id，讀取時驗證長度、摘要、租戶、計畫與版本。只透過 SQL 引用讀取。調閱原件仍先檢查當前指派並重問來源。core.idempotency_record 只保留計畫、版本及事件索引，無敏感回應，暫不自動淘汰。每版一筆 catalog 驗證的 audit.plan_changed，sequence_no 等於版本，outbox 使用事件 UUID 區別不同 actor 或操作的同名鍵。拒絕沿舊 HTTP 規則單獨記錄，不新增成功收據。

回退時停用新寫入並保留已提交歷史與物件。舊資料若缺版本物件則拒絕恢復，須由 steward 核對原件、授權及版本後另行遷移。禁止從舊記憶體補寫或推算缺少的鎖樣證明。跨模組分析讀取與正式派送由對應 steward 接既有事件，本卡不修改消費者。
