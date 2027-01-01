# UX5-KPI-DEV-31 · UC-21-H 與 S21.4

產品固定 `c0fdbf2e05f36f2b6aa9fe16201359bbd4086915`，含 DEV-29 及 DEV-30。工具使用收證 PR head。以下 DEV-28 觀測及收據僅供歷史追溯。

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
python3 -B tools/ux5-kpi-evidence/run_kpi.py --sources --component
```

本機以上依序 Python 14 項、Node 2 項通過，另有 S01 synthetic source controls passed 與含正式元件的 Node 3 項通過，退出 0。來源使用 DEV-25 的 _build_s01_six_outcome_cohort，拒絕替換宿主 constructor。固定建置起點 12/10 04:00 UTC，建置期間保留事件先後（全凍結導致 M10 422 evidence_insufficient）。三次查詢各凍在 CLOCKS 所示時間。正式 create_app、TestClient、記憶體合成來源。DEV-24 成本 port 保持宿主原狀。DEV-26/27 的 _extended_service 用於擴充政策、沖回前後對照及正式比較控制，未套 remaining-contracts.patch。v4_published 為 ux4-kpi-v2，擴充版本見 EXTENDED。沒有正式外部供應端或 PG 驗證。

同庫 PR 觸發 Chrome 與 Windows headed Edge 各自獨立世界。下載同輪 kpi-chrome-* 及 kpi-msedge-*，各保留 console.txt、product/kpi-evidence 下 world.json、early/mature/after.json、原始 PNG 與 receipt.json。用 Actions 日誌的 Receipt SHA256 各自作外部錨點。逐列看 result、reason、missing、controls、text、before/after 及 http 的身分、路徑、查詢、版本、鍵、本文與回應，不存授權標頭。failed 或 not_run 皆退出非零，即使原件完整。配對驗證命令如下。

```sh
python3 -B tools/ux5-kpi-evidence/run_kpi.py --pair "$RUN_ID-$ATTEMPT" "$TOOL_SHA" chrome/product/kpi-evidence "$CHROME_DIGEST" edge/product/kpi-evidence "$EDGE_DIGEST"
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

## Claude 退修 aa0c9fc981cdd383042a54c38f127226029cb6f4

舊 A 4fbb85c3abdb62a5acb40480a3bcd689018c1a82 的 [52416801044/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52416801044/attempts/1) 及舊 B 只供追溯。舊 dispatch 未展開清單，不足以判斷派補入口。新 A 必須重新收證。固定產品 SHA、母卡與治理邊界見上。原件須在同庫 PR 取得。B 僅在核實新 A 後附紀錄。

|觸發情境|定位與舊版重現|修正與離線證據|
|---|---|---|
|1 派補|AnalyticsDataGaps 的 open 控制掛載。舊版已接 port 時按鈕 0，點查資料缺口後 1|kpi.mjs dispatchGap 先核清單內服務成本與貢獻，選 economics，正式元件實送 M14 派補|
|2 衝突、未知及恢復|AnalyticsImprovementHandoff 的 Proposal confirmed 沒有返回編輯、核對、送出。衝突後也不可編輯|propose 關閉重開及重填，同一快照送舊版，未知前重載正式宿主並重選原群組。測試見建立 1、衝突 1、未知 2、recover 原鍵原文 2。write_evidence 比對來源、版本、409/412、回應遺失與副作用|
|3 標頭|AnalyticsImprovementHttpPort 的 sendSubmit、sendDispatch 只在本文傳 expected_version，舊 write_evidence 發生 KeyError|缺標頭明存 null。checkHeaders、checkReplay 與 Python 具名拒絕。依 docs/09-api-events.md §5.1，既有目標仍須 If-Match。改善 Idempotency-Key 另須開 sendIdempotencyHeader。兩項契約缺口交 UX5-KPI，工具不補造標頭|
|4 期後比較|退款完成時間會誤中退款。ComparisonSummary 只顯示單一指標的基期、觀察期及差額|以同輪 N01-4 工作選取比較，僅在既有改善觀察期比較內的結果段落驗基期、觀察期、留存、客訴、退款、貢獻。test_quality_only_in_comparison 確認四項全缺，交 UX5-KPI 接品質來源|
|5 正反例|26006802 的 test_writes 對舊驗證器會因放行錯誤派補範圍失敗|c01c938c 補 dispatch、conflict、unknown 與既有 recover 檢查。7048ef59 起 test_kpi.mjs 以 Vite 記憶體建置、jsdom 掛載正式 AnalyticsWorkbench 和兩個 HTTP port。使用 TestClient 全新合成讀取，模擬目標版本、預覽及寫入端、遺失回應。沒啟動服務，無外部或真實寫入驗收|

