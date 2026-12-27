# M11 公司名單評估／模擬候選與原因契約提案

UX5-ATTRIBUTION-DEV-15 接回 [UX5-ATTRIBUTION](../../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) W04、UC-12-F 步驟 2–3（E02）、S12.4，處理 **G23（模擬不列候選與原因）**。

> **契約狀態：提案（未整合至正式 OpenAPI）**
> 本任務不得修改現役作者持有的共用契約產生器 `api/build_contracts.py`、`api/openapi.yaml`、`api/operation-catalog.json`、`api/schema-index.json`、`config/rbac-matrix.csv` 或 `apps/api/src/longhao_platform/app.py`。
> 因此：
> - 既有 `POST /api/v1/ownership/pool-evaluations`（`evaluate_company_pool`）**仍嚴格遵守現行 `PoolEvaluationResult`（`additionalProperties: false`）的 8 個欄位**，不新增未發布欄位。
> - 領域服務 `OwnershipPoolService.get_pool_evaluation()` 與 `PoolEvaluation.to_api(include_candidates=True)` 先以本地契約替身提供候選明細，供 S12.4 元件測試與後續契約審查。
> - **替身測試不記為跨模組正式契約整合通過。**

## 1. 現行已發布契約

`api/build_contracts.py` 與 `api/openapi.yaml` 目前的 `PoolEvaluationResult` 僅回傳摘要計數，`additionalProperties: false`：

```yaml
PoolEvaluationResult:
  type: object
  additionalProperties: false
  required:
    - evaluation_id
    - policy_version
    - dry_run
    - rule_status
    - evaluated_count
    - eligible_count
    - blocked_count
    - evidence_export_asset_id
  properties:
    evaluation_id: { type: string, format: uuid }
    policy_version: { type: string, maxLength: 80 }
    dry_run: { type: boolean }
    rule_status: { type: string, enum: [proposed, approved] }
    evaluated_count: { type: integer, minimum: 0 }
    eligible_count: { type: integer, minimum: 0 }
    blocked_count: { type: integer, minimum: 0 }
    evidence_export_asset_id: { type: string, format: uuid }
```

## 2. 提案差異（相容擴充）

### 2.1 新增 Schema：`PoolEvaluationCandidate`

所有欄位僅含中性判斷結果與時間點，**禁止攜帶 AML、法遵案件編號、客訴內容、退款明細或未授權 PII**：

```yaml
PoolEvaluationCandidate:
  type: object
  additionalProperties: false
  required:
    - customer_id
    - outcome
    - reason
    - all_paid_services_lapsed
    - lapse_started_at
  properties:
    customer_id:
      type: string
      format: uuid
    outcome:
      type: string
      enum: [eligible, ineligible, blocked, not_applicable]
    reason:
      type: string
      enum:
        - all_paid_services_lapsed
        - active_paid_service_present
        - lapse_window_not_elapsed
        - compliance_hold
        - restriction_status_unknown
        - no_known_paid_service
        - unknown
    all_paid_services_lapsed:
      anyOf:
        - type: boolean
        - type: "null"
    lapse_started_at:
      anyOf:
        - type: string
          format: date-time
          pattern: ^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$
        - type: "null"
```

中性原因語彙對照：

| `outcome` | `reason` | 語意（不揭露敏感案件） |
| --- | --- | --- |
| `eligible` | `all_paid_services_lapsed` | 已知全部付費服務已結束且滿政策評估期間；若 `dry_run=true` 或 `rule_status=proposed` 僅為模擬候選，不移轉歸屬。 |
| `ineligible` | `active_paid_service_present` | 仍有至少一筆有效付費服務涵蓋，不得回收。 |
| `ineligible` | `lapse_window_not_elapsed` | 全部付費服務已結束，但尚未滿政策規定天數。 |
| `blocked` | `compliance_hold` | 受中性限制阻擋，需交原專責處理；不顯示案件類型或原因細節。 |
| `blocked` | `restriction_status_unknown` | 限制查詢失敗或回傳異常，採失敗關閉（fail-closed）阻擋回收。 |
| `not_applicable` | `no_known_paid_service` | M11 本地讀取模型無已知付費服務期間紀錄。 |
| （既有歷史資料） | `unknown` | 舊評估快照缺少明確原因欄時的保守正規化值。 |

