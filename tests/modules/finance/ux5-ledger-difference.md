# UX5-LEDGER 差異表：對照 UX4-FINANCE

[工作包](../../../project/ux-v5-workpackets/UX5-LEDGER.md) · [原缺口清單 G1 至 G23](../ux5_ledger/ux5-subflow-behavior.md) · [持久化驗證](../finance_control/ux5-finance-control-persistence.md)

基準是開工時 `origin/dev` 上的 UX4-FINANCE 與 DEV-3 至 DEV-10。「已符合」沿用原實作，「需修改」與「缺」都已在本分支補上，除非註明未完成。全部使用合成資料與替身，不代表真實金流、銀行或會計系統通過。

測試代號：**S** 是 [test_ux5_subflow_behavior.py](../ux5_ledger/test_ux5_subflow_behavior.py)，**Q** 是 [test_ux_v5_ledger.py](../../../qa/test_ux_v5_ledger.py)，**D** 是 [expenditure.test.mjs](../../../apps/admin/tests/expenditure.test.mjs)，**P** 是 [test_ux5_spending_postgres.py](test_ux5_spending_postgres.py)。Q 的 UC-15-C、E、F 案例也在 P 以 PostgreSQL 重跑。

## PR #665 合併 dev 後複驗（2026-12-28）

沿用 `c1fe12e65abaefa108af65c4320450ae910574b8`，正常合併 `origin/dev` 的 `2a3368bcf5ddd06321de397378f39c1f663351a5`（含 `a3738cf1`），合併提交 `ffbb7293730b2cb8ba98bd8408aa7859a3e9785a`。相對 dev 的 104 個檔案均在本卡範圍。合併後僅修改下列 S15.2 三檔及本表，未編輯共享契約、遷移或其他卡的測試。候選完整 SHA 見 PR head 與 handoff，末次提交只補本表。

| 觸發與依據 | 舊版與修正 | 驗證與限制 |
| --- | --- | --- |
| G6/G9 歷史 CRM 快照 | [c1fe12e6 的 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52114179417/job/161143839022) 同樣失敗。dev #684 已修正合成輸入，ffbb7293 原測試 1 過、52 未選，退出 0 | 直接執行下節原案，未使用探針或修改 CRM |
| UC-15-F、S15.2 外部入帳未知 | `44fd8d611bd519e1fc16ae722c5deb1bb3e9d235` 的 D「unknown accounting」退出 1。透過 `apps/admin/tests/ledger_bridge.py` 的 Desk.acknowledge 送入合成接收證據後，明細有回執，月結仍顯示未知 | `0ed6aa473b3197044a17dc9967e06bb6bcbb994b` 的 `apps/admin/src/features/finance/PeriodClose.tsx` 由 CloseWorkspace.lookupExport 保留原批次並同步重查清單、明細及關帳檢核。D 驗證待回執時不能重送、查原兩次、僅一次 POST、接收後待覆核，完整 DOM 43 過 |
| UC-15-A、B、F 與 F2–F4、F6 | S 覆核三方來源、差異責任、期間、幣別、預收及終止、關帳版本、拒收重送及更正限額。D 驗證 S15.1 查原與版本競爭、S15.2 政策拒絕及補認列 | PG 驗證崩潰後原版本與更正、匯出檔、回執及稽核。會計接收方為合成身分 |
| UC-15-C、E 與 F1、F5 | Q、P、應付測試及 D 核對 S15.3 權限、退回、預算重驗、唯一支付、單次成本歸集、分攤改版、資產及保證金 | PG 測試涵蓋 0009 升級及拒絕覆蓋、回滾、重啟、併發與查原。測試資料庫未部署至正式環境 |
| operational_acceptance_sha | 尚待獨審、同版 CI、合併及有效實測 | 未填 |
| ux_v5_acceptance_report | 1440×900 zh-TW 為 jsdom 互動測試。VM 禁止瀏覽器測試服務。ci.yml diagnostics 列出 S15.1、S15.2，未列 S15.3 | 尚缺同版三頁實機及負向恢復原件。未填。公司核決金額、認列／分攤／獎金政策、付款日程及會計科目仍待核定 |

### 本輪命令與結果

Python 3.12.3、Node 22.23.5、pgserver PostgreSQL 16.2。各組退出 0，合計 Python 756 過、33 預期失敗、0 非預期失敗、0 略過。DOM 43 過、0 敗、0 略過。離線 Python 從 ffbb7293 起跑，PG 與最終 DOM 在 0ed6aa47 執行。前後沒有變更受測 Python 產品碼或 Python 測試套件。唯一新增的 Python 是 DOM 用的 bridge。FastAPI TestClient 有棄用警告。

| 分組（順序同下） | 通過 | 預期失敗 |
| --- | --- | --- |
| analytics 原反例 | 1 | 0 |
| 財控、支出、應付、UC-15 離線 | 53、48、54、49 | 0 |
| 退款、歸屬、獎金、訂閱、退款獎金鏈 | 19、22、9、76、2 | 退款 21、獎金 12 |
| QA5、QA4、收入收據、對帳收據、runner | 28、11、99、107、36 | 0 |
| 財控、支出、應付 PG 組 | 27、46、69 | 0 |

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/analytics/test_ux5_remaining_product_gaps.py -k g6_g9_historical --tb=short
export PYTHONPATH=apps/api/src:. LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
check_offline() { python3 -B -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -p no:cacheprovider --tb=short --show-capture=no -q "$@"; }
for suite in tests/modules/{finance_control,finance,payables,ux5_ledger,refund,ownership_pool/test_ux5_attribution_subflow_behavior.py,bonus/test_ux5_bonus_subflow_behavior.py,ux5_subscription/test_ux5_subflow_behavior.py} tests/diagnostics/test_ux5_bonus_refund_chain.py qa/test_ux_v{5_ledger,4_finance}.py tests/e2e/ux5_uat/test_{revenue,reconciliation,runner}.py; do
  check_offline --ignore-glob='*postgres*' --ignore-glob='*test_payables_migration.py' --ignore-glob='*test_persistent_composition.py' "$suite"
