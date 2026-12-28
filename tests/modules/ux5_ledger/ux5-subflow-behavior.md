# UX5-LEDGER-DEV-10　UC-15-A、B、C、E、F 子流程逐案行為驗證

> **後續狀態（UX5-LEDGER 母卡）**：G1 至 G23 與 P1、P2 已在母卡分支處理，現況見[差異表](../finance/ux5-ledger-difference.md)。原本的 strict xfail 已移除，對應測試改名為 `test_fixed_…`。付款批次與成本紀錄尚未持久化。以下是 DEV-10 當時的紀錄，執行結果與程式行號不再更新。

接回 [UX5-LEDGER 工作包](../../../project/ux-v5-workpackets/UX5-LEDGER.md)第 4 節，對應 W01 至 W05。原卡 UX5-LEDGER 的狀態、候選與外部驗收不變。

**十五案都有對應，但不能視為全部驗收通過。** A、B、C、F 的十二案有通過的測試，各自仍可能帶有缺口。E 的三案目前沒有產品功能，只有缺口紀錄。缺口共 23 項（G1 至 G23），另有兩項正式組裝缺口（P1、P2）。

建議先處理已會產生錯誤帳務結果的缺口：

- G6：全年預收會在第一個月全數認列。
- G11、G17：關帳後仍可過帳到原期間。同月還有分錄未匯出，月結仍顯示 `closed`。
- G9：不存在的認列政策可以過帳，該月直接顯示可匯出。
- G21、G22：退回一次認列批次，或外部退回一次匯出，該月就無法再關帳。

本卡只新增測試與本文，未改產品程式、契約或 CI。

## 版本與執行結果

- 分支 `claude/ux5-ledger-dev-10`（PR #497），已合併 `origin/dev@eb30f0aaf0924cece3ebab07d667b8aa28dcc87e`，其中包含 PR #494（`9f242240`）。
- 測試實跑版 `e2aa214657b661f9f152c4cbc3a4abac8159a8b3`，2026-12-24 執行，其後只提交本文。候選完整 SHA 記於 PR head 與 handoff 的 `candidate_sha`。
- 上一個候選 `9d236bcb04143bb0e1a690ca11a1ef72a141e210` 的 hosted CI 為兩項通過、`ux5-uat` 失敗。原因是 `agora_review` 與 `compliance` 各有一個測試未登錄 PG 16 清單，已由 PR #494 補登。本次合併後，測試檔內容與該候選相同。
- 環境為本 VM，使用專案 `.venv`，Python 3.12.3、pytest 9.2.0。全用合成資料與程序內 HTTP，未啟動伺服器、瀏覽器或 Compose，也未連外部金流。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
T=tests/modules/ux5_ledger/test_ux5_subflow_behavior.py
# PG 16 儲存測試清單的離線檢查
python3 -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
# 本卡案例，以及驗收指定的另外兩套
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/ux5_ledger
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/finance_control
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/payables
# 三套以外的引用案例
python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_finance.py tests/diagnostics/test_ux5_bonus_refund_chain.py \
  tests/diagnostics/test_ux5_finance_control_persistence.py::test_the_service_imports_one_file_twice_but_the_database_does_not
