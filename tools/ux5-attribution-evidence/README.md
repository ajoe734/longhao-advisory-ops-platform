# UX5-ATTRIBUTION-DEV-18 · UC-12 與 S12 雙瀏覽器原件

交回 [UX5-ATTRIBUTION 工作包 §3–5](../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) 與 [G01–G27、母卡接回表](../../tests/modules/crm/ux5-attribution-crm-flows.md)。本卡只改本目錄五檔和 [Windows workflow](../../.github/workflows/ux5-attribution-evidence.yml)。不改產品、契約、資料庫或母卡候選。E2E-03/06、外部身分及來源、正式委任、政策核定與財會對帳仍由母卡安排。

產品和分支起點為同庫 dev 的 `72ec973a42b4e3a4f9af4533e1ce490bb896a286`。Claude2 封存原稿 SHA256 `0978b87b1ec1a135b4f461b655603be7d4122846b837687af5634cb99e435617`，保留於 `274c203b`。Codex2 接續收證。工具完整 SHA 以 PR head、派工 handoff 及同輪 revisions.txt 的 tool 為準。換任一 SHA、run 或 attempt 就整輪重收。

## 清單與差異

[流程](../../project/reviews/2026-12-15-ux5/flow-acceptance.json)的正常案例按步驟拆成 32 列，加 20 例外。[畫面](../../project/reviews/2026-12-15-ux5/screen-acceptance.json)依原順序編 15 動作及 21 專屬狀態，保留欄位、顯示及恢復條件。另列 7 個 probe。每瀏覽器 95 列，共 190 列。43 組情境各自重建合成世界，同一情境的前後圖可供不同列核對。列數不等同獨立交易數。完整清單在 receipt.json 的 plan，正常步驟 ID 在 N01 後加步號。

| 流程及接回 | 情境原件 | 本版實作與仍待核實事項 |
| --- | --- | --- |
| A1–5、E01–03 · S12.1、S12.4 · G01–06 | preview、excluded、assign、capacity、release、departure、correct、returnList、contact、outage | 預覽、六筆分派、無承辦拒絕與同批恢復、讀取失敗重載、離職後選原客戶及歷史。分層負荷、代理、未完事項、更正前後分母與異人覆核交 PEOPLE、OPPORTUNITY、母卡 |
| B1–5、E01–03 · S11.2、S12.1/3 · G07–09 | contact、miss、interested、decline、early、stop、promise | 查看上次互動、三次未接、暫緩重開、撤回及重給同意、未核定條件拒絕。停止原因、必要通知、承諾送審、冷卻上限與原批完整分布待 OPPORTUNITY |
| C1–5、E01–03 · S12.2、UC-15 · G10–14、27 | deal、dispute、rival、reject、award、entries、payment、refund、undecided | 合成成交、爭議、付款待查拒絕裁定及查原款、月結退款讀回。原案仍需手填引用，即使送出成功也不認列選取。補件、利益迴避、歷史歸屬、未核政策、調整回寫績效及原始與淨額追溯交 BONUS、LEDGER、母卡 |
| D1–5、E01–03 · S12.3 · G15–16 | mature、early、small | 整批成熟與未成熟分母、展開六筆機會、小客群分組。成本、客戶實績缺口與改善工作責任待 KPI，無可靠來源時不補零 |
| E1–5、E01–03 · S12.3、S11.3 · G17–20 | compare、sampling、rule、sample、schedule | 從績效頁進草稿、試算命中與排除各一、誤判再修訂、v1 分派六筆後異人核准、v2 分派一筆並下鑽兩批。多重變動、假設、停派與回復待正式入口 |
| F1–7、E01–05 · S12.4、S11.2、S12.2 · G21–27 | self、coverage、draftPool、restricted、claim、existing、race、redevelop | 自助、月約失效仍有年約、草案與核定預演、限制解除、兩頁競爭及唯一承辦。政策只用合成值。聯集、復訂、解除後重查、認領後真實訪談及後續交易仍待 SERVICE、SUBSCRIPTION、BONUS、母卡 |

