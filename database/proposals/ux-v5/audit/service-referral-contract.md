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

## 2. M13 唯讀來源埠欄位盤點與缺口

最小必要欄位共 7 項：`case_id`、`case_version`、`source_event_id`、`action`、`reason_code`、`occurred_at`、`evidence_asset_ids`（外加受限旗標 `restricted`）。

目前已實作之 `M13ServiceCaseQueryAdapter` **只呼叫** M13 正式公開查詢 `ServiceCaseService.get_service_case(ctx, case_id, correlation_id=...)`，絕不直接讀取 M13 `repository` 或 `StoreState`。逐欄對照如下：

| 最小欄位 | M13 現行 `get_service_case` 回傳 | 狀態／缺口 | 本卡處理方式 |
| --- | --- | --- | --- |
| `case_id` | `data["id"]` | 已有 | 直接讀取並驗證等於查詢之 `case_id` |
| `case_version` | `data["version"]`（案件目前版本） | **部分缺少**：無「事件發生當下之歷史案件版本」 | 暫取目前 `data["version"]`；建議 M13 事件與查詢補 `case_version` 快照 |
| `source_event_id` | `SlaEvent.to_api()` **省略 `id`** | **缺少** | 暫以 `uuid5(_M13_EVENT_NAMESPACE, tenant:case:action:occurred_at:actor:queue:ordinal)` 產生確定性識別碼並標 `source_event_id_origin="derived_query_shim"`；待 M13 公開 `SlaEvent.id` 後改採 `m13_event_id` |
| `action` | `context.events[].action` | 已有 | 僅篩選 `escalated`、`reopened` |
| `reason_code` | `context.events[].reason_code`（`restricted=True` 時為 `None`） | 已有 | `restricted=True` 時強制遮罩為 `None` |
| `occurred_at` | `context.events[].occurred_at` | 已有 | 正規化為 UTC RFC3339 |
| `evidence_asset_ids` | `SlaEvent.to_api()` **省略 `evidence_asset_ids`**；`escalated` 轉交資產僅以 `handoff_context_asset_id` 回傳給該案指定專責處理者（`service.py:595`） | **缺少** | 非指定處理者與重開事件目前讀到 `[]`；待 M13 補齊事件級 `evidence_asset_ids`（受限時須回 `[]`） |
| `restricted` | `context.events[].restricted` | 已有 | 為 `true` 時強制中性狀態，不帶 `reason_code`、`evidence_asset_ids`、`target_queue` |
| `internal_auditor` 唯讀權限 | `_CASE_READERS = {"service_agent", "service_supervisor", "analyst", "compliance_reviewer"}` | **缺少**：裸 `internal_auditor` 呼叫被拒（`403 forbidden`） | 預設 adapter 忠實回拋 `403 AUDIT_SERVICE_SOURCE_FORBIDDEN`；待 M13 新增受稽核範圍限制之唯讀埠或授權查詢 |

### 待 M13 负责人後續修改的確切檔案（本卡未改）

| 檔案 | 建議變更 |
| --- | --- |
| `apps/api/src/modules/service_cases/domain.py` | `SlaEvent.to_api()` 新增 `id` 與 `evidence_asset_ids`（`self.restricted` 為真時強制 `[]`） |
| `apps/api/src/modules/service_cases/service.py` | 新增唯讀內稽來源查詢（或於 `_CASE_READERS` 評估目的限定之 `internal_auditor` 投影，只回最小 7 欄且受限遮罩）；`escalate_service_case` / `reopen_service_case` 評估寫入歷史 `case_version` 與 `reopened` 事件 |
| `apps/api/src/modules/service_cases/http.py` | 對應新唯讀查詢端點（若採 HTTP 跨模組呼叫）或供宿主組裝之內部 adapter |

## 3. 已實作的模組內命令與狀態模型

匯流排命令註冊於 `apps/api/src/modules/audit/service_referral.py`（aggregate_type: `audit_service_referral`，producer: `M14`，role: `internal_auditor`）：

