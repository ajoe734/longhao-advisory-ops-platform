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

離線讀取用 Python 3.12、Node 22.23.5。行號由 Python 3.12 編譯固定版測試得出，其他版本直接拒絕。單元測試另需本庫 git 可讀固定版物件。verify 不啟動瀏覽器、資料庫或服務。更換版本須更新固定值、探針摘要與案例基線並整輪重取。重新執行時選全部工作。摘要可發現原件變更，無法代替 Actions 來源及獨審。任何必要組別失敗、缺漏、略過、零樣本或混輪均拒絕通過。先看各組原始 log，即使安裝或啟動失敗也保留已產生檔案。

## 兩段提交

1. 收證提交 A 含工具變更，三個平台各跑一輪。有失敗時工作保持紅燈並上傳全部原件。collect 在日誌與 step summary 印出該平台的紀錄區塊，內容為雙 SHA、run、attempt、收據 SHA-256、各組實跑與略過數、逐項狀態，Linux 另有 M08、M09 的送查合計，瀏覽器另有版面量測。
2. 紀錄提交 B 只改本檔，把同一輪三個區塊原樣貼到檔末「收證紀錄」。三個平台各自以 `run_delivery.py check-skip` 判斷是否略過重複收證。

下列條件全部成立才略過，否則重新收證：

- 事件是 pull_request，checkout 有完整歷史，HEAD 就是 PR head。
- PR head 的本檔恰有三個平台各一個區塊，同 A、同 run、同 attempt，產品 SHA 是固定值，區塊摘要相符。
- 區塊只有固定欄位，沒有自由文字欄。內容須自洽：必要列齊全，每組的 failed、error、skipped、not_run 各自等於組內明細，A-E02 與 G18 依 error、failed、skipped 的先後由剩下的次數得出，停止位置要符合該結果（failed 列須落在對應測試檔與同一個 test line，或 `mock.py`、`raises.py`、`outcomes.py`、`python_api.py`）。Linux 只列必要案例與未過的 M08、M09、DOM 測試，其他列名一律拒絕，且非必要案例的短摘要須屬於固定名單 `NAMES`（含 `pg:` 前綴）。實跑數須與停止階段及多變體上下限相符（`check_ran`，含扣除 PG 後的剩餘模組）：停在 call 或 teardown 算有跑，停在 setup 不算。瀏覽器已啟動時只有三個缺入口的狀態可以是 not_run，未啟動的一輪退出 2，沒有區塊。全綠組的送查與子行程合計須等於固定測試的合計，有紅列時不得少於其餘綠列的合計，也不得高於固定測試上限。退出碼與紅列互相吻合，collect 退出碼是 0 或 1。退出 2 的原件不可信，不得當作紀錄。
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

送出次數、階段順序、按鈕狀態與檔案摘要照舊逐張核對。每張圖在收集時另以 `taken` 綁定輪次、瀏覽器、版本、列名稱、紀錄 ID、檔名、階段與摘要，離線核對逐張比對。`browser.log` 終值在 `red` 旁另記全部 `taken` 的摘要（`pictures`），`verify` 一併比對兩者，且頁面文字中的 UUID 須屬於該列自己的紀錄或命令鍵。Python 端沒有另一套圖片規則，verify 一律呼叫 delivery.mjs 讀取器，再比對紅列與 `pictures`。

## 逐項核對

| 核對項目 | 實際入口與原件 | 判讀 |
|---|---|---|
| UC-08 A 3、B 3、C 4、D 3 案 | DEV-15 的 test_ux5_delivery_subflow_behavior.py。Linux receipt.report.matrix 依 node 連到 M09.json 的 phases、lines、requests 與 effects，M09.log 保留斷言失敗位置 | A-E02 兩種原因都要跑。每案的請求、身分、白名單查詢條件、原鍵、If-Match、重播標記、狀態、結果碼、回傳紀錄的 ID、版本、會員與發布，以及各鍵的送查，須與 run_delivery.py 的 STEPS 依序逐步相符，測試本文每個敘述都要依序有執行紀錄，見「成功條件與停止位置」。行號以產品 SHA 的測試原文為準。缺步驟的綠色案例改記 error。coverage 分列對應畫面、探針及正式來源缺件 |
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

### 成功條件與停止位置

STEPS 與 PROBES 記的是固定產品實際的回應，只用來解釋已知的紅列，不能證明綠列。綠列另有獨立依據：

- 斷言重算（`replay`、`check_answers`）：讀取器從摘要已核對的測試原文取出敘述，把測試自己發出的請求換成紀錄中的回應，重新計算每個只依賴這些回應的斷言。已走過的斷言必須成立，停下的那個必須不成立，否則原件不可信。六個探針 G1、G2、G3、G4A、G8、G9 若要算通過，回應須滿足 :43、:53 與 :54、:62、:78、:202、:212。`check_answers` 另逐筆核對每次 `/api/v1/member/reports/:id/access` 回傳的 `report_version_id` 與請求路徑相同、`content_sha256` 與 M07 簽署版本（`contents` 及 `locals`）一致、`audit_access_id` 不重複，4xx／5xx 拒絕回應不帶受保護欄位，且本人 feed、publications 與 deliveries 的版本對齊（`download_url` 仍不保存）。
- 為此 observer 多留斷言會讀的欄位：allowed_actions、各時間、錯誤碼、次數、受眾類別、回執狀態、receipt_id，以及名稱含 adoption 的欄位（只記名稱）。download_url 是簽章網址，不留，該斷言仍以 pytest 結果為準。G4B 的動作不在任何回應裡，由 observer 直接讀測試的 `actions`；已簽版本、已發布資訊、會員 ID 與訊息鍵亦由 `locals` 保存以供重算比對。稽核紀錄、Mock 次數等不在回應內的斷言仍由行號、送查與 pytest 結果核對。
- 行號（`walk`）：以 Python 編譯同一份原文得到每個敘述有程式碼的行，依變體參數決定 if 走哪一支，核對先後、迴圈次數與 with 的返回。每筆請求與送查的行號也要落在這個順序裡。同一個 assert 或三元式內部的行序不比對，因為 pytest 會改寫斷言。G18 的 wrong_key 與 wrong_reference 走同樣的行，由送查的回覆區分。
- 紅列（`check_stop`、`check_asked_before`）：停止前已完成的敘述，其請求、送查與原件角色（完整 provider key、原件 ID、每鍵次數與順序，含拒絕與重播）都要在。停止後的一律不要求；被停止斷言本身判讀的回應不拿來否決合法紅列。已知紅列的行號與訊息相符時，整段紀錄也須與 STEPS 相符。M08、M09 一般測試沒有逐行紀錄，以 TRAFFIC 中行號在停止之前的送查（每鍵次數與順序）核對。
- 階段（`check_phases`、`check_log`）：每個失敗階段恰有一筆錯誤，通過的階段沒有。duration 只在 call 執行過時存在。pytest 日誌的逐列結果、FAILURES、摘要列、訊息、停止位置與最後合計都須與 JSON 相同；非 0／1 退出碼仍須核對日誌結尾合計與 `BROKEN_OFF` 標記，禁止完整日誌配缺檔或矛盾退出碼。
- 有檔必驗（`check_files`）：結果檔存在就逐列核對，且須帶整數退出碼。沒有檔案的中止，日誌結尾要有收證器寫下的逾時或啟動錯誤。前置步驟 `linux-install.log` 與 `build.log` 須存在且帶 `bind` 寫下的同輪首行與結束標記，不得混入別輪或缺少。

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

### 第四輪獨審退修

舊版是候選 `4687d60c75dda36f80e4540f1ab3514edc1b0a2a`，工具 A 為 `cbeeefa6ddf8af22b46d00fa5a48dcb17955d5b0`，產品版不變。退修 F4–F8 由 Codex 提出。反例都在 run 52540138858 的 Linux 原件副本上各改一處，除註明外以工具自己的 build_report 與 inventory 重算 report、files，再呼叫 judge、record 與 read_record，兩版跑同一支腳本。第 5 項改 B 的區塊並重算該區摘要，只替換 git show 的回傳，呼叫 skip_decision。原件未改。

舊原件沒有新 observer 才留的欄位，修正版不能直接讀。給修正版的副本補上這些欄位，值取自本機在同一產品版重跑的 29 個受觀測測試（G1–G9 為 6 failed、5 passed，G18 四項與 UC-08 十四項全過，沒有啟動服務、瀏覽器或 PostgreSQL），並逐筆核對請求的行號、方法與狀態碼相同。這只證明讀取規則，不是目前工具的代管證據。未改動的對照組兩版都是 judge 1、六個已知紅列、紀錄可用。

