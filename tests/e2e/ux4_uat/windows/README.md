# UX4-UAT-DEV ｜ Windows Edge 合成取證

本工具接回 [UX4-UAT 的 PR #97 合併後紀錄](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/97#issuecomment-7676512350) 和 [qa/ux4-uat.md 的 B 欄](../../../../qa/ux4-uat.md)。**最多確認四項工作台煙霧斷言與證據完整性。人工看圖、跨模組桌面驗收和原卡兩項登錄仍待辦。**

- 產品只接受 `aac0ca10cd5289f4028e986dd6cdf77168df2b08`。PR #97 的 `42e091fb0cf678e94d8e98531d78f3434486ccea` 即使同樹也不接受。#97 已補 UTC 日界的合成對帳，未交 Windows 桌面回件。
- 工具版本取本工具所在 checkout 的完整 HEAD，逐檔比對六個 Git 物件。取證和檢查均使用同一份受信任的工具提交。工具 SHA、產品 SHA、工具 PR 合併 SHA 分列，請勿用新 dev 替換。
- 沿用 OPS [#93](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/93#issuecomment-7674814304) 的獨立暫存區、失敗留件、清單及人工審圖原則。OPS 原包的版本、五案、52 筆與雙容器檢查不能移作本版結果。
- 重用產品的 [serve-workbench.py](../../../../apps/admin/tests/serve-workbench.py) 原始播種與 API。依 [workbench.e2e.mjs](../../../../apps/admin/tests/workbench.e2e.mjs) 改接有視窗的已安裝 Edge。原入口固定 Chrome 並自行啟服務，因此不直接呼叫。只有首筆工作清單的 503 由頁面注入，交付 timeout 由原合成 provider 提供。

## 在授權的 Windows 桌面操作

需 Git、64 位 Python 3.12、Node ≥22.12.0（參照 22.23.5）、npm、標準位置的 Microsoft Edge Stable、可見桌面、可從 PyPI 與 npm 安裝依賴。使用本 repo 的完整乾淨工具 checkout，保留合併版 Git 物件。使用無業務帳密、沒有 LONGHAO_* 設定的測試帳號。**禁止在受限 VM 執行取證。** 以下在 repo 根目錄用 PowerShell 執行。

```powershell
$w = 'tests/e2e/ux4_uat/windows'
git rev-parse HEAD
git rev-parse --verify 'aac0ca10cd5289f4028e986dd6cdf77168df2b08^{commit}'
py -3.12 -X utf8 "$w/run_windows.py" --list
$out = Join-Path $env:LOCALAPPDATA ("UX4-UAT-" + [guid]::NewGuid())
py -3.12 -X utf8 "$w/run_windows.py" --output $out --manual
$LASTEXITCODE
```

只跑工作台時省略 `--manual`。每次指定 repo 外的新空路徑，程式拒絕覆蓋。保留控制台的 **Receipt SHA-256** 及退出碼，透過可信交接管道另存摘要。若缺 Git 物件，在本 repo 取得完整歷史再重跑。勿指向既有站台、外部 provider 或正式資料。

1. `preflight` 核對平台與工具。命令鍵 `node`、`npm` 分別執行版本查詢，`product` 解析固定 commit，`archive` 執行 Git ZIP 匯出並核對 ZIP 的 commit 註記。產品來源不含工具工作樹或其未追蹤檔案。
2. `venv`、`dependencies` 建立獨立 Python 環境並依產品 pyproject、PyYAML 與 tzdata 安裝。`admin` 執行 npm install --ignore-scripts，`build` 依產品 script 建置。沿用原專案相依條件，未另鎖傳遞依賴。
3. `fixture` 使用 test、合成身分、記憶體 M05、原 Workbench 同一租戶及全新程序。僅調整 Uvicorn 啟停，以系統分配的獨占 127.0.0.1 埠啟動。沒有產品 URL 參數。`browser` 要求 test、synthetic、14 模組 ready 才啟 Edge，限制同來源、停用服務工作者及阻擋重新導向。Edge 須能回報 Microsoft Edge 完整品牌版本。
4. 讓 Edge 完成自動操作後再碰鍵盤。1440×900、zh-TW 的四張圖依次核對 `WB-retry` 重載後 12 筆、`WB-return` Enter 開啟與跳至主內容再返回原列、`WB-delivery` 未知結果查原筆、`WB-denied` 會員 403。前兩個 Enter 使用程式聚焦，完整 Tab 順序仍須手測。
5. 煙霧完成後依模式結束或進入人工操作。正常或例外退出時關閉 Edge、以管線 EOF 通知 fixture 結束、必要時終止該子程序樹並清除暫存區。中斷或斷電可能只留最後寫入的部分檔，保留原封目錄和去識別的失敗階段，另開新目錄重跑。

## 人工取證與逐項對照

[coverage.json](coverage.json) 的 sources 固定 §02–04 與更新後的 §05。tests 是既有局部回歸的定位，automatic 才是本工具執行的斷言。手動項目由 `inspect_receipt.matrix()` 展開，`--list` 可離線逐列核對。收據有 4 項自動與 390 項人工。**未操作一律 not_run，人工截圖只標 captured。**

|手動項目|數量|執行與留證|
|---|---:|---|
|flow-model、flow-standard、flow-private、flow-sales、flow-control|5|照 frames 的順序，在同一輪合成資料核對甲標準與模型、乙專屬、業務、財會控制。每次角色交接對照同一物件與版本|
|UC-01 至 UC-21|105|各走 entry、normal、exception、return、recovered。核對詳情、可操作表單、例外阻擋、退回版本、下一角色接手和 KPI|
|各 UC 的 nav-index 及 nav-01 至 nav-10|231|在 [§05 原型](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/0931ca7e4a5a62f2fe278617810eb6d373ec976d/docs/ux-v4/05-prototype-map-and-coverage.md) 獨立點驗。原報告逐條記來源、按鈕、目的地與圖。§05 只給 21+210 及主要路徑，09、10 是待比對的其餘連線，末案下一站也須實查。若分布不同，按實際節點回報，勿補造。舊側欄 152 條另計|
|F01 至 F21|21|F 是原型編號，path 對應產品 registry 及實際掛載元件。逐畫面核對正常、空、載入、拒絕、例外、未知與恢復，記不適用原因|
|X1 至 X10|10|依 §04 逐項核對允許與拒絕。X6 另驗 F05 → F20 → F21 查詢中撤權、原件消失、返回原列、移焦不搶回、雙容器捲動與原角色 KPI|
|keyboard、forms、handoff、receipts、midnight|5|逐次截前後狀態，另記鍵序、表單錯誤、角色、回執 ID、版本、證據包摘要與核對結果。午夜查 UTC 15:59:59 和 16:00:00 的台北日期明細與 M14 截日差異|
|KPI- 加指標名|13|用指定角色和 module_data，對照期間、口徑與下鑽。T 的 6 項 unavailable、1 項 partial、1 項 segmented 不能以 mock 或午夜專案資料補值|

在啟動程式的終端輸入下列命令，每次一行。例子展示語法，需先在原視窗實際操作到相應狀態，再取圖。

```text
show UC-21.entry
open F01
capture UC-21.entry
open F20
show X6
capture X6
open KPI-unknown_resolution_time
capture KPI-unknown_resolution_time
finish
```

- `open F03 <UUID>` 使用同輪合成評估 ID。其餘畫面用 `open Fxx`。切換角色在管理端「目前身分」或用 open 重新導向，檢查身分及原件 ID。測返回焦點時沿畫面連結操作，勿用 open 取代返回。重複 capture 同一 ID 會依序存多張圖。
- `fail ID`、`skip ID` 保留現況並使該輪非零退出，後拍不能洗掉失敗。用 `finish` 收尾。原型導覽只可 show，請在原卡報告另附原型實測。禁止用產品截圖代替導覽。
- Workbench seed 只準備煙霧所需的合成世界。它沒有自動把 C、T、跨午夜、查詢中撤權或各受限案例灌入桌面。遇到缺核定、角色、資料或無法觸發的狀態，記缺口及對應既有測試，維持未驗，勿繞過產品閘門。切換不同種子跑出的結果不得拼作同一條成功流程。

## 回件檢查與接回原卡

在同一工具提交、原輸出目錄或其完整副本執行。摘要使用取證當時另存的值。

```powershell
$hash = Read-Host 'Receipt SHA-256'
py -3.12 -X utf8 "$w/inspect_receipt.py" $out --sha256 $hash
$LASTEXITCODE
```

- `receipt.json` 含工具與產品版本、矩陣摘要、平台、起訖 UTC、階段、逐命令原始退出碼及逐項結果。null 表示未取得退出碼。`browser.json` 保留瀏覽器、實際斷言、人工順序、焦點與捲動量及各 PNG 的 SHA-256。檢查鏈為控制台摘要 → receipt.json → browser.json → PNG。檔名清單封閉，禁止多放檔案、連結或混輪。
- 退出 0 只代表 smoke_only 與完整性核對成功，始終 `acceptance=pending`、`visual_review_required=true`。非零包含前置失敗、斷言失敗、跳過、錯版、缺件或摘要不符，受控中斷為 130。保留原始碼值與部分結果。摘要不能證明取證人身分或圖中內容，需人工逐圖重核。
- 僅使用合成畫面，不輸入業務憑證，不附 HTTP headers、環境、私有附件或完整日誌。回件先人工檢視去識別，勿提交至 Git 或直接公開原始包。工具不傳送回件，不登錄任務狀態。
- 交 Antigravity 同 SHA 獨審後，由 Supervisor 將工具 PR 及這份用法交回 UX4-UAT 的 Codex2。Windows 執行者將產品與工具 SHA、各命令結果、逐項實測／待補、去識別證據索引與看圖結論補到 #97。由原卡另判定 `operational_acceptance_sha`、`ux_v4_acceptance_report`。保留 UX4-OPS 原版 Edge、COMPLIANCE-01–03 原版、政策法遵、外部 provider、PG/RLS 及災復等各自門檻。

## 開發驗證

工具基準 `38af97b1647dfbe98e7f49e946eb0f4491e77100`。新增工具，無前一輪工具退修。未更改產品、契約、migration、CI、管理設定或外部專案。最終候選 SHA、同版命令與退出碼見工具 PR 和交接紀錄。

```bash
w=tests/e2e/ux4_uat/windows
python3 -B -m unittest discover -s "$w" -p test_receipt.py -v
node --check "$w/browser.mjs"
python3 -B "$w/run_windows.py" --list
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -p no:cacheprovider tests/e2e/ux4_uat --tb=short
python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_shell.py qa/test_ux_v4_recovery.py qa/test_ux_v4_uat.py qa/test_ux_v4_analytics.py::test_module_three_chain_postings_reconcile_to_one_cost_statement --tb=short
```

|驗收或失敗情境|實作與離線證據|結果與限制|
|---|---|---|
|版本混用、前置或命令失敗|run_windows.capture、run_command、tool_revision，test_product_tool_and_matrix_are_pinned_independently、test_command_preserves_actual_nonzero_exit|相同樹的舊 SHA 拒絕，子程序 37 原樣保留|
|遠端站台、錯環境|environment、serve_fixture、browser.mjs localOrigin / readiness，test_platform_and_loopback、test_isolated_environment|離線拒絕測試通過。實際 Windows 啟停、Edge 版本與畫面待驗|
|矩陣、漏項、空清單、無法取代人工|matrix、results、check_smoke，test_expanded_matrix_links_to_the_actual_tests_and_product、test_smoke_is_never_acceptance|核對既有測試及角色、路由、KPI。未宣告 B 欄通過|
|竄改、缺件、失敗、跳過、中斷|inspect、collect，ReceiptTests、RunnerTests|測試用 PNG、JSON 及前置中斷替身，實際走檢查函式。Linux 離線測試無實體 Edge、無產品 listener|