舊版重現命令為 node /tmp/kpi28-review.G88s/probe.mjs "$PWD" "$P" "$OLD_CHROME_EVIDENCE" 及 python3 -B /tmp/kpi28-review.G88s/check.py "$P"。P 使用審查 entry.tsx 改指本工作樹，兩者退出 0，輸出如上。新版本以 6c28f5f65ebf1fe749f13b28cee792ff35b21f1c 跑本頁重跑段，Python 3.12、Node 22.23.5 全數退出 0。VM 的 time-machine 位於 PYTHONPATH=/tmp/kpi28-deps。最終 SHA 另看 PR 與 receipt。

取景另核 N01-3-heading.png 群組標題及 N01-3.png 末筆，replenished-snapshot.png 和 N01-5-snapshot.png 顯示 12/28 快照，逐張原圖 1440×900。瀏覽器指定 --lang=zh-TW 及 zh-TW context，原生日期欄仍可能受作業系統影響顯示 mm/dd/yyyy，請對照 controls 的 ISO 日期。紀錄模式以 Actions warning 逐端列出 failed、not_run 數量及項目。尚待新 A、雙端原件核對、獨審、必要 CI 及合併，兩個母卡驗收鍵維持未登錄。

## 退修後新 A 與 README 紀錄 B

[52426518735/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52426518735) 的 1736652b Windows 元件檢查失敗，排除該輪。公開 job 日誌 API 回傳 403，未確認根因。調整 test_kpi.mjs 的 Vite 入口分隔符與載入方式後，以新 A `6663c33de45c4351fc529a884c77c497f65b3a70` 重跑本頁離線命令，11、2、3 項通過，退出 0。

[52426986492/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52426986492/attempts/1) 的 [Chrome 162176835175](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52426986492/job/162176835175) 與 [Windows Edge 162176835587](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52426986492/job/162176835587) 均通過離線、正式元件、收集及上傳。各自通過 verify 原件和清單核對，輸出以下 KPI_RECORD，完整性檢查因各 8 passed、5 failed、3 not_run 退出 1。僅 Verify against console digest 步驟失敗。母卡接回範圍與待驗責任見上表。B 僅附本節，取自同輪 Checks 通知，工作流程另核原日誌。

- [Chrome 原件 18105377034](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52426986492/artifacts/18105377034) ZIP SHA256 `bb8067c821271034d282e848aec62f3c7fd73142f4250e9eccf6904dbb363110`
- [Edge 原件 18106115158](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52426986492/artifacts/18106115158) ZIP SHA256 `5f7729ac23c339ae07578d7e966877c64e222add00eb40c90a9e67af3e09c180`

公開 ZIP API 回傳 401，以上 ZIP 摘要取自 Actions metadata。未在 VM 下載或執行 --pair，請獨審以 52426986492-1、A 及下列 receipt 摘要核對兩包、逐張核圖及檢視各失敗列原因。不得沿用前輪或視為產品通過。

```json
{"channel":"chrome","round":"52426986492-1","product":"04403c090d633c0a865cdd1f23fa7d3928461351","tool":"6663c33de45c4351fc529a884c77c497f65b3a70","receipt":"98f2fc521427afc7705540e2802179d5d350916e3600ed2fc7c397aa908ea769","rows":[["E01","passed"],["N01-1","passed"],["N01-2","failed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-5","failed"]]}
{"channel":"msedge","round":"52426986492-1","product":"04403c090d633c0a865cdd1f23fa7d3928461351","tool":"6663c33de45c4351fc529a884c77c497f65b3a70","receipt":"d99dc474c4a2108706ff324a762223c8789b0fbd680c6d96e615fb987316ec78","rows":[["E01","passed"],["N01-1","passed"],["N01-2","failed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-5","failed"]]}
```

## Claude 退修 312d2f40fa373ca79c45f071a2f61332cf6e809a