done
check_offline tests/modules/finance_control/*postgres*.py
check_offline tests/modules/finance/*postgres*.py
check_offline tests/modules/payables/*postgres*.py tests/modules/payables/test_{payables_migration,persistent_composition}.py
node --test --test-name-pattern='unknown accounting' apps/admin/tests/expenditure.test.mjs
node --test apps/admin/tests/expenditure.test.mjs tests/modules/payables/ux5-payable-workbench.test.mjs
./apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.json --noEmit
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_sql.py
git diff --check 2a3368bc..HEAD
```

契約 358 操作、702 schema、82 事件、653 正例及 664 反例。產生器比對通過。SQL 語法 14 檔 2819 敘述。上列單案命令用於 44fd8d61 重現，修正後以完整 DOM 套件驗證。

## PR #665 第二輪完整檢查失敗定位（2026-12-27）

Antigravity 複審通過的 `e5ce2ebc25372f4ebb2bb04b52c110e1c08bed42` 在 [完整檢查 52104246986](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52104246986/job/161112123423) 只有 contracts-and-documentation 失敗。模組測試中 finance 94、finance_control 80、payables 123、ux5_ledger 49、qa 630 皆通過。analytics 379 通過、13 預期失敗、1 失敗。

| 項目 | 原始碼與觸發條件 | 實測與修正邊界 | 未驗項 |
| --- | --- | --- | --- |
| G6/G9 歷史快照 | `tests/modules/analytics/test_ux5_remaining_product_gaps.py:1396,1404` 經 Seeder.call 送 record_outcome 到 M10。#619 在 `apps/api/src/modules/crm/ux_sources.py:_record_contact` 要求 interested 提供聯絡時間、管道及需求，deferred 提供未來聯絡時間 | 原案退出 1，第一筆 422 contacted_at。僅在暫存副本補齊兩筆合成輸入後退出 0，1 過、44 未選。保留三次命令、歷史快照與冪等排序斷言，未修改 Seeder、CRM、契約或 migration | 測試檔在本卡寫入範圍外，待 Supervisor 協調。副本通過不代表候選已修復 |
| operational_acceptance_sha、ux_v5_acceptance_report | 原候選完整檢查未過 | 本次僅定位 CI，未重新驗收畫面或 PG | 兩項仍待驗收流程提供 |

共同基點 `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6`。對 `origin/dev`（`b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`）比對上述測試與 CRM 檔案，git diff --exit-code 退出 0。於候選根目錄分別執行原案及探針。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/analytics/test_ux5_remaining_product_gaps.py -k g6_g9_historical --tb=short
export PYTHONPATH=.:apps/api/src
probe=$(mktemp -d)
sed '1396s/"call back"}/"call back", "contacted_at": iso(t_int), "channel": "phone", "need_summary": "詢問服務內容"}/;1404s/"next week"}/"next week", "next_step_due_at": iso(t_def + timedelta(days=7))}/' tests/modules/analytics/test_ux5_remaining_product_gaps.py > "$probe/test_probe.py"
python3 -m pytest -q "$probe/test_probe.py" -k g6_g9_historical --tb=short
```

## PR #665 首輪退修複驗（2026-12-27）

[Antigravity 退修原文](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/665#issuecomment-8119376604) 的候選為 `47f269f87b19efbbdc9067bf7fb76c2dd2c86e2d`。與 dev 的共同基點為 `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6`。保留既有分支歷史。修正依序為 `0c122b7ff583b9c4c245e295c763c39636d72a57`（支出）、`a24a07d16a1cb8b63c6c7972bae3e88266484bdc`（財控）、`d64810bf13b954bb9bbceb0dfaec1ec0241040a7`（畫面）。交接提交只更新本表，候選完整 SHA 以同一 PR head 與看板 handoff 為準。

| 項目 | 實作與重現入口 | 修正前 → 修正後 | 驗證範圍 |
| --- | --- | --- | --- |
| F1 | `finance/service.py` Spending.execute、_handle，Q approval_replay | 預算、資產、保證金異動核准與分攤改版後重播均 403 → 4 案 200 且 replayed，未增寫稽核或業務資料。新鍵舊版自核仍 403 並留拒絕稽核 | 角色檢查仍先於收據。新預算收據存入原 position，未回填歷史收據 |
| F2 | `finance_control/service.py` create_accounting_export，S export_rejects，`finance_control/test_m14_uat.py` 008、009 | 重複 ID、以二月匯出被阻擋的一月分錄、迄日當天分錄皆 202 → 422 且未落帳 | UUID 正規化後判重。固定 1/31 不平、2/1 平衡兩組，保留原月整期阻擋及起日可匯出 |
| F3 | 同檔 list_period_closes，S close_filter | 明細 open_items 而清單 ready_for_export → 未付與應計同時存在時清單、明細、正反篩選均一致 | 按租戶及期間在交易外讀取其他子帳，沿用來源不可用狀態 |
| F4 | `finance_control/closing.py` evaluate、service._close_summary，`PeriodClose.tsx` NewRun、Period、Run，S adjustment_run、D late invoice、`ledger_bridge.py` | 原期查無調整批次且無表單 → 批次可見，原控制摘要與 closed 不變。作業員附證據送核，覆核員指定 2/3 入帳，畫面顯示重編第 2 版 | 調整只加入查詢 ID，未併入原期控制數。匯出、更正後連動刷新。繁中 1440×900 jsdom 經 TestClient，未驗像素 |
| F5 | `finance/service.py` Spending._resend，Q resubmission_rechecks | 1500 預算下 1000 未執行後另承諾 600，重送 200 paid → 409 PAYMENT_OVER_BUDGET | 無第二次送出，保留預算足夠時沿用原指令的正例 |
| F6 | `finance_control/service.py` request_period_correction，S zero_recognition | 100 元按 365 日認列一天為零，無分錄時 KeyError → 409 correction_exceeds_original | 先驗可沖減額，拒絕無副作用 |
| operational_acceptance_sha | 待合併後由驗收流程綁定 | 尚未產生 | 本輪未跑 PostgreSQL、遷移、外部會計或真實支付 |
| ux_v5_acceptance_report | 保留下方五條流程及三頁差異表 | 尚未產生 | VM 禁止啟動瀏覽器測試服務，三頁實機與恢復演練待 hosted 驗收 |

### 本輪重跑方式

在修正相應產品碼前先新增案例。Q 的 F1、F5 各退出 1，S 的 F2、F3、F4、F6 合跑退出 1（6 敗），D 在已修 API 但未修 UI 時退出 1（缺少補認列表單）。可在獨立的舊版副本套入本輪 Q、S、D 與 bridge 測試差異後重跑。合成供應商、銀行與會計回執僅供本機測試。沿用既有 API、事件、權限與資料表，無遷移變動。核決、認列、分攤、獎金、付款日程與會計科目仍待公司核定。

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q qa/test_ux_v5_ledger.py -k 'approval_replay or resubmission_rechecks'
python3 -m pytest -q tests/modules/ux5_ledger/test_ux5_subflow_behavior.py -k 'export_rejects or close_filter or zero_recognition or adjustment_run' --tb=short
node --test --test-name-pattern='late invoice' apps/admin/tests/expenditure.test.mjs
for suite in tests/modules/{finance_control,finance,payables,ux5_ledger} qa/test_ux_v{5_ledger,4_finance}.py tests/e2e/ux5_uat/test_{revenue,reconciliation,runner}.py; do
  python3 -m pytest -q --tb=short --ignore-glob='*postgres*' --ignore-glob='*test_payables_migration.py' --ignore-glob='*test_persistent_composition.py' "$suite"
done
node --test apps/admin/tests/expenditure.test.mjs tests/modules/payables/ux5-payable-workbench.test.mjs
./apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.json --noEmit
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
git diff --check 47f269f8..HEAD
```

本輪九組 Python 均退出 0，依序 53、48、54、49、28、11、99、107、36，共 485 過，無失敗或略過。上述排除項未執行。DOM 42 過，0 敗，0 略過。TypeScript、契約檢查（358 操作、702 schema、82 事件、653 正例、664 負例）、產生器比對與差異空白檢查均退出 0。Python 回歸從 `a24a07d1` 開始，期間僅增加上述 UI 與 DOM 測試，未改 Python 產品碼。DOM 全套在 `d64810bf` 執行。本輪未啟動服務或外接平台。

## #665 同步 #619 後的複驗（2026-12-27）

本節更新下方歷史紀錄。逐步分類見「子流程」、「畫面專屬狀態」及「欄位、操作與啟用條件」。本輪沒有修改正式認列、退款、資料表或核決政策。

- 原頭 `e28a71a21b7c2ac234467c693f70cbad5f051019` 與 dev `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6` 合併為 `519d380ba6447829047760065457663df4ec0f32`。只有 api/openapi.yaml 與 api/schema-index.json 衝突。執行 `python3 api/build_contracts.py`，與隔離樹 `6b01a332fd1c9cda3e1fb37e229418165b635aad` 重建結果 SHA-256 相同（依序為 `8f785cd05879afca87b757d4b214b5fdb121d9619d4e4bf9d0c33b3e7c77f3e4`、`dfc50c056dee088eb2a56fb558f0a88619afb40ae6d0a06cdc10037df1915c34`）。兩側 schema 名稱及 operation_id、method、path 均無遺失。
- 歸屬 C-E03 在合併版由 desk.month_close 呼叫 synthetic_seed.close_month，12 月 27 日到月底僅認列 469。退已賺取的 500 在 POST /finance/refunds/preview 得 409 refund_allocation_exceeds_source（before.log，1 敗）。`f7365415ab2cc4b0a69f364302f618cd970908e9` 套用 ownership-after-619.patch，只在該次月結套用 qa.test_ux_v4_finance.earned_refund_window。28 天合成期間保留實際覆核、500 回呼、終止、403、422、追調與原歸屬歷史斷言。
- 搜尋 earned=、month_close、close_month、earned_reversal 及 recognized_untaxed_total（search、amounts）。UX4 manual_scenarios 和 UX5 run 的 500 已用同一 helper。bonus 和診斷有指定期間。refund 與 subscription 依實際履約 40 天計 3757。範圍外 qa/test_ux_v5_foundation.py 的 90 低於一日認列，qa/test_ux_v4_uat.py 走未賺取退款，tests/modules/analytics/test_ux5_analytics_subflow_behavior.py 用完整合成服務期。未發現另一個固定沖回超過月底認列的案例。
- `908b7abb1b9e5f0036371c9291839bb0133dad75` 只補 apps/admin/tests/expenditure.test.mjs 的繁中 1440×900 DOM 環境及 S15.1 原件查回。下表對應此版，Python 集合從 f7365415 啟動，後續兩版只變更 DOM 測試和此文件。候選完整版本見 PR 頭與交接紀錄。

| 驗收項 | 同步後覆蓋與限制 |
| --- | --- |
| UC-15-A、S15.1 | S 與 D 核對待處理差額、責任人、三方原件、待結算、無差異與載入失敗。新增 D lost resolution reply 在伺服器完成退回後丟棄回覆，結果未知時鎖送出，查原筆沿用原鍵和內容，版本只增一次。competing decision 拒絕舊版並保留草稿。 |
| UC-15-B、S15.2 | S、D 與離線 revenue 核對可覆核分錄、原發票、未核定政策拒絕、終止及預收，另以 C-E03 核對退款追調。無外部稅務憑證接收證據。 |
| UC-15-C、S15.3 | Q、P、D 及應付工作台核對待補憑證、退回、重複憑證、超預算與帳戶變更、禁止自核、出款未知查原指令、已付款及銀行明細。 |
| UC-15-E、S15.3 | Q、P 與 D 核對成本只歸集一次、缺用量補件、預算分層、資產處分及保證金退回須核准和證明。 |
| UC-15-F、S15.2 | S、Q 與 QA4 核對勾稽不平阻擋、未決揭露、關帳版本、關帳後更正與外部入帳未知，拒收後才准重送。未知和更正狀態仍缺同版實機畫面。 |

### 分組結果

各組退出 0。Python 合計 708 過，0 敗，0 略過，33 預期失敗。原 DOM 40 過，新增一例後重跑 41 過，只計後者。契約驗證退出 0，358 操作、702 schema、82 事件，正例 653、反例 664。

| 組別 | 過 | 敗 | 略過 | 預期失敗 |
| --- | ---: | ---: | ---: | ---: |
| ownership_pool 歸屬整檔 | 22 | 0 | 0 | 0 |
| finance_control | 80 | 0 | 0 | 0 |
| finance | 94 | 0 | 0 | 0 |
| payables | 123 | 0 | 0 | 0 |
| ux5_ledger | 43 | 0 | 0 | 0 |
| bonus | 9 | 0 | 0 | 12 |
| test_ux5_bonus_refund_chain | 2 | 0 | 0 | 0 |
| refund | 19 | 0 | 0 | 21 |
| ux5_subscription | 76 | 0 | 0 | 0 |
| qa/test_ux_v5_ledger.py | 23 | 0 | 0 | 0 |
| qa/test_ux_v4_finance.py | 11 | 0 | 0 | 0 |
| reconciliation、revenue 離線收據 | 206 | 0 | 0 | 0 |
| DOM（dom41.log） | 41 | 0 | 0 | 0 |

### 重現方法

輸出在主工作區 `.artifacts/ux5-ledger-c2-1227/sync619/` 的 run.sh、dates.sh、results 及各組同名 log。before.log 以合併版單跑下列 target，退出 1。修正後三日各跑 C-E03、QA4 超額拒絕與正式回呼、Foundation 來源核對，共 9 次通過，另計於整組之外。日期測試僅在獨立 Python 行程使用 time-machine 3.6.0，未改專案依賴。

```bash
export PYTHONPATH=apps/api/src:. LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
file=tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py
target=$file::test_c_e03_refund_and_termination_only_add_an_adjustment
check_offline() {
  python3 -B -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -p no:cacheprovider --tb=short --show-capture=no -q -rs "$@"
}
python3 scripts/validate_contracts.py
for suite in finance_control finance payables ux5_ledger bonus refund ux5_subscription; do
  check_offline "tests/modules/$suite"
done
for path in "$file" tests/diagnostics/test_ux5_bonus_refund_chain.py qa/test_ux_v5_ledger.py qa/test_ux_v4_finance.py; do
  check_offline "$path"
done
check_offline tests/e2e/ux5_uat/test_{reconciliation,revenue}.py
node --test apps/admin/tests/expenditure.test.mjs tests/modules/payables/ux5-payable-workbench.test.mjs
clock_dir=$(mktemp -d)
python3 -m pip install --target "$clock_dir" time-machine==3.6.0
for day in 01 15 31; do
  for cases in "$target" "qa/test_ux_v4_finance.py::test_uc16_earned_refund_reaches_original_commission_once qa/test_ux_v5_foundation.py::test_reconciliation_projection_keeps_each_source_id"; do
    PYTHONPATH="$clock_dir:$PYTHONPATH" python3 -B -c 'import sys,yaml,pytest,time_machine; yaml.SafeLoader=yaml.CSafeLoader; time_machine.travel("2026-12-"+sys.argv[1]+"T08:00:00+00:00", tick=True).start(); sys.exit(pytest.main(["-q","--tb=short",*sys.argv[2:]]))' "$day" $cases
  done
done
```

### 尚未驗收

- 資料庫測試使用一次性測試叢集，未部署正式遷移。供應商、銀行和會計端為合成替身。核決額、認列／分攤／獎金政策、付款日程、會計科目維持待核定。
- VM 禁止啟動瀏覽器服務。DOM 只驗互動，離線收據只驗原件與防竄改。Windows Edge workflow 固定舊版 4a331bb4，未用作本版證據。S15.1 至 S15.3 的 1440×900 繁中瀏覽器版面、截圖及實機操作仍待驗。
- operational_acceptance_sha 與 ux_v5_acceptance_report 均待 Antigravity 獨審、同版 CI、合併後重跑與發布報告。不得採用舊 CI 52089039852 或以 PR 頭代替合併版。

## 2026-12-27 三個消費端修正與同版複驗

此節更新下方舊紀錄中「待協調」的狀態。原頭 `65b71904edab672a89d5c6bc0262619a9e32646b` 合併 dev
`1f77fed606519866145ccfe89a49207a40e0c7d1` 後為 `17afc647cb88c14c4569a52e98e71326b2317491`。
修正與離線測試版為 `0d7bdc7365cf11ba975e06502cb3aac5e9ed5154`。PR 頭另含本證據文件，CI 以 PR 頭為準。
輸出位於主工作區 `.artifacts/ux5-ledger-c2-1227/`。三個檔案在 dev 與修正前的 blob 均與 four-consumers.patch 的前置版本一致。
未改產品、認列政策、資料庫、契約或其他卡的測試斷言。

### 修正前後與全年金額盤點

沿用下文「6571b53f 與 #619 更新後的整合檢查」的五個節點及 check_offline 定義。
修正前 17af-before 退出 1，5 敗。修正後前三例及五天超額反例見 0d7b-consumers，後兩例併入完整 0d7b-uat。

| 入口 | 修正前 | 修正與驗證依據 |
| --- | --- | --- |
| S15.1 test_read_boundary | wrong reconciliation original, version or settlement line | receipt.py 的 reconciliation_original 比對未配對原件、差額 1200、業務日期及負責人。reconciliation_view 還原 open 清單與三方明細。test_reject_even_rehashed_exchange 改責任人、版本或金額後仍須拒絕 |
| S15.2 test_mounted_app_and_receipt | wrong revenue journal lines | run.py 從服務排程及發票取原始期間和金額。receipt.py 的 revenue_share 按交集兩端的累計履約日數取整後相減，期末收尾差。revenue_originals 重算控制截止時間、摘要及借貸兩行，revenue_detail 核對完整明細。test_detail_must_match_original_even_with_new_digest 涵蓋整年金額、精度、版本及政策竄改 |
| tests/modules/refund/test_ux5_refund_subflow_behavior.py 與 tests/modules/ux5_subscription/test_ux5_subflow_behavior.py | 兩處均以全年 34285.71 比對 40 日實得 3757 | 各只引入 date 並改一處認列期望。依原服務起訖日算 34285.71 × 40 ÷ 365 捨去不足一元。保留筆數、例外、終止及拒絕請款等斷言 |
| tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py::test_c_e03_refund_and_termination_only_add_an_adjustment | finance-operator POST /finance/refunds/preview → 409 refund_allocation_exceeds_source | 仍失敗。月底短期認列 469 不足沖回 500。此例未直接斷言全年金額。#619 持有，未修改或跳過。待 22906e99 合併後由 Supervisor 套用同目錄 ownership-after-619.patch，僅匯入 earned_refund_window 並包住該例的 desk.month_close。再驗此節點及整體檢查後送 Antigravity 同版獨審 |

以 `git grep -nE '34[,_]?285[.]71|3428571|recognized_untaxed_total|earned_refund_window|\.month_close\(' -- '*.py' '*.ts' '*.tsx' '*.mjs' '*.js'` 盤點（17af-search 為修前金額與欄位，0d7b-search 含月結）。錯把全年當本期的只有上表 S15.2 與兩個 40 天案例。其餘保留如下。

- `tests/modules/{aml_cft/test_ux5_subflow_behavior,customer_identity_application/test_ux5_followup_gap_fix,service_cases/test_ux5_service_subflow_behavior}.py` 是未賺取退款輸入。service_cases 及 `tests/modules/matching/test_ux5_service_scope.py` 也有原契約金額。
- `qa/test_ux_v4_analytics.py`、`tests/e2e/ux4_uat/windows/scenario_fixture.py`、`tests/modules/analytics/test_ux5_analytics_subflow_behavior.py` 是方案未稅價。S 的 forty_days、`tests/modules/bonus/test_ux5_bonus_subflow_behavior.py`、`tests/diagnostics/test_ux5_bonus_refund_chain.py` 都按期間驗算。
- `tests/e2e/ux5_uat/test_revenue.py` 使用全年價作本金、上界及竄改反例。receipt.py 只用該常數檢查合成排程本金。

### 五條流程與三個畫面

下文的逐步表及逐狀態表適用，以下補充本輪對應輸出（檔名前綴 0d7b-）。共 443 個 Python 案例通過、1 敗，另有 40 個 Node 案例通過。各組除 consumers 退出 1 外均退出 0。未將排除的 PG 案例計入。

| 對照項 | 本輪結果 |
| --- | --- |
| A、S15.1 | uat 與 B 共 206 過，原件與角色拒絕均可驗。dom 40 過含第 13、14 例的三方差異、競爭版本與保留草稿 |
| B、S15.2 | 40 天兩例及五天 469 沖回 470、500 均拒絕且零送出，consumers 共 3 過 1 敗。limits 2 過，2630 沖回 2631 為 409、零送出，500 結果未知只送一次。ux5_ledger 43 過含按月分錄、政策拒絕、關帳後禁止補入及另提更正 |
| C、S15.3 | payables 54 過。qa 34 過含唯一出款、相似憑證、帳戶異動及三種未知結果只查詢。dom 第 2、4、5、9、32、35 例涵蓋付款、恢復、遺失回覆、無權與撤權 |
| E | finance 48 過含支付日誌及回復舊快照後不得重送。qa 核對單次成本、預算、資產與保證金。正式支出資料庫重啟仍待 PG 驗證 |
| F | finance_control 53 過。ux5_ledger 的 f_n01、f_e01、f_e02 與 qa 的 original_receivable 核對關帳版本、阻擋、退回、原匯出及回執。外部未知不得再送 |

下列命令沿用後文 check_offline 函式及環境，模組迴圈與 Node 命令同「複驗命令與交付邊界」。consumers 取前述五例中的三個 tests/modules 節點並加下列 bonus 節點。

```bash
check_offline tests/e2e/ux5_uat/test_{reconciliation,revenue}.py
check_offline qa/test_ux_v4_finance.py qa/test_ux_v5_ledger.py
check_offline tests/modules/bonus/test_ux5_bonus_subflow_behavior.py::test_uc15_d_e02_five_days_reject_excess_earned_reversals_without_submission
check_offline -s ../../../ux5-ci-refund-1227-27/test_source.py
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_contracts.py
```

parity 在隔離副本重建並比對契約、事件及 fixtures，無差異。contracts 通過 358 操作、695 schema、82 事件、653 正例及 664 反例。
VM 未啟動服務或瀏覽器。離線合成資料與 DOM 不證明 1440×900 繁中實機、正式遷移、真實付款或外部入帳。
核決額、認列、分攤、獎金政策、付款日程及會計科目維持 TBD。
`operational_acceptance_sha`、`ux_v5_acceptance_report` 待合併後以合併 SHA 重跑並附同版畫面與驗收連結。

## 子流程

| 步驟或例外 | 開工時 | 本次處理 | 證據 |
| --- | --- | --- | --- |
| A-1 自動配對 | 需修改 | 同一結算檔以新鍵重送時接回原匯入，不再產生假差異 | S `a_n01_a_matching_receipt…`、`a_resent_batch_joins…` |
| A-2 並排查差額 | 需修改 | 新增差額、負責人與業務日期，三方並列 | D `three sources side by side` |
| A-3 查原交易、第三人付款 | 缺 | 付款人不符先扣留並轉受限檢核，財會頁只顯示中性狀態 | S `a_third_party_payer…`，D `another payer…` |
| A-4 異人覆核 | 需修改 | 匯入人不能核定自己的差異，已結案的不可改寫 | S `the_importer_cannot_decide…`、`a_decided_difference…` |
| A-E01 銀行未結算 | 已符合 | 畫面標示「待銀行結算」 | S `a_e01…` |
| A-E02 短款、溢收、第三人 | 需修改 | 溢收連到退款流程，第三人連到受限檢核 | S `a_e02…`、`an_overpayment…` |
| B-1 分列現金、預收、履約 | 需修改 | 依履約日數認列，批次與付款軌跡的預收一致 | S `an_annual_prepayment…`、`the_same_deferred_balance` |
| B-2 終止後停止排程 | 需修改 | 月中終止認列到終止日，不拖累其他契約 | S `service_given_before…`、`one_terminated_contract…` |
| B-3 預覽與憑證調整 | 需修改 | 批次明細列出契約、原發票、履約起訖、終止生效日、例外及預收，入帳前預覽分錄。稅務憑證系統沒有來源可接，只引用既有發票 | D `close: a batch shows the original invoice…`，S `given_before_a_mid_period…` |
| B-4 覆核入帳 | 需修改 | 分錄日期落在認列期間 | S `january_revenue_is_dated…` |
| B-E01 日期或政策缺失 | 需修改 | 未核定政策拒絕試算，補件後可重算 | S `an_unknown_policy…`、`recalculated_once…` |
| B-E02 已關帳期間 | 缺 | 鎖定原期，由覆核人指定承接日期另立調整 | S `a_closed_period_refuses…` |
| C-1 建立請款 | 需修改 | 正式掛載應付路由，可從原憑證建立請款 | D `a received voucher…` |
| C-2 主管核對 | 已符合 | 沿用 DEV-3、DEV-5 | payables 套件 |
| C-3 付款批次 | 缺 | 顯示遮罩帳戶、幣別總額與筆數。同一應付只有一筆有效指令 | Q `a_claim_is_paid_once…` |
| C-4 異人放行並追回執 | 缺 | 先保存授權再送付款端，有銀行明細才標已付款 | Q `the_preparer_never…`、`an_inquiry_that_overtakes…`，P `a_resent_release…`、`a_crash_before_the_answer…` |
| C-E01 缺驗收、疑似重複 | 需修改 | 指出既有應付，製單人比對後才能入批 | Q `a_lookalike_claim…` |
| C-E02 帳戶變更、付款未知 | 缺 | 帳戶未核實或入批後變更不出款。未知只能查原筆，確認未執行才以原指令重送 | Q `a_changed_account…`、`an_unknown_payment…`、`never_ran…` |
| E-1 歸類一次 | 缺 | 分攤、資產、保證金三選一 | Q `a_shared_cost…`，P `two_processes_record_one_cost_once` |
| E-2 核定分攤基礎 | 缺 | 加總等於來源成本，由另一人核定 | Q `no_split_gains…` |
| E-3 預算對實際與承諾 | 缺 | 已付款、已核准未付款、已送核分開列。折舊標示政策待核定 | Q `budget_keeps…` |
| E-4 核准異動 | 缺 | 調整預算、移轉、處分、退回都保留異動前後 | Q `a_disposal_or_deposit…` |
| E-E01 缺使用量 | 缺 | 顯示不可計算，補來源或核定替代基礎後另立版本 | Q `missing_usage…`，D `cost: missing usage…` |
| E-E02 異動缺核准 | 缺 | 只保存申請，處分與退回另需外部證明 | Q 同 E-4，D `a deposit refund…` |
| F-1 跨子帳勾稽 | 需修改 | 納入未結算、退款、應付、估列與獎金批次，負責人分列 | S `lists_every_open_ledger`，Q `the_close_names…` |
| F-2 估列與揭露 | 缺 | 每個未決子帳都要選明示未決或須估列 | D `close: a batch…` |
| F-3 核准並匯出 | 需修改 | 製單人不能核准，版本保存控制總額與摘要 | S `f_n01…`、`not_finished_by_its_preparer…` |
| F-4 遲到回執另立調整 | 需修改 | 更正引用原認列並新增版本，標示重編 | S `b_e02…`、`a_correction_of_the_original…` |
| F-E01 勾稽不平 | 需修改 | 阻擋匯出與關帳，差異依期間判斷 | S `a_blocked_month…`、`another_months_difference…` |
| F-E02 匯出接收未知 | 需修改 | 只查原批次，明確拒收後才可重送 | S `f_e02…`、`a_rejected_export…` |

## 畫面專屬狀態

| 畫面 | 狀態 | 開工時 | 目前 |
| --- | --- | --- | --- |
| S15.1 | 待處理 | 需修改 | 差額、類型、負責人置頂 |
| S15.1 | 無差異／載入失敗 | 需修改 | 兩種訊息分開，故障不顯示為零筆 |
| S15.1 | 結果未知 | 已符合 | 由收款人員查原付款，銀行欄標示待結算 |
| S15.1 | 版本衝突 | 缺 | 保留草稿，比較後才可重新套入 |
| S15.2 | 可覆核 | 缺 | 批次明細、例外與覆核表單 |
| S15.2 | 政策待核定 | 缺 | 拒絕未核定版本，不產生分錄 |
| S15.2 | 關帳後更正 | 缺 | 顯示原期鎖定與更正鏈 |
| S15.2 | 外部入帳未知 | 需修改 | 顯示原批次，只提供查詢 |
| S15.3 | 待補憑證 | 已符合 | 列表與明細顯示缺項，補件沿用 DEV-5 |
| S15.3 | 超預算／帳戶變更 | 缺 | 預算分層與帳戶變更警示，核准前不出款 |
| S15.3 | 出款未知 | 缺 | 只剩「查原出款」 |
| S15.3 | 已付款／重複憑證 | 缺 | 連到原批次與既有應付 |

命令沒有回音時，財會表單會鎖住，並以同一冪等鍵取回原結果。見 D `a lost answer…`。

## 欄位、操作與啟用條件

對照[設計契約](../../../project/reviews/2026-12-15-ux5/screen-acceptance.json)逐欄核對。`bb38a1a7` 缺的欄位標為「本次補上」。「部分」與「無來源」都不算完成。

| 畫面 | 欄位 | 結果 | 說明 |
| --- | --- | --- | --- |
| S15.1 | 應收單與契約版本 | 部分 | 顯示發票與契約連結。財會模組的契約快照沒有版本，版本要到契約頁看 |
| S15.1 | 應收金額、幣別 | 已符合 | 含稅、未稅與稅額分列，手續費列在銀行欄 |
| S15.1 | 金流交易、結算批次 | 已符合 | 交易編號、批次、入款與結算日期 |
| S15.1 | 實收、退款、拒付 | 部分 | 實收、退款、總額與淨額分列。系統沒有拒付資料，未顯示 |
| S15.1 | 付款人關係 | 已符合 | 只顯示中性狀態，轉受限檢核 |
| S15.1 | 配對金額、差異理由 | 部分 | 理由與附件必填，金額不符時拒絕配對。一筆收款只能整筆配對，不能拆給多張應收 |
| S15.1 | 會計科目、成本中心 | 已符合 | 無核定對照表，標示待設定 |
| S15.1 | 差異佇列 | 部分 | 有未配對、短溢收、第三人、重複與時差。沒有「結果未知」分類 |
| S15.1 | 空清單的區間與同步時間 | 本次補上 | 標明不限日期及資料時點 |
| S15.1 | 版本衝突時他人配對的金額 | 本次補上 | 比較內容加上原付款與實收 |
| S15.2 | 契約、履約起訖、終止生效日 | 本次補上 | 回應新增 `service_ended_on`，取自契約終止事件，不用退款日 |
| S15.2 | 收現、預收、已認列 | 已符合 | 逐契約同幣別分列 |
| S15.2 | 認列政策版本 | 已符合 | 未核定版本拒絕試算，標示 TBD |
| S15.2 | 調整期間與理由 | 已符合 | 覆核人指定承接日期 |
| S15.2 | 發票、折讓、其他憑證 | 部分 | 本次補上原發票 ID。沒有折讓或其他憑證的來源 |
| S15.2 | 分錄預覽 | 本次補上 | 入帳前顯示借貸金額，會計科目標示 TBD |
| S15.2 | 批次總額、勾稽差額 | 本次補上 | 標示借貸相符或不平 |
| S15.2 | 核准、入帳、匯出回執 | 已符合 | 三者分列 |
| S15.3 | 供應商、合約 | 部分 | 供應商主檔 ID 與版本。原憑證沒有合約欄位 |
| S15.3 | 費用期間、用途 | 已符合 | 具體用途必填 |
| S15.3 | 憑證與驗收 | 已符合 | 顯示缺漏與疑似重複的既有應付 |
| S15.3 | 未稅、稅、總額、幣別 | 已符合 | 來源加總不符即拒絕 |
| S15.3 | 預算項目、成本中心 | 已符合 | 預算四層分列，超額明示 |
| S15.3 | 費用或資產、耐用年限 | 已符合 | 門檻與折舊政策標示 TBD |
| S15.3 | 收款帳戶、付款日 | 本次補上 | 帳戶變更時可連回原應付看核准時的版本 |
| S15.3 | 分攤基礎、權重 | 已符合 | 分攤總額等於來源成本 |
| S15.3 | 付款未知檢視 | 本次補上 | 付款批次可依狀態篩選。到期日政策未核定，不提供到期檢視 |

| 操作 | 啟用條件 | 證據 |
| --- | --- | --- |
| 提交配對、建立差異處理 | 匯入人以外的覆核員、版本未變、附依據 | D `three sources…`、`a competing decision…` |
| 查原交易 | 任何財會角色，不產生新扣款 | D `an outage…` |
| 提交認列批次 | 政策已知。覆核人不能是製單人 | D `close: a batch…`，S `an_unknown_policy…` |
| 執行關帳檢核、核准關帳 | 無阻擋、每個未決子帳都已說明 | D `close: a batch is posted…`，S `a_blocked_month…` |
| 發起原期更正 | 指定原認列並附新證據 | S `a_correction_of_the_original…` |
| 送核請款 | 驗收完整、預算與帳戶通過 | payables 套件 |
| 核准付款批次 | 非製單人。本次在二次確認補上筆數 | D `payment: the maker…`，Q `the_preparer_never…` |
| 查原出款 | 原指令已送出 | D `payment: the maker…`，Q `an_unknown_payment…` |
| 更新資產處置 | 另一人核准並附外部證明 | Q `a_disposal_or_deposit…` |

## 入口與未完成

- S15.1 是 `#/finance/reconciliation` 的預設頁，`?item=` 直接開啟該筆差異。S15.2 的認列批次、覆核、關帳、匯出與更正在 `#/finance/close`，批次查閱在 `#/finance/revenue`。S15.3 是新路由 `#/finance/expenditure`，登錄為 `UX4-18`。舊的「PSP 與銀行差異」畫面與 `?view=` 入口都已移除。
- 切換時比對舊頁，補回新 S15.1 缺少的金流編號、結算檔 SHA-256、差異編號、覆核人與覆核附件。未送出的處理決定連同附件可保留為草稿。
- 付款批次、分攤、預算、資產與保證金可存入 PostgreSQL，見[驗證紀錄](ux5-spending-persistence.md)。資料表仍是[提案](../../../database/proposals/ux-v5/ledger/spending-persistence-contract.md)，尚未編入正式 migration，並且只接受合成環境。
- 1440×900 的真實瀏覽器驗收未執行。DOM 測試用 jsdom，不驗版面。
- 會計科目與成本中心沒有核定對照表，畫面標示待設定。

## ux5_uat 探測的失敗分類

827f040c 在乾淨 clone 跑整套，得到 6 項失敗與 92 項錯誤，另有 1 項 `test_ci_integration` 因本機負載超過 60 秒而逾時，與本卡無關。

| 類別 | 數量 | 直接原因 | 對應規格 | 處理 |
| --- | --- | --- | --- | --- |
| S15.2 對照批次使用未核定政策 | 92 錯誤 | `run.py` 以虛構政策 `synthetic-<摘要>` 試算，正式 API 回 409 `recognition_policy_not_approved` | UC-15-B 例外 1：「明示不可試算」 | 改用已知方法試算，並以截止時點綁定同輪收據 |
| S15.2 舊認列算法 | 被上一類遮住 | 舊值在第一個月認列整年未稅額 34285.71，再把稅額 1714.29 當成預收餘額 | UC-15-B：按履約期間認列 | 依履約日數重算。2026-12-25 開始的服務，當月 7 天認列 657，預收 33628.71 |
| S15.2 舊回應欄位 | 被上一類遮住 | 批次新增製單人、核准人、入帳日與政策狀態，明細新增逐契約履約期間 | S15.2 的契約期間、核准與入帳欄位 | 逐欄重算後比對 |
| S15.1 舊回應欄位 | 5 失敗 | 差異現在有責任人、差額、業務日期、理由與轉介。舊驗證要求 `owner_id` 為空 | UC-15-A：「差異有責任人」 | 逐欄比對新欄位 |
| 整合執行 | 1 失敗 | `test_runner` 的整合案例使用同一份 S15.1 驗證 | 同上 | 隨 S15.1 修正，`test_runner.py` 不需要改 |

第一類已對照規格判斷。S15.2 的「保存試算但不入帳」指方法已知、尚未核定的政策，產品支援這種試算。虛構的政策名稱沒有計算方法，拒絕才符合規格，因此不改產品。

修正前輸出的關鍵行：

```text
92x ERROR test_revenue.py  run.py:1153 POST /finance/revenue-runs -> 409
    "code": "recognition_policy_not_approved"
    "detail": "this recognition policy has no approved version; ask the accounting owner to approve it first"
 6x FAILED receipt.py:1652 ValueError: wrong reconciliation original, version or settlement line
    test_reconciliation.py::test_read_boundary
    test_reconciliation.py::test_concurrent_reads_can_finish_in_either_order
    test_reconciliation.py::test_reconciliation_cli[partial-0], [wrong amount-1], [leak-1]
    test_runner.py::test_all_selected_share_member_fixture
7 failed, 1083 passed, 1 warning, 92 errors in 2094.44s
```

負例全部保留。S15.1 新增差額與負責人 2 例。S15.2 新增全額認列、入帳日、政策狀態、試算標記、履約日、原始收款與未核定政策 7 例。

## 待釋出的 run.py 與 receipt.py 差異

**尚未套用。** 2026-12-27 核對看板，`receipt.py` 列在 UX4-UAT、UX5-CATALOG、UX5-SERVICE、UX5-UAT 的範圍，`run.py` 列在 UX4-UAT、UX5-SERVICE、UX5-UAT，都不在本卡。Supervisor 釋出後才套用。在此之前，本分支的 `test_reconciliation.py`、`test_revenue.py` 與 `test_runner.py` 整合案例會失敗。

| 檔案 | 修改 | 理由 |
| --- | --- | --- |
| `run.py` | S15.1 起始路徑加 `state=open` | 新頁預設只列待處理 |
| `run.py` | 對照批次改用已知政策，截止時點由收據綁定產生 | 未核定政策不可試算。改標籤重用舊收據仍會因計算摘要不符而被拒 |
| `run.py` | 旁證加上契約、服務起訖、未稅額與已收款 | 驗證端須能獨立重算 |
| `receipt.py` | S15.1 重建三方並列畫面與新欄位 | 頁面與正式回應已改 |
| `receipt.py` | S15.2 依履約日數重算金額、分錄、預收、摘要與明細 | 取代寫死的舊算法金額 |
| `receipt.py` | 兩頁拒讀文字加入「支出與應付」 | 財會導覽新增 S15.3 |

確切內容見[附錄](#附錄runpy-與-receiptpy-的確切差異)，以 `git apply` 套用。已用 `patch --dry-run` 確認能套在 `a9de0dc4`、`origin/claude2/ux5-catalog`（`601142f7`）與 `origin/claude/ux5-service`（`f37bd10f`）的兩檔上。

[ux5_uat/README.md](../../e2e/ux5_uat/README.md) 的 S15.1、S15.2 段落仍描述舊頁與舊金額，不在本卡範圍，請一併安排更新。

## PR #589 的 CI 失敗定位

對象是 `4910b369d68b35dedc5ae209c78aee38d34d2905`，run 51834479593，attempt 1。只讀到各 job 的步驟結果，沒有讀到 job log。因此下表的 bonus 原因來自同一 SHA 的本機重現，另外兩項依檔案關係判斷。

| Job | 首個失敗步驟 | 原因 | 狀態 |
| --- | --- | --- | --- |
| `contracts-and-documentation` | 第 15 步 Module test suites | `tests/modules/bonus` 的 `test_uc15_g_e03_new_policy_version…` 失敗，見下節 | 已重現。修正檔由 UX5-BONUS 持有，未套用 |
| `ux5-uat` | Check UX5 runner and receipts offline | `run.py`、`receipt.py` 仍是舊頁與舊金額，見上一節 | 待釋出 |
| `ux5-browser-evidence`（ubuntu、diagnostics） | Verify three widths… | 該組含 S15.1、S15.2，經過同兩檔 | 推定同因，未讀 log |

同一 SHA 本機通過：finance 39、payables 123、finance_control 80、ux5_ledger 42，以及 shell、repository_checks 與 `test_ux5_ledger_source_cutoff.py` 合計 121。bonus 是 1 失敗、7 通過、12 預期失敗。後續同步時另查到 refund 與 ux5_subscription 各有 1 案失敗，見[下文](#兩個跨模組期望值仍是整年認列)。

### bonus 失敗：M12 拆分超過獎金池

[calculation.py](../../../apps/api/src/modules/commissions/calculation.py) 的 `compute_split` 把行銷與業務份額各自進位，兩份都進位時合計會超過獎金池，整批回 422 `commission_conservation_violated`。

| 版本 | 認列額 | 費率 | 獎金池 | 行銷 + 業務 | 結果 |
| --- | --- | --- | --- | --- | --- |
| 開工時，第一個月認列整年 | 34285.71 | 15% | 5142.86 | 1542.86 + 3600.00 | 通過 |
| 本卡，按履約日認列 6 天 | 563 | 15% | 84.45 | 25.34 + 59.12 = 84.46 | 422 |

缺陷原本就在 M12，由本卡改成按日認列後觸發。未稅額 34285.71、費率 15%、三七拆分時，當月履約 1 至 15 天及 31 天會失敗，16 至 30 天會通過，所以同一測試會隨執行日期變化。改認列捨入單位只會換一組失敗金額，因此不在財會端繞過。

UX5-BONUS 已登記這項缺陷，但它相依本卡，而本卡的 CI 又需要這個修正。請 Supervisor 決定由誰先交付。所需差異如下，**尚未套用**：

```text
 calculation.py，compute_split，取代 company_retained 那一行
+    overshoot = marketing_award + sales_award - rounded_base_pool
+    if overshoot > 0:
+        # Two shares can each round up past the pool. Who bears the minor unit is not decided yet.
+        sales_award -= overshoot
+        unapproved.append("rounding_remainder:taken_from_sales")
     company_retained = rounded_base_pool - marketing_award - sales_award
```

尾差由誰承擔屬於獎金政策，尚未核定，這裡只標示為未核定假設。在記憶體內套用後，上述失敗案例通過；兩種進位、0 與 2 位小數、兩種遞減方式、兩種費率、認列額 0 至 2999 元共 48,000 組，三份合計都等於獎金池且沒有負數，其中 7,544 組用到尾差調整。原檔沒有改動，也沒有跑 commissions 全套。

### 同步 origin/dev

`a9de0dc4` 合併 `a09d2b27`（含 UX5-OPS #564）。`openapi.yaml` 與 `schema-index.json` 由產生器重建，重跑內容不變。操作數是原有 250、dev 新增 16、本卡 37，共 303，兩邊都沒有遺失。模組驗收案例 226。文件、契約、SQL 檢查與平台啟動檢查通過。

`86a10047` 合併 `bf405c5f`（含 UX5-SUBSCRIPTION #598）。三個衝突檔中，`openapi.yaml` 與 `schema-index.json` 由產生器重建，`test-catalog.json` 依案例編號合併。與兩邊來源逐鍵比對沒有遺漏：操作 308、schema 568、事件 75、模組案例 229。後續再合併 `01f62376`（含 UX5-PEOPLE #597、UX5-AML #595），同樣三個檔案衝突，作法與核對相同：操作 312、schema 581、事件 76、模組案例 233。

`86a10047` 的本機結果如下。這一輪只跑受影響的目錄，不是全套。

| 套件 | 結果 |
| --- | --- |
| finance、payables、finance_control、ux5_ledger | 39、123、80、42 通過 |
| contracts_entitlements | 42 通過 |
| `qa/test_ux_v5_ledger.py` 與 `qa/test_ux_v5_subscriptions.py` | 26 通過 |
| `compliance/test_ux5_usage_review_postgres.py` | 6 通過 |
| bonus | 1 失敗、7 通過、12 預期失敗，失敗原因見上節 |
| refund | 1 失敗、18 通過、21 預期失敗，見下節 |
| ux5_subscription | 1 失敗、71 通過、3 預期失敗，見下節 |

`91794516` 的全套執行到 76 分鐘時停止，不算通過。當時 compliance 有 1 案在 60 秒內沒等到兩個 PostgreSQL 連線，上表的重跑已通過，判斷是本機負載造成。

### 8bfe62cf：compliance 與 member_portfolio 的失敗沒有重現

`8bfe62cf` 合併 `bbf3943e`（含 UX5-PEOPLE #606）。契約、產生器一致性、文件、SQL 與平台啟動檢查通過：操作 312、schema 582、事件 76。

`ac7403b9` 的全套執行中途停止，compliance 與 member_portfolio 各以失敗結束。當時的 pytest 輸出隨暫存目錄清掉，**失敗案例與原因已無從確認**。兩個 SHA 之間沒有改動這兩組的測試或模組。在負載相近的同一台主機重跑，兩組都通過，因此只能記為「未重現」，不能判定是負載造成或已修正。

| 套件 | `8bfe62cf` 結果 |
| --- | --- |
| compliance | 124 通過、7 略過，全部是保留給 hosted workflow 的 PostgreSQL 多連線案例 |
| member_portfolio | 128 通過、22 預期失敗 |
| finance、payables、finance_control、ux5_ledger | 39、123、80、42 通過 |
| `qa/` 的 ledger、people、subscriptions 三檔 | 36 通過 |
| people | 170 通過 |
| bonus | 1 失敗、7 通過、12 預期失敗，同一個 M12 拆分案例 |
| refund | 1 失敗、18 通過、21 預期失敗，見下節 |
| ux5_subscription | 1 失敗、71 通過、3 預期失敗，見下節 |

另在暫存 clone 對 `8bfe62cf` 套用本文件的待釋出差異，不含 M12，沒有推送：

| 檢查 | 套用後 |
| --- | --- |
| `tests/e2e/ux5_uat` 離線全套，命令同 CI | 1194 通過、0 略過 |
| refund、ux5_subscription 的兩個整年認列案例 | 通過 |

同一份差異以 `patch --dry-run` 也能套在 `bb06bbfc`（UX5-CATALOG）、`65b91884`（UX5-SUBSCRIPTION）、`f37bd10f`（UX5-SERVICE）與 `fd6ec34f`（dev）。這只證明套得上，不代表在那些版本通過。

未執行：其餘模組目錄與 `qa/` 全部檔案在 `8bfe62cf` 的結果、1440×900 真實瀏覽器。hosted CI 由推送後的執行提供。

### 21340607：離線步驟 249 錯、11 敗的複核

交辦提供的 CI 結果是工作 160926170372 步驟 20：1043 通過、249 錯誤、11 失敗。本輪不能查詢 GitHub，沒有自行讀取 job log。以下是同一 SHA 的本機重現。

| 失敗 | 直接原因 | 判斷 |
| --- | --- | --- |
| S15.2 準備階段 | 409 `recognition_policy_not_approved` | 測試工具使用虛構政策，產品拒絕正確 |
| 退款與恢復準備階段、`qa/test_ux_v4_finance.py` | 409 `refund_allocation_exceeds_source` | 12 月 27 日開始的服務到月底只認列 469 元，測試卻沖回 500 元，產品拒絕正確 |
| S15.1 | `wrong reconciliation original, version or settlement line` | 收據工具仍驗證舊欄位 |

`synthetic_seed.py` 的示範退款是 3000 元未認列款，沒有沖回已認列收入，月底也能建立，因此不改。

複核的補丁是第 13 輪交接包的 `current/ledger.patch`。其中 `run.py`、`receipt.py` 的內容與本文件附錄相同，另在 4 個檔案接上 28 天的合成認列區間，讓 500 元退款有足夠來源。它只改測試輸入，沒有放寬產品檢查。整年認列的兩個期望值用 `current/annual.patch`，與[下文](#兩個跨模組期望值仍是整年認列)的差異相同。兩份補丁只套在本機副本，**沒有套進本分支**，因為涉及的檔案都不在本卡範圍。

| 套件 | 版本 | 結果 |
| --- | --- | --- |
| `tests/e2e/ux5_uat` 全部，分四組 | 套補丁 | 206、144、86、867，合計 1303 通過，0 略過 |
| `qa/test_ux_v4_finance.py` 與 `tests/e2e/ux4_uat` | 套補丁 | 48 通過 |
| ownership_pool 的 attribution 案例 | 套補丁 | 22 通過 |
| refund | 套補丁 | 19 通過、21 預期失敗 |
| ux5_subscription | 套補丁 | 72 通過、3 預期失敗 |
| finance、finance_control、payables、ux5_ledger | 原版 | 94、80、123、42 通過 |
| `qa/test_ux_v5_ledger.py`、`test_ux5_ledger_source_cutoff.py` | 原版 | 23、31 通過 |
| bonus | 原版 | 3 失敗、6 通過、11 預期失敗。2 項是同一個退款 409，1 項是上述 M12 進位 |
| 管理端建置 | 原版 | 通過 |
| Node 與 DOM，命令同 CI | 原版 | 3592 通過、2 失敗、9 略過，見下段 |

- 兩個 Node 失敗分屬 commissions 與 analytics。前者在高負載下沒等到畫面更新，單獨重跑通過。後者 `ux5-cost-conservation.test.mjs` 用盡 Node 預設的 2096 MB 記憶體，上限調到 6 GB 後 570 項全過。純 `dev`（`5be3f5a4`）以預設上限也會耗盡，不是本分支造成。
- 9 項略過都需要 hosted Chrome，本機不執行。
- PostgreSQL 案例第一次因暫存路徑超過 Unix socket 長度上限而無法啟動，共 137 個錯誤。上表是改用短路徑後的完整重跑。
- bonus 的退款 409 另有交接包 `bonus/changes.patch`，屬 UX5-BONUS，本輪沒有套用或驗證。

### ac1a75fb：同步 origin/dev 5be3f5a4

合併帶入 #613、#644、#646 等。六個衝突檔逐項比對共同基準與兩邊，都是各自新增，沒有刪除，也沒有同一項的不同修改。`openapi.yaml` 與 `schema-index.json` 由產生器重建，重跑內容不變。合併後操作 358、schema 695、事件 82、案例 259，沒有遺漏。文件、契約、SQL、產生器一致性與平台啟動檢查通過。

| 套件 | 版本 | 結果 |
| --- | --- | --- |
| finance、finance_control、payables、ux5_ledger | `ac1a75fb` | 94、80、123、42 通過 |
| kyc_suitability | `ac1a75fb` | 38 通過 |
| `qa/` 的 ledger、案例計數、平台啟動、跨模組、UI 登錄，與 `mocks/test_server.py` | `ac1a75fb` | 66 通過 |
| 管理端建置，與支出、共用元件、應付及合併帶入的 DOM 案例 | `ac1a75fb` | 建置通過，442 通過、0 失敗、3 略過（需 hosted Chrome） |
| `tests/e2e/ux5_uat` 全部 | 加上兩份補丁 | 1303 通過、0 略過 |
| `qa/test_ux_v4_finance.py`、兩個整年認列案例、attribution 退款案例 | 加上兩份補丁 | 9 通過 |

兩份補丁仍可直接套用，但還沒有套進本分支。釋出前，CI 的 `ux5-uat` 離線步驟與 `qa/test_ux_v4_finance.py` 會繼續失敗，refund、ux5_subscription、ownership_pool、bonus 也各有失敗案例。沒有執行其餘模組目錄、1440×900 真實瀏覽器與 hosted CI。

### 兩個跨模組期望值仍是整年認列

這兩案由本卡改成按日認列後失敗。終止契約仍排除在外，筆數與例外數都正確，只有金額期望沿用「第一個月認列整年」。

| 測試 | 舊期望 | 實得 |
| --- | --- | --- |
| `refund` 的 `test_a_e03_a_disputed_amount_delays_neither_the_end_nor_the_revenue_cutoff` | 34285.71 | 3757 |
| `ux5_subscription` 的 `test_uc04_d_n01_parallel_addon_renewal_and_targeted_termination_isolate_contracts_and_stop_revenue` | 34285.71 | 3757 |

批次涵蓋服務開始後 40 天，34285.71 × 40 ÷ 365 截位到元等於 3757，符合 UC-15-B 按履約期間認列。因此要改的是期望值，不是產品。

兩檔目前由 UX5-SUBSCRIPTION 持有，差異**尚未套用**。套用差異的暫存副本兩案都通過，原檔沒有改動。新期望值只在本卡的產品變更下成立，須隨本 PR 交付，不能先單獨進 `dev`。

```diff
--- a/tests/modules/refund/test_ux5_refund_subflow_behavior.py
+++ b/tests/modules/refund/test_ux5_refund_subflow_behavior.py
@@ -10,3 +10,3 @@
 from contextlib import contextmanager
-from datetime import timedelta
+from datetime import date, timedelta
 from decimal import Decimal
@@ -355,3 +355,5 @@
         assert (run["entry_count"], run["exception_count"]) == (1, 1)
-        assert amount(run["recognized_untaxed_total"]) == Decimal(desk.deal["untaxed"])
+        # The books cover the first 40 service days, booked in whole dollars.
+        start, end = (date.fromisoformat(desk.deal[f"service_period_{side}"][:10]) for side in ("start", "end"))
+        assert amount(run["recognized_untaxed_total"]) == Decimal(desk.deal["untaxed"]) * 40 // (end - start).days
         bill = desk.bill(deal)
--- a/tests/modules/ux5_subscription/test_ux5_subflow_behavior.py
+++ b/tests/modules/ux5_subscription/test_ux5_subflow_behavior.py
@@ -16,3 +16,3 @@
 from dataclasses import dataclass, replace
-from datetime import datetime, timedelta, timezone
+from datetime import date, datetime, timedelta, timezone
 from decimal import Decimal
@@ -2546,3 +2546,5 @@
     assert rev_run["exception_count"] == 1
-    assert rev_run["recognized_untaxed_total"]["amount"] == active["untaxed"]
+    # The run covers the first 40 service days, booked in whole dollars.
+    start, end = (date.fromisoformat(active[f"service_period_{side}"][:10]) for side in ("start", "end"))
+    assert Decimal(rev_run["recognized_untaxed_total"]["amount"]) == Decimal(active["untaxed"]) * 40 // (end - start).days

```

## 需要公司或其他卡處理

| 事項 | 目前作法 |
| --- | --- |
| 核決金額、付款日程、資產化門檻、折舊、分攤政策、會計科目 | 一律標 TBD，不預設數值 |
| 認列捨入單位（BIZ-FIN-01） | 暫以記帳單位累計截位，TWD 到元，其他幣別到百分位。各期加總仍等於原未稅額 |
| 相似憑證條件 | 暫以同供應商、同額、同期間提示 |
| 預算分層 | 暫以未稅額計算，剩餘額扣已付款與已核准未付款 |
| refund 與 ux5_subscription 的整年認列期望 | 未修，各使 1 案失敗。所需差異見[上文](#兩個跨模組期望值仍是整年認列)。由 UX5-SUBSCRIPTION 持有 |
| M12 獎金拆分的捨入 | 未修，已使 `tests/modules/bonus` 失敗。反例與所需差異見[上文](#bonus-失敗m12-拆分超過獎金池)。由 UX5-BONUS 持有 |

## 2026-12-27 接手與複驗

PR #589 的原分支 `claude/ux5-ledger` 與 PR 原頭均為 `5679d01be47430a2658ec6679391d8aebd8d4de6`。指定的 Codex2 工作樹從 `313f3a1fdd0eb69b8635773cbe96caff33ff767c` 正常合併原頭，合併點為 `7283ae40be764e723de407cb8b2e825d64dd5a38`。未變動產品認列、退款上限、核准、付款、政策或資料表。

以下對應前表的步驟與例外。五檔修補在 `ac013606f18806a43dc8c6e4019fc5925900daca`，跨月及補件案例在 `10e606b9d37142bca432bc5aaace745e0b2d3ed1`，執行器獨立產生控制批次截止時間在 `2a8c21fa6592d9240ed74b69836073c14ea58b67`。驗證使用記憶體、合成身分與替身。測試輸出位於本機 `.artifacts/ux5-ledger-c2-1227/`，重跑命令見下。

| 步驟與例外 | 重跑依據 | 已確認與限制 |
| --- | --- | --- |
| A-1 至 A-4、A-E01/E02 | S 的 a 系列、Q4 的 settlement_control_totals、D 的 differences | 應收、付款、銀行、費用、責任人、重匯、異人核准、退回與轉介。S15.1 收據另列 |
| B-1 至 B-4、B-E01/E02 | S 的 b 系列，含 forty_days、same_batch_is_recalculated | G10 同截止時間由 0 筆／1 例外轉為 1 筆／0 例外，補件前批次保留，再查只得到同一新批次。年度未稅 34285.71，1 月 2911 加 2 月 9 日止 846，共 3757，預收餘額 30528.71，兩筆分錄。憑證僅核對已有發票 |
| C-1 至 C-4、C-E01/E02 | Q 的 c 系列、D 的 payment、應付 DOM | 目的、驗收、版本、異人核准、改帳戶、未知查原指令、銀行明細與重播。未測真實付款 |
| E-1 至 E-4、E-E01/E02 | Q 的 e 系列、D 的 cost 及 deposit | 缺用量先不分攤，分攤合計、成本唯一性、預算層次、資產與保證金核准證明。折舊政策待定 |
| F-1 至 F-4、F-E01/E02 | S 的 f 系列、b_e02、Q 的 f 系列、D 的 close | 未決項目、關帳版本、拒收重送、未知查原批次與更正保留舊帳。會計端為替身 |

### 月底與跨卡消費端

- 原頭在 2026-12-27 至 2027-01-01 認列 469，沖回 500 時 M14 預覽回 409、`refund_allocation_exceeds_source`，100 回 200。見 probe、red。Q4 為 `qa/test_ux_v4_finance.py`，其 `earned_refund_window` 將認列測資設為四週。`tests/e2e/ux4_uat/windows/manual_scenarios.py` 僅套在 close_month，`tests/e2e/ux5_uat/run.py` 僅供退款與恢復的共用準備階段，獨立認列畫面仍按曆月。
- `tests/modules/bonus/test_ux5_bonus_subflow_behavior.py` 以五天驗證 500 與超額一元 470 均回 409、退款集合不變、送出零次。六天足以沖回 500，政策比較使用 28 天，避免 15% 試算池分拆進位誤差。`tests/diagnostics/test_ux5_bonus_refund_chain.py` 已付與未付各驗 500、失敗 100、300 及 30/70 追調。bonus 共 11 過、12 預期失敗，退出 0。G2 原付款批次連結與獎金 G10 跨批結算仍為預期失敗，與帳務 B-E01 的 G10 分列。
- 全庫查 earned、earned_reversal_amount、confirm_earned_refund、recognized_untaxed_total、34285.71、_month 及 close_month。`qa/test_ux_v5_foundation.py` 為 90，單日 93 仍足額。`tests/modules/analytics/test_ux5_analytics_subflow_behavior.py` 的 100 採完整指定期間，`tests/modules/finance_control/test_m14_uat.py` 的 300 為固定期間。`tests/e2e/ux5_uat/test_revenue.py` 的全年值用於拒絕錯誤證據。其他未認列退款、原始收款及模擬佣金金額不套此修正。
- **跨卡，未納入分支**。下列三例在合併基線副本均失敗（cross-red，退出 1），獨立副本 `bd14a32c340f035994a87447e0a6e4aa8d273dc7` 三例均通過（cross-fixed，退出 0）。`tests/modules/refund/test_ux5_refund_subflow_behavior.py::test_a_e03_a_disputed_amount_delays_neither_the_end_nor_the_revenue_cutoff` 與 `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py::test_uc04_d_n01_parallel_addon_renewal_and_targeted_termination_isolate_contracts_and_stop_revenue` 都把 40 天當整年，實得 3757。由 UX5-SUBSCRIPTION 協調 current/refund-40d.patch 與 current/subscription-40d.patch。`tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py::test_c_e03_refund_and_termination_only_add_an_adjustment` 預覽 500 得 409，需使用 earned_refund_window。
- 獨立副本以 `.artifacts/ux5-handoff-1227-13/current/` 上述兩份補丁及 `.artifacts/ux5-ci-refund-1227-27/ledger.patch` 的 ownership_pool、receipt.py 兩個檔案重建。一次目錄建立失敗使四檔短暫套入指定工作樹，已反向移除並核對零差異，受影響檢查作廢，改以獨立 Git 副本重跑。下方舊附錄僅供歷史比對，不得再次整份套用。

### 逐狀態證據

D 以下用 `apps/admin/tests/expenditure.test.mjs` 的測試名稱，W 用 `tests/modules/payables/ux5-payable-workbench.test.mjs`。沒有同版瀏覽器截圖的狀態仍須 Chrome、Edge 在 1440×900 繁中環境複驗。

| 畫面 | 狀態 | 此輪證據與尚缺部分 |
| --- | --- | --- |
| S15.1 | 待處理 | D three sources side by side 與 Q4 查三方及費用。新版原件已於 0d7bdc73 通過離線驗證 |
| S15.1 | 無差異／載入失敗 | D an outage is not shown as zero，另核對 Differences 的 empty 與 error 分支 |
| S15.1 | 結果未知 | S a_e01 與 D a lost answer 驗未結算及原鍵查回。佇列未提供獨立未知分類 |
| S15.1 | 版本衝突 | D a competing decision 保留草稿並先比較 |
| S15.2 | 可覆核 | D close 兩例，含原發票、終止日、過帳前分錄及獨立覆核 |
| S15.2 | 政策待核定 | S an_unknown_policy、same_batch_is_recalculated。NewRun 告知未核定不入帳，未測實機 |
| S15.2 | 關帳後更正 | S b_e02、Q4 original_receivable，PeriodClose 顯示原期與更正版本。缺同版畫面原件 |
| S15.2 | 外部入帳未知 | S f_e02 只查原批次，另核對 PeriodClose 的 export_pending 提示。缺同版畫面原件 |
| S15.3 | 待補憑證 | D a received voucher、W missing blocks、existing draft |
| S15.3 | 超預算／帳戶變更 | Q budget_keeps、a_changed_account，W budget_cleared、account_verified |
| S15.3 | 出款未知 | D an unknown result can only be looked up，Q unknown_payment、never_ran |
| S15.3 | 已付款／重複憑證 | D the bank line is shown，Q a_lookalike_claim、paid_once |
| 共用 | 無權限、恢復 | D without a finance role、during a restore，W 403、lost reply、role withdrawal |

### 複驗命令與交付邊界

Python 3.12、Node 22.23.5。各模組分行程，避免 conftest 或同名 test_receipt 相互覆蓋。下列離線執行器使用 PyYAML 的 C SafeLoader。初次混跑的載入錯誤及不含 Git 版本資訊的副本結果不採計。

```bash
export PYTHONPATH=apps/api/src:. LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
check_offline() {
  python3 -B -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -p no:cacheprovider --tb=short --show-capture=no -v "$@"
}
for m in finance_control finance payables ux5_ledger; do
  check_offline tests/modules/"$m" --ignore-glob='*postgres*' --ignore-glob='*test_payables_migration.py' --ignore-glob='*test_persistent_composition.py'
done
check_offline tests/modules/bonus tests/diagnostics/test_ux5_bonus_refund_chain.py
check_offline tests/modules/refund
check_offline qa/test_ux_v4_finance.py qa/test_ux_v5_ledger.py tests/e2e/ux4_uat/windows/test_manual_scenarios.py
check_offline tests/e2e/ux4_uat --ignore=tests/e2e/ux4_uat/windows/test_manual_scenarios.py
check_offline tests/e2e/ux5_uat --ignore=tests/e2e/ux5_uat/test_reconciliation.py --ignore=tests/e2e/ux5_uat/test_revenue.py
check_offline tests/e2e/ux5_uat/test_reconciliation.py::test_read_boundary
check_offline tests/e2e/ux5_uat/test_revenue.py -x
node --test apps/admin/tests/expenditure.test.mjs tests/modules/payables/ux5-payable-workbench.test.mjs
```

- modules、g10 均退出 0。finance_control 53 過、finance 48 過、payables 54 過、ux5_ledger 43 過（含 40 天及 G10）。refund 18 過、21 預期失敗、上述 40 天 1 敗，退出 1。退款 G10 保留款收入與獎金 G10 均為跨卡預期失敗，不能列為通過。
- qa、ux4 均退出 0。Q4 原 6、Q 23、manual 14、其餘 UX4 28 過。追加月末、閏日、中斷還原與超額預覽後，`cf881dbee007630a9a7da7581a4ce88d121aa85a` 的 Q4 共 11 過，另以交接 test_source.py 驗兩例，limits 退出 0。實測認列 2630，2631 回 409、送出 0，500 結果未知、送出 1。原版 before-run 及 old-uat 均在預覽 500 回 409，兩代工具分開驗證。
- on-branch 的 test_refund_chain、test_unknown_refund_and_isolation、恢復 test_read_boundary、test_ledger_and_http_boundary 通過，S15.1 test_read_boundary 回報 wrong reconciliation original, version or settlement line。revenue-current 的 test_mounted_app_and_receipt 回報 wrong revenue journal lines。兩組退出 1。**待協調 tests/e2e/ux5_uat/receipt.py** 的 reconciliation_original、revenue_originals、revenue_detail、畫面還原與控制批次綁定。在隔離副本接上該檔的驗證邏輯，獨立副本 `81439c56e6a5c890365a50cdd1116c2aec32a9a1` 跑 `check_offline tests/e2e/ux5_uat/test_{reconciliation,revenue}.py` 206 過，control 退出 0。僅作合併前相容性證據。
- dom 40 過，TypeScript 兩個專案與 Vite build 均退出 0，主 JS 超過 500 kB 警示。contracts 中的 `python3 scripts/validate_contracts.py`、`validate_sql.py`、`validate_docs.py`、`check_contract_generator_parity.py`、`python3 -m longhao_platform.main --check` 均退出 0。358 操作、695 schema、82 事件、14 模組載入。SQL 14 檔 2819 敘述只驗語法，未跑 PostgreSQL、RLS 或正式遷移。
- 原 run 52069546315 的 contracts-and-documentation 第 11 步、ux5-uat、Chrome refund、Edge refund、Chrome diagnostics 都須以新 SHA 判定。舊收據 5 BLOCKED、執行 0。VM 不啟動瀏覽器或伺服器。未完成原生同版收證、獨審與合併，保留 operational_acceptance_sha 與 ux_v5_acceptance_report 待合併版重驗。核決額、認列、分攤、獎金、付款日程及會計科目均待核定。

### 分支複核與待協調範圍

本輪基準為 `313f3a1fdd0eb69b8635773cbe96caff33ff767c`，已推送的測試版本為 `codex2/ux5-ledger` 的 `cf881dbee007630a9a7da7581a4ce88d121aa85a`。查核時 origin/dev 為 `b6992408679d51a9e47a35047500277d441da1b7`，新增兩筆沒有更動上述四檔。PR #589 仍指向舊分支，不能採用其 CI 作為本版證據。

- `git diff --name-only 7283ae40..cf881dbe` 僅有 Q4、UX4 manual_scenarios、UX5 run、兩份獎金測試和 S。接手後未再修改 API、事件、RBAC 或遷移。
- 交接補丁位於本機 `.artifacts/ux5-ledger-c2-1227/four-consumers.patch`，SHA-256 為 `22781ce02288963e362905b4048864e254667dc1322c73b7fcec2fdd47444ada`。從同目錄 isolated 的 ac013606 到 81439c56 取 receipt.py 及三份跨模組測試。排除已落地的 run.py。工作樹執行 `git apply --check ../../../ux5-ledger-c2-1227/four-consumers.patch` 退出 0，僅檢查相容性。四檔仍待 Supervisor 協調。
- `operational_acceptance_sha` 尚缺同版合併與執行證據。`ux_v5_acceptance_report` 尚缺同版 1440×900 繁中瀏覽器收據及跨模組驗收。離線測試與隔離副本都不能取代。

### 離線 UAT 中斷後複驗

上輪 offline 收集 1120 例，在 98% 中斷，留下 1098 過、4 敗和 18 例未得結果。沒有最終退出碼。以下在 cf881dbe 重跑 4 個失敗及 18 個未完成案例。使用上方 check_offline 函式，無瀏覽器、無監聽服務。

```bash
check_offline tests/e2e/ux5_uat/test_catalog.py::test_catalog_dispatch_and_cli tests/e2e/ux5_uat/test_service.py::test_reject_flow_write tests/e2e/ux5_uat/test_runner.py::test_all_selected_share_member_fixture
check_offline tests/e2e/ux5_uat/test_service.py::{test_interrupted_flow_is_a_failure,test_service_dispatch_and_cli,test_mounted_service_app}
```

- resume 退出 1，目錄 3 例與服務寫入 13 例通過。共用測資 1 敗，經 `reconciliation_evidence` 到 `receipt.py:1868 reconciliation_original` 拒絕原件，與 S15.1 單案同一錯誤。隔離版 81439c56 的 combined 單案 1 過，僅供定位。
- service-tail 退出 0，服務中斷、命令列分派與掛載共 5 過。兩組各有 2 項相依套件棄用警告。以上結果分開計算，未取得完整套件通過證據。

### 交叉檢查 PR #619 與按日認列測資

以同一基準 313f3a1f 的 `fb10c7a15c8977595ce8f67bb17a9fc5cf2f71d8` 執行
`check_offline qa/test_ux_v4_finance.py qa/test_ux_v5_ledger.py tests/modules/ux5_ledger`。
77 過，退出 0，Starlette TestClient 相依套件棄用警告 1 筆。原始紀錄在
`.artifacts/ux5-ledger-c2-1227/fb10-regression`。本輪只更新驗證紀錄，未更動產品、契約或遷移。

在獨立 Git 索引按檔檢查 four-consumers.patch，結果見同目錄 fb10-compat。
fb10c7a1 和 dev b6992408 均四檔相容。#569 的 receipt.py 與 #592、#607 的兩份
40 天測試也能套用。#567 和 #619 的歸屬測試不能直接套用。
#619 的 `af04ec3f068d885ae7ef11ab72e84ce97b5dde3f` 三方檢查即使退出 0 仍報
`with conflicts`。該版引入 WINDOWS 和 termination_request，須保留兩者。
若 #619 先合併，原補丁排除 ownership_pool，該檔改用下列替代補丁。
僅新增 earned_refund_window 匯入並限制在 test_c_e03_refund_and_termination_only_add_an_adjustment
的 month_close 呼叫，保留 500 元請求、回執與終止驗證。

```bash
(
  export GIT_INDEX_FILE=$(mktemp -d)/index
  git read-tree af04ec3f068d885ae7ef11ab72e84ce97b5dde3f &&
  git apply --cached --check --verbose ../../../ux5-ledger-c2-1227/ownership-after-619.patch
)
```

替代補丁 SHA-256 為 `8660745dcade9997629e1e1b0ce24dda2d1ad4365dba8cdc57782098a919bb25`。
檢查退出 0，只驗文字相容性。四檔尚未獲本卡寫入範圍，未套用或在 #619 上執行行為測試。
原 PR #589 仍是 5679d01b，兩項合併後驗收均未取得。

### 6571b53f 與 #619 更新後的整合檢查

基準 `313f3a1fdd0eb69b8635773cbe96caff33ff767c`，本分支
`6571b53f3f58edd2855f09bf12355adb432dc359`。與 dev
`b6992408679d51a9e47a35047500277d441da1b7` 模擬合併無衝突。
以本分支原件執行下列離線測試，退出 1，5 敗、1 項套件棄用警告。
依序為兩筆 3757 與全年期望不符、預覽 409 refund_allocation_exceeds_source、
reconciliation_original 拒絕原件及 revenue_originals 拒絕分錄。證據在
`.artifacts/ux5-ledger-c2-1227/6571-repro`。前列隔離副本結果不能當成本分支通過。

```bash
check_offline \
  tests/modules/refund/test_ux5_refund_subflow_behavior.py::test_a_e03_a_disputed_amount_delays_neither_the_end_nor_the_revenue_cutoff \
  tests/modules/ux5_subscription/test_ux5_subflow_behavior.py::test_uc04_d_n01_parallel_addon_renewal_and_targeted_termination_isolate_contracts_and_stop_revenue \
  tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py::test_c_e03_refund_and_termination_only_add_an_adjustment \
  tests/e2e/ux5_uat/test_reconciliation.py::test_read_boundary \
  tests/e2e/ux5_uat/test_revenue.py::test_mounted_app_and_receipt
```

#619 新頭 `22906e99d00c927935a8514b2883833a5db21254` 的獨立索引仍可用
four-consumers.patch 排除 ownership_pool，再檢查 ownership-after-619.patch。
兩次 `git apply --cached --check --verbose` 均退出 0，見 6571-compat。未套用四檔。
另以以下命令檢查兩分支契約整合，未改動任一分支的契約。

```bash
git merge-tree --write-tree --name-only 6571b53f 22906e99
# 退出 1，僅 api/openapi.yaml、api/schema-index.json 衝突。取輸出第一行的樹。
tmp=$(mktemp -d)
git archive 98e39cd6834d806001c36b94c4b952fa3e013884 api events mocks config scripts project/module-manifest.json qa/test-catalog.json apps/admin/src/registry.json | tar -x -C "$tmp"
(cd "$tmp" && python3 api/build_contracts.py && python3 scripts/validate_contracts.py)
```

隔離目錄重建及驗證均退出 0，358 操作、702 schema、82 事件、正例 653、反例 664，
見 6571-contracts619。比對 api、events、mocks 的 Git blob，只有上述兩檔不同。
若 #619 先合併，同步時需從合併後的產生器重建並再驗。未執行瀏覽器、PG 或外部服務。
`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 仍缺同版驗收證據。

### 四檔修改範圍與平行 PR 核對

在 `af5a5fd19c43a4fa365e4b4cf431047462b3f5d9` 重跑上節五例，退出 1，
5 敗、1 警告。退款與訂閱各得到 3757，歸屬測試預覽回 409，
S15.1 原件和 S15.2 分錄仍遭拒。詳見 `.artifacts/ux5-ledger-c2-1227/af5a-repro`。
該目錄的 af5a-compat 記錄各 PR 頭，分別以 dev b6992408 與本分支為基準
執行 `git merge-tree --write-tree --name-only <基準> <頭>`，並以獨立索引
`git read-tree <頭>` 後執行 `git apply --cached --check --verbose` 檢查 four-consumers.patch。

| PR | 與 dev／本分支模擬合併退出碼 | 補丁檢查退出碼與協調事項 |
| --- | --- | --- |
| #607 af189c7a、#592 f8351572 | 各 1／1 | 各 0。兩支都動到退款及訂閱測試，解完既有衝突後需再核對 40 天斷言 |
| #660 682de1ca、#662 d1f5b917 | 各 0／0 | 各 0。兩支均未改動四檔 |
| #619 22906e99 | 0／1 | 1。僅歸屬測試補丁不合，替代補丁與契約重建見上節 |

本分支與 dev 的四檔補丁各檢查通過，尚未取得四檔修改範圍，未套用。
上述僅為文字相容性檢查，兩項合併後驗收仍待執行。

## 歷史附錄：舊版 run.py 與 receipt.py 差異

```diff
diff --git a/tests/e2e/ux5_uat/receipt.py b/tests/e2e/ux5_uat/receipt.py
index 0e415109..98b6e242 100644
--- a/tests/e2e/ux5_uat/receipt.py
+++ b/tests/e2e/ux5_uat/receipt.py
@@ -1,7 +1,8 @@
 """Source-bound UX5 coverage and offline verification. No product acceptance authority."""
 import argparse
 from collections.abc import Callable
-from datetime import datetime, timedelta, timezone
+from datetime import date, datetime, timedelta, timezone
+from decimal import ROUND_DOWN, Decimal
 import hashlib
 import json
 from pathlib import Path
@@ -1593,36 +1594,47 @@ def refund_evidence(folder, context, trace, code, evidence):

 RECONCILIATION_PHASES = ("list", "source", "linked", "reload", "denied")
 RECONCILIATION_BASE = "/api/v1/finance/reconciliation-items"
-RECONCILIATION_LIST = RECONCILIATION_BASE + "?limit=30"
+RECONCILIATION_LIST = RECONCILIATION_BASE + "?limit=30&state=open"


 def reconciliation_view(phase, source, problems):
-    """Reconstruct UI-28, including the empty payment lookup and both denial alerts."""
+    """Reconstruct UI-28: the open queue, the three-source detail, the empty payment lookup and both denial alerts."""
     def money(value):
         return value["amount"] + " " + value["currency"]

     item = source["item"]
     denied = phase == "denied"
     alerts = [f'操作失敗：{p["code"]}：{p["detail"]}（{p["correlation_id"]}）' for p in problems]
-    view = dict(heading=["PSP 與銀行差異"], headers=[], rows=[], title=[], fields=[], sha256=[],
-                buttons=[["查詢", False], ["重新整理", False]], inputs=[["id", ""]], forms=1,
-                records=0, hidden=0, alerts=alerts, deniedText=None)
+    lookup = ["查詢", False]
+    view = dict(heading=["收款對帳差異"], headers=[], rows=[], title=[], fields=[], sha256=[],
+                buttons=[["重新整理", False], ["重查原交易", False], lookup],
+                inputs=[["", ""], ["", "open"], ["id", ""]], forms=1, records=0, hidden=0, alerts=alerts, deniedText=None)
     if denied:
-        view["deniedText"] = "收款與對帳退款案件收入認列月結與匯出獎金調整原付款 ID查詢PSP 與銀行差異重新整理" + "".join(alerts)
+        view["deniedText"] = (
+            "收款與對帳退款案件收入認列月結與匯出支出與應付獎金調整收款對帳差異"
+            "差異類型 全部未配對短溢收與費用第三人付款重複結算時差處理狀態 全部待處理查明中已轉其他流程已結案重新整理"
+            + "".join(alerts) + "重查原交易原付款 ID查詢")
         return view
-    view.update(headers=["差異", "應收", "實收", "狀態", "明細"], records=1,
-                rows=[[item["difference_type"], money(item["expected_amount"]), money(item["actual_amount"]),
-                       item["state"], "查看來源"]])
-    view["buttons"].append(["查看來源", False])
+    difference = money(item["difference_amount"])
+    view.update(headers=["差異", "應收", "實收", "差額", "日期", "狀態", "負責人", "明細"], records=1,
+                rows=[["結算未配對", money(item["expected_amount"]), money(item["actual_amount"]), difference,
+                       item["business_date"], "待處理", "財務作業員", "查看來源"]],
+                buttons=[["重新整理", False], ["查看來源", False], lookup])
     if phase == "list":
         return view
     line = source["statement_line"]
-    return dict(view, records=3, title=["差異 " + item["id"], f'狀態 {item["state"]} · 覆核人 尚未覆核'],
-                fields=[["PSP／批次", line["provider"] + " · " + line["batch_ref"]],
-                        ["PSP 原交易", line["provider_transaction_ref"]],
-                        ["銀行入帳", line["settlement_date"] + " · " + line["bank_line_ref"]],
-                        ["清算總額／費用／淨額", " ／ ".join(money(line[k]) for k in ("gross", "fee", "net"))],
-                        ["清算附件及 SHA-256", line["statement_asset_id"] + line["statement_sha256"]]],
+    return dict(view, records=3, heading=["收款對帳差異", "結算未配對 · 待處理"],
+                headers=[*view["headers"], "項目", "契約應收", "金流交易", "銀行結算"],
+                buttons=[*view["buttons"][:2], ["查原交易", False], lookup],
+                title=[f"差額 {difference}（系統計算） · 負責 財務作業員",
+                       f'差異 {item["id"]} · 第 {item["version"]} 版 · 覆核人 尚未覆核',
+                       "會計科目與成本中心：無核定對照表，待設定。", "須由匯入人以外的財務覆核員決定。"],
+                fields=[["識別", "尚未連到應收", "查無原付款",
+                         f'{line["provider"]} · {line["batch_ref"]}金流編號 {line["provider_transaction_ref"]}{line["bank_line_ref"]}'],
+                        ["金額", "—未稅 — ／ 稅 —", f'通知實收 {money(item["actual_amount"])}已退款 —',
+                         f'總額 {money(line["gross"])}費用 {money(line["fee"])} ／ 淨額 {money(line["net"])}'],
+                        ["時點與依據", "—", "尚未確認收款附件 —",
+                         f'{line["settlement_date"]}附件 {line["statement_asset_id"]}SHA-256 {line["statement_sha256"]}']],
                 sha256=[line["statement_sha256"]])


@@ -1644,7 +1656,9 @@ def reconciliation_original(world, selected):
     row = dict(id=item["id"], tenant_id=TENANT, version=1, created_at=item["created_at"],
                updated_at=item["created_at"], allowed_actions=[], settlement_id=item["settlement_id"],
                payment_id=None, difference_type="unmatched_settlement", expected_amount=twd(0),
-               actual_amount=twd(1200), state="open", owner_id=None, resolved_by=None)
+               actual_amount=twd(1200), state="open", owner_id=FINANCE_OPERATOR, resolved_by=None,
+               difference_amount=twd(1200), business_date=date, owner_role="finance_operator",
+               reason_code=None, case_handoff=None)
     line = dict(import_id=batch["id"], provider="synthetic_payment_provider", batch_ref=batch["ref"],
                 settlement_date=date, statement_asset_id=batch["asset"], statement_sha256=batch["sha256"],
                 provider_transaction_ref="ptx-unknown01", bank_line_ref="bank-line-0002",
@@ -1773,8 +1787,32 @@ def revenue_period(day):
     return start.isoformat(), (start + timedelta(days=31)).replace(day=1).isoformat()


+def revenue_control_cutoff(previous, context):
+    """An instant inside the control period that only this capture would choose. It enters the run key and manifest."""
+    offset = int(canonical(context)[:16], 16) % (24 * 3600 * 10**6)
+    start = datetime.fromisoformat(previous).replace(tzinfo=timezone.utc)
+    return (start + timedelta(microseconds=offset)).isoformat(timespec="microseconds").replace("+00:00", "Z")
+
+
+def revenue_share(world, start, end):
+    """UC-15-B: the served days of this month, cumulative and cut to whole TWD, never the collected prepayment."""
+    service = world["service"]
+    first, last = date.fromisoformat(service["start"]), date.fromisoformat(service["end"])
+    low, high = max(first, date.fromisoformat(start)), min(last, date.fromisoformat(end))
+    billed = Decimal(service["untaxed"])
+    require(service["untaxed"] == "34285.71" and service["collected"] == "36000" and first < last and low < high,
+            "wrong revenue service or billed amount")
+
+    def earned(day):
+        served = (day - first).days
+        return billed if day == last else (billed * served / (last - first).days).to_integral_value(ROUND_DOWN)
+
+    amount = earned(high) - earned(low)
+    return low.isoformat(), high.isoformat(), format(amount, "f"), format(billed - amount, "f")
+
+
 def revenue_originals(world, context, seen):
-    """Recompute both manifests from the synthetic schedules, policy, cutoff and exact wire amounts."""
+    """Recompute both manifests from the synthetic service days, policy, cutoffs and exact wire amounts."""
     counts = dict(runs=2, recognitions=1, journals=1, payments=1, refunds=0, commands=6, outbox=2,
                   payables=0, adjustments=0, payout_batches=0, payout_lines=0,
                   platform_commands=0, platform_outbox=0, platform_audits=0)
@@ -1782,35 +1820,58 @@ def revenue_originals(world, context, seen):
             and world["unchanged"] is True and same(world["writes"], 0), "revenue ledger or payment changed")
     for key in ("schedule", "recognition", "journal"):
         finance_reference(seen, world[key])
-    require(world["lines"] == [["deferred_revenue_liability", "34285.71", "0"],
-                               ["service_revenue", "0", "34285.71"]], "wrong revenue journal lines")
     rows = world["rows"]
     require(isinstance(rows, list) and len(rows) == 2 and rows[0]["id"] < rows[1]["id"]
             and {row["state"] for row in rows} == {"calculated", "posted"}, "missing revenue runs")
     cutoff = datetime.fromisoformat(world["cutoff"])
     start, end = revenue_period(cutoff.date())
     previous, _ = revenue_period(cutoff.date().replace(day=1) - timedelta(days=1))
+    low, high, share, deferred = revenue_share(world, start, end)
+    require(world["lines"] == [["deferred_revenue_liability", share, "0"], ["service_revenue", "0", share]],
+            "wrong revenue journal lines")
+    policy = "service_period_straight_line_v1"
     for row in rows:
         posted = row["state"] == "posted"
-        policy = "service_period_straight_line_v1" if posted else "synthetic-" + canonical(context)
-        total = "34285.71" if posted else "0"
+        total = share if posted else "0"
         key = dict(period_start=start if posted else previous, period_end=end if posted else start,
-                   policy=policy, cutoff_at=world["cutoff"], dry_run=not posted)
-        manifest = canonical(dict(included=[world["schedule"]] if posted else [], excluded=[],
-                                  total=total, run_key=canonical(key)))
+                   policy=policy, dry_run=not posted,
+                   cutoff_at=world["cutoff"] if posted else revenue_control_cutoff(previous, context))
+        entry = f'{world["schedule"]}:{low}:{high}:{Decimal(share).normalize()}'
+        manifest = canonical(dict(entries=[entry] if posted else [], excluded=[],
+                                  total=str(Decimal(total).normalize()), run_key=canonical(key)))
         expected = dict(id=finance_reference(seen, row["id"]), tenant_id=TENANT, version=2 if posted else 1,
                         state=row["state"], created_at=row["created_at"], allowed_actions=[],
                         updated_at=row["updated_at"] if posted else row["created_at"],
                         period_start=key["period_start"], period_end=key["period_end"],
                         recognition_policy_version=policy, entry_count=int(posted), exception_count=0,
                         recognized_untaxed_total=dict(amount=total, currency="TWD"),
-                        deferred_remaining=dict(amount="1714.29" if posted else "0", currency="TWD"),
-                        calculation_manifest_sha256=manifest, journal_ids=[world["journal"]] if posted else [])
+                        deferred_remaining=dict(amount=deferred if posted else "0", currency="TWD"),
+                        calculation_manifest_sha256=manifest, journal_ids=[world["journal"]] if posted else [],
+                        dry_run=not posted, policy_status="TBD", prepared_by=FINANCE_OPERATOR,
+                        approved_by=FINANCE_CHECKER if posted else None, posted_at=row["updated_at"] if posted else None,
+                        accounting_date=(date.fromisoformat(end) - timedelta(days=1)).isoformat() if posted else None,
+                        adjusts_close_id=None)
         require(same(row, expected) and cutoff <= datetime.fromisoformat(row["created_at"])
                 <= datetime.fromisoformat(row["updated_at"]), "wrong revenue original or manifest")
     return {r["state"]: r for r in rows}


+def revenue_detail(world, row):
+    """A detail adds the service days and billed source behind each entry to its list row."""
+    entries = []
+    if row["state"] == "posted":
+        service = world["service"]
+        low, high, share, deferred = revenue_share(world, row["period_start"], row["period_end"])
+        entries.append(dict(
+            schedule_id=world["schedule"], contract_id=service["contract"], contract_service_id=service["contract_service"],
+            invoice_id=service["invoice"], service_period_start=service["start"], service_period_end=service["end"],
+            service_ended_on=None, recognized_from=low, recognized_to=high,
+            **{name: dict(amount=amount, currency="TWD") for name, amount in dict(
+                billed_untaxed=service["untaxed"], amount=share, collected=service["collected"],
+                prepayment_remaining=deferred).items()}))
+    return dict(row, entries=entries, exceptions=[], superseded=False)
+
+
 def revenue_view(rows, row, problems, lookup):
     """Reconstruct the entire finance panel and both panels' refusal state from validated GETs."""
     def money(m):
@@ -1825,7 +1886,7 @@ def revenue_view(rows, row, problems, lookup):
                 economics=["三條服務鏈的收入與成本"], deniedText=None)
     if problems:
         view.update(economics=[], deniedText=(
-            "收款與對帳退款案件收入認列月結與匯出獎金調整經營分析與單位服務經濟"
+            "收款與對帳退款案件收入認列月結與匯出支出與應付獎金調整經營分析與單位服務經濟"
             "資料模式已接通的模組資料合成對帳情境分析起始日分析結束日（不含）基準起日基準迄日（不含）套用"
             "依台北時間查詢，每期最長 366 天。基準期間留空可查單期。查資料缺口目前身分無權查看此資料。重試"
             "期間收入認列認列批次 ID查詢重新整理" + "".join(alerts)))
@@ -1940,7 +2001,7 @@ def revenue_observations(world, context, checks):
                         id=audit_id, at=audit["at"], actor=FINANCE_OPERATOR, tenant=TENANT, action=action,
                         result="success", subject=row["id"] if row else audit_id)), "wrong revenue read audit")
                     if row:
-                        body, etag = row, f'"{row["version"]}"'
+                        body, etag = revenue_detail(world, row), f'"{row["version"]}"'
                     else:
                         stamp = http["body"]["as_of"]
                         require(start <= datetime.fromisoformat(stamp) <= at, "stale revenue list")
diff --git a/tests/e2e/ux5_uat/run.py b/tests/e2e/ux5_uat/run.py
index d4e0af83..6c8972f4 100644
--- a/tests/e2e/ux5_uat/run.py
+++ b/tests/e2e/ux5_uat/run.py
@@ -800,7 +800,7 @@ class ReconciliationWorld(FinanceWorld):
     """Use the unmatched settlement already imported by synthetic_seed.finance_operations."""

     prefix = "/api/v1/finance/reconciliation-items"
-    startup = prefix + "?limit=30"
+    startup = prefix + "?limit=30&state=open"

     def __init__(self, app, summary, refund):
         from fastapi.testclient import TestClient
@@ -1150,9 +1150,11 @@ class RevenueWorld(ReadOnlyWorld):
             previous, _ = seed._month(demo.now.replace(day=1) - timedelta(days=1))
             cutoff = seed.iso(datetime.now(UTC))
             # A distinct, unposted control makes a stale selection observable in either list order.
+            # Its cutoff carries the capture binding, because an unknown policy cannot be tried (UC-15-B E01).
             demo.call("finance-operator", "POST", "/finance/revenue-runs", dict(
-                period_start=previous, period_end=start, dry_run=True, cutoff_at=cutoff,
-                recognition_policy_version="synthetic-" + receipt.canonical(binding)))
+                period_start=previous, period_end=start, dry_run=True,
+                cutoff_at=receipt.revenue_control_cutoff(previous, binding),
+                recognition_policy_version="service_period_straight_line_v1"))
             pending = demo.call("finance-operator", "POST", "/finance/revenue-runs", dict(
                 period_start=start, period_end=end, dry_run=False, cutoff_at=cutoff,
                 recognition_policy_version="service_period_straight_line_v1"))
@@ -1178,8 +1180,13 @@ class RevenueWorld(ReadOnlyWorld):
                         and posted.currency == journal.currency == recognition.currency == "TWD"
                         and posted.recognition_policy_version == recognition.policy_version
                         and posted.recognized_untaxed_total == recognition.untaxed_amount, "unlinked revenue posting")
+        schedule = self.before.service_schedules[receipt.TENANT, recognition.schedule_id]
+        invoice = self.before.invoices[receipt.TENANT, schedule.invoice_id]
         self.originals = dict(
             rows=[row.to_api([]) for _, row in sorted(self.before.revenue_runs.items())],
+            service=dict(contract=invoice.contract_id, contract_service=schedule.contract_service_id, invoice=invoice.id,
+                         start=schedule.period_start.isoformat(), end=schedule.period_end.isoformat(),
+                         untaxed=str(schedule.untaxed_amount), collected=format(invoice.paid_amount.normalize(), "f")),
             cutoff=wire_time(posted.cutoff_at), schedule=recognition.schedule_id,
             recognition=recognition.id, journal=journal.id,
             lines=[[line.account_code, str(line.debit), str(line.credit)] for line in journal.lines])
```
