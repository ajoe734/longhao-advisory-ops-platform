# UX5-AUDIT｜UX4-AUDIT 差異、PR #617 與 #603 退修及驗收證據

接回 [UX5-AUDIT 工作包](../../../project/ux-v5-workpackets/UX5-AUDIT.md)，設計基準 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/`（`UC_20.txt`、`S20_1.txt`、`S20_2.txt`、`S20_3.txt`）。對照基準為已合併的 `UX4-AUDIT`（`#62`）與 `UX5-AUDIT-DEV` 至 `DEV-21`（含 [ux5-subflow-behavior.md](ux5-subflow-behavior.md) 列出的 G1–G12 產品缺口）。

## PR #617 第六次交審，Antigravity2 對 d5180921 的三項退修

退修時共同基底 `63967ad1e6b3ffa1c912bcd569de1517384bf50f`。修前候選 `d5180921aaee2c8614d0ec83b9b5718f57bdb18a`，重現測試 `471fece2a9bdc72e90fabc016657edd3fcb75e46`。產品與測試至 `eaebc46d82e30bdcc6da4f14b0759412c94346dd`，最後一筆只更新本文件，完整候選由原卡 handoff 記錄。以 `git diff --name-only d5180921..eaebc46d` 列出九個程式、契約與測試檔。§1 的 B-E01、C2–3、C-E01 維持需修改，等待同候選獨審及實機驗收。

| 觸發情境 | 原因、變更與權限邊界 | 重現與修後證據 | 待驗 |
| --- | --- | --- | --- |
| P1 缺原件底稿無樣本，改善後無法結案 | `apps/api/src/modules/audit/evidence.py` 的 `_recheck_scope` 與 `_Recheck.matches` 在底稿明載缺件且樣本清單為空時，以已核定的主體類型及 UUID 比對。沒有原動作可比，僅接受原主體於最新提交後至複查時的非讀取事件。沿用租戶、分類、封存排除及授權檢查。 | `test_independent_write_candidates[gap]` 原為 422，修後 200，正式報告 201。原底稿、缺件與封存包不變。提交前、封存原件、本人、跨租戶、無權受限、讀取、他主體均 422，`refused` 比對含版本與缺失的計畫、回執、稽核與 outbox 零變動。 | 此範圍為本次實作選擇，正式抽樣、風險、期限與申報政策仍 TBD。 |
| P2-1 複查員本人寫入可自證 | `_Recheck.matches` 以驗證主體比對 M14 actor_id，讀寫皆排除本人，UUID 字母大小寫不影響。讀取仍限可識別的他人同動作。 | `[write]` 本人寫入原回 200，修後 422 零變動。他人寫入仍可結案出報告。`apps/admin/src/features/audit/Plan.tsx` 的 SubjectPicker 同步過濾，`api.ts` 提示及 422 白名單同步。 | 合成 M14 帳本，未接正式來源。 |
| P2-2 已授權的非主管複查員查不到受限新事件 | `api/build_contracts.py`、`api/openapi.yaml` 對既有 GET `/audit/plans/{plan_id}/source-events` 增選填 UUID `recheck_finding_id`。模組 `http.py` → `service.list_sources` 與結案共用 `_review_target`，`evidence.page` 再核計畫授權及相同複查條件，只回同主體受限候選的 AuditScopedSourceList。一般 /events 遮罩、未帶參數的核定截止時間、資料表及事件契約不變。 | `[restricted]` 修前只回核定時舊事件，修後由指派複查員取得新 UUID 並結案。未授權與已結案 409，主查 403，排除本人及他主體。S20.3 獨立按鈕只在核准時呈現，核對查詢與送出 ID。 | 本例用同主體新增的受限寫入。尚待實機及正式來源授權驗收。 |
| C-E01 僅附件、缺控制期間 | 查詢沿用結案的期間檢查。`AuditRemediationSubmission` 允許省略起迄日，修為缺值回 409，畫面提示退回補正。 | `test_valid_asset_alone_does_not_replace_operating_details` 在 39e06ce2 加 311e5094 測試，原為 KeyError，修後驗證 AUDIT_OPERATING_PROOF_REQUIRED。 | 須由受查單位補正再提交。 |
| operational_acceptance_sha | 缺 | 待同候選 CI、獨審、合併與營運驗收。 | PG16 重啟重讀及 RLS 走 hosted CI。無 migration 變更。 |
| ux_v5_acceptance_report | 缺 | 本機 jsdom 為 1440×900 繁中合成 HTTP 回應，Python TestClient 使用正式路由、合成身分及測試帳本。 | VM 禁啟伺服器、瀏覽器與 Compose，待 S20.1–3 實機、權限拒絕及未知結果恢復。舊 ux4_audit 瀏覽器案例送核缺五欄待 Supervisor 協調範圍。 |

### 本輪命令與結果

使用工作樹根目錄、共用 .venv 的 Python 3.12.3、Node v22.23.5，`export PYTHONPATH=.:apps/api/src T=tests/modules/audit`。

- `python -m pytest -q --tb=short $T/test_ux5_workpaper_response.py -k independent_write_candidates` 修前 3 fail，exit 1。3207f2b1 以 `-k 'independent_write_candidates and not restricted'` 2 pass，dd4d5147 以 `-k 'independent_write_candidates and restricted'` 1 pass，皆 exit 0。相同檔案以 `-k valid_asset_alone` 修前 1 fail，exit 1。
- `node --test --test-name-pattern='S20.3 selects' apps/admin/tests/audit-ux5.test.mjs` 修前 1 pass、3 fail，exit 1，39e06ce2 修後 4 pass，exit 0。該版 `node --test --test-concurrency=2 apps/admin/tests/{audit-ux5,foundation}.test.mjs tests/modules/audit/*.test.mjs tests/e2e/ux5_uat/audit-reload-races.test.mjs` 391 pass、1 hosted Chrome skip。eaebc46d 重跑 `node --test apps/admin/tests/audit-ux5.test.mjs` 16 pass，`npm run build --prefix apps/admin` 通過，Vite 提醒 chunk 超過 500 kB，皆 exit 0。

- 39e06ce2 執行 `python -m pytest -q -rs --tb=short $T/test_ux5_workpaper_response.py $T/test_ux5_audit_migration.py $T/test_ux5_persistence_recovery.py qa/test_ux_v{4,5}_audit.py`，46 pass、4 hosted PG16 skip、2 deprecation warnings，exit 0。含離線遷移及來源修訂後封存原件讀回。補正缺期間後 9b9e6e47 執行 `python -m pytest -q --tb=short $T/test_ux5_workpaper_response.py -k 'valid_asset_alone or independent_write_candidates or test_read_sample or test_recheck_window'`，10 pass、8 deselected、2 deprecation warnings，exit 0。
- 39e06ce2 的契約版本執行 `for c in validate_contracts check_contract_generator_parity validate_docs validate_sql; do python scripts/$c.py; done` 各 exit 0。295 operations、555 schemas、74 events、537 正向、553 負向、244 驗收案例追溯、14 SQL 檔 2819 statements。後續只補期間缺值處理及測試，契約未再修改。

### 同步 dev 後交審

`4bc506caf27a4fbec2cba89981346e3aed376688` 推送後 PR 與 #620 衝突，無執行中 CI，尚未 handoff。正常合併 dev `e72cfeef5146d271e76280a784ae54355ba84c32` 至 `2eabe70b28b1455e6b471c6e1eb8227e5c7f1193`。唯一衝突在 `apps/api/src/longhao_platform/synthetic_projections.py` 檔尾，保留 SyntheticM14AuditSource 與目錄模組投影，兩側 API 契約自動合併。相對新基底共 47 檔，最終僅再更新本文件。

以下均於 2eabe70b 重跑，exit 0。未重新執行的項目以上方各版本為準。

- `python -m pytest -q --tb=short $T/test_ux5_workpaper_response.py qa/test_ux_v5_audit.py -k 'valid_asset_alone or independent_write_candidates or test_read_sample or test_recheck_window or g12_unmodified_assembly'` 11 pass、13 deselected。
- `python -m pytest -q --tb=short qa/test_ux_v5_catalog.py -k composed_catalog_relay` 1 pass、12 deselected。兩組各有 2 deprecation warnings。
- `node --test apps/admin/tests/audit-ux5.test.mjs` 16 pass。`npm run build --prefix apps/admin` 通過，仍有 chunk 大小提醒。
- `for c in validate_contracts check_contract_generator_parity validate_docs; do python scripts/$c.py; done` 通過，295 operations、555 schemas、74 events。無新增 migration。

## PR #617 第五次交審，修正封存原件測試的讀取事件預期

共同基底 `63967ad1e6b3ffa1c912bcd569de1517384bf50f`。前候選 `177e7cd3a803732820ba32829c315c8b2c411c11` 的 [CI 51980404972](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51980404972/job/160715321008) 使用合併測試 checkout `c780879270dbab3888f14f37498eeaa0ac10fe91`。PG16 稽核組 80 pass、1 fail、0 skip，exit 1。該次 AUDIT_PG_RECEIPT 的重啟交易與強制 RLS 均通過，不能代替新候選驗證。

