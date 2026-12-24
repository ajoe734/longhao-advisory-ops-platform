# UX5-DELIVERY-DEV-4｜更正工作頁的送出條件與重載恢復

本卡合併後接回 [UX5-DELIVERY](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的 UC-08-C／S08.2。此次只改 [CorrectionWorkspace.tsx](../../../apps/admin/src/features/publication/CorrectionWorkspace.tsx)、[DOM 專測](ux5-correction-state.test.mjs) 與本紀錄。母卡、原候選與外部驗收保留。

## 版本與責任

- 開工時 `git fetch origin` 後，`codex/ux5-delivery-dev-4` 與 `origin/dev` 同為 `20595accd0092857f75dd4f79c569cf16858168d`（B）。`git merge-base --is-ancestor` 逐一核對 #134 `73e45155`、#168 `2a075c6e`、#182 `cc55ffff`，均為 0。開工時無同名遠端分支、PR 或既有候選。後續 dev 的 #241 僅動 recovery，未改寫已發布分支。
- Supervisor 原生 `start`、`show`、`list --status in_progress`、在審卡及執行中 worker 租約讀回，三檔只有本卡在寫。Codex 負責實作，Antigravity2 僅獨審新候選。首次交審，無前輪退修。首筆反例提交 `d82a454ccd90b42a324c0a87acac839489d1a3cc` 已核對本機與遠端，只有測試。
- 元件與測試 head（H）為 `ef2a71bf3b9470f7786b1c5aa7922d0a385b4018`。後續僅新增本紀錄。完整交審 SHA 以 PR head 與 Supervisor `CANDIDATE_SHA` 核對，審查、CI 與 merge 由既有流程分別記錄。

## 行為與契約

[ViewState](../../../apps/admin/src/features/publication/types.ts) 的 conflict、stale 保有舊值。[failedState](../../../apps/admin/src/features/publication/viewState.ts) 收到 412、前值及 current_version 會建立 conflict。原判斷直接信任舊值的動作清單，表單處理器另漏了原發布狀態及權限。

[PublicationScreen](../../../apps/admin/src/screens/research.tsx) 以原發布 ID 掛載工作頁。現在 `canCorrect` 要求 ready、版本追上已知版本及伺服器授予 `link_publication_correction`。欄位與查詢都受此限制，按鈕和表單送出另須 `replacementMatchesInput` 與非空白理由。重載只呼叫既有 `onReload`。同一工作頁內保留輸入，版本、權限或可操作狀態改變即清除查詢依據。父層 `lookup` 先傳 loading，再由 GET 提供結果。重新按查詢時仍留在畫面的前次回應不能解鎖送出。

[FetchM08Api.linkCorrection](../../../apps/admin/src/features/publication/api.ts) 沿用 [PublicationCorrection](../../../api/openapi.yaml) 三欄、原發布 If-Match 及冪等鍵。[M08 service](../../../apps/api/src/modules/publication/service.py) 的 `_publication_actions` 與 `link_publication_correction` 負責 analyst_reviewer、租戶、原發布 published／partially_failed、版本、替代報告與受眾歸屬。對照 [publication.publication](../../../database/migrations/0001_domains.sql) 同租戶原發布的整數 version。未改 API、事件、授權、資料表、樣式、lockfile 或外部系統，無 migration、回填或新正式設定。

## 逐項結果

DOM 編號依 H 的測試順序。Vite 編譯正式 M08，jsdom 掛載同一個 React 元件。測試提供合成發布資料、父層狀態和回呼，點擊實際按鈕並直接派發可取消的 submit 事件。

| 觸發與驗收 | 正式位置 | B 反例與 H 結果 | 證據與限制 |
| --- | --- | --- | --- |
| ready 轉衝突或過期 | `canCorrect`、欄位、查詢與表單 | B 的四項控制皆啟用，各多查一次，點擊及合成送出共回呼兩次。H 全停用，無額外查詢及送出。原 ID、狀態、受眾數、報告版本與重載提示仍可見 | DOM 1–2 |
| 撤回更正動作 | `canCorrect`、`onSubmit` | B 按鈕停用但合成提交一次。H 兩路均為零。恢復授權、原版本改變、舊查詢遲到均須重查 | DOM 3、9 |
| 讀取失敗、再次衝突、舊版回來 | error、`minimumVersion`、`onReload` | B 可重試錯誤無重載按鈕，落後版本仍可送。H 在 loading／503 無表單，503 保留錯誤代碼及追蹤碼，可再讀。已知 v6 後經 stale 再得 v5 仍鎖定 | DOM 4–6，模擬父層回傳 |
| 恢復後核對替代內容 | `lookup`、`replacementPublication` | B 可沿用舊結果。H 的同版恢復及新版 ready 保留草稿，重查前或查詢中皆不能送。替代查詢失敗、拒絕或過期後恢復快取也不能送。重查完成後按送出才回呼一次 | DOM 4–5、7–9 |
| 合法更正與替代 ID 改動 | `replacementMatchesInput`、`onSubmit` | 保留空白理由、ID 不符、自我更正及未發布的拒絕。B 接受不同租戶的替代資料，H 阻擋。合法時只送查得的發布 ID、報告版本 ID 和去空白理由 | DOM 10、下方補充流程、Python `test_uat_m08_010_correction_links_original_and_replacement` |
| 其他非 ready 狀態 | 提前返回 | B、H 於 processing、empty、denied 都不提供更正表單或替代內容 | DOM 11 |
| 同一候選獨審與必要 CI | PR、candidate lifecycle | 交接時待 Antigravity2 與 GitHub 結果 | 本機未代核准、合併或記入母卡驗收 |

## 重跑與計數

Node 22.23.5、npm 10.9.9、React 19.3.1、Vite 8.3.8、jsdom 26.1.0、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0。由工作樹根目錄執行。

| 指令與版本 | 退出碼 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: |
| `node --test tests/modules/publication/ux5-correction-state.test.mjs` 首筆反例，產品同 B | 1 | 0 | 3 | 0 |
| 同指令，B 元件與 H 的完整測試 | 1 | 1 | 10 | 0 |
| 同指令，H | 0 | 11 | 0 | 0 |
| `python3 -m pytest -q -rs tests/modules/publication` H | 0 | 49 | 0 | 0 |
| `node --test --test-concurrency=1 tests/modules/legendflow_delivery/ux5-partial-recovery.test.mjs tests/modules/legendflow_delivery/ux5-document-reload-recovery.test.mjs` H | 0 | 27 | 0 | 0 |
| `npm run typecheck --prefix apps/admin`、`npm run build --prefix apps/admin` H | 各 0 | 2 指令 | 0 | 0 |
| `git diff --check 20595accd0092857f75dd4f79c569cf16858168d..HEAD` H | 0 | 1 指令 | 0 | 0 |
| 下方 delivery.mjs 原檔，B 與 H 各跑一次 | 各 1 | 0 | 各 1 腳本 | 0，兩次均中途停止 |
| 下方補充資料，首筆反例版與 H 各跑一次 | 各 0 | 各 1 腳本 | 0 | 0 |

修前擴充至 10 例的 `e58da8c6245b0c0bb1166bba05ef61ccd6bb634a` 為 1 過 9 敗，初修 `19fdb4b731b09f40373ea99998aaadd3742256ea` 為 10 過。改測相同物件重新讀取並補替代查詢失效後，初修為 9 過 2 敗，H 已通過這兩例。各輪皆未略過。完整修前重跑使用暫存目錄，由 `git show` 匯出 B 的 `apps/admin/package.json` 和 `apps/admin/src/features/publication/`，放入 H 的同路徑專測並連結既有 admin 依賴，再執行表列 Node 指令，未重設工作樹。

工作樹原有的共用依賴連結在 `npm ls --prefix apps/admin --depth=0` 報 extraneous 與缺 Playwright。另用 `git archive` 匯出 H 的 apps/admin 及專測至暫存目錄，執行 `npm install --prefix apps/admin --offline --ignore-scripts --no-audit --no-fund --package-lock=false` 及上述 npm ls，皆退出 0。重跑 DOM 11 過 0 略、typecheck、build 皆退出 0。pytest 有一則 Starlette TestClient 棄用警告，build 有逾 500 kB 的 chunk 提醒。

### 既有 delivery.mjs 的限制

```sh
npm exec --offline --yes --package=tsx@4.23.16 -- tsx --tsconfig apps/admin/tsconfig.app.json apps/admin/tests/delivery.mjs
```

原檔兩次都在 [delivery.mjs 第 64 行](../../../apps/admin/tests/delivery.mjs#L64) 等待 M09 對帳啟用時失敗，後段 M08 未執行。[deliveryClient、validTarget 及 recoveryAction](../../../apps/admin/src/features/legendflow_delivery/api.ts) 需要 human 操作者、租戶與內容摘要。以下只在 stdin 補齊合成資料，保留所有原斷言，未改檔或放寬授權。可走到 PublicationScreen，驗證替代 ID 改動、改回、POST 路徑、If-Match 和替代報告版本。此補充結果與原檔失敗分列。

```sh
(cd apps/admin/tests && sed -e 's/identity: { roles: \["delivery_operator"\]/identity: { actor_type: "human", actor_id: crypto.randomUUID(), roles: ["delivery_operator"]/' -e 's/publication_id: publication.id, customer_id:/tenant_id: crypto.randomUUID(), content_sha256: "a".repeat(64), publication_id: publication.id, customer_id:/' delivery.mjs | npm exec --offline --yes --package=tsx@4.23.16 -- tsx --tsconfig ../tsconfig.app.json --input-type=module)
```

## 母卡待接回

`PublicationScreen.correct` 現行命令錯誤交給 ActionError，未把 POST 412 轉成 original 的 conflict。此卡只驗證元件收到對應狀態的行為，未改 `research.tsx`。母卡仍須驗證路由與真實錯誤接線、完整影響名單、修訂簽章、更正與撤回鏈、通知及回執。此次未啟動伺服器、瀏覽器、Compose 或 PostgreSQL，未執行實機及外部驗收，未寄送通知。