實際入口依 [operations.tsx](../../apps/admin/src/screens/operations.tsx) 的 WorklistScreen、OpportunityRoute、SalesFunnel、CompanyPoolContent、OwnershipTransfersScreen。路由依序為 `/crm/worklists`、`/crm/opportunities/:id`、`/crm/funnel`、`/ownership/pool`、`/ownership/transfers`。注意 OpportunityForms 僅在 source 有 conversion 時提供裁定，CompanyPoolContent.claim 的 catch 可能阻止下層辨識 412。這些差異由原產品責任卡判定。

## 判讀與檔案

- `run_attribution.py` 以 [Desk 和正式 TestClient](../../tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py) 準備資料，僅使用合成供應者。靜態檔來自產品 build，Playwright 攔截請求轉到同一正式 App，無對外服務。權限取自合成身分與正式 handler，另租戶由合成身分提供者加入。記錄 actor、roles，不封存 authorization。
- `attribution.mjs` 的 exercise 操作頁面，assess 重算每列。probe-denied、tenant、unknown、claim、race、assign、rule 各核對其對應的讀寫、角色、版本與可見結果。未知結果在正式寫入後才截斷回應，查原筆須同鍵、同本文與同版本。Desk.books 比對 M10、M11、M12 含冪等與 outbox 的狀態摘要，排除嘗試稽核。認領還需回應明示不計獎與唯一歷史承辦。
- 無操作或工具失敗記 not_run，實跑分母只計 passed 加 failed。產品拒絕須有實際請求，查無入口時需核對業務區、角色與控制項。讀到文字或只有 API 成功都不能通過。多情境列按 dependencies 重算每個分支，缺一不算完整。每列的 evidence 依序列出前置、路由、角色、錨點、HTTP 來源、方法、路徑、版本和狀態。按同序號回情境 JSON 查請求及回讀全文。
- 每個 `evidence/{chrome,msedge}/` 內 browser.json 記錄 CDP 執行檔與版本，情境 JSON 有 setup、calls、shots、errors。setup.http 保存所選領域準備請求，calls 區分正式 UI 與直接 probe 的 HTTP 本文、狀態及必要標頭。shots 記錄路由、錨點、頁面文字、控制項及拍攝時請求數。原圖為 `情境-序號.png`。視窗 1440×900、zh-TW、Asia/Taipei，同頁文字可能需要捲動。
- `evidence/report.md` 逐列連到原件，receipt.json 含雙 SHA、清單、檔案摘要、結果與分母。Python 核對控制台摘要、PNG 與索引，再呼叫同一 JS 重算入口。兩者退出 0 表示全過，1 表示收據有效但有失敗或未跑，2 表示工具或完整性錯誤。任何失敗仍由 always 上傳已取得檔案，若宿主或建置中斷可能只有日誌或部分原件。

## 重跑及審查

在本目錄以 Node 22 和 Python 3.12 執行離線檢查。

~~~sh
node --check attribution.mjs
node --test test_attribution.mjs
python3 -B -m unittest -v test_receipt
~~~

只在同庫 dev PR 的 Windows job 或授權 workflow_dispatch 收圖。兩份 checkout 於安裝前及收證後核對，固定產品必須是 origin/dev 祖先。取得 `ux5-attribution-chrome-edge-RUN-ATTEMPT` 原始壓縮檔。從同輪 Actions 的 Collect 日誌抄錄 Receipt SHA256，從工作頁核實兩 SHA 及 run、attempt。在相同工具版執行下列命令，OUT 指向解壓目錄。

~~~sh
python3 -B run_attribution.py verify --root "$OUT/evidence" \
  --product-sha "$PRODUCT_SHA" --tool-sha "$TOOL_SHA" \
  --run "$RUN" --attempt "$ATTEMPT" --sha256 "$CONSOLE_SHA256"
~~~

| 驗收 | 證據與限制 |
| --- | --- |
| 1–4 | plan、report、run.json、browser.json，離線清單與分母測試。Windows 來源及退修界線見下節，VM 未啟動瀏覽器 |
| 5–6 | assess、calls、shots、before/after。行程內前置抽查，另驗跨租戶讀寫 404、非承辦 403、合法 POST 200。原件攔截後另驗付款、撤回、退款、認領、小樣本。尚需 Windows 可見操作核對 |
| 7–8 | test_attribution.mjs 與 test_receipt.py 重算摘要後再測缺項、重複、刪斷言、偽造狀態、跨版跨輪、換圖及截斷 PNG。初版缺瀏覽器與短 PNG 拋出未分類例外，c372963e 改為明確拒收。離線影像只測格式 |
| 9 | PR 同 SHA 快檢、Claude 獨審、核准後完整 CI 分列。Claude2 為草稿作者，Claude 需按既有獨立性規則核對歷任作者。a9bc1644 已退回，下一版必須另審 |

