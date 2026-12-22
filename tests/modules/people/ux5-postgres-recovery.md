# UX5-PEOPLE-DEV-10 人員資格與職權 PostgreSQL 儲存驗證

接回 **UX5-PEOPLE** 的 W03（申請、異人核准、生效與撤回）和 W04（離職撤權與工作交接）的正式儲存部分。母卡的相依、宿主接線與最終驗收不變。欄位對應、鎖定、失敗處理與未決事項見[儲存契約](../../../database/proposals/ux-v5/people/people-persistence-contract.md)。

## 版本與範圍

- 分支 `claude/ux5-people-dev-10`，分支點為 `origin/dev` 的 `ce66a284`。開工前查過所有本地及遠端分支，沒有 People 的 PostgreSQL 實作或草稿。
- 程式與測試的 anchor 為 `3ef595a8`，之後只加入本檔與契約文件。完整候選 SHA 以 handoff 的 `CANDIDATE_SHA` 為準。
- 新增 [postgres_repository.py](../../../apps/api/src/modules/people/postgres_repository.py)、[測試](test_ux5_postgres_recovery.py)、契約與本檔，修改 [001_people_projection.sql](../../../database/proposals/ux-v4/people/001_people_projection.sql)。未改 `service.py`、`repository.py`、宿主接線、正式 migration、`app.py` 或產生器。

## 測試環境

每次執行都建立一次性的 PostgreSQL 16+，套用全部正式 migrations 與本提案，每個案例使用自己的資料庫副本。不讀環境 DSN。登入為非特權的 `longhao_m14` 成員。找不到 PostgreSQL 時測試**失敗**，不會略過。

People 服務、HTTP 路由、M07 簽署流程與 repository 都是正式程式。身分、證據登錄、研究報告與憑證登錄是既有的合成實作。

## 驗收對照

| 驗收項 | 案例 | 結果 |
| --- | --- | --- |
| 與 SQLite 語意相同，服務不改 | `test_existing_journeys_run_unchanged_on_postgres` 以 PostgreSQL 重跑 `qa/test_ux_v4_people.py` 的 7 個流程。`test_projection_results_and_replays_match_sqlite` 對兩種儲存送相同命令，比對投影、順序、結果、重播與衝突。 | 8 通過 |
| 重建後內容一致 | `test_restart_keeps_changes_versions_work_history_and_receipts` 分別重建服務、另開程序、重建整個宿主後比對。12 筆命令涵蓋全部五種事件。 | 1 通過 |
| 兩連線裁決同一異動 | `test_two_connections_deciding_one_change_leave_one_decision` 在第一筆提交前確認第二條連線正在等鎖。第二筆為核准或退回時都得到 412，事件沒有增加。另測同鍵同時送出，以及租戶首批命令同時到達。 | 4 通過 |
| 收據歸屬 | `test_receipt_belongs_to_the_original_caller_tenant_and_content` | 1 通過 |
| 中途失敗回滾、證據不可變 | `test_failure_midway_rolls_back_projection_and_evidence` 在寫投影、寫事件、提交、斷線四處失敗，各測首筆與後續命令，之後以原鍵重送成功。另測回呼例外、未開通員工，以及 UPDATE、DELETE、TRUNCATE。 | 10 通過 |
| 跨租戶與安全失敗 | `test_forced_rls_separates_tenants_without_repository_filters` 直接以模組角色下 SQL。另測租戶缺漏、格式錯誤或未知，錯誤登入，以及執行中失去成員資格、權限、RLS 或結構。回應與例外不含連線資訊。 | 12 通過 |
| 重啟後依當下判斷並可追溯 | `test_restart_judges_expiry_reassignment_recusal_conflict_and_departure_now` 每次判斷前都重建服務，並由每筆異動追回提出與核准命令。`test_projection_behind_its_evidence_never_restores_revoked_duties` 確認投影遺失或落後時拒絕，不恢復職權。 | 3 通過 |
| 契約文件 | [people-persistence-contract.md](../../../database/proposals/ux-v5/people/people-persistence-contract.md) | 已列資料對應、交易鎖定、未接線宿主與待核定保留政策 |

## 反例確認

在 `3ef595a8` 的暫存副本各改一處，相關測試都會失敗。

| 改動 | 結果 |
| --- | --- |
| 改用 `origin/dev` 的原提案 | 所選 2 例失敗，repository 因沒有角色授權而拒絕建立 |
| `json` 改回 `jsonb` | 2 失敗。重啟後的歷史順序改變，含 NUL 的理由無法寫入 |
| 移除租戶鎖 | 4 失敗。沒有連線在等鎖，首批命令互相衝突 |
| 移除投影與證據的版次核對 | 2 失敗。離職者的投影遺失後仍可讀取 |
| 移除 TRUNCATE 觸發器 | 1 失敗。證據可被清空 |

## 命令與結果

工作樹根目錄，Python 3.12.3，PostgreSQL 16.2，`PYTHONPATH=.:apps/api/src`。

| 命令 | 結果 |
| --- | --- |
| 修改前 `python3 -m pytest -q -rs tests/modules/people` | 90 通過，0 略過 |
| `python3 -m pytest -q -rs tests/modules/people` | 129 通過（既有 90、新增 39），0 略過 |
| `python3 -m pytest -q -rs qa/test_ux_v4_people.py tests/modules/recovery/test_ux5_people_restore_drill.py` | 36 通過，0 略過 |
| 新測試改走 `initdb`／`pg_ctl` 路徑，選取重啟、裁決競爭、RLS 與證據案例 | 8 通過，0 略過 |
| `validate_docs.py`、`validate_sql.py`、`check_public_repository.py` | 通過。`validate_sql.py` 不含提案，提案另以 pglast 解析通過 |

## 未驗與後續

- hosted CI 尚未執行。CI 沒有安裝 pgserver，會使用 runner 內建的 PostgreSQL。審查時請在 `Module test suites` 的 people 群組確認 129 通過、0 略過。
- 鎖等待逾時、連線池、容量及正式資料庫升降版未測。
- 合併後把 SHA 與契約的「尚未接線」及「待核定的保留政策」接回 UX5-PEOPLE。
