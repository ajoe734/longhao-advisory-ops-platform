# 服務案重大缺失轉稽核改善流程（UC-14-D 第 6 步 → UC-20-B／UC-20-C）接線契約提案

接回：
- 原卡 **UX5-SERVICE**：[UX5-SERVICE.md](../../../../project/ux-v5-workpackets/UX5-SERVICE.md)（`UC-14-D` 第 6 步與正常完成說明）
- 差異表接回位置：[ux5-service-difference-table.md](../../../../tests/modules/service_cases/ux5-service-difference-table.md#L33)（第 33、90、101 行）
- 稽核流程：**UX5-AUDIT** [UX5-AUDIT.md](../../../../project/ux-v5-workpackets/UX5-AUDIT.md)（`UC-20-B`、`UC-20-C`）

本提案對應 **DEV-FIX-3B722C232DAB7D9C** 已完成的模組內實作 [service_referral.py](../../../../apps/api/src/modules/audit/service_referral.py) 與測試證據 [ux5-service-referral.md](../../../../tests/modules/audit/ux5-service-referral.md)。HTTP、OpenAPI、事件登錄、資料表 migration、`apps/admin` 畫面、M13 `service_cases` 與 `apps/api/src/modules/audit/service.py` 本卡**均未修改**，亦不宣稱 HTTP 或畫面已接通。

> `api/*`、`events/*`、`apps/admin/*` 與共用宿主檔現由 `UX5-OPS` 與 `UX5-RESEARCH` 持有；釋出寫入權後，依本提案逐檔接線。

## 1. 待核定業務政策（全部標 TBD，未寫死任何數值）

| 項目 | 狀態 | 目前執行碼行為 |
| --- | --- | --- |
| 什麼算「重大缺失」（`materiality_criteria`） | **TBD** | 不設嚴重度、金額、案件分類或重開次數門檻；一律由具 `internal_auditor` 角色之人工逐案判定並必填理由 |
| 改善期限政策（`remediation_deadline_policy`） | **TBD** | 不在轉介層預設天數；接受時連到既有 UC-20-C 缺失，由原缺失期限與展延流程管理 |
| 董事會／法遵申報日程（`governance_reporting_schedule`） | **TBD** | 不自動排程或推播申報；沿用 UC-20-C 報告與交付紀錄 |

所有轉介回應與讀取投影固定帶：
```json
{
  "policy_status": "TBD",
  "policy": {
    "policy_status": "TBD",
    "materiality_criteria": "TBD",
    "remediation_deadline_policy": "TBD",
    "governance_reporting_schedule": "TBD"
  }
}
```

## 2. M13 唯讀來源埠欄位盤點、缺口與識別碼切換方案

最小必要欄位共 7 項：`case_id`、`case_version`、`source_event_id`、`action`、`reason_code`、`occurred_at`、`evidence_asset_ids`（外加 `observed_case_version`、`source_event_id_origin` 與受限旗標 `restricted`）。

目前已實作之 `M13ServiceCaseQueryAdapter` **只呼叫** M13 正式公開查詢 `ServiceCaseService.get_service_case(ctx, case_id, correlation_id=...)`，**固定原樣轉送呼叫者真實之 `tenant_id`、`actor_id`、`roles`**，絕不自行補權、替換身分、讀取 M13 `repository`/`StoreState`，亦**絕不**把案件層級之 `handoff_context_asset_id` 套回歷史 `SlaEvent`。逐欄對照如下：

| 最小欄位 | M13 現行 `get_service_case` 回傳 | 狀態／缺口 | 本卡處理方式 |
| --- | --- | --- | --- |
| `case_id` | `data["id"]` | 已有 | 直接讀取並驗證等於查詢之 `case_id` |
| `case_version`（事件發生當下版本） | `SlaEvent` 無此欄位 | **缺少** | 設為 `null`；只有來源明確提供事件級 `case_version` 且 `1 <= case_version <= observed_case_version` 時才填入並納入指紋 |
| `observed_case_version`（查詢當下版本） | `data["version"]` | 已有（輔助欄位） | 保存首次收件觀測到的版本；**不納入** `source_fingerprint`，避免案件後續更新造成重送誤報 `409` |
| `source_event_id` | `SlaEvent.to_api()` **省略 `id`**（`domain.py:548-557`） | **缺少** | 暫以 `uuid5(_M13_EVENT_NAMESPACE, tenant:case:action:occurred_at:actor:queue:ordinal)` 產生確定性識別碼並保存 `source_event_id_origin="derived_query_shim"` |
| `action` | `context.events[].action` | 已有 | 僅篩選 `escalated`、`reopened` |
| `reason_code` | `context.events[].reason_code`（`restricted=True` 時為 `None`） | 已有 | `restricted=True` 時強制遮罩為 `None` |
| `occurred_at` | `context.events[].occurred_at` | 已有 | 正規化為 UTC RFC3339 |
| `evidence_asset_ids` | 1. `SlaEvent.to_api()`（`domain.py:548-557`）省略 `evidence_asset_ids`；2. **`escalate_service_case`（`service.py:1172-1178`）建立 `SlaEvent(...)` 時未寫入 `evidence_asset_ids=[context_asset_id]`**；3. `service.py:1164` 每次轉交會覆寫 `case.escalation_evidence_asset_id`，且 `service.py:595` 僅將它回傳給該案指定專責處理者 | **缺口（雙重）**：單改 `SlaEvent.to_api()` **無法**提供轉交佐證 | 本卡一律讀事件級 `row["evidence_asset_ids"]`（現行回 `[]`），絕不錯配案件層 `handoff_context_asset_id` |
| `restricted` | `context.events[].restricted`（`domain.py:552` 固定輸出之必要布林欄位） | 已有（必要欄位） | M13 原始事件列與 `ServiceReferralSourceEvent` DTO 均須明確提供 `bool`（DTO 預設 `None`，不預設 `False`）；缺漏或非 `bool` 一律視為 `502 AUDIT_SERVICE_SOURCE_INVALID`（查詢回 `pending_verification`／`candidates=null`、收件／重播 `502` 零寫入，不得當成非受限或顯示理由）；為 `true` 時強制中性狀態，來源、決策與歷程均採允許欄位白名單投影 |
| `internal_auditor` 唯讀權限 | `_CASE_READERS = _SERVICE_STAFF \| _SPECIALISTS`（`service.py:83`） | **缺少**：裸 `internal_auditor` 呼叫被拒（`403 forbidden`） | `M13ServiceCaseQueryAdapter` 不補權，忠實回拋 `403 AUDIT_SERVICE_SOURCE_FORBIDDEN`；待 M13 新增限定目的之內稽唯讀埠或 RBAC 核准 |

### 待 M13 負責人後續修改的確切檔案（本卡未改）

| 檔案 | 精確位置與必要變更 |
| --- | --- |
| `apps/api/src/modules/service_cases/domain.py` | `SlaEvent`（`L529-557`）：新增 `case_version: int \| None = None`；`to_api()` 輸出 `id`、`case_version`、`evidence_asset_ids`（`self.restricted` 為真時強制 `[]`） |
| `apps/api/src/modules/service_cases/service.py` | `escalate_service_case`（`L1172-1178`）：建立 `SlaEvent(...)` 時必須寫入 `evidence_asset_ids=[context_asset_id]` 與 `case_version=case.version`（僅改 `to_api()` 不足）；`reopen_service_case`（`L1460-1465`）：補寫 `case_version=case.version`（已寫入 `evidence_asset_ids`）；另評估新增目的限定之 `internal_auditor` 唯讀來源查詢方法（只回最小 7 欄且受限遮罩） |
| `apps/api/src/modules/service_cases/http.py` | 若採 HTTP 跨模組查詢，新增對應內稽唯讀端點；若採程序內組裝，由宿主注入該唯讀埠 |

### `derived_query_shim` 切換正式 `SlaEvent.id` 的防重策略

每筆轉介均永久保存 `source_event_id_origin`（`derived_query_shim` 或 `m13_event_id`）。當 M13 上線公開 `SlaEvent.id` 時，**不得**直接將新 ID 視為全新事件收件，否則既有 `derived_query_shim` 轉介會重複建檔。切換步驟如下：

1. **新增別名對照表** `internal_audit.service_referral_event_alias(tenant_id, alias_source_event_id, alias_origin, referral_id, PRIMARY KEY (tenant_id, alias_source_event_id))`（見 §6 DDL）。
2. **離線回填**：掃描所有 `source_event_id_origin = 'derived_query_shim'` 之既有轉介，依 `(tenant_id, case_id, action, occurred_at, actor_id, target_queue, ordinal)` 對回 M13 正式 `SlaEvent.id`，將正式 ID 寫入 `service_referral_event_alias`（`alias_origin = 'm13_event_id'`），**保留**原 `referral_id`、`source_event_id` 與歷程不改寫。
3. **切換期雙重查詢**：收件時依 `(tenant_id, source_event_id)` 先查 `service_referral.source_event_id`，未命中再查 `service_referral_event_alias.alias_source_event_id`；對新收件直接寫入 `m13_event_id`。
4. **收斂驗收**：確認零新產生之 `derived_query_shim` 且所有既有別名對照完成後，才移除 `derive_m13_event_id` 路徑；別名表永久保留以供重送與稽核追溯。

## 3. 已實作的模組內命令與狀態模型

匯流排命令註冊於 `apps/api/src/modules/audit/service_referral.py`（`aggregate_type: "audit_service_referral"`、`producer: "M14"`、`role: "internal_auditor"`）：

| 命令 | 說明 | 允許狀態轉移 |
| --- | --- | --- |
| `m14.receive_audit_service_referral` | 以權威唯讀來源埠確認事件（涵蓋 wrapper 與直呼 `CommandBus.execute`）並建檔；payload 最小為 `{"case_id", "source_event_id"}`（不含 `observed_case_version`）；防重鍵 `(tenant_id, source_event_id)`。同鍵／新鍵重送一致回原 `v1 pending_triage` 收件結果並綁定新冪等鍵（不得改送其他事件）；不可變內容不同回 `409 AUDIT_REFERRAL_PAYLOAD_CONFLICT` | `(none) → pending_triage` |
| `m14.accept_audit_service_referral` | 人工填寫 `materiality_rationale`，連結同租戶且操作人有權查看的既有 UC-20-C 計畫缺失（未結案）；**wrapper 與直呼 `CommandBus.execute` 之同鍵重播一律重新呼叫 `AuditService.read_plan` 讀回即時缺失狀態** | `pending_triage → linked_finding` |
| `m14.reject_audit_service_referral` | 人工填寫 `rejection_reason`，保留原轉介與歷程；受限事項僅存內部歷程，所有對外投影（含直呼 `CommandBus.execute` 重播）採白名單遮罩 | `pending_triage → rejected` |

- `ServiceReferralService` 於註冊 handler 後在該 `bus` 實例的 `bus.execute` 掛接轉介命令派送攔截（不修改共用 `longhao_platform/bus.py` 或 `longhao_platform/store.py`），確保 `receive_referral`／`accept_referral`／`reject_referral` 與直呼 `bus.execute(...)` 遵守完全相同的去重重播、新冪等鍵綁定、權威來源整批衝突檢查與指紋比對、受限白名單與即時 UC-20-C `AuditService.read_plan` 讀回語意；繞過 `CommandBus` 直接呼叫 `InMemoryAtomicStore.execute` 並非受支援之轉介入口。
- `receive_referral`、直呼 `CommandBus.execute(RECEIVE)`（含首次收件與重播）與 `inspect_case_referrals` 一律透過 `_load_validated_case_events` 呼叫 `list_case_events` 驗證整批來源事件（不依賴先查詢或快取）：同批重複 `source_event_id` 不可變內容衝突拒絕 `502 AUDIT_SERVICE_SOURCE_INVALID` 且零寫入不漏理由，完全相同重複列（含等價 UTC 時間字串與受限中性列）去重保留。非受限事件之 `target_queue` 同步納入同批衝突檢查與跨批 `source_fingerprint`（受限事件一律遮罩為 `None` 不儲存不外洩）；`source_fingerprint` 僅於 `target_queue` 非 `None` 時寫入該鍵，以維持既有 9 欄 claimed `source` 契約在權威 `target_queue=None` 時的相容性，同時讓 `compliance`／`fraud`／`None` 任一變化皆拒收 `409 AUDIT_REFERRAL_PAYLOAD_CONFLICT`。
- 狀態只有三種：`pending_triage`（待判定）、`linked_finding`（已連結缺失）、`rejected`（不接受）。
- **不建立第二套**改善、展延、獨立複查或結案命令；`linked_finding` 一律透過 `AuditService.read_plan` 即時讀回原 UC-20-C 缺失狀態。
- 未獲指派查看該計畫的同租戶 `internal_auditor` 只看到 `finding_status: {"visibility": "not_assigned_to_plan", "finding_state": None, "policy_status": "TBD"}`，隱藏 `linked_plan_id`、`linked_finding_id` 與 `materiality_rationale`。
- `source.restricted == true` 時，所有回應、`read_referral`、`list_referrals`、`list_referrals_for_finding`、`inspect_case_referrals` 與重播均採白名單投影：`decision` 僅含 `outcome`/`decided_by`/`decided_at`/`policy_status`（有計畫權限者另含 `plan_id`/`finding_id`），`history` 僅含 `event`/`at`/`actor_id`/`state`/`policy_status`（有計畫權限者另含 `plan_id`/`finding_id`），絕不輸出 `rejection_reason`、`materiality_rationale` 或調查內容。
- 來源故障（`TimeoutError`、`OSError`、`DependencyUnavailableError`、`500`/`502`/`503`/`504`、retryable `429`）以及來源無效資料與投影階段之 `502 AUDIT_SERVICE_SOURCE_INVALID`（涵蓋 `list_case_events` 驗證、同批重複 `source_event_id` 不可變內容衝突拒絕與完全相同去重、必要 `restricted` 旗標缺漏或非 `bool`、非字串／無效之 `action`／`source_event_id_origin`／`actor_id`／`target_queue`／`tenant_id` 型別、`occurred_at` 轉換 UTC 越界，以及 `_sanitize_candidate` 與 `_dedup_candidates` 投影；合法非目標動作如 `started`／`met`／`breached` 仍略過，但顯式 ID 若與目標事件碰撞則拒絕）在 `inspect_case_referrals` 一律回 `source_status="pending_verification"`、`candidates=null`、`no_finding_confirmed=false`、`error_code="AUDIT_SERVICE_SOURCE_INVALID"`（來源資料無效時 `retryable=false`）並保留既有轉介、零寫入；`receive_referral` 回 `502` 且零寫入；`403`/`404` 權限與不存在錯誤**絕不吞掉**。

## 4. 待接線的 HTTP、OpenAPI 與 RBAC 檔案

### 確切檔案清單

- `api/openapi.yaml`
- `api/build_contracts.py`（依 `docs/18-decision-register.md` ENG-CONTRACT-01 收斂 generator）
- `api/operation-catalog.json`
- `api/schema-index.json`
- `mocks/fixtures.json`
- `config/rbac-matrix.csv`
- `apps/api/src/modules/audit/http.py`
- `apps/api/src/modules/audit/service.py`（若需掛載 `ServiceReferralService` 屬性或由 `http.py` 直接組裝）

### 4.1 內稽專用端點（7 項，全限 `internal_auditor` human）

| Method | Path | `operationId` | 標頭 | 成功碼 | 允許角色 |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/audit/service-cases/{case_id}/referrals` | `inspect_audit_service_case_referrals` | — | `200` | `internal_auditor`（human） |
| `POST` | `/audit/service-referrals` | `receive_audit_service_referral` | `Idempotency-Key` | `201`（重送 `200` + `Idempotency-Replayed: true`） | `internal_auditor`（human） |
| `GET` | `/audit/service-referrals` | `list_audit_service_referrals` | query: `state`, `case_id` | `200` | `internal_auditor`（human） |
| `GET` | `/audit/service-referrals/{referral_id}` | `get_audit_service_referral` | ETag 回傳 | `200` | `internal_auditor`（human） |
| `POST` | `/audit/service-referrals/{referral_id}/accept` | `accept_audit_service_referral` | `Idempotency-Key`, `If-Match` | `200` | `internal_auditor`（human，且須有權讀目標計畫） |
| `POST` | `/audit/service-referrals/{referral_id}/reject` | `reject_audit_service_referral` | `Idempotency-Key`, `If-Match` | `200` | `internal_auditor`（human） |
| `GET` | `/audit/plans/{plan_id}/findings/{finding_id}/service-referrals` | `list_audit_finding_service_referrals` | — | `200` | `internal_auditor`（human，且須有權讀該計畫） |

### 4.2 S14 服務人員唯讀回讀接點與具體待決缺口

上述 7 個端點**全限 `internal_auditor`**，`service_agent` 與 `service_supervisor` **不能**直接呼叫。S14 畫面若要回讀轉介狀態，須由 `UX5-SERVICE`、`UX5-AUDIT` 與 RBAC steward 從下列兩案擇一核定後再實作：

| 方案 | 路徑與責任檔案 | 授權方式 |
| --- | --- | --- |
| **方案 A（建議）**：M13 BFF 中性摘要端點 | `GET /service-cases/{case_id}/audit-referral-status`（`apps/api/src/modules/service_cases/http.py`、`apps/api/src/modules/service_cases/service.py`） | 由 M13 既有 `_CASE_READERS` 驗證該人員有權查看 `case_id` 後，呼叫 M14 內部唯讀中性投影埠 |
| **方案 B**：M14 專用服務摘要端點 | `GET /audit/service-cases/{case_id}/referral-summary`（`apps/api/src/modules/audit/http.py`、`config/rbac-matrix.csv`） | `config/rbac-matrix.csv` 新增 `service_agent`／`service_supervisor` 唯讀權限，且 handler 須先經 M13 確認該人員有權查看 `case_id` |

允許回傳給服務人員之中性白名單欄位（**禁止**含 `plan_id`、`finding_id`、`materiality_rationale`、`rejection_reason`、`auditor_id`、`reason_code`（受限時）或任何調查內容）：
```json
{
  "case_id": "<uuid>",
  "source_status": "available | pending_verification",
  "no_finding_confirmed": false,
  "items": [
    {
      "referral_id": "<uuid>",
      "source_event_id": "<uuid>",
      "action": "escalated | reopened",
      "state": "pending_triage | linked_finding | rejected",
      "visibility": "standard | restricted_neutral",
      "neutral_status": "restricted_pending_triage | restricted_linked_finding | restricted_rejected | null",
      "finding_state_summary": "open | submitted | returned | closed | null",
      "updated_at": "<rfc3339-utc>",
      "policy_status": "TBD"
    }
  ]
}
```
> 待決項目：(1) 採方案 A 或方案 B；(2) `config/rbac-matrix.csv` 核准角色清單；(3) 服務人員於非受限案件是否可見 `finding_state_summary`（細至 `open`/`submitted`/`returned`/`closed`）或僅粗粒度 `in_audit_follow_up`；受限案件 `finding_state_summary` 建議固定為 `null`（僅回 `neutral_status`）。

### 4.3 建議 Schema 欄位與錯誤碼

- `AuditServiceReferralSource`：`case_id` (uuid), `case_version` (int>=1|null), `observed_case_version` (int>=1), `source_event_id` (uuid), `source_event_id_origin` (`m13_event_id`|`derived_query_shim`), `action` (`escalated`|`reopened`), `reason_code` (string|null), `occurred_at` (date-time UTC), `evidence_asset_ids` (uuid[]), `restricted` (bool)。
- `AuditServiceReferralReceiveRequest`：`case_id` (uuid), `source_event_id` (uuid)。
- `AuditServiceReferralAcceptRequest`：`plan_id` (uuid), `finding_id` (uuid), `materiality_rationale` (1..2000 非空白字串)。
- `AuditServiceReferralRejectRequest`：`rejection_reason` (1..2000 非空白字串)。
- `AuditServiceReferral`：`id`, `tenant_id`, `version`, `state` (`pending_triage`|`linked_finding`|`rejected`), `visibility` (`standard`|`restricted_neutral`), `neutral_status`, `source`, `linked_plan_id`, `linked_finding_id`, `decision`, `finding_status`（即時讀自 UC-20-C）, `history`, `created_at`, `created_by`, `updated_at`, `policy_status` (`"TBD"`), `policy`。
- `AuditServiceCaseInspection`：`case_id`, `source_status` (`available`|`pending_verification`), `no_finding_confirmed` (bool，來源失敗時必為 `false`), `candidates` (array|null，來源失敗時必為 `null`), `error_code`, `retryable`, `referrals`, `policy_status`, `policy`。
- 錯誤碼：`403 ACTOR_DISABLED`、`403 AUDIT_STAFF_REQUIRED`、`403 AUTHORIZATION_DENIED`、`403 AUDIT_SERVICE_SOURCE_FORBIDDEN`、`403 AUDIT_TENANT_MISMATCH`、`404 AUDIT_SERVICE_REFERRAL_NOT_FOUND`、`404 AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND`、`404 AUDIT_PLAN_NOT_FOUND`、`404 AUDIT_FINDING_NOT_FOUND`、`409 AUDIT_REFERRAL_PAYLOAD_CONFLICT`、`409 AUDIT_REFERRAL_STATE_CONFLICT`、`409 AUDIT_FINDING_STATE_CONFLICT`、`409 IDEMPOTENCY_PAYLOAD_CONFLICT`、`412 STALE_AGGREGATE_VERSION`、`422 AUDIT_INVALID_REQUEST`、`422 INVALID_EXPECTED_VERSION`、`428 IDEMPOTENCY_KEY_REQUIRED`、`500/502/503/504 AUDIT_SERVICE_SOURCE_UNAVAILABLE`、`502 AUDIT_SERVICE_SOURCE_INVALID`。

## 5. 待登錄的事件契約與 `SlaEvent.id` 對應（執行碼目前**不送出**未登錄事件）

### 缺口說明

1. `events/schemas/support.case_escalated.v1.schema.json` 的 `payload` 設為 `additionalProperties: false`，目前**僅含** `case_id`、`target_queue`、`due_at` 三欄；信封層之 `event_id` 為 outbox 事件 UUID，與 M13 `escalate_service_case`（`service.py:1171`）建立之 `sla_event_id = new_id()` **不同**，因此消費端無法由現行事件對應到 `SlaEvent.id`。
2. `events/registry.json` 中 `support.case_escalated.consumers` 只有 `["M13"]`（無 `M14`）。
3. **沒有** `support.case_reopened` 事件（`reopen_service_case` `service.py:1459-1467` 目前不送 outbox 事件）。
4. **沒有** `audit.service_referral_changed` 事件。

> M14 防重鍵 `(tenant_id, source_event_id)` **必須**綁定權威 `SlaEvent.id`（即事件 payload 新增之 `sla_event_id`），**不可**綁定 outbox `event_id`，否則事件驅動與查詢驅動收件會產生重複轉介。

### 待事件 steward 與 M13 負責人修改／新增的確切檔案與欄位

| 檔案 | 變更內容 |
| --- | --- |
| `apps/api/src/modules/service_cases/service.py` | 1. `escalate_service_case`（`L1171-1190`）：送出事件 payload 帶 `sla_event_id`（等於剛建立之 `SlaEvent.id`）、`case_version`（`case.version`）與 `restricted`（bool）；2. `reopen_service_case`（`L1459-1467`）：發送 `support.case_reopened` 事件，帶 `case_id`、`sla_event_id`、`case_version`、`occurred_at`、`restricted` |
| `events/schemas/support.case_escalated.v1.schema.json`（或新增 `v2` 因現行 `additionalProperties: false`）與 `events/examples/support.case_escalated.v1.json` | Payload 新增 `sla_event_id` (`uuid`)、`case_version` (`integer >= 1`)、`restricted` (`boolean`)；**禁止**在受限事件放入 `reason_code`、`evidence_asset_ids` 或調查內容 |
| `events/schemas/support.case_reopened.v1.schema.json`（新增）與 `events/examples/support.case_reopened.v1.json` | Payload：`case_id` (`uuid`)、`sla_event_id` (`uuid`)、`case_version` (`integer >= 1`)、`occurred_at` (UTC RFC3339)、`restricted` (`boolean`) |
| `events/schemas/audit.service_referral_changed.v1.schema.json`（新增）與 `events/examples/audit.service_referral_changed.v1.json` | Payload 僅含 `referral_id`、`case_id`、`source_event_id`、`source_event_id_origin`、`action`（`receive`\|`accept`\|`reject`）、`state`、`linked_plan_id`（可 null）、`linked_finding_id`（可 null）；**禁止**含 `reason_code`、`rejection_reason`、`materiality_rationale` 或調查內容 |
| `events/registry.json` | 1. 新增 `audit.service_referral_changed`（`producer: "M14"`、`aggregate_type: "audit_service_referral"`、`classification: "internal"`、`consumers: []`）；2. 將 `M14` 加入 `support.case_escalated.consumers`（評估同步升級 schema 版本）；3. 新增 `support.case_reopened`（`producer: "M13"`、`aggregate_type: "service_case"`、`consumers: ["M14"]`） |

`service_referral.py` 三個 handler 目前固定回傳 `events=()`，僅於同交易寫入 `core.audit_event`（`changed_fields` 只用固定符號 `service_referral_received`、`service_referral_linked`、`service_referral_rejected`）。待事件登錄後再加入 `PendingEvent("audit.service_referral_changed", ...)`。

## 6. 待新增的資料庫 Migration 提案

### 確切檔案

- `database/migrations/0011_audit_service_referral.sql`（編號以合併時最新 migration 為準；現行最新為 `0010_recovery_governance.sql`）
- `apps/api/src/modules/audit/postgres_repository.py`（實作 `audit_service_referral`、`service_referral_history`、`service_referral_event_alias` 交易持久化，並於 `transaction()` 的 RLS 檢查清單納入新表；去重重播鍵須同步寫入 `core.idempotency_receipt` 以跨程序保留 `K2 -> A` 綁定）

### 建議 DDL 草案

```sql
CREATE TABLE internal_audit.service_referral (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  state text NOT NULL CHECK (state IN ('pending_triage', 'linked_finding', 'rejected')),
  case_id uuid NOT NULL,
  case_version integer CHECK (case_version IS NULL OR case_version >= 1),
  observed_case_version integer NOT NULL CHECK (observed_case_version >= 1),
  CHECK (case_version IS NULL OR observed_case_version >= case_version),
  source_event_id uuid NOT NULL,
  source_event_id_origin text NOT NULL CHECK (source_event_id_origin IN ('m13_event_id', 'derived_query_shim')),
  source_action text NOT NULL CHECK (source_action IN ('escalated', 'reopened')),
  source_occurred_at timestamptz NOT NULL CHECK (isfinite(source_occurred_at)),
  restricted boolean NOT NULL DEFAULT false,
  reason_code text,
  evidence_asset_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  source_fingerprint char(64) NOT NULL CHECK (source_fingerprint ~ '^[a-f0-9]{64}$'),
  linked_plan_id uuid,
  linked_finding_id uuid,
  decision_json jsonb,
  initial_snapshot_json jsonb NOT NULL,
  policy_status text NOT NULL DEFAULT 'TBD',
  created_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, source_event_id),
  CHECK (NOT restricted OR (reason_code IS NULL AND evidence_asset_ids = '[]'::jsonb)),
  CHECK ((state = 'linked_finding') = (linked_plan_id IS NOT NULL AND linked_finding_id IS NOT NULL)),
  FOREIGN KEY (tenant_id, created_by) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, linked_plan_id) REFERENCES internal_audit.plan(tenant_id, id)
);

