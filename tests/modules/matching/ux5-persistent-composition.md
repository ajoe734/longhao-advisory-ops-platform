# UX5-MATCH-DEV-12 驗證與接回紀錄（歷史版本）

本頁保留 [PR #398](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/398) 當時的結果。候選與獨審 SHA 為 `5b533e2c31f86ccb8daa880f6a4541816797f867`，合併 SHA 為 `85cf832e062498afe41c37aa483580e2467db42f`。[模組 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50803293812/job/156782601516) 實際 checkout `e23f833e583f52c4e2634640680ba7bca4d4c77a`，matching 65 過、0 敗、0 略過，含 8 個另載提案的 PostgreSQL 18.7 案例。以下「本卡」和命令均限於 DEV-12。現行安裝改用 [0008_matching.sql](../../../database/migrations/0008_matching.sql)，新版本結果另見 [DEV-13 驗收紀錄](ux5-matching-migration.md)。

本卡只接回 [UX5-MATCH W05](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的跨程序原請求與歷史證據，沿用 W01 的原鍵重送及版本衝突處理。S03.1 既有評估、選擇與歷史投影，S03.2 釐清及重評，均沿用原 API。未修改母卡、既有候選、前端或外部系統。保留完整 UC-03-A/B/C、整頁重載、跨角色、桌面、端到端及外部驗收。

## 版本與變更

- 獨立工作樹 `codex/ux5-match-dev-12`。fetch 後 base `origin/dev@f4b85534a84d0760cf1936073dae018ae07939c1`，`git merge-base --is-ancestor 4b53c3bc116ac461697e3e91cfceb185825a53b9 origin/dev` 退出 0，已含 DEV-11。起始沒有同名遠端分支、PR 或 pending candidate。
- 起始探針 `2b1cafd613844de6d9d1cf34f8b90b521b6f6557` 的產品程式與 base 相同。租戶交易及註冊 `5abc9fc154489e604cc66e96ce5922b52ba1cb3f`。收據授權反例基準 `0da6de11bf153c811575c9b537fbbf12d2d11c18`，修正 `c73b024ab550495045796815d3c7286ca0e251a8`。實作與測試提交 `5586aa9a131d990db1cf3090f9e0359b20faf58e`。最終 SHA 由 PR head、遠端分支及本卡 handoff 共同指認，避免把測試 anchor 當作審查版本。
- 首輪送審，無既有退修。機器指派與 commit trailer 為 Codex，Git author 沿用共用環境 Claude2，獨審為 Claude。CI、review、merge 各自保留結果與 SHA。
- [repository.py](../../../apps/api/src/modules/kyc_suitability/repository.py)、[postgres_repository.py](../../../apps/api/src/modules/kyc_suitability/postgres_repository.py) 和 [KYC service](../../../apps/api/src/modules/kyc_suitability/service.py) 維護 StoreState 的租戶交易與收據權限。[plugin.py](../../../apps/api/src/modules/kyc_suitability/plugin.py) 與 [matching service](../../../apps/api/src/modules/matching/service.py) 維護正式註冊、租戶、原鍵及 worker 範圍。
- DEV-12 的 SQL 提案與[資料和宿主契約](../../../database/proposals/ux-v5/matching/persistence-contract.md) 列出角色、保護介面、版本格式、部署與回復限制。該版無核心 migration、OpenAPI、事件 schema、共用入口或 CI 變更。提案 SQL 已在 DEV-13 移除。
- H 為[註冊及重現測試](test_ux5_persistent_composition.py)，P 為[隔離 PostgreSQL 測試](test_ux5_postgres_recovery.py)。下表的 P 預期由既有 ci.yml 的 contracts-and-documentation → Module test suites → tests/modules/matching/ 驗證。此文件提交時尚未取得 hosted 結果，以同版 job 的實際 checkout、M03 測試列與 handoff 讀回為準。

## 原始問題及驗收對照

| 觸發與驗收 | 正式路徑與原件 | 舊版重現與修正版檢查 | 證據與限制 |
| --- | --- | --- | --- |
| 重啟後歷史消失 | plugin.register → router_for → staff GET /customers/{customer_id}/portfolio-matching?evaluation_version=1、POST /evaluations | H 的 test_explicit_synthetic_world_is_process_local 以固定來源和同一租戶、客戶、審查員、鍵啟動兩個 spawn 程序。舊版兩次都查到 404、重送 false、各自一筆 run 和 receipt，時間分別為 12:24:01.284317Z、12:24:03.105781Z。修正版僅顯式合成世界維持該對照。 | H 本機確認，P test_restart_preserves_exact_receipts_and_historical_handoff 驗證持久模式第二程序歷史 200、原始 KYC/評估/選擇均重播。 |
| 同鍵與歷史選擇 | MatchingService._command、_record、subscription_input，POST /member/portfolio-matching/selection | 原本只能在同程序重播。P 驗證重啟前後整份 StoreState 相等，兩個匹配命令僅兩次活動、兩筆事件，加一次 KYC 建檔共三筆稽核。profile 改版再重評後，舊期限及原交接、模型、說明、報價版本保留，舊鍵回原件，UC04 不再接受失效交接。 | P restart，H test_closed_codec_round_trip_and_rejections 以原合成流程核對實際模型還原。UC04 未對外送件。 |
| 同鍵異內容、過期版本、權限 | matching/http.py 的 _staff、_member，MatchingService._check_display、_inputs、metrics | P test_denied_replays_and_cross_tenant_routes 驗證不同 action 或選擇 409，舊版新鍵 412，停權、非人員、業務、失去展示權、遺失會員綁定 403，主體不可查 404。B 戶同鍵可獨立建立，A 戶狀態不變。 | P denied，既有 QA 覆蓋重送、授權、ETag 與事件。 |
| 首次同時寫入與完整回滾 | TenantRepository._run、_load、_append_changes | 舊版 RLock 僅涵蓋程序內。P test_first_write_competition 兩程序同步，同鍵一新一重播，異鍵一成功一 412。test_rollback_after_audit_and_outbox 於 workspace insert 前及 deferred commit 注入 DB 故障，驗整筆為空、原鍵可重試，移除資料表期間讀寫都 503。 | P 兩組各兩例。未模擬外部網路 commit 回覆遺失或實際災備。 |
| 非合成啟動與隔離 | M03Host.validate、PostgresRepository._connection、_context_resolver | base 在 test/dev 缺注入仍掛載 KYC，production 因固定假件失敗。H 證實修正後缺宿主或混用一律拒絕。P test_database_scope_protection_and_host_guards 驗假件、未宣告信任、錯誤 DB role、無租戶、跨戶寫入、用途不符及禁止 UPDATE。 | H 與 P。FixturePorts 僅模擬身分、簽署、版本、Profile、目錄、訂閱與保護介面，沒有存取真實資料。 |
| KYC 收據重查目前權限 | KycSuitabilityService._run_command | H test_original_kyc_upload_requires_current_customer_binding 在 0da6de11 的產品碼上新增最小案例，換綁後未拒絕，退出 1。修正後同 actor 換綁 404、變為業務 403，本人仍可取原件，文件僅一筆。 | H 目標重跑退出 0。P 的覆核權撤回與審查員降權驗證原命令不可重播。拒絕的 KYC 操作保留既有安全稽核。 |
| 舊服務與 worker 共用同一交易來源 | KYC HTTP、M03EventConsumer、DocumentScanWorker、DueDiligenceWorker、OutboxPublisher、OcrAutomationService | P test_kyc_and_workers_use_same_tenant_store 從 signed event 去重、建檔、上傳、掃描、送件到 OCR 覆核、核准、適合度例外、refresh、匹配、發布再開新連線讀回 13 個集合。 | P workers。實際掃描、OCR 模型、驗證與 broker 用本庫 fake。 |
| 同候選審查與 CI | 指定 reviewer Claude、PR to dev | 需核對同一 head 的 review、CI、merge 及 merge 後母卡 W05 接回。 | 本卡不授予母卡或外部驗收 PASS。 |

## 呼叫端與限制

[consumer.py](../../../workers/tasks/kyc_suitability/consumer.py) 的 consume 及 [tasks.py](../../../workers/tasks/kyc_suitability/tasks.py) 的三個 worker 使用 atomic/read，原本的 InMemoryRepository 型別註記未作執行期限制。傳入排程綁定的 TenantRepository 即可，無需變動 worker 檔案。[automation.py](../../../apps/api/src/modules/kyc_suitability/automation.py) 同樣以 atomic 保存建議與覆核。RepositoryApplicationGateway 仍是合成投影。SyntheticMatchingInputs、SyntheticWorld、ModuleFacts 與合成訂閱入口依原世界讀取，非合成 M03 不註冊合成世界。正式接線使用同一 host repository 與 runtime.m03_matching，沒有額外讀寫副本。

受信註冊入口不會自動提供正式租戶、簽署、客戶對照、政策、金鑰、資料來源或 broker。資料轉換、正式環境吞吐量、保護提供者及審計整合仍待資料及平台 steward 驗證。未建立產品開發伺服器、瀏覽器伺服器、Docker Compose 或外部整合。

## 可重跑命令與實際結果

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、Node 22.23.5。Python 命令使用 `export PYTHONPATH=.:apps/api/src`。最後回歸從 5586aa9a 開始，1e242b3f 只新增兩份說明，之後只補本節。同一測試重跑不累計。pytest 會提示 Starlette TestClient 的 httpx 棄用警告。

| 命令 | 實跑與退出碼 |
| --- | --- |
| `python3 -m pytest -qs tests/modules/matching/test_ux5_persistent_composition.py --tb=short` | 起始探針 2b1cafd6，1 通過、3 失敗、0 略過，退出 1。test/dev 缺宿主未拒，production 原先拒絕假件，錯誤未指明宿主。5abc9fc1 同四例全過，退出 0 |
| `python3 -m pytest -q tests/modules/matching/test_ux5_persistent_composition.py -k original_kyc --tb=short` | 0da6de11 加新反例 1 失敗，退出 1。c73b024a 1 通過，退出 0。各排除 10 例 |
| `python3 -m pytest -q tests/modules/matching --tb=short -rs` | 57 通過、0 失敗、8 略過，退出 0。P 的 8 例僅在 hosted GitHub Actions 建立隔離 PG16+ Unix socket，執行既有 migration 與本提案，無 PG 執行檔時 hosted 直接失敗 |
| `python3 -m pytest -q tests/modules/kyc_suitability --tb=short` | 34 通過、0 失敗、0 略過，退出 0 |
| `node --test tests/modules/matching/*.test.mjs` | 95 通過、0 失敗、0 略過，退出 0。記憶體建置與 DOM 回歸，無實機驗收 |
| `python3 scripts/validate_contracts.py` | 240 operations、407 schemas、64 events、447 正例、475 負例，退出 0 |
| `python3 scripts/validate_sql.py` | 核心 9 份、2712 statements，退出 0。當時另以 pglast.parse_sql 解析提案 8 statements，退出 0 |
| `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py`、`python3 -m longhao_platform.main --check` | 各退出 0。文件 224 案追蹤，公開倉庫定向檢查 2028 檔，合成環境 14 模組載入、0 broken |
| `git diff --check f4b85534...HEAD`、比對本卡 write_scopes 與 git diff --name-only、檢查兩份文件相對連結 | 各退出 0，10 個准入路徑一致、19 個連結有效 |
| `python3 -m pytest -q qa/test_ux_v4_matching.py qa/test_platform_runtime.py qa/test_synthetic_world.py --tb=short` | 35 通過、0 失敗、0 略過，退出 0，含匹配 8 例 |

最初一次將 tests/modules/kyc_suitability 與 qa/test_ux_v4_matching.py 放在同一 pytest 程序，兩邊的 conftest 名稱衝突，收集錯誤 2 件、退出 2。依既有 CI 分開執行後如表。Hosted 要確認 P 所有案例、實際 runner PostgreSQL 版本及 65 項 matching 測試結果。獨立的 database-runtime-and-isolation job 只檢查共用資料庫，無法單獨證明此提案。
