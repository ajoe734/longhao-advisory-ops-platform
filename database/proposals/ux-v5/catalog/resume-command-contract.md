# 型錄暫停後有條件恢復命令：共用契約差異提案

母卡：[UX5-CATALOG](../../../../project/ux-v5-workpackets/UX5-CATALOG.md)（原交付、差異表、畫面證據與兩項驗收鍵全部保留）。
本子卡：`UX5-CATALOG-DEV-12`，基準 `origin/dev@15bf3d69547b0d04b290e814fb66cfdfb431e126`（已含 `UX5-CATALOG-DEV-11`）。
本子卡僅實作服務層命令與純判讀輔助，**未修改** `http.py`、`api/` OpenAPI、事件登錄、`postgres_repository.py`、SQL migration、`config/rbac-matrix.csv` 或 `apps/admin/` screens/tests。
待 `UX5-FOUNDATION-DEV-2` 釋出共用 screens 後，由母卡接回 S02.1 與 S02.2。

驗證證據見 [ux5-resume-command.md](../../../../tests/modules/catalog/ux5-resume-command.md)。前序唯讀查核契約見 [resume-readiness-contract.md](resume-readiness-contract.md)。

## 一、已實作的服務層介面

| 模組／符號 | 用途 | 角色／授權（沿用現有 RBAC，不新增權限） |
| --- | --- | --- |
| `resume_readiness.restored_state_for_paused(record)` | 依 `record.reviews` 狀態機重放決定暫停前的狀態；暫停期間的 `research_verified` 不會推進流程狀態，確保未曾核准版本永不因恢復變為 `approved` | 純函式 |
| `resume_readiness.evaluate_resume_command(readiness, paused, ...)` | 直接消費 DEV-11 `project_resume_readiness(...)` 輸出，不複製修訂／隔離／風險／關聯判讀規則，彙整阻塞項與目標狀態 | 純函式 |
| `PortfolioCatalogService.confirm_resume_risk(...)` | 暫停期間記錄研究主管的風險確認審查（`action="research_verified"`），維持 `listing_state="paused"`，版本 +1，與稽核／outbox 同筆提交 | `staff` 且具 `research_supervisor` |
| `PortfolioCatalogService.resume(...)` | 在目錄鎖外查詢服務關聯，查詢前（Check 1）、查詢後（Check 2）與原子提交內（Check 3）三重核對版本、來源摘要與沿革，原子交易內重跑 DEV-11 判讀與 `evaluate_resume_command`，狀態、審查、稽核、outbox 同筆提交 | `staff` 且具 `compliance_reviewer` 或 `compliance_supervisor`，另需精確 scope `catalog:service_impact:read` |

## 二、建議 HTTP 路由與標頭（待 steward 接入 `http.py` 與 OpenAPI）

本子卡未改 `http.py` 或 OpenAPI；以下為後續整合提案：

| 方法與路徑 | operationId（建議） | 必要標頭 | 說明 |
| --- | --- | --- | --- |
| `POST /catalog/portfolios/{portfolio_id}/resume-risk-confirmations` | `confirm_portfolio_catalog_resume_risk` | `Authorization`、`If-Match`（強整數 ETag）、`Idempotency-Key` | 研究主管確認暫停後風險，不改變 `listing_state` |
| `POST /catalog/portfolios/{portfolio_id}/resumes` | `resume_portfolio_catalog` | `Authorization`、`If-Match`（強整數 ETag）、`Idempotency-Key` | 合規審查／主管依條件恢復暫停模型，回傳 `Cache-Control: no-store`、`ETag`、`Idempotency-Replayed` |

> 備註：兩支端點均須傳遞 `expected_portfolio_ref` 與 `expected_source_snapshot_sha256`（建議放在請求 body 並於 `http.py` 轉交給服務層參數，或維持 query 綁定；由 OpenAPI steward 定案）。若沿用既有 `POST /catalog/portfolios/{portfolio_id}/reviews` 增加 `action="resume"`，則須同步處理舊用戶端封閉列舉相容性（見第五節）。

## 三、請求與回應欄位

### `confirm_resume_risk` 請求 body

