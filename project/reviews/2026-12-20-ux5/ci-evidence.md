# 2026-12-20 CI、UAT 與派工證據核對

查核基線：`dev@8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036`。觀察截止：2026-12-20 23:23（Asia/Taipei）。本輪為唯讀程式／GitHub 證據檢查，沒有重跑產品測試、觸發新 workflow 或操作現場任務板。機器可讀明細見 [ci-evidence.json](ci-evidence.json)；這份資料是查核快照，不是第二套執行狀態資料庫。

## 一、已確認的進展與證據界線

UX5 測試已從單一 S00.1 工作台擴展到 **14 個已登錄的局部畫面 probe**，且 CI 實際執行多個 Chrome 操作、候選 SHA 綁定、971 項離線 runner 檢查，以及兩千多項 Node／DOM 測試。不能再沿用 12/16「只有 S00.1」的現況敘述。

仍不能宣告完整 UX v5 驗收完成。正式 receipt 來源程式刻意把 `coverage` 設為 `PARTIAL`、`acceptance` 設為 `NOT_RUN`；probe 的 PASS 只表示該 probe 明列的有限操作。沒有任何一個既有 probe 自動授予完整畫面、子流程或七條整鏈的通過。

依據：[receipt.PROBES／report](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/e2e/ux5_uat/receipt.py#L2099-L2171)。

## 二、23:23候選CI快照與23:31更新

**23:31更新：** #316仍open，候選已再變為`e17fc337ce4469ed2d4e0ed3952dcf5d66ab89a7`，對應[新run 50644021354](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50644021354)當時為queued。下表d4feb81是23:23歷史快照，不能把它的CI結果套給e17fc33。此增量只核metadata/run，未重審新候選程式；固定產品基準仍為8a085dbd。

| PR | 候選 SHA | 本輪查核 | 對應執行 |
|---|---|---|---|
| #317 OPS-DEV-18 | `847af4415ebf8c92761e385ad98bf306dcb053df` | 已合併；三個 CI jobs 均 success；UX5 原始 log 確認 checkout 同候選 | [run 50640031213](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50640031213)、[UX5 job 156257910906](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50640031213/job/156257910906) |
| #321 PROFILE-DEV-7 | `71be38ba0e2650fffa1dde9775623a9aae25f06f` | 已合併；三個 jobs 均 success；UX5 checkout 同候選 | [run 50637781499](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50637781499)、[UX5 job 156250822341](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50637781499/job/156250822341) |
| #316 KPI-DEV-13 | `d4feb81b75aa041a4ff2ac97a61482bb5d986e49` | 23:23 仍 open；新 run 尚 in_progress，DB job success；不能沿用舊候選綠燈 | [run 50642665547](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50642665547) |
| #318 AML-DEV-9 | `46e79844f5745cce38d200e079c72c6305fb1ecc` | 已合併，三個 jobs success；讀取 contracts、DB 原始 logs，另見下表 checkout 界線 | [run 50633685247](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50633685247) |

本輪直接讀到的測試數如下；各套件或候選之間可能重疊，不能加總為功能完成度。

| 證據 | 直接讀到的結果 | 判讀限制 |
|---|---|---|
| #317 UX5 原始 log | runner pytest 971 passed；Node／DOM 2186 passed、0 failed、0 skipped | 包含局部 probe／元件／格式驗證；不是 89 流程全數通過 |
| #321 UX5 原始 log | runner pytest 971 passed；Node／DOM 2190 passed、0 failed、0 skipped | 與 #317 是不同候選，不可直接把數量差解釋為新增完整功能 |
| #318 contracts 原始 log | AML 模組 group 138 passed、無 skip 摘要；另有完整模組／QA 結果 | 該 job 實際 checkout 是 GitHub 測試合併提交 `2be4783ebaafa2d8e9af617cc83257db4d5564fd`，不是單獨候選 SHA |
| #318 DB 原始 log | PostgreSQL 16、64 項基礎資料庫斷言 passed | 亦是上述測試合併提交；不能替代 AML 正式 provider、全部模組持久化或實際部署驗收 |

#318 原始依據：[contracts job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50633685247/job/156237996877)、[database job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50633685247/job/156237996632)。

原 CI 的「Require a same-repository candidate for the hosted fixture」條件步驟標 skipped，是同庫候選不需執行拒絕分支；不能把這個 workflow routing skip 說成產品測試被略過。

## 三、14 個 probe 的實際範圍

| 畫面 | 已登錄測試範圍 | #317／#321 本輪讀到的實際執行證據 |
|---|---|---|
| S00.1 | 工作台 smoke | Chrome 正例與故意失敗負例；驗證 12／13 計數可區分 |
| S02.1 | 型錄來源查閱 | 專屬 Chrome step success |
| S03.1 | 適配評估原因與角色隔離 | 專屬 Chrome step success |
| S09.1 | 會員專屬 workspace 查閱 | 專屬 Chrome step success |
| S20.1 | 稽核母體與樣本鎖定 | 專屬 Chrome step success |
| S21.4 | 成本來源下鑽 | 專屬 Chrome step success；另有 1440×900 hosted module test |
| S14.2 | 服務案件歷史查閱 | 專屬 Chrome step success |
| S19.1 | 人員資格查閱 | 專屬 Chrome step success |
| S16.2 | 退款未知結果唯讀重載 | 專屬 Chrome step success |
| S15.1 | 對帳來源查閱 | 已登錄；本輪這兩個 jobs 未觀察到該 bound runner 瀏覽器執行 |
| S08.1 | 發布與會員回執查閱 | 專屬 Chrome step success |
| S21.2 | 原退款未知結果查閱 | 包在 Chrome pair 中額外執行；log 確認錯 run ID 被拒絕 |
| S17.3 | 受限申報查閱 | 已登錄；這兩個 jobs 另有 1440×900 hosted module test 通過，不能冒充此 probe 全部三寬收據 |
| S07.1 | 簽署前資格查閱 | 已登錄；本輪這兩個 jobs 未觀察到該 bound runner 瀏覽器執行；更不證明完整簽署已修正 |

Chrome pair 的名稱雖仍寫工作台，實作已額外呼叫 S21.2。必須讀實際 `test_runner.browser_pair`，不能只數 workflow step 名稱。

依據：[browser_pair](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/e2e/ux5_uat/test_runner.py#L126-L162)、[CI](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/.github/workflows/ci.yml)。

## 四、完整驗收範圍如何接回

原始驗收台帳仍完整保留：

- 89 條正常子流程。
- 199 個例外／退回／恢復案例群。
- 60 種畫面模式、460 欄位、204 個動作及 11 種共通狀態。
- 7 條跨部門 E2E。
- receipt 以 89 + 199 + 60 + 7 = **355 個可追溯條目**重建結果。
- 24 個既有 UX5 任務及 **117 個 W 工作項目**均保留。

這 355 個條目是驗收義務，不是 355 個已完成測試；目前 14 個 PROBES 的 key 全是畫面 ID，並無登錄到正常案例 ID、原例外 ID 或 E2E journey ID。即使 14 個局部 probe 全執行通過，仍不表示 14 個完整畫面通過。

`qa/test-catalog.json` 另有 224 條驗收定義，實數為 210 條 module_integration、14 條 end_to_end，全部 status 為 NOT_RUN。這份 catalog 自述就是需求驗收定義，不是每次 CI 的執行結果。其頂層 `module_case_count=186` 已落後實際 210 條；QA steward 可修正計數一致性，但不能順手把已有部分 CI 證據的所有定義批量改成 PASS。

依據：[flow 台帳](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/project/reviews/2026-12-15-ux5/flow-acceptance.json)、[screen 台帳](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/project/reviews/2026-12-15-ux5/screen-acceptance.json)、[QA catalog](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/qa/test-catalog.json)。

## 五、可直接交付原任務的修正項目

| 工作位置 | 具體接續內容 | 完成證據 |
|---|---|---|
| UX5-UAT-PREP W01–W04 | 沿用已建立 runner、綁版及正負例；擴充正式 UC／exception／journey 的驗證器，保留既有 partial probe | 同一功能反例舊版失敗、新版成功；缺依賴、混輪、缺證、skip、已撤權及失敗皆不產生假 PASS |
| 各原領域卡 + UX5-UAT W01、W03 | 將既有 assertion 對應到具體原始步驟；正常、例外、退回、恢復都標清；檔案存在與測試數量不算映射 | 每個原 case_id 有正式 UI→API→權威狀態／回執→副作用的證據，未跑者保留 NOT_RUN |
| UX5-UAT W02 | 於同一固定整合 SHA、同一合成世界跑七條跨域鏈 | 同 tenant/customer/contract/report/decision/transaction；金額、outbox／inbox、簽署版本、權益與單次副作用一致 |
| UX5-UAT-PREP W05、UX5-UAT W03 | 補 Windows Edge、1280／1440／1600、鍵盤與必要狀態；讀下載的實際圖證 | 瀏覽器、OS、viewport、case_id、同版 trace／截圖／logs 可重核；不能拿 JSDOM 或空白 PNG 樣本代替 |
| UX5-UAT W04、W05 | 分開局部 DEV 合併、母卡 acceptance、全域整合與真外部 provider readiness | 每張卡的 operational_acceptance_sha 確實是實際受驗的已合併產品 SHA（可以是後續固定整合版，不冒用早期單卡 merge）；報告涵蓋全卡驗收；全部必要依賴滿足才結案 |
| QA steward + UX5-UAT W01 | 更正 catalog 的統計欄位並釐清定義與 run receipt | 224 條原定義、條件及 evidence 欄位保留；只修統計與索引，不填假執行結果 |

## 六、Supervisor 與 auto worker 的接回規則

1. 以此文件 commit 的不可變連結作 `planning_ref`，原 `task_spec_ref` 及 W 編號不換成新任務系統。
2. 先讀現場 live board 與 archive，核對已有 DEV 卡、owner、reviewer、候選、審查、CI 和 merge。依既有 runbook 分 KEEP、ATTACH_PENDING_SPEC、ADD_MISSING、REVIEW_REQUIRED；不能無條件重播 24 次 assign。
3. 明確把本文件修正項附回對應原卡。單一 DEV 的「已合併」不把母卡的剩餘 flow、持久化、外部整合或 Windows 驗收一起關掉。
4. 候選變動就重新核對同版 review 與 CI；本輪 #316 先更新到 d4feb81，再於23:31觀察到 e17fc33，必須以實際接手時的新候選及其run為準。
5. 保留 `operational_acceptance_sha`、`ux_v5_acceptance_report` 兩個既有 required_acceptance。只有真的全部符合才用既有 `record-acceptance`；不能以「文件已有網址」當全卡通過。
6. 不建立第二份 ai-status，不手改 runtime、候選或成功收據。GitHub 無 review submission 不足以判定沒有 ReviewBus 異人 review；要讀原生 receipt。
7. 本輪未能讀取現場 ai-status、active release 或 worker 心跳，狀態為 **NOT_OBSERVED**。原 manifest 的 NOT_IMPORTED 是歷史交付註記，不能拿來推定今天尚未派工。

原生 seed_tasks.py 仍讀 config/project-tasks.json，不是 UX5 manifest 匯入器。需照現有 [supervisor runbook](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/project/reviews/2026-12-15-ux5/supervisor-runbook.md)，讓 supervisor 把查核結果掛回既有控制平面。

## 七、本輪未證明的部分

本輪讀到 GitHub job／step 與部分完整原始 logs，但沒有重新下載 artifact 逐張驗圖，也未做 Windows 實機、真外部 provider、正式公司政策或生產環境驗收。CI 三個 job 均綠不等於「系統可正式營運」；這些界線應保留在各卡 acceptance 報告中。
