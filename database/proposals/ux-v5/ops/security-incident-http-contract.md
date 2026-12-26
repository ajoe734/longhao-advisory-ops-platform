# UX5-OPS-DEV-10／DEV-17｜UC-21-D 資安事件 HTTP 契約提案

> 已登錄為正式契約。現行欄位與差異以[登錄紀錄](governance-registration.md)及 `api/openapi.yaml` 為準，本文保留原提案內容。

供 [UX5-OPS](../../../../project/ux-v5-workpackets/UX5-OPS.md) W04 接回 [S21.3 資安事件分頁](../../../../docs/ux-v5/text/S21_3.txt)。[路由](../../../../apps/api/src/modules/recovery/security_incident_http.py) 只在隔離 FastAPI 測試組裝，**共享 App 尚未掛載**。沿用 [DEV-9 合成治理契約](security-incident-contract.md)，未變更 OpenAPI、權限矩陣、事件目錄或 migration。

## 路徑及資料界線

測試以 `/api/v1` 掛載 `create_security_incident_router(authenticator, incidents)`。下表以 `{案}` 表示 `/api/v1/operations/security-incidents/{incident_id}`。案號與通知操作識別皆為 UUID。正式路徑由契約維護者核定。

| 方法與路徑 | 允許的查詢參數 | [SecurityIncidents](../../../../apps/api/src/modules/recovery/security_incident.py) 入口 | 成功回應，HTTP 200 |
|---|---|---|---|
| GET `{案}` | 無 | `view(actor, uid)`，權限 view | version、impact、contained、preserved、approval、deadline、repair、notification、complete 及 [DEV-15 的 allowed_actions](../../../../tests/modules/recovery/ux5-security-incident-capabilities.md) |
| GET `{案}/investigation` | 無 | `investigation(actor, uid)`，權限 investigation | 上述九項狀態加 material、digest、revisions，不含 allowed_actions。含調查原件識別和歷程，限調查用途 |
| GET `{案}/notices/{operation_id}` | 無 | `approved_notice(actor, uid, operation)`，權限 notice | 只含該操作核定的 content_sha256。無收件對象、正文、調查歷程、送達回執或版本 |
| POST `{案}/actions` | 無 | `execute(command, actor)`，依 action 逐案授權 | 僅 incident_id、version、action，另附 `Idempotency-Replayed: true` 或 `false` |

每次先以 HTTP method、path 和 headers 呼叫注入的 authenticator。租戶、人員和角色僅取自已驗證的 Principal。重複 Authorization 拒絕。核心要求在職有效人員、有角色、[IncidentAccess.allowed](../../../../apps/api/src/modules/recovery/security_incident_ports.py) 明示授權和同租戶同原案合成來源。三個讀取權限互不替代，命令亦不從查閱權推導。GET 不查 provider、不呼叫回執 port、不寫入。成功回應帶 `Cache-Control: no-store`。有 version 時附雙引號 ETag。授權或材料改變時，相同版本也可能顯示不同狀態，須重新讀取。

## DEV-17 輸入檢查

認證後，四條路徑都要求原始查詢字串為空。任何非空字串都回 422 `INCIDENT_INPUT_INVALID`，包括空值、重名、僅有名稱、百分比編碼名稱及只有分隔符的字串。單獨的 `?` 沒有查詢內容。路徑及命令欄位不可從查詢參數取得或覆寫。GET 不要求 `Content-Type`。

POST 在路徑識別碼、`If-Match` 和 `Idempotency-Key` 通過檢查後，讀取本文前，要求恰好一個 `Content-Type`。

