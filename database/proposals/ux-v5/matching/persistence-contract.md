# M03 原請求與評估歷史持久化提案

對應 UX5-MATCH-DEV-12，合併後接回 [UX5-MATCH W05](../../../../project/ux-v5-workpackets/UX5-MATCH.md)。[persistence.sql](persistence.sql) 只交資料 steward 評估。API 啟動不建表，沒有自動回填或切換現役設定。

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
)
```

- 非合成模式須明確設定 `synthetic_providers=False`。受信宿主提供明示 `is_fake=False` 的驗證器與各項 port。宣告由宿主負責，不能從請求指定。驗證器決定 tenant、actor、角色、身分類別及啟用狀態。會員必須再由 `bindings.customer_for(principal)` 解出該租戶本人客戶。未綁定即拒絕，不能用 actor UUID 推定。
- `applications.get_signed_application` 提供已簽資料、客戶、簽署參照及申辦版本。`customers.get_customer_version` 是 refresh 命令的版本依據。consumer 的 signed projection 只保留事件已提供的欄位，不能取代這兩個來源。
- `matching_inputs.read(tenant_id, customer_id)` 傳回已核對的 Profile、Listing、Offer。`subscribed_portfolios(tenant_id, handoff_id)` 提供下游確認集合。原路由及 `runtime.m03_matching.subscription_input` 共用同一服務。公司展示權限仍由 `ServiceCapabilityGate` 逐次判斷。既有 `synthetic-match-v1` 與 KYC 策略仍待正式核定，不得據此開啟 production。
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

保護介面 `seal(tenant, purpose, plaintext) -> (key_ref, ciphertext)` 及 `unseal(tenant, purpose, key_ref, ciphertext) -> plaintext` 必須由宿主以已驗證加密實作，綁定 tenant 與 `m03:v1:{collection}:{key_digest}:{revision}`。保護動作不另存業務事實。測試只模擬介面與用途核對，沒有驗證 KMS。禁止將 DSN、原答、收據或解封內容寫入日誌。

1. 每次 callback 以獨立交易讀取同一租戶各鍵的最新修訂。寫入使用 READ COMMITTED，先按租戶取得交易級 advisory lock，再讀狀態。即使第一筆評估尚無可鎖資料列，等待中的命令仍能讀取前一筆已提交結果。
2. 原命令重查權限，再依租戶、客戶、actor、staff/member、重試鍵核對原 action 及排序後的選擇。相同命令回原回應和版本，異內容回 409，新鍵帶舊版本回 412。重評不以新期限改寫舊 Run。雖然舊收據保留當時選擇，失效交接不得用於新申辦。
3. callback 成功後僅對變動鍵追加修訂。業務狀態、收據、稽核、事件在同一次 commit 生效。拒絕隱含刪除，禁止改寫獨立稽核與收據。讀取不落盤。KYC 既有受拒操作另記安全稽核的行為保留。資料庫寫入或 commit 失敗回安全錯誤，未知結果需以原鍵查證。
4. 同租戶寫入會互相等待。此設計會載入該戶各鍵的當前值，每次變動的 workspace 會保存其完整歷史。大租戶吞吐量、資料增長、金鑰輪替、保存期限、備份還原及清理需在正式上線前量測與核定。

## Migration 與回復

隔離測試依序套用 [0001 到 0005](../../../migrations/) 及本提案。測試使用新建的合成租戶，不讀既有環境。本表是這組 callback 的唯一儲存位置，沒有同步寫入或查找其他表、快取或合成世界。現有 kyc 正規表、[M03 原提案](../../M03/README.md) 及共用 core audit/outbox 沒有改動。此處保留模組稽核與事件，由模組 publisher 取出，未聲稱已與共用稽核查詢或外部事件匯流排整合。

資料 steward 仍需分配正式 migration 編號、核定資料模型、權限、保存計畫與既存資料轉換。空白新庫無法恢復其他程序先前丟失的合成資料。正式轉換前需停寫、核對來源快照及筆數、驗證每個舊鍵／交接與事件序號，再單次切換。出錯時停止寫入，保留歷史與金鑰，從經驗證的備份回復或前向修補。不得直接丟表或自動切回記憶體。