| 命令 | 說明 | 允許狀態轉移 |
| --- | --- | --- |
| `m14.receive_audit_service_referral` | 以唯讀來源埠讀取事件並建檔，防重鍵 `(tenant_id, source_event_id)`；同鍵同內容重送回原結果，同鍵異內容回 `409 AUDIT_REFERRAL_PAYLOAD_CONFLICT` | `(none) → pending_triage` |
| `m14.accept_audit_service_referral` | 人工填寫重大性判定理由（`materiality_rationale`），連結到同租戶且操作人有權查看的既有 UC-20-C 計畫缺失（未結案） | `pending_triage → linked_finding` |
| `m14.reject_audit_service_referral` | 人工填寫不接受理由（`rejection_reason`），保留原轉介與歷程 | `pending_triage → rejected` |

- 狀態只有三種：`pending_triage`（待判定）、`linked_finding`（已連結缺失）、`rejected`（不接受）。
- **不建立第二套**改善、展延、獨立複查或結案命令；`linked_finding` 一律透過 `AuditService.read_plan` 即時讀回原 UC-20-C 缺失的 `finding_state`、`due_on`、`effective_due_on`、`original_overdue`、`effective_overdue`、`submission_count`、`review_count`、`latest_review_decision`、`extension_count`、`closed_at`。
- 未獲指派查看該計畫的同租戶 `internal_auditor` 只看到 `finding_status: {"visibility": "not_assigned_to_plan", "finding_state": None, "policy_status": "TBD"}`，不外洩缺失內容。

## 4. 待接線的 HTTP、OpenAPI 與 RBAC 檔案

### 確切檔案清單

- `api/openapi.yaml`
- `api/build_contracts.py`（依 `docs/18-decision-register.md` ENG-CONTRACT-01 收斂 generator）
- `api/operation-catalog.json`
- `api/schema-index.json`
- `mocks/fixtures.json`
- `config/rbac-matrix.csv`
- `apps/api/src/modules/audit/http.py`
- `apps/api/src/modules/audit/service.py`（若需將 `ServiceReferralService` 掛載為 `AuditService` 屬性或由 `http.py` 直接組裝）

### 建議端點與契約