CREATE TABLE internal_audit.service_referral_event_alias (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  alias_source_event_id uuid NOT NULL,
  alias_origin text NOT NULL CHECK (alias_origin IN ('m13_event_id', 'derived_query_shim')),
  referral_id uuid NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, alias_source_event_id),
  FOREIGN KEY (tenant_id, referral_id) REFERENCES internal_audit.service_referral(tenant_id, id)
);

CREATE TABLE internal_audit.service_referral_history (
  tenant_id uuid NOT NULL,
  referral_id uuid NOT NULL,
  seq integer NOT NULL CHECK (seq >= 1),
  event_kind text NOT NULL CHECK (event_kind IN ('received', 'linked_finding', 'rejected')),
  actor_id uuid NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  detail_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  PRIMARY KEY (tenant_id, referral_id, seq),
  FOREIGN KEY (tenant_id, referral_id) REFERENCES internal_audit.service_referral(tenant_id, id),
  FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor(tenant_id, id)
);

CREATE TRIGGER audit_service_referral_version
  BEFORE UPDATE ON internal_audit.service_referral
  FOR EACH ROW EXECUTE FUNCTION core.touch_version();

CREATE TRIGGER immutable_service_referral_history
  BEFORE UPDATE OR DELETE ON internal_audit.service_referral_history
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

