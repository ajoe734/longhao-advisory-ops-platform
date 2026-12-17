# UX5-OPS-DEV-5 個資權利請求授權 HTTP adapter 契約提案

原卡：`UX5-OPS`（保留原交付與外部驗收，本卡不修改）。前置核心：`UX5-OPS-DEV-4`（`privacy.py`、`privacy_ports.py`）。本檔是提案，不是已核准契約。

## 範圍

`apps/api/src/modules/recovery/privacy_http.py::create_privacy_router(authenticator, privacy)` 回傳 APIRouter，只把 HTTP 對映到既有 `PrivacyRequests.execute / view / case_view`。不含狀態機、回執、provider 或持久化。未掛入共享 App、`recovery/http.py`、OpenAPI、RBAC、事件目錄或畫面。

## 提案路徑（接回時由契約 steward 決定正式前綴）

| 方法與路徑 | 核心呼叫 | 角色（核心 `_ROLES`） | 備註 |
|---|---|---|---|
| `POST {PRIVACY_PATH}/{request_id}/actions` | `execute` | receive/refresh/process/reply/lookup：`cms_operator`；assess：`compliance_reviewer`；approve：`compliance_supervisor` | 需 `If-Match: "<版號>"`（receive 為 `"0"`）與 `Idempotency-Key`（8–128 字元）。 |
| `GET {PRIVACY_PATH}/{request_id}` | `view` | cms_operator、compliance_reviewer、compliance_supervisor | 回 `ETag`。 |
| `GET {PRIVACY_PATH}/{request_id}/case` | `case_view` | service_agent、service_supervisor | 只含 status、received_at、customer_result。 |

`PRIVACY_PATH = /operations/privacy-requests`。

## 動作本文（`extra=forbid`、strict，上限 1024 bytes）

- `action`：`receive|refresh|assess|approve|process|reply|lookup`。`view`、`case_view` 不可經 POST。
- `approve` 必填 `revision`(int)、`digest`；`lookup` 必填 `operation_id`；其他動作不得帶欄位。
- 任何驗證完成、角色、租戶、內部 capability、政策、回執、狀態欄位皆回 422 `PRIVACY_INPUT_INVALID`。

## 回應

200：`{request_id, version, action, status}`，標頭 `ETag`、`Idempotency-Replayed`。錯誤使用平台 `PlatformError`：401/400 由 authenticator；403 `PRIVACY_ACCESS_DENIED`、`PRIVACY_INDEPENDENT_APPROVAL_REQUIRED`；404；409；412（CAS、`PRIVACY_SOURCE_CHANGED`、`PRIVACY_ORIGIN_CHANGED`）；422；428。

## 邊界

- principal 只來自注入的現有 authenticator；adapter 不讀角色或租戶標頭。內部 capability `privacy_request_scoped` 由核心在授權後自配，不經 HTTP。
- 來源原件、本人驗證、政策、副本與回執全由 server-side ports 提供。
- CAS、冪等重播、audit/outbox 原子性、異人核決全沿用核心與交易 store。
- 事件 `operations.privacy_request_changed` 仍未註冊；使用正式目錄時 500 `EVENT_CONTRACT_NOT_REGISTERED` 且完整回滾。待 steward 核准 schema。
- 待決：正式路徑前綴、OpenAPI/RBAC 登錄、ETag 為 0 的 receive 前置條件是否改用 `PUT`/建立語意、OPS-02、正式持久化與 RLS、S21.3、真實副本與安全交付、外部驗收。