上一節為歷史收據。原 A 與 B 已由 Claude 核對，原 A 不能沿用。產品仍固定 04403c090d633c0a865cdd1f23fa7d3928461351。本次沿 #701 原分支修正工具和測試，保留合併基準 640649903569935fa3451967f363dddb0c3f2010。workflow、正式產品、資料庫及既有契約均未改。

|觸發情境|原版實測與依據|本次修正及驗證|
|---|---|---|
|1 觀察期不可比|Claude compare_probe.py 與本機重跑都見七日對一日、缺來源版本、同分層及成熟資料。只改日數仍缺後三項|4b591033 的 propose 改 12/19 至 12/20（迄日不含）。observation_wave 透過 M10 generate 在同世界以新訊號、客戶及同意證據建立第二批六筆。12/28 取兩批各自摘要、明細與帳務。compare_control 只替代工作讀取端，使用 DEV-26 的 _extended_service，正式 ImprovementHandoff.compare 等長 comparable，改回 12/26 則 not_comparable 且列出期間長度原因|
|2 成本情境互斥|Claude mutate.py 與本機重跑把 mature 改為完整收入成本，N01-2 通過即遭 E02 拒絕。service.py 的完整帳務會算出貢獻|4ed84aa7 的 E02 與 dispatch 綁 12/18 缺口，replenished 及 N01-2 在 12/28 各自重開財務畫面，保存快照及明細，重查同一基期。未提供完整清冊仍失敗|
|3 錯母體、時間與帳務來源誤放行|同一 mutate.py 重現 renewal_rate 與 S05、12/18 比較、2025 派補都能通過該列|write_evidence 核對 N01-4 及後續送出之 Selection、M10、六筆之一、觀察期，派補核對 M14 和基期快照。validate_sources 核六筆觀察期指派與基期互斥、同群組、規則及來源版本。validate_row 核對比較身分、工作、時間、指標、單位、前後值及差額。accounting 核兩期 M14 分錄、非 MOCK 分攤來源及版本、截止時間、政策狀態、幣別與貢獻算式|

舊版定位命令（審查暫存目錄僅供追溯）為 python3 -B /tmp/kpi28-B.eCKcKI/mutate.py 及 PYTHONPATH=/tmp/kpi28-deps python3 -B /tmp/kpi28-B.eCKcKI/compare_probe.py，退出 0。永久回歸用本頁重跑段。64f7072580febeeb32392d54ee5c168cca85bf10 的 test_receipt.CompleteReceipt 用合成 HTTP、畫面文字與 PNG 檔頭測正式 verify，16 列 passed 回傳 complete=True。逐欄竄改重算清單及收據摘要仍拒絕。合成測試只證明驗證器路徑可達。

母卡 UX5-KPI W05/W06 尚需接正式改善、派補與回讀。ComparisonResult 沒有回傳 selection、兩期名單、指標版本、來源與規則版本、帳務明細及品質四項。rule_conversion_rate 的 policy_state 可為 null。工具以同輪獨立來源快照交叉核對，無法證明比較回應自身綁定這些欄位。正式契約及 ComparisonSummary 仍須補齊。第二批只有成熟未轉換指派，沒有觀察期正式收入及成本清冊。兩期完整帳務、真實寫入、實際衝突與原鍵恢復仍待來源及宿主接通。治理核定及兩項母卡驗收維持未登錄。

本次 64f70725 依上方重跑段執行 Python 14、Node 2、--sources --component 之正式比較正反例與 Node 3 項，全部退出 0，無跳過。

## 312d2f40 退修後重新收證 A 與紀錄 B

A `5372fca8bc66e0adc6d8996082ef5cb9b8787dd1` 的 [52437933923/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52437933923/attempts/1) 兩端各跑完三階段，正式比較正反例、離線測試、元件與上傳成功。兩端均只有 Verify against console digest 因完整流程未通過而失敗。B 只附本節，候選完整 SHA 取 #701 head 及 handoff。

|通道與 job|原件|ZIP SHA256|
|---|---|---|
|[Chrome 162213526146](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52437933923/job/162213526146)|[18111145541](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52437933923/artifacts/18111145541)|`8ae702bdc3da650273b3fab4fa4a6ca1a9b29d05d1c2ee4fbd53ec5920370aaf`|
|[Windows Edge 162213526632](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52437933923/job/162213526632)|[18109893271](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52437933923/artifacts/18109893271)|`9c3b03a00c4700ed21822fe37287cc23d5e2e22c5cae2da28c83b7c477359969`|

