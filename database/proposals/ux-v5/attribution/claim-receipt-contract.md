# M11 認領收據查原契約提案

UX5-ATTRIBUTION-DEV-3 接回 [UX5-ATTRIBUTION](../../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) W01、UC-12-F 步驟 5、S12.4。供 integration、platform、data、UI steward 合作接線。**目前只有記憶體模組與行程內 HTTP 接收邊界可用（UX5-ATTRIBUTION-DEV-4，[實測紀錄](../../../../tests/modules/ownership_pool/ux5-claim-http.md)）；提案 GET 尚未登錄正式契約或 ROUTES，資料庫變更尚未實作。** [執行證據](../../../../tests/modules/ownership_pool/ux5-claim-receipts.md)

## 1　原認領的接收邊界

保留 [claim_pool_customer](../../../../api/openapi.yaml) 的 `POST /api/v1/ownership/pool-entries/{pool_entry_id}/claim`、`staffBearer`、sales 本人、`Idempotency-Key`、強 `If-Match` 和 `PoolClaimRequest` 三個欄位。201 仍回 `MaintenanceAssignment` 和指派 ETag。該 ETag 不能代替送出時的名單版本。

- **DEV-4 已實作**：[M11 router](../../../../apps/api/src/modules/ownership_pool/http.py) 的正式認領 POST 以串流單次讀取（上限 `CLAIM_BODY_MAX_BYTES`＝16 KiB，413）原 bytes，僅接受 `application/json`（可帶 UTF-8 charset，415）且無壓縮編碼（415），再由 controller 對同一份 bytes 解碼一次並傳入 `service.raw_body`；`request.json()` 認領路徑已移除。重複標頭以 `, ` 合併而失敗於嚴格檢查，`If-Match` 須符合 `^"[1-9][0-9]*"$`。以下為原提案敘述：endpoint_for 原只調 `request.json()`。請限制大小與媒體型別，僅接受未壓縮 UTF-8 JSON，於解析前讀取 `raw = await request.body()`。從同一份 bytes 解碼一次給 controller，將 `raw_body=raw` 沿 `handle → _dispatch → claim_pool_customer` 傳入。其他呼叫端若無原始位元組，保留 `None`。禁止從 JSON、欄位順序、客戶端自報摘要或重播內容重建原證。
- 對照 OpenAPI 要求 `If-Match` 完整符合 `^"[1-9][0-9]*"$`，拒絕重複 header 和非規範數字。現行 `_if_match` 只判正整數並轉 int，無法證明原 header 的字面格式。模組保存的是原 `expected_version`，回傳 `ifMatch` 為其規範強 ETag。
- [服務](../../../../apps/api/src/modules/ownership_pool/service.py) 對提供的 bytes 重驗 UTF-8、唯一欄名及解析值相符。矛盾或格式無效時拒絕，422 並保留拒絕稽核。無 bytes 的舊呼叫仍可認領，但該收據無法確認精確本文。歷史收據不回填。
- [既有冪等契約 §5.2](../../../../docs/09-api-events.md) 保持不變。鍵的範圍是 tenant、actor、operation、key。指紋仍為 `canonical_hash({"pool_entry_id": pool_entry_id, **body})`。同鍵同解析值即使換版本或排版仍重播，不能取代首筆證據。不同指紋仍為 409 `idempotency_conflict`。現有 POST 命中時在 `mutate` 的離職、CAS、限制重查前返回，未命中會寫入。禁止以 POST 查原。若要將版本或字節差異改為 409，或改變重播授權順序，須另由 steward 評估既有呼叫者、歷史鍵與雙版本相容性。

## 2　建議新增唯讀操作

`GET /api/v1/ownership/pool-entries/{pool_entry_id}/claim-receipt`，operationId `lookup_claim_receipt`。交由 steward 在 `api/build_contracts.py` 登錄，產生 OpenAPI、目錄與 RBAC，並接上 M11 的 ROUTES、controller、platform router 及 typed client。禁止 GET body、URL 帶鍵或原本文、共用快取、透過命令 bus 取號、miss fallback 或 worker tick。

