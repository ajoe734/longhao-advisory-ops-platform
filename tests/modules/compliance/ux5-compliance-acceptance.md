# UX5-COMPLIANCE　原卡驗收對照

接回 [UX5-COMPLIANCE 工作包](../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md)。設計來源為 `440793a2:docs/ux-v5/` 的 UC-18、S18.1、S18.2 與 S18.3。對照基準是已合併的 UX4-COMPLIANCE 與 DEV-6 至 DEV-18。

## #621 合併後退修 F2　UC-18-C 來源及影響

Antigravity 依驗收複核 `182e0837657d426eb878de460deb941d` 退回 [#621](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/621) 的候選 `91aa281983bd3b3869cbc9bbfda1092e3fe817a2`。本輪基線為該次合併的 `dev@8da16ff86ff1bacd72d298b10f28f764b8e021fe`。本輪只處理 F2，保留前輪 F1 與下方 A、B、C 的步驟及畫面差異表。判準見 `440793a2:docs/ux-v5/text/S18_3.txt` 第 25–37、50–67 行、同版 `UC_18.txt` 及工作包 UC-18-C。

| Finding／驗收項 | 原始碼與修正邊界 | 舊版重現 → 本輪查核 | 證據與限制 |
| --- | --- | --- | --- |
| F2 步驟 1–2，契約主管初送或退修後刪除來源與適用結論 | [policy.py](../../../apps/api/src/modules/compliance/policy.py) 的 `assessment_gaps` 與 `open_items` 各自檢查來源及六類影響。只有明示不適用才免逐項評估 | 原本帶來源但缺六項會阻擋，整組省略卻通過。修後純文字提案仍可保存為待審，列出 `change_source` 和六個 `impact:*`，均指向契約主管。已填適用結論、影響或生效時間卻省略來源仍回 422 | H 的 [test_f2_omitting_the_entire_assessment_never_permits_approval](test_ux5_subflow_behavior.py) 與同檔 `structured_assessment…`。保留 `tests/e2e/ux5_uat/run.py` 唯讀樣本的 201 |
| F2 步驟 3–4，核定與查核生效 | [service.py](../../../apps/api/src/modules/compliance/service.py) 的 `_policy_decide` 核准、`_supplement`、`_activate` 共用 `_require_assessment`。畫面授權 `policy_view` 過濾未完成的待生效版，待審版保留退回 | 舊版初送及退修後重送兩次皆可核准生效。修後缺來源回 409 `COMPLIANCE_CHANGE_SOURCE_REQUIRED`，漏項回 409 `COMPLIANCE_POLICY_IMPACT_INCOMPLETE`。拒絕時制度板不變，成功稽核、命令收據及 outbox 各增加零筆。補齊新版才可生效 | H 與 [test_f2_incomplete_legacy_pending_version_cannot_activate](test_ux5_subflow_behavior.py)。後者只在記憶體建立舊待生效狀態，保留真實提案與摘要，透過正式 GET 和 POST 查核 |
| F2 S18.3 送審、退回與恢復 | [Policies.tsx](../../../apps/admin/src/features/compliance/Policies.tsx) 的 `assessment` 在上傳前驗來源、理由及適用時的六項，明送 `applies`。`assessmentIssue` 同時查原版次欄位，防止舊空清單放行 | 舊版空白來源會上傳附件，缺六項仍可選「合成核准」。修後缺項不送出，保留輸入。兩次退回的回應遺失時各查原鍵，保留兩版。舊待生效件只能另立新版。不適用留存理由，既有生效案須有過渡 | J 的 [真 App 與行程內 API](../../../apps/admin/tests/compliance-usage.test.mjs) 及 [舊清單與過渡](ux5-policy-applicability.test.mjs)。JSDOM 不驗像素 |
| 原件、角色與歷史 | 保留 `POLICY_OPTIONAL`、`_matches_frozen_revision`、`lookup_command_receipt`。身分依 `http.mutate`、People 現職與 `policy.DOCUMENTS`，提案依租戶及文件權責、核定須獨立 | 補正後可回查舊提案及退回，舊版不回寫。同步補齊 UX4、UX5 正向測資。前端收據範例以後端 `_digest` 重算，命令指紋含巢狀欄位 | [Python 收據](test_ux5_command_receipts.py)、[管理端收據](ux5-receipt-consumer.test.mjs) 與下方 F1 同一批回歸。只用合成身分、附件及通路 |
| `operational_acceptance_sha` | 同下方 UC-18 三流程與六例外 | 未登錄 | 合併後以本輪實際 merge SHA 重跑。未開啟正式服務，未連正式通路或申報 |
| `ux_v5_acceptance_report` | S18.1 至 S18.3 原畫面、權限與未知結果恢復 | 未登錄 | 待同版 hosted 或 Windows 真實瀏覽器及合併後報告。舊 PR 與本機離線結果不充當新驗收 |

### F2 重跑方式與版本

Python 3.12.3、pytest 9.2.0、Node 22.23.5。H、J 在原候選只換測試，測試提交為 `d0a311647dc86a128fd8fa8d7091a926b7fedd80`。可用下列方式在暫存目錄重現，不切換工作分支。各個測試命令分別執行，舊版預期非零。

```bash
export PYTHONPATH=.:apps/api/src:qa PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
prior=$(mktemp -d)
git archive d0a311647dc86a128fd8fa8d7091a926b7fedd80 | tar -x -C "$prior"
ln -s "$(realpath apps/admin/node_modules)" "$prior/apps/admin/node_modules"
# H
(cd "$prior" && python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/compliance/test_ux5_subflow_behavior.py -k test_f2)
# J
(cd "$prior" && node --test --test-name-pattern="S18.3 F2" apps/admin/tests/compliance-usage.test.mjs)
```

- H 在 `91aa2819` 兩敗、退出 1，實際為 HTTP 200，預期 409。相同案例在 `7fab0f489305055042c63d507aaa943a18186f34` 兩過、退出 0。
- J 在 `91aa2819` 兩敗、退出 1，觀察到附件上傳和 `["return", "approve"]`。相同案例在 `f69cdd99fbed433b116aed88bb680e64179c73a3` 兩過、退出 0。該版 `npm run build --prefix apps/admin` 退出 0，Vite 有既有套件大小警告。
- [契約產生器](../../../api/build_contracts.py) 只擴充 `CompliancePolicyOpenItem.code` 的回應列舉，新增 `change_source`。請求欄位、事件、RBAC 與 [0006](../../../database/migrations/0006_compliance.sql) 的租戶 JSONB 制度板不變，毋須遷移或補寫歷史。

### F2 整體回歸

沿用上述環境變數，在工作樹根目錄執行。下列提交均在本輪分支。最後的程式與測試版本為 `00a30c89d893f2b59ed00576db33e68925c45a3d`，其後只更新本表。交審完整 SHA、PR 與同版代管檢查以原卡 handoff 及 PR head 為準。

```bash
# P
python3 -m pytest -v -rs -p no:cacheprovider --tb=short tests/modules/compliance/test_ux5_subflow_behavior.py tests/modules/compliance qa/test_ux_v4_compliance.py tests/e2e/ux5_uat/test_compliance.py -k 'not postgres or test_ux5_postgres_recovery or test_ux5_compliance_migration'
# R
python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/compliance/test_ux5_command_receipts.py::test_target_revision_requires_frozen_fields_even_when_snapshots_agree tests/modules/compliance/test_ux5_subflow_behavior.py -k 'test_f2 or test_target_revision_requires_frozen_fields_even_when_snapshots_agree'
# U
npm run build --prefix apps/admin
node --test --test-concurrency=2 apps/admin/tests/compliance-usage.test.mjs tests/modules/compliance/ux5-*.test.mjs
# V
scratch=$(mktemp -d)
git archive HEAD api events mocks | tar -x -C "$scratch"
python3 "$scratch/api/build_contracts.py"
for path in api events mocks; do diff -qr --exclude=__pycache__ "$path" "$scratch/$path"; done
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
```

| 檢查 | 實際版本及結果 | 覆蓋與限制 |
| --- | --- | --- |
| P | `4b43ef30093b0dfa4529316f06bc047186ff3496` 啟動，退出 0。180 過、12 子例過、6 略、32 未選，3 則既有 TestClient 與收集警告 | 包含 UX4 合規 13 過、UX5 唯讀 UAT 42 過、F1 角色異動、原收據、舊契約過渡、離線 migration 及 F2 四例。多連線 PostgreSQL 留給代管工作，未在 VM 啟動服務 |
| R | `00a30c89` 退出 0。5 過，48 未選，1 則 TestClient 棄用警告 | P 啟動後唯一 Python 變更為收據測試新增兩個竄改條件。重新驗證原件及 F2 四例，缺三欄或少一項影響且兩份快照相同仍回 unknown |
| U | 建置見上方 J，管理端產品碼自該版未變。Node 在 `0465553e4c92fe3d127f0ffeffc45aea830f87bd` 退出 0。250 過、0 敗、1 略 | 含 1440×900 JSDOM 送審正反例、明示不適用理由、退回後原鍵恢復、舊待生效空清單與過渡。略過 Chrome 真實畫面 |
| V | `0465553e` 退出 0。重建三目錄零差異。306 操作、596 schema、75 事件、559 正例、576 反例，SQL 14 檔共 2819 敘述 | 驗證契約及語法，正式服務維持 TBD／關閉 |

收尾時 `python3 scripts/validate_docs.py` 與 `git diff --check 8da16ff8` 均退出 0，涵蓋 247 個文件案例及 182 筆追蹤列。相對 `8da16ff8` 的 20 份差異均在原卡授權內。`dev` 後續的 `a4067f57` 僅新增 M04 提案、工具及工作流程，試合併無衝突。

## PR #621 首輪退修紀錄

[Antigravity 首輪審查](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/621#issuecomment-8104803484) 的候選是 `2fbacb1a84f531b3843c0eea5f9fe6a3584e7681`。基線為 `dev@11b71a98245df5eada29bdf0d4fb805ab79a22a2`。F1 修正於 `d1be4e07b063bda6782f84b69a10a18c4589ca6b`，生效收據修正於 `a6a698571024b20b446b1b0331002abf86817bb1`。以下以後者執行完整的退修測試，最後只更新本表。交審 SHA 和該版的 CI 原件見 [PR #621](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/621) 與原卡 handoff。

[HTTP 入口](../../../apps/api/src/modules/compliance/http.py) 的 `mutate`、`lookup_receipt` 使用合成 issuer 和 People 的有效身分。[服務](../../../apps/api/src/modules/compliance/service.py) 再以 `_current_principal`、`_prepares` 與 [DOCUMENTS](../../../apps/api/src/modules/compliance/policy.py) 判斷該文件權責。[回歸案例](test_ux5_subflow_behavior.py) 走 TestClient，保留原本的角色解析、命令、收據、版本、稽核及 outbox。附件與身分均為合成測資，職務異動只替換測試 issuer 中同一帳號的角色。沒有改動 API、事件、RBAC、UI 或 migration。沿用 [0006](../../../database/migrations/0006_compliance.sql) 的租戶制度板與 JSONB 歷史，公開版本為命令版本加一。

| Finding／驗收項 | 判斷位置 | 同一測試在退修版與修正版的結果 | 命令及證據 | 尚待驗證 |
| --- | --- | --- | --- | --- |
| F1 提案與補件，原鍵重播或新鍵帶舊版 | `execute` 在交易範圍內重查職務後、呼叫 `bus.execute` 前執行 `_require_preparer`。保留 `_propose`、`_supplement` 的檢查 | 同一人送出營業計畫及訓練補件後僅剩契約主管。舊版重播 201／200，舊版次 412。新版兩命令的重播、舊版次及目前版次均為 403 `COMPLIANCE_POLICY_DOCUMENT_ROLE_REQUIRED`。每次只多一筆拒絕稽核。復權後原鍵可取回原回應，無重複寫入 | A、B 的 `test_document_role_change_precedes_replay_lookup_and_version_checks` 與 `effects` | 同一案例的 `[postgres]` 由 PG16 工作執行 |
| F1 原收據查詢 | `lookup_command_receipt` 在操作角色檢查後驗文件類型、列舉及現職權責 | 舊版降權後仍回 200 accepted。新版兩筆皆為同碼 403，無收據內容或寫入。直接呼叫缺文件、類型錯誤、未列文件均回 unknown。復權後可查回原件 | A、B 同上，核對版本、收據、稽核及 outbox | 同上 |
| 生效查詢的補件人隔離 | `matches_object` 對當前制度板及原收據分別驗 `_preparers`，與 `_activate`、管理端 `completeActivation` 一致 | 在合成記憶體資料各自置入生效人兼補件人或補件人 ID 缺失。舊版四例回 accepted，新版四例均回 unknown，無寫入。還原後同鍵可查回原件 | A、B 的 `test_c_e02_missing_training_or_approval_keeps_the_new_rules_unapplied` | 只對記憶體快照注入異常，未改資料庫紀錄 |
| `operational_acceptance_sha` | UC-18-A／B／C 與六項例外見下方差異表 | 未登錄 | C、D 與 PR 的同版原件 | 合併後用實際 merge SHA 重驗。正式通路、申報、同意名單、UC-15 實支、UC-21 受理及具名法遵核定仍待補 |
| `ux_v5_acceptance_report` | S18.1 至 S18.3 各畫面及負向權限、結果未知與恢復 | 未登錄 | D 與 PR 的同版瀏覽器紀錄 | 合併後須保留 1440×900 繁中畫面與各步驟原件。此 VM 不啟動瀏覽器或服務 |

### 首輪退修重跑方式

使用 Python 3.12.3、pytest 9.2.0、Node 22.23.5。從修正提交或只更新此表的候選執行。A 在暫存目錄匯出舊版，僅換入 B 的測試檔。

```bash
export PYTHONPATH=.:apps/api/src:qa PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
suite=tests/modules/compliance/test_ux5_subflow_behavior.py
cases='(document_role_change and memory) or test_c_e02'
# A
prior=$(mktemp -d)
git archive 2fbacb1a84f531b3843c0eea5f9fe6a3584e7681 | tar -x -C "$prior"
git show a6a698571024b20b446b1b0331002abf86817bb1:"$suite" > "$prior/$suite"
(cd "$prior" && python3 -m pytest -q -rs -p no:cacheprovider --tb=short "$suite" -k "$cases")
# B
python3 -m pytest -q -rs -p no:cacheprovider --tb=short "$suite" -k "$cases"
# C
python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/compliance qa/test_ux_v4_compliance.py tests/e2e/ux5_uat/test_compliance.py -k 'not postgres or test_ux5_postgres_recovery or test_ux5_compliance_migration'
# D
npm run build --prefix apps/admin
node --test --test-concurrency=2 apps/admin/tests/compliance-usage.test.mjs tests/modules/compliance/ux5-*.test.mjs
# E
python3 scripts/validate_contracts.py && python3 scripts/validate_docs.py && python3 scripts/validate_sql.py
```

- A 退出 1。兩個測試各有 6、4 個子例失敗，另有 2 個子例通過。pytest 將父項和失敗子例一併計為 12 failed。B 退出 0，2 過、12 子例過。兩次均有 TestClient 棄用警告。
- C 退出 0。合規模組、UX4 合規 QA 與 UX5 合規 UAT 共 176 過、12 子例過。包含離線 migration。6 個多連線 PostgreSQL 案例依環境略過，另 32 個未選取，含新增的角色異動 PostgreSQL 參數。警告 3 則為 TestClient 棄用及兩處 TestAuthenticator 收集警告。
- D 建置與 Node 皆退出 0，建置有套件大小警告。246 過、0 敗，略過 1 個需代管 Chrome 或 Windows 的瀏覽器案例。
- E 皆退出 0。306 操作、596 schema、75 事件、559 正例、576 反例，文件 247 案與 182 追蹤列，SQL 語法 14 檔與 2819 敘述。相對基線的 55 檔均在原卡範圍。

## PR #621 接回與同版核對

本次從 `codex/ux5-compliance@1c6d6dd108a4f231fa711a631e2ee28bd841762f` 接回，正常合併 `origin/dev@e72cfeef5146d271e76280a784ae54355ba84c32`，得到 `f7d45923f5fb141d0c27dd5190051474a99ecb93`。保留 [#604](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/604) 的 `bc065e36a6995c23311464c013cc40ddd422fa1f`、DEV-18 `0356efff65ef856c48b0dc6a0b28b4a63ef3ad59`、`79d7af719cc63fdcdc83ea1f9daa879b852dd41e` 及本目錄十八份歷次交付。下方歷史結果仍屬各自版本。後續修正和同步版本見檢查點表。最終候選、逐項驗證結果、實際 checkout 與獨審以 [#621](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/621) 及原卡同一 generation 為準。

### 本次缺陷與回歸

| 觸發及判定 | 舊版重現 | 修改位置及驗證 |
| --- | --- | --- |
| G2 正向共用草稿漏起迄 | [51986954926](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51986954926/job/160736109983) 的 `manual_scenarios.py:96` 初始化錯誤。合併後原樹執行下方第一組，3 敗均為 409 `COMPLIANCE_APPROVAL_UNDECLARED`，11 初始化錯誤、16 過、41 未選，退出 1 | `d28e8536` 套用 `positive-fixtures.patch`，相對 #620 在 QA 檔只增 `draft` 一行。模組改用同一函式，移除額外覆蓋日期的包裝。保留 `_submit`、`_decide`、`_use`、`confirm_use` 的期間判斷。必驗缺期送審零寫入、原鍵回查、兩端邊界及過期 |
| G2 版次仍帶使用動作但期間狀態或日期缺漏 | `a1bae633` 建置的 App 套入缺期案例仍出現使用表單，退出 1 | `c72aee12` 的 `Materials.mayRecordUse` 同時約束摘要、表單及草稿還原。重載後才恢復。下方「缺核准期間」在 `796f9e15` 1 過、退出 0 |
| G8、G10 缺少權責或前置清單 | `f7d45923` 的 S18.3 省略 `owned_documents` 令契約主管見 8 份表單，省略 `open_items` 仍顯示生效動作。兩項各退出 1 | `70b411a8` 的 `Policies.DocumentLine`、`forms.validRecord` 允許閱讀歷史、阻擋缺依據的操作。補齊清單後只開放兩份契約，原鍵恢復生效。S18.3 兩過、退出 0。舊版前置探測曾中止及逾時，改以布林斷言避免輸出 DOM，延長隔離探測等待後才重現。正式測試未延長 |
| G7、G8 有逐項評估卻省略來源 | `f7d45923` 只附一項影響且缺來源，POST 回 201，待補清單為空，退出 1 | `796f9e15` 的 `policy.missing_change_source`、`_propose`、`_policy_decide`、`_activate` 及 `Policies.assessment`。明示適用結論、逐項影響或生效時間須附來源。新送件缺來源回 422，舊待審件可退回、不可核准，補正重審留原收據。保留 UX4 原文件與文字評估。S 的 `structured_assessment…`、`named_impacts…`、`a_change_that_does_not_apply…` 3 過、退出 0 |
| G3、G6 發布通路兼任費用及事故來源 | `f7d45923` 透過 Host 屬性配置獨立空投影，GET 卻讀入通路宣告的分攤及受理編號，退出 1。首次探測的場次早於核准，校正合成時間後才重現 | `a1bae633` 的 `PlatformRuntime.bootstrap(compliance_handoffs=…)` 與 `compliance.http.register` 只在組裝時選取來源。S 的 `activity_allocation…` 兩種合成來源 2 過、退出 0。錯置或讀取故障回 503，跨租戶 404，GET 無寫入，保留原成本、未結狀態和命令收據。正式來源缺口見[交接契約](../../../database/proposals/ux-v5/compliance/usage-review-http-contract.md) |
| G1、G4、G5、G9、G11 及歷次退修 | 原始重現、改動及案例見下表與 [DEV-17](ux5-subflow-behavior.md)、[DEV-18](ux5-usage-policy-gap-fix.md) | 重跑同源績效、失去比對、無回執不能結案、多位置撤回、人工核驗錯置、舊契約過渡、歷史重複附件退回、同版事件與跨程序原鍵回查。新 CI 須另核 PG16 每檔 executed、skipped、failures、errors 及實際 checkout |

### #621 檢查點及後續修正

| 項目 | 版本與結果 | 範圍及限制 |
| --- | --- | --- |
| 正向草稿與缺期拒絕 | `d28e8536` 下方首組 30 過、41 未選，退出 0 | 含 UX4 合規、manual_scenarios 與期間負例。僅補合成起迄 |
| 原鍵回執、權限、歷史附件及使用 | 啟動於 `a1bae633` 的本機篩選 119 過、6 略、31 未選，退出 0。期間分支另有提交，完整結果以下方代管紀錄為準 | 含原命令收據 20 例、HTTP 回查 8 例、身分投影 5 例及 DEV-18 9 例。六項跨連線檢查另查 PG16 |
| 核准後回查使用權 | [`1d3bb9ec` UX5](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52001591418/job/160782874542) 3585 過、1 敗、0 略。唯一失敗為 `ux5-receipt-consumer.test.mjs` 的 `later lifecycle accepts approval with use granted by the authorized GET`。同版 1440×900 Chrome、缺期拒絕及人工核驗均過 | 合成 GET 切換核准狀態卻遺留空白期間。[`0c824047`](https://github.com/ajoe734/longhao-advisory-ops-platform/commit/0c824047bc582c3a91abfa51b2409549b2b3271a) 只補該回應的 `in_period`，保留原斷言及產品授權。正反例 2 過，本機 Node 246 過、0 敗、Chrome 1 略，均退出 0 |
| 其餘離線測試 | `0c824047` 的 UX4 UAT 其餘 28 過、77 子例過，UX5 合規 42 過，平台組裝 11 過，各退出 0 | 逐項命令見下方，未在本機啟動服務 |
| [PG16](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52001591418/job/160782874487) | 檢查點測試合併樹 `bfaf01b3badae888aad38cace8e8a53e09f56525` 1551 過，合規六檔 109 過，無失敗、錯誤或略過 | 不沿用於新候選或合併後驗收 |
| [模組、QA、UX4](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52001591418/job/160782874189) | 同一測試合併樹，合規 157 過、0 略，QA 退出 0。UX4 UAT 42 過、77 子例過，包括原先初始化失敗的 manual_scenarios | 檢查點因前述 Node 正例整體失敗。新候選須重跑全部工作 |
| 同步 #617 與 #629 | `7468eec21c154a0b2877fa508a6118f6e854d54f` 正常合入 `dev@11b71a98245df5eada29bdf0d4fb805ab79a22a2`。重新產生 `api/openapi.yaml`、`api/schema-index.json` 解決衝突，逐一核對 279 路徑與 596 schema 聯集，合規取自本分支，其餘取自 dev | 兩邊各加三項模組測試，Git 自動合併後宣告 230，實有 233。試合的文件檢查因此失敗。正式合併依不重複的測試 ID 重算 `module_case_count`，兩組案例均保留，QA 草稿仍只差一行 |
| 合併後本機驗證 | `7468eec2` 的原回執 HTTP 與身分投影 13 過，建置通過，Node 246 過、0 敗、Chrome 1 略。原鍵正例與缺期拒絕均過 | 各退出 0。建置有套件大小警告，Python 有 TestClient 棄用警告。Chrome 及 PG16 以新候選代管工作為準 |

### 畫面欄位與操作核對

下表對應設計欄位及主要操作。狀態、例外及 UX4 差異逐項列在後文。畫面採合成內文與附件，正式原件、通路、申報和公司核定另驗。

| 畫面 | 欄位、條件和動作 | 證據及限制 |
| --- | --- | --- |
| S18.1 | 素材 ID、版本、用途、受眾、通路、宣稱與績效來源、研究時點、揭露、期間、意見、送件判斷。送審鎖版，獨立核准，退修定位宣稱，比較新舊版本。實際活動場次在 S18.2 留證 | U 第 4、6、9 例及缺期測試。文字預覽缺失時只能退修或重讀。正式文件及影音來源待接 |
| S18.2 | 核准版、實際通路、位置或 URL、時間、快照與差異、講者資格及場次、申報與回執、來源碼及實支、同意與轉換、撤回原因、各通路結果與剩餘曝光。確認、發起止用、查原撤回、人工核驗、轉出、補回執與結案分開 | U 第 1–3、6–8、10–11 例及 S。確認前驗比對與申報。活動實支與登錄成本分列，出席不轉商機。正式 UC-15、UC-21、通路與有效同意名單交接無實接證據 |
| S18.3 | 來源、版本、適用結論及理由、六類影響及文件或流程、責任職務、核定、訓練、回執、生效日、舊契約與在途過渡、未齊前置。送審、核定、退回、補件與獨立生效查核分開，生效後另立新版 | U 第 5、6、12 例、S、P。正式核決層級、訓練人員原件及跨流程正式切換仍待驗。合成核定不改公司服務閘門 |

### 本次可重跑命令

以乾淨候選及已安裝相依套件執行。舊版探測在匯出樹只換測試，未重設工作分支。第二次合併 `7468eec2` 重建契約後無差異，306 操作、596 schema、75 事件、559 正例、576 反例、14 份 SQL 語法及 247 項驗收案例的文件檢查退出 0。相對接回的合規實作，宿主新增選填參數，沿用既有回應欄位，無新增 migration。與最新 dev 的差異共 55 檔，均在原卡授權內。

```bash
export PYTHONPATH=.:apps/api/src:qa PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -rs -p no:cacheprovider --tb=short qa/test_ux_v4_compliance.py tests/e2e/ux4_uat/windows/test_manual_scenarios.py tests/modules/compliance/test_ux5_subflow_behavior.py -k 'test_manual_scenarios or test_ux_v4_compliance or ((undated_draft or approval_includes or an_expired_approval) and not postgres)'
python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/compliance/test_ux5_subflow_behavior.py -k 'activity_allocation or structured_assessment or named_impacts or a_change_that_does_not_apply'
python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/compliance -k 'not postgres or test_ux5_postgres_recovery or test_ux5_compliance_migration'
python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/e2e/ux4_uat --ignore=tests/e2e/ux4_uat/windows/test_manual_scenarios.py
python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/e2e/ux5_uat/test_compliance.py
python3 -m pytest -q -rs -p no:cacheprovider --tb=short qa/test_platform_runtime.py
python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/compliance/test_ux5_receipt_native_http.py tests/modules/compliance/test_ux5_principal_projection.py
python3 api/build_contracts.py && git diff --exit-code --stat
python3 scripts/validate_contracts.py && python3 scripts/validate_docs.py && python3 scripts/validate_sql.py
npm run build --prefix apps/admin
node --test --test-name-pattern="approval with use granted|缺核准期間" tests/modules/compliance/ux5-{command-recovery,receipt-consumer}.test.mjs
node --test --test-name-pattern='缺核准期間' tests/modules/compliance/ux5-command-recovery.test.mjs
node --test --test-name-pattern='S18.3' apps/admin/tests/compliance-usage.test.mjs
node --test --test-concurrency=2 apps/admin/tests/compliance-usage.test.mjs tests/modules/compliance/ux5-*.test.mjs
```

合規全套、PG16 零略過、Chrome 與 UX4 UAT 依下方授權環境及同版 CI 原件判定。未以本機略過、舊 CI 或測試合併樹替代正式驗收。兩項 acceptance 保留未登錄。

從 `#/compliance` 進入「廣告與活動素材」、「制度版本」或「實際使用與撤回」。素材與實際使用兩個視圖共用選取的素材、原請求及未送出表單。實際使用視圖先列止用案件，可篩活動場次及核對結果。篩選只影響使用明細，未結案件仍可見。所有通路、檔案、身分與跨模組回執均為合成資料。

## 差異表：子流程與例外

「原狀」是本卡開工時對 `origin/dev` 的判定，「現況」是本候選。測試名稱省去 `test_`：

- **S**：[test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)，A、B 與撤回案例各跑記憶體與 PostgreSQL
- **P**：[test_ux5_usage_policy_gap_fix.py](test_ux5_usage_policy_gap_fix.py)
- **U**：[compliance-usage.test.mjs](../../../apps/admin/tests/compliance-usage.test.mjs)，內建 App 接正式 API

| 案例 | 原狀 | 現況 | 本次補上 | 證據 |
| --- | --- | --- | --- | --- |
| A 步驟 1 提交版本與範圍 | 缺（G1、G2） | 已符合 | 逐項宣稱與來源、揭露、有效期。畫面缺有效期不能送審 | S `a_pool_result…`，U 第 4、6 例 |
| A 步驟 2 法遵比對 | 需修改（G1） | 已符合 | 缺來源的宣稱不能核准 | 同上 |
| A 步驟 3 修訂並看差異 | 需修改 | 已符合 | 版本比較標示變更項目與增刪文字 | U 第 4 例 |
| A 步驟 4 核准版本與範圍 | 需修改（G2） | 已符合 | 核准隨版本保存有效期與送件判斷 | S `an_expired_approval…`、`a_n01…` |
| A-E01 來源不足 | 需修改（G1） | 已符合 | 退回指明第幾項宣稱。pool 或模型績效改標客戶實績時擋下 | S `a_pool_result…`、`a_e01…` |
| A-E02 到期或通路改變 | 需修改（G2） | 已符合 | 到期後不能新增使用，舊核准不沿用 | S `an_expired_approval…`、`a_e02…` |
| B 步驟 1 回存使用與活動 | 缺（G3） | 已符合 | 講者、資格、場次、出席與同意聯絡分開保存。回應失真時查原鍵，核對同意原件 | S `an_event_keeps…`，U 第 10 例 |
| B 步驟 2 核對內容與申報 | 需修改（G4、G11） | 已符合 | 比對通路實際內容，逐案記錄申報判斷與回執，由他人確認使用 | U 第 3、7 例，S `an_event_without…` |
| B 步驟 3 逐通路撤回 | 缺（G5） | 已符合 | 撤回核准後列出每個仍在線的位置，分列待撤、未知、已停止 | S `withdrawing_lists…`、`each_channel_answers…`，U 第 1 例 |
| B 步驟 4 歸集成本與同意 | 需修改（G3） | 已符合合成流程 | 同場次拒絕去除首尾空白後的重複識別碼，跨場次依來源去重。出席不算商機。依使用編號和來源碼核對 UC-15 分攤，保留原登錄成本與轉換 | S `consent_refs_stay_unique…`、`an_event_keeps…`、`activity_allocation…`，U 第 6、10 例 |
| B-E01 通路擅改內容 | 需修改（G11） | 已符合 | 預設合成環境也能發現並保存偏離 | S `b_e01…`，U 第 2 例 |
| B-E02 回執或申報缺失 | 缺（G4、G6） | 已符合合成流程 | 未知時查原要求，再由未參與者人工核驗。缺申報回執不能結案。轉出後可查受理編號，受理本身不結案 | S `each_channel_answers…`、`stop_receipt_belongs…`、`activity_allocation…`，U 第 1 例 |
| C 步驟 1 適用判斷與來源 | 缺（G7） | 已符合 | 無來源不可核定，退修重送亦同。不適用也留理由，且不影響現行版 | S `a_change_that_does_not_apply…`、`f2_omitting…` |
| C 步驟 2 各責任人填影響 | 需修改（G8） | 已符合 | 六類影響逐項判斷，未提供結論仍列缺件。責任職務只能準備自己的文件 | S `named_impacts…`、`a_responsible_role…`、`f2_omitting…` |
| C 步驟 3 核定版本與過渡 | 需修改（G9、G10） | 已符合 | 核定與生效分開，列出未齊前置與責任職務 | S `named_impacts…`，U 第 5 例 |
| C 步驟 4 查核後生效 | 需修改（G10） | 已符合 | 來源、影響及前置齊全且到生效日，才由未參與準備者標為生效 | P `an_approval_without…`，S `c_n01…`、`f2_incomplete_legacy…` |
| C-E01 漏舊契約或在途案件 | 需修改（G9） | 已符合 | 已有生效版時，缺過渡規則不能核定 | S `c_e01…` |
| C-E02 前置未完成 | 需修改（G10） | 已符合 | 標「已核定待生效」，現行版繼續適用 | P、S `c_e02…`，U 第 5 例 |

## 差異表：畫面

| 畫面與狀態 | UX4 與已合併增量 | 本輪畫面行為及證據 |
| --- | --- | --- |
| S18.1 待審／核准 | 需修改 | 依精確核准期間與權限提供使用，清單六種狀態只篩本頁。U 第 4、9 例 |
| S18.1 退修 | 需修改 | 指明宣稱或頁次，比較版本差異。U 第 4 例 |
| S18.1 已到期／撤回 | 需修改 | 封鎖新使用，保留重審與止用。S `an_expired_approval…`、U 第 1 例 |
| S18.1 預覽失敗 | 缺 | 缺內文只允許退回，重新讀取原件後恢復核准。U 第 9 例 |
| S18.2 使用相符 | 需修改 | 依通路內容、申報及獨立覆核判斷確認，活動與通路可篩選。U 第 3、6、7、8 例 |
| S18.2 未核准改文／錯標績效 | 需修改 | 顯示改文與受眾差異，阻擋新使用。清單保留核准版次，明細依伺服器操作權限標示可用性。U 第 2 例，S `same_revision_cannot…` |
| S18.2 撤回未知 | 缺 | 逐位置查原要求。人工核驗的停止時間、原收據的通路或最新讀回的位置不符，均保留原鍵待查。U 第 1、11 例，S `stop_receipt_belongs…` |
| S18.2 零使用／讀取故障 | 需修改 | 區分查無使用、篩選無結果與讀取故障。U 第 2、8 例 |
| S18.3 設計中／待核定 | 需修改 | 列出適用理由、影響與責任人。缺來源或適用時缺影響只可退回。U 第 5、12–14 例，S `a_change_that_does_not_apply…` |
| S18.3 前置未完成 | 需修改 | 核定後待生效，補證後再查核。舊待生效件缺評估須另立新版。U 第 5 例，S `named_impacts…` 及 F2 回歸 |
| S18.3 生效後更正 | 已符合版本留存，需修改過渡檢查 | 另立新版，保留歷史適用版。S `c_n01…`、`c_e01…` |

載入、空清單、失敗、權限、版本衝突、處理中、未知、退回、恢復與終態沿用 UX5-FOUNDATION 的 `StatePanel` 與既有命令恢復機制。

申報類型、保存期限、有效期與公司核定一律顯示 `TBD`。有效期由申請人填寫，系統沒有預設值。

## 收尾時另外修正的缺陷

| 觸發情境 | 修正前 | 修正後 |
| --- | --- | --- |
| 活動、送件判斷、變更來源等成組欄位只填一半 | 該組被靜默丟掉，其餘照常送出並顯示成功。以 `a19099e5` 的產品碼執行 U 第 6 例可重現：講者資料遺失 | 不送出，指出缺哪一項，已填內容保留 |
| 活動現場的使用沒有場次與講者 | 仍可確認使用 | 409 `COMPLIANCE_ACTIVITY_EVIDENCE_MISSING`，畫面說明原因 |
| 未填有效期的草稿 | 畫面可以送審 | 不提供送審，說明須另立新版 |
| 退回時沒有指出具體問題 | 可以送出 | 至少一項具體問題才能送出 |

## 缺口的前後對照

[DEV-17 的重現程式](ux5-subflow-behavior.md#缺口重現程式)在 `a09d2b27`（法遵模組與契約和 `origin/dev@78ecd95b` 相同）是 10 例失敗、1 例通過，通過的是 DEV-18 已修的附件重複使用。

同一程式在候選是 6 例失敗、5 例通過。**這 6 例不代表缺口仍在**，而是程式本身不適用：

- G1、G2、G3、G6、G7 使用當時的示意欄位名稱，與正式契約不同。
- G9 引用的共用測試資料現在已預設帶過渡規則。

這 6 項改由上表的正式案例驗證：G1、G2、G3、G7 看 `a_pool_result…` 等條件案例，G6 看 `each_channel_answers…`，G9 看 `c_e01…`，都在 S。

## 本輪修復與驗證

| 觸發情境或驗收鍵 | 依據與修改位置 | 重現與結果 | 仍待查核 |
| --- | --- | --- | --- |
| #604 原始回應夾帶私有狀態 | `usage_review.published_state`、`service.py`、`postgres_repository.py`、`test_ux5_postgres_recovery.py` | [PG 16](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937323394/job/160579742791) 與 [PG 18](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937323394/job/160579742824) 在 `bc065e36` 的 `test_postgres_cross_process_original_receipts:401` 把 `usage_deviations` 併回公開回應。`ed035ad3` 改核公開投影，另查私有撤回案件及待撤位置 | 新版跨程序須 hosted 重驗 |
| #604 人工核驗時間截秒 | U `afterObservation`、`usage_review.verify_manually` | [舊版 U 第 1 例第 195 行](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937323394/job/160579742568) 早於最後曝光。`5ec12b16` 等到下一整秒，保留提早核驗被拒案例。U 在 `94e2db2d` 通過 | Chrome 待驗 |
| 未載明期間仍能直接送審 | `service._submit`、`_decide`、`_use`、`usage_review.confirm_use`，S `undated_draft…`、`approval_includes…` | `bc065e36` 僅畫面擋送審。`93bf6aac` 起無日期只可存草稿，補正須新版。v4 正向測資問題見下 | 不替公司指定期限 |
| 同一來源錯標實績、重查失去證據後仍可確認 | `service.claim_gaps`、`usage_review.content_status`，S `same_revision_cannot…`、`unverified_recheck…` | 前輪 `770eeef0` 至 `f99e947b` 的兩例由失敗轉為通過，當次結果見原卡進度。保留歷史相符快照 | 只驗合成來源 |
| 兩件素材使用同一版位，無原要求編號的停止結果誤算已撤 | `channel.SyntheticChannel.declare/takedown_result`、U 第 1 例、S `stop_receipt_belongs…` | `53a4421a` 跑新案例誤回 stopped，退出 1。`0bd7f750` 拒絕未綁定回執，具名回執只停止指定要求，另案仍 unknown，1 過，退出 0 | 未接真通路 |
| 活動分攤回應不符封閉 schema | `handoffs.enrich_review`、`api/build_contracts.py`、`api/openapi.yaml`、S `activity_allocation…` | `0bd7f750` 用新斷言驗 GET，額外欄位 expense 被拒，退出 1。套用 `b7723a33` 提案至本卡新增的 `ComplianceReviewedUse`，`94e2db2d` 1 過，退出 0。未帶支出的歷史回應仍有效，費用與事故讀回不改原命令收據 | UC-15、UC-21 均由合成通路提供 |
| 缺獨立的實際使用入口 | `screens/compliance.tsx`、`Materials.Selected`、`Usage`、U 第 8 例 | `94e2db2d` 跑新案例找不到入口，退出 1。`a67b5614` 1 過，退出 0。切換後素材和未送出位置保留，零寫入 | 真實版面待驗 |
| `operational_acceptance_sha` | 依原卡合併後重驗 | 未登錄 | 須以實際 merge SHA 重跑 |
| `ux_v5_acceptance_report` | 本文提供測試映射 | 未登錄 | 待同版驗收報告及 PR 證據 |

## #621 續修與回歸

前一版為 `fffecd6f07359afbcadc19900c6e2c2f67e04c2e`。[CI 51967339336](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51967339336) 共有五項成功、一項失敗。以下區分 PR 分支與 CI 測試合併版，兩者均未取得合併後驗收。

| 觸發情境 | 程式與契約 | 重現及修正後結果 | 範圍與限制 |
| --- | --- | --- | --- |
| UX4 共用送審缺有效期間 | `qa/test_ux_v4_compliance.py:draft`、`tests/e2e/ux4_uat/windows/manual_scenarios.py:91–96`、`service._submit` | [測試合併版 0f69d163](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51967339336/job/160674022822) 有 31 過、11 個初始化錯誤、77 個子測試過。下方第一個 Python 命令在 `fffecd6f` 有 13 過、3 敗、1 個初始化錯誤、39 未選，退出 1。三個送審均回 409 `COMPLIANCE_APPROVAL_UNDECLARED` | [前輪隔離副本](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/621) 只補一行起迄，UX4 UAT 與合規 QA 共 55 過、77 個子測試過，退出 0。仍待原卡納入該檔。原檔與產品拒絕條件均保留 |
| 通路改文後清單和明細仍稱可用，空統計誤稱無證據 | U 第 2 例，`Materials.tsx` 的 `queueApproval`、`approvalSummary`、`MaterialDetail`。以 `ComplianceService.material_view` 的 `allowed_actions` 和核准期間為準 | 在 `fffecd6f` 套用新斷言，看到「可用 v1」「目前可用版 v1」「尚無使用證據」，1 敗，退出 1。`a3649a0547afec8a7644679313d3fc501ccbe46a` 1 過，退出 0。改文後、讀取故障及恢復後均無誤標，使用只寫一次 | 清單只有核准版與期間。僅有使用權且在期內的明細顯示可用 |
| 同意識別碼包含空格，或回應替換講者、同意人、附件 | U 第 10 例，`Materials.readActivity`、`MaterialDetail`、`api.sameActivity`、`forms.sameEvidence`，沿用 `ComplianceActivity`、`ComplianceEvidence` | `a3649a05` 將兩個識別碼拆成三筆，退出 1。`9cc936363fb04f7bc941e50c10d110cedb04eae8` 逐行去重正確，但講者資格被替換仍顯示成功，退出 1。`12b8de1b` 1 過，退出 0。三種錯置均查原鍵，三場活動共三筆寫入，讀回原講者與兩位同意者 | 僅改測試傳輸回應，正式 App、HTTP、命令與原收據查詢照常執行。這一輪未改 API、資料庫或核定政策 |

前一版的 [UX5 工作](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51967339336/job/160674022897) 直接取 `fffecd6f`，Python 1,185 過、Node 3,582 過，包含 1440×900 Chrome 的 S18.1 內稽、S18.2 未知與恢復、S18.3 政策。另有 [S18.3 三寬收據](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51967339336/artifacts/17919812651)。[PG16 工作](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51967339336/job/160674022877) 使用 `0f69d1632c8cc1458069dfa433e4bb0aaa712b85`，通過跨程序原收據及交易回歸。新版的 CI 與實際 checkout SHA 另見 #621。

下列兩個 Node 命令分別驗止用與活動回應。重現舊行為時，在匯出的舊版只替換 U 測試檔。Python 命令使用匯出目錄，第一個命令預期重現失敗，第二個檢查單行提案及既有未填期間拒絕流程。

```bash
node --test --test-name-pattern="a rewritten page" apps/admin/tests/compliance-usage.test.mjs
node --test --test-name-pattern="同意聯絡識別碼" apps/admin/tests/compliance-usage.test.mjs
fixture=$(mktemp -d)
git archive fffecd6f07359afbcadc19900c6e2c2f67e04c2e | tar -x -C "$fixture"
(
  cd "$fixture" || exit 1
  export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
  python3 -m pytest -q -rs -p no:cacheprovider --tb=short qa/test_ux_v4_compliance.py tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_refs tests/modules/compliance/test_ux5_subflow_behavior.py -k 'test_refs or test_ux_v4_compliance or undated_draft or approval_includes or an_expired_approval'
  patch --batch -p1 < database/proposals/ux-v5/compliance/positive-fixtures.patch || exit 1
  python3 -m pytest -q -rs -p no:cacheprovider --tb=short qa/test_ux_v4_compliance.py tests/e2e/ux4_uat tests/modules/compliance -k 'not postgres or test_ux5_postgres_recovery or test_ux5_compliance_migration'
)
```

## S18.2 同場次同意識別碼與 UX4 共用測資

| 觸發情境 | 原始碼與修正邊界 | 舊版重現與修正版結果 | 驗證範圍 |
| --- | --- | --- | --- |
| 同一場次送出 `"contact A"` 和 `" contact A "` | `ComplianceActivity.consent_refs` 的 `uniqueItems` 檢查發生在 `service.command_payload` 去除首尾空白之前。`ComplianceService._activity` 現在也檢查實際要保存的識別碼。沿用 422 `COMPLIANCE_INVALID_REQUEST`。未更動 API、事件、前端或資料表 | `7f356b118ab2e9df5f73f5385154158f1711ece9` 的正式 POST 回 201。GET 有兩筆同意，來源統計一人，`$.uses[0].activity.consent_refs` 違反契約。新案例套在舊版有 1 敗，退出 1。`10e1946b` 有 1 過，退出 0。拒絕時沒有通路查詢、成功稽核、收據或 outbox。第二筆改成 `" contactA "` 後可沿用原版次及附件，讀回兩人並查得原收據 | 下列合規回歸 7 過、37 未選、退出 0。行程內 TestClient 與合成通路。PostgreSQL 另由同版 CI 執行 |
| UX4 多個案例在同一草稿送審失敗 | `qa/test_ux_v4_compliance.py:draft` 第 82 行後缺起迄，`manual_scenarios.py:91–96` 共用此處。保留 `_submit` 拒絕缺期的 409。[單行補丁](../../../database/proposals/ux-v5/compliance/positive-fixtures.patch) 限合成正向測資 | [7f356b11 的 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51972619107/job/160690749181) 有 11 個初始化錯誤。該版匯出副本只補起迄，172 過、77 個子測試過、6 略、30 未選，退出 0。命令和其他工作見 [#621](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/621) | [#620 的 9f524b58](https://github.com/ajoe734/longhao-advisory-ops-platform/commit/9f524b588cb674e93d78fbbc6bddaed096ae64c8) 只改此檔第 485–487 行的型錄展示案例。補丁在本卡、`dev@45780a12`、`codex/ux5-catalog@f3fb5462` 的檔案各自執行 `git apply --check` 均退出 0，待 Supervisor 協調原卡範圍 |

重現舊版時在匯出目錄只換入新版的 S 測試檔，保留舊版服務。以下兩個命令在 `10e1946b` 依序驗證單一缺陷及活動、有效期間、未載明期間的拒絕與恢復。

```bash
export PYTHONPATH=.:apps/api/src:qa PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/compliance/test_ux5_subflow_behavior.py -k 'consent_refs_stay_unique and memory'
python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/compliance/test_ux5_subflow_behavior.py -k 'not postgres and (consent_refs_stay_unique or an_event or activity_allocation or undated_draft or approval_includes or an_expired_approval)'
```

## S18.2 人工核驗與逐通路撤回

U 第 11 例操作 1440×900 繁中 App，由行程內 TestClient 走正式 HTTP 路由。行銷提出止用，查不到停止回執，由未參與止用的法遵人員核驗。測試只替換送回畫面的資料。命令、收據及重新讀取均經過原服務。

| 觸發情境 | `671ca2fc79531e6a8f537a130d9db52bfa2024a2` 重現 | `79d7af71` 修正與結果 |
| --- | --- | --- |
| 人工核驗成功回應的停止時間被換成最後曝光時間 | 畫面誤報已保存，缺少「查詢原筆」。單例失敗，退出 1 | `Usage.tsx` 的 `Target` 核對送出的 UTC 時間。接受 `usage_review.verify_manually` 將整秒的 `.000Z` 寫成 `Z`，不截去非零小數。錯置維持未知 |
| 查原命令的收據通路改成電子郵件，或最新 GET 把版位改成另一處 | 讓原回應遺失後分別執行，兩次都誤認原命令已核對。兩個探測各 1 敗，各退出 1 | `api.ts` 的 `sameUsageTarget` 同時比對目標編號、通路、位置與最後曝光時間。`Usage.findTarget` 用於提出、查詢及人工核驗，`retainsReview` 核對最新讀回。U 第 11 例三種錯置都未顯示已停止，第三次查原鍵恢復正確時間和附件。人工核驗僅送一次，聚合版號只增一，單例通過，退出 0 |
| UX4 草稿未帶有效起迄 | 原檔按上文第一個 Python 重現命令執行，13 過、3 敗、1 個初始化錯誤、41 未選，退出 1。三個 409 與 [CI 的 11 個初始化錯誤](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51980795961/job/160716548523) 同源 | 仍待 Supervisor 納入 `qa/test_ux_v4_compliance.py`。本卡及 `dev@cee8d164` 的該檔相同，[#620](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/620) 的 `098a9524` 仍僅改型錄展示案例。單行補丁在三者均可套用。隔離副本與同版 CI 分列於 #621 |

本次只修改管理端、U 測試與本文。沿用 `ComplianceUsageTarget`、`ComplianceTakedownReceipt` 和現有原鍵查詢，無 API、事件、資料庫或正式政策變更。舊版重現時，匯出 `671ca2fc`，只換入 `79d7af71` 的 U 測試。單獨驗後兩個情境時，把首次替換停止時間的 hook 改為 `checker.hooks.lose = url => url.endsWith("/takedown-verifications")`，驗最新讀回時再略去迴圈中的第一個情境。

下列命令在 `79d7af71` 均退出 0。管理端建置有既有的檔案大小警告。合規 Node 244 過、0 敗、1 略，S18.3 離線 42 過。Chrome 僅在代管或 Windows 驗收環境執行，JSDOM 不驗像素。

```bash
node --test --test-name-pattern="人工核驗的停止時間" apps/admin/tests/compliance-usage.test.mjs
npm run build --prefix apps/admin
node --test --test-concurrency=2 apps/admin/tests/compliance-usage.test.mjs tests/modules/compliance/ux5-*.test.mjs
PYTHONPATH=.:apps/api/src:qa PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/e2e/ux5_uat/test_compliance.py
```

## 待同版或外部驗證

| 項目 | 現況與需要的條件 |
| --- | --- |
| 1440×900 真實瀏覽器 | 本 VM 不啟動瀏覽器。U 最後一例使用建置後 App、Chrome、行程內 TestClient，核對內稽唯讀、止用回應遺失、原鍵恢復與制度權限。須在 hosted 或 Windows 驗收環境執行 |
| 多連線 PostgreSQL | 本機限離線檢查，跨程序回執及交易競爭須由同版 hosted CI 驗證。檢查點數字見上表，新候選依 #621 實際測試合併樹與工作日誌判定 |
| 轉 UC-21 事故及 UC-15 活動支出 | 已接獨立讀取入口，只有合成驗證，尚無正式來源。使用編號、租戶或來源碼不符會回 503，不能視為沒有支出 |
| 真實通路與申報 | 只有合成通路。接真實來源前，須先把讀取移出交易，見[持久化契約](../../../database/proposals/ux-v5/compliance/persistence-contract.md#接線前須處理) |
| v4 正向測資 | [單行補丁](../../../database/proposals/ux-v5/compliance/positive-fixtures.patch) 已套入共用草稿。初始化及期間負例需核對 #621 同版結果 |

待法遵核定的事項見[使用比對契約](../../../database/proposals/ux-v5/compliance/usage-review-contract.md#6-待核定)。止用、核驗與制度準備的角色對應目前只用於合成環境。

## 驗收項目

| 驗收 | 證據 | 狀態 |
| --- | --- | --- |
| 差異表 | 本文 | 已附 |
| 子流程走通、例外可操作 | S、P、U | 合成環境通過，部分項目如上 |
| 畫面欄位、條件與操作 | U | `fffecd6f` 已驗 Chrome。新版依 #621 同版紀錄判定 |
| 期限與層級不冒充法定值 | S `an_expired_approval…`，U 第 1、5 例 | 通過 |
| 每次使用有確切核准版本，異常可止用，同一適用版本 | S `a_n01…`、`b_n01…`、`c_n01…`、`withdrawing_lists…` | 通過 |
| 負向權限、結果未知與恢復 | U 第 1、2、5 例，S `stale_versions…` | 通過 |
| `operational_acceptance_sha` | 以實際合併版重驗三畫面，取得具名核定及必要外部使用證據後由原生入口登錄 | 未登錄 |
| `ux_v5_acceptance_report` | 三畫面、負向權限、結果未知與恢復、對應分項原件與同版實測報告 | 未登錄 |

## 本輪重現命令與證據

| 範圍 | 版本與結果 | 邊界 |
| --- | --- | --- |
| API 生成與驗證 | `94e2db2d50c1f90cabb7f5e15ddfd724e3cb8435` 在暫存目錄重跑產生器，與工作樹比對一致。契約驗證 292 操作、570 schema、75 事件、535 正例及 556 反例通過。SQL 語法 14 檔、文件檢查均退出 0 | 沒有新增 migration。SQL 語法檢查不驗交易 |
| v4 正向案例 | `53a4421acf00ac998f019d2047c5255ef4b1e777` 原檔 10 過、3 敗，退出 1。第 144、238、262 行均在送審收到 409 `COMPLIANCE_APPROVAL_UNDECLARED` | `94e2db2d` 的隔離副本只加測試日期，9 過、4 略。加上 `qa` 匯入路徑重跑略過的 Catalog 與 Member 案例，4 過。兩次均退出 0，未改工作樹 QA 原檔 |
| S18.1 至 S18.3 管理端 | `a67b5614b8a7677ac3c3b5a0fc6ebef2e68d707d` 建置成功，Node 242 過，Chrome 1 略，退出 0 | App 案例使用真實組裝的 API 與行程內傳輸。JSDOM 不驗像素 |
| S18.3 原有角色切換 | `a67b5614` 離線測試 41 過、1 敗，退出 1。`test_real_app_policy_disclosure_and_role_switch` 第二個導覽按鈕無法展開制度版本。`166456a3` 將實際使用入口接在既有按鈕之後，重跑 42 過，退出 0 | 採用既有 UAT 斷言，離線樣本不授予瀏覽器驗收 |
| #621 止用顯示與活動回執 | `12b8de1ba9fc42cbbc4fdc7bd41f8c48152e9c10` 匯出目錄建置成功。以下 Node 合規回歸 243 過、0 敗、1 略，退出 0。含 U 前 10 例 | Chrome 限 hosted 或 Windows，這次本機略過。建置有既有的 JS 檔案大小警告 |

以下在本 VM 不啟動服務。舊版重現時，將對應新增的測試套在舊版產品碼，保留舊版的契約、正式路由與儲存行為。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance/test_ux5_subflow_behavior.py -k 'stop_receipt_belongs or activity_allocation' --tb=short
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance -k 'not postgres or test_ux5_postgres_recovery or test_ux5_compliance_migration' --tb=short
python3 -m pytest -q -rs -p no:cacheprovider tests/e2e/ux5_uat/test_compliance.py --tb=short
python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_compliance.py --tb=short
fixture=$(mktemp -d)
mkdir "$fixture/qa"
cp qa/test_ux_v4_compliance.py "$fixture/qa/"
patch --quiet -d "$fixture" -p1 < database/proposals/ux-v5/compliance/positive-fixtures.patch
PYTHONPATH="$PYTHONPATH:qa" python3 -m pytest -q -rs -p no:cacheprovider "$fixture/qa/test_ux_v4_compliance.py" --tb=short
npm run build --prefix apps/admin
node --test --test-name-pattern="直接進入實際使用" apps/admin/tests/compliance-usage.test.mjs
node --test --test-concurrency=2 apps/admin/tests/compliance-usage.test.mjs tests/modules/compliance/ux5-*.test.mjs
```

## 授權環境完整重跑

先啟用已安裝 `requirements-dev.txt` 的 Python 環境。Node 案例會讀 `apps/admin/dist`，**修改畫面後必須先建置**。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 api/build_contracts.py && git diff --exit-code -- api events mocks
python3 scripts/validate_contracts.py && python3 scripts/validate_docs.py && python3 scripts/validate_sql.py
npm run build --prefix apps/admin
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance
python3 -m pytest -q -rs -p no:cacheprovider qa
python3 -m pytest -q -rs -p no:cacheprovider tests/e2e/ux5_uat tests/e2e/ux4_uat
node --test --test-concurrency=2 apps/admin/tests/*.test.mjs tests/modules/compliance/ux5-*.test.mjs
```

## #604 交接前的歷史結果

兩個實測版本都匯出到獨立目錄執行。`91f7a75b` 是 `8cf28a94` 併入 `origin/dev@2e94ae10`，法遵產品碼相同。最終候選再併入只改 people 的 `bbf3943e`，之後只改本文，沒有重跑下表。

| 檢查 | 版本 | 通過 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: |
| compliance Python 全套 | `8cf28a94` | 139 | 1 | 7 |
| qa 全套 | `8cf28a94` | 395 | 0 | 1 |
| 子流程、使用比對 HTTP、前置規則與相關 qa 共 7 檔 | `91f7a75b` | 118 | 0 | 0 |
| 管理端與 compliance Node | `91f7a75b` | 453 | 0 | 7 |

- 失敗的 1 例是 `two_processes_on_one_case…`，訊息為 `did not observe two blocked PostgreSQL backends`。用暫時副本只把等待上限由 60 秒放寬到 420 秒就通過（費時 200 秒），其餘斷言不變。因此判斷是本機負載造成啟動逾時，仍須以 hosted CI 為準。
- compliance 略過的 7 例都是限 hosted 的多連線 PostgreSQL 案例。Node 略過的 7 例需要 hosted Chrome。
- qa 略過的 1 例需要 git 歷史，已在工作樹補跑通過。
- `tests/e2e/ux5_uat` 只跑了 S18.3 與 CI 登錄檢查兩檔：90 例通過、1 例失敗。失敗原因是新增的 PostgreSQL 測試檔未登錄，併入已登錄的檔案後，該檢查已通過。其餘 UAT 由 hosted CI 執行。

候選完整 SHA 與同版 hosted CI 記在任務交接，避免補記結果時改變候選。
