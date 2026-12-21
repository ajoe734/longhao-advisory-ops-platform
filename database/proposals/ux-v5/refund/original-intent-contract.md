# UX5-REFUND-DEV-2｜初次送核的原意圖查詢提案

交 API、RBAC 與資料 steward 審核。G20-07，UX5-REFUND-W01／W03，消費者為財會退款製單頁。M14 已在本庫的 FastAPI 組裝掛載這項相容擴充。共用 OpenAPI、generator、catalog、fixtures、RBAC、migration 尚未晉升。測試見 [HTTP](../../../../tests/modules/refund/test_refund_intent.py) 和 [實際操作](../../../../tests/modules/refund/ux5-refund-original-intent.test.mjs)。

## 申請與回執

以下路徑以 `/api/v1` 為根。既有 `FinancePaymentTrace`、`FinanceRefundPreview`、`RefundCreate`、`Refund` 和 `RefundPage` 的 JSON 形狀維持原契約。未使用新標頭的既有申請繼續支援，包括客服申請。新查回僅供從原付款製單的 `staff` 且持有 `finance_operator` 者使用。每次都由平台驗證身分、當下角色與租戶。查詢不授予核決或出款權。

| operationId 及 HTTP | 變更 |
| --- | --- |
| `get_payment_trace` GET `/finance/payments/{payment_id}/trace` | 已授權製單人取得 `X-Refund-Intent-Scope`。它是 M14 對操作名、已驗證的租戶、actor 與原款 UUID 計算的 SHA-256，只用來分隔瀏覽器紀錄。 |
| `preview_refund` POST `/finance/refunds/preview` | 選填 `X-Refund-Intent-Key`，與試算的 `Idempotency-Key` 分開。提供時原稿不帶 `preview_sha256`，理由及政策各 1–80 字元。M14 在試算交易保留該鍵的完整命令，回覆 scope 及 `X-Refund-Intent-SHA256`。再試算可另備稿。此時尚無待核案、餘額占用或出款。 |
| `request_refund` POST `/finance/refunds` | 已保留的鍵以該鍵作 `Idempotency-Key`，必帶原 `X-Refund-Intent-SHA256` 及精確本文。授權和原文比對先於重播。成功 201，回 scope、摘要及既有 `Idempotency-Replayed`。同鍵改文拒絕，其他人不能改寫同租戶鍵的退款索引。 |
| 新增 `get_refund_intent` GET `/finance/payments/{payment_id}/refund-intent` | 必帶原 `X-Refund-Intent-Key` 與 `X-Refund-Intent-SHA256`。受權後先按租戶與鍵定位，再核 actor、付款與原文摘要。只讀業務狀態，記 `m14.get_refund_intent` 稽核。平台回覆 `Cache-Control: no-store`。請求鍵、本文與證據不放 URL 或列入清單。 |

鍵沿用 `^[A-Za-z0-9._:-]{8,128}$`。摘要為 64 位小寫十六進位。前端以 JSON.stringify 將原試算物件依送出欄序加上最後一欄 `preview_sha256`，UTF-8、無額外空白、金額為字串。M14 保存相同序列化及其摘要。既有命令收據的 `request_sha256` 仍為 canonical_hash，兩種摘要各自驗證。試算摘要納入原契約、付款、發票、餘額、分配及政策版本。原申請證據與理由由精確本文一併綁定。

## 查回回覆與失敗處理

200 共通欄位為 `scope`、`key`、`sha256`、`original_payment_id`、`preview_sha256`、`requested_amount: Money` 及 `status`。

| status | 附加欄位及操作 |
| --- | --- |
| `accepted` | `refund: Refund` 為原 ID 目前版本。需有已消耗的意圖、一致的原命令 201 收據及退款索引，逐項比對製單人、原付款、金額幣別、客戶、契約、分配、試算版、政策、證據及理由。可開原案，即使事後已退回或核准。 |
| `retry_allowed` | `body: string` 為原命令。交易鎖內明確存在尚未消耗的 `prepared` 保留紀錄，且沒有同鍵收據及退款索引才回此值。顯示原試算供人核對，明按恢復才可原鍵原文送核。晚到的原 POST 與恢復共用單一原子消耗點。 |
| `returned` | `code: string` 來自原失敗收據，原保留紀錄已封存，無受理案。例為 `refund_preview_stale`。保留當頁輸入，重驗新試算後由人員再次決定。 |
| `unknown` | 收據、意圖或實體不一致，例如已消耗且收據到期。只能查原件。 |

未認證 401、缺製單權 403、缺鍵或格式不符 422。無此意圖、異人、跨租戶、異款或異摘要均以相同 404 回覆，無案號、本文、金額或重試權。查詢失聯、404、拒絕及單獨收到 POST 衝突均不能解除待查。核准後的 provider key、回調、原單查詢及會計沖回沿原流程。

## 儲存與上線邊界

- 瀏覽器在第一次送核前，以 scope 分隔 localStorage 的鍵、兩個摘要與送出時間。既不存本文、付款 ID、證據、身分憑證，也不信任本機資料作授權。儲存不可用或毀損時停止送核。同一瀏覽器保留此紀錄可重掛或重新登入查回。清除站台資料或在另一裝置操作不具備這個定位資訊。
- 現有 `0001_domains.sql` 的 `finance.refund` 為 `UNIQUE (tenant_id, idempotency_key)`，命令收據則依租戶、actor、operation 與鍵唯一。M14 的 `StoreState.refund_intents` 目前跟隨 `InMemoryRepository.atomic`，沒有正式 DB migration。合成程序重啟後讀不到保留紀錄時維持待查。
- 建議資料 steward 在 finance schema 以租戶＋送核鍵唯一，保存製單人、原款 FK、精確 UTF-8 本文、摘要、試算版本、狀態、建立及消耗時間、收據關聯。須有 tenant RLS、機敏原文保護與經核定的保存／清理期限。保留與試算收據同交易，消耗時鎖該列，連同申請、收據、稽核與適用事件一併提交。舊資料缺原文證據時不可按金額、清單次序或時間回填。
- 晉升需同步共享 API 與 RBAC 中的固定角色、標頭、回覆聯集、範例與拒絕案例。另須以正式 schema 實跑同鍵競爭、跨租戶與程序重啟，並確認機敏回覆及標頭不進代理快取或記錄。正式退款政策、出款回執及供應商復原另驗。
