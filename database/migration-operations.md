# Migration、並行變更與回復程序

## 1. 十四模組同時開發

各模組對 `catalog.json` 的既有欄位與型別開發。模組工程師可以同時提資料變更，但不直接重寫別人的 migration：在 PR 內列出新增表／欄位、API/schema 變更、資料回填、相容性、索引成本、回復方式。資料整合負責人分配下一個 migration 編號並合併到共用基線。**這是共用檔整合規則，不是模組開發先後順序。**

本次 `0001`–`0004` 是尚未部署的首版 schema；首次部署後，任何修改都使用新增 migration，禁止編輯歷史 checksum。`tools/build_schema.py` 只用於此初始基線和字典同步；投入生產後 generator 必須改為輸出提案，不可直接覆寫已部署 SQL。

## 2. 部署 gate

1. CI 在全新 PostgreSQL 16 執行 migrations、synthetic seed、三份 SQL assertion suites。
2. 在空白與上一版真實結構的匿名化資料量測試 migration；不得把真客戶資料複製到 public repo 或開發者機器。
3. 檢查 table lock、最長 statement time、backfill batch、WAL 增長、磁碟、複寫延遲、RLS grants 變化。
4. migration principal 持有 DDL/CREATEROLE；runtime principals 沒有 DDL 或 BYPASSRLS。分離 DB/schema owner 與應用登入。
5. runner 取得 repository-wide advisory lock，查 migration history 的版本與 SHA-256；checksum 不符停止。
6. 每個 migration 在明確 transaction 內執行。`CREATE INDEX CONCURRENTLY` 類型須獨立非交易 migration，不能偷塞到目前 BEGIN/COMMIT。
7. 寫 migration history、release commit、開始結束時間與操作身分。檢查 read/write health 與資料一致性後才放流量。

## 3. 回復策略

首版空資料庫初始化失敗時 transaction rollback，再修正未部署 migration 重新建立 disposable DB。**正式環境不提供 `DROP SCHEMA CASCADE` 當一般 rollback。**

已含營運資料的版本依 expand → backfill → compare → switch → contract 升級。應用回滾必須仍能讀寫新舊相容欄位；破壞性欄位刪除延後到相容觀察窗後。資料損毀採 PITR／備份還原至隔離實例、差異比對與受控切換，不能用反向 SQL 反算已發送消息、已簽報告或已付款。

每個新增 migration PR 要提供：可重入性、schema diff、最大鎖時間、回填程序、驗證查詢、與上一版相容性、失敗停損點、restore 檢查。回滾保留 audit/outbox/provider receipts，對外副作用採補償事件。

## 4. 交易、併發與一致性

涉及跨域 gate 的命令（公司接受、權益啟用、簽章登錄、發布、Pool 回收、正式計獎、過帳）使用 `SERIALIZABLE`，對 `40001`／deadlock `40P01` 以原 idempotency key 有限重試。單純本人草稿修改可 `READ COMMITTED` + CAS。SQL gate 不單獨保證跨兩個並行交易沒有 race；應用整合測試必須執行雙連線競爭情境。

Pool assignment 以 tenant/customer advisory transaction lock 序列化歸屬調整，區間重疊被拒；每次計算查全部付費 service，不能只看一張月訂契約。客戶狀態不得因沒有聯絡就被錯當付費服務終止。

金流／簽章／訊息外部呼叫不包在長時間 DB transaction 內。先提交意圖與 outbox，再呼叫 provider；逾時先查交易結果，不把 timeout 當失敗後重新收費或重簽。

## 5. 保存與刪除

每筆物件有保存政策和版本，legal hold 以 append-only 指令保存。保存類型與起算事件需法遵／財會核定；未核定的 `duration_days=null`、起算未發生、active hold 任一情況都禁止自動刪除。

日後清理 worker 使用專用、限時、限範圍 role；檢查依賴、合約義務終了、report provided 事件、爭議、備份保存與物件鎖。產生 deletion manifest 和審核證據後清理，不能把 GDPR/個資刪除要求直接轉成所有歷史 `DELETE`。schema 本身目前不授一般模組 DELETE。