| 輸入 | 來源與型別 | 對應模組參數 |
| --- | --- | --- |
| path `pool_entry_id` | 原名單 UUID | `pool_entry_id` |
| `X-Original-Customer-Id` | 原客戶 UUID | `customer_id` |
| `X-Original-Idempotency-Key` | 原鍵，沿用 8–128 字元、字元集 `[A-Za-z0-9._:-]` | `idempotency_key` |
| `X-Original-If-Match` | 原強 ETag，例如 `"7"`，僅比對原命令 | `expected_version=7` |
| `X-Original-Body-SHA256` | 原送出字串的 UTF-8 bytes 的 SHA-256，64 位小寫十六進位 | `raw_body_sha256` |
| `staffBearer` | 每次由 [plugin._context_resolver](../../../../apps/api/src/modules/ownership_pool/plugin.py) 及正式身分服務驗證 | `context`，不可採用查詢者自報的 tenant、actor、roles |

服務從同一個 repository.read 快照讀取本人、固定 operation 與鍵的既有收據，匹配原 entry、客戶、版本、本文 digest、指紋、201 及已完成結果。採保守授權，須仍具 staff sales 資格、未離職、該 entry 的認領人及目前有效指派均為本人、指派 ID 和來源符合原結果、即時限制查核明確放行。即使轉派後重新交給原業務，也不能由新指派讀取舊收據。正式接線須另驗當下 session、租戶、物件 scope、用途及撤權。不得只依前端 allowed_actions 或舊身分快照。

| HTTP | 回應與處理 |
| --- | --- |
| 200，已核實 | `{kind:"accepted", status:201, command, assignment}`。command 包含收據的 tenant_id、actor_id、operation、key、customer_id、pool_entry_id、version、ifMatch、dueAt、body。body 是原 bytes 解碼字串，保留順序、空白、跳脫及換行。assignment 取自原 response_value，allowed_actions 清空，commission_entitlement_granted 為 false。重讀原案取得當下操作權。 |
| 200，無法確認 | 僅 `{"kind":"unknown"}`。查無、未完成、缺證、非成功、摘要／版本／物件不符、跨 actor 或租戶、限制、已失去指派都不揭示收據存在性。此操作不查拒絕原因。 |
| 401／403 | 無可信身分、非 staff sales、撤權或離職。只回通用 problem，隱藏舊結果。 |
| 422／503 或連線逾時 | 輸入無效、權威服務無法確認或傳輸失敗。保留待確認，不把查詢錯誤當作原認領被拒。 |

所有回應 `Cache-Control: no-store`。限制讀取頻率，去識別安全紀錄只留查詢者的必要關聯、結果類別及時間。遮蔽鍵、原文、摘要、授權資訊及客戶識別，不產生認領稽核、outbox、成交或佣金。原 POST 被 409／412／422／428 拒絕時，現有流程可能只有拒絕稽核，查無收據不能推出拒絕或成功。

## 3　持久化與回退提案

[0001_domains.sql](../../../migrations/0001_domains.sql) 的 `core.idempotency_record` 以 `(tenant_id, actor_id, operation, idempotency_key)` 唯一，現有 `request_sha256 char(64)`、`response_status integer`、`redacted_response jsonb`、`completed_at/expires_at timestamptz` 無法保留完整原版與本文。