- 接受 `application/json`。可省略參數，或只帶一個 `charset=utf-8`，亦可寫成 `charset="UTF-8"`。媒體類型、參數名及字元集以 ASCII 忽略大小寫。值的首尾、分號和等號兩側允許空格或水平 tab。省略 charset 仍只解碼 UTF-8。
- 缺少、空白、重複標頭（即使同值）、逗號合併值、其他媒體類型（含 `+json`）、其他字元集或別名、重複或額外參數、尾隨分號及不完整引號都回 422 `INCIDENT_INPUT_INVALID`。不得由本文猜測媒體類型。
- 首次送出及重播適用相同檢查。輸入拒絕時不呼叫核心、逐案授權、材料、證明或通知回執來源，不消耗命令鍵，不寫狀態、稽核或 outbox。參見 [DEV-17 對照測試與實跑紀錄](../../../../tests/modules/recovery/ux5-security-incident-http-input-contract.md)。

## 命令本文及前提

UTF-8 JSON 物件按串流實收位元組累計，含空白最多 1,024 bytes。超限即停止讀取並回 422 `INCIDENT_INPUT_INVALID`。以下每列只接受 action 加該列必要欄位。拒絕重複鍵、額外欄位、顯式 null、型別轉換和呼叫端自報的核定、證據、權限、處置或回執。不得以查閱動作作為命令。

| action | 除 action 外的必要欄位 | 來源與限制 |
|---|---|---|
| assess、approve | `digest`，64 個小寫十六進位字元 | 綁完整當前材料。具調查權者可讀該摘要。核定須由異人執行並查驗仍有效的核定證明 |
| contain、preserve、verify | 無 | 只記錄核心查驗過的原證明，無停帳、修改系統、刪證或解除限制功能 |
| lookup | `operation_id`，小寫含連字號的原 UUID 字串 | 只查核定方案中指定的原通知。缺件或逾時保留 unknown。沒有發送或重送入口 |

- POST 各需一個 `If-Match` 和 `Idempotency-Key`。前者為雙引號內 1 至 18 位非負十進位數，除 `"0"` 外不得有前導零。已知來源尚未評估時版本為 0。後者依平台 `[A-Za-z0-9._:-]{8,128}`。關聯 UUID 取自伺服器 request state，未設時產生新 UUID。
- 例如當前版本為 7 時，以 `If-Match: "7"`、`Idempotency-Key: fixture:lookup-7` 提交 `{"action":"lookup","operation_id":"00000000-0000-4000-8000-000000000009"}`。示例 UUID 須已屬於本案核定方案。回應只證明記錄了查詢。回到 GET 查看通知及修復各軸。不同對象的結果不同顯示 partial，sent 仍未送達，未完成不能結案。
- 遺失回應時保留同人、租戶、鍵、案號、原版和原本文重播。核心重驗現行權限與原案，回傳原動作收據與原版 ETag，不再查回執。若要取得新的觀察，重讀版本並用新鍵查同一原操作。歷史收據不證明核定仍有效。

## 錯誤與正式接回

沿用平台 `PlatformError`。測試 authenticator 對未認證回 401、偽造租戶標頭回 400。403 拒權或同人自核，404 原案不符，409 核定或證明不足、通知不符或同鍵異文，412 材料或版本改變，422 格式錯誤，428 缺命令前提。核心命令 403 僅追加拒絕稽核。成功在同一記憶體交易寫狀態、歷程、稽核、outbox 和冪等收據。共享事件目錄仍缺 `operations.security_incident_changed`，使用該目錄寫入會回 500 `EVENT_CONTRACT_NOT_REGISTERED` 並回滾。詳見[隔離驗證紀錄](../../../../tests/modules/recovery/ux5-security-incident-http.md)。

母卡須由平台及契約維護者接入現行 runtime.authenticator、逐案用途及任職授權、錯誤與關聯中介層，核定事件與資料契約。尤其 [correlation_middleware](../../../../apps/api/src/longhao_platform/http.py) 目前只排除舊 recovery 路徑，掛載前應避免 POST 觸發無關的 synthetic world.tick()。仍待可信原件與核定來源、期限政策、跨來源一致性、持久化與 RLS、S21.3 操作畫面和正式驗收。此提案沒有真實通知、變更系統或啟動外部整合的權限。
