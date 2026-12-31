# UX5-MATCH｜UC-03 差異表與驗收證據

規格為 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md)，設計為 `440793a2:docs/ux-v5/` 的 UC-03、S03.1、S03.2。本檔對照已合併的 UX4-MATCH 與 MATCH-DEV-2 至 DEV-21，只補剩餘差異。首輪候選 `d7614a04` 獨審退回 5 項，處理結果見[第二輪退修](#第二輪退修)。

**續做規則（2026-12-31 起）：** 續做留在 `claude/ux5-match-clean`，以一般合併同步 `origin/dev`，不回到 `claude/ux5-match`。該分支含獨審者 Antigravity2 於 12/24 的舊提交，會使其無法獨審。舊分支只供追溯。

## 2026-12-31 完整檢查 S03.1 拒絕逾時

Antigravity2 已核准 `675dedfb57bca1cbc31edc6948b1eae8836cf5af`，但同 SHA 完整檢查 [52941215880](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52941215880) 的 `ux5-uat` 失敗，其餘必要工作成功。失敗步驟為 S03.1 Chrome 探測，1280、1440、1600 三個寬度都停在 `denied` 階段，60 秒逾時。產品及測試修正版為 `7476728462b4531b1ddc5c9d3a679a4cd6b669ad`，之後只更新本檔。探測腳本、API、事件、RBAC 與 migration 皆未改。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版 → 修正版 | 命令與結果 | 未驗項與限制 |
|---|---|---|---|---|
| 切換為 `sales` 後，評估讀取的 403 交換沒有結束（驗收 2、6） | [MatchingScreen.tsx](../../../apps/admin/src/features/matching/MatchingScreen.tsx) 的 `readAssessment`。`75b60381` 讓宿主改用它，遇拒絕即拋錯，沒有讀回應正文。[matching.mjs](../../e2e/ux5_uat/matching.mjs) 的 `exchange` 收到 403 後等正文，因此逾時。失敗截圖已正確顯示「無權限」且沒有原案資料。修正為在背景讀完正文，不顯示內容，也不等它才隱藏原案 | 正文未讀完，**23 過 1 敗** → **24 過、0 敗、0 略過** | [原案組](../../../apps/admin/tests/matching-context.test.mjs)新增 2 例。「正文須讀完」在 `675dedfb` 的產品碼失敗，修正後通過。「正文未結束仍立即顯示無權限」新舊版都通過，用來防止改成等待正文 | 本機為 JSDOM 與合成 HTTP。真實 Chrome 結果以新候選的 `ux5-uat` 為準，記在 PR #756 |

| 在 `74767284` 執行的檢查 | 結果 |
|---|---|
| `node --test tests/modules/matching/*.test.mjs apps/admin/tests/matching*.test.mjs` | 235 過、0 敗、0 略過，exit 0 |
| TypeScript、管理台建置、`python3 scripts/validate_docs.py`、`git diff --check` | 各 exit 0 |

本輪沒有改 Python，未重跑 Python 套件。其他未解項仍見[全部未解項](#全部未解項)。

## 2026-12-31 正式宿主接回

Antigravity2 獨審 `ef01ee1716e16f03aebd0ec102269306d385fea1`（[#756](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/756)）退修一項：正式宿主沒有接回撤權遮蔽，預設測試又先套補丁，蓋住了 17 項失敗。獨審判定宿主屬本卡範圍。本輪合併 `dev@b2751ba98a5ebc659ab1bcf4b32ce76c3b9289eb` 後修正，產品及測試版為 `75b6038162125e9b29260ace8b9322d230515e58`，之後只更新本檔。API、事件、RBAC、migration 與正式政策皆未改。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版 → 修正版 | 命令與結果 | 未驗項與限制 |
|---|---|---|---|---|
| R1：撤權或名冊複核失敗後，外層仍顯示原案摘要（驗收 2、3） | [suitabilityMatching.tsx](../../../apps/admin/src/screens/suitabilityMatching.tsx) 是 `MatchingScreen` 唯一的產品呼叫端。改用共用的 `readAssessment` 讀原案，已綁定原案的摘要與錯誤訊息只由 `renderDetail` 顯示 | 正式宿主 **1 過 17 敗，exit 1** → **18 過、0 敗、0 略過，exit 0** | 命令 1。舊版在 `ef01ee17` 以 `MATCHING_LIVE_HOST=1` 執行。另把新測試檔放進未修宿主 `ed9e4f64` 的副本，同為 1 過 17 敗 | JSDOM 與合成 HTTP |
| R1：測試先套補丁才驗（驗收 6） | [撤權測試](ux5-revocation-boundary.test.mjs)直接匯入 [matching-host.mjs](../../../apps/admin/tests/matching-host.mjs)，移除暫存副本、套補丁與兩個環境開關。18 例的案例與斷言未改。刪除 `handoff/revocation-host.patch` | 預設執行測的是補丁副本 → 測的是交付的宿主 | 搜尋補丁檔名與兩個開關，程式及測試 0 筆，只剩本檔的歷史紀錄 | 無 |
| 保留行為：無 id 查詢、初始拒絕、其他角色（驗收 2、6） | 無 id 與非審查角色仍直接顯示 `SuitabilityDetail`。原案讀取失敗時不掛載匹配 | [原案組](../../../apps/admin/tests/matching-context.test.mjs)新增 1 例：`sales` 只讀授權評估、403 時不顯示、沒有匹配操作，審查員獨立入口保留說明。新舊宿主都通過。初始拒絕與錯誤 ID、版本沿用既有案例 | 命令 2、3 | 同上 |
| requestScope 與命令收據核對 | `MatchingScreen.tsx` 本輪未改 | 回歸通過 | 命令 1、2 | 無 |
| `operational_acceptance_sha` | 需合併版 SHA | 未登錄 | 未執行 | 待獨審、同 SHA 完整 CI、合併後重驗與 PG16 多連線 |
| `ux_v5_acceptance_report` | 需同版瀏覽器原件 | 未登錄 | 未執行 | 待 Windows Chrome、Edge 繁中 1440×900 原件 |

| 在 `75b60381` 執行的檢查 | 通過 | 失敗 | 略過 | exit |
|---|---|---|---|---|
| 1. 正式宿主撤權邊界 | 18 | 0 | 0 | 0 |
| 2. 前端匹配整組，含上列 18 例 | 233 | 0 | 0 | 0 |
| 3. `matching-context` 以 412、413 前綴各跑一次 | 各 22 | 0 | 0 | 各 0 |
| 4. 訂閱前端 | 127 | 0 | 2，需 hosted Chrome | 0 |
| 5. `tests/modules/matching` | 382 | 0 | 13，需 hosted PG16 多連線 | 0 |
| 6. 離線收據、KYC、M02 服務範圍 | 66、38、7 | 0 | 0 | 各 0 |
| 7. QA 匹配、殼層及工作台，另加 `qa/test_ux_v5_subscriptions.py` | 39、21 | 0 | 0 | 各 0 |

TypeScript、管理台建置、UAT 腳本語法、契約（359 操作、703 schema、83 事件）、產生器一致性、模組載入、文件、SQL 語法及 `git diff --check` 各 exit 0。文件檢查在更新本檔前曾因補丁連結失效而 exit 1，修正後通過。Vite 仍提示主檔大於 500 kB。環境為 Node 22.23.5、Python 3.12.3，前端為 1440×900 繁中 JSDOM。

```bash
node --test tests/modules/matching/ux5-revocation-boundary.test.mjs
node --test --test-concurrency=4 apps/admin/tests/matching*.test.mjs tests/modules/matching/*.test.mjs
node --test --test-concurrency=4 apps/admin/tests/subscription*.test.mjs
node apps/admin/node_modules/typescript/bin/tsc -p apps/admin/tsconfig.app.json --noEmit --tsBuildInfoFile "$TMPDIR/ux5-match.tsbuildinfo"
npm run build --prefix apps/admin
```

第 3 項命令見[412 前綴](#2026-12-30-w05-412-測試等待條件)，省略 `--test-name-pattern`。第 5 至 7 項用 [`run_matching_suite`](#本輪重現及檢查)分程序執行。

### 全部未解項

| 項目 | 現況 | 解除條件 |
|---|---|---|
| 同版完整 CI | 未執行 | 獨審核准後對同一 SHA 執行，含 PG16 及 S03.1 的 Chrome 探測 |
| PG16 多連線、Windows Chrome／Edge 的 UC-03 完整原件 | 未執行。[ux5-match-windows.yml](../../../.github/workflows/ux5-match-windows.yml) 及其工具把 `PRODUCT_SHA` 固定在 `562b9208`，直接執行只會測到舊產品 | 工具檔不在本卡寫入範圍。合併後由 Supervisor 安排改綁新合併版，再依正式入口執行 |
| 兩項正式驗收 | 未登錄 | 上兩列完成後由原生獨立驗收判定 |
| 差異表仍為部分符合：C-1、C-3、產品限制、目前有效服務、查看可申辦服務、釐清附件、對客處理說明、完成釐清並重評 | 本輪未變，原因見[子流程](#子流程差異表)與[欄位](#畫面欄位與操作差異表)兩表 | 需上游資料來源、UC-04 結案命令或核定模板 |
| 門檻、重評週期、人工覆核範圍、逾期通知範本與期限 | **TBD** | 業務核定。正式通知通道另行介接 |
| 服務暫停原因提案 [SQL](../../../database/proposals/ux-v5/matching/service-suspension-reasons.sql) | 尚未套用正式庫 | migration owner 套用 |

## 2026-12-31 乾淨分支重整

**本節為 `ef01ee17` 的紀錄。** 宿主歸屬已判定由本卡接回，結果以上節為準。當時交審為 [PR #756](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/756)，分支 `claude/ux5-match-clean`，基準 `dev@5a0b7bcb048a9f1f015ceb3748c8b2c59d013e5e`。[#734](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/734) 依使用者 2026-12-30 的決定關閉，原因是分支歷史，不是審查退修，也不是 CI 失敗。#734 的快檢不沿用。

從 #734 的 `955eded1c7ff86a619aa566c3993a0d6848e1c3a` 搬入相對 dev 的 6 檔，成為產品及測試版 `dd3271ae429873baa1d87170c9dc1e8855866ddf`。之後的提交只更新本檔，最終候選 SHA 見 PR 與交審紀錄。實作者為 Claude 與 Codex。搬入時 6 檔與來源逐位元相同，其餘檔案的差異與 `b9898150..5a0b7bcb` 的 dev 新進內容一致，`matching-context.test.mjs` 的修改已由 #733 進入 dev。

| 在 `dd3271ae` 執行的檢查 | 通過 | 失敗 | 略過 | exit |
|---|---|---|---|---|
| 前端匹配整組，含 `MATCHING_CHECK_TYPES=1` 及套用隔離宿主補丁的 18 例 | 232 | 0 | 0 | 0 |
| **正式宿主，`MATCHING_LIVE_HOST=1`** | **1** | **17** | 0 | **1** |
| `matching-context` 以 412、413 前綴各跑一次 | 各 21 | 0 | 0 | 各 0 |
| 訂閱前端 `subscription*.test.mjs`，dev 新版 `onboarding.tsx` 引用匹配元件 | 127 | 0 | 2，需 hosted Chrome | 0 |
| 離線收據、KYC、M02 服務範圍 | 66、38、7 | 0 | 0 | 各 0 |
| `tests/modules/matching` | 382 | 0 | 13，需 hosted PG16 多連線 | 0 |
| QA 匹配、殼層及工作台，另加 `qa/test_ux_v5_subscriptions.py` | 39、21 | 0 | 0 | 各 0 |

TypeScript、`git archive` 副本的管理台建置、UAT 腳本語法、宿主補丁 `git apply --check`、產生器一致性、契約、文件、模組載入及 `git diff --check` 各 exit 0。環境為 Node 22.23.5、Python 3.12.3，前端為 1440×900 繁中 JSDOM 與合成 HTTP。命令見[下節](#2026-12-30-名冊複核失敗時撤下原案)、[412 前綴](#2026-12-30-w05-412-測試等待條件)與 [`run_matching_suite`](#本輪重現及檢查)，訂閱兩組如下。

```bash
node --test --test-concurrency=4 apps/admin/tests/subscription*.test.mjs
run_matching_suite --import-mode=importlib --rootdir=. qa/test_ux_v5_subscriptions.py
```

| 未結事項 | 現況 |
|---|---|
| 正式宿主與補丁 `ef01ee17:tests/modules/matching/handoff/revocation-host.patch`的驗收歸屬 | **待獨審判定。** 17 敗都停在同一斷言：拒絕後外層適合度摘要仍在畫面上。補丁在新基準仍可套用，本卡未修改 `apps/admin/src/screens/` |
| 同版完整 CI | 獨審核准後對同一 SHA 執行 |
| PG16 多連線、Windows Chrome／Edge 繁中 1440×900 原件 | 未完成 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 均未登錄，待合併後重驗 |

以下各節為歷次紀錄，其中的 SHA、PR 及分支指當時版本。

## 2026-12-30 名冊複核失敗時撤下原案

Codex 額度用盡後由 Claude 接手，`claude/ux5-match` 從 `6eb8d2b2` 快轉到 `codex/ux5-match` 的 `29fa12d3`，保留全部歷史。以下各項都由接手者在 `29fa12d3` 重跑，沒有沿用前手的結果。API、事件、RBAC、migration 與正式政策皆未改。

| 觸發／驗收項 | 正式呼叫與修正 | 舊版 → 修正後 | 驗證與限制 |
|---|---|---|---|
| 重新查詢、送出釐清前、重播前或查契約影響時，身分名冊回 401、403、503 | [MatchingScreen.requestScope](../../../apps/admin/src/features/matching/MatchingScreen.tsx) 是三處呼叫共用的身分複核。名冊無法取得時視為未確認權限，撤下原案。請求被取消時照舊拋出，不影響較新的畫面 | `4fb355c6` 五例仍留原案 → 全部撤下，只留通用說明、參考代碼和「查詢」 | [撤權回歸](ux5-revocation-boundary.test.mjs)的 7 例，已套用隔離宿主補丁。名冊不存在（404）舊版已正確，留作對照 |
| 名冊的角色欄位不是陣列 | 同上，角色須為陣列且含 `suitability_reviewer` | 舊版以字串比對通過，多送 1 個合成 POST → 0 POST | 合成名冊，未觀察到正式端點回錯格式 |
| 重播前複核失敗後復權 | 原鍵留在原分頁。復權先重讀評估與匹配，讀到「已登記釐清」也不解鎖，明示重播收到原收據才清鍵 | 新增案例 | 兩次 POST 的 URL、鍵、If-Match 及內容相同 |
| 正式宿主外層摘要 | SERVICE 持有 `apps/admin/src/screens/`，本卡只交補丁 `ef01ee17:tests/modules/matching/handoff/revocation-host.patch` | `MATCHING_LIVE_HOST=1` 為 **1 過、17 敗**，exit 1 | **未完成**。接回後以同一命令重驗 |

```bash
node --test --test-name-pattern='無法核實審查員身分' tests/modules/matching/ux5-revocation-boundary.test.mjs
MATCHING_CHECK_TYPES=1 node --test --test-concurrency=4 apps/admin/tests/matching*.test.mjs tests/modules/matching/*.test.mjs
MATCHING_LIVE_HOST=1 node --test tests/modules/matching/ux5-revocation-boundary.test.mjs
```

- 第一行在 `4fb355c6` 的 `git archive` 副本放入新版測試檔執行，1 過 6 敗，exit 1。在 `29fa12d3` 為 7 過，exit 0。
- 第二行 232 過、0 敗、0 略過，exit 0，含隔離補丁 18 例及其 TypeScript。1440×900 繁中 JSDOM，HTTP 為合成回應。
- 原宿主 TypeScript、`git archive` 副本的管理台建置、`node --check tests/e2e/ux5_uat/matching.mjs`、`git apply --check` 宿主補丁各 exit 0。
- Python 以下方 `run_matching_suite` 分程序執行：離線收據 66、KYC 38、matching 382、M02 服務範圍 7、QA 與殼層及工作台 39，合計 532 過、0 敗、13 略過，各 exit 0。13 項均需 hosted PostgreSQL 多連線，本機未執行。
- 正常合併 `dev@b9898150`（#735）後為 `cccb282203e0dcb326576accfd23768135319fd3`，相對合併前只多 `qa/test_ux_v4_crm.py`。在該版重跑 CRM 8 過，前端整組 232 過，`matching-context` 以 412、413 前綴各 21 過，均 0 略過、exit 0。上列 Python 五組的輸入未變，沒有在合併後重跑，由完整 CI 覆蓋。
- 未驗項：正式宿主接回、PG16 多連線、Windows Chrome／Edge 同版原件。`operational_acceptance_sha`、`ux_v5_acceptance_report` 均未登錄。

## 2026-12-30 W05 原筆收據與正式宿主複驗

基準 `dev@287bdc8b1a5fb90ffef316f8f27e7a5f00068a04`。保留 [#734](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/734) 的 412 等待修正。以下使用原生 `codex/ux5-match` 的產品及測試版 `851bd8550e9ba959719b95eaf39b98eb532ad84b`。API、事件、RBAC、migration 與正式政策皆未改。完整逐項對照見[三流程與六例外](#子流程差異表)、[八態](#畫面狀態差異表)、[欄位和操作](#畫面欄位與操作差異表)與[既有限制](#需要先知道的事)。

| 觸發／驗收項 | 正式呼叫與修正 | 舊版 → 修正後 | 驗證與限制 |
|---|---|---|---|
| UC-03-A／B 的請求釐清收到其他評次、其他評估或未登記的 200 | [MatchingScreen.command](../../../apps/admin/src/features/matching/MatchingScreen.tsx) 對 `/evaluations` 的 `request_clarification` 同時驗 `evaluation_version`、`assessment_ref` 及 `clarification_requested`。正常畫面採已讀回的評估引用，核對舊案採原案或缺 Profile 的空引用 | `760596fa` 及 `1b030aac` 三例皆誤清原鍵 → 修後三例均保留原鍵且鎖住新操作，明示重播收到正確收據才解鎖 | [原筆收據測試](ux5-clarification-case.test.mjs)，合成 HTTP 故意回錯資料，未觀察到正式 API 回錯收據 |
| UC-03-B／C 的專業判斷收到同客戶其他評次的 200 | 同一個 `command` 送 `/clarification` 時，原有客戶、版本與重播標記檢查外，正常送出及重播都核對送出評次 | 同兩版各一例誤清原鍵 → 正確保留。四例均在首送及第一次重播收到錯誤收據。即使 GET 已顯示結果也不能代替原收據。第二次明示重播才承認，三次 POST 的 URL、鍵、If-Match 11 及內容相同 | 合成收據無法證明資料庫寫入數。後端 [MatchingService](../../../apps/api/src/modules/matching/service.py) 的 `staff_command`、`record_judgement` 都作用於既有評次，只有 `evaluate` 能另起評次。`_command` 先核對已存收據再比對版本 |
| 整頁撤權及僅契約來源拒絕 | [原案撤權測試](ux5-revocation-boundary.test.mjs) 新增 `MATCHING_LIVE_HOST=1`，直接測 checkout 的管理台來源，不套補丁。復權另測換租戶或 KYC 送件 | `50674841` 和 `851bd855` 的原宿主各 **1 過、10 敗**，exit 1。十例都停在整頁仍有適合度摘要。僅契約來源拒絕應保留評估，該例通過。接回預演 **11 過**，exit 0 | SERVICE [#673](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/673) 的 `fa685e56` 也仍使用宿主 `b9604db6`。唯一寫入者須接回補丁 `ef01ee17:tests/modules/matching/handoff/revocation-host.patch`，再以原宿主模式實跑。未改共享畫面或重套退款測試補丁 |
| `operational_acceptance_sha` | 舊完整 CI 的 CRM 月份失敗見下節及 [#735](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/735) | 未登錄 | 待同步後獨審、新 SHA 完整 CI、合併後的 PG16 多連線、恢復與停售接合 |
| `ux_v5_acceptance_report` | [#733](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/733) 的產品固定在 `562b9208` | 未登錄 | 待上述整合版 Windows Chrome、Edge 1440×900 繁中原圖、請求、收據與未參與者核驗 |

### 重跑原筆收據和接回預演

Node 22.23.5，正式 App、1440×900 繁中 JSDOM，HTTP 合成。工作樹紀錄位於 `.artifacts/UX5-MATCH/`。可攜證據以本表、入庫案例及 PR 為準。

```bash
node --test --test-name-pattern='原筆收據：' tests/modules/matching/ux5-clarification-case.test.mjs
node --test --test-concurrency=2 --test-name-pattern='原筆收據：|uses the original command' tests/modules/matching/ux5-clarification-{case,drawer}.test.mjs
MATCHING_CHECK_TYPES=1 node --test --test-concurrency=2 apps/admin/tests/matching*.test.mjs tests/modules/matching/*.test.mjs
MATCHING_LIVE_HOST=1 node --test tests/modules/matching/ux5-revocation-boundary.test.mjs
```

- 在 `1b030aac47a1936e961eb97b9973deb88926a7ad` 執行首行，另把新版案例放進 `760596fa98530fc828b3253586489614ea04960e` 的 `git archive` 管理台副本執行相同命令。各 0 過 4 敗，exit 1，預期保留一筆卻為零，見 `receipt-repro.log`、`receipt-760596fa.log`。兩版產品 blob 都是 `2e14d47f`。
- 修正後第一次選測 2 過 4 敗，exit 1。三例等待誤中預查已顯示的「已登記釐清」，改等第三次 POST 且重播按鈕消失。另有[抽屜測試](ux5-clarification-drawer.test.mjs)的舊收據回未登記，改為評次 4 已登記，後續 GET 取得可再次釐清的評次 5。保留按鈕、請求順序、鍵、版本和內容斷言。重跑第二行 6 過，exit 0。見 `receipt-after-first.log`、`receipt-after.log`。
- 第三行 225 過，0 敗、0 略過，exit 0。含隔離補丁 11 例及其 TypeScript，見 `dom.log`。第四行才是未套補丁的結果，見 `live851.log`，不可用前三行取代。原版 TypeScript、管理台封裝、`node --check tests/e2e/ux5_uat/matching.mjs`、`python3 -B -m longhao_platform.main --check` 分別 exit 0，載入 14 個模組。管理台取 `git archive 851bd855 apps/admin` 後連結相依，`npm run build --prefix apps/admin` 的 Vite 提醒主檔大於 500 kB。
- 以 `git merge-tree --write-tree 851bd855 fa685e569592d3e55601ef3fdb5d62a2d2153764` 得 `687f0b127b82501ee6020d347c588fbb0a678d06`。在該樹的管理台及匹配測試暫存副本執行 `git apply --check` 和 `git apply --whitespace=error tests/modules/matching/handoff/revocation-host.patch`，確認宿主 blob `c26bd313`。第四行再加 `MATCHING_CHECK_TYPES=1`，11 過、0 略過，exit 0，見 `service-live.log`。第一次前綴測試副本缺 `tsconfig.node.json`，建置 exit 1，未進案例。由同樹補齊設定後依下方 [412 命令](#2026-12-30-w05-412-測試等待條件)跑整個 `matching-context.test.mjs`，412、413 各 21 過、0 略過，exit 0。見 `prefix-412.log`、`prefix-413.log`。無正式合併或修改 SERVICE 分支。

## 2026-12-30 原案撤權與復權

**本節為接回前的紀錄，現況見[正式宿主接回](#2026-12-31-正式宿主接回)。** [#733 工具的 phase 8 記錄](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/9cda85cf4d984c42a63332b3b3b1926bc9f08480/tools/ux5-match-windows/README.md) 指出，重播預查 403 後雖然沒有 POST，原案識別資料和適合度摘要仍在。以下結果分開記錄原宿主及套用補丁的正式 App。兩者都只在 1440×900 繁中 JSDOM 驗證，HTTP 使用合成回應。

- 基準為 `dev@287bdc8b1a5fb90ffef316f8f27e7a5f00068a04`。派工的 `codex/ux5-match` 由 `82772df911be80fd516dfae651704e36f5cbcd61` 快轉到 [#734](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/734) 的 `claude/ux5-match@6eb8d2b2d2fc4868d6aab0b68ce1ae37a6653697`。原生 worker 只有本次 Codex，無舊工作樹、同案 stash 或待存的受追蹤變更。派工目錄原有的相依連結未納入 Git。下方 W05 等待條件和前輪歷史均保留。
- 核對主庫外 `../longhao-follow-1230-32/packet/matching/` 的 README、`view.patch`（SHA-256 `8c971bf0544eff69ca9a14b97eadc958335e870e09d90c1de2f9252d05560ef2`）、`tests.patch`（`c7d826a2472ca983d6d12659964e10ce8deafba0b3247226c30341d2cb9b0ff4`）與 `verify.sh`。兩補丁對原候選可套用。只將測試草稿套到暫存測試檔重現，未執行整庫複製或採計草稿的通過數。入庫改用同一個摘要顯示位置，重查另驗原案歸屬，測試獨立於 SERVICE 檔。
- 前輪核對從 UX4 [#85](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/85) 的 `cc4e74878659352138570b7bbbeff4cd2379171c`（手填客戶、硬條件、歷史唯讀）到 DEV–DEV-21、#561、#613、#654、#700、#727、#734。沿用[三條子流程逐步與六項例外](#子流程差異表)、[八態與共用互動](#畫面狀態差異表)、[欄位及操作](#畫面欄位與操作差異表)和[完成結果](#完成結果)。DEV-22、23、24 是取證工具。本次沒有改變會員選擇、硬條件先於偏好、拒絕推銷、更正、服務歸屬與歷史判斷。正式門檻、週期及人工覆核範圍仍待核定，原有[相依與限制](#需要先知道的事)保留。

### 原案撤權差異與測試

[新回歸](ux5-revocation-boundary.test.mjs)最先提交於 `88d8d24af7958fb3a224463360bddb26cbd66d67`，當時產品及宿主與 #734 完全相同。草稿與入庫反例分別跑出 0 過、4 敗、0 略過，exit 1。四次皆停在拒絕後仍有 `#conditions` 或 `.m03-stack`。修正與測試版為 `cfee3642d638fe0e94591644740931d6d84a267d`。

| 觸發／位置 | #734 原因 | 隔離補丁的結果與證據 | 未接回的限制 |
|---|---|---|---|
| 360 → S03.1，UC-03-A | Customer360「開啟適合度評估」→ UI-08。摘要及查詢欄在拒絕狀態外 | 先填 S03.2 理由再關抽屜。查詢 403 撤下資料，按「查詢」依序 GET 原評估與匹配。等待時無摘要，成功後顯示重讀條件且草稿清空，0 POST | 原宿主仍留摘要 |
| 申請 → S03.1，UC-03-B | 公司承接決定 → SuitabilityHistory「查看評估」→ 同一路由 | 同上。核對整頁文字、所有元素屬性、輸入值、抽屜、連結及操作，拒絕只保留通用原因、參考代碼和查詢 | 原宿主仍留摘要 |
| 歷史釐清，UC-03-B／C | `load/readOriginal` 核對 v1 舊鍵的第 3 次評估時拒絕 | 歷史 403，0 POST。復權查原案、目前及歷史，明示重播後再讀目前與歷史才 POST。原鍵、If-Match 10、request_clarification，收據已重播才解鎖 | 原宿主仍留摘要 |
| 重評回應遺失，UC-03-C | `command` 在 A 已換 B 後預查被拒 | 原 evaluate 已送 1 次，預查 403 至復權查完增量 0。明示重播再查目前及第 4 次原評估，原路徑、鍵、If-Match 11 和內容完全相同，確認收據才清鍵 | 原宿主仍留摘要 |
| 其餘讀取及拒絕界線 | `denyView` 收到 EvaluationFacts、ClarificationDrawer、MatchingMetrics 或 ContractImpactPanel 的整案拒絕 | 釐清 404、歷史 404、統計 401、契約 403 都撤下原案。僅 `matching_contract_access_denied` 保留授權評估。重讀原案 404、換客戶／申請／版本、ETag 不符或匹配 503 均保持遮蔽，0 POST | 6 項合成案例，實機尚待接回 |
| #733 phase 8 同一客戶兩筆 S03.2 未決判斷 | `confirm_no_match` 兩次回應遺失後，新案預查 403 | 彈窗、摘要、兩鍵及兩個理由均隱藏。重載時只轉移 sessionStorage，原案及匹配重讀中仍遮蔽。先新後舊逐次明示重播，兩個 URL、原鍵、版本 13／11 及各自理由皆相符，未決 2 → 1 → 0 | 合成 HTTP，不能證明實際資料庫副作用 |
| `operational_acceptance_sha` | #734 完整 CI 失敗 | 未登錄。須在含 CRM 修正的候選通過新獨審、完整 CI、合併後重驗 | SERVICE、#733、PG16 及固定整合版本尚待核對 |
| `ux_v5_acceptance_report` | #733 的原件不能證明本次修正 | 未登錄。待同版 Chrome／Edge 繁中 1440×900 原圖、請求、收據和逐項結果交未參與者核驗 | 不沿用舊核准或把合成 DOM 當作瀏覽器通過 |

### SERVICE 接回位置

以下為接回前的安排。補丁內容已直接併入正式宿主，補丁檔與 `MATCHING_LIVE_HOST`、`MATCHING_CHECK_TYPES` 兩個測試開關均已移除。

宿主補丁 `ef01ee17:tests/modules/matching/handoff/revocation-host.patch`只對 `apps/admin/src/screens/suitabilityMatching.tsx` 的 `SuitabilityMatchingScreen`。宿主基準 blob `b9604db642b25027e7d733afbdfcd968ed5e87aa`，隔離套用後 `c26bd3134f9331c9ca85f5c1436b4ffcc7457dc1`。接回者在已含 [MatchingScreen](../../../apps/admin/src/features/matching/MatchingScreen.tsx) 的整合版本執行下列 `git apply --check`，再由 SERVICE 套用同一補丁。原案摘要與 ActionError 必須只由 `renderDetail` 產生，移除舊的並列顯示。未綁原案的獨立查詢、原評估讀取失敗及角色限制保留。現有 UI-08 註冊與兩入口不變。本次沒有寫入 `apps/admin/src/screens/` 或 `apps/admin/tests/`。

- `readAssessment` 共用 M03 GET，重查禁止快取，複核路由、ETag、正整數版本及原租戶、客戶、申請與 KYC 歸屬。未取得有效原案及匹配回應前不還原摘要。拒絕清除未送出的判斷及處理草稿，未知命令留在原分頁，未授權時不顯示。深連結本身仍在網址列。
- `requestScope` 與 `isTarget` 照舊覆核審查者、輸入與目前路由。只有讀回綁定原案可以在沒有輸入欄時開始。命令仍須明示操作，`command` 重播前再驗授權、評次、版本下限及引用。`kyc_suitability/service.py::get_suitability_assessment` 按租戶查原件，`matching/http.py::_staff/_command` 驗角色及標頭，`MatchingService._command` 先查原收據再比對版本。未改 API、RBAC、事件、migration、持久化或外部系統。
- 重跑最初的四例直接掛載 `cfee3642` 未接回宿主仍為 0 過、4 敗、0 略過，exit 1。這是宿主接回前的已知缺口。隔離測試在暫存目錄只取管理台來源、建置設定與實際掛載程式，成功套用補丁或驗證已接回的反向差異後才建置。

### 本輪命令及紀錄

Node 22.23.5、Python 3.12.3。以下指令在對應提交執行。最初四例可直接在 `88d8d24a` 執行第一個 Node 指令（省略型別環境變數）。工作樹的本機紀錄在 `.artifacts/UX5-MATCH/`，可移交的重現案例與結果在本檔及 PR。

```bash
git apply --check tests/modules/matching/handoff/revocation-host.patch
MATCHING_CHECK_TYPES=1 node --test tests/modules/matching/ux5-revocation-boundary.test.mjs
node --test --test-concurrency=2 apps/admin/tests/matching*.test.mjs tests/modules/matching/*.test.mjs
node apps/admin/node_modules/typescript/bin/tsc -p apps/admin/tsconfig.app.json --noEmit --tsBuildInfoFile "$TMPDIR/ux5-match.tsbuildinfo"
node --check tests/e2e/ux5_uat/matching.mjs
```

- `cfee3642` 上述各項 exit 0。測試使用封鎖網路的 Node 預載檔。全組 220 過、0 敗、0 略過（含補丁 10 項，勿重複相加）。擴充中曾有 9 過 1 敗，連續拒絕時測試讀到上一筆狀態。改為等待新 GET 的 loading 後才回覆，重跑 10 過、0 敗、0 略過，含隔離 TypeScript。原宿主 TypeScript 另過。紀錄 `before.log`、`repro.log`、`host-pending.log`、`sources.log`、`sources2.log`、`all-dom.log`。
- 加入雙未決回歸後，在 `960afc9557d97e79ba88b551bef3f7926c39639a` 重跑，全組 **221 過、0 敗、0 略過**，內含隔離補丁 11 項。單跑 11 項及隔離 TypeScript 均 exit 0，見 `final-dom.log` 和 `full-boundary.log`。產品與補丁均與 `cfee3642` 相同。
- 另在暫存管理台以原宿主 `npm run build --prefix apps/admin` 成功，Vite 有主檔大小警告。隔離套用補丁後，依下節 412 前綴命令，在同一 Node 測試入口依序匯入 `matching-context`、`matching-desktop`、`ux5-clarification-case`、`ux5-evaluation-recovery` 四個 .test.mjs。含歷史、跨客戶、未知、412 比較及重載，54 過、0 敗、0 略過，exit 0。見 `build.log`、`patched-412.log`。
- [#734 完整 CI 52589292829](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52589292829/job/162726282428) 的 QA 為 629 過、1 敗，exit 1。唯一失敗為 `qa/test_ux_v4_crm.py:261` 的歷史批次 6 與預期 7。[#733 完整 CI 52601196021](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52601196021/job/162767261052) 同樣 629 過、1 敗，exit 1。其 `9cda85cf` 工具的 `checkBinding` 固定產品 `562b9208`，舊版原件不能代替新整合版。只追 UX5-UAT-DEV-27 [#735](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/735)。合併後需正常合併 origin/dev 重驗，由 Antigravity2 獨審新 SHA，完整 CI 另驗所有工作及先前略過的步驟。
- `cfee3642` 本機補跑 `python3 -B -m longhao_platform.main --check`（ready 14）、上述建置、`python3 -B scripts/prepare_worktrees.py --base HEAD`（僅列 14 項計畫）、`git show --format= --check HEAD`、`python3 -B scripts/validate_contracts.py`（358 操作、702 schema、82 事件）均 exit 0。`python3 -B scripts/check_public_repository.py` exit 1，唯一報項為派工前已存在的未追蹤絕對連結 `apps/admin/node_modules`。確認這是唯一未追蹤項後，只在該次程序的 Git excludes 排除此連結，重驗 2,755 檔 exit 0。未刪改連結，完整 CI 仍須使用乾淨 checkout。

### Python 行為、原件及相依

沿用下方「原案改查後寫入另一客戶」的 `run_matching_suite`（Python 3.12.3，記憶體資料、行程內 HTTP）。收據、KYC、matching 由 `b63962fa676263f418f4bd634743d896f25de403` 開始，QA、M02 由 `cfee3642` 開始。執行期間後續提交只涉及匹配前端、宿主補丁、Node 測試及本檔。各組 Python 產品、測試、API、資料庫檔和收據工具均未變更。

| 指令參數（接在 `run_matching_suite` 後） | 通過 | 失敗 | 略過 | exit | 證據 |
|---|---:|---:|---:|---:|---|
| `tests/e2e/ux5_uat/test_matching.py` | 66 | 0 | 0 | 0 | `receipt.log` 離線收據，未開瀏覽器 |
| `tests/modules/kyc_suitability` | 38 | 0 | 0 | 0 | `kyc.log` 原評估及權限 |
| `--import-mode=importlib --rootdir=. tests/modules/matching` | 382 | 0 | 13 | 0 | `matching.log` 含 A／B／C、六例外、舊版本與跨戶、撤回、授權及離線 migration |
| `tests/modules/contracts_entitlements/test_ux5_matching_service_scope.py` | 7 | 0 | 0 | 0 | `scope.log` 服務暫停及恢復 |
| `--import-mode=importlib --rootdir=. qa/test_ux_v{4,5}_matching.py qa/test_ux_v4_shell.py qa/test_ux_v5_workbench_assignment.py` | 39 | 0 | 0 | 0 | `qa-separate.log` QA、殼層與工作台 |

合計 532 過、0 敗、13 略過。最後兩列若合用 importlib 在同一程序收集，M02 的 `from conftest import` 找不到本模組 fixture，收集錯誤 1、exit 2（`qa.log`）。依專案分程序執行的結果如表，未修改測試或跳過斷言。Starlette 的 httpx 棄用提示保留。13 個略過分屬 `test_ux5_matching_migration.py` 5 項、`test_ux5_postgres_recovery.py` 8 項，均要求 hosted PostgreSQL 多連線。離線可驗編號 0008 與暫停來源提案，未在本機啟動資料庫或套用正式 migration。

截至本次紀錄，#735 的[快檢 52610900001](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52610900001) 成功，尚未合入 dev。#733 已前進至 `456249f5eee037373b0569709a3060cd23e56ab8`，`checkBinding` 仍固定舊產品版本。上述兩卡均由各自 owner 處理。完整推送 HEAD 與實際 PR head 分列於 #734 的本輪紀錄，等待同步後再鎖新候選。

## 2026-12-30 W05 412 測試等待條件

Codex2 驗收 [#727](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/727) 合併版 `562b9208c53ce31f21b87e36b9c8174ebcdab7f2`（獨審 HEAD `82772df911be80fd516dfae651704e36f5cbcd61`）後退修 W05 的測試。本輪只改 [原案組](../../../apps/admin/tests/matching-context.test.mjs) 的等待條件與本檔，產品、API、事件及 migration 未改。

`shell/runtime.ts` 以隨機 UUID 產生原鍵，`MatchingScreen.tsx` 在結果未知時顯示原鍵。舊測試在整個匹配區塊搜尋「412」，鍵內剛好含 412 時會提前成立，此時還沒有「重新整理」按鈕。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、版本與證據 | 未驗項與限制 |
|---|---|---|---|---|
| W05「缺 Profile 的釐清未送達」偶發失敗 | 新增 `versionConflict`，等 `role=alert` 明示「匹配版本衝突（412）」且「重新整理」可操作。之後的比較核對、清鍵及 POST 序列斷言未動 | `287bdc8b`（該檔、產品及 host 與 `82772df9` 相同）412 前綴 1 過 1 敗，exit 1，錯在按「重新整理」時按鈕不存在。413 前綴 2 過，exit 0。修後 412、413 前綴及一般隨機鍵各 2 過，exit 0 | 下方命令。修正版 `2d2a135098cd1834721aa55affbaef97d6774f4f`，Node 22.23.5 | JSDOM 1440×900，模擬 HTTP |
| 同檔同類等待 | 全檔以「412」作等待條件的僅兩處，另一處在「原案核對時版本倒退不發送」。兩處均改用 `versionConflict` | 另一處使用固定鍵，未曾因此失敗。修後三種鍵全檔各 21 過，exit 0 | 同上，含已送達、未送達、403 及重載雙鍵 | 無 |
| 匹配前端整組 | 上述兩組測試檔 | 舊版以 412 前綴跑 209 過 1 敗，exit 1，僅上述一例失敗。修後一般隨機鍵、412 前綴各 210 過、0 敗、0 略過，exit 0 | 下方命令 | 本輪未重跑 Python、PG16 與建置 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 不在本輪範圍 | 均未登錄 | PG16 多連線與 Windows 雙瀏覽器原件由 UX5-MATCH-DEV-24 交付 | 待新候選獨審、同版 CI 及合併後重驗 |

```bash
# prefix 分別為 412 與 413。一般隨機鍵則省略 --import。
node --import="data:text/javascript,import c from 'node:crypto';let n=0;c.randomUUID=()=>'${prefix}00000-0000-4000-8000-'+String(++n).padStart(12,'0')" \
  --test --test-name-pattern='缺 Profile 的釐清' apps/admin/tests/matching-context.test.mjs
node --test --test-concurrency=2 apps/admin/tests/matching*.test.mjs tests/modules/matching/*.test.mjs
```

全檔測試省略 `--test-name-pattern`。整組的 412 前綴版在第二行加上同一個 `--import`。分支以一般合併保留 `82772df9` 的歷史，合併結果與 `dev@287bdc8b1a5fb90ffef316f8f27e7a5f00068a04` 內容相同。新候選完整 SHA 與快檢見 PR 及交審紀錄，不沿用 #727 的簽核。

## 2026-12-29 換評估後核對原命令

Codex2 獨審 [#727](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/727) 退回 `d9ffc9787451a559fb35a4e669f9266b07533dae`（基準 `dev@42f437e2a5eee1d2d60ac67533b2b80d7e1fadfd`）。前輪 #700 的兩入口改查誤寫已消除。這次處理 W01、W05 在**同一客戶**從適合度評估 A 換到 B 時的兩個缺陷。產品及測試版 `b5d8b810f00ef9739d5a22b5081d4efdc5deb950` 後只補本檔，最終候選 SHA、整組回歸及同版快檢見 #727。

Codex2 再審 [#727](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/727) 退回 `1e946766825ed1221d3c353664ee2980b8584fd4`（基準同上）。已核對前輪有引用的 A → B 及 #700 兩入口。本輪另補 UC-03-A-E02 缺 Profile 的評次 1 → 有引用的評次 3。產品及測試版 `bd865c2d4524dbd61755bdbd9d7d47d7272e5cd7` 後僅補本檔。候選完整 SHA 和同版快檢見 #727 及交審紀錄。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、版本與證據 | 未驗項與限制 |
|---|---|---|---|---|
| P1 W01／W05 補齊 Profile 後無法查詢 | [MatchingScreen](../../../apps/admin/src/features/matching/MatchingScreen.tsx) 的 `attemptScope/load/readOriginal`。原 `v1` 客戶鍵依授權歷史辨識，尚無評次的首次評估保留原鎖。無引用的既有評次依操作者、客戶及評次分開保存 | `1e946766` 指定 probe 只送 1 次 POST，歷史回 200、引用 null，畫面仍為 MATCHING_READ。修後可讀評次 3 及請求釐清，從獨立查詢「核對第 1 次評估的原命令」。新評估路由不顯示或重播舊鍵，兩鍵並存且整頁重載後可各自核對 | [原案組](../../../apps/admin/tests/matching-context.test.mjs)「缺 Profile」兩例於 `f378edc5` 皆敗，exit 1，`00d90384` 兩例連同前輪 4 例均過，exit 0。詳見下方命令 | 限同分頁 sessionStorage。[重載測試](ux5-document-reload-recovery.test.mjs) 驗證第 23 次評估時仍能找到第 2 次的原筆。換帳號或客戶後沒有入口 |
| W05 舊鍵、拒絕與錯誤收據 | `earlierRuns/command/superseded`。選取原評次後，重播前再查目前版本、歷史評次、評估引用與身分。釐清收據須有重播標記，且符合原評次、引用及釐清狀態 | 403 不再顯示原鍵，503 或錯評次不解鎖，錯引用收據不清鍵。未送達 412 可比較版本後確認。兩次無引用評估若在預查時換版，原先會多送 POST，修後先重查並回到目前版本 | `44132084` 舊鍵、首次評估及兩種送達結果 4 過。換版預查「無引用評次」於 `24edfb69` POST 2 次，exit 1 → `a9d46ba9` 僅 1 次，exit 0。全組含 360、申請、跨客戶、S03.2 及 A → B | JSDOM 1440×900，模擬 HTTP。無實機排版證據 |
| UC-03-A-E02 已寫入與未送達 | [M03 行程內驗證](test_ux5_validity_snapshot.py) 的 `test_clarification_receipt_before_profile_completion_cannot_write_to_later_run`。正式 `matching/http.py` 授權後以租戶、客戶及操作者呼叫 `MatchingService._command`，先查同鍵收據再比對版本 | 第 1 次釐清只新增 1 筆釐清、活動、收據、稽核與 outbox。補齊後銷售查歷史 403，原鍵 200 取回原收據，未收件的另一鍵 412。現行評次與所有紀錄不變 | `226b569b` 的新增案例單跑 1 過，exit 0。下方另記雙向串接結果 | 合成資料、記憶體 repository，非外部驗收 |
| W01 舊格式未決釐清使 B 一直讀取失敗 | [MatchingScreen](../../../apps/admin/src/features/matching/MatchingScreen.tsx) 的 `load/readOriginal/attemptScope` 依原操作者、客戶路徑與固定歷史評次核對評估引用。B 只取自己的紀錄 | A 評次 3、版本 10 未決，B 評次 4、版本 11 原得 MATCHING_READ。修後 B 重載及來回切換均可用，無 A 鍵或判斷。兩鍵並存時 B 僅核對自己，A 的儲存字串不變 | 下方 Node 原案組。`fe6813ea` 反例 12 失敗，`e505c605` 隔離及同案舊鍵 2 過，exit 0。當時 A 仍無核對入口，續修下一列 | 歷史評次錯誤、不可讀或權限撤銷時保留未決命令，不猜測歸屬 |
| W01／W05 A 重評已落帳，回應遺失後只看得到 B | `synthetic.py::_read_profile` 取最新評估，`service.py::_update/_view` 追加評次並保留原引用。`MatchingScreen.load/command` 在 A 僅保留核對所需的版本與評次。重播前重查目前及原評次、權限與輸入路由 | A 評次 4、版本 11 重評後變 B 評次 5、版本 12。舊版查原筆只顯示不符。修後整頁重載、原案切換及 403 復權後，僅 A 可明確按原鍵重播，原 URL、If-Match、內容均不變 | `fe6813ea` 反例 13 失敗，`881194dc` 兩反例在內共 14 過，exit 0。見[原案回歸](../../../apps/admin/tests/matching-context.test.mjs) | 同分頁 sessionStorage，未跨裝置。VM 未開服務或真瀏覽器 |
| 版本倒退、延遲、錯誤收據、未送達 | `superseded` 要求新評次及匹配版本均前進且達到已見最高版本。`matching/http.py` 先驗角色，`MatchingService._command` 先核對原收據再比對版本 | 403、倒退、預查途中切 B 不送出。舊案只接受確認重播的有效收據，釐清或判斷必須符合原評次。無收據時舊 If-Match 得 412，明確比較後仍無 B 的操作 | `b5d8b810` 原案組 16 過，exit 0。[行程內命令](test_ux5_matching_subflow_behavior.py) `test_original_receipt_after_assessment_change_never_writes_to_new_case` 在 `9447cbb6` 重評、請求釐清、確認無方案 3 過，exit 0 | 合成來源與記憶體 repository。各命令僅增一次，跨案重播、銷售 403 及未送達 412 均未另寫入 |
| `operational_acceptance_sha` | 下方差異表、原案組與 M03 寫入證據 | 尚未登錄 | 需同候選獨審、完整 CI 及合併後重驗 | 新 merge SHA、正式 PG schema 與恢復 |
| `ux_v5_acceptance_report` | [UAT](../../e2e/ux5_uat/README.md) 與本節案例 | 尚未登錄 | 待新合併版繁中 Windows Chrome／Edge 1440×900 重收 S03.1／S03.2，含兩入口、換案、重載、拒絕與恢復 | 不沿用 #700 的 Windows 證據 |

### 重現與驗證

- 退修版最小重現沿用 #727 獨審的 `node --input-type=module`（exit 1），以 [matching-host.mjs](../../../apps/admin/tests/matching-host.mjs) 正式 App，評次 1、版本 2、`profile_incomplete`、引用 null，按「請求釐清」後遮蔽回應。切換到評次 3、版本 5、`source_unavailable` 再按「查詢原筆」。`00d90384` 同探測 exit 0、POST 仍為 1。可在獨立匯出 `f378edc5d986069624e39f0758d07284c4904b54`（產品同退修版）及修正版各自備妥 admin 相依，執行 `node --test --test-name-pattern='缺 Profile' apps/admin/tests/matching-context.test.mjs`。另以「舊客戶鍵」明確讀入舊版 v1 紀錄。「無引用評次」反例版為 `24edfb69`。
- 另在 `a9d46ba9` 用暫存行程內探測把上述兩端串接（Python 3.12.3、Node 22.23.5，exit 0）。`startMatching` 的 fetch 透過 stdin/stdout 送入 `scenario` 第二位合成客戶的 TestClient，沿用測試審查身分。首次評估後按釐清，遮蔽成功回應，再用 `approve_kyc`、`assess_suitable` 補齊。查原筆並重載新評估，再按釐清且遮蔽第二筆成功回應。重載新案核對，再重載獨立查詢核對評次 1。四次 POST 的 If-Match 依序為 2、5、5、2，均回 200，重播標記 false、false、true、true。新舊案的鍵不同，重播的路徑、鍵、版本與內容均與各自的原請求相同。兩案首次寫入各增 1 筆釐清、收據、活動、稽核及 outbox，兩次核對均零新增。最後目前版本 6、評次 3，舊收據版本 3、評次 1，未決鍵清零。
- 使用下方「原案改查後寫入另一客戶」一節定義的 `run_matching_suite`。`a9d46ba9` 執行 `run_matching_suite tests/e2e/ux5_uat/test_matching.py` 離線收據 66 過，exit 0。`bd865c2d` 執行 `node --test --test-concurrency=2 apps/admin/tests/matching*.test.mjs tests/modules/matching/*.test.mjs` 210 過、0 略過，exit 0。`run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/ qa/test_ux_v5_matching.py` 於 `226b569b` 啟動，執行期間只改前端及其測試。匹配及 QA 391 過、13 項 hosted PostgreSQL 多連線略過，exit 0。含離線編號 migration、基線不足拒絕及服務暫停提案。單跑 `PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -p no:cacheprovider -q tests/modules/matching/test_ux5_validity_snapshot.py -k clarification_receipt_before_profile --tb=short` 亦通過。
- `node --check tests/e2e/ux5_uat/matching.mjs`、`npm run build --prefix apps/admin` 及 `git diff --check` 均 exit 0。Vite 主檔 1,676.08 kB 大小提示及 Starlette httpx 棄用提示仍在。`python3 -B scripts/validate_contracts.py` 通過 358 操作、702 schema、82 事件，exit 0。沿用 `PortfolioMatchingStaffView` 必填可空的 `assessment_ref`、`evaluation_version` 與 `database/migrations/0008_matching.sql` 的 `matching_workspaces`。未改 API、事件、RBAC、migration 或後端行為。正式門檻、重評週期、人工覆核範圍仍待核定。
- 補測期間「舊客戶鍵」兩次讀到前一畫面，換版預查修正後亦有一次在額外查詢時讀到舊按鈕。均 exit 1。改等各次歷史請求與新畫面，移除額外查詢後重跑通過，這三次未列為產品反例。

### 前輪有引用的 A → B

- Node 22.23.5、Python 3.12.3。使用下一節的命令。反例提交 `fe6813ea60dadee7bfafc5110c270c5dc7c3654b` 的產品與退修版相同。執行 `node --test apps/admin/tests/matching-context.test.mjs` 得 11 過 2 敗，exit 1。JSDOM 1440×900 載入正式 App，僅模擬 HTTP。重載時銷毀文件並只轉移 sessionStorage。歷史 A 不改成 B。可在獨立匯出目錄安裝 admin 相依後重跑。
- M03 窄測使用下方函式執行 `run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_matching_subflow_behavior.py -k original_receipt_after`。用正式 M03 建立新評估，重評情境延後執行合成 worker，讓舊結果先過期。比較前後評次、收據、活動、稽核、outbox、釐清與專業判斷，核對歷史 A 及現行 B。
- 另於 `b5d8b810` 用本機暫存 `roundtrip.py` 串接上述兩端（`python3 -B`，exit 0）。`matchingWindow` 與正式 App 透過 stdin/stdout 將 fetch 送到同一個 TestClient，禁止 socket bind。A 第 2 次評估重評，遮蔽已提交的 200，查原筆、整頁載入 B 再載入 A，撤銷合成展示權限得 403，復權再核對。匹配版本 3 → 4，原請求及重播均 200，重播標記 false → true，評次、收據、活動、稽核及 outbox 各 +1，釐清與判斷各 +0。可重跑的 UI 和 API 案例分別在上述兩檔。
- `b5d8b810` Node 204 過、0 略過，腳本語法、型別與建置 exit 0，Vite 主檔 1,674.96 kB 有大小提示。離線收據首次 63 過 3 敗，exit 1，執行中提交使 `receipt.binding` 的工具 SHA 檢查失敗。固定 `b5d8b810` 後原命令重跑 66 過，exit 0。KYC 與 QA 於 `9447cbb6` 分開啟動，各 38、39 過，exit 0。TestClient 提示 httpx 棄用。
- `python3 -B scripts/validate_contracts.py` 通過 358 個操作、702 個 schema、82 項事件契約，exit 0。本輪僅改 `MatchingScreen.tsx`、上述兩份測試與本檔，未調整 API、RBAC、事件、SQL 或 migration。正式門檻、重評週期、人工覆核範圍仍待核定。

## 2026-12-29 原案改查後寫入另一客戶

Codex2 退回 [#700](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/700) 的 P1（`d1bde174fa7347d5847ef42aff4e46c0`）。兩案皆在該審查員的權限內。路由、評估詳情和輸入都顯示甲，按「請求釐清」卻寫到乙。S00.2 第 60–64 行、UC-03 第 12–13 行（設計 `440793a2`）及工作包第 36、55、242 行要求由原案帶入客戶及評估版本。前輪停售、重評與服務範圍的紀錄保留在下方。

- 舊候選 `574fce786f6f89f42dd9d8cc0ecbe46ef6cc7f33` 與合併版 `2a030e36f08a5d74f531d3a3b5dbe49d29c6cc85` 同樹。普通合併 `dev@42f437e2a5eee1d2d60ac67533b2b80d7e1fadfd` 後的 `466e2688b99d0ec7ca4a6e52acaec016a537d323` 與 dev 同樹。
- 本輪產品與測試版 `a8eb6d255cd8a0dff49e68c202b73bf2f55d6769`。其後僅更新本檔。候選完整 SHA、同版快檢與補充結果見 PR 及交審紀錄。

### 原案、評次與收據的核對

`Customer360.tsx` 的「開啟適合度評估」與申請的 `CaseDrawer` → `AcceptanceScreen` → `SuitabilityHistory`「查看評估」均進入 `/suitability/assessments/:id`。原先 `onboarding.tsx` 讀取評估，並列的匹配元件另記最後一次查詢的路徑。改字只改輸入，送出仍用舊路徑。`matching/http.py` 與 `matching/service.py` 根據已授權租戶與路徑客戶讀寫，無法從命令推知畫面正在顯示哪位客戶。

| Finding／驗收項 | 依據與修改位置 | 舊版 → 修正版 | 命令、版本及證據 | 尚待驗證 |
|---|---|---|---|---|
| P1 兩個原案入口、改查乙再填回甲 | `screens/suitabilityMatching.tsx` 的 `SuitabilityMatchingScreen` 共用 `kyc_suitability/service.py` 的 `get_suitability_assessment`。核對路由 UUID、回傳 id、customer_id、正整數 version 及 ETag。僅授權審查人員載入原客戶匹配 | 舊版欄位空白，改查後對乙 POST 200。新版自動帶甲，改字清空結果、草稿與動作。乙不可查，填回甲須重查。重查後只寫甲 | 下方探測及 [原案回歸](../../../apps/admin/tests/matching-context.test.mjs)。`6f2c9d11` 3 敗 exit 1 → `5ef6a1fb` 3 過 exit 0 | 合成客戶，待實機 |
| 遲到、拒絕、跨評估、跨評次 | `MatchingScreen.editLookup/isTarget/load/command/selectRun`、`CustomerProfileFacts.EvaluationFacts`。匹配的 assessment_ref 須等於原件 id，釐清的 customer_id、version、evaluation_version、stale 須與本次讀取一致。If-Match 取匹配 version，與評估版本、Profile 版及評次分開 | `5ef6a1fb` 等待核對仍能按、評次 4 的草稿留到 5、另一評估出現未決原鍵。修後換頁、輸入、遲到回應、403 及不符均不能沿用。可從 360 核對新評估，歷史唯讀 | 同上擴至 9 例，6 過 3 敗 exit 1 → `b4977b6a` 9 過 exit 0 | 原案缺少可核對的匹配引用時阻擋操作。無原案的獨立查詢仍可手查與首次評估 |
| S03.2 重讀與未知結果 | `ClarificationCase.sameEvaluation`、`ClarificationDrawer`、`MatchingScreen.attemptScope`。待核對或不符時不提供抽屜送出操作。依原操作者、客戶路徑及評估隔離未決命令。舊格式評次前進時另查該歷史評次比對來源 | `985a39a8` 抽屜重讀中仍可請求釐清。修後重讀與不符均零送出。切回原案才可用原鍵、原路徑、原版本和原內容重播 | 新增抽屜及舊格式兩例，1 過 1 敗 exit 1 → `a8eb6d25` 原案共 11 過，併入下方 199 例。另見原鍵探測 | 使用既有 sessionStorage。未跨裝置恢復 |
| `operational_acceptance_sha` | 下方 UC-03-A/B/C 差異表與原案回歸 | 未登錄，舊版結果不沿用 | 待同候選獨審、完整 CI、合併後重驗 | 新 merge SHA、正式 PG schema 與服務環境 |
| `ux_v5_acceptance_report` | [三寬腳本及收據](../../e2e/ux5_uat/README.md) 的 `matching.mjs`、`receipt.py` | 原腳本手填客戶。現於進入及重載直接驗自動讀取與評估引用，空值和他案收據皆拒絕 | `985a39a8` 離線收據 66 過 exit 0，含兩項反例 | 未登錄。#726 的 Windows 工具仍手填同一客戶，需在新版以 Chrome／Edge 1440×900 繁中重驗兩入口、改查、拒絕、恢復及捲動 |

### 本輪重現及檢查

Node 22.23.5、Python 3.12.3。舊版以退回紀錄內的 `check.py`、正式 App、JSDOM 1440×900、行程內 TestClient 與合成來源執行。從甲 360 開原評估，查甲、查乙、填回甲不查詢，再嘗試請求釐清。以下五個增量依序為收據、活動、稽核、outbox、釐清。

| 版本與操作 | POST 與重讀結果 | 甲／乙增量 | exit |
|---|---|---|---|
| `574fce78` switch | 乙 request_clarification，If-Match `"4"`，200，重播 false。重讀 false／true | 各 0／各 1 | 1，零寫入斷言失敗 |
| `574fce78` single | 甲 If-Match `"3"`，200。重讀 true／false | 各 1／各 0 | 0 |
| `a8eb6d25` 360 及申請分別 switch | 對乙無匹配 GET，無 POST。重讀 false／false | 各 0／各 0 | 兩者 0 |
| `a8eb6d25` 兩入口分別 single | 甲 If-Match `"3"`，200。重讀 true／false | 各 1／各 0 | 兩者 0 |
| `a8eb6d25` 甲確認無可提供方案，遮蔽成功回應，切乙再回甲，查詢被拒後恢復 | 原請求已提交，模擬前端收到 503。預查 403 時無 POST，恢復後同一請求兩次 200，重播標記 false → true | 各 1／各 0 | 0 |

舊探測命令為 `PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B /暫存目錄/check.py switch` 及 `single`。新版在點「查詢」後、等待釐清 GET 前加 `if(x===b && find("查詢").disabled){assert(!log.some(u=>u.includes(b+"/portfolio-matching")));continue}`，保留原零寫入斷言。申請改由 `/applications/:id` 進入公司承接決定及查看評估。原鍵探測亦使用真實行程內命令和記憶體儲存。下列入庫的 Node 回歸使用正式 App，模擬 HTTP，分別驗送出路徑、版本、內容與原鍵。

```sh
node --test apps/admin/tests/matching-context.test.mjs
node --test --test-concurrency=2 apps/admin/tests/matching-*.test.mjs tests/modules/matching/*.test.mjs
node --check tests/e2e/ux5_uat/matching.mjs
npm run build --prefix apps/admin
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
run_matching_suite() {
  python3 -B -c 'import yaml,pytest,sys; yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -p no:cacheprovider --tb=short -q -rsx "$@"
}
run_matching_suite tests/e2e/ux5_uat/test_matching.py
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching
run_matching_suite tests/modules/kyc_suitability
run_matching_suite --import-mode=importlib --rootdir=. qa/test_ux_v{4,5}_matching.py qa/test_ux_v4_shell.py qa/test_ux_v5_workbench_assignment.py
```

- `a8eb6d25` Node 合計 199 過、0 跳過，腳本語法及建置均 exit 0。Vite 提示主檔 1,673.08 kB 超過 500 kB。抽屜測試改用實際評次和 stale，改字後重查再測焦點、捲動與取消。離線收據要求已提交的工具版本，提交前的版本核對失敗未列為產品結果。
- 三寬行程內探測在進入及重載均檢查自動帶入，1280／1440／1600×900 各篩選 5 → 2 → 5 列、頁面與抽屜均說明停用原因，重評依序 1／0／0 次。匹配版本 2 → 3，評次、活動、收據、稽核及 outbox 各增 1，切業務身分均為 403。VM 未啟動服務、瀏覽器或 PG。
- 本輪不改 API、事件、RBAC、資料庫或 migration，沿用既有審查權限、冪等及原子寫入。門檻、週期與人工覆核範圍仍待核定，既有限制見[需要先知道的事](#需要先知道的事)。

## 2026-12-29 同步 #692 後的交審依據

[PR #700](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/700) 原 head `6737bd57849a08886c7e669afcfd0ae10eb613bf` 的[快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52320090468/job/161812478130) 僅 CRM G14 失敗。從 `119d399a4881e0019730a12136faf20c23dd20e8` 普通合併已含 [#692](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/692) 的 `dev@640649903569935fa3451967f363dddb0c3f2010`，得到實測版本 `dae27d208b126db8d9f1423d3aebd151f0d007a5`。合併前後本卡 21 檔內容一致。隨後只更新本檔，最終 SHA 與對應快檢見 PR 和交審紀錄。

| 驗收項 | 本次結果及對照 | 證據範圍 |
|---|---|---|
| CRM G14 撤約後退款 | 原版預覽回 409。#692 的 [G14](../crm/test_ux5_attribution_crm_flows.py) 限合成月結使用四週期間。原案及五個期間案例共 6 通過，CRM 全組 235 通過 | 本卡未改 CRM 或退款邏輯。與 UC-03 的契約處理建議 G14 分開計 |
| R1／UC-03-A | [即時可售](test_ux5_staff_sales.py) 與 [型錄拒絕](../catalog/test_ux5_catalog_sales.py) 涵蓋停售、報價矛盾及來源中斷，三者皆不列入可申辦。其他合資格列、原收據與歷史仍在 | 選填 `PortfolioMatchingCandidate.sale_status` 僅附於審查人當前合資格列。產生器一致，無事件、權限或 migration 變更 |
| R2／UC-03-B、S03.2 | 原審查探測無變動送出 0 次。持續中斷、恢復、撤回錯誤無匹配依序送出 0、1、1 次。正式 App 經 TestClient 在三寬重載前後均能篩選並還原 5 → 2 → 5 列，頁面與抽屜均說明停用原因。1280、1440、1600 重評各 1、0、0 次，切換業務均為 403 | 合計評次、原收據、活動、稽核及 outbox 各增 1。JSDOM 與行程內 HTTP 無監聽。下方[時序反例](#2026-12-29-三寬收據的讀取時序)亦納入離線收據回歸 |
| P9／UC-03-C | [已售兩項均可承接](test_ux5_service_scope.py) 及 [無法歸屬、未評與待重評仍阻擋](test_ux5_reassessment_invariant.py) 通過。原 12,870 種含更新的短歷史照跑 | 合成投影。P5 由 UX5-SUBSCRIPTION 負責，未合入 #688 |
| `operational_acceptance_sha` | 未登錄。待獨審、完整檢查及新版合併後，以 merge SHA 重跑 | 不沿用 #613 結果 |
| `ux_v5_acceptance_report` | 未登錄。DEV-22 更新固定產品版與操作條件後，重收 S03.1、S03.2 繁中 Windows Chrome／Edge 1440×900 | 需核對實際篩選、拒絕、恢復及固定表頭捲動。其餘限制與待核定政策見[需要先知道的事](#需要先知道的事) |

### 重跑範圍

Python 3.12.3、pytest 9.2.0、Node 22.23.5。使用[既有環境與 run_matching_suite](#本輪實跑與重現命令)，另設 `LONGHAO_DECISION_SQLITE_PATH=:memory:`。下列各組獨立計數，有重疊。本節命令均已結束，退出碼 0。除另列者外，沒有失敗、略過或預期失敗。

- `run_matching_suite tests/modules/crm` 用 pytest 預設匯入。G14 單組另指定 `tests/modules/crm/test_ux5_attribution_crm_flows.py::test_g14_a_partial_refund_after_termination_keeps_the_original_ruling tests/modules/crm/test_ux5_attribution_refund_periods.py`。
- [整組匹配、型錄與 QA、離線收據、Node 的命令](#2026-12-29-舊鍵重播遇到同版異動) 依序 378、31、117、188 通過。匹配另略過 13 項 PostgreSQL 多連線測試，含 migration 5 項、復原 8 項，待授權的 hosted 工作驗證。
- `run_matching_suite tests/modules/kyc_suitability`、`run_matching_suite tests/modules/contracts_entitlements` 依序 38、49 通過。[訂閱選測](#本次回歸與重現) 9 通過、67 未選。
- `python -B -m pytest -q -p no:cacheprovider --tb=short` 分別跑 `tests/e2e/ux5_uat/test_ci_integration.py` 和 `tests/test_run_quick_checks.py`。結構測試 50 通過，快檢選案 42 通過。
- [原探測](#2026-12-29-三寬收據與退修複驗) 的 `reevaluate_enabled.mjs`、`r2-unavailable.py`、`uat-app-bridge.py` 通過。另在暫存探測把篩選移至開抽屜前，按「顯示全部組合」後比對原五筆名稱與次序。正式測試見 [matching.mjs](../../e2e/ux5_uat/matching.mjs) 的 `compare` 與 [抽屜回歸](ux5-clarification-case.test.mjs)。
- `npm run typecheck --prefix apps/admin`、`npm run build --prefix apps/admin` 通過，Vite 提示主檔超過 500 kB。依[契約與文件命令](#本次回歸與重現) 驗證 358 操作、702 schema、82 事件，合成模式載入 14 模組。另跑 `python scripts/validate_sql.py` 檢查 14 個 SQL 檔、2,819 個敘述，以及 `git diff --check 64064990...HEAD`。

另以 `git merge-tree --write-tree dae27d20 0cad6205b2e80b691e87e29a6e66f9e482744d03` 預演 #688，無衝突。在 `git archive` 匯出的 `4dcd3b7daeeab22504cdb8d64f9c078bbcacf2c8` 重跑[訂閱預演兩條命令](#2026-12-29-三寬收據與退修複驗)，契約產生器一致，16 通過、128 未選。這組僅供共用檔整合比對。

## 2026-12-28 合併後退修

Claude 對 #613 候選 `911cf34c6e1f3d1f7d4077be92cc2d34510a4916` 的合併版 `991d0cf8cdb4fe0717008e928b6dc0a28cfb1599` 裁決退回。以下 R1、R2 專指這次裁決。兩項在 #654 `313f3a1fdd0eb69b8635773cbe96caff33ff767c` 和本次基準 `dev@04403c090d633c0a865cdd1f23fa7d3928461351` 也成立。沿用已發布分支合併 dev，`32101069050cc91a98f6461d40b110190c268736` 的檔案樹與基準相同。第一版回歸為 `013b50c0291a72104c62bad1a4cc0cea242a17d0`。補強舊鍵重播後的產品與測試版本為 `03fe7f527541cf7290b0994c318c0f4be4238d68`，含文件的分支 SHA 見 [PR #700](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/700)。

原裁決和探測在本機 `.orchestrator/evidence/ux5-match-991d0cf8cdb4/review.md` 同目錄，本輪紀錄在其 `codex-repair/`。下文 #613 的各輪結果只供追溯。現行[子流程](#子流程差異表)、[畫面狀態](#畫面狀態差異表)與[欄位操作](#畫面欄位與操作差異表)已同步。

| 裁決與觸發情境 | 原始碼與修正邊界 | 重現與回歸 | 證據及限制 |
|---|---|---|---|
| R1／UC-03-A-E01，M05 只停售、未發重評事件 | `modules/matching/service.py` 的 `get`、`_command` 以 `_staff_sale_view` 分開查租戶、原上架版、說明版與有效方案。只對最新查詢、命令及重播的合資格列加選填 `sale_status`。會員仍用原過濾流程 | 基準 `paused_listing.py` 退出 1，`paused_replay.py` 讀到舊結論且無可售欄位。新 [staff_sales](test_ux5_staff_sales.py) 兩例在基準失敗，`92bb09b7` 通過。最新回應和舊鍵重播保留合資格列，含全停、來源逾時、恢復。歷史、儲存收據、評次、統計、契約影響、權益不變 | `r1.log`、`green-flow.log`、`green-catalog.log` 退出 0。原探測把結論變動當成唯一解法，修後用新測試同時斷言結論和可售狀態 |
| R1／評估讀取後才停售 | `_command` 在交易完成後重讀可售來源。查無依據時禁止列為可申辦 | `21f7e45d` 加強 `a_e01` 後仍回 available，退出 1。`1f364763` 以原方案版本重新比對，停售列 unavailable，另一列 available | `race-red.log`、`race.log`，窄測 3 通過。#654 舊選配、建單、送簽、原權益回歸在 [catalog sales](../catalog/test_ux5_catalog_sales.py) |
| R1／舊鍵重播遇到兩個現行方案或矛盾上架紀錄 | `_staff_sale_view` 保留每列、每版方案的筆數。重複時回 unknown，其餘可售列仍為 available | `0afacda4` 上 `test_ambiguous_current_sale_on_replay` 退出 1，舊版把其中一筆符合版本當成可售。`03fe7f52` 兩個情境都不再顯示可申辦，重播不改寫收據 | `red-ambiguous-replay.log`、`final-flow.log`。測試先讓背景重評完成，再核對重播前後的儲存狀態 |
| R1／S03.1 有合資格組合 | `MatchingScreen.tsx` 與 `ClarificationDrawer.tsx` 共用 `supportsEligibility`，結論與停售提示分欄，僅有效且確認可售者可篩選 | `fb0aac9a` 起保留「目前不可訂閱」，可售資料缺少或未知時不列入申辦。全停不改為無匹配 | [畫面](ux5-clarification-case.test.mjs) 的 `a pause, unknown sale` 與 `available services`。合成 API、正式 App，未驗外站 |
| R2／UC-03-B-4，沒有新事實 | `MatchingScreen.tsx` 的 `allowed.evaluate` 與停用原因套用到頁面、抽屜。過期、未評估、撤回後 `source_unavailable` 仍可送出 | 基準 `reevaluate_enabled.mjs` 退出 1 且送出一次，`f748127e` 起退出 0、零次。原 24 項受影響測試改用可發起重評的狀態，保留結果未知、原鍵、跨身分及 412 比對。直接送無變動命令仍回 200，僅留收據、稽核及事件 | 原 `node-trial-gate.log`，本輪 `node-r2.log`、`green-admin.log`。API 另見 `test_ux5_staff_sales.py` |
| R2／UC-03-B-E02，來源仍中斷時重複送出 | `rules._evaluate` 在缺少目錄或方案時記錄 `needs_review`。只有 `no_match` 可由 `_allowed_judgements` 允許撤回，`Workspace.conclusion` 撤回後也顯示 `source_unavailable`。`MatchingScreen.tsx` 依 `_view.history` 核對同一評次的原始狀態，舊評次的無匹配不能解鎖按鈕 | `50f00732` 來源未恢復仍送一次，無新評次但增加稽核。下方探測與 `ongoing outage` 皆退出 1。`33d52c0a` 頁面及抽屜停用並提示重新整理，持續中斷送 0 次，恢復後及撤回後各送 1 次 | `r2-unavailable-{50f00732,33d52c0a}.log`、`red-outage.log`、`green-outage.log`、`green-outage-http.log`。修後探測、Node 35 項、HTTP 3 項皆退出 0。伺服器命令與契約未變 |
| P9／合評只否決未售服務 | `longhao_platform/synthetic_projections.py` 的 `project_suitability_gate` 在總結論否決時依已售項推算。未涵蓋、待重評及已否決仍阻擋，無法歸屬則否決全部受評項 | `f748127e` 兩例失敗，`7af1f4f6` 兩例通過。整體回歸發現延遲送達的 KYC 事件受影響，`013b50c0` 限縮到否決分支。S04.2 與承接皆核對，含 12,870 種短歷史 | `red-p9.log`、`p9.log`、`green-service.log`、`green-flow.log`。此處使用合成投影。P5 的 S04.1 仍須由 UX5-SUBSCRIPTION 處理 `subscriptions/service.py` 的 `_check` |
| S03.2／捲動時表頭上方露出內容 | `ClarificationDrawer.tsx` 移除捲動容器上內距，將留白放進不透明固定表頭並設定堆疊順序 | `7af1f4f6` 加測計算樣式為 1em，退出 1。`21f7e45d` 起為 0px，抽屜 14 項通過 | `red-header.log`、`header.log`。JSDOM 無實際捲動排版，仍須 Windows Chrome、Edge 複驗 |
| R2／三種寬度共用同一評次 | `tests/e2e/ux5_uat/` 原先每寬重評且假設已存原件等於即時回應。改為只在 1280 過期時重評，1440、1600 驗證停用原因與零寫入，分開比對原件及即時回應 | `1f364763`、`6737bd57` 舊收據 `-k partial` 在 1280 失敗，退出 1。`bfce9eac` 通過 | 見[三寬收據與退修複驗](#2026-12-29-三寬收據與退修複驗)。待 hosted 瀏覽器驗證 |
| `operational_acceptance_sha` | 待新版合併後以 merge SHA 核對實際操作與跨模組結果 | 未登錄 | 本機無多連線 PG、瀏覽器及真實外部服務驗收 |
| `ux_v5_acceptance_report` | 待新版 Windows 1440×900 繁中重收 S03.1、S03.2，含停用、停售、拒絕與恢復 | 未登錄，#613 截圖僅作修正前對照 | `tools/ux5-match-windows/` 固定版、點擊條件與已知限制待 Supervisor 指派更新 |

### 2026-12-29 三寬收據與退修複驗

基準 `origin/dev@04403c090d633c0a865cdd1f23fa7d3928461351`。起點 `6737bd57849a08886c7e669afcfd0ae10eb613bf` 與遠端分支及草稿 #700 一致。從原裁決目錄的 `codex-repair/verification-6737bd57.md` 取得重現命令。補丁經 `sha256sum` 與 `git apply --check` 核對，套用後提交 `bfce9eacb06849ea99614e25e2a03f6889fdadd4`。該提交的 `git diff 6737bd57 bfce9eac --binary | sha256sum` 與原件同為 `ac1c3f139193d85c9dd3186629a6401986112afdb5372a15717380cf606722b6`。變更限於 [matching.mjs](../../e2e/ux5_uat/matching.mjs)、[receipt.py](../../e2e/ux5_uat/receipt.py) 的 `matching_views` 與 `matching_evidence`、[test_matching.py](../../e2e/ux5_uat/test_matching.py) 及 [README 的 matching 表格](../../e2e/ux5_uat/README.md#L88)。

| 項目 | 同版實測與證據 | 未驗或受限範圍 |
|---|---|---|
| R1 當時結論與目前可售狀態 | `MatchingWorld.snapshot` 的原收據沒有 `sale_status`，審查員 HTTP 回應的兩筆合資格列均為 `available`。正式 App 顯示 5 列，已暫停模型標示「目前不可訂閱」，篩選只餘低風險及平衡。離線核對拒絕更動即時狀態或在原件補上即時狀態 | 當次合格後才停售、原鍵重播、全部停售及來源失敗由 [staff_sales](test_ux5_staff_sales.py) 和 [畫面](ux5-clarification-case.test.mjs) 覆蓋。合成目錄與身分 |
| R2 無變動重評 | `6737bd57` 的 `partial` 在 1280 報 `invalid matching assertions`，1 失敗、50 未選、退出 1。`bfce9eac` 同命令 1 通過、55 未選。1280 過期時 POST 一次，If-Match 2 → ETag 3，1440、1600 各零次。全程只新增 1 評次、1 收據、1 活動、1 稽核、1 outbox。重載後及另兩寬核對停用原因，業務 GET 403。收據拒絕額外 POST、缺原因、誤啟用、缺原件與缺圖 | App 測試用 JSDOM 與 FastAPI TestClient，禁止綁定 socket。離線 UI 樣本和 PNG 只驗格式 |
| R2 恢復、P9、S03.2 | Claude 的無變動探測為 0 POST。來源持續中斷、恢復及撤回錯誤無匹配，分別 0、1、1 POST。保留未知結果的原鍵重播與 412 比對。P9 驗證只否決未售項時承接成功、無法歸屬時全部受評服務受限。抽屜檢查上內距 0、固定表頭位置及堆疊順序 | 來源探測使用正式 GET 與合成 POST 回應。實際捲動待 Windows |
| CRM G14 | 同版單測 1 失敗、0 略過、退出 1，`POST /finance/refunds/preview` 回 409 `refund_allocation_exceeds_source`。下方 #692 預演單測通過 | 未改 CRM，未重跑已知失敗的 PR 快檢 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 兩項均未登錄 | 本卡新合併 SHA 與 DEV-22 整合完成後，由 Supervisor 排定更新 Windows 固定版、篩選文字及點擊條件，重收 1440×900 繁中 Chrome／Edge。舊圖只供對照 |

使用 Python 3.12.3、pytest 9.2.0、Node 22.23.5 與[既有環境及函式](#本輪實跑與重現命令)。各組有重疊，不加總。除另註外均為 0 失敗、0 略過、退出 0。

- matching 收據與共用工作台 57 通過，另跑通用收據與共用擷取契約 52 通過。桌面及釐清選測 36 通過，含該組的完整 matching Node 188 通過。
- matching 374 通過、13 略過（需授權的 hosted PostgreSQL 多連線工作），KYC 38 通過，契約權益 49 通過。型錄與 QA 31 通過，訂閱選測 9 通過、67 未選。
- `node --check`、管理端型別檢查與建置、契約產生器一致性、契約與文件檢查、14 模組合成載入及差異格式均通過。Vite 提示 bundle 大於 500 kB。358 操作、702 schema、82 事件、653 正例、664 反例。本補丁未改契約或 migration。

保留[本次回歸](#本次回歸與重現)的型錄、QA、KYC、契約、訂閱、Node、建置及驗證命令。此次 matching 以整個目錄一次執行。另跑下列命令，`E` 內探測只供原裁決環境使用。`uat-app-bridge.py` 的 SHA-256 為 `35e66ec9848198c9c28216630e597515169ad4391134c2dce7b3f03dea02d67d`。

```bash
E="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.orchestrator/evidence/ux5-match-991d0cf8cdb4"
U=tests/e2e/ux5_uat
node --check "$U/matching.mjs"
python -m pytest -p no:cacheprovider -q --tb=short "$U/test_matching.py" -k partial
python -m pytest -p no:cacheprovider -q --tb=short "$U/test_matching.py" "$U/test_runner.py::test_all_selected_share_member_fixture"
python -m pytest -p no:cacheprovider -q --tb=short "$U/test_receipt.py" "$U/test_runner.py::test_registered_worlds_share_the_capture_contract"
python -u "$E/codex-repair/uat-app-bridge.py"
python "$E/codex-repair/r2-unavailable.py"
node "$E/reevaluate_enabled.mjs"
node --test --test-concurrency=2 apps/admin/tests/matching-desktop.test.mjs tests/modules/matching/ux5-clarification-{case,drawer}.test.mjs
npm run typecheck --prefix apps/admin
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/crm/test_ux5_attribution_crm_flows.py::test_g14_a_partial_refund_after_termination_keeps_the_original_ruling
```

以下跨卡預演均在隔離副本進行，未合入本分支，不作正式驗收。

- `receipt.py` 分別以 #569 `23c3eb11`、#673 `5ed0c694` 及各自共同祖先做 `git merge-file -p`。兩次合併及 Python 編譯退出 0。比對原始碼，`catalog_originals`、`service_fields`、`SERVICE_FLOW`、`service_evidence` 均保留對方內容，兩個 matching 函式保留本卡內容。僅驗該檔。
- `git merge-tree --write-tree bfce9eac c3d9e593` 與 #688 得到 `f2bcdf6e2c16fb6528ae01cce9490dd710d81a05`。匯出樹的契約產生器一致。下列選測 12 通過、128 未選，P5 由 UX5-SUBSCRIPTION 交付。
- `git merge-tree --write-tree bfce9eac 639bb8a5` 與 #692 得到 `57b6b78017ce8f170b0196bec74639f738434e62`。在隔離副本以該樹同版綁定工具與產品，語法檢查、57 項收據及共用工作台、G14 單測均通過。CRM 全組首用 `--import-mode=importlib`，因同目錄的 `envelope` 及 `test_crm_contract_worker_http` 無法匯入而有 4 項收集錯誤、退出 2。依 CRM 文件改用 pytest 預設匯入模式，235 通過、0 失敗、0 略過、退出 0。仍待 #692 合入 dev 後在本分支重驗。

```bash
# #688 匯出樹
python scripts/check_contract_generator_parity.py
run_matching_suite --import-mode=importlib --rootdir=. qa/test_ux_v5_subscriptions.py::test_reassessment_due_blocks_the_same_service_in_the_matrix_and_the_decision_sheet tests/modules/matching/test_ux5_{service_scope,reassessment_invariant,staff_sales}.py tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k "reassessment_due_blocks or p9 or staff_sales or decision_sheet_agrees_with_acceptance_for_two_services"
# #692 隔離副本
python -m pytest -q -ra --tb=short -p no:cacheprovider tests/modules/crm
```

### 2026-12-29 三寬篩選、還原與轉送複核

從 `3c34fc90ae5c6b7f034f3657aa595c0c09224d42` 續作，保留上節兩筆提交。基準仍為 `04403c090d633c0a865cdd1f23fa7d3928461351`。下列驗證限本機，草稿 [#700](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/700) 的已發布版本仍為 `6737bd57`。未改產品、公開 API、事件、權限、資料庫或 migration。

| 觸發情境 | 依據與修正 | 驗證及限制 |
|---|---|---|
| R1／R2，1440 重載後缺篩選結果或抽屜的停用證據 | [matching.mjs](../../e2e/ux5_uat/matching.mjs) 的 `compare` 操作「查看可申辦服務」與「顯示全部組合」，核對前後次序。`reevaluationState` 分別讀取頁面和抽屜的實際按鈕、說明文字與 `aria-describedby`。[matching_evidence](../../e2e/ux5_uat/receipt.py) 比對兩次顯示的結果 | 舊收據未要求這兩項。下列探測前兩例在 `3c34fc90` 失敗，新版皆通過。另驗誤列暫停模型、抽屜誤啟用。僅離線驗格式，真實瀏覽器待 hosted |
| R2，最後一寬結束後同一筆匹配事件又被轉送 | 原驗證只查各寬的計數區間。`matching_evidence` 增加整份轉送紀錄核對，同事件類型、聚合與關聯 ID 只應出現一次。保留共用工作台其他操作的紀錄 | 下列第三例在 `3c34fc90` 失敗，修後通過。原有同區間重複、獨立 M09 重試及共用情境一起通過 |
| S03.2 開關抽屜與 S03.1 篩選還原 | [a pause, unknown sale](ux5-clarification-case.test.mjs) 保留評估後停售的列，篩選後開抽屜仍見兩項原依據且不可重評，關閉後保留篩選，再顯示全部時還原原表。零 POST | `d28bb76ade6678fca08a47d5207eddae488e7aff` 的測試內容，單測 1 通過、完整 matching Node 188 通過，0 略過，退出 0。JSDOM 無像素驗證 |
| CRM G14 | `3c34fc90` 的退款預覽仍回 409 `refund_allocation_exceeds_source`，單測退出 1。下方 #692 預演通過，未改 CRM | 等 #692 合入 dev 才合併、重驗及普通推送。不可把預演當本分支結果 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 均未登錄 | 缺新版合併 SHA、DEV-22 更新及 1440×900 繁中 Chrome／Edge 實測。未啟動伺服器、瀏覽器或外部服務 |

沿用[本輪實跑與重現命令](#本輪實跑與重現命令)的環境及 `run_matching_suite`，另設 `LONGHAO_DECISION_SQLITE_PATH=:memory:`。以下同一探測存成暫存目錄的 `test_receipt_gaps.py`。各版本分別在自己的 checkout 執行，`U=tests/e2e/ux5_uat`。使用原 `matching_observations` 的行程內 HTTP、離線樣本與正式 `receipt.report`，不需綁定 socket。

```python
from copy import deepcopy
from test_matching import matching_observations, artifacts, SCREEN, receipt
import pytest

@pytest.mark.parametrize("fault", ["missing_filter", "missing_drawer_gate", "late_duplicate_relay"])
def test_reject_partial_proof(matching_observations, tmp_path, fault):
    context, rows, original, stored = matching_observations
    trace, world = deepcopy(original), deepcopy(stored)
    display = trace["checks"][1]["steps"][5]  # 1440 after reload
    if fault == "late_duplicate_relay":
        event = next(e for e in world["relay"] if e["aggregate"] == "portfolio_matching")
        world["relay"].append(event.copy())
    else:
        display.pop("subscribable" if fault == "missing_filter" else "drawer_reevaluation", None)
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], dict.fromkeys((*receipt.SETUP,"matching"),0))
```

`PYTHONPATH="$PYTHONPATH:$U" run_matching_suite --rootdir=. "$probe_dir/test_receipt_gaps.py"` 在 `3c34fc90` 三例皆為 `DID NOT RAISE ValueError`，退出 1。在 `a2e6e6d678b0d817baf7b8f34576d3fe0ef77f10` 三例皆通過，退出 0。已將反例納入 [test_matching.py](../../e2e/ux5_uat/test_matching.py)。下列命令在新版收據上退出 0，Python 114 通過、0 略過。修改前的 matching 及共用工作台 57 通過。兩版另以正式 App 與 TestClient 檢查，重評次數 1／0／0、業務 GET 403、總計新增各一筆評次、收據、活動、稽核及 outbox。新版在上節 `uat-app-bridge.py` 探測中先做篩選、還原再開抽屜，重載前後三寬均為 5 → 2 → 5。

```bash
node --check "$U/matching.mjs"
run_matching_suite "$U/test_matching.py" "$U/test_runner.py::test_all_selected_share_member_fixture" "$U/test_receipt.py" "$U/test_runner.py::test_registered_worlds_share_the_capture_contract"
node --test --test-concurrency=2 apps/admin/tests/matching-desktop.test.mjs tests/modules/matching/*.test.mjs
```

其他組別分開列計，以下均退出 0。

- `3c34fc90` 的 `run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_{staff_sales,service_scope,reassessment_invariant,matching_subflow_behavior}.py -k 'staff_sales or p9 or a_e01 or b_e02 or c_n01'` 共 22 通過、54 未選。
- `a2e6e6d6` 再按上節以 `git merge-file -p` 核對 #569 及 #673 的 `receipt.py`。兩檔預演均可編譯，雙方所列函式及 `SERVICE_FLOW` 內容保留。
- `git merge-tree --write-tree a2e6e6d6 ce712d23` 對 #688 新版得到 `a28c8fc4dd49f8abd44840964fb5ce4d43362146`。以 `git archive` 匯出該樹，在副本重跑上節 #688 兩條命令，契約產生器一致，12 通過、128 未選。P5 仍由訂閱分支交付。
- `git merge-tree --write-tree a2e6e6d6 639bb8a5` 對 #692 得到 `b3442690c70f08d26b6ac6014a335e077113bdf5`。匯出副本執行 `run_matching_suite tests/modules/crm/test_ux5_attribution_crm_flows.py::test_g14_a_partial_refund_after_termination_keeps_the_original_ruling tests/modules/crm/test_ux5_attribution_refund_periods.py`，6 通過。CRM 全組 235 通過是上節預演的結果。

### 2026-12-29 舊鍵重播遇到同版異動

基準 `04403c090d633c0a865cdd1f23fa7d3928461351`，修正前 `e2b95b1525d924bbb5ab0af189c39242b6e4cbd7`，本機修正 `29470d608e72d6f160c12bd57da2c93f530725be`。合成來源沿用版號時，審查人不能把舊評次的方案視為現行報價。此項追蹤 R1／UC-03-A-E01。

| 觸發情境 | 修正與實際行為 | 驗證與限制 |
|---|---|---|
| 已有新評次，同一 `fixed-v1` 方案的月費從 TWD 1,200 變成 2,700 | 舊版依版號比對，原鍵重播顯示 1,200 且 `available`。新版保留收據原金額，該列為 `unknown`，另一個組合及新版報價仍為 `available` | [重播反例](test_ux5_staff_sales.py) 使用正式評估 API、合成來源及 TestClient。舊版 3 項失敗，退出 1。新版含原有停售、來源中斷、重複來源與評估期間停售，共 7 通過、39 未選，退出 0 |
| 契約文件包或上架說明更動，版號不變 | [Workspace.eligible_at 與 MatchingService._staff_sale_view](../../../apps/api/src/modules/matching/service.py) 取原評次的 `Listing`、`Offer` 全欄位，包含不在回應內的文件包識別碼。版本相同但內容矛盾時用既有 `unknown`。已停售、失效或版本已換仍為 `unavailable` | 逐案比對整份回應及重播前後的儲存狀態。僅即時可售標記改變，未改歷史、收據、稽核、outbox 或其他組合。沿用 S03.1「可售狀態待確認，暫不可申辦」與原篩選條件 |
| 送出重評後、回應前才改價 | [test_repricing_during_evaluation_and_restoring_original_terms](test_ux5_staff_sales.py) 在合成來源第一次讀取後換價。初次 POST 保留 1,200 且標為待確認。下一次 GET 顯示新評次 2,700 可售。還原原價及條件後，以原鍵取回完整原結果 | 在兩個獨立副本重跑下方四例。僅替換合成目錄輸入，正式 HTTP、判定、事件與儲存流程照常執行。確認重播無額外寫入 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 兩項未登錄。原 #613 證據不適用新版 | 待新版合併、DEV-22 更新及 1440×900 繁中 Chrome／Edge 實機重收 |

沿用[本輪環境與函式](#本輪實跑與重現命令)。舊版在獨立匯出目錄只帶入上述測試檔即可重現。此修正沒有新增 API 欄位、事件或 migration。

```bash
# e2b95b15 加入 29470d60 的測試檔
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_staff_sales.py -k changed_terms
# 29470d60
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_{staff_sales,matching_subflow_behavior}.py -k 'staff_sales or a_e01'
```

`22fc39580364142fbe6d9f942f4bce9981a9a65e` 僅補評估途中改價案例，測試檔 SHA-256 為 `1a19462e6aa43cac15f1225c28e845b32cafcc8bad0b4a19b93171ff28968a9a`。分別以 `git archive` 匯出 `e2b95b15`、`29470d60`，僅放入同一份 `tests/modules/matching/test_ux5_staff_sales.py`。在各自根目錄以 `run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_staff_sales.py -k 'repricing or changed_terms'` 重跑，修正前 4 失敗、3 未選，退出 1。修正後 4 通過、3 未選，退出 0。 在 `22fc3958` 執行 `run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_staff_sales.py`，7 通過，退出 0。

在 `29470d60` 重跑下列各組，均退出 0。匹配全組 377 通過，PostgreSQL 多連線 13 略過（migration 5、復原 8，待 hosted）。型錄與 QA 31 通過，三寬收據與共用情境 114 通過，管理端 Node 188 通過。契約產生器一致，358 操作、702 schema、82 事件驗證通過。另以[三寬收據與退修複驗](#2026-12-29-三寬收據與退修複驗)的 `uat-app-bridge.py` 接正式 App 與 TestClient，在 JSDOM 的 1280、1440、1600 三寬均從 5 列篩至 2 列，重評 POST 依序 1、0、0 次，業務讀取均回 403。合計只新增 1 評次、1 收據、1 活動、1 稽核及 1 outbox。未執行瀏覽器。

```bash
U=tests/e2e/ux5_uat
node --check "$U/matching.mjs"
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/catalog/test_ux5_catalog_sales.py qa/test_ux_v{4,5}_matching.py
run_matching_suite "$U/test_matching.py" "$U/test_runner.py::test_all_selected_share_member_fixture" "$U/test_receipt.py" "$U/test_runner.py::test_registered_worlds_share_the_capture_contract"
node --test --test-concurrency=2 apps/admin/tests/matching-desktop.test.mjs tests/modules/matching/*.test.mjs
python scripts/check_contract_generator_parity.py
python scripts/validate_contracts.py
```

隔離副本預演 #688 的 `ce712d233869b07ca19c2b5b6300dbdca4b1a1bc` 及 #692 的 `639bb8a5ec6aa7efaab7a5d53ebc6682585a5134`。從 `29470d60` 分別用 `git merge-tree --write-tree` 得到 `f0ab5596d420a6eee6e4e1d09441297f2926b83f` 及 `59c9b7f0dbf64bbef386f0771243a8955bb3726c`，皆無衝突。將前者載入暫存索引，套用 #692 基於 `04403c09` 的四檔差異，結果為 `d09ca3a7af426fc233a37d5baad4afcdc622d270`。核對後者的 matching、CRM 及退款候選測試檔均無差異。匯出三方檔案樹後，依[三寬收據與退修複驗](#2026-12-29-三寬收據與退修複驗)的 #688 指令做契約重建與訂閱、匹配選測，契約一致且 15 通過、128 未選。再用[三寬篩選、還原與轉送複核](#2026-12-29-三寬篩選還原與轉送複核)的 G14 與退款期間指令，6 通過。各組皆退出 0。未合入兩張 PR，CRM 全組仍待 #692 合入後重跑。

### 2026-12-29 三寬收據的讀取時序

[matching.mjs](../../e2e/ux5_uat/matching.mjs) 逐一開啟 1280、1440、1600 三個寬度，只有第一次會重評。原本 [matching_evidence](../../e2e/ux5_uat/receipt.py) 只確認首寬涵蓋評估時間，後兩寬即使在評估發生前就讀到新評次也能通過。修正後各次起訖須帶時區且依次完成，沿用首寬原有的評估時間檢查。未改產品、契約、資料庫或其他畫面的驗證。

| R2 情境 | 舊版 `280ce6581295ec706b52c5560e1ec234a0bec4f0` | 修正 `197a54778981a9608ede2897e391a2ecf8f49b64` |
|---|---|---|
| 1440 在重評前已讀到新結果、1600 與 1440 重疊、1440 起訖無時區 | [同一測試檔](../../e2e/ux5_uat/test_matching.py) 僅改各項時間欄位。正式 `receipt.report` 均未拒絕，3 失敗、61 未選，退出 1 | 三項均拒絕，加正常 `partial` 共 4 通過、60 未選，退出 0 |
| 正常流程與共用收據 | 既有 114 通過。另跑停售及 P9 選測 9 通過。正式 App 在 JSDOM 連 TestClient 三寬 5 → 2 列，重評 POST 1／0／0 次，業務 403，評次、收據、活動、稽核與 outbox 各增一筆。G14 單測仍回 409，退出 1 | 離線收據與共用工作台 117 通過，Node 188 通過，均無略過。腳本語法、契約重建一致性、契約驗證、文件及差異檢查均退出 0。與 #569 `23c3eb11`、#673 `5ed0c694` 預演合併 `receipt.py`，語法及三方修改函式的 AST 相符 |

在舊版獨立工作樹使用下列前四行重現，在修正版跑末兩行。沿用[環境與測試函式](#本輪實跑與重現命令)及上節 Node、契約指令。兩版測試檔 SHA-256 均為 `3484b242a0bff6e9338dd0c280a5a9006164299fa4f15efd751438b1118c051a`。離線收據只驗證合成資料及觀察紀錄。兩項正式驗收仍待新版合併、DEV-22 更新與 Windows 繁中 Chrome／Edge 重收。

```bash
U=tests/e2e/ux5_uat
probe_dir=$(mktemp -d)
git show 197a5477:"$U/test_matching.py" > "$probe_dir/test_matching.py"
PYTHONPATH="$PYTHONPATH:$U" run_matching_suite --rootdir=. "$probe_dir/test_matching.py" -k 'before_reassessment or overlapping_widths or missing_offset'
run_matching_suite "$U/test_matching.py" -k 'before_reassessment or overlapping_widths or missing_offset or partial'
run_matching_suite "$U/test_matching.py" "$U/test_runner.py::test_all_selected_share_member_fixture" "$U/test_receipt.py" "$U/test_runner.py::test_registered_worlds_share_the_capture_contract"
```

### 本次回歸與重現

使用下方[實跑命令](#本輪實跑與重現命令)的環境變數與 `run_matching_suite`。下列四組 matching 依檔案分組，`013b50c0` 共 373 通過，`03fe7f52` 分別通過 232、68、22、52 項，合計 374 通過，見 `final-*.log`。第一組另有 13 項 PostgreSQL 多連線測試跳過，需 hosted 模組工作執行。兩版型錄與 QA 各 31 通過。KYC、契約、訂閱與管理端未再修改，`013b50c0` 的 KYC 38、契約 49、訂閱選測 9 項通過。Node 187 通過、零跳過，管理端建置成功，有 Vite 大檔警告。以上命令退出 0。

```bash
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_{service_scope,reassessment_invariant,contract_impact,contract_impact_http,matching_migration,postgres_recovery,persistent_composition}.py
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_{matching_subflow_behavior,staff_sales,denial_validity,overdue_notice}.py
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_{reevaluation_gap_fix,recorded_gap_fix,validity_snapshot}.py
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_{equivalent_instants,evaluation_recovery,http_preconditions,idempotency_headers,json_member_uniqueness}.py
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/catalog/test_ux5_catalog_sales.py qa/test_ux_v{4,5}_matching.py
python -m pytest -p no:cacheprovider -q tests/modules/kyc_suitability
python -m pytest -p no:cacheprovider -q tests/modules/contracts_entitlements
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k 'decision_sheet_agrees_with_acceptance_for_two_services or b_e01_assessing_another_service or two_service or suitability or reassessment'
node --test --test-concurrency=2 apps/admin/tests/matching-desktop.test.mjs tests/modules/matching/*.test.mjs
npm run build --prefix apps/admin
python scripts/check_contract_generator_parity.py
python scripts/validate_contracts.py
python scripts/validate_docs.py
python -m longhao_platform.main --check
git diff --check 04403c09...HEAD
```

`api/build_contracts.py` 重建 `api/openapi.yaml`，只擴充選填欄位。事件、權限、資料庫與 migration 未變。產生器、契約、文件與 14 模組合成載入均退出 0，358 操作、702 schema、82 事件、653 正例、664 反例。與 #688 `6a858abe5bd0be71607f00d5a07421c732dc2751` 以 `git merge-tree --write-tree 6a858abe 013b50c0` 預演無衝突，匯出樹 `92e6230fe3310281803d66db0c40b8dd820d1c97` 的產生器一致性及 `test_ux5_{service_scope,reassessment_invariant}.py -k p9` 兩例退出 0，見 `preview.log`。#688 更新後以 `git merge-tree --write-tree acfc2f0c 03fe7f52` 預演亦無衝突，在匯出樹 `9a451ecbf6aa0f7da015bf4e214bf4b821a68c36` 重跑產生器與 `test_ux5_{service_scope,reassessment_invariant,staff_sales}.py -k "p9 or ambiguous_current_sale"`，3 通過，見 `preview-latest.log`。

### 退修探測與三寬工具

在基準匯出副本執行原探測，並將 `013b50c0` 的 `test_ux5_staff_sales.py` 放入同一路徑驗證缺少即時狀態，見 `baseline-probes.log`。R2 原探測也在修後重跑。舊工具失敗與提案驗證分開記錄。

```bash
E="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.orchestrator/evidence/ux5-match-991d0cf8cdb4"
PYTHONPATH=.:apps/api/src:tests/modules/catalog python "$E/paused_listing.py"
PYTHONPATH=.:apps/api/src:tests/modules/catalog python "$E/paused_replay.py"
node "$E/reevaluate_enabled.mjs"
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_staff_sales.py
python -m pytest -p no:cacheprovider -q --tb=short tests/e2e/ux5_uat/test_matching.py -k partial
```

僅在 `013b50c0` 與 `03fe7f52` 的臨時副本加入 `matching.mjs`、`receipt.py`、`test_matching.py`、`README.md` 提案，補丁 SHA-256 為 `ac1c3f139193d85c9dd3186629a6401986112afdb5372a15717380cf606722b6`。首次共用測試缺 jsdom，補齊既有依賴後重跑。副本 `cc04c64e45d5b5424b35e5eaea791dd397689494` 與 `794a405ab3a87ce569f13d2ea8953eef80aa6d21` 下列命令各退出 0，各 57 通過，見 `uat-final.log` 與 `uat-latest.log`。以 TestClient 和合成畫面核對收據，未啟動瀏覽器，未把副本結果計入本分支。

```bash
node --check tests/e2e/ux5_uat/matching.mjs
python -m pytest -p no:cacheprovider -q --tb=short tests/e2e/ux5_uat/test_matching.py tests/e2e/ux5_uat/test_runner.py::test_all_selected_share_member_fixture
```

### 持續中斷與撤回後重評

從 `50f007325a7ae61063d7545d59f5b38816b3a857` 補到 `33d52c0a8e585690a69e316404739e40cdf32eb3`。實際測試見 [S03.1 與 S03.2 操作](ux5-clarification-case.test.mjs)、[抽屜重播與版本衝突](ux5-clarification-drawer.test.mjs)、[HTTP 的 B-E02 兩種來源失敗](test_ux5_matching_subflow_behavior.py)。沿用[實跑命令](#本輪實跑與重現命令)的環境變數與 `run_matching_suite`，`E` 為上節退修探測目錄。第一行額外探測把 TestClient 取得的三種評估回應交給正式管理端 App，在 JSDOM 觸發按鈕並計算送出次數。POST 回應為合成資料。

```bash
python "$E/codex-repair/r2-unavailable.py"
node --test --test-concurrency=2 tests/modules/matching/ux5-clarification-{case,drawer}.test.mjs
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_matching_subflow_behavior.py -k b_e02
```

`33d52c0a` 重跑本次回歸所列四組 matching。第二組 68 通過，其餘三組合跑 306 通過、13 項 PostgreSQL 多連線跳過。型錄與 QA 31 通過，管理端 188 通過、零跳過，建置成功，仍有 Vite 大檔警告。各組退出 0，見 `outage-{flow,rest,qa,node,build}-33d52c0a.log`。

三寬 UAT 在分支重跑上節 `-k partial`，仍因 1280 收據不符失敗 1 項，退出 1。只在隔離副本套用同一四檔提案，檔案樹 `08b590dbcc1e1817940a7f724e373e2ebe9842a4` 的語法檢查與 57 項離線驗證皆退出 0。見 `outage-uat-{branch,isolated}-33d52c0a.log`。當時尚未取得四檔寫入範圍，後於 `bfce9eac` 納入。

Windows 工具仍固定在 #613。`tools/ux5-match-windows/match.mjs` 的 `UC-03-A-N01:filter`、`run_match.py` 的預期文字與 README 仍比對「僅列出符合資格的組合」，須同步核對「符合資格且目前可訂閱」、重評啟用條件、實際寫入次數與舊限制。不可直接採用舊版收據。

[PR #700 的舊快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52303913260/job/161757493946) 在 `50f00732` 只有 CRM G14 退款預覽回 409，基準亦重現。以 `git merge-tree --write-tree 33d52c0a 483c9324` 預演 [#692](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/692)，在匯出樹 `127098c31fc41af8a6b7b3f801d0bff8d970b0e1` 執行下列兩組，各退出 0，分別 7、1 通過。見 `outage-merge-692-33d52c0a.log`。本分支未納入該修正。

```bash
python -m pytest -p no:cacheprovider --tb=short -q tests/modules/crm/test_crm_contract_worker_http.py::test_consumer_applies_every_officially_registered_m10_subscribed_event tests/modules/crm/test_ux5_attribution_crm_flows.py::test_g14_a_partial_refund_after_termination_keeps_the_original_ruling tests/modules/crm/test_ux5_attribution_refund_periods.py
python -m pytest -p no:cacheprovider --tb=short -q tests/modules/ownership_pool/test_consumer.py::test_sequence_gap_is_held_for_retry
```

## PR #613 合併衝突與跨卡驗證

看板因 `merge_conflict` 解除 `e20006f83d631a0bb765783bd495799dcc4ee43d` 的交審鎖。以 `codex/ux5-match` 一般合併 `origin/dev@2aa55ba752d3b5556ba1d18e12085ed6202bbf41`，檢查點為 `ad48c5040bd150b80826bc79299581fc06511353`。下文的原始修復、舊版重現與歷次結果保留供比對。最終候選及 PR 分支以交接紀錄為準。

| 驗收項 | 依據與處理 | 本次驗證 | 限制 |
|---|---|---|---|
| 共用契約衝突 | `git merge-tree --write-tree e20006f8 2aa55ba7` 退出 1。由合併後的 `api/build_contracts.py` 重建 `openapi.yaml` 和 `schema-index.json`。合併 `config/rbac-matrix.csv` 的兩條 M03 通知權限與 M13 全部變更，`qa/test-catalog.json` 保留 UAT-M03-018 和 UAT-M13-016 至 020 | 比對共同基準 `8da16ff8`、雙親與合併版，`dev` 加本卡增量等於合併結果。321 操作與權限、627 schema、76 事件、321 fixtures、239 模組和 14 跨模組案例。兩個父版本與合併版的產生器一致性檢查皆退出 0 | 未改權限條件或新增正式政策 |
| UC-03-A-4、A-E01 與 UX5-CATALOG C-3 | `_CatalogMatchingInputs.read` 在沒有到期重評批次時回傳原來源。`MatchingService.subscription_input` 仍讀到舊的可售模型，訂閱的 `_terms`、`guard_terms` 因而放行 | `ad48c504` 僅加交接包的測試，在 M05 停止新售且未發重評事件後，舊選配建單 201、建單後再停售送簽 202。預期分別為 409 `match_handoff_unavailable` 和 409 `subscription_terms_unavailable`。兩例失敗，退出 1 | 看板已交 UX5-CATALOG 修復，Supervisor 協調範圍。整合試驗 `213a4ff2` 的 8 項通過見交接包 `checks/match.txt`。補丁未合入 #613，不能據此通過跨卡驗收 |
| P5 申辦進度 | `Subscriptions._check` 讀取原狀態 | S04.1 函式顯示 `passed`，S04.2 為 `pending`，承接 422 | 沿用 UX5-SUBSCRIPTION 分工 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 逐步差異與畫面欄位見下表 | 均未登錄 | 待合併後按 merge SHA 重驗，含停售接合與 Windows 1440×900 繁中兩畫面、權限及恢復證據 |

本機紀錄目錄為 `$E/sync-e20006f83d63/`，`E` 與 `run_matching_suite` 定義見[實跑命令](#本輪實跑與重現命令)。`compare.py` 與 `compare.log` 逐項比對上述契約及案例。`paths.txt` 列出的 42 檔皆在本卡範圍。C-3 的重現只在臨時目錄載入測試，產品使用目前工作樹。

```bash
PACK="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.artifacts/ux5-handoff-1227-13"
probe_dir=$(mktemp -d)
mkdir -p "$probe_dir/qa"
git show ad48c504:qa/test_ux_v5_subscriptions.py > "$probe_dir/qa/test_ux_v5_subscriptions.py"
patch --batch --forward -d "$probe_dir" -p1 < "$PACK/catalog/probes.patch"
run_matching_suite --import-mode=importlib --rootdir=. "$probe_dir/qa/test_ux_v5_subscriptions.py" -k test_catalog_pause
```

### 合併後的本機回歸

此處指合併 `dev` 到任務分支。實作與測試版本 `ad48c504`，後續僅更新本檔。沿用[下方命令](#本輪實跑與重現命令)，另列本次加跑的組別。測試組別有重疊，分開列計。

| 檢查 | 退出碼與結果 | 紀錄 |
|---|---|---|
| N1／P6、P7、P8、P5 與四步內列舉 | 各 0。P6 承接 422 並列研究待重評，P7 連續更新後兩項都須重評，P8 已生效服務維持 active。P5 差異仍在。12,870 種中 0 種漏擋 | `probes.log`、`enumerate.log` |
| UC-03、KYC、契約、訂閱 | 各 0。匹配 367 通過、13 項 PostgreSQL 多連線略過。KYC 38、契約 49、訂閱 76 通過。狹義重評、服務範圍與通知 44 項包含在匹配套件內 | `matching.log`、`kyc.log`、`contracts.log`、`subscription.log`、`narrow.log` |
| 目錄、QA 九檔、UC-03 離線收據 | 各 0。分別 55、91、51 通過。另載入的 C-3 反例退出 1，兩例失敗 | `catalog.log`、`qa.log`、`receipts.log`、`c3.log` |
| S03.1、S03.2 與管理端 | 各 0。Node 181 通過、0 略過，含 1440×900 繁中 DOM、失去權限、結果未知與原鍵恢復。建置通過，Vite 提示主檔超過 500 kB | `node.log`、`build.log`。未在 VM 啟動瀏覽器 |
| 契約、文件、SQL、平台與提交快照 | 各 0。584 正例、597 反例，14 個 SQL 檔語法、14 個模組載入及提交快照 2,565 檔通過。另以 `git merge-tree --write-tree 4f11ea7c 432dddca` 試合併，產生器檢查通過 | `parity.log`、`validate-*.log`、`public-snapshot.log`、`preview-parity.log`。正式資料庫未套用提案 |

```bash
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching/test_ux5_{reassessment_invariant,service_scope,overdue_notice}.py
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/catalog/test_ux5_catalog_subflow_behavior.py
run_matching_suite --import-mode=importlib --rootdir=. qa/test_ux_v{4,5}_{matching,subscriptions,service}.py qa/test_ux_v4_shell.py qa/test_ux_v5_workbench_assignment.py qa/test_ux_v5_catalog.py
```

舊候選 `e20006f8` 的 [GitHub Actions 52038690781](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52038690781) 六項成功。新候選須重新獨審並取得同版 CI 結果。

## PR #613 前輪退修與交付範圍

接手分支 `antigravity/ux5-match` 的候選 `103edda250f7da65a978784f17a519ecac02f65e`。Claude 在前一版 `bc9d31a79fe8d7e425e22d23d7ed4e4e1657dfcd` 與這一版均確認 N1 漏擋，詳見本機 `.orchestrator/evidence/ux5-match-103edda250f7/review.md` 及同目錄 `enumerate.py`。普通合併 `dev@8da16ff86ff1bacd72d298b10f28f764b8e021fe` 得 `8d61c5beec5959e7a206c2dd5bdad175aa805516`。契約依兩方合併後的產生器重建，保留兩方全部測試編號。以下證據以實作版 `2d8c286d6ea3aa86b4035f0d094edc760206a631` 為準，候選完整 SHA 另見 PR 與看板。歷次結果保留供比較。

**UC-03-C 不變式**　KYC 更新後，尚未重新評估的每項已售服務都必須列為否決、待重評或未評估。缺任何一項的有效依據，公司承接須拒絕。待重評本身不暫停已生效服務。只有同一服務的新非否決評估能解除原否決。

| 驗收項與觸發 | 呼叫路徑與調整 | 重現與驗證 | 證據或限制 |
|---|---|---|---|
| N1／P6 合評只否決外匯 | M03 `request_due_diligence_refresh` 和 `customer.profile_updated` 都呼叫 `mark_standing_assessments_reassessment_due`。它和 `_suitability_by_service` 共用 `standing_assessments_by_service`，逐項保留合評涵蓋的服務 | 舊版更新後漏列研究服務，僅重評 `leveraged_fx` 就能承接 200。新版先列外匯否決、研究待重評，外匯轉適合後 S04.2 仍為 `pending`，承接 422 指明 `RESEARCH_ACCESS`。補評後才能承接 | [HTTP 回歸](test_ux5_service_scope.py) `n1_p6` 三例，含先單獨補評再更新及風險變動。每次拒絕比對契約、權益、工作、承接、發票、付款及退款資料 |
| N1 全部短序列 | [列舉測試](test_ux5_reassessment_invariant.py) 以兩項已售、一項未售、適合、各子集否決及無法歸屬否決排列。獨立記錄最後更新後的覆蓋範圍 | 四步內含更新的 12,870 種組合，舊版 50 種漏擋，新版 0。檢查分類互斥、無遺漏、評估版本唯一且順序不變 | 使用 M03 標記函式、兩個正式投影與 M02 `ready_for_acceptance()`，僅儲存與外部來源為合成。HTTP 結果另驗 |
| 重簽後舊評估遮蔽新條款合評 | M01 投影排除重簽前的評估，M03 仍保存歷史。改在更新時的最後一筆記下 `kyc_refresh_at`，按版本判斷哪些結果已過期 | `7935a629` 對重簽前評研究、重簽後合評部分否決、更新後只補外匯仍會放行。修正版列研究待重評。連續更新、附條件、否決及編碼回讀另驗 | `test_re_signed_terms_do_not_lose_the_refresh_of_a_partially_denied_assessment`。M03 `postgres_repository._ADDED` 兼容舊位元組，[儲存契約](../../../database/proposals/ux-v5/matching/persistence-contract.md) |
| P1 雙序、P2、P4、N2、F6、U1 | 合評中其他服務的肯定判斷可補足從未評估的服務，不覆蓋既有否決或待重評。未售服務不替代已售服務 | [雙服務](test_ux5_service_scope.py) 的 `n1_p1`、`n1_p2`、`n1_p4`、`joint_denial`、`u1` 及 [C-N01](test_ux5_matching_subflow_behavior.py) 升級、延遲投影、已生效服務 | 公司承接用 `ready_for_acceptance`，權益另用 `allows`，人工暫停不自動解除 |
| C-N01 與雙服務終止 | 對照 `.artifacts/ux5-subscription-103e-1227-09/613-notices.patch`，`Desk.terminate_active_contract` 建立本人、契約、精確時點、理由、退款評估旗標相符的合成原件 | 接合版 `853228fc` 的舊測試因通知不符收到 422。改後終止 200、提議續行 409、重評後兩項仍撤權。另在 [訂閱行為](../ux5_subscription/test_ux5_subflow_behavior.py) 加入付款前終止雙服務的原件及撤權驗證 | 原 6 組雙服務承接斷言全保留。單獨的 #613 只驗原件存在，內容不符拒絕由 UX5-SUBSCRIPTION 的 M02 接合版驗證 |
| G16、Q1、R1、R2、G17 | 沿用 M02 暫停原因與逐服務判斷，通知 worker 對 queued 和 unknown 先查收據，provider 依租戶和冪等鍵去重 | [M02](../contracts_entitlements/test_ux5_matching_service_scope.py)、[雙服務](test_ux5_service_scope.py)、[通知查詢及重送](test_ux5_overdue_notice.py) | 正式通知通道尚未接入，未寄送真實訊息 |
| P5 由 UX5-SUBSCRIPTION 處理 | `subscriptions/service.py:442` 以原 `state` 判斷 S04.1。此處不改訂閱產品碼 | 雙服務皆適合，排程更新 KYC 並跑 worker，尚未補評時比較 `Subscriptions._check`、S04.2 和公司承接，依序為 `passed`、`pending`、422 | `ux5-match-bc9d31a79fe8/test_review_probe.py::test_p5_s04_1_check_while_a_service_is_due`，只比較 S04.1 讀值函式，未實測該畫面 |
| `operational_acceptance_sha` | 待 PR 合併後重跑同一 merge SHA | 尚未登錄 | 不以候選代替 |
| `ux_v5_acceptance_report` | 待同一合併版的行為測試與 Windows 1440×900 繁中瀏覽器紀錄 | 尚未登錄 | S03.1、S03.2 的專屬狀態、負向權限、未知與恢復都要收證 |

[子流程差異表](#子流程差異表) · [畫面狀態](#畫面狀態差異表) · [欄位與操作](#畫面欄位與操作差異表)。門檻、重評週期與人工覆核範圍維持 TBD，待具名業務與法遵核定。

### 本輪實跑與重現命令

產品及測試定稿於 `2d8c286d6ea3aa86b4035f0d094edc760206a631`，之後只更新驗收與儲存說明。舊版探測及修正後紀錄位於本機 `.orchestrator/evidence/ux5-match-103edda250f7/codex-repair/`。下表各組有重疊，分開列計。沒有啟動開發伺服器、瀏覽器或外部供應商。

| 檢查 | 退出碼與結果 | 紀錄 |
|---|---|---|
| 舊版 `103edda2` 探測 | 探測腳本均退出 0，但輸出顯示 P6 承接 200、50 種漏擋。於 `649b11dc` 加斷言後，P6 三例及列舉測試均退出 1，漏列研究服務 | `before-http.log`、`before-enumerate.log`、`red-p6.log`、`red-invariant.log` |
| 重簽變化、審查探測 | `7935a629` 產品碼加重簽測試退出 1。修正後列舉、重簽及編碼 3 項通過。P6 422、P7 連續更新、P8 兩項 active、P5 如上，探測與列舉均退出 0 | `red-resign.log`、`resign-and-invariant.log`、`final-probes.log`、`final-enumerate.log` |
| Matching 全目錄，含 UC-03-A、B、C、G17、N1 | 0，367 通過、13 略過。離線 migration 與暫停原因 SQL 提案通過，5 項 migration 和 8 項復原的 PG 多連線待 hosted CI | `final-matching.log` |
| KYC、契約、訂閱 | 各 0，分別 38、49、76 通過，含原 `test_uat_m02_011`、雙服務及付款前終止 | `final-kyc.log`、`final-contracts.log`、`final-subscription.log` |
| QA 六檔、UC-03 離線 UAT 收據 | 各 0，47、51 通過。收據測試沒有實際瀏覽器執行 | `final-qa.log`、`final-receipts.log` |
| 桌面 DOM、admin build | 各 0，Node 181 通過、0 略過。TypeScript 和 Vite 建置成功，主程式超過 500 kB 有警告 | `final-node.log`、`final-build.log` |
| 產生器一致性、契約、SQL、文件、模組載入 | 各 0，308 操作、600 schema、76 事件、562 正例、579 反例、14 個 SQL 檔、248 驗收案例、182 追蹤列、14 個模組 ready | `parity.log`、`validate-*.log` |

在專案 Python 環境及已安裝 admin 依賴的工作樹根目錄執行。原審查資料夾 `E` 只用於比對舊探測。可在兩個獨立版本的工作樹使用同一份探測，讀取 RESULT 與列舉輸出。庫內回歸不依賴該資料夾。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
E="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.orchestrator/evidence/ux5-match-103edda250f7"
python -m pytest --import-mode=importlib --rootdir=. -p no:cacheprovider -q -s "$E/test_review_probe2.py" "$E/../ux5-match-bc9d31a79fe8/test_review_probe.py::test_p5_s04_1_check_while_a_service_is_due"
python "$E/enumerate.py" 4
python -m pytest -q -p no:cacheprovider tests/modules/matching/test_ux5_reassessment_invariant.py
python -m pytest -p no:cacheprovider -q tests/modules/matching/test_ux5_service_scope.py -k n1_p6

run_matching_suite() {
  python -c 'import yaml,pytest,sys; yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -p no:cacheprovider --tb=short -q -rsx "$@"
}
run_matching_suite tests/modules/kyc_suitability
run_matching_suite tests/modules/contracts_entitlements
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/matching
run_matching_suite --import-mode=importlib --rootdir=. tests/modules/ux5_subscription
run_matching_suite --import-mode=importlib --rootdir=. qa/test_ux_v{4,5}_{matching,subscriptions}.py qa/test_ux_v4_shell.py qa/test_ux_v5_workbench_assignment.py
run_matching_suite tests/e2e/ux5_uat/test_matching.py
node --test --test-concurrency=2 apps/admin/tests/matching-desktop.test.mjs tests/modules/matching/*.test.mjs
npm run build --prefix apps/admin
python scripts/check_contract_generator_parity.py
python scripts/validate_contracts.py
python scripts/validate_sql.py
python scripts/validate_docs.py
python -m longhao_platform.main --check
git diff --check origin/dev...HEAD
```

## 前輪整合紀錄

- 實作起點 `53c664e6`；接回 `claude2/ux5-match@40c58b8b`（`67682f87`），並已用一般合併接入 `origin/dev@bf405c5f`（PR #598 `UX5-SUBSCRIPTION` 與 PR #600，`b414e465`）、`origin/dev@4fe36440`（PR #597 `UX5-PEOPLE`，`85eb1764`）、`origin/dev@bbf3943e`（PR #595 `UX5-AML`、#601、#605、#606 `UX5-PEOPLE`，`e1632e58`）、`origin/dev@e72cfeef`（PR #620 `UX5-CATALOG` 與 #622，`adff25a5`）及 `origin/dev@230d4d6c`（PR #617 `UX5-AUDIT`，`13818f14`）。
- 續作修正：`4cf154bb` 補改版前評估過濾（`synthetic_projections.py` 對齊 `M01EventConsumer._assessed_before_revision`）、抽出 `SuitabilityStatus.acceptance_status()`、移除舊測試 `required(...)` 包裝並重寫 `service-suspension-reasons.sql` 與 `test_ux5_matching_migration.py`；`7742b6ff` 將 `trg_guard_entitlement_restriction_source` 改為 `AFTER INSERT OR UPDATE`（確保 RLS `WITH CHECK` 先於跨租戶 FK／觸發檢查）並修正測試之 `DELETE,TRUNCATE,REFERENCES,TRIGGER` 權限斷言、`BEGIN;`/`ROLLBACK;` 包裝、`user="postgres"` 切換角色與 `d_man_bad_policy` 改用 `ent2` 避開唯一索引碰撞；`75bc5eff` 依 `9b87d1d0` 移除 `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py` 三項已失效 `needs_match` 標記（未整包拉入隔離整合 bundle）；`13818f14` 同步 `origin/dev@230d4d6c` 並解決 `qa/test-catalog.json`（`module_case_count: 231`）後重建契約（297 操作、559 schema、75 事件、245 驗收案例）。
- 本輪以 PR #613 標記 Ready 並交 Claude 獨審；舊版 `7742b6ff` 之 hosted CI（run `51947335231`）結果不搬移至新版，新候選 SHA 之 hosted CI 為 pending。

## 需要先知道的事

1. **G16、Q1、R1、U1 沿用 M02 的逐服務判斷，N1 以本輪退修結果為準。** 權益改逐服務判斷適合度，只有 `condition_not_met` 單一原因的自動暫停會隨條件恢復；主管人工暫停禁止使用 `condition_not_met`，且已暫停時仍會保存新原因與新版本。正式資料庫須由 migration owner 套用提案 [service-suspension-reasons.sql](../../../database/proposals/ux-v5/matching/service-suspension-reasons.sql)（尚未套用正式庫）。
2. **G17 已實作合成通知記錄、查詢端點與重試／查詢先於重送 worker（`a3776957` 及本輪補強）。** 新增 `GET /customers/{customer_id}/portfolio-matching/overdue-notices`、`GET /member/portfolio-matching/overdue-notices` 與事件 `portfolio_matching.overdue_notice_recorded`；對客範本文字與通知期限仍為 **TBD**，正式外部通道尚未介接。背景排入通知不再遞增 `workspace.version`，避免覆蓋 `POST .../evaluations` 的 ETag。
3. **「重新評估」在沒有新事實時停用。** 過期、尚未評估或回報來源失敗撤回後可重評。結果未知仍先查詢再重播。原三寬 UAT 的修正進度見本次退修表。
4. **瀏覽器畫面未實測。** 本機不得啟動瀏覽器。抽屜與表單的行為以 JSDOM 掛載正式 App 驗證，1440×900 的版面須由 hosted 或 Windows 驗收環境補跑。
5. **政策值待核定。** 投資期限、流動需求與偏好的題目代碼沿用 DEV-19 測試的暫定名稱。M05 型錄目前沒有期限與流動需求欄位，只有合成型錄會提供。沒有提供時不比對，也不自訂門檻。
6. **服務歸屬只接在合成投影。** 正式的 M02 適合度來源也須套用同一規則：評估未涵蓋、或規則只否決其他服務時，不得改變該申辦服務的狀態。
7. **無法歸屬的否決會停掉全部受評服務。** 核決人推翻規則結論時，評估只有一個總結論，沒有逐項服務的決定。系統採保守處理，畫面不會列出「不合適的服務」。要細分須由 M03 增加逐項核決。
8. **同一收件只能提出一次更正。** M01 沒有結束更正案的命令，客戶回覆後再提會回 `correction_already_open`（`customer_identity_application/repository.py` 的 `open_corrections`）。待辦會提示先查原要求，但第二次更正須另有收件，或由 UC-01 補上結束方式。
9. **處理建議沒有結案。** 契約作業員讀得到建議，契約變更仍走 UC-04 既有流程。UC-04 沒有接收或結案的命令，所以建議會一直列在待辦，直到同一契約有新建議取代。

## 合併後驗收退回

審查人在合併版 `e50bd7db` 退回 G16、Q1、R1、R2、G17。依據為 `.orchestrator/evidence/ux5-match-merge-e50bd7dbc2b8/acceptance-decision-8db92d9c/decision.md`。

回歸在 [test_ux5_service_scope.py](test_ux5_service_scope.py)，契約含 `RESEARCH_ACCESS` 與 `leveraged_fx` 兩項服務，經 HTTP 簽署、評估、承接與付款。只有 AML 放行到期是在合成來源設定。

| 項目 | 退回時的實際結果 | 現況 | 回歸（省去 `test_`） |
|---|---|---|---|
| R2 否決被蓋掉 | 合評否決 `leveraged_fx` 後只重評 `RESEARCH_ACCESS`，**公司承接成功並成立契約** | **已修（合成驗證）。** `project_suitability_gate` 改由 M03 評估逐服務計算，未重評的服務保留原否決，承接回 422；M02 重評只恢復已重評的服務 | `r2_company_acceptance_still_refuses_after_only_the_other_service_is_reassessed`、`r2_reassessing_one_service_never_lifts_the_denial_of_the_other` |
| Q1 另一項被停 | 只否決 `leveraged_fx`，`RESEARCH_ACCESS` 也 `suspended` | **已修（合成驗證）。** M02 `SuitabilityStatus.allows` 改逐服務判斷 | `q1_a_denial_of_one_service_leaves_the_other_one_active` |
| G16 不恢復 | 重評適合後仍為 `suspended` | **已修（合成驗證）。** 僅 `restriction_codes == ["condition_not_met"]` 且 KYC／AML／期間皆滿足時恢復 `active` | `g16_a_service_resumes_only_once_every_other_condition_is_met`、`c_n01_gap_a_service_resumes_once_the_customer_is_suitable_again` |
| R1 沒有留下原因 | 已因適合度暫停時再人工暫停，回 200 但沒有原因 | **已修（合成驗證）。** 保留原因、決定與新版本；禁止主管使用保留碼 `condition_not_met` | `r1_a_manual_suspension_after_the_denial_keeps_its_reason_and_is_not_lifted`、`r1_supervisor_cannot_manually_suspend_with_reserved_condition_code` |
| 從未評估仍可承接 | 兩項服務只評估一項為適合，**公司承接成功並成立契約** | **已修（合成驗證）。** 缺任一項評估時整份申辦為 `pending`，承接回 422，補評後可承接 | `company_acceptance_refuses_until_every_service_has_been_assessed`、`a_denial_and_a_missing_assessment_are_told_apart`、`a_joint_assessment_that_denies_one_service_has_assessed_the_other` |
| U1 沒有指出缺哪一項 | 422 只說適合度未滿足 | **已修（合成驗證）。** `_suitability_refusal` 分列 `not suitable`、`not assessed`、`reassessment due` | `u1_the_refusal_names_the_service_that_was_never_assessed` |
| N1 仍有服務待重評也能承接 | KYC 更新後只重評一項也能承接 | 舊版只驗單筆合評。P6 修正後依 KYC 更新界線逐服務投影，承接 422，已生效契約續行 | `n1_company_acceptance_refuses_while_a_service_is_due_for_reassessment` |
| 不得恢復的情況 | 先人工後條件、契約終止、服務到期 | 通過，加上無來源紀錄之既有暫停與空 `denied_services` 之無法歸屬否決皆不得恢復／允許 | `a_manual_suspension_before_the_denial`、`a_terminated_contract`、`an_ended_service_period`、`suspension_without_recorded_source_never_resumes`、`unattributed_denial_with_empty_denied_services_suspends_all_services` |
| G17 沒有通知客戶 | 只有內部事件 | **已修（合成驗證）。** 新增 `overdue_notice.py`、查詢端點、事件與 lookup-before-resend worker；正式通道與範本文字 TBD | `c_e01_gap_the_member_is_told_when_the_profile_is_overdue`、`tests/modules/matching/test_ux5_overdue_notice.py` |

**第二段：** M02 的 `contracts_entitlements/` 由 UX5-SUBSCRIPTION 持有，釋出前不得修改。修正已在隔離副本驗證，存為 `.orchestrator/evidence/ux5-match-stage1-unassessed/m02-stage2.patch`，取代先前 `ux5-match-ad18eab1-m02-proposal/` 的版本，沒有套用到本分支。做法如下：

- `SuitabilityStatus` 增加被否決的服務清單，權益逐服務判斷。KYC 與 AML 仍以申辦為單位。
- 條件造成的暫停記錄 `condition_not_met`。只有原因僅此一項時才會隨條件恢復，因此人工暫停與沒有來源的既有暫停都不恢復。
- 已暫停的服務再人工暫停時，會保存原因、決定與新版本。人工暫停不能使用 `condition_not_met`。
- 公司承接仍看整份申辦，但會指出缺評估的服務（U1）。`subscriptions` 的 `_active_ids` 不需修改。

**從未評估與已否決分開。** 申辦層級狀態分別為 `pending` 與 `not_suitable`，依讀碼（`subscriptions/service.py` 的 `_check`、`ProgressPanel.tsx`），S04.1 的適合度欄分別顯示「待處理」與「未通過」。每次拒絕前後都比對契約、契約服務、權益、承接決定、發票、付款與退款紀錄，沒有改變。只評估一項的案例在拒絕前已有一筆確認付款。

**S04.2 已與公司承接一致（本輪驗證）。** `get_company_acceptance_review` 改依 `SuitabilityStatus` 回傳 `suitability_status`：有 `not_suitable` 或 `denied_services` 回 `"not_suitable"`，有 `unassessed_services` 或 `reassessment_due_services` 回 `"pending"`，與 `ready_for_acceptance()` 嚴格一致。因此 `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py` 的 3 項 `marks=needs_match` 案例已由 `strict xfail` 變為 `XPASS(strict)`（見[第二段與 G17 交付實跑結果](#第二段與-g17-交付實跑結果)）。

以下是 F6 修正前的紀錄，在 `88af9402`（已接入 `origin/dev@a52606bf`）實跑。Python 命令都設 `PYTHONPATH=.:apps/api/src`，各目錄分開執行。紀錄都在 `.orchestrator/evidence/ux5-match-stage1-unassessed/`，本分支為 `branch-regression.log`，隔離副本為 `patched-copy.log`：

| 對象 | 本分支 | 隔離副本加第二段修補檔 |
|---|---|---|
| `test_ux5_service_scope.py` | 8 通過、5 xfail（U1、Q1、G16 兩項、R1） | 13 通過 |
| `tests/modules/matching` | 323 通過、12 略過、7 xfail（含上列 5 項、舊 G16 與 G17） | 329 通過、12 略過、1 xfail（G17） |
| `tests/modules/kyc_suitability` | 34 通過 | 34 通過 |
| `tests/modules/contracts_entitlements` | 42 通過 | 45 通過，新增 3 項，`test_uat_m02_011` 未改 |
| `tests/modules/ux5_subscription` | 12 通過、10 xfail（既有） | 相同 |
| `tests/modules/legendflow_delivery` | 326 通過 | 326 通過 |
| `qa` | 全目錄 365 通過 | v4、v5 matching 與 v4 subscriptions、profile、delivery 共 37 通過 |

- **修正前的失敗紀錄：** 從未評估仍可承接為同目錄 `before-fix.log`（`ecaa54dd` 的產品碼），R2 為 `ux5-match-ad18eab1-m02-proposal/before-r2-fix.log`。
- **之後只接入 `origin/dev@8bc15462`（UX5-PROFILE）並更新本檔。** 合併後的重跑結果列在 PR，紀錄為同目錄 `merged-regression.log`。
- **12 項略過** 是 PostgreSQL 多連線案例，只在 hosted 執行。
- **`tests/e2e/ux5_uat` 本機沒有跑完。** 逾時前有 1 項失敗，依順序為 `test_checkout_and_pair_across_tool_product_and_mixed_commits`，與首輪記錄的本機限制相同（系統 `python3` 沒有 pytest）。以同版 hosted CI 為準。

**正式儲存：** `contract.entitlement.restriction_code` 是單一文字欄，API 則是清單。同時有條件與人工原因時，正式儲存須能保存兩者。

## 獨審 868db241 退修

依據為 `.orchestrator/evidence/ux5-match-868db2413e9b/review.md`。產品碼只改 `synthetic_projections.py` 的 `project_suitability_gate`，在 `b04424f6`。沒有修改 M02。

| 項目 | `868db241` 的實際結果 | 現況 | 回歸（省去 `test_`） |
|---|---|---|---|
| F6 KYC 更新後，評估別的服務會停掉原服務 | 只評升級（不合適或適合）、合評只否決升級，三種情況原服務都變 `suspended` | **已修。** 原服務維持 `active`，關卡的狀態與評估編號都不變。原服務自己的評估仍會更新關卡，否決仍會停用 | `c_n01_assessing_an_upgrade_after_a_kyc_refresh`（3 種）、`c_n01_a_kyc_refresh_before_the_assessment_is_delivered`、`a_contract_in_force_stays_active` |
| N1 仍有服務待重評也能承接 | 承接成功，`dev` 相同 | **已修（合成驗證）**，移除 strict xfail | `n1_company_acceptance_refuses_while_a_service_is_due` |
| N2 合評是否解除舊否決 | 不解除，但與註解不一致 | **規則已寫明：不解除** | `a_joint_denial_of_one_service_never_lifts_an_earlier_denial` |

- **F6 原因：** KYC 更新只把最近一次評估改為 `reassessment_due`，沒有發出適合度事件。之後任何評估都會讓投影重讀全部評估，並把這個狀態寫進關卡。
- **F6 修正：** 本次評估沒有決定任何所售服務，或已被較新的評估取代時，不改變關卡。待重評的狀態也不再寫進關卡。
- **N1 為何留到後面：** 每份申辦只有一個關卡狀態，承接與已生效契約共用。若待重評就擋承接，已生效的服務也會停用，而 G16 修好前無法恢復。規格「新服務再評估未完成不可報價承接」因此尚未滿足，須讓 M02 分開判斷。現有的第二段修補檔還沒有處理 N1。
- **N2 規則：** 核決人的否決，只能由同一服務的非否決評估解除。合評總結論為不合適時，即使規則認為這項服務適合，也不解除。單獨重評該服務為適合後即解除，回歸已實跑這一步。

同一組回歸分別接上三個版本的 `synthetic_projections.py`，紀錄在 `.orchestrator/evidence/ux5-match-f6/`：

| 產品碼 | 結果 | 紀錄 |
|---|---|---|
| `868db241` | 5 失敗（F6）、2 通過、2 xfail（N1） | `narrow-cand.log` |
| `dev` | 1 失敗（N2）、6 通過、2 xfail（N1） | `narrow-dev.log` |
| `b04424f6` | 7 通過、2 xfail（N1） | `narrow-after.log` |

## 第二輪退修

「probe」指審查人的 `.orchestrator/evidence/ux5-match-d7614a0422fd/test_review_probe.py`，內容未改。

| 退修 | 修改位置 | `d7614a04` 的實際值 | 修正後 | 回歸 |
|---|---|---|---|---|
| F1 缺客戶答案與模型要求 | `rules.py` 的 `Decision.profile` 隨評估保存完整 Profile。`service.py` 的 `_clarification_view` 回傳 `customer_profile` 與 `requirements`。畫面為 `CustomerProfileFacts.tsx` | P2 只有 `horizon_too_short` | 同一評估列出客戶 3 個月與要求 12 個月，歷史評估顯示當時值，會員與業務回應都沒有 | 行為 `the_reviewer_sees_the_answer_next_to`，畫面 `the page and the drawer put`、`a run saved without the answers` |
| F2 等待客戶與更正案脫節 | `service.py` 的 `_progress`、`_standing_judgement`、`work_items`，`work_items.py`，`domain.py` 的 `ANSWER_FIELDS` | P1 沒有更正案仍為 `waiting_customer`，客戶回覆後不變。P4 無關更正也算等待 | P1 依序為 `correction_pending`、`waiting_customer`、`customer_replied`。P4 為 `clarifiable` | 行為 `a_requested_correction_reaches`、`only_a_related_open`、`survives_a_catalog_change`，畫面 `never reads as waiting` |
| F3 合評否決停掉原服務 | M03 保存 `service_decisions`，`denied_services` 判斷範圍。`synthetic_projections.py` 與 `service_impact.py` 依此處理 | P3 合評後原服務為 `suspended` | P3 合評後與單獨重評後都是 `active`。契約影響改列依原契約條件判斷 | 行為 `a_denial_for_another_service`、`a_denial_that_no_rule_ties`，契約影響 `a_denied_upgrade_service` |
| F4 G16、G17 | G16 已改派本卡第二段，G17 由 Supervisor 另派 | 缺 | **仍缺**，見[F4 分工與接回](#f4-分工與接回) | 兩個 strict xfail |
| F5 建議沒有送到契約負責人 | `work_items.py` 接上共用「我的工作」，畫面文字改為實際去向 | 只有審查人能讀 | `contract_operator` 讀得到契約、建議與理由，其他角色讀不到 | 行為 `a_handling_can_be_proposed`，契約 `another_tenant_and_a_withdrawn_approval` |

- **沿用 UC-01。** 匹配沒有建立更正案的命令。客戶作業員從待辦開啟本戶收件，再用既有的更正要求。該畫面只能選「問卷版本」等項目，所以要求 `answers_version` 也算相關更正。
- **待辦不是另一份資料。** 清單每次由匹配工作區與 M01 更正案算出，沿用 FOUNDATION 的 `WorkItemSource`，與 M01 收件來源相同，不列入公開契約。
- **既有評估回應沒有加欄位。** `tests/e2e/ux5_uat/receipt.py` 會逐欄比對該回應，所以新資料放在釐清端點，S03.1 載入評估後自動讀取。

## F4 分工與接回

**F4 現況（2026-12-26 更新）：** G16（UC-03-C 步驟 5）與 G17（UC-03-C-E01）均已在 `antigravity/ux5-match` 完成實作與合成驗證，並移除兩個 `strict xfail` 標記。以下保留原分工記錄以供稽核：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --runxfail \
  tests/modules/matching/test_ux5_matching_subflow_behavior.py \
  -k "gap_a_service_resumes or gap_the_member_is_told"
```

| 項目 | G16 適合後服務不恢復 | G17 逾期沒有通知客戶 |
|---|---|---|
| 影響的驗收 | UC-03-C 步驟 5 | UC-03-C-E01 |
| 測試（省去 `test_`） | `c_n01_gap_a_service_resumes_once_the_customer_is_suitable_again` | `c_e01_gap_the_member_is_told_when_the_profile_is_overdue` |
| 最小重現 | 1. 契約生效後，由核決人把 `RESEARCH_ACCESS` 判為不適合，服務變 `suspended`<br>2. 建立新的適合評估<br>3. 對原契約執行 `POST /contracts/{id}/entitlement-evaluations` | 1. 會員有有效匹配<br>2. 時鐘前進 200 天，超過 Profile 期限<br>3. 執行背景重評 |
| 實際結果 | 服務仍是 `suspended` | 只有一筆內部事件 `portfolio_matching.action_recorded` |
| 預期結果 | 契約仍有效、其他條件符合時恢復 `active`。人工暫停與已終止的契約不得因此恢復 | 客戶收到通知，內容說明新匹配已暫停，以及哪些服務仍有效 |
| 原因 | M02 `contracts_entitlements/service.py` 的 `_compute_target` 對 `suspended` 一律回傳 `suspended`，也沒有記錄暫停原因 | 沒有通知模組接收逾期事件，也沒有核定的對客範本 |
| 接手 | **本卡第二段**，等 UX5-SUBSCRIPTION 釋出 M02 | 由 **Supervisor 另派**並指定寫入範圍 |
| 缺件 | M02 修改 | 事件訂閱、寄送與回執。對客範本文字 **TBD**，通知期限 **TBD** |

接手卡交付後，由 UX5-MATCH 移除對應的 xfail 並重跑。strict 設定會在缺口修好時讓測試失敗，提醒同步更新。

## 子流程差異表

「行為」指 [test_ux5_matching_subflow_behavior.py](test_ux5_matching_subflow_behavior.py)，「畫面」指 [ux5-clarification-case.test.mjs](ux5-clarification-case.test.mjs)，「契約」指 [qa/test_ux_v5_matching.py](../../../qa/test_ux_v5_matching.py)。

| 步驟或例外 | 補前 | 現況 | 本次修改與證據 |
|---|---|---|---|
| A-1 必要條件 | 需修改（G1） | 已符合 | 期限與流動需求參與判斷，缺答案列待釐清。行為 `a_short_horizon_or_unmet_liquidity` |
| A-2 偏好排序 | 缺（G2） | 已符合 | 只排序合資格組合。行為 `eligible_models_follow_the_stated_preference` |
| A-3 檢視待釐清 | 需修改（G4、G5） | 已符合 | 抽屜顯示更新時點與期限，歷史評估保留當時的值。行為 `the_reviewer_sees_*` |
| A-4 交會員選擇 | 已符合 | 已符合 | 會員自行選擇及版本檢查見 `a_e01`、[qa v4](../../../qa/test_ux_v4_matching.py)。#654 已阻擋停售舊選配、建單與送簽 |
| A-5 業務檢視 | 缺（G3） | 已符合 | 新增唯讀查詢與客戶頁區塊，不含任何原因。行為與畫面的 `sales_reads` |
| A-E01 目錄暫停 | 需修改 | 已符合，限合成驗證 | `a_e01` 與 `staff_sales` 涵蓋只停新售、評估途中停售及重播，保留其他合資格模型與原服務 |
| A-E02 資料缺少 | 已符合 | 已符合 | 未修改。既有 qa v4，DEV-21 補 503 |
| B-1 顯示無匹配與原因 | 需修改（G12） | 已符合 | 統計增加原因分布。行為 `the_statistics_explain` |
| B-2 區分誤填與不符合 | 缺（G7、G8），按鈕停用 | 已符合 | 答案與要求並列，可保存六種判斷，更正要求交到客戶作業員。第二次更正受 M01 限制，見第 8 點。行為 `the_reviewer_sees_the_answer_next_to`、`a_requested_correction_reaches` |
| B-3 確認無匹配 | 缺（G7） | 已符合 | 行為 `confirm_that_nothing_is_suitable`，畫面 `confirming No Match` |
| B-4 有新事實才重評 | 需修改 | 已符合，三寬收據離線通過，待瀏覽器驗證 | 行為 `b_n01_no_match_stays`，畫面 `an unchanged confirmed No Match`、三種可重評狀態與 412 恢復 |
| B-E01 強行推銷 | 需修改（G9） | 已符合 | 可提規則檢討，結論不變。行為 `an_explanation_cannot_lift`、`a_rule_review` |
| B-E02 同步失敗 | 需修改（G11） | 已符合 | 回報後移出分母，原評估保留。行為 `caused_by_a_failed_sync` |
| C-1 只重評受影響項 | 需修改（G15） | **部分符合**，限合成環境 | KYC 更新後逐項確認已售服務是否補評，保留原否決。規則能歸屬的否決不影響其他服務。無法歸屬時仍停掉全部受評服務，見第 7 點。行為 `a_denial_for_another_service`、`a_denial_that_no_rule_ties` |
| C-2 比較服務影響 | 缺（G13） | 已符合，限合成環境 | 接上契約來源，未使用模型的契約另列。升級不合適時原契約依自己的條件判斷。行為 `the_contract_source`、`an_open_upgrade`，契約影響 `a_denied_upgrade_service`，P9 涵蓋合評只否決未售服務 |
| C-3 提出處理建議 | 缺（G14） | **部分符合** | 只接受仍有效的本人契約，建議送到契約作業員，不改契約與權益。UC-04 沒有結案，見第 9 點。行為 `a_handling_can_be_proposed`、`a_terminated_contract` |
| C-4 保存新版結論 | 已符合 | 已符合 | 新版判斷保留歷史原件，重簽後只採新條款的有效依據。行為 `c_n01_a_model_risk_change`、`n1_p6`、重簽回歸 |
| C-5 恢復有效服務 | 缺（G16） | **已符合（合成驗證）** | M02 逐服務適合度關卡與暫停來源（`condition_not_met`），僅條件暫停且條件恢復後才自動恢復 `active`。正式 DB 待套用 [service-suspension-reasons.sql](../../../database/proposals/ux-v5/matching/service-suspension-reasons.sql) |
| C-E01 逾期未更新 | 缺（G17、G18） | **已符合（合成驗證）** | 統計已顯示到期、完成與逾期件數；新增 G17 通知紀錄、查詢端點與 lookup-before-resend worker。正式通道與範本文字 **TBD** |
| C-E02 升級不符 | 已符合 | 已符合 | 未修改。行為 `c_e02` |

## 畫面狀態差異表

本輪 [桌面測試](../../../apps/admin/tests/matching-desktop.test.mjs) 與 [釐清抽屜](ux5-clarification-case.test.mjs)、[重評恢復](ux5-evaluation-recovery.test.mjs) 共用 [正式 App 掛載程式](../../../apps/admin/tests/matching-host.mjs)。先前只用了 jsdom 預設視窗，現在讀取 `apps/admin/index.html` 的 `zh-Hant` 文件並設定 1440×900。以合成 HTTP 回應核對操作與送出的命令，尚無真實排版、捲動及截圖證據。

| 畫面狀態 | 補前 | 現況 |
|---|---|---|
| S03.1 有合資格組合 | 需修改 | 「查看可申辦服務」只列有效且可售的合資格組合。停售仍保留原適合度結論，逐條原因、期限與資料時點在抽屜 |
| S03.1 沒有合適組合 | 需修改 | 「請求釐清」可用，確認結論後可重讀 |
| S03.1 資料無法取得 | 已符合 | 顯示暫時無法評估，來源恢復後重讀。回歸 `only a current, successful no_match` |
| S03.1 結果已過期 | 已符合 | 舊結果和來源失敗分開，過期結果不可供新申辦。回歸 `only a current, successful no_match` |
| S03.2 可釐清 | 缺 | 已補，規則、模型要求與客戶答案並列，可寫結論，不能修改客戶原答案 |
| S03.2 等待客戶 | 缺 | 已補，分開待建立更正案、等待客戶與已回覆待重評，只計相關更正案，列出最後回覆 |
| S03.2 判斷與規則衝突 | 缺 | 已補，只能提規則檢討，沒有放行單一客戶的操作 |
| S03.2 既有服務待決 | 缺 | 已補，在契約影響區塊逐件提出建議，契約作業員在「我的工作」收到 |
| 共用狀態 | 已符合 | 沿用 `StatePanel` 載入、失敗、結果未知、版本比較與明示恢復。原案拒絕另列下兩項 |
| S03.1／S03.2 原案撤權 | 需修改 | 專屬區塊已修。歷史查詢、重評預查、360 及申請入口拒絕時撤下客戶、評估、查詢欄、草稿與原鍵，復權按查詢重取原件及匹配，明示重播再預查 |
| UI-08 原案外層摘要 | 缺 | 已符合，限 JSDOM 驗證。正式宿主由 `MatchingScreen` 的 `renderDetail` 控管摘要，拒絕或名冊無法核實時一併撤下。正式宿主 18 例由 1 過 17 敗變為 18 過，見[接回紀錄](#2026-12-31-正式宿主接回)。待同版瀏覽器原件 |
| S03.1／S03.2 收據核對 | 需修改 | [核對評次與釐清登記](#重跑原筆收據和接回預演)，不符時維持結果未知，保留原鍵 |

## 畫面欄位與操作差異表

逐項對照 `project/reviews/2026-12-15-ux5/screen-acceptance.json`。「補前」為 UX4-MATCH 與 DEV-2 至 DEV-21。

| S03.1 | 補前 | 現況 |
|---|---|---|
| 客戶 360／申請開啟原案 | 需修改 | 已授權時以原評估帶入客戶，改字即撤下舊操作。核對評估引用、客戶與評次後才可送出，見[原案退修](#2026-12-29-原案改查後寫入另一客戶)。撤權後的外層摘要也會撤下，見[接回紀錄](#2026-12-31-正式宿主接回) |
| Profile 版本／評估時點 | 已符合 | 已符合。頁面列版本與評次，時點在抽屜與歷次評估 |
| 風險承受／投資期限／流動需求 | 缺 | 已符合。客戶答案與核定風險分列，沒有回答時顯示尚未回答，不帶預設值 |
| 市場及產品限制 | 缺 | **部分符合**。列出市場限制。產品限制沒有資料來源 |
| 既有模型候選及目錄版 | 需修改 | 已符合。上架版在抽屜，M05 只停止新售時即時標明「目前不可訂閱」，不改寫歷史 |
| 合資格狀態與逐條原因 | 已符合 | 已符合。頁面列狀態，逐條原因在抽屜 |
| 偏好排序依據 | 缺 | 已符合。列出客戶偏好，並註明只排序合資格組合、不代表勝率或收益 |
| 目前有效服務與變更影響 | 需修改 | **部分符合**。有兩次評估後可查契約影響，首次評估不列目前服務 |
| 操作：檢視需釐清事項 | 已符合 | 已符合。沒有需釐清項目時改為檢視評估依據 |
| 操作：重新評估 | 需修改 | 已符合。無變動停用並說明原因，另保留三種重評入口及原鍵恢復，見第 3 點 |
| 操作：查看可申辦服務 | 缺 | **部分符合**。只篩出有效且可售的合資格組合，沒有連到 UC-04 申辦資料 |

| S03.2 | 補前 | 現況 |
|---|---|---|
| 觸發規則／版本 | 已符合 | 已符合。沒有修改門檻的操作 |
| 事實矛盾項目 | 缺 | 已符合。每個模型並列要求與客戶答案 |
| 釐清內容及來源 | 缺 | **部分符合**。理由與依據以文字填寫，不能附證據檔 |
| 判斷結論 | 缺 | 已符合。必填理由，需更正時交 UC-01 |
| 既有服務影響 | 缺 | 已符合。在頁面的契約影響區塊逐項選建議，抽屜內有指引 |
| 對客處理說明 | 缺 | **部分符合**。只有中性說明與禁止事項，核定模板 TBD，不會通知客戶 |
| 重新評估條件 | 已符合 | 已符合。重新評估週期待核定 |
| 操作：完成釐清並重評 | 缺 | **部分符合**。保存說明與重新評估是兩個操作，說明本身不會改變規則結果 |
| 操作：請客戶更正 | 缺 | 已符合。沿用 UC-01，回覆後回到本案 |
| 操作：確認無可提供方案 | 缺 | 已符合。傳輸失敗是另一個選項，確認後不改其他權益 |

## 完成結果

| 驗收條件 | 證據 |
|---|---|
| 會員取得附理由的清單，選擇由會員決定 | qa v4 `comparison_is_deterministic`、行為 `a_e01` |
| 真正不適合者停止推薦 | 行為 `confirm_that_nothing_is_suitable`、`an_explanation_cannot_lift` |
| 資料錯誤能更正並重評 | 行為 `a_requested_correction_reaches`、`b_n01_no_match_stays` |
| 新結論影響正確範圍並保留歷史 | 行為 `c_n01_*`，每案重讀舊評估。G16、Q1、R1、R2 另見雙服務回歸。無法歸屬的否決仍以全部受評項為限 |
| 負向權限 | 行為 `not_authorized`、契約 `another_tenant_and_a_withdrawn_approval` |
| 結果未知與恢復 | 畫面 `an unknown judgement`：先查詢，再以原鍵與原內容重播 |

## 契約與儲存

- #613 新增 4 個操作。`PortfolioMatchingMetrics` 增加 5 個欄位，事件的 `action` 增加 6 個值。理由文字不進事件。本次只為 `PortfolioMatchingCandidate` 增加選填 `sale_status`，允許 `available`、`unavailable`、`unknown`。歷史、會員、持久化原件不帶此欄。
- 舊修訂不需要 migration 就能讀取，重新編碼後位元組相同。見[持久化契約](../../../database/proposals/ux-v5/matching/persistence-contract.md)與 `test_revisions_saved_before_the_new_fields_still_load_and_keep_their_bytes`。
- `synthetic-match-v1` 沿用原規則版本，`receipt.py` 與 qa v4 固定比對此值。新條件只在上架版寫明要求時生效，候選會記錄上架版本。
- 業務查詢沿用 M01 的範圍：`sales` 可讀同租戶客戶，沒有歸屬限制。
- 結果未知的判斷會暫存在該分頁的 `sessionStorage`，內容包含理由文字，以便原樣重播。確認結果後即刪除。

## 舊版重現

起點 `53c664e6` 的行為測試檔有 16 個 strict xfail，各自停在缺口表所列的 `SpecGap`。本次將其中 14 個改為一般案例，斷言改用新的釐清端點，並補上拒絕、重播與歷史不變的檢查。原本暫定的命令名稱已換成正式名稱。

## 第二輪實跑結果

2026-12-25 在 `b6173d51` 執行，已接入 `origin/dev@15473b76`，之後只改本檔。Python 命令都設 `PYTHONPATH=.:apps/api/src`，並加 `-p no:cacheprovider -q -rsx`，使用專案 venv。

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| `tests/modules/matching/test_ux5_matching_subflow_behavior.py` | 0 | 34 通過、2 xfail（G16、G17） |
| 同檔加 `--runxfail`，只選 G16、G17 | 1（預期） | 2 失敗，都停在 `SpecGap`，缺口仍可重現 |
| `tests/modules/matching` 其餘 pytest（全目錄） | 0 | 281 通過、12 略過（PostgreSQL 多連線，只在 hosted 執行） |
| `qa`（全目錄，與 CI 相同，含 shell、foundation、workbench_assignment、v4 與 v5 matching） | 0 | 312 通過 |
| `tests/modules/kyc_suitability` | 0 | 34 通過 |
| `tests/e2e/ux5_uat/test_matching.py` | 0 | 51 通過 |
| `tests/modules/contracts_entitlements` | 0 | 42 通過 |
| `tests/modules/ux5_subscription` | 0 | 12 通過、10 xfail（既有） |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 180 通過 |
| `node --test apps/admin/tests/*.test.mjs`、客戶模組的 Node 測試 | 各 0 | 142 通過、1 略過；81 通過 |
| `npx tsc -b --noEmit`、`npx vite build`（`apps/admin`） | 各 0 | 通過 |
| 契約驗證、產生器 parity、文件檢查、公開檢查 | 各 0 | 244 操作、428 schema、64 事件 |

`05b9d9d1` 的 hosted CI（run `51699115066`）有兩個 job 失敗，都已處理，結果以新候選的 CI 為準：

- **`contracts-and-documentation`：** `qa/test_ux_v4_shell.py` 與 `qa/test_ux_v5_workbench_assignment.py` 各 1 項，因「我的工作」多了 `portfolio_matching` 來源而失敗。Supervisor 核定範圍後，`e917ae5e` 已同步預期來源與不能接手的原因。
- **`ux5-uat`：** 403 畫面測試固定等待「重新整理」按鈕，但無權限畫面可能已先取代它。`b0befd93` 改為兩者皆可，並分開驗證頁面與抽屜。產品程式沒有修改。

## 首輪實跑結果

以下為 `d7614a04` 的紀錄，不代表目前候選。

Python 3.12.3、Node 22.23.5。Python 命令都設 `PYTHONPATH=.:apps/api/src`，並加 `-p no:cacheprovider -q -rs`。`node` 測試需要專案 venv 在 `PATH` 前面，`apps/admin/tests` 另需先執行 `npx vite build`。

合併 `origin/dev` 之前的完整回歸：

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| `tests/modules/matching/test_ux5_matching_subflow_behavior.py` | 0 | 28 通過、2 xfail（G16、G17） |
| `tests/modules/matching` 其餘 pytest | 0 | 277 通過、12 略過 |
| `qa/test_ux_v5_matching.py`、`qa/test_ux_v4_matching.py` | 0 | 17 通過 |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 175 通過 |
| `tests/modules/kyc_suitability` | 0 | 34 通過 |
| `tests/modules/contracts_entitlements` | 0 | 42 通過 |
| `tests/modules/ux5_subscription`、`qa/test_ux_v4_subscriptions.py` | 0 | 17 通過、10 xfail（既有） |
| `tests/modules/customer_identity_application` | 0 | 219 通過、22 xfail（既有） |
| `tests/modules/legendflow_delivery` | 0 | 326 通過 |
| `tests/diagnostics/test_ux5_subscription_persistence.py` | 0 | 12 通過 |
| 客戶模組與 `apps/admin/tests` 的 Node 測試 | 0 | 219 通過、1 略過 |
| `tests/e2e/ux5_uat/test_matching.py`、`test_ci_integration.py`、契約 patch、catalog 計數 | 1 | 114 通過、2 失敗，見下 |

- **兩項失敗都在 `test_ci_integration.py`。** `test_checkout_and_pair_across_tool_product_and_mixed_commits` 的內層腳本改用系統 `python3`，本機沒有安裝 pytest。`test_pg16_module_storage_step_enforces_junit_counts_and_zero_skips` 逾時，兩次執行失敗在不同參數（先是 `[pass]`，單獨重跑時是 `[empty]`），各參數都至少通過過一次。沒有在基準版上重現成功，結果以同版 hosted CI 為準。
- **12 項略過** 是既有的 PostgreSQL 多連線案例，只在 hosted 執行。

合併 `origin/dev@6ab5e3f1` 之後重跑。主線差異只有客服模組與型錄測試，匹配檔案與起點相同。重跑期間只刪除了 `synthetic.py` 檔尾的一個空行：

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| UC-03 行為測試檔、`qa/test_ux_v5_matching.py` | 0 | 37 通過、2 xfail、0 略過 |
| DEV-21 回歸、儲存編碼、契約影響兩檔、`tests/e2e/ux5_uat/test_matching.py` | 0 | 249 通過、0 xfail、0 略過 |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 175 通過、0 略過 |
| `npx tsc -b`（`apps/admin`） | 0 | 通過 |
| `scripts/validate_contracts.py` | 0 | 244 操作、426 schema、64 事件 |
| `scripts/check_contract_generator_parity.py`、`validate_docs.py`、`check_public_repository.py`、`git diff --check` | 各 0 | 通過 |

## 第二段與 G17 交付實跑結果

2026-12-26 於 `antigravity/ux5-match`（以 `origin/dev@4fe36440` 合併為 `85eb1764` 後套用本輪 M02／G17 邊界修正與 `_queue_overdue_notice` 不遞增 `workspace.version`）執行。Python 命令均設 `PYTHONPATH=.:apps/api/src`、`-p no:cacheprovider -q -rsx`，使用專案 venv。

### 依 `AI_COLLABORATION_GUIDE.md` §0.7 對照表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
|---|---|---|---|---|
| F6 KYC 更新後評估他項服務誤停原服務 | `apps/api/src/longhao_platform/synthetic_projections.py`（`project_suitability_gate`） | `868db241` 5 失敗 → 通過（原服務維持 `active`） | `tests/modules/matching/test_ux5_matching_subflow_behavior.py` 納入核心 71 passed（EXIT_2=0） | 僅合成投影；正式 M02 來源須套用同規則 |
| R2 否決被蓋掉／從未評估可承接／N2 | `synthetic_projections.py`（`_suitability_by_service`）、`contracts_entitlements/domain.py`（`SuitabilityStatus`） | `e50bd7db` 承接成功 → 422 拒絕並保留原否決 | `test_ux5_service_scope.py`、`test_ux5_matching_service_scope.py` 全過（EXIT_1=0, EXIT_2=0） | 無 |
| G16 適合恢復後服務不恢復 | `contracts_entitlements/domain.py`（`CONDITION_SUSPENSION`、`Entitlement.held`）、`service.py`（`evaluate_entitlements`、`_compute_target`） | `e50bd7db` `strict xfail`（維持 `suspended`） → 通過（恢復 `active`，人工／終止／到期／無來源／空 `denied_services` 皆不誤恢復） | `tests/modules/contracts_entitlements/` 49 passed（EXIT_1=0）；核心 3 檔 71 passed、0 xfail（EXIT_2=0） | 正式 DB 須套用 `service-suspension-reasons.sql` 提案 |
| Q1 單項否決停掉整份契約 | `contracts_entitlements/domain.py`（`SuitabilityStatus.allows`）、`service.py`（`evaluate_entitlements`） | `e50bd7db` 兩項皆 `suspended` → 僅被否決項 `suspended`，他項維持 `active` | 同上（EXIT_1=0, EXIT_2=0） | 無 |
| R1 已暫停再人工暫停未留原因 | `contracts_entitlements/service.py`（`suspend_entitlement`） | `e50bd7db` 回 200 無原因 → 留存原因、新版本與新決定；禁止主管用 `condition_not_met` | 同上（EXIT_1=0, EXIT_2=0）；`test_uat_m02_011` 未改且通過 | 同 G16 DB 提案 |
| U1／N1 承接拒絕未指出缺／待重評服務與 S04.2 一致性 | `synthetic_projections.py`（`project_kyc_refresh_to_suitability_gate`）、`contracts_entitlements/service.py`（`get_company_acceptance_review`、`_suitability_refusal`）、`tests/modules/ux5_subscription/test_ux5_subflow_behavior.py`（比對 `9b87d1d0` 移除 3 項已失效 `needs_match`） | 舊版承接成功或回傳 `suitable`（以及 `7742b6ff` 上 3 項 `XPASS(strict)`） → 回 422 並分列 `not suitable`／`not assessed`／`reassessment due`；S04.2 同步為 `pending`／`not_suitable` | `tests/modules/ux5_subscription/` **75 passed, 0 failed, 0 xfail**（EXIT=0）；雙服務 6 例＋`b_e01_assessing_another_service` **7 passed**（EXIT=0） | 新候選 hosted CI 待跑（不沿用 `7742b6ff` 結果） |
| G17 資料逾期無通知客戶 | `apps/api/src/modules/matching/overdue_notice.py`、`service.py`（`refresh_tracked`、`overdue_notices` 不遞增 `workspace.version`）、`synthetic.py`、`kyc_suitability/plugin.py`、`postgres_repository.py`、`api/build_contracts.py`、`api/adapter-ports.yaml`、`config/rbac-matrix.csv`、`events/*` | 舊版 `strict xfail`（僅內部事件） → 產生 queued→sent 紀錄、雙端查詢、權限／租戶／capability 隔離、unknown 先 lookup 後重送／已收件採認（即使資料已恢復）、未送達遇資料恢復則 superseded | `test_ux5_overdue_notice.py` 納入核心 71 passed（EXIT_2=0）；修正後 4 檔重跑 43 passed（EXIT_A=0） | 外部通知通道未接、對客範本文字與期限 **TBD** |
| `operational_acceptance_sha` | 未提交 | 不適用（尚未合併） | 待合併後以 merge SHA 重跑並提交 | 缺 merge SHA 與 Windows 1440×900 瀏覽器收證 |
| `ux_v5_acceptance_report` | 未提交 | 不適用（尚未合併） | 同上 | 同上 |

### 本輪命令與退出碼（`13818f14` 合併 `origin/dev@230d4d6c` 同版檢查）

2026-12-27 於 `antigravity/ux5-match`（`13818f14b6d344ed69846f6db6ea2b9da6c51a8d`，已合併 `origin/dev@230d4d6c` PR #617 `UX5-AUDIT`，無匹配／M02／申辦邏輯交疊）執行。**完整 42 分鐘套件是在緊接前一個 commit `75bc5eff`（尚未合入不重疊之 `UX5-AUDIT` `230d4d6c`）執行**，結果見下一節；新候選完整 33-group 與 PG16 多連線 hosted CI 為 **pending**。

| 命令對象（`13818f14`） | 退出碼 | 結果 |
|---|---|---|
| `api/build_contracts.py`、`check_contract_generator_parity.py`、`validate_contracts.py`、`validate_docs.py`、`validate_sql.py`、`longhao_platform.main --check` | 各 0 | 14 SQL 檔／2819 語句、297 操作、559 schema、75 事件、245 驗收案例（`module_case_count: 231`＋14 e2e）、182 追蹤列、14/14 模組載入 |
| `test_ux5_subflow_behavior.py -k "decision_sheet_agrees_with_acceptance_for_two_services or b_e01_assessing_another_service"` | 0 | 7 passed（雙服務 6 例＋`b_e01_assessing_another_service`） |
| `tests/modules/contracts_entitlements/` | 0 | 49 passed（含 `test_uat_m02_011` 未改） |
| `tests/modules/matching/`（`test_ux5_service_scope.py`、`test_ux5_overdue_notice.py`、`test_ux5_matching_migration.py`） | 0 | 35 passed、5 skipped（PG16 多連線僅 hosted 跑）、0 failed、0 xfail |
| `qa/` 共存檢查（`test_ux_v5_matching.py`、`test_ux_v5_audit.py`、`test_ux_v4_shell.py`、`test_ux_v5_workbench_assignment.py`） | 0 | 37 passed |
| `apps/admin`：`npx tsc -b --noEmit && npx vite build`、`prepare_worktrees.py --base HEAD`、`git diff --check origin/dev..HEAD` | 各 0 | 通過（`dist` built in 2.45s、無空白錯誤） |

### 合併 `230d4d6c` 前完整套件紀錄（`75bc5eff`＝`adff25a5`＋`9b87d1d0` 移除 `needs_match`）

2026-12-27 於 `antigravity/ux5-match`（合併 `origin/dev@e72cfeef` 為 `adff25a5`，並比對 `9b87d1d0` 移除 `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py` 三項已失效 `needs_match` 標記，保留全部參數與斷言）執行：

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| `diff` 比對 `9b87d1d0`（`test_ux5_subflow_behavior.py`） | 0 | `DIFF_EXACT_MATCH_9B87D1D0`（完全一致） |
| `tests/modules/ux5_subscription/` | 0 | 75 passed、0 failed、0 xfail、0 skipped |
| `test_ux5_subflow_behavior.py -k "decision_sheet_agrees_with_acceptance_for_two_services or b_e01_assessing_another_service"` | 0 | 7 passed（雙服務 6 例＋`b_e01_assessing_another_service`） |
| `tests/modules/contracts_entitlements/` | 0 | 49 passed（含 `test_uat_m02_011` 未改） |
| `tests/modules/matching/` 核心 4 檔（`test_ux5_service_scope.py`、`test_ux5_matching_subflow_behavior.py`、`test_ux5_overdue_notice.py`、`test_ux5_matching_migration.py`） | 0 | 75 passed、5 skipped（PG16 多連線僅 hosted 跑）、0 failed、0 xfail |
| `tests/modules/matching/` 其餘檔案 | 0 | 280 passed、8 skipped（PG16 多連線僅 hosted 跑）、0 failed、0 xfail（合計 355 passed、13 skipped、0 failed、0 xfail） |
| `tests/modules/kyc_suitability/` | 0 | 34 passed |
| `tests/modules/catalog/test_ux5_catalog_subflow_behavior.py` | 0 | 29 passed（`_CatalogMatchingInputs` 整合確認） |
| `qa/`（`test_ux_v5_matching.py`、`test_ux_v4_matching.py`、`test_ux_v5_subscriptions.py`、`test_ux_v4_subscriptions.py`、`test_ux_v4_shell.py`、`test_ux_v5_workbench_assignment.py`、`test_ux_v5_catalog.py`） | 0 | 60 passed |
| `tests/e2e/ux5_uat/test_matching.py` | 0 | 51 passed |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 180 passed、0 failed、0 skipped |
| `apps/admin`：`npx tsc -b --noEmit && npx vite build` | 0 | 通過（`dist` built in 5.46s） |
| `node --test apps/admin/tests/subscription-{change,layout,states}.test.mjs` | 0 | 45 passed、0 failed、2 skipped（`# needs hosted Chrome`） |
| `validate_sql.py` / `validate_contracts.py` / `check_contract_generator_parity.py` / `validate_docs.py` | 各 0 | 14 SQL 檔／2819 語句、283 操作、533 schema、75 事件、242 驗收案例、182 追蹤列 |
| `python -m longhao_platform.main --check` / `prepare_worktrees.py --base HEAD` / `git diff --check origin/dev..HEAD` | 各 0 | 14/14 模組載入、worktree plan 正常、無空白錯誤 |
| `check_public_repository.py` | 1 | 僅因本機未追蹤符號連結 `apps/admin/node_modules`（`symlink target must not be an absolute path`）；無已追蹤檔異常 |

### 歷史紀錄（`e1632e58`／`7742b6ff`，不代表新候選 CI）

2026-12-26 於 `antigravity/ux5-match`（`e1632e58`＋`7742b6ff`）執行；**舊版 `7742b6ff` 之 hosted CI 結果不得搬移至新候選 SHA**：

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| `tests/modules/contracts_entitlements/` | 0 | 49 passed（含 `test_uat_m02_011` 未改） |
| `tests/modules/matching/`（初次全跑，修 `ent2` 前） | 1 | 354 passed、1 failed（`test_offline_service_suspension_reasons_proposal` 因 `AFTER INSERT` 唯一索引碰撞）、13 skipped（PG16 多連線僅 hosted 跑） |
| `tests/modules/matching/test_ux5_matching_migration.py`（修 `ent2` 後，含單機 PG16 驗證提案） | 0 | 3 passed、5 skipped（PG16 多連線） |
| `tests/modules/kyc_suitability/` | 0 | 34 passed |
| `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k decision_sheet_agrees_with_acceptance_for_two_services`（一般） | 1 | 3 passed、3 failed（皆為 `XPASS(strict)`：`marks=needs_match`） |
| 同上加 `--runxfail` | 0 | 6 passed |
| `qa/`（`test_ux_v5_matching.py`、`test_ux_v4_matching.py`、`test_ux_v5_subscriptions.py`、`test_ux_v4_subscriptions.py`、`test_ux_v4_shell.py`、`test_ux_v5_workbench_assignment.py`） | 0 | 47 passed |
| `tests/e2e/ux5_uat/test_matching.py` | 0 | 51 passed |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 180 passed、0 skipped |
| `apps/admin`：`npx tsc -b --noEmit && npx vite build` | 0 | 通過（`dist` built in 3.63s） |
| `node --test apps/admin/tests/subscription-{change,layout,states}.test.mjs` | 0 | 45 passed、2 skipped（`# needs hosted Chrome`） |
| `validate_sql.py`、`validate_contracts.py`、`check_contract_generator_parity.py`、`validate_docs.py`、`git diff --check origin/dev..HEAD` | 各 0 | 14 SQL 檔／2819 語句、277 操作、518 schema、71 事件、242 驗收案例、182 追蹤列 |
| `check_public_repository.py`（排除未追蹤的本機 worktree 符號連結 `apps/admin/node_modules`） | 0 | 2460 公開庫檔案通過 |

## 獨審 `bc9d31a7` 退修（N1 與 G17 寄送契約）

依據為 `.orchestrator/evidence/ux5-match-bc9d31a79fe8/review.md`。候選 `bc9d31a79fe8d7e425e22d23d7ed4e4e1657dfcd`（PR #613）退回 N1，並要求補強 G17 寄送契約與記錄 P5（不在本卡範圍）。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現（`bc9d31a7`） → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
|---|---|---|---|---|
| N1（阻擋）KYC 更新（排程／`risk_change`）只標記整份申辦最近一次評估，未重評之服務仍可承接 | `apps/api/src/modules/kyc_suitability/domain.py`（新增 `mark_standing_assessments_reassessment_due`）、`service.py`（`request_due_diligence_refresh`）、`workers/tasks/kyc_suitability/consumer.py`（`customer.profile_updated`）；回歸 `tests/modules/matching/test_ux5_service_scope.py`、`tests/modules/kyc_suitability/test_uat.py` | 探測 `test_review_probe.py` 於 `bc9d31a7`：P1a／P1b／P2／P4 皆 `accepted`（6 passed）；修正後：P1a／P1b／P2／P4 皆於承接時回 `422`（`reassessment due: ...`），M03 維持否決為 `not_suitable` 且版本嚴格遞增並保留相對順序（例 P2：v2 合評 `reassessment_due`、v3 單項否決 `not_suitable`），P3 通過 | 本機 `.venv/bin/python` + `PYTHONPATH=.:apps/api/src`（結果見下表；全套 matching 361 passed / 13 skipped、kyc_suitability 38 passed、contracts_entitlements 49 passed、ux5_subscription 75 passed、qa 47 passed、Node 180 passed，皆 exit 0） | 新候選 hosted CI（含 13 項 PG16 多連線）為 **pending**；F6 已生效服務不因待重評停用已維持 |
| G17（不單獨阻擋，已補）送出後、本地存檔前中斷仍為 `queued`，下次直接重送且 port 未明訂去重 | `apps/api/src/modules/matching/overdue_notice.py`（`OverdueNoticeProviderPort` docstring 明訂 `send` 須依 `(tenant_id, idempotency_key)` 去重、`lookup` 須回傳已收件收據；`OverdueNoticeWorker.run_once` 對 `queued` 與 `unknown` 皆先執行 `lookup` 再判斷 `recovered` 或 `send`）；回歸 `tests/modules/matching/test_ux5_overdue_notice.py` | 舊版 `queued` 中斷後直接呼叫 `send`；修正後先呼叫 `lookup` 並直接採認既有收據（`state=sent`、`attempts=1`、`send` 不再被呼叫） | `test_queued_notice_crash_after_provider_send_looks_up_and_adopts_without_resending` 納入 `service_scope` + `overdue_notice` 38 passed（exit 0） | 外部通知通道與範本文字／通知期限仍為 **TBD** |
| P5（非阻擋，範圍外）S04.1 與承接不一致 | `apps/api/src/modules/subscriptions/service.py:442` 讀 `state` 而非 `acceptance_status()`（不在本卡 `write_scopes`） | 探測 P5 維持 `S04.1 check: passed \| S04.2: pending \| accept: 422` | 未修改範圍外檔案；交 Supervisor 指派或擴充 `write_scopes` | 待 Supervisor 裁定由哪張卡修正 |
| `operational_acceptance_sha` | 未提交 | 不適用（尚未合併） | 待合併後以 merge SHA 重跑並提交 | 缺 merge SHA 與 Windows 1440×900 瀏覽器收證 |
| `ux_v5_acceptance_report` | 未提交 | 不適用（尚未合併） | 同上 | 同上 |

### 本輪驗證結果（`bc9d31a7` 退修修正後）

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| `test_review_probe.py`（審查人探測，確認 P1a/P1b/P2/P4 被擋下） | 1（預期） | P1a／P1b／P2／P4 皆於 `accept` 收到 `422`（`reassessment due: ...`）導致 `KeyError: 'contract_id'`，P3 通過，P5 如期顯示 `S04.1 check: passed \| S04.2: pending \| accept: 422` |
| `tests/modules/matching/test_ux5_service_scope.py`、`tests/modules/matching/test_ux5_overdue_notice.py` | 0 | 38 passed（含新增 P1 雙序、P2、P4、`risk_change` 及 G17 crash-after-send 案例） |
| `tests/modules/matching/`（其餘檔案） | 0 | 323 passed、13 skipped（PG16 多連線僅 hosted 跑）、0 failed、0 xfail（合計 **361 passed、13 skipped、0 failed、0 xfail**） |
| `tests/modules/kyc_suitability/` | 0 | 38 passed（含新增排程／`risk_change` 多筆待重評與否決保序單元案例） |
| `tests/modules/contracts_entitlements/` | 0 | 49 passed（含 `test_uat_m02_011` 未改） |
| `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py` | 0 | 75 passed、0 failed、0 xfail |
| `qa/`（`test_ux_v4_matching.py`、`test_ux_v5_matching.py`、`test_ux_v4_subscriptions.py`、`test_ux_v5_subscriptions.py`、`test_ux_v4_shell.py`、`test_ux_v5_workbench_assignment.py`） | 0 | 47 passed |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 180 passed、0 failed、0 skipped |
| `check_contract_generator_parity.py`、`validate_contracts.py`、`validate_docs.py`、`validate_sql.py`、`python -m longhao_platform.main --check`、`git diff --check origin/dev..HEAD` | 各 0 | 297 操作、559 schema、75 事件、245 驗收案例、182 追蹤列、14 SQL 檔／2819 語句、14/14 模組載入 |

未跑（本輪）：`apps/admin` build（未修改前端檔案）、`tests/e2e/ux5_uat`、PG16 多連線（13 項略過，待新候選 hosted CI）、真實瀏覽器。

## 前輪未驗與本輪接回

- **原 `needs_match` 交審卡點已解除：** 已比對 `9b87d1d0` 移除 `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py` L1390–1400 三項已失效 `needs_match` 標記，保留全部參數與斷言，`ux5_subscription` 全套 **75 passed, 0 failed, 0 xfail**。本新候選交由 Claude 獨審，hosted CI 為 **pending**（不沿用舊版 `7742b6ff` 或 `bc9d31a7` 的結果）。
- **缺件：1440×900 真實瀏覽器實跑。** 本機不得啟動瀏覽器，合併後須由既有受控 Windows 流程補跑（涵蓋 S03.1 沒有合適組合／資料無法取得與 S03.2 判斷、更正與契約處理）。
- PostgreSQL 16 多連線案例（13 項略過，含 `test_service_suspension_reasons_proposal_rls_and_grants`）待新候選 SHA 的 hosted `database-runtime-and-isolation` CI 驗證。
- M02 正式 DB 需套用提案 `database/proposals/ux-v5/matching/service-suspension-reasons.sql`（單機 PG16 離線驗證已過，尚未套用正式庫）。
- G17 正式外部通知通道與對客範本文字／通知期限仍為 **TBD**。
- P5（`apps/api/src/modules/subscriptions/service.py:442` S04.1 與承接不一致）由 UX5-SUBSCRIPTION 處理。
- `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 須在合併後以 merge SHA 重跑並補齊 Windows 真實瀏覽器證據後再提交，目前均未登錄。