Claude 首輪請依 report 每張核對字形、視口、遮擋、畫面意義、操作前後、角色與原始資料。摘要只能鎖定檔案組合。請一次列完驗收內問題，按同一列 ID 在原審查紀錄保留相鄰 SHA、重現、修正及重跑。任何缺口不得以其他卡的成功或單瀏覽器結果替代。

### 認領回歸

在 `d580b1e9` 以 prepare("claim") 取得 available v1，sales 依 If-Match 1 認領回 201 且 commission_entitlement_granted 為 false，原先比整份 M12 會誤判。重跑同一路徑後確認只有 M10、M11 與 M12.inbox 變更。修正後保留收件摘要，對拒絕及重播仍比較全部狀態。對成功認領另驗成交、獎金分錄、調整、月結、付款批次、付款列及待調整稿都為零。離線 claim 反例分別更動分錄、成交摘要與權利旗標，均須拒收。

### Windows 首輪定位與重跑界線

[工具 ee2e423408966a1bafbcb347fce50fb0e1b97af8，run 53231965061 / 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53231965061) 的 [原件](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53231965061/artifacts/18438478665) 摘要為 `bb20ca103d31a3bbbce5e5cb4a93a6e68b22d21241f735f16eaef9c12d2940fd`。Chrome、Edge 各 95/95，0 過、95 敗、0 未跑。這輪有工具誤判，不可認作產品失敗率。

- denied-0、mature-1 實測 navigator.language 為 zh-TW，正式 apps/admin/index.html 的 lang 為 zh-Hant。原判定混用兩者，新版分別嚴格核對，並保留簡體與英文反例。
- assign-1、capacity-2 的「已處理」誤中排除條件。改等完整筆數回條及已分派數。deal-2 與 coverage-1 原圖仍在送出，改等申辦查核或預演結果。主管預演實收 403，交母卡核權限，不替換操作者。
- claim-1 原圖仍在處理，實際 reload 保留同列 claimed v2。新版等待原客戶列 claimed、不可再領、同一勝方及版本遞增。race-2 實回 stale_version 而無更新引導，保留提示斷言。
- 新工具另跑同庫 PR。不得用重算舊原件的數字交付新版。最終兩 SHA、每瀏覽器實跑、失敗及未跑數由同版 report、PR 與派工紀錄接回。

### 分派回條範圍

[工具 d64a5228d736736c58de0f6efc049754bbfb0d52，run 53233418803 / 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53233418803/artifacts/18439074813) 收據 `43c51bdd6a7668905c4bab6fd7d4b4e857dd669c3feee426baaba2dd59a4ff08`。各 94/95，16 過、78 敗、1 未跑，65 張原圖。兩端 assign.json 與 capacity.json 的 failure 均顯示範圍錯誤。assign-1、capacity-2 的頁面已有「已處理 6 筆，分派 6 筆。」與「已分派 6 筆」，但 SourceWorkbench.tsx 的 SourceBoard 將前者放在機會來源清單的前一個兄弟元素。改以整頁精確尋找回條，清單內另外驗筆數，即使 UI 失敗也在 finally 查 cohort。重跑須核對 A-E02、S12.1-action-2、S12.1-state-2、probe-assign 及分派後零成交。

### PR 收證檢查與產品驗收

[7b2202aa9011ac1bbdf7fd3dd63bc5f29a14e0e6 的 Windows 原件](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53234681236/artifacts/18440262436) 為 run 53234681236 / 1，產品仍為上述基準，收據 `27da0bf888e3be51f1ea94c2015d0493323f2d08d379dfe1b947e5c5a66ac82a`。兩端各 65 圖、94/95，20 過、74 敗、S12.3-state-3 未跑。分派四列均過。probe-race 仍失敗。原 PR 把產品 verify 退出 1 當工具故障，兩次交審後均由 GitHub bus 退回。

