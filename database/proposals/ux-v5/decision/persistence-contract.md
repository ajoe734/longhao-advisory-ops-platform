# UC-05 PostgreSQL 儲存與可信宿主提案

[UX5-DECISION](../../../../project/ux-v5-workpackets/UX5-DECISION.md) 的 [DEV-5 儲存及裝配](../../../../tests/modules/decision/ux5-persistent-composition.md) 與 [DEV-6 註冊驗證](../../../../tests/modules/decision/ux5-host-registration.md) 共用此契約。三個正式儲存共同組裝的驗證見 [DEV-8](../../../../tests/modules/decision/ux5-postgres-composition.md)。沿用 OpenAPI、事件、驗簽與授權規則。[SQL 仍為提案](persistence.sql)。未修改共用 migration、正式設定或外部專案。

## 裝配與接回點

正式宿主提供專屬登入、已驗證的租戶 UUID、經核定且大於零的收據保留期間、已裝配的 `DecisionIntake`、研究服務和驗簽器。連線資料不得由 HTTP 請求提供或寫入日誌。受控啟動端須在探索模組前注入依賴。下例的 `config` 使用 `synthetic_providers=False`，`dsn` 可共用，也可讓三個儲存各用一個登入。其餘模組的裝配省略。

```python
runtime = PlatformRuntime.bootstrap(config, authenticator=authenticator, discover_modules=False)
runtime.pantheon_repository = PostgresPantheonRepository(dsn, tenant_id, receipt_retention=receipt_retention)
runtime.catalog_repository = PostgresCatalogRepository(dsn, tenant_id, receipt_retention=receipt_retention)
runtime.decision_host = DecisionHost(
    repository=PostgresDecisionRepository(dsn, tenant_id, receipt_retention=receipt_retention),
    intake=intake, find_research=research.find_research,
    handoff=research.handoff, eligible_analysts=research.eligible_analysts,
    assign=research.assign, verifier=verifier, tenant_id=tenant_id,
)
runtime.discover_modules()
```

[DecisionHost](../../../../apps/api/src/modules/decision/composition.py) 只建構現有 [DecisionInbox](../../../../apps/api/src/modules/decision/service.py) 和 [create_router](../../../../apps/api/src/modules/decision/http.py)。`DecisionHost._validate` 核對 repository 確切型別、租戶及 intake 型別。驗簽器、來源權威、會員 lookup、證據與研究回呼需宣告 `is_fake = False` 並提供所需方法。綁定方法由所屬物件宣告。宿主檢查 intake 實際使用的 `source_authority`、`_member_lookup`、`_evidence_exists`，後兩個為現行內部屬性，未來介面變動須同步核對。信任宣告不能驗證供應商身分，部署者仍須選定已通過契約驗收的實作。

[M05 的 register](../../../../apps/api/src/modules/pantheon_intake/plugin.py) 負責唯一掛載。勿另行呼叫 `runtime.include_router(host.router(runtime))`。已掛載 M05 時再次註冊會拒絕並保留原路由。正式路徑先驗證所有必需依賴，再建立三組路由。直接註冊失敗會拋出例外。`discover_modules()` 會將失敗記成 M05 `broken`，使 readiness 回 503。啟動端應檢查 readiness，不能只看 bootstrap 是否回傳物件。

| 受控注入位置 | 驗證與權限 |
| --- | --- |
| `runtime.authenticator` | 具同步 `authenticate` 及明確的 `is_fake = False`。拒絕內建合成身分來源。員工與會員的身分、狀態、角色及租戶來自認證結果。 |
| `runtime.decision_host` | 使用現有 `DecisionHost`。收件、候選研究及 catalog 三個 POST 共用其同步驗簽器和綁定租戶。驗簽、來源、會員、研究、證據及時鐘必須符合既有同步呼叫方式。 |
| `runtime.pantheon_repository`、`runtime.catalog_repository` | 使用已合併的 [PostgresPantheonRepository](../../../../apps/api/src/modules/pantheon_intake/postgres_repository.py)（#425，`04403a03`，[契約](pantheon-intake-persistence-contract.md)）與 [PostgresCatalogRepository](../../../../apps/api/src/modules/catalog/postgres_repository.py)（#433，`29a5d294`，[契約](../catalog/catalog-persistence-contract.md)）。註冊只核對 `is_fake = False` 及同步 `atomic`、`read`，不核對型別與租戶，部署端須傳入與 `DecisionHost` 相同的 `tenant_id`。租戶不符時收件回 403 `tenant_mismatch`，不寫入資料。 |
| `runtime.catalog_service_links` | 延續 catalog 的選用介面。提供時須為可信同步 `read`。缺少來源不能推定零影響。現有平台身分無服務影響讀取 scope，註冊不會為員工新增權限。 |

只有明示 `development` 或 `test`、`synthetic_providers=True` 且未注入上述宿主與資料埠，才建立合成世界、假驗簽器與 SQLite。正式裝配不讀 `LONGHAO_DECISION_SQLITE_PATH` 或預設 SQLite 目錄，沒有雙寫、雙讀或失敗回落。部署端的真實身分、驗簽、資料與研究服務仍待接線及供應商驗證。

## Schema 與資料責任

