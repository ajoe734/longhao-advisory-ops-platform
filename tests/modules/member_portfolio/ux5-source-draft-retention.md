# UX5-MEMBER-DEV-5 來源綁定草稿

接回 [UX5-MEMBER W01、W02](../../../project/ux-v5-workpackets/UX5-MEMBER.md) 的 UC-09-A/B、S09.1 工作頁與 S09.2 來源關聯操作。本卡首輪無前次退修。僅處理現有表單，未改母卡、其候選或外部驗收。

## 版本與重現

- 指定工作樹分支 `codex/ux5-member-dev-5`。開工時 HEAD、`origin/dev` 與 dispatch 觀測同為 `c69bdddf3abb3951a5cb7c5c11dbe7c049398f80`。核對 #131、#163、#179、#215、#253，來源表單仍用兩個元件內的 state。[UAT #260](../../e2e/ux5_uat/README.md#s091-會員專屬組合工作頁) 驗本人查閱，不含主管未送出的輸入。後續 dev 的 #264 是 S14.2 與 UAT 工作流程，與本卡三檔無重疊。
- 反例提交 `2e2f8c565cc5ee6a0cb3ed9674ff11b7e63afa0c` 只加測試。畫面與基準的 blob 同為 `13b0f5be1216edc72613a66be4a1e6d7b8dbd61c`。用 A 開啟版本 2 契約，輸入兩個合成 UUID，核對輸入，按「返回契約清單」再開同契約。清單、詳情各 GET 兩次，焦點回原列，POST 共 0 次。最後兩欄實際皆為空字串，預期仍是原輸入。返回會卸載 WorkspaceDetail，重新掛載 WorkspaceContent 時兩個 useState 回到初值。
- 修正 `b6fd09d4452d562df986aea50bdb5ab164a73054` 通過原反例。擴充案例 `a9913b34bada9f62b5ce800173a132f851a7db22`。合併命令入口、收據同步清除及同版權限測試後，程式與測試 head 為 `96f44b2687e759a18a4e3e7db38776b74ffcba09`。其後只加本文件。最終候選完整 SHA 與重跑結果見本卡 PR 說明及 handoff，合併 SHA 由 GitHub bus 另記。
- Supervisor 先前缺 jsdom，未跑到產品。這次用工作樹預置的 admin 相依，未提交 node_modules。最初兩次測試編寫時，讀取尚未完成即查按鈕或路由，均退出 1。補齊 React 掛載及讀取等待後才錄入上列反例。

## 實際入口與邊界

[測試](ux5-source-draft-retention.test.mjs) 以 Vite 建置 App，jsdom 進入 `#/entitlements`。App 依身分建立 authorizedFetch，EntitlementsScreen 依角色掛載 [MemberPortfolioScreen](../../../apps/admin/src/features/member_portfolio/MemberPortfolioScreen.tsx)。實際操作契約按鈕、文字欄、回清單、換工作區、換身分、比較與提交。攔截所有 fetch，先記所有 POST，再回應合成身分、工作區或收據。表單、狀態、路由和 [MemberPortfolioApi](../../../apps/admin/src/features/member_portfolio/api.ts) 均使用正式程式。

- `sessionFor(fetcher)` 每次登入一個 ContractSession。`sourceDraftByContract` 是來源與顧問的唯一草稿，按契約記原始字串與版本。離開前提示本次登入保留，可捨棄。不寫 URL、Web Storage 或伺服器。整個 App 重載不保存。未編輯時沿用目前已指派顧問，手動清空也能保留。
- `WorkspaceDetail.canBind` 要求本次詳情可讀、版本達 requiredVersion、撤回狀態可確認，且 Workspace.allowed_actions 含 `bind_member_portfolio_source`。拒讀時隱藏，401 由 expireLogin 清除此登入全部來源草稿。清單或拒讀時仍保留待查收據，須進入已授權詳情才能手動重送來源命令。本人授權與回報入口不變。
- [OpenAPI](../../../api/openapi.yaml) 的 `POST /member-portfolio-workspaces/{contract_id}/portfolio` 只收兩個 UUID。`WorkspaceContent.submit` 走原 If-Match、Idempotency-Key、pending slot 與收據。伺服端 [SourceRequest](../../../apps/api/src/modules/member_portfolio/http.py) 與 [MemberPortfolioService.detail、execute、_bind_source](../../../apps/api/src/modules/member_portfolio/service.py) 維持主管、租戶、會員來源、用途與顧問資格檢查。本卡未動 API、事件、資料型別、權限或資料庫，無 migration。回退僅需還原畫面改動並重建 admin。

