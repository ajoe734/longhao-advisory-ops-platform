# UX4-UAT-DEV ｜ Windows Edge 合成取證

本輪接回 [UX4-UAT 新候選流程](../../../../qa/ux4-uat.md)。**四項工作台煙霧、16 步重播及完整性檢查均不授予驗收。** 人工看圖、桌面驗收及原卡兩項登錄仍待辦。

- 由 Supervisor 從原卡與 GitHub 交叉核准新 UX4-UAT PR 編號、候選 C 和 squash 產品 M。保留本工具 PR 的候選、合併 SHA 供追溯。新原卡 PR 沿用標題 `UX4-UAT｜重驗內容`，squash 主旨結尾保留 ` (#編號)`。工具執行提交為 C，逐檔核對原有 12 個 Git 物件。人工取證及其索引複核另核對 manual_matrix.json、manual_scenarios.py、test_manual_scenarios.py 三個物件。產品為 M，核對 origin/dev 第一父鏈、#105/#106、PR 主旨、單一父版已整合進 C 及同樹。工具離線核對 Git 關係，核准、CI 與 PR 身分由 Supervisor 查證。禁止從 ZIP、回件或 dev 最新值推定授權。
- [#97 歷史回件](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/97#issuecomment-7676512350) 的產品 `aac0ca10cd5289f4028e986dd6cdf77168df2b08` 只保留為 coverage.json 的矩陣來源。舊版 Edge/1 另用該輪可信工具 checkout 與原 `inspect_receipt.py <目錄> --sha256 <摘要>` 查驗，禁止改標、拼包或折抵新版 Edge/2。
- 沿用 OPS [#93](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/93#issuecomment-7674814304) 的獨立暫存區、失敗留件、清單及人工審圖原則。OPS 原包的版本、五案、52 筆與雙容器檢查不能移作本版結果。
- 三種模式共用產品 [serve-workbench.py](../../../../apps/admin/tests/serve-workbench.py) 入口。煙霧及重播使用原播種，人工模式替換合成資料建置順序，保留原工作清單與正式 API。依 [workbench.e2e.mjs](../../../../apps/admin/tests/workbench.e2e.mjs) 改接有視窗的已安裝 Edge。原入口固定 Chrome 並自行啟服務，因此不直接呼叫。只有首筆工作清單的 503 由頁面注入，交付 timeout 由原合成 provider 提供。

## 在授權的 Windows 桌面操作

需 Git、64 位 Python 3.12、Node ≥22.12.0（參照 22.23.5）、npm、標準位置的 Microsoft Edge Stable、可見桌面、可從 PyPI 與 npm 安裝依賴。使用本 repo 的完整乾淨工具 checkout，保留合併版 Git 物件。使用無業務帳密、沒有 LONGHAO_* 設定的測試帳號。**禁止在受限 VM 執行取證。** Git checkout 須保留 LF 原始位元組。以下在 repo 根目錄用 PowerShell 執行。

```powershell
$w = 'tests/e2e/ux4_uat/windows'
$pr = Read-Host 'Supervisor UX4-UAT PR number'
$c = Read-Host 'Supervisor reviewed candidate SHA'
$m = Read-Host 'Supervisor squash SHA'
git fetch origin refs/heads/dev:refs/remotes/origin/dev
if ($LASTEXITCODE -ne 0) { throw 'Fetch full dev history' }
git fetch origin "refs/pull/$pr/head"
if ($LASTEXITCODE -ne 0 -or (git rev-parse FETCH_HEAD) -ne $c) { throw 'Fetch full history' }
git switch --detach $c
if ($LASTEXITCODE -ne 0 -or (git rev-parse HEAD) -ne $c) { throw 'Wrong checkout' }
$binding = @('--candidate-sha', $c, '--product-sha', $m, '--uat-pr', $pr)
py -3.12 -X utf8 "$w/run_windows.py" --list
$out = Join-Path $env:LOCALAPPDATA ("UX4-UAT-" + [guid]::NewGuid())
py -3.12 -X utf8 "$w/run_windows.py" @binding --output $out --manual
$LASTEXITCODE
```

只跑工作台時省略 `--manual`。無人輸入的同輪操作改用下方 `--replay`。每次指定 repo 外的新空路徑，程式拒絕覆蓋。保留控制台的 **Receipt SHA-256** 及退出碼，透過可信交接管道另存摘要。若缺 Git 物件，在本 repo 取得完整歷史再重跑。勿指向既有站台、外部 provider 或正式資料。

1. `preflight` 核對平台與工具。命令鍵 `node`、`npm` 分別執行版本查詢，`product` 解析固定 commit，`archive` 執行 Git ZIP 匯出並核對 ZIP 的 commit 註記。產品來源不含工具工作樹或其未追蹤檔案。
2. `venv`、`dependencies` 建立獨立 Python 環境並依產品 pyproject、PyYAML 與 tzdata 安裝。`admin` 執行 npm install --ignore-scripts，`build` 依產品 script 建置。沿用原專案相依條件，未另鎖傳遞依賴。
3. `fixture` 使用 test、合成身分、記憶體 M05、原 Workbench 同一租戶及全新程序。人工與重播模式另以 pytest 9.2.0 載入 #97 的 QA helper，追加下述兩案。以系統分配的獨占 127.0.0.1 埠啟動。沒有產品 URL 參數。`browser` 要求 test、synthetic、14 模組 ready 才啟 Edge，限制同來源、停用服務工作者及阻擋重新導向。Edge 須能回報 Microsoft Edge 完整品牌版本。
4. 讓 Edge 完成自動操作後再碰鍵盤。1440×900、zh-TW 的四張圖依次核對 `WB-retry` 重載後 12 筆、`WB-return` Enter 開啟與跳至主內容再返回原列、`WB-delivery` 未知結果查原筆、`WB-denied` 會員 403。前兩個 Enter 使用程式聚焦，完整 Tab 順序仍須手測。
5. 煙霧完成後依模式結束、重播或進入人工操作。正常或例外退出時關閉 Edge、以管線 EOF 通知 fixture 結束、必要時終止該子程序樹並清除暫存區。中斷或斷電可能只留最後寫入的部分檔，保留原封目錄和去識別的失敗階段，另開新目錄重跑。

## UX4-UAT-DEV-3 自動重播

#104 工具 `ee117c3dde2d498a83faa7757abd2756884b4bd3` 前輪 Edge 只取三段日期和撤權後頁面，Chrome 操作不計入本輪。以下入口只在獲准、有可見桌面的 Windows Edge auto worker 執行，使用上方同一固定產品與經審查工具提交。先執行上方初始化至 $binding，從 repo 根目錄執行，無需輸入人工指令。

```powershell
$w = 'tests/e2e/ux4_uat/windows'
git rev-parse HEAD
$out = Join-Path $env:LOCALAPPDATA ("UX4-UAT-replay-" + [guid]::NewGuid())
py -3.12 -X utf8 "$w/run_windows.py" @binding --output $out --replay
$code = $LASTEXITCODE
Write-Output "$out exit=$code"
exit $code
```

`--manual` 與 `--replay` 互斥。沿用 #104 的 prepare 一次播種。四項煙霧後用同一頁面、同一程序及同一輪 ID 操作，不讀舊回件當輸入。保留摘要，在另一 PowerShell 依下方 inspect_receipt 命令核對。同版成功回件含 27 張 PNG，4 張煙霧、16 張步驟圖與 7 張補圖。逐項核對 browser.json 的 scenarios、replay 各鍵的 state 和 observed、同名 PNG 與 images 摘要。

|步驟|UI 與回件判讀|
|---|---|
|before、after、midnight|財務操作員套用 module_data，對照下方台北日期表。另看各自的 -snapshot 和 -total 圖。主圖為展開來源，按原付款 ID 比對服務鏈、金額和畫面台北時間，忽略顯示順序。|
|costs|costs-start 和 costs 核對清冊首尾。共用研究 300.01、AI 150、資料 90、人工 300、履約 60。歷史總成本與貢獻缺值不回填。|
|trial-1 至 trial-3、posted|在期間收入認列輸入三次試算與核准批次 ID。核對標題、狀態、筆數、未稅 TWD、過帳總帳索引。截點由 scenarios.trials 的 ID 對應，畫面未提供截點。|
|X6-disabled、X6-return、X6-original|法遵讀同版 200、簽署停用，沿連結進佇列，Enter 進出並核對同列可見焦點，再進原筆核對逾時、關聯版本、無回執和可查原。|
|X6-denied、X6-version|只按一次查詢原始結果。核對 POST 404、拒絕提示、刷新後無原列、詳情資料和動作，返回後重讀同版 GET 404。|
|X6-compliance、X6-reviewer、X6-history|法遵 F21 metrics 403，沒有來源按鈕或明細。分析覆核員展開 Unknown 未解時間，records 200 且同一 M07 signature_unknown 待結果，再開同筆 F20 比對原逾時和時間線。前後比對只在記憶體，回件不保存原始查詢資料。|

每步先寫 running，成功才記 passed。偏差記 failed 並嘗試留圖，畫面不可用時可能缺圖。HTTP 等待或元素失敗可能僅有狀態碼或步驟名稱。財務失敗仍嘗試 X6，整輪非零。未到達的步驟沒有紀錄。保留原封目錄，禁止拼輪、重送查原或用新圖覆蓋。遮罩包含憑證欄、簽署確認資料、通路文案及恢復參考，HTTP 標頭與例外原文不入回件。

inspect 成功仍沿用 smoke_only、acceptance=pending 與人工 390 項 not_run。不得代填原型、人工看圖、完整 Tab、移焦與雙容器捲動。原卡仍須取得實際同版 Edge 回件與人工覆核，依下方步驟接回原卡新 PR。

## 人工取證與逐項對照

[coverage.json](coverage.json) 的 sources 固定 §02–04 與更新後的 §05。tests 是既有局部回歸的定位，automatic 是工作台煙霧斷言，重播另列於 browser.json。手動項目由 `inspect_receipt.matrix()` 展開，`--list` 可離線逐列核對。收據有 4 項自動與 390 項人工。**未操作一律 not_run，人工截圖只標 captured。**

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
start UC-21.entry
capture UC-21.entry
start F20
show UC-21.exception
capture UC-21.exception
finish
```

- `open F03 <UUID>` 使用同輪合成評估 ID。其餘畫面用 `open Fxx`。切換角色在管理端「目前身分」或用 open 重新導向，檢查身分及原件 ID。測返回焦點時沿畫面連結操作，勿用 open 取代返回。重複 capture 同一 ID 會依序存多張圖。
- `fail ID`、`skip ID` 保留現況並使該輪非零退出，後拍不能洗掉失敗。用 `finish` 收尾。原型導覽只可 show，請在原卡報告另附原型實測。禁止用產品截圖代替導覽。
- 純煙霧模式沿用原 Workbench。人工模式也沒有灌入完整 C、T 或各受限案例。遇到缺核定、角色、資料或無法觸發的狀態，記缺口及對應既有測試，維持未驗，勿繞過產品閘門。切換不同種子跑出的結果不得拼作同一條成功流程。

## UX4-UAT-DEV-5 同租戶操作順序

由 Supervisor 指派 Windows worker 在包含本工具與產品修正的新 **UX4-UAT** 審查版 C／合併版 M 執行。保留 #110 的兩輪人工包及重播包。不可把本開發卡 SHA 填成母卡的 PR、C 或 M。工具仍要求原卡 squash 主旨及同樹驗證。

`--list` 仍印 390 列。[manual_matrix.json](manual_matrix.json) 對應其中 159 個產品 ID。`capture_110` 只索引舊圖來源，manual-01 有 43 個 ID，desk-b 另有 4 個，112 個為 not_run。每輪從零開始，所有 159 項都要核實操作與結果。231 個導覽項只可 show，留給獲准的 Present 工作階段。

- `show ID` 讀原 check、frames、tests 及本輪角色、步驟、預期、證據與缺口。`start_ref` 如 `recovery.unknown.0` 指本輪第一個未查交付，`start_value` 是實值，`refs` 是相關記錄。先對 ID 再操作。前輪 UUID 不可貼入本輪。
- `start ID` 以指定合成角色開起始頁。清單仍須自行選該筆。`open F03` 會代入本輪評估，帶參數時只接受同一 ID。`scenario 名稱` 用下表的角色和原件跳轉，不會代按送出或核准。跨角後重查身分與可見動作。測 Tab、返回或移焦時用畫面操作，重新導向會重建頁面。
- 每個關鍵動作前後分別 `capture ID`，在原卡紀錄圖號、角色、原件 ID、版本、按鍵、預期與實際、HTTP 結果及回執。已播種的終態只供查閱，缺少前態或中間操作須列缺件。任何欄位與畫面不符應保留當輪失敗。先做讀取與正向操作，再做撤銷、限制、失效和 X6。
- 工具只在 test 合成環境使用既有公司核定替身、M03 模型及風險輸入、合成附件、身分證明、簽章、付款、交付及退款 provider。沿用 QA helper 的人員資格與合成簽驗，未繞過業務 API 的角色、版本與冪等檢查。合成回調及送達不能作為真實供應商證明。

|入口與起始記錄|同輪角色交接與取證|
|---|---|
|F01、F14、UC-14|客服從工作清單開 support.case_id。核對草稿製作者不能自核。用 `scenario return` 以 service-agent-2 選退回、填理由、記錄覆核。另用 `scenario assign` 由 service-supervisor 開 support.complaint，在合資格承辦人選法遵覆核員並指派。原客服不可自行結案。另測 12 筆完成列的返回與載入中移焦。|
|F03、F10、UC-03/04、X4|先 `start F03`，填 standard.customer_id，查兩筆可選、待確認及跨境排除。業務讀匹配應拒。`start F10` 由甲選模型方案，勾兩項，核月價各 1200。用標準方案測錯誤原約格式、修正及撤回新草稿。`scenario upgrade` 查同一原約升級 2400 的選擇、客簽、審查、承接、付款、權益、同步。`scenario rejected` 另案未開權益，原約仍有效。|
|F04、UC-05|以 model.event 對 model.decision，查來源、持倉及去重。對 conflict.decision 查異雜湊隔離，分析師不得解除。退回 return 指向的待補證案。由 research-supervisor 分別保留衝突案原文及重開退件，記兩條時間線。|
|F05、UC-06/07|用 `scenario draft` 開受派稿，下載、修改、上傳 UTF-8、比對版差。`scenario review` 由專業覆核員退修，再由原作者改版。專業覆核後用 `scenario compliance` 法遵複核，範圍變更再走新一輪。另用 `scenario signed` 查 model.version 的正式簽驗、兩個 review ID、報告、通路、受眾政策及簽署包摘要。不可將已簽版當剛改的稿件，也勿輸入真憑證。|
|F11、F12、UC-08/09/10|用 `scenario audience` 由客服查 model.publication，再以 `scenario model` 查甲的原交付。比對同一權益、受眾快照與內容。合成送達事件重放兩次只留一筆，已讀為空。`scenario private` 查乙專屬受理。本人讀報及他戶 403 由 API 另驗。乙既有不採納回報屬 adoption_decision，不能證明補研事件的採納或成交。先驗 X2 正向再撤權。|
|F08、UC-15|按 standard.payment_id 查發票及 finance.settlement_import_id，核原收 36000、費 720、淨 35280、另筆未配對 1200。財務角色循連結讀契約應拒。用 `scenario contract` 由契約作業員讀回 standard.contract_id，核對 effective。|
|F15、UC-16、X8|原付款有兩案。先 `scenario refund` 查 3000 原案、finance.receipt、journal。試算時選原發票明細，理由 synthetic_refund_review、政策 synthetic-finance-ux4、證據 finance.request_evidence，填已認列沖回 500，先漏選再補 finance.recognition，只試算。既有 500 待核案為 finance.pending，用 `scenario checker` 填理由 synthetic_checker_review、證據 finance.review_evidence，異人核准。`scenario execute` 只在合成退款服務執行該案一次，逾時後不得重送。|
|F20、UC-21|用 `start F20` 選未知，保留多列，先到後段 unknown 列。查原仍未知，交接後返回，核對兩次焦點及捲動，另測移焦。交付的負責角色仍為 delivery-operator。對 recoverable 查原一次應成功，查未知篩選失效後的焦點。另用 `scenario finance` 由財務查上列 500 逾時案，選需供應商確認後交接。`scenario takeover` 由 finance-checker 查同一 pending 的原鍵與時間線，仍未知。不得以 3000 的回調補這筆。|
|F16–19、F21|先核對 material 送審版、audit 計畫封包、人員有效期及 KPI 同期間來源。交付檢查後才用 `scenario referral` 輸入 aml.refer_last，轉介後改 aml-officer 用原付款查案，一般人拒讀。轉介不能證明名單命中。最後依下節做 X6 與跨日。|

`flow-model` 沿甲原約、upgrade、model。`flow-standard` 沿 standard.case_id、契約服務、35 分鐘履約與共用研究回執。`flow-private` 沿乙契約、授權與 private 事件。`flow-sales` 以甲的 opportunity_id、sales_activity_id、application_id、conversion_id、payment_id 查成交，S01–S07 各自查分派與分母，勿合併不同商機。`flow-control` 沿甲付款、認列、退款、轉介，另列素材、稽核、資格及恢復原件。缺成熟 cohort、實際成本、同版多戶撤權、取消簽署、更正撤回或正式核定時保留相應缺口。

## UX4-UAT-DEV-2 同輪操演

從 #99 接回 UX4-UAT，工具基準 `88a16db5103f870f33fdc5fbf57e40d974b81a9e`。用上方 `--manual` 等四項煙霧完成。以下各行在原終端依序操作，切換前等待畫面載入、逐圖確認。每輪用全新程序，ID 每次更新。兩案與原工作台共用同一個 app、租戶和角色表。要重做撤權就整輪重跑。

### X6 原件與查原

1. 輸入 `scenario X6`。以合成法遵審查員從 F05 的簽署確認頁核對終端列出的 version、內容與訊息包雜湊、簽署停用。輸入 `capture X6`。不要輸入憑證或重簽。M05 會員示例經接案、補研、主管指派、兩輪覆核及凍結，合資格合成簽署人的一次請求停在回調前。合成供應商第一次逾時由正式查原命令留下 unknown。
2. 沿頁面查原連結到 F20，找出 signature 那列。先試返回佇列、焦點、移焦與雙容器捲動，再進同筆，核對 related version、先前逾時與回執狀態，`capture X6`。勿先讓其他人查這筆。若資料不足以捲動，記未驗並保留 #93 原門檻。
3. 按一次「查詢原始結果」。該原鍵進入 fake provider.lookup 才撤除此租戶與會員組合的法遵研究授權。這沿用 #97 recovery 測試的合成授權來源，沒有新增撤權 HTTP 路由或代替 M02 會員撤回。終端核對 actions POST 404，畫面不得殘留詳情、操作或原列。用 `capture X6` 記錄拒絕與返回。再輸入 `scenario X6` 重讀同一版，核對 GET 404 並取圖。若仍可見，輸入 `fail X6`。
4. `scenario kpi` 以原角色開 F21，核對無權下鑽 Unknown 未解時間並取圖。該角色本來就沒有這項明細權，直接 GET records 為 403。`scenario reviewer` 另以分析覆核員查同期間 Unknown 來源及原件，核對原逾時、無新查詢結果、無新回調。分別 `capture X6`，勿把換角結果算作原角色可讀。

### F21 與 M14

`scenario` 指令列出同輪日期、收款 ID 和批次。D 取啟動 UTC 日往前第三天，避開 Workbench 本日收款。前三個入口以財務操作員設定 module_data 並按套用。確認快照的日期已切換，展開「財務紀錄與分攤依據」，捲到來源時間與 ID。每次用 `capture midnight` 留圖。

|指令|台北期間（迄日不含）或批次|逐筆核對|
|---|---|---|
|`scenario before`|D 至 D+1|UTC 15:59:59 即 23:59:59，模型 1200|
|`scenario after`|D+1 至 D+2|UTC 16:00:00 即次日 00:00:00，標準 36000、專屬 72000，共 108000|
|`scenario midnight`|D 至 D+2|三個收款 ID 各一次，共 109200，五類合成成本 900.01|
|`scenario revenue`|在「期間收入認列」逐一輸入 trials 的三個 ID，再查 approved|D 15:59:59Z、16:00:00Z、D+1 00:00:00Z 依序 calculated 1 筆 1142.86、2 筆 35428.57、3 筆 104000。異人核准批次 posted 3 筆 104000，核對總帳索引|

標準與專屬同時生效，專屬排程起日刻意設 D+1。M14 `run_revenue_recognition` 以 UTC 截日比排程，並逐筆比生效時刻。畫面沒有 cutoff_at 欄，按同輪 trials 的 ID 對照。合成 M02 事件進正式 consumer，發票、意向、付款回調、試算與異人核准走 M14 API。實際認列時間是當下核准時間，歷史兩日貢獻應缺值。#97 原三鏈測試單獨核對 103099.99，不能拿來補本輪畫面。跨月政策仍依 qa/ux4-uat.md 待定。

操作完輸入 `finish`。人工 browser.json 的 scenarios 只記合成參照與試算，檢查日期、截點與 ID，無法證明實際點擊或圖面。未拍攝仍為 not_run。沿用下方回件步驟與原卡兩項門檻。

## 回件檢查與接回原卡

重新用可信交接初始化至 $binding，指定原 $out。在同一工具提交、原輸出目錄或其完整副本執行。摘要使用取證當時另存的值。

```powershell
$hash = Read-Host 'Receipt SHA-256'
py -3.12 -X utf8 "$w/inspect_receipt.py" $out @binding --sha256 $hash
$LASTEXITCODE
```

DEV-5 人工模式還要保留同層的 `$out.manual.json` 及獨立交接的 **Supplementary manual index SHA-256**。禁止把索引塞入原封目錄。使用相同檔名及下列命令一併驗證。舊包仍以各自可信版本的原檢查器查核。

```powershell
$indexHash = Read-Host 'Supplementary manual index SHA-256'
py -3.12 -X utf8 "$w/run_windows.py" @binding --check-manual $out --sha256 $hash --index-sha256 $indexHash
$LASTEXITCODE
```

索引以 C、M、PR、開始時間、origin、browser.json 摘要、X6 和跨日參照對輪，記錄拍攝時的角色、圖號及關聯記錄組。`extent` 依次是頁面可垂直捲動量、恢復表格可水平與垂直捲動量，沒有表格為 null。搭配 browser.json 的 pageY、tableXY 對照。固定 1440×900 下無溢位或無實際位移就保留缺件。角色及參照不能證明當時點選正確原件，仍須對圖。失敗或中斷可能沒有索引，保留原包。

- `receipt.json` 含 uat_pr、工具 C 與產品 target = product_sha = M、矩陣摘要、平台、起訖 UTC、階段、逐命令原始退出碼及逐項結果。null 表示未取得退出碼。`browser.json` 保留瀏覽器、實際斷言、人工順序、焦點與捲動量及各 PNG 的 SHA-256。檢查鏈為控制台摘要 → receipt.json → browser.json → PNG。檔名清單封閉，禁止多放檔案、連結或混輪。
- 退出 0 只代表 smoke_only 與完整性核對成功，始終 `acceptance=pending`、`visual_review_required=true`。非零包含前置失敗、斷言失敗、跳過、錯版、缺件或摘要不符，受控中斷為 130。保留原始碼值與部分結果。摘要不能證明取證人身分或圖中內容，需人工逐圖重核。
- 僅使用合成畫面，不輸入業務憑證，不附 HTTP headers、環境、私有附件或完整日誌。回件先人工檢視去識別，勿提交至 Git 或直接公開原始包。工具不傳送回件，不登錄任務狀態。
- 交 Antigravity 同 SHA 獨審後，由 Supervisor 將工具 PR 及這份用法交回 UX4-UAT 的 Codex2。Windows 執行者將產品與工具 SHA、各命令結果、逐項實測／待補、去識別證據索引與看圖結論補到原卡新 PR。由原卡另判定 `operational_acceptance_sha`、`ux_v4_acceptance_report`。保留 UX4-OPS 原版 Edge、COMPLIANCE-01–03 原版、政策法遵、外部 provider、PG/RLS 及災復等各自門檻。

## 開發驗證

工具基準 `38af97b1647dfbe98e7f49e946eb0f4491e77100`。新增工具，無前一輪工具退修。未更改產品、契約、migration、CI、管理設定或外部專案。最終候選 SHA、同版命令與退出碼見工具 PR 和交接紀錄。

```bash
w=tests/e2e/ux4_uat/windows
python3 -B -m unittest discover -s "$w" -p test_product_binding.py
python3 -B -m unittest discover -s "$w" -p test_receipt.py -v
node --check "$w/browser.mjs"
node --check "$w/replay_scenarios.mjs"
node --test "$w/test_scenario_replay.mjs"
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

### UX4-UAT-DEV-2 驗證紀錄

|觸發情境|正式入口與回歸|結果與範圍|
|---|---|---|
|#99 缺同輪查原|scenario_fixture.pending_signature、RecoverySources.lookup、M07 authorize_signature_recovery、test_revocation_after_lookup|初版 357dee7 用簽章人讀版本即 404，保留拒絕。改用既有法遵角色，撤前 200，查中及重播 404，僅一次原鍵查詢。aggregate、outbox、簽章與時間線不變。|
|#99 缺同輪跨日|scenario_fixture.midnight、M14 run_revenue_recognition、ModuleFacts._ledger、test_taipei_periods_and_recognition|走兩段單日與合併期間、三次試算、核准及會員拒絕。未改契約、migration 或核定設定。|
|原煙霧及版本|test_workbench_survives_extra_seeds、test_receipt.py、inspect_receipt.check_scenarios|TestClient 查工作清單、未知交付及 403。離線拒絕錯版、漏件、混用時點與假通過。Edge、鍵盤及畫面待 Windows。|

候選完整 SHA、命令、退出碼和回歸原始摘要見本工具 dev PR。沿用上方開發驗證命令，以下為 #97 歷史重現。新輪須將 archive 參數換為核准的 M，從指定產品匯出重現三個 TestClient 案例，無需啟動伺服器。

```bash
w="$PWD/tests/e2e/ux4_uat/windows"
product=$(mktemp -d)
git archive aac0ca10cd5289f4028e986dd6cdf77168df2b08 | tar -x -C "$product"
(cd "$product" && PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q -p no:cacheprovider "$w/test_scenario_fixture.py" --tb=short)
```

### UX4-UAT-DEV-3 開發驗證紀錄

開發基準 `0f7f09a4a5c542091daade44b9d82aebea488fc8`。本次為新增重播入口。候選 SHA、上方開發驗證各命令退出碼與實測數量見本卡 PR 與交接紀錄。無產品 API、授權、資料表、migration、外部 provider 或正式設定異動。

|原觸發情境|正式依據與修改|離線驗證範圍與待驗|
|---|---|---|
|#104 只能跳轉日期和批次|AnalyticsWorkbench 的 ServiceEconomics、finance.tsx 的 Lookup，replay_scenarios.finance 讀 DOM|Node 以合成文字測 period、costs、revenue 的日期、重複或混輪、成本、批次和索引。實際渲染及取圖待 Edge。|
|#104 查原依賴人工|SignScreen、RecoveryWorkbench、DrillRecords，revocation 用按鍵和按鈕，僅觀察回應|test_scenario_fixture 用 TestClient 驗證撤權和角色隔離。test_receipt 拒絕焦點、角色、原件、回應錯誤。鍵盤、選擇器和圖像待 Edge。|
|缺件、混輪、錯誤通過|browser.mjs、run_windows.capture、inspect_receipt.check_replay 依同輪 replay_plan 核對|Node recorder 測中途失敗與例外去識別，Python 以合成 PNG 和重算摘要測漏圖、偷換 ID、額外欄位和人工矩陣。未執行 Windows 或原卡驗收。|
|#108 Antigravity 退修，切換角色後 X6-disabled 先收到匿名 401|固定產品 aac0ca10 的 App 與 SignScreen 可在身分載入前查詢，shell/runtime.ts 隨身分補 Authorization。revocation.match 僅比對有授權標頭的請求，不保存標頭。|於本目錄執行 `node --test --test-name-pattern=X6 test_scenario_replay.mjs`。以合成頁面及回應呼叫正式 replay。舊版 e48420b0eda9c5b3316f41204ecb1078708079a4 加本案例退出 1，預期 200 卻取到 401。修正後退出 0，略過匿名 401、200，保留帶授權的 200、401、404。新 SHA 見本卡交接，整頁重載時序待 Windows Edge 實測。|