| Method | Path | `operationId` | 標頭 | 成功碼 | 允許角色 |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/audit/service-cases/{case_id}/referrals` | `inspect_audit_service_case_referrals` | — | `200` | `internal_auditor`（human） |
| `POST` | `/audit/service-referrals` | `receive_audit_service_referral` | `Idempotency-Key` | `201`（重送 `200` + `Idempotency-Replayed: true`） | `internal_auditor`（human） |
| `GET` | `/audit/service-referrals` | `list_audit_service_referrals` | query: `state`, `case_id` | `200` | `internal_auditor`（human） |
| `GET` | `/audit/service-referrals/{referral_id}` | `get_audit_service_referral` | ETag 回傳 | `200` | `internal_auditor`（human） |
| `POST` | `/audit/service-referrals/{referral_id}/accept` | `accept_audit_service_referral` | `Idempotency-Key`, `If-Match` | `200` | `internal_auditor`（human，且須有權讀目標計畫） |
| `POST` | `/audit/service-referrals/{referral_id}/reject` | `reject_audit_service_referral` | `Idempotency-Key`, `If-Match` | `200` | `internal_auditor`（human） |
| `GET` | `/audit/plans/{plan_id}/findings/{finding_id}/service-referrals` | `list_audit_finding_service_referrals` | — | `200` | `internal_auditor`（human，且須有權讀該計畫） |

### 建議 Schema 欄位與錯誤碼

- `AuditServiceReferralSource`：`case_id` (uuid), `case_version` (int>=1), `source_event_id` (uuid), `action` (`escalated`|`reopened`), `reason_code` (string|null), `occurred_at` (date-time UTC), `evidence_asset_ids` (uuid[]), `restricted` (bool)。
- `AuditServiceReferralReceiveRequest`：`case_id` (uuid), `source_event_id` (uuid)。
- `AuditServiceReferralAcceptRequest`：`plan_id` (uuid), `finding_id` (uuid), `materiality_rationale` (1..2000 非空白字串)。
- `AuditServiceReferralRejectRequest`：`rejection_reason` (1..2000 非空白字串)。
- `AuditServiceReferral`：`id`, `tenant_id`, `version`, `state` (`pending_triage`|`linked_finding`|`rejected`), `visibility` (`standard`|`restricted_neutral`), `neutral_status`, `source`, `linked_plan_id`, `linked_finding_id`, `decision`, `finding_status`（即時讀自 UC-20-C）, `history`, `created_at`, `created_by`, `updated_at`, `policy_status` (`"TBD"`), `policy`。
- `AuditServiceCaseInspection`：`case_id`, `source_status` (`available`|`pending_verification`), `no_finding_confirmed` (bool，來源失敗時必為 `false`), `candidates` (array|null，來源失敗時必為 `null`), `error_code`, `retryable`, `referrals`, `policy_status`, `policy`。
- 錯誤碼：`403 ACTOR_DISABLED`、`403 AUDIT_STAFF_REQUIRED`、`403 AUTHORIZATION_DENIED`、`403 AUDIT_SERVICE_SOURCE_FORBIDDEN`、`403 AUDIT_TENANT_MISMATCH`、`404 AUDIT_SERVICE_REFERRAL_NOT_FOUND`、`404 AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND`、`404 AUDIT_PLAN_NOT_FOUND`、`404 AUDIT_FINDING_NOT_FOUND`、`409 AUDIT_REFERRAL_PAYLOAD_CONFLICT`、`409 AUDIT_REFERRAL_STATE_CONFLICT`、`409 AUDIT_FINDING_STATE_CONFLICT`、`409 IDEMPOTENCY_PAYLOAD_CONFLICT`、`412 STALE_AGGREGATE_VERSION`、`422 AUDIT_INVALID_REQUEST`、`422 INVALID_EXPECTED_VERSION`、`428 IDEMPOTENCY_KEY_REQUIRED`、`503/504 AUDIT_SERVICE_SOURCE_UNAVAILABLE`（`retryable: true`）。

## 5. 待登錄的事件契約（執行碼目前**不送出**未登錄事件）

### 缺口說明

目前 `events/registry.json` 中：
- `support.case_escalated` 的 `consumers` 只有 `["M13"]`，**沒有 `M14`**。
- **沒有** `support.case_reopened` 事件（`reopen_service_case` 目前不送 outbox 事件）。
- **沒有** `audit.service_referral_changed` 事件。

因此 `service_referral.py` 三個 handler 目前固定回傳 `events=()`，僅於同交易寫入 `core.audit_event`（`changed_fields` 只用固定符號 `service_referral_received`、`service_referral_linked`、`service_referral_rejected`，不含任何自由文字或受限原因）。

### 待事件 steward 修改／新增的檔案

| 檔案 | 變更內容 |
| --- | --- |
| `events/registry.json` | 1. 新增 `audit.service_referral_changed`（`producer: "M14"`, `aggregate_type: "audit_service_referral"`, `classification: "internal"`, `consumers: []`）；2. 評估將 `M14` 加入 `support.case_escalated.consumers`；3. 新增 `support.case_reopened`（`producer: "M13"`, `aggregate_type: "service_case"`, `consumers: ["M14"]`） |
| `events/schemas/audit.service_referral_changed.v1.schema.json` | Payload 僅含 `referral_id`、`case_id`、`source_event_id`、`action`（`receive`\|`accept`\|`reject`）、`state`、`linked_plan_id`（可 null）、`linked_finding_id`（可 null）；**禁止**含 `reason_code`、`rejection_reason`、`materiality_rationale` 或調查內容 |
| `events/examples/audit.service_referral_changed.v1.json` | 合成去識別範例 |
| `events/schemas/support.case_reopened.v1.schema.json`（選擇性） | 若採事件驅動自動收件，提供 `case_id`、`case_version`、`source_event_id`、`occurred_at`（受限時不含原因） |

事件登錄後，再於 `_handle_receive`、`_handle_accept`、`_handle_reject` 加入 `PendingEvent("audit.service_referral_changed", ...)`。

## 6. 待新增的資料庫 Migration 提案

### 確切檔案

- `database/migrations/0011_audit_service_referral.sql`（編號以合併時最新 migration 為準；現行最新為 `0010_recovery_governance.sql`）
- `apps/api/src/modules/audit/postgres_repository.py`（實作 `audit_service_referral` 交易持久化，並於 `transaction()` 的 RLS 檢查清單納入新表）

### 建議 DDL 草案

```sql
CREATE TABLE internal_audit.service_referral (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  state text NOT NULL CHECK (state IN ('pending_triage', 'linked_finding', 'rejected')),
  case_id uuid NOT NULL,
  case_version integer NOT NULL CHECK (case_version >= 1),
  source_event_id uuid NOT NULL,
  source_action text NOT NULL CHECK (source_action IN ('escalated', 'reopened')),
  source_occurred_at timestamptz NOT NULL CHECK (isfinite(source_occurred_at)),
  restricted boolean NOT NULL DEFAULT false,
  reason_code text,
  evidence_asset_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  source_fingerprint char(64) NOT NULL CHECK (source_fingerprint ~ '^[a-f0-9]{64}$'),
  linked_plan_id uuid,
  linked_finding_id uuid,
  decision_json jsonb,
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

ALTER TABLE internal_audit.service_referral_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE internal_audit.service_referral_history FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON internal_audit.service_referral_history
  USING (tenant_id = core.current_tenant_id())
  WITH CHECK (tenant_id = core.current_tenant_id());
```

## 7. 待接線的 Admin UI 檔案與畫面狀態

| 檔案 | 變更內容 |
| --- | --- |
| `apps/admin/src/features/audit/api.ts` | 新增上述 7 個端點的型別、請求函式與錯誤碼提示（沿用 `CommandAttempts` 處理結果不明重試） |
| `apps/admin/src/features/audit/ServiceReferralPanel.tsx`（新增） | 待判定／已連結缺失／不接受清單；人工填寫重大性判定理由連結既有缺失（選單僅列有權查看之計畫與未結案缺失）或填理由不接受；顯示政策 TBD 標示；**不提供第二組改善或結案按鈕** |
| `apps/admin/src/features/audit/Workbench.tsx` | 掛載轉介待判定入口（僅對 `internal_auditor` 顯示） |
| `apps/admin/src/features/audit/Plan.tsx` | 於缺失詳情區（S20.3）唯讀顯示已連結的來源服務案轉介清單與歷程 |
| `apps/admin/src/features/service/api.ts` | 新增唯讀轉介狀態查詢型別（若有接線） |
| `apps/admin/src/features/service/CaseContext.tsx` | 於 S14.2／S14.3 顯示該案轉介狀態（`pending_triage` / `linked_finding` / `rejected` / `pending_verification`）；受限事項只顯示中性狀態，不含理由或調查內容 |
| `apps/admin/src/features/service/ServiceFulfillmentWorkbench.tsx` | 在申訴／重開脈絡旁顯示轉介讀回，**不可**把 `pending_verification` 顯示為「沒有缺失」 |

必須驗證的畫面狀態：
1. 正常待判定（顯示來源案件、動作、理由代碼、發生時間、政策 TBD）。
2. 來源查詢逾時／失敗（`pending_verification`，明示待查、不可顯示「沒有缺失」）。
3. 已連結缺失（顯示原 UC-20-C 缺失狀態與連結，隨退回／展延／結案即時更新）。
4. 不接受（顯示理由與保留原轉介歷程）。
5. 受限事項（中性狀態，無理由與佐證資產 ID）。
6. 多個來源案件連到同一缺失（S20.3 缺失端全部列出）。
7. 版本競爭（412）與同鍵衝突（409）保留可參考草稿與錯誤提示。

## 8. 宿主與回退注意事項

- 需於正式宿主裝配時提供通過供應商契約測試的 M13 唯讀來源 adapter（及 `internal_auditor` 授權範圍）；目前 `M13ServiceCaseQueryAdapter` 在無權限時會忠實拒絕 `403`。
- 若需回退，停用上述命令與路由即可；已提交之 `service_referral` 與 `service_referral_history` 列須保留供稽核追溯，不得刪除。