在一次性 PostgreSQL 16+ 測試庫依序套用[全部正式 migrations](../../../migrations/)（DEV-6 基線為 0001–0008）與本提案。三個儲存共用一庫時，再依序套用 [M05/001](../../M05/001_pantheon_intake.sql)、[候選提案](pantheon-intake-persistence.sql)、[M05/002 型錄](../../M05/002_portfolio_catalog.sql)及[型錄提案](../catalog/catalog-persistence.sql)。測試另外建立合成租戶、actor 和登入。舊 [M05/002](../../M05/002_decision_inbox.sql) 使用同名表及不同欄位，缺少目前的終態、查詢結果及來源歷史。兩份提案不可疊用。正式部署前由資料 steward 核定版本、既有資料轉換與還原程序，本卡未提供現役資料庫升降版。

| 資料 | PostgreSQL 映射及限制 |
| --- | --- |
| 案件與來源 | `research.decision_case` 對租戶與事件設唯一鍵，沿用 [repository.py](../../../../apps/api/src/modules/decision/repository.py) 的 `_case_to_json` 及 `_case_from_json`。JSON 內的租戶、案件、事件、摘要與版本需符合欄位。原事件、會員授權快照、持倉變化、交接、時間軸及 `linked_research` 保留。 |
| 衝突與撤銷 | 同事件異內容進案件 `conflicts`，包含異版原文、`queried_at`、`query_state`、`query_reason`、`authority_sha256`、來源時間與處置。當前來源限制及前次限制存 `source_block`、`source_history`，保留 `source_expired`、`source_withdrawn`。 |
| 收件前隔離 | 尚未建案的事件因來源歸屬不符，或內容缺漏、矛盾而被拒時，`research.decision_source_quarantine` 以租戶、事件、摘要識別，每種內容一列。原因、須更正的欄位 `correction_fields`、來源時間、收件時間、關聯 ID 與解除時間一起保存，不保存事件原文。同一內容改因其他原因被拒時更新原列的原因，並新增一筆稽核。同一事件成功建案時，在同一交易更新該租戶該事件所有未解除列的 `resolved_at`，含摘要不同的列。舊列沒有 `correction_fields`，讀取時視為空。留列界線見[差異表](../../../../tests/modules/decision/ux5-decision.md#首次收件的隔離)。 |
| 冪等與重播 | `core.idempotency_record` 以租戶、actor、OpenAPI operationId、呼叫鍵唯一。`ingest_decision_event` 記事件摘要及事件 ID，依現行服務重新檢查隔離與重送結果。`act_on_decision_case` 記命令指紋、200 和案件 ID／版本。完整操作回應存 M05 專屬、只准查詢及新增的 `research.decision_action_response`，以租戶、收據、actor、指紋聯查，核對案件與版號後才重播。 |
| 稽核與 outbox | `core.audit_event` 對 M05 只開放 INSERT，未成案時以稽核 ID 作資源 ID，保留原事件引用。repository 的 `audit_events` 僅收當次待寫事件，歷史由授權稽核端查閱。`core.outbox` 沿用 M05 的 `decision.case_changed` 與序號，只載入此類決策事件。 |

## 交易與失效

[PostgresDecisionRepository](../../../../apps/api/src/modules/decision/postgres_repository.py) 每次操作使用獨立交易，核對非特權登入與模組角色，執行 `SET LOCAL ROLE longhao_m05` 及交易範圍的 `app.tenant_id`。逐次檢查必要權限、強制 RLS 和租戶存在性。建構失敗拒絕掛載，執行中連線、授權或資料庫錯誤以 `DECISION_PERSISTENCE_UNAVAILABLE` 回傳 503，隱藏驅動診斷。租戶設定由可信宿主控制，RLS 的前提是登入與連線只交給該宿主。

讀取用 REPEATABLE READ READ ONLY，防止不同資料表各自讀到更新前後的狀態。寫入用 READ COMMITTED，先取得租戶範圍的交易 advisory lock，再讀取已提交快照。沿用 `DecisionInbox` 的授權、鍵衝突及版本判斷。案件更新以 tenant、id、舊 version 執行 CAS 並確認影響一列。案件、隔離、收據、回應、稽核及 outbox 在同一交易完成。服務要求保留的來源異常可在提交紀錄後才回 409 或 503。資料庫交易失敗則全部回滾，結果不明時依原鍵查核。

三個儲存各用自己的連線、交易與租戶鎖，沒有跨儲存的共同交易。其中一個斷線時只有該類請求回 503，另外兩個照常提交。需要跨儲存一致的流程不得假設會一起回滾。三者共用 `core.idempotency_record`、`core.audit_event` 與 `core.outbox`，以操作名稱或 aggregate 類型區分。候選與決策在同庫使用相同 actor 與相同鍵的驗證見 [DEV-9](../../../../tests/modules/pantheon_intake/ux5-candidate-persistence.md)。

此介面載入整戶快照，寫入按租戶串行，正式容量和鎖等待仍需量測。交易只涵蓋本庫，外部交接或指派不得依賴本地回滾，需在正式掛載前驗證下游冪等及復原。保留期間、過期收據與私有回應的共同清理、合法保留、角色配置及正式 M02／Pantheon 端點均待核定。測試用七天不代表營運政策。
