# UX5-KPI-DEV-28 · S21.4 收證與母卡接回

產品與基準固定 `04403c090d633c0a865cdd1f23fa7d3928461351`。工具版本取 PR head 完整 SHA，見 workflow 摘要及 receipt.json。接回 [UX5-KPI W01–W06](../../project/ux-v5-workpackets/UX5-KPI.md) §4–5。只新增本目錄五檔與 [同庫工作流程](../../.github/workflows/ux5-kpi-evidence.yml)。沒有產品、共享 runner、契約或 migration 變更。移除工具即可回退。原卡候選不動。

## 差異及接回位置

[UC-21-H](../../docs/ux-v5/text/UC_21.txt) 第 334–377 行。UX4 的 qa/test_ux_v4_analytics.py 與 tests/e2e/ux5_uat/receipt.py 的 analytics_steps、analytics_evidence 保留。後者只驗十項唯讀觀察（缺口摘要及經濟、合成摘要及經濟、成本明細、受限摘要、兩個明細拒絕、銷售畫面及 API 拒絕），並要求零寫入。下表「已符合」限所列能力。瀏覽器實測結果以本 PR 同輪兩份原件為準，未產出前均未測。

|項目／狀態|UX4 與固定版差異|實測與受限範圍|
|---|---|---|
|N01-1 資料可比|需修改，既有只看合成成本|AnalyticsCohortFilter 選 S01、online@offer-2026.11、規則 1、12/10。離線核六筆有效指派，含退款、拒絕、無法聯絡、申辦失敗、未聯絡、已聯絡。原價續約及流失不在這批，SUBSCRIPTION 仍須另驗|
|N01-2 收入與品質|需修改，合成對帳已符合|control 獨立核實收 10200、認列 5800、退款 300、五類成本 800.01、貢獻 4999.99。正式同期清冊缺，不能據此認定正式淨貢獻。客戶實績未知，擴充政策另讀|
|N01-3 來源|已符合成本合成下鑽，案件需修改|cost-drill 六個 MOCK 來源與 N01-3 六個 M10 案件分開。核批次、指派 ID、版本、分母及畫面來源。結果上下文仍待擴充契約|
|N01-4 建立|缺正式承接|FunnelScreen 只傳 fetcher。AnalyticsImprovementHandoff 可開草稿，無 port 時不可核對及送出。未成立就無合法競爭版本或原鍵，conflict、unknown、recover 留 not_run|
|N01-5 期後比較|缺正式回讀|12/28 另查原母體，檢查比較入口。沒有 work_id 即無改善前後留存、客訴、退款及貢獻結論。退款前後快照不計改善成果|
|E01 未成熟／不足|需修改|早期門檻 3、六筆待結果、無排名，成熟再選原群組。離線分母六、退款後分子零。無獨立排名按鈕可測停用|
|E02 成本或實績不足|已符合缺口提示，缺派補與恢復|AnalyticsDataGaps 未接 dataGapPort。dispatch 檢查責任人與派補，replenished 再查已接通資料。沒有來源不得回填|
|權限受限及共用恢復|已符合唯讀隔離，寫入未測|service-agent 無成本下鑽，sales 403、重試及無明細。未接通時不得宣稱寫入權限、版本或未知結果恢復通過|

## 重跑及證據

在產品根使用 Python 3.12、requirements-dev.txt、可編輯安裝 apps/api、time-machine==2.19.0 及 Node 22。授權 hosted 環境才可啟動服務。VM 只跑以下無監聽檢查。

```sh
(cd tools/ux5-kpi-evidence && python3 -B -m unittest test_receipt && node --test test_kpi.mjs)
python3 -B tools/ux5-kpi-evidence/run_kpi.py --sources
```

本機以上依序 6、2 項通過及 S01 synthetic source controls passed，退出 0。來源使用 DEV-25 的 _build_s01_six_outcome_cohort，拒絕替換宿主 constructor。固定建置起點 12/10 04:00 UTC，建置期間保留事件先後（全凍結導致 M10 422 evidence_insufficient）。三次查詢各凍在 CLOCKS 所示時間。正式 create_app、TestClient、記憶體合成來源。DEV-24 成本 port 保持宿主原狀。DEV-26/27 的 _extended_service 只做擴充政策與沖回前後對照，未套 remaining-contracts.patch。v4_published 為 ux4-kpi-v2，擴充版本見 EXTENDED。沒有正式外部供應端或 PG 驗證。

