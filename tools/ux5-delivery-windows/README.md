# UX5-DELIVERY-DEV-20 收證與接回

母卡 [UX5-DELIVERY](../../project/ux-v5-workpackets/UX5-DELIVERY.md) 保留 UX5-FOUNDATION、UX5-RESEARCH 相依、E2E-02／04／07、正式交付及驗收。產品只讀固定在 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。工具採同庫 PR head。兩個 checkout 在安裝前、收證前後核對完整 SHA 與 git 狀態。沒有套用 remaining-contract.patch、改測試斷言、改 migration 或新增產品權限。既有產品測試使用合成身分及 fake provider。工具沒有簽署、核准或發布入口。

## 原件與重跑

同庫對 dev 的 PR 觸發 [workflow](../../.github/workflows/ux5-delivery-windows.yml)。逐組上傳 `delivery-<lane>-<tool SHA>-<run>-<attempt>`，包含失敗紀錄。從同一 run 的同一次 attempt 下載三份原件，各自解壓到 `evidence/linux`、`evidence/chrome`、`evidence/msedge`。每個目錄下直接放 receipt.json。依 PR head 和 Actions 頁面的數值指定下列參數，勿從待驗檔案反推。

```bash
cd tools/ux5-delivery-windows
node --check delivery.mjs
node --test test_delivery.mjs
python3 -B -m unittest -v test_receipt
python3 -B run_delivery.py verify "$TOOL_SHA" "$RUN_ID" "$ATTEMPT" /absolute/path/to/evidence
python3 -B run_delivery.py record "$TOOL_SHA" "$RUN_ID" "$ATTEMPT" /absolute/path/to/evidence
```

collect 與 verify 都先印逐項表：平台、項目、結果、停止位置、訊息、最後請求與狀態碼、歸因、接回、依據。退出 0 只在每列都通過時出現，1 表示原件可信但有列未通過，2 表示原件缺漏、混輪、被改或收證中斷。固定產品有三個畫面項目沒有正式入口，記 not_run，因此本版必然退出 1。收證器任何階段中斷都退出 2，另寫 collect-error.json，不印可貼的紀錄，也不沿用目錄內既有收據。歸因不影響退出碼。collect 只讀一次原件，退出碼、逐項表與紀錄區塊都出自這一次讀取。讀取器中斷一次就退出 2 並寫 collect-error.json，不印區塊。record 由原件重算 README 紀錄區塊，供逐字比對。任一平台不可信時退出 2，不印區塊。

離線讀取用 Python 3.12、Node 22.23.5。單元測試另需本庫 git 可讀固定版物件。verify 不啟動瀏覽器、資料庫或服務。更換版本須更新固定值、探針摘要與案例基線並整輪重取。重新執行時選全部工作。摘要可發現原件變更，無法代替 Actions 來源及獨審。任何必要組別失敗、缺漏、略過、零樣本或混輪均拒絕通過。先看各組原始 log，即使安裝或啟動失敗也保留已產生檔案。

## 兩段提交

1. 收證提交 A 含工具變更，三個平台各跑一輪。有失敗時工作保持紅燈並上傳全部原件。collect 在日誌與 step summary 印出該平台的紀錄區塊，內容為雙 SHA、run、attempt、收據 SHA-256、各組實跑與略過數、逐項狀態，Linux 另有 M08、M09 的送查合計，瀏覽器另有版面量測。
2. 紀錄提交 B 只改本檔，把同一輪三個區塊原樣貼到檔末「收證紀錄」。三個平台各自以 `run_delivery.py check-skip` 判斷是否略過重複收證。

下列條件全部成立才略過，否則重新收證：

- 事件是 pull_request，checkout 有完整歷史，HEAD 就是 PR head。
- PR head 的本檔恰有三個平台各一個區塊，同 A、同 run、同 attempt，產品 SHA 是固定值，區塊摘要相符。
- 區塊內容自洽：必要列齊全，每組的 failed、error、skipped、not_run 各自等於組內明細，A-E02 與 G18 依 error、failed、skipped 的先後由剩下的次數得出，停止位置要符合該結果。全綠組的送查合計須等於固定測試的合計。退出碼與紅列互相吻合，collect 退出碼是 0 或 1。退出 2 的原件不可信，不得當作紀錄。
- A 是 PR head 的祖先，A 到 PR head 的差異只有本檔。

**略過不算通過。** 摘要會列出 A 的退出碼、收據摘要及全部失敗與未執行項目。語法與離線測試在 B 仍會執行。區塊摘要只能發現誤改，不能證明來源。整塊重造的紀錄須由審查者以 A 的 Actions 日誌、收據 SHA-256 及 record 輸出比對才能發現。

## 重複畫面的契約

每個階段先拍頁頂，再逐句捲動加拍。只有首屏以下的明細改變時，後一階段的頁頂圖與前一階段逐位元組相同。這是同一畫面在兩個時點的紀錄，不是偽造，兩張都保留。收集與讀取遵守同一組規則：

- 後一張以 `same` 指向同列最早的同摘要圖。沒標、標錯或多標都不可信。
- 兩張圖列出的可見文字，兩個階段的頁面文字都要有。兩階段都要求的句子須同時可見或同時不可見。因此重複的圖不能證明只屬於一個階段的文字，例如清單圖不能充當明細，查詢前不能充當查詢後，正式畫面不能充當標明合成的畫面。
- 通過或 not_run 的列，每階段至少有一張該階段才首次出現的圖，同一階段內不得重複。
- 不同列各有自己的紀錄 ID，圖不得相同。唯一例外是兩列都已中斷且圖上沒有任何要求的文字，例如兩張空白頁。
- failed 或 error 列中斷時補拍的最後一張可以與同階段前一張相同，結果仍是紅色，退出 1。
- 截圖前後各量一次可見文字，不一致就重拍，連續不穩定記 error，不留圖。

送出次數、階段順序、按鈕狀態與檔案摘要照舊逐張核對。Python 端沒有另一套圖片規則，verify 一律呼叫 delivery.mjs 讀取器，再比對紅列名單。

## 逐項核對

| 核對項目 | 實際入口與原件 | 判讀 |
|---|---|---|
| UC-08 A 3、B 3、C 4、D 3 案 | DEV-15 的 test_ux5_delivery_subflow_behavior.py。Linux receipt.report.matrix 依 node 連到 M09.json 的 phases、lines、requests 與 effects，M09.log 保留斷言失敗位置 | A-E02 兩種原因都要跑。每案的請求、身分、白名單查詢條件、原鍵、If-Match、重播標記、狀態、結果碼、回傳紀錄的 ID、版本、會員與發布，以及各鍵的送查，須與 run_delivery.py 的 STEPS 依序逐步相符，測試本文每個敘述都要有執行紀錄。行號以產品 SHA 的測試原文為準。缺步驟的綠色案例改記 error。coverage 分列對應畫面、探針及正式來源缺件 |
| B-N01、G18 | observer 以 sys.monitoring 記錄所有執行緒到達 fake 通路的送出與查詢，effects 標明執行緒。effects 為 null 表示未觀測，空陣列表示觀測到零次。測試自己認定的原件（facts）逐角色核對完整 provider key 與 ID。If-Match 只接受固定版 http.py `_if_match` 認可的強 ETag。restore.json 對照 probe_ux5_open_gaps.py 四個 reply | B-N01 已送達只送一次，未知送一次查七次，確定失敗含原重試共送六次。主管清單、主管查核與操作員重驅各 403。兩次查核的 If-Match 依序推進，原筆 ID 不變，重播同鍵且不增送。G18 同鍵送一次，原件查一次，未知、錯鍵及錯參照各查兩次 |
| G1–G9 | 原樣擷取 DEV-15 [文件](../../tests/modules/legendflow_delivery/ux5-delivery-subflow-behavior.md) 唯一 Python 區塊成 test_gaps.py，gaps.json 共 11 項 | 對照 [DEV-17/18](../../tests/modules/legendflow_delivery/ux5-remaining-delivery-flows.md)。G1 共通分類、G2 採納授權、G3 主管、G4a 復權、G8 拒絕碼與 G9 歷史政策仍須核對。G4b/c 時效及報告、G5 通知、G6 篩選、G7 終止後通知也逐項重跑。舊規格斷言失敗照記 failed |
| M08、M09、PG16 | 不同 pytest 程序、獨立 XDG_STATE_HOME 與 XDG_RUNTIME_DIR。沿用正式 repository、模組拋棄式 PG fixture。pg16.log、M08.json、M09.json、dom.log | 每列帶雙 SHA、run、attempt、lane。案例名單與 PG 子集各有固定數量及摘要（FIXED），改名、增減或換 PG 標誌都不可信。log 逐列結果須與 JSON 相同，TAP 計畫、列號與名單須完整。[DEV-19](../../tests/modules/publication/ux5-outbox-recovery.md) 的 M08 outbox 復原與 M09 G18 分開。每個測試的實際送查見下節「M08、M09 送查觀測」 |
| S08.1 | Chrome、Edge 各自載入固定版 App 的 #/deliveries。全部成功、部分未知、權益不符、報告連結不可讀，另有「部分未知-舊版重讀」與「權益不符-檢查時點」兩列 | browser.json 對應 1440×900 PNG、繁中文字、版本、角色、路由、請求順序與摘要。部分未知分送出前（按鈕可按、已送 0 次）與送出後（v5、原鍵、按鈕停用、已送 1 次）兩組圖。舊版重讀是明標的延遲情境，清單仍回 v4 時畫面須停用再次送出。檢查時點沒有欄位，記 not_run |
| S08.2 | #/publications 的修訂待簽、撤回完成，及 #/deliveries 的通知部分失敗、舊連結權益不足，另有「修訂待簽-無更正權」與「修訂待簽-無讀取權」兩列 | 角色與動作對照固定版 rbac-matrix.csv。更正頁須顯示原發布 ID、受眾快照與簽章。通知的成功與失敗件同批，各自指到同會員的已送達原交付與回執。修訂待簽、舊連結沒有正式入口，先拍正式畫面證明缺件，再拍檔名帶「-合成」且圖上有「合成畫面，缺正式入口，不計通過」的畫面，結果一律 not_run |
| 逐項歸因 | receipt.report.items。matrix 分 failed（測試本文的斷言不成立）與 error（seed 或 helper 的斷言、pytest.fail、其他例外、fixture 失敗、逾時）。browser.json samples 量測原測試樣本 | 見下節。verify 由原件重算，刪列、改結果或改歸因都算原件不可信 |
| 原測試 | delivery.log 兩組 Windows 都跑原 delivery.mjs，layout.log 另跑原 Edge delivery-monitor-layout.mjs，dom.log 跑兩模組既有 Node 測試 | 保留原 TAP。delivery.mjs 舊資料欠缺 recoveryAction 所需欄位，若失敗仍阻擋。八狀態另驗 |
| 反例 | test_receipt.py、test_delivery.mjs | 缺列、重複、錯 SHA、跨輪、刪斷言、換圖、以重複畫面冒充另一階段或另一列、同前綴異尾碼的 ID、文字不在圖內、空樣本、略過、拒絕碼、錯鍵、裸版本、錯會員、多送、未經確認的重送、未觀測的行程、讀取器瞬斷、例外冒充斷言失敗、錯行或錯訊息冒充已知缺口、紅色分組沒有失敗列及收證中斷均有離線檢查 |
| 略過判斷反例 | test_receipt.py 的 ReadmeOnly，用真實的暫存 git 庫 | 工具檔、workflow 或其他檔有變、缺紀錄、重複或混輪、欄位遭改、把 failed 改成 passed（含重算摘要後再改計數）、結果類別與明細矛盾、送查合計遭改、A 非祖先或不存在、淺層 checkout、workflow_dispatch 與 push 均重新收證 |

