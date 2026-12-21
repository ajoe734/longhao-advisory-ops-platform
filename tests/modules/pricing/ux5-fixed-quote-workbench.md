# UX5-PRICING-DEV-7｜固定報價工作頁與合成驗證

接回 [UX5-PRICING W04／W05](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 S13.2 固定條件原件、S13.3 核決及客戶決定、UC-13-C／E 與 UC-04 查核邊界。首輪開發，無前次獨審退修。本卡僅提供可獨立渲染的元件。母卡、原候選及外部驗收未變更。

## 版本與範圍

- `codex/ux5-pricing-dev-7` → `dev`。派發起點 `8d21e252eaef885c203a5396abc2aa7c4114d7c8`。初查同名遠端分支、PR、CI 及候選皆無。取回後以 `git merge --ff-only origin/dev` 到基準 **B** `f057fb8a8a52718c4e8947019f12f8a698b13c82`。期間只有 #374 研究簽署預覽。B 的 WORKSPACE_NAVIGATION 僅列模式，無固定報價 client、頁面或此測試。
- **F** 程式及測試 head `1d677388cf15eaea73b488ccd55a00f342e80228`。其後只補本紀錄。含本檔的候選完整 SHA 以本卡 handoff 的 candidate_sha、PR head 及遠端分支三方核對。合併 SHA 另記。以 `git diff --exit-code 1d677388cf15eaea73b488ccd55a00f342e80228 HEAD -- apps/admin/src/features/pricing tests/modules/pricing/ux5-fixed-quote-workbench.test.mjs` 核對受驗程式。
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

同 fetcher、scope、身分類別與報價內，送出中與未解命令跨元件重掛仍隔離。連點、查詢、重新渲染不自動 POST。未知結果即使讀回新狀態，仍不能僅由 GET 的觀察值證明該鍵成功。409／412 要求重查比較與重新取得來源。只有明確在派發前回 QUOTE_AUTHORITY_UNAVAILABLE 的 503，且人工讀回最新同版、原件與命令完全相符，才可再次確認原鍵。頁面重載與新登入不保留記憶體，正式宿主須依權威工作紀錄恢復未結命令，不能新建同意或猜測前次結果。

## 重現與修正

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

## 實跑命令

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