同庫 PR 觸發 Chrome 與 Windows headed Edge 各自獨立世界。下載同輪 kpi-chrome-* 及 kpi-msedge-*，各保留 console.txt、product/evidence 下 world.json、early/mature/after.json、原始 PNG 與 receipt.json。用 Actions 日誌的 Receipt SHA256 各自作外部錨點。逐列看 result、reason、missing、controls、text、before/after 及 http 的身分、路徑、查詢、版本、鍵、本文與回應，不存授權標頭。failed 或 not_run 皆退出非零，即使原件完整。配對驗證命令如下。

```sh
python3 -B tools/ux5-kpi-evidence/run_kpi.py --pair "$RUN_ID-$ATTEMPT" "$TOOL_SHA" chrome/product/evidence "$CHROME_DIGEST" edge/product/evidence "$EDGE_DIGEST"
```

請 Claude 同 SHA 首輪逐圖核對遮擋、可讀性、欄位、按鈕及原件，集中列全缺陷。保留 UX5-FOUNDATION、ATTRIBUTION、SERVICE、LEDGER、BONUS 及母卡其他相依。正式來源、派補、改善、讀回交既有責任卡。qa/test_ux_v5_analytics.py 或 apps/admin/tests/ 的正式測試位置仍由原責任人完成。兩項 required_acceptance 保留，合併、完整 CI、獨審及治理核定前不登錄。權限矩陣、緊急處置、服務水準、備援目標、通報及保存政策仍缺具名核定。

## 首輪實跑與修正

[52322203248 第 1 輪](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52322203248) 工具 229dd0ed0b57102a12138ca691d63ecae13bdd91。Chrome、Windows Edge 各 7 通過、6 失敗、3 未執行，原件檢查通過，完整性退出 1。兩邊 E01、N01-1、N01-3、E02、control、cost-drill、restricted 通過。N01-2 同期成本不足，N01-4、dispatch、N01-5 無正式入口，replenished 無補件，競爭、未知、恢復無原請求。denied 已見銷售 403 與提示，但等待整頁 networkidle 超時，尚未操作重試。本次修正 kpi.mjs open 與 denied，改等拒絕提示及實際重試回應，run_kpi.py denial 要求兩個相異 correlation、同範圍、同角色、同 403。新輪獨立核對，不沿用舊圖。

## PR #701 第二輪與 G14 退修

工具 `b50352666742146ae6e32e844536b541fa12f47a` 的 [52322942583 第 1 次執行](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52322942583) 保留兩份獨立判決。Chrome 和 Windows Edge 各 8 passed、5 failed、3 not_run。每份 13 張圖。依上方命令以 `52322942583-1` 與下列日誌摘要重驗，兩份原件、清單和配對一致，完整流程以 `incomplete UC-21-H` 退出 1。denied 的 403 與重試均已核實，其餘七項通過列同首輪。

| 通道 | Receipt SHA256 |
|---|---|
| chrome | `86f6810996abb627855101604dca4fa900f3f8609864277a57cf7d5190e5597e` |
| msedge | `bd7553c156dfae2cde6e788f49109f297e971bc9959fa841e0d9a69819f8d672` |

以下逐項交回 UX5-KPI，由母卡協調來源卡。此表不變更來源卡狀態。

| 列 | 實測結果與接回位置 |
|---|---|
| N01-2 | failed，正式同期成本 unavailable。LEDGER、BONUS 核清冊與追調，SERVICE 補服務成本來源 |
| N01-4 | failed，無正式改善承接入口。KPI 接改善 port，ATTRIBUTION、SERVICE 接目標工作 |
| dispatch | failed，無正式派補入口。KPI 接資料缺口 port，來源模組承接責任人 |
| replenished | failed，補件後來源仍 unavailable。LEDGER、BONUS、SERVICE 供正式來源後由 KPI 重查 |
| N01-5 | failed，無改善工作回讀入口。KPI 依工作識別碼接 ATTRIBUTION、SERVICE 的同群組結果及帳務來源 |
| conflict | not_run，工作建立後才有競爭版本，由 KPI 及目標模組重驗 |
| unknown | not_run，缺可送出的正式請求，由 KPI 與 FOUNDATION 驗證結果未知狀態 |
| recover | not_run，缺合法原請求，由 KPI 與 FOUNDATION 驗證原鍵、版本及內容重送 |

