# UC-05 持久化與宿主契約提案

UX5-DECISION-DEV-5 是獨立開發卡，不代行 [母卡 UX5-DECISION](../../../../project/ux-v5-workpackets/UX5-DECISION.md)
的外部驗收；母卡保留原交付、原候選與全部既有驗收。本卡只新增 PostgreSQL repository 與可信宿主裝配，核對
DEV-2、DEV-3、DEV-4 後的現行 `service.py`／`repository.py` 欄位，逐案記明於[驗收紀錄](../../../../tests/modules/decision/ux5-persistent-composition.md)。
只提交[增量 SQL](persistence.sql)，未編 migration 號、未部署、未改共用契約或 `database/proposals/M05/002_decision_inbox.sql`。

## 宿主與權威來源

[DecisionHost](../../../../apps/api/src/modules/decision/composition.py) 是 `synthetic.py` 既有開發期裝配的正式對應：
兩者都建構同一個 [DecisionInbox](../../../../apps/api/src/modules/decision/service.py) 並呼叫同一個
[create_router](../../../../apps/api/src/modules/decision/http.py)，composition.py 不複製命令處理或 HTTP 邊界。
`DecisionHost` 不讀取任何環境變數或預設目錄 -- 特別是 `synthetic.py` 的 `LONGHAO_DECISION_SQLITE_PATH`／
`decision_repository_path()`／`DEFAULT_DECISION_DATABASE_PATH`。DSN、tenant、`DecisionIntake` 執行個體、
研究交接的四個 callable（`find_research`／`handoff`／`eligible_analysts`／`assign`）與 webhook 驗簽器全部由呼叫端
以建構參數明示提供；缺件、型別不符或委任失敗一律在掛載前 raise，不回退到 SQLite 或記憶體。

```python
repository = PostgresDecisionRepository(dsn, tenant_id)
host = DecisionHost(
    repository=repository, intake=intake, find_research=find_research, handoff=handoff,
    eligible_analysts=eligible_analysts, assign=assign, verifier=verifier, tenant_id=tenant_id,
)
runtime.include_router(host.router(runtime))
```

- 本模組目前沒有自己的 `plugin.py`／manifest 掛載點；既有開發期裝配由
  [`pantheon_intake/plugin.py`](../../../../apps/api/src/modules/pantheon_intake/plugin.py) 第 131-133 行
  無條件呼叫 `modules.decision.synthetic.register(...)` 間接觸發。**正式宿主掛載的精確接回點**就是那一處呼叫：
  未來任務需在該檔依環境與受信設定二選一（如 M01/M01Host 與 OPS/governance_revision 的既有模式），呼叫
  `DecisionHost(...).router(runtime)` 取代目前的無條件合成呼叫。`pantheon_intake/plugin.py` 不在本卡
  `write_scopes`，本卡不觸碰它。
- `PostgresDecisionRepository` 宣告 `is_fake = False`，`DecisionHost._validate` 以 `type(...) is PostgresDecisionRepository`
  嚴格核對，拒絕任何子類別、`InMemoryDecisionRepository`、`SQLiteDecisionRepository` 或委任失敗的替身。`verifier`
  （`WebhookSignaturePort`）同樣以既有 `is_fake` 宣告核對，拒絕 `FakeWebhookSignatureVerifier`。
- `DecisionIntake` 本身與其內部的 `source_authority`／`member_lookup`／`evidence_exists` 這三個協作者目前沒有
  `is_fake` 宣告（`source_authority.py`／`member_portfolio.py`／`intake.py` 均不在本卡 `write_scopes`），
  `DecisionHost` 只能核對呼叫端確實傳入 `DecisionIntake` 的本尊型別，無法由 composition 這層結構性地證明
  其內部三個協作者不是 `synthetic.py` 的 `SyntheticSourceAuthority`／`SyntheticMemberPortfolioLookup`。這是
  本卡誠實標示、留給接回正式來源查核（M02／Pantheon 權威介面）任務處理的缺口，不在本卡聲稱已消除。