ALTER TABLE internal_audit.service_referral ENABLE ROW LEVEL SECURITY;
ALTER TABLE internal_audit.service_referral FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON internal_audit.service_referral
  USING (tenant_id = core.current_tenant_id())
  WITH CHECK (tenant_id = core.current_tenant_id());

ALTER TABLE internal_audit.service_referral_event_alias ENABLE ROW LEVEL SECURITY;
ALTER TABLE internal_audit.service_referral_event_alias FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON internal_audit.service_referral_event_alias
  USING (tenant_id = core.current_tenant_id())
  WITH CHECK (tenant_id = core.current_tenant_id());

ALTER TABLE internal_audit.service_referral_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE internal_audit.service_referral_history FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON internal_audit.service_referral_history
  USING (tenant_id = core.current_tenant_id())
  WITH CHECK (tenant_id = core.current_tenant_id());
```

## 7. 待接線的 Admin UI 檔案與畫面狀態

| 檔案 | 變更內容 |
| --- | --- |
| `apps/admin/src/features/audit/api.ts` | 新增 §4.1 之 7 個內稽端點型別、請求函式與錯誤碼提示（沿用 `CommandAttempts` 處理結果不明重試） |
| `apps/admin/src/features/audit/ServiceReferralPanel.tsx`（新增） | 待判定／已連結缺失／不接受清單；人工填寫重大性判定理由連結既有缺失（選單僅列有權查看之計畫與未結案缺失）或填理由不接受；顯示政策 TBD 與 `source_event_id_origin` 標示；**不提供第二組改善或結案按鈕** |
| `apps/admin/src/features/audit/Workbench.tsx` | 掛載轉介待判定入口（僅對 `internal_auditor` 顯示） |
| `apps/admin/src/features/audit/Plan.tsx` | 於缺失詳情區（S20.3）唯讀顯示已連結的來源服務案轉介清單與歷程（受限事項僅中性狀態） |
| `apps/admin/src/features/service/api.ts` | 待 §4.2 方案 A／B 核定後，新增服務人員唯讀中性摘要端點型別（**不得**呼叫 §4.1 內稽端點） |
| `apps/admin/src/features/service/CaseContext.tsx` | 於 S14.2／S14.3 依 §4.2 中性投影顯示該案轉介狀態；受限事項只顯示中性狀態，不含理由或調查內容 |
| `apps/admin/src/features/service/ServiceFulfillmentWorkbench.tsx` | 在申訴／重開脈絡旁顯示轉介讀回，**不可**把 `pending_verification` 顯示為「沒有缺失」 |

必須驗證的畫面狀態：
1. 正常待判定（顯示來源案件、動作、理由代碼、發生時間、政策 TBD）。
2. 來源查詢逾時／失敗（`pending_verification`，明示待查、不可顯示「沒有缺失」）。
3. 已連結缺失（顯示原 UC-20-C 缺失狀態與連結，隨退回／展延／結案即時更新）。
4. 不接受（顯示理由與保留原轉介歷程；受限事項不顯理由）。
5. 受限事項（中性狀態，無理由、佐證資產 ID 或判定自由文字）。
6. 多個來源案件連到同一缺失（S20.3 缺失端全部列出）。
7. 版本競爭（412）與同鍵衝突（409）保留可參考草稿與錯誤提示。

## 8. 宿主與回退注意事項

- 需於正式宿主裝配時提供通過供應商契約測試的 M13 唯讀來源 adapter（及 `internal_auditor` 授權範圍）；目前 `M13ServiceCaseQueryAdapter` 一律轉送真實角色，無權限時會忠實拒絕 `403`。
- 若需回退，停用上述命令與路由即可；已提交之 `service_referral`、`service_referral_event_alias` 與 `service_referral_history` 列須保留供稽核追溯，不得刪除。