| 項目 | 反例 | 舊版結果 | 修正版結果 | 修正與回歸 |
|---|---|---|---|---|
| 1 F4／F5 綠列矛盾 | 只把 G1 的 call 與進度行改 passed。六個探針全改、G2 補 54、退出碼改 0、日誌仍以 6 failed 結尾。再清 errors 並把結尾改成 11 passed | 1（G1 passed）、0、0，紀錄都接受 | 都為 2 | `replay`、`check_phases`、`check_log`。`test_a_probe_is_green_only_where_its_assertion_holds`、`test_the_answers_bear_the_assertions_of_every_case`、`test_the_log_has_to_end_as_its_rows_do` |
| 1 綠對照的來源 | test_receipt.py 的綠樣本由 STEPS 產生 | 六個探針帶著 403 也算綠 | 行號取自該輪原件，探針的綠樣本依斷言另寫，另有六個已知紅列的可信對照 | `LINES`、`FIXED_ANSWERS`、`test_the_red_round_of_the_pinned_product` |
| 2 F4 分支與行序 | G18 wrong_reference 刪 67，或刪 66–72，或對調 52 與 53。A-E02 profile_changed 換成 consent_withdrawn 的行號 | 都為 1，紀錄接受 | 都為 2 | `walk`。`test_the_recorded_lines_are_those_of_one_run` 對 29 個受觀測測試逐行刪除、對調敘述，`test_the_branch_belongs_to_the_variant` 涵蓋兩個 A-E02 與四個 G18 |
| 3 F5 有檔矛盾 | M09 兩個退出碼改 null，B-N01 的 run 改 7，或換入 run 52476443785 的同名列。M08 兩個退出碼改 null 並刪一筆 PG 列 | 都為 1 | 都為 2，沒有區塊 | `validate_linux`、`UNENDED`。`test_a_stopped_group_is_no_group_with_a_file` 含逾時與啟動失敗仍為 1 的對照 |
| 4 已走完的前段 | G1 清空 requests、effects、traffic，或只清後兩者。B-N01 仍 passed 但多一筆 :642 錯誤。M08 的 PG 列刪 duration。receipt 改 source=real、missing=[] | 都為 1 | 都為 2 | `check_stop`、`check_asked_before`、`check_phases`、`CLAIMS`。`test_a_stopped_test_has_done_what_lies_before` 含合法早停的對照，`test_phases_errors_and_durations_belong_together`、`test_a_receipt_says_what_it_is` |
| 5 F8 紀錄狀態 | 增列 pg16:postgres。gaps 實跑改 10 而 G1 為 call 階段的 error。Chrome 全部成功改 not_run | 重算摘要後三種都可略過 | 三種都重新收證 | `check_names`、`check_ran`、`read_record`。`test_only_rows_and_states_that_a_round_can_have` |

仍為 1 的兩種情形是刻意保留：綠列的步驟或送查與固定產品不符時記 error，未觀測的 `traffic` 也是。這些列沒有停止位置，區塊不可用來略過收證。

本機結果（Node 22.23.5、Python 3.12.3）：Node 16 項、Python 58 項全過，略過 0。delivery.mjs、test_delivery.mjs 與 workflow 未改。修正版讀 run 52540138858 的 Chrome、Edge 原件都是 1，重算的區塊與當時檔末逐字相同。以目前工具的代管原件重跑這些反例，結果見「b5a2878c 收證與核對」。

### 第五輪獨審退修

舊版是候選 `bb5d27d996e362d3f8ff9deef03bbabb6873948d`，工具 A 為 `b5a2878ca432a6b5935c30fe00f084fa60e83e72`，產品版不變（`b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`）。退修 5 項由 Codex 提出。以下第 1–4 項由同一支 `round5.py` 對舊版（讀 run 52572829126 原件副本）與修正版（讀補齊新欄位格式與本機記憶體 UC-08／gaps／restore 列的副本，**僅驗證讀取規則，不是新的代管收證證據**）各跑一次；第 5 項以 `skip_decision` 在記憶體修改 `bb5d27d9` 的 README 區塊並重算摘要（僅替換 `git show` 與 `rev-parse HEAD` 的回傳）對照舊版與修正版。

| 項目 | 反例 | 舊版結果（`bb5d27d9`） | 修正版結果 | 正常對照 | 修正與回歸 |
|---|---|---|---|---|---|
| 1 F3／F5／F6 截圖歸屬 | Chrome 與 Edge 的部分未知首圖、全部成功圖 1／2 改用舊輪、他瀏覽器或本輪他列的圖片與摘要（整筆、`digest`、`taken.digest`、`bytes`） | 18／22 不符（其餘 4 項僅改 bytes 原先已拒），仍 judge 1、record 0、可解析 | 全數退出 2、無區塊，保留原 PNG | 合法 `same` 與空 `visible` 圖仍可讀、judge 1 | `delivery.mjs` 每張圖收集時寫入 `taken`（輪次、瀏覽器、版本、列、ID、檔名、階段、摘要），`browser.log` 終值加 `pictures` 並核對頁面 UUID。`a picture is one of its own round, browser, record and phase`、`the reader ends with 1 only beside its list of red rows` |
| 2 F4／F5 回應版本與拒絕欄位 | D-N01 `:1075` 換成舊輪摘要或 A-N01 `:366` 回應、各 access 路徑單換版本或摘要、D-E02 `:1135`／`:1143` 的 403 加受保護欄位、`:1154`／A-E01 `:409` 清空 `report_version_ids` | 37／37 不符，仍 judge 1、record 0、可解析 | 全數退出 2、無區塊 | 未改動原件及合法 403 停點（回應即停點原因）仍可讀 | observer 記錄 `contents`、`locals`、`receipt_id`，`check_answers` 與 `replay` 核對版本、同版摘要、唯一 `audit_access_id`、拒絕無受保護欄與 feed／publication／delivery 版本一致（不存 `download_url`）。`test_an_answer_is_about_the_version_that_was_asked_for` |
| 3 F4／F6 紅列已完成前段 | B-N01 合法早停於 `:555` 後刪已送達者送出、只留首送首查、`facts` 改 `[]`、交換鍵或改 ID、逐一刪 12 筆送查之一、多送一次 | 18／18 不符，仍 judge 1、record 0、可解析 | 全數退出 2、無區塊 | B-N01 早停於 `:555` 且前段完整（含停點清單狀態不同）仍 judge 1、`failed`、record 0 | `check_stop`、`check_asked_before`、`borne` 核對已完成前段之完整鍵、原件 ID、每鍵次數與順序（含拒絕與重播），不要求後續步驟。`test_a_stopped_case_keeps_what_it_sent_before`、`test_a_stopped_module_test_keeps_what_it_asked_before` |
| 4 F5 非 0／1 日誌與前置日誌 | 移除 `M09.json` 並把 `jobs.M09.exit` 改 2／3／4／5／-9／`None` 而日誌仍 419 passed；`gaps` 雙退出碼改 2（原日誌或改 `11 passed` 或中斷）；缺 `build.log`／`linux-install.log` 或混入舊輪；`dom`／`pg16` 退出 `None` 而日誌完整 | 14／17 不符（其餘 3 項原先已拒） | 全數退出 2、無區塊 | M09 逾時無檔、未啟動無檔、中途遭 kill：judge 1、`not_run`、區塊不可略過 | `check_log` 對非 0／1 退出碼仍驗結尾合計與 `BROKEN_OFF`；workflow 以 `run_delivery.py bind` 綁定 `linux-install.log` 與 `build.log`，`check_files` 驗存在、首行身分與結束標記。`test_a_whole_log_has_its_results_and_ended_as_they_say`、`test_the_first_line_of_a_step_binds_it` |
| 5 F8 紀錄階段上下限、列名與子行程 | `restore` `1/4/2/2/0/2/0/0`＋G18 call error；`restore` `1/4/4/2/1/1/0/0`＋G18 setup error；`M09` `1/419/417/417/0/2/0/0`（`M09:pg` 退出 1）＋A-E02 call error；`dom` 虛構 `dom:never-run`；`M08`／`M08:pg` 虛構 `test_missing`；`M09` 子行程 `12→5000`；`G8` 失敗位置改 `other.py:99` | 7 個反例皆 `skip=True` | 7 個反例皆 `skip=False` | 未改動 B、`restore` `1/4/3/2/0/2/0/0`＋G18 call error、`M09` `1/419/418/417/0/2/0/0`＋A-E02 call error 皆 `skip=True` | `NAMES` 摘要表固定 `M08`／`M09`／`dom` 列名，`check_ran` 收緊多變體階段上下限並驗扣除 PG 後的模組，`check_place` 核對 failed 檔案與 test line（或 `CLAIMING`），`check_asked` 核對子行程上限。`test_a_record_names_pinned_cases_and_counts_what_their_stops_allow`、`test_the_short_names_are_those_of_the_pinned_cases` |

本機回歸與探針（Node 22.23.5、Python 3.12.3，產品版不變，未啟動服務、瀏覽器或 PostgreSQL）：

- `node --check tools/ux5-delivery-windows/delivery.mjs`、`git diff --check 640649903569935fa3451967f363dddb0c3f2010..HEAD`、`python3 -B scripts/validate_docs.py` 均通過（退出 0）。
- `node --test --test-reporter=spec tools/ux5-delivery-windows/test_delivery.mjs`：17 項全過，略過 0。
- `python3 -B -m unittest -v test_receipt`：66 項全過，略過 0。
- `round5.py`：舊版 `bb5d27d9` 為 102 項 87 不符預期（第 1 項 18/22、第 2 項 37/37、第 3 項 18/18、第 4 項 14/17；對照與相鄰正例 0）；修正版為 102 項 0 不符預期（退出 0）。
- `round4.py`：40 項 0 不符預期（退出 0）。
- `f8.py`：7 項 0 不符預期（退出 0）；上述第 5 項 F8 專項探針 10 項（對照 1、反例 7、相鄰正例 2）全數符合預期。
- `all6.py`：235 項中 233 項符合預期；其餘 2 項為 `collect_round` 與 `record` 的兩行收據摘要差異檢查回傳 0 行差異（本機 Linux 重寫的副本同為 LF，兩邊位元組完全相同，而非代管 Windows 原件的 CRLF／LF 差異）。
- `stops.py`、`unread.py` 均退出 0。

