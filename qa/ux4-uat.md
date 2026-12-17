# UX4-UAT 跨模組合成驗收

**同一合成租戶的標準履約、付費模型及 M02 親帶投組已通過本機回歸。全量 UAT 尚未核定。** 21 UC、21 畫面、十項跨流程的逐項證據與缺口見下方矩陣。保留桌面、鍵盤、Edge、法遵、政策、真實外部與發布門檻。

## #110 重開後整合 #111–119（2026-12-14）

Antigravity 依 `7f50756e60d24814a64e7ed95e0c3011` 核准重開。保留 `05d3de943c734aafa85e266bf9de0922`、`f1788014e9b34e8cad288619c4a50d64` 對 #110 的缺陷結論及下節 C、M 與三包索引。這兩筆覆核屬同一舊版。本輪從乾淨 C 合入 dev `7f55abe49da7a4e7d9dd9e32e6c6b44ddb27e4d9`。唯一衝突為本檔新增的 DEV-5 段落，保留完整 dev 版本。`git diff --exit-code origin/dev d0c8b08840657e7f52b55f645ae6eed575941ba6` 於同步時退出 0。相對該 dev 只更新本報告，無 API、事件、RBAC、adapter 或 migration 變更。新 C 完整 SHA 與同版各組結果見本輪 PR 和 handoff。

|#110 觸發條件|整合點檢查與修正位置（前端路徑相對 apps/admin/src）|仍須同版實測|
|---|---|---|
|UI-18 投遞狀態及回執操作折行|#111 features/legendflow_delivery/styles.css 在 .m09-table-scroll 內令狀態與按鈕不換行。delivery-monitor-layout 驗具名可聚焦區與各欄。|1440×900 缺值、短及長參照逐一查字寬、局部捲動及返回焦點。|
|F20-BODY 查原或交接刷新後焦點落到 BODY|#112、#117 features/recovery/RecoveryWorkbench.tsx 的 RecoveryWorkbench 與 Detail 分開 refreshFocus 和 returnId。recovery-return-focus 驗載入、返回、換列及使用者已移焦。|實機核對佇列及詳情刷新、分頁、長表格、原列消失與鍵盤順序。|
|F10-422 原契約格式錯誤或重複空白查詢後提示離開視窗|#113、#118 features/subscriptions/api.ts 解析 body.preceding_contract_id，Checkout.tsx 與 screens/common.tsx 的 IdLookup 復焦並捲入提示。subscriptions 經 TestClient 驗兩次 422、404、201 與撤回 200，另驗移焦不被搶回。|實機核對原值、提示可見、再提交與跨表單移焦。|
|F01 返回載入中搶回焦點或捲動位置|#114 shell/workbench.tsx 的 Workbench 以 restoreConsumed 控制單次返回。workbench-return-focus 驗一般返回、側欄、捲動、PageDown 與滾輪。|同輪驗返回、主動移焦與實際頁面位置。|
|F05 非 UTF-8 檔提示及換檔殘錯|#115 features/research/ResearchForms.tsx 的 UploadForm 嚴格解碼並於換檔清錯。#119 research-revision-validation 以 pathToFileURL 匯入。jsdom 補 File API，驗失敗零送出、保值及換檔後一次 POST、If-Match。|Windows 原生選檔，全程零 hook，確認原錯誤、換檔與新版回執。|
|DEV-5 缺同租戶操作資料|#116 的 build_fixture("manual")、manual_scenarios 及 test_manual_scenarios 見下節逐案證據。|159 列均須重新操作，不沿用 capture_110。|
|operational_acceptance_sha|由 Supervisor 核對新 PR、已審 C、完整 CI、同樹 squash M 與第一父鏈。|待授權 Windows 使用 C 工具驗 M，再按實測登錄 M。|
|ux_v4_acceptance_report|沿用下方 §05 三鏈、業務及財控、21 UC、21 畫面、X1–X10 與 KPI 矩陣。|待同輪桌面、鍵盤、交接、例外恢復、回執、證據包與下鑽逐項審圖，另驗 231 項 Present，附新 PR 報告連結。|

