# UX5-COMPLIANCE-DEV-12｜UC-18 命令持久化與查原驗證

> 本文保留 DEV-12 歷史結果。DEV-13 起只套用[編號 migration](../../../database/migrations/0006_compliance.sql)，測試不再追加提案或表權限。重現與現行命令見[DEV-13 驗證紀錄](ux5-compliance-migration.md)。

本增量接回 [UX5-COMPLIANCE](../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md) W01 素材修訂與核決、W02 使用證據、W03 撤回與政策演進、W04 政策看板。涵蓋 S18.1–S18.3 的既有後端及查原呼叫端。未變更母卡、其候選、前端、外部專案或正式設定。

## 基準與歸屬

- 指定工作樹 codex/ux5-compliance-dev-12。啟動點 `1e18ee78fd9fb03200f274a88034561766178d8d`，確認含 [DEV-11 #344](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/344) 合併 `98cb588857420bcde82422de078aa3d0b9f27726`。查無本卡已發布分支、PR、候選或 CI，git fetch origin 後 git merge --ff-only origin/dev 至 base `7bafa35ee6af793308ed72f621426c6fdcfd80ba`。新增的 [OPS #395](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/395) 提供相鄰的 PG 交易與測試組裝參考。
- 初次交審，無前輪退修。Codex 獨立實作，首筆重現 `48a0c4491d3852015c9c7ca92d965af4b1e018c3` 的 Git 作者沿用工作樹預設 Claude2，該提交由本次 Codex 執行，LLM-Agent 為 codex。已發布歷史保留，後續逐筆指定 Codex。Claude2 未參與撰寫，依原生容量排程獨審。
- 程式與 SQL head `b6a3bac435b4e85e1229bdfe6bc53b32bdfa00f0`，其後只補兩份文件及修正一項測試例外型別。含文件的完整候選以本卡 handoff 的 CANDIDATE_SHA、遠端分支及 PR head 三者同值為準。reviewed、CI checkout、merge SHA 各自記錄。

## 修改與驗證對照

| 觸發與驗收 | 正式路徑與變更 | 案例、斷言與證據界線 |
| --- | --- | --- |
| 舊版重建 runtime | [重現與回歸](test_ux5_postgres_recovery.py) test_memory_restart_loses_aggregate_and_original_receipt | A 直接 bootstrap、註冊正式模組、合成附件經 CommandBus 建素材 v1，原鍵 accepted。新 runtime 查不到素材且 unknown。只重現舊行為，在顯式記憶體模式保留對照。 |
| 儲存選擇與失聯 | [repository.py](../../../apps/api/src/modules/compliance/repository.py) ComplianceConfig、repository_for，[http.py](../../../apps/api/src/modules/compliance/http.py) register、mutate、lookup_receipt | test_configured_outage_and_gates 用不存在的私有 socket。登入缺失 401，建版、改版、三種 GET 與查原 503。設防誤用 runtime.commands 與 runtime.store 的探針，驗無降級。拒絕空配置與 production 合成，關閉合成仍禁止命令，服務能力維持關閉。C、D。 |
| 七命令和公開契約 | [service.py](../../../apps/api/src/modules/compliance/service.py) execute、command_payload、queue、material、policies、_policy、lookup_command_receipt，重用原 handler、People、CommandBus 和 [收據比對](ux5-command-receipts.md) | test_seven_command_http_sequence_on_synthetic_fixture 經正式 TestClient 走 CREATE、REVISE、SUBMIT、DECIDE、USE、PROPOSE、POLICY_DECIDE。兩筆素材，第一筆到 v6，制度看板由 1 到 11。使用時凍結四份 v1 引用，後續契約改版與素材撤回不覆寫。原鍵查原清空 allowed_actions，重播維持原 200/201、ETag 與回應，異文 409，查原 unknown。C、D 為合成 HTTP。 |
| 不同程序共用 PG | [postgres_repository.py](../../../apps/api/src/modules/compliance/postgres_repository.py) scope、execute、_prior、receipt、materials、_audit、_outbox | H 的 test_postgres_cross_process_original_receipts 以兩個 spawn 子程序重跑上述流程。第二程序沒有原合成附件，核對舊收據、事件 ID、原回應、看板及分頁。逐筆 JOIN 驗四表 xmin、成功筆數、指紋、狀態碼、稽核鏈、事件序號及 correlation。 |
| 撤權、跨人、跨租戶、獨立核決 | 同一 scope 查 core.actor，取鎖後重核 People，拒絕稽核另記。清單不需額外讀取 core.audit_event | H 的 test_postgres_current_authority_and_isolation 核對同租戶換人查原、同鍵不同人、他租戶同人與游標隔離、素材和政策自核拒絕、撤回角色、停用及 People 調職。普通 M14 連線驗 RLS、無修改權，拒絕特權、錯模組、解除 FORCE。D、E 另覆蓋合成授權。 |
| 缺證和過期 | _prior 檢查完成、期限、定位、歷史及事件。原鍵查詢不分派命令 | H 的 test_postgres_expired_incomplete_and_missing_evidence 分別注入未完成、過期、遺失定位及缺歷史。最新版 v2 仍存在時查原須 unknown，重送不可重建，四表無增量。 |
| 兩連線同鍵和同版 | _lock 先鎖原鍵，再鎖政策及素材 | H 的 test_postgres_competing_connections 等到兩個 backend 均在等待鎖。同鍵建案一筆提交一次重播，不同鍵同版送審為 200 與 412，只有贏家可查原，事件序號 1、2。 |
| 四階段及提交失敗 | DEV-12 當時的法遵提案（已移至正式 0006） 和[儲存契約](../../../database/proposals/ux-v5/compliance/persistence-contract.md) | H 的 test_postgres_rollback_at_every_write_and_commit 依序在 audit、outbox、receipt、revision 和延遲提交注入錯誤，四表須全空且查原 unknown，移除故障後原鍵可首送。C、D 的 test_offline_proposal 只驗正式 0001–0005 加提案、四外鍵及 RLS 旗標。 |
| 指定獨審與 CI | GitHub bus 和 Claude2 核對候選 | H 與 reviewer 結論須核對同一候選。母卡 UI、真實權威附件、公司核定、正式 migration、部署、E2E-06/07 及外部驗收維持原責任。 |

## 可重跑命令

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、Node 22.23.5。以下組別有重疊，不能加總。

```bash
export PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONPATH=.:apps/api/src
T=tests/modules/compliance/test_ux5_postgres_recovery.py
check_cases() { python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs "$@"; }
# A 和 C，分別在重現提交及 PG 案例補齊後
check_cases "$T"
# B，接線回歸
check_cases "$T" tests/modules/compliance/test_ux5_receipt_native_http.py qa/test_ux_v4_compliance.py
check_cases tests/modules/compliance/test_ux5_{command_receipts,command_recovery,policy_applicability,principal_projection,withdrawal_impact}.py \
  qa/test_module_integration.py qa/test_synthetic_identities.py qa/test_event_ordering.py qa/test_platform_runtime.py
# D，程式與測試定版
check_cases tests/modules/compliance qa/test_ux_v4_compliance.py qa/test_module_integration.py \
  qa/test_synthetic_identities.py qa/test_event_ordering.py qa/test_platform_runtime.py
# E，既有前端與 HTTP 互通
node --test tests/modules/compliance/ux5-principal-projection.test.mjs
(cd apps/admin && ./node_modules/.bin/vite build --configLoader runner)
node --test --test-concurrency=2 --test-reporter=tap tests/modules/compliance/ux5-*.test.mjs
# F，契約與文件
python3 -B scripts/validate_sql.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
git diff --check 7bafa35ee6af793308ed72f621426c6fdcfd80ba
git diff --exit-code b6a3bac435b4e85e1229bdfe6bc53b32bdfa00f0 HEAD -- apps/api/src/modules/compliance \
  database/proposals/ux-v5/compliance/
```

## 實跑紀錄

| 組別 | 通過 | 失敗 | 略過 | 版本與退出碼 |
| --- | ---: | ---: | ---: | --- |
| A | 1 | 0 | 0 | 重現提交 48a0c449，exit 0。未用 HTTP 或 PG。 |
| B | 23、81 | 0 | 0 | `a79a0a72b39d45d6a8c6ed7f42e231fc582335ee`、`0e9331547b25b0547b51601cc1326d0b7ada6456`，各 exit 0。 |
| C | 4 | 0 | 5 | `bcdabb56f0dc0020dc2e5f86c39f9f23ad751bd6`，exit 0。PG 16.2 單程序 DDL 1 過，其他三項為記憶體重現、斷線與合成 HTTP。五項多連線 PG 本機跳過。 |
| D | 106 | 0 | 5 | 程式定版，365.06 秒，exit 0。略過同五項多連線 PG，Starlette 提示 TestClient 的 httpx 棄用。 |
| E | 6、233 | 0 | 0 | 程式定版，兩次 Node 各 exit 0。Vite 建置 exit 0，有單一 JS 檔大於 500 kB 的提示。使用 TestClient 和 jsdom，未啟動瀏覽器或預覽服務。 |
| F | 6 | 0 | 0 | 補入本文的 `9452413c14811cfe65504983783c1017e99069e7`，各 exit 0。共用 SQL 9 檔 2712 條，提案另由 D 驗。契約 240 操作、407 schemas、64 事件、447 正例、475 反例。文件 224 案、182 追溯列，公開倉庫 2021 檔。 |

七命令合成案例第一次執行因測試直接迭代 service_gates 物件而失敗，exit 1。依契約讀取 service_gates.items 後，單項 1 過、exit 0，修正已收入 `c13bb208cb46c653631d0d61db6d38a601a3975e`。文件檢查首次於 `0d93d2d08e8c7cd5c6d0a51783f5502ce339ed5d` 因本文尚未加入而報斷鏈，exit 1。

交審前 fetch 得 origin/dev `f4b85534a84d0760cf1936073dae018ae07939c1`，新增 M01 customer identity 工作與本卡八檔無交集，保留已推歷史及原基準。

H 由既有 [CI](../../../.github/workflows/ci.yml) contracts-and-documentation 模組迴圈執行。核對 tests/modules/compliance/ 區段的五行 UC-18 節點名稱、PG 版本及 pytest 結果。各節點獨立 initdb、私有 Unix socket、無 TCP。僅臨時庫的 postgres 做建置、合成人員、故障注入、核對及拒絕特權登入反例，應用用 uc18_test 切 longhao_m14。合成稽核鏈只模擬前筆摘要權威。未替換 PostgreSQL repository、命令處理或核心表。database-runtime-and-isolation 只驗正式 migrations，不能替代本卡五項。CI 實際結果與獨審以同候選的 PR 和任務紀錄為準。

### PR #397 第一次 hosted 檢查與修正

[CI 50799825103](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50799825103/job/156770818573) 對應交審前分支 head `f57f93465170540d96cb49294f17a724e4ea10d8`，模組工作 checkout `ffa3674628724ac64244af094bac9e4d719ca7d2` 是 PR 測試合併版。ux5-uat、database-runtime-and-isolation 通過，contracts-and-documentation 的模組迴圈 exit 1。法遵 47 過、1 敗、0 略過。PostgreSQL 18.7 五項連線測試 4 過、1 敗、0 略過。跨程序、撤權與隔離、兩連線競爭及故障回滾已執行通過。缺證案例在查驗歷史刪除防護時失敗，未完成最後的遺失版本驗證。

[0001_domains.sql](../../../database/migrations/0001_domains.sql) core.reject_evidence_mutation 明訂 SQLSTATE 23514。該測試以 postgres 刪除第一版被正式 trigger 拒絕，卻預期一般 RaiseException。以 `python3 -B -c "from psycopg.errors import lookup, CheckViolation; assert lookup('23514') is CheckViolation"` 核對 exit 0，修正為精確比對 CheckViolation 與該表錯誤訊息。保留拒絕刪除、隔離庫缺歷史注入、原鍵 unknown、不得重送及無額外事件的斷言。產品與 SQL 未變。新 head 以 [PR #397](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/397) 及同 SHA handoff 記錄新 CI run、實跑數與獨審結果，前次結果不抵充。

修正後重跑 C 專項，4 過、0 敗、5 項 hosted PG 略過，exit 0，86.73 秒。單程序 DDL 通過，實際刪除拒絕與後續缺歷史情境須由 hosted PG 重跑判定。
