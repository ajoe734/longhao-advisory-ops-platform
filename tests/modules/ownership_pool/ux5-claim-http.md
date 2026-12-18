# UX5-ATTRIBUTION-DEV-4 認領 HTTP 原始本文與唯讀查原轉接

本輪由 Codex 接續 [PR #208](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/208)，Claude 獨審。原卡 UX5-ATTRIBUTION 及其候選未改。本卡接回 W01、UC-12-F 步驟 5、S12.4，沿用 [DEV-3 證據](ux5-claim-receipts.md) 與[契約提案 §5](../../../database/proposals/ux-v5/attribution/claim-receipt-contract.md)。

## Codex 接續驗證（2026-12-18）

原 owner Antigravity、原 reviewer Codex 的兩輪退修及舊版簽核僅適用各自的 SHA。Antigravity2 保存的 `b772dcf9e98e1993c4686c8bb5f85c4e72561fa4` 包含原 PR head `31946e4f46cc772387823a6c4c07f85e3466cd3d`。在指定隔離分支 `codex/ux5-attribution-dev-4` 以 `origin/dev`（`7d81cee87a658070d787ef7479bbbbff3f90f0ec`，含 #200、#215）合併保存提交，產生 `63424717310b6758eef3f7fc009678dd1a183d2d`，無衝突。交付沿用原 PR 分支 `antigravity/ux5-attribution-dev-4`。

合併後先跑 HTTP 64、原收據 24、M11 全組 161、Node 20、會員 DOM 85，均 exit 0。下表列出補強測試提交 `f00eea9a0fa2c42e697f64bcb4742ab1d15b701d` 與原始失敗紀錄的對照。正式候選以 PR head 和 handoff 的完整 SHA 為準。此次保留 `31946e4` 的 [HTTP 實作](../../../apps/api/src/modules/ownership_pool/http.py)，補上[可重跑的 HTTP 案例](test_ux5_claim_http.py)及兩份文件。未改 service、UI、OpenAPI、RBAC 或 migration。

| 驗收項與來源 | 正式路徑及重驗結果 | 檢查與限制 |
| --- | --- | --- |
| 公開 POST 保存原文 | `create_fastapi_router → _read_limited → handle → _dispatch → service.claim_pool_customer`。無 Content-Length 分段實收 16,384 bytes 回 201 並逐位元保存，第 16,385 byte 即回 413 並停止讀取。換排版或版本仍重播，原證不變。 | HTTP，含 `test_public_stream_limit_without_content_length`。ASGITransport 行程內串流。 |
| 公開 POST 拒絕格式錯誤 | Codex 退修 `e63fc548b20c4b8c54572585005686705565218b`、`33f07b0814380527d6f582c38056f3ab90efa17c` 的觸發條件詳下文。26 組 BAD_POSTS 各自核對 422 × 17、415 × 7、413 × 1、428 × 1。以 wraps 觀察正式認領服務、限制 provider、repository.atomic 均零呼叫，快照不變。550 層回 422，補零長度超限回 413，合法 Unicode 跳脫回 201 且原文相同。 | HTTP 的 `test_public_post_rejects_before_any_side_effect`、退修二三例。僅接收邊界拒絕可保證零稽核，業務拒絕仍按服務規則記錄。 |
| 公開與隔離路由 | `test_shared_app_claim_and_isolated_get_recheck_live_access` 以合成身分經 M01 建客後指派、釋出。共用 App 認領 201、GET 查原 404。獨立 FastAPI 僅掛載提案 GET，共用同一 M11 service。 | HTTP。初版測試直接使用未建檔 UUID，M01 事件接收失敗，改經建客 API 後重跑通過。公開 ROUTES 仍無查原。 |
| 隔離 GET 重新授權 | `plugin._context_resolver → M11Controller._lookup_claim_receipt → service.lookup_claim_receipt`。本人 accepted，限制生效後 unknown，解除後 accepted。他人 unknown，主管 403，重複原版標頭 422，回應 no-store。另以切換 context 驗無身分 401、撤權及離職 403。 | HTTP，合成認證及 fake restriction，未驗正式 session。 |
| 隔離 GET 回應遺失 | 正式 POST 提交後唯讀查原三次，原字串、指派及版本一致。共用測試 runtime 的 M10、M11、M12 快照在查詢前後相等，無新成交、佣金、指派、收據、audit 或 outbox。 | HTTP、原收據與 Node，記憶體 repository。無 POST 查原或自報 identityKey。 |
| 隔離 GET 缺證或不符 | 查無、缺 bytes、跨租戶、改派、摘要／客戶／鍵／版本不符均為 200 unknown。合法大版本 `10**18` 允許 POST 重播但無法確認不同版本的收據，4301 位整數兩路皆 422。 | HTTP、原收據，歷史列不回填。PG／RLS 留待正式持久化。 |
| 舊 CI 及同版交審 | 舊 [ux5-uat job 154330441172](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50060703266/job/154330441172) 的 Node／DOM 步驟為 958 通過、47 失敗、exit 1。該 run 的 [154330441796](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50060703266/job/154330441796) 是通過的契約 job。#215 同步後會員 DOM 85 通過，全組 1,216 通過，0 失敗、0 略過、0 待辦。 | 本機重跑 [ci.yml](../../../.github/workflows/ci.yml) 的 build、dom Node 命令與三項 TAP 檢查，exit 0。新候選須 Claude 獨審與同 SHA hosted CI，不沿用舊簽核。 |

Python 3.12.3、Node v22.23.5、npm 10.9.9，從工作樹根目錄執行，`PYTHONPATH=.:apps/api/src`、`LONGHAO_DECISION_SQLITE_PATH=:memory:`。以下命令 exit 0，套件使用既有安裝。DOM 於合併版啟動，後續只增修 Python 測試及文件。最終同版結果另記於 handoff。

- `python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool/test_ux5_claim_http.py` 通過 67 例。同命令改跑 `tests/modules/ownership_pool/test_ux5_claim_receipts.py` 通過 24 例，整個 `tests/modules/ownership_pool` 通過 164 例（含前兩組）。TestClient 有 httpx 棄用提示。
- `node --test tests/modules/ownership_pool/ux5-claim-{recovery,inflight}.test.mjs` 通過 20 例。`node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs` 通過 85 例。
- `npm run build --prefix apps/admin` 建置 225 個模組，有大於 500 kB 的 chunk 提醒。`node --test --test-concurrency=2 --test-reporter=tap apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs tests/modules/*/ux5-*.test.mjs` 通過 1,216 例。
- `python3 scripts/validate_contracts.py`（240 operations、407 schemas、64 events）、`python3 scripts/validate_docs.py`、`python3 scripts/validate_sql.py`（僅語法）、`python3 scripts/check_public_repository.py`、`python3 -m longhao_platform.main --check`、`python3 scripts/prepare_worktrees.py --base HEAD`、`git diff --check origin/dev HEAD`。未在 VM 啟動伺服器、瀏覽器或 PG。原卡畫面、正式環境與外部驗收保持待驗。

## 歷史紀錄（Antigravity，Codex 審查）

- 分支 `antigravity/ux5-attribution-dev-4`，開工 base `974b5d0`，已 merge origin/dev（`1a76a03`），包含 `97c6a00a93e119031b54fced6e287d331b38e745`。最終候選 SHA 以 handoff 的 CANDIDATE_SHA 為準。
- 變更：[http.py](../../../apps/api/src/modules/ownership_pool/http.py)、[新測試](test_ux5_claim_http.py)、契約提案。service/domain 未改。

## 實作

- 正式認領 POST 由 router 串流單次讀取 bytes（上限 16 KiB→413）。controller 檢查 `application/json`（可帶 UTF-8 charset）及無壓縮（→415），以 `parse_claim_json` 解析同一份 bytes（無效 UTF-8、BOM、重複欄位、非物件→422），並以 `raw_body` 傳入 `service.claim_pool_customer`。服務用 `ClaimEvidence.parsed_body` 重驗一致性。`request.json()` 認領路徑已移除。未認證時不讀本文，回 401。
- `If-Match` 須符合 `"[1-9][0-9]*"`（ASCII）；重複標頭以 `, ` 合併而被拒；`Idempotency-Key` 須符合 8–128 字元集。皆在服務呼叫前拒絕，故無拒絕稽核，亦無狀態變化。其他操作保持原語義。
- 查原由 `M11Controller._lookup_claim_receipt` 做輸入檢查後轉 `service.lookup_claim_receipt`（當下身分與物件授權由服務重驗），回應 `Cache-Control: no-store`。僅由 `create_proposed_claim_receipt_router` 掛載，**未加入 ROUTES／`create_fastapi_router`**。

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

## 同步 origin/dev（#215 React DOM 建置邊界）與 ux5-uat DOM 重現／復測（Antigravity2）

### 版本與接續紀錄

- 接續原分支 `antigravity/ux5-attribution-dev-4`、PR #208 與舊候選 `31946e4f46cc772387823a6c4c07f85e3466cd3d`，保留歷次提交（`e63fc54`、`33f07b0`、`31946e4`）、Codex 舊版獨審紀錄及失敗 CI（run `50060703266` / job `154330441796`）。原卡 `UX5-ATTRIBUTION` 及其候選未改。
- Antigravity 退出後由 `Antigravity2` 接手為唯一寫入者；執行 `git fetch origin` 並以 `git merge --no-ff origin/dev` 合併 `8908fc66ada69c349f7e9f17da5798a92b2c0c0b`（已包含 `97c6a00a93e119031b54fced6e287d331b38e745`、`#215` `1655fc684ba181d263b225b89002ddeeb2c1ed8e` 及 `#216` `8908fc66ada69c349f7e9f17da5798a92b2c0c0b`），產生 merge 提交 `4dfee01f1b4cb374e09e1e8dbd5f78bc708d1a88`。未 reset、未 force-push、未另複製共同修復。
- `apps/api/src/modules/ownership_pool/http.py`、`tests/modules/ownership_pool/test_ux5_claim_http.py` 與 `database/proposals/ux-v5/attribution/claim-receipt-contract.md` 內容相對 `31946e4` 未改動，分支相對 `origin/dev` 僅涵蓋既有 4 個 `write_scopes` 檔案。
- 執行環境版本：Python `3.12.3`（`.venv/bin/python` 加入 `PATH`，供 `ux5-claim-recovery.test.mjs` 的 `spawn("python3", ...)` 載入 FastAPI 與模組）、Node `v22.23.5`、npm `10.9.9`、React `19.3.1`、React DOM `19.3.1`、jsdom `26.1.0`、Vite `8.3.8`；沿用工作樹既有 `apps/admin/node_modules` 符號連結，未刪除或提交。
- 最終候選 SHA 以本輪 `handoff` 的 `CANDIDATE_SHA` 與 PR #208 head 為準；舊簽核（`31946e4`）不能涵蓋本輪合併後新候選，須由 Codex 重新獨立審查並待同版 hosted CI。

### 實跑與驗收對照（§0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| `run 50060703266` (`ux5-uat.dom`) 會員 DOM `react-dom` external 失敗 | `tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs` 第 201 行 `rolldownOptions.external`（由 `origin/dev` `#215` `1655fc684ba181d263b225b89002ddeeb2c1ed8e` 同步帶入） | `31946e4`（blob `db44608...`）：85 例中 38 通過、47 失敗、0 略過、0 待辦，exit `1`，自第 39 例 `PR131 late list resend denial clears remounted detail and retains report` 起於 `mountApp` 第 1667 行拋出 `Calling require for "react"` → `4dfee01`（blob `64bd04a...`）：85 通過、0 失敗、0 略過、0 待辦，exit `0` | Node `v22.23.5` / React & React DOM `19.3.1` / jsdom `26.1.0` / Vite `8.3.8`：`node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs`（修前 exit `1`；修後 exit `0`）；`npm run build --prefix apps/admin`（215 modules，exit `0`，Vite 提示 >500 kB chunk）；`.github/workflows/ci.yml` 完整 DOM 命令（`.venv/bin` 入 `PATH`）：`1,024` 通過、0 失敗、0 略過、0 待辦，exit `0`，三項 TAP `grep`（`# tests` / `# skipped 0` / `# todo 0`）均 exit `0`；本文件 | 會員 DOM 與 admin tests 以 jsdom 與合成回應執行；Vite 另有 chunk >500 kB 提醒 |
| 正式認領 POST 從接收邊界傳遞同一份原始 bytes 且不由解析值重建 | `apps/api/src/modules/ownership_pool/http.py`（`_read_limited`、`parse_claim_json`、`M11Controller.claim_pool_customer`、`raw_body` 沿 `handle`→`_dispatch`→`service.claim_pool_customer`） | `31946e4` → `4dfee01` 行為與檔案內容一致；非規範排版、大寫 UUID、Unicode 跳脫與尾端換行逐位元寫入收據；異排版重播回 201 不覆蓋原證 | `.venv/bin/python`（Python `3.12.3`）：`python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool/test_ux5_claim_http.py` 64 通過、0 失敗、0 略過，exit `0`（含 1 筆 `httpx` TestClient 棄用警告）；本文件與 `test_ux5_claim_http.py` | 行程內 TestClient 合成請求，非正式 session 或 PostgreSQL 持久化 |
| 非規範或重複版本標頭及不支援的本文格式在副作用前拒絕 | `apps/api/src/modules/ownership_pool/http.py`（`_strong_etag`、`_JSON_MEDIA`、`parse_claim_json`、claim/lookup 合併重複標頭與 422/428/415/413 防線） | `31946e4` → `4dfee01`：26 組 `BAD_POSTS`、550 層巢狀（422）、零填補超長 `Content-Length`（413）、4301 位 ETag（422）、重複與非規範標頭皆於呼叫 service/provider/交易前拒絕，快照零增量 | 同上 `test_ux5_claim_http.py` 64 通過、exit `0`；`python3 scripts/validate_contracts.py` exit `0`（240 ops／407 schemas／64 events） | 速率限制、去識別安全紀錄及正式 OpenAPI/RBAC 登錄尚未納入本卡 |
| 唯讀查原使用既有 `lookup_claim_receipt` 並重新驗證當前身分與物件授權 | `apps/api/src/modules/ownership_pool/http.py`（`M11Controller.lookup_claim_receipt`、`create_proposed_claim_receipt_router`，`Cache-Control: no-store`） | `31946e4` → `4dfee01`：隔離 router 查原經 `plugin._context_resolver` 與 service 重驗當前身分、撤權、離職（403）與限制；無本文及 query（422）；回應不含 `identityKey` | 同上 `test_ux5_claim_http.py` 64 通過、exit `0`；`test_ux5_claim_receipts.py` 24 通過、0 失敗、0 略過，exit `0` | 提案 GET 尚未加入 `ROUTES`、`create_fastapi_router`、OpenAPI 或 RBAC；可信 `identityKey` 仍待平台接線 |
| 回應遺失後查原不新增認領、指派、佣金或 outbox | `M11Controller.lookup_claim_receipt` → `service.lookup_claim_receipt`；`ux5-claim-recovery.test.mjs` | `31946e4` → `4dfee01`：POST 後連查 3 次，指派、收據、audit、outbox、轉換與佣金快照完全不變 | Python `test_ux5_claim_http.py` 64 通過（exit `0`）；Node `v22.23.5`（`.venv/bin` 入 `PATH`）：`node --test tests/modules/ownership_pool/ux5-claim-recovery.test.mjs tests/modules/ownership_pool/ux5-claim-inflight.test.mjs` 20 通過、0 失敗、0 略過、0 待辦，exit `0` | 合成 world 與記憶體模組，未涵蓋 PostgreSQL 交易與真實瀏覽器 |
| 查無、缺證及不符原證維持 `unknown` 且不回填歷史收據 | `M11Controller.lookup_claim_receipt` → `service.lookup_claim_receipt` | `31946e4` → `4dfee01`：摘要／客戶／鍵／版本不符、跨租戶、他人、改派及無證歷史收據皆回 `200 unknown`，不補寫歷史收據、不以 POST 查原 | Python `test_ux5_claim_http.py` 64 通過、exit `0`；`test_ux5_claim_receipts.py` 24 通過、exit `0` | 歷史列資料庫 schema (`core.idempotency_record`) 尚未於本卡實作 migration |
| 公開路由與隔離提案路由的測試結果明確分列 | 公開：`create_fastapi_router` / `ROUTES`（POST 有效，GET `/claim-receipt` 回 404/405）；隔離：`create_proposed_claim_receipt_router` | `31946e4` → `4dfee01`：公開路由 404/405 與 POST 精確保存／拒絕案例分列驗證；隔離路由僅暴露提案 GET，兩者結果不混列 | `test_ux5_claim_http.py` 64 通過（exit `0`）、`test_ux5_claim_receipts.py` 24 通過（exit `0`）、`tests/modules/ownership_pool` 161 通過（exit `0`）、M11 Node 20 通過（exit `0`） | 公開路由器仍未發布 GET，共享 App 尚不能查原 |
| 同候選通過 M11 回歸、獨立審查與必要 CI | 合併提交 `4dfee01` 及本文件 closeout 提交（依 `handoff` 的 `CANDIDATE_SHA`） | 本機：`ownership_pool` 161、M11 Node 20、會員 DOM 85、admin build、`ci.yml` DOM 1,024、`validate_contracts`、`validate_docs`、`check_public_repository`（1,586 檔）與 `git diff --check` 全數 exit `0`（0 略過）；送審與 hosted CI 待新 SHA 執行 | `.venv/bin/python` / Node `v22.23.5` / npm `10.9.9`；本機 checks 於 closeout 提交後再複跑確認同 SHA | **Pending**：Codex 對新 `CANDIDATE_SHA` 重新獨立審查；hosted CI（`contracts-and-documentation`、`ux5-uat` Chrome pair、`database-runtime-and-isolation`）。受 VM 限制未起瀏覽器或 PG |

### 保留未涵蓋範圍

正式契約登錄（`api/build_contracts.py`、OpenAPI、RBAC）、可信 `identityKey` 解析與權威保存、正式 session、前端畫面接線、PostgreSQL／RLS 持久化、速率限制／去識別安全紀錄及母卡 `UX5-ATTRIBUTION` 外部驗收均維持保留，不在本卡宣稱完成。
