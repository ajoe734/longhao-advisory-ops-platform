# UX5-OPPORTUNITY-DEV-5｜M10 PostgreSQL 診斷紀錄

本卡接回 [UX5-OPPORTUNITY](../../project/ux-v5-workpackets/UX5-OPPORTUNITY.md) UC-11 的儲存與復原。交付只涵蓋 [補丁](../../project/ux-v5-evidence/UX5-OPPORTUNITY/crm-postgres-host.patch)、[補充 SQL](../../database/proposals/ux-v5/opportunity/crm-runtime-storage.sql)、[儲存契約](../../database/proposals/ux-v5/opportunity/crm-runtime-storage-contract.md)、[診斷](test_ux5_crm_persistence.py)、[PG16 工作流程](../../.github/workflows/ux5-opportunity-pg16.yml)與本文。未改正式宿主、原卡候選、ci.yml、共用 migration 或 tests/modules。

## 版本與重跑

- 分支 `codex/ux5-opportunity-dev-5`，開工時 origin/dev 與 merge base 均為 `cd2aae3afd514c33dc0ace52c0a6bfc90af3cece`。同庫開放 PR 及草稿未找到本卡六檔的既有交付。保留原卡 #567。
- 含全部實作與 31 案的 head 為 `0623d62bb205c28fc8e813cef5c3284f65d250a7`。[PG16 run 52476442915](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52476442915/job/162340229568) 於 Ubuntu 24.04、Python 3.12.16、PostgreSQL 16.16 退出 0，31 通過、0 略過、0 失敗、0 錯誤。兩則套件棄用警告。[同版證據](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52476442915/artifacts/18124688997) 含 checkout.txt、postgres.txt、server.json、junit.xml。
- 本文加入後重新取得 [PR #724](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/724) 的完整 head、快檢、PG16 job 與 artifact，記在該 PR 和同 SHA handoff。歷次 anchor 的結果只用來定位。獨立審查由 Codex2 執行，核准後由 GitHub bus 跑同候選完整 CI。不得以草稿、其他 SHA 或本報告代替該結果。

在乾淨候選 checkout，安裝 requirements-dev.txt 和 apps/api，使用非 root 的 PostgreSQL 16 runner。從根目錄單獨啟動 pytest。工作流程使用 PR head SHA，不接受合併預覽 SHA。

```bash
export CANDIDATE_SHA="$(git rev-parse HEAD)"
out="$(mktemp -d)"
export M10_PG_PROOF="$out/server.json"
python -m pytest -q -p no:cacheprovider --tb=short tests/diagnostics/test_ux5_crm_persistence.py --junitxml="$out/junit.xml"
git diff --check cd2aae3afd514c33dc0ace52c0a6bfc90af3cece HEAD
```

測試執行 git archive HEAD，在私有暫存目錄驗證並 git apply，確認匯入路徑指向該副本。每次 initdb 只開私有 Unix socket，清除 PG 環境設定，每案複製已套 0001–0010、合成 seed、M10/001、M10/002、source-case-facts 及兩次補充 SQL 的資料庫。只補合成 actor、customer 與舊 seed 缺少的期限和名單欄位。正式 API 以 TestClient 在程序內呼叫，外部來源、身分、付款事實和發布目的地都是合成資料。整套無正式 DSN、外部請求、付款或客戶通知。

## 驗收與退修盤點

| 觸發情境與基準缺口 | 修正與實際驗證 | 31 案結果 |
|---|---|---|
| 基準 plugin.register 忽略 m10_database_url。對 test runtime 設空字串後仍建立 InMemoryRepository | 補丁 plugin._resolve_repository 遇空值或衝突失敗。檢查已綁定實例、異租戶 principal、production 合成拒絕、RLS 失效 HTTP 503 | 4 通過 |
| 基準沒有 PG 的 S11.1、S11.2 路徑 | test_http_source_assignment_contact_close_and_recovery 經 /api/v1/crm 送 S07 三事件、兩分派、一排除。驗證權限、聯絡、到期待辦、重啟、重送、同鍵異內容、舊版及結案後回讀 | 1 通過 |
| SQLite pickle 無法證明 PostgreSQL 型別或未知欄位行為 | FIELDS 逐欄比對 28 個 StoreState 集合與 32 個巢狀 dataclass。逐欄往返，含錯誤收據、兩筆同時聯絡、轉介及自動化草稿。破壞版本、移除或新增欄位、未知錯誤、索引不符皆拒絕 | 9 通過 |
| 原來源 SQL 未實證應用角色及 RLS | 兩租戶、無租戶、錯誤模組、superuser、BYPASSRLS、缺 FORCE、新增寬鬆政策、撤回權限、異租戶鍵／值／FK／巢狀義務。資料庫拒寫、讀不到他戶列 | 4 通過 |
| 併發重送、過期更新、程序中斷 | 兩組獨立宿主共用 PG，以相同鍵跑一個來源批次。兩個不同鍵爭同版本只一筆成功，另一筆 412。另一案實際等收據寫入阻塞，終止該測試連線、立即停機重啟、重送同鍵 | 2 通過 |
| 交易中任一寫入失敗 | 七個 AFTER INSERT 故障點逐一覆蓋機會、聯絡、audit、outbox、inbox、冪等紀錄和完整回應。核對事前快照及資料庫零殘留。HTTP 拒絕稽核是服務另開的交易 | 7 通過 |
| worker、重送與收件次序 | plugin 註冊的掃描器重建後兩次只一筆待辦。M01 撤回同意事件併發僅套用一次，假發布器重建不重送。M02 亂序收件補齊前序後沿用原收件列，序號 2 仍保有原版本 7 | 3 通過 |
| PG16 將 IN 輸出為 ANY，M10/001 對舊檢查的搜尋遺漏 | 單使用者 PG16.2 查 pg_constraint 確認兩組新舊條件並存。補充 SQL 保留原提案較寬的欄位限制。實跑留存機會、無效種類拒絕、原核定歸因沖回及重送 | 1 通過 |

`2126c001e991ed616fc8c6251f9623f164ee28fc` 的 [首次完整競爭及中斷測試](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52475040319) 為 26 通過、0 略過、2 失敗。增加欄位限制測試的 `3ccdfd19a0e362c6db9daec7bcb49f4a0e4be725` 為 27 通過、0 略過、相同 2 失敗。兩次是同一輪開發診斷。最小重現為經 HTTP 產生一次 S07。longhao_platform/http.py 的 world.tick 同時交付兩個 opportunity_changed 與一個 source_generation_recorded，故一筆成功命令有四筆稽核。原斷言把三筆消費紀錄當成重複命令。改用 check_generation_audits 逐項核對命令結果、消費動作、收件結果及事件 ID 集合，不動業務或 relay。[修正後](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52476041816) `aa051456443653868af71423ce77ecfa9ec4b9c7` 為 30 通過、0 略過、0 失敗，加入亂序案例後為上列 31 案。

## Codex2 第一輪退修與逐項回歸

退修來源為本卡 2026-12-29 08:55:46 UTC 的 Codex2 reopen。原候選 `50e0e1aaf4ddad6344d680283442d49f1c8f72fd` 的 [31 案](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52476938152/job/162341851564) 未涵蓋下列缺陷。先提交重現，`git diff --name-only 50e0e1aa d435a636` 僅列診斷 Python 檔。重現與修正均在同庫 PR 以本文上方 pytest 命令執行，使用正式提案與補丁、合成資料。

| 階段與完整 SHA | PG16.16 工作與證據 | 通過 | 失敗 | 略過 | 錯誤 | pytest 退出碼 |
|---|---|---:|---:|---:|---:|---:|
| 重現 `d435a636e0e8a9e96a0f6bb15e2698d81ec7fa60` | [52488522429](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52488522429/job/162380512620) [JUnit](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52488522429/artifacts/18131830432) | 30 | 11 | 0 | 0 | 1 |
| 修正 1、2、4 `f3cfb06a5dd290d5d46e3d879a99aa6de90663cc` | [52489629861](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52489629861/job/162384220536) [JUnit](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52489629861/artifacts/18131462216) | 35 | 6 | 0 | 0 | 1 |
| 再修正 5、6 `a6ab98bbd26bd7e4f60cff2ecec7370451f194ae` | [52489870558](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52489870558/job/162385041386) [JUnit](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52489870558/artifacts/18132241228) | 41 | 3 | 0 | 0 | 1 |
| 再修正 3 `ff8be72072572ac77881b470ddf3f6521c0f712f` | [52490193494](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52490193494/job/162386116528) [JUnit](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52490193494/artifacts/18131578081) | 46 | 0 | 0 | 0 | 0 |

每輪均解開 artifact，比對 GitHub digest、checkout.txt、server.json、postgres.txt、junit.xml 及 job 退出結果。上表最後一輪 SHA-256 為 `1a42d78eee2dd6c506ee437b8d78ceb9c99177a52fc39bb125debd944d630b39`。本輪新增的 15 案與先前 31 案一起跑。最終文件提交後的候選與同版快檢、PG16 結果另見 [PR #724](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/724) 和原卡 handoff。

| Codex2 退修與重現路徑 | 舊版失敗 | 修正位置與 PG16 回歸結果 |
|---|---|---|
| 1　WorklistSweepWorker.run_once 及 /crm/sources/S07/generations | 同客戶兩申請重掃拋 StaleVersionError，兩個新訊號接回既有機會回 412 | postgres_repository._SweepItem、_Unit._advance 逐版 CAS。test_two_applications_resweep_and_reject_stale_versions 驗證重啟後一列 v4，拒絕 v3、v4、跳至 v6。test_multiple_signals_keep_every_opportunity_version_and_event 驗證事件 v1–4、同鍵重送和舊 If-Match 拒絕。2 通過 |
| 2　CrmService._audit 注入 +08:00 時鐘 | 第一次重讀即因 event_hash 不同拒絕整個租戶 | storage_codec.encode 統一 UTC。test_audit_offset_and_utc_match_after_reopen 跨兩個 repository 再寫入並查實體時間與雜湊。1 通過 |
| 3　主管核定活動子集後重送及退款 | 僅選 B、A 晚於成交、未列清單而 A 不合格三案均誤存 A | plugin.PostgresCrmService、domain.Conversion、crm.conversion.qualifying_activity_ids、_Unit.load／flush 保留核定時的活動。test_policy_selected_activity_survives_refund_and_replay 另驗缺 owner_since、多筆核定去重、重送不重查、缺核定子集回滾、沖回後不得改寫。5 通過。共用服務移交前的 v1 篩選重述與移除步驟見契約 |
| 4　consents 巢狀 JSON 更新 | 1 改成 true 或 1.0 讀回仍為 int | postgres_repository._same／_changes 改用型別可區分的比較。test_nested_json_type_changes_survive_reopen 逐步重開並比對型別和值。2 通過 |
| 5　領取後中斷或外部已接受而本地未回寫 | 到期後重建 worker 仍 processed=0 | workers/tasks/crm/tasks.py 的 OutboxPublisher 在補丁內新增到期領取與查詢。test_interrupted_outbox_lease_reconciles_before_resend 確認未到期不可搶、重啟雙工競爭僅一次發布及舊持有者失效。test_expired_lease_unknown_lookup_never_blindly_republishes 確認未知結果退避。3 通過，僅合成 bus |
| 6　異租戶 FK | 舊測試先因缺少 work_item_by_dedupe 得 persistence_inconsistent | 保留 repository 的鍵值、payload、annual obligation 檢查。test_database_rejects_foreign_reference_only 以 longhao_m10 和各自合法的客戶寫入。同租戶成功，跨租戶分別得到 work_item_tenant_id_opportunity_id_fkey、fk_m10_source_contract 的 ForeignKeyViolation，失敗租戶零殘留。2 通過 |

本輪補丁只在隔離副本改變正式模組。新增 Conversion.qualifying_activity_ids 為內部欄位，公開回應仍提供累積 evidence_activity_ids。未改 HTTP、事件 schema、RBAC 或 SUBSCRIPTION 的五個檔案。舊核定資料的回填、正式授權、供應者查詢與事件去重仍須接回時驗證。獨立審查、完整 CI、合併及外部驗收各自另記。

## 接回核對

[SUBSCRIPTION #688](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/688) 試套 head 為 `7df6d43cddee4292f8e3760f438ca0ecea326d44`。以 git archive 匯出該版，git apply --check、git apply --whitespace=error 與 python3 -m compileall -q apps/api/src/modules/crm 均退出 0，第一輪的三檔與本輪包含 domain.py、workers/tasks/crm/tasks.py 的五檔均無文字衝突。本輪在固定基準、ff8be720 及 #688 分別以獨立的暫存 Git 根目錄執行，五個套用後的檔案逐一比對 SHA-256 相同。該版改動 service、source_policy、synthetic_sources、ux_sources 和 consumer。新增 RenewalFacts.renewal_instruction 及 notice_blocker、SourceDecision.renewal_routes 計算屬性。RenewalFacts 由來源 port 供應，資料庫保存既有 facts 和 checks 的評估快照。#688 本身沒有新增 repository.StoreState、domain、automation 或 plugin 儲存欄位。需以實際接回版重跑診斷，尤其原事件及續約判定。

正式落地順序、移除暫存步驟、SQLite 呼叫端、稽核授權、來源設定與 ATTRIBUTION 預覽限制見[契約](../../database/proposals/ux-v5/opportunity/crm-runtime-storage-contract.md)。正式供應者、Windows Edge、正式政策及外部驗收均未執行。本卡未填 operational_acceptance_sha 或 ux_v5_acceptance_report。
