# M03 原請求與評估歷史持久化契約

UX5-MATCH-DEV-13 承接 DEV-12，接回 [UX5-MATCH W05](../../../../project/ux-v5-workpackets/UX5-MATCH.md)。唯一安裝來源為 [0008_matching.sql](../../../migrations/0008_matching.sql)，執行證據與待同步項目見[驗收紀錄](../../../../tests/modules/matching/ux5-matching-migration.md)。API 啟動不建表，沒有自動回填或切換現役設定。

## 宿主接線

在受控程序以 `PlatformRuntime.bootstrap(config, authenticator=issuer, company_approvals=approvals, discover_modules=False)` 建立 runtime，先指定下列相依，再執行既有的 `runtime.discover_modules()`。測試也能只呼叫 [plugin.register(runtime)](../../../../apps/api/src/modules/kyc_suitability/plugin.py) 掛載 M03。

```python
from modules.kyc_suitability.plugin import M03Host
from modules.kyc_suitability.postgres_repository import PostgresRepository

runtime.m03_host = M03Host(
    repository=PostgresRepository(dsn, protection),
    applications=applications,
    customers=customers,
    matching_inputs=matching_inputs,
    bindings=bindings,
    contract_links=contract_links,  # 選填，見下方說明
    overdue_notice_provider=overdue_notice_provider,  # 選填，見下方說明
)
```

- 非合成模式須明確設定 `synthetic_providers=False`。受信宿主提供明示 `is_fake=False` 的驗證器與各項 port。宣告由宿主負責，不能從請求指定。驗證器決定 tenant、actor、角色、身分類別及啟用狀態。會員必須再由 `bindings.customer_for(principal)` 解出該租戶本人客戶。未綁定即拒絕，不能用 actor UUID 推定。
- `applications.get_signed_application` 提供已簽資料、客戶、簽署參照及申辦版本。`customers.get_customer_version` 是 refresh 命令的版本依據。consumer 的 signed projection 只保留事件已提供的欄位，不能取代這兩個來源。
- `matching_inputs.read(tenant_id, customer_id)` 傳回已核對的 Profile、Listing、Offer。`subscribed_portfolios(tenant_id, handoff_id)` 提供下游確認集合。原路由及 `runtime.m03_matching.subscription_input` 共用同一服務。公司展示權限仍由 `ServiceCapabilityGate` 逐次判斷。既有 `synthetic-match-v1` 與 KYC 策略仍待正式核定，不得據此開啟 production。
- `contract_links` 選填，實作 [ContractLinkPort](../../../../apps/api/src/modules/matching/service_impact.py) 並明示 `is_fake=False`。未提供時，契約影響一律回 `unknown / unavailable`，也不能提出既有服務處理建議。`matching_inputs` 可另外提供 `website_corrections(tenant_id, customer_id)`，未提供時更正案顯示為未知。
- `overdue_notice_provider` 選填，實作 [OverdueNoticeProviderPort](../../../../apps/api/src/modules/matching/overdue_notice.py) 並明示 `is_fake=False`。配置時 `plugin.register(runtime)` 會建立並掛載 `runtime.m03_overdue_notice_worker`；未配置時該屬性為 `None`（不自動派送通知，僅保留稽核與待查紀錄）。對客範本文字與通知期限仍為 TBD。
- 注入缺漏、模式混用、無法連線、角色或 schema 不符均拒絕組裝。discovery 會將註冊失敗的 M03 記為 broken，readiness 失敗。僅 development/test 明示 `synthetic_providers=True` 且無 `m03_host` 時使用 SyntheticWorld。失敗不會改走合成資料。
- 排程器以可信租戶建立 `store = runtime.m03_host.repository.for_tenant(tenant_id)`，傳給既有 M03EventConsumer、DocumentScanWorker、DueDiligenceWorker、OutboxPublisher 或 OcrAutomationService。綁定來源是排程／訂閱設定，不採信事件內容。匹配排程使用 `runtime.m03_matching.refresh_tracked(subjects, tenant_id=tenant_id)`，subjects 為同戶的 (tenant, customer) 集合，可從同一 store 的 assessments 取出。正式排程、OCR、掃描、外部驗證與發布端由宿主提供，本卡沒有啟用。