工具開發驗證只含上述語法、離線測試及模擬 HTTPX 觀測。正式結果以同候選 Actions 原件為準。母卡以各組 checkout 與原件判讀 operational_acceptance_sha，將逐案與畫面證據接回 ux_v5_acceptance_report。正式研究來源、SUBSCRIPTION 復權、CRM 授權、真實 broker 與通路回執、固定 LegendFlow provider contract、具名歷史閱讀政策及正式復原演練均待接回。receipt.acceptance 保持 not_run。

### M08、M09 送查觀測

固定產品只有七個向外查詢或送出的呼叫點。observer 在這些呼叫點記錄每一次，不論測試用的是哪一種 broker 或 provider（fake、Mock、檔案式 broker），也不論在哪個執行緒或 spawn 出來的行程。測試直接呼叫自己的 fake 不算產品送查。

| 記錄 | 呼叫點（固定產品版） | 意義 |
|---|---|---|
| M08 publish | workers/tasks/publication/tasks.py:274 | 發布事件首次送出 |
| M08 lookup | 同檔 :307 | 以原 event_id 查原筆 |
| M08 republish | 同檔 :374 | broker 確認未送後才重送 |
| M09 send、M09 lookup | legendflow_delivery/service.py:1435、:825 | 通路送出、以原鍵查原筆 |
| M09-status publish、lookup | workers/tasks/legendflow_delivery/tasks.py:95、:98 | M09 狀態事件，不是通路送出 |

- 原件：M08.json、M09.json、gaps.json、restore.json 每列的 `traffic` 依呼叫開始的先後列出 port、op、實際傳入的原鍵、回覆種類、phase（setup、call、teardown）、測試函式與行號、執行緒、行程。`answer` 為 null 表示沒有回覆（例外或逾時）。`children` 是該測試開出與觀測到的行程數。
- 未觀測與零次分開：`traffic` 為 null 是未觀測，`[]` 是觀測到零次。receipt.report.traffic.groups 逐組列 `unobserved`、`silent`、`asked` 與各 op 次數，rows 列出每個有送查測試的原鍵與步驟。publish 與 republish 相加才是 broker 收到的發布次數。
- 核對：run_delivery.py 的 TRAFFIC 是本觀測器對固定產品實跑的逐測試紀錄，不是由斷言推得。每列須與它相符，未列名的測試須為零次。另有不依賴該表的規則：M08 同一事件首次送出最多一次，重送前同一工作者的最後一次查詢必須回 confirmed_not_sent。M09 同鍵再送，前一次結果必須是 rejected。UC-08、G18 與探針的 `traffic` 還須與通路端記下的 `effects` 逐次相同。
- 例外：`test_shared_journal_distinguishes_two_tenant_dispatches` 是兩個租戶用同一鍵各送一次，不適用同鍵再送規則，仍受逐測試紀錄限制。
- 競跑或隨機 ID 決定對象的八個測試，表中以 `or` 列出全部可能結果，其餘只容許一種。
- 不符時該列記 error，collect 退出 1，區塊不可用來略過收證。

### 失敗歸因與接回

歸因只有四種：產品斷言失敗、缺入口或資料、工具錯誤、未分類。行號、訊息、最後狀態碼全部符合 run_delivery.py 的 PROBES 才會歸因 G 探針。原 UI 測試另須同輪 samples 的量測支持。其他一律未分類，不當成產品缺陷。下表是規則與依據，本輪結果以 receipt.report.items 為準。

| 項目 | 停止的斷言 | 歸因與依據（固定產品版） | 所屬檔案與接回 |
|---|---|---|---|
| G1 | test_gaps.py:43，GET /member/reports/:id/access 403 | 缺入口。plugin.py `_common_grant` 取不到 M07 `common_report_authority` | M07 report_signature 提供權威，UX5-RESEARCH |
| G2 | :53，sales GET /deliveries 403 | 缺入口。service.py `list_deliveries` 需要 `history_authority`，正式宿主沒有注入。採納欄位斷言因此尚未執行 | legendflow_delivery/plugin.py 接 CRM 指派與採納來源 |
| G3 | :62，delivery_supervisor GET /deliveries 403 | 缺入口，同 G2 的注入點 | legendflow_delivery/plugin.py 接主管授權 |
| G4a | :78，GET /deliveries 200 但 allowed_actions 為空 | 缺入口。M02 沒有正式復權入口，M09 依約不逕行復權 | UX5-SUBSCRIPTION |
| G8 | :202，三種拒讀皆 403 report_access_not_entitled | 產品斷言失敗。`request_member_report_access` 只以 detail 區分。DEV-17 保留既有 code，會員錯誤契約需母卡裁定 | legendflow_delivery/service.py、api/openapi.yaml |
| G9 | :212，終止後 403 report_access_not_entitled | 缺政策。歷史閱讀政策未核定 | docs/18-decision-register.md、legendflow_delivery/service.py |
| delivery.mjs（兩台 Windows 各跑一次 jsdom，不經瀏覽器） | :64 等待 #m09-reason 與交付 ID 出現。:67 才等待按鈕啟用，未執行到 | 缺資料。樣本少 actor_type、actor_id、tenant_id、content_sha256，api.ts `recoveryAction` 依約唯讀，不顯示原因欄，後段更正流程未執行 | apps/admin/tests/delivery.mjs 樣本 |
| layout UAT 未提供、short | :124 等待右移後 scrollLeft > 0 | samples 量到內容寬不大於可視寬時歸缺資料，樣本不足以產生溢出。量到有溢出卻捲不動則歸產品斷言失敗。其後 :161 同受 long 列的缺欄位影響 | apps/admin/tests/delivery-monitor-layout.mjs |
| layout long | :161 找不到含 #m09-reason 的原始回執區 | 缺資料。樣本已有 actor_id，少的是 actor_type、tenant_id、content_sha256 | 同上 |

單項重現：在產品 checkout 依 Linux 組別 log 首行的 command 執行，加 `-k test_g8_` 等篩選。delivery.mjs 用 `node --import tsx tests/delivery.mjs`（工作目錄 apps/admin，TSX_TSCONFIG_PATH 指向 tsconfig.app.json）。本機以 stdin 補上述四個欄位、不改任何斷言，同檔走完全部步驟並退出 0，原檔退出 1，命令見 [ux5-correction-state.md](../../tests/modules/publication/ux5-correction-state.md)。

### 歷史失敗

`614c445e48643a67fd67ab07b6617e8764b40fba`、[run 52403583062](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52403583062) attempt 1 三個平台均為紅燈。Linux 十三條 UC 通過，G1、G2、G3、G4A、G8、G9 失敗。Chrome 與 Edge 的 delivery 及 Edge 的 layout 失敗。原件 18096300317（Chrome）、18096206393（Edge）、18095547076（Linux）未經獨立審查，不得當作已驗。產品缺口留在母卡 UX5-DELIVERY、UX5-RESEARCH 與 UX5-SUBSCRIPTION。工具合併不代表 UC-08 驗收通過。

### 收證器修正紀錄

