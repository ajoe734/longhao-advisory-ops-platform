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

通過與否只看逐項表。退出碼不是 0 的組別必有自己的紅列（`job_items`），案例與變體的名單由 FIXED 摘要固定，因此沒有第二份問題清單，stderr 只印不可信的原因。PostgreSQL 不是 16 的原件一律不可信。

離線讀取用 Python 3.12、Node 22.23.5。單元測試另需本庫 git 可讀固定版物件。verify 不啟動瀏覽器、資料庫或服務。更換版本須更新固定值、探針摘要與案例基線並整輪重取。重新執行時選全部工作。摘要可發現原件變更，無法代替 Actions 來源及獨審。任何必要組別失敗、缺漏、略過、零樣本或混輪均拒絕通過。先看各組原始 log，即使安裝或啟動失敗也保留已產生檔案。

## 兩段提交

1. 收證提交 A 含工具變更，三個平台各跑一輪。有失敗時工作保持紅燈並上傳全部原件。collect 在日誌與 step summary 印出該平台的紀錄區塊，內容為雙 SHA、run、attempt、收據 SHA-256、各組實跑與略過數、逐項狀態，Linux 另有 M08、M09 的送查合計，瀏覽器另有版面量測。
2. 紀錄提交 B 只改本檔，把同一輪三個區塊原樣貼到檔末「收證紀錄」。三個平台各自以 `run_delivery.py check-skip` 判斷是否略過重複收證。

下列條件全部成立才略過，否則重新收證：

- 事件是 pull_request，checkout 有完整歷史，HEAD 就是 PR head。
- PR head 的本檔恰有三個平台各一個區塊，同 A、同 run、同 attempt，產品 SHA 是固定值，區塊摘要相符。
- 區塊只有固定欄位，沒有自由文字欄。內容須自洽：必要列齊全，每組的 failed、error、skipped、not_run 各自等於組內明細，A-E02 與 G18 依 error、failed、skipped 的先後由剩下的次數得出，停止位置要符合該結果。全綠組的送查合計須等於固定測試的合計。退出碼與紅列互相吻合，collect 退出碼是 0 或 1。退出 2 的原件不可信，不得當作紀錄。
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
| 判斷 | 收集規則每階段必拍頁頂，讀取規則卻要求整輪摘要唯一，兩者矛盾。依據是 delivery.mjs `capture` 與產品版面（明細在表格下方），以及 run 52412804503 原件中「全部成功」清單三句都在頁頂一張內。這是當時的推定，其後 fe7ce587 的原件證實同一頁頂會在後一階段重現 |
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

「尚未證明」是該次修改當時的狀態，後續核對見「歷次收證」。產品仍固定在 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。產品失敗、三個缺入口的 not_run 及母卡驗收都保留。474d7603 的紀錄不得當作修正後的證據。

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

本機結果（Node 22.23.5、Python 3.12.3）：Node 15 項、Python 38 項全過，略過 0。以固定產品實跑 UC-08 十四個測試（退出 0）、G 探針十一項（五過六敗）與 G18 四項（退出 0）共三輪，二十九列步驟全部相符，六條歸因不變。run 52445763568 的 Linux 原件補上 facts 後，同樣二十九列也相符。jsdom 掛載固定版 App 走完十二個畫面項目，九項通過、三項 not_run。jsdom 不是瀏覽器證據。M08、M09 整組、PG16、Chrome、Edge 與版面只能由代管收證證明，本次修正後的代管原件見「歷次收證」。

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

### 第四次盤點

舊版是 `c217952cc9eb9be6572b2200fe653a539d8485cb`，這次由負責人在送審前自行盤點六檔，產品版不變。探針把 test_receipt.linux_round 綠樣本改一處再 seal，呼叫 judge、record 與 read_record，兩版各跑一次，未改動的對照組結果相同（judge 0，紀錄接受）。