兩包已下載，sha256sum --check、check_log、verify 核對原件及逐列日誌一致。以本頁 --pair 命令、52437933923-1、A 及下列摘要重驗，配對一致，完整流程因 incomplete UC-21-H 退出 1。兩端各 17 張圖（14 張相異），新增 N01-2-snapshot.png，請 Claude 逐張獨審。Edge 在三階段 browser exit 0 後關閉監聽時記錄 asyncio accept 的 WinError 995，收據及上傳均可讀。

兩端各 8 passed、5 failed、3 not_run。N01-4 缺核對改善來源、dispatch 缺派補、N01-5 缺回讀入口。12/28 補件後基期及觀察期帳務仍 unavailable，replenished、N01-2 失敗。conflict、unknown、recover 缺合法前置工作或原請求未執行。UX5-KPI 接回上節契約與來源缺件，未登錄正式驗收。

```json
{"channel":"chrome","round":"52437933923-1","product":"04403c090d633c0a865cdd1f23fa7d3928461351","tool":"5372fca8bc66e0adc6d8996082ef5cb9b8787dd1","receipt":"561581944ec9b4e5d0eeae7d8889bb72e38bec6cdeebf73bd74d1cad2469ae57","rows":[["E01","passed"],["N01-1","passed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-2","failed"],["N01-5","failed"]]}
{"channel":"msedge","round":"52437933923-1","product":"04403c090d633c0a865cdd1f23fa7d3928461351","tool":"5372fca8bc66e0adc6d8996082ef5cb9b8787dd1","receipt":"1fd88a3647608b47e5d7c3b134d24fd9e7840ff7e08d0c5783d915aeee6f90bf","rows":[["E01","passed"],["N01-1","passed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-2","failed"],["N01-5","failed"]]}
```

## Claude 退修 d783ac7c365529fd0d2208a339c69a7f9414b5fa

分支與 dev 共同基線 640649903569935fa3451967f363dddb0c3f2010。舊 52437933923 原件只供歷史查核。舊版重現用 PYTHONPATH=/tmp/kpi28-deps python3 -B 執行審查暫存 /tmp/kpi28-D.TaGluJ/profile_probe.py 的第 1–2 段與 more.py 的 synthetic full receipt mutations 段，均退出 0。可持續重跑案例在 test_receipt.CompleteReceipt。修正 d0e07edf、901e1304391191bbd1c6ea2a32d776359f08980c，重跑本頁開頭三條命令（本機另設 PYTHONPATH=/tmp/kpi28-deps），Python 18、Node 2、S01 正反控制及元件 3 通過，均退出 0，無跳過。workflow 先安裝固定產品依賴，以 KPI_PRODUCT_ROOT 指向產品，供兩端及紀錄輪執行同一套離線測試。

|觸發與舊結果|修正、正式依據與驗證|
|---|---|
|1 舊合成收據混用版本與欄位才通過。正式發布版 KeyError，擴充版拒於 summary|domain.AnalyticsPolicy.metric_version、service.AnalyticsService.economics 決定配對。collect 依第一次正式 summary 固定 world.profile 和每份 trace.profile，validate_sources 核對三時點及觀察期的摘要、明細和財務。兩端 pair 須同設定。獨立 extended_service_only 控制不充當宿主。test_complete、test_published、test_profiles 用 DEV-25 三鏈入帳、DEV-26 _extended_service、合成成本清冊實際產生兩種版本與財務輸出。ux5_extended 配 EXTENDED、customer_results 及 forecast，合成完整收據可通過。v4_published 配 ux4-kpi-v2，兩欄均無，replenished、N01-2 一律 failed「v4_published 擴充契約未啟用」，交 UX5-KPI 接回，不能以已補成本取代。|
|2 只有欄名或畫面 99% → 5% 與兩期零值矛盾仍通過|kpi.mjs 擷取 ServiceEconomics 首表，finance_screen 逐列核全體欄實收、認列、退款、直接與共同成本、總成本及貢獻。validate_row 依 AnalyticsComparison.amount 比對 AnalyticsImprovementHandoff 的基期、觀察期及差額，零值為 0%。test_visible_values 拒絕缺值、錯金額及三個錯百分比。|
|a 重用基期分錄仍通過|accounting 按 domain.Period.contains 的臺北半開日期與截止時間檢查 M14，兩期 entry ID 必須互斥。test_entry_periods 拒整批複製、改單一 ID 及兩端越界。成本分攤可共用文件識別碼，_seed_cost_statement 用類別作 ID，清冊按期間供應。仍核來源、版本、截止及貢獻，無法由文件 ID 證實外部清冊核定。|
|b 缺欄拋 KeyError|verify 以 ValueError 指出欄位或缺檔，test_profiles 逐一刪 customer_results、forecast、snapshot、png。|