### 2.2 擴充 `PoolEvaluationResult`（選填欄位 `candidates`）

僅在 `PoolEvaluationResult.properties` 新增**非必填**欄位 `candidates`，維持 `required` 不變：

```yaml
    candidates:
      type: array
      maxItems: 1000
      items:
        $ref: '#/components/schemas/PoolEvaluationCandidate'
```

`api/build_contracts.py` 建議對照變更（由契約 steward 審核後執行並重建 OpenAPI／目錄）：

```python
add('PoolEvaluationCandidate', {
    'customer_id': U,
    'outcome': enum('eligible', 'ineligible', 'blocked', 'not_applicable'),
    'reason': enum(
        'all_paid_services_lapsed',
        'active_paid_service_present',
        'lapse_window_not_elapsed',
        'compliance_hold',
        'restriction_status_unknown',
        'no_known_paid_service',
        'unknown',
    ),
    'all_paid_services_lapsed': nullable(B),
    'lapse_started_at': nullable(TS),
})
add('PoolEvaluationResult', {
    'evaluation_id': U,
    'policy_version': string(maxlen=80),
    'dry_run': B,
    'rule_status': enum('proposed', 'approved'),
    'evaluated_count': {'type': 'integer', 'minimum': 0},
    'eligible_count': {'type': 'integer', 'minimum': 0},
    'blocked_count': {'type': 'integer', 'minimum': 0},
    'evidence_export_asset_id': U,
    'candidates': {'type': 'array', 'maxItems': 1000, 'items': ref('PoolEvaluationCandidate')},
}, required=[
    'evaluation_id', 'policy_version', 'dry_run', 'rule_status',
    'evaluated_count', 'eligible_count', 'blocked_count', 'evidence_export_asset_id',
])
```

> 註：`required` 未包含 `candidates`，確保現行已發布生產者／舊回應仍通過驗證。上限 `1000` 對應 `PoolEvaluationRequest.customer_ids` 的 `maxItems: 1000`。

### 2.3 建議新增唯讀查詢端點：`get_pool_evaluation`

| 項目 | 建議值 |
| --- | --- |
| Method / Path | `GET /api/v1/ownership/pool-evaluations/{evaluation_id}` |
| `operationId` | `get_pool_evaluation` |
| 授權角色 | `sales_supervisor`（staff）、`ownership_service`（service） |
| 稽核動作 | `m11.get_pool_evaluation` |
| Tenant 隔離 | 僅限 `context.tenant_id` 擁有的評估紀錄；跨租戶或不存在回 404 |
| 回應 | `200 PoolEvaluationResult`（含 `candidates` 陣列） |

### 2.4 混合批次評估基準早於或等於現任指派起點之規則提案（未整合／待產品確認）

- **現行已實作行為（預覽與正式執行一致，沿用既有公開契約）**：當評估批次中任一符合資格（`eligible`）且現任仍為 `sales` 維護歸屬的客戶滿足 `as_of <= assignment.valid_from` 時，`OwnershipPoolService._plan_pool_evaluation()` 在任何寫入之前統一拋出 `422 invalid_interval_order`（`field_name: as_of`），`dry_run=true` 與 `dry_run=false` 採完全相同的檢查並整批零部分寫入，不擅自改變業務規則或公開欄位。
- **尚未整合之替代選項（待產品端確認並經契約 steward 核准）**：若後續產品決議要求在混合批次中略過 `as_of <= assignment.valid_from` 的單筆客戶而繼續處理其他符合客戶，建議在 `PoolEvaluationCandidate.reason` 枚舉新增中性值（例如 `assignment_not_effective_at_as_of`，歸類於 `ineligible` 或 `not_applicable`），並由契約 steward 同步更新正式 OpenAPI 與 `build_contracts.py` 後再實作。本項狀態為**未整合／未核定**。

