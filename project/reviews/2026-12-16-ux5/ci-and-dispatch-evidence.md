# 2026-12-16｜驗收、CI 與 supervisor 接回核對

**盤點基準：** `dev@c80cd53d85c7afd5c504877590446c9b415e410b`；核對至 2026-12-16 20:36（Asia/Taipei）。先核讀既有 PR #184，補正其驗收證據與現場狀態推論。此份為只讀評估，未啟動 worker、產品服務或本機瀏覽器，也未修改 runtime。

## 1. 結論

驗收工具確有進展：#149 已合併來源綁定的 UX5 runner；#181 候選已在 GitHub Actions 跑出同候選 Chrome 正／負例、59 項 runner 測試與 822 項 Node/DOM 測試。主分支 dev 尚未包含 #181 的 CI 接線。

可查的 v5 瀏覽器實證仍只涵蓋 **S00.1 客服工作清單的讀取及篩選**，這一個 probe 的 PASS 不代表 S00.1 完整驗收。89 個正常流程、199 個例外群、60 個畫面模式及 7 條跨部門鏈，尚無完整同 SHA 驗收證據。不能把 1/355 換算為產品完成率，也不能把數百項 unit/DOM 測試相加成需求完成率。

原稿與工作包足以讓領域 owner 接續開發；目前應優先接上業務正常路徑與副作用證據，並保留已完成的例外恢復成果，避免只持續增加重試、查原筆等局部修復而未完成營運主線。

## 2. 實際 CI 核對

| 範圍 | 候選與實際 checkout | 已核對結果 | 不能推定 |
|---|---|---|---|
| #173 已合併的 MATCH | candidate `b1ea997d`；CI checkout `63f204fb`；merge `c80cd53d` | [run 49734676651 / job 153208786970](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49734676651/job/153208786970)：8 mocks、40 UX4、270 QA、837 module pytest，共 1,155 次頂層執行；另 77 UX4 子例。M01 的 17 項 DOM 案例 skipped。 | 不是 merge SHA 的完整 UX5 操作驗收，也未直接執行完整 Node/DOM batch。 |
| #166 已合併的 FOUNDATION | candidate `14d15144`；CI checkout `e01d798b`；merge `1d44f8f9` | [run 49731589913 / job 153198728820](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49731589913/job/153198728820) 同樣 1,155 次 pytest、17 skipped。 | 正文仍列 workbench.e2e 與 Windows 實機待驗；此 job 不足以補足。 |
| #181 尚未合併的 UX5 CI | product = tool = checkout = `f8f0f7aa` | [run 49786201894 / UX5 job 153381816054](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49786201894/job/153381816054)：59 pytest、822 Node/DOM，零測試跳過。Chrome 正例三寬，負例故意把 12 筆要求成 13 筆而失敗。 | 仍是合成資料與記憶體後端的 S00.1 局部 probe，未驗寫入業務鏈、持久化或正式 provider。 |
| #181 同 run 一般回歸 | 實際 checkout `1c913719`，是 PR 測試合併版本 | [job 153381816728](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49786201894/job/153381816728)：8 + 40 + 270 + 854 = 1,172 次頂層 pytest，另 77 子例，無略過。 | 這個 checkout 與 UX5 job 的候選 SHA 不相同，應分欄保存。 |
| #181 同 run 資料庫 | 實際 checkout `1c913719` | [job 153381816611](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49786201894/job/153381816611)：PostgreSQL 16，52 個業務斷言及 12 個 RLS/角色斷言通過。 | 不能擴張成全部產品流程的跨程序重啟驗證。 |

**17 項略過的原因已定位：** dev 的 `ci.yml` 先跑 module pytest，後安裝 admin npm 套件；`tests/modules/customer_identity_application/test_ui_contract.py:40–44` 缺 jsdom 即 skip。#181 將 npm 安裝提前並檢查 jsdom，該組由 56 passed / 17 skipped 變成 73 passed。這是實際 CI 缺口修正，應給予開發進度信用，但目前仍在候選 PR。