## 資料格式與交易

[PostgresRepository](../../../../apps/api/src/modules/kyc_suitability/postgres_repository.py) 使用 psycopg 3。部署時注入獨立、非特權、可切換到 longhao_m03 的登入角色及受管金鑰保護介面。不得以資料表 owner、superuser 或 BYPASSRLS 登入。連線在交易內設定角色、search_path、租戶與鎖等待上限。租戶來自已驗證身分或固定工作排程，資料表有 core.tenant 外鍵、ENABLE 和 FORCE RLS，模組只獲 SELECT 與 INSERT。

每筆新修訂以租戶、集合、完整鍵的 canonical_hash 和遞增 revision 唯一識別。鍵摘要用於定位，不能當作保密措施。ordinal 維持新增次序，業務事件排序以原本的 sequence_no 為準。v1 以 UTF-8 JSON 保存完整鍵與值，封閉型別表只認列出的資料模型、錯誤、帶時區微秒時間、tuple、frozenset、list 和字典鍵值對。讀回驗證租戶、索引鍵、型別、欄位、評估與交接關係及重新編碼結果。未知版本、遺失欄位或解封失敗會拒絕使用。

| StoreState 集合 | 持久資料 |
| --- | --- |
| submissions、documents、assessments、refresh_cases | 原答案、文件及掃描狀態、評估、時效、到期追蹤及租約 |
| signed_applications、inbox | 已簽事件投影、消費序號與收件結果 |
| idempotency、audit_events、outbox | 命令指紋與回應、稽核、事件內容及發布租約 |
| automation_runs、automation_reviews、suitability_overrides | OCR 建議、覆核及例外決策證據 |
| matching_workspaces | 依租戶與客戶保存完整 Run/Decision、來源摘要及期限、候選及方案、釐清、活動、會員選擇、開放與關閉交接、原操作與回應 |

**UX5-MATCH 新增的欄位。** `Workspace.judgements`、`Workspace.overdue_notices`（`OverdueNotice`）、`Decision.profile`（該次評估使用的完整 Profile）、`Listing.min_horizon_months`、`Listing.liquidity_needs`，以及 `SuitabilityAssessment` 的投資期限、流動需求、偏好風險、風險承受與逐項服務結論。欄位為預設值時不寫入，舊修訂因此可照常讀取，重新編碼後的位元組也相同，不需要 migration 或回填。寫入新欄位後，舊版程式會拒絕讀取該筆修訂。需要回復時請採前向修補，不要退回舊程式。

排程與風險變動要求 KYC 更新時，M03 在同租戶、同申辦當時最後一筆評估記下 `SuitabilityAssessment.kyc_refresh_at`。先依評估版本排序，以最近一次帶記號的版本為界，當時及以前的適合或附條件結果只能列為待重評。部分否決合評保留原始逐項決定及整筆否決。重簽後排除原條款評估，仍保留新條款生效後的更新界線。無新評估時再次更新不重複升版。舊修訂未載此欄時依 `_ADDED` 還原為 `None`，不從可能因其他作業變更的 `updated_at` 推測更新時間。此記號留在 M03 修訂內，不改 HTTP 或事件格式。

保護介面 `seal(tenant, purpose, plaintext) -> (key_ref, ciphertext)` 及 `unseal(tenant, purpose, key_ref, ciphertext) -> plaintext` 必須由宿主以已驗證加密實作，綁定 tenant 與 `m03:v1:{collection}:{key_digest}:{revision}`。保護動作不另存業務事實。測試只模擬介面與用途核對，沒有驗證 KMS。禁止將 DSN、原答、收據或解封內容寫入日誌。