| 項目 | 反例 | 舊版結果 | 修正版結果 | 修正與回歸 |
|---|---|---|---|---|
| PG 版本 | pg16.log 改為 PostgreSQL 17.2、15.9 或空白，退出碼仍為 0 | 三種 judge 都為 1，紀錄仍可用來略過收證 | 三種都為 2，沒有區塊 | `validate_linux` 直接拒絕。`test_only_postgres_16_is_evidence` |
| 紀錄的自由文字 | 「其他問題」欄填 PG16 或任意文字 | 都接受 | 沒有這一欄，多出即拒 | 欄位刪除。`test_edited_records_are_refused` |
| 重複的判斷 | 一個紅列 | 逐項表之外另印組退出碼與計數，同一件事列三次 | 只有逐項表 | 移除 `verify` 另行累積的問題清單、`record` 扣除重複字串的步驟、組計數與變體的第二次核對、瀏覽器列名與紅列的第二次比對、送查執行緒的第二次核對。`test_the_rows_alone_say_whether_a_lane_passed` 驗證收集失敗、組別被終止與沒有 PG16 時仍為 1，且紀錄不可用來略過 |

列名仍由 delivery.mjs `validate` 與 `test_browser_rows_are_those_of_the_collector` 核對，執行緒由 `check_traffic` 核對。M08、M09 不依賴 TRAFFIC 表的送查規則是獨立依據，保留。

本機結果（Node 22.23.5、Python 3.12.3）：Node 16 項、Python 47 項全過，略過 0。delivery.mjs 與 workflow 未改。另以 run 52476443785 的 Chrome、Edge 原件副本由修正版讀取：未改動的退出 1，錯 attempt、錯 run、錯工具 SHA、互換平台，以及重算摘要後的 tenant_id 或 entitlement_id 末位改一字、缺列、重複列、空樣本、錯圖片摘要、混輪列、刪送後 GET、刪文字、not_run 改 passed，兩台各 14 種都退出 2。該輪 Linux 原件沒有 `traffic`，不能由目前工具讀取。run 52527874240 日誌內三個區塊的摘要都成立，去掉「其他問題」欄後內容自洽，但日誌不能證明原件完整。這些都不是目前工具的代管證據。

### 歷次收證

下列各輪的工具都已被取代，不得當作目前工具的證據。產品版相同。Linux 每輪都是 G1、G2、G3、G4A、G8、G9 未過。瀏覽器有完整收證的 fe7ce587、91660dd5、c217952c 三輪，兩台 delivery.mjs:64、Edge layout 三項與三項 not_run 都相同。逐張看圖、F1–F8 對照、十項驗收與當時的紀錄區塊，用 `git show <保存於>:tools/ux5-delivery-windows/README.md` 讀取。

| 工具 A | run（attempt 1） | collect | 原件（Linux、Chrome、Edge） | 核對 | 保存於 |
|---|---|---|---|---|---|
| `0e9f5b437bee63a2b753072e51979190f2e07f1d` | 52412804503 | 三台失敗 | 18100341140、18097724037、18098802691 | 首輪獨審退修，當時記為 passed 的八個畫面狀態不得沿用 | `9bd6a314107a96f34de08cd1bb1947e2fffb1935` |
| `fe7ce58706b03f3d710996500fb73fc6d680c662` | 52445763568 | 1、1、1 | 18113951278、18113441121、18113152247 | ZIP 摘要相符，76 張圖逐張看過。第二輪獨審退修 | `29aeab36bffabaaccb092d6e94eb9eff77a7d6a1` |
| `91660dd5d60fe54338d0056de66ecda85cc611a1` | 52476443785 | 1、1、1 | 18124869737、18125812450、18125179820 | ZIP 摘要相符，77 張圖逐張看過，獨審另看一次。第三輪獨審退修 | `c568b387fa354dc1103f0ea5177a8bc85da1218d` |
| `8a08601be431f7fe0435d24fb4c742ef704bdd12` | 52525464866 | 1、2、2 | 18147860302、18146856969、18146034103 | Chrome、Edge 收證中斷，見「8a08601b 首次收證中斷」 | 無紀錄區塊 |
| `c217952cc9eb9be6572b2200fe653a539d8485cb` | 52527874240 | 1、1、1 | 18147079971、18147987075、18147338005 | 只讀過三份工作日誌：離線測試 Node 16、Python 45 全過，M08 240（PG16 55）、M09 419（PG16 162）未觀測 0。ZIP 沒有取回，沒有 verify、沒有看圖。由「第四次盤點」的修正取代 | 無紀錄區塊 |

### 收證紀錄

目前工具的整輪收證尚未完成。三個平台的區塊由紀錄提交 B 貼在這裡，沒有完整區塊時每次都會重新收證。
