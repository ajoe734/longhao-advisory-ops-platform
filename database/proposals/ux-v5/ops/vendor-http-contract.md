# UC-21-F 供應商治理 HTTP 契約提案

> 已登錄為正式契約。現行欄位與差異以[登錄紀錄](governance-registration.md)及 `api/openapi.yaml` 為準，本文保留原提案內容。

[UX5-OPS 工作包](../../../../project/ux-v5-workpackets/UX5-OPS.md) 的 S21.2「供應商風險與合約」使用本提案接回 [DEV-8 治理契約](vendor-governance-contract.md)。[create_vendor_router](../../../../apps/api/src/modules/recovery/vendor_http.py) 接收平台 `Authenticator` 及已組裝的 [VendorGovernance](../../../../apps/api/src/modules/recovery/vendor.py)。僅在[專項](../../../../tests/modules/recovery/test_ux5_vendor_http.py) 掛載。未登錄共享路由、OpenAPI、權限、資料表或事件。

## 資源與身分

路徑前綴擬為 `/api/v1/operations/vendor-engagements/{engagement_id}`。案號為既有供應商與服務配對的標準小寫、含連字號 UUID。同一案號必須與當前租戶和來源相符。禁止以客端建立新來源。

| 方法與相對路徑 | 唯一核心入口 | 200 回應 |
|---|---|---|
| GET 本案，無查詢參數 | `view(actor, uid)` | `version, status, scope, scope_digest, target, assessment, missing, obligations, remaining`，附強 ETag |
| GET `/eligible?revision=1&digest=…` | `eligible(actor, uid, revision=…, digest=…)` | 僅 `{"eligible":true}` 或 `{"eligible":false}`。兩個參數各一次，禁止其他參數。資格獨立授權，結果只適用查詢當下的精確版本 |
| POST `/actions`，無查詢參數 | `execute(command, actor)` | `engagement_id, version, action, status`，附收據版強 ETag 和 `Idempotency-Replayed: true` 或 `false` |

- 僅接受一個 Authorization，拒絕重複或逗號合併的憑證及 `X-Tenant-Id`。依請求重新認證取得 Principal。逐案與逐動作權限來自 [VendorAccess.allowed](../../../../apps/api/src/modules/recovery/vendor_ports.py)，未提供、未明示允許、無角色、停用或非人員均拒絕。既有維運查原權不授予供應商治理權。
- [平台 HTTP 中介層](../../../../apps/api/src/longhao_platform/http.py) 產生當次 `X-Correlation-Id`，錯誤 Problem 使用同一 UUID，成功命令帶入歷程、稽核與 outbox。客端不能指定。適配器直接回應設 `Cache-Control: no-store`，平台亦套用至錯誤。掛載者須保留此中介層與 PlatformError 處理。
- 查案顯示現行目的、資料與存取範圍、合約版本、成本等合成目錄欄位。評估、核定目標和退出清單唯讀。核定後來源或評估改變會顯示 `review_required`，必須重新送件及異人核定。使用前重查資格，禁止用舊收據放行。

## 命令

每筆 POST 各帶一個 `If-Match` 與 `Idempotency-Key`。前者是雙引號包住的 1–18 位 ASCII 非負整數，不允許前導零。已知來源尚無 aggregate 時讀取版號為 0，首次送件使用 `"0"`。這是本提案對共享 IfMatch 只允許正數的差異，正式接回須另定案，不改共用格式。後者沿用平台 `[A-Za-z0-9._:-]{8,128}`。

本文為單一 `application/json` UTF-8 物件，上限 1024 bytes。重複鍵、額外欄位、缺欄、顯式 null 和錯誤型別均拒絕。完整物件交給核心 `_action` 在存取來源、讀回收據前檢查。摘要均為 64 個小寫十六進位字元，提案序號為 1–18 位十進位正整數，JSON 不接受布林、字串或浮點代替。

| action | 除 action 外的必填欄位 | 原始依據及結果 |
|---|---|---|
| `submit` | `scope_digest` | 取查案回傳的範圍摘要。伺服器重讀來源和五項條款，缺件為 `pending`，齊備為 `review` |
| `approve` | `revision, digest` | 取查案的 `target`。核定人須與送件人、評估人分離，符合原提案才為 `approved` |
| `begin_exit` | 無 | 核心為每個已核定版本的每個資料與存取項目建立獨立識別，轉 `exiting` 並停止取用資格 |
| `check_exit` | 無 | 僅以 `VendorReceipts.lookup(tenant_id, engagement_id, operation_id)` 查尚缺證明的既有操作。拒收客端操作號、撤權、停付或證明欄位 |

若 POST 回覆遺失，同人、同租戶用原鍵、原案、原版及相同本文查回收據。核心先重查權限與歸屬，重播後再次核對，回原版摘要且不重查退出回執。要取得更新觀察，重讀本案取得新 ETag，用新鍵送 `{"action":"check_exit"}`。逾時或查無回執記為 `unknown`。停付、失敗、待處理和未取得撤權證明均留在退出中。僅當資料已返還或刪除且所有存取已撤銷，各自有核實證明，才達 `exited`。路由不開通帳號、不撤權、不停付、不對外發送操作。

## 失敗、交易與接回

沿用 `m14.vendor_governance`、`vendor_engagement` 及 [InMemoryAtomicStore.execute](../../../../apps/api/src/longhao_platform/store.py)。命令成功一起提交狀態、歷程、收據、稽核與 outbox。事件提案 `operations.vendor_governance_changed` 只含 `action, status`。

| HTTP | 原因與寫入界線 |
|---|---|
| 400、401 | 不可信租戶標頭或未通過認證 |
| 403、404 | 未授權、自核或原件錯置。治理命令 403 只追加拒絕稽核。讀取拒絕不寫入。均不回傳原結果 |
| 409、412 | 同鍵異文、證明或狀態不符，或 CAS、來源及評估漂移。整筆拒絕，重讀現況 |
| 422、428 | 格式、動作欄位不符或缺少命令前提 |
| 500 | 現行事件目錄缺約時回 `EVENT_CONTRACT_NOT_REGISTERED`，整筆回滾。測試目錄只供隔離驗證 |

母卡須由維護者確認正式 API、事件、任職及逐案授權來源、條款和證明政策、資料保存、交易一致性及 RLS。掛載前須處理共用中介層只排除原 `/operations/recovery` 的限制，避免新 POST 觸發無關的合成 `world.tick()`。費用歸 UC-15，實際權限歸 UC-21-A，必要時轉 UC-21-D/E。詳見[驗證紀錄與缺口](../../../../tests/modules/recovery/ux5-vendor-http.md)。
