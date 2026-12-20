# M14 法遵命令收據唯讀查原契約提案

UX5-COMPLIANCE-DEV-4 接回 **UX5-COMPLIANCE**（UC-18-A、UC-18-B、UC-18-C 與 S18.1–S18.3）及既有 [UX5-COMPLIANCE-DEV 查原證據](../../../../tests/modules/compliance/ux5-command-recovery.md)。本提案供 platform、integration、data 與 UI steward 合作接線。**目前只有記憶體 `InMemoryAtomicStore` 與 `ComplianceService.lookup_command_receipt` 可用；以下 HTTP 路由、共用 OpenAPI／RBAC、PostgreSQL migration 與畫面接線尚未實作。** 實測證據見 [ux5-command-receipts.md](../../../../tests/modules/compliance/ux5-command-receipts.md)。

## 1. 現有命令與指紋邊界

沿用 [M14 HTTP 路由](../../../../apps/api/src/modules/compliance/http.py)、[CommandBus](../../../../apps/api/src/longhao_platform/bus.py) 與 [InMemoryAtomicStore](../../../../apps/api/src/longhao_platform/store.py) 既有的七項命令與冪等收據帳本 `_receipts`：

| 命令常數 | 註冊命令名稱 | `aggregate_type` | `aggregate_id` 來源 | `expected_version` 與 HTTP `If-Match` 對應 | 現行權限角色 |
| --- | --- | --- | --- | --- | --- |
| `CREATE` | `m14.create_compliance_material` | `compliance_material` | `uuid5(_MATERIAL_NAMESPACE, f"{tenant_id}:{actor_id}:{key}")` | 固定 `0`（不帶 `If-Match`） | `marketing` |
| `REVISE` | `m14.revise_compliance_material` | `compliance_material` | 路徑 `material_id` | 等於 `If-Match`（`>= 1`） | `marketing`（且須為建立者） |
| `SUBMIT` | `m14.submit_compliance_material` | `compliance_material` | 路徑 `material_id` | 等於 `If-Match`（`>= 1`） | `marketing`（且須為建立者） |
| `DECIDE` | `m14.decide_compliance_material` | `compliance_material` | 路徑 `material_id` | 等於 `If-Match`（`>= 1`） | `compliance_reviewer \| compliance_supervisor`；`decision="withdraw"` 限 `compliance_supervisor`，且須非該版建立者 |
| `USE` | `m14.record_compliance_material_use` | `compliance_material` | 路徑 `material_id` | 等於 `If-Match`（`>= 1`） | `marketing` |
| `PROPOSE` | `m14.propose_compliance_policy` | `compliance_policy` | `actor.tenant_id` | `If-Match - 1`（`>= 0`；公開看板基線 `version=1` 對應命令 `expected_version=0`） | `compliance_reviewer` |
| `POLICY_DECIDE` | `m14.decide_compliance_policy` | `compliance_policy` | `actor.tenant_id` | `If-Match - 1`（`>= 1`） | `compliance_supervisor`（且須非該版提案人） |

- **既有指紋真實語意**：`InMemoryAtomicStore` 的 `command_fingerprint(command)` 計算 `sha256`（正規化緊湊 JSON、鍵排序、拒絕 binary float）於 `{name, aggregate_type, aggregate_id, expected_version, payload}`，收據鍵為 `(tenant_id, actor_id, command.name, command.idempotency_key)`。
- **不虛構原始位元組**：現有 `_receipts` 與 `core.idempotency_record` 並未保存 HTTP 原始 request bytes；本交付回傳 `fingerprint_basis: "canonical_command_json"`，不可宣稱驗證了 HTTP 空白或鍵排序層級的原始 bytes。若未來需要 byte-exact HTTP 驗證，須另於接收 adapter 擷取 `raw_body` 並在交易內原子寫入。
- 指紋的 `payload` 是 [http.py](../../../../apps/api/src/modules/compliance/http.py) 的 `_body` 驗證並對頂層字串執行 `strip()` 後交給 `Command` 的物件。日後 HTTP 查核 adapter 須套用相同規則。直接呼叫服務時須提供該命令物件的本文，服務不再修剪或補值。
- **不改 canonical replay**：`store.execute(...)` 的重播路徑、409 `IDEMPOTENCY_PAYLOAD_CONFLICT`、412 `STALE_AGGREGATE_VERSION`、稽核與 outbox 維持原樣。禁止以重送業務 `POST` / `execute()` 查原。

## 2. 建議新增 HTTP 唯讀查原端點