| 項目 | 依據與修正 | 重現與驗證 | 待驗 |
| --- | --- | --- | --- |
| 來源修訂後比對封存原件 | test_ux5_persistence_recovery 的子程序透過 restart_source 和 write_plan 封存拒絕的寫入與成功的讀取。test_ux5_audit_migration.py 的 check_archived_originals 仍用兩筆寫入比對，CI 第 264 行失敗。重啟改用相同來源，CAPTURE_ORDER 獨立指定兩筆原件及順序，保留全文、版本、雜湊、回放及回滾檢查。 | 新增 test_restart_originals_after_provider_revision，用合成 M14、測試政策和記憶體儲存，經正式 HTTP 建案、封存、修改來源再調閱。修前只有 action 不符，實為 m14.get_evidence_export，預期 m14.synthetic。修後兩筆均符合。 | 正式 0007、PostgresRepository、多連線及物件讀回待 hosted 重跑。未更動產品、契約或 migration。 |
| UC-20-C 步驟 2–3、C-E01 | 沿用下節 Claude2 對 d9119c93 的讀取樣本退修紀錄。 | 本輪只修測試，維持需修改，待同 SHA 獨審。 | 舊 ux4_audit 瀏覽器案例漏送核五欄待 Supervisor 協調，核定政策仍 TBD。 |
| operational_acceptance_sha | 缺 | 待同候選 CI、審查、合併與營運驗收。 | 不以舊 CI 或本機測試回填。 |
| ux_v5_acceptance_report | 缺 | 本輪未執行瀏覽器。 | VM 限制，待 S20.1–3 1440×900 繁中實機、權限拒絕及未知結果恢復。 |

沿用下文 PATH、PYTHONPATH、T，Python 3.12.3。初次探測在 bootstrap 後才注入政策，409 不計重現。改為初始化前注入後取得以下結果。最終候選僅再更新本文件，SHA 見同卡 handoff。

- `388ab3c81d82fc095b1280ae87e4fda4821f78e4` 執行 `python -m pytest -q --tb=short $T/test_ux5_audit_migration.py -k restart_originals`（提交前同內容），1 fail、15 deselected，exit 1。
- `b5c90ee771d4edcfe10b2641b3923555b604a1d6` 執行 `python -m pytest -q -rs --tb=short $T/test_ux5_audit_migration.py $T/test_ux5_persistence_recovery.py $T/test_ux5_population_schema.py`，19 pass、5 hosted skip、2 deprecation warnings，exit 0。

## PR #617 第四次交審，Claude2 對 d9119c93 的讀取樣本退修

沿用上輪 dev 共同基底 `63967ad1e6b3ffa1c912bcd569de1517384bf50f`。前輪 `c0e2004c81453c4521111f91f92abc1aae7078d8` 的一次性主體問題，在 `d9119c939a3f21700f24aedba4786575ca6cac37` 仍影響讀取樣本。測試先行版本 `eb9ecb3669af1323537cf0e0513db6590ef47ba7` 沿用 d9119c93 全部產品碼，修正版本 `ce7e8adec36832be2aa9af83f629481d382eba95`，補強測試版本 `51cbc1f365a7573cdfddef8191b2b5947403735e`。另於 `50b8680a210ddef6e5856f67a14bf85baf50ac89` 補齊測試的寫入底稿。最後僅更新本文件，完整候選見同卡 handoff。可用 `git diff --name-only d9119c93..50b8680a` 查核六個程式與測試檔。

| 退修／驗收 | 依據與修正 | 重現與回歸 | 尚待確認 |
| --- | --- | --- | --- |
| P1 讀取樣本無法結案（C2–3、C-E01） | POST review 的 `service._review` 驗證指派人，`evidence.recheck → _rows → _Recheck.matches` 逐一比對底稿連結的樣本。原先先排除全部讀取，導致同動作沒有候選。讀取樣本限相同類型、相同動作、M14 actor_id 可辨識且與已驗證複查員不同。actor_id 可為 null，此時無從確認獨立性，拒絕採用。寫入樣本仍排除讀取。 | `test_read_sample` 用正式 TestClient 建立及讀取證據匯出，內建 M14 合成帳本補 failed，封存三筆，缺失底稿只連 GET。修前兩筆他人 GET 結案回 422。修後原主體及新主體一起結案回 200，報告 201。本人、身分缺失、異動作、提交前、跨租戶、受限、寫入均拒絕，`refused` 比對計畫含版本與缺失、outbox、回執。 | 保留最新提交後至複查時點、租戶及調閱權。新主體限雙方 internal 且同動作，不延伸受限授權。新增來源動詞須檢視讀取分類。 |
| S20.3 | `Plan.tsx` 的 `SubjectPicker` 依 `plan.reviewer_id` 及 `AuditEventRow.actor_id` 篩選，`api.ts` 的 `recheckHint` 同時供畫面說明及 422 白名單使用。 | 修前 jsdom 僅列出不適用的寫入，漏兩筆合格讀取。修後比對可選 ID，模擬手填被拒，核對提示及修正後 POST 的 ID。 | jsdom 為 1440×900 合成環境，HTTP 回應為替身。 |
| PG 與契約 | `test_ux5_persistence_recovery.py` 的 `restart_source` 產生讀寫混合母體，核對正式 select。`test_postgres_restart_and_transactions` 檢查拒絕無變更、雙快照、重啟讀回及出報告。 | 沿用 0007 與私有複查快照，無 API、事件或 migration 變更。 | PG16、RLS、重啟、並行與回放待 hosted 同候選實跑。 |
| operational_acceptance_sha | 缺 | 待同候選獨審、CI、合併、營運驗收。 | C2–3、C-E01 仍列需修改，政策 TBD。 |
| ux_v5_acceptance_report | 缺 | 待 S20.1–3 繁中實機、負向權限、未知結果與恢復證據。 | VM 禁止啟動服務。舊 ux4_audit 瀏覽器測試漏送核五欄，仍待 Supervisor 協調 scope。 |

### 本輪命令、版本及退出碼

沿用下方 PATH、PYTHONPATH、T 設定。未啟動外部服務。以下為分組驗證，未重跑完整 Python 套件。

- eb9ecb36 執行 `python -m pytest -q --tb=short $T/test_ux5_workpaper_response.py -k read_sample`，1 fail，exit 1。對 d9119c93 加同一批選單測試執行 `node --test --test-name-pattern='S20.3 selects' apps/admin/tests/audit-ux5.test.mjs`，TAP 1 fail、1 pass，當時管線只取得 tail 的 exit 0。ce7e8ade 修後 2 pass，exit 0。
- ce7e8ade 執行 `python -m pytest -q --tb=short $T/test_ux5_workpaper_response.py -k 'read_sample or recheck_window'`，5 pass、1 fail，exit 1。51cbc1f3 執行 `python -m pytest -q -rs --tb=short $T/test_ux5_workpaper_response.py::test_read_sample qa/test_ux_v5_audit.py tests/e2e/ux5_uat/test_audit.py`，42 pass、1 fail，exit 1。兩次均已結案，唯一失敗是 test_read_sample 的正式報告回 409。三筆封存樣本中的兩筆寫入尚無底稿，未滿足 `service._report_ready`。50b8680a 僅補獨立寫入底稿和對應版本，再跑上述六例，6 pass，exit 0。未重跑 43 例組合。
- ce7e8ade 執行 `python -c 'from tests.modules.audit.test_ux5_persistence_recovery import restart_source; restart_source()'` 及 `python -m pytest -q -rs --tb=short $T/test_ux5_persistence_recovery.py $T/test_ux5_population_lock.py $T/test_ux5_snapshot_access.py`，107 pass、3 hosted PG skip，均 exit 0。
- ce7e8ade 執行 `npm run build --prefix apps/admin`，exit 0，Vite 提醒 chunk 超過 500 kB。51cbc1f3 執行 `node --test --test-concurrency=2 apps/admin/tests/{audit-ux5,foundation}.test.mjs tests/modules/audit/*.test.mjs tests/e2e/ux5_uat/audit-reload-races.test.mjs`，389 pass、1 hosted Chrome skip，exit 0。
- 50b8680a 執行 `python scripts/validate_contracts.py && python scripts/check_contract_generator_parity.py`，exit 0，295 operations、555 schemas、74 events。

## PR #617 第三次交審，Claude2 對 c0e2004 的退修