## 6. 驗證的真實範圍

`--standalone` 會執行 PostgreSQL 16 真正 DDL、PL/pgSQL、FK、CHECK、transaction、deferred constraint、seed 及業務 gate assertions；它不使用網路 socket。PostgreSQL single-user mode 始終特權執行，因此 **不得用這個模式宣稱 RLS/角色隔離通過**。`tests/002_rls_roles.sql` 只能由 `--dsn-env`／`--ephemeral` 的一般 server 執行；CI 應使用一般 server。跨連線 race、效能、備份還原及正式 provider integration 屬後續實作驗收，不能由本 schema 測試替代。

## 7. M04 0005

1. 僅由 migration runner 在核對歷史 checksum 及取得互斥鎖後，自乾淨 0004 升級一次。若已見 0005，核對 checksum 後跳過。已有提案物件時停止，先盤點差異與原件，禁止刪表重建或重套。需要能讀全租戶並修改 schema 的隔離 migration principal。`row_security=off` 使無權全量回填的連線報錯，不能用受 RLS 過濾的結果推定全量成功。
2. 停 M04 寫入及依賴 clearance 的流量，先保存可還原 DB 與對應受限物件版本。比對每個 tenant/application 的 count、distinct version、max(version) 三者相等。重號或缺號會中止，交 steward 對原件，不能重編歷史。0005 在同一交易持有 case_file、business_clearance、screening 的 ACCESS EXCLUSIVE 鎖。lock_timeout 5 秒限單次等鎖，statement_timeout 120 秒限單敘述，兩者均非總持鎖上限。runner 另設維護窗截止點，逾窗取消並 rollback。
3. 案件回填只採同租戶同客戶的 screening → kyc.submission → customer.application。交易內暫停 case_file 的版本 trigger，保留原版次、更新時間與舊密文，恢復 trigger 後才提交。medium、undetermined 原值另存 legacy_risk_level，standard 僅是現行契約的相容值，不能據此核准。沒有原件的查核不回推政策或期限。歷史動作不轉成申報或回執。全表更新與同步唯一索引可能增加 WAL、延遲複寫並阻塞讀取。大表須先用同量級匿名測資量測，超窗時另提分批方案，不在此交易內部分提交。
4. 回放前後比較案件數、原版本、密文及 clearance 歷史，確認 guard_row 啟用。以下查詢按授權租戶核對，缺件交 AML 專責保全。未明歸屬、待派送缺 checkpoint 或詳情缺密文可使相應讀取拒絕，含載入全租戶的工作流程。未核清前不要恢復該範圍流量。

```sql
SELECT reason,count(*) FROM aml.history_gap GROUP BY reason;
SELECT legacy_risk_level,count(*) FROM aml.case_file GROUP BY legacy_risk_level;
SELECT tgname,tgenabled FROM pg_trigger WHERE tgrelid='aml.case_file'::regclass AND tgname='guard_row';
SELECT tenant_id,application_id FROM aml.business_clearance GROUP BY tenant_id,application_id
HAVING count(*)<>max(version) OR count(*)<>count(DISTINCT version);
```

5. 每租戶的 M04 新稽核鏈自 0005 第一筆 repository 寫入開始，首筆 prior_hash 為 NULL。依 audit_link.position 核對 core.audit_event 的 id、摘要及前筆摘要，舊獨立摘要原樣保留。M04 無 core.audit_event SELECT。由授權稽核端另行驗證及封存。不得以鏈重建缺失原件。
6. 失敗先 ROLLBACK，排除鎖或資料衝突後從 0004 重試。提交後不可單獨切回舊寫入程式，它不會寫入新查核欄位與稽核鏈。停寫並優先前向修補。必要時依第 3 節隔離還原，核對意圖、原回執、物件、冪等、audit/outbox 及中斷後增量，逐筆查原提交再切換。禁止因恢復重送。物件預寫後的孤件另對帳，保全期間不清除。