`b82e2b45c10f2acd58adc722e66b44ac5c9dcd9b`、[run 52382523553](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52382523553) attempt 1 的原件核對後，一次修正下列工具錯誤。產品版與產品測試不變。

| 工具錯誤 | 原件上的表現 | 修正與反例 |
|---|---|---|
| 任何例外都記 failed | KeyError、fixture 失敗或逾時會被當成產品失敗 | 記錄例外類型、階段與行號，只有測試本身的斷言算 failed，其餘 error。`test_only_an_assertion_in_the_test_counts_as_failed`、`test_exception_position_is_recorded` |
| verify 停在第一個問題 | Linux 只回報 gaps，後面各組未列 | 逐列收集再退出，另分退出碼 1 與 2。`test_whole_round_green_red_and_untrusted` |
| 沒有歸因 | 失敗只能讀 log 推測 | receipt.report.items 與 samples 量測。`test_probe_attribution_needs_the_exact_signature`、`test_ui_attribution_needs_facts_of_the_same_round` |
| 斷言文字不在原圖內 | 部分未知、權益不符、報告連結不可讀、通知部分失敗四個狀態的圖缺少其中一句斷言文字 | 逐句確認文字在視窗內且未被遮住，不足就加拍。test_delivery.mjs 刪除或搬移 visible 即拒絕 |
| 收證中途例外不留收據 | 只剩零散 log | 收據一律寫出並記 error，collect 與 verify 退出 2。`test_collector_failure_still_writes_a_receipt` |


PR #695 初版 `9221eec4e2300a50b1cb21b66e5bbe66ce4a5958`、[run 52273915291](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52273915291) attempt 1 的 Linux 原件 18039649525 顯示 B-N01 原斷言通過，單執行緒觀測卻只記下 5 次 lookup。以 `python3 -B -m unittest test_receipt.Integrity.test_http_worker_lookups_are_counted` 重現 5 與 7 的差異。observer 改在 B-N01 各測試步驟讀原 Mock 呼叫歷史，包含兩次 HTTP 執行緒查詢。G18 會重設 Mock，維持逐次觀測。兩項離線回歸均過。初版雙瀏覽器各八張校驗通過，原 delivery.mjs 第 64 行兩組失敗，Edge layout 第 124、161 行共三敗，G1、G2、G3、G4a、G8、G9 失敗。新候選須看新 run，不能沿用初版原件。

### 首輪獨審退修 F1–F8

舊版是候選 `9bd6a314107a96f34de08cd1bb1947e2fffb1935`（下稱舊候選）。重現方式有兩種：以其 test_receipt.linux_round 改一處再 seal 後呼叫 judge，或改 run 52412804503 的 chrome browser.json 副本後呼叫其 delivery.mjs verify。原件未改。未改動的對照組兩者都退出 0。

| 項目 | 依據（固定產品版） | 舊候選實際結果 | 修正與反例 |
|---|---|---|---|
| F1 修訂待簽 | publication/service.py `_publication_actions`、config/rbac-matrix.csv、CorrectionWorkspace.tsx | 只有 analyst 的身分拿到更正動作，快照與簽章空白，仍記 passed | 以 analyst 加 analyst_reviewer 讀原件，補齊 types.ts 必填欄位，加無更正權與無讀取權兩列。缺待簽入口記 not_run。`reads and actions follow the role matrix`、`the originals carry every required field` |
| F2 舊連結與通知 | legendflow_delivery/service.py `list_deliveries`、`_delivery_actions`，api.ts、RedriveReconciliation.tsx | 清單被加上正式回應沒有的 link_check_available，通知找不到原交付且沒有回執 | server() 依正式投影回應，正式畫面與合成畫面分開。同批成功與失敗通知各指原交付。檢查時點缺欄另列。`the formal list never offers the link check` |
| F3 部分未知 | S08_1 規格、api.ts `recoveryAction` | 刪最後一次 GET、POST 排到清單前、查核改指別的 publication_id、刪 roles、route、samples，皆退出 0 | 以 server() 重算每筆回應，核對階段順序、版本、原鍵、角色、路由及送出前後的圖。samples 帶本輪身分。`every change of a recorded row is refused` |
| F4 案例觀測 | 固定版 UC-08 測試、[DEV-18](../../tests/modules/legendflow_delivery/ux5-remaining-delivery-flows.md) | 工作執行緒送一次只記 0 次。B-N01 的 If-Match 全改 999、C-N01 只留一行且無請求，judge 皆為 0 | 跨執行緒觀測、STEPS、敘述覆蓋。G4b、G4c 改掛 B-E01。`test_sends_on_every_thread_are_counted`、`test_every_step_of_every_case_is_needed`、`test_recovery_order_versions_and_replay`、`test_probes_are_listed_at_the_cases_they_check` |
| F5 逐列輪次 | 同輪原件 | 換入 run 52412804503 的 A-N01 或 B-N01、dom 零列或 59 個重複 ok 1，judge 皆為 0 | 逐列身分、FIXED 名單、`check_tap`、`check_log`。`test_each_row_belongs_to_this_round`、`test_tap_needs_every_pinned_row_once` |
| F6 紅列完整性 | delivery.mjs validate | failed 列改 digest 並刪 assertions，仍與單純 failed 同為退出 1 | 所有列先驗原件再看結果。退出 1 必須附紅列名單，否則為 2。`a red row is still read in full`、`test_the_browser_reader_must_name_its_red_rows` |
| F7 收證中斷 | workflow collect 步驟 | 目錄已有綠收據時退出 0。空目錄 checkout 失敗時沒有留下任何檔案 | 任何例外強制 2，原件不動並寫 collect-error.json。`test_a_stopped_collector_never_borrows_a_receipt`、`test_every_early_stop_is_kept` |
| F8 紀錄與歸因 | 本檔紀錄區塊、固定版 UI 測試 | M09:pg 改成一筆略過、dom 改零樣本仍被接受。seed.py 的 AssertionError 與 pytest.fail 算 failed | 比對畫面 ID、父子計數、名單與樣本表。只有測試本文的斷言算 failed。更正本檔 :64、:67 與 layout 欄位說明。`test_edited_records_are_refused`、`test_only_an_assertion_in_the_test_counts_as_failed` |

推送前在本機以固定產品實跑 UC-08 十四個測試（退出 0）、G 探針十一項（五過六敗，退出 1）與 G18 四項（退出 0），STEPS、敘述覆蓋及六條歸因全部相符。另以 jsdom 掛載固定版 App 走完十二個畫面項目，請求、文字與按鈕狀態全部相符。jsdom 沒有版面，也不是 Chrome 或 Edge，原圖與版面只能由代管收證證明。

### 同畫面重複收集

`474d7603e74ca595eeed42ab5770df71be20e7ec`、[run 52441873857](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52441873857) attempt 1。Chrome 與 Edge 的 collect 都退出 2，Linux 退出 1。資料來自連接器的日誌摘錄。原件 18111981942（Chrome）、18112255824（Edge）、18112221400（Linux）尚未下載，沒有逐張核圖。服務端 ZIP 摘要依序為 `154f8a773b6624078e549804a1b8c1b5e294615610980f37c9f24a4d1b9f9e45`、`1b04057fb0acc06233863880173abe1b877a580405c70d5e2e756827252030df`、`32a72750da3ed17d4ed40227d81d8da958db49d6a3f8d65d36e96942ffd14b45`，未在本機比對。

| 項目 | 內容 |
|---|---|
| 日誌 | Chrome：S08.2-通知部分失敗-6.png repeats -4.png。Edge 另有 S08.1-全部成功-2.png repeats 首圖 |
| 判斷 | 收集規則每階段必拍頁頂，讀取規則卻要求整輪摘要唯一，兩者矛盾。依據是 delivery.mjs `capture` 與產品版面（明細在表格下方），以及 run 52412804503 原件中「全部成功」清單三句都在頁頂一張內。這是當時的推定，新一輪原件的核對見「fe7ce587 收證與首輪 F1–F8 對照」 |
| 最小重現 | test_delivery.mjs 的 `browserOf` 模擬一個上清單、下明細的頁面，由正式 `capture` 收集、正式 `validate` 讀取。模擬的只有瀏覽器。以 474d7603 的 delivery.mjs 執行，得到同一句 `S08.1-全部成功-2.png repeats S08.1-全部成功.png`。通知部分失敗、部分未知及一個 failed 列也同樣被拒。修正版四例都可讀 |
| 同類檢查 | 紅列的收尾補拍、兩列都停在空白頁，原本會把退出 1 誤成 2，一併修正。其餘唯一性檢查（紀錄 ID、測試 node、三個平台的收據摘要）沒有合法重複，不變 |
| 反例 | `a view that returns in a later phase is recorded as the same picture` 含十七種換圖與改標記，檔案、摘要及 `same` 都配合改好仍須拒絕。`a row that broke keeps its last look and stays red, not untrusted`。`test_pictures_are_judged_by_the_reader_itself` 不替換任何部分，由 run_delivery.py judge 讀真正的圖，合法輪退出 1，漏標與換圖退出 2 |

F1–F8 在本次修改後的複核。本機離線測試 Node 12 項、Python 33 項全部通過，「首輪獨審退修 F1–F8」表列的反例都在其中。