`e9a6a6e5` 在上方重驗命令以 `audit` 取代 `verify` 測 PR 的工具責任。兩者共用 Python 與 Node 全量重算。audit 另外逐情境要求無工具例外、逾時或頁面錯誤，有繁中原圖及 UI 的 HTTP 回應。缺證退出 2。PR 摘要列明全部結果，有產品缺口時另發警告。手動產品驗收及母卡仍須使用 verify，只有 190 項全過才會退出 0。不得以 PR 收證成功登錄產品驗收。

舊輪原件回歸 audit 退出 0、verify 退出 1，數字不變。上述離線命令 Node 6、Python 5 全過，新增反例涵蓋工具例外、逾時、缺圖、語系、缺 HTTP 和僅有 probe。新候選須另取同輪原件，舊輪僅供重現。


## PR #799 退修 F1–F6

退修版 `a9bc16441e558bbc71024ab4dca3a98223a480c6` 的 [run 53241202391 / 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53241202391/artifacts/18443051813) 收據為 `06330e51eada46f7f0fb82647bc8eb9256ccb77a5deeea1974efedb8671c0fa3`。原報表各 94/95、20 過、74 敗及 1 未跑。Claude 發現 72 列僅以文字推斷，原分母作廢。原審查目錄為主庫 `.artifacts/ux5-attribution-dev-18-review-a9bc1644/`，含 review.md、repro2.py 與突變紀錄。

| 問題 | 原件及修正邊界 |
| --- | --- |
| F1、驗收 1、4、8 | 在 a9bc1644 根目錄執行 python3 -B 加上述 repro2.py 的絕對路徑，退出 0。同主管 decide_conversion 從 claimed 到 disputed、approved 兩次 200，原案 converted。dispute 用來源案 UI 認領及逐版裁定，reject 另走駁回，award 查核准前後歷史。rival 另查第二業務讀取權。entries 開試算及明細，refund 送調整再讀原交易。控制項及授權不足都要保留。 |
| F2、驗收 4 | capture 取 .screen 或開啟的 dialog，身分選單只取目前角色。績效另存原批欄名、列與下鑽連結。無法建立的成本、客戶實績及跨來源分布保留 not_run，不以 KPI 標題認列。 |
| F3、驗收 5 | B-N01-2/3 同查回覆、需求及送評估，另查未接、暫緩、拒絕。S12.1-action-4 以清單連結進出。S12.1-action-2 用六筆可派加一筆缺同意。S12.1-state-5 先預覽、故障、再重載，禁止重新按預覽冒充保留。S12.4-action-3 同查競爭、目前負責人及機會。redevelop 用已開案前置續測訪談及第二份契約，不抵認領後開案的 UI 要求。 |
| F4、驗收 6–7 | 每筆聯絡、規則、衝突及重播比較 M12 與 conversions 摘要及計數。對舊版解壓的 chrome 和 msedge 目錄分別指定 ATTRIBUTION_REPLAY 後執行 node --test test_attribution.mjs。只為隔離突變而模擬缺少的語系觀測及更新提示，舊版 outage 缺前置必須未跑。不得將此測試當成新收據。 |
| F5、驗收 3 | Windows 設定 Culture 及 UI override，Chrome、Edge 以 --lang=zh-TW 啟動，保留實際啟動旗標、原生必要欄位訊息、日期控制項及螢幕原件。Windows 覆寫可能需重新登入。請逐圖核對日期及午別，若仍有 mm/dd/yyyy 或 AM/PM，不得認定繁中已完成。 |
| F6、驗收 2、8、9 | draftPool 的主管讀取 company-pool-policies/current 回 404，政策面板顯示「沒有權限讀取目前公司 Pool 政策」。coverage 預演為 sales-supervisor 403。兩者不可混同。交審版以 PR head、revisions.txt、run.json 與同輪上傳原件交叉確認。 |

### 退修檢查點