合成完整收據只驗離線判決，含模擬 DOM、HTTP 與圖檔標頭。固定產品仍缺改善、派補及回讀 port、正式來源和擴充契約。原卡 W01–W06、治理與兩項驗收維持前述分工，無契約或 migration 變動。新 A 必須另取雙端原件及逐張獨審。

## d783ac7c 退修後 A 收證及 B 紀錄

[52448487990 第 1 次執行](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52448487990)，工具 A `5dc8e70165e2b44b7b51c1b0d4ef5fbe56e5871b`。B 僅更新本頁。兩端均通過 Offline checks、Collect、正式元件檢查及原件上傳。Verify against console digest 各自驗完原件並輸出 KPI_RECORD，完整流程因 failed／not_run 退出 1。每端 8 passed、5 failed、3 not_run。發布版未啟用擴充契約影響 replenished、N01-2。N01-4、dispatch、N01-5 仍缺正式承接與回讀，conflict、unknown、recover 缺前置工作。母卡接回及治理缺件見上表。

|通道與 job|原件|Actions 公布 ZIP SHA256|
|---|---|---|
|[chrome 162248493973](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52448487990/job/162248493973)|[18112484973](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52448487990/artifacts/18112484973)|`c6fd0a4b32627368ee71474be7f105a93c5c0ff154af3f9ddaefc2cd7254711b`|
|[msedge 162248494223](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52448487990/job/162248494223)|[18113613314](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52448487990/artifacts/18113613314)|`a7782e17310fbdb315f55f087eda36d0a3ea7a91da4d5ab2ae2bea56641d6c2f`|

以下逐列取自上述兩個 check run 的 KPI_RECORD 公開註記，parse_record 通過。B 的 hosted 紀錄模式另對原始日誌。公開下載 ZIP 需授權（HTTP 401），本機未重算 ZIP 摘要、未執行新輪 --pair 或核圖。請 Claude 取上述 A 的兩包原件與日誌，按本頁命令核對、逐張獨審，並核 A 至 B 僅改本頁。

```json
{"channel":"chrome","round":"52448487990-1","product":"04403c090d633c0a865cdd1f23fa7d3928461351","tool":"5dc8e70165e2b44b7b51c1b0d4ef5fbe56e5871b","receipt":"fe6abed9acce36ea13a6b1eaee0ed3e5f796cf6869fac0b7a6f7eda5b828c8ae","rows":[["E01","passed"],["N01-1","passed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-2","failed"],["N01-5","failed"]]}
{"channel":"msedge","round":"52448487990-1","product":"04403c090d633c0a865cdd1f23fa7d3928461351","tool":"5dc8e70165e2b44b7b51c1b0d4ef5fbe56e5871b","receipt":"27c183193f4ca86a6ed324719da35bee36ee7cf94954cb32db95fcad8ca0f0f9","rows":[["E01","passed"],["N01-1","passed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-2","failed"],["N01-5","failed"]]}
```

## DEV-31 · PR #792 工具接合與差異

基線 `dfb28fdf5a08aae270936507728543cd2ff70bd9`，固定產品 `c0fdbf2e05f36f2b6aa9fe16201359bbd4086915`。git merge-base --is-ancestor 6eb2caec8fa13ac4345576ffcc0f17b4c2007bb3 c0fdbf2e 退出 0。收證 A `d00ee16ec3b37c2dd249df3be26b707ee5532555`。紀錄 B 僅更新此檔，以 PR head 和 handoff 核對。#789 MATCH、#791 SUBSCRIPTION 不提供本卡原件。