| 項目 | 本次影響 | 尚未證明 |
|---|---|---|
| F1、F2 | 資料、角色、正式與合成投影未改。合成圖仍須有標示，正式圖不得代替 | 新一輪兩瀏覽器原圖 |
| F3 | 請求重算、階段順序、版本、原鍵與送出次數未改。重複畫面另受上述契約限制 | 同上 |
| F4、F5 | run_delivery.py 未改，STEPS、FIXED、逐列身分與 TAP 檢查照舊 | 新一輪 Linux 原件 |
| F6 | 紅列仍先驗原件。收尾補拍與空白頁不再誤成退出 2 | 同上 |
| F7、F8 | 未改 | 同上 |

「尚未證明」是該次修改當時的狀態，後續核對見「fe7ce587 收證與首輪 F1–F8 對照」。產品仍固定在 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。產品失敗、三個缺入口的 not_run 及母卡驗收都保留。474d7603 的紀錄不得當作修正後的證據。

### 0e9f5b43 收證

`0e9f5b437bee63a2b753072e51979190f2e07f1d`、[run 52412804503](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52412804503) attempt 1 三個平台均失敗。當時的紀錄區塊保留在舊候選的本檔。原件 18100341140（Linux）、18097724037（Chrome）、18098802691（Edge）。UC-08 十三案、M08 240（PG16 55）、M09 419（PG16 162）、G18 四項、DOM 59 通過。G1、G2、G3、G4A、G8、G9、兩台 delivery.mjs:64 及 Edge layout 三項未通過。當時記為 passed 的八個畫面狀態經 F1–F3 退修，不得沿用。

### fe7ce587 收證與首輪 F1–F8 對照

本節是第二輪退修前的歷史紀錄。

工具 A `fe7ce58706b03f3d710996500fb73fc6d680c662`、[run 52445763568](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52445763568) attempt 1，產品仍為固定值。三個平台的 collect 都退出 1，工作維持紅燈，沒有退出 2。每台 check-skip 為 false，離線測試 Node 12 項、Python 33 項全過，略過 0。A 的快檢 run 52445763576 結果未知，不算通過。A 是收證版，不是送審候選。

原件由負責人以 gh 下載三包 ZIP。實作者沒有自行下載，只在本機重算 ZIP 的 SHA-256，三包都與工作日誌的上傳摘要相同，再解到新的空目錄核對：

| 平台 | 工作 | artifact | ZIP SHA-256（日誌與本機重算相同） |
|---|---|---|---|
| Chrome | 162239489591 | 18113441121 | `bd40f21b0b53cbc895a91ec4cefd515a401e9fb138a03d8d92fc7f4b57ecbd7f` |
| Edge | 162239489338 | 18113152247 | `49d4be97f5e21056e098fc3184fbd25f5deb42616b1a3dd2f7a4790edb20d1df` |
| Linux | 162239489696 | 18113951278 | `15ac2a0e84169f644014a1f72a190ed2a8b5b70f287e28bcfa56d42d8fff751a` |

離線結果（Python 3.12.3、Node 22.23.5）：

- `verify` 退出 1。三份原件可信，紅列與代管結果相同。三台收據的工具、產品、run、attempt 一致，收證前後的 checkout 身分相同。
- `record` 退出 0。重算的三個區塊與當時的檔末區塊逐字相同，該組區塊保留在候選 29aeab36 的本檔。
- 以原件副本做反例，未改動的對照組退出 1。錯 attempt、錯 run、錯工具 SHA、以 Edge 冒充 Chrome、刪圖、改圖都退出 2。改完內容再重算檔案摘要的十項也退出 2：瀏覽器刪列、重複列、錯圖片摘要、not_run 改 passed、列身分換成舊 run、刪掉唯一可見的句子、加上不屬於該圖的句子、刪 `same`，以及 Linux 刪案例與重複案例。B-N01 少一次查詢、改 If-Match，G18 多一次送出，同樣退出 2。
- 邊界：若同階段另有一張圖列出同一句，只清掉其中一張的 `visible` 再重算摘要，verify 仍退出 1。該句仍有原圖為證，沒有紅列變綠，收據 SHA-256 則會與紀錄區塊不符。

#### 逐張看圖

實作者逐張看過 76 張原圖（Chrome 159.0.8154.59 共 37 張、Edge 159.0.4402.55 共 39 張），全部是 1440×900 繁中畫面。browser.json 列為可見的每一句都在該圖上，角色與狀態相符，沒有發現不符。這是實作者自己的核對，不代替獨審。檔名是狀態名，第二張起加 `-2`、`-3`，下表以圖號表示。

| 狀態（檔名前綴） | Chrome | Edge | 圖上看到的文字與結果 |
|---|---|---|---|
| S08.1-全部成功 | 1–3 | 1–4 | 圖 1「目前清單全部送達，已讀另計」、已送達 2、已讀回執 1。末張有交付 226ce2bb（Edge c9836bba）v4，delivered 與 read 兩筆已套用回執及 ID。相符 |
| S08.1-部分未知 | 1–5 | 1–5 | 圖 1–3 送出前「有 1 筆結果未知，請先查原筆」、v4、「結果未明，僅查詢原交付，不重送」，查詢鍵可按。圖 4–5 送出後 v5、嘗試紀錄 2 次、原請求鍵 36eba283（Edge 9ef354d5）、「原交付更新為 v5 · 結果未知（待對帳）」。相符 |
| S08.1-部分未知-舊版重讀 | 1–5 | 1–6 | 送出前同上。送出後清單仍為 v4，顯示「等待更新回執」「外部處理中」「請等待，勿重送」與原鍵 8fcdeb0d（Edge 3f2f6f2d），末張的查詢鍵為灰色。相符 |
| S08.1-權益不符 | 1–2 | 1–2 | 停止 1、權益不符、交付 cdaf94a6（Edge b81e624b）v4、上次原因 entitlement_revoked、「解除後仍須重驗內容時效」。相符 |
| S08.1-權益不符-檢查時點 | 1–2 | 1–2 | 有權益判定 ID、已停止與更新時間，沒有檢查時點。與 not_run 相符 |
| S08.1-報告連結不可讀 | 1–2 | 1–2 | 停止 1、交付 64bf176e（Edge 3ea9cfa2）v4、「報告連結不可讀，請修復原版本後再查核」。相符 |
| S08.2-修訂待簽 | 1、合成-2 | 1、合成-2 | 圖 1 正式清單只有「已發布」、版本 3、簽署與快照，沒有待簽狀態。合成圖有紅色「合成畫面，缺正式入口，不計通過」，並有原發布、快照、簽章及「無法讀取替代發布」。與 not_run 相符 |
| S08.2-修訂待簽-無更正權 | 1 | 1 | analyst 看得到原發布、快照與簽章，「目前狀態或角色不允許建立更正」，按鈕為灰色。相符 |
| S08.2-修訂待簽-無讀取權 | 1 | 1 | analyst_reviewer 只看到「無權限」「此發布不存在或不在你的授權範圍」。相符 |
| S08.2-撤回完成 | 1–2 | 1–2 | 已撤回、material_error、版本 4，「撤回完成，舊連結已停止」「請至逐會員交付核對通知回執」，更正鍵為灰色。相符 |
| S08.2-通知部分失敗 | 1–8 | 1–8 | 圖 1–3 失敗通知 9fde5103（Edge e56b82fc）指原交付 6a140106（Edge 205169f0），provider_rejected，尚未收到回呼。圖 4–5 成功通知 b1ce521e（Edge 73327c52）指 4566e8fb（Edge 75c8f0bd），有回執。圖 6–8 是失敗會員已送達的原交付與回執。相符 |
| S08.2-舊連結權益不足 | 1–2、合成-3–4 | 1–2、合成-3–4 | 正式圖的報告版本為「未提供」，沒有查核鍵。合成圖有紅色標示、「查核原報告連結」與「舊連結權益不足，請客服核對原契約與歷史保留政策」。與 not_run 相符 |

圖上看不到、只能依 browser.json 判讀的部分：

- 下列各張只證明頁頂，沒有該階段要求的句子，紀錄也沒有宣稱：Chrome 的檢查時點圖 1、通知部分失敗圖 4 與 6。Edge 的全部成功圖 2、舊版重讀圖 4、檢查時點圖 1、通知部分失敗圖 4 與 6、舊連結圖 1。
- 查詢鍵停用狀態不在畫面內：兩瀏覽器的部分未知送出後、通知部分失敗的成功通知、舊連結，以及 Edge 的權益不符。報告連結不可讀只露出按鈕上緣。
- 送出次數、請求順序、If-Match 與 HTTP 狀態本來就不顯示在圖上。兩瀏覽器的部分未知與舊版重讀各送一次查詢，If-Match 為 "4"，回 202，重驅 0 次。
- 未知列的表格較寬，須橫向捲動，圖上首欄或操作欄有一部分被截。未影響所列文字。

#### F1–F8

原件路徑以各平台 ZIP 內的檔名表示。「成立」只指工具的退修項目，不代表產品通過。