# 重現全部缺口並顯示實際輸出。單項重現時改加 -k <測試名稱>
python3 -m pytest -q --runxfail --tb=line -p no:cacheprovider $T
```

| 命令 | 退出碼 | 通過 | xfail | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `covers_all_storage` | 0 | 1 | 0 | 0 | 0 |
| `ux5_ledger` | 0 | 11 | 31 | 0 | 0 |
| `finance_control` | 0 | 53 | 0 | 0 | 0 |
| `payables` | 0 | 119 | 0 | 0 | 0 |
| 三套以外的引用案例 | 0 | 9 | 0 | 0 | 0 |
| 缺口重現（`--runxfail`） | 1 | 11 | 不適用 | 31 | 0 |

通過的 11 例來自 10 個函式，31 個 xfail 來自 27 個函式。每個 xfail 都設 `strict=True` 且只接受 `AssertionError`。前置步驟失敗會丟出其他例外，不會被算成缺口。已逐一核對 `--runxfail` 的失敗行：31 個都停在該測試最後一行的缺口斷言，27 個函式也各只有這一個斷言。產品修好後該例會變成失敗，提醒移除標記。

同一候選的 hosted CI 與 Antigravity2 獨審由候選流程記錄，本文不預填。沒有做「改壞產品碼看測試是否失敗」的檢查。

## 十五案對照

- 測試名稱省去 `test_`。沒有註明檔案的都在 [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)。
- **既有**表示直接引用，已核對斷言，沒有重寫。
- `uat` 指 [test_m14_uat.py](../finance_control/test_m14_uat.py)，`currency` 指 [test_ux5_revenue_currency.py](../finance_control/test_ux5_revenue_currency.py)，`v4` 指 [test_ux_v4_finance.py](../../../qa/test_ux_v4_finance.py)，`http` 與 `commands` 指 payables 的 [test_http.py](../payables/test_http.py) 與 [test_commands.py](../payables/test_commands.py)。
- `service.py`、`traceability.py` 位於 `apps/api/src/modules/finance_control/`，`payables/` 位於 `apps/api/src/modules/payables/`。

### UC-15-A　應收、金流與銀行對帳

| 案例與設計步驟 | 測試 | 結果 | 程式位置 |
| --- | --- | --- | --- |
| **N01** 1 自動配對，只有差異進待辦 | `a_n01_a_matching_receipt_settles_itself_and_a_resent_command_adds_nothing`；既有 `uat` `uat_m14_001`、`001b` | 通過；缺口 G1 | `service.py:321`、`:461` |
| N01 2 並排契約、金流與銀行明細 | 同上，核對本金、費用、淨額與原檔雜湊；既有 `v4` `uc15_original_receivable_bank_fees_and_close` | 通過 | `service.py:643`、`:655` |
| N01 3 查原交易並配對 | 既有 `v4` `uc15_settlement_control_totals_and_reviewed_link` | 通過 | `service.py:717` |
| N01 4 覆核後更新收款事實，不直接開通 | 既有同上，製單者送核得 403；本卡核對只送出一則收款事件 | 通過；缺口 G2 | `service.py:670` |
| **E01** 已通知但銀行未結算 | `a_e01_a_notified_receipt_waits_for_the_bank_without_charging_again` | 通過：不能再收款，結算到達後接回原應收。待結算以空的 `settlements` 表示，畫面文字未驗 | `service.py:268`、`:461` |
| **E02** 短款、溢收、第三人付款 | `a_e02_a_different_amount_is_held_until_the_original_receipt_is_verified`（短款、溢收各一） | 短款與溢收的暫不強配通過；缺口 G3、G4、G5 | `service.py:362`、`:693` |

### UC-15-B　期間認列與調整

| 案例與設計步驟 | 測試 | 結果 | 程式位置 |
| --- | --- | --- | --- |
| **N01** 1 分列現金、預收與本期履約 | `b_n01_service_after_a_termination_is_left_out_without_waiting_for_a_refund`；既有 `uat` `uat_m14_002` | 通過；缺口 G6、G23 | `service.py:762`、`traceability.py:46` |
| N01 2 終止後停止排程，不等退款 | 同上 | 整月未履約者通過；缺口 G6、G7 | `service.py:804` |
| N01 3 對照原憑證並預覽 | 既有 `currency` `single_currency_posts_only_reviewed_schedules_once`（含試算） | 認列試算通過；憑證調整見 G11 | `service.py:863` |
| N01 4 異人核准後入帳 | 既有同上，核對版本、分錄平衡、事件數與重送零寫入 | 通過；缺口 G8 | `service.py:934` |
| **E01** 起訖日或政策缺失 | `b_e01_a_missing_period_or_effective_date_stops_recognition_until_supplied` | 日期缺失通過，補齊後以新批次入帳，原批次不變；缺口 G9、G10 | `service.py:807`、`:962` |
| **E02** 調整涉及已關帳期間 | `b_e02_a_refund_after_the_close_adds_a_journal_and_keeps_the_closed_figures` | 退款調整通過：引用原認列並新增分錄，舊帳不變；缺口 G11 | `service.py:1580` |

### UC-15-C　請款、驗收、應付與出款

| 案例與設計步驟 | 測試 | 結果 | 程式位置 |
| --- | --- | --- | --- |
| **N01** 1 建立請款並引用憑證與驗收 | 既有 `http` `real_router_and_historical_replay`；`commands` `originals_receipts_and_financial_audit` | 通過，四個命令各重送一次皆零寫入 | `payables/service.py:149` |
| N01 2 主管核對支出、預算與帳戶 | 既有 `http` `current_identity_before_receipt_and_tenant_isolation`；`commands` `budget_and_account_block_submission`、`trial_controls` | 通過，自核與越權得 403 | `payables/domain.py:68` |
| N01 3 建立付款批次；4 非製單人核准出款 | `gap_c_n01_an_approved_payable_enters_a_payment_batch` | **未達成**，缺口 G12 | 無對應程式 |
| **E01** 缺驗收或重複發票 | 既有 `http` `missing_evidence_recovery_and_no_implicit_policy`；`commands` `new_source_versions_invalidate_submission_and_preserve_evidence` | 缺驗收與同一憑證重複請款通過；缺口 G13 | `payables/domain.py:22` |
| **E02** 帳戶剛變更或付款未知 | `c_e02_a_changed_account_stops_the_claim_until_it_is_verified_again` | 帳戶變更通過，核實前不能送審或核准；付款未知**未達成**，缺口 G12 | `payables/domain.py:68` |

### UC-15-E　預算、分攤、資產與保證金

| 案例與設計步驟 | 測試 | 結果 | 程式位置 |
| --- | --- | --- | --- |
| **N01** 1 歸類、2 核定分攤、3 查看預算與到期、4 核准異動 | `gap_e_n01_finance_can_classify_allocate_and_track_a_cost`（預算、分攤、資產、保證金各一） | **未達成**，缺口 G14 | 無對應程式 |
| **E01** 缺使用量或分攤依據 | `gap_e_e01_a_payable_without_an_allocation_basis_is_marked_as_pending` | **未達成**，缺口 G15。既有 `commands` `originals_receipts_and_financial_audit` 只證明缺值維持空白，沒有補造 | `payables/ports.py:41` |
| **E02** 處置或保證金異動缺核准 | `gap_e_e02_an_unapproved_disposal_or_deposit_change_is_kept_as_a_request` | **未達成**，缺口 G14 | 無對應程式 |

### UC-15-F　月結、匯出與關帳後更正

| 案例與設計步驟 | 測試 | 結果 | 程式位置 |
| --- | --- | --- | --- |
| **N01** 1 跨子帳勾稽 | `f_n01_a_month_closes_on_one_export_and_its_external_receipt` | 收入與對帳差異通過；缺口 G16、G17、G20 | `service.py:1760` |
| N01 2 檢查估列、未決與揭露 | 無對應功能 | **未達成**，併入 G16 | `service.py:1787` |
| N01 3 核准關帳版本並匯出 | 同步驟 1，核對期別、筆數、總額、雜湊與外部回執；既有 `uat` `uat_m14_009` | 匯出通過；缺口 G18 | `service.py:1648`、`:1851` |
| N01 4 遲到回執發起調整 | `b_e02_a_refund_after_the_close_adds_a_journal_and_keeps_the_closed_figures` | 退款通過；其他更正與重編標示為缺口 G11 | `service.py:1580` |
| **E01** 借貸或子帳不平 | `f_e01_a_difference_blocks_the_close_and_stays_on_record_after_it_is_resolved`；既有 `uat` `uat_m14_008` | 通過，差異與原始明細保留；缺口 G19、G20、G21 | `service.py:1799`、`:1672` |
| **E02** 匯出接收未知 | `f_e02_an_export_without_a_receipt_is_looked_up_and_never_duplicated` | 通過，只能查原批次，遲到回執接回同一批；缺口 G22 | `service.py:1674`、`:1839` |

## 驗收項目與核對方式

| 驗收 | 核對內容 |
| --- | --- |
| 正式入口 | 命令與讀回都經 `create_app` 掛載的 `/api/v1/finance`。契約生效與終止經正式事件消費者送入。只有筆數與歷史比對讀取 repository |
| 副作用筆數 | `adds` 比對所有儲存集合的增加筆數，多一筆或少一筆都會失敗。`refuses` 要求被拒後除一筆拒絕稽核外，所有資料不變 |
| 越權 | A：人員代送金流通知、覆核員匯入結算、製單者核定差異。C：自核與跨租戶。F：覆核員匯出、人員代送會計回執、製單者核定差異 |
| 重送不重複 | 收款通知、結算匯入與匯出各以原鍵重送，新增零筆。新鍵重送同一通知與同一會計回執，只多冪等與稽核紀錄 |
| 結果未知只查原筆 | 匯出：F-E02。退款付款：既有 `uat` `uat_m14_006`、`006b`，逾時後供應端只收到一次提交。供應商付款尚無功能，見 G12 |

金流、銀行對帳單、會計系統、憑證來源與身分都是替身。應付的事件契約由測試在暫存目錄登錄，做法與 payables 既有測試相同，因此應付部分不代表正式組裝可用（P2）。

## 缺口

「實際輸出」取自上述 `--runxfail` 命令。欄位名稱與歸屬由契約負責人決定。

| 編號 | 案例 | 輸入 | 實際輸出 | 規格預期 | 涉及位置 |
| --- | --- | --- | --- | --- | --- |
| G1 | A-N01 | 以新鍵重送同一結算檔 | `(['duplicate'], 2)`：兩次匯入，並產生假的重複差異 | 接回原匯入 | `service.py:489` |
| G2 | A-N01 | 同時有兩種角色的人匯入後核定自己的差異 | `(200, 'resolved')` | 403，異人核決 | `service.py:670` |
| G3 | A-E02 | 對已結案差異再送 `reject` | `(200, 'investigating', False)`：重新開啟，原核定附件被換掉 | 409，原核定保留 | `service.py:685` |
| G4 | A-E02 | 收款通知帶付款人 | `(422, 'unsupported fields: payer_ref')` | 可辨識第三人付款並受限查核 | `service.py:323`；`api/openapi.yaml`；與 UC-17 協調 |
| G5 | A-E02 | 溢收差異升級處理 | `('escalated', [], …)`：沒有下一步，也沒有退款或案件關聯 | 連到 UC-16 | `service.py:711`、`:2599` |
| G6 | B-N01 | 全年服務一筆 12000，認列一月；另一筆月中終止 | 一月認列 `12000`；月中終止認列 `0` 並列例外 | 依履約期間認列 | `service.py:794`、`:804`。比例算法待會計核定 |
| G7 | B-N01 | 同期一筆已終止、一筆正常 | `(409, 'run_has_unresolved_exceptions')` | 正常契約可入帳 | `service.py:804`、`:962` |
| G8 | B-N01 | 一月收入過帳 | 分錄日期 `2026-02-01` | 日期落在一月 | `service.py:1009` |
| G9 | B-E01 | 使用不存在的認列政策 | `(202, 'posted', 'ready_for_export')`：空批次過帳，該月顯示可匯出 | 拒絕並要求核定政策 | `service.py:792`、`:863` |
| G10 | B-E01 | 補齊生效日後以相同條件重算 | `(0, 1)`：回傳補件前的舊結果。改截止時間才會重算 | 依新依據重算 | `service.py:774`、`:779` |
| G11 | B-E02、F-N01 | 關帳後再過帳同期；尋找更正入口 | `(200, 'posted', 'closed')`；更正路由 `[]` | 原期鎖定，由主管核定更正 | `service.py:934`、`http.py` |
| G12 | C-N01、E02 | 已核准的應付要付款或查原付款 | `('approved', 'not_initiated')`，沒有付款路由 | 付款批次、異人出款、未知查原筆 | `payables/service.py:149`、`payables/http.py` |
| G13 | C-E01 | 另一張憑證，供應商、金額與期間相同 | `(201, 'draft')`，沒有提示 | 指出既有應付編號 | `payables/domain.py:22`。相似條件待核定 |
| G14 | E-N01、E02 | 尋找預算、分攤、資產、保證金與處置入口 | 五次皆為 `[]` | S15.3 可歸集、核定並追蹤 | 尚無模組 |
| G15 | E-E01 | 應付缺成本動因與分攤版本 | 狀態與資料齊全時完全相同 | 標示待歸集 | `payables/ports.py:41`、`payables/service.py:149` |
| G16 | F-N01 | 收款未結算；或退款待核 | 兩者皆 `('ready_for_export', 0)`。應付、獎金與估列也未納入計算 | 列出各子帳未決項目 | `service.py:1787` |
| G17 | F-N01 | 同月兩筆分錄只匯出一筆 | `closed` | 不能關帳 | `service.py:1805` |
| G18 | F-N01 | 製單者匯出且外部接收，沒有覆核 | `(202, 'acknowledged', 'closed')` | 覆核關帳版本後才完成 | `service.py:1648`。目前沒有核准關帳的命令 |
| G19 | F-E01 | 月結為 `blocked` 時匯出 | `(202, 'prepared')` | 409 | `service.py:1664` |
| G20 | F-E01 | 只有三月有差異 | 一月為 `('blocked', 1)` | 依期間判斷 | `service.py:1787` |
| G21 | F-E01 | 退回批次後重算並過帳 | `('failed', 'blocked')`，該月持續阻擋 | 更正後可關帳 | `service.py:1801` |
| G22 | F-E02 | 外部明確退回後重新匯出 | `(202, 'failed', True)`：取回同一個失敗批次 | 可安全重送 | `service.py:1684` |
| G23 | B-N01 | 1050 元（稅 50）的單月契約過帳後比對預收 | 批次 `50`，付款軌跡 `0`。兩個畫面都標為預收餘額 | 同一契約的預收可勾稽 | `service.py:848`、`traceability.py:46`。既有 `currency` 測試固定了批次含稅的算法，修改時須一併處理 |

G1 在資料庫層已有唯一限制，見既有測試 `the_service_imports_one_file_twice_but_the_database_does_not`。

### 正式組裝缺口（另計，不屬於十五案）

| 編號 | 內容 | 依據 |
| --- | --- | --- |
| P1 | M14 財務資料只存在記憶體，重啟後遺失 | `apps/api/src/modules/finance_control/plugin.py:67` 使用 `InMemoryRepository()`。DEV-9 已提出[資料契約](../../../database/proposals/ux-v5/ledger/finance-control-persistence-contract.md)，尚未接線 |
| P2 | 應付路由未掛載到預設組裝，事件也未在正式登錄檔登錄 | 既有 `http` `default_bootstrap_has_just_one_m14_and_no_payable_route`、`central_registry_fails_closed_and_missing_port_stops` |

P1 的重現命令。兩個組裝模擬重啟前後，輸出 `200 404`：

```bash
python3 - <<'PY'
from tests.modules.ux5_ledger.test_ux5_subflow_behavior import *
runtimes = [PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False) for _ in range(2)]
for runtime in runtimes:
    plugin.register(runtime)
before, after = (TestClient(create_app(runtime)) for runtime in runtimes)
path = f"/finance/payments/{Desk(before, runtimes[0]).paid().intent}/trace"
print(*(send(client, CHECKER, "GET", path).status_code for client in (before, after)))
PY
```

## 保留給原卡

- 待公司核定：核決金額、會計政策與認列比例、科目、相似發票條件、估列與揭露標準。本卡沒有自行假設。
- 未驗：S15.1 至 S15.3 畫面與瀏覽器操作、真實金流與會計系統、M14 的 PostgreSQL 執行，以及最終驗收。
- 合併後由 Supervisor 依缺口表決定續派。
