# M01 持久化與宿主契約提案

UX5-PROFILE-DEV-10 接回 [UX5-PROFILE](../../../../project/ux-v5-workpackets/UX5-PROFILE.md) 的 W01、W04 與既有 W05 資料。以 `1e18ee78fd9fb03200f274a88034561766178d8d` 為基準。只提交[增量 SQL](customer-identity-persistence.sql)，未編 migration 號、未部署、未改共用契約。執行證據見[驗收紀錄](../../../../tests/modules/customer_identity_application/ux5-persistent-composition.md)。

## 宿主與權威來源

[plugin.register](../../../../apps/api/src/modules/customer_identity_application/plugin.py) 讀取平台既有的 `environment` 和布林 `synthetic_providers`。僅 development 或 test 明確開啟合成模式且沒有注入宿主時，建立獨立記憶體測試世界。其餘允許的環境需關閉合成模式，注入 [M01Host](../../../../apps/api/src/modules/customer_identity_application/composition.py) 並提供受信的 `runtime.authenticator`。缺件、混用或未宣告信任時拒絕掛載，不回退到合成資料。

宿主在建立平台與探索模組之間注入，以下名稱代表由部署端提供的實例。實際連線設定、秘密管理、輪替和保留期限由公司與平台 steward 核定。本模組不從請求、環境檔或模組預設值取得正式秘密。

```python
runtime = PlatformRuntime.bootstrap(config, authenticator=authenticator, discover_modules=False)
repository = PostgresRepository(dsn, protection, receipt_retention=retention)
runtime.m01_host = M01Host(
    repository=repository, identity_provider=identity_provider, evidence=evidence,
    customer_sources=customer_sources, bindings=bindings, corrections=corrections,
    publisher=publisher, hmac_key=hmac_key,
)
runtime.discover_modules()
```

- 上述示例是 M01 探索接點。共用平台仍負責其餘模組、共用路由、服務能力與 readiness。正式打包需提供 psycopg 3 及 worker 模組。未設定的預設 production bootstrap 無法載入 M01。
- 信任由宿主進程注入，每個實作須明示 `is_fake = False` 並具備契約方法。這個宣告無法替代身分核驗或供應商驗收。每次 HTTP 呼叫須由 authenticator 取得啟用中的 Principal。客戶身分經 `bindings.customer_for(principal)` 依同一租戶已核實的 subject 解析，缺對應回 403。員工與服務沿用服務端角色與用途檢查。不得以 actor UUID、客戶輸入或自訂 header 推算歸屬。
- 正式宿主的 `allow_unmatched_staff_link` 預設為 false。無重合時能否由一人連結仍待核定。只有明確啟用且有可比對聯絡資料時，員工才可直接連結無重合的新帳號。任一重合都須交獨立覆核。既有環境需由 steward 補建 `merge_link_hold` 和對應權限、租戶政策及不可變觸發器，核對舊聯絡索引後才啟用，不重放整份 SQL。
- identity_provider 核對 issuer、audience、有效期、nonce、subject 與提供者證據。evidence 在租戶內查物件、作者、digest、保留與合併限制。customer_sources 提供 360 受限摘要。HMAC 金鑰需至少 32 bytes，跨實例保持一致。更換前須安排受控索引重建與游標失效。
- `ProtectionPort.seal(tenant, purpose, plaintext)` 回傳非空 key reference 和密文字節，`unseal` 驗證後解封。宿主須用核准的認證加密，把租戶及含 customer 或 receipt UUID 的 purpose 綁入驗證資料，支援歷史金鑰。禁止傳明文、回顯密文或明文備援。測試的檔案代號只模擬此邊界。
- 獨立排程程序使用相同資料庫與宿主設定，呼叫 `host.workers_for(tenant_id, actor_id)`。tenant 及 service actor 取自受信訂閱設定，事件不能選擇租戶。consumer.consume 收已驗來源的 envelope，corrections.run_once 與 outbox.run_once 先提交租約再呼叫外部 port，jobs.lease 不搶更正通知。沒有由 API 自動啟動背景發送。

## 資料與交易