| 項目 | 本輪原件的證據位置 | 核對結果 |
|---|---|---|
| F1 修訂待簽 | 兩瀏覽器 `S08.2-修訂待簽*.png` 四種、browser.json 同名三列的 roles、data、requests | 成立。角色分列，原發布 ID、快照與簽章都有值。缺待簽入口維持 not_run |
| F2 舊連結與通知 | `S08.2-通知部分失敗*.png`、`S08.2-舊連結權益不足*.png`、`S08.1-權益不符-檢查時點*.png` 與對應列 | 成立。同批成功與失敗通知各指同會員原交付及回執。正式清單沒有查核鍵，兩項缺件維持 not_run |
| F3 部分未知 | browser.json 兩列部分未知的 requests、counts、shots，及兩組圖 | 成立。順序為清單、查詢、清單，v4 到 v5，原鍵與圖上相同，只送一次 |
| F4 案例觀測 | Linux receipt.json 的 matrix，M09.json 的 requests、effects，restore.json | 成立。B-N01 已送達送 1 次，未知送 1 次查 7 次（2 次在其他執行緒），失敗件送 6 次。兩次查核 If-Match 為 6、7。同鍵重播一次，沒有增送。三個 403 都在 |
| F5 逐列輪次 | M08.json、M09.json、gaps.json、restore.json 與同名 log，dom.log | 成立。M08 240（PG16 55）、M09 419（PG16 162）、DOM 59 全部實跑，略過 0，名單與 log 相符 |
| F6 紅列完整性 | 兩瀏覽器 browser.json、receipt.json、全部 PNG | 部分由原件證明。not_run 列與圖檔都逐一核對，退出 1。本輪瀏覽器列沒有 failed 或 error，該路徑只由離線反例證明 |
| F7 收證中斷 | 三份 receipt.json 的 before、after | 本輪沒有中斷。中斷路徑只由離線反例 `test_every_early_stop_is_kept` 等證明 |
| F8 紀錄與歸因 | 當時的三個紀錄區塊、receipt.json 的 items、samples | 成立。record 重算逐字相同，紅列都有歸因，沒有未分類 |

同畫面重複收集：兩瀏覽器通知部分失敗圖 6 標 `same` 指圖 4，Edge 全部成功圖 2 標 `same` 指圖 1，看圖確認是同一頁頂。Chrome 全部成功圖 2 的按鈕呈滑過狀態，與圖 1 不是同一圖檔。這證實同一畫面會在後一階段重現。474d7603 那一輪的原件仍未下載，沒有核圖。

#### 十項驗收

| 驗收 | 證據位置 | 結果 |
|---|---|---|
| 工具與產品分開 checkout，記錄兩者 SHA | workflow 的 `tool`、`product` 兩個 checkout，三份 preflight.json 與 receipt.json | 符合 |
| 產品保持乾淨，程式與斷言不變 | receipt.json 的 before、after（`checkout` 核對 git 狀態），SOURCES 摘要。候選相對 dev 只有六個指定檔 | 符合 |
| UC-08 十三案逐列保存結果 | Linux receipt.json 的 matrix，M09.json 十四個測試（A-E02 兩種原因），M09.log | 符合，十三案 passed。使用合成資料與 fake provider |
| 兩瀏覽器同輪八狀態原圖與文字斷言 | 兩份 browser.json、76 張 PNG、上節看圖表 | 已保存。S08.2-修訂待簽、S08.2-舊連結權益不足為 not_run，檢查時點附列也是 not_run |
| M08、M09 回歸及 PG16，分列實跑與略過 | M08、M09 的 json 與 log，pg16.log（PostgreSQL 16.16） | 符合，數量見 F5 |
| 結果未知先查原件，保存請求狀態與送查次數 | M09.json B-N01、restore.json 四項、browser.json 部分未知兩列 | 符合。G18 四項各送 1 次，原件回覆查 1 次，未知、錯鍵、錯參照各查 2 次 |
| 離線驗證拒絕缺列、重複、錯版、錯摘要、跨輪 | test_receipt.py、test_delivery.mjs 及上述原件副本反例 | 符合，邊界如上 |
| 必要案例未過不得通過，且仍上傳原件 | 三台 collect 退出 1、三包 ZIP，workflow 的 `always()` 上傳 | 符合 |
| contents read、同庫 PR、actions 完整 SHA | workflow 的 permissions、jobs.evidence.if、五處 uses | 符合 |
| 同候選必要 CI 與 Codex 獨審 | 候選 SHA 的 PR #695 快檢、審查紀錄、核准後的完整 CI | 未完成。遠端快檢待核對，獨審與完整 CI 尚未執行 |

以下紅列與未執行項目全部保留，接回位置見「失敗歸因與接回」：

- 產品斷言失敗：G8。
- 缺入口或資料：G1、G2、G3、G4A、G9。探針共 11 項，5 過 6 敗。
- 既有測試樣本不足：兩台 delivery.mjs:64 failed。Edge layout 三項 error，UAT 未提供與 short 停在 :124，long 停在 :161。Edge 原樣樣本的前兩者內容寬與可視寬同為 1122 px，沒有可右移的溢出。
- not_run：S08.1-權益不符-檢查時點、S08.2-修訂待簽、S08.2-舊連結權益不足，兩瀏覽器相同。

本版沒有整體通過結論。receipt.acceptance 與母卡驗收仍為 not_run。正式驗收留在 UX5-DELIVERY、UX5-RESEARCH、UX5-SUBSCRIPTION。

### 第二輪獨審退修

舊版是候選 `29aeab36bffabaaccb092d6e94eb9eff77a7d6a1`，產品版不變。每個反例都對舊版與修正版各跑一次，各組未改動的對照結果都相同（瀏覽器原件退出 1，Linux 綠樣本 0，紀錄接受）。瀏覽器與 dom.log 反例改 run 52445763568 原件的副本，並重算 receipt.files。F4 把固定產品的實跑列放入 test_receipt.linux_round 後重新 seal，舊版用該 run 的 Linux 原件，修正版用本機實跑，因為新觀測多記了原件身分。F8 改舊候選本檔的一處再重算區塊摘要。原件未改。

| 項目 | 反例 | 舊版結果 | 修正版結果 | 修正與回歸 |
|---|---|---|---|---|
| F6 紅列斷言 | Chrome 部分未知改 failed，再刪 texts、刪 controls、清空 visible 或刪送後 GET | 四種都退出 1 | 四種都退出 2，單純紅列仍為 1 | 紅列記下中斷的階段（stopped）與該階段缺什麼（faults）。之前完成的階段照綠列標準逐項驗，中斷階段由讀取器重算 faults 比對。沒有 stopped 的紅列視為全部階段完成。`a red row is still read in full`、`a row that broke keeps its last look`、`a red row keeps the command that was sent before it broke` |
| F6 收證中斷 | browser.log 只留首行、改 `{"red":[]}`、改 Error，或移除 jobs.browser 並改壞一列 | judge 都為 1，前三種紀錄可貼 | judge 都為 2，紀錄都被拒 | `browser_red` 要求收證當時的終值只有紅列名單，且與退出碼、重讀結果及報告一致。`check_groups` 不容缺組。delivery.mjs 收證拋錯一律退出 2，已存紅列也不例外。`a collector that stopped ends with 2`、`test_pictures_are_judged_by_the_reader_itself` |
| F5 略過仍綠 | 無診斷段的 ok 2 或 ok 59 加 # SKIP。真 dom.log 第 2 列略過並移除第 1 列診斷 | judge 0。解析只得 58 列、零略過 | judge 1，略過 1。解析 59 列、略過 1 | `tap_rows` 是唯一的列解析，計數、逐項與計畫核對共用。`test_a_row_that_did_not_run_is_never_green` 涵蓋 DOM、delivery、layout 的首中尾、SKIP 與 TODO、三種診斷形式，`test_a_skipped_row_keeps_the_round_from_passing` |
| F4 對象與時序 | B-N01 已送達與重驅件的鍵互換、最後 GET 兩筆 state 互換。B-E01、C-N01 刪全部 version、key、replay。G18 送查的 seq 互換 | judge 都為 0 | judge 都為 1，該案記 error | STEPS 改為依唯一 seq 逐步列出鍵、If-Match、重播、紀錄 ID 與版本。observer 另記 B-N01 三個原件、失敗工作與 G18 原件的鍵及 ID（facts），編號由此固定。`test_recovery_order_versions_and_replay`、`test_swapped_originals_keep_the_round_from_passing`、`test_restore_looks_up_before_it_sends`、`test_no_case_can_lose_all_its_keys_versions_or_replays` |
| F1–F3 資料 | 全部 version 設 null、刪全部 actor_id、content_sha256 設 null、清空第二筆原交付的 receipts | 都退出 1 | 都退出 2 | 已啟動的瀏覽器須有版本，未啟動時不得有圖或資料。每列資料須與該狀態的合成原件同形，ID 只比對引用關係。故意缺欄的 samples 分開核對，並重算其清單回應。`a started browser has a version` |
| F8 紀錄矛盾 | Edge layout 實跑 0、Chrome delivery 實跑 0、gaps 實跑 5、Chrome browser 退出 2、Edge short 改 1391／1122／40 | 都接受 | 都拒絕 | 實跑須與各組結果數相符，退出碼須與紅列相符。`check_causes` 以收證時同一套規則（`cause`）由寬度、捲動與按鈕量測重算歸因。`test_edited_records_are_refused` |

同階段另有圖列出同句時只清一張的 visible，依獨審裁定不退，維持退出 1。刪除唯一證明仍退出 2。

同類問題另做兩次逐欄檢查。Chrome 原件三列與兩個樣本、固定產品實跑列的每個欄位各自設 null 或刪除，仍被接受的只剩不承載判斷的欄位：GET 的空 body、上述同句 visible、回應摘要（重播除外），以及單筆命令回應中的 status、customer_id、publication_id。檢查時發現樣本回應、送查執行緒、G18 原件 ID 與 not_run 接回位置也未核對，已一併補上。舊候選本檔的紀錄表逐格更改並重算摘要，仍被接受的只有自由文字、三個區塊之間才比對的 run 與 attempt，以及不影響任何歸因的量測值。單看本檔無法判斷這些數值的真偽，須以原件重算 record 比對。

