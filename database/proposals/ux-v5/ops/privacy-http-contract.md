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

`PRIVACY_PATH = /operations/privacy-requests`。隔離測試掛在 `/api/v1` 下，`request_id` 為來源歸一的 UUID。POST 的 `If-Match` 為雙引號包住的十進位非負整數，最多 18 位，除 0 外不得有前導零。`Idempotency-Key` 須符合 `[A-Za-z0-9._:-]{8,128}`。遺失回應時保留原版本、原鍵與原本文，授權仍有效才能取得原結果。

## 動作本文（`extra=forbid`、strict，上限 1024 bytes）

- `action`：`receive|refresh|assess|approve|process|reply|lookup`。`view`、`case_view` 不可經 POST。
- `approve` 必填 `revision`（整數）、`digest`（字串），值須等於最新 `view.target`。核決者不得為評估人。`lookup` 必填 `operation_id`（字串），取自本案已提交的 `operations`。其他動作只允許 `action`。所有欄位均拒絕顯式 `null`，不得將多餘欄位折成省略後執行。
- 任何驗證完成、角色、租戶、內部 capability、政策、回執、狀態欄位皆回 422 `PRIVACY_INPUT_INVALID`。

## 回應

成功皆回 200，直接使用 [PrivacyRequests](../../../../apps/api/src/modules/recovery/privacy.py) 的狀態與投影。

| 操作 | 本文與標頭 |
|---|---|
| POST | `{request_id, version, action, status}`，`ETag` 為回執版本，`Idempotency-Replayed` 為 `true` 或 `false`。重播可比現況舊。 |
| GET view | `{request_id, version, status, missing, received_at, kind, target, evidence, approval, decisions, operations}`，`ETag` 為當前版本。無可用方案時 `target`、`evidence`、`approval` 為 null，`decisions` 為空陣列。 |
| GET case | `{status, received_at, customer_result}`。送達前 `customer_result` 為 null。送達後只有 `outcome`（`processed` 或 `limited`）及 `items`（逐項 `category, action, reason`），排除受限類別及原件、證據、回執識別。 |

錯誤經平台 `PlatformError` 處理。401/400 由 authenticator 決定。403 含拒權、同人自核，404 含原案歸屬不符。409 含同鍵異文、核定目標失效、回執不符或不可重做。412 含 CAS、`PRIVACY_SOURCE_CHANGED`、`PRIVACY_ORIGIN_CHANGED`。識別、本文或標頭格式錯誤回 422，缺任一命令前置標頭回 428。

## 邊界

- principal 只來自注入的現有 authenticator；adapter 不讀角色或租戶標頭。內部 capability `privacy_request_scoped` 由核心在授權後自配，不經 HTTP。
- 來源原件、本人驗證、政策、副本與回執全由 server-side ports 提供。
- 平台接回時使用 `runtime.authenticator`、伺服器 correlation ID、錯誤處理與 `Cache-Control: no-store`。共享 `longhao_platform/http.py::correlation_middleware` 的 synthetic world 目前只對舊 recovery 路徑排除 `world.tick()`。接入新路徑前須確認查原不會順帶驅動無關工作，本卡的隔離 router 未執行該 middleware。
- CAS、冪等重播、audit/outbox 原子性、異人核決全沿用核心與交易 store。
- 事件 `operations.privacy_request_changed` 仍未註冊；使用正式目錄時 500 `EVENT_CONTRACT_NOT_REGISTERED` 且完整回滾。待 steward 核准 schema。
- 待決：正式路徑前綴、OpenAPI/RBAC 登錄、ETag 為 0 的 receive 前置條件是否改用 `PUT`/建立語意、OPS-02、正式持久化與 RLS、S21.3、真實副本與安全交付、外部驗收。