本輪修正後的整輪代管原件、雙瀏覽器逐張看圖與反例重跑見下方「ba48c4d6 收證與核對」。

### 歷次收證

下列各輪的工具都已被取代，不得當作目前工具的證據。產品版相同。Linux 每輪都是 G1、G2、G3、G4A、G8、G9 未過。瀏覽器有完整收證的 fe7ce587、91660dd5、c217952c、cbeeefa6 四輪，兩台 delivery.mjs:64、Edge layout 三項與三項 not_run 都相同。逐張看圖、F1–F8 對照、十項驗收與當時的紀錄區塊，用 `git show <保存於>:tools/ux5-delivery-windows/README.md` 讀取。

| 工具 A | run（attempt 1） | collect | 原件（Linux、Chrome、Edge） | 核對 | 保存於 |
|---|---|---|---|---|---|
| `0e9f5b437bee63a2b753072e51979190f2e07f1d` | 52412804503 | 三台失敗 | 18100341140、18097724037、18098802691 | 首輪獨審退修，當時記為 passed 的八個畫面狀態不得沿用 | `9bd6a314107a96f34de08cd1bb1947e2fffb1935` |
| `fe7ce58706b03f3d710996500fb73fc6d680c662` | 52445763568 | 1、1、1 | 18113951278、18113441121、18113152247 | ZIP 摘要相符，76 張圖逐張看過。第二輪獨審退修 | `29aeab36bffabaaccb092d6e94eb9eff77a7d6a1` |
| `91660dd5d60fe54338d0056de66ecda85cc611a1` | 52476443785 | 1、1、1 | 18124869737、18125812450、18125179820 | ZIP 摘要相符，77 張圖逐張看過，獨審另看一次。第三輪獨審退修 | `c568b387fa354dc1103f0ea5177a8bc85da1218d` |
| `8a08601be431f7fe0435d24fb4c742ef704bdd12` | 52525464866 | 1、2、2 | 18147860302、18146856969、18146034103 | Chrome、Edge 收證中斷，見「8a08601b 首次收證中斷」 | 無紀錄區塊 |
| `c217952cc9eb9be6572b2200fe653a539d8485cb` | 52527874240 | 1、1、1 | 18147079971、18147987075、18147338005 | 只讀過三份工作日誌：離線測試 Node 16、Python 45 全過，M08 240（PG16 55）、M09 419（PG16 162）未觀測 0。ZIP 沒有取回，沒有 verify、沒有看圖。由「第四次盤點」的修正取代 | 無紀錄區塊 |
| `cbeeefa6ddf8af22b46d00fa5a48dcb17955d5b0` | 52540138858 | 1、1、1 | 18151488936、18152168979、18152727231 | ZIP 摘要相符，76 張圖逐張看過，235 項反例與界線符合預期。第四輪獨審退修 | `4687d60c75dda36f80e4540f1ab3514edc1b0a2a` |
| `b5a2878ca432a6b5935c30fe00f084fa60e83e72` | 52572829126 | 1、1、1 | 18167142017、18166903271、18165574479 | ZIP 摘要相符，77 張圖逐張看過，第五輪獨審退修 | `bb5d27d996e362d3f8ff9deef03bbabb6873948d` |

### ba48c4d6 收證與核對

工具 A `ba48c4d6012f49b53fb3a22d242ac6320bab4f06`、[run 52628509596](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52628509596) attempt 1，產品 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。這是目前工具的整輪收證。工作日誌顯示三個平台的 collect 都退出 1，沒有退出 2，工作維持紅燈並上傳全部原件。每台離線測試 Node 17 項、Python 66 項全過，略過 0；`linux-install.log`（Linux）與 `build.log`（三平台）皆帶 `bind` 同輪首行與結束標記。

三包原件 ZIP 與三份工作日誌以 `gh api` 直接自 Actions run `52628509596` 取回至 `/tmp/UX5-DELIVERY-DEV-20-52628509596-1/`，沒有重觸發、重跑或修改 workflow。解壓前已核對三包 ZIP 的 `sha256sum` 與 GitHub API `digest` 及各工作日誌的上傳摘要完全相符。

| 平台 | artifact | ZIP SHA-256 | 檔數 |
|---|---|---|---|
| Linux | 18189574185 | `48e98cb5b8d894bbd74aae4101bf482dc6ce342cd7656098f7bc8400df4b81f9` | 17 |
| Chrome | 18189049399 | `98ff00b6881c4f3fbc2e8c3ffa8b566fcacb62b519dd36ef6f104d2f8fd933b0` | 45 |
| Edge | 18190976743 | `496ccb396ef8c7b1d5d303a262dc391581f9e066b5940b3d93fb54d11a4b2f87` | 46 |

離線結果（Python 3.12.3、Node 22.23.5）：

- `verify` 退出 1（stderr 0 位元組），三份原件都可信，逐項表的 54 列都在各自的工作日誌內（缺漏 0）。`record` 退出 0（stderr 0 位元組），三個區塊與各工作日誌逐字相同，原樣貼在檔末。
- 三份收據的工具、產品、run、attempt 一致，before、after 與 identity 相同，`receipt.files` 摘要全部相符。兩份 `browser.log` 終值皆在 `red` 旁附上 `pictures` 摘要（Chrome `9e7952f0ffedefa0e1c2d9a993a2a2151506543885ff79cfa41eb719536e9f2d`、Edge `b41c3312fbd323052818a501840dd9706fb2c8b2b93b8f010a559b36a5f03891`）。
- 由 json 直接重數：M08 240（PG 55）、M09 419（PG 162），全部 passed，送查未觀測 0。`pg16.log` 為 PostgreSQL 16.16（`16.16-1.pgdg24.04+1`）。

#### 結果分列

| 類別 | 項目 |
|---|---|
| 通過 | UC-08 十三案。M08 240（PG16 55）。M09 419（PG16 162）。G4B、G4C、G5、G6、G7、G18。DOM 59。兩瀏覽器各 9 個畫面項目 |
| failed，產品斷言失敗 | G8 |
| failed，缺入口或資料 | G1、G2、G3、G4A、G9。兩台 delivery.mjs:64（既有測試樣本缺欄位） |
| error，既有測試樣本不足 | Edge layout 三項：UAT 未提供與 short 停在 :124，long 停在 :161，都是 TimeoutError |
| not_run，缺正式入口 | S08.1-權益不符-檢查時點、S08.2-修訂待簽、S08.2-舊連結權益不足，兩瀏覽器相同 |
| 略過、收證工具錯誤、未分類 | 無 |

八個專屬狀態中六個通過，修訂待簽與舊連結權益不足是 not_run，合成圖不計通過。接回位置見「失敗歸因與接回」與檔末區塊。

#### 結果未知與送查次數

| 情境 | 原件 | 觀測 |
|---|---|---|
| B-N01 已送達 | M09.json effects、facts | 送 1 次，查 0 次 |
| B-N01 未知 | 同上 | 送 1 次，查 7 次，其中 2 次在其他執行緒。兩次查核 202（:590、:603）的 If-Match 為 `"6"`、`"7"` |
| B-N01 確定失敗 | 同上 | 共送 6 次。重驅 202（:624，If-Match `"1"`）後送第六次，同鍵再送一次（:627，replay `true`）沒有增送 |
| B-N01 拒絕 | M09.json requests | 主管清單（:570）、主管查核（:571）與操作員重驅（:583）各 403 |
| G18 四項 | restore.json | 各送 1 次。原件回覆查 1 次，未知、錯鍵、錯參照各查 2 次 |
| M08、M09 復原回歸 | M08.json、M09.json 的 traffic | 每列都有觀測，合計見檔末 Linux 區塊 |
| 畫面部分未知與舊版重讀 | 兩份 browser.json | 每列先 GET 清單，再 POST 查核一次（202，If-Match `"4"`，帶原鍵，回傳 v5、`attempt_count: 2`），再 GET 清單。重驅 0 次 |

#### 逐張看圖

負責人逐張看過 75 張不重複原圖（共 78 張 PNG：Chrome 159.0.8154.59 有 39 張，其中 2 張 `same`；Edge 159.0.4402.55 有 39 張，其中 1 張 `same`），全部是 1440×900 繁中畫面，檔案摘要與 `browser.json` 相同，無亂碼或破版。列為可見的每一句都在該圖上，角色與狀態相符，沒有發現不符。這不代替獨審。檔名第二張起加 `-2`、`-3`，下表以圖號表示，ID 取前八碼。

