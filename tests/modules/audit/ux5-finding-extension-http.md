# UX5-AUDIT-DEV-19 缺失改善展延的 HTTP 入口

接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) W03 的 UX5-UC-20-C-E02。本卡把 [DEV-18](ux5-finding-extension.md) 已有的兩個命令接到 HTTP，未改服務、儲存、OpenAPI、事件、權限表或畫面。S20.3 畫面接線於本入口合併後另行續派。UX5-AUDIT 的原交付、UX5-FOUNDATION 相依與外部驗收均保留。首個候選 `1c4f28dd` 的 CI 失敗，修復見[候選修復紀錄](#候選修復紀錄)。

## 開工查證

- 起點為 `origin/dev` 的 `31f3981f32c9`（2026-12-23 `git fetch` 後核實），`bf71f2341452` 為其祖先。
- `git grep -i extension 31f3981f -- apps/api/src/modules/audit/http.py` 無結果，該版沒有展延入口。命令、角色、狀態及錯誤碼以同版 `finding_extension.py`、`service.py`、`postgres_repository.py` 為準。
- `4b8753e3` 只加入測試，`35f0cf72` 為實作，其後只補本頁。

## 實作

三條路由依照[契約提案](../../../database/proposals/ux-v5/audit/finding-extension-contract.md)。

- 兩個 POST 都走既有的單一 `mutate`。`_OWNER_COMMANDS` 列出 `REMEDIATE` 與 `REQUEST_EXTENSION`，其餘命令仍要求內稽角色。核定是否由指定的獨立複查者執行，仍由服務判斷。
- 檢查順序不變：身分、角色、計畫或缺失歸屬、`If-Match`、`Idempotency-Key`、本文、命令匯流排。
- `actor` 拆成 `authenticate` 與 `admit`，讓 `mutate` 在角色遭拒時仍知道申請人。其他路由仍使用 `actor`，結果不變。
- `response` 的 ETag 改為也能取 `extension.version`。

需要審查者留意三點：

1. **拒絕紀錄。** 既有 `mutate` 只在匯流排回 403 時呼叫 `record_denial`。角色不符、非責任人與跨租戶在這之前就被擋下，既有命令不留紀錄，也有既有測試固定此行為。本卡驗收要求這三類都留紀錄，因此只對兩個展延命令，在同一處以同一個 `record_denial` 補記。紀錄寫在呼叫者自己的租戶，只含命令、計畫 ID、關聯 ID 與錯誤碼，不含本文。計畫不存在時對外同樣回 404，也會留一筆。既有命令未變，由 `test_existing_commands_keep_their_roles_and_records` 核對。
2. **讀取路由。** 卡片只點名申請與核定。但 `AuditPlanDetail` 不公開展延，沒有讀取入口，複查者就無法取得 `extension_id` 與申請理由，核定入口無法實際使用。因此一併接上服務已有的 `read_finding_extensions`，沒有新增服務邏輯。讀取遭拒沿用其他 GET 的做法，不寫紀錄。
3. **未登錄的操作人。** `core.audit_event` 的 `(tenant_id, actor_id)` 有外鍵指向 `core.actor`。通過身分驗證但未登錄於 `core.actor` 的人，拒絕紀錄寫不進去，展延命令會回 503 `AUDIT_PERSISTENCE_UNAVAILABLE`，不回原本的 403 或 404。請求仍被擋下，也沒有任何寫入。這與既有匯流排拒絕及其他模組的 `record_denial` 相同，寫入失敗就往外拋，本卡沒有另設例外。正式環境須先登錄操作人。

## 供契約維護者整合

`api/openapi.yaml` 與 `api/build_contracts.py` 本次未寫入。兩個請求的結構暫存於 `http.py` 的 `_EXTENSION_SCHEMAS`。契約納入同名 schema 後，刪除該常數即會改讀 OpenAPI。

### 操作

路徑前綴 `/audit/plans/{plan_id}/findings/{finding_id}/extensions`，模組 M14，安全設定 `staffBearer`。

| 方法與路徑 | operation_id | 角色 | 請求 | 成功 |
| --- | --- | --- | --- | --- |
| POST（前綴） | `request_audit_finding_extension` | `control_remediation_owner`，限該缺失責任人 | `AuditFindingExtensionRequest` | 201 `AuditFindingExtensionReceipt` |
| POST `/{extension_id}/decision` | `decide_audit_finding_extension` | `internal_auditor`，限計畫指定複查者 | `AuditFindingExtensionDecision` | 200 `AuditFindingExtensionReceipt` |
| GET（前綴） | `list_audit_finding_extensions` | 兩種角色，限責任人、主查與複查者 | 無 | 200 `AuditFindingExtensions` |

兩個 POST 必填 `Idempotency-Key` 與 `If-Match`，事件為 `audit.plan_changed`，回應帶 `ETag` 與 `Idempotency-Replayed`。GET 只帶 `ETag`。ETag 都是計畫版本。`AuditFindingExtensionReceipt`、`AuditFindingExtensions` 與下列兩個子結構為建議名稱，尚未存在於程式。

### 請求欄位

全部必填，`additionalProperties: false`。

| 結構 | 欄位 |
| --- | --- |
| `AuditFindingExtensionRequest` | `reason`、`interim_controls`、`residual_risk`：字串 1–2000。`requested_due_on`：`date` |
| `AuditFindingExtensionDecision` | `decision`：`approve` 或 `reject`。`note`：字串 1–2000 |

`finding_id` 與 `extension_id` 只取自路徑，寫在本文會被拒絕。

### 回應欄位

| 結構 | 欄位 |
| --- | --- |
| `AuditFindingExtensionReceipt` | `extension`：`AuditFindingExtensions` |
| `AuditFindingExtensions` | `plan_id`、`finding_id`：UUID。`version`：正整數。`state`：缺失狀態。四個期限欄位。`pending_id`：UUID 或 null。`extensions`：`AuditFindingExtensionEntry` 陣列。`policy_status`：`TBD` |
| `AuditFindingExtensionEntry` | `id`、`actor_id`：UUID。`at`：`date-time`。四個請求欄位。四個期限欄位。`sha256`。`decision`：`AuditFindingExtensionDecisionEntry` 或 null |
| `AuditFindingExtensionDecisionEntry` | `decision`、`note`、`actor_id`、`at`、`request_sha256`，四個期限欄位 |

四個期限欄位為 `due_on`（原期限）、`effective_due_on`（目前有效期限）、`original_overdue`、`effective_overdue`。申請與決定內的值是當時的事實，外層是讀取時的現況。

### 錯誤

| 狀態 | 代碼 |
| --- | --- |
| 400 | `AUDIT_INVALID_JSON`，含重複欄位 |
| 401 | `AUTHENTICATION_REQUIRED` |
| 403 | `AUTHORIZATION_DENIED`、`AUDIT_STAFF_REQUIRED`、`AUDIT_INDEPENDENT_REVIEW_REQUIRED` |
| 404 | `AUDIT_PLAN_NOT_FOUND`、`AUDIT_FINDING_NOT_FOUND`、`AUDIT_EXTENSION_NOT_FOUND` |
| 409 | `AUDIT_EXTENSION_PENDING`、`AUDIT_EXTENSION_DECIDED`、`AUDIT_FINDING_STATE_CONFLICT`、`IDEMPOTENCY_PAYLOAD_CONFLICT` |
| 412 | `STALE_AGGREGATE_VERSION` |
| 422 | `AUDIT_INVALID_REQUEST`、`AUDIT_REQUIRED_TEXT`、`AUDIT_ETAG_INVALID`、`AUDIT_EXTENSION_DUE_DATE_INVALID` |
| 428 | `AUDIT_IF_MATCH_REQUIRED`、`IDEMPOTENCY_KEY_REQUIRED` |
| 503 | `AUDIT_PROVIDER_UNAVAILABLE`、`AUDIT_PERSISTENCE_UNAVAILABLE` |

納入時須同步 `api/operation-catalog.json`，並在 `qa/test-catalog.json` 的 `UAT-UX4-AUDIT-*` 補上三個 operation_id，因為 `test_audit_uat_mapping_and_admin_entry` 要求兩者一致。`AuditPlanDetail.allowed_actions` 於契約發布後再加入兩個命令。

展延次數、天數、更高層級核決與日界時區仍為 **TBD**，本入口沒有設定任何數字。

## 驗收對照

案例均在 [test_ux5_finding_extension_http.py](test_ux5_finding_extension_http.py)，經 `TestClient(create_app(runtime))` 呼叫正式路由、服務與命令匯流排。身分與稽核來源為合成資料。

| 驗收項 | 案例 | `4b8753e3` → `35f0cf72` |
| --- | --- | --- |
| 責任人可提出理由與暫時控制，不能自行核定 | `test_owner_requests_and_named_reviewer_approves`、`test_access_refusals_leave_a_denial_entry`（含責任人兼具內稽角色） | 敗 → 過 |
| 新期限附原期限與歷程，逾期事實保留 | 上列首案、`test_late_approval_keeps_the_overdue_fact`、`test_rejection_keeps_the_deadline_and_allows_a_new_request` | 敗 → 過 |
| `If-Match`、`Idempotency-Key` 與 JSON 重複欄位遭拒且無副作用 | `test_headers_are_checked_before_any_effect`、`test_body_is_strict_before_any_effect`，兩個命令各跑一次，逐次比對聚合、事件、稽核與回執 | 錯誤（建立核定前置資料時路由不存在）或敗 → 過 |
| 同鍵重送回傳原收據且只寫一次 | `test_same_key_returns_the_original_receipt_once` | 敗 → 過 |
| 跨租戶、非責任人、無權角色遭拒並留紀錄 | `test_access_refusals_leave_a_denial_entry`、`test_denial_belongs_to_the_callers_tenant_and_holds_no_text` | 敗 → 過 |
| 雙方讀到相同歷程，服務規則與未設定來源的回應 | `test_both_sides_read_the_same_history`、`test_service_rules_reach_the_caller`、`test_unavailable_without_a_provider` | 敗 → 過 |
| 既有命令不放寬 | `test_existing_commands_keep_their_roles_and_records` | 過 → 過，屬回歸案例 |
| 上述行為於 PostgreSQL 成立 | `test_postgres_http_extension` | `1c4f28dd` 於 CI 敗，修正後的案例本機略過，**待新候選 CI 實跑** |

## 候選修復紀錄

| 項目 | 內容 |
| --- | --- |
| 失敗候選 | `1c4f28ddee519f6a7cb656a50442783b6e8986f0`，[run 51325056713](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51325056713/job/158557703363) |
| 失敗行為 | audit 目錄 289 過、1 敗。`test_postgres_http_extension` 的非責任人申請預期 404，實得 503。同一工作的其他測試目錄全過，其後步驟因此略過 |
| 根因 | 案例前置資料不足。共用 `cluster` 只在 `core.actor` 登錄主查、複查者與責任人。非責任人與外租戶者未登錄，拒絕紀錄違反 `0001_domains.sql` 第 3391 行的外鍵。記憶體儲存沒有外鍵，所以本機未發現 |
| 重現 | 以 `verify_population_schema.execute(..., standalone=True)` 在本機離線引擎（PostgreSQL 16.2）套用正式 migration，以這兩個身分寫入 `core.audit_event`。登錄前為 SQLSTATE 23503，登錄後寫入成功，4 項皆符。此模式不驗 RLS，也不經 HTTP |
| 修正 | 只改測試。先確認未登錄者得到 503 且所有資料表不變，再登錄兩人，原有的 404 與留痕斷言不變。`http.py` 與 `35f0cf72` 相同，共用 `cluster` 未改 |

## 命令與結果

```bash
export PYTHONPATH=.:apps/api/src
# A
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/audit/test_ux5_finding_extension_http.py
# B
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/audit
# C，含 qa/test_ux_v4_audit.py
python3 -m pytest -q -rs -p no:cacheprovider qa
# D
node --test --test-concurrency=2 tests/modules/audit/*.test.mjs
# E
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
python3 scripts/check_contract_generator_parity.py
python3 -m longhao_platform.main --check
```

| 編號 | 受測版本 | 結果 | 退出碼 |
| --- | --- | --- | --- |
| A 反例 | `4b8753e3` | 1 過、11 敗、2 錯誤、1 略。失敗與錯誤皆因路由不存在 | 1 |
| A | `35f0cf72` | 14 過、0 敗、1 略 | 0 |
| B | `35f0cf72` | **285 過、0 敗、5 略** | 0 |
| C | `35f0cf72` | **298 過、0 敗、0 略** | 0 |
| D | `35f0cf72` | 189 過、0 敗、0 略 | 0 |
| E | `35f0cf72` | 五項皆通過，契約維持 240 操作、407 schema。現有契約檢查沒有要求同步登錄新路由 | 各 0 |
| A，修復後 | 本頁所在提交的測試檔 | 14 過、0 敗、1 略 | 0 |
| B，修復後 | 同上 | **285 過、0 敗、5 略** | 0 |
| `qa/test_ux_v4_audit.py`，修復後 | 同上 | 6 過、0 敗、0 略 | 0 |
| E，修復後 | 同上 | 五項皆通過 | 各 0 |

修復只動測試與本頁，C 全套與 D 未在本機重跑，由新候選的 CI 執行。

- 五項略過都是需要授權 hosted runner 的 PostgreSQL 案，包含本卡新增的一項。
- 首個候選的末筆提交只新增本頁，提交後重跑 `validate_docs.py`、`check_public_repository.py` 與 `git show --check HEAD`。
- 未啟動伺服器、瀏覽器或 Docker。未驗畫面、實際代理與外部服務。
- 測試期間 `origin/dev` 前進三筆至 `9e32f42a`，與本卡三個檔案無重疊，未合併。

## CI 核對方式

contracts-and-documentation 會執行整個 `tests/modules/audit/`。PG 案全部斷言通過後才印出 `AUDIT_EXTENSION_HTTP_PG completed`，缺少這行就不能算已實跑。同段的 `AUDIT_PG_RECEIPT` 應顯示 `candidate_sha` 等於候選。候選完整 SHA、run 與合併結果由 handoff 及 PR 記錄。

回退只需還原 `http.py`，沒有資料轉換。已提交的展延歷程仍由服務保存。