- 研究交接四個 callable 直接沿用呼叫端既有實作（例如母卡既有的 M06/M07 介接或未來正式交接服務），
  composition.py 不新建任何替代版本，只核對它們是 callable。

## 資料與交易

依序套用 PostgreSQL 16 [0001–0004](../../../migrations/)、本卡 SQL。隔離測試另載
[001_synthetic](../../../seeds/001_synthetic.sql)。

| 權威資料 | 寫入與讀回 |
| --- | --- |
| 決策案件 | `research.decision_case.state` 保存 `repository.py` 既有 `_case_to_json` 的完整投影（event、changes、conflicts、timeline、source_block／history、owner／candidate／review／assigned 等欄位），`version` 欄位與 `DecisionCase.version` 同步，作為資料庫層 CAS；不是只在應用程式記憶體核對版本。 |
| 來源隔離 | `research.decision_source_quarantine.state` 保存與記憶體 `source_quarantine` 列完全相同的字典；首次插入、`resolved_at`／查詢欄位更新皆為同一列的 UPDATE,從不刪除。 |
| 收件與操作冪等 | 不新增模組專屬收據表。收件鍵（tenant、integration_actor_id、idempotency_key）與操作鍵（tenant、actor_id、idempotency_key）都寫入既有 `core.idempotency_record`，以 `operation='decision_ingest'`／`'decision_action'` 區分；收件存事件雜湊於 `request_sha256`、原始 event_id 於 `redacted_response`，操作存命令指紋於 `request_sha256`、完整回應於 `redacted_response`（無 PII 封裝需求，未沿用 M01 的密封欄位）。 |
| 稽核與事件 | 直接寫入既有 `core.audit_event`（`resource_type='decision_case'`，缺案件 ID 時以稽核自身 ID 回填 `resource_id`，原始 null 留在 `redacted_changes`，`classification` 固定 `internal`）與 `core.outbox`（`producer='M05'`，`idempotency_key` 延用 `decision:{case_id}:{version}:{action}`），不新增模組專屬稽核或 outbox 表。 |

[`PostgresDecisionRepository.atomic`](../../../../apps/api/src/modules/decision/postgres_repository.py) 每次建立獨立連線，
檢查非特權登入、`SET LOCAL ROLE longhao_m05`、RLS 與必要權限，交易設定 `app.tenant_id`。寫入交易先以
`pg_advisory_xact_lock` 鎖定整個 tenant（即使鍵或案件尚不存在也排序），在取得鎖後以 READ COMMITTED 重新讀取整戶
案件、隔離列與收據快照，執行既有 `DecisionInbox` 傳入的回呼後，一次寫回案件（新增或帶 `version` CAS 的
UPDATE）、隔離列、新收據、新稽核與新 outbox 事件；任一步驟失敗（含模擬的交易故障）整筆回滾，連線或角色／RLS
問題一律拒絕並 raise，不回退到 SQLite 或記憶體。同 tenant 交易序列化後，同鍵並行只有一次真正的副作用，第二個
等待者讀到的是鎖後的新快照，異內容觸發既有 `DECISION_IDEMPOTENCY_CONFLICT`、同版本競爭觸發既有
`DECISION_VERSION_STALE`，兩者都是既有 `service.py` 邏輯本身已有的規則，持久化層只保證兩個行程看到的是同一份
真實已提交狀態。

本次不改 API、事件 schema、`DecisionInbox`／`http.create_router`／母卡既有驗收。不變更
`database/proposals/M05/002_decision_inbox.sql`、`pantheon_intake/plugin.py` 或任何現役 migration／部署設定。
未覆蓋完整平台啟用、壓測、災備演練或正式 M02／Pantheon 權威串接；同 tenant 交易序列化，未量測正式吞吐量。
