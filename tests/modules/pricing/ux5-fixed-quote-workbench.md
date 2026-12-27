# UX5-PRICING-DEV-7｜固定報價工作頁與合成驗證

接回 [UX5-PRICING W04／W05](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 S13.2 固定條件原件、S13.3 核決及客戶決定、UC-13-C／E 與 UC-04 查核邊界。本卡僅提供可獨立渲染的元件。母卡、原候選及外部驗收未變更。

## PR #380 第二輪獨審退修｜已接受後先預覽，再重查同版證據

Codex2 於 2026-12-21 07:05 UTC 退回 [PR #380](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/380) 的候選 **Q** `26a38e79750812ffc00e8c94a0b38adc422b6798`，generation `1ad80db090494a1d99342e0aee742d14`。基準 **B** `f057fb8a8a52718c4e8947019f12f8a698b13c82`。取回 `origin/dev` 至 `90a5117d93fd14afa86fa371d5d6d3234b2a0e9e`，自派發起點 `8d21e252eaef885c203a5396abc2aa7c4114d7c8` 以來定價前後端、測試及資料庫提案均無新增，沿用原分支與基準。

**H** `9559c8c6c6b9590e238b188b7cbde4512c8c0f9f` 只改 [FixedQuoteWorkbench.tsx](../../../apps/admin/src/features/pricing/FixedQuoteWorkbench.tsx) 和 [工作頁測試](ux5-fixed-quote-workbench.test.mjs)。H 到本輪交審版只更新本紀錄，完整候選 SHA 以本卡 handoff 和 PR head 核對。下方初版七項驗收表仍適用，請求數、回歸與待驗項以本節為準。

| 情境 | 依據與邊界 | Q → H 實測 |
|---|---|---|
| 已接受同版先預覽，查詢原筆再回同一來源 | [Quote.customer_preview](../../../apps/api/src/modules/pricing/quotes.py) 僅允許 awaiting_customer。[QuoteCommands.preview、accepted_for_application](../../../apps/api/src/modules/pricing/commands.py) 分別查當前政策、時間和權限。契約人員沒有內部 read_quote。 | `actual HTTP` 以狀態版 7、條件版 2 取得預覽 409。Q 在宿主回呼後仍無重查按鈕。H 的 `Case.query` 保留失敗操作，僅 GET /preview 的 409 `QUOTE_PREVIEW_UNAVAILABLE` 顯示預覽限制並保留獨立查驗。手動重查 true 才可查看一次原申辦，到期再查 false 撤下入口。 |
| 沒有 onLocateOriginal，或前一次查驗成功後再預覽 | `Case.canCheck` 仍檢查本人、授權來源、政策與版本。沿用 [checkAcceptance](../../../apps/admin/src/features/pricing/api.ts) 對報價 ID、版本、強 ETag 和布林值的檢查。 | `unavailable preview without` 在 Q 只發一次 GET 就無法重查。H 兩輪均由人員點預覽、重查，共 4 GET、0 POST。預覽失敗清除上次有效提示和申辦入口，無自動導航。 |
| 不得放寬其他授權及錯誤 | `operator` 四例及 `unavailable preview never`。以合成回應區分端點、狀態與錯誤碼。 | 兩版均通過。預覽 403、其他 409、查驗端點意外回相同 409 代碼、查驗 412 均封鎖兩項查詢。只有預覽權或服務身分不能重查。各例僅 1 GET、0 POST。 |

行程內 [FastAPI 路由](../../../apps/api/src/modules/pricing/http.py) 使用 TestClient、正式命令與 SQLiteQuoteRepository，身分、原件和時鐘為合成資料。17 次請求中有 4 次讀原筆、2 次預覽、2 次查驗。只有兩次查驗帶 `If-Match: "7"`，GET 均無本文與冪等鍵。9 次人工 POST 的原版本、鍵和本文逐筆核對，包含一筆同版重複送達及一筆到期後被拒的回執。接受後的預覽、兩次查驗及遲到回執都維持 head、history、command、audit、outbox 筆數 `[1,7,8,7,7]`。未新增申辦或變更原約。

### 第二輪重現與回歸

Node 22.23.5、jsdom 26.1.0、Python 3.12.3、FastAPI 0.165.0。修改前依 Codex2 步驟於 Q 的 `actual HTTP` 在 ops 取得 accepted 後插入預覽、查詢原筆、重呈相同來源，原重查斷言退出 1，1 敗、0 略。以下窄測在 Q 為 5 過、2 敗、0 略，退出 1，在 H 為 7 過、0 敗、0 略，退出 0。

```bash
node --test --test-name-pattern='actual HTTP|unavailable preview|operator .* still blocks' tests/modules/pricing/ux5-fixed-quote-workbench.test.mjs
node --test tests/modules/pricing/ux5-fixed-quote-workbench.test.mjs
node --test tests/modules/{pricing/ux5-fixed-quote-workbench,contracts_entitlements/ux5-progress-load-recovery}.test.mjs
git diff --exit-code 9559c8c6c6b9590e238b188b7cbde4512c8c0f9f HEAD -- apps/admin/src/features/pricing tests/modules/pricing/ux5-fixed-quote-workbench.test.mjs
```

- 以首輪下方的 P 指令在本輪測試檔上改用 `OLD=26a38e79750812ffc00e8c94a0b38adc422b6798` 載入 Q。定價 51 過、上述兩例失敗、0 略，退出 1。H 定價 53 過，合跑申辦進度 66 過，均 0 敗、0 略、退出 0。首輪拒絕後隱藏原件、503 同鍵恢復、同版不同回執三組回歸均通過。
- H 重跑首輪 TypeScript 7.0.2 指令及初版 B1、C、E、F1-check，皆退出 0。定價 pytest 179 過，僅略過 32 個需 hosted PostgreSQL 16+ 雙連線的案例。訂閱與 registry 14 過。契約及 SQL 語法數量同初版。既有 Starlette 棄用與 Vite 主包容量警告仍在。未改 client、HTTP、migration、角色或共用宿主。
- 交審文件以 `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py`、`git diff --check` 與 `git diff --cached --check` 檢查，均退出 0。文件檢查涵蓋 224 驗收案例與 182 追蹤列，公開庫定向檢查涵蓋 1962 檔。
- 同候選 Codex2 獨審與 hosted CI 待記錄。母卡接回正式宿主、政策、原件、LegendFlow、UC-04 交易與瀏覽器驗收。此次無產品服務、外部供應商或完整 UC-13 實跑。

## PR #380 首輪獨審退修

[PR #380](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/380) 由 Codex2 於 2026-12-21 06:37 UTC 退回。基準 **B** `f057fb8a8a52718c4e8947019f12f8a698b13c82`，原候選 **P** `7e33fc33b6829ab7651d0a5b537d6301c67ac458`，generation `0d080c9efe994f71a2e3a7bdb764f6c7`。原有 46 例通過，獨審另用正式元件發現下表三項缺口。取回 `origin/dev` 至 `99e319ce1f463cae770209a0259631201502eb54`，B 之後的 #376、#377 未改定價前後端及測試。沿用原分支及 PR，未改寫歷史。

首輪修正版 **G** `2d822f4b771a8aa964f34887449e469555b8c020` 到候選 Q 只更新本紀錄。以 `git diff --exit-code 2d822f4b771a8aa964f34887449e469555b8c020 26a38e79750812ffc00e8c94a0b38adc422b6798 -- apps/admin/src/features/pricing tests/modules/pricing/ux5-fixed-quote-workbench.test.mjs` 確認程式及測試相同。

| Codex2 退修情境 | 正式呼叫與修正 | P → G 的 DOM 與請求結果 | 證據與限制 |
|---|---|---|---|
| 1．403 後重讀等待時原件重現 | `FixedQuoteWorkbench.tsx` 的 `createSlot`、`Case.query`、`read`、`showWork`。同 fetcher、scope、身分類別、報價保留讀取拒絕。畫面結果綁本次授權和命令狀態，較早的讀取不能清除拒絕。 | `denied read` 兩例。P 等待第二次 403 時顯示狀態版、服務與 1200.00 TWD，重掛也可能留下內部理由。G 在等待、再拒絕、503、重掛及查歷史時均隱藏當前原件。成功讀取歷史只顯示該版，最新 GET 成功後才恢復同版操作。全程零 POST。 | 下方 P、G 命令。合成 403、503 與延遲回應，另保留換身分、撤權和 404 案例。正式授權仍由 `QuoteCommands._scope` 重查。 |
| 2．派發前 503 後，原引用不變但金額或理由變更 | `api.ts` 的 `publicDocument`、`prepareQuote`、`matchesTerms`、`matchesRequest` 與 `Case.submit`。首次確認在本機以固定欄位次序留存公開條件字串及核決動作、理由。按下按鈕時再次比對畫面來源。 | `503 recovery` 四例。P 仍可核准 9999.00、不同理由或撤回條件。G 改動後只保留首筆 POST 和一次確認。還原全部內容、人工讀回最新同版再確認，兩次請求的原鍵、If-Match、本文及確認內容一致。欄位順序改變不影響判定。 | 下方 P、G 命令。僅 `http.py` 的 `authorize` 在派發前回 503 `QUOTE_AUTHORITY_UNAVAILABLE` 可走此恢復。本文仍只送證據引用。網路或持久化未知不可重送。 |
| 3．同版重複證據成功後，新原件沒有登錄按鈕 | `quotes.py` 的 `Quote.receive` 可原版返回。`createSlot` 依案件記錄成功或結果未明的回執引用。`Case` 只在同條件、同 ETag 的非重播成功回應仍允許收件時，讓不同的授權原件進入確認。 | `same-version duplicate`、`receipt switch` 和 `actual HTTP`。P 查原筆後仍鎖住新證據。G 同版兩個不同引用各用一把鍵，連點只新增一次 POST。切回任一舊件、等待中、同版未知、重播、過期、條件變動或舊狀態版都不能再送。 | 下方 P、G 命令與行程內 HTTP 筆數。觀察狀態限 awaiting_customer、accepted、rejected，符合領域保留矛盾證據規則。新登入仍須宿主查回權威紀錄。 |

### 本輪重現與回歸

Node 22.23.5、Python 3.12.3，在工作樹根執行。P 以 G 的同一份測試在記憶體載入舊版兩個正式檔，無須切換工作樹。P 退出 1，47 例中 37 過、10 敗、0 略，失敗均為上述互動斷言。G 退出 0，定價 47 過、0 敗、0 略。合跑申辦進度共 60 過、0 敗、0 略。

```bash
# P
set -o pipefail
(cd tests/modules/pricing && sed '/^  root: fileURLToPath(admin),/a\
  plugins: [{ name: "review-source", load(path) {\
    const file = path.split("/").at(-1);\
    if (path.includes("/features/pricing/") && ["api.ts","FixedQuoteWorkbench.tsx"].includes(file))\
      return require("node:child_process").execFileSync("git", ["show", process.env.OLD + ":apps/admin/src/features/pricing/" + file], { encoding: "utf8" });\
  }}],
' ux5-fixed-quote-workbench.test.mjs | OLD=7e33fc33b6829ab7651d0a5b537d6301c67ac458 node --input-type=module)
# G
node --test tests/modules/pricing/ux5-fixed-quote-workbench.test.mjs
node --test tests/modules/{pricing/ux5-fixed-quote-workbench,contracts_entitlements/ux5-progress-load-recovery}.test.mjs
(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null)
```

- 首次將整個 DOM 節點交給斷言時，失敗輸出耗用大量記憶體，已中止該次執行。改驗可見文字及節點是否存在後，檢查點 `e3bcc2606b8febc69f6b7d43909bd830416f11b8` 只在 P 增加測試。`node --test --test-name-pattern='denied read|503 recovery|same-version duplicate' tests/modules/pricing/ux5-fixed-quote-workbench.test.mjs` 退出 1，5 敗、0 略。
- 逐項修正的檢查點依序為 `7035944921b0d238854d6250d8be8c1d262dd182`、`ff39adbf1535367cc908aaad5cb4c82cd78cdd79`、`3e62f2f182af4452c47dc3169b7cc2ffb16b2592`。第三項先在 `332ec5ea26bd6cadc0e36525049b20255da2c27c` 以 `--test-name-pattern='same-version duplicate|receipt switch'` 量到 5 過、2 敗。修正時 TypeScript 曾指出 work 可能為 undefined，已收窄型別並重跑通過。
- `3bc4650cccfc29a72eebc90f82b2f44eefbeb2f8` 增加 HTTP 重複回執。再於 `ff58c51fb8a44b13f2a0e06e19165f4563122aa8` 以 `--test-name-pattern='denied read arriving|same-version duplicate cannot'` 重現同案重掛晚到 403 殘留理由，以及新件可送時遭原地改價。兩例退出 1。P 在後一例先停在缺按鈕，原地改價以此檢查點為準。G 兩例均通過。
- G 的 `actual HTTP` 保留合成身分、fake 原件與時鐘，真跑行程內 FastAPI TestClient、QuoteCommands、Quote、SQLiteQuoteRepository。7 GET、9 POST。先前工作階段已登錄送達，新工作階段重複送達回狀態版 5，重播旗標為 false。head、history、command、audit、outbox 筆數由 1、5、5、5、5 變成 1、5、6、5、5。查原筆後同一 fetcher 以原 ETag 5 和新鍵登錄 unknown，接續接受至狀態版 7、條件版 2。到期重查無效且遲到拒絕回 409，最終筆數 1、7、8、7、7。沒有建立申辦或變更原約。
- G 重跑下方 B1、C、E、F1-check 及上述 TypeScript，皆退出 0。定價 pytest 179 過、32 略，僅略過需 hosted PostgreSQL 16+ 雙連線的測試。申辦與 registry 14 過。既有 Starlette 棄用及 Vite 主包容量警告仍在。契約與 SQL 語法數量同初版。無 API、事件、migration、角色設定或共用 UI 變更。
- 本輪交接文件以 `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py`、`git diff --check` 及 `git diff --cached --check` 檢查，均退出 0。涵蓋 224 驗收案例、182 追蹤列，公開庫定向檢查涵蓋 1962 檔。
- [P 的 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50744076512) 三項成功僅屬舊候選。新候選仍待 Codex2 獨審與同 SHA CI 記錄。下方初版驗收表的七項在本輪沿用，HTTP 請求與副作用以本節 G 的數字為準。正式宿主、政策及外部驗收仍由母卡接回。

## 初版的版本與範圍

- `codex/ux5-pricing-dev-7` → `dev`。派發起點 `8d21e252eaef885c203a5396abc2aa7c4114d7c8`。初查同名遠端分支、PR、CI 及候選皆無。取回後以 `git merge --ff-only origin/dev` 到基準 **B** `f057fb8a8a52718c4e8947019f12f8a698b13c82`。期間只有 #374 研究簽署預覽。B 的 WORKSPACE_NAVIGATION 僅列模式，無固定報價 client、頁面或此測試。
- **F** 初版程式及測試 head `1d677388cf15eaea73b488ccd55a00f342e80228`。到首輪候選 P 只補本紀錄。合併 SHA 另記。以 `git diff --exit-code 1d677388cf15eaea73b488ccd55a00f342e80228 7e33fc33b6829ab7651d0a5b537d6301c67ac458 -- apps/admin/src/features/pricing tests/modules/pricing/ux5-fixed-quote-workbench.test.mjs` 核對初版受驗程式。
- 四檔為 [client](../../../apps/admin/src/features/pricing/api.ts)、[FixedQuoteWorkbench](../../../apps/admin/src/features/pricing/FixedQuoteWorkbench.tsx)、[DOM 與 HTTP 測試](ux5-fixed-quote-workbench.test.mjs) 和本紀錄。保留工作樹原有的 node_modules 連結，不提交建置物或相依套件。
- 依 [DEV-2](ux5-quote-versions.md) Quote、[DEV-3](ux5-quote-commands.md) QuoteCommands、[DEV-4](ux5-quote-http.md) create_quote_router、[DEV-5](ux5-assessment-precision.md) 內部精度與 [DEV-6](ux5-quote-persistence.md) 原子持久化。未將 assess 的試算、成本或意願欄位帶入對客文件。視覺沿用 [tokens](../../../design/tokens.json)、[共用契約](../../../design/component-contracts.md)、[UI-19／20 與共用狀態](../../../docs/10-ui-ux.md)，使用既有 workbench、panel、StatePanel、ActionBar、confirmImpact。

## 宿主接合契約

由原機會或核決工作掛入具名匯出 `FixedQuoteWorkbench`。下列是元件 props，尚無提供全部資訊的正式宿主。不可把它們加入 HTTP 請求、從報價 ID 推算，或讓操作人自己選角色、確認政策或代填同意。

| 來源 | 責任與行為 |
|---|---|
| `fetcher` | 沿 [App](../../../apps/admin/src/App.tsx) 與 [authorizedFetch](../../../apps/admin/src/shell/runtime.ts) 注入穩定且綁定當前身分的 fetch。登出、切換帳號須換實例。元件不讀憑證。 |
| `source` | 宿主依當前租戶、本人、指派、用途、機會與原約提供穩定隔離鍵 scope、伺服器預配 quote_id、actor_type 和逐件 allowed_actions。缺來源或授權不預載。policy 只有 approved 可執行，缺核定仍可依讀權查內部紀錄。 |
| `source.current` | 既有報價須有同件的 quote_id、version、強 etag、number 與 digest。主管與業務修改既有報價前再讀最新版本。服務與契約人員不借用業務憑證。歷史檢視不能提交。 |
| `source.work` | 每次只載一份有權原件。不可變 document 為待檢閱的完整公開條件，version 對應條件版。建立帶 opportunity_id、terms_ref，修訂帶新的 terms_ref。核決原件帶 digest、evidence_id、action，退回與撤回需具體 reason。服務身分才可帶同摘要的回執引用。業務不可自行選客戶結果。授權帶、履行容量、政策、時效及真人原件均須由後端重驗。 |
| `onLocateOriginal(quoteId)` | 有 read_quote 時直接 GET 原筆。其餘寫入者須有宿主查原件入口。服務不得讀業務歷史，回呼只交案件編號給有權處理者。 |
| `onViewApplication(quoteId)` | 只有契約人員重查同版 accepted 為真且宿主可定位既有申辦，才顯示「查看申辦」。回呼只導航，不帶同意、價格或可消耗憑證。UC-04 必須在原交易重驗、唯一連接。客簽、盡調、承接、付款、契約生效、權益仍分別把關。 |

[HTTP](../../../apps/api/src/modules/pricing/http.py) 與 [命令層](../../../apps/api/src/modules/pricing/commands.py) 為實際依據，路徑沿用 [DEV-4 提案](../../../database/proposals/ux-v5/pricing/quote-http-contract.md)。七個操作皆在 `/api/v1/pricing/quotes/{quote_id}` 下。GET 根路徑可帶單一歷史狀態版 version。GET /preview 只按條件版核對公開欄位，金額保留十進位字串。GET /acceptance 使用原狀態版 If-Match 並核對回應 ETag。POST 根路徑用強零版，/revisions 使用原狀態版且條件版加一，/decisions、/receipts 只送 evidence_id，核對同一條件版與摘要。各寫入保留原鍵、原 ETag 及固定本文。

同 fetcher、scope、身分類別與報價內，送出中與未解命令跨元件重掛仍隔離。連點、查詢、重新渲染不自動 POST。未知結果即使讀回新狀態，仍不能僅由 GET 的觀察值證明該鍵成功。GET /preview 的 409 QUOTE_PREVIEW_UNAVAILABLE 保留有權者手動查驗接受證據的入口。其餘 409 及 412 要求重查比較與重新取得來源。只有明確在派發前回 QUOTE_AUTHORITY_UNAVAILABLE 的 503，且人工讀回最新同版、原件與命令完全相符，才可再次確認原鍵。頁面重載與新登入不保留記憶體，正式宿主須依權威工作紀錄恢復未結命令，不能新建同意或猜測前次結果。

## 初版重現與修正

下列各組皆跑 A，舊版為同分支可重跑的開發檢查點。B 缺少元件，未以匯入錯誤充當缺陷。每組前者退出 1，後者退出 0，略過均為 0。以版本標籤及下表觸發條件定位，無其他 reviewer 判定。

| 檢查點 | 原版 → 修正版 | A 實測 |
|---|---|---|
| R1 → F1 | `d478ace072bd89416618c92ad8638cf7830e479a` → `d5140aba632ac6a1671d171eb550e2030c769140` | 唯讀元件缺權威／政策提示、同版核決、403／409／503 分流、未知讀回，7 失敗 → 7 通過 |
| R2 → F2 | `5f6ddb5190e273704f4a2d129f5a600180ae4b33` → `36240151a2256d3dfbee040aff1cefbd48a0ef09` | 換 fetcher 殘留內部紀錄、撤權後出現晚到回應，18 過 2 敗 → 20 通過 |
| R3 → F3 | `7cfaf8f4640afc4ce076881e58a7362f249335e1` → `512a69c8edc6eeb70ae6573bafd66ea5ad5f8291` | 撤回後誤報他人修改、暫時故障無舊摘要、缺權威誤判未知，27 過 3 敗 → 30 通過 |
| R4 → F | `abbceba6ece31bfae5c88659c4c7d7fbffd6fb4f` → F | 已知未執行時不能復用原鍵、成功狀態與決定不符、回讀較舊版本解鎖，30 過 3 敗 → 33 通過 |

| 驗收與觸發 | 位置及修正 | 重跑證據與限制 |
|---|---|---|
| 七項 HTTP、版本分離 | api.ts 的 readQuote、validHead、validDocument、previewQuote、checkAcceptance、matchesResult | A 的 history、preview、cross-quote、wrong digest／terms／aggregate 等案例。歷史狀態版 3 可對應條件版 2。錯 ETag、缺固定金額、跨件或非布林接受不放行。正式契約登錄留母卡。 |
| 建立、退回、修訂、核准、回執 | Case.submit、prepareQuote、submitQuote、Terms | A 的 actual HTTP 驗證 14 次請求及下列資料筆數。原件由合成來源提供。 |
| 權威、政策、身分與讀權 | FixedQuoteWorkbench、blockReason、validWork、sessions | R1、R2，另含不正確角色、缺文件、缺退回原因、舊版與 403／404 清除摘要。無可編輯的核准旗標或證據 ID。 |
| 結果未知、原件查詢及去重 | createSlot、Case.query、StatePanel、matchesRequest | R1、R3、R4。取消零 POST，連點、換頁重掛、連線斷開、損壞回應、持久化 503 皆只一筆 POST，恢復只 GET。已知未派發案例經兩次人工確認，兩次 POST 本文和標頭完全相同。 |
| 接受、拒絕、過期、撤回、矛盾回執與競爭 | History、observation、Case.read、matchesResult | A 的 service-only、withdrawal、actual HTTP、409／412 與 403。回執 unknown 後已讀仍待查，歷史接受不能消耗，原約不變另見 B1、C。 |
| 預覽與 UC-04 | previewQuote 白名單、Terms、onViewApplication | A 額外插入內部理由、意願、成本、摘要均未進預覽。長金額與時區保留。過期重查撤下查看入口。未觸發申辦建立或付款。 |
| 同候選獨審、CI | 本卡 handoff 指定 Codex2，CI 的 UX5 module Node glob 包含本檔 | 待同候選 reviewer 與 GitHub bus 記錄。作者未代審，無合併或外部驗收宣告。 |

A 透過 Vite 記憶體建置正式 TSX，React 在 jsdom 操作按鈕與欄位。一般案例只替換 fetch 邊界與確認對話。actual HTTP 透過標準輸入輸出將元件請求交給行程內 FastAPI TestClient，沿用 DEV-4 isolated_app、DEV-3 Sources 與暫存 SQLiteQuoteRepository，真跑 QuoteCommands、Quote、CAS、audit、outbox。四個合成身分分工，原件與時鐘為 fake。7 GET、7 POST，建立→退回→修訂→核准→未知→接受後，狀態版 6、條件版 2，核准與接受摘要相同。到期重查為假，遲到回執 409。逐次核對 head、history、command、audit、outbox，最後維持 1、6、6、6、6。

## 初版實跑命令與共用檢查

F 於工作樹根目錄，以 Node 22.23.5、Python 3.12.3 執行。A、B1、C、D、E、F1-check 均退出 0。

```bash
# A
node --test tests/modules/pricing/ux5-fixed-quote-workbench.test.mjs
export PYTHONPATH=.:apps/api/src
# B1
python3 -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/pricing
# C
python3 -m pytest -q --tb=short -p no:cacheprovider qa/test_ux_v4_subscriptions.py qa/test_ui_registry.py
# D
node --test tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs
# E
npm run build --prefix apps/admin
# F1-check
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
git diff --check f057fb8a8a52718c4e8947019f12f8a698b13c82...HEAD
```

- A 33 通過、0 略過，D 13 通過、0 略過。E 通過，Vite 提示既有主包超過 500 kB。E 不證明工作頁已掛載。
- B1 179 通過、32 略過。DEV-6 單使用者離線提案測試有執行，雙連線的 PostgreSQL 16+ 需 hosted runner。C 14 通過。TestClient 有既有 Starlette 棄用警告。
- F1-check 核對現有 14 模組、240 操作、407 schema、64 事件、447 正例及 475 反例，SQL 語法為 9 檔 2712 statements。沒有改 migration、OpenAPI、事件、正式設定、共享宿主或外部專案。回退只移除本卡四檔，保留原始命令與證據。
- 含本紀錄的提交前檢查 `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py` 和 `git diff --cached --check` 均退出 0。文件涵蓋 224 驗收案例與 182 追蹤列，公開庫定向檢查涵蓋 1962 檔。

## 母卡繼續

[subscriptions.tsx](../../../apps/admin/src/screens/subscriptions.tsx)、[ProgressPanel](../../../apps/admin/src/features/subscriptions/ProgressPanel.tsx)、[Checkout](../../../apps/admin/src/features/subscriptions/Checkout.tsx)、共用路由及 registry 均未接入。現有 [SubscriptionCreate](../../../apps/api/src/modules/subscriptions/http.py) 僅收 plan_id、handoff_id、preceding_contract_id。[Subscriptions.create、_terms、guard_terms](../../../apps/api/src/modules/subscriptions/service.py) 仍由 UC-04 負責。本卡未補正式報價路由組裝、來源投影、核決原件建立、政策授權、容量、PG 正式接線、LegendFlow 投遞與本人查驗、應收或收入追蹤。未啟動產品、瀏覽器、預覽伺服器或 Compose。實機鍵盤、讀屏、縮放、截圖、外部 provider、完整 UC-13、E2E-03 與 UAT 留母卡。

## DEV-18 合成畫面 DOM

實跑 `efb7149f22920613571012844ce2a0b6c73df465`。執行
`PRICING_DOM=1 node --test tests/modules/pricing/*.test.mjs`，90 通過、0 略過。
以下為真實 React 元件掛載於 JSDOM、視窗屬性 1440 × 900 的輸出，使用合成來源及 fetch。
保留元件產生的 HTML 供核對欄位及可執行操作。JSDOM 不計算排版。
尚無瀏覽器像素截圖、字體與折行、溢位、鍵盤焦點、200% 縮放及對比驗收。
本 VM 禁止啟動預覽、瀏覽器測試伺服器或執行 Playwright，須由授權環境驗收。

### S13.1

```html
<section class="workbench" aria-label="服務方案及容量版本" aria-busy="false">
<h2>服務方案及容量版本</h2>
<button type="button">查詢方案原件</button>
<p role="status">
</p>
<section class="panel">
<h3>合成服務 · 第 1 版 · 可承接</h3>
<dl>
<dt>服務與頻率</dt>
<dd>研究說明 · 每月</dd>
<dt>固定價格</dt>
<dd>1200 TWD</dd>
<dt>承接上限</dt>
<dd>4 戶 · capacity-v1</dd>
<dt>生效期間</dt>
<dd>2027-01-01 至 2028-01-01</dd>
<dt>成本假設</dt>
<dd>
<p>100 TWD · cost-v1</p>
</dd>
</dl>
<p>變更欄位 · 無</p>
<ol>
</ol>
</section>
<div class="work-item">
<p>待核對原件 · 超載 · 狀態版 2</p>
<button type="button">暫停新承接</button>
</div>
</section>
```

### S13.2

```html
<section class="panel" aria-label="內部價值評估" style="overflow-wrap: anywhere;">
<h2>內部價值評估</h2>
<p>政策版本 draft-v1 · 政策尚未核定，僅供內部試算</p>
<p>資料來源：已驗證客戶來源 · 來源已驗證 · 商業評估</p>
<p>來源時點：2026-12-01T00:00:00Z · 來源版本：source-v1</p>
<p>客戶實際投資結果：未知。不可用投資池或模型績效代替。</p>
<p role="status">預期貢獻差額（提案減原方案）：未知</p>
<section class="panel" aria-label="原方案">
<h3>原方案</h3>
<dl>
<dt>服務期間</dt>
<dd>2027-01-01 至 2028-01-01（不含迄日）</dd>
<dt>幣別</dt>
<dd>TWD</dd>
<dt>固定費</dt>
<dd>100.000000 TWD</dd>
<dt>留存機率</dt>
<dd>0.9</dd>
<dt>假設版本</dt>
<dd>v1</dd>
<dt>分攤依據</dt>
<dd>headcount</dd>
<dt>續約履約成本（svc）</dt>
<dd>10.000000 TWD</dd>
<dt>預期貢獻</dt>
<dd>未知</dd>
</dl>
<p>資料完整度：未知</p>
</section>
<section class="panel" aria-label="提案">
<h3>提案</h3>
<dl>
<dt>服務期間</dt>
<dd>2027-01-01 至 2028-01-01（不含迄日）</dd>
<dt>幣別</dt>
<dd>TWD</dd>
<dt>固定費</dt>
<dd>100.000000 TWD</dd>
<dt>留存機率</dt>
<dd>0.9</dd>
<dt>假設版本</dt>
<dd>v1</dd>
<dt>分攤依據</dt>
<dd>headcount</dd>
<dt>續約履約成本（svc）</dt>
<dd>10.000000 TWD</dd>
<dt>預期貢獻</dt>
<dd>未知</dd>
</dl>
<p>資料完整度：未知</p>
</section>
</section>
<section class="panel">
<fieldset>
<legend>保存本次假設與選擇</legend>
<label>
<input type="radio" checked="">僅試算</label>
<label>
<input type="radio">保留原方案</label>
<label>
<input type="radio">提案</label>
<button type="button">保存試算</button>
</fieldset>
<p role="status">
</p>
</section>
<button type="button">重查評估原件</button>
```

### S13.3

```html
<section class="workbench" aria-label="固定報價" aria-busy="false">
<header>
<h2>固定報價</h2>
<p>報價編號 00000000-0000-4000-8000-000000000013</p>
<p>工作來源 · 狀態版 4（ETag "4"） · 條件版 2</p>
<p>拒絕、過期或撤回均不改原契約及權益。客戶接受後仍須由 UC-04 核對原申辦、簽約、承接及付款。</p>
</header>
<div class="worklist-controls">
<button type="button">讀取最新報價</button>
<label>歷史狀態版<input inputmode="numeric" aria-invalid="false" value="">
</label>
<button type="button">查閱歷史版</button>
</div>
<section class="panel" aria-label="內部報價紀錄">
<h3>原報價紀錄</h3>
<p>狀態版 4（ETag "4"） · 條件版 2</p>
<p>條件摘要 <code>aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</code>
</p>
<p>客戶已拒絕 · 有效期與現行政策須另行核對</p>
<p>客戶已拒絕</p>
<p>修訂欄位 · amount</p>
<p>舊版同意待澄清 · 狀態版 2 · 原件 original-2，不可移用。</p>
<p>客戶拒絕理由：暫無需求</p>
<p>內部核決理由：核定說明</p>
<p>回執順序：拒絕回執</p>
</section>
<div class="lookup">
</div>
<footer class="work-actions">
<span>報價已結束或有衝突，請核對原件。</span>
</footer>
</section>
```

## DEV-18 首輪獨審退修（F6、F7）

[PR #637](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/637) 的 Antigravity 退回版
`b4f408fc0987d65c780deb205e79ea2c969c1cde`，基線及後端結果見
[子流程退修證據](ux5-pricing-subflow-behavior.md)。下列正式元件以 Vite 建置，React 掛載於
1440 × 900 JSDOM，僅替換網路與確認對話框。無瀏覽器排版、截圖、對客送出或真實登入驗收。

| 觸發與原位置 | 舊版結果與本次處理 | 回歸證據 |
| --- | --- | --- |
| F6 `ValueAssessmentPanel.Request`、`assessmentHost.createAssessmentSave` | GET 已保存版 3 卻送 0。原 SaveTrial 重查卸載後失去鎖。選擇、鍵與送出狀態現留在 Request，讀回較新版才可再送。radio 共用唯一群組名稱，同步 ref 阻止連點 | `save uses the latest grant version` 驗證 POST 依次送 3、4，逾時重查同版後仍只有兩次送出 |
| F6 授權和錯誤 | 唯讀授權仍有保存區，舊版錯誤一律列未知。缺 saved_version 時隱藏操作。403 清除數值，409 提示核對，412 提示比對新版，傳輸失敗保留未知 | `read-only grants`、`S13.2 distinguishes save rejection` 和已保存選擇的實際 request body |
| F7 `ServicePlanWorkbench`、`ServicePlan.request` | 替換 fetcher 後舊成本仍顯示，同來源重掛可重送。按 fetcher 隔離 session，依 scope、方案、狀態版留首次命令鍵，先確認影響再鎖定。空白 scope 拒絕，忙碌用 ref 同步檢查 | `clears costs on fetcher change` 驗證重掛後無第二次 POST。取消確認不寫入。查詢故障保留上次摘要與時點且停用 ActionBar，拒絕時清空，StatePanel 顯示差異或恢復操作 |
| F7 `api.planRequest` | 查無方案一律鎖定建立。現在只在有建立授權、版本 0 且讀取回 PLAN_NOT_FOUND 時保留建立。檢查回應 HTTP 狀態、ETag、digest、狀態值、重播標頭，保留錯誤碼及安全缺項 | `create survives GET 404`、`keeps the prior summary` 與三種 `cannot confirm a write`。寫入回應不合約時鎖定為未知 |
| F7 `api.readQuote` | 原可接受偽造傳送旗標、契約影響與缺欄位的期間衝突。增加布林、列舉、日期、天數及衝突方向核對 | 三項 `reject forged quote field` 均顯示回應不符，禁止核准 |

以本版新增案例套用舊元件，執行
`node --test --test-name-pattern='latest grant|read-only grants|clears costs' tests/modules/pricing/ux5-{fixed-quote-workbench,assessment-http-host}.test.mjs`，
退出 1，三項皆失敗。補正後受測版 `ff0771ef4a75c06ed7a1b097406ef282fe87bf46`，
`PRICING_DOM=1 node --test tests/modules/pricing/*.test.mjs` 退出 0，104 通過，0 略過，0 失敗。
在 apps/admin 執行 `node_modules/.bin/tsc -p tsconfig.app.json --tsBuildInfoFile /tmp/ux5pricing18r.tsbuildinfo` 退出 0。
鍵只在當次工作階段記憶體留存，重新登入或整頁重載仍需由宿主查核原件與授權。

### 本版合成 DOM 原始輸出

S13.1

```html
<section class="workbench" aria-label="服務方案及容量版本" aria-busy="false">
<h2>服務方案及容量版本</h2>
<button type="button">查詢方案原件</button>
<p>上次查詢 · 2026-12-26T22:49:48.030Z</p>
<section class="panel">
<h3>合成服務 · 第 1 版 · 可承接</h3>
<dl>
<dt>服務與頻率</dt>
<dd>研究說明 · 每月</dd>
<dt>固定價格</dt>
<dd>1200 TWD</dd>
<dt>承接上限</dt>
<dd>4 戶 · capacity-v1</dd>
<dt>生效期間</dt>
<dd>2027-01-01 至 2028-01-01</dd>
<dt>成本假設</dt>
<dd>
<p>100 TWD · cost-v1</p>
</dd>
</dl>
<p>變更欄位 · 無</p>
<ol>
</ol>
</section>
<p>待核對原件 · 超載 · 狀態版 2</p>
<footer class="work-actions">
<button type="button">暫停新承接</button>
</footer>
</section>
```

S13.2

```html
<section class="panel" aria-label="內部價值評估" style="overflow-wrap: anywhere;">
<h2>內部價值評估</h2>
<p>政策版本 draft-v1 · 政策尚未核定，僅供內部試算</p>
<p>資料來源：已驗證客戶來源 · 來源已驗證 · 商業評估</p>
<p>來源時點：2026-12-01T00:00:00Z · 來源版本：source-v1</p>
<p>客戶實際投資結果：未知。不可用投資池或模型績效代替。</p>
<p role="status">預期貢獻差額（提案減原方案）：未知</p>
<section class="panel" aria-label="原方案">
<h3>原方案</h3>
<dl>
<dt>服務期間</dt>
<dd>2027-01-01 至 2028-01-01（不含迄日）</dd>
<dt>幣別</dt>
<dd>TWD</dd>
<dt>固定費</dt>
<dd>100.000000 TWD</dd>
<dt>留存機率</dt>
<dd>0.9</dd>
<dt>假設版本</dt>
<dd>v1</dd>
<dt>分攤依據</dt>
<dd>headcount</dd>
<dt>續約履約成本（svc）</dt>
<dd>10.000000 TWD</dd>
<dt>預期貢獻</dt>
<dd>未知</dd>
</dl>
<p>資料完整度：未知</p>
</section>
<section class="panel" aria-label="提案">
<h3>提案</h3>
<dl>
<dt>服務期間</dt>
<dd>2027-01-01 至 2028-01-01（不含迄日）</dd>
<dt>幣別</dt>
<dd>TWD</dd>
<dt>固定費</dt>
<dd>100.000000 TWD</dd>
<dt>留存機率</dt>
<dd>0.9</dd>
<dt>假設版本</dt>
<dd>v1</dd>
<dt>分攤依據</dt>
<dd>headcount</dd>
<dt>續約履約成本（svc）</dt>
<dd>10.000000 TWD</dd>
<dt>預期貢獻</dt>
<dd>未知</dd>
</dl>
<p>資料完整度：未知</p>
</section>
</section>
<section class="panel">
<fieldset>
<legend>保存本次假設與選擇</legend>
<label>
<input type="radio" checked="" name="_r_s_">僅試算</label>
<label>
<input type="radio" name="_r_s_">保留原方案</label>
<label>
<input type="radio" name="_r_s_">提案</label>
<button type="button">保存試算</button>
</fieldset>
</section>
<button type="button">重查評估原件</button>
```

S13.3

```html
<section class="workbench" aria-label="固定報價" aria-busy="false">
<header>
<h2>固定報價</h2>
<p>報價編號 00000000-0000-4000-8000-000000000013</p>
<p>工作來源 · 狀態版 4（ETag "4"） · 條件版 2</p>
<p>拒絕、過期或撤回均不改原契約及權益。客戶接受後仍須由 UC-04 核對原申辦、簽約、承接及付款。</p>
</header>
<div class="worklist-controls">
<button type="button">讀取最新報價</button>
<label>歷史狀態版<input inputmode="numeric" aria-invalid="false" value="">
</label>
<button type="button">查閱歷史版</button>
</div>
<section class="panel" aria-label="內部報價紀錄">
<h3>原報價紀錄</h3>
<p>狀態版 4（ETag "4"） · 條件版 2</p>
<p>條件摘要 <code>aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</code>
</p>
<p>客戶已拒絕 · 有效期與現行政策須另行核對</p>
<p>客戶已拒絕</p>
<p>修訂欄位 · amount</p>
<p>舊版同意待澄清 · 狀態版 2 · 原件 original-2，不可移用。</p>
<p>客戶拒絕理由：暫無需求</p>
<p>內部核決理由：核定說明</p>
<p>回執順序：拒絕回執</p>
</section>
<div class="lookup">
</div>
<footer class="work-actions">
<span>報價已結束或有衝突，請核對原件。</span>
</footer>
</section>
```