| 狀態 | 圖號 | 圖上看到的結果 |
|---|---|---|
| S08.1-全部成功 | Chrome 1–4、Edge 1–3 | 「目前清單全部送達，已讀另計」、已送達 2、已讀回執 1。末張為交付 `903753f9`（Edge `3da65318`）v4 的 delivered 與 read 回執，查詢鍵為灰色（Edge 僅露上緣）。相符 |
| S08.1-部分未知 | Chrome 1–6、Edge 1–6 | 送出前未知 1、交付 `780cd905`（Edge `5390dd73`）v4、「結果未明，僅查詢原交付，不重送」，查詢鍵可按。送出後 v5、嘗試紀錄 2 次、原鍵 `45c01211`（Edge `1d7a5342`）、「原交付更新為 v5 · 結果未知（待對帳）」，末張查詢鍵為灰色。相符 |
| S08.1-部分未知-舊版重讀 | Chrome 1–5、Edge 1–6 | 交付 `caa6d69e`（Edge `5c9fd900`）v4。送出後仍為 v4，有「等待更新回執」「外部處理中」「請等待，勿重送」與原鍵 `ba4cc89b`（Edge `92b880ab`），末張下緣的查詢鍵為灰色（僅露上半）。相符 |
| S08.1-權益不符 | 1–2 | 停止 1、權益不符、交付 `8a39ac61`（Edge `86aafe62`）v4、`entitlement_revoked`、「請先核對權益與限制，解除後仍須重驗內容時效」，查詢鍵為灰色。相符 |
| S08.1-權益不符-檢查時點 | 1–2 | 交付 `706ddf54`（Edge `d03fc712`）v4 有權益判定 `e63d2687`（Edge `8fc3ea2c`）、已停止與更新時間，沒有檢查時點。與 not_run 相符 |
| S08.1-報告連結不可讀 | 1–2 | 停止 1、交付 `38b03874`（Edge `49a5cdda`）v4、`report_not_readable`、「報告連結不可讀，請修復原版本後再查核」。相符 |
| S08.2-修訂待簽 | 1、合成-2 | 正式清單只有「已發布」、版本 3、簽署與快照，發布 `4e8a2e7a`（Edge `6d06c043`）。合成圖有紅底白字「合成畫面，缺正式入口，不計通過」及「無法讀取替代發布」，更正連結鍵為灰色。與 not_run 相符 |
| S08.2-修訂待簽-無更正權 | 1 | `analyst` 看得到原發布 `e2ee0e2c`（Edge `8be0b4bc`）、快照與簽章，「目前狀態或角色不允許建立更正」，按鈕為灰色。相符 |
| S08.2-修訂待簽-無讀取權 | 1 | `analyst_reviewer` 只看到「無權限」「此發布不存在或不在你的授權範圍」。相符 |
| S08.2-撤回完成 | 1–2 | 發布 `a8a80d39`（Edge `33bb9380`）已撤回、`material_error`、版本 4、「撤回完成，舊連結已停止」「請至逐會員交付核對通知回執」，撤回與更正鍵為灰色。相符 |
| S08.2-通知部分失敗 | 1–8 | 失敗通知 `63e20505`（Edge `da65c5b6`）指原交付 `e3e36e67`（Edge `3da90348`），`provider_rejected`，尚未收到回呼。成功通知 `80ca96ed`（Edge `b52e88bf`）指 `8803a560`（Edge `9c3c1e30`），有回執 `639bd3c6`（Edge `a73dc9f7`）。末兩張為失敗會員已送達的原交付與回執 `2ac4bfc3`（Edge `af0d8f30`），查詢鍵為灰色。相符 |
| S08.2-舊連結權益不足 | 1–2、合成-3–4 | 正式圖的交付 `35aee936`（Edge `e31372d6`）v4 報告版本為「未提供」，沒有查核鍵。合成圖有紅底白字標示、「查核原報告連結」與「舊連結權益不足，請客服核對原契約與歷史保留政策」。與 not_run 相符 |

圖上看不到、只能依 `browser.json` 判讀的部分：

- 沒有列出可見句的頁頂圖：Chrome 為全部成功圖 2、部分未知圖 4、檢查時點圖 1、通知部分失敗圖 4 與 6；Edge 為部分未知圖 4、舊版重讀圖 4、檢查時點圖 1、通知部分失敗圖 4 與 6。
- 查詢供應商鍵的停用狀態不在畫面內：報告連結不可讀、成功通知與舊連結；Edge 全部成功圖 3 與兩瀏覽器舊版重讀末張僅露出按鈕上緣。
- 請求順序、If-Match、HTTP 狀態與送出次數本來就不顯示在圖上。
- 部分未知兩列的表格較寬，首欄或操作欄有一部分被截，未影響所列文字。
- 逐位元組相同且標記 `same` 的圖：Chrome 為 `S08.1-全部成功-2.png -> S08.1-全部成功.png` 與 `S08.2-通知部分失敗-6.png -> S08.2-通知部分失敗-4.png`；Edge 為 `S08.2-通知部分失敗-6.png -> S08.2-通知部分失敗-4.png`。Edge 本輪 `S08.1-全部成功` 僅拍 3 張，圖 2 已含 1 句 `detail` 階段可見文字。

#### 反例重跑

腳本與輸出都在 `/tmp/UX5-DELIVERY-DEV-20-review9/`，`round5.py`、`round4.py` 與 `all6.py` 改的是本輪代管原件 `52628509596` 的暫存副本（舊輪對照取 `52572829126`），沒有補任何欄位。改後重建報告並重算摘要，因此只有讀取規則本身能拒絕。五支腳本都不匯入 `test_receipt`，避免替換 `FIXED` 名單。因 Edge 本輪 `S08.1-全部成功` 沒有空 `visible` 的 `same` 圖，`round5.py` 副本將該項反例改選各瀏覽器實際的空 `visible` `same` 圖（Chrome `S08.1-全部成功-2.png`、Edge `S08.2-通知部分失敗-6.png`）。

| 腳本 | 範圍 | 項數 | 不符預期 |
|---|---|---|---|
| `round5.py` | 第五輪第 1–4 項（含 3 對照、5 相鄰正例、94 反例） | 102 | 0（退出 0，stderr 0） |
| `round4.py` | 第四輪第 1–4 項（含 1 對照、5 相鄰正例、34 反例） | 40 | 0（退出 0，stderr 0） |
| `all6.py` | 第一輪至第三輪與第四次盤點（含兩項 Windows 原件 CRLF／LF 摘要差異檢查） | 235 | 0（退出 0，stderr 0） |
| `f8.py` | 第四輪第 5 項，在紀錄提交 B 上呼叫 `skip_decision`，只替換 `git show` 的回傳 | 7 | 0（退出 0） |
| `f8_round5.py` | 第五輪第 5 項（1 對照、7 反例、2 相鄰正例） | 10 | 0（退出 0） |

本機離線測試另於紀錄提交 B 上重跑：Node 17 項、Python 66 項全過，略過 0；`validate_docs.py` 與 `git diff --check` 均退出 0。

單看區塊的界線：M08 的 lookup 合計可在 178 到 180 之間，因為有競跑測試。本輪是 180，改成 179 並重算摘要後單看區塊仍會接受，177 與 181 被拒。這類改動要用原件重算 `record` 才能發現。

#### F1–F8 與本輪原件

「成立」只指工具的退修項目，不代表產品通過。反例見上節與「第五輪獨審退修」。

| 項目 | 本輪原件 | 結果 |
|---|---|---|
| F1、F2 | 修訂待簽三列、撤回完成、通知部分失敗、舊連結的圖，以及 `browser.json` 的 roles、data、requests | 成立。角色、快照、簽章、原交付與回執都有值，缺入口維持 not_run |
| F3 | 兩列部分未知的 requests、counts、shots、`taken` 與 `browser.log` `pictures` | 成立。跨輪／他瀏覽器／他列圖片置換與 UUID 不符皆由離線測試與 `round5.py` 拒絕 |
| F4 | M09.json、gaps.json、restore.json 的 requests、effects、facts、lines、contents、locals，M08、M09 的 traffic | 成立。版本、同版 M07 簽署摘要、唯一 `audit_access_id`、拒絕無受保護欄、紅列已完成前段與 659 列送查觀測皆相符 |
| F5 | 五組逐列結果、log、`linux-install.log` 與 `build.log` | 成立。零略過，前置步驟 `bind` 標記齊全，非 0／1 退出碼與缺日誌皆由 `round5.py` 拒絕 |
| F6 | 兩份 `browser.json`、`browser.log`、78 張 PNG | not_run 列與終值 `red`／`pictures` 由原件證明。本輪瀏覽器列沒有 failed 或 error，紅列與中斷路徑由反例證明 |
| F7 | 三份收據的 before、after | 本輪沒有中斷，中斷路徑由反例證明 |
| F8 | 檔末三個區塊、`receipt.report` 的 items 與 samples | 成立。紅列都有歸因、無未分類；`NAMES`、多變體 `check_ran`、`check_place` 與子行程上限皆經 `f8.py` 與 `f8_round5.py` 驗證 |

#### 十項驗收現況

| 驗收 | 證據 | 結果 |
|---|---|---|
| 1 分開 checkout 與雙 SHA | workflow 的 `tool`、`product`，三份 preflight.json 與 receipt.json，日誌的兩個 HEAD | 符合 |
| 2 產品乾淨、斷言不變 | receipt 的 before、after，SOURCES 摘要。候選相對 dev 只有六個指定檔 | 符合 |
| 3 UC-08 十三案逐列 | receipt.report.matrix、M09.json 十四個測試（A-E02 兩種原因） | 符合，十三案 passed，使用合成資料與 fake provider |
| 4 兩瀏覽器八狀態原圖與文字 | 兩份 browser.json、78 張 PNG（75 張不重複逐張看過）、「逐張看圖」 | 已保存。六個通過，兩個 not_run |
| 5 M08、M09、PG16 分列 | json、log、pg16.log | 符合，略過 0 |
| 6 未知先查原件與次數 | 「結果未知與送查次數」 | 符合 |
| 7 離線拒絕缺列、重複、錯版、錯摘要、跨輪 | 離線測試與「反例重跑」 | 符合 |
| 8 未過不得通過且上傳全部原件 | 三台退出 1、三包 ZIP、workflow 的 `always()` | 符合 |
| 9 contents read、同庫 PR、完整 SHA | workflow 的 permissions、jobs.evidence.if、五處 uses | 符合 |
| 10 必要 CI 與 Codex 獨審 | 候選 B 的快檢與審查紀錄 | 未完成。本檔不預填結果 |