待 steward 評估於 `api/build_contracts.py`、`api/openapi.yaml`、`config/rbac-matrix.csv` 登錄唯讀端點（本卡未修改共用契約或權限表）：

- **建議操作**：
  - `POST /api/v1/compliance/command-receipts:lookup`（或對應 `GET` 搭配標頭；避免於 URL query 暴露 `idempotency_key`、原本文或業務識別），operationId `lookup_compliance_command_receipt`。
  - **禁止**：透過 `CommandBus.execute` 分派、miss fallback 執行命令、寫入業務表／audit／outbox／`_receipts`、或對 `record_denial` 寫入查詢拒絕噪音。
- **授權與查核順序（先身分資格、再物件、再收據）**：
  1. 由可信 `runtime.authenticator`（含 `PeopleService.access_principal` 當下 HR 狀態）驗證身分，禁止採信呼叫端自報 `tenant_id`、`actor_id`、`roles`。
  2. 驗證 `actor_type == "human"`、帳號啟用中、當下角色涵蓋該命令（`withdraw` 須具備 `compliance_supervisor`）。未登入回 `401`；撤權／離職／非 human／僅 `internal_auditor` 回 `403`。
  3. 驗證輸入欄位與 `expected_version` 範圍，接著在同一個 store read lock 內核對租戶、聚合存在、版本 `>= expected_version + 1`、以及當下物件讀取／操作資格（`CREATE`/`REVISE`/`SUBMIT` 須仍為素材建立者；`DECIDE` 與 `POLICY_DECIDE` 須非目標版次建立者）。
  4. 最後依 `(tenant_id, actor_id, m14.<op>, idempotency_key)` 核對 `command_fingerprint(command)` 與結果一致性。每個法遵命令產生一個事件。收據缺少有效事件 ID、指定版次缺少建立者或摘要、制度文件無對應版本時均維持未知。
     - `CREATE`、`REVISE`、`PROPOSE` 由歷史回應的最後一筆確定新增版次。制度看板先依 `service_scope` 和 `document` 定位唯一文件。聚合版本會因送審或核決增加，不能用來推算文件版號。
     - `SUBMIT`、`DECIDE`、`USE`、`POLICY_DECIDE` 依本文指定的 `revision` 定位，兩份快照的版次摘要都須符合本文的 `revision_sha256`。素材版次須屬於原素材建立者。核決仍須符合獨立覆核。
     - 七種命令都以同一把鎖取得的兩份深複本核對同一版的正整數版號、建立者、建立時間、凍結欄位與附件。新增版次另核對本人、原草稿或提案欄位及附件 UUID。`_matches_frozen_revision` 對相符的凍結欄位重算摘要，兩份快照即使同時被替換，重算值與原版次摘要不符也只回 `unknown`。
       - 素材依 `_revise` 將標題、用途、受眾、通路、服務範圍、來源、版號及 `content_sha256` 納入摘要。由 UTF-8 內文重算的雜湊須符合 `content_evidence.sha256`。附件 UUID 與標籤另查格式及兩份快照是否相同。
       - 制度依 `_propose` 將服務範圍、文件、修訂摘要、適用範圍、系統影響、送件說明、版號、文件及訓練附件、送件回執納入摘要。提案明確未附回執時，兩份快照均須保有 `filing_receipt: null`，缺欄仍屬缺證。
     - 請求指紋只涵蓋命令，因此還要核對下列執行證據。任一側缺證、同筆證據不同或結果與命令矛盾，均回傳 `unknown`。
     - `SUBMIT` 的歷史版次須為 `submitted`。該版的 `submitted_at` 須為有效 UTC 時間，與歷史回應的 `updated_at` 及當前該版的送審時間相同。
     - `DECIDE` 採原版次的最後一筆歷史核決，退回或核准為第一筆，撤回為第二筆。`POLICY_DECIDE` 採該文件該版的 `decision`。核對歷史結果狀態、原決定、理由、本人、核決時間與原附件 UUID，目前同一位置須完整保有該筆核決及附件摘要與標籤。素材核決時間須與歷史 `updated_at` 相同，兩種核准均須對應同版 `effective_at`。
     - `USE` 採歷史 `uses` 最後一筆，核對當前同一位置的完整紀錄。由素材 UUID 與正規化附件 UUID 依 `_use` 重算唯一使用 ID。核對原本文各欄（含數字型別）、本人、合成模式、使用時間、來源、核准及使用附件。既有服務的制度引用為空，兩種新服務各須保有四份不同文件的正整數版號與摘要。沿用當時凍結的引用，不查今天的制度看板。
     - 當前物件的狀態、最後更新時間及陣列長度可因後續核准、撤回、使用或改版而變動。舊收據只證明原命令曾提交。查核不重讀附件供應者。素材版次摘要未涵蓋附件 UUID、標籤或建立時間，若兩份快照同步改成相同且格式合法的值，僅靠指定版次的命令無法獨立驗證這些欄位的原值。制度附件也只驗凍結描述，未驗外部檔案或簽章。