本機結果（Node 22.23.5、Python 3.12.3）：Node 15 項、Python 38 項全過，略過 0。以固定產品實跑 UC-08 十四個測試（退出 0）、G 探針十一項（五過六敗）與 G18 四項（退出 0）共三輪，二十九列步驟全部相符，六條歸因不變。run 52445763568 的 Linux 原件補上 facts 後，同樣二十九列也相符。jsdom 掛載固定版 App 走完十二個畫面項目，九項通過、三項 not_run。jsdom 不是瀏覽器證據。M08、M09 整組、PG16、Chrome、Edge 與版面只能由代管收證證明，本次修正後的代管原件見「91660dd5 收證與核對」。

產品失敗、三項 not_run 與母卡驗收均未改變。fe7ce587 的原件只能說明舊工具當輪結果，不得當作本次修正後的證據。

### 第三輪獨審退修

舊版是候選 `c568b387fa354dc1103f0ea5177a8bc85da1218d`，工具 A 為 `91660dd5d60fe54338d0056de66ecda85cc611a1`，產品版不變。同一支探針對舊版與修正版各跑一次，未改動的對照結果都相同。F4 把 run 52476443785 的 B-N01 或 G18 原列放入 test_receipt.linux_round 的綠樣本，重新 seal 後呼叫 judge。F1–F3 改 browser.json 副本並重算 receipt.files。F6 在空目錄回放該輪 Chrome 的 jobs 與檔案，其餘照正式 collect_round，只讓指定的一次 node verify 中斷。F8 改本檔區塊的一處再重算區塊摘要。原件未改。

| 項目 | 反例 | 舊版結果 | 修正版結果 | 修正與回歸 |
|---|---|---|---|---|
| F4 原鍵 | B-N01 三個角色、G18 四個變體的 facts 原鍵末段 `:legendflow` 改 `:email` | 七種 judge 都為 0 | 七種 judge 都為 1，該案 error | facts 逐角色列入 STEPS，比對完整 provider key 與 ID，不只 UUID 編號 |
| F4 版本與對象 | 603 行第二個 202 的 If-Match 改裸字串 7、customer_id 改已送達會員、publication_id 改失敗交付 ID | 三種 judge 都為 0 | 三種 judge 都為 1，該案 error | `etag` 只認強整數 ETag，不再去引號。單筆回應的會員與發布列入步驟。`test_every_key_version_and_owner_is_compared_whole` 涵蓋四變體、六個帶版本的命令（含 403 與重播）及兩次跨執行緒查詢 |
| F6、F7 讀取器瞬斷 | 只有第一次、或只有第二次 node verify 回 exit 2 | 第一次：collect 2，卻印出可接受的區塊，沒有 collect-error.json。第二次：collect 1，區塊寫 2 | 只讀一次。中斷即 collect 2，有 collect-error.json，沒有區塊 | `collect_round` 共用同一次 `verify` 結果。`test_a_reader_that_stops_once_leaves_no_record` 含正常可信紅列對照 |
| F1–F3 資料關聯 | 通知部分失敗四筆交付的 tenant_id、entitlement_id 末位改一字，另含兩筆通知的 content_sha256 | 十種都退出 1 | 十種都退出 2 | `checkMade` 以紀錄中的完整 ID 重建該狀態再逐欄比對，短碼與摘要都由完整 ID 重算。`a reference holds only with the whole ID of its original` |
| 復原回歸送查次數 | M08、M09 659 列（PG 217 列）的 effects 都是 null | 案例 passed，沒有實測次數 | 每列都有 `traffic` | 見「M08、M09 送查觀測」。`test_what_the_product_asks_is_seen_in_every_process` 驗證觀測器本身，`test_recovery_traffic_of_every_test_is_needed` 驗證缺失、額外送出、未確認即重送、錯鍵、未觀測行程與 PG 標誌 |
| F8 結果類別 | restore 略過 1 而 G18 failed，敗 1 而 G18 skipped 或 error，dom、M08 略過 1 而明細 failed，M09 略過 1 而 A-E02 failed | 六種都接受 | 都拒絕 | `check_tally` 逐類別核對，A-E02、G18 用收證時同一個 `combined` 重算。PG 列的 id 帶 `pg:`，子集計數也由明細核對。`test_each_count_is_that_of_a_row`、`test_the_traffic_of_a_record_is_that_of_the_pinned_tests` |

逐欄檢查：B-N01、G18 錯鍵、M08 PG 接手與確認未送、M09 HTTP 逾時重啟、M09 跨行程復原五列，每個欄位各自設 null、刪除與改值。三個 PG 列沒有任何改動被接受。其餘兩列仍被接受的只有：回應摘要（重播除外）、只出現一次因此沒有對象可比的隨機 ID、403 回應本文中與 HTTP 狀態相同的 status 被刪除。這些在單一列內沒有矛盾，修改後的收據 SHA-256 會與紀錄區塊不符。

本機結果（Node 22.23.5、Python 3.12.3）：Node 16 項、Python 45 項全過，略過 0。以固定產品原始碼副本跑 M08 240 項、M09 419 項、G18 4 項全過，探針 11 項為五過六敗，歸因不變。帶送查觀測的 M09 整組跑兩輪，M08 整組一輪，競跑與多筆原件的測試另重複二至二十餘輪，除表列的八個測試外每輪送查相同。本機的 PG 由測試 fixture 以 pgserver 套件臨時建立，不是代管的 PostgreSQL 16 證據。

#### 8a08601b 首次收證中斷

`8a08601be431f7fe0435d24fb4c742ef704bdd12`、[run 52525464866](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52525464866) attempt 1。Chrome 與 Edge 的 collect 退出 2，沒有印區塊，不得沿用。起因是工具錯誤：觀測器自己的測試在 Windows 匯入 multiprocessing.popen_spawn_posix，該模組需要 os.WNOHANG。離線測試因此失敗，後面的建置步驟被跳過，收證時找不到 playwright。修正為觀測兩個平台都有的 SpawnProcess._Popen，測試在兩個平台要求同一結果。同輪 Linux 退出 1，M08、M09 659 列與 G18、探針 15 列的送查都與 TRAFFIC 相符。原件 18147860302（Linux）、18146856969（Chrome）、18146034103（Edge）的 ZIP SHA-256 與 GitHub 摘要相同。

### 91660dd5 收證與核對

本節是第三輪退修前的歷史紀錄。

工具 A `91660dd5d60fe54338d0056de66ecda85cc611a1`、[run 52476443785](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52476443785) attempt 1，產品 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。這是第二輪退修後的完整收證，取代 fe7ce587 那一輪。三個平台的 collect 都退出 1，沒有退出 2，工作維持紅燈並上傳全部原件。每台離線測試 Node 15 項、Python 38 項全過，略過 0。

負責人依任務指定的三個 artifact ID 以 gh 唯讀下載 ZIP，SHA-256 與 GitHub 摘要、工作日誌的上傳摘要三方相同後才解開：

| 平台 | artifact | ZIP SHA-256 |
|---|---|---|
| Linux | 18124869737 | `11c784201d46f071cce2e999d7b98f5c44e07a8a50cfd3bb77ef9ec99f54494b` |
| Chrome | 18125812450 | `fa0ff4951514103859095cc80a7d66c7d3b1ce6448f2add64e756e3230811add` |
| Edge | 18125179820 | `3fc7b7161253f061ec901fa4e0ac7e08cf670a404116e43d759b465ecf856497` |

離線結果（Python 3.12.3、Node 22.23.5）：

- `verify` 退出 1，原件可信。`record` 退出 0，三個區塊的摘要都在各自的工作日誌內，並原樣貼在檔末。
- 三份收據的工具、產品、run、attempt 一致，before、after 與 identity 相同。
- 另由各組 json 與 log 直接重數：M08 240、M09 419、G 探針 11（5 過 6 敗）、G18 4、DOM 59，略過 0。每列都帶本輪身分。UC-08、G 探針與 G18 共 29 列的步驟全部相符。

#### 結果分列

| 類別 | 項目 |
|---|---|
| 通過 | UC-08 十三案。M08 240（PG16 55）。M09 419（PG16 162）。G4B、G4C、G5、G6、G7、G18。DOM 59。兩瀏覽器各 9 個畫面項目 |
| failed，產品斷言失敗 | G8 |
| failed，缺入口或資料 | G1、G2、G3、G4A、G9。兩台 delivery.mjs:64（既有測試樣本缺欄位） |
| error，既有測試樣本不足 | Edge layout 三項：UAT 未提供與 short 停在 :124，long 停在 :161 |
| not_run，缺正式入口 | S08.1-權益不符-檢查時點、S08.2-修訂待簽、S08.2-舊連結權益不足，兩瀏覽器相同 |
| 收證工具錯誤、未分類 | 無 |

八個專屬狀態中，六個通過。修訂待簽與舊連結權益不足是 not_run，合成圖不計通過。Edge layout 三項的例外是 TimeoutError，因此記 error，不當成產品缺陷。接回位置見「失敗歸因與接回」與檔末區塊。

#### 結果未知與送查次數