本版沒有整體通過結論。receipt.acceptance 與母卡驗收仍為 not_run，正式驗收留在 UX5-DELIVERY、UX5-RESEARCH、UX5-SUBSCRIPTION。

### ba48c4d6 歷史收證紀錄

以下三個區塊屬於 ba48c4d6，由原件以 record 重算，與該次工作日誌逐字相同。

<!-- archived-evidence linux 43683498957dfe495fd21944c5f6c2c63ba19eae2e501e41ebbc0efdafbc6c2e -->
#### linux

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `ba48c4d6012f49b53fb3a22d242ac6320bab4f06` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52628509596` |
| attempt | `1` |
| 收據 SHA-256 | `e1c449b56e556e2b539477e78bc1c3a9a389e18f5c6c4273311ccb7cd0a8ceae` |
| collect 退出碼 | `1` |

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

| 送查 | 未觀測 | 觀測零次 | 有送查 | M08 publish | M08 republish | M08 lookup | M09 send | M09 lookup | M09-status publish | M09-status lookup | 子行程 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `M08` | 0 | 116 | 124 | 119 | 34 | 180 | 0 | 0 | 0 | 0 | 39 |
| `M08:pg` | 0 | 42 | 13 | 17 | 5 | 21 | 0 | 0 | 0 | 0 | 34 |
| `M09` | 0 | 230 | 189 | 0 | 0 | 0 | 338 | 257 | 62 | 6 | 12 |
| `M09:pg` | 0 | 97 | 65 | 0 | 0 | 0 | 82 | 72 | 55 | 6 | 12 |

<!-- /archived-evidence linux -->

<!-- archived-evidence chrome da8f01c9b90fce3e9ecc66735d520a481b4d347c78907477c95602ba227bf674 -->
#### chrome

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `ba48c4d6012f49b53fb3a22d242ac6320bab4f06` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52628509596` |
| attempt | `1` |
| 收據 SHA-256 | `f20ff45201c939043f870e260d65784de50e956a48e2f9c19dc59010067409f7` |
| collect 退出碼 | `1` |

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
| `long` | 原樣 | 1390 | 1122 | 40 | 無 | 無 |
| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `UAT 未提供` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `short` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `long` | 補齊 | 1388 | 1122 | 40 | 有 | 有 |
| `delivery.mjs` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |

<!-- /archived-evidence chrome -->

<!-- archived-evidence msedge 3355978c57df3efd85d334434d96ccb806b83cfa3bf068dd5860ba5f6cd30d4a -->
#### msedge

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `ba48c4d6012f49b53fb3a22d242ac6320bab4f06` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52628509596` |
| attempt | `1` |
| 收據 SHA-256 | `922702f804f7a628d05a47661e27bd56b29fc19ad17f4b84cfcc803feac8ae6e` |
| collect 退出碼 | `1` |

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
| `long` | 原樣 | 1385 | 1122 | 40 | 無 | 無 |
| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `UAT 未提供` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `short` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `long` | 補齊 | 1387 | 1122 | 40 | 有 | 有 |
| `delivery.mjs` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |

<!-- /archived-evidence msedge -->

### 第六輪退修核對表

基線 d6cfc980399487f9444f1d41577f922fb85579ac。沿用上方六輪紀錄。每列依序列出直接反例、相鄰反例與合法對照。

| 驗收 | Finding 與入口 | 直接 | 相鄰 | 對照 |
|---|---|---|---|---|
| 1 | F5 checkout | 同目錄 | 錯 SHA | 工具與固定產品分離 |
| 2 | F7 checkout | 髒目錄 | 探針變動 | 前後乾淨 |
| 3 | F4 check_run | member_b 借用失敗鍵 | 交換三角色原件、同輪錯回執 | UC13 與 A-E02 兩變體 |
| 4 | F1–3、F6 delivery.mjs | 借圖 | 角色、文字或送後 GET 缺漏 | 合法 same 與真實未跑列 |
| 5 | F4、F5 validate_linux | G18 舊 facts | restored 錯鍵、reset 後漏查、錯 PG | 四變體、PG16 |
| 6 | F4 test_uc08.py 523–649 | 未知與失敗鍵連送查交換 | 次數、動作、前段錯件 | 未知 5→6→7→7、555 早停 |
| 7 | F5 verify、record | 跨輪 webhook | 同輪異件、漏 ID、重複列 | 同輪重算 |
| 8 | F6、F7 check_answers | G8 拒絕帶版本 | 其他拒絕帶資料、收集中斷 | 原 G8 斷言失敗保留 |
| 9 | F7 workflow | 外庫 PR | 權限或 action 漂移 | 同庫唯讀、失敗仍上傳 |
| 10 | F8 skip_decision | 假統計 | 非 README 變更 | 原件與三段記錄逐字比對、同版獨審與 CI |

#### 第六輪重現與修正邊界

在工具目錄執行 `python3 -B test_receipt.py "$TOOL_SHA" "$RUN_ID" "$ATTEMPT" "$EVIDENCE" "$OLDER"`。最後兩參數是解壓後的同輪三組目錄與前輪目錄。先以 d6cfc980 的讀取器與 run 52628509596/1 原件、52572829126/1 舊件測試。最小重現只改 member_b 的 messages 原鍵為 failed 鍵。這一例與下列其餘十三例，修改副本重算 report、inventory 後，全都誤收為 verify 1、record 0，三段可解析。測試因此退出 1。未改副本同為 1、0。

- B-N01 四例涵蓋最小重現、兩鍵連送查交換、刪除 :590 次數、改 999 並冒用重驅。依固定版 legendflow_delivery/service.py:1113、1749 與 test_uc08.py:523–649，check_members 以會員的訊息記錄取得原交付與 recipient_id，用 publication_id、recipient_id、legendflow 重建整鍵，對照實際 effects、traffic、清單和查詢。早停只檢查已發生的前段。
- 回執三例涵蓋刪 ID、舊輪整筆與同輪 B-E02 回應。按 service.py:654、757、803，check_receipts 將合成事件、交付、回執與後續清單相連。只摘取 delivery_id、event_id、provider_status，不保存 webhook 本文、簽章或網址。重複通知沿用同一回執。
- G18 四例逐變體替換舊 facts。依 test_g18.py:45–76，check_restore 核對固定原鍵、復原前後的交付、參照與每次 fake 回覆，包含 reset 後的第二查。pytest 日誌 delivery-observation 另存輪次、案名與原件摘要，供 validate_linux 比對。這不能代替 Actions 原件的來源核對。
- G8 三例逐一在 :190、195、201 拒絕回應加入版本。check_answers 對每筆回應檢查，:202 的已知斷言失敗仍由 replay 與 known_stop 判讀。依 longhao_platform/http.py 的問題回應欄位，403 額外資料只記違規旗標。D-E02 在拒絕檢查中斷也同樣拒收洩漏。

#### 收集器誤拒的修正

第一次提交 a6dfbe8ab3e5d175420ee0c8e0ce6a0b4484ff84（run 52665151370/1）不作交付原件。本機以 TestClient 實跑 G1、2、3、8、9，五項合法 403 被額外標記 protected。原因是 brief 只讀共用錯誤格式，漏了固定版 modules/legendflow_delivery/http.py:68–85 與 modules/publication/http.py:62–81 的三個欄位。補合成對照時舊版退出 1。修正只容許與 correlation_id 相符的 instance、空 field_errors 及 null current_version。錯參照、帶內容或版本仍拒收，不保留其值。上一輪檔案不併入重收結果。

### 第七次收證與驗證

PR #695 的分支為 `codex2/ux5-delivery-dev-20`，共同基準 `640649903569935fa3451967f363dddb0c3f2010`，退修版本 `d6cfc980399487f9444f1d41577f922fb85579ac`。仍只新增原六檔。第六輪後只改本檔、run_delivery.py、test_receipt.py。產品、API、事件、資料庫與 migration 均未改。

[工具 A 整輪工作](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52666348212/attempts/1) 為 `052981415dcb1bbc6047cf0a7d41f19c5477b9f7`，產品為 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。雙 checkout 前後一致。三組 collect 各退出 1，均已上傳。首次誤拒的 52665151370/1 停在 A-N01:332，verify、record 各退出 2，record 輸出 0 位元組。沒有從該輪取用任何交付檔案。

| 平台 | artifact ID | ZIP SHA-256 | 收據以外檔案數 |
|---|---|---|---|
| Linux | 18206621899 | f885b2328be1bd6658a73598f71fc8c044d11deeb624712a4a3f43c202f7988f | 16 |
| Chrome | 18206721184 | 123c7baeeb5f80a64338cb99c36b4837357e8874ec90f45c034e17fdad44bcca | 44 |
| Edge | 18206930657 | d2fb24453cfb26b8bf8c8a924a5afeb9417e7372c28d489b25fc7c87976ee587 | 43 |

三份 ZIP 經 sha256sum 核對 GitHub 摘要。依檔首命令重跑 verify 退出 1、record 退出 0，stderr 皆空。三組 inventory 相符，54 列與三段紀錄逐字比對工作日誌。只在 B 追加本次紀錄，check-skip 略過不計重收。

- UC-08 十三案通過，A-E02 兩變體共計十四個測試。PostgreSQL 16.16，M08、M09 各 240、419 過，含 PG 55、162，沒有略過。DOM 59 過。G18 四變體的 original 與 restored 一致，各送一次，original 查一次，unknown、wrong_key、wrong_reference 各查兩次。
- B-N01 已送達送 1 查 0，未知送 1 查 7，確定失敗送 6 查 0。:554、590、603、642 依序為 200、202、202、200，未知件次數 5、6、7、7，操作均僅 reconcile_delivery。:553 回執與 :554、642 原件相符。:570、571、583 各為 403。
- G1、G2、G3、G4A、G8、G9 仍失敗。兩台 delivery.mjs:64 failed，Edge layout 三項 error。兩台各有檢查時點、修訂待簽、舊連結權益不足未跑，八專屬狀態各六項通過、兩項未跑。合成畫面不能補正式入口。其餘逐列見下表。
- Chrome 39 張、Edge 37 張。逐張核對 1440×900、SHA-256、文字、控制項、階段與輪次。Chrome 有兩張 same，Edge 一張。browser.log 的 pictures 依序為 `fad0a039c85efe18a2b53b83447725d96dc077173d174eed0cc99b9d291022a4`、`f4d855006b947912a7b5d528722e51505433f1994df5a9412ca64da4f458f742`。原圖仍交 Codex 獨立逐張審查。

#### 反例與對照結果

本機 Node 22.23.5、Python 3.12.3。檔首語法、Node 17 與 Python 69 項測試、`git diff --check origin/dev...HEAD`、`python3 -B scripts/validate_docs.py` 皆退出 0。A 三組工作日誌也各有 Node 17 與 Python 69 項通過。另在本機工作樹以合成 TestClient 和 fake 通路核對觀測器，沒有啟動服務。本機結果不計入代管收證。

- 上述 test_receipt.py 原件重播以本次 A、52666348212、1、同輪解壓目錄及 52628509596/1 解壓目錄為參數，退出 0。十四個舊版誤收反例全部 verify 2、record 2，沒有可解析區塊。未修改對照為 1、0，三段皆可解析。
- 沿用第六輪審查探針，round4.py 40 項、round5.py 102 項都符合預期，退出 0。包含合法 :555 早停、可信紅列與 same 圖。保留前節歷次修前結果。
- all6.py 原樣執行退出 1，235 項中有 27 項與舊預期不同。舊預期把 B-N01、G18 錯件及 C-N01 去除指令欄位列成 error 並退出 1。本輪全改為拒收 2。逐一取相同變更重建副本、report 及 inventory，再跑正式雙入口，B-N01 與 G18 共 26 項、C-N01 一項全為 2、2 且無區塊。其餘 208 項符合原預期。
- 另測四個 G18 同時改 facts 和復原前後 ID、:554 及 :642 清單刪回執 ID、A-N01、B-E02、C-N01、D-E01、G5、G7 各刪 webhook 回執 ID。十二例均為 2、2 且無區塊。F8 的兩套 README 探針須在紀錄版 HEAD 跑，結果隨原卡交接。

驗收 10 等待同一 B 的快檢、Codex 獨審與核准後完整 CI。母卡 UX5-DELIVERY 的 operational_acceptance_sha 與 ux_v5_acceptance_report 都保留，沿用「失敗歸因與接回」分工。沒有整體通過結論。

### 收證紀錄

<!-- archived-7 linux 7bde4322b0894042cbf074fc95b6d2d00fc91ea357ec81f1f4f853476c6da087 -->
#### linux

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `052981415dcb1bbc6047cf0a7d41f19c5477b9f7` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52666348212` |
| attempt | `1` |
| 收據 SHA-256 | `94418d7e442ae11a97f4df6baee9ae79fa8c3d80942ed04ec118561f09ff6c7d` |
| collect 退出碼 | `1` |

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

