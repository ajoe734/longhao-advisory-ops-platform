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

collect 與 verify 都先印逐項表：平台、項目、結果、停止位置、訊息、最後請求與狀態碼、歸因、接回、依據。退出 0 只在每列都通過時出現，1 表示原件可信但有列未通過，2 表示原件缺漏、混輪、被改或收證中斷。歸因不影響退出碼。record 由原件重算 README 紀錄區塊，供逐字比對。

離線讀取用 Python 3.12、Node 22.23.5。單元測試另需本庫 git 可讀固定版物件。verify 不啟動瀏覽器、資料庫或服務。更換版本須更新固定值、探針摘要與案例基線並整輪重取。重新執行時選全部工作。摘要可發現原件變更，無法代替 Actions 來源及獨審。任何必要組別失敗、缺漏、略過、零樣本或混輪均拒絕通過。先看各組原始 log，即使安裝或啟動失敗也保留已產生檔案。

## 兩段提交

1. 收證提交 A 含工具變更，三個平台各跑一輪。有失敗時工作保持紅燈並上傳全部原件。collect 在日誌與 step summary 印出該平台的紀錄區塊，內容為雙 SHA、run、attempt、收據 SHA-256、各組實跑與略過數、逐項狀態及版面量測。
2. 紀錄提交 B 只改本檔，把同一輪三個區塊原樣貼到檔末「收證紀錄」。三個平台各自以 `run_delivery.py check-skip` 判斷是否略過重複收證。

下列條件全部成立才略過，否則重新收證：

- 事件是 pull_request，checkout 有完整歷史，HEAD 就是 PR head。
- PR head 的本檔恰有三個平台各一個區塊，同 A、同 run、同 attempt，產品 SHA 是固定值，區塊摘要相符。
- 區塊內容自洽：必要列齊全，組別計數、逐項狀態與退出碼互相吻合，collect 退出碼是 0 或 1。退出 2 的原件不可信，不得當作紀錄。
- A 是 PR head 的祖先，A 到 PR head 的差異只有本檔。

**略過不算通過。** 摘要會列出 A 的退出碼、收據摘要及全部失敗與未執行項目。語法與離線測試在 B 仍會執行。區塊摘要只能發現誤改，不能證明來源。整塊重造的紀錄須由審查者以 A 的 Actions 日誌、收據 SHA-256 及 record 輸出比對才能發現。

## 逐項核對

| 核對項目 | 實際入口與原件 | 判讀 |
|---|---|---|
| UC-08 A 3、B 3、C 4、D 3 案 | DEV-15 的 test_ux5_delivery_subflow_behavior.py。Linux receipt.report.matrix 依 node 連到 M09.json 的 phases、lines、requests 與 effects，M09.log 保留斷言失敗位置 | A-E02 兩種原因都要跑。逐步行號以產品 SHA 的測試原文為準。coverage 分列對應畫面、探針及正式來源缺件 |
| B-N01、G18 | observer 讀原測試 Mock 送查呼叫與 HTTPX 回應，保留原鍵、版本、重播及查送順序。restore.json 對照 probe_ux5_open_gaps.py 四個 reply | 已送達只送一次，未知送一次查七次，確定失敗含原重試共送六次。越權 403，原筆查詢先於安全恢復，重播不增送。G18 同鍵送一次，原件查一次，未知、錯鍵及錯參照各查兩次 |
| G1–G9 | 原樣擷取 DEV-15 [文件](../../tests/modules/legendflow_delivery/ux5-delivery-subflow-behavior.md) 唯一 Python 區塊成 test_gaps.py，gaps.json 共 11 項 | 對照 [DEV-17/18](../../tests/modules/legendflow_delivery/ux5-remaining-delivery-flows.md)。G1 共通分類、G2 採納授權、G3 主管、G4a 復權、G8 拒絕碼與 G9 歷史政策仍須核對。G4b/c 時效及報告、G5 通知、G6 篩選、G7 終止後通知也逐項重跑。舊規格斷言失敗照記 failed |
| M08、M09、PG16 | 不同 pytest 程序、獨立 XDG_STATE_HOME 與 XDG_RUNTIME_DIR。沿用正式 repository、模組拋棄式 PG fixture。pg16.log、M08.json、M09.json、dom.log | groups 列出實跑與略過，PG 子集以 pg 或 cluster fixture 識別，不重複加總。[DEV-19](../../tests/modules/publication/ux5-outbox-recovery.md) 的 M08 outbox 復原與 M09 G18 分開 |
| S08.1 | Chrome、Edge 各自載入固定版 App 的 #/deliveries。全部成功、部分未知、權益不符、報告連結不可讀 | browser.json 對應 1440×900 PNG、繁中文字、版本、角色、請求與摘要。每個狀態第一張是頁首，仍在畫面外的斷言文字逐一捲入再拍 `-2`、`-3`，shots.visible 記錄各張實際看得到的文字，漏拍即不通過。只允許未知原筆 reconciliation。無整批重送 |
| S08.2 | #/publications/:id 的修訂待簽、撤回完成，及 #/deliveries 的通知部分失敗、舊連結權益不足 | 核對 CorrectionWorkspace 禁用更正、通知原件及 check_delivery_id。合成回應只測 App 呈現和請求。請 Codex 同輪逐張核對兩瀏覽器全部原圖（各八狀態，張數依 shots），一次列出全部問題 |
| 逐項歸因 | receipt.report.items。matrix 分 failed（測試本身的斷言不成立）與 error（其他例外、fixture 失敗、逾時）。browser.json samples 量測原測試樣本 | 見下節。verify 由原件重算，刪列、改結果或改歸因都算原件不可信 |
| 原測試 | delivery.log 兩組 Windows 都跑原 delivery.mjs，layout.log 另跑原 Edge delivery-monitor-layout.mjs，dom.log 跑兩模組既有 Node 測試 | 保留原 TAP。delivery.mjs 舊資料欠缺 recoveryAction 所需欄位，若失敗仍阻擋。八狀態另驗 |
| 反例 | test_receipt.py、test_delivery.mjs | 缺列、重複、錯 SHA、跨輪、刪斷言、換圖、文字不在圖內、空樣本、略過、拒絕碼、錯鍵、多送、例外冒充斷言失敗、錯行或錯訊息冒充已知缺口、紅色分組沒有失敗列及收證中斷均有離線檢查 |
| 略過判斷反例 | test_receipt.py 的 ReadmeOnly，用真實的暫存 git 庫 | 工具檔、workflow 或其他檔有變、缺紀錄、重複或混輪、欄位遭改、把 failed 改成 passed（含重算摘要後再改計數）、A 非祖先或不存在、淺層 checkout、workflow_dispatch 與 push 均重新收證 |

