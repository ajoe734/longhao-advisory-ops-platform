# UX5-PRICING-DEV-4 固定報價 HTTP 驗收紀錄

接回 [UX5-PRICING W04／W05](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 [S13.3](../../../docs/ux-v5/text/S13_3.txt)。本卡交付 [HTTP 轉接層](../../../apps/api/src/modules/pricing/http.py)、[行程內測試](test_ux5_quote_http.py)、本紀錄及[契約差異提案](../../../database/proposals/ux-v5/pricing/quote-http-contract.md)。主應用尚未登錄路由。母卡及其驗收未變更。

## 版本與查重

- 分支 `codex/ux5-pricing-dev-4` → `dev`。起點與指定基準 `4de886ba6d58b46d3ca6f31f047a6c380a0c81aa` 為 [DEV-3 #234](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/234) 合併版，原候選 `4826158ded532ac83a8c24517afea4e320ac97bd`。本次程式與測試 head 為 `2d5cf3664daa841cf10a41c5f507323877349975`，其後只補兩份文件。含文件的完整候選 SHA 見本卡 handoff 與 PR head，另核對同版獨審、CI checkout 及後續 merge SHA。首輪無前次退修。
- 開工以 Supervisor 當次 run_id 核對 running worker、owner、分支與 `ai-status.sh show` 的四個 write_scopes。OPS-DEV-11、AML-DEV-6 無重疊。母卡涵蓋提案目錄，當時在 backlog。查 `git log --all -- <四檔>`、18 個工作樹、定價分支、stash 名稱及開放 PR（含草稿），未見等效入口。
- 在基準用 `git grep -inE 'QuoteCommands|fixed[_-]quotes?|receive_quote_receipt|accepted_for_application|/quotes\b|create_quote\b|quoted_price' -- apps/api/src apps/admin/src scripts api/openapi.yaml database/migrations tests/modules` 核對呼叫端。[SubscriptionCreate](../../../apps/api/src/modules/subscriptions/http.py) 和 [Subscriptions._terms／create／guard_terms](../../../apps/api/src/modules/subscriptions/service.py) 處理既有方案、匹配與申辦。M01／M02 的 service_selections.quoted_price 為方案金額。無舊報價 HTTP 呼叫端需要移除。
- [共享 HTTP](../../../apps/api/src/longhao_platform/http.py) 的 create_app 提供 FastAPI、PlatformError、伺服器追蹤 ID 與 no-store。測試以 discover_modules=False 的獨立應用注入 runtime.authenticator，另在既有訂閱 fixture 的單次應用驗證掛載前 404、掛載後可用。兩者只在測試呼叫 include_router。身分由 SyntheticAuthenticator／PeopleAuthenticator 解析，合成來源 [Sources](test_ux5_quote_commands.py) 只提供權限、文件、政策、原件和測試時鐘。實際執行 [QuoteCommands](../../../apps/api/src/modules/pricing/commands.py)、[Quote](../../../apps/api/src/modules/pricing/quotes.py) 和 [SQLiteQuoteRepository](../../../apps/api/src/modules/pricing/repository.py)。輸入檢查使用 wraps 觀察 execute 是否被呼叫，沒有替代命令行為。

## 逐項結果

下表測試名稱為 `test_ux5_quote_http.py` 可搜尋片段。A 是 HTTP 專測。前測僅證明沒有路由，沒有證明舊版能繞過核權。其餘新增案例無既有同名入口可比較。每個 reject 都比對 SQLite 的 quote_head、quote_history、quote_command、quote_audit、quote_outbox 五表完整列，包含 head 版號，並核對 HTTP 狀態與錯誤碼。

| 驗收或發現 | 依據與重現 | 結果與限制 |
|---|---|---|
| 1 唯一映射 | create_quote_router.write → execute，read → get，preview → preview，acceptance → accepted_for_application。A 的 full_http_flow、return_and_revision | 建立、核決、回執與修訂皆經既有命令。v2 退回後 v3 條件版 2，仍可查 v2 理由。成功的 actor、action、correlation 與 outbox 版號已讀回。路由無 repository、定價或核決邏輯。 |
| 2 身分及原件 | authorize → runtime.authenticator。A 的 authentication_precedes、authenticated_roles、service_identity、missing_composition、missing_grant | 未認證及重複認證 401、自報租戶 400，假角色、本人或 verified 標頭不授權。缺命令服務 503，缺 scope 404，缺核決／回執原件 403，缺條件原件 422。未驗真實 issuer 與外部驗簽。 |
| 3 租戶與撤權 | commands._authorize、QuoteCommands._scope、execute、_read。A 的 same_actor、current_principal、reads_recheck、replayed_commands、authenticated_roles | 同 actor 換租戶不可見。撤角色、停用、改派、撤操作權後拒絕讀取或重播。提案人改持核決角色仍回 QUOTE_MAKER_CANNOT_REVIEW。拒絕時五表不變。 |
| 4 嚴格輸入 | _quote_id、_required、_expected、_version、_references。A 的 preconditions、malformed_json、closed_reference、read_parameters、claimed_verification | 缺必要標頭 428，重複／弱值／超長／溢位／錯版格式 422，非唯一 JSON 媒體類型 415。畸形 UTF-8、重複鍵、非物件、超限、型別錯誤、缺鍵及夾帶欄位 422。上述非法寫入均未呼叫 execute。 |
| 5 CAS、重播及時效 | execute、交易 replay、Quote.receive。A 的 competing、key_binds、replay_returns、stale_aggregate、verified_receipt、unknown_lookup | 兩次同版核決異鍵為 200／412，同鍵為首次及重播各一次。兩組最終五表筆數皆 (1,2,2,2,2)。同鍵異引用、換 actor 或版號回 409。錯摘要或到期回執 409。未知待查，查明後接受，到期重查為 false，舊成功重播不恢復同意。只驗 SQLite。 |
| 6 預覽及業務隔離 | Quote.customer_preview 及 _read。A 的 internal_and_preview、full_http_flow，B、C | 核准後預覽精確比對 13 個對客鍵和價格，無摘要、核決人、權限帶、理由或內部評估。政策失效不能預覽。合成在效會員從提案、核准、預覽、拒絕假回執、接受到重播，報價五表為 (1,3,3,3,3)，M01／02／10／12／14、原有效契約與權益、訂閱請求／紀錄及 world 事件無變。未建申辦、契約、付款或新權益。 |
| 7 測試與審查 | 下列 A、B、C、D 及 PR | 本機案例全過。正式候選仍由 Antigravity2 獨立唯讀核對，CI 與合併由 GitHub bus 記錄。前版結果不授予當前候選通過。 |
| 8 剩餘接線 | 契約提案及下節 | 共享掛載、登錄、PG、UC-04 與母卡外部驗收均保留。 |
| 自查 GET 夾帶本文 | read_parameters，預覽帶 verified 時有權者原回 200，忽略本文 | authorize 在認證後拒絕 GET 非空本文。三個讀取路徑均驗 422。 |

## 重現命令與版本

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、httpx 0.28.1、SQLite 3.45.1。於對應版本的獨立工作樹根目錄執行。測試只用行程內 TestClient、暫存檔與合成身分。

```bash
export PYTHONPATH=.:apps/api/src
# A
python3 -m pytest -q -rs --tb=short tests/modules/pricing/test_ux5_quote_http.py
# B
python3 -m pytest -q -rs --tb=short tests/modules/pricing
# C
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_subscriptions.py
# D
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 scripts/check_public_repository.py
python3 scripts/validate_docs.py
git diff --check 4de886ba6d58b46d3ca6f31f047a6c380a0c81aa...HEAD
```

- `57f30de396cded01abcd58dc5fa9a8a1165041e6` 只有測試，A 實跑 8 失敗、0 通過、0 略過、退出 1。未認證、跨租戶、撤權、verified、舊版、錯摘要、過期及重播均為框架 404，沒有命令錯誤碼。接線 `b436d28163afa71e043bb9d84dfccf9113cd2ffb` 後 A 同組 8 通過、退出 0。
- `b2ebaaff6e8623d8b31a9e13b903aec73cb41909` 上 A 為 19 通過、GET 本文 1 失敗，退出 1。修正 `9aadd29be390a77e6364207b80f20186d899fcb9` 後 A 加 `-k 'read_parameters or reads_recheck or authentication or missing_composition'` 為 7 通過、13 未選、退出 0。
- 程式與測試 head 上 A 28、B 158（含 A 與既有 130）、C 5 通過，三次均 0 失敗、0 略過、退出 0。去重共 163 項。每次一則既有 Starlette TestClient httpx 棄用警告。
- `0ec42c1fbc04d3c5c826892d5d8b414ff377d254` 上 D 前三項退出 0。契約涵蓋 14 模組、240 操作、407 schema、64 事件、447 正例及 475 反例，仍為現行登錄集。SQL 語法涵蓋 7 檔 2600 statements。文件檢查初次退出 1，提案連到當時尚未加入的本紀錄。加入後以最終候選重跑 D，結果隨 PR 與 handoff 記錄。

## 回接與未驗項

[DEV-3 交易提案](../../../database/proposals/ux-v5/pricing/quote-transactions.md) 的正式 PG migration、RLS、權限、併發、回復與事件投遞尚待驗證。本卡無 migration，回退僅撤隔離掛載與轉接層，保留命令歷史及原件。共享 app／HTTP、build_contracts、RBAC、subscriptions 與 UI 未改。沒有正式 S13.3 畫面、瀏覽器、真實客戶操作、LegendFlow 接通、PG 或 UAT 證據。

母卡須依契約提案接回伺服器 authority、正式授權帶與政策、共享掛載及登錄。UC-04 仍須在原申辦交易中重驗最新同意、前約與客戶並唯一消費，另行驗證客簽、盡調、承接、款項、生效與後續收入貢獻。母卡的 `operational_acceptance_sha` 及 `ux_v5_acceptance_report` 仍待原流程收錄。