- 沿用同一列，建議新增 nullable `claim_pool_entry_id uuid`、`claim_expected_version integer`（正數）、`claim_body_ciphertext bytea`、`claim_key_version text`，密文封裝含 nonce、驗證標記，鑑別資料綁定 scope、物件、版本及 canonical hash。身分選項綁定見下一節。明文不得放入 jsonb、稽核或 outbox。保留可核對的原始 201 結果快照及其指派版本，禁止從目前 assignment 重造回應。保留期、密鑰政策及清除程序待核定。
- 同一 tenant 交易中鎖定鍵與名單，CAS 關閉原區間、新增指派、更新名單，連同 audit、outbox、原收據及證據一起提交。沿用 [RLS](../../../migrations/0002_isolation_indexes.sql) 與 [one_current_assignment](../../../migrations/0003_business_guards.sql)。以 production repository、正式 migration、非繞過 RLS 的角色驗證併發、錯租戶、斷線、失敗回滾、重啟及金鑰輪換。
- 舊列或無法解密、過期、缺少原證的列均保持不可確認。回退時先停止新查詢和畫面入口，保留既有冪等鍵與證據，禁止回退成自動重送。本卡無 migration，也沒有 PostgreSQL 或跨程序持久化驗收。

## 4　接回 S12.4

1. [CompanyPoolContent.claim](../../../../apps/admin/src/screens/operations.tsx) 每次產新鍵且 catch 後返回，[FetchM11Api.claimPoolCustomer](../../../../apps/admin/src/features/ownership_pool/api.ts) 會 JSON.stringify。替換所有 `/ownership/pool`（含 `?customer=`）認領入口，統一經 [createClaimRecovery](../../../../apps/admin/src/features/ownership_pool/claimRecovery.ts) 的 inspect、submit、recover。只在明確 submit 送原鍵、原 ETag 與已保存的字串一次，不再重新序列化。保留 [PoolRow](../../../../apps/admin/src/features/ownership_pool/CompanyPoolWorkbench.tsx) 的送出中鎖和台北時間期限。
2. 現有 `ClaimCommand.identityKey` 是前端身分選項，M11 ActorContext 並無對應權威欄位。本輪回傳的 command 尚缺此欄，無法直接通過 `resultFor`。平台須由可信工作階段解析穩定選項，在原收據同列保存並於查原時重驗及回傳。無法證明時維持未知，禁止從 lookup 輸入、別名或本機選單貼回。送出前、查詢前後均重驗身分與物件；撤權、切換或晚回時不得揭露或清除他人資料。
3. 前端保存依租戶、actor、身分選項及 entry 隔離，跨分頁原子 compareAndSet 並寫後讀回。未知時保留原期限和版本、停用另送，名單消失仍可查原。只有 recover 走上述 GET。確認後刷新原案。明確競爭保留草稿、重讀比較並需本人再確認。保存失敗停止操作。正式 session、儲存期限、損毀處理、瀏覽器、稽核及 E2E-03／06 留在母卡。

## 5　DEV-4 接收邊界與隔離 GET 狀態

- 已實作：正式 POST 單次原始本文、媒體型別、編碼、大小、重複／非規範標頭檢查，拒絕發生於服務呼叫前（無拒絕稽核，亦無任何狀態變化）。`M11Controller` 的 `lookup_claim_receipt` 薄轉接（強 ETag、小寫 SHA-256、鍵字元集、UUID 檢查，`Cache-Control: no-store`），透過 `create_proposed_claim_receipt_router` 於隔離 router 驗證。
- 未做：該 GET **不在** `ROUTES`、`create_fastapi_router`、OpenAPI 或 RBAC 目錄，共享 App 無法查原；須契約 steward 發布。
- 未涵蓋：正式契約登錄、可信 `identityKey`（回應不含此欄，不由客戶端補造）、畫面、PostgreSQL／持久化、速率限制與去識別安全紀錄。

## 退修一補充（DEV-4）

claim POST 在服務前要求 `Idempotency-Key`（缺／空 422）與 `If-Match`（缺 428），媒體型別 charset 僅接受裸 `utf-8` 或成對引號；本文拒絕 `NaN`／`Infinity` 與孤立代理字元跳脫；強 ETag 不另設位數上限（符合正式 pattern 者可解析即照原語義；超出整數轉換上限的 4301 位回 422）；巢狀超過 32 層回 422；Content-Length 以去前導零後比較，超限 413。提案 GET 禁止任何本文與 URL query（422，`no-store`）。大小寫變體的重複標頭保留為重複而被拒。