1. 每次 callback 以獨立交易讀取同一租戶各鍵的最新修訂。寫入使用 READ COMMITTED，先按租戶取得交易級 advisory lock，再讀狀態。即使第一筆評估尚無可鎖資料列，等待中的命令仍能讀取前一筆已提交結果。
2. 原命令重查權限，再依租戶、客戶、actor、staff/member、重試鍵核對原 action 及排序後的選擇。相同命令回原回應和版本，異內容回 409，新鍵帶舊版本回 412。重評不以新期限改寫舊 Run。雖然舊收據保留當時選擇，失效交接不得用於新申辦。
3. callback 成功後僅對變動鍵追加修訂。業務狀態、收據、稽核、事件在同一次 commit 生效。拒絕隱含刪除，禁止改寫獨立稽核與收據。讀取不落盤。KYC 既有受拒操作另記安全稽核的行為保留。資料庫寫入或 commit 失敗回安全錯誤，未知結果需以原鍵查證。
4. 同租戶寫入會互相等待。此設計會載入該戶各鍵的當前值，每次變動的 workspace 會保存其完整歷史。大租戶吞吐量、資料增長、金鑰輪替、保存期限、備份還原及清理需在正式上線前量測與核定。

## Migration 與回復

1. 依[共用程序](../../../migration-operations.md)停寫，保存可還原備份與對應金鑰版本。受控 runner 取得互斥鎖，核對所有已發行的前序版本與 checksum。空庫按 [numbered_migrations()](../../../tools/verify_database.py) 排序套用正式檔。既有正式庫僅補未登錄的版本。0007 由 AUDIT 持有，若已發行則依序套用。0008 檢查 0006 的 `compliance.command_revision` 標記，未依賴 AUDIT 的資料表。標記不能替代 runner 的完整歷史檢查。
2. 已登錄 0008 且 checksum 一致由 runner 跳過。歷史不明或 checksum 不符即停止。若未登錄，先檢查下列查詢，第一欄應存在，第二欄須為 NULL。缺少前置表、同名空表、DEV-12 舊表及直接重套均會以 SQLSTATE `55000` 中止。收到錯誤先 ROLLBACK，保留原件與金鑰並停止放流量。交資料 steward 核對租戶、來源、集合、每鍵完整修訂、原回應與事件序號。禁止以相同欄位推定歸屬、改名避檢、刪表重建或補登已遷移。舊庫轉換需另案驗證。

```sql
SELECT to_regclass('compliance.command_revision'), to_regclass('kyc.m03_state_revision');
```

3. 0008 單一交易建立空的 `kyc.m03_state_revision`、identity 序列及複合主鍵索引，附租戶 FK、FORCE RLS、權限與拒絕 UPDATE／DELETE 的 trigger。只授予 longhao_m03 查詢與新增。建立 FK 會鎖定 core.tenant，單次等鎖上限 5 秒、單敘述上限 120 秒，總維護窗由 runner 限制。無回填或既有表重寫。升級前後核對既有 KYC 答案、評估、core 收據與 outbox。確認新表空白，檢查 [MATCHING_SCHEMA_SQL](../../../../tests/modules/matching/test_ux5_matching_migration.py) 與受限角色查原、隔離及重播，再開放寫入。
4. 提交前失敗整筆回滾。提交後先停寫並保留修訂，優先前向修補。必要時從備份還原至隔離庫，逐戶比對原命令、訂閱交接、稽核、事件及停機後增量，核對原鍵重播不新增資料，再受控切換。禁止為回復而重送事件或切回記憶體。空庫無法恢復程序先前丟失的合成資料。

本表是這組 callback 的唯一儲存位置。現有 kyc 正規表、[M03 原提案](../../M03/README.md) 及共用 core audit/outbox 未改動。模組 publisher 從本表取出事件，共用稽核查詢、外部事件匯流排、正式保護介面、容量與保存政策仍待相應 steward 驗證。