|重現與依據|修正與重驗|
|---|---|
|六檔搜尋，workflow PRODUCT_SHA 及 run_kpi.PRODUCT 指向 DEV-28 產品|兩處固定 DEV-30。歷史 JSON 僅供追溯，舊產品只在負例輸入出現。工具及產品分別驗 checkout、binding、日誌。|
|基線在指定產品 unittest 18、Node 2 通過，--sources --component 退出 1，兩期母體與原工作不符|compare_control 取 ImprovementHandoff.preview 的 population_digest，核回基期與觀察期摘要。6fbc0532 等長 comparable、不等長 not_comparable，隨後元件舊預期 If-Match 為 null 退出 1。|
|AnalyticsImprovementHttpPort.command 送版本、原鍵，recover 僅查回。ComparisonSummary 改為多段|kpi.mjs、test_kpi.mjs 及 write_evidence 查 If-Match、Idempotency-Key、Analytics-Lookup-Only，保留原鍵原文與副作用斷言。jsdom 固定預設日期。N01-5 限定既有改善結果區，validate_row 另核 selection、兩期名單、時間、分母與版本。|
|雙端錯版、混輪與缺圖|test_receipt.CompleteReceipt.test_pair_cli 從 main --pair 讀兩份完整合成原件，改產品、工具、run、attempt、單期 binding 或移除主圖、標題圖、快照，重算清單和摘要仍拒收。30c98f8c 夾具變數誤用造成 8 errors，1369dfc4 修正。|
|[53196911084/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53196911084) 工具 1369dfc499569274da1923c0917741f4638baac2 兩端 Collect 退出 1|產品已有 evidence/ux5-dev-preview.md，mkdir 遇 FileExistsError。失敗包 18423979358、18425030344 已核 ZIP，無瀏覽器判決。改由 collect、verify、upload 共用獨立 product/kpi-evidence，仍拒絕重用目錄。|

A 依前述重跑命令，KPI_PRODUCT_ROOT 指向固定產品 git archive，來源命令從該產品根執行並指定 A 的腳本絕對路徑。Python 19、Node 2、S01 來源與比較正反例、含元件 Node 3 全部退出 0。元件模擬寫入回應，正式宿主沒有安裝產品補丁或替換服務。未修改產品、契約或 migration。

### DEV-31 同輪原件與母卡接回

[53197140044/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53197140044/attempts/1) 正式 /crm/funnel、合成身分及來源，三階段 browser exit 0。兩端僅 Verify against console digest 失敗。下載 ZIP 重算 SHA256 與 Actions 摘要相符，日誌兩個 checkout、Receipt SHA256、check_log、parse_record、verify 均一致。以本頁 --pair 命令、53197140044-1、A 及下列摘要核對，兩份原件通過配對，因 incomplete UC-21-H 退出 1。Windows 關閉監聽時出現 WinError 995，三段及上傳已完成。

|通道與 job|ZIP 原件|ZIP SHA256|
|---|---|---|
|[Chrome 164735642551](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53197140044/job/164735642551)|[18423289420](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53197140044/artifacts/18423289420)|`d3639768e2d7e501d8b47f70c67efa7b0751f2cff0c635384aa65cfc7f57ed15`|
|[Windows Edge 164735642129](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53197140044/job/164735642129)|[18424851384](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53197140044/artifacts/18424851384)|`c6e87c59dc668b1e3a273443b98ea90cf46d300d9d03027721e905134c74e5aa`|

下表舊觀測取 DEV-28 最後一輪 52448487990/1，新實測兩端各 8 passed、5 failed、3 not_run。每端 17 張 PNG 已核摘要及縮圖。各列圖名為項目 ID，另有 N01-3-heading 及三張 after 階段 -snapshot。身分欄遮罩，日期格式依平台，ISO 值見 controls。HTTP 見 early、mature、after.json 的同名 step，來源見 world.json。無成功寫入，未證明寫入效果。

