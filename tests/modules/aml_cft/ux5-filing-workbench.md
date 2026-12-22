# UX5-AML-DEV-5　受限申報與查原

接回 [UX5-AML W04](../../../project/ux-v5-workpackets/UX5-AML.md)、[S17.3](../../../docs/ux-v5/text/S17_3.txt) 和 UC-17-C 的建稿、核決、提交、E01 退回及 E02 查原與補正。原卡、候選與外部驗收均保留。本次為首輪開發，沒有前輪 reviewer 退修。

## 範圍與版本

在 Supervisor 原生指派的單一 Codex 工作樹 `codex/ux5-aml-dev-5` 核對 owner、running worker、無舊候選及初始遠端分支／PR。執行 `git fetch origin` 後 HEAD 已等於 origin/dev，完整 base 為 `d9ebf77c9f5bb2ef658862c737068c9ab16fc8b8`，包含 DEV-4 `974b5d0a9ef14f78a93cbdb5c241ab75e040931c`。產品與測試實跑版為 `f32bd5c8516391502e2490a6ff325242538c55c9`。其後只補證據、修正下述合成 readiness 及截圖檢查，未變動產品碼。候選完整 HEAD 由 PR 本文與 handoff 的 candidate_sha 記錄。

- [Screens.tsx](../../../apps/admin/src/features/aml_cft/Screens.tsx) 與 [AmlWorkbench.tsx](../../../apps/admin/src/features/aml_cft/AmlWorkbench.tsx) 在 UI-10 `#/aml/cases/:id` 加入「受限申報」。保留原調查、核決及 `record_filing_reference` 歷史。離開、重讀與寫入後重新取案，避免兩份表單共用過期案件版本。
- [types.ts](../../../apps/admin/src/features/aml_cft/types.ts) 與 [api.ts](../../../apps/admin/src/features/aml_cft/api.ts) 依 [DEV-4](../../../database/proposals/ux-v5/aml/filing-http-contract.md) 加入 FetchM04Api.getFiling、commandFiling。核對 ETag、HTTP 狀態、原鍵重播、原稿及核決的 SHA-256、意圖和回執。沿用 [domain.py](../../../apps/api/src/modules/aml_cft/domain.py) 排序和 UTC 逐字時間，附件順序不變。驗證失敗不開命令。
- [FilingWorkbench.tsx](../../../apps/admin/src/features/aml_cft/FilingWorkbench.tsx) 和 [styles.css](../../../apps/admin/src/features/aml_cft/styles.css) 在同案呈現稿版、受限內容、核決、提交與回執。沿用 StatePanel、confirmImpact、EvidenceSelection 與設計變數。案件、clearance、全域搜尋、通知和匯出未加入申報欄位。
- [ux5-filing-workbench.test.mjs](ux5-filing-workbench.test.mjs) 與本紀錄。未改平台、共用契約、RBAC、migration 或正式設定。未變動外部專案。

## 授權與恢復邊界

原始身分由 App 的 DevIdentity 與 authorizedFetch 提供。僅具人員 UUID、認證及 AML 職務者能按需請求獨立 GET，案件調閱權不會觸發預載。DEV-4 沒有逐動作授權欄位，故採保守交集。專屬 GET 必須成功且與案件同版，再比對 DEV-4 指定職務和 [service._case_actions](../../../apps/api/src/modules/aml_cft/service.py) 當次授權訊號。承辦須有 add_aml_case_action，主管須有 decide_aml_case，並排除本人承辦與歷次建稿人。空權限只讀，拒絕或缺路由顯示中性不可用。合成身分以外的正式授權投影仍待接線。伺服器 command_aml_filing 及 [filing.advance](../../../apps/api/src/modules/aml_cft/filing.py) 最終判斷身分、分工、證據及狀態轉換。