工具開發驗證只含上述語法、離線測試及模擬 HTTPX 觀測。正式結果以同候選 Actions 原件為準。母卡以各組 checkout 與原件判讀 operational_acceptance_sha，將逐案與畫面證據接回 ux_v5_acceptance_report。正式研究來源、SUBSCRIPTION 復權、CRM 授權、真實 broker 與通路回執、固定 LegendFlow provider contract、具名歷史閱讀政策及正式復原演練均待接回。receipt.acceptance 保持 not_run。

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
| delivery.mjs（兩瀏覽器） | :64 等待對帳按鈕啟用 | 缺資料。樣本少 actor_type、actor_id、tenant_id、content_sha256，api.ts `recoveryAction` 依約唯讀，後段更正流程未執行 | apps/admin/tests/delivery.mjs 樣本 |
| layout UAT 未提供、short | :124 等待右移後 scrollLeft > 0 | samples 量到內容寬不大於可視寬時歸缺資料，樣本不足以產生溢出。量到有溢出卻捲不動則歸產品斷言失敗。其後 :161 同受下列缺欄位影響 | apps/admin/tests/delivery-monitor-layout.mjs |
| layout long | :161 找不到含 #m09-reason 的原始回執區 | 缺資料，欄位同上 | 同上 |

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

### 收證紀錄

收證提交 A `0e9f5b437bee63a2b753072e51979190f2e07f1d`、[run 52412804503](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52412804503) attempt 1，三個平台的工作均為失敗。以下三個區塊取自同一輪 Actions 日誌，未改內容。下載原件後以 record 重算，逐字相同；verify 退出 1，列出的未通過項目與區塊一致。八個畫面狀態的原圖仍待 Codex 逐張核對，略過重複收證不算通過。

| 平台 | 原件 ID | ZIP SHA-256 |
|---|---|---|
| Linux | 18100341140 | `844abab60049a4da53cbf064c8198cb245430eadac599ae902c6325f74c9e113` |
| Chrome | 18097724037 | `438c4bf0c01a759ad3f721568686dc819a86a6f08a90a795cbc0542057f1f6de` |
| Edge | 18098802691 | `1d19c73ce3c49b2e04509cb1c4244d0f63a68f045b282192d7b668dab52723af` |

<!-- evidence linux 2c8ad13dcbeb0fc26f3fbd07afb3869d50e2423cb075ca65f211018a67991f3a -->
#### linux

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `0e9f5b437bee63a2b753072e51979190f2e07f1d` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52412804503` |
| attempt | `1` |
| 收據 SHA-256 | `0d6d241428ed043646ec70f4f137e9b49e6416baf618a5d83d12c8a9ccd437a8` |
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

<!-- evidence chrome a81ba239ae3cb27f0eca33cb7e529cad62b407d1cd830a515c2ad0d6548fbfa1 -->
#### chrome

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `0e9f5b437bee63a2b753072e51979190f2e07f1d` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52412804503` |
| attempt | `1` |
| 收據 SHA-256 | `d43029c67ddb3b4e224e9f56d305c650ccb3b95c4541d6995f28a5bc047774b4` |
| collect 退出碼 | `1` |
| 其他問題 | `-` |