## 8. UC-18 0006

1. 停下 UC-18 寫入，依第 2 節取得互斥鎖。備份資料庫及引用的物件版本，核對 0001–0005 的歷史與 checksum。若已登錄 0006 且 checksum 相符，由 runner 跳過。若歷史不全或 checksum 不符，停止升級。新建空庫依序套用正式編號檔案，乾淨 0005 庫只需執行 [0006](migrations/0006_compliance.sql)。
2. 升級前確認下方首欄存在、次欄為 NULL。0006 會拒絕缺少 0005 標記或已有 compliance schema 的環境，SQLSTATE 55000。即使只有空 schema、v4 資料表或 DEV-12 提案也停止。保留原 namespace、收據、稽核、事件及附件，交資料 steward 逐租戶盤點來源、筆數、聚合版次和唯一鍵。不得刪表、改名避開檢查、從最新狀態猜測歷史或標記已遷移。本版不提供資料轉換。

```sql
SELECT to_regclass('aml.audit_link'), to_regnamespace('compliance');
```

3. 0006 在一個交易建立空的 append-only 版本表與首版排序索引。三個同租戶外鍵會在 core.idempotency_record、core.audit_event、core.outbox 取得 SHARE ROW EXCLUSIVE 鎖，可能阻塞其他模組寫入。預留共用維護窗，先以等量合成資料量測等待、WAL 和複寫延遲。lock_timeout 5 秒限制單次等鎖，statement_timeout 120 秒限制單一敘述。總持鎖時間由 runner 在維護窗截止時取消並回滾。沒有全表歷史回填。
4. 提交後先核對既有 core 證據與升級前一致，首筆新命令前新表應為空。核對 FORCE RLS、不可變 trigger、M14 的 USAGE 與 SELECT、INSERT 及其他模組無權存取。一般應用帳號不可具備 DDL、BYPASSRLS、稽核整表讀取或修改命令版本的權限。以下檢查由受控 migration principal 執行，最後一項須回傳 true。

```sql
SELECT relrowsecurity, relforcerowsecurity FROM pg_class
WHERE oid='compliance.command_revision'::regclass;
SELECT tgname,tgenabled FROM pg_trigger
WHERE tgrelid='compliance.command_revision'::regclass AND NOT tgisinternal;
SELECT grantee,privilege_type FROM information_schema.table_privileges
WHERE table_schema='compliance' AND table_name='command_revision' AND grantee <> current_user;
BEGIN;
SET LOCAL ROLE longhao_m14;
SELECT row_security_active('compliance.command_revision');
ROLLBACK;
```

5. 在隔離庫照[恢復驗證](../tests/modules/compliance/ux5-compliance-migration.md)確認同鍵查原、重播、撤權及跨租戶拒絕。正式接線沿用 DEV-12 repository 及交易內稽核鏈，合成附件只可用於測試。舊版虛擬資料不自動匯入。未提交時先 ROLLBACK，核清原因後從乾淨 0005 重試。提交後停寫並保留所有證據，優先前向修補。需要還原時依第 3 節在隔離庫核對每個租戶及聚合版號、原收據指紋、事件與稽核唯一關聯、備份後增量及附件版本。未確認的命令先查原，禁止切回空白記憶體、自動重送或重播外部副作用。

## 9. UC-20 0007

1. 暫停稽核寫入，取得第 2 節的互斥鎖並備份資料庫及被引用的物件版本。驗證 0001–0006 的歷史及 checksum。新庫順序執行所有編號檔案。已登錄 0007 且 checksum 一致時由 runner 跳過，歷史不全或 checksum 不符時停止。
2. 乾淨 0006 庫先確認下列查詢首欄存在、次欄為 NULL，再執行一次 [0007](migrations/0007_audit.sql)。缺少 0006 標記、已有空 namespace、任一代提案或重跑都會得到 SQLSTATE 55000。保留原結構及資料，交資料 steward 按租戶與計畫核對唯一鍵、筆數、版本、收據和物件歸屬。本版沒有自動轉換。禁止刪表、改名繞過檢查或從現況補造舊鎖樣證明。

