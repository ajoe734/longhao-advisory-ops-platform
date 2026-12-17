# UX5-ATTRIBUTION-DEV-3 認領原命令證據與授權查原

Owner Codex，指定獨審 Antigravity2。接回 [UX5-ATTRIBUTION 工作包](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) W01、UC-12-F 步驟 5、E03–E05、[S12.4](../../../docs/ux-v5/text/S12_4.txt)。[上一輪畫面恢復核心](ux5-claim-recovery.md) 的 lookup 現有模組端實作。**正式 HTTP、畫面、身分選項綁定和持久化仍待接線，產品恢復未驗收。**

## 版本與修改位置

- 前案 [#177](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/177) 候選 `666a4ba648d1249465d7b26fc87ff1df1b8f2a02`，合併暨指定查核基準 `1ab37502aae4ffcc0a9be3df65ec18fbb2e78695`。本卡未改母卡或其既有候選。
- 隔離分支 `codex/ux5-attribution-dev-3`，開工無同名遠端、PR 或其他進行中寫入者。由 `be27042b466311d7bdb3e828ed37c7877d50f4d5` 快轉至同步後 base `0a05fdb87438867772d53aba2230ebf1a330bd15`。指定基準至此 base 的 M11 API 及測試無差異。
- 程式與測試 head `d9b173af94bd20398a5e030147b28b576dfc86f5`。後續只補本表和[契約提案](../../../database/proposals/ux-v5/attribution/claim-receipt-contract.md)。最終完整候選 SHA 由 PR head 與本卡 handoff 的 CANDIDATE_SHA 鎖定。交審前在最終候選重跑 B–F，結果隨 handoff 記錄。
- [domain.py](../../../apps/api/src/modules/ownership_pool/domain.py) 的 `IdempotencyReceipt.claim_evidence` 可空，`ClaimEvidence` 保留原 entry、expected_version 和接收時的 bytes。未取得 bytes 時 raw_body 為 None，未製造精確證據。[service.py](../../../apps/api/src/modules/ownership_pool/service.py) 的 `claim_pool_customer` 在接收時驗證、`_run_command` 在原交易首次寫入。重播不覆蓋。
- [repository.py](../../../apps/api/src/modules/ownership_pool/repository.py) 的 `StoreState.claim_receipt` 只取同租戶本人、固定操作與鍵，另驗列內綁定。服務的 `lookup_claim_receipt` 與 `_can_read_claim` 在同一個 read 快照驗證授權及原件。[新增測試](test_ux5_claim_receipts.py) 用現有 [fixtures](conftest.py) 及真正 M10、M12 event consumer，未另設認領狀態或收據索引。

## 可重跑證據

Python 3.12.3、pytest 9.2.0、Node v22.23.5，從 repo 根目錄執行。下列 B–F 為程式與測試 head 的結果。B 已含 A 的修正版，C 已含 B。D 使用行程內 TestClient，Starlette 提示 httpx 棄用。D、E 透過 Vite build 執行，沒有啟動伺服器。

| 代碼 | 命令 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | --- | ---: | ---: | ---: | ---: |
| A 舊版 | `python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool/test_ux5_claim_receipts.py --tb=short` 於下列 P | 0 | 1 | 0 | 1 |
| B | 同 A 於程式與測試 head | 24 | 0 | 0 | 0 |
| C | `python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool --tb=short` | 97 | 0 | 0 | 0 |
| D | `node --test tests/modules/ownership_pool/ux5-claim-recovery.test.mjs` | 14 | 0 | 0 | 0 |
| E | `node --test tests/modules/ownership_pool/ux5-claim-inflight.test.mjs` | 6 | 0 | 0 | 0 |
| F | `git diff --check 0a05fdb87438867772d53aba2230ebf1a330bd15 HEAD` | 無空白錯誤 | 0 | 不適用 | 0 |
| G | `python3 scripts/validate_contracts.py` | 240 operations、407 schemas、64 events，正 447／負 475 | 0 | 不適用 | 0 |

### P　失聯與假查原的最小重現

測試檢查點 `81f970fa26ea8cb1199f423416860b12c2e3430e` 僅在 base 上加入測試。A 透過 `seed_policy`、`seed_customer_with_contract` 建立合成名單。鍵不存在時呼叫正式 `claim_pool_customer`，捨棄回應，快照仍有 201，assignment、receipt、audit、outbox 各 +1。將相同 JSON 值重新排版並改送版本 99，POST 仍重播原結果，四者增量均 0。最後 assertion 因收據無 claim_evidence 失敗。當時 request_sha256 只有 entry 和解析值，aggregate_version 是指派版本。這個重播不能證明原版及原本文。

`f13f1e5046c2e7dc5bb511e8e62ffe9edfc7e40b` 已保存可得原證。以 `python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool/test_ux5_claim_receipts.py tests/modules/ownership_pool/test_authorization.py tests/modules/ownership_pool/test_http.py` 驗證 29 通過、0 失敗、0 略過，退出 0。當時未傳 bytes，收據明示缺證。加入唯讀入口後，首輪測試把 audit action 誤寫成無前綴，改按 `_audit` 的 `m11.claim_pool_customer` 確認；`860d9f7fff36128b778e0fec11bd5e4cf66821fa` 的 B 為 2 通過，`242f09df10254180a1b0104d67410b9cdf819da8` 為 17 通過，各 0 失敗、0 略過，退出 0。

### R　兩個 owner 自查反例

`fb79c7cc66209964f72d5c1c146ba26806f7133d` 執行 `python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool/test_ux5_claim_receipts.py -k 'uuid_normalization or inconsistent' --tb=short`，5 通過、2 失敗、0 略過、17 未選，退出 1。查原直接比較 UUID 字串，誤拒合法大寫本文；另缺少 completed_at 時也曾確認。改由命令和查原共用 `_claim_fields` 做 UUID 正規化，原 bytes 保持不變，查原要求完成時間。程式與測試 head 同命令 7 通過、0 失敗、0 略過、17 未選，退出 0。這些開發檢查點均未交獨審。

## 驗收對照

以下測試名稱省略 `test_`。四項增量依序為 M11 指派、收據、稽核、outbox。整份快照相等也會核對 current_assignment、名單版本、歷史指派及原收據內容。

| 情境／驗收 | 依據與測試 | 舊版 → 本次結果 | 證據與未驗項 |
| --- | --- | --- | --- |
| 提交後失聯，查原定位 | `claim_pool_customer`、`lost_response_recovers_original_without_post` | P 無原證 → 送出前查無，提交 +1/+1/+1/+1，查原取首筆 201 和相同 assignment ID，重查與修改回傳副本均 0/0/0/0 | A–C，直接傳入 adapter 應捕獲的 bytes，未經 HTTP |
| 物件、原版本、精確本文與重播 | `commit_version_is_not_assignment_version_or_post_replay_version`、`wrong_or_ambiguous_receive_bytes_rejected`、R | P 重播無法證明 → 名單 7、指派 1、重播 99，只接受原 7 和相同 bytes。換空白、換期限、錯誤物件不確認。不同 payload 重用同鍵仍 409。矛盾、無效 UTF-8、重複欄名拒絕，0/0/+1/0 | B、C，附加證據不進 canonical hash |
| 缺證、未完成、查無、舊收據 | `post_miss_executes_and_replay_cannot_supply_missing_bytes`、`legacy_receipt_remains_unconfirmed_even_after_replay`、`inconsistent_or_incomplete_receipt_cannot_confirm` | P 查無 POST 可提交 → 查原只讀，缺證／錯配僅 unknown。舊鍵仍可依原契約重播，無回填 | B、C，未持久化 |
| 撤權、跨身分、跨租戶及物件權限 | `missing_mismatched_or_other_principal_never_dispatches`、`object_access_rechecked_on_restriction_and_reassignment`、`departed_claimant_loses_read_even_with_old_sales_context` | 原無此查詢 → 未登入／失去 sales／服務身分／已離職拒絕，跨 actor 或同 actor 跨 tenant、受限、轉派再轉回均無資料。無命令或寫交易，查詢增量均 0 | B、C，測試用可信 ActorContext 和 fake 限制，未驗真實 session |
| 競爭、原子提交、回滾、無成交及佣金 | `racing_claims_confirm_only_original_actor_and_bytes`、`concurrent_read_observes_only_commit_or_complete_rollback`、`downstream` | 原無查原並行案例 → 兩執行緒同鍵同人僅首筆 bytes 確認，兩人競爭只有一個有效指派，另一人 412 並多一筆拒絕稽核。在真實 copy-on-write callback 已完成、尚未發布時注入失敗，查原見 unknown，四者均 +0。另次明確送出才提交 | B、C。M10、M12 各消費一筆成功事件，失敗無事件，成交、佣金分錄、計算、調整、發放列均 +0。未跑 PG |
| 同候選回歸、獨審與 CI | B–G、PR、handoff | 本機 C+D+E 共 117 通過，0 失敗、0 略過。D 的 lookup 仍是合成 Map，E 驗既有連點鎖 | 待 Antigravity2 有容量且通過原生獨立資格後依序獨審。GitHub bus 另核 CI、checkout SHA、merge SHA，禁止自審或自合併 |
| 正式接線與母卡 | [具體提案](../../../database/proposals/ux-v5/attribution/claim-receipt-contract.md) 與 [S12.4](../../../docs/ux-v5/text/S12_4.txt) | HTTP 仍只送解析值，無 GET，畫面仍自行產鍵且會吞掉未知錯誤，identityKey 尚未綁定。現有 API／事件／DB schema 未改，無 migration | 未跑 PG/RLS、跨程序重啟、瀏覽器、正式 IdP、外部整合。UC-12 全流程、FOUNDATION、OPPORTUNITY、E2E-03／06、母卡 operational_acceptance_sha 及 ux_v5_acceptance_report 全部保留 |