| 組別 | 退出碼 | 總數 | 實跑 | 通過 | 失敗 | 錯誤 | 略過 | 未執行 |
|---|---|---|---|---|---|---|---|---|
| `delivery` | 1 | 1 | 1 | 0 | 1 | 0 | 0 | 0 |
| `browser` | 0 | 8 | 8 | 8 | 0 | 0 | 0 | 0 |

| 項目 | 結果 | 停止位置 | 歸因 | 接回 |
|---|---|---|---|---|
| `browser:S08.1-全部成功` | passed | - | - | - |
| `browser:S08.1-部分未知` | passed | - | - | - |
| `browser:S08.1-權益不符` | passed | - | - | - |
| `browser:S08.1-報告連結不可讀` | passed | - | - | - |
| `browser:S08.2-修訂待簽` | passed | - | - | - |
| `browser:S08.2-撤回完成` | passed | - | - | - |
| `browser:S08.2-通知部分失敗` | passed | - | - | - |
| `browser:S08.2-舊連結權益不足` | passed | - | - | - |
| `delivery:tests\\delivery.mjs` | failed | delivery.mjs:64 | 缺入口或資料 | UX5-DELIVERY 更新既有測試樣本 |

| 版面樣本 | 欄位 | 內容寬 px | 可視寬 px | 右移後 px | 理由欄 | 可查詢 |
|---|---|---|---|---|---|---|
| `UAT 未提供` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `short` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `long` | 原樣 | 1393 | 1122 | 40 | 無 | 無 |
| `UAT 未提供` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `short` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `long` | 補齊 | 1393 | 1122 | 40 | 有 | 有 |

<!-- /evidence chrome -->

<!-- evidence msedge 37bea7ed315ccc1a968df8cb6104bd77f177fddc0a930463735f826038d0a129 -->
#### msedge

| 欄位 | 值 |
|---|---|
| 工具 SHA（A） | `0e9f5b437bee63a2b753072e51979190f2e07f1d` |
| 產品 SHA | `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` |
| run | `52412804503` |
| attempt | `1` |
| 收據 SHA-256 | `804a7efda6499819b343c48f1b36523ed4844d727c63db4c1b2af4eedd436dd7` |
| collect 退出碼 | `1` |
| 其他問題 | `-` |

| 組別 | 退出碼 | 總數 | 實跑 | 通過 | 失敗 | 錯誤 | 略過 | 未執行 |
|---|---|---|---|---|---|---|---|---|
| `delivery` | 1 | 1 | 1 | 0 | 1 | 0 | 0 | 0 |
| `layout` | 1 | 3 | 3 | 0 | 0 | 3 | 0 | 0 |
| `browser` | 0 | 8 | 8 | 8 | 0 | 0 | 0 | 0 |

| 項目 | 結果 | 停止位置 | 歸因 | 接回 |
|---|---|---|---|---|
| `browser:S08.1-全部成功` | passed | - | - | - |
| `browser:S08.1-部分未知` | passed | - | - | - |
| `browser:S08.1-權益不符` | passed | - | - | - |
| `browser:S08.1-報告連結不可讀` | passed | - | - | - |
| `browser:S08.2-修訂待簽` | passed | - | - | - |
| `browser:S08.2-撤回完成` | passed | - | - | - |
| `browser:S08.2-通知部分失敗` | passed | - | - | - |
| `browser:S08.2-舊連結權益不足` | passed | - | - | - |
| `delivery:tests\\delivery.mjs` | failed | delivery.mjs:64 | 缺入口或資料 | UX5-DELIVERY 更新既有測試樣本 |
| `layout:Edge 1440×900 UAT 未提供 keeps labels readable, scroll local and restores row focus` | error | delivery-monitor-layout.mjs:124 | 缺入口或資料 | UX5-DELIVERY 更新既有測試樣本 |
| `layout:Edge 1440×900 short keeps labels readable, scroll local and restores row focus` | error | delivery-monitor-layout.mjs:124 | 缺入口或資料 | UX5-DELIVERY 更新既有測試樣本 |
| `layout:Edge 1440×900 long keeps labels readable, scroll local and restores row focus` | error | delivery-monitor-layout.mjs:161 | 缺入口或資料 | UX5-DELIVERY 更新既有測試樣本 |

| 版面樣本 | 欄位 | 內容寬 px | 可視寬 px | 右移後 px | 理由欄 | 可查詢 |
|---|---|---|---|---|---|---|
| `UAT 未提供` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `short` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |
| `long` | 原樣 | 1392 | 1122 | 40 | 無 | 無 |
| `UAT 未提供` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `short` | 補齊 | 1122 | 1122 | 0 | 有 | 有 |
| `long` | 補齊 | 1388 | 1122 | 40 | 有 | 有 |

<!-- /evidence msedge -->
