# UX5-PROFILE-DEV-9｜網站收件從我的工作進入客戶 360

**最新結果**　共用 QA 已補齊第八個來源，本機 272 項全數通過。前兩輪的阻擋紀錄保留供追溯，見[第二次退回與復驗](#pr-366-第二次-ci-退回與來源集合修正)。

接回 [UX5-PROFILE](../../../project/ux-v5-workpackets/UX5-PROFILE.md) 的 W01–W04、S00.1 → S00.2 → S01.1／S01.2。依 [PR #323 G20-01](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/correction-plan.json#L572-L668) 及同版 supervisor-handoff、e2e-acceptance 核對。保留 [#321 正式清單及 client](ux5-registration-queue-router-client.md)、[#322 清單元件與 8 個案例](ux5-registration-queue-view.md) 和原診斷。

## 版本與重現

- 指派的隔離分支 `codex/ux5-profile-dev-9`。首次 fetch 後從未發布的 `8b5056e8` 快轉至 base `42aa7dbc281aa33ba9c131a3e40472acf51ef5bc`。執行 `git merge-base --is-ancestor bf2961901e99f545950107a31eb0cac729142e9d HEAD` 退出 0。後來的 dev `1f7751e0` 無本卡檔案差異。
- 反例 `d0fbb4aeed51b87c3357f54eef3190107aad83c9` 到 base 的 M01、onboarding、App、shell/workbench 與平台 app/http/work_items 無差異。下列 R 用舊版匯出目錄，不切換工作樹。兩版同樣收到合成網站事件及重播，工作清單指向該筆的列數為 0，預期 1。首個 probe commit 為 `53a3ccd4fb1d993dcc94659e6d4b713ee83d5c01`。
- 產品與測試實跑版本為 `b8e3acdf77fcf5f1f47ecb461a9d84a8bc5f21b1`。其後的證據提交由 PR head 和 Supervisor handoff 記錄完整 SHA。獨審、CI 實際 checkout、merge 和 merge 後驗收各自取證。不可用本機或其他候選結果代填。
- 版本環境為 Python 3.12.3、Node 22.23.5。使用合成身分、平台 FastAPI TestClient、M01 InMemoryRepository、local correction adapter。Node 記憶體建置正式 App，JSDOM 走 hash 路由、工作卡片、按鈕和表單。HTTP transport 重播同次 Python 產生的合成回應，故障、延遲與新版本另由 transport 注入。無網路服務或真客戶通知。

## 各項驗證

下表的 P 指 [test_ux5_registration_work_items.py](test_ux5_registration_work_items.py)，J 指 [ux5-registration-workbench.test.mjs](ux5-registration-workbench.test.mjs)。兩檔另附於 M01 既有檢查中，未修改舊測試。

| 觸發與驗收 | 正式來源與修正位置 | 修正前後、操作與副作用 | 重跑與界線 |
|---|---|---|---|
| G20-01，UC-01-A-N01 正常收件、重播 | [plugin.register](../../../apps/api/src/modules/customer_identity_application/plugin.py) 註冊 [REGISTRATION_SOURCE](../../../apps/api/src/modules/customer_identity_application/work_items.py)，沿用 M01Controller、list_legendflow_registrations 和目前 staff 身分 | R 退出 1。修正後 P 的 test_work_to_original_by_role_and_replay 經正式 /api/v1/work-items 取得一個穩定 registration 工作。GET 只有讀取稽核，移除這些稽核後庫存快照相同。工作不含回答雜湊、原事件、通知識別、租戶或虛構的個人指派與期限。validated 保持自動檢核 | M、N。沒有另建任務表或人工核決權 |
| S00.1、S00.2、S01.1，原件與六角色 | [onboarding.tsx](../../../apps/admin/src/screens/onboarding.tsx) 的 CustomerSearchScreen、Customer360Screen、RegistrationPanel、ReceiptReview，沿用 [FetchM01Api](../../../apps/admin/src/features/customer_identity_application/api.ts) 與 Customer360View 的 ReceiptContext | `02af3a53e81d8b247bd96cbdd8a32470ec238f77` 僅後端接線時，J0 點開到 360 仍停在手輸欄位，退出 1。修正後點 /work 卡片，依序讀同戶 360 和該筆 GET，核對 tenant、customer、registration、version、event_version、強 ETag。無需填 ID。由本戶清單再選仍重讀兩者，可返回原工作。保留 /customers、/customers/:id、手動查詢及申辦至 360 舊路徑 | J 前 6 案、M 的 test_ui_contract.py。cms_operator 才有未結篩選及允許的更正動作，cms_supervisor、kyc_reviewer、suitability_reviewer、internal_auditor、platform_admin 不收到未結欄位。合成平台管理員兼稽核，單角色另由既有 queue 與 HTTP 參數化案例驗證 |
| 409、403、換身分、跨租戶、503 | [RegistrationQueue](../../../apps/admin/src/features/customer_identity_application/RegistrationQueue.tsx)、work_items.mount_work_items、[M01Controller._dispatch](../../../apps/api/src/modules/customer_identity_application/http.py) | P 的 test_work_snapshot_restarts_on_change_and_discards_rows_on_revocation 縮小真實頁長，頁間送入新版。游標順序為首、續、首、續，僅返回新版。撤權丟棄整批，跨租戶不見原戶。原件缺失在 `ba9ee7f33293004dc9785eae8150622e455014b3` 回 500，D 退出 1。改為同一 correlation 的 503，資料恢復可重查。J 驗 409 清游標、503 明確再查、403 清資料及受限篩選、舊帳遲到回應無效、返回清單重新查詢和定位 | D、M、N。沒有把來源故障當空集合 |
| UC-01-A-E02，跨戶、錯版及舊草稿 | api.ts 的 getCustomer360、readReview、checkRegistrationVersion 與既有 Review.submit／observe | J 驗 360 回錯戶時不讀詳情，錯租戶、錯客戶、錯 ID、跨案更正、重複版本參數、ETag 或事件版次不合均不送命令。初開已換版需回清單重選。已檢視後送出前換版，原意見可比較，核對新版後表單空白，POST 0 次 | M、N。合併覆核 403 後同 ID 重開的舊測試在 `bd7942ded1ce7cd5dadd4ac5eff79373c72b14ff` 失敗 1／57，改為每次明確查詢重掛，L 及 N 通過 |
| UC-01-B，技術缺漏 | 沿用 LegendFlowRegistrationReceipt 的 sourceIssue、returned 及查來源證據 | J 的 technical failure 驗同步失敗交資訊維運，無更正或上傳動作。503 不留原件，重查同筆新版進比較，POST 0 次 | M、N。UC-21 技術子工作和外站檔案修復仍待驗 |
| UC-01-C，退回網站與恢復 | 原更正 POST、X-Include-Open-Corrections 詳情 GET、OriginalCorrection 與 LegendFlowCorrectionWorker | P 驗 202、同筆原版本、原工作與 provider_reference。全程一筆更正、一個 job、一筆合成 adapter 請求。J 的 lost correction 雙擊只送一次，核對欄位、理由、If-Match 和冪等鍵。斷線後 unknown 只查原筆，新 App 從工作開啟讀回同 ID 與原通知回執，再查只有 GET | M、N。新 App 模擬跨登入，未驗後端跨程序持久化或 LegendFlow 真實發送 |

## 命令與結果

在 repository 根目錄執行。R 的失敗是修正前反例。

```bash
export PYTHONPATH=.:apps/api/src
T=tests/modules/customer_identity_application
old=$(mktemp -d)
git archive d0fbb4aeed51b87c3357f54eef3190107aad83c9 apps/api apps/admin workers qa config project/module-manifest.json api events database | tar -x -C "$old"
probe="$PWD/$T/test_ux5_registration_work_items.py"
(cd "$old" && PYTHONPATH=.:apps/api/src python3 "$probe") # R
node --test --test-name-pattern=cms-operator "$T/ux5-registration-workbench.test.mjs" # J0
python3 -m pytest -q --tb=short "$T/test_ux5_registration_work_items.py" -k missing_latest # D
node --test --test-name-pattern="POST 403" "$T/ux5-merge-draft-recovery.test.mjs" # L
python3 -m pytest -q -rs --tb=short "$T" # M
node --test "$T"/ux5-*.test.mjs # N
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_profile.py qa/test_ux_v4_shell.py qa/test_ux_v5_foundation.py # Q
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_profile.py qa/test_ux_v4_shell.py::test_normal_empty_response_and_unauthorized_staff_boundary # S
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_profile.py qa/test_ux_v5_foundation.py::test_staff_home_and_authoritative_read_boundaries # F
npm run typecheck --prefix apps/admin
python3 scripts/validate_contracts.py
git diff --check 42aa7dbc..HEAD
```

| 檢查 | 結果與限制 |
|---|---|
| R、J0 | R 於反例與 base 都因 0 筆失敗。J0 最初選中標題未導航，改用卡片直接子按鈕後確實進入 360，見手輸欄位且無原件才列為重現。修正後 J0 同一案例列入 N |
| D、L | 缺件原版 500，修正版 1 通過、2 未選，退出 0。同 ID 重開 1 通過，退出 0。兩者都包含在最終回歸 |
| M、N、F | 在 `b8e3acdf` 分開執行，M 133、N 78（原 57 加 J 21）、F 14（Profile 13 加工作台角色邊界 1）通過，均退出 0、無失敗或略過。Python 有 Starlette TestClient 棄用警告。初次混合收集 M 和 QA 因同名 conftest 出現 6 個收集錯誤、退出 2，已依 CI 分開重跑 |
| Q、S | Q 於 `bd7942de` 的後端執行，45 通過、1 失敗，退出 1。S 在 `b8e3acdf` 再驗 13 通過、1 失敗，退出 1。均為下述同一個共用來源預期。未略過、未修改失敗判準 |
| TypeScript、契約、差異 | 退出 0。契約計 14 模組、240 operations、407 schemas、64 events、447 正例、475 反例。既有中央契約驗證不含清單提案 |

## 待協調與驗收

- **共用 QA 尚有 1 個失敗**。[qa/test_ux_v4_shell.py 第 215 行](../../../qa/test_ux_v4_shell.py#L215) 的 test_normal_empty_response_and_unauthorized_staff_boundary 核對七項固定來源。實際多出本卡註冊的 `legendflow_registrations`。無模組、空清單、401 和 403 斷言都已先通過。須由 Supervisor 協調將第八項加入預期，保留集合全等檢查。本卡未獲授權改此檔。CI 會跑全 qa，未解前不能宣告可合併。
- **契約交接**。沿 [registration-queue-http-contract](../../../database/proposals/ux-v5/profile/registration-queue-http-contract.md) 交 API／RBAC steward。公開列表保留原五個 query、無 tenant 欄和條件式 has_open_correction。工作台傳送授權到 M01 讀取投影 `GET /api/v1/legendflow/registration-work-items`。此模組轉接路徑不列入自動 schema，無查詢參數，僅傳同一次伺服器授權的 tenant、as_of 與工作必要欄位給 WorkItemSource，再由 shell 比對 tenant 並去除。只將簽署游標傳給清單，每頁核對身分、as_of；至多 40 頁、每頁 200，衝突自首查重試一次，超限或來源失效不回局部清單。此處未改共用 OpenAPI、產生器、RBAC、事件或 migration。
- **母卡仍待驗**。保留原 UC-01-A 至 D、W01–W05、E2E-01／06／07 與 `operational_acceptance_sha`、`ux_v5_acceptance_report`。本卡接通已有的唯讀問卷與附件版本摘要，逐題內容與原檔取用、正式人工／獨立核對命令及 UC03/04 結論、UC21 修復子工作、真正網站更正結案、身分合併影響和單案取消仍需原卡驗收。未把任何自動檢核列為人工通過。
- **環境與上線**。本 VM 禁止啟動產品或瀏覽器伺服器。未執行真機 Chrome／Windows Edge、1280／1440／1600、鍵盤、讀屏、縮放、畫面錄製，未驗 PostgreSQL／RLS 或跨程序恢復。正式來源權限、指派與期限政策、游標金鑰、持久化及外部端點待設定與驗證。LegendFlow 為 NOT_CONNECTED。無外部專案變更。

## PR #366 首次 CI 退回與復驗

首次候選 `38bdf15f3d80eedcb8d2f06f255ef3f70954cc97`，開發基底仍為 `42aa7dbc281aa33ba9c131a3e40472acf51ef5bc`。本輪依 [GitHub run 50708392329](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50708392329) 的兩個失敗工作修正。當時未收到獨立審查結論。

- [ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50708392329/job/156473085652) 直接 checkout 首次候選。離線 pytest 1154 過、10 敗，退出 1，全部出在 `test_profile.py`。同一工作 Node 測試 2860 過、0 略過，不能抵銷上述失敗。
- [contracts-and-documentation](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50708392329/job/156473085228) checkout GitHub 測試合併 `7dfc639ccb441448fc4cf8b9f51f902b43099e75`，當次 dev 為 `72526deb0ba9479c2fe0ef6746897d83e7ada655`。全 qa 271 過、1 敗，退出 1。[資料庫工作](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50708392329/job/156473085669) 通過，未驗 M01 跨程序持久化。

| 觸發與驗收 | 正式來源、修正邊界 | 首次候選 → 修正版 | 仍待驗 |
|---|---|---|---|
| S00.2 原 360 路徑，切換到可看客戶但無收件讀權的財務人員 | [onboarding.tsx](../../../apps/admin/src/screens/onboarding.tsx) 的 Customer360Screen、RegistrationPanel。依 get_customer_360 與 get_legendflow_registration 的不同權限，保留原頁手動查詢，清單及連結自動讀取只給六角色 | A 舊版退出 1，換身分後缺空白查詢欄。B 以新案例驗舊產品也退出 1，原欄位在關閉的 details 內。[既有操作腳本](../../e2e/ux5_uat/profile.mjs) 直接等候並填寫該欄。修正 `d3f984b38266e66641940e34322f7625b778b8c6` 後 A、B 各 1 過，退出 0。A 經正式 App 和 TestClient 走八次 GET、七筆讀取稽核、零寫入，財務主動查詢得到 403 和參考碼 | JSDOM 無幾何可見性，B 檢查遮蔽祖先與實際送出。實機操作仍待驗 |
| S00.2 回執驗證、缺件後重查 | [http.py](../../../apps/api/src/modules/customer_identity_application/http.py) 的 create_fastapi_router。平台覆寫回應標頭，詳情 GET 成功稽核和拒絕問題沿用 M01 獨立識別，不採用外部傳入值。只有缺件 503 對齊平台標頭、問題編號與 instance。清單保留原規則 | C 舊版退出 1，[profile_read](../../e2e/ux5_uat/receipt.py) 報 wrong M01 audit ID，亦使八個缺步驟反例提前失敗。D 加入實際讀回稽核的斷言後，修正前僅 3 個相異識別，預期 4，退出 1。`e45e785df62bf71eb07dc7d398b8fd69b9748c8d` 後 D 1 過、2 未選，E 53 過，均退出 0 | 合成來源，無 schema、migration 或 RBAC 異動 |
| 從未結更正或同戶佇列換到財務身分 | P 透過正式 API 取財務 360，另驗清單和詳情均 403。J 的兩個 switch to finance 案例檢查當前 DOM 和請求身分 | `f176d57bbcf002bf7f455ab15be079a793364ddc` 補測。兩案均只重讀財務可見的同戶摘要，無清單或詳情預載、殘留原件或 POST。初寫案例曾在 main 掛載前讀取文字，改等原筆按鈕後兩案通過 | 非瀏覽器截圖證據 |
| 工作來源全等檢查 | [plugin.register](../../../apps/api/src/modules/customer_identity_application/plugin.py) 在 PlatformRuntime.discover_modules 期間註冊 REGISTRATION_SOURCE。無資料時仍須能發現來源，不能延至第一筆資料或用既有名稱掩蓋 | Q 於 `e45e785d` 45 過、1 敗。H 在首次候選和 `f176d57b` 均退出 1，唯一額外項為 `legendflow_registrations` | **阻擋合併**。請 Supervisor 協調 QA steward 或擴原卡範圍，在 [第 215 行的預期集合](../../../qa/test_ux_v4_shell.py#L215) 加入該字串，保留全等及原拒絕案例。先例為 [#78 的 people-signing](https://github.com/ajoe734/longhao-advisory-ops-platform/commit/79ebaea4ee15c7dad3ae6ef8ddf53af5024400ce)。此檔未改 |

沿用上節 M、Q 和 D。A、C、H 為原測試，B、D 的增量斷言先在未修正的對應產品碼執行。各組分開執行。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
T=tests/modules/customer_identity_application
U=tests/e2e/ux5_uat/test_profile.py
python3 -m pytest -q --tb=short "$U::test_app_native_dom" # A
node --test --test-name-pattern="legacy Customer360" "$T/ux5-registration-workbench.test.mjs" # B
python3 -m pytest -q --tb=short "$U::test_offline_never_grants_credit" # C
python3 -m pytest -q -rs --tb=short "$U" # E
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_shell.py::test_normal_empty_response_and_unauthorized_staff_boundary # H
node --test --test-concurrency=2 "$T"/ux5-*.test.mjs # N2
```

產品和測試版 `f176d57bbcf002bf7f455ab15be079a793364ddc` 的 M 133 過、N2 81 過（含原清單 8 案和工作台 24 案）、E 53 過。三組皆退出 0，無略過，Python 有既有 TestClient 棄用警告。上節 TypeScript、契約及差異檢查均退出 0，中央契約數量不變。H 仍失敗。後續只補本紀錄，最終候選須另核 PR head、獨審及 CI。母卡 W01–W05、兩項 required_acceptance 與上述環境限制均保留。

### 本輪各修正提交的 GitHub 結果

| 修正提交 | ux5-uat 直接 checkout 該提交 | 共用 QA 在 GitHub 測試合併的結果 |
|---|---|---|
| [d3f984b3](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50710430123) | 360 換身分已恢復。pytest 1155 過、9 敗，剩稽核識別問題。Node 2861 過 | `c438183559ef509b7df47be243daa6fd2b109c70`，271 過、H 失敗 |
| [e45e785d](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50710651951) | 稽核識別修復。pytest 1164 過，Node 2861 過 | `e9d58f9c463776567e2fa5f8fb875e6b449c0020`，271 過、H 失敗 |
| [f176d57b](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50711038730) | [pytest 1164 過，Node 2863 過、0 略過](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50711038730/job/156481381393)。Node 第 2114–2116 案為兩次換身分和原查詢入口 | [`973758b1b0309b8632d9a52f20521a78caff3261`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50711038730/job/156481381119)，271 過、H 失敗 |

三次資料庫工作均成功，三次共用 QA 均退出 1。實跑 `PYTHONPATH=.:apps/api/src python3 -c 'from longhao_platform.app import PlatformRuntime as R; print([(s.name, s.endpoint) for s in R.bootstrap().work_item_sources]); print(R.bootstrap(discover_modules=False).work_item_sources)'` 退出 0。預設八個來源包含 `legendflow_registrations` 與原有七項，關閉模組探索時為空。此結果不替代 H 的全等斷言。

## PR #366 第二次 CI 退回與來源集合修正

本節更新前兩輪「共用 QA 阻擋合併」的結果。原卡已納入 `qa/test_ux_v4_shell.py`，本輪只在 [test_normal_empty_response_and_unauthorized_staff_boundary](../../../qa/test_ux_v4_shell.py#L202-L219) 的全等集合加上 `"legendflow_registrations"`，並補本紀錄。保留上文的歷次失敗和待驗範圍。

- 第二次候選 `d120817b03bbf486c20d250d72bb04f7a1a9014f` 的 [共用 QA](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50713132222/job/156487981884) 在測試合併版 `77d534bad67359b720c9154d0dec23090f0eb1c9` 得 271 過、1 敗，退出 1。與首次候選相同，空庫探索時實際有八個來源，預期只有七個。
- 在原分支以 `git merge origin/dev` 合入 `5231007c720ba37ae7da05507a67e74fe66d3ab4`，得到 `04199e2daf962437b34680802cb71d6b877b3626`。其 Git tree 與上述測試合併版同為 `8c4dde5a35927501ac6d02a4a6eb7ee77810dea6`。修正提交 `f4d74a7bccc6ac37fc65e7c8c469afc2d77d57c9` 相對同步版只有一行新增。
- [PlatformRuntime.discover_modules](../../../apps/api/src/longhao_platform/app.py#L125) 在啟動時呼叫 [M01 plugin.register](../../../apps/api/src/modules/customer_identity_application/plugin.py#L111)，直接註冊 [REGISTRATION_SOURCE](../../../apps/api/src/modules/customer_identity_application/work_items.py#L42)。是否有可見收件由授權後的 [list_work_items](../../../apps/api/src/longhao_platform/work_items.py#L379) 決定。空庫仍須發現來源，停用探索則應無來源。本輪保留註冊時機及端點，無產品、契約或 migration 變更。

沿用上節環境及命令 H、M、N2、E，完整 QA 另執行 `python -m pytest -q qa`（920.86 秒）。Python 3.12.3、pytest 9.2.0、Node 22.23.5。通過列均退出 0，無失敗或略過。Python 提示 OpenTelemetry 及 Starlette TestClient 棄用警告。

| 觸發與原卡驗收 | 同步版重現與修正提交實測 | 邊界 |
|---|---|---|
| 來源集合及未授權人員 | H 在 `04199e2d` 退出 1，第 215 行僅多 `legendflow_registrations`。在 `f4d74a7b` 1 過，完整 QA **272 過** | 八來源全等、兩種啟動模式空清單、停用探索、無身分 401、會員及 worker 403、拒絕回應無 items、跨租戶隔離均保留 |
| G20-01，W01–W04 工作入口、例外、退回與恢復 | M 133 過、N2 81 過。含原清單 8 案及工作台 24 案，覆蓋六角色免輸 ID、同戶同版重讀、409 重查首頁、403 及換身分清資料、503 重查、錯戶錯版零寫入、更正僅送一次及重開取原回執 | 合成事件、記憶體儲存、local adapter 與 JSDOM，未連外 |
| S00.2 原深連結、財務手查及稽核 | E 53 過，含 [test_app_native_dom](../../e2e/ux5_uat/test_profile.py#L189)。正式 App 與 TestClient 經管線通訊，8 次 GET、7 筆稽核、0 次寫入。另跑 `npm run typecheck --prefix apps/admin`、`python scripts/validate_contracts.py` 及 `git diff --check 5231007c..HEAD` 通過 | 保留清單 API／RBAC 提案，中央契約檢查不涵蓋該提案 |

修正提交的 [ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50716886026/job/156499976711) 直接 checkout `f4d74a7b`，pytest 1164 過、Node 2877 過。[共用資料庫工作](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50716886026/job/156499977046) 通過。以上為分項結果。

最終候選只補本紀錄，完整 SHA 以 [PR #366](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/366) head 及 `UX5-PROFILE-DEV-9` 的 handoff 為準。最終候選另取 Antigravity 獨審及完整 CI。母卡 `UX5-PROFILE` 保留 W01–W05、UC-01-A 至 D、E2E-01／06／07、`operational_acceptance_sha` 與 `ux_v5_acceptance_report`。M01 PostgreSQL／RLS 與跨程序恢復、實機多尺寸和無障礙、真實 LegendFlow adapter 及上文未驗項均待驗。