## 3. 相容性矩陣與驗證案例

| 生產者 | 消費者 | 預期行為 |
| --- | --- | --- |
| 現行後端（無 `candidates`） | 現行前端／舊版 client | 完全相容，既有 8 欄契約驗證通過。 |
| 現行後端（無 `candidates`） | 新版 S12.4 `PolicyPreview` | 相容降級：顯示既有 5 項統計；未提供 `candidates` 時不渲染空白／假資料表格。 |
| 提案後端（含 `candidates`） | 新版 S12.4 `PolicyPreview` | 顯示統計與逐筆候選、狀態與中性原因；政策未核定或版本不符時一併隱藏候選明細。 |
| 提案後端（含 `candidates`） | 嚴格舊版 schema 驗證器（`additionalProperties: false`） | **不相容**：因此正式 HTTP `POST /ownership/pool-evaluations` 在契約 steward 發布前**必須維持 `include_candidates=False`**，不可提前改動 wire 回應。 |

### 相容性案例（對應 `tests/modules/ownership_pool/test_ux5_pool_policy_lifecycle.py` 與 `ux5-pool-policy-lifecycle.test.mjs`）

1. **已發布契約檢查**：正式 HTTP `POST /api/v1/ownership/pool-evaluations` 的回應以 `api/openapi.yaml` 現行 `PoolEvaluationResult` 經 `Draft202012Validator` 驗證 0 錯誤，且無未登錄欄位。
2. **提案替身檢查**：`OwnershipPoolService.get_pool_evaluation()` 與 `PoolEvaluation.to_api(include_candidates=True)` 回傳之 `candidates` 以本文件 §2.1／§2.2 定義的本地 JSON Schema 替身驗證 0 錯誤。
3. **中性與無副作用**：`candidates` 涵蓋 `eligible`、`ineligible`（`active_paid_service_present`、`lapse_window_not_elapsed`）、`blocked`（`compliance_hold`、`restriction_status_unknown`）、`not_applicable`，不含 `aml`/`complaint`/`refund`/`申訴`/`客訴`/`退款` 字樣；`dry_run=true` 或 `proposed` 零歸屬移轉、零獎金建立。
4. **權限與隔離**：非主管／非服務角色查詢 `get_pool_evaluation` 回 403；跨租戶查詢回 404。
5. **前端降級與隱藏**：`PolicyPreview` 在無 `candidates` 時正常顯示計數；有 `candidates` 時顯示中性原因表；政策讀取中／無權／錯誤／版本不符時同步隱藏計數與候選明細。

## 4. 尚未整合事項與接回步驟

1. 契約 steward 審核 §2.1–§2.3，確認 `PoolEvaluationCandidate` 欄名、枚舉值與 `GET /ownership/pool-evaluations/{evaluation_id}` 路徑及 RBAC。
2. 由 steward 在 `api/build_contracts.py` 登錄並重新產生 `api/openapi.yaml`、`api/operation-catalog.json`、`api/schema-index.json`、`config/rbac-matrix.csv`。
3. 後續整合任務在 `apps/api/src/modules/ownership_pool/http.py` 的 `ROUTES` 註冊 `get_pool_evaluation`，視契約決議將 `evaluate_company_pool` 切換為可含 `candidates` 或由畫面呼叫查詢端點，並在 `apps/admin/src/features/ownership_pool/api.ts` 與 `apps/admin/src/screens/operations.tsx` 接上正式 API。
4. 在未完成上述 1–3 前，本文件與對應測試僅代表**領域結果與本地契約替身已就緒**，不代表跨模組／正式契約已整合通過。