| 欄位 | 型別 | 必填 | 說明 |
| --- | --- | --- | --- |
| `pause_review_id` | `string` | 是 | 指明針對哪一筆現行暫停紀錄確認風險 |
| `reason_code` | `string` | 是 | 確認原因代碼 |
| `evidence_ref` | `string` | 是 | 風險確認佐證引用 |
| `note` | `string \| null` | 否 | 補充說明 |

### `resume` 請求 body

| 欄位 | 型別 | 必填 | 說明 |
| --- | --- | --- | --- |
| `reason_code` | `string` | 是 | 恢復原因代碼 |
| `evidence_ref` | `string` | 是 | 恢復核定佐證引用 |
| `pause_review_id` | `string` | 是 | 對應現行 `pause` 審查 ID |
| `research_review_id` | `string \| null` | 視條件 | 暫停後由 `research_supervisor` 簽留的 `research_verified` 審查 ID；缺少或不符時於交易內拒絕 |
| `source_recovery_evidence_ref` | `string \| null` | 視條件 | 來源恢復／有效性佐證引用；缺少時拒絕 |
| `source_freshness_valid_until` | `RFC3339 string \| null` | 視條件 | 政策／作業核定的來源新鮮度截止時間（程式不寫死期限 TTL）；須晚於 `now` 且晚於 `max(source_occurred_at, risk_as_of, performance_as_of)` |
| `policy_decision_refs` | `object` | 視條件 | 含 `data_freshness` 與 `display_rights` 字串或 `null`；缺一即以 `pending_approval` 拒絕 |
| `service_impact_sha256` | `string (64 hex) \| null` | 是（比對用） | 核定時所見的 `service_impact.preview_sha256`，交易內重算比對 |
| `resume_scope` | `object` | 是 | 固定三鍵：`new_subscriptions` (`resume` \| `keep_paused`)、`existing_services` (`resume_verified` \| `keep_paused`)、`replay_stale_signals` (僅允許 `false`) |
| `resumed_service_refs` | `string[] (UUID)` | 否（預設 `[]`） | 確認恢復之有效服務引用；不可重複、不可與排除名單重疊 |
| `excluded_service_refs` | `object[]` | 否（預設 `[]`） | 每筆固定 `{ service_ref, reason }`，`reason` 僅允許 `contract_terminated`、`member_unsubscribed`、`pending_individual_review` |
| `note` | `string \| null` | 否 | 補充說明 |

### `resume` 成功回應（200 OK）

沿用既有 `to_staff_api(...)` 全部欄位（保留 `id`、`tenant_id`、`version`、`listing_state`、`reviews`、`published_listing_version` 等以相容 `catalog.command_response` CHECK 約束），另附加 `resume_summary`：

| 欄位 | 說明 |
| --- | --- |
| `restored_state` | 實際恢復後的狀態（核准版為 `approved`，未曾核准版為原待審狀態） |
| `pause_review_id`、`research_review_id`、`resume_review_id` | 關聯的三筆審查證據 ID |
| `source_recovery_evidence_ref`、`source_freshness_valid_until` | 採認的來源恢復佐證與截止時間 |
| `policy_decision_refs` | 採認的兩項政策決定引用 |
| `service_impact_sha256` | 提交當下重算一致的服務影響摘要 |
| `resume_scope` | `{ new_subscriptions, existing_services, replay_stale_signals: false }` |
| `resumed_service_refs` | 已核准恢復的有效服務引用（已排序） |
| `non_resumable_services` | `[{ service_ref, reason, resumable: false, in_service_impact }]`。`in_service_impact` 表示該引用在已核對的有效服務或待簽申辦內 |
| `deferred_application_refs` | 維持待個別處理的待簽申辦引用，不含已列入排除名單者 |
| `replay_stale_signals` | 固定 `false`（不補發暫停期間過時訊號） |

### DEV-11 十項條件在本命令中的處理

來源不變時，部分條件依 DEV-11 的判讀不可能滿足。下表列出命令如何處理，供獨審與母卡核定。以引用值處理的項目，程式只檢查有值，**不驗證引用內容**。