- **回應契約（`Cache-Control: no-store`）**：
  - `200 {"kind": "accepted", "command": {...}, "receipt": {...}, "result": {...}}`：
    - `command` 含 `name`、`operation`、`aggregate_type`、`aggregate_id`、`tenant_id`、`actor_id`、`idempotency_key`、`expected_version`、`command_fingerprint`、`fingerprint_basis: "canonical_command_json"`。
    - `result` 為深複本且 **強制覆寫 `allowed_actions: []`**，避免把歷史成功當成目前操作權限；若需後續操作，須另行授權重讀最新物件與 `allowed_actions`。
  - `200 {"kind": "unknown"}`：查無收據、先前命令失敗／未提交、缺證、格式無效、錯物件、錯操作、錯版、異文、跨人或跨租戶一概保持未知且不揭示收據存在性。
  - `401` / `403`：未授權、撤權、離職或非合法角色；不洩漏舊結果。

## 3. PostgreSQL 持久化提案（尚未實作）

現有 [0001_domains.sql](../../../migrations/0001_domains.sql) 的 `core.idempotency_record` 以 `(tenant_id, actor_id, operation, idempotency_key)` 唯一，僅存 `request_sha256`、`response_status`、`redacted_response`、`completed_at`、`expires_at`：

- 建議於同一列（不另建第二份收據帳本）擴充或透過對應欄位紀錄：
  - `aggregate_type text`、`aggregate_id uuid`、`expected_version integer CHECK (expected_version >= 0)`、`command_fingerprint char(64)`（與 `request_sha256` 同源或一致規範）及最小必要可驗證快照參照（明文敏感欄位不得寫入 `audit` / `outbox`）。
- 查詢須在 PostgreSQL RLS 交易內（`tenant_id` 隔離，非繞過 RLS 角色）進行 `SELECT`，禁止任何 `INSERT` / `UPDATE` / `DELETE`；`completed_at IS NULL` 或過期／缺證列維持 `unknown`。
- 保存期限、加密金鑰管理與清理週期仍待法遵與平台 steward 核定（TBD）。回退只需關閉查原入口與介面恢復查詢，保留原冪等表資料，不得回退為自動重送 POST。

## 4. 接回 `apps/admin` S18.1–S18.3 畫面恢復位置

對照 [UX5-COMPLIANCE-DEV](../../../../tests/modules/compliance/ux5-command-recovery.md) 與現有前端程式碼：

1. [api.ts](../../../../apps/admin/src/features/compliance/api.ts)：於 `ComplianceApi` 新增 `lookupReceipt(...)` 方法，對接上述 steward 核定後的 HTTP 唯讀端點（帶同一身分授權 `fetcher`）。
2. [forms.tsx](../../../../apps/admin/src/features/compliance/forms.tsx)：
   - `Attempt` 已保存 `key`、`version`（送出時對應 `If-Match`）與 `request.body`。
   - 於 `useCommands` 的 `reload()`／unknown 恢復路徑中，優先以保存的 `operation`、`aggregate_id`（`CREATE` 可依既有 `uuid5` 規則或後端回傳對照）、`expected_version`（制度指令注意 `version - 1`）、`idempotency_key` 與送出 JSON 物件呼叫唯讀查原：
     - 收到 `kind === "accepted"` 才結束未知狀態並顯示「原命令已確認提交」。歷史 `result.allowed_actions` 固定為空，`result.service_gates` 也只反映當時狀態。必須再經正常 `GET /materials/{id}` 或 `GET /policies` 取得當下動作權限與最新狀態。
     - 收到 `kind === "unknown"` 時保留原鍵與未確認提示，不以聚合版本上升推定原鍵成功。
     - 收到 `401` / `403` 時執行既有 `restrict()`，立即清除暫存狀態並隱藏內容。
3. [Materials.tsx](../../../../apps/admin/src/features/compliance/Materials.tsx) 與 [Policies.tsx](../../../../apps/admin/src/features/compliance/Policies.tsx)：補齊「整頁重載／跨分頁後的原鍵持久草稿來源」屬母卡 **UX5-COMPLIANCE** 範圍（含安全清理與登出／換人清除）。