| 送查 | 未觀測 | 觀測零次 | 有送查 | M08 publish | M08 republish | M08 lookup | M09 send | M09 lookup | M09-status publish | M09-status lookup | 子行程 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `M08` | 0 | 116 | 124 | 119 | 34 | 180 | 0 | 0 | 0 | 0 | 39 |
| `M08:pg` | 0 | 42 | 13 | 17 | 5 | 21 | 0 | 0 | 0 | 0 | 34 |
| `M09` | 0 | 230 | 189 | 0 | 0 | 0 | 338 | 257 | 62 | 6 | 12 |
| `M09:pg` | 0 | 97 | 65 | 0 | 0 | 0 | 82 | 72 | 55 | 6 | 12 |

<!-- /archived-7 linux -->

<!-- archived-7 chrome 73f0449b69b201bd9527763e1e9e872c1a365999f01b0fda0b878ef05cabb309 -->
#### chrome

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `052981415dcb1bbc6047cf0a7d41f19c5477b9f7` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52666348212` |
| attempt | `1` |
| 收據 SHA-256 | `250a3123b7970b593a848befa7a3acfd4fb2cfac3de56989935fc36442767cae` |
| collect 退出碼 | `1` |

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
| `long` | 補齊 | 1386 | 1122 | 40 | 有 | 有 |
| `delivery.mjs` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |

<!-- /archived-7 chrome -->

<!-- archived-7 msedge 4325067042e27b74312d58c538ddbd187df758348930d580552b4775d05bd6c8 -->
#### msedge

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `052981415dcb1bbc6047cf0a7d41f19c5477b9f7` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52666348212` |
| attempt | `1` |
| 收據 SHA-256 | `189d2a81cb06292aed6d1c3552b8aa56a104fc9e17a408064ce085e1b2e0c242` |
| collect 退出碼 | `1` |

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
| `long` | 原樣 | 1384 | 1122 | 40 | 無 | 無 |
| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `UAT 未提供` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `short` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `long` | 補齊 | 1393 | 1122 | 40 | 有 | 有 |
| `delivery.mjs` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |

<!-- /archived-7 msedge -->

### 第七輪獨審退修核對表

Codex 獨審 PR #695，前後候選 d6cfc980399487f9444f1d41577f922fb85579ac → 5f7bb4a82e6a73634cb8f9e7b117a7ffefccbbf4。重現沿用第六輪命令，A 為 052981415dcb1bbc6047cf0a7d41f19c5477b9f7，兩輪依序 52666348212/1、52628509596/1。只改暫存副本，日誌與 PNG 原封不動。

| 驗收 | Finding 與依據 | 舊版重現 | 修正與對照 |
|---|---|---|---|
| 3、6、7 | F4 test_uc08.py:389–404、672–715 | 本機只把 messages_before[b] 的鍵換成 a，verify 1、record 0 有區塊，測試退出 1。其餘前輪十四例均 2、2 | check_exception_members 對照會員、原件、送出與清單。原件兩列可讀，換送出鍵拒收 |
| 3、6–8 | F4/F5 service.py:950–965、1046、1683 | 獨審兩次重驅漏回執或借回應、換參照或過期拒絕仍收 | check_redrive 對照工作、交付、版本、事件與成功回執。拒絕不含回執。check_members 逐次對照本人原參照 |
| 3、5–7 | F5 pytest_sessionfinish、validate_linux | 獨審 M08、M09、G8 等換輪仍收 | pytest_sessionfinish 對完整 samples 計算摘要，含早停、未跑、PG、請求、回應、送查與判定。validate_linux 逐組重算 |
| 4、6、7 | F3/F5 delivery.mjs、verify | 獨審 Chrome 換鍵及 Edge 換 requests 仍收 | delivery.mjs 在 browser.log 留下 browser.json 原始位元組摘要，涵蓋所有請求、文字、控制、量測與可見斷言。verify 同時核對圖片、重讀結果及清單 |

重驅只新增合成 job 的 id、message_id、version、dead_letter_event_id，請求 expected_event_id 與成功回應 event_id。未保存簽章、網址或完整本文。舊格式僅接受上表第七次收證 52666348212/1 的三份原收據 SHA-256，仍逐檔核對 inventory、原件語意及圖檔。其他輪次一律要求新日誌摘要。日誌與整套原件同時重造不在離線校驗範圍，來源仍由獨審對照 Actions。

反例命令沿用第六輪，新增兩平台各自換鍵及換 short 請求、兩個會員例外、重驅、拒絕、PG 與完整 D-N01、G8 跨輪副本。每次都重算 report 及 inventory，未修改日誌或圖。對照預期 verify 1、record 0，變造預期兩者皆 2 且無紀錄。

中間版 65903e479c3120dd03539df26a50b1c62e28e80e（52685454364/1）三組在工具自測停下，collect 2，無可用區塊。Node 自測仍預期舊輸出，已改為同時核對圖片與整份 JSON 摘要，另測只改量測時圖片摘要不變。Python 合成收集失敗的日誌也須附空列摘要。修後兩項 Python 與一項 Node 定向檢查均退出 0。該輪不併入重收。

### 第八次收證與驗證

PR #695 共同基準 `640649903569935fa3451967f363dddb0c3f2010`。本輪相對 5f7bb4a8 僅修改工具目錄內五檔，workflow 不變。雙 checkout 前後乾淨，產品測試與斷言、契約及 migration 不變。母卡 UX5-DELIVERY 原驗收鍵、正式接線與外部驗收均保留。