原鍵、原 If-Match、命令本文與版次在送出前留在當次身分與案件的記憶體。GET 只讀，已知意圖也不代替原鍵確認。提交待查時需同租戶、同案、同提交人、相同版本與摘要，已知 submission_id 時也須相符，才能手動以原 POST 查原。新追蹤識別不參與冪等。尚無原意圖、缺權、錯版或失去原鍵時不補送。整頁重載或結束工作階段會失去記憶體，僅能重讀已存紀錄，跨工作階段的安全找回與原鍵壽命待平台整合。未把全文、理由或鍵寫入瀏覽器持久儲存。

## 驗證方法

Node 22.23.5、jsdom 26.1.0、Vite 8.3.8、Python 3.12.3、pytest 9.2.0。正式 main.tsx → App → AmlCaseScreen → FetchM04Api。測試在 fetch 邊界使用合成身分、readiness 與路由，經 stdin 將實際請求送入 M04Controller.handle。沿用 DEV-3 Scenario、InMemoryRepository 和 SyntheticChannel，只有特定負例注入拒絕、遲到、斷線或改動回應。沒有啟動產品、預覽或瀏覽器伺服器。正式認證器和路由掛載未在這套 DOM 測試執行。

```bash
# A 舊版重現
node --test tests/modules/aml_cft/ux5-filing-workbench.test.mjs
# B 查原回應遺失與分工
node --test --test-name-pattern='loss of the lookup|historical reference|202 pending|denied lookup' tests/modules/aml_cft/ux5-filing-workbench.test.mjs
# C 全部模組 DOM、匯出與本卡
node --test --test-concurrency=2 apps/admin/tests/aml-status-export.test.mjs tests/modules/aml_cft/ux5-*.test.mjs
# D 建置
npm run build --prefix apps/admin
# E、F 避免同名 conftest，按 CI 分開執行
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/aml_cft --tb=short
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_aml.py --tb=short
```

首次將 E、F 放進同一 pytest 程序時，qa/conftest.py 遮蔽模組 fixture，5 個收集錯誤，exit 2。分開執行後在產品實跑版 E 95 過、F 4 過，均 exit 0，零跳過，各有既存 Starlette/httpx 棄用警告。C 208 過、0 失敗、0 跳過，含本卡 15 項，exit 0。D exit 0，Vite 提示主 JS chunk 超過 500 kB。開 PR 前 origin/dev 前進至 `ccd0aa59f31810341eae1f059304152399eeca21`，僅型錄 #226，無交疊，保留原基線。

