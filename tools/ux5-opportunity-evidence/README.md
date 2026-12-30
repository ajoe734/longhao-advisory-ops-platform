# UX5-OPPORTUNITY-DEV-4 · S11 合成操作原件

交回 [UX5-OPPORTUNITY 工作包](../../project/ux-v5-workpackets/UX5-OPPORTUNITY.md) §3–5 與[原驗收紀錄](../../tests/modules/crm/ux5-opportunity-acceptance.md)。工具基底 `59835aaa1682fb0a9835142a5fd50ed126597fe9`。預設產品為 [#619 的合併版](https://github.com/ajoe734/longhao-advisory-ops-platform/commit/9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6) `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6`。工具完整 SHA、同版執行與交審記在 [PR #718](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/718) 和 DEV-4 handoff。任何一個 SHA、run 或 attempt 改變都須整輪重收。

## 重現

在工具 checkout 的根目錄用 Node 22、Python 3.12 離線執行，不需瀏覽器或服務。

~~~sh
node --check tools/ux5-opportunity-evidence/opportunity.mjs
node --test tools/ux5-opportunity-evidence/test_opportunity.mjs
python3 -B tools/ux5-opportunity-evidence/test_receipt.py -v
~~~

[Windows workflow](../../.github/workflows/ux5-opportunity-evidence.yml) 由同庫對 dev 的 PR 觸發。手動入口可用時，選工具分支，按需要明示另一個已在 dev 歷史中的完整產品 SHA。先核對兩份乾淨 checkout，執行離線測試，從產品版建置管理介面，再跑一次完整清單。僅用合成身分，不需提供帳號或金鑰。

1. 在相同 head 的工作頁記下 run、attempt、產品與工具兩個 checkout SHA，以及 **Collect** 日誌的 `Receipt SHA256`。下載 `ux5-opportunity-edge-RUN-ATTEMPT`，保留原始壓縮檔。不可用下載檔自算的收據摘要代替日誌。
2. 在相同工具 SHA 的 checkout 根目錄執行下列核對。將變數設為上一步記下的值，`OUT` 指向解壓目錄。
   ~~~sh
   python3 -B tools/ux5-opportunity-evidence/run_opportunity.py verify \
     --output "$OUT/evidence" --product-sha "$PRODUCT_SHA" --tool-sha "$TOOL_SHA" \
     --run "$RUN" --attempt "$ATTEMPT" --sha256 "$CONSOLE_SHA256"
   ~~~
3. 從 `evidence/report.md` 逐列查 `ID.json` 與全部 `ID-步驟.png`。Claude 第一輪逐張比對畫面、繁中字形、可見焦點、遮擋、裁切、操作前後值、拒絕與原案副作用，一次列完所有問題。若退修，沿用本表 ID、前後 SHA、原件及重跑結果。主圖把第一個必要文字捲入視口並檢查位置及遮擋，其他文字和元件核對同一已渲染區域，部分需捲動才看得到。
4. `receipt.json` 含每項斷言、原因與檔案 SHA-256。驗證會重讀原始觀察、重算各項結果與報告、核對 [screen ledger](../../project/reviews/2026-12-15-ux5/screen-acceptance.json) 及 PNG 尺寸、資料與 CRC。外部日誌摘要保護檔案組合，無法單憑摘要證明圖中語意。成功退出 0，產品失敗或缺情境退出 1，工具、環境或完整性錯誤退出 2。失敗仍上傳可取得的原件，若在收集前中止則沒有該輪收據。缺情境列 `not_run`，失敗列 `failed`，工具異常另列 `tool_error` 或全域錯誤，均不得當成通過。

## 驗收項與判定依據

`opportunity.mjs` 的 `plan` 固定清單，`execute` 操作正式 App，`capture` 留下視窗原圖及可見文字，`evaluate`、`commands`、`target` 重驗 HTTP 和畫面。依產品版 `apps/admin/src/screens/operations.tsx` 的 WorklistScreen、OpportunityRoute，沿用 `#/crm/worklists` 與 `#/crm/opportunities/:id`。角色取自同版 dev-identities，按實際請求比對 actor，權限由正式 M10 handler 判斷。來源、規則與聯絡結果依 `config/rbac-matrix.csv`、`sourceApi.ts`、`apps/api/src/modules/crm/{http,ux_sources,service}.py`。

| 畫面與元件 | 狀態及原件 ID | 操作與關鍵判定 |
| --- | --- | --- |
| S11.1 SourceWorkbench | 正常 normal | 主管預覽 S01 六筆，分派、由清單開啟同一機會 |
| S11.1 | 無候選 empty | S03 來源正常、時點、零候選、無補名單操作 |
| S11.1 | 資料載入失敗 outage | 來源中斷期間不可計算，恢復後重載同一批事件 |
| S11.1 | 規則尚未核定 policy | S07 可閱試算，禁止預覽分派，另送命令 409 且零派案 |
| S11.1 ScreeningDrawer | 聯絡限制 stop | 服務人員記停止聯絡，抽屜展開排除條件，六筆只派五筆 |
| S11.2 SourceCasePanel | 待聯絡 pending | 非承辦畫面及寫入皆 403，承辦開原案，零聯絡且版本未變 |
| S11.2 | 等客戶回覆 waiting | 暫緩、重開原案、需求確認、送評估，完成適合度再評估才提出固定報價 |
| S11.2 | 原服務問題未解 complaint | 連回正確申訴，限制聯絡與報價，結案仍需客戶確認 |
| S11.2 | 不適合／拒絕 declined | 選客戶拒絕並二次確認，機會結束且同契約權益有效 |
| S11.2 SourceStatus | 多人同時更新 conflict | 同一承辦雙視窗競爭，412 比較差異後重套草稿。丟失成功回應後禁止另送，查原筆須同角色、物件、版本、內容、鍵與回應，回讀只增加一筆 |
| S11.3 SourceRules | 草案 draft | 建 v2、試算六筆，v1 保持生效，沒有派案 |
| S11.3 | 資料用途不符 purpose | 選用未核准的投資獲利，阻擋試算及 409，移除後可操作 |
| S11.3 | 抽樣不合格 sample | 列出誤判客戶與原因，另一主管核准被拒，修訂清除舊樣本 |
| S11.3 SourcePerformance | 核准生效 approved | 提出人自批 403，第二主管核准排程，跨生效時點後收新事件，分派首批，從歷史頁核對舊六新一 |

## 範圍與限制

沿用 `apps/admin/tests/opportunity-layout.test.mjs` 的無監聽埠攔截傳輸和 `source-opportunity.test.mjs`、`qa/test_ux_v5_opportunity.py` 的操作。為保留原始 HTTP 回應，`run_opportunity.py#bridge` 使用同版 `opportunity_bridge.py` 組好的 FastAPI app、TestClient 與 Controls，逐狀態隔離。合成會員由 onboarding 取得有效契約。上游事件、政策輸入、測試時鐘、外部供應者及儲存環境為合成。使用者介面請求標 `ui`，直接讀回與拒絕探針標 `probe`，保留請求本文、If-Match、冪等鍵、HTTP 狀態、原始回應本文、ETag、重播標頭、請求失敗與輸入紀錄。身分清單、授權標頭不入檔。衝突案例僅中斷回應，伺服器已執行命令。

[已知缺口](../../tests/diagnostics/ux5-opportunity-subflow-exceptions.md) F-E01 付款未知與 F-E02 未核定重扣交 UX5-REFUND-DEV-6，F-E04 明示不續約與原約服務交 UX5-SUBSCRIPTION。聯絡結果查原筆不涵蓋付款查原交易。沒有產品、契約、migration 或正式設定變更。未驗 PostgreSQL、外部供應者、公司政策或 UC-11 全流程。原件供母卡判定 `operational_acceptance_sha` 及撰寫 `ux_v5_acceptance_report`，工具不登錄任何驗收。
## 開發驗證記錄

| 工具版與證據 | 觀察與處理 |
| --- | --- |
| [1c4d5976527560f7509fc94d2b48c19a9f9ac893 首輪](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52430573233) | 離線 Node 24 過、Python 10 過。Edge 報 8 過、6 失敗、0 未執行。原件 18106707113，收據 5cd958136a980aa836b925c31738d465482e60a0984148884fca7ca6c25d1ed4。下載後原工具 verify 退出 1。 |
| 分派未回應時讀取結果 | S11.2 全五項與 approved 的原始 POST 皆為 201。工具用「已處理」片段，誤中既有規則說明，過早判斷結果，六項無法據此判定產品。保留舊輪。submitGeneration 改成等相同來源 POST、精確回執與更新筆數。新增延遲回應重現、原圖對應操作時序、GET 物件與圖檔損壞分類測試。離線 Node 28 過、Python 10 過，退出 0。 |
| 同版重跑 | 以 PR head 對應的 Windows artifact、Quick checks 和 handoff 為準。收據逐項記錄實跑數、略過數、失敗原因、雙 SHA、再驗命令與原圖位置。 |