## 逐項驗證

| 情境 | 核對位置與舊版差異 | A 在程式與測試 head 的結果 |
| --- | --- | --- |
| 同版返回、焦點與寫入 | 案 1，移除 WorkspaceContent 的 source、advisor 區域初始化 | 修前兩欄皆空，修後兩欄原值完整，四次 GET、零次 POST |
| 重新掛載與隔離 | 案 2–4，切至工作台確認畫面卸載，再回原路由。兩份契約、兩個主管登入、換回原帳號、清空及捨棄 | 同登入分開保留，換登入無舊值。空顧問不可送，捨棄後才恢復預設。零次 POST |
| 版本前進、列表下限及 412 | 案 5–6，SourceBindingForm 接共用 StatePanel changed。清單 3、詳情 2，及版本 2 被拒後舊讀 | 未達下限不給表單。讀到 3 後比較兩欄再明確套回，仍無新增 POST。另按儲存才送修剪後的兩個 UUID、If-Match `"3"`。412 後的新提交換鍵 |
| 權限不足與登入失效 | 案 7–12，暫扣詳情、移除動作、403、404、錯契約、401、同版恢復權限 | 無草稿文字、欄位、套回或送出入口，零次 POST。401 後重新讀兩契約都無舊稿。同版重新獲權才可看見原稿 |
| 未知與成功收據 | 案 13–14，CommandResults、ContractSession.run。模擬回應遺失、拒讀、內容相符的新 GET，以及離頁後才回成功 | GET 不結案，返回不重送。明確重送才有第二次 POST，URL、原版本、鍵與本文相同。離頁後成功僅一次 POST，收據與該契約草稿同時更新，另一契約仍保留 |
| 同候選審查與 CI | 以 PR head、遠端分支、handoff 的完整 SHA 核對 | 交 Antigravity2 獨審與 GitHub bus 收錄同版 CI，未列為本機通過 |

## 命令與結果

在各指定提交的獨立工作樹根目錄執行。Node 22.23.5、npm 10.9.9、React 與 React DOM 19.3.1、jsdom 26.1.0、Vite 8.3.8、TypeScript 7.0.2。

```bash
# A
node --test tests/modules/member_portfolio/ux5-source-draft-retention.test.mjs
# B
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs
# C
node --test apps/admin/tests/member-portfolio-client.test.mjs
# D
npm run build --prefix apps/admin
# E
node --check tests/modules/member_portfolio/ux5-source-draft-retention.test.mjs
git diff --check c69bdddf3abb3951a5cb7c5c11dbe7c049398f80 HEAD
git diff --exit-code 96f44b2687e759a18a4e3e7db38776b74ffcba09 HEAD -- apps/admin/src/features/member_portfolio/MemberPortfolioScreen.tsx tests/modules/member_portfolio/ux5-source-draft-retention.test.mjs
```

| 提交與命令 | 實跑 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2e2f8c56 A | 1 | 0 | 1 | 0 | 1 |
| b6fd09d4 A | 1 | 1 | 0 | 0 | 0 |
| 96f44b26 A | 14 | 14 | 0 | 0 | 0 |
| 96f44b26 B | 85 | 85 | 0 | 0 | 0 |
| 96f44b26 C | 3 | 3 | 0 | 0 | 0 |

96f44b26 的 A–C 合計 102 例，取消與待辦均 0。D 建置退出 0，Vite 提示壓縮後 JS 區塊 963.72 kB 超過 500 kB。E 的語法與差異檢查退出 0，最後一行供候選核對程式與測試一致。

本 VM 未啟動服務、瀏覽器或 Docker，未跑 PostgreSQL、正式供應商、Windows Edge 畫面與完整業務驗收。UX5-FOUNDATION、UX5-RESEARCH、UC-09/10 全流程、外部來源映射、政策核定、同版 CI 與合併後驗收均保留原流程。

## PR #265 同步 S14.2 必要檢查

