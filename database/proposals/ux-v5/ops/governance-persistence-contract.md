# UX5-OPS-DEV-22｜三類治理命令的持久化契約

接回 [UX5-OPS](../../../../project/ux-v5-workpackets/UX5-OPS.md) W02、W04、W05。沿用 [DEV-20 可信來源](trusted-governance-composition.md) 的十條治理路由、身分驗證、逐案權威、原件及業務回執。UC-21-C 供應商原筆恢復工作台仍走原來的 world 組裝。DEV-24 已把治理資料表與最小授權納入正式 migration。正式 app、HTTP、業務政策、人員角色及事件目錄維持原狀。

## 明確配置

在非合成且非 production 的 runtime、第一次建立路由前，由伺服器組裝端傳入專用連線設定與平台的 [AuditChain](../../../../apps/api/src/modules/audit/repository.py) 實作。連線資訊不得由請求提供。下列是待整合端接回的呼叫方式。

```python
from modules.recovery.composition import configure_trusted_governance
from modules.recovery.http import create_router
from modules.recovery.postgres_repository import PostgresConfig

configure_trusted_governance(
    runtime, sources, persistence=PostgresConfig(dsn=connection_info, chain=audit_chain)
)
runtime.include_router(create_router(runtime, None))
```

- [composition.py](../../../../apps/api/src/modules/recovery/composition.py) 在同一份綁定內選定命令 bus 和版本讀取器。已配置時三個服務共用專屬 CommandBus 與 [PostgresRepository](../../../../apps/api/src/modules/recovery/postgres_repository.py)。runtime 的其他模組照舊。重複配置、合成 issuer、production 都拒絕。未提供 persistence 的 DEV-20 測試路徑保留程序內語義，無跨程序保證。
- 以原有 SecurityIncidents、PrivacyRequests、VendorGovernance 的公開入口包住交易。查詢涵蓋 view、investigation、approved_notice、case_view、eligible。寫入涵蓋 execute 的前置核對、CommandBus、handler 及重播後的權限重查。交易只在該次呼叫內可用。命令結果等到連線提交成功才交給 HTTP adapter。
- CaseAuthority.resolve 必須由獨立權威提供完整 Principal、當前職務、用途、案號、動作及已提交版本。缺少歷史不能推定為 0。每次授權檢查將其與同一 PG 交易內的版本比對，並要求 core.actor 同租戶、啟用、未離職且為真人。版本落後、撤權或原件遺失均不可洩漏原回執。權威與原件投影須支援同步本地讀取，不能等待同一命令提交或呼叫外部通路。

## 單次交易的資料責任

依[升級程序](../../../migration-operations.md#11-uc-21-0010)套用 [0010](../../../migrations/0010_recovery_governance.sql)，這是建立 recovery.governance_revision 的唯一入口。若已有 recovery 命名空間就停下並保全原件。每次成功新增一列，主鍵為租戶、aggregate 類型、案號與版本。狀態及原回應只在本模組保存完整版本，拒絕修改與刪除。每列以同租戶唯一外鍵指向三筆 core 證據。業務回執仍由來源 owner 查核，不能用命令回執證明已通知、已刪除或已退出。

| 入口與事件 | aggregate | 命令回應及事件 payload | 成功 audit 分類 |
| --- | --- | --- | --- |
| m14.security_incident → operations.security_incident_changed | security_incident | action | internal |
| m14.privacy_request → operations.privacy_request_changed | privacy_request | action、status | personal |
| m14.vendor_governance → operations.vendor_governance_changed | vendor_engagement | action、status | internal |

1. 每次開新連線，使用 READ COMMITTED，查詢另設 READ ONLY。拒絕 superuser、BYPASSRLS 及非 longhao_m14 成員。交易內切到 longhao_m14，設定 app.tenant_id，確認本表及 core.actor、audit_event、outbox、idempotency_record 都已強制且實際套用 RLS。治理表須只有一條涵蓋全部操作、適用於 longhao_m14 的 permissive 政策，讀寫條件均比對 core.current_tenant_id()。異常回 503。
2. 寫入按固定順序取得回執鍵、案件的 transaction advisory lock，涵蓋尚無資料列的首次建立。相同租戶、人員、命令、原鍵以公開 command_fingerprint 驗證案號、型別、expected_version 與 payload。相符時比對完成狀態和歷史列定位，再交原服務重查。異文 409。新鍵對最新版本做 CAS，舊版 412。主鍵再阻擋重複版本。
3. handler 通過後依序寫 core.audit_event、core.outbox、core.idempotency_record、recovery.governance_revision。稽核僅保留遮罩欄名，chain.lock_prior_hash 必須在同一連線鎖定並讀取上筆摘要。權限拒絕沿用核心的獨立 denied 紀錄。一般 M14 不需 SELECT core.audit_event。
4. 每個版本恰有一個對應事件，sequence_no 等於版本。EventCatalog.require 及 validate 驗證完整信封。outbox 的唯一範圍只有 tenant、producer、key，故以 recovery 加事件 UUID 作穩定去重鍵。原鍵及請求摘要留在 core.idempotency_record，redacted_response 僅含 aggregate_id、version、event_id。缺約或驗證失敗回 500 並回滾。資料庫無法連線、寫入缺列、交易中止或提交失敗回 503，不能轉往 runtime.store。若提交結果未知，只能用原鍵查原。
5. 本路徑不讀取客戶端授權欄位，不啟動 worker 或外部操作。[DEV-21](../../../../tests/diagnostics/ux5-governance-events-patch.md) 尚待 steward 晉升。測試注入的三份 v1.0.0 internal schema 只供隔離驗證。晉升時須一併將本卡的 proposal_config 正例改成正式目錄，反例改成明確移除三項事件的測試目錄。

## 上線前須另行交付

- Data steward 核定備份與回復、既有案件和回執的同版回填與核對、加密、留存及刪除政策。0010 不移入舊提案資料。repository 沿用長期回執的 infinity。外鍵會保留原事件、回執及稽核，清理或歸檔需先協調。不得用空庫、舊快照或雙寫作切換。復原後先保持外送關閉，核對權威版本與三項證據再恢復服務。
- 平台配置正式 psycopg 相依、專用登入與最小權限。0010 只授予 longhao_m14 對 recovery schema 的 USAGE、八欄 SELECT 與九欄 INSERT。audit_id 只能寫入，created_at 由資料庫產生。測試只配置合成登入與稽核鏈替身。正式稽核鏈、身分及來源真實性、資安和供應商核心的合成限制仍待原線確認。
- 正式 app/http、事件、RBAC、消費者、跨登入與完整 DR 留母卡。未對正式資料或權限執行 SQL。驗證範圍見[遷移與查原紀錄](../../../../tests/modules/recovery/ux5-governance-migration.md)。