[原 quick-checks](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52322942548/job/161822191271) 在 G14 退款預覽收到 409。合併提交 `effa855ae525222b1742404255a09a513a870d35` 保留原工具提交，納入 [#692](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/692) 的 dev `640649903569935fa3451967f363dddb0c3f2010`。CRM 的 earned_refund_window 使月末認列足以退款，未改固定產品 SHA。原失敗單測重跑 1 passed，退出 0。重驗命令如下。

```sh
export PYTHONPATH=.:apps/api/src
python3 -B -m pytest -q tests/modules/crm/test_ux5_attribution_crm_flows.py::test_g14_a_partial_refund_after_termination_keeps_the_original_ruling --tb=short
python3 -B -m pytest -q tests/modules/crm --tb=short
```

新工具候選由 PR head 與當輪 receipt 綁定。逐張獨審須取新輪兩份原件。舊輪、合成對照與 G14 通過均不能補足產品或治理缺件。

## PR #701 收證提交 A 與紀錄提交 B

歷史重現。從 effa855a 到 `189a21000aa8b76f1198bb466e2b303ed1d25a5e` 僅改本 README，仍觸發 [52402420922/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52402420922/attempts/1)。Chrome 162093964289、Windows Edge 162093964693 各 8 passed、5 failed、3 not_run，共 26 張圖，兩端 Verify against console digest 失敗。這批僅留歷史，不能用作新 A。

A 的兩份原件各經 verify 核對後，日誌會先輸出 KPI_RECORD，再以完整流程結果決定退出碼。任何 failed 或 not_run 仍退出 1 並上傳原件。B 只在本檔附一個語言為 kpi-record 的 Markdown 圍欄，依 chrome、msedge 順序逐行貼上兩份 KPI_RECORD 後的完整 JSON。不得只貼統計。B 的兩個 job 都先跑離線測試。run_kpi.py 的 followup 查完整祖先及區間變更，parse_record 核對兩份固定欄位及 PLAN 順序。hosted 用當次 GitHub 內建唯讀權限比對原 workflow、同庫 head、run/attempt、兩個 job 結論與日誌逐列原文。未能核實即重新採集。紀錄模式列出原失敗及未執行項，不構成產品通過。獨審仍須核 A 原件、B 完整差異及兩者間變更。

回歸提交 2acedc62 的 test_receipt.Record 在舊工具缺三個入口，新增後 Python 9 項及 Node 2 項通過，退出 0。涵蓋錯版、跨輪、缺列、重複、未知欄位、竄改結果與摘要、額外檔案改後還原。未改產品斷言、共用 CI 或資料結構。

[52416569949/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52416569949) 的 239c11371f2da8e5f35c3fc42e73ef814f7a4387 在 Windows job 162141559021 離線檢查即失敗，不能配對。test_receipt.Record.test_readme_followup 用 CRLF 重現 expected one record block，修正 followup 讀 git blob 的換行處理後 LF、CRLF 均通過。未變更原件或收據摘要計算。

## A 原件與 B 核對

[52416801044/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52416801044/attempts/1) 的 [Chrome 162142348706](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52416801044/job/162142348706) 與 [Windows Edge 162142348283](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52416801044/job/162142348283) 各 13 張原圖。下載 kpi-chrome-52416801044-1 和 kpi-msedge-52416801044-1，以兩份日誌摘要依上方 --pair 重驗，原件、清單與配對一致，完整驗證 incomplete UC-21-H 退出 1。每端 8 passed、5 failed、3 not_run，逐項原因與接回責任同上方八列。同期成本、改善建立與期後回讀、派補與補件缺失，衝突、未知及原請求恢復未執行。不得登錄正式驗收。A 離線 Python 9、Node 2、--sources 均退出 0。B 只補本節。請 Claude 對照完整六檔及 A 的 26 張圖，治理缺件仍交 UX5-KPI。

```kpi-record
{"channel":"chrome","round":"52416801044-1","product":"04403c090d633c0a865cdd1f23fa7d3928461351","tool":"4fbb85c3abdb62a5acb40480a3bcd689018c1a82","receipt":"1359f334f3a49052fb3f3a5d804bc80346fb4af95242715b1dceb111d9fbf357","rows":[["E01","passed"],["N01-1","passed"],["N01-2","failed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-5","failed"]]}
{"channel":"msedge","round":"52416801044-1","product":"04403c090d633c0a865cdd1f23fa7d3928461351","tool":"4fbb85c3abdb62a5acb40480a3bcd689018c1a82","receipt":"7b7644e3f0c1327b16133ebaf4bf36331974f3d0fc6c3291d608d8186b4d60b9","rows":[["E01","passed"],["N01-1","passed"],["N01-2","failed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-5","failed"]]}
```