Antigravity2 在本卡原候選 `51cc48896745e9630fe8e5363d3cb85570ae1d55` 獨審通過。[CI 50272887953](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50272887953/job/155059445272) 的契約文件與資料庫工作成功，`ux5-uat` 的 Node／DOM 1,231 例及離線 347 例通過，均無略過。唯一失敗步驟是 S14.2。PR 的工作流程已包含 [#264](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/264)，但該工作明確切到 PR head 同時取產品與工具。原候選的 [receipt.PROBES](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/51cc48896745e9630fe8e5363d3cb85570ae1d55/tests/e2e/ux5_uat/receipt.py#L903-L915) 尚未登錄 S14.2，也沒有 `service.mjs`。

用原候選的 `receipt.verify` 重驗 [Actions 附件 17215592730](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50272887953/artifacts/17215592730)。產品與工具皆為上述完整 SHA，使用 Chrome 合成資料。

| 探測 | 原件 SHA256 | 實際結果 |
| --- | --- | --- |
| S09.1 | `791b082087679057774e2bf85db8858e476b13b47579f88633802bacf070c8f4` | 1 PASS，退出 0，僅本人查閱與隔離 |
| S14.2 | `7ec13c1560c33317a15babded9859ce1bda541f6bdbfb1a49ec577965d5d36f0` | 0 執行、1 BLOCKED、354 NOT_RUN，`no registered browser test`，退出 2。以原 run ID `ci-50272887953-1-service` 和空命令紀錄重建 `receipt.report`，雜湊相同 |

原檢查結束後，在本分支以 `git merge --no-ff origin/dev` 合入 `3331a4536be6f721cbaf0cbb8c0fe409636a2dd4`，同步提交 `a94f62ea5ad7a0ba6c51b217912a7ea258ca71ae`。無衝突，工作流程及 UAT 工具與 dev 相同。相較原候選，會員實作、專測與 API 不變，三個 git 差異檢查均退出 0。下列第一個命令在原候選僅選到 `member.mjs`，斷言退出 1。同步後兩支都選到，退出 0。檢查只走正式版本綁定與選案，沒有啟動瀏覽器。

```bash
PYTHONPATH=tests/e2e/ux5_uat python3 -B -c '
import receipt
head = receipt.git("rev-parse", "HEAD").decode().strip()
ctx, rows = receipt.binding(head, head, "member-ci", "chrome", False)
selected = receipt.select(rows, ["S09.1", "S14.2"])
ctx["selected"] = selected
receipt.validate_selection(ctx, selected)
active = [probe.script for probe in receipt.probes(selected)]
print(head, selected, active, flush=True)
assert active == ["member.mjs", "service.mjs"]'

PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q -rs -p no:cacheprovider --tb=short qa/test_ux_v4_member_portfolio.py tests/modules/member_portfolio
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q -rs -p no:cacheprovider --tb=short tests/e2e/ux5_uat
git diff --exit-code 3331a4536be6f721cbaf0cbb8c0fe409636a2dd4 HEAD -- .github/workflows tests/e2e/ux5_uat
git diff --exit-code 51cc48896745e9630fe8e5363d3cb85570ae1d55 HEAD -- apps/admin tests/modules/member_portfolio/ux5-source-draft-retention.test.mjs
git diff --check origin/dev...HEAD
```

- 重新用 `git archive` 取出 `2e2f8c56` 的 admin 和反例，在暫存目錄掛入相同相依後執行 A。兩欄皆空，1 失敗、0 略過，退出 1。原候選與同步提交分別重跑 A–D 及語法檢查，兩次均為 14＋85＋3 通過、0 失敗、0 略過、退出 0，建置警示同上。
- Python 3.12.3、pytest 9.2.0。原候選的會員 API 與模組測試 31 通過、0 略過，退出 0。同步提交的 UX5 離線測試 415 通過、0 失敗、0 略過，退出 0，包含 `test_service_dispatch_and_cli` 與工作流程接線。兩套各有一則 Starlette TestClient 棄用警告。離線測試使用 TestClient、合成資料與模擬瀏覽器回應，不授予實機驗收。
- 同步後只更新本文件。新候選完整 SHA、重跑結果與新一輪獨審及 CI 由 [PR #265](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/265) 與本卡 handoff 對應。原候選審查及舊 CI 不沿用，母卡外部驗收保留。