| 條件 | 命令的處理 |
| --- | --- |
| `pause_release` | 須指明現行 `pause_review_id`，由恢復審查本身留下解除紀錄 |
| `current_approval` | 有較新修訂或隔離即拒絕。從未核准者只能回到暫停前的待審狀態 |
| `source_recovery` | 未滿足即拒絕。`no_source_after_pause` 須附 `source_recovery_evidence_ref` |
| `risk_level` | 等級改變或來源遭隔離即拒絕。暫停後沒有新來源時，以研究主管的確認為準 |
| `research_review` | 必須滿足，且與 `research_review_id` 相同 |
| `compliance_review` | 由執行恢復的法遵角色承擔，不另要求一筆複核 |
| `product_review` | **不阻擋**。原稿步驟 4 寫「研究／產品主管」，現行 RBAC 沒有產品主管，本卡也未提供暫停期間的產品複核。若核定須由產品確認，須增加對應的確認動作並在此拒絕 |
| `service_links` | 必須滿足，並與 `service_impact_sha256` 相同 |
| `data_freshness`、`display_rights` | 須附政策決定引用。新鮮度另須附尚未到期的截止時間 |

`preview_sha256` 含關聯證據的 `observed_at` 與 `valid_until`。正式關聯來源在同一有效窗內須回傳相同的證據時間，否則每次恢復都會得到 412。

## 四、錯誤碼總表

| HTTP | Error Class / Code | 觸發條件 |
| ---: | --- | --- |
| 403 | `ForbiddenError` / `forbidden` | 角色不符、缺少精確 `catalog:service_impact:read` scope、或關聯來源拒絕（不洩漏供應端私有訊息，並寫入拒絕稽核） |
| 404 | `NotFoundError` / `resource_not_found` | 跨租戶或不存在的紀錄 ID（不呼叫關聯來源） |
| 409 | `ConflictError` / `catalog_listing_not_paused` | 所選紀錄並非 `paused` 狀態 |
| 409 | `ConflictError` / `catalog_pause_review_mismatch` | `confirm_resume_risk` 傳入的 `pause_review_id` 與現行暫停紀錄不符 |
| 409 | `ConflictError` / `catalog_snapshot_quarantined` | `confirm_resume_risk` 遭遇較新隔離修訂或暫停後隔離收件 |
| 409 | `ConflictError` / `catalog_source_version_stale` | `confirm_resume_risk` 遭遇較新可用來源修訂 |
| 409 | `ConflictError` / `catalog_resume_conditions_unmet` | DEV-11 條件或 `evaluate_resume_command` 未滿足（含 `pause_release`、`current_approval`、`source_recovery`、`risk_level`、`research_review`、`service_links`、`data_freshness`、`display_rights`） |
| 409 | `ConflictError` / `catalog_unapproved_scope_forbidden` | 未曾核准版本嘗試開放 `new_subscriptions="resume"` 或 `existing_services="resume_verified"` |
| 409 | `ConflictError` / `catalog_resume_scope_unsupported` | 已核准版本選擇 `new_subscriptions="keep_paused"`。恢復為 `approved` 就會重新對客公開，目前沒有欄位能保存「上架但不收新訂閱」，因此拒絕，不回報做不到的範圍 |
| 409 | `ConflictError` / `catalog_resume_scope_invalid` | `resumed_service_refs` 含不在已核對有效服務集合內的引用（如他模型、已終止或未知服務） |
| 409 | `ConflictError` / `catalog_resume_scope_incomplete` | `existing_services="resume_verified"` 但尚有有效服務未列入恢復或排除名單 |
| 409 | `ConflictError` / `idempotency_payload_mismatch` | 同 `Idempotency-Key` 但請求內容／版本／綁定雜湊不同 |
| 412 | `StaleVersionError` / `stale_version` | `If-Match` 版本過期、`portfolio_ref` 或 `source_snapshot_sha256` 不符、非現行上架決定者、關聯查詢期間或 Check 2→3 間有新收件／審查、或 `service_impact_sha256` 不符 |
| 422 | `ValidationError` / `validation_failed` | 缺 `Idempotency-Key`、非法 `If-Match`、不支援欄位、非 UUID／重複／重疊引用、非法時間格式 |
| 422 | `ValidationError` / `catalog_stale_signal_replay_forbidden` | `resume_scope.replay_stale_signals` 為 `true` |
| 428 | `PreconditionRequiredError` / `precondition_required` | 缺少 `If-Match` 版本 |

