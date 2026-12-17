# UX5-ATTRIBUTION-DEV-4 認領 HTTP 原始本文與唯讀查原轉接

Owner Antigravity，審查 Codex（須依原生規則核對作者與角色獨立性，不沿用 DEV-3 簽核）。原卡 UX5-ATTRIBUTION 及其候選未改。接回 [DEV-3 證據](ux5-claim-receipts.md) 與[契約提案 §5](../../../database/proposals/ux-v5/attribution/claim-receipt-contract.md)。

## 版本

- 分支 `antigravity/ux5-attribution-dev-4`，開工 base `974b5d0`，已 merge origin/dev（`1a76a03`），包含 `97c6a00a93e119031b54fced6e287d331b38e745`。最終候選 SHA 以 handoff 的 CANDIDATE_SHA 為準。
- 變更：[http.py](../../../apps/api/src/modules/ownership_pool/http.py)、[新測試](test_ux5_claim_http.py)、契約提案。service/domain 未改。

## 實作

- 正式認領 POST：router 串流單次讀取 bytes（上限 16 KiB→413）；controller 檢查 `application/json`（可帶 UTF-8 charset）及無壓縮（→415）；以 `ClaimEvidence.parsed_body` 解析同一份 bytes（無效 UTF-8、BOM、重複欄位、非物件→422），並以 `raw_body` 傳入 `service.claim_pool_customer`。`request.json()` 認領路徑已移除，無第二條解析路徑。未認證時不讀本文，回 401。
- `If-Match` 須符合 `"[1-9][0-9]*"`（ASCII）；重複標頭以 `, ` 合併而被拒；`Idempotency-Key` 須符合 8–128 字元集。皆在服務呼叫前拒絕，故無拒絕稽核，亦無狀態變化。其他操作保持原語義。
- 查原：`M11Controller` operation `lookup_claim_receipt`，只做輸入檢查後轉 `service.lookup_claim_receipt`（當下身分與物件授權由服務重驗）；回應 `Cache-Control: no-store`。僅由 `create_proposed_claim_receipt_router` 掛載，**未加入 ROUTES／`create_fastapi_router`**。

## 實測（Python 3.12.3，repo 根目錄，行程內 TestClient）

| 命令 | 結果 |
| --- | --- |
| `python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool/test_ux5_claim_http.py` | 42 通過 |
| 同上 `test_ux5_claim_receipts.py`（原 24 例） | 24 通過 |
| 同上 `tests/modules/ownership_pool` | 139 通過 |
| `node --test ux5-claim-recovery.test.mjs ux5-claim-inflight.test.mjs` | 20 通過、0 失敗 |
| `git diff --check` | 無空白錯誤 |

### 公開路由（正式 router）

精確 bytes（非規範排版、大寫 UUID、尾端換行）原樣入收據；重播以他種排版不覆蓋原證；ROUTES 與 OpenAPI 不含 `/claim-receipt`，GET 回 404/405；18 種拒絕案例（重複 If-Match／Idempotency-Key、前導零／弱／無引號／0 的 ETag、text/plain、表單、缺媒體型別、latin-1、gzip、超大、無效 UTF-8、BOM、重複欄位、陣列、空本文）全數 413/415/422 且整份快照不變；Unicode 數字 ETag 於 controller 層驗證 422；未認證 401。

### 隔離提案 router（GET）

僅暴露單一 GET。遺失回應：POST 後重複查原 3 次，快照完全不變（指派、收據、稽核、outbox 無增量，無佣金）；body 為原字串、`allowed_actions` 為空、無 `identityKey`。摘要／客戶／鍵／版本不符→`unknown`；輸入格式無效或重複標頭→422；跨租戶、他人→`unknown`；無身分 401、撤銷 sales 或非 sales 403；離職 403 且不洩漏；改派→`unknown`；無證歷史收據→`unknown` 且不回填。所有查詢後快照相等。

## 尚未涵蓋

正式契約登錄（api/build_contracts.py、OpenAPI、RBAC）、可信 identityKey（不由客戶端補造）、畫面接線、PostgreSQL／持久化、速率限制與去識別安全紀錄、正式 session。提案 GET 未經 steward 發布前，共享 App 不能查原。

## 退修一（Codex 首輪，REVIEWED_SHA e63fc54）修正

修正前 e63fc54 → 本輪候選（以 handoff CANDIDATE_SHA 為準）。provider／儲存狀態：以下拒絕案例皆在服務前回應，provider 零呼叫，快照（指派、收據、audit、outbox）零增量。

1. 媒體型別 `_JSON_MEDIA` 改為 `charset=(utf-8|"utf-8")` 成對引號，單端引號 415；合法裸值／成對引號 201。本文由 `parse_claim_json` 單一路徑解析：拒絕 `NaN`／`Infinity`、非有限浮點、單一跳脫 `"\ud800"`（遞迴檢查鍵與值），合法跳脫與原 bytes 保留。
2. 標頭：claim POST 缺／空 `Idempotency-Key`→422、缺 `If-Match`→428（含重播），皆無 audit；強 ETag 4301 位→422（退修二已移除 18 位上限）（POST 與 GET 查原）；controller 對 claim／lookup 保留大小寫變體重複（合併後嚴格檢查失敗）。
3. 隔離 GET 於查原前拒絕任何本文與 URL query（422，`no-store`），合法 GET 仍唯讀、未登錄 ROUTES。
4. 合併標頭僅限 claim／lookup；其他操作回到 `dict(request.headers)`，company-pool 重複 `X-Correlation-Id` 不再 422。
5. 校正：BAD_POSTS 現 26 組；SALES_A 全數字無大小寫差異；Node 命令 `node --test tests/modules/ownership_pool/ux5-claim-{recovery,inflight}.test.mjs`。

驗證（Python 3.12.3）：`python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool` 158 通過（修正前 139）。

## 退修二（Codex 第二輪，REVIEWED_SHA 33f07b0）修正

舊統計（33f07b0）：http 61、receipts 24、M11 158。新版（本輪候選，以 handoff CANDIDATE_SHA 為準）：http 64、receipts 24、M11 161，Node recovery／inflight 20 通過，`validate_contracts.py` exit 0。

1. `parse_claim_json`：`_valid_text` 改為迭代並限制巢狀 32 層；550 層陣列取代 `"pool_claim"` 的 1232 bytes 本文回 422（原 500）；合法 `\u00e9` 跳脫仍保留。
2. `_read_limited`：宣告長度去前導零後比較（`"16385".zfill(4301)`→413，原 500）；分段實際長度檢查保留。
3. `_strong_etag`：移除 18 位上限，`10**18` 的 POST 重播 201、GET 查原 200 unknown（與 service 一致）；`int()` 轉換失敗（4301 位）以 ValidationError 回 422。
以上案例皆使用 `raise_server_exceptions=False`，快照零增量、provider 零呼叫。新增測試：`test_deep_nesting_is_422_with_zero_increment`、`test_zero_padded_content_length_is_413_not_500`、`test_large_valid_etag_replays_and_lookup_unknown_without_500`。
