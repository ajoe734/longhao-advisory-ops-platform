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

## 接回核對

[SUBSCRIPTION #688](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/688) 試套 head 為 `7df6d43cddee4292f8e3760f438ca0ecea326d44`。以 git archive 匯出該版，git apply --check、git apply --whitespace=error 與 python3 -m compileall -q apps/api/src/modules/crm 均退出 0，三檔無文字衝突。該版改動 service、source_policy、synthetic_sources、ux_sources 和 consumer。新增 RenewalFacts.renewal_instruction 及 notice_blocker、SourceDecision.renewal_routes 計算屬性。RenewalFacts 由來源 port 供應，資料庫保存既有 facts 和 checks 的評估快照。repository.StoreState、domain、automation 及 plugin 沒有新增儲存欄位。需以實際接回版重跑診斷，尤其原事件及續約判定。

正式落地順序、移除暫存步驟、SQLite 呼叫端、稽核授權、來源設定與 ATTRIBUTION 預覽限制見[契約](../../database/proposals/ux-v5/opportunity/crm-runtime-storage-contract.md)。正式供應者、Windows Edge、正式政策及外部驗收均未執行。本卡未填 operational_acceptance_sha 或 ux_v5_acceptance_report。