[收證 A 與三組 Actions 日誌](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52685916892/attempts/1) 使用 `ed483724a0a0909e75f326c5e50a2a37e58a6d0f`，固定產品 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。三組 collect 各退出 1，always 上傳成功。下載後逐份比對 GitHub ZIP SHA-256，解壓 107 檔含三份收據。依開頭命令 verify 1，record 0，54 列，三段與日誌逐字相同且 parse_readme 可解析。

| 平台 | artifact ID | ZIP SHA-256 | 含收據檔數 |
|---|---|---|---|
| Linux | 18214571233 | b2f0bfb99c6fb0a565ea8985740dd7ea725c6216389a8de02d3e6d39b9719e91 | 17 |
| Chrome | 18213274698 | 9b63e62f120c5bd5b6984eaac2780f9ed8792bf603c7abe674f512ecbc61405d | 45 |
| Edge | 18214171615 | 3eafda64938d45c4da45e0899b115b276a4a97e83474c7fa0f78c69ff7777a2d | 45 |

| 驗收 | 執行與結果 | 限制 |
|---|---|---|
| 1、2、9 | 三組 preflight、before、after 與雙 SHA 一致，同庫 PR、contents read、釘版 actions 不變 | 固定產品，不含補丁 |
| 3、5、6 | 四流程十三案過。M08 240、M09 419 過，含 PG16.16 各 55、162，DOM 59、G18 四變體過。B-N01 已送達送 1 查 0、未知送 1 查 7、失敗送 6 查 0。624、627 的回執事件相同，後者重播 | 合成身分及 fake provider |
| 4、8 | Chrome 39、Edge 38 張 1440×900，各一張 same。各 9 過、3 未跑，八專屬各 6 過、2 未跑。合成圖有標。兩台 delivery:64、Edge layout 三列、G1/2/3/4A/8/9 仍紅 | 檢查時點、修訂待簽、舊連結權益不足仍缺入口。未作 OCR 或外部驗收 |
| 7 | 舊版與修正版均用上述 test_receipt.py 副本程序。5f7bb4a8 讀 52666348212/1 搭配 52628509596/1，新增 16 例全誤收 1、0 有區塊，測試退出 1。修後重讀同組共 30 例全為 2、2 無區塊，原件 1、0，退出 0 | 歷史收據摘要只適用該輪，另以新 A 驗完整日誌 |
| 10 | A 本機 node --check、node --test --test-reporter=spec test_delivery.mjs 17 過、python3 -B -m unittest -v test_receipt 70 過、git diff --check、python3 -B scripts/validate_docs.py 均退出 0。三組 hosted 工具測試各 17、70 過 | B 快檢與獨審依候選記錄，完整 CI 由核准後流程執行 |

以新 A、52685916892/1、舊件 52666348212/1 重跑，同樣 30 例全拒收 2、2 無區塊，合法對照 1、0，退出 0。重現資料位於工作主機 `/tmp/UX5-DELIVERY-DEV-20-52685916892-1/` 的 artifacts.json、evidence、log、verify、record、hosted。舊版與修後歷史對照分別在 `/tmp/UX5-DELIVERY-DEV-20-before3`、`/tmp/UX5-DELIVERY-DEV-20-archive`。

### 第八次收證紀錄

<!-- archived-evidence linux e1dbf83898ffcd93d5f267c214e859ec868f9afd1bfc8038d965261521f3d97c -->
#### linux

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `ed483724a0a0909e75f326c5e50a2a37e58a6d0f` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52685916892` |
| attempt | `1` |
| 收據 SHA-256 | `50042478e95f7b0c4f63d43f767991c7a36c778c925105f13ff6e2619f2784d8` |
| collect 退出碼 | `1` |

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

| 送查 | 未觀測 | 觀測零次 | 有送查 | M08 publish | M08 republish | M08 lookup | M09 send | M09 lookup | M09-status publish | M09-status lookup | 子行程 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `M08` | 0 | 116 | 124 | 119 | 34 | 179 | 0 | 0 | 0 | 0 | 39 |
| `M08:pg` | 0 | 42 | 13 | 17 | 5 | 21 | 0 | 0 | 0 | 0 | 34 |
| `M09` | 0 | 230 | 189 | 0 | 0 | 0 | 338 | 257 | 62 | 6 | 12 |
| `M09:pg` | 0 | 97 | 65 | 0 | 0 | 0 | 82 | 72 | 55 | 6 | 12 |

<!-- /archived-evidence linux -->

<!-- archived-evidence chrome 7ee024017427ecca4a3f64afbba4b157fb58ecc131938f812f97bf9bdc87d591 -->
#### chrome

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `ed483724a0a0909e75f326c5e50a2a37e58a6d0f` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52685916892` |
| attempt | `1` |
| 收據 SHA-256 | `686de1eeec31d9fe5782d472b960feec90052d53b96b144dcef5b1655c96aa4a` |
| collect 退出碼 | `1` |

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
| `long` | 原樣 | 1387 | 1122 | 40 | 無 | 無 |
| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `UAT 未提供` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `short` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `long` | 補齊 | 1390 | 1122 | 40 | 有 | 有 |
| `delivery.mjs` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |

<!-- /archived-evidence chrome -->

