# UX5-CATALOG-DEV-16 · Windows 合成收證

接回 UX5-CATALOG。本輪工具基底為 `dev@640649903569935fa3451967f363dddb0c3f2010`，歷史起點為 `04403c090d633c0a865cdd1f23fa7d3928461351`。受測產品固定為 [#654 合併版 313f3a1fdd0eb69b8635773cbe96caff33ff767c](https://github.com/ajoe734/longhao-advisory-ops-platform/tree/313f3a1fdd0eb69b8635773cbe96caff33ff767c)。工具完整 SHA、代管執行與相鄰候選的驗證紀錄見 [PR #697](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/697)。

依 [原驗收紀錄](../../tests/modules/catalog/ux5-catalog-acceptance.md)、[UC-02](../../docs/ux-v5/text/UC_02.txt)、[S02.1](../../docs/ux-v5/text/S02_1.txt) 與 [S02.2](../../docs/ux-v5/text/S02_2.txt) 核對。產品的 `apps/admin/tests/catalog-layout.test.mjs` 留存全頁原圖，補測以同版 `catalog-host.mjs#backend` 走建置後的 App 與正式 HTTP handler。下表列收證要求，實際結果以同一輪兩瀏覽器的收據為準。

| UC-02 | 主案檢查點 | 補測動作與判定 |
| --- | --- | --- |
| A-N01 | S02.1-source、S02.2-denied、S02.1-sync-unknown | 產品、研究、法遵依序決定。核定不代替分析師確認。原筆兩次查同步由無回執轉會員可見，沒有再核定 |
| A-E01 | S02.1-quarantined、S02.2-quarantined、S02.1-repaired | 另測展示權、費用、交易證據缺漏時禁止送審。補證另版核定，保留舊件 |
| A-E02 | S02.2-returned-schedule 僅涵蓋排程 | 研究退回附理由，產品修改說明，原 Pool 另版重送與核定 |
| B-N01 | S02.2-risk | 風險調高，未備方案擋下。核定後僅交接受影響服務與待簽件 |
| B-E01 | S02.2-copy-1/2、S02.1-copy-1/2 | 純說明修正另版核定，無全員重評 |
| B-E02 | S02.1-recheck、S02.2-recheck | 處理未決先暫停，研究重查後核定處理計畫，個案待決仍未恢復 |
| C-N01 | S02.2-limited、S02.2-resumed | 新售與既有服務分別處理，僅恢復指定有效服務，過時訊號不補發 |
| C-E01 | S02.2-limited | 研究確認之前仍受限，確認後由法遵主管另決 |
| C-E02 | S02.2-resumed、S02.2-no-active-services | 已終止或退訂者不恢復，核對原決定及排除清單 |

| 畫面 | 原圖與文字依據 |
| --- | --- |
| S02.1 待審 | S02.1-source 另取 pending-review，待核定版本、必要資料齊備 |
| S02.1 資料暫不可得 | performance-unavailable，來源資料載入失敗、最後可靠時點。沿用 catalog-subflows 的績效缺值投影，禁止以零代替 |
| S02.1 來源未驗證 | source-unverified，缺展示權、績效費用口徑及交易證據，禁止送審 |
| S02.1 暫停新訂閱 | new-subscriptions-limited，既有服務待人工評估、歷史可查 |
| S02.2 可核定 | approvable，法遵可選核定或退回，核對差異與影響 |
| S02.2 來源改變 | source-changed，送審後來源已變更，舊件不能核定，保留 409 |
| S02.2 權限不足 | denied 的提示稱只顯示摘要，產品營運仍可開啟退修及暫停評估（denied-return、denied-pause）。檢查清單、選擇及確認均無核定入口。獨立核定請求預期 403，另驗證工作區與服務影響範圍拒絕 |
| S02.2 同步未知 | 原產品由 S02.2 核定，S02.1 的 ListingOverview 顯示 sync-unknown 與查原目錄同步。並取同筆 S02.2 核准摘要及查回前後原圖，區分畫面位置 |

本卡不更動產品、測試、契約、migration 或公司設定。正式身分、外部固定實作、供應商與公司政策仍待驗。母卡依獨審與同版結果處理 `operational_acceptance_sha` 和 `ux_v5_acceptance_report`，本工具不登錄驗收。

## 重跑與核對

在本目錄以 Node 22、Python 3.12 執行下列離線檢查。無需啟動網站、瀏覽器或資料庫。

```sh
node --check catalog.mjs
node --test test_catalog.mjs
python3 -B -m unittest -v test_receipt
```

代管執行限同庫對 dev 的 PR。兩份 checkout 分別核對 PR head 與產品完整 SHA。Windows 在產品目錄執行 `node --test --test-reporter=tap --import=<catalog.mjs 的 file URL> apps/admin/tests/catalog-layout.test.mjs`，預載器只選擇瀏覽器通道、讀出實際執行檔與版本、記錄請求。主案與補測各有獨立 TAP，同次收集綁定 channel、run、attempt、兩份版本及隨機輪次。重新收集須整輪執行，不從失敗輪次挑圖補件。

1. 從同一 run 及 attempt 下載三個 `catalog-CHANNEL-RUN-ATTEMPT` artifact。對照 GitHub checkout 日誌、PR head 和收據。從各 Windows 工作的 Collect 日誌取 `Receipt SHA256`，不要從下載檔重算作為信任依據。在各自解壓根目錄，以該工具完整 SHA 的腳本驗證。
   ```sh
   python3 -B /path/to/tool/tools/ux5-catalog-windows/run_catalog.py "$CHANNEL" "$RUN" "$ATTEMPT" "$TOOL_SHA" --verify "$CONSOLE_SHA256"
   ```
2. 開啟 `evidence/313f3a1fdd0eb69b8635773cbe96caff33ff767c/report.md`。每列連回操作 JSON、原件與斷言，`receipt.json` 封存各檔摘要。主案保留 1440×900 視窗的全頁 PNG，補測另外拍攝 1440×900 原圖。核對文字、按鈕、繁中字形、遮擋、裁切及版本。S02.2 核准摘要須與 S02.1 的查原筆狀態成對閱讀。補測的績效缺值只在回傳清單投影為 null，其餘決定、授權及拒絕均由產品執行。身分、時點、來源、服務關聯、對外回執及記憶體儲存為合成環境。
3. 主案和補測各自完成才可採認。任何失敗、略過、缺件、名單或摘要不符均使工作失敗。依報告首個失敗步驟、`catalog.tap`、`supplement.tap`、對應 JSON 的 failure、最後一次請求及失敗圖定位。主案只有一個案例，整案失敗時九列都失敗。圖檔錯誤按共用標籤歸入各列。補測能從完整 TAP 和退出碼確定失敗案例時，該案所有關聯列及狀態失敗，即使 JSON 先寫了 passed。無法定位時該組相依結果都失敗。缺少補測操作資料且無已知失敗時標記 not_run 並附原因。保留原件交回 UX5-CATALOG，重跑同庫 PR 同版工作流的全部工作。
4. Linux 的 `regression.json` 列出 `qa/test_ux_v5_catalog.py`、`tests/modules/catalog` 的獨立 pytest 結果及 DOM TAP。組裝、權限、復原、PG16 是同批 JUnit 子集合，不能加總。PG16 由原 cluster fixture 載入正式 migration 與提案，核對實際 server_version、host、重啟及恢復測試。比對 Regression SHA256、原始 JUnit、TAP 及退出碼。

## §0.7 開發證據

### #697 首輪退修與產品差異

Codex2 審查候選 `12e884dcf2dfe6ea1db0844c8920e38ec06379db`，原件取自 [52388679387 第 1 次執行](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52388679387) 的 Chrome 18086804964、Edge 18089397128。以下舊版重現使用原件的暫存副本。新版以同一工具 SHA 的收據和 PR §0.7 結果為準。

| 觸發與依據 | 舊版重現與修正 | 回歸與接回 |
| --- | --- | --- |
| ① `catalog-layout.test.mjs:324–335` 在 S02.2-recheck 後仍核對核定、交接及失敗清單 | 兩端保留全部 PNG，主案改為 not ok 1、pass 0、fail 1、退出 1，舊版 collect 仍報九列 passed。補測 JSON 先寫 passed 也會誤報。修正於 `e37caf1a06e2051dd17cfd3c0b93638eb7a93621`，收集與驗證共用 results，兩端同一反例均九列 failed | `python3 -B -m unittest -v test_receipt -k test_collect` 的前四案在舊版共七個失敗，退出 1，修後全過。另驗主案摘要、略過、退出碼、共用缺圖與錯圖、補測、正常收據。報告與原件一併驗證 |
| ② `CatalogWorkbench.reviewActions`、`CatalogReviewConfirmation` 與 `PortfolioCatalogService._allowed_actions` | 兩端副本在送審與重讀回應加入 compliance_approved、提示下加入「選擇核定此版本」，舊版 check_trace 接受。修正於 `ae4159da081e6726ae40c5239623e1abb311a978`，approval 匹配真實清單與表單按鈕並開啟兩項可用動作後取消。另經合成 HTTP 驗證產品營運核定收到 forbidden 403，研究仍從相同版本接手，再由法遵核定一次 | `test_catalog.mjs` 與 `test_product_cannot_approve_from_either_entry` 檢查錯誤入口、權限回應、版本及角色。S02_2.txt 要求只顯示審查摘要，實際仍可退修及評估暫停。提示與設計差異交回母卡，未觀察到越權核定 |
| ③ 畫面待處理與合成限制 | `features/catalog/styles.css:9–18` 三欄交界處，unscoped.png 預覽與中欄文字重疊，x 約 712 遮住兩個下拉箭頭。risk.png、pending-plan.png 與 S02.2-risk.png 也有跨欄。主案全頁與 outsider.png 頁首 undefined/14，`catalog-host.mjs:125` 的合成 ready 缺少 `App.tsx:132` 讀取的 loaded_modules | `report.md` 分列合成行為與待處理畫面。保留原圖，請 UX5-CATALOG 核對提示、欄寬與合成資料，並由獨審逐張檢查新版。未修改產品、主案或原圖 |

### 歷史開發紀錄

| 觸發條件 | 實作與核對 | 結果與限制 |
| --- | --- | --- |
| 新增工具，基底無既有收證器 | 上表對應 `catalog.mjs` 的十組操作、`run_catalog.py` 的 ROWS、STATES、TEXT、check_requests、check_main | `74feb562400b55bcfb2e9e1f089a0bcea6b1da3b` 上列離線命令退出 0，Node 3 過、Python 7 過，無略過。離線合成收據只驗工具 |
| 缺列、重複、錯版、混入不同輪次、變造圖或刪文字 | test_receipt 連外層摘要重算再驗結構。另查 403、409、查原核定、限制與終止排除。test_catalog 驗證通道、請求與畫面缺字 | 初跑 Python 6 過 1 敗，前一變造未還原收據，已逐例重封、重跑。VM 未啟動服務、瀏覽器或 PG |
| 正式驗收與獨審 | [代管工作](../../.github/workflows/ux5-catalog-windows.yml)，由 Codex2 逐張檢查並一次列出所有問題 | 同工具 SHA 的 PR 紀錄補列代管結果，完整 CI、審查與合併另由候選流程核對。此檔不宣告兩項母卡驗收通過 |

### #697 代管環境修正

[52279550651](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52279550651) 的工具 `c68333446be3f7f1193c8179dfecae66b87ea09c` 在兩台 Windows 都於 npm install 退出 127。使用 --prefix 時 npm 在 checkout 上層找 package.json，兩個瀏覽器均未執行。改以 product/apps/admin 為安裝與建置工作目錄並保留日誌。另檢查兩份 TAP 內的實際輪次及主案關閉瀏覽器時留存的全頁摘要。刪除或替換其一再重算外層摘要，離線驗證仍拒絕。修正後離線 Node 3、Python 7 過，退出 0。

### #697 補測定位

[52279976519](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52279976519) 工具 `77422984b083685c9a11be6f18385710170372c0` 的 Chrome 18042803378、Edge 18042759988 原件同樣為主案 1 過 0 略過，補測 7 過 3 敗 0 略過。下載核對兩份 supplement.tap、操作 JSON 及失敗步驟，該輪不得採認。

| 觸發 | 定位 | 修正與回歸 |
| --- | --- | --- |
| 補證後找不到 v2 送審、409 後找不到新來源 | evidence.json 僅第一次 GET，change.json 停在 catalog_source_changed 409。同角色重訪相同 hash 網址未讀清單 | catalog.mjs 的 reloadSource 點 CatalogWorkbench 標頭的重新載入，等第二版出現。check_requests 拒絕缺少重讀或以舊版核定 |
| 最後可靠時點比對 | unavailable.json 顯示 2026/12/19 下午4:00:00，Node Intl 期望日期後為窄空白 | 沿用 PortfolioSourceDetails.formatTime 的瀏覽器 Intl，另以 TEXT 比對完整台北時間。改成下午4:30:00 的反例會被拒絕 |

離線 Node 3、Python 7 過，退出 0。前一輪 52279550651 的 Linux QA 35、目錄 419、DOM 138 過，含 PG16 41，均 0 敗 0 略過。該輪結果不拼入新版收據。