工具 `545a909de1acaaa68811ec5609fb869abd399fc0` 的 [run 53265464015 / 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53265464015/artifacts/18451829285) 收據為 `3d1a63deb31814d9f686485a22a5f2c405d53f5645891814ed775816f443ff74`，兩端各 52/95、21 過、31 敗、43 未跑。audit 退出 2，release 等待清單不存在的客戶按鈕，改用 OwnershipTransfersScreen 的客戶 ID 查詢。excluded 的「負責」誤中抽屜後方表頭，改定位開啟的 dialog 內的事件 ID。correct 依 change_source_case 授權換主管。兩端 dispute.json 的主管裁定均有 200、200。promise_review 在正式活動 API 回 422 unsupported fields。兩端瀏覽器原生驗證訊息為繁中，Chrome coverage-1 顯示年／月／日及下午。較新版本需另核原生欄位及新原件。

### 原生日期欄與 M12 鍵的重現

工具 `c3210409ac98b4f8e0dd12e0ee37582eea1ba95f` 的 [run 53267026198 / 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53267026198/artifacts/18454020391) 已完成收證，收據 `92baec20dac9f7d6d886b813e6231d453437bc63cc66f7ae7c3161b5af1b7b6c`。每端 132 張，Chrome 89/95、26 過、63 敗、6 未跑，Edge 89/95、8 過、81 敗、6 未跑。兩端均已設 zh-TW，Edge 仍顯示 yyyy／月／dd。保留限制，不能認列繁中完成。六列未跑含成本、實績、跨來源、全體同步下降或預演受阻後的實際回收，不能計入實跑。

該版把 [M12 newIdempotencyKey](../../apps/admin/src/features/commissions/viewState.ts) 的 m12- 加 32 位十六進位字元當作 UUID 核對。以 ATTRIBUTION_CAPTURE 指向解壓的 evidence/chrome 執行 node --test test_attribution.mjs，修正前 25 過、entries 及 refund 兩敗。改為只有 M12 的正式 UI 命令使用該格式，兩端分別重跑 27 過，保留錯鍵、角色、版本、分支及副作用反例。新 workflow 另用本輪原件逐端執行同一組記憶體突變，不改原圖及收據。最終版 SHA 及 run／attempt 以 PR #799 的同版證據連結與原件 revisions.txt 為準。

## 第二輪退修與重跑

前兩個退修候選為 a9bc1644、0cf60ef4413b603c0d8160f73a372fcf375085d6。第二輪 [run 53268668240 / 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53268668240) 收據 99f2fb6089cabce55a5f7ac9e8fa112b92ad86edd3b4dca2a9d5fa89e956de05。獨審依據在主庫 .artifacts/ux5-attribution-dev-18-review-0cf60ef4/review.md，同目錄下列 jsdom 腳本從候選根目錄執行，使用正式元件與行程內合成資料。以下對應前表驗收 1–9，產品仍固定 72ec973a，合成橋接沒有 schema、migration 或外部端點變更。

| 觸發與驗收 | 定位、重現與修正 | 應重核原件 |
| --- | --- | --- |
| R1、R5／1、4、5、8 | refund.mjs 走 finance.tsx 的 RefundCommissionLedger，201 後可見 approved。outage.mjs 在 SourceBoard 儲存規則觸發同頁更新，故障時停送、恢復後仍可分派 6 筆。entries.mjs 截分鐘 0 筆、原截止 1 筆 87.6。三個腳本重跑均退出 0。exercise 改用上述控制項與下一分鐘截止，PreviewPanel 另用同期間兩政策比較，核准拒絕獨立判定。assess 比對狀態選項、區塊及原認列。提交歸因用 dispute 的主管畫面，規則比較用 eligible 筆數與審閱限制 | refund、outage、entries、undecided、dispute、rule |
| R2／4 | 原 22 列只有檢查名。assess 分開故障與恢復、拒絕與草稿、各篩選欄。失敗附路由、角色、錨點和實際 HTTP。test_attribution.mjs 移除恢復按鈕及衝突提示，核對原因不包含符合的子項 | report.md、race、outage |
| R3／5、8 | Controls.prepare 為 contact 指定另一維護人，另開工作清單查原案。多重變動須明示不可歸因。必要通知與重啟、正常自動續訂未收齊，B-E01、F-E05 未跑 | contact、compare、stop、claim |
| R4／6、7 | mut.mjs 舊版 S12.2-action-3 改成交摘要及分錄數仍通過。bridge 在寫後下一請求重新取帳冊，逐次比對摘要、收件及各類筆數。退款只增一筆調整。兩端 ATTRIBUTION_CAPTURE 測試對 dispute、entries、refund 逐筆突變 | 各端 JSON、Mutate actual browser observations |
| R6／1、4 | funnel.mjs 重跑退出 0。主管可查資料缺口，財會另有成本與貢獻。新增主管缺口及更正後績效頁。主管未驗的財會、補齊與改善工作另接 UX5-KPI-DEV-31 | mature、correct |
| R7、R8／3、5 | 原 Edge 日期欄 18 列與產品混算，release-4 文字早於圖片。dateLimits 逐端列出，環境限制仍阻擋 verify。capture 等時間軸載入後取圖，重讀文字、角色、路由、控制項不符即拒收 | receipt.json、release-4、兩端 PNG |
| 同版驗收 2、7、9 | Node 離線 10 過、Python unittest 5 過。Windows 結果只認 PR #799 同 SHA 的 revisions、console、verify、report 與原圖。交審摘要另記實際 run、雜湊及未驗事項。完整 CI、Claude 逐圖核對與母卡驗收分開 | PR 與派工紀錄 |