```sql
SELECT to_regclass('compliance.command_revision'), to_regnamespace('internal_audit');
```

3. 單一交易建立八張空表，無資料回填。外鍵將在 core.tenant、core.actor、core.object_asset 取得 SHARE ROW EXCLUSIVE 鎖，須協調其他模組的寫入。先用合成資料量測等鎖、WAL 和複寫延遲。單次等鎖上限 5 秒、單一敘述上限 120 秒。總持鎖時間受維護窗限制，由 runner 逾時取消並回滾。
4. 放行前比對既有物件版本、稽核及 outbox 與備份一致。確認新表空白且只有 M14 有 schema USAGE、八表 SELECT、INSERT 及 plan UPDATE。以受控帳號在正常 PostgreSQL 執行下列查詢，應有八列且每列三個布林值均為 true。另以[模組測試](../tests/modules/audit/ux5-audit-migration.md)核對指派、撤權、獨立複查、同鍵重播及提交失敗。

```sql
BEGIN;
SET LOCAL ROLE longhao_m14;
SELECT relname, relrowsecurity, relforcerowsecurity, row_security_active(oid)
FROM pg_class WHERE relnamespace='internal_audit'::regnamespace AND relkind='r'
ORDER BY relname;
ROLLBACK;
```

5. 提交前失敗先 ROLLBACK，核清原因後從乾淨 0006 重試。提交後先停寫及保全，優先前向修補。若需還原，依第 3 節在隔離庫比對每個租戶及計畫的版本物件、原收據指紋、事件與稽核，逐筆核對選樣排名、擷取順序、封包及原件摘要和備份後增量。缺件時停止該範圍服務，不以記憶體補寫。不確定提交結果時先查原收據，禁止盲目重送。未引用的預寫物件依[儲存契約](proposals/ux-v5/audit/runtime-storage-contract.md)隔離保全。

## 10. UX5-LEDGER 0009

1. 暫停應付寫入，取得第 2 節的互斥鎖並備份資料庫及被引用的物件版本。驗證 0001–0007 的歷史及 checksum；0008 由 MATCH-DEV-13 另案管理，與本節升級順序無關。新庫依序執行全部編號檔案。已登錄 0009 且 checksum 一致時由 runner 跳過，歷史不全或 checksum 不符時停止。
2. 乾淨 0007 庫先確認下列查詢首欄存在、次欄為 NULL，再執行一次 [0009](migrations/0009_payables.sql)。缺少 0007 標記、已有 `finance.payable`（含舊版 DEV-4/DEV-6 提案殘留）或重跑都會得到 SQLSTATE 55000。保留原 namespace、收據、稽核、事件及附件，交資料 steward 按租戶核對來源、筆數、版本及唯一鍵。本版沒有自動轉換，不得刪表、改名繞過檢查或從現況補造舊歷史。

```sql
SELECT to_regclass('internal_audit.sample_lock'), to_regclass('finance.payable');
```

3. 單一交易建立 `finance.payable`、`finance.payable_history` 兩張空表，無資料回填。外鍵將在 core.tenant、core.actor 取得 SHARE ROW EXCLUSIVE 鎖，延遲外鍵 `payable_current_revision` 另於提交時驗證。先用合成資料量測等鎖、WAL 和複寫延遲。單次等鎖上限 5 秒、單一敘述上限 120 秒。總持鎖時間受維護窗限制，由 runner 逾時取消並回滾。
4. 放行前比對既有物件版本、稽核及 outbox 與備份一致。確認兩表空白、FORCE RLS 生效，且只有 M14 對 `finance.payable` 有 schema USAGE、SELECT、指定欄位 INSERT 與 `updated_at` 欄位 UPDATE，對 `finance.payable_history` 只有 SELECT、INSERT，其餘模組無任何權限。以受控帳號在正常 PostgreSQL 執行下列查詢，兩列的 RLS 旗標與 `row_security_active` 均須為 true。另以[模組測試](../tests/modules/payables/ux5-payables-migration.md)核對 CAS 競爭、maker/checker 異人、撤權、FORCE RLS 拒絕及各寫入點提交失敗。