依序套用 PostgreSQL 16 [0001–0005](../../../migrations/)、[M01 001](../../M01/001_customer_identity_application.sql)、本卡 SQL，再套用 UX5-PROFILE 的 [registration-review.sql](registration-review.sql)（核對結論、重新檢核、來源衝突、同步調查、更正結案欄位、合併判定理由、明示連結衝突與事件版本）。`evidence` 另須提供 `content_size` 與 `answers`。隔離測試在 0005 後另載 [001_synthetic](../../../seeds/001_synthetic.sql)。正式資料應由 steward 完成前案欄位及證據回填、權限審查與驗證。新表與新增 ordinal 只套用一次。現有合併證據和來源歷史若缺位置，按既有建立時間及識別碼穩定排序，原始次序須另核對。無法解封的歷史客戶資料會拒絕讀取，啟用前要確認 PII 與 key reference 已回填。既有記憶體內容沒有可用的持久化來源，需經授權的原始事件或備份重建。

| 權威資料 | 寫入與讀回 |
| --- | --- |
| 客戶、身分與聯絡 | customer.customer 的 pii_ciphertext、pii_key_ref 保存顯示名稱與遮罩聯絡。external_identity 的 provider、subject_hmac、assurance_level 與 proof_asset_id 綁定驗證事實。contact_lookup 允許多個相同 HMAC，交由 merge_case、merge_case_evidence 及 customer_alias 保留異人覆核。merge_case_statement 逐人追加理由、說明與所附依據，不改寫。明示連結至既有案的保留客戶時，merge_link_hold 將這一側也列入待釐清，直到同一對客戶有結論。 |
| 申辦與同意 | application、application_touch 保存原始來源、後續觸點與跨域狀態。consent 追加證據。M02–04 事實由既有事件接收，外鍵須已存在，M01 不新增其他模組的原件。kyc_status 欄位只保存 M03 的決定。承接條件須讀 M01 的申辦回應，網站最新收件未核對時為 refresh_required，不可直接讀欄位。 |
| 收件版本 | registration 固定同戶歸屬，registration_event 保存每次 event_id、request hash 與首次送達的來源版本。registration_version 以租戶、收件與 event_version 保存原版本、附件及同意版本中繼資料。最新版本從不可變歷史計算。僅保存原件引用與 digest，允許識別缺件、不可讀、未提交和同步錯誤。引用不能直接授權讀物件。 |
| 更正與通知 | correction_request 外鍵鎖定原版本與同戶客戶。已送達仍屬未結，保留歷史重複筆。新請求在同租戶鎖內重新檢查全部未結，與 m01_job 一起提交。過期或結果不明的通知只查原回執，達上限轉人工。 |
| 共用收據 | core.idempotency_record 保留 actor、operation、key、請求 hash、回應狀態及最小指標。customer.command_response 以同一 UUID 保存受保護的結果、原 ETag 版本或業務衝突。到期時間由宿主指定，無自動刪除或逾期盲重做。 |
| 稽核和事件 | core.audit_event 僅追加受限欄位，清單等無原件 ID 的查詢用稽核 ID 作 resource_id，原始 null 留在 redacted_changes。core.outbox 僅處理 M01 producer，事件鍵以事件類型、原件、版本及命令鍵摘要區分。core.inbox 僅處理 M01 consumer，保留原 producer、序號、版本和 payload hash。 |

[PostgresRepository.atomic](../../../../apps/api/src/modules/customer_identity_application/postgres_repository.py) 每次建立獨立連線，檢查非特權登入、SET LOCAL ROLE longhao_m01、RLS、必要權限和 schema。交易設定 app.tenant_id 與 app.actor_id，鎖定並核對 core.actor 啟用狀態及 human／service 類別。同租戶 M01 交易以 advisory transaction lock 排序，在取得鎖後以 READ COMMITTED 重讀。既有資料更新用 tenant、主鍵及版本 CAS，核對一筆異動。領取 outbox 使用 FOR UPDATE SKIP LOCKED。獨立拒絕稽核保留給業務或授權拒絕，儲存失敗回 503 並整筆回滾。對外事件仍為至少一次交付。

本次不改 API、RBAC、事件 schema 或核定狀態，保留[收件清單 HTTP 提案](registration-queue-http-contract.md)。不變更未接入 plugin 的合成 duplicate automation。未覆蓋完整平台啟用、壓測、災備演練或外部串接。同租戶交易序列化，清單仍依現有服務規則掃描租戶資料，需量測容量及延遲。復原時停寫與停送，保留版本、金鑰、audit 和收據，核對來源、未結更正及 provider 回執後才由 steward 前向修復，不能刪除歷史或換鍵重送。