| 情境 | 原件 | 觀測 |
|---|---|---|
| B-N01 已送達 | M09.json effects、facts | 送 1 次，查 0 次 |
| B-N01 未知 | 同上 | 送 1 次，查 7 次，其中 2 次在其他執行緒。兩次查核 202 的 If-Match 為 6、7 |
| B-N01 確定失敗 | 同上 | 共送 6 次。重驅同鍵再送一次為重播，沒有增送 |
| B-N01 拒絕 | M09.json requests | 主管清單、主管查核、操作員重驅各 403 |
| G18 四項 | restore.json | 各送 1 次。原件回覆查 1 次，未知、錯鍵、錯參照各查 2 次 |
| 畫面部分未知與舊版重讀 | 兩份 browser.json | 每列先 GET 清單，再 POST 查核一次（202，If-Match "4"，帶原鍵），再 GET 清單。重驅 0 次 |

#### 反例重跑

腳本與輸出在 `/tmp/UX5-DELIVERY-DEV-20-52476443785-1/probes`，都只改本輪原件的副本。

| 組別 | 內容 | 結果 |
|---|---|---|
| review2.py | 第二輪退修的 F1–F6、F8 反例。瀏覽器、dom.log 與 F4 的列改用本輪原件。F8 仍改候選 29aeab36 的本檔 | 每個反例都被拒或使該輪不通過，對照組不變，輸出與前次修正版逐行相同 |
| f6-43.py | 43 個探針，含 3 個對照組：跨平台與跨輪拼接、收證中斷、缺組、退出碼矛盾、刪文字、控制項、可見句或請求、紅列謊報中斷、TAP 缺列與略過 | 43 個都符合預期 |
| originals.py | 經 verify 命令：錯 attempt、錯 run、錯工具 SHA、以 Edge 冒充 Chrome、換入前一輪 Linux、缺平台、刪圖、換圖。重算摘要後：瀏覽器缺列、重複列、錯圖片摘要、刪 `same`，Linux 缺案例與重複案例 | 14 種都退出 2，未改動的對照退出 1 |
| originals.py 步驟檢查 | B-N01 少一次查詢、改 If-Match，G18 多一次送出 | 原列相符，改後三種都不符 |

#### 本輪逐張看圖

實作者逐張看過 77 張原圖（Chrome 159.0.8154.59 共 38 張、Edge 159.0.4402.55 共 39 張），全部是 1440×900 繁中畫面。browser.json 列為可見的每一句都在該圖上，角色與狀態相符，沒有發現不符。這不代替獨審。檔名第二張起加 `-2`、`-3`，下表以圖號表示，ID 取前八碼。

| 狀態 | Chrome | Edge | 圖上看到的結果 |
|---|---|---|---|
| S08.1-全部成功 | 1–3 | 1–4 | 「目前清單全部送達，已讀另計」、已送達 2、已讀回執 1。末張為交付 2a25c081（Edge 8a019bcc）v4 的 delivered 與 read 回執。相符 |
| S08.1-部分未知 | 1–5 | 1–5 | 送出前未知 1、交付 14d3823f（Edge 044c73fb）v4、「僅查詢原交付，不重送」，查詢鍵可按。送出後 v5、嘗試紀錄 2 次、原鍵 0f7431c2（Edge e064a297）、「原交付更新為 v5 · 結果未知（待對帳）」。相符 |
| S08.1-部分未知-舊版重讀 | 1–6 | 1–6 | 交付 99af0fe8（Edge 4209d74d）。送出後仍為 v4，有「等待更新回執」「外部處理中」「請等待，勿重送」與原鍵 bcfd9dba（Edge 7db439b8），末張查詢鍵為灰色。相符 |
| S08.1-權益不符 | 1–2 | 1–2 | 停止 1、權益不符、交付 79000e8d（Edge 967259a0）v4、entitlement_revoked、「解除後仍須重驗內容時效」。相符 |
| S08.1-權益不符-檢查時點 | 1–2 | 1–2 | 有權益判定 ID、已停止與更新時間，沒有檢查時點。與 not_run 相符 |
| S08.1-報告連結不可讀 | 1–2 | 1–2 | 停止 1、交付 e5c96403（Edge 86eec576）v4、「報告連結不可讀，請修復原版本後再查核」。相符 |
| S08.2-修訂待簽 | 1、合成-2 | 1、合成-2 | 正式清單只有「已發布」、版本 3、簽署與快照。合成圖有紅色「合成畫面，缺正式入口，不計通過」及「無法讀取替代發布」，更正鍵為灰色。與 not_run 相符 |
| S08.2-修訂待簽-無更正權 | 1 | 1 | analyst 看得到原發布、快照與簽章，「目前狀態或角色不允許建立更正」，按鈕為灰色。相符 |
| S08.2-修訂待簽-無讀取權 | 1 | 1 | analyst_reviewer 只看到「無權限」「此發布不存在或不在你的授權範圍」。相符 |
| S08.2-撤回完成 | 1–2 | 1–2 | 已撤回、material_error、版本 4、「撤回完成，舊連結已停止」「請至逐會員交付核對通知回執」，更正鍵為灰色。相符 |
| S08.2-通知部分失敗 | 1–8 | 1–8 | 失敗通知 7defe3ba（Edge c4c6278e）指原交付 088fff49（Edge 672c076d），provider_rejected，尚未收到回呼。成功通知 88df57a8（Edge c49795c2）指 96f71828（Edge 61f82816），有回執。末兩張是失敗會員已送達的原交付與回執。相符 |
| S08.2-舊連結權益不足 | 1–2、合成-3–4 | 1–2、合成-3–4 | 正式圖的報告版本為「未提供」，沒有查核鍵。合成圖有紅色標示、「查核原報告連結」與「舊連結權益不足，請客服核對原契約與歷史保留政策」。與 not_run 相符 |

圖上看不到、只能依 browser.json 判讀的部分：

- 只證明頁頂、紀錄也沒有列出可見句的圖：兩瀏覽器的舊版重讀圖 4、檢查時點圖 1、通知部分失敗圖 4 與 6，以及 Edge 的全部成功圖 2。
- 查詢供應商鍵的停用狀態不在畫面內：兩瀏覽器的部分未知送出後、權益不符、報告連結不可讀、成功通知與舊連結。
- 請求順序、If-Match、HTTP 狀態與送出次數本來就不顯示在圖上。
- 部分未知兩列的表格較寬，首欄或操作欄有一部分被截，未影響所列文字。
- 逐位元組相同的圖只有三對，都有 `same`：兩瀏覽器通知部分失敗圖 6 與圖 4、Edge 全部成功圖 2 與圖 1。

#### F1–F8 與本輪原件

「成立」只指工具的退修項目，不代表產品通過。

| 項目 | 本輪證據 | 結果 |
|---|---|---|
| F1、F2 | 修訂待簽三列、撤回完成、通知部分失敗、舊連結的圖，以及 browser.json 的 roles、data、requests | 成立。角色、快照、簽章、原交付與回執都有值，缺入口維持 not_run |
| F3 | 兩列部分未知的 requests、counts、shots | 成立。見上節送查次數 |
| F4 | M09.json、restore.json 的 requests、effects、facts | 成立。29 列步驟相符，原件鍵與 ID 首次由代管原件記錄 |
| F5 | 五組逐列結果與 log | 成立。零略過，計數與逐列相同 |
| F6 | 兩份 browser.json、browser.log、全部 PNG | not_run 列與終值由原件證明。本輪瀏覽器列沒有 failed 或 error，紅列與中斷路徑只由反例證明 |
| F7 | 三份收據的 before、after | 本輪沒有中斷，中斷路徑只由反例證明 |
| F8 | 檔末三個區塊、receipt.report 的 items 與 samples | 成立。紅列都有歸因，沒有未分類 |

#### 十項驗收現況

| 驗收 | 證據 | 結果 |
|---|---|---|
| 1 分開 checkout 與雙 SHA | workflow 的 `tool`、`product`，三份 preflight.json 與 receipt.json | 符合 |
| 2 產品乾淨、斷言不變 | receipt 的 before、after，SOURCES 摘要。候選相對 dev 只有六個指定檔 | 符合 |
| 3 UC-08 十三案逐列 | receipt.report.matrix、M09.json 十四個測試（A-E02 兩種原因） | 符合，十三案 passed，使用合成資料與 fake provider |
| 4 兩瀏覽器八狀態原圖與文字 | 兩份 browser.json、77 張 PNG、上表 | 已保存。六個通過，兩個 not_run |
| 5 M08、M09、PG16 分列 | json、log、pg16.log（PostgreSQL 16.16） | 符合，略過 0 |
| 6 未知先查原件與次數 | 「結果未知與送查次數」 | 符合 |
| 7 離線拒絕缺列、重複、錯版、錯摘要、跨輪 | 離線測試與「反例重跑」 | 符合 |
| 8 未過不得通過且上傳全部原件 | 三台退出 1、三包 ZIP、workflow 的 `always()` | 符合 |
| 9 contents read、同庫 PR、完整 SHA | workflow 的 permissions、jobs.evidence.if、五處 uses | 符合 |
| 10 必要 CI 與 Codex 獨審 | 候選 B 的快檢與審查紀錄 | 未完成。取件索引記 A 的快檢 run 52476443804 成功，不能代替 B |

本版沒有整體通過結論。receipt.acceptance 與母卡驗收仍為 not_run，正式驗收留在 UX5-DELIVERY、UX5-RESEARCH、UX5-SUBSCRIPTION。

### 收證紀錄

以下三個區塊屬於 91660dd5，由原件以 record 重算，摘要與該次工作日誌相同。