|項目|舊兩端|新 Chrome|新 Edge|本輪畫面與讀回|
|---|---|---|---|---|
|E01|passed|passed|passed|主管 metrics 200，六筆待結果，門檻 3，僅供觀察|
|N01-1|passed|passed|passed|主管 metrics 200，S01 同組成熟 0/6|
|N01-3|passed|passed|passed|records 200，六筆 M10 來源與版本|
|N01-4|failed|failed|failed|有草稿，缺核對改善來源，無 submit|
|conflict|not_run|not_run|not_run|沒有既有工作可競爭|
|unknown|not_run|not_run|not_run|沒有已建立工作可發第二筆請求|
|recover|not_run|not_run|not_run|沒有遺失回應的合法原請求|
|E02|passed|passed|passed|財務 service-economics 200，缺同期成本，貢獻不可計算|
|dispatch|failed|failed|failed|已開缺口清單，缺派補按鈕，無 dispatch|
|control|passed|passed|passed|財務合成 124.175 元，service-economics 200，貢獻 4999.99|
|cost-drill|passed|passed|passed|records 200，248.35 / 2，六個 MOCK 來源|
|restricted|passed|passed|passed|服務角色 metrics 200，成本無下鑽|
|denied|passed|passed|passed|銷售 metrics 403，重試仍拒絕，無明細|
|replenished|failed|failed|failed|12/28 財務讀回 200，v4_published 擴充契約未啟用|
|N01-2|failed|failed|failed|另查財務 200，仍未啟用實績及預測，未證實淨貢獻|
|N01-5|failed|failed|failed|主管 metrics 200，無比較入口及同輪工作，無 compare|

請 Claude 核對 A 至 B 只有本頁、逐張檢閱兩包原圖與 HTTP，首輪集中列出工具問題。UX5-KPI §4–5 接回上述入口、正式資料來源與契約啟用，保留全數原相依。operational_acceptance_sha、ux_v5_acceptance_report 仍須另行收證及獨審。具名權限、服務水準、備援、通報與保存政策未核定。

```json
{"channel":"chrome","round":"53197140044-1","product":"c0fdbf2e05f36f2b6aa9fe16201359bbd4086915","tool":"d00ee16ec3b37c2dd249df3be26b707ee5532555","receipt":"8dc6547ad40eb6e391f9485137afe13adb57305a0feb7239042ae00d80b435d7","rows":[["E01","passed"],["N01-1","passed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-2","failed"],["N01-5","failed"]]}
{"channel":"msedge","round":"53197140044-1","product":"c0fdbf2e05f36f2b6aa9fe16201359bbd4086915","tool":"d00ee16ec3b37c2dd249df3be26b707ee5532555","receipt":"b213c71bbc4dbf0dc33852fa18619c0e444328b2f49317039cf6f3e3e84cae9e","rows":[["E01","passed"],["N01-1","passed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-2","failed"],["N01-5","failed"]]}
```

## DEV-31 · Claude 首輪退修與 N01-5 重驗

共同基線 `dfb28fdf5a08aae270936507728543cd2ff70bd9`。Claude 退回 `e47f2e612bf1c1166e52a5438d35ad2f89598b23`。前節 53197140044/1 及其 JSON 僅供歷史追溯。新工具 A `22de6e70c2f276bb52c154903c61828ec8e6a956`，產品仍為 `c0fdbf2e05f36f2b6aa9fe16201359bbd4086915`，未改產品、契約、migration 或工作流程。移除本輪工具變更時須一併停止使用新版收據。

|觸發情境|依據與修正|舊版 → A|
|---|---|---|
|兩期均未知，或回應客訴 90%、貢獻差額 -99999 而畫面未知|AnalyticsComparison.tsx 的 PeriodEvidence 會保留欄名。kpi.mjs 的 comparisonMissing 與 run_kpi.py 的 missing 共用 comparison_missing，按期列留存率、客訴率、已退款、淨服務貢獻，另列全期間差額|三例皆誤收 → 三例皆拒收。空品質清單、null 帳務、缺一項或單期未知均不得通過|
|畫面 5/9 而回應 0/6，或兩期摘要相同|validate_row、comparison_lines、period_lines 核對畫面、compare、同輪 metrics 及財務快照。基期依原工作 as_of 另讀。核對來源版本、金額、差額、帳務證據摘要與兩期母體摘要，原工作或 preview 有摘要時須相符|兩例誤收 → 兩例拒收。test_comparison_evidence 另以完整實值隔離各變因，包括合法格式的相同摘要、畫面和回應同錯|
|正式比較區有欄名即算通過|test_kpi.mjs 掛載 AnalyticsImprovementComparison、ImprovementSession，點擊比較並用正式選擇器讀 ComparisonSummary|原無此測試 → 正式 compare_control 回應缺九項，合成有值回應缺零項。jsdom 依區塊取文字，未驗瀏覽器排版|