| 驗收／觸發 | 正式位置與舊版重現 | 實跑版結果與證據 | 邊界 |
| --- | --- | --- | --- |
| 1、5 案件入口與未掛載 | A 於 `7d88f7b22836751eb71fc4840caf085af675beab` 使用 base 產品，UI-10 已載入案件卻無申報入口，exit 1 | C 的 UI-10、historical reference。AmlCaseDetail 先顯歷史引用，點選才取專屬 GET，404 顯示不可用，0 POST，既有引用不算回執 | 未掛正式路由 |
| 1、2、6 建稿、退回、重核、外部補正 | 原無工作模式。FilingDetail、allowed、getFiling 及 commandFiling | C 的 draft, return。依序 draft、return、draft、approve、submit、correct、approve、submit。If-Match 依序 1、2、3、4、5、7、8、9，8 個不同鍵。累積通路提交 0、0、0、0、1、1、1、2，核對第 2 版原回執與第 3 版補正、重核摘要 | 合成通路 |
| 2、4 權限不明、角色分工、摘要或版次錯誤 | filingReader、authority、verifyRevision。原案權限無法單獨證明申報權 | C 的 unproven staff、historical reference、dedicated read。缺人員身分不取申報，無操作權、本人建稿不顯示命令，錯案、錯租戶、改文、改摘要、缺核決均不顯示內容，舊核准無提交。通路 0 次 | 正式身分與授權仍待整合 |
| 3、6 原提交與原鍵查回 | Screens 的 CaseMemory、send、canRecover、matches | C 的 acceptance followed、202 pending、lost request。先受理再丟失回應，同鍵同本文同版 POST 200、200，提交 1 次，通路查詢 0 次。通路失聯則 202、202、200，提交 1 次，查詢 2 次。無意圖時不補送，提交 0 次 | 重新進入同一 App 身分與案件 |
| 3 查原回應再度失聯 | 新增最小案例 loss of the lookup。以 `92d3febb197e523cc3639a86e322fe1ea98e10b0` 產品執行 B 的 loss of the lookup 與 historical reference，前者重讀提前顯示收件，1 敗 1 過，exit 1 | `f2e2b0424bb4e36d27c99f787d20b62f59c4cf52` 將既知提交識別與最近已確認的 202 分開。B 4/4 exit 0，C 再驗。POST 202、200、200，提交 1 次、查詢 1 次。mismatched receipt 的識別錯置與缺正確重播標記也保持未知，3 POST 僅 1 次提交 | 無回執不結案 |
| 2、6 版本衝突 | FilingMemory.conflict、StatePanel changed 與案件版本下限 | C 的 412。另一人先建稿，原 POST 412，舊讀 v1 停用，v2 顯示原輸入與新版，比較確認後重填，承辦 POST 版次 1、2，通路 0 次 | 無自動套回或送出 |
| 4、6 撤權、切案、身分變更與晚回 | App 身分與位置 key、FilingWorkbench 卸載守衛、getFiling、canRecover | C 的 denied lookup、late submission 兩例、late restricted history。403 清空，不沿用前次權限。恢復後原鍵 202、403、200 只提交 1 次。換案或換身分後舊 POST 不顯示，返回各 2 POST、1 次提交。遲到 GET 不顯示，錯提交人不查原 | 未驗真實登出及跨裝置 |
| 7 同候選畫面、獨審與 CI | 既有 ci.yml 的 ux5-uat 指定 UX5_SHA，test 檔的 hosted S17.3 使用同 checkout 的 dist，Chrome 只攔截合成路由 | CI 讀取 `ux5-uat-<run>-<attempt>` 內 revisions.txt、`pair/aml-filing/work-aml-{draft,review,pending,receipt}-1440.png`、`effects-aml-filing.json`。1440×900、zh-Hant，檢查無橫向溢出，提交 1 次、查詢 1 次 | 本 VM 未跑瀏覽器，實際 run、截圖、Antigravity2 獨審、merge 依同版 PR 及 candidate lifecycle 核對。獨立資料夾不替代母卡 UAT receipt |

## 未完成

正式 router、平台認證與 RBAC、PG/RLS 及回滾、保存與調閱制度、BIZ-AML-01、真實通路、人工證明、外部補正欄位與期限、後續監測及受限結案仍待接回原卡。合成測試不授權正式啟用。完整 UC-17、一般角色的搜尋／通知／匯出隔離與十四模組交付門檻維持原驗收。

## 交審前的同版畫面核對

初版 `06d41d3e063ea74078ead5defe98fddecc6996f0` 的 [run 50134375830](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50134375830) 產出四張 1440×900 圖，DOM 1076 過、0 跳過，含 hosted S17.3。合成通路提交 1 次、查詢 1 次。該輪 ux5-uat 失敗點為另一流程 S20.1 的 1280 reload interaction，見 audit/audit.json，未改該測試。初版結果不作為新候選 CI。

檢視圖檔發現合成 /health/ready 未傳 loaded_modules，App 頂列出現 undefined/14。以 `node --test --test-name-pattern='UI-10 opens' tests/modules/aml_cft/ux5-filing-workbench.test.mjs` 加入頂列斷言，初版 fixture 1 敗 exit 1。依 platform.ts 的 Readiness 補成僅 M04 載入、1/14 本機降級、release_gate_passed=false。修後窄測 1 過、C 208 過、D 通過，均 exit 0。測試檔 SHA-256 為 `20ad5c14d8b96fc41b54c7ab102984feaa79d07d6791f98d7eae022e205157a5`。最終四圖及結果由 PR 同候選 run 重新產出並記於交接。