整合點使用 Python 3.12.3、pytest 9.2.0、Node 22.23.5、npm 10.9.9。下列前端與重播命令退出 0。建置 JS 694.64 kB 有分包警告。Node 37 通過，3 個 UI-18 視窗及 1 個 52 筆跨頁 Edge 案跳過。兩組 tsx 通過，重播 4 通過。API synthetic 14/14、契約 240 操作、406 schema、64 事件、447 正例與 475 反例、SQL 7 檔 2600 語句及文件檢查退出 0。候選重跑範圍如下，模組逐目錄獨立執行，QA 含 UX4 及授權隔離，E2E 含 Windows 綁定、收據與 manual_scenarios。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --package-lock=false --no-save jsdom@26.1.0 tsx@4.20.6
npm run build --prefix apps/admin
(cd apps/admin && unset LONGHAO_EDGE_EVIDENCE && node --test tests/*.test.mjs tests/{delivery-monitor-layout,recovery-return-focus,recovery-time,research-revision-validation,workbench-return-focus}.mjs)
for t in delivery subscriptions; do apps/admin/node_modules/.bin/tsx --tsconfig apps/admin/tsconfig.app.json apps/admin/tests/$t.mjs; done
node --test tests/e2e/ux4_uat/windows/test_scenario_replay.mjs
for t in browser replay_scenarios; do node --check tests/e2e/ux4_uat/windows/$t.mjs; done
python3 -m longhao_platform.main --check
for t in contracts sql docs; do python3 scripts/validate_$t.py; done
for suite in tests/e2e qa mocks/test_server.py tests/modules/*/; do python3 -m pytest -q -p no:cacheprovider --tb=short "$suite"; done
```

VM 未啟動產品服務、瀏覽器或資料庫。#117、#118、#119 各自的 Windows 驗收仍須獨立留證。PG migration／RLS 待實庫，外部 provider 僅合成替身，正式接線、法遵、政策與災復另驗。

## UX4-UAT-DEV-5 同租戶操作與回件（2026-12-14，待 Windows 實測）

本開發卡接回 [#110](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/110) 的 B 欄。保留 UX4-UAT 的 acceptance、原候選 C `5d0f70c4e5bf73352ee1746b130fc49dc819d8e0` 及合併 M `75e3df8f636dfa355284285b9e87bb806c9e128a`。以 M 核對三筆 WIP `25fdde4`、`203cdce`、`5e47be9`，在 `6b60c9d` 合入指定分支。開發基準為 `35c14c1d2a38e59d2cd08e549b6ef04e1e72f00d`。只變更本報告及 [Windows 工具目錄](../tests/e2e/ux4_uat/windows/README.md)，無產品、API／事件契約、migration、RBAC、CI 或外部專案變更。

### #110 原件核對

核對 Windows worker 原報告 SHA-256 `3483820d9dd2c9c01ee2973f555b04bc003c2c0580f319a9f9f7c469e1b9117a`、B 報告 `ab6a169fe63e2a482e72363f259da473f19eb689b4045cd81f13c9f294291803`。用原 PR/C/M、各包可信摘要、未變更的 Binding.verify 與 inspect_receipt.inspect 離線重核。三包均為 Edge/2，各 4 項煙霧檢查，均保持 pending。逐包原始 not_run 保留。

|原包|receipt.json SHA-256|人工圖／不同產品 ID|該輪 not_run|
|---|---|---|---|
|replay（16 步）|`7fd5cdf9c8f074aa27f316c63614a634aace1d3dbb2cf9f0bc89969b557a46bb`|0／0|390|
|manual-01|`ffd673adda2eff5f43cb322204203a2adb6dfe9991c7f24668e2a8b78d01844b`|60／43|347|
|desk-b|`9e7e675669da56576f562d85874314921c362d0e9f48f98541adb6b2f27dd3d3`|9／4|386|

[產品操作矩陣](../tests/e2e/ux4_uat/windows/manual_matrix.json) 的 capture_110 逐 ID 對應原回件。兩輪 47 個有圖 ID 僅供找圖，另 112 項缺圖。159 項均須按同版同輪原件證明實際操作、畫面與回執。不同輪的 synthetic ID 不相接。原型 231 項仍為 not_run，需另由既有獲准的 Present 工作階段逐一點驗。#111 UI-18 排版、#112 F20 焦點、#113 F10 格式、#114 F01 焦點、#115 F05 編碼由原修復卡各自留證，本卡不代驗或改判。

### 操作缺口與離線證據

下列程式與回歸位於 `tests/e2e/ux4_uat/windows/`。參照 [逐案步驟與限制](../tests/e2e/ux4_uat/windows/README.md#ux4-uat-dev-5-同租戶操作順序)。公司核定與外部輸入均使用既有合成替身，真實核定另驗。API 走 TestClient 與正式命令，沿用既有 QA helper。未在 VM 啟動 listener、Edge、PG 或外部服務。

|#110 觸發情境／驗收|正式路徑與修正版檢查|仍欠操作與邊界|
|---|---|---|
|F01 缺退回及異人轉派|run_windows.build_fixture 共用 serve-workbench 入口。manual_workbench 保留 12 筆已完成工作，test_service_return_and_assignment 走 M13 草稿自核 403、異人退回、主管指派法遵及原承辦結案 403。|ServiceFulfillmentWorkbench 退回與指派、返回後移焦及按鍵順序。|
|F03 403、F10 無模型、UC-15 原約讀取 403|upgrade 用 CompanyAuthorityFixture 與 M03 合成輸入。test_matching_and_contract 核對評估、兩筆相容月價、排除與待確認、應付 2400、原約到生效新約及另案拒絕。業務查匹配 403、財務查契約 403、契約作業員讀原約有效。|MatchingScreen、Checkout、ProgressPanel 實機選擇、補件、無匹配與同步延遲。公司能力、價格與正式政策待核。|
|UC-05 去重、隔離及重驗|intake 對相同原始事件查 duplicate，異雜湊隔離 409。test_research_access_and_return 由主管保留原文，一般分析師遭拒，另案退來源再重開。|決策清單選原事件、持倉差異及兩條時間線。|
|F05 只到草稿，UC-08 僅有快照|publication 串接 publish_and_check、M07 兩名覆核者、假簽驗、自動 M08 與逐人 M09。test_delivery_receipt_and_signed_audience 在 `a125f04` 加此測試時因 delivered_at 為空失敗（1），`86dd4d3` 加 delivered_receipt，合成送達重放後一筆、未讀，核對簽署檔、政策與受眾快照摘要。甲乙互讀 403。|獨立稿件雙審與重簽流程、取消、更正、撤回、多戶撤權、合資格人員及正式外部簽章與通路。|
|F15 只到試算，UC-21／F20 未知未解除、無長清單|test_original_refund 查原付款、3000 案回執及分錄。test_pending_checker_and_service 查 500 案試算後異人核准、僅退款服務執行一次、逾時查原交覆核員。scroll 建 12 筆未知交付，test_handoff_lookup 驗未查交接 409、越權 403、原件仍未知及另一原件恢復。|500 仍未知。交付仍同角色交接。需實測原列焦點、失效篩選、頁面及表格實際位移。獎金沖回另驗。|
|三服務鏈與業務、財控兩流程|test_refs 解析 159 個 start_ref，對照同租戶角色與甲原約、履約、商機及付款，另列乙專屬授權。test_manual_preserves_replay_scenarios 重驗 X6 撤權及台北日界。test_referral_last 最後才轉介原付款。|五流程均待同輪桌面逐步證明。S01–S07 分派不可替代甲原商機，乙採納回報不可代替另一決策。成熟 cohort、費率、AML 命中與制度核定缺口照原表。|
|防混輪、錯版、假通過|test_product_binding、test_receipt 及 test_manual_index_rejects_mixed_runs 對照雙 SHA、PR、時間、原件、實際拍攝順序、圖檔與摘要。額外索引不修改 Edge/2。test_uncommitted_manual_inputs_rejected 核對新增三個 Git 物件。|控制台摘要須獨立交接。圖片內容、實際操作者及原件符合性由人工複核。|

開發驗證指令見 [README](../tests/e2e/ux4_uat/windows/README.md#開發驗證)，本卡最終完整 SHA 與同版結果以 dev PR 及 handoff 為準。上輪 worker 完整 pytest 輸出無法取回。接手版 `6b60c9d` 重跑 Windows 目錄 30 passed（0）。`86dd4d3` 新增客服測試曾誤引用模型變數，`f38bfcf` 移除該段，客服與送達兩項重跑通過（0）。`f22aab7` 重跑 Windows 目錄 34 passed（0）。`71e7d37` 新增工具檔異動拒收，原收據 14、版本 4、Node 重播 4、兩檔 Node 語法與 390 列清單均退出 0。Starlette TestClient 有 httpx 棄用警告。

`71e7d37` 擴大回歸涵蓋 Windows 工具、三服務鏈與 QA 合成案例。從 repo 根目錄執行 `PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -p no:cacheprovider --tb=short -q tests/e2e/ux4_uat qa/test_ux_v4_uat.py`，41 項與 77 個子測試通過（0）。`python3 -B scripts/validate_docs.py` 通過（0）。

本卡交 Antigravity 同版獨審與 hosted CI。合併後由 Supervisor 依下方 DEV-4 流程交回 UX4-UAT，核定含本工具的原卡新 PR／C／M 後才由授權 Windows worker 操作。待 M 實測、看圖與原卡報告後，仍須分別登錄 `operational_acceptance_sha`、`ux_v4_acceptance_report`。合成回歸不授予桌面、原型、外部接線或正式營運驗收。

## 原卡重開後的整合驗收（2026-12-14，待同版審查）

Antigravity 依覆核請求 `6fc27d82ae204f7dbf5bc46313d511d2` 重開 [#97](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/97)。原分支合入 [#109](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/109) 的 dev `849a62d9f33a9089d61d327cd4ab333e40600cba`，整合點 `448297739f8ff23df0846aea14a417dfb4a2aea9`。以 `git diff --exit-code 849a62d9 4482977` 核對同樹（0），第一父鏈自該 dev 基準回溯含 #105、#106。本輪相對 dev 僅更新本報告，API、事件、adapter 契約與 migration 無變更。下方歷次結果各屬原版本。新候選 C 的完整 SHA、命令、退出碼和逐項結果見本輪 UX4-UAT PR 與交接。

|觸發情境或驗收項|實作依據與本輪檢查|仍需的證據|
|---|---|---|
|UI-18 於 1440×900 整頁橫捲|#97 失敗詳下節。#105 在 DeliveryMonitor.tsx 加入具名稱與 tabIndex 的 region，styles.css 的 .m09-table-scroll 限制行內尺寸並容許局部橫捲。delivery-monitor-layout.mjs 在 VM 僅驗 DOM。|Windows Edge 核對頁寬、錯誤碼、操作欄、Tab 及返回焦點。|
|UI-34 搜尋焦點遮字|#106 的 recovery/styles.css 將 filters 與 actions 標籤改為可換行 inline-flex，間距 .5rem。recovery-return-focus.mjs 驗恢復路徑。|同輪檢視搜尋框、標籤間距與鍵盤焦點。|
|operational_acceptance_sha|舊合併版不含兩修正。依下節核對 C、CI、單親合併版 M 與第一父鏈，離線驗 product_binding 和 receipt 拒收錯版。|待 Supervisor 核定三元組及 M 實測後登錄 M。|
|ux_v4_acceptance_report|依下方 §05 五流程、21 UC、21 畫面、X1–X10 與 KPI 明細逐項對照，保留 X6 撤權及 F21 日界。|待 M 的產品 159 項及原型 231 項逐項覆核，附新 PR 證據連結。真實外部接線、政策與法遵核定、災復演練另驗。|

### #97 歷史索引

以下為 `sha256sum` 核對的舊包及 efa0e0f9-worker-index。當輪未取得可核實的授權 Figma Present 工作階段，原型 0/231。所有舊件只供追溯。

```text
fd7133dbd6ab896ab842be7841d938ff31969973df3b4d1a4b0f8a2498797432  UX4-UAT-aac0ca10-smoke.zip
6f0b927762345fad3613d264e0c9f4d1dbc4e180d586a4cd861dc7384405cd89  UX4-UAT-ee117c3d-manual-partial.zip
523b3317bbc7fbfbe808cf828d67d11cf614b20eae366df337dcbc9e37a16eb2  UX4-UAT-ee117c3d-manual-recheck.zip
ba1ab1f7f97e5f3fcd98ca9919c0861c93c1146228a578ad4570fba3a60be400  UX4-UAT-efa0e0f9-edge-manual-01.zip
9d0d68a7b17afce78290cb0dba5b6963adf404be931146513e9ebc09caa36fbc  UX4-UAT-efa0e0f9-edge-replay.zip
3fdeb7f0fb635a84486184fe3b49ba336679ef61aa3dae704a4a8544f96424d6  efa0e0f9-worker-index/manual-commands.json
ed838818f24177b90939fbeba659ec0975ae17eb28dc00f07e5401fb4a84bf34  efa0e0f9-worker-index/product-b.json
1dad02e624ec835d49f8d0434545db6fdfa6fe4d99776ffb9a081c952bab58ef  efa0e0f9-worker-index/figma-present.json
c4ee3707b9408bed65e580a595516c39b626b8e25ab321e6db9fa3c87415dd9d  efa0e0f9-worker-index/worker-result.json
```

## UX4-UAT-DEV-4 新版接回方案（待 Supervisor 核定）

1. 保留 #97 候選 `42e091fb0cf678e94d8e98531d78f3434486ccea`、合併 `aac0ca10cd5289f4028e986dd6cdf77168df2b08` 與全部舊包。Agy 覆核 `df650ae6c4ef49d0ba0388294495c8b8` 指出 DeliveryMonitor.tsx:47–98 桌面錯誤碼截斷、操作欄越界、Tab 未證。#105 單案與 #108 工具候選 `efa0e0f959508f11caf716594ab43d09a94e1b6a` 的舊產品補件均獨立保存。
2. 本工具 PR 基於 #108 合併 `8d2415d09fc06c4c41f57a147981ecfef83ae4fc`，工具候選及其合併 SHA 分別見本卡 handoff 與 GitHub bus。工具合入後，Supervisor 協調原卡指定 reviewer 依 finding 對 UX4-UAT 執行 reopen，保留歷史索引。原 owner 從包含工具的 dev 更新本報告重驗範圍，另開 UX4-UAT PR 到 dev，handoff 新候選 C。Agy 同 C 獨審、CI 綠燈、bus 記錄 squash 合併 M 後才進 acceptance。此開發卡不操作原卡。
3. Supervisor 核對原卡 candidate_sha = reviewed_sha = PR head = C、CI、PR merged 到 dev、merge_sha = PR merge commit = M，另核對工具 PR 來源。發下可信 PR 編號、C、M 三者。Windows 取證與收件工具 HEAD 均指定 C（含已審工具），產品僅匯出 M。要求 M 與 C 同樹，M 的父版已整合進 C，dev 第一父鏈含 M、#105 `1e747292efba216cf721cfa2e3774b90f780fa75` 與 #106 `ae1c3f6943bb42c2deda2138103c99c7c306d000`。若合併帶入未審差異，停止並交 Supervisor 重建同版候選。未來 SHA 由正式交接供應，禁止從回件自選。
4. 依 [Windows 操作](../tests/e2e/ux4_uat/windows/README.md) 在 M 重跑四煙霧、16 步重播、七補圖及 390 項矩陣，逐圖核對 UI-18 局部橫捲、完整錯誤碼、操作欄、Tab 與回焦，重驗 UI-34 焦點與標籤。原型、人工、失敗與未跑分列。原卡新 PR 接收各輪 C/M、摘要、退出碼與去識別索引。待完整覆核後由原生 record-acceptance 分別登錄 operational_acceptance_sha = M 和 ux_v4_acceptance_report，禁止跨版補 #97。下方舊報告保留歷史狀態。
### DEV-4 驗證紀錄

|項目|舊版與修改依據|驗證與限制|
|---|---|---|
|選版與合併來源|#108 合併版執行 `python3 tests/e2e/ux4_uat/windows/run_windows.py --output /tmp/unused --product-sha 8d2415d09fc06c4c41f57a147981ecfef83ae4fc` 退出 2（參數未識別），capture 與 inspect 寫死 #97。新版兩入口共用 product_binding.Binding.verify，export_product 查 ZIP 註記。|cbdafba4a47186eac73d7eb972bcc89556510f15 的 test_product_binding.py 使用暫存 Git 提交替代兩個修正物件，驗同樹、後續 dev、錯 PR、缺修正、錯父版、錯樹、工具竄改與實際 ZIP。四測退出 0。未模擬核准，實際 C/M 待原卡。|
|舊件隔離與取證相容性|inspect_receipt.inspect 比對 Edge/2、PR、工具、雙產品欄、控制台摘要及封閉檔案集。原矩陣 SHA256 `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497`。|實作提交 bdd75c75179d0cc07b50561886f6ba255264b63f 的 test_receipt.py 14 過、Node replay 4 過、tests/e2e/ux4_uat 25 過（含 Python 離線測試，Starlette 棄用警告），均退出 0。合成 PNG、TestClient 與攔截服務啟動只驗本機行為。|
|交接與兩項原卡驗收|命令見 Windows README 開發驗證，最終候選完整 SHA、同版退出碼、PR 與待審狀態見本卡 PR 及 handoff。|VM 未跑 Windows、Edge、原型或人工圖證。兩項原卡驗收均待辦。無 API、事件、migration、產品設定或外部接線變更。|


## #95 重開後的三鏈成本與台北午夜回歸

[Antigravity 退修 77def3e9838947d2b42551f011d75c67](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/95#issuecomment-7675780816)。候選 `7a9256bcfb057de259d5bf6265b5828c81529f9e`，合併版 `83c17c4676c489a6495bb922d7dcc410a2219a20`。同步 dev `21b29b25152f7337a92700621193fb96571b2072` 後整合點 `d8af911aa6297b05d97b7de8cfd07bdb2390650c` 與 dev 同樹。本輪只改本報告及 qa/test_ux_v4_analytics.py。候選完整 SHA、逐項回歸結果及退出碼見本輪 PR。

|項目|依據、重現與修正|結果與限制|
|---|---|---|
|F21 三鏈成本|舊候選在 UTC 16 時段跑 `python3 -m pytest -q qa/test_ux_v4_analytics.py -k three_chain --tb=short`，4 passed、1 failed（1），L459 得 unavailable。整合點只加本輪參數與 Seeder 時點，保留 UTC D+1 截止，以下窄測 155959Z 通過、160000Z 失敗（1）。|改用前一 UTC 日兩個固定時點，起日取 UTC，排他迄日取台北生效日加一天。窄測 2 passed（0）。兩例均走 M14 實際收款及認列核准與 analytics module_data，合成 M02 事件與成本憑證。|
|金額與例外|沿用 test_module_three_chain_postings_reconcile_to_one_cost_statement 全部斷言，收款 109200、認列 104000、成本 900.01、貢獻 103099.99，五類分攤、三鏈貢獻與每戶成本。|兩次 as_of、錯租戶、少一服務、期間不符仍拒絕顯示未證實貢獻。|
|operational_acceptance_sha|待新候選審查、CI 及合併後以新 merge SHA 重跑下列回歸。|舊 #95 結果不沿用。VM 禁止啟動服務、Compose 與瀏覽器測試。|
|ux_v4_acceptance_report|待 Windows／Edge 按下方 B 欄、X1–X10、§05 和 #90 的 X6 逐項補驗，加入 F21 台北午夜前後的明細核對。|待同一 merge SHA 的 PR 報告連結。實體外部接線與政策、法遵核定另列。|

Python 3.12.3、pytest 9.2.0。先設 `export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:`。窄測為 `python3 -m pytest -q qa/test_ux_v4_analytics.py -k module_three_chain --tb=short`。候選逐檔執行 `python3 -m pytest -q "$suite" --tb=short`（suite 取 qa/test_ux_v4_*.py），另跑下表 A、API、Schema、SQL、Adapter、Node、Build、D、S、R 和 #90 的權限及恢復回歸。契約與 migration 無變更，SQL 語法檢查不涵蓋 PG／RLS。

**交 UX4-FINANCE／UX4-KPI 核對日界，政策待定。** finance_control/service.py 的 run_revenue_recognition 以 UTC cutoff_at.date() 及 service_starts_at.date() 比對排程起日。analytics/module_facts.py 的 _unit_cost 則以台北午夜切分發票期間，與生效時間取交集。UTC 16:00 起，UTC 次日的台北零時已到，舊區間為空。只平移起日至台北日期又可能超過當下 UTC 截日。請核對同日與跨月的認列日、有效戶歸屬及排他迄日。本次僅使合成期間涵蓋兩種口徑，未變更產品。巡檢 qa/test_ux_v4_*.py、tests/e2e/ux4_uat 及 synthetic_seed、synthetic_projections 的日期與服務期間，訂閱與 seed 發票沿用契約服務列，結算、稽核與月度認列未見同樣手造單日服務區間。

## #90 重開後的 UC-07、UC-21 與 X6 驗證

[退修 0eb77cc656af43a5a9fb9930eb78674d](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/90#issuecomment-7674710564) 在舊候選 `b5d24b18200f1dfd52b1c4ea837ffd910f933fe0` 及 #90 合併版 `b3ece949dc0351a977280453e26014789ffbc051` 各得 9 failed、7 passed（退出 1）。本分支合入 dev 基準 [#93](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/93) `2410282b02024755c8cdefb2e258fa67e80380ac`，整合點 `f8a48122894fa31040dbf1a540ff2d753b77380a` 與基準同樹。產品修復來自 #93，本次相對 dev 只更新 qa/ux4-uat.md。下表列整合點實測。**含本報告的候選以本次 PR 內逐項重跑結果及完整 head SHA 為準**，合併後另驗。

Python 3.12.3、pytest 9.2.0、Node 22.23.5、npm 10.9.9。先設 `export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:`。以 `sha256sum qa/test_ux_v4_recovery.py` 核對檔案為 `0810beff6325420e65341f69b5ab748319c6325edf16450c2e3da843f2fabbaa`。執行 `python3 -m pytest -q qa/test_ux_v4_recovery.py --tb=short` 得 16 passed（0）。下列行號均屬該檔。

|原觸發情境|正式路徑與斷言|舊版 → 整合點|
|---|---|---|
|簽署人查原簽 L307|recovery/sources.py 的 RecoverySources.read 交給 report_signature/service.py 的 authorize_signature_recovery 核對原簽與現行授權|404 → 200、waiting，覆核者直接操作仍 403|
|簽署人或法遵查詢中撤權 L272–273|RecoverySources.lookup 與 recovery/service.py 的 _handle_command 查後重驗|未查或回 200 → 只查原鍵一次、404，重播仍拒絕，無恢復事件或 outbox|
|授權失效 L368、477|M07 的 _check_access 過濾清單與 signature_unknown 明細|殘留原筆及 [1,1] → 空清單、原筆 404、兩個明細總數 [0,0]|
|查詢中調職 L722|簽署人及法遵在查詢返回時重驗身分|200 → 403，未寫入查詢結果，重播不再呼叫供應商|
|共用 trace L224|M07 的 _recovery_session 按租戶、操作及原請求 aggregate_id 選取回執|兩案 ref 錯置 → verified、failed 各對應原請求|
|返回清單與鍵盤焦點|下方 Build 後執行 R，RecoveryWorkbench.tsx 使用模擬 HTTP 與 jsdom|15 passed（0），含 403／404 移除過期資料、雙容器定位、使用者改變焦點與切換身分。實機仍待 B|

### 回歸範圍與交接

- 下方固定版命令表的 API、Schema、SQL、Adapter、Node、Build 及 D、S 在整合點均退出 0。14 模組、240 操作、406 schema、64 事件、447 正例及 475 反例、7 檔 2600 條 SQL 語法、8 adapter、4 Node。Vite 8.3.8 的 JS 691.69 kB 有分包警告。契約與 migration 未改，PG/RLS 待 hosted CI。
- M06 與 M07 同一 pytest 行程會因同名 conftest 匯入錯誤中止收集（2）。按 CI 分開執行 Adapter 及 `python3 -m pytest -q qa/test_platform_runtime.py tests/modules/report_signature --tb=short`（67 passed，0）。`python3 -m pytest -q qa/test_{cross_module_runtime,event_ordering,synthetic_world,ui_registry}.py --tb=short` 得 37 passed（0）。Starlette TestClient 有棄用警告。
- A 在整合點 5 passed（0），含 C 的 test_three_services_same_world。同租戶標準履約、付費模型與親帶專屬研究核對逐人回執及拒絕跨會員讀取。業務與財會控制依下方 §05、X1–X10、KPI 表分辨同租戶斷言與獨立案例。候選重跑全部 `qa/test_ux_v4_*.py`，按檔分行程，另跑兩次 `python3 -m pytest -qs qa/test_ux_v4_uat.py` 比對前 13 行。恢復、KPI 複跑不重複計數。
- **operational_acceptance_sha 待驗**。Antigravity 審查及 CI 通過後，須使用新 merge SHA 重跑。VM 禁止啟動服務、瀏覽器測試及 Compose。Windows／Edge 依 `0931ca7e4a5a62f2fe278617810eb6d373ec976d` 的 §05 及下方 B 欄逐項記錄 21 UC 五態、21 畫面與操作交接。X6 加驗 F05 → F20 → F21，查詢中撤權後不可見舊原件，返回清單驗證焦點及捲動，再以原角色核對 KPI 與回執。
- **ux_v4_acceptance_report 待驗**。在新 PR 附同一 merge SHA 的實機證據、各案例結果和缺口，再登錄報告連結。原型 105 態、231 條導覽均未在此 VM 點驗。外部接線、公司政策及法遵核定另列於文末。

## 2026-12-13 真實 M02 合成綁定交接

Antigravity 退修 8a89c7d2780148058a7631e7e5053a1c，原候選 `daf9d296abf16aec1dbd3b3321c75dc433d6a4fa` 經 [#87](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/87) 合入 dev。本輪以該 merge `241cb17ad3b53e838762cba110ff4824f176a9a4` 為基線，保留原分支歷史。產品及測試 head `ed3e5995f9ebab2a73ecc54ae41477d031eae68c`，其後只改本報告。核對方式為 `git diff --exit-code ed3e599 HEAD -- . ':!qa/ux4-uat.md'`。完整候選 SHA 見同分支 PR head 與 handoff，合併後另驗。

先執行 `export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:`。下表 C 為 `python3 -m pytest -q tests/e2e/ux4_uat/test_bound_receipts.py --tb=short -x`。下方舊輪命令及結果按各自 SHA 留存。

|觸發情境與驗收項|原始碼與證據|結果及限制|
|---|---|---|
|X2 有效親帶投組收件遭隔離|原 reviewer 腳本未留在此工作樹。0dda611b45ab58bca00e83ffd90de65f7eeab3ce 僅加重現，C 在 bind_dedicated 取得 M02 綁定後，正式 POST /api/v1/decision-events 回 409 DECISION_MEMBER_BINDING_MISSING，1 failed（1）。最初準備資料缺方案核准及時間格式錯誤已校正，均未計入重現。|apps/api/src/modules/decision/synthetic.py 的 SyntheticMemberPortfolioLookup.lookup 每次以租戶和 UUID 延遲取得 M02 member_portfolio_binding。非 UUID 保留既有 demo，未知引用隔離。b58f65c76a8a601899f0e2cba63c0773abbe3160 同一 C 回 202，1 passed（0）。27c8eb4 起沿用原 lookup 入口，維持 demo 回歸。|
|授權與有效期|decision/member_portfolio.py 保存來源快照與授權紀錄 ID，原 SQLite JSON 可讀。M02 MemberPortfolioService._binding 核定客戶、會員、分析權限、Profile 與權益。M01 以 customer_id 識別 Profile。有效起點取 bound_at、source_as_of 較晚者，終點取 entitlement_valid_until、source_valid_until 較早者，終點不含。|ed3e599 的 C 共 3 passed（0）。含跨租戶查無、錯客戶、Agent、版本、未知引用、綁定前決策拒絕，終點以 usable_at 驗證。實際 PATCH Profile 或停用權益後新事件 409，原案補研 409。M02 無獨立 Agent 版次，本地僅接受 synthetic-member-agent-01 的 1 版，未知版拒絕。正式版次來源待供應商合約。|
|研究交接、簽署與 M07 直接入口|decision/intake.py 的 _grants 對有來源快照的 M02 綁定套用合成研究團隊，單投組限制優先。authorize_research 仍核對原始及現行授權、受派人、證據及綁定。qa/test_ux_v4_research.py 的 publish_decision 依案件區分冪等鍵，重放沿用同鍵，核對既有發布保留且僅新增一筆。|C 的 test_three_services_same_world 使用 qa/test_ux_v4_uat.py 的 tenant、fulfill_standard、subscribe_model、bind_dedicated。甲完成標準履約及付款同步，乙授權親帶。模型及會員分別簽驗收件 202、接手、補研、指派、重新覆核、簽章驗證、自動發布及本人單筆受理。對方報告 403，feed 無該筆。analyst-2 在 M05、M07 被拒，乙撤權後受派人直接讀取 M07 被拒。|
|替身邊界|C 只把合成目錄 model-a 的 listing 與 offer 對齊 MODEL-SYN-01，沿用合成公司核准、會員來源、付款與外部服務。未替換 M05 lookup、M02 選擇或同步結果。|bind_dedicated 另有獨立合成採納回報，未作為發布或交付證明。M09 回執取自本次正式版本的 publication_id。未驗 Pantheon 回寫、券商成交或真實外送。|
|API、Schema、SQL、Adapter、Node、Build|ed3e599 依下方固定版命令表執行。npm install 已於 e634408 的相同 admin 樹安裝相依，ed3e599 再跑 build。|均退出 0。14/14、240 操作、406 schema、64 事件、447 正例、475 反例、7 檔 2600 條 SQL 語法、8 adapter、4 Node、tsc 和 Vite。JS 691.22 kB 分包警告。無 OpenAPI、事件、migration 改動，未跑 PG/RLS。|
|RBAC 與簽署|ed3e599 執行 `python3 -m pytest -q qa/test_platform_runtime.py tests/modules/report_signature --tb=short`|67 passed（0）。涵蓋拒絕稽核及租戶隔離。TestClient 有 Starlette 棄用警告。|
|指定回歸|27c8eb4be75a21c988d10732483f9025c38f9de6 執行 `python3 -m pytest -q qa/test_ux_v4_{decision,member_portfolio,member_research,research,uat}.py tests/e2e/ux4_uat/test_decision_receipts.py --tb=short`。其後 ed3e599 只擴充未列入此命令的 C，`git diff --exit-code 27c8eb4 ed3e599 -- . ':!tests/e2e/ux4_uat/test_bound_receipts.py'` 退出 0。|39 passed（0），含 M07 單筆、版本、清單、簽章撤權與回執重放。原 A 的兩個替身案例仍保留。|
|同版三鏈、業務、財會控制與 KPI|ed3e599 依固定版命令表執行 A、T。將 T 輸出前 13 行與下方 KPI 表的指標、狀態及筆數逐行 diff。|A 5 passed、T 7 passed、diff 皆退出 0，預設 SQLite 檔不存在。C 為 A 的子集。T 包含退款查原筆和稽核封包，與 C 分開建立租戶。6 項 unavailable 未補值。|
|其餘跨流程|ed3e599 逐一執行 `python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_$suite.py --tb=short`。suite 依序取 analytics、crm、matching、audit、recovery、compliance、shell、service、subscriptions、delivery、finance、profile、catalog、people、aml。|依序 21、7、8、5、7、13、9、4、5、2、6、13、6、12、4，共 122 passed（各退出 0）。本輪各命令無失敗或跳過，重複覆蓋不累計。|
|operational_acceptance_sha、ux_v4_acceptance_report|本輪本機證據見本節與下方矩陣。待 Antigravity 審查、同候選 hosted CI、合併後依實際 merge SHA 重跑與登錄。|兩項均待驗。VM 禁止啟動伺服器、Playwright 及 Compose。Windows/Edge、鍵盤、可操作表單、法遵、政策、真實供應商、災復等保留「留待驗收」全部門檻。|

## 前輪紀錄 2026-12-13 接續 Antigravity 退修與 M07 交接

dev 與 merge-base 為 `476eb4690720615405cdc5d3f6ccb02457263d04`。沿用 PR #87 的 `codex2/ux4-uat` 與起始 head `2eb5a64b5a425ca90979dc62805dd81f2156f681`，保留 Antigravity 退回的 `b4d38ed006ffc6b29bce4c9a972ceedc4fcfe630` 及歷次修補。授權修補 `78ceb1a81f4cd6c801440223bda06ec60f7ca9ca`，本輪產品與整體回歸 head `88c19f50a3ab24ccb6c866380d8004212888d9ba`。重啟測試隔離版 `2b05e8d399ac6cb6d235d22162237e8a5125b2e8` 僅改 qa/test_ux_v4_decision.py。之後只提交本報告，以 `git diff --exit-code 2b05e8d HEAD -- . ':!qa/ux4-uat.md'` 核對。候選完整 SHA 以 PR head 和 handoff 同值為準，合併後另驗 merge SHA。

依據為 3089b02 的 project/ux-v4-execution.md、6f4b671b 的 docs/ux-v4/02–05、0931ca7e 的 05 更新。F 使用 §05 原型編號，UI 使用 §03 工程畫面編號。以下命令沿用下方固定版命令表，先執行 `export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:`。A 的模型、會員案例各有獨立合成世界。T 在一份合成資料跑三契約，A 仍使用 M02、M05 邊界輸入，尚缺從同一份申辦資料一路到個別交付的實機驗證。

|問題或驗收項|正式路徑及操作|結果與限制|
|---|---|---|
|直接取得他人會員內容|2eb5a64 執行 `python3 -m pytest -q qa/test_ux_v4_member_research.py::test_direct_m07_reads_require_member_assignment_and_current_binding --tb=short`。report_signature/plugin.py 注入 research/http.py 組裝的 ResearchWorkbench，service.py 的 _check_access 涵蓋單筆、清單、版本及內部工作台。|原版 1 failed（1），未受派及撤權各三次 200。78ceb1a 會員研究與 A 合跑 5 passed。修後受派人三次 200，未受派與撤權拒絕。|
|新命令及回執|88c19f5 執行 `python3 -m pytest -q qa/test_ux_v4_member_research.py tests/e2e/ux4_uat --tb=short`。research/service.py 的 authorize_report、_case_scope、_report 核對 M05/M06 案件、候選、受派人、原始與現行授權、租戶、會員與歷史資產。建立版本與覆核須經能固定證據歸屬的工作台。|會員 5、A 2，共 7 passed（0）。跨租戶覆核初測先回 422，加入 _preflight 後直接命令在查物件前回 404。另驗來源缺失、跨會員資產替換、重播與新鍵拒絕。簽署包寫入移至授權、回執及 CAS 後。|
|簽署、副作用與交付|report_signature/service.py 在 _run_command 交易內、_idempotency_lookup 和建立 provider session 前重查。decision/synthetic.py 的合成簽署與撤銷授權採 m07 前綴，避免加入 M05 指派清單。回呼維持 signature_adapter，由已存請求取 signer_id 核對專屬授權。|新命令及原回執分別撤權，凍結、簽署、回呼拒絕前後 session、版本、簽署、回執、outbox、發布一致。復權重播回原值，單一 session，A 驗證唯一發布與本人交付。無真實簽署或外部發送。|
|M07 與其他回歸|`python3 -m pytest -q tests/modules/report_signature --tb=short`、`python3 -m pytest -q qa/test_{cross_module_runtime,event_ordering,synthetic_world,ui_registry}.py --tb=short`|56、37 passed（均 0）。含資格、異人覆核、CAS、稽核與事件。無契約或 migration 變更，合成授權及證據仍依執行個體，正式權威資料與儲存待接。|
|Q1–Q3 與重啟隔離|88c19f5 按下表 Q1–Q3 執行，JUnit 目錄改為 /tmp/ux4-88c19f5。Q2 的 test_default_development_sqlite_path_survives_restart_without_environment_override 主動移除環境設定，在 KPI 雙輪結束後另建 69632 bytes 的預設檔。|41、60、52 passed（均 0）。將本輪產生的檔案移至測試暫存目錄。2b05e8d 先斷言正式預設路徑，再只將 DEFAULT_DECISION_DATABASE_PATH 指至 tmp_path，實際重啟兩次並核對持久化回執。以 `python3 -m pytest -q qa/test_ux_v4_decision.py::test_default_development_sqlite_path_survives_restart_without_environment_override --tb=short` 重跑 1 passed（0），預設檔不存在（0）。|
|2b05e8d 重驗|重跑前述會員研究與 A 合併命令、T，並以 `D=/tmp/ux4-2b05e8d`，逐項 `suite` 取 decision、recovery、member_portfolio、research、compliance、shell 執行 `python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_$suite.py --junitxml="$D/$suite.xml"`。|會員與 A 共 7、T 7、Q2 依序 21、7、5、5、13、9 共 60 passed（均 0）。T 前 13 行與 88c19f5 第二輪 KPI 一致，全部結束後預設 SQLite 檔仍不存在（均 0）。|
|T 與 KPI|T 及 `python3 -m pytest -qs qa/test_ux_v4_uat.py` 兩輪。以 `diff -u <(head -13 "$D/KPI1.log") <(head -13 "$D/KPI2.log")` 比對，執行前與每輪結束均檢查 `test ! -e .local/longhao/m05-decision-inbox.sqlite`，本輪 D 為 /tmp/ux4-88c19f5。|T 7 passed，雙輪各 1 passed，diff 和未落盤檢查均 0。下表 13 筆狀態及明細數未變，含 6 項 unavailable。Starlette TestClient 有棄用警告。|
|契約與建置|API、Schema、SQL、Adapter、Node、Build 使用下表命令。D、S、R 套用同一暫存目錄的 ui 相依。|均 0。14/14、240 操作、406 schema、64 事件、447 正例、475 反例、7 檔 2600 條 SQL 語法、8 adapter、4 Node。tsc、Vite 通過，691.21 kB 分包警告。D、S 通過，R 11 passed（均 0）。無本機 PG 或 RLS 實測。|
|operational_acceptance_sha、ux_v4_acceptance_report|交 Antigravity 同候選審查，CI 由既有 PR workflow 收錄。|尚未登錄。待合併後依 merge SHA 重跑並由 lifecycle 登錄，不能沿用舊 CI 或 KPI 卡。|

## 歷史證據

原固定執行版本 `0fe8c54bc3429cc2e57f39b87745c0103577a289`，含 `c90939862d25ef3c29b96ef55aa3783195996ae4` 的三契約測試及後續財會、稽核斷言。下列歷史退修與阻斷依當時版本保留。

## PR #87 專屬研究修補與新阻斷（2026-12-13）

Codex2 接續 Antigravity 對 b4d38ed 的退修。起始 HEAD、遠端及 PR 均為 `d91b0f67cbeea2971d07c42d94336516bee66ac1`，已含 acc853a，無未提交修改。`git fetch origin` 後 `git merge origin/dev` 回報已是最新，merge-base 與 dev 均為 `476eb4690720615405cdc5d3f6ccb02457263d04`。本輪程式固定版 `75b8b92fe56cfdeadaecee4e43d88afb776a6e80`，追加直接讀取測試並調整 CI 順序後，驗證版為 `869dad9487c864261bbd038848a07a977b835332`。兩版間產品碼相同。以下沿用固定版命令表的索引和命令，較早結果保留作對照。

|觸發情境|實作與證據|結果及限制|
|---|---|---|
|X2 受派人開工作台|原版 d91b0f6 跑 A，模型通過、會員 404 RESEARCH_SOURCE_NOT_FOUND（退出 1）。modules/decision/intake.py authorize_research、synthetic.py evidence_exists、research.py handoff 和 find_shared，modules/research/http.py SyntheticDecisionReadPort、service.py _scope、_report、_report_service 及 artifacts.py。|75b8b92 跑 A 2 passed（0）。依 M05 與 M06 雙方受派人、現行及原始投組授權和證據核對。合成法遵覆核員列入該投組授權。命令專用 M07 lookup 不寫入共用目錄。正式版本重新覆核、資格與簽署流程經 qa/test_ux_v4_research.py publish_decision，驗證一筆發布、僅本人有回執，另一會員 feed 空、報告 403，且 find_shared 未選入。僅本地模擬簽章。|
|編修、下載、跨租戶、跨客戶、重播|869dad9 執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_member_research.py --tb=short`。|2 passed、1 failed（1）。工作台兩案涵蓋未指派、撤回 binding、權益與版本變更、覆核員撤權、來源與資產替換、舊版 412、錯誤基版 409、上傳與覆核重播。合成檔案、檢核、證據及簽署包按 customer_id 隔離。工作台快照僅存於合成執行個體。|
|直接讀 M07 仍放行|同命令加選 `::test_direct_m07_reads_require_member_assignment_and_current_binding` 於檔名後。先經正式 M05 接手、補研、主管指派與工作台上傳，再以 analyst-2 及撤回 binding 後的 analyst 讀取 GET /api/v1/reports/{id}、/api/v1/reports/{id}/versions、/api/v1/report-versions/{id}。|預期 403 或 404，實際兩組均 [200,200,200]，同期工作台拒絕 404。modules/report_signature/http.py _dispatch 直接呼叫 service.py get_report、list_report_versions、get_report_version，角色及租戶檢核未涵蓋會員授權。M07 公開候選和案件 lookup 只供建立，無法攔截這些讀取。|
|CI 與資料庫|[869dad9 的 GitHub Actions](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49105273643) 的 .github/workflows/ci.yml 第 10 步執行 A，第 11 步執行 `python -m pytest -q qa`。|A 2 passed（0），QA 232 passed、1 failed（1），唯一失敗同上。PostgreSQL 16.16 migration、seed、RLS、outbox 與角色斷言 64 項通過，未驗應用併發。無契約、migration、共用投影、registry、admin 測試變更。|
|SQLite 與 KPI|75b8b92 依下方退修追蹤的 env -u 命令連跑兩輪，另指定新路徑跑 T。|各 1 passed，前 13 行 diff 0，與下表一致。預設檔與指定檔均未建立。T 7 passed（0）。|
|同程式碼回歸|75b8b92 起跑，Q1–Q3、API、Schema、SQL、Adapter 與逐目錄模組命令另設 `LONGHAO_DECISION_SQLITE_PATH=:memory:`。|退出均為 0。Q1 41、Q2 60、Q3 52。14 組模組 701 passed，含 agora_review 52、pantheon_intake 34、report_signature 56、publication 49、legendflow_delivery 73。Adapter 8。API 14/14，Schema 240 操作、406 schema、64 事件、447 正例與 475 反例，SQL 7 檔 2600 statements。|
|管理端|fed57a6 執行 Node、Build，869dad9 執行下方 D、S、R。兩版管理端無差異。|Node 4、Build 通過（分包警告）、D 和 S 通過、R 11，全為退出 0。未啟動服務、瀏覽器或 Docker。|
|operational_acceptance_sha、ux_v4_acceptance_report|未交審，未合併，兩項皆未登錄。|待 Supervisor 協調 M07 steward 確認唯一寫入權，擴充 modules/report_signature/service.py 與 plugin.py 的會員授權整合。所有查詢與寫入須共用授權，包括直接覆核、凍結、簽章、回呼及冪等回執前的驗證，保留簽署資格與稽核。修後重跑同案及所有相關回歸，再由 Antigravity 獨立審查。|

本節更新下方原驗收矩陣中 X2 的進度。21 UC、21 畫面、三條完整服務鏈、十項跨流程、OPS Edge、法遵與發布驗收仍依文末清單逐項補證。

## PR #87 退修追蹤（2026-12-13）

Antigravity 退回 `b4d38ed006ffc6b29bce4c9a972ceedc4fcfe630`。本輪以相同 dev 基準驗證修補 `acc853a72ced964fee72402e69bcd2a4730d2fa2`。下節 A、T 為命令索引，原固定版數據保留供比較。Python 3.12.3、pytest 9.2.0，先設 `export PYTHONPATH=.:apps/api/src`。

|項目|實作依據與重跑方式|實測與剩餘條件|
|---|---|---|
|M05 污染|每版各用新目錄，執行 `D=$(mktemp -d)`、`LONGHAO_DECISION_SQLITE_PATH="$D/probe.sqlite" python3 -m pytest -qs qa/test_ux_v4_uat.py`、`test ! -e "$D/probe.sqlite"`。正式路徑為 modules/decision/synthetic.py 的 register → SQLiteDecisionRepository(decision_repository_path())。|舊版 1 passed (0)，建立 65536 bytes，檔案不存在檢查失敗 (1)。新版 qa/test_ux_v4_uat.py 的 tenant 在 bootstrap 前以 monkeypatch 設 :memory:，1 passed (0)，無檔 (0)。未改正式持久化、契約或 migration。|
|KPI 與研究回歸|新版 `env -u LONGHAO_DECISION_SQLITE_PATH python3 -m pytest -qs qa/test_ux_v4_uat.py` 連跑兩次，另以全新暫存檔路徑覆寫 LONGHAO_DECISION_SQLITE_PATH 執行 T。|兩次各 1 passed (0)，預設 .local/longhao/m05-decision-inbox.sqlite 均未建立，前 13 行 diff (0)，與下方 KPI 表一致。T 7 passed (0)，未建立指定檔。各次均有 Starlette TestClient 棄用警告。|
|X2／UC-10|新舊版均執行 A。test_decision_to_individual_receipts → publish_decision → research-workbench → _scope，詳見下方未解 X2。|兩版均 1 passed、1 failed (1)。新版 member 404 RESEARCH_SOURCE_NOT_FOUND，correlation_id `a9b65755-b1c3-400b-b61a-28b153bde211`。待 Supervisor 協調 Claude2 重開 UX4-RESEARCH，由 Codex 補專屬交接，核對 customer_id、asset、assignee、binding 及 find_shared 排除專屬資料。|
|operational_acceptance_sha 與 ux_v4_acceptance_report|兩項皆待驗。dev 476eb469 仍拒絕專屬來源。|待修補合入 dev 後評估將 A 加入 CI，重跑 A、T、Q1–Q3 並交審。此輪未重跑 Q1–Q3，未在受限 VM 啟動瀏覽器或服務。合併後仍須依下方清單補證。|

## 固定版命令與證據

自 repo 根目錄，以 Python 3.12.3、Node 22.23.5、`export PYTHONPATH=.:apps/api/src` 執行。表中短名對應 `qa/test_ux_v4_<短名>.py`，同名測試檔及下列命令為逐列重跑入口。括號內為退出碼。JUnit 輸出目錄可另指定。Q 組拆分以便重跑，測試各自注入合成情境，T 的三份契約、商機、對帳、退款及封包使用同一個 runtime。

|代號|命令|結果|
|---|---|---|
|A|`python3 -m pytest -q tests/e2e/ux4_uat --tb=short`|1 passed、1 failed (1)，X2 阻斷 UC-10|
|T|`python3 -m pytest -qs qa/test_ux_v4_uat.py qa/test_ux_v4_research.py qa/test_ux_v4_analytics.py::test_decision_kpis_require_signed_publication`|7 passed (0)，含 test_three_contracts_and_scoped_drills|
|Q1|`python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_{analytics,crm,matching,audit}.py --junitxml=/tmp/ux4-uat-476eb46/q0.xml`|41 passed (0)|
|Q2|`python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_{recovery,member_portfolio,research,decision,compliance,shell}.py --junitxml=/tmp/ux4-uat-476eb46/q1.xml`|60 passed (0)|
|Q3|`python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_{service,subscriptions,delivery,finance,profile,catalog,people,aml}.py --junitxml=/tmp/ux4-uat-476eb46/q2.xml`|52 passed (0)|
|API|`python3 -m longhao_platform.main --check`|14/14 ready (0)，synthetic|
|Schema|`python3 scripts/validate_contracts.py`|240 操作、406 schema、64 事件、447 正例及 475 反例 (0)，含 adapter ports|
|SQL|`python3 scripts/validate_sql.py`|7 檔 2600 statements 語法通過 (0)，未跑 PostgreSQL migration 或 RLS|
|Adapter|`python3 -m pytest -q tests/modules/agora_review/test_contract_worker_http.py`|8 passed (0)，本地契約、拒絕、重放|
|Node|`node --test apps/admin/tests/*.test.mjs`|4 passed (0)，AML 匯出與會員工作區用戶端|
|Build|`npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --package-lock=false --fetch-retries=1` 後 `npm run build --prefix apps/admin`|相依安裝於基準，固定版 tsc、Vite 通過 (0)，JS 691.21 kB 有分包警告|

本地 DOM 測試另用暫存相依，無 listener。以下 D、S、R 依序對應三行測試。D 驗證原交付對帳與更正，使用模擬 HTTP。S 透過標準輸入輸出走 TestClient。R 使用建置成品與模擬 HTTP。D、S 各通過 (0)，R 11 passed (0)。

```bash
D=$(mktemp -d)
export NODE_PATH="$D/ui/node_modules" PYTHONPATH=.:apps/api/src
npm install --prefix "$D/ui" --no-save --ignore-scripts --no-audit --no-fund --package-lock=false jsdom@26.1.0 tsx@4.20.6
"$D/ui/node_modules/.bin/tsx" --tsconfig apps/admin/tsconfig.app.json apps/admin/tests/delivery.mjs
"$D/ui/node_modules/.bin/tsx" --tsconfig apps/admin/tsconfig.app.json apps/admin/tests/subscriptions.mjs
node --test apps/admin/tests/recovery-return-focus.mjs
```

基準另跑 `python3 -m pytest -q qa` 229 passed (0)，以及逐目錄 `for suite in tests/modules/*/; do python3 -m pytest -q -p no:cacheprovider "$suite"; done`，14 組皆退出 0，共 701 passed。基準結果不含新增的 T。

## §05 三條服務鏈與業務、財會控制

T 的 tenant 使用公司核准替身、合成商品及來源。甲持標準契約再申辦模型，乙持親帶契約，三份契約 ID 互異。以下「通過」限所列斷言。B 表示需在准許啟動服務的獨立桌面環境補驗，本 VM 禁止產品及瀏覽器測試伺服器。

|流程與 F 路徑|命令、證據|實測|未驗原因與承接|
|---|---|---|---|
|模型 01/03/02/06/09/10/04/05/11/13|T subscribe_model、Q2 decision/research、Q3 subscriptions/delivery|付款前零有效權益，付款後契約生效，兩個模型出現在同步回執|C 對齊合成目錄並驗證付費甲收件，A 另驗多會員受理，尚缺訂閱至 360 同筆實機串連，見 X1、B|
|標準 13/14/21|T fulfill_standard、Q3 service|客服轉分析師，履約引用同一研究版與契約服務，會員內容雜湊吻合交付，成本來源含履約|缺核定工時費率，金額不可推定，B|
|親帶 01/03/09/10/12/04/05/11|T bind_dedicated、Q2 member_portfolio|授權、主管綁定、甲代報 404、乙不採納且無成交證據|T 注入採納回報用快照，C 以 M02 同筆綁定另送決策並取得乙的專屬回執。直接隔離見本輪 M07，B 待補|
|業務 06/13/14/10/07/21|T tenant、Q1 crm|商機、轉換、歸屬與 M10 明細可追，另驗同來源歷史分群|T 無成熟升級與續約 cohort，分群操作待 B|
|財會與控制 10/08/21/15/16–20|T recover_refund、seal_audit_sample，Q2 compliance/recovery、Q3 finance/aml/people|收入、獎金批次、對帳批號、原付款、退款逾時查原筆、兩次回調僅一次提交、稽核抽樣封包|稽核來源為另建合成控制事件，AML、法遵、人員為獨立案例，尚缺連續桌面交接 B|

## 21 UC 的操作、例外及恢復

每列均需 B 補齊入口、正常、例外、退回、恢復五態（共 105 態）、跨角色下一步及回執。結果限所列 API/DOM 行為。Q 後的檔名可在該組 JUnit 以 classname 篩選。無瀏覽器截圖或實機鍵盤通過紀錄。

|UC|F|命令與檔名|局部實測與下一步|
|---|---|---|---|
|01 註冊與投資履歷|03/13|Q3 profile|註冊重放、退回更正保留答案、重複聯絡轉人工，B 核對附件|
|02 型錄|02|Q3 catalog|來源異常隔離、覆核後暫停不回舊版，B 查上下架|
|03 匹配|03/13|Q1 matching、S|拒絕後不可選，正向選兩項 200，B 查理由與篩選|
|04 模型訂閱|10/13|T、Q3 subscriptions、S|申辦 201、撤回 200，延遲同步重查，B 核對客簽及權益分段|
|05 決策接收|04|Q2 decision|同事件去重、異雜湊隔離、主管重開，B 比對持倉|
|06 研究編修|05|Q2 research|下載、退修、新版比較、舊版 412，B 檔案操作|
|07 簽署與發布|05/11|Q2 research/recovery|覆核至唯一自動發布、未知查原簽，B 簽前預覽|
|08 訊號交付|11/13|Q3 delivery、Q1 analytics、D|逐會員隔離、重複回執僅計一次、原筆對帳，B 更正與撤回|
|09 專屬投組|12|C、T、Q2 member_portfolio|授權綁定、撤銷與資格重查，B 核對授權歷史|
|10 專屬決策|12|C、T、Q2 decision/member_portfolio、Node|補充研究、拒絕代報、不推定成交，B 與 X2|
|11 來源及指派|06/13|Q1 crm|重複分派、同意撤銷阻擋聯絡，B 逐來源篩選|
|12 同來源考核|07/21|Q1 crm/analytics|獨立核准、歷史規則與成熟期，B 下鑽比較|
|13 固定方案|06/09|Q3 subscriptions、S|固定價、拒絕自行改價、停用隱藏，B 方案容量|
|14 履約與客服|13/14|T、Q3 service|雙佇列分流、資格交接、工時與投訴獨立覆核，B 追蹤回覆|
|15 收款與收入|08/13/21|T、Q3 finance|原應收與對帳差異、收入結帳，B 明細與審批|
|16 退款|15|T、Q3 finance、Q2 recovery|查原付款、異人覆核、逾時恢復與獎金沖回，B 試算|
|17 AML/CFT|16|Q3 aml、Node|一般身分拒絕、受限主管退回再核、匯出中性狀態，B 分角色遮罩|
|18 素材與制度|17|Q2 compliance|版次、使用證據、制度與未核准服務關閉，B 保留 01–03|
|19 人員與衝突|19|Q3 people|資格失效、迴避轉派、異人權限覆核，B 個人交易表單|
|20 稽核與改善|18|T、Q1 audit|範圍核准、封包、缺失與獨立複查，B 底稿查閱|
|21 營運與恢復|01/19/20/21|T、Q2 shell/recovery、Q1 analytics、R|角色待辦、查原筆、下鑽與焦點模擬，B 真鍵盤|

## §05 畫面逐項驗收

右欄為 B 所需的實機操作。F09、10 在 §03 沒有同名獨立編號，依業務、匹配與客戶入口驗。UI-04/05、UI-08/09 等共用同一原型的操作需分驗。

|F|畫面與 UI|命令與局部證據|B 待驗|
|---|---|---|---|
|01|我的工作 01|Q2 shell 角色與空清單、錯誤重載|接手／退回／轉派|
|02|型錄 04/05|Q3 catalog 快照與暫停|版本、風險與來源切換|
|03|屬性匹配 03|Q1 matching、S 勾選及送出|鍵盤篩選、排除說明|
|04|決策 Inbox 07|Q2 decision 去重與重開|持倉差異、指派|
|05|研究與簽署 08/09|Q2 research 舊版不可覆核|下載、上傳、比較、簽署|
|06|商機 11/12|Q1 crm 公平分派與同意限制|搜尋、原因、個人接手|
|07|績效 13|Q1 crm 規則版次|同來源 cohort 切換|
|08|財會 15|Q3 finance 批次控制總數|差異清單、核准|
|09|方案目錄|Q3 subscriptions 禁改固定價|價格、期間、容量|
|10|訂閱申辦|S 建立撤回、T 付款啟用|驗證錯誤、補件、回執|
|11|發布交付 10|D 逐筆查原、更正連結|逐列回執、撤回|
|12|專屬投組 06|T 代報遭拒、Node 版本|授權、撤銷、回報|
|13|客戶 360 02|Q3 profile 七來源與跨客拒絕|頁籤與遮罩|
|14|客服 14|Q3 service 投訴交接|雙佇列切換、回覆|
|15|退款 15|T 逾時單次提交|試算、查原與會計調整|
|16|AML 16|Q3 aml 受限、Node 匯出|一般／主管畫面差異|
|17|法遵 17|Q2 compliance 版本證據|退修、使用及制度三案|
|18|稽核 18|Q1 audit 抽樣、封包與複查|底稿、報告、改善|
|19|人員 19|Q3 people 利衝轉派|有效期、迴避與覆核|
|20|異常 20|Q2 recovery 原筆、R 返回|Edge 原列焦點及雙捲動|
|21|分析 21|T 13 個授權明細、Q1 analytics 越權拒絕|期間、分群、來源回跳|

## §04 十個跨流程案例

每筆另需 B。下列符號是同檔案內 pytest 函式名稱（省略 test_ 前綴）。

|案例|命令與定位|實際結果與邊界|
|---|---|---|
|X1 共用決策逐人交付|C、A decision_to_individual_receipts[model]、Q3 delivery|C 付費模型僅甲受理。A 的雙訂閱替身另驗一次發布、兩筆受理、兩人皆可讀；未驗外部送達|
|X2 專屬研究只給本人|C test_three_services_same_world、T bind_dedicated|ed3e599 同一綁定完成補研、簽發與乙單筆受理，甲 403，撤權後 M07 拒絕，仍待 B|
|X3 無匹配不成交|Q1 matching decline_survives_updates_and_authoritative_suitability_denial_blocks_selection|不適合時候選空，無有效上架時提交選擇 409|
|X4 升級失敗|Q1 crm failed_upgrade_preserves_original_contract_and_entitlement、Q3 subscriptions reject_upgrade|原契約與權益保留|
|X5 分析師退回|Q2 research frame05_download_edit_compare_and_independent_reviews|退回、拒絕、修訂，舊版 412，範圍未定凍結 409，M08 零發布|
|X6 簽署未知|Q2 recovery unknown_signature_looks_up_single_authorized_original_and_waits_for_verified_callback|原簽查詢，等待驗證回調，無重簽|
|X7 單人失權|Q3 delivery one_verified_publication_two_independent_deliveries、decision_subscriber_cut_and_exclusive_owner|模擬撤權後甲 403 且 feed 空，乙仍 200；另驗模型快照排除失權者|
|X8 退款未知|T recover_refund、Q2 recovery refund_timeout_queries_same_key_without_resubmitting_and_accounts_once|查同鍵、轉交、重放回調，提交與入帳各一次|
|X9 受限 AML|Q3 aml clean_then_match_return_and_clear_through_role_handoff|一般角色與未授權附件 403，異租戶 404|
|X10 變更規則保留歷史|Q1 crm rule_simulation_independent_approval_and_historic_cohorts|舊案維持 v1，兩版 cohort 分母各為 7、1，行銷不可讀人員明細|

## 13 項 KPI

以 `LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -m pytest -qs qa/test_ux_v4_uat.py` 連跑兩次，皆 1 passed (0)，13 行輸出 diff 為空。T 預設 SQLite 可保留先前決策，原跑 signal_processing_time 有 4 筆診斷，隔離後皆為 2 筆。下表採隔離結果。T 以 module_data、台北日期前後兩天、首份 overview 的 as_of 和相同 source_version 讀取各角色 records。每個明細都檢查來源不含 MOCK，行銷查退款 403。下表是 T 的實際輸出。Q1 analytics 的 test_all_thirteen_have_period_formula_source_version_and_authorized_reference 另用 mock_reconciliation，13 項合成來源案例不能填補 T 的缺口。

|指標|角色|狀態|明細筆數|核對或限制|
|---|---|---|---:|---|
|eligible_match_rate|suitability-reviewer|complete|1|甲的匹配|
|recommendation_acceptance_rate|suitability-reviewer|segmented|3|分群保留，未合併比率|
|signal_processing_time|research-supervisor|unavailable|2|缺完整決策時間鏈|
|research_basis_completeness|research-supervisor|unavailable|0|T 共用研究未綁 Inbox 事件；另驗 Q1 decision_kpis_require_signed_publication|
|valid_delivery_rate|delivery-operator|partial|1|原筆受理待送達，成功分子 0|
|same_source_upgrade_rate|sales-supervisor|unavailable|0|無成熟升級群組|
|rule_conversion_rate|sales-supervisor|unavailable|1|M10 診斷資料，缺成熟分母|
|renewal_rate|sales-supervisor|unavailable|0|無到期 cohort|
|automatic_reconciliation_rate|finance-operator|complete|1|原結算批號|
|refund_completion_time|finance-operator|complete|1|原退款 ID|
|unknown_resolution_time|finance-operator|complete|1|查詢及回調後單一事件|
|service_cost_per_customer|service-supervisor|unavailable|3|含履約來源，缺核定成本|
|audit_evidence_time|internal-auditor|complete|1|原計畫與封包|

## 原 X2 的歷史重現（本輪進度見上方）

2026-12-13，Codex2 於本輪整合發現。原功能卡為 Codex 的 UX4-RESEARCH（40580f6，PR #82），請 Supervisor 協調 DECISION、MEMBER 與 DELIVERY。UAT 未變更功能、核准狀態或存取條件。

1. 在 b3c6badd62fb63d9efb5907ece4ce8970fadc0b3 首跑模型通過、會員因讀不到 report 中止。補上讀取狀態及受派人斷言後，在 0fe8c54 用 A 重現。單案可用 `python3 -m pytest -q 'tests/e2e/ux4_uat/test_decision_receipts.py::test_decision_to_individual_receipts[member]' --tb=short`。
2. 兩位合成會員均有有效研究權益。模型使用 M02 合成選擇與同步回執，會員使用 M05 合成專屬 binding 與簽驗事件。這兩項是邊界輸入，未替換研究、批准、簽署、發布、交付或會員讀取邏輯。模型、會員各有隔離世界，未使用 T 的真實申辦輸出。X2 的 404 發生在讀研究來源時，尚未執行受眾篩選。
3. 決策接收 202，接手與補充後主管指派 200。受派分析師可讀 M06 案件並核對 assignee_id。預期可在限定該會員權限的工作區建立個別研究。實際 `GET /api/v1/review-cases/{id}/research-workbench` 回 404 `RESEARCH_SOURCE_NOT_FOUND`。重現 correlation ID 為 `03ab6abb-d042-45c8-99f0-817757a124c4`。本次從未進入上傳、覆核、簽署、發布及收件人讀取。
4. `apps/api/src/modules/decision/research.py` 的 MEMBER_REVIEW_SCOPE 對應 decision_member_review_only。`apps/api/src/modules/research/service.py` 的 _scope 第 73–79 行明確拒絕此來源及 member 決策。這是受限來源保護，尚缺可用的專屬研究交接。請原卡核對是否另有正式專屬入口，若缺少則實作帶有會員、租戶、受派人及授權版本驗證的流程，保留不相干人員拒絕。禁止將專屬資產轉為共用來繞過保護。
5. 修後須跑 A 兩案、Q2、Q3 與 T。核對精確版本簽署、M08 唯一發布、M09 僅本人收件，另一會員 feed 空且報告存取 403，並回歸撤銷或變更綁定、拒絕代報與未成交。A 的失敗保留為正式斷言，沒有 skip 或預期失敗標記。現有 CI 的 qa 目錄未包括 tests/e2e，須獨立重跑。

## 留待驗收

- B 需在可啟動服務的桌面環境建置管理端，用相同合成角色執行各列並保留 SHA、畫面、鍵盤順序、焦點、捲動、表單錯誤、回執、證據雜湊。現有 `npm run test:workbench --prefix apps/admin` 會啟動伺服器與 Chrome，本 VM 未執行。OPS 另保留原版 74f8b31 的 Windows Edge 實頁，查原筆與交接後返回，核對原列、雙容器捲動、篩選失效及鍵盤移焦。jsdom、TestClient 及工具 ZIP 均不能替代。
- COMPLIANCE-01 素材版次退修、02 使用回執與重放範圍、03 制度異人覆核與關閉閘門，均需原候選獨立瀏覽器操作，並附 HTTP 允拒、ETag、版本 SHA-256、合成證據及 audit/outbox；保留 qa/test-catalog.json 狀態。
- KPI 卡已補 [#70 合併後紀錄](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/70#issuecomment-7671045432)，任務板兩欄指向 476eb469 與該紀錄。此處不沿用為 UAT 驗收。UX4-UAT 的 operational_acceptance_sha 與 ux_v4_acceptance_report 均待獨立審查、CI、merge 後，以 merge SHA 重跑並附 PR 報告。
- 真實 Pantheon、LegendFlow、Agora/Servant、電子簽署、AML、付款與銀行 provider 都未接線。公司價格、風險門檻、工時成本、服務容量、法遵、會計及獎金政策待核定。PG migration/RLS、實機、正式供應商及災復演練未驗，全量 release gate 保留。