修前候選 `c0e2004c81453c4521111f91f92abc1aae7078d8`，dev 共同基底 `63967ad1e6b3ffa1c912bcd569de1517384bf50f`。本輪產品及測試版本 `478fcb402db939c174a48773027551cceee38769`，最後只更新本文件。完整候選見同卡 handoff 及 [PR #617](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/617)。以 `git diff --name-only c0e2004..478fcb40` 列出程式及測試變更。下表取代前輪 C2–3、C-E01 的時間與主體規則，差異表仍列需修改，待獨審及實機驗收。

| 退修／驗收 | 來源與修正邊界 | 修前 → 修後 | 待驗 |
| --- | --- | --- | --- |
| P1 期間早於提交日結束便無法結案 | `service._remediate` 按 UTC 驗證缺失建立日 ≤ 起日 ≤ 迄日 ≤ 提交日，缺件仍可待補。舊資料在 `evidence.recheck` 複驗。新事件須晚於最新提交且不晚於複查時點。 | c0e2004 加 7000e50f 測試，D2–8 運作、D9 提交、D9.5 事件、D10 複查回 422，過早及未來期間卻可提交。c650bdbb 三例通過，結案後可提交正式報告。原樣本及其來源、D5、提交同刻、未來事件均拒絕。 | 實際最短運作期間、抽樣方法、風險分級、期限與申報日程均 TBD。 |
| P2 一次性主體無新樣本，讀取可充當新事件 | `evidence._Recheck.matches` 只用該缺失底稿連結的樣本。保留原主體，其他主體限雙方 internal 且 aggregate_type 和 action 皆相同。查詢仍以指定複查員身分，保留租戶、分類、調閱、核定範圍摘要及分頁檢核。原主體的受限授權不延伸至新主體。 | c0e2004 同動作新案件回 422、讀取可結案。cce35f2b 五例全過。以正式 HTTP 建立第二筆 control_exception。合成帳本注入 M14 `get_accounting_export`、`get_revenue_run`、`list_accounting_exports` 動作，均拒絕。跨租戶、遮罩、異類型、新主體異動作也遭拒。拒絕前後比較版本、缺失、outbox 與回執。 | 未連實際財會系統。依現行 M14 動作名稱排除 get/list 等讀取，新來源動詞需核對。控制成效仍由獨立複查員判斷。 |
| S20.3 表單與選單 | `Workbench.AssignmentPanel` 說明期間。 `Plan.SubjectPicker` 比對提交與頁面 as_of 至微秒，排除讀取、原樣本、遮罩和不符條件的新主體。 `api.unpack` 僅轉達兩則固定 422 提示。 | 新增 jsdom 案例在舊介面 2 fail，aabd80fd 13 pass。再補 422 錯誤回復，修前 AssignmentPanel 1 fail，478fcb40 13 pass。驗證修正重送及選單送出 M14 事件 UUID。 | 1440×900 合成資料，實機待驗。 |
| PG 重讀及相容性 | `test_postgres_restart_and_transactions` 增加跨日、新主體、拒絕無寫入、另一程序重讀與快照主體核對。HTTP、事件及資料型別不變，沿用 0007 及既有私有複查快照。 | 無新增 migration。正式 schema 的 hosted 測試在本機跳過。 | 需同 SHA PG16、RLS、重啟及並行回放。 |
| operational_acceptance_sha | 缺 | 待同候選獨審、CI、合併與營運驗收。 | 不自行寫入。 |
| ux_v5_acceptance_report | 缺 | 待繁中實機、負向權限、結果未知與恢復原件。 | VM 禁止瀏覽器伺服器。舊 `tests/e2e/ux4_audit/audit-browser.spec.mjs:115–123` 漏送核五欄，待 Supervisor 協調 scope。 |

### 本輪驗證

沿用下節環境變數、四組 pytest 分檔及 Node、build、契約命令。第 2 組直接併入 `tests/e2e/ux5_uat/{test_audit,test_runner}.py`。測試用 TestClient，僅調整 audit 的時鐘並使用合成帳本，未啟動產品服務。

- `python -m pytest -q --tb=short $T/test_ux5_workpaper_response.py -k recheck_window` 在修前加測試為 5 fail，exit 1。c650bdbb 改用 `-k 'cross_day or early_period or future_end'` 為 3 pass，cce35f2b 全五例 pass，皆 exit 0。
- `node --test --test-name-pattern=AssignmentPanel apps/admin/tests/audit-ux5.test.mjs` 修前 exit 1，完整檔修後 exit 0。478fcb40 管理端建置 exit 0，Vite 提醒 chunk 超過 500 kB。
- 8b29f2ebe796da31fc49942daf03c55d8947c48c 啟動 Python 四組，後續只改管理端與本文件。依序 141 pass、48 pass / 1 skip、195 pass / 1 skip、30 pass / 5 skip，各 exit 0。合計 414 pass（含離線 UAT）、7 hosted PG16／RLS skip。
- 478fcb40 的 Node 完整回歸 388 pass、1 hosted Chrome skip，exit 0。validate_contracts、check_contract_generator_parity、validate_docs 各 exit 0，295 operations、555 schemas、74 events。未做外部整合驗收。

## PR #617 第二次交審，Claude2 退修追蹤

本輪以 `6b55f3cbb6f9c646316983dc982cdf6154f122c1` 為修前基準，dev 共同基底 `63967ad1e6b3ffa1c912bcd569de1517384bf50f`，程式及測試版本 `6d0c1ae123b4505bfd4f923da7155753bddeeb6e`。最後一筆提交只更新本驗收文件，完整候選 SHA 見同卡 handoff 及 [PR #617](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/617)。用 `git diff --name-only 6b55f3cb..6d0c1ae1` 列出本輪修改。§1 的 A 步驟 3、4 和 C 步驟 3、E01 依退修改回「需修改」，保留至獨審及實機驗收。

| 退修及驗收 | 來源與修正邊界 | 修前重現與修後證據 | 仍待確認 |
| --- | --- | --- | --- |
| P1-1 內建來源第二筆抽樣／封存 409 | `synthetic_projections.py` 的 `SyntheticM14AuditSource.audit_population_manifest` 以核定主體、期間及截止時間內可見清單的摘要作版本。保留 `_sample`、`lock_selection` 整份比對。 | 6b55f3cb 套入下列 builtin 測試，第二筆回 AUDIT_POPULATION_CHANGED，1 fail、1 pass。45ab2b03 同測試 2 pass，exit 0。只在合成帳本加失敗事件並配置 size=2。穿插 M14 讀取與無關控制命令，兩筆取樣、封存、完整底稿、報告成功。同範圍截止前新增事件仍回 409。 | 真實 M14 完整性聲明及正式抽樣政策待核定。 |
| P1-2 失效原樣本可結案，封存後無法獨立複查 | `service.py` 的 `_review` 與 `evidence.py` 的 `recheck` 由指定複查員在結案命令內依最新提交讀取 M14，保留租戶、主體、分頁及受限授權檢查。控制日期按 UTC 含首尾日，起日不得早於缺失建立日，迄日不得晚於複查日。事件須晚於最新改善提交，符合該期間及原底稿主體。 | ea28dd22 後端與 6b55f3cb 相同，新增 original_cannot_close 最小測試得 200 closed，exit 1。9c5f40b1 窄測 6 pass。原樣本、提交前事件、過早期間、其他主體、受限事件均拒絕，檢查原版本、缺失、outbox 未變。新事件可結案，原樣本及封存包不變。6d0c1ae1 底稿套件 14 pass，另驗私有快照摘要、擷取者與責任單位不可見原件及識別碼。 | 控制有效性由獨立人員判斷。最短運作期、風險等級、期限、申報日程均 TBD。 |
| P1-2 畫面及保存 | S20.3 `Plan.tsx` 以授權事件查詢或手填帶入，`api.ts` 比對重播回執。HTTP 欄位和事件形狀不變，結案的 `recheck_sample_ids` 改收新 M14 事件 UUID，舊版送封存樣本 UUID 會遭拒。快照、摘要、擷取者與時間隨 review 寫入既有 0007 document asset 及版本封存，不新增 migration。 | 89a36bc8 的 jsdom 1440×900 驗證選取及送出新事件，含回應遺失後重試。PG 案例 `test_postgres_restart_and_transactions` 已加跨程序讀回、repository 快照及原 sample_capture 數量斷言。 | hosted PG16、RLS、真實瀏覽器未在本 VM 執行。 |
| P2-3 補足後仍顯示母體不全 | S20.1 `s201Badge` 比對最後缺口與最新取樣時間，保留缺口歷史及封存優先順序。 | 45ab2b03 加入恢復狀態斷言後誤顯母體不全，Node exit 1。ea28dd22 同檔 12 pass，exit 0。 | 待 hosted 視覺驗收。 |
| operational_acceptance_sha | 由候選流程記錄 | 缺 | 待同候選獨審、CI、合併及營運驗收。 |
| ux_v5_acceptance_report | 由候選流程記錄 | 缺 | 待 1440×900 繁中實機及權限、未知結果與恢復原件。舊 tests/e2e/ux4_audit/audit-browser.spec.mjs:115–123 漏填送核五欄，仍需 Supervisor 協調 scope。 |

### 本輪命令與結果

使用合成身分及 TestClient。測試內的 M14 fixture 只供合成資料，未啟動外部整合。下列指令在任務 worktree 使用專案 .venv。

```bash
export PATH="$PWD/../../../../.venv/bin:$PATH" PYTHONPATH=apps/api/src:.
T=tests/modules/audit
python -m pytest -q qa/test_ux_v5_audit.py -k builtin --tb=short
python -m pytest -q --tb=short $T/test_ux5_workpaper_response.py -k 'original_cannot_close or operating_proof_bound'
python -m pytest -q --tb=short $T/test_ux5_workpaper_response.py
python -m pytest -q --tb=short $T/test_ux5_finding_extension.py
for n in 0 1 2 3; do
  files=$(ls tests/modules/audit/test*.py qa/test_ux_v{4,5}_audit.py | awk -v n=$n 'NR%4==n')
  python -m pytest -q -rs --tb=short $files
done
python -m pytest -q -rs --tb=short $(ls tests/modules/audit/test*.py qa/test_ux_v{4,5}_audit.py | awk 'NR%4==2') tests/e2e/ux5_uat/{test_audit,test_runner}.py
npm run build --prefix apps/admin
node --test apps/admin/tests/audit-ux5.test.mjs
node --test --test-concurrency=2 apps/admin/tests/{audit-ux5,foundation}.test.mjs tests/modules/audit/*.test.mjs tests/e2e/ux5_uat/audit-reload-races.test.mjs
for c in validate_contracts check_contract_generator_parity validate_docs; do python scripts/$c.py; done
```

- 管理端建置 exit 0，Vite 提醒 chunk 大於 500 kB。89a36bc8 Node 388 pass、1 hosted Chrome skip，exit 0。契約、產生器 parity、文件各 exit 0，295 operations、555 schemas、74 events。
- Python 四組在 9c5f40b1 啟動，0、1、3 組分別為 141 pass、48 pass / 1 skip、30 pass / 5 skip，exit 0。包含正式 migration 0007 離線檢查。2 組 120 pass / 1 skip / 3 fail，exit 1。展延測試來源的時間字串以 +00:00 結尾，違反 AuditEvent 的 Z 格式，觸發 AUDIT_POPULATION_INVALID_PAGE。518a699c 改用 wire_time，展延套件 42 pass / 1 skip，exit 0。6d0c1ae1 重跑第 2 組並加離線 UAT，195 pass / 1 skip，exit 0。各組最後結果共 342 模組及 QA pass、72 離線 UAT pass、7 hosted PG16／RLS skip。未在本機以最終文件提交重跑全部套件。

## 2026-12-26 接續交審

[PR #603](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/603) 的實際 head 為 `antigravity/ux5-audit` 的 `033c0cef745964887ba3485aa10ca7f94a0d4202`。該提交已納入 `codex2/ux5-audit`，原 PR 的 CI 僅對應舊版。下表更新 §0 各項待辦。§1 的現況指本地實作及離線測試，實機證據另列。

- dev 基底 `63967ad1e6b3ffa1c912bcd569de1517384bf50f`。從已推送的 `2016a786c1cc2b6090d695fcaa0e039f327f47b1` 正常合併，在 `cb2c3515842907c5e6e4c485396ead7c277a4710` 以兩側合併後的 `api/build_contracts.py` 重新產生 `api/schema-index.json`，唯一衝突為 schema_count。
- 產品與測試版本 `e5c8137a1c4d12e8824babe0f0ce1e9b1541c76c`。後續驗收文件提交的完整候選 SHA 由同卡 handoff 與 PR head 記錄。以 `git diff --name-only 63967ad1..e5c8137a` 核對路徑。本輪沿用正式 migration 0007，沒有新增或變更 migration。
- 合成資料、離線 FastAPI TestClient 與 jsdom。未連線外部服務。正式母體完整性聲明、核定抽樣方法、風險分級、期限及申報排程仍由業務治理確認。前端來源選單只提供查詢時可見的主體，不宣告母體完整。

| 觸發條件／驗收 | 位置與檢查結果 | 邊界 |
| --- | --- | --- |
| #4 主管入口 | `shell/workbench.tsx`、`screens/audit.tsx`。補主管導覽後的新增測試先讀取 /audit/events，031620c4 修為只讀 /audit/workspace。foundation 的主管與單角色入口回歸通過。 | 主管不得查看完整計畫。 |
| #8 計畫建立、核定與修訂 | 033c0cef 的核定 409 與建立逾時見 §0。529d8cea 在 `tests/e2e/ux5_uat/{audit.mjs,test_audit.py}` 補送核五欄和 payload 核對。另在 cb2c3515 套用新增表單測試，缺「查詢授權來源」按鈕 exit 1。e5c8137a 的 `Plan.tsx` SubjectPicker 使用 M14 list_audit_events，拒絕後重試、排除遮罩主體、分頁及建立請求通過。 | 既有手填途徑保留。舊 `tests/e2e/ux4_audit/audit-browser.spec.mjs:115–123` 仍漏填五欄，超出本卡範圍。 |
| #1–3、5–7、9–13 | §0 逐項記錄產品變更及重現。476ba339 加入獨立調閱、遺失回應後原鍵重播、缺件說明及複查退回。測試曾將主查可用操作與複查者混比，031620c4 改以複查員重讀，2016a786 加查退回條件與補正表單。 | 瀏覽器腳本另存 1440×900 UC-20-B/C 截圖與雜湊，S20.1 仍僅部分覆蓋。 |
| operational_acceptance_sha | 待同候選 review、CI、合併後記錄 | 不沿用 #603 的 PG16 結果。 |
| ux_v5_acceptance_report | 待 hosted 繁中實機、權限、焦點、返回、結果未知與恢復原件 | VM 禁止啟動產品或瀏覽器測試服務及 Compose。 |

### 重跑紀錄

- cb2c3515 執行 `for c in validate_contracts check_contract_generator_parity validate_docs validate_sql; do python3 scripts/$c.py; done` 各 exit 0。295 operations、555 schemas、74 events、537 正向及 553 負向契約案例，14 SQL 檔 2819 statements。SQL 語法檢查不涵蓋 RLS。
- cb2c3515 執行 `node --test --test-concurrency=2 apps/admin/tests/{audit-ux5,foundation}.test.mjs tests/modules/audit/*.test.mjs tests/e2e/ux5_uat/audit-reload-races.test.mjs`，386 pass、1 skip、exit 0。
- e5c8137a 執行 `npm run build --prefix apps/admin` exit 0，Vite 提示 chunk 超過 500 kB。`node --test --test-concurrency=2 apps/admin/tests/audit-ux5.test.mjs tests/modules/audit/*.test.mjs tests/e2e/ux5_uat/audit-reload-races.test.mjs` 278 pass、0 skip、exit 0。來源選取最小重跑 `node --test --test-name-pattern='selects an authorized' apps/admin/tests/audit-ux5.test.mjs`。
- Python 均用 `export PYTHONPATH=apps/api/src:.`。本機無 pytest-xdist，首次使用 -n 參數 exit 4，未收集案例。改用下方四組獨立程序。索引 3 組的 `test_workbench_and_audit_share_one_partial_selection` 綁定 cb2c3515，測試期間提交 e5c8137a，receipt.py 正確拒絕 wrong tool checkout。固定 e5c8137a 後 `python3 -m pytest -q --tb=short tests/e2e/ux5_uat/test_audit.py tests/e2e/ux5_uat/test_runner.py` 72 pass、exit 0，僅 Starlette TestClient 棄用警告，保留 SHA 驗證。

```bash
export PYTHONPATH=apps/api/src:.
for n in 0 1 2 3; do
  files=$(ls tests/modules/audit/test*.py tests/e2e/ux5_uat/test_audit.py qa/test_ux_v{4,5}_audit.py | awk -v n=$n 'NR%4==n')
  python3 -m pytest -q -rs --tb=short $files
done
```

四組自 cb2c3515 啟動，期間僅新增前端選單及 Node 測試，Python 未改。依序為 30 pass / 5 skip（exit 0）、147 pass（exit 0）、46 pass / 1 skip（exit 0）、147 pass / 1 skip / 1 fail（上列 SHA 變動，exit 1）。排除索引 3 組中另行完整重跑的 36 項離線 UAT，模組與 QA 合計 335 pass、7 hosted PG16／RLS skip。離線單機 migration 有執行，未執行多連線資料庫或生產遷移。

## 0. 2026-12-26 Claude2 退修追蹤

前任 PR #603，接手分支 `codex2/ux5-audit`。共同基底 `bbf3943ec4b0f4f7c337aa195a81c73bf6b945a2`，退修版本 `ed105c613176fc134ce7f1887775d907b1ec79bc`。本輪程式檢查點 `c2f29dfc8813f11438ef1613801761446d18ca64`。以 `git diff --name-only ed105c6..c2f29dfc` 查產品、測試、契約及產生檔。後續文件提交與遠端 HEAD 記於同卡 progress。本節保留初次退修狀態，更新見上方接續交審。除已列本機結果，仍待獨審、同版 CI 與合併後驗收。

下表的 API 位於 `apps/api/src/modules/audit/`，前端位於 `apps/admin/src/features/audit/`。所有重現使用合成身分、記憶體儲存與本地來源，HTTP 走正式 router、command bus 及 handler。Node 使用 jsdom 與合成 HTTP 回應。失敗重現的 pytest／Node 退出碼為 1，通過為 0。舊版重現指在原產品提交加上同名回歸案例，未重置工作樹。

| 退修編號及畫面 | 觸發與修正位置 | 前後結果及尚缺證據 |
|---|---|---|
| 1 C1–3、E01 | `service._remediate/_review`、兩種 repository 的 `has_assets`、Plan、Workbench | 8c5562df 隨機 UUID 回 200，f0c19e64 `operating_proof_bound` 通過。只接受本租戶 internal 資產。可提交待補說明，結案必須有根因、措施、期間、附件、計畫樣本，退回必須列缺項。PG 他租戶實存資產案例待驗。 |
| 2 B-E02 | `access_request.decide` 排除申請人、主查與複查者 | ed105c6 受益複查者可自批，b40323d4 拒絕且零業務變更，獨立主管可核准。 |
| 3 A3–4、B-E02 | SyntheticM14AuditSource、`evidence.capture`、`population.verify_population`、調閱狀態 | 9b4e40e0 受限事件被當一般缺口，7c36b999 可用可見清單取樣。070b458c 與 4448ce1e 分別阻擋，鎖樣後可申請。db807f8d 測到取樣後授權擴大母體，保留原版並透過變更版重新核定、調閱、取樣、封存。真實來源仍需提供完整性聲明。 |
| 4 B-E02 | `http.workspace`、`service.workspace`、Workbench 主管待辦 | 原畫面按鈕不存在，8c5562df 操作測試通過。只提供同租戶非受益主管待核項，不開放完整 GET plan。**缺** `apps/admin/src/shell/workbench.tsx:79` 的法遵主管入口，已請 Supervisor 協調寫入範圍。 |
| 5 B3、B-E01 | `_workpaper/_respond_workpaper`、Workspace、Plan、Workbench | 8c5562df 補缺失負責人表單。686c9b58 未建缺失前指定原件責任人回 422，c0ac2cca `request_original_before` 通過，僅提供缺件種類及回覆所需識別碼。 |
| 6 C4 | `_finding`、Plan、`AuditFindingRequest` | 1c55dfab 跨計畫關聯失敗，158eddcc `gap_g9` 通過。來源需有計畫權限且已結案，同計畫報告移入歷史並恢復改善流程。 |
| 7 C4 | `_report/_delivery`、Plan、`AuditReportRequest` 與 `record_audit_report_delivery` | 8f424bce 無期中報告，c0ac2cca 無送收件路徑，ca8e2371 `governance_interim` 通過。期中報告不關案，原期限落在統計期間才計入，預設核定計畫期間，起含迄不含。董事會與申報各依原報告雜湊登錄送件及收件附件。僅留存實際結果，未對外發送或取得真實回執。 |
| 8 A1–2、E02 | Plan 的 ScopeEditor、PlanningFields，`_approve` | 8f424bce 無可編輯主體，18828c6b 資料不全可核准。1c55dfab 與 075603ab 通過修正及核定回歸。草案保留舊契約，核准須具法人、方法、資源、排程、排除理由。**需修改** 超出範圍的 `tests/e2e/ux5_uat/audit.mjs:174–185` 建立操作和送件斷言。 |
| 9 A-E02 | `http.amend`、`_create`、PG 來源鎖 | ed105c6 回 412，b40323d4 由 bus 先重播原 201，異鍵過期仍 412。 |
| 10 A-E01 | `_record_population_gap`、PopulationBasisPanel | 9b4e40e0 六組政策誤記缺口，070b458c 全拒絕，db807f8d 核對缺漏主體與結果。 |
| 11 S20.2 | Plan 徽章與核定表單 | 退回仍顯示齊備，8c5562df 修正。8179989a 另要求封存與樣本底稿覆蓋。 |
| 12 B3 | `workpaper_response.add` | ed105c6 回覆摘要未綁缺口，b40323d4 核對完整底稿除歷次回覆以外的雜湊通過。 |
| 13 A、B、C 的 PG16 | `Transaction.advance`、`test_ux5_persistence_recovery.py` | 原 create/revise 累加不可變主體。1c55dfab 改核定才投影，c2f29dfc 沿用相符舊列並阻擋殘留主體。無 migration，未清除既有資料。退回、修訂、缺口、調閱、變更、再發已補 hosted 案例，仍需 PG16。 |
| operational_acceptance_sha | 尚無 merge SHA | 缺 |
| ux_v5_acceptance_report | 1440×900 繁中實機、權限與未知結果恢復原件 | 缺。VM 禁止起服務、瀏覽器及 Compose。 |

### 033c0cef 的 hosted 結果與後續修正

[Run 51949214801 attempt 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51949214801/attempts/1) 已結束，SHA `033c0cef745964887ba3485aa10ca7f94a0d4202`。六個 jobs 四個成功、兩個失敗。此處更新上表的 PG16 待驗事項，後續提交尚無同版 hosted 結果。

- 已下載 `pg16-module-storage-51949214801-1`，核對 version.txt 的 PostgreSQL 16.16 與 audit.xml 的 81 pass、0 skipped、0 failures、0 errors。含 #1 跨租戶資產、#6 報告後再發的 `test_postgres_restart_and_transactions`，以及 #13 `test_postgres_return_revise_scope_gap_access_and_amendment`。未對既有環境執行資料遷移。
- [contracts-and-documentation](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51949214801/job/160617106019) 稽核模組 329 pass、3 fail。兩案假設未授權可鎖定部分母體，一案假設有未結缺失就不能使用期中報告操作。d3c08b01 補獨立核准和完整母體，保留越權、未授權、最終報告提前結案的拒絕斷言。首次重跑 2 pass、1 fail，原因是預期清單漏列合成失敗事件。於 `9a6908de5e80cf190b723ef0517e7ab43c3ca5ce` 執行 `PYTHONPATH=apps/api/src:. python3 -m pytest -q --tb=short tests/modules/audit/test_ux5_evidence_isolation.py tests/modules/audit/test_ux5_subflow_behavior.py -k 'restricted_sibling or uc20_b_n01 or uc20_b_e02'`，3 pass、29 deselected、exit 0。尚待完整重跑。
- [ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51949214801/job/160617105763) 的 `ux5-uat-51949214801-1/audit/audit.json` 三寬度都在 create timeout。S20.1 的 `tests/e2e/ux5_uat/audit.mjs:174–185` 未填寫或斷言新增送核欄位。離線 1149 pass、1 fail、35 errors，`tests/e2e/ux5_uat/test_audit.py:47–52` 建立舊資料後核准得到 409，連帶 `test_runner.py::test_all_selected_share_member_fixture` 失敗。待 Supervisor 協調兩個探針檔案與主管導覽權限。保留正式送核條件。

### 本輪可重跑命令與實際結果

在根目錄執行，`T=tests/modules/audit`，`export PYTHONPATH=apps/api/src:.`。各批結果有重疊，不加總。抽樣參數、風險門檻、改善期限與申報日程仍為 TBD。

- b40323d4，`python3 -m pytest -q --tb=short $T/test_ux5_subflow_behavior.py $T/test_ux5_workpaper_response.py -k 'beneficiary or gap_g4 or owner_appends or gap_g7'`，舊版 3 fail / 1 pass，修正 4 pass。
- a620e08d，`python3 -m pytest -q --tb=short $T/test_ux5_finding_extension.py -k 'not postgres_extension_history'`，42 pass，1 deselected。
- 075603ab，`python3 -m pytest -q --tb=short $T/test_ux5_population_lock.py $T/test_ux5_subflow_behavior.py $T/test_ux5_workpaper_response.py qa/test_ux_v4_audit.py qa/test_ux_v5_audit.py $T/test_ux5_idempotency_headers.py -k 'plan_cannot_be_approved or gap_g or ux5_uc20_ or test_plan_sample_to_report or test_every_plan_command or operating_proof_bound or test_access_beneficiary or test_owner_appends or test_closed_findings_block or test_uc20_c_ or test_negative_idempotent'`，31 pass，114 deselected。
- ca8e2371，`python3 -m pytest -q --tb=short $T/test_ux5_workpaper_response.py -k 'governance_interim or request_original_before or operating_proof_bound'`，3 pass。db807f8d，`python3 -m pytest -q --tb=short $T/test_ux5_population_lock.py $T/test_ux5_subflow_behavior.py -k 'access_after_first or inadequate_coverage'`，3 pass。
- 524930e6，`python3 scripts/validate_contracts.py`、`python3 scripts/check_contract_generator_parity.py`、`python3 scripts/validate_docs.py`、`python3 scripts/validate_sql.py`、`python3 -m longhao_platform.main --check` 均 exit 0。289 operations、540 schemas、70 events、523 正向、534 負向、2819 SQL statements。無供應商驗收。
- c2f29dfc，`python3 -m pytest -q --tb=short $T/test_ux5_persistence_recovery.py $T/test_ux5_finding_extension.py -k 'postgres_projection or return_revise_scope or restart_and_transactions'`，2 pass、2 hosted skip、43 deselected。未執行實庫遷移。
- ffbe2ce0，`python3 -m pytest -q --tb=short $T/test_ux5_workpaper_response.py $T/test_ux5_subflow_behavior.py $T/test_ux5_population_lock.py $T/test_ux5_persistence_recovery.py -k 'valid_asset_alone or operating_proof_bound or governance_interim or request_original_before or access_after_first or beneficiary or gap_g9 or gap_g4 or owner_appends or visible_manifest or plan_cannot_be_approved or inadequate_coverage or return_revise_scope or restart_and_transactions'`，13 pass、2 hosted skip、110 deselected，exit 0。確認僅附件、退回未列條件皆遭拒。
- 8179989a、c2f29dfc 各重跑一次，`node --test --test-concurrency=2 apps/admin/tests/audit-ux5.test.mjs $T/*.test.mjs tests/e2e/ux5_uat/audit-reload-races.test.mjs`，277 pass，0 skip。`npm run build --prefix apps/admin` exit 0，Vite 大檔警告。

### 歷史交接資料

## Codex2 接手 PR #603（2026-12-26）

### 再同步 PR #606 後的交審版本

`c7779eefb8cb9dcdbdda4a3e22e0a6a7def58f40` 推送時，dev 已前進至 `bbf3943ec4b0f4f7c337aa195a81c73bf6b945a2`，PR #603 再次衝突。正常合併兩親後用 `python3 api/build_contracts.py` 重建 api/openapi.yaml、api/schema-index.json。索引逐鍵聯集 536 schemas，288 operations、70 events、288 fixtures。稽核模組未改。此版的 SHA、重跑結果及 PG16 JUnit 以 PR #603 同版 run 與任務 handoff 為準。下表保留同步前的實跑紀錄，兩項合併後驗收仍待補。

### PR #606 合入前

本輪實測 `5f8d355bb6dc6f8ab51d4852e4f4920791ac7de4`，父提交依序為 dev `2e94ae10e62dfd48aa2bf3ff6a0bf4be040c53d3` 與原候選 `7e00e76dfa7506de698007a0ff9729284c32ec64`。接手分支 `codex2/ux5-audit` 與原 PR 分支 `antigravity/ux5-audit` 同步同一候選。實測後僅補本文件。以下 §1、§2 的差異及修復清單延續適用，稽核模組、前端及模組測試與原候選相同。G5a 歸檔復原提交 `742c77fdb0cdc4c518d04253c1bcda75318d4c86` 仍在歷史中。原始歸檔本輪未找到，未發現另一份未提交稽核修改。

| 項目 | 實測與重現方式 | 仍待驗證 |
| --- | --- | --- |
| PR #603 合併衝突 | 原版與 dev 執行 `git merge-tree --write-tree` 在 api/openapi.yaml、api/schema-index.json、qa/test-catalog.json 衝突。合併後執行 `python3 api/build_contracts.py`，按案例重新計數 230+14。逐鍵比對兩親聯集及內容，288 operations、535 schemas、70 events、288 fixtures、288 RBAC、244 cases，均無遺失或額外鍵。 | 僅本庫契約 |
| UC-20-A/B/C、G1–G12 | 依 §3 的 pytest 命令重跑，子流程 27 pass、其餘模組 290 pass / 6 skip、UX5+UX4 QA 10 pass、離線 audit UAT 35 pass、PG16 登錄 8 pass / 41 deselected、mock 與 runner 22 pass，全部 exit 0。使用 `PYTHONPATH=apps/api/src:.` 與 `python3 -m pytest`。 | 六項 hosted 案例見下 |
| S20.1–S20.3 | §3 Node 命令 272 pass，涵蓋權限撤回、未知結果、重新載入競態及復原。`npm run build --prefix apps/admin` 通過，Vite 有大檔警告。 | jsdom 不能驗收實機 |
| 契約與遷移 | §3 文件、契約（521 正向、532 負向）、產生器一致性、SQL（2819 statements）、main --check、git diff --check 皆 exit 0。公開庫檢查因預置絕對路徑 node_modules 連結 exit 1，暫移連結後重跑 exit 0，再還原連結。 | 未更動 migration，需新候選 PG16 |
| PostgreSQL 16 | 舊版 [run 51924033218 attempt 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51924033218/attempts/1) 六個 jobs 成功。下載 pg16-module-storage-51924033218-1 核對 version.txt 為 16.16，audit.xml 80 pass，含重裝拒絕、展延交易、展延 HTTP、重啟交易、底稿回覆 HTTP、強制 RLS。 | 新候選須另核對相同六案，見同 SHA handoff 與 CI artifact |
| operational_acceptance_sha | 尚無實際 merge SHA | 合併後重跑並核對原件 |
| ux_v5_acceptance_report | 尚無合併後實機報告 | 1440×900 繁中三畫面、負向權限、未知與復原均須瀏覽器原件。治理政策仍 TBD |

**前輪版本資訊（歷史證據）**

- 分支：`antigravity/ux5-audit`，基底已正常 merge 同步 `origin/dev@bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`（前次同步基準 `78ecd95b1d504d820845e678e7fc4b9d40a0febf`，前次候選 `68271aff4b0c505dfd740c358b52327ba9e5aed4` 保留於正常 merge 歷史）。
- 實跑驗證程式版本（`TEST_SHA`）：`7599a59eb507a14116130a54194ceac97f361519`（merge commit）。其後僅更新本驗收文件。
- merge 衝突與逐鍵核對（對照 `68271aff4b0c505dfd740c358b52327ba9e5aed4` 與 `bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`）：實際衝突檔為 `api/openapi.yaml`、`api/schema-index.json`、`qa/test-catalog.json`。自動合併的 `api/build_contracts.py`、`config/rbac-matrix.csv`、`apps/api/src/longhao_platform/synthetic_projections.py` 均確認保留雙方變更（M02 `application.revised` / `project_revision_to_m02` 與 M14 `SyntheticM14AuditSource.audit_population_manifest` / G1–G12），再以 `python3 api/build_contracts.py` 重建全部契約產物並完成逐鍵核對：`operation-catalog`（old=279 / dev=271 / merged=284）、`schema-index`（515 / 500 / 522）、`events-registry`（68 / 69 / 69）、`mocks-fixtures`（279 / 271 / 284）、`rbac-matrix`（279 / 271 / 284）、`openapi-ops`（279 / 271 / 284）、`openapi-schemas`（515 / 500 / 522），全部 `miss_old=[]`、`miss_dev=[]`、`extra=[]`。`qa/test-catalog.json` 保留雙方共 240 案（`module_case_count=226`、`end_to_end_case_count=14`，含 `UAT-UX5-SUBSCRIPTION-01..03` 與 `UAT-UX5-AUDIT-01..03`）。
- 政策邊界：抽樣方法參數、風險等級門檻、改善／展延上限與董事會申報時程均未核定，系統一律標示 `policy_status: "TBD"`，不以 UX 示例冒充正式標準。
- 模擬邊界：本 VM 測試使用記憶體儲存、合成身分與合成來源（必要時使用 `population_desk`、`synthetic_control_population`、`synthetic_event_population`、`multi_subject_population` 或 `extension_clock`），並未啟動 dev server、瀏覽器或 Docker Compose。真實 PostgreSQL 16（6 案）、hosted Chrome（S20.1 探測；S20.2／S20.3 目前僅有 jsdom 1440×900 驗證）與 Windows Edge 1440×900 實機瀏覽器驗收列於「未驗項與待執行」。
- `qa/test_ux_v4_audit.py` 單行異動揭露：因 G10a 強制「缺少 `evidence_asset_ids` 不得獨立結案」，既有 v4 回歸案例 `test_plan_sample_to_report_and_independent_recheck` 之補正提交補上 `"evidence_asset_ids": [internal_asset(client, OWNER)]`（`git diff origin/dev -- qa/test_ux_v4_audit.py` 僅此單行異動，未放寬任何斷言）。
- G5a 復原留存確認：`apps/api/src/modules/audit/workpaper_response.py`、`apps/admin/src/features/audit/WorkpaperResponses.tsx`、`tests/modules/audit/test_ux5_workpaper_response.py`、`tests/modules/audit/ux5-workpaper-response-ui.test.mjs` 均保留完整。

## 1. UX4-AUDIT → UX5-AUDIT 差異表

「UX4／DEV-21 前狀」為本卡補差前的狀態；「UX5 現況」已依退修重新標記，末兩欄沿用歷史證據（`TEST_SHA=7599a59eb507a14116130a54194ceac97f361519`）。

### 1.1 UC-20-A｜核定計畫、完整母體與獨立抽樣（S20.1）

| 項目 | UX4／DEV-21 前狀 | UX5 現況 | 差異與補齊實作位置 | 對應測試／證據 |
| --- | --- | --- | --- | --- |
| 步驟 1 依風險及控制範圍擬計畫 | 需修改（G1） | 已符合（本機，實機待驗） | `Plan.tsx` SubjectPicker 依 M14 授權事件帶入主體，`api/build_contracts.py` / `api/openapi.yaml` `AuditPlanScope.aggregate_type` 擴充支援 `research_report`、`publication_batch`、`member_portfolio`、`customer_profile`、`subscription_contract`、`aml_case`、`access_role`、`compliance_rule` 等實際流程 | `qa/test_ux_v5_audit.py::test_ux5_uc20_a_full_lifecycle_g1_to_g4_and_g12`；`test_ux5_subflow_behavior.py::test_gap_g1_*` |
| 步驟 2 核決機關核定適用年度計畫與資源（可退回修正） | 需修改（G2a） | 已符合（本機，實機待驗） | `POST /plans/{id}/approval` 支援 `decision=return`（保留 `approval_returns`），新增 `PATCH /plans/{id}`（`revise_audit_plan`）由主辦修正草案並重算 `scope_sha256` | `test_ux5_uc20_a_full_lifecycle_g1_to_g4_and_g12`；`test_gap_g2a_*` |
| 步驟 3 讀取含成功與失敗的完整母體 | 缺（G12、G2b） | 需修改（P1-1） | `apps/api/src/longhao_platform/synthetic_projections.py` 新增 `SyntheticM14AuditSource.audit_population_manifest`；新增 `GET /plans/{id}/population`（`AuditPopulationBasis`）公開完整母體、鎖樣依據與缺口歷程 | `test_ux5_uc20_a_g12_unmodified_assembly_declares_population`；`test_gap_g12_*`；`test_gap_g2b_*` |
| 步驟 4 鎖定抽樣依據與樣本 | 需修改（G2b） | 需修改（P1-1） | 保留 `population.py` 確定性 `sha256-rank-v1` 鎖樣邏輯，`AuditPlanDetail` 維持精簡並由 `GET /plans/{id}/population` 提供鎖定依據與 `population_gaps` | `test_ux5_population_lock.py`；`tests/e2e/ux5_uat/test_audit.py`（35 passed） |
| 例外 `UX5-UC-20-A-E01` 母體只含已完成案件 | 需修改（G3） | 已符合（本機，實機待驗） | `verify_population` 之 `409 AUDIT_POPULATION_OUTCOME_GAP` 明確列出缺少結果類型；新增 `POST /plans/{id}/population-gaps`（`record_audit_population_gap`）留存最初缺口於 `population_gaps` 並在補齊鎖樣後持續可查 | `test_uc20_a_e01_*`；`test_gap_g3_*`；`test_ux5_uc20_a_full_lifecycle_g1_to_g4_and_g12` |
| 例外 `UX5-UC-20-A-E02` 計畫變更／緊急專案 | 需修改（G4） | 已符合（本機，實機待驗） | 新增 `POST /plans/{id}/amendments`（`amend_audit_plan`）與 `supersedes_plan_id` / `resource_impact`，建立關聯新草案版本且原完成查核不變；UI `Workbench.tsx` / `Plan.tsx` 建新版本後自動切換至新草案，並對獨立複查者隱藏主查限定按鈕 | `test_uc20_a_e02_*`；`test_gap_g4_*`；`apps/admin/tests/audit-ux5.test.mjs` |

### 1.2 UC-20-B｜原證據取用、缺口與查核結論（S20.2）

| 項目 | UX4／DEV-21 前狀 | UX5 現況 | 差異與補齊實作位置 | 對應測試／證據 |
| --- | --- | --- | --- | --- |
| 步驟 1 開樣本並查看當時文件與事件時間線 | 已符合 | 已符合 | 沿用 `GET /plans/{id}/samples/{sample_id}/evidence` 不可變原件快照與撤權重驗（DEV-8 / DEV-10） | `test_ux5_snapshot_access.py`；`test_uc20_b_n01_*` |
| 步驟 2 檢查必要控制是否在行為之前成立 | 缺（G5b） | 已符合 | `AuditWorkpaperRequest` 新增 `control_precedence_verified` 與 `limitations`，記錄後補或時序缺口 | `test_gap_g5b_*`；`test_ux5_uc20_b_evidence_responses_limitations_and_restricted_access` |
| 步驟 3 責任單位依缺口提供原紀錄或明示不存在 | 缺（G5a） | 已符合（本機，實機待驗） | 復原並整合 `workpaper_response.py`、`GET/POST /plans/{id}/workpapers/{workpaper_id}/responses`、`WorkpaperResponses.tsx`；僅附加說明與 `evidence_status`，不改原事件時間、快照或底稿結論 | `test_ux5_workpaper_response.py`；`ux5-workpaper-response-ui.test.mjs`；`test_gap_g5a_*`；`test_postgres_http_workpaper_response`（已遷入 `test_ux5_persistence_recovery.py`） |
| 步驟 4 形成有證據或明示限制的結論 | 需修改（G5b） | 已符合 | `AuditWorkpaperRequest` 保存 `limitations`；需改善者移交 S20.3，未結案時可留存期中報告，阻擋出具最終報告 | `test_uc20_b_n01_*`；`test_gap_g5b_*` |
| 例外 `UX5-UC-20-B-E01` 原研究／簽署／交付證據缺失 | 需修改（G6） | 需修改（P1） | 無樣本底稿按核定原主體複查，見 `test_independent_write_candidates[gap]`。`AuditWorkpaperRequest` 允許 `sample_ids: []` 搭配非空 `missing_evidence`（拒絕兩者皆空 `422`），保留原證據不存在事實 | `test_uc20_b_e01_*`；`test_gap_g6_*` |
| 例外 `UX5-UC-20-B-E02` 敏感證據尚無調閱授權 | 需修改（G7） | 已符合（本機，實機待驗） | 新增 `access_request.py` 與 `GET/POST /plans/{id}/access-requests`、`POST .../decision`（限定非申請人且非主查的 `compliance_supervisor` 核定，申請中隔離不外洩；限 fieldwork 或 evidence_ready 核准，已核准者在 S20.3 由指派獨立複查員查詢同主體受限新事件） | `test_uc20_b_e02_*`；`test_gap_g7_*`；`test_ux5_uc20_b_evidence_responses_limitations_and_restricted_access`（另見 test_independent_write_candidates[restricted]） |

### 1.3 UC-20-C｜改善提交、獨立複查、展延與再發（S20.3）

| 項目 | UX4／DEV-21 前狀 | UX5 現況 | 差異與補齊實作位置 | 對應測試／證據 |
| --- | --- | --- | --- | --- |
| 步驟 1 填根因與可檢驗措施 | 缺（G8） | 已符合（本機，實機待驗） | `AuditRemediationRequest` 新增 `root_cause`、`corrective_actions`、`evidence_asset_ids`、`control_period_start`、`control_period_end`；`Workbench.tsx` `AssignmentPanel` 補齊 `control_period_start`／`control_period_end` 輸入並送出完整結構化欄位 | `test_gap_g8_*`；`apps/admin/tests/audit-ux5.test.mjs` |
| 步驟 2 提交改善及新控制運作證據（不自關） | 已符合（結構欄位補 G8） | 需修改（P1） | 提交檢核實際運作期間，狀態只轉 `submitted`，責任人／兼任稽核責任人／主查皆不可自行結案 | `test_uc20_c_n01_*`；`test_ux5_uc20_c_*` |
| 步驟 3 內稽用新樣本獨立驗證，有效才結案 | 需修改（G10a） | 需修改（P1、P2） | 核對提交後新事件，讀取控制須他人同動作讀取，寫入控制排除讀取，讀寫皆排除複查員本人（test_read_sample、test_recheck_window、test_independent_write_candidates），`_review` 於 `decision=close` 強制要求最新提交含 `evidence_asset_ids`，否則回 `409 AUDIT_OPERATING_PROOF_REQUIRED` | `test_gap_g10a_*`；`qa/test_ux_v4_audit.py`（已依 G10a 補 `evidence_asset_ids`） |
| 步驟 4 彙整董事會／適用申報及回執與再發 | 缺（G9、G11） | 已符合（本機，實機待驗） | 新增 `POST /plans/{id}/findings/{finding_id}/recurrence` 與 `related_finding_id` 保留原結案歷史；`AuditBoardReport` 新增 `overdue_count`、`extended_count`、`on_time_closed_count`、`on_time_rate`、`recurrence_count`、`recurrence_rate`、`residual_high_risk_count`（比例採十進位字串、`policy_status: "TBD"`） | `test_gap_g9_*`；`test_gap_g11_*`；`test_ux5_uc20_c_*` |
| 例外 `UX5-UC-20-C-E01` 措施只是宣導、缺少運作證明 | 缺（G10a、G10b） | 需修改（P1、P2） | 欠缺運作證明擋下結案（`409 AUDIT_OPERATING_PROOF_REQUIRED`）；`AuditFindingReview` 新增 `unmet_conditions` 退回清單且原期限不歸零 | `test_uc20_c_e01_*`；`test_gap_g10a_*`；`test_gap_g10b_*` |
| 例外 `UX5-UC-20-C-E02` 改善逾期需展延 | 已符合（報告指標補 G11） | 已符合 | 沿用 `finding_extension.py`（DEV-18–20）；修復結案後 `original_overdue` 保留曾經逾期紀錄，公開 `AuditPlanDetail.findings` 與報告顯示 `extensions`、`effective_due_on` 及逾期／展延統計 | `test_uc20_c_e02_*`；`test_ux5_finding_extension_http.py`；`test_gap_g11_*` |

### 1.4 畫面與 UX5-FOUNDATION 共用狀態（S20.1、S20.2、S20.3）

| 畫面／共用層 | UX4／DEV-21 前狀 | UX5 現況 | 實作位置與驗證 |
| --- | --- | --- | --- |
| S20.1 專屬狀態：`計畫待核定`、`母體不全`、`樣本已鎖` | 需修改 | 已符合（本機，實機待驗） | `Plan.tsx` 模式分頁與 `audit-badges` 呈現三狀態；`PopulationBasisPanel` 查核母體與缺口；`audit-ux5.test.mjs` 1440×900 驗證 |
| S20.2 專屬狀態：`證據齊備`、`原證據缺失`、`調閱權限不足` | 需修改 | 已符合（本機，實機待驗） | `Plan.tsx` `AccessRequestsPanel` 與底稿缺失提示呈現三狀態；`WorkpaperResponsesPanel` 獨立讀取責任單位說明 |
| S20.3 專屬狀態：`待改善／待複查`、`逾期／退回`、`已結案後再發` | 需修改 | 已符合（本機，實機待驗） | `Plan.tsx` `PlanFindingItem` 與 `Workbench.tsx` `AssignmentPanel`（含新控制運作起迄日、根因、措施與附件）呈現三狀態與治理指標 |
| 共用狀態：載入、空清單、失敗／重試、必填驗證、權限不足、版本衝突、結果未知與恢復、遲到回應隔離 | 已符合／部分 | 已符合（本機，實機待驗） | `forms.tsx` `UnknownCommands`、`CommandAttempts.ts`、`api.ts`（含 `PATCH` 與新端點回執驗證）；`audit-ux5.test.mjs` 與 `tests/modules/audit/*.test.mjs`（259 passed） |
| 1440×900 繁中實機瀏覽器截圖與焦點／返回驗收 | 未執行 | 待執行（環境限制） | 本 VM 禁跑 browser/server；jsdom 1440×900 邏輯與 DOM 驗證已通過，Chrome S20.1 與 Windows Edge 實機驗收待 hosted CI / Windows 補跑 |

## 2. 歷史 G1–G12 缺口關閉總表（15 案 strict xfail → 0）

| 缺口 | 測試名稱（`test_ux5_subflow_behavior.py`） | 狀態 | 關鍵修正 |
| --- | --- | --- | --- |
| G1 | `test_gap_g1_a_n01_plan_scope_supports_research_member_aml_and_permission_workflows` | 已關閉（PASS） | 契約擴充非財會受查流程類型 |
| G2a | `test_gap_g2a_a_n01_unapproved_plan_can_be_returned_revised_and_resubmitted` | 已關閉（PASS） | `approval` 支援 `return` + `PATCH /plans/{id}` |
| G2b | `test_gap_g2b_a_n01_locked_plan_exposes_population_and_lock_basis` | 已關閉（PASS） | `GET /plans/{id}/population` |
| G3 | `test_gap_g3_a_e01_population_gap_names_missing_outcomes_and_persists_after_supplement` | 已關閉（PASS） | 409 明列缺失類型 + `POST /plans/{id}/population-gaps` |
| G4 | `test_gap_g4_a_e02_plan_change_creates_linked_new_version_with_resource_impact` | 已關閉（PASS） | `POST /plans/{id}/amendments` + UI 建後切至新草案 |
| G5a | `test_gap_g5a_b_n01_responsible_unit_can_explain_without_rewriting_the_original` | 已關閉（PASS） | `workpaper_response.py` + `GET/POST .../responses` + UI |
| G5b | `test_gap_g5b_b_n01_workpaper_records_control_precedence_and_limitations` | 已關閉（PASS） | `control_precedence_verified` + `limitations` |
| G6 | `test_gap_g6_b_e01_missing_original_event_can_be_documented_as_nonexistent_workpaper` | 已關閉（PASS） | 允許 `sample_ids: []` + `missing_evidence` |
| G7 | `test_gap_g7_b_e02_plan_member_requests_and_receives_limited_restricted_access` | 已關閉（PASS） | `access_request.py` + `fieldwork` 狀態防呆 |
| G8 | `test_gap_g8_c_n01_structured_root_cause_operating_proof_and_recheck_sample` | 已關閉（PASS） | 結構化改善欄位 + `AssignmentPanel` 新控制運作期間 |
| G9 | `test_gap_g9_c_n01_recurrence_opens_linked_finding_preserving_prior_closure` | 已關閉（PASS） | `POST .../recurrence` + `related_finding_id` |
| G10a | `test_gap_g10a_c_e01_closing_without_operating_proof_is_blocked` | 已關閉（PASS） | `409 AUDIT_OPERATING_PROOF_REQUIRED` |
| G10b | `test_gap_g10b_c_e01_return_lists_unmet_conditions` | 已關閉（PASS） | `AuditFindingReview.unmet_conditions` |
| G11 | `test_gap_g11_c_e02_published_plan_and_board_report_expose_extensions_overdue_and_rates` | 已關閉（PASS） | 公開 `findings` 展延資訊與報告十進位字串指標 |
| G12 | `test_gap_g12_a_n01_composed_m14_declares_the_population` | 已關閉（PASS） | `SyntheticM14AuditSource.audit_population_manifest` |

## 3. 歷史 §0.7 交付驗收對照表

下列命令皆於 `TEST_SHA=7599a59eb507a14116130a54194ceac97f361519`（同步 `origin/dev@bf405c5ffa9b996b7b4e6fa66f24799bd566fd07` 後的 merge commit）上實跑完成，退出碼全數為 0：

| 檢查／驗收項 | 命令 | 退出碼 | 結果（pass / fail / skip / xfail） | 未驗項與具體限制 |
| --- | --- | ---: | --- | --- |
| 雙親契約逐鍵核對 | Python 比對 `68271aff`、`bf405c5f` 與重建後工作樹 | 0 | 284 ops / 522 schemas / 69 events / 284 fixtures / 284 RBAC rows（`miss_old=[]`, `miss_dev=[]`, `extra=[]`） | 僅證明無鍵值遺失 |
| Admin TypeScript 型別檢查與建置 | `(cd apps/admin && npx tsc --noEmit)`、`npm run build --prefix apps/admin` | 0 / 0 | 通過（`tsc` 與 Vite 260 modules build 皆成功） | 驗證完已移除暫存 `apps/admin/node_modules` symlink 與 `dist/` |
| Admin S20.1–S20.3、audit 模組與 reload races Node DOM／API 測試 | `node --test apps/admin/tests/audit-ux5.test.mjs tests/modules/audit/*.test.mjs tests/e2e/ux5_uat/audit-reload-races.test.mjs` | 0 | 272 / 0 / 0 / 0（todo 0） | jsdom 1440×900，非真實瀏覽器截圖 |
| 文件、契約、Parity、SQL 與宿主啟動檢查 | `scripts/validate_docs.py`、`validate_contracts.py`、`check_contract_generator_parity.py`、`validate_sql.py`、`python3 -m longhao_platform.main --check` | 全為 0 | 14 modules、284 ops、522 schemas（515 pos / 528 neg）、69 events、240 acceptance cases、2819 SQL statements | 契約驗證不代表外部供應商或正式部署就緒 |
| Mock server 與 module runner 回歸 | `pytest -q mocks/test_server.py tests/test_run_module_tests.py` | 0 | 22 / 0 / 0 / 0 | 合成 mock |
| CI PG16 測試檔登錄閘門 | `pytest -q -rsx -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k "pg16"` | 0 | 8 / 0 / 0 / 0（41 deselected） | `test_postgres_http_workpaper_response` 位於已登錄之 `test_ux5_persistence_recovery.py` |
| UX5 UAT 稽核離線回執與鎖樣回歸 | `pytest -q -rsx -p no:cacheprovider tests/e2e/ux5_uat/test_audit.py` | 0 | 35 / 0 / 0 / 0 | 離線回執，無瀏覽器啟動 |
| UC-20 逐案子流程行為與 G1–G12 | `pytest -q -rsx -p no:cacheprovider tests/modules/audit/test_ux5_subflow_behavior.py` | 0 | 27 / 0 / 0 / 0 | 記憶體儲存與合成來源（詳見模擬邊界） |
| QA UX5 / UX4 端到端稽核套件 | `pytest -q -rsx -p no:cacheprovider qa/test_ux_v5_audit.py qa/test_ux_v4_audit.py` | 0 | 10 / 0 / 0 / 0 | 含封存後／報告後 G7 拒核回歸；`qa/test_ux_v4_audit.py` 單行 G10a 更新 |
| 合併進來之 `origin/dev` 訂閱回歸檢查 | `pytest -q -p no:cacheprovider qa/test_ux_v5_subscriptions.py` | 0 | 3 / 0 / 0 / 0 | 確認合併 `bf405c5f` 後訂閱流程與重建契約相容 |
| 其餘 `tests/modules/audit` 測試 | `pytest -q -rsx -p no:cacheprovider tests/modules/audit --ignore=tests/modules/audit/test_ux5_subflow_behavior.py` | 0 | 290 / 0 / 6 / 0 | 6 項 PG16 skip 需新候選 hosted runner 實跑，不可沿用本機 skip |
| 公開庫衛生、worktree 計畫與空白格式檢查 | `scripts/check_public_repository.py`、`scripts/prepare_worktrees.py --base HEAD`、`git show --format= --check HEAD` | 於最終 commit 核對 | 詳見 PR #603 與 handoff | — |

**6 項本機略過的 hosted PostgreSQL 16 案例（須由新候選 hosted `database-runtime-and-isolation` 取得實跑結果，不能沿用本機 skip）：**

- `tests/modules/audit/test_ux5_audit_migration.py:269`
- `tests/modules/audit/test_ux5_finding_extension.py:423`
- `tests/modules/audit/test_ux5_finding_extension_http.py:359`
- `tests/modules/audit/test_ux5_persistence_recovery.py:148`
- `tests/modules/audit/test_ux5_persistence_recovery.py:217`（自 `test_ux5_workpaper_response.py` 遷入）
- `tests/modules/audit/test_ux5_population_schema.py:56`

**尚待候選流程與外部環境完成：**

- GitHub hosted CI（新候選 `CANDIDATE_SHA` 的 `contracts-and-documentation`、`ux5-uat` 含 Chrome S20.1、`database-runtime-and-isolation` 含上述 6 項 PG16 案例；`68271aff` 因 merge conflict 無 CI run）。
- Hosted Chrome／Windows Edge 實機 1440×900 繁中畫面驗收：目前既有 `ux5-uat`／`ux5-uat-edge-windows.yml` 僅覆蓋 `S20.1` 探測，`S20.2` 與 `S20.3` 目前具備 `apps/admin/tests/audit-ux5.test.mjs` jsdom 1440×900 證據；因 `tests/e2e/ux5_uat/` 與 `.github/workflows/` 不在 `UX5-AUDIT` `write_scopes` 內，後續如需補 hosted 瀏覽器探測須透過 steward 協調範圍。
- `Claude2` 同 SHA 獨立審查。
- 公司正式治理政策核定（抽樣政策、風險等級、改善期限、展延上限、申報時程；目前維持 `TBD`）。
- 合併後由實際 merge SHA 重跑驗收並回填 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`（兩項 `required_acceptance` 均保留，未獲實證不填通過）。