### 同版原件發現的收證錯誤

[51b20b4a，run 53280272936 / 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53280272936) 收據 18a179e64bc8e29130b373797c279a3886eada7d28a9a95326b9458eda984804。Chrome excluded-4 圖文間已分派由 0 變 6，audit 拒收，兩端突變工作通過。補等待 6 筆，截圖期間變動時丟棄記憶體圖片並重新定位，最多重取兩次，仍變動就拒收。refund-0 折行連結中心 exposed=false，改對準同列建立原批次調整按鈕。undecided-0 原先 through=0，補讀同月結原批次核對政策及期間。rival 最後一圖核對實際第二業務，保留 403 判定。此輪不交審。

## 第三輪退修

上輪候選 8d9d1b81972a84a6bf22dd585f884ef7a7995f93，Windows 53281870369 / 1。主庫 .artifacts/ux5-attribution-dev-18-review-8d9d1b81/review.md 記錄前兩版重現與修正邊界。從候選根目錄以 node 執行該目錄 rows.mjs 加 evidence 目錄參數、net.mjs、sampling.mjs。後兩者用正式元件與行程內 bridge，不啟動服務。rows 的固定標題「未斷言」只列各次寫入觀察值，須配合突變測試判斷是否有斷言。

| 驗收 | 舊版重現與本輪核對 |
| --- | --- |
| T1／1、4、8 | 舊版誤判四列。SourceRules.SampleForm 在命中與排除均能送出 200。sampling 核對兩種判定、原因及抽樣紀錄。SourcePerformance 的連結進草稿後比對原規則。假設只屬 E-N01-3。S12.1-state-1 核對預覽，競爭提示只屬 F-E04、S12.4-state-5。 |
| T2／5、8 | 原 refund 兩圖未見原額或淨額。C-E03 另看原明細 61.32 及績效，調整 -35 後缺淨額 26.32 或回寫均失敗，接 BONUS、LEDGER。S12.2-state-4 保留調整與原交易檢查。schedule 原為單一 POST，現依 generate_source 在生效前後分派兩次，逐筆核對績效下鑽及 UI、probe 的 cohort。 |
| T3／4、7 | 舊版 dispute-5 掩蓋爭議，race-3 掩蓋衝突。assess 保留失敗檢查的圖名及實際值，分支失敗沿用來源圖。原件反例核對 dispute-4、race-2 與有效維護人。 |
| T4／1、6、7 | 對認領、裁定及拒絕逐次改動 M12 與筆數。直接建立再開發機會回 409 claim_not_current，Controls.prepare 先用正式合成認領，再建立同客戶 reactivation 並讀回。只有 S12.4-action-4 使用此前置。 |
| 2、3、9 | 產品仍固定 72ec973a，無 API、migration、政策或外部整合改動。兩端逐列結果見同 SHA 的 report.md、receipt.json 與任務交接。快檢、獨審、完整 CI、母卡 UX5-ATTRIBUTION 外部驗收分列。 |