```sql
BEGIN;
SET LOCAL ROLE longhao_m14;
SELECT relname, relrowsecurity, relforcerowsecurity, row_security_active(oid)
FROM pg_class WHERE oid IN ('finance.payable'::regclass,'finance.payable_history'::regclass)
ORDER BY relname;
ROLLBACK;
```

5. 提交前失敗先 ROLLBACK，核清原因後從乾淨 0007 重試。提交後先停寫及保全，優先前向修補。若需還原，依第 3 節在隔離庫比對每個租戶及請款的版本物件、原收據指紋、事件與稽核唯一關聯，逐筆核對 CAS 版本鏈、maker/checker 歸屬和備份後增量。缺件時停止該範圍服務，不以記憶體補寫。不確定提交結果時先查原收據，禁止盲目重送或重播外部副作用。未引用的預寫物件依[持久化契約](proposals/ux-v5/ledger/payables-contract.md)隔離保全。

## 11. UC-21 0010

1. 停止治理寫入和外送，依第 2 節取得互斥鎖、備份並核對 0001–0009 的完整歷史及 checksum。新庫依序套用編號清單。已登錄且相同的 0010 由 runner 跳過。任何缺版或 checksum 差異都停止。
2. 下列前兩項都須存在，末項須為 NULL。缺少任一標記、已有空的 recovery 命名空間、舊提案殘留或重跑，[0010](migrations/0010_recovery_governance.sql) 都以 SQLSTATE 55000 拒絕。保留舊物件、授權、回執與資料，交由資料負責人按租戶核對版本鏈與證據，不可刪除或改名繞過檢查。

```sql
SELECT to_regclass('kyc.m03_state_revision'), to_regclass('finance.payable_history'),
       to_regnamespace('recovery');
```

3. 這次變更在一筆交易中新增一張空表，不回填、不更新既有列。外鍵會在 core.tenant、core.idempotency_record、core.audit_event 和 core.outbox 取得 SHARE ROW EXCLUSIVE 鎖。先評估寫入衝突、WAL 與複寫延遲。單次等鎖限 5 秒、單一敘述限 120 秒。維護窗屆滿由 runner 取消並回滾。
4. 用受控身分逐主鍵逐欄核對原資料與備份，確認新表空白、欄位符合字典、[驗證器](tools/verify_database.py) 的 GOVERNANCE_SCHEMA_SQL 通過。下列查詢應得到全部 true。M14 只有 schema USAGE，讀寫欄位依 [0010](migrations/0010_recovery_governance.sql) 所列，無整表權限。先完成資料庫升級再啟用相容版本的 repository。缺少強制 RLS、錯誤的政策角色或租戶條件均拒絕服務。

```sql
BEGIN;
SET LOCAL ROLE longhao_m14;
SELECT relrowsecurity, relforcerowsecurity, row_security_active(oid),
       has_column_privilege(oid,'state','SELECT'), has_column_privilege(oid,'audit_id','INSERT'),
       NOT has_column_privilege(oid,'audit_id','SELECT'), NOT has_column_privilege(oid,'created_at','INSERT'),
       NOT has_table_privilege(oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
FROM pg_class WHERE oid='recovery.governance_revision'::regclass;
ROLLBACK;
```

5. 未提交時先 ROLLBACK，排除原因再從乾淨基準重試。提交後若異常，維持停寫、保全證據並優先前向修補。必要時按第 3 節在隔離庫還原，核對原件、權威版本、歷次回應、原鍵指紋、稽核、事件及備份後增量。未知結果先以原鍵查原，禁止切到空庫、記憶體或重送外部動作。[治理演練](../tests/modules/recovery/ux5-governance-migration.md)只驗合成案例。正式來源、角色備份、政策核准與跨模組對帳仍須分別驗收。