<!-- archived-evidence msedge 3fe93a609135f4aa7e992368a957f19d0695c8bcd4c5b98a46b5a0481ba6466c -->
#### msedge

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `ed483724a0a0909e75f326c5e50a2a37e58a6d0f` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52685916892` |
| attempt | `1` |
| 收據 SHA-256 | `e443b0740267daf2283653a487d7fa02dc8e9ca6eea25d4d6d69cbd820f9a86d` |
| collect 退出碼 | `1` |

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
| `long` | 原樣 | 1386 | 1122 | 40 | 無 | 無 |
| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `UAT 未提供` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `short` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `long` | 補齊 | 1392 | 1122 | 40 | 有 | 有 |
| `delivery.mjs` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |

<!-- /archived-evidence msedge -->

## 第八輪獨審退修與第九次收證

PR #695，審查來源為 Codex 第八輪交接。共同基準 `640649903569935fa3451967f363dddb0c3f2010`，前候選 B `76b7940a65e48f308698e961cc5cda1591754b13`，本次[收證 A](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52699474081/attempts/1) `82ac21cea48b8607c5f4f6daae468d3efa3c2200`，產品 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。本次只改 workflow、run_delivery.py、test_receipt.py 與本檔。B 僅附本輪紀錄並將舊區塊標成 archived-evidence。母卡 UX5-DELIVERY 的正式接線、兩個驗收鍵及外部驗收保留。

| 退修與驗收 | 依據與修正 | 舊版 → 修正版 | 驗證與限制 |
|---|---|---|---|
| 1，5、7、8。當輪表頭接舊輪日誌 | run_groups 在命令結束時以身分、組名、退出結果及原始位元組計算 SHA-256。workflow 由 EXIT trap 將安裝、建置的實際退出碼和摘要另存 *.exit.json。verify、check_files 重算並拒絕第二表頭 | 先加最小例 f8699eff，舊版 judge 全綠 0，59027978 起拒收 2。舊件只換一行 duration、整段本文、加舊表頭或換平台也能誤收。新件均拒收 | test_second_round_header_under_current_dom_header、test_log_bytes_exit_and_identity_are_independent_of_inventory、下列副本程序。保留合法逾時、未啟動與完整紅列 |
| 2，4、5、7、8。TAP 中止、失敗列改綠、Edge 版本不符 | check_tap 查單一版本、中止與綠列診斷。check_layout_versions 比對 browser.json 及固定版 delivery-monitor-layout.mjs 第 90、114、124、161 行。第 114 行後才停止的列須有本列版本 | f7086ff0 插入 Bail out! 仍為 0，前 B 更改 short 結果和統計或以 Chrome 版本取代 Edge 均可記錄。A 全拒收 | test_tap_bailout_and_false_green、test_edge_diagnostics_follow_each_completed_wait。保留無診斷、混合診斷、SKIP、TODO、真實失敗與逾時。初修先報版本遮蔽 TAP plan 錯誤，A 已恢復原錯誤順序及全套通過 |

舊版以 52685916892/1 搭 52666348212/1，讀取 76b7940a 的 run_delivery.py 與 delivery.mjs。使用本輪 test_receipt.py 的 hosted，在臨時副本只換指定日誌或資料，重算 report 與 inventory，保留原始收集證明。逐例呼叫正式 verify、record，若有區塊再 parse_readme。初跑 65 個反例中 32 個誤收，補跑 single-duration 也誤收，各為 1、0 有區塊，反例測試退出 1。A 重讀同組及新輪搭前輪，兩次各 66 例皆 2、2 無區塊，原件各 1、0 可解析，測試退出 0。兩個舊輪次只接受已發表的逐平台收據 SHA-256。整套原件與來源證明一起重造超出此驗證範圍，仍須核對 Actions。

```bash
# 在工具目錄，兩輪目錄各自解壓三份 ZIP，沿用開頭 verify 和 record 命令
D=/tmp/UX5-DELIVERY-DEV-20-52699474081-1
O=/tmp/UX5-DELIVERY-DEV-20-52685916892-1
python3 -B test_receipt.py ed483724a0a0909e75f326c5e50a2a37e58a6d0f 52685916892 1 "$O/evidence" /tmp/UX5-DELIVERY-DEV-20-52666348212-1/evidence
python3 -B test_receipt.py 82ac21cea48b8607c5f4f6daae468d3efa3c2200 52699474081 1 "$D/evidence" "$O/evidence"
```

本機證據在 D 的 artifacts.json、jobs.json、log、evidence、verify、record、previous、hosted、single-old，以及 /tmp/ux5-20-old9/before、/tmp/ux5-20-unit9-final。三組 collect 退出 1，always 上傳成功，下載後逐包核對 GitHub 摘要。共 109 檔，四個前置步驟退出 0。verify 1，record 0，54 列，三個區塊逐字符合 Actions 日誌。

| 平台 | artifact ID | ZIP SHA-256 | 含收據檔數 |
|---|---|---|---|
| Linux | 18219662282 | e8cb3674d02f6679534e109df75da31cb31a9e158ee2b19255e6e53ea35d32ef | 19 |
| Chrome | 18220200333 | 96421dfe83d3700ef5a5c1c94e035f44cc760892f716ae114692b5b1c0fd3e17 | 44 |
| Edge | 18219494039 | 0104de109031d9637c295437e1b4b59964748996621ab077227659338998c2af | 46 |

| 驗收 | 執行與結果 | 限制 |
|---|---|---|
| 1、2、9 | 雙 checkout，preflight、before、after 與雙 SHA 一致。只限同庫 PR，contents read，actions 釘 SHA | 產品、既有斷言、契約及 migration 無變動 |
| 3、5、6 | 四流程十三案通過。M08 240、M09 419，含 PG16.16 各 55、162，DOM 59、G18 四變體過。B-N01 已送達送 1 查 0、未知送 1 查 7、失敗送 6 查 0。624、627 同事件且後者重播，越權三筆 403 | 合成身分與 fake provider |
| 4、8 | Chrome 159.0.8154.59 共 37 張，Edge 159.0.4402.55 共 38 張，均 1440×900，各一張 same。各 9 過 3 未跑，八專屬各 6 過 2 未跑。兩台 delivery:64 失敗，Edge layout 三列逾時，G1/2/3/4A/8/9 失敗 | 檢查時點、修訂待簽、舊連結權益不足缺入口。保留合成標示及繁中文字斷言，未做 OCR 或外部驗收 |
| 7、10 | 上表及兩輪副本。git diff --check、python3 -B scripts/validate_docs.py、node --check delivery.mjs、node --test --test-reporter=spec test_delivery.mjs 17 過、python3 -B -m unittest -v test_receipt 74 過，均退出 0。三組 hosted 工具測試各 17、74 過 | B 同 SHA 快檢與獨審以候選紀錄為準，完整 CI 在核准後執行 |

第九次三段原文保存在 `56b589b8491c2dc9e91464de12a077429c4c3545` 的本檔。下方只列新一輪原件。

## 第九輪核准後的完整 CI 退回與第十次收證

PR #695 的 Codex 獨審核准版 `56b589b8491c2dc9e91464de12a077429c4c3545` 在[完整 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52712759891/job/163138819338) 的 qa 組 629 過、1 敗。第 261 行以單月預期核對跨年資料。台北時間兩天後分派的舊規則案件已屬次月，故第一批分母為 6，次月另有 1。

合併含 [#735](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/735) 的 dev `4b74bc8795006fa30c5393fb1d1f9123e09cd70b` 得到[收證 A](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52722977011) `c8b8a974fdb3706760673ee148ad9ab7e3b71893`。六檔與前候選相同。基準變更觸發三組重收，產品仍為 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。紀錄 B 只更新本檔。

| 驗收與觸發情境 | 依據與驗證 | 結果與限制 |
|---|---|---|
| 10，月底後兩天再分派 | `python3 -m pytest -q qa/test_ux_v4_crm.py::test_rule_simulation_independent_approval_and_historic_cohorts`。#735 固定 SyntheticSourceInputs 與服務時鐘，核對分派月份 | 前候選退出 1，重現 6 與 7 不符。A 同月、台北跨年 2 過，退出 0。B 須重走快檢、獨審及完整 CI |
| 1、2、9 | 三組 checkout、preflight、before、after 及工作日誌。相對 dev 只新增指定六檔 | 雙 SHA 一致且產品乾淨，同庫 PR、contents read、固定 actions。未改產品斷言、契約或 migration |
| 3、5、6 | Linux matrix、M09.json 的原件查詢與送出次數、restore、pg16.log | UC-08 十三案、G18 四變體、DOM 59 過。PG 16.16，M08 240 含 PG 55，M09 419 含 PG 162，全跑過。G1、2、3、4A、8、9 失敗 |
| 4、8 | Chrome 159.0.8154.59 共 38 張，Edge 159.0.4402.55 共 39 張，1440×900 繁中圖各一張 same | 各 9 過 3 未跑。八專屬各 6 過，修訂待簽、舊連結權益不足未跑，另缺檢查時點。兩台 delivery:64 失敗，Edge layout 三列錯誤。保留母卡接線及外部驗收 |
| 7、8、10 | 三包 ZIP 摘要、111 檔與日誌三段逐字核對。開頭的 verify、record 及下列跨輪測試 | 三組 collect 退出 1 仍上傳。原件 verify 1、record 0，54 列中 37 過、8 敗、3 錯誤、6 未跑。66 個反例皆 2、2 且無區塊，測試退出 0 |

A 的 `git diff --check origin/dev...HEAD`、`python3 -B scripts/validate_docs.py`、工具目錄的 `node --check delivery.mjs`、`node --test --test-reporter=spec test_delivery.mjs`（17 過）、`python3 -B -m unittest test_receipt`（74 過）均退出 0。重現紀錄在 `/tmp/UX5-DELIVERY-DEV-20-ci52712759891` 的 failed.log、old、new、node、unit、docs。下方 D 留存 artifacts.json、jobs.json、log、三包 ZIP、evidence、verify、record、hosted。

```bash
D=/tmp/UX5-DELIVERY-DEV-20-52722977011-1
python3 -B test_receipt.py c8b8a974fdb3706760673ee148ad9ab7e3b71893 52722977011 1 "$D/evidence" /tmp/UX5-DELIVERY-DEV-20-52699474081-1/evidence
```

| 平台 | artifact ID | ZIP SHA-256 | 含收據檔數 |
|---|---|---|---|
| msedge | 18229731319 | 117fd9577c188b58f0f290e42343e118490c07736c7d36bd18326bde0673814c | 47 |
| linux | 18229344003 | 29ceceb18f3c646789e4525e757c74c38858e15456b70636bb848480d89d1b66 | 19 |
| chrome | 18229092125 | 6099347cd72a51c0280f1ab9578334cfb2713a504b345b11a35736b05c3f8d6a | 45 |

### 第十次收證紀錄

<!-- evidence linux 4751e25af97371831039521b7d53402778c68bbfa8472ed788f8adcf93af5948 -->
#### linux

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `c8b8a974fdb3706760673ee148ad9ab7e3b71893` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52722977011` |
| attempt | `1` |
| 收據 SHA-256 | `47a8becb1966a3a83031ea95a3af79ec955bab245dc831eb40a0196695e6ce68` |
| collect 退出碼 | `1` |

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

| 送查 | 未觀測 | 觀測零次 | 有送查 | M08 publish | M08 republish | M08 lookup | M09 send | M09 lookup | M09-status publish | M09-status lookup | 子行程 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `M08` | 0 | 116 | 124 | 119 | 34 | 179 | 0 | 0 | 0 | 0 | 39 |
| `M08:pg` | 0 | 42 | 13 | 17 | 5 | 21 | 0 | 0 | 0 | 0 | 34 |
| `M09` | 0 | 230 | 189 | 0 | 0 | 0 | 338 | 257 | 62 | 6 | 12 |
| `M09:pg` | 0 | 97 | 65 | 0 | 0 | 0 | 82 | 72 | 55 | 6 | 12 |

<!-- /evidence linux -->

<!-- evidence chrome 4fca2382f11d7a4a27f70d463975a8725161c23246f67a88c56d49c2c7ef9b25 -->
#### chrome

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `c8b8a974fdb3706760673ee148ad9ab7e3b71893` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52722977011` |
| attempt | `1` |
| 收據 SHA-256 | `1e96ccd102d37517366b33a541ed38ecbf157dcaf0fa5554ab80cdb4808978f1` |
| collect 退出碼 | `1` |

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
| `long` | 原樣 | 1387 | 1122 | 40 | 無 | 無 |
| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `UAT 未提供` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `short` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `long` | 補齊 | 1391 | 1122 | 40 | 有 | 有 |
| `delivery.mjs` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |

<!-- /evidence chrome -->

<!-- evidence msedge 6d2701b7ba4ec8cdbc88ce3d23e30530a6c62c8a5ee647a94a0d9357fdd3b44c -->
#### msedge

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `c8b8a974fdb3706760673ee148ad9ab7e3b71893` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52722977011` |
| attempt | `1` |
| 收據 SHA-256 | `b963e5fb305257561102fe6ddc65e679700abd856fe0304a4367cf0025b52010` |
| collect 退出碼 | `1` |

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
| `long` | 原樣 | 1390 | 1122 | 40 | 無 | 無 |
| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `UAT 未提供` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `short` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `long` | 補齊 | 1390 | 1122 | 40 | 有 | 有 |
| `delivery.mjs` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |

<!-- /evidence msedge -->