核對來源：[dev workflow](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/.github/workflows/ci.yml)、[#181 workflow](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/f8f0f7aa87778dcc6580ba13ba993fd41bc0d15b/.github/workflows/ci.yml)、[M01 skip 條件](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/tests/modules/customer_identity_application/test_ui_contract.py).

### 可重查的原始 log 片段

UX5 job 同時印出：

```text
expected=f8f0f7aa87778dcc6580ba13ba993fd41bc0d15b
checkout=f8f0f7aa87778dcc6580ba13ba993fd41bc0d15b
PARTIAL {'PASS': 1, 'FAIL': 0, 'BLOCKED': 0, 'NOT_RUN': 354}
PARTIAL ... acceptance: NOT_RUN
completed-count
FAIL {'PASS': 0, 'FAIL': 1, 'BLOCKED': 0, 'NOT_RUN': 354}
59 passed, 2 warnings
# tests 822
# pass 822
# fail 0
# skipped 0
```

工件 [16994061648](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49786201894/artifacts/16994061648)，530,166 bytes；API digest 為 `sha256:8dee16291c61be958add1a783a489d2f2b9d14267a0de92708eb681f3527761d`。本輪核對 API 元資料及實際 CI logs，未重新下載工件或再跑瀏覽器。正例收據 hash `cb034f544656923e41186d2807288f8b805d3bf09b01a6f06350f6a2d39c1192`，負例 `91db1b6c28cfd3a6ccca91794fa4e77615b88f9f12d3dcba66708b5b2427a367` 均見 job log。

## 3. 此 probe 確實走產品入口，涵蓋範圍仍受限制

- 產品由指定 Git SHA 匯出及建置，載入 `PlatformRuntime` 與正式 App。入口 `/admin/?as=service-agent#/work`，不是另外畫一個示範頁。
- 後端使用 `serve-workbench.py` 的合成客服案件與 synthetic providers；`provider_mode=synthetic`、`persistence_mode=memory`。
- 瀏覽器執行三種寬度 1280、1440、1600，900 高度，zh-TW、Asia/Taipei。測試搜尋及篩選 12 筆完成案件，核對原始 ID 與 outbox/事件計數不變。
- `browser.mjs:74–87` 拒絕任何非 GET/HEAD 請求。因此這個測試不可能證明承接、報價、簽章、退款等命令完成。
- `receipt.py:128,211–232` 只把 S00.1 接到 `browser.mjs::workbench`；其餘 354 列未選即 NOT_RUN，選取後因未登錄測試而 BLOCKED。程式明訂 probe 只是 S00.1 的小部分，維持 PARTIAL/NOT_RUN。
- 完整 v5 Windows Edge、11 共用狀態在各領域的行為、跨角色隔離、真資料持久化、重啟、併發及外部 provider 驗收仍應分開收證。既有舊版 Windows/UX4 文件不得直接換標目前 v5。

來源：[run.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/tests/e2e/ux5_uat/run.py)、[browser.mjs](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/tests/e2e/ux5_uat/browser.mjs)、[receipt.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/tests/e2e/ux5_uat/receipt.py)、[產品合成 fixture](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/tests/serve-workbench.py).

## 4. 修正 NOT_IMPORTED 的判讀

`project/ux-v5-tasks.json.execution_review.version=2026-12-15.1`，內含昨天這次資料交付的 `runtime_import_status=NOT_IMPORTED`。昨天 runbook 第 11 行已解釋：該次文件提交沒有執行匯入，現場狀態為 NOT_OBSERVED。

因此今天應寫：

> 已有 UX5 任務與 worker 產出的 PR；本輪未讀取目前 live board、active release 與心跳，故現場執行／驗收狀態未觀察。靜態 manifest 的 NOT_IMPORTED 是前次文件交付記錄，不能據此判定目前沒有派工。

例如 #166 ReviewBus 正文記錄任務 owner Claude，但靜態 manifest 的 FOUNDATION 預排 owner 是 Codex2；這足以說明不可拿 manifest 覆蓋現場角色。PR 正文也是歷史快照，不能當即時心跳。

`seed_tasks.py` 仍讀 `tools/development-orchestrator/config/project-tasks.json` 的 14 個基礎模組任務，並非 UX5 的 24 項清單。其 CLI／seed 檔在 #132 後未改動，既有 native dispatch runbook 可沿用。先讀 live/archive、分類 KEEP/ATTACH/ADD/REVIEW，再按已核定 CLI 接回；不可無條件重播 assign。

runtime 檔被 .gitignore 排除，GitHub tree 未包含真實 `ai-status.json`／`orchestrator-state.json` 或 `project/ux-v5-evidence/` 下的完整驗收檔。這是本輪證據可見度限制，不代表現場沒有運作。

來源：[manifest](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/project/ux-v5-tasks.json)、[原 runbook](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/project/reviews/2026-12-15-ux5/supervisor-runbook.md)、[seed](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/tools/development-orchestrator/config/seed_tasks.py)、[gitignore](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/.gitignore).

## 5. 三組已承接但舊 PR 尚開啟

| 舊 PR | 已合併承接 PR | 核對結果 | 接回動作 |
|---|---|---|---|
| #131 `441a8eec` | #163 candidate `2b67069d`；merge `83d22cd8` | 舊 head 是新 candidate 祖先；4 個 changed paths 的 candidate→merge 零差異；merge 已在 dev。 | 會員授權／恢復修復已承接；原 UC09/10 與真實驗收仍由 MEMBER 承擔。 |
| #148 `d9ff2a39` | #165 candidate `d0ccf728`；merge `32222c6c` | 同樣通過祖先、4 檔內容相同、merge reachable 核對。 | 不再把 #148 舊 review findings 當作未接手的新工作；KPI 全部商業資料／實機驗收仍未因此完成。 |
| #160 `04d3a967` | #173 candidate `b1ea997d`；merge `c80cd53d` | 同樣通過祖先、4 檔內容相同、merge reachable 核對。 | 保留 #173 正式入口 identity 接線，勿回頭重做已修復的 stale-roster 路徑。 |

**核對方法：**

1. `git merge-base --is-ancestor OLD_HEAD NEW_CANDIDATE`：三組均退出 0。
2. `git diff-tree --no-commit-id --name-only -r MERGE` 取得各 PR 的 4 個 changed paths。
3. `git diff --name-only NEW_CANDIDATE MERGE -- PATHS...`：三組皆空。
4. `git merge-base --is-ancestor MERGE DEV`：三組均退出 0。

dev 使用 squash 整合，舊 head 本身不是 dev 祖先；不能只查 old→dev 的 ancestry 就誤判成果未合併。新 PR 正文與目前測試檔另明載 #131/#148/#160 承接歷史。

Supervisor 應先重新讀取舊 PR head 與 live task/candidate，確認無新提交或未接走的工作，再把舊 PR 標為 superseded 並走既有程序關閉；保留 commits、review 歷史及父任務完整驗收。**本輪只提出清理依據，未關閉任何 PR 或改任務。**

來源：[#163](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/163)、[#165](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/165)、[#173](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/173)，以及 [MATCH 接線核對](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/tests/modules/matching/ux5-document-reload-recovery.md)、[KPI 接續證據](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/tests/modules/analytics/ux5-snapshot-evidence.md).

## 6. 剩餘工作及完成條件

| 工作 | 接回 | 具體內容 | 完成條件 |
|---|---|---|---|
| CI 候選整合 | UAT-PREP / CI steward | 核對 #181 同候選獨審，正常合併；保留失敗證據與零 silent skip；修正已知舊 delivery layout fixture 過時問題交原 owner。 | merge 後同 SHA 受影響驗收；59/822 仍實跑，不能放寬 gate。 |
| 領域 browser 接線 | 各 UX5 owner，UAT 協調 | 用既有 355 個原始 ID 對應實際 route/actor/action/business record；按工作包完成正常、例外、退回與恢復。 | 每個聲稱完成的子流程具有操作、原件讀回、副作用與權限證據。 |
| 七條業務鏈 | UAT / 所涉領域 owner | 共用合成世界串起會員、研究、商機報價、服務、財務、AML、恢復；不要另建一套 demo 入口。 | 七鏈皆以同整合 SHA 執行，帳務／權益／簽章版本／audit outbox 可追溯。 |
| 合併後驗收 | UAT / 各 owner | 保存 candidate、CI checkout、merge、operational_acceptance_sha 分欄；目前 exact c80 head Actions 查詢 0 runs。 | 有該 merge 的受影響操作驗收；不用 PR 測試合併版本假代。 |
| 現場接回及舊 PR 清理 | Supervisor | 讀目前 live/archive、保留角色與候選，套三組承接關係，附新文件引用。 | 可查的去識別接回收據；沒有重設 active 卡或重複派工。 |
| 發布判讀 | Supervisor / UAT | `PlatformRuntime.readiness.release_gate_passed` 僅表示 14 模組正常載入；與全產品發布門檻分開。 | 不因 synthetic 模式回傳 true 或 CI 全綠就宣稱可正式營運。 |

目前 dev workflow 只對 main push、PR、workflow_dispatch 觸發。exact c80 head 無 run 不等於 CI 故障，也不能推定其他環境完全沒有驗收；本輪只是沒有取得同 merge 的完整產品驗收證據。[readiness 實作](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/longhao_platform/app.py) 中 `complete = loaded == 14 and not broken` 即為 `release_gate_passed` 的計算式。

#158 的限時接單暫緩已合併，但 live active release、maintenance lease、心跳與派工紀錄未讀取，不能宣稱目前已啟用或暫停。#166/#173/#163/#165/#181 的 GitHub reviews API 本輪回傳空陣列；內部獨審可能在另一流程保存，不據此否定已發生的審查，也不補造核准。

## 本輪交付與限制

- `acceptance-review.json` 提供精確 SHA、run/job、log 片段、artifacts 元資料、三組 PR 的承接檢查與可任務化剩餘項目。
- 原始 job logs 存於 scratch 的 `acceptance-source/job-*.log`，只供本次核對；公開交付用 GitHub job URL 及去除環境資訊的片段。
- 未執行本機產品／瀏覽器測試；未檢查 VM runtime；未改 worker、權限、外部串接、CI 或產品程式。