## 五、事件提案：`portfolio.catalog_resumed`

Producer：`M05`，`aggregate_type`：`portfolio_catalog`，沿用既有 `CatalogOutboxEvent.envelope()`（`schema_version: "1.0.0"`，待事件 steward 正式登錄後定案版本）。

Payload 欄位（**不含任何會員 PII**）：

- `portfolio_catalog_id`, `portfolio_ref`, `snapshot_version`, `source_snapshot_sha256`, `listing_state`, `reason_code`
- `pause_review_id`, `research_review_id`, `resume_review_id`, `service_impact_sha256`
- `resume_scope` (`{ new_subscriptions, existing_services, replay_stale_signals: false }`)
- `resumed_service_refs`, `non_resumable_services`, `deferred_application_refs`, `replay_stale_signals` (`false`)

建議消費者與界線：

| 消費者 | 收到事件後行為 | 禁止行為 |
| --- | --- | --- |
| M05 目錄 | 維持已恢復狀態與版本 | 不得讓舊版蓋過較新核准版 |
| M02 契約與權限 | 僅對 `resumed_service_refs` 逐件核對有效權益 | 不得重啟 `non_resumable_services`（已終止／退訂）或恢復收費 |
| M03 適合度 | 依 W03 決定是否重評 | 不得僅因恢復就建立全員工單 |
| M08 發布／M09 交付 | 僅處理恢復後的新內容 | `replay_stale_signals=false`，不得補發暫停期間過時訊號 |

`non_resumable_services` 中 `in_service_impact=false` 的引用不在已核對的關聯清單內，只是請求人的申報。消費者不得據此終止或變更任何服務。

`confirm_resume_risk` 沿用已登錄的 `portfolio.catalog_research_verified` 1.0.0，payload 與登錄結構完全相同，`listing_state` 為 `paused`，不需升版。

## 六、後續整合須變更的共用檔

| 共用檔 | 必要差異 |
| --- | --- |
| `apps/api/src/modules/catalog/http.py` | 註冊 `confirm_portfolio_catalog_resume_risk` 與 `resume_portfolio_catalog` 路由、`If-Match`／`Idempotency-Key`／`Cache-Control: no-store` 與 `Idempotency-Replayed` 標頭 |
| `api/build_contracts.py`、`api/openapi.yaml`、`docs/09-api-events.md` | 新增兩支端點契約、回應 schema、`resume` 列舉值與 `portfolio.catalog_resumed` 事件（採明確版本相容策略） |
| `database/proposals/M05/002_portfolio_catalog.sql` | `catalog.portfolio_listing_review.action` 的 `CHECK` 約束增加 `'resume'`（目前只允許五種既有動作。更新前，`resume` 在 PostgreSQL 會以 `catalog_persistence_rejected` 拒絕並全部回滾） |
| `apps/api/src/modules/catalog/postgres_repository.py` | `_load()` 的 `core.idempotency_record` 查詢條件除 `_INGEST` 與 `_REVIEW_PREFIX` 外，須納入 `confirm_resume_risk:` 與 `resume_portfolio_catalog:` 前綴以還原收據。更新前，`confirm_resume_risk` 在 PostgreSQL 會因收據讀不回而以 `catalog_state_not_storable` 拒絕並全部回滾 |
| 部分恢復的狀態欄位 | 若要支援「恢復既有服務但不收新訂閱」，須新增可保存的限制欄位，並由對客目錄與訂閱入口讀取 |
| `apps/api/src/modules/catalog/service.py`（`_allowed_actions`） | 本子卡刻意維持 `paused` 狀態回傳 `allowed_actions: []` 以保持既有測試與未更新前端相容；待前端 S02.1／S02.2 接線時再決定是否開放 |
| `config/rbac-matrix.csv` 與 `docs/18-decision-register.md` | 正式核定 `catalog:service_impact:read` 發放對象、新鮮度期限 TTL、展示權利依據，以及是否須加入「產品主管」角色或異人雙核限制 |
| `apps/admin/src/features/catalog/*`（S02.1／S02.2） | 待 `UX5-FOUNDATION-DEV-2` 釋出 screens 後接線，並將 `non_resumable_services` 與恢復條件清楚呈現給審查人 |