重現用 Claude 暫存 `/tmp/kpi31rev.iRbGNV/probe2.py`，從工具目錄先載入當版 run_kpi、test_receipt 再執行探針。兩版均退出 0，判決見表，觀察期 99% 負控制皆拒收。可持續重跑用本頁「重跑及證據」三條命令，設定 PYTHONPATH=/tmp/kpi28-deps，KPI_PRODUCT_ROOT 指向固定版 git archive，來源命令從該產品根以工具絕對路徑執行。A 的 Python 20、Node 2、S01 來源與比較正反控制及含元件 Node 5 全通過，退出 0，無跳過。正向收據模擬已核定成本與可見品質，僅驗收證邏輯。

交回 UX5-KPI §4–5 與 UC-21-H 步驟 5。固定版 improvement_handoff.py 的 _period_evidence 僅向 ECON_ROLES 提供帳務，sales-supervisor 不在其中，accounting 必為 null。domain.py 的 complaint_rate 明細角色為 service_supervisor。現行單一角色無法同看四項，接通入口後仍應判 failed。財務獨立讀回只供核對，不能補作主管可見證據。保留原相依與兩項母卡驗收鍵未登錄。

### 退修後 A 的雙瀏覽器原件核對

[53208819380/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53208819380/attempts/1) 的 Chrome [164772653584](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53208819380/job/164772653584) 與 Windows Edge [164772653820](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53208819380/job/164772653820) 均完成 Collect、元件及上傳，僅 Verify against console digest 失敗。兩份公開註記經 parse_record 核對通道、產品、工具、輪次與順序，各為 8 passed、5 failed（N01-4、dispatch、replenished、N01-2、N01-5）、3 not_run（conflict、unknown、recover）。以 gh api 下載下列兩包及兩份 jobs 日誌，sha256sum 重算 ZIP 與 Actions 清單一致。兩份日誌的 tool_sha、product_sha、Receipt SHA256 皆與下列 kpi-record 相符。followup、check_log 及 verify 核對兩份原件、清單和逐項紀錄一致。以本頁 --pair 命令代入 53208819380-1、新 A 和下列收據摘要，兩份原件通過配對，流程因 incomplete UC-21-H 退出 1。

本輪逐項結果與前節 53197140044/1 差異表的 Chrome、Edge 兩欄逐列相同。各端重新核對 17 張 PNG 縮圖及 early、mature、after.json 共 31 筆 GET（28 筆 200、銷售 denied 三筆 403），沒有寫入。N01-4 僅有草稿，缺「核對改善來源」，conflict、unknown 缺已建立工作或可競爭版本，recover 缺合法原請求。dispatch 缺「派補資料來源」，replenished 和 N01-2 的 v4_published 未啟用擴充契約。N01-5 缺正式改善工作回讀入口，本輪未在瀏覽器進入兩期比較。請 Claude 以本輪原圖及日誌獨審，母卡接回範圍不變。

|通道|原件|Actions 列示的 ZIP SHA256|
|---|---|---|
|chrome|[18428852751](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53208819380/artifacts/18428852751)|`94a9d59fa6821e79cf9020fb80f34d2be65292330d645b469c6947bf31fe6aea`|
|msedge|[18429845291](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53208819380/artifacts/18429845291)|`a85d8526b4f5e151a47832b5efc459c65e8bc647cc7652d6650e5ca721f26306`|

```kpi-record
{"channel":"chrome","round":"53208819380-1","product":"c0fdbf2e05f36f2b6aa9fe16201359bbd4086915","tool":"22de6e70c2f276bb52c154903c61828ec8e6a956","receipt":"58264b7a5b58e18a3de09e6fa531481a1a4fd06c59127548f41364ae0cb0cbe1","rows":[["E01","passed"],["N01-1","passed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-2","failed"],["N01-5","failed"]]}
{"channel":"msedge","round":"53208819380-1","product":"c0fdbf2e05f36f2b6aa9fe16201359bbd4086915","tool":"22de6e70c2f276bb52c154903c61828ec8e6a956","receipt":"3443f3b7666add6701718f4c73236dfac72432babee7d5b3f21c187b382d7771","rows":[["E01","passed"],["N01-1","passed"],["N01-3","passed"],["N01-4","failed"],["conflict","not_run"],["unknown","not_run"],["recover","not_run"],["E02","passed"],["dispatch","failed"],["control","passed"],["cost-drill","passed"],["restricted","passed"],["denied","passed"],["replenished","failed"],["N01-2","failed"],["N01-5","failed"]]}
```