<!-- evidence chrome f83e9f06f011e18def9b2230476a0cd6c9f22dcc89f911f49577cb7653e67f94 -->
#### chrome

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `91660dd5d60fe54338d0056de66ecda85cc611a1` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52476443785` |
| attempt | `1` |
| 收據 SHA-256 | `0eb7d47a14d22fa94c83d0118a7342dab81d7627db34be84c658a02fec589161` |
| collect 退出碼 | `1` |
| 其他問題 | `-` |

| 組別 | 退出碼 | 總數 | 實跑 | 通過 | 失敗 | 錯誤 | 略過 | 未執行 |
|---|---|---|---|---|---|---|---|---|
| `delivery` | 1 | 1 | 1 | 0 | 1 | 0 | 0 | 0 |
| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |

| 項目 | 結果 | 停止位置 | 歸因 | 接回 |
|---|---|---|---|---|
| `browser:S08.1-全部成功` | passed | - | - | - |
| `browser:S08.1-部分未知` | passed | - | - | - |
| `browser:S08.1-部分未知-舊版重讀` | passed | - | - | - |
| `browser:S08.1-權益不符` | passed | - | - | - |
| `browser:S08.1-權益不符-檢查時點` | not_run | - | 缺入口或資料 | UX5-DELIVERY |
| `browser:S08.1-報告連結不可讀` | passed | - | - | - |
| `browser:S08.2-修訂待簽` | not_run | - | 缺入口或資料 | UX5-RESEARCH 簽署接回、UX5-DELIVERY 停止待送 |
| `browser:S08.2-修訂待簽-無更正權` | passed | - | - | - |
| `browser:S08.2-修訂待簽-無讀取權` | passed | - | - | - |
| `browser:S08.2-撤回完成` | passed | - | - | - |
| `browser:S08.2-通知部分失敗` | passed | - | - | - |
| `browser:S08.2-舊連結權益不足` | not_run | - | 缺入口或資料 | UX5-DELIVERY |
| `delivery:tests\\delivery.mjs` | failed | delivery.mjs:64 | 缺入口或資料 | UX5-DELIVERY 更新既有測試樣本 |

| 版面樣本 | 欄位 | 內容寬 px | 可視寬 px | 右移後 px | 理由欄 | 可查詢 |
|---|---|---|---|---|---|---|
| `UAT 未提供` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `short` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `long` | 原樣 | 1388 | 1122 | 40 | 無 | 無 |
| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `UAT 未提供` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `short` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `long` | 補齊 | 1391 | 1122 | 40 | 有 | 有 |
| `delivery.mjs` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |

<!-- /evidence chrome -->

<!-- evidence msedge d61824ce7a4d7e8b8d6ca22b0780574445cf0e61c7b8b9909efda809599a1e43 -->
#### msedge

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `91660dd5d60fe54338d0056de66ecda85cc611a1` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52476443785` |
| attempt | `1` |
| 收據 SHA-256 | `185d7d7e267c8a3772ff7b80eada47ef35af717c6e8691e62c115196b894e887` |
| collect 退出碼 | `1` |
| 其他問題 | `-` |

| 組別 | 退出碼 | 總數 | 實跑 | 通過 | 失敗 | 錯誤 | 略過 | 未執行 |
|---|---|---|---|---|---|---|---|---|
| `delivery` | 1 | 1 | 1 | 0 | 1 | 0 | 0 | 0 |
| `layout` | 1 | 3 | 3 | 0 | 0 | 3 | 0 | 0 |
| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |

| 項目 | 結果 | 停止位置 | 歸因 | 接回 |
|---|---|---|---|---|
| `browser:S08.1-全部成功` | passed | - | - | - |
| `browser:S08.1-部分未知` | passed | - | - | - |
| `browser:S08.1-部分未知-舊版重讀` | passed | - | - | - |
| `browser:S08.1-權益不符` | passed | - | - | - |
| `browser:S08.1-權益不符-檢查時點` | not_run | - | 缺入口或資料 | UX5-DELIVERY |
| `browser:S08.1-報告連結不可讀` | passed | - | - | - |
| `browser:S08.2-修訂待簽` | not_run | - | 缺入口或資料 | UX5-RESEARCH 簽署接回、UX5-DELIVERY 停止待送 |
| `browser:S08.2-修訂待簽-無更正權` | passed | - | - | - |
| `browser:S08.2-修訂待簽-無讀取權` | passed | - | - | - |
| `browser:S08.2-撤回完成` | passed | - | - | - |
| `browser:S08.2-通知部分失敗` | passed | - | - | - |
| `browser:S08.2-舊連結權益不足` | not_run | - | 缺入口或資料 | UX5-DELIVERY |
| `delivery:tests\\delivery.mjs` | failed | delivery.mjs:64 | 缺入口或資料 | UX5-DELIVERY 更新既有測試樣本 |
| `layout:Edge 1440×900 UAT 未提供 keeps labels readable, scroll local and restores row focus` | error | delivery-monitor-layout.mjs:124 | 缺入口或資料 | UX5-DELIVERY 更新既有測試樣本 |
| `layout:Edge 1440×900 short keeps labels readable, scroll local and restores row focus` | error | delivery-monitor-layout.mjs:124 | 缺入口或資料 | UX5-DELIVERY 更新既有測試樣本 |
| `layout:Edge 1440×900 long keeps labels readable, scroll local and restores row focus` | error | delivery-monitor-layout.mjs:161 | 缺入口或資料 | UX5-DELIVERY 更新既有測試樣本 |

| 版面樣本 | 欄位 | 內容寬 px | 可視寬 px | 右移後 px | 理由欄 | 可查詢 |
|---|---|---|---|---|---|---|
| `UAT 未提供` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `short` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `long` | 原樣 | 1387 | 1122 | 40 | 無 | 無 |
| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `UAT 未提供` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `short` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `long` | 補齊 | 1384 | 1122 | 40 | 有 | 有 |
| `delivery.mjs` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |

<!-- /evidence msedge -->

<!-- evidence linux faca997ad808ee746840639855d8f24ab6874b14f9f929f21a62df82d8ecdf99 -->
#### linux

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `91660dd5d60fe54338d0056de66ecda85cc611a1` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52476443785` |
| attempt | `1` |
| 收據 SHA-256 | `817538712171fd1e7a0fea14d5ce645722445579f7f3d7ed2af348026eb62406` |
| collect 退出碼 | `1` |
| 其他問題 | `-` |

| 組別 | 退出碼 | 總數 | 實跑 | 通過 | 失敗 | 錯誤 | 略過 | 未執行 |
|---|---|---|---|---|---|---|---|---|
| `pg16` | 0 | - | - | - | - | - | - | - |
| `M08` | 0 | 240 | 240 | 240 | 0 | 0 | 0 | 0 |
| `M08:pg` | 0 | 55 | 55 | 55 | 0 | 0 | 0 | 0 |
| `M09` | 0 | 419 | 419 | 419 | 0 | 0 | 0 | 0 |
| `M09:pg` | 0 | 162 | 162 | 162 | 0 | 0 | 0 | 0 |
| `gaps` | 1 | 11 | 11 | 5 | 6 | 0 | 0 | 0 |
| `restore` | 0 | 4 | 4 | 4 | 0 | 0 | 0 | 0 |
| `dom` | 0 | 59 | 59 | 59 | 0 | 0 | 0 | 0 |

| 項目 | 結果 | 停止位置 | 歸因 | 接回 |
|---|---|---|---|---|
| `UX5-UC-08-A-N01` | passed | - | - | - |
| `UX5-UC-08-A-E01` | passed | - | - | - |
| `UX5-UC-08-A-E02` | passed | - | - | - |
| `UX5-UC-08-B-N01` | passed | - | - | - |
| `UX5-UC-08-B-E01` | passed | - | - | - |
| `UX5-UC-08-B-E02` | passed | - | - | - |
| `UX5-UC-08-C-N01` | passed | - | - | - |
| `UX5-UC-08-C-E01` | passed | - | - | - |
| `UX5-UC-08-C-E02` | passed | - | - | - |
| `UX5-UC-08-C-E03` | passed | - | - | - |
| `UX5-UC-08-D-N01` | passed | - | - | - |
| `UX5-UC-08-D-E01` | passed | - | - | - |
| `UX5-UC-08-D-E02` | passed | - | - | - |
| `G1` | failed | test_gaps.py:43 (test line 43, call) | 缺入口或資料 | UX5-RESEARCH |
| `G2` | failed | test_gaps.py:53 (test line 53, call) | 缺入口或資料 | UX5-DELIVERY 接 CRM 指派與採納來源 |
| `G3` | failed | test_gaps.py:62 (test line 62, call) | 缺入口或資料 | UX5-DELIVERY 接主管授權來源 |
| `G4A` | failed | test_gaps.py:78 (test line 78, call) | 缺入口或資料 | UX5-SUBSCRIPTION |
| `G4B` | passed | - | - | - |
| `G4C` | passed | - | - | - |
| `G5` | passed | - | - | - |
| `G6` | passed | - | - | - |
| `G7` | passed | - | - | - |
| `G8` | failed | test_gaps.py:202 (test line 202, call) | 產品斷言失敗 | UX5-DELIVERY 會員錯誤契約 |
| `G9` | failed | test_gaps.py:212 (test line 212, call) | 缺入口或資料 | UX5-DELIVERY 等具名歷史閱讀政策 |
| `G18` | passed | - | - | - |

<!-- /evidence linux -->
