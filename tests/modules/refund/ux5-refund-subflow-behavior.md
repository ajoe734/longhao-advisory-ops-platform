# UC-16 退款與拒付行為驗證

## UX5-REFUND-DEV-7 正式財務入口

接回 [UX5-REFUND 第 4 節](../../../project/ux-v5-workpackets/UX5-REFUND.md) 的 W01、W03、W04、W05。G10、G11、G13、G14、G15、G17、G18、G20 已改成一般測試，八個函式內的原斷言都保留。G1、G6、G12 在本次基線已通過。下方 DEV-4 的舊輸出與當時的 CI 結果保留供比對。

**跨模組夾具**　帳務與分析共七個案例原本缺少 M04 接線或合成申辦歸屬，已在兩個夾具補上，見下方「跨模組核准夾具」。未接資格來源時，正式入口仍拒絕核准與出款。

### 修正依據與驗證

- 基線為 `origin/dev@b2751ba98a5ebc659ab1bcf4b32ce76c3b9289eb`。已核對 #527 的子流程、#729 的歷史付款、#745 的收款規則、#369 的原意圖、#636 的 M04 埠，以及 #668、#691、#754 的整合與收證邊界。#660 的隔離提案和 #696 的重建工具僅供對照，未將補丁套入工作樹。
- [M14 服務](../../../apps/api/src/modules/finance_control/service.py)、[資格與通路埠](../../../apps/api/src/modules/finance_control/ports.py)、[模組組裝](../../../apps/api/src/modules/finance_control/plugin.py)、[收入追溯](../../../apps/api/src/modules/finance_control/traceability.py) 是產品變更範圍。HTTP、事件、SQL 及資料表欄位不變。合成環境在呼叫時依登入者與原付款查 M04。持久化主機須由 `M14Host` 注入受信任的 `refund_eligibility`。
- **重現**　基線以 `--runxfail` 跑完整子流程，退出 1，16 過、20 個 `SpecGap`。另以 `1ef4b3fb3b95745c5e2f33a20000a0ac77fe86eb` 的兩個新測試跑相同產品，退出 1，兩項都重現。下表保留失敗輸出。
- **窄範圍**　`b540a74531999f772d46514f9938a3739e75b2d1` 跑 G14、G15、G17、G18、G20 與明確未送出的原鍵重送，6 過。 `bb48c29d49bc1aef731bf7e9caca52aff53c9c28` 跑 G10、G11、G13，3 過。兩次都用 `--runxfail`，退出 0。
- **持久化**　`25a780386d8a097c22dd094ec21a2a0299654f0f` 的 [PostgreSQL 測試](../finance_control/test_ux5_postgres_persistence.py) 中，`host_refund or unknown_result_is_query_only or duplicate_after_posting or incomplete_host` 共 4 過，退出 0。使用既有私有 socket 夾具、PostgreSQL 16.2、正式 migrations、M14/001、finance-control-persistence.sql 與 PostgresRepository。重啟後查核核准回執、重核、原鍵、一次分錄和已認列收入，未啟動產品伺服器。

| 驗收情境 | 基線實際輸出 | 修改位置與修正後行為 |
| --- | --- | --- |
| AML 未核決、拒絕 | `('pending', 202, 'accounting_adjusted', 1)`、`('denied', 202, 'accounting_adjusted', 1)` | `approve_refund` 查原付款，兩案均為 409、`approval_pending`、零提交。拒絕與退回仍可操作 |
| 逾期、查詢例外、未接或識別不符 | 原本沒有查詢 | [三時點測試](../finance_control/test_ux5_refund_guards.py) 在核准、通路查詢後和提交前變更資格、付款與通路回覆。M04 查詢在 M14 交易外，拒絕時只回中性錯誤。無關聯可依原核准流程完成 |
| 新結論與原案重核 | 原本未比較結論時間 | `_approval_time` 讀核准回執中的時間，避開資料庫每次寫入改動的時間戳。較晚結論使同案退回待核、清除舊核准資料、版本遞增。舊版本被拒，重核後一次出款 |
| G10 | `(1, 1, '0')` | `has_retained_payment`、`invoice_refunds` 讓保留款的預收及收入不被重複款的退回抵銷 |
| G11 | `(409, 'refund_allocation_exceeds_source')` | `_refund_request` 按同一條件檢查分攤。過帳後可退重複款，PG 另核對原收入及預收、稅、現金三條分錄 |
| G13 | `(201, 'approval_pending')` | 普通試算仍可檢視，送核須有同租戶、發票、客戶、申辦、幣別、全額且交易編號相異的有效保留款。核准和出款會重查 |
| G14 | `requested_amount exceeds the original payment amount` | 超額仍回 409 `refund_amount_exceeds_payment`，附占用該筆款項的退款識別 |
| G15 | `(201, 'approval_pending')` | 同筆付款已送出或待查時，即使餘額足夠也拒絕同額新案 |
| G17 | `(202, 'accounting_adjusted', 1)` | `_check_refund_payment` 阻止拒付後核准及提交，通路提交零次 |
| G18 | `('paid', 200)` | `_finalize_refund_confirmed` 接受原退款回執，保留 `disputed`，新案回 409 |
| G20 | `(503, 'refund_provider_duplicate_submit', 2)` | `execute_refund` 收到未知結果後只查原鍵。僅 `submitted` 能憑供應商的 `not_submitted` 重送原鍵。查無紀錄與呼叫端 `last_provider_status` 均不構成證明。正例在原斷言外加上明確的通路證明 |

### 重跑方式

在各版本的獨立工作樹中執行。舊版 AML 可在 `1ef4b3fb` 直接跑，亦可把該版測試放入基線的臨時封存副本。

```bash
export PYTHONPATH=.:apps/api/src
F=tests/modules/refund/test_ux5_refund_subflow_behavior.py
python -m pytest -q --runxfail --tb=short "$F"
python -m pytest -vv --tb=short tests/modules/finance_control/test_ux5_refund_guards.py -k original_payment_must_clear
python -m pytest -q --runxfail --tb=short "$F" -k 'the_retained_charge or a_duplicate_can_go or the_only_payment or refusal_names or the_same_amount_waits or an_approved_refund_stops or a_confirmed_refund_keeps or a_missing_record_is'
for group in refund finance_control aml_cft recovery ux5_ledger ux5_subscription bonus; do
  python -m pytest -q --tb=short -rs "tests/modules/$group"
done
for suite in qa/test_ux_v4_finance.py qa/test_ux_v4_recovery.py tests/diagnostics/test_ux5_finance_control_persistence.py; do
  python -m pytest -q --tb=short -rs "$suite"
done
```

### 驗證結果與版本

使用 Python 3.12.3、pytest 9.2.0 和合成資料。上方指令須分目錄執行。表中各列有重疊，不相加。A 是 `bb48c29d49bc1aef731bf7e9caca52aff53c9c28`，B 是 `d7bcf612a5e55eb73723403cf7e06ecc6f17ad88`。B 恢復了從核准時點的舊備份依原鍵查回已確認結果的行為。C 是 `c5c4b88e929d9aa40c7a9b7ed79eb549bb6bdd86`，與 B 相比只更新本文件。D 是 `4fcf26b6f4c86f3e6d10be54693cc1877d21d384`。最終 head、整目錄復原重跑與同版快檢結果見本分支 PR 與任務狀態。獨立審查、完整 CI、合併及外部驗收均未在此登錄為通過。

| 範圍 | 版本 | 通過 | xfail | 失敗 | 略過 | 退出碼 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 子流程整檔 `--runxfail`，12 敗均為下列母卡項目 | C | 24 | 0 | 12 | 0 | 1 |
| 指定八項 `--runxfail` | C | 8 | 0 | 0 | 0 | 0 |
| refund | A | 29 | 12 | 0 | 0 | 0 |
| finance_control，含記憶體與 PG16 | B | 218 | 0 | 0 | 0 | 0 |
| aml_cft | B 的產品程式 | 245 | 0 | 0 | 0 | 0 |
| recovery 的 `test_ux5_finance_restore_drill.py` | B 的產品程式 | 13 | 1 | 0 | 0 | 0 |
| 復原查詢競態兩案 | D | 2 | 0 | 0 | 0 | 0 |
| ux5_ledger | A、D 各一次 | 48 | 0 | 1 | 0 | 1 |
| ux5_subscription | A | 105 | 0 | 0 | 0 | 0 |
| bonus | A | 9 | 12 | 0 | 0 | 0 |
| qa/test_ux_v4_finance.py | B | 11 | 0 | 0 | 0 | 0 |
| qa/test_ux_v4_recovery.py | B | 16 | 0 | 0 | 0 | 0 |
| tests/diagnostics/test_ux5_finance_control_persistence.py | B | 76 | 0 | 0 | 0 | 0 |

- 首輪 `submitted` 同額試算回 200。補入同額占用後，`test_ux5_refund_guards.py` 與 `test_m14_uat.py` 當時 41 項通過。B 又增加異租戶、異付款、通路明確未送出與保留款不符等負例。核准、查詢後、提交前都檢查查詢順序與零提交。
- 復原目錄初跑在舊備份已出款的共用夾具出錯。B 保留查回原回執的路徑，未增加提交。檔內唯一 xfail 是 `test_approved_restore_changed_key_must_never_pay_twice`，核准時點的備份尚無通路鍵，與此次已送出或待查的原鍵規則分列。
- `04c1db822c871055567c5916f938f4487ee1a0cc` 以 `python -m pytest -q --tb=short tests/modules/recovery/test_ux5_remaining_gap_fix.py -k 'an_unresolved_retry or a_failure_that_an_unresolved'` 重現查詢途中收到失敗回呼，回 412 `stale_version`，1 過 1 敗，退出 1。D 的 `execute_refund` 在純查詢前先核對並遞增版本。仍未知時保留失敗回呼紀錄並繼續待查，已成功結果不覆寫。可出款的路徑仍在最後一次查詢後核對版本與資格。原兩案 2 過，退出 0，未增加提交。
- 帳務目錄以 `-k b_e02_a_refund_after` 重跑，基線 1 過、A 1 敗。另於 B 在獨立程序用原 `desk` 確認 `world.service("M04", "service") is None`，只給該程序的財務服務注入 `FakeRefundEligibility()`，同一測試原斷言全部通過。D 在獨立程序中用原測試函式做第二組定位。只在 M14 後註冊 M04 得 409，因為合成申辦未登記歸屬。在 `desk.paid()` 後為 M04 的 `application_access.register(desk.tenant, deal.application, deal.customer)` 登記歸屬，原斷言通過且只提交一次。此為夾具定位，表中仍列原始失敗。不得讓資格來源缺席時自動放行。
- `python scripts/validate_contracts.py` 退出 0，涵蓋 359 個操作、703 個 schema、83 個事件契約、656 個正例與 669 個負例。這些結果不表示外部整合已通過。

### G20 與重核交會時的重送

`8621abc7f916f14f978a9737574151a564e73da1` 的 HTTP 探測重現了另一條重送路徑。首次出款連線中斷，M14 已保存通路鍵。通路回覆未送出，但較新的 M04 決議使原案回到待核。重核後再次查詢已查無紀錄，`execute_refund` 只看 `approved` 就當成第一次出款，回 202 `accounting_adjusted`，合成通路提交與分錄各一次。

[回歸案例](../finance_control/test_ux5_refund_guards.py) 使用正式 M04、M14 HTTP 入口，僅模擬通路斷線及回覆。兩案都核對換鍵被拒、同鍵查詢兩次，並在重核後由呼叫端自報 `confirmed_absent`。

| 執行版本 | 沒有當次通路證明 | 當次查詢明確回覆未送出 | 結果 |
| --- | --- | --- | --- |
| `98cb65a71fbb58a9cd80d6a96634a22fda14afea`，加入測試，產品同 `8621abc7` | 誤出款並入帳 | 原鍵出款一次 | 1 敗、1 過，退出 1 |
| `6cd180877e6f538606708fb8e0f35a3c5108f46d`，`execute_refund` 要求首次出款尚無已保存的通路鍵 | `reconciliation_required`，零提交、零分錄、零確認事件 | 原鍵提交、分錄、確認事件各一次 | 2 過，退出 0 |

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/finance_control/test_ux5_refund_guards.py -k reapproved_attempt
```

同版另以 PostgreSQL 16.2 的既有隔離夾具及正式 `PostgresRepository` 執行兩組對照。首次斷線與再次核准後各強制重啟一次，核對原鍵持久化，再執行原鍵退款並重開 repository。無證明時查得待查、零提交、零分錄。有證明時查得已入帳、一次提交、一筆分錄。此為額外探測，退出 0，未計入 pytest 項數。使用既有 `finance.refund.provider_idempotency_key`，未改 schema。

### G15、G17、G18、G20 與核准備份還原

`36541f7772c4bd69b2901bb04abc2693ccaff61c` 的 `Scenario` 探測先送出一筆退款，再把 M14 還原至核准時的快照。假通路仍記得原鍵，查詢回覆 `unknown`。資格來源中斷時，`execute_refund` 回 503，退款卻仍是 `approved` 且沒有通路鍵。恢復來源並換鍵後出現第二次提交，回 `accounting_adjusted`。修正後相同探測回 409 `provider_idempotency_key_mismatch`，只保留第一次提交。

| 測試與入口 | 修正前 | 修正後 |
| --- | --- | --- |
| [記憶體與 HTTP](../finance_control/test_ux5_refund_guards.py) 還原 M14，保留 M04 和假通路。在原鍵查詢時遇到來源中斷、未核決、較新決議或拒付 | 原案停在 `approved` 或轉回 `approval_pending`，通路已知的嘗試沒有保存 | 仍回 503 或 409。原鍵及 `reconciliation_required` 一併保存。同額新案和換鍵遭拒，查無紀錄也不再出款。原鍵後續確認時，累計提交、分錄、事件各一次，拒付仍保留 |
| [PostgreSQL 16.2](../finance_control/test_ux5_postgres_persistence.py) 正式 `PostgresRepository` 已核准，假通路先收原鍵。停用資格來源，執行後強制重啟，恢復來源再重播同命令 | 重播沒有重現原本的 503 | 兩次均回 `refund_eligibility_unavailable`。再次重啟後查得待查與原鍵，無分錄。後續原鍵確認只有一筆分錄 |

首輪 `25a03b3c` 的前三例重現，拒付例因重入 HTTP 測試客戶端而中斷，未算重現。改由正式 `receive_payment_webhook` 送入拒付後，以下命令在 `866a383b15260c8ab75192552368897ce11d8633` 5 敗、退出 1，在 `30942d02832c3d34b0b031052e298e3e6b3f6a23` 5 過、退出 0。兩次均無略過。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short -rs \
  tests/modules/finance_control/test_ux5_refund_guards.py \
  tests/modules/finance_control/test_ux5_postgres_persistence.py -k recovered_attempt
```

`execute_refund.finalize` 先核對版本和通路鍵歸屬。若通路已有這筆嘗試，拒絕出款時也以同一交易記錄原鍵、待查狀態、稽核和命令回執。另以兩筆退款試用同鍵，資格來源已接和未接均拒絕第二案占用，退出 0。尚未送出的退款遇到較新決議仍須重核。備份沒有通路鍵且呼叫端第一次就換鍵的既有缺口仍由母卡追蹤。

### 跨模組核准夾具

[PR #760 的快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52921663050/job/163842994688) 在 `8621abc7` 退出 1，7,442 過、62 xfail、180 略過、7 敗。`6cd18087` 以以下指令重現相同的七個核准失敗。兩個夾具均在原可寫範圍外，後由 Supervisor 將兩檔納入本卡範圍。對照程序只為定位，未計為快檢通過。

[`36541f77` 快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52933223568/job/163880906991) 退出 1，7,444 過、62 xfail、180 略過、7 敗。本機同版重跑下列兩組仍是 1 敗及 6 敗。帳務檔在 UX5-LEDGER，分析檔在 UX5-OPPORTUNITY 及 UX5-KPI 的範圍。未放寬資格來源缺席或申辦歸屬不明時的拒絕規則。

| 觸發情境 | 原測試與原因 | 修正位置 |
| --- | --- | --- |
| 關帳後退款 | [帳務核准](../ux5_ledger/test_ux5_subflow_behavior.py#L502) 1 敗，退出 1。`desk` 關閉探索後只註冊 M14，資格來源缺席，回 503 | `desk` 在 M14 之後註冊 M04，`Desk.paid` 登記該筆合成申辦與客戶。關帳前後原斷言不變 |
| 已認列退款與分析鑽取 | [分析核准](../analytics/test_ux5_analytics_subflow_behavior.py#L293) 6 敗，退出 1。只對 M14 投影，M04 的 `application_access.customer_for` 查無申辦歸屬，回 409 | `_seed_three_chain_postings` 的 `include_refund` 內為 `standard_ref` 登記申辦與客戶。共用呼叫端 `test_ux5_remaining_product_gaps.py` 未改動 |

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q --tb=short -rs tests/modules/ux5_ledger -k b_e02_a_refund_after
python3 -m pytest -q --tb=short -rs tests/modules/analytics -k 'g14_e02_confirmed_earned or n01_step2_and_step3_drill or g14_earned_reversal_pre or g14_g9'
```

同一組指令在 `99c326526bb207b18cc141023f67a7fed4631467` 的匯出副本為帳務 1 敗（503 `refund_eligibility_unavailable`）、分析 6 敗（核准 409），均退出 1。`9a4507345` 補上兩個夾具後，分析六例 6 過、帳務整個目錄 49 過，均退出 0。兩檔合計新增 5 行，只有匯入、註冊與歸屬登記，斷言、金額與案例未改。

| 修正前失敗的案例 | 99c32652 |
| --- | --- |
| `test_b_e02_a_refund_after_the_close_adds_a_journal_and_keeps_the_closed_figures` | 503 |
| `test_gap_g14_e02_confirmed_earned_refund_reversal_not_deducted_from_recognized_or_contribution` | 409 |
| `test_n01_step2_and_step3_drill_down_cross_checks_cases_costs_and_isolation` | 409 |
| `test_g14_earned_reversal_pre_refund_snapshot_and_unearned_only_refund` | 409 |
| `test_g14_g9_economics_and_refund_records_no_drift_across_late_webhook` | 409 |
| `test_g14_g9_missing_confirmation_events_withhold_affected_flows_and_recover` | 409 |
| `test_g14_g9_late_payment_and_refund_webhooks_no_drift_and_replay_idempotent` | 409 |

### 同類夾具盤點

全庫搜尋 `FinanceControlService(`、`M14Host(`、`finance_control` 外掛註冊、退款核准與出款路徑，以及 `refund-service` 身分。除上述兩檔外，沒有其他夾具需要補接線或歸屬。

| 宿主 | 檔案 | 判定 |
| --- | --- | --- |
| 只註冊 M14 並核准退款 | `tests/modules/ux5_ledger/test_ux5_subflow_behavior.py` | 本次補上 M04 與歸屬 |
| 完整 App，但申辦只投影到 M14 | `tests/modules/analytics/test_ux5_analytics_subflow_behavior.py`，`test_ux5_remaining_product_gaps.py` 共用其種子 | 本次補上歸屬 |
| 直接建立財務服務或 `M14Host` | `tests/modules/finance_control` 的 `conftest.py`、`test_m14_uat.py`、`test_ux5_postgres_persistence.py`，以及 `tests/diagnostics/test_ux5_finance_control_persistence.py`。`scripts/recovery_finance_drill.py` 沿用其中的 PG 夾具 | 已明確注入資格埠 |
| 完整 App，申辦由正式流程或合成種子登記 | `tests/modules` 的 `refund`、`aml_cft`、`bonus`、`recovery`、`service_cases`、`ux5_subscription` 子流程與 `finance_control/test_ux5_refund_guards.py`。`qa/test_ux_v4_finance.py`、`test_ux_v4_recovery.py`、`test_ux_v4_analytics.py`、`test_ux_v4_uat.py`。`tests/diagnostics/test_ux5_bonus_refund_chain.py`。`tests/e2e/ux4_uat/windows`、`tests/e2e/ux5_uat`、`tools/ux4-uat-remaining-windows` | 不需改動 |
| 只註冊 M14，不核准也不出款 | `tests/modules/refund/test_refund_intent.py`（只退回修改）、`finance_control/test_ux5_payment_collection.py`、`finance_control/test_ux5_revenue_currency.py`、`tests/modules/finance/test_ux5_spending_postgres.py`、`qa/test_ux_v5_ledger.py`、`apps/admin/tests/ledger_bridge.py`、`tests/diagnostics/ux5-ledger-mixed-currency.py` | 不受影響 |

### PostgreSQL 三個時點的拒絕

原有 PG 案例只涵蓋未接來源與較新決議，AML 未通過、逾期、查詢例外與核准後遭拒付僅有記憶體版。`0f31be53` 補上 `test_a_refusal_at_each_release_check_is_durable_and_submits_nothing`，在核准、通路查詢後與提交前各觸發四種變化。每次拒絕後強制重啟資料庫再讀回，核對退款狀態與版本不變、沒有通路鍵、零提交、零分錄，拒付狀態保留，稽核不含來源例外內容。3 過，退出 0。在匯出副本停用資格與付款狀態檢查後，同三例皆敗，退出 1。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/finance_control/test_ux5_postgres_persistence.py -k refusal_at_each
```

### 重複款退回後保留款遭拒付

送審前自查 G10 時發現。重複款已確認退回後，保留款若再遭拒付，`has_retained_payment` 因保留款不是 `paid` 而不成立，已結案的退回被重新算進服務餘額。單筆付款遭拒付時，應認列收入不變，兩者不一致。

| 儲存 | 案例 | `a803711db`，產品同 `dad5ba54` | `587eac013` |
| --- | --- | --- | --- |
| 記憶體與 HTTP | [`test_a_dispute_on_the_retained_payment_does_not_charge_the_settled_duplicate_to_the_service`](../finance_control/test_ux5_refund_guards.py) | 預收餘額由 1142.86 變 0 | 拒付前後餘額與應認列收入相同，兩筆排程都可認列 |
| PostgreSQL 16.2，拒付後重開 repository | [`test_a_settled_duplicate_leaves_the_disputed_retained_payment_its_revenue_on_restart`](../finance_control/test_ux5_postgres_persistence.py) | 0 筆可認列、1 筆例外 | 1 筆可認列並過帳 |

已確認的退回改為只核對保留款曾實際收款，不再看它目前的狀態。申請、核准與出款前仍要求保留款為 `paid`，拒付後不能以它為由退款。修正前 2 敗、退出 1。修正後連同既有重複款案例 14 過、退出 0。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/finance_control/test_ux5_refund_guards.py tests/modules/finance_control/test_ux5_postgres_persistence.py -k 'retained_payment or duplicate'
```

### 證據匯出案例的固定到期日

[快檢 53058145969](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53058145969/job/164296294241) 在 `1f9c4586` 退出 1，唯一失敗是 [`test_uat_m14_010_evidence_export_manifest_traces_audit_chain`](../finance_control/test_m14_uat.py)，預期 `ready` 得 `expired`。測試把到期日寫死為 `2027-01-01T00:00:00Z`，而 `EvidenceExport.to_api` 以系統時間判斷到期，不看夾具的固定時鐘，因此 2027-01-01 起必定失敗。這與退款防護無關。未含本卡變更的 `origin/dev@c0fdbf2e05f36f2b6aa9fe16201359bbd4086915` 同日重跑同一案例，也以相同訊息退出 1。

該案例的到期日改為執行時間加一天，斷言與產品程式未改。同目錄另有三處使用相同到期日，都不檢查 `ready`，不受影響，維持原樣。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/finance_control/test_m14_uat.py -k uat_m14_010
```

### 母卡待辦

G2 終止後未結負債、G3 至 G5 公式及覆核與受款證據、G7 和 G8 退回與改版、G9 退較晚款的服務保留、G16 明確失敗後的修正、G19 與 G21 和 G22 拒付期限、處置與裁決仍由 UX5-REFUND 接續。G5 有兩個案例，以上合計 12 個預期失敗。另須處理同申辦另案核准與原付款遭拒的隔離，以及復原到核准備份後換鍵的風險。退費公式、替代受款與拒付政策維持 TBD。

只使用合成身分、測試資料與假通路。S16.1 至 S16.3 繁中 1440×900 畫面、正式金流、外部驗收、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 留給母卡。合併後將上表交回，未改母卡候選或登錄驗收。

---

## UX5-REFUND-DEV-4 歷史驗證紀錄

十案都有對應的測試或缺口紀錄，但產品**尚未完整符合 UC-16**。[新增測試](test_ux5_refund_subflow_behavior.py)共 36 項：15 項通過，21 項是缺口（G2 至 G5、G7 至 G22，G5 有兩項），零略過。缺口以 `strict xfail` 記錄，不算通過。

G1、G6 已由 UX5-SUBSCRIPTION 修復，見[修復紀錄](#修復紀錄g1g6)。「版本與結果」與「前一候選的 CI 失敗」保留 DEV-4 當時的數字（13 項通過、23 項缺口）。

最需要先處理的五項，都牽涉錢或服務：

- **G17**：付款已被拒付，先前核准的退款仍會出款。
- **G18**：退款確認後，同一筆付款的拒付狀態被清掉，又可再退款。
- **G15**：部分退款結果未知時，同額新退款仍可送出。
- **G9**：重複扣款退回的是較晚那筆時，原服務被停。
- **G10**：重複扣款退回後，保留那筆的收入不再認列。

本卡接回 [UX5-REFUND](../../../project/ux-v5-workpackets/UX5-REFUND.md) 第 4 節及 W01 至 W05。只新增這兩個檔案，未改產品程式、既有測試或 CI。

## 版本與結果

| 項目 | 值 |
| --- | --- |
| 分支 | `claude2/ux5-refund-dev-4` |
| 已合併的 dev | `b5437d063c807591f95df925000bb54d2dda9246`，已含 #494（`9f242240`）與 #358（`e5e42dcd`） |
| 測試實跑版 | `56b9b6eae63aee0879d13142f5a5e00809c5b5a7`（前一候選 `33f1b935` 與上列 dev 的正常合併） |
| 候選 | 實跑版之後只加入本文。候選完整 SHA 見 PR head 與 handoff 的 `CANDIDATE_SHA` |
| 環境 | Python 3.12.3，倉庫 `.venv`，合成資料，記憶體儲存 |

三個模組目錄各有同名的 `conftest.py`，合成一條命令會在收集階段失敗，須分開執行。CI 也是逐目錄執行。

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -rs tests/modules/refund
python3 -m pytest -q -rs tests/modules/finance_control
python3 -m pytest -q -rs tests/modules/contracts_entitlements
# 重現全部缺口並印出實際輸出，預期退出 1
python3 -m pytest -q --runxfail --tb=line tests/modules/refund/test_ux5_refund_subflow_behavior.py -k gap
# 儲存測試登錄檢查
python3 -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
```

| 命令 | 退出碼 | 通過 | 缺口 | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `tests/modules/refund` | 0 | 17（新增 13，既有 4） | 23 | 0 | 0 |
| `tests/modules/finance_control` | 0 | 53 | 0 | 0 | 0 |
| `tests/modules/contracts_entitlements` | 0 | 42 | 0 | 0 | 0 |
| 缺口重現 | 1 | 0 | 0 | 23，全部是 `SpecGap` | 0 |
| 登錄檢查 | 0 | 1 | 0 | 0 | 0 |

只有 `SpecGap` 會記為缺口。準備步驟出錯，或缺口修好後意外通過，都會讓整套測試失敗。

### 前一候選的 CI 失敗

前一候選 `33f1b935b4458f9d0b41f1e9af6124736ca62ec4` 在 PR #527 的 [run 51568525735](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51568525735)（attempt 1）有三項瀏覽器工作失敗，都停在第 8 步，退出碼 2。原因是候選落後 dev，與本卡的測試及說明無關：

- PR 事件採用合併結果的 `ci.yml`，已含 #358 新增的瀏覽器工作。
- 該工作簽出的是候選本身。候選基底 `d845030e91c7663f6fd2b10eaa4c929ee66282e8` 早於 #358，沒有配套的 `tests/e2e/ux5_uat` 修正。

對照組是 #358 的合併版 `e5e42dcd915be1b046c60ebfe775e8c6c50dea1e`，[run 51565372574](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51565372574) 六項全部成功，包含同名三項。

| 工作 | 候選的首個失敗 | 寬度 | 對照組 | #358 的對應修正 |
| --- | --- | --- | --- | --- |
| Chrome refund（159381167266） | `UX5-UC-16-C-N01`、`UX5-UC-16-C-E01`、`E2E-05` 為 BLOCKED：`no registered browser test`。`S16.2`、`S21.2` 通過 | 未執行到 | 5 PASS（159370559761） | `run.py`、`receipt.py` 新增同輪結算 |
| Windows Edge refund（159381167395） | `install exited 4294963238`，五案皆 BLOCKED | 未執行到 | 5 PASS（159370560291） | `run.py` 改在 `apps/admin` 內執行 npm |
| Chrome diagnostics（159381167244） | `S15.2` 在 `posted` 之後逾時，未完成拒讀步驟。接著收據檢查報 `'height'`，六案皆 BLOCKED | 1280、1440、1600 | 6 PASS（159370560274） | `revenue.mjs` 讀完 403 回應 |

處理方式是正常合併 dev。未改 `ci.yml`、`tests/e2e` 或產品程式，也沒有略過案例、放寬斷言或延長逾時。這三項在新候選的結果以 PR #527 的新 CI 為準。

## 修復紀錄：G1、G6

產品修正在 `f4e4be36`，測試更新在 `3be43fdb`，兩者都在 `claude/ux5-subscription`。這兩項原為 `strict xfail`，現為一般測試；測試數仍是 36，其他案例的斷言未改。

| 編號 | 原名稱 → 現名稱（省略 `test_`） | 更新前的失敗 | 現在驗證 |
| --- | --- | --- | --- |
| G1 | `gap_a_n01_a_future_end_date_keeps_the_service_until_then` → `a_n01_a_future_end_date_keeps_the_service_until_then` | 前置斷言失敗：`None == '2027-01-04T…'`。登記當下 `terminated_at` 為空是正確行為，約定日在 `termination_effective_at` | 登記後與到期前一秒：契約 `effective`、權益 `active`、版本加一，沒有終止事件或退款評估。到期後：契約 `terminated`、權益 `revoked`、版本再加一。終止事件、權益撤銷與退款評估各一次，稽核為登記與到期各一筆，再跑背景工作也不增加。重複登記回 `409`，另一契約不變，不動款項 |
| G6 | `gap_a_e02_the_original_request_time_is_kept` → `a_e02_the_original_request_time_is_kept` | `[XPASS(strict)]`：缺口已修 | 契約回應與儲存都保留原申請時間，且與終止日分開。試算退回、重新送核與重送終止後都不變。重送只多一筆稽核，版本、事件與退款評估不增加 |

更新前的失敗在 `b224d9963f9c4435a6e8550489477b8da23f7fee` 重現，與 [run 51700107168](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51700107168) 相同。新測試放進未含修正的 `origin/dev@d273b389`，兩項都失敗，因為契約沒有這兩個時間欄位。

```bash
export PYTHONPATH=.:apps/api/src
F=tests/modules/refund/test_ux5_refund_subflow_behavior.py
# 現況，預期 2 passed
python3 -m pytest -q $F -k "future_end_date or original_request"
# 更新前的失敗，預期 2 failed：在 b224d996 的獨立工作目錄執行同一命令
# 其餘缺口，預期 21 failed，全部是 SpecGap
python3 -m pytest -q --runxfail --tb=line $F -k gap
```

G2 未修：終止後財務仍沒有可追的未結項目。

## UX5-SUBSCRIPTION-DEV-7　UC-16-B 的歷史重複收款

六個案例要驗證同一張帳單已經收了兩筆款後，能否辨識溢收、正確退款並保留服務。[PR #711 的回歸表與第一段 refund 差異](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/711)指出，原本連開兩筆未決付款的做法會讓六例都在第二次請求收到 `409 invoice_payment_unresolved`，尚未走到退款或對帳斷言。

[Desk.second](test_ux5_refund_subflow_behavior.py) 由財會人員經 `POST /api/v1/finance/payment-intents` 開第一筆付款。`charges=1` 到此已備妥付款。只有 `charges > 1` 才需重建限制生效前已存在的未決付款。這是本檔**唯一直接寫入 M14 儲存的例外**。

- 第一次回呼前，`historical_checkout` 用 `InMemoryRepository.atomic` 複製同租戶、同帳單的第一筆 `pending` 付款，另給付款 ID、供應商交易識別及結帳網址，並建立對應的 `payment_provider_index`。不預填付款證據、實收金額、分錄或對帳差異。
- 每筆都由 `Desk.notify` 以合成的 `payment-adapter` 身分送出 `POST /api/v1/webhooks/payments`。正式的 `receive_payment_webhook` 與 `_confirm_payment` 處理入帳，再由 `Desk.trace` 讀回原款。此處驗證應用程式的回呼處理，未驗外部供應商簽章。
- [refund_candidate.py](refund_candidate.py) 的 `run` 在隔離的舊基準用 `--runxfail` 引用本檔，沒有另一套開付款邏輯。兩版產品均走同一份測資，保留 `product_gap` 的 `strict=True, raises=SpecGap`。

合併後由 [UX5-SUBSCRIPTION](../../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 以普通 merge 接回這兩檔，原卡 [#688](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/688) 的 `7df6d43cddee4292f8e3760f438ca0ecea326d44` 保持凍結。UX5-REFUND-DEV-6 同步 dev 後，隨收款修正移除 G12 標記並重跑快檢。本卡未變更產品、API、事件、資料表或畫面，也未登錄母卡驗收。

### 測資與驗證範圍

以 Python 3.12.3、pytest 9.2.0 執行。`BASE` 是開工時的 `origin/dev`（`d30d1504`），`TEST` 是實跑測資（`0d8c6961`），`FIX` 是 #711 的指定候選（`eed2bf9e`）。完整 SHA 見下方指令。隔離版只替換 [M14 服務](../../../apps/api/src/modules/finance_control/service.py)。整檔和模組回歸有重疊，分別計數。

| 範圍 | 測資 | 服務 | 退出碼 | 實跑 | 通過 | xfail | 失敗 | 略過 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 退款子流程整檔 | BASE | dev | 0 | 36 | 15 | 21 | 0 | 0 |
| 退款子流程整檔 | BASE | #711 | 1 | 36 | 13 | 17 | 6 | 0 |
| 退款子流程整檔 | TEST | dev | 0 | 36 | 15 | 21 | 0 | 0 |
| 退款子流程整檔 | TEST | #711 | 1 | 36 | 15 | 20 | 1 | 0 |
| `tests/modules/refund` | TEST | dev | 0 | 41 | 20 | 21 | 0 | 0 |
| `tests/modules/ux5_subscription` | TEST | dev | 0 | 76 | 76 | 0 | 0 | 0 |

逐例核對 JUnit，dev 上 36 例的結果全部維持原判定。隔離版原有的六項 `invoice_payment_unresolved` 全部消失。B-N01 退回較早付款、B-E02 阻擋重複退款兩例通過，G9–G11 維持 xfail。**唯一失敗是 G12 的 `XPASS(strict)`**。保留原標記，等 UX5-REFUND-DEV-6 與產品修正一併接回。

| 核對項目 | 實際結果 |
| --- | --- |
| 唯一寫入例外 | 將 #711 第一段 refund 差異套入原檔後比對 Python AST，除說明文字外與本次實作一致。檔首與本節均限定為回呼前的未決付款及索引。 |
| 六例與缺口判定 | 與 `BASE` 比對，34 個測試函式、全檔 155 個 `assert`、20 個 `required` 呼叫及 20 個 `product_gap` 標記均未變，無 `skip`。 |
| 付款及證據 | 兩版各以 TestClient 觀測 `Desk.second(charges=2)`，均退出 0。開付款一次（201），第一個回呼前兩筆均為 `pending`、索引分立、無入帳證據、實收 0。兩次回呼均為 202 `accepted`，實收 2,400 元。兩筆 `Desk.trace` 的 `provider_transaction_ref` 和 `payment_evidence_asset_id` 各有兩個不同值，逐筆對應回呼。 |
| G9–G12 原斷言 | 另以 `--runxfail -k gap_b_n01` 檢查，各選 4 例、未選 32 例、略過及 xfail 均為 0。dev 4 敗，#711 為 3 敗 1 過，均退出 1。G9–G11 兩版都得到下方缺口表的 `SpecGap`。G11 的 409 發生在退款試算，錯誤為 `refund_allocation_exceeds_source`。G12 在 dev 得到 `([], 'paid')`，#711 列出一筆 `duplicate`，原斷言通過。 |
| 差異與交審 | `git diff --check` 退出 0。與基準相比只改本文件與同目錄的子流程測試，`TEST` 後只補文件。候選完整 SHA、同版快檢、Claude 獨立審查與核准後的完整 CI 以本卡 PR 和交接紀錄為準。 |

<details><summary>重跑整檔與模組</summary>

```bash
set -o pipefail
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
BASE=d30d1504fb1dc787b39dd29b310b938be71aae35
TEST=0d8c6961b54584b904966fafe8d8db079bada0c8
FIX=eed2bf9e3e59d4cf06a74b32091f21409943877d
F=tests/modules/refund/test_ux5_refund_subflow_behavior.py
S=apps/api/src/modules/finance_control/service.py
OUT=$(mktemp -d)
for rev in "$BASE" "$TEST"; do
  for service in "$BASE" "$FIX"; do
    dir="$OUT/$rev-$service"
    mkdir "$dir" || exit 1
    git archive "$rev" | tar -x -C "$dir" || exit 1
    git show "$service:$S" > "$dir/$S" || exit 1
    (cd "$dir" && python3 -m pytest -p no:cacheprovider -vv -ra --tb=short --junitxml="$dir/full.xml" "$F")
    echo "$rev $service exit=$?"
    if [ "$rev" = "$TEST" ]; then
      (cd "$dir" && python3 -m pytest -p no:cacheprovider -q --runxfail --tb=short -k gap_b_n01 "$F")
    fi
  done
done
# 本卡工作樹，保留 git 歷史供 refund_candidate.py 重建舊基準
for suite in refund ux5_subscription; do
  python3 -m pytest -p no:cacheprovider -vv -ra --tb=short --junitxml="$OUT/$suite.xml" "tests/modules/$suite"
done
git diff --check "$BASE"...HEAD
```

</details>

## 十案對照（DEV-7 更新）

- **已符合**：通過的測試已證明。
- **需修改**：已有功能，但行為與規格不同。
- **缺**：沒有這項功能或資料。

測試名稱省略 `test_` 前綴。每個缺口的測試名稱見下一節。

| 案例 | 通過的測試 | 已符合 | 需修改 | 缺 |
| --- | --- | --- | --- | --- |
| A-N01 | `a_n01_the_contract_ends_first_and_the_refund_is_settled_on_its_own` | 先終止指定契約，再試算、異人核准、出款一次、入帳一筆。另一契約不變。`a_n01_a_future_end_date_keeps_the_service_until_then`：未來終止日到期才停止服務 | G3、G5（核准證據） | G2、G4、G5（受款方式） |
| A-E01 | `a_e01_an_unfinished_refund_never_brings_the_contract_back`（未知、失敗各一） | 退款未知或失敗時，重評權益、重送付款通知及續約都不能恢復契約 | 失敗後的出路見 G16 | |
| A-E02 | `a_e02_a_returned_trial_is_kept_and_only_the_new_version_is_paid` | 退回的試算保留且不能出款，只付新核准的金額。`a_e02_the_original_request_time_is_kept`：保留原申請時間 | | G7、G8 |
| A-E03 | `a_e03_a_disputed_amount_delays_neither_the_end_nor_the_revenue_cutoff` | 金額爭議、待核及付清三個階段，終止日、權益與收入截止都不變 | | |
| B-N01 | `b_n01_one_of_two_charges_goes_back_and_the_service_stays` | 退回較早那筆後，服務與保留付款不變，也不產生獎金調整。已驗 G10 至 G12 的收入保留、過帳後退回與溢收標示 | G9 | |
| B-E01 | `b_e01_the_payment_of_another_contract_is_matched_there_and_not_refunded_here` | 不能用另一契約的款項退款。對帳只能配回原契約，禁止將唯一付款當重複扣款送核 | | |
| B-E02 | `b_e02_an_open_refund_of_the_same_charge_comes_first` | 已有全額退款時擋下新案，顯示原案號，原案有結果後才重算餘額 | | |
| C-N01 | `c_n01_an_unknown_refund_keeps_its_hold_until_the_provider_answers`、`c_n01_a_refund_that_never_left_is_sent_again_under_its_original_key`、`c_n01_a_dispute_stops_new_refunds_and_does_not_decide_the_service`、`c_n01_a_dispute_after_a_full_refund_moves_no_more_money` | 未知時金額持續占用，餘額足夠也會擋同額申請。確認未送出時以原鍵重送。拒付後不能新申請退款，全額退款後的拒付不再動錢。拒付後不會再出款，確認原退款不清除拒付 | G16 | G19 |
| C-E01 | `c_e01_a_refund_nobody_can_find_is_handed_over_and_stays_on_hold` | 查不到時轉交覆核並持續占用。暫時通知或金額不符的回執都不能結案，查不到也不再提交 | | |
| C-E02 | 無 | | | G21、G22 |

### 未授權角色

| 子流程 | 遭拒的動作（皆為 403） |
| --- | --- |
| A | 業務、財務製單、財務覆核登記終止。製單者核准自己的退款 |
| B | 業務試算退款。製單者核准退款或核定對帳配對 |
| C | 製單者執行退款、回報退款結果或拒付。退款服務查詢財務待查案件 |

## 缺口（歷史輸出，最新狀態見 DEV-7 表）

第三欄是重現命令的實際輸出，位置欄的行號以 DEV-4 實跑版為準。G1、G6 已移至修復紀錄。路徑以 `apps/api/src/` 為根，`finance` 指 `modules/finance_control/service.py`，`trace` 指 `modules/finance_control/traceability.py`，`contracts` 指 `modules/contracts_entitlements/service.py`。

單項重現：把下列名稱接在 `python3 -m pytest -q --runxfail --tb=line tests/modules/refund/test_ux5_refund_subflow_behavior.py -k` 之後。

| 編號 | 測試 | 實際輸出與意義 | 規格要求 | 位置 |
| --- | --- | --- | --- | --- |
| G2 | `gap_a_n01_a_termination_leaves` | `('pending', {… 0, … 0, … 0})`：退費工作只留在契約模組，財務三個清單都沒有 | 終止後財務有可追的未結項目 | `contracts:685`，沒有接手的程式 |
| G3 | `gap_a_n01_an_unapproved_formula` | `(200, 'approved', 'TBD')`：任意公式版本都能核准 | 公式核定後才可核准金額 | `finance:1232`、`:1399` |
| G4 | `gap_a_n01_the_trial_shows` | 試算只有金額、分攤與版本欄位，沒有期間、日數或公式 | 列出公式及已履約、未履約部分 | `finance:1225` |
| G5 | `gap_a_n01_approval_needs`（兩項） | 皆為 `(200, 'approved', [])`：沒有附證據可核准，退款也沒有受款方式 | 證據與受款方式完備才可出款 | `finance:1390`、`:1412`；`domain.py` `Refund` |
| G7 | `gap_a_e02_the_preparer_sees` | `('rejected', […])`：退回原因不在退款或影響資料內 | 製單者看得到具體爭點 | `finance:1390`、`:1414` |
| G8 | `gap_a_e02_a_corrected_trial` | `([], False)`：退回後沒有可用動作，新案也沒有關聯原案 | 以新版本重算並保留沿革 | `finance:2611` |
| G9 | `gap_b_n01_returning_the_later` | `('eligible', 'effective', 'paid')`：保留付款仍有效，權益卻離開 `active` | 原服務持續有效 | `longhao_platform/synthetic_projections.py:249`、`:287`，每件申辦只記最後一筆付款 |
| G10 | `gap_b_n01_the_retained_charge` | `(1, 1, '0')`：保留付款的預收變成 0，收入被排除 | 只沖回多收部分 | `trace:49`、`finance:824` |
| G11 | `gap_b_n01_a_duplicate_can_go` | `(409, 'refund_allocation_exceeds_source')`：原款收入過帳後，重複款退不了 | 多收款可退，正常收入不動 | `trace:89` |
| G12 | `gap_b_n01_a_second_charge` | `([], 'paid')`：已付清帳單再收一筆，沒有任何差異項目 | 找出多收範圍 | `finance:394` |
| G13 | `gap_b_e01_the_only_payment` | `(201, 'approval_pending')`：有效契約的唯一付款可用重複扣款為由送核 | 不得當作重複退款 | `finance:1255`，原因代碼只存不驗 |
| G14 | `gap_b_e02_the_refusal_names` | `requested_amount exceeds …`：只說超額，沒有指出原案 | 顯示既有退款識別 | `finance:1195` |
| G15 | `gap_c_n01_the_same_amount` | `(201, 'approval_pending')`：1000 元退款未知時，再送 1000 元成功 | 未知期間不得新建同額退款 | `finance:1188`，只比較剩餘金額 |
| G16 | `gap_c_n01_a_failed_refund` | `({… [], … [], … []}, 409, …)`：明確失敗後三種角色都沒有動作，金額仍被占用 | 修正後重新覆核並安全重送 | `finance:1191`、`:2611` |
| G17 | `gap_c_n01_an_approved_refund` | `(202, 'accounting_adjusted', 1)`：拒付後仍出款一次 | 先核對拒付，不得雙重出款 | `finance:1465`，出款前不看付款狀態 |
| G18 | `gap_c_n01_a_confirmed_refund` | `('paid', 200)`：拒付狀態被改回已付款，可再申請退款 | 拒付保留到有結果 | `finance:1624` |
| G19 | `gap_c_n01_a_dispute_can_be` | `(['quarantined', 'quarantined'], 'disputed', 0)`：付款方的結果都被隔離 | 記錄拒付結果並核對分錄 | `finance:87` |
| G20 | `gap_c_e01_a_missing_record` | `(503, 'refund_provider_duplicate_submit', 2)`：查不到原退款就再送一次，只靠付款方擋下 | 沒有未執行證明就不能重送 | `finance:1485`，`last_provider_status` 只驗格式 |
| G21 | `gap_c_e02_the_notice` | `(422, 'unsupported fields: reply_due_at')` | 顯示拒付回覆期限 | `finance:323`、`api/openapi.yaml` |
| G22 | `gap_c_e02_a_dispute_can_be` | `([], {… 0, … 0, … 0})`：沒有拒付路由，三個工作清單也都沒有項目 | 列出缺漏證據、回覆並保留回執 | 尚無模組 |

`reply_due_at` 是測試暫用的欄位名。正式契約若採其他名稱，須同步修改測試。G13 的 `duplicate_charge` 也只是合成的原因代碼。

### 接回母卡

- 合併後把本表接回 UX5-REFUND。修改 `finance_control` 的項目排在 UX5-LEDGER 持久化合併之後。
- G2 牽涉契約模組與財務，須與 UX5-SUBSCRIPTION 協調。G9 屬組裝投影。
- G3、G4 須等退費公式核定。G19、G21、G22 須等拒付政策核定。
- G21、G22 須先由 API 負責人確認 OpenAPI。

## 引用的既有測試

DEV 至 DEV-3 只涵蓋退款送核與待核畫面，沒有逐案涵蓋 UC-16。下列測試已證明的部分不重寫。

| 來源 | 測試 | 支援的案例 | 本輪 |
| --- | --- | --- | --- |
| DEV #186、DEV-2 #369 | [test_refund_intent.py](test_refund_intent.py) 四項：原鍵重送、換內容拒絕、跨租戶與他人查詢、餘額變動 | A-N01 步驟 3 | 通過 |
| DEV-2 #369 | [ux5-refund-original-intent.test.mjs](ux5-refund-original-intent.test.mjs) | A-N01 畫面 | 未重跑 |
| DEV-3 #406 | [ux5-refund-approval-inflight.md](../../diagnostics/ux5-refund-approval-inflight.md)：核決重複點擊的診斷，原紀錄 7 過 10 敗 | A-N01 步驟 4 | 未重跑 |
| M14 | [test_m14_uat.py](../finance_control/test_m14_uat.py) `005`、`005b`、`006`、`006b`、`007`，以及 `test_execute_refund_does_not_double_finalize_when_webhook_confirms_during_provider_submit` | A-N01、C-N01 | 通過 |
| UX v4 | [test_ux_v4_finance.py](../../../qa/test_ux_v4_finance.py) `test_uc16_earned_refund_reaches_original_commission_once`、`test_uc16_full_unearned_refund_removes_payment_condition` | 已認列收入與獎金追調 | 通過 |
| UX v4 | [test_ux_v4_recovery.py](../../../qa/test_ux_v4_recovery.py) `test_refund_timeout_queries_same_key_without_resubmitting_and_accounts_once` | C-N01 | 通過 |
| UX5-OPS | [test_ux5_ops_subflow_behavior.py](../recovery/test_ux5_ops_subflow_behavior.py) `test_c_n01_…`、`test_c_e01_…` | C-N01、C-E01 | 通過 |
| UX5-SUBSCRIPTION | [test_ux5_subflow_behavior.py](../ux5_subscription/test_ux5_subflow_behavior.py) `test_uc04_d_e02_unknown_refund_preserves_termination_date_and_confirmation_updates_finance_only` | A-E01 | 通過 |

## DEV-4 當時的驗收對照

| 驗收項 | 結果 |
| --- | --- |
| 十案各有測試或缺口紀錄 | 符合。C-E02 只有缺口紀錄 |
| 從正式入口走到終態或恢復 | 業務動作都經 HTTP、回呼或背景工作。唯一直接寫入是 UC-16-B 的歷史未決付款及其供應商索引，兩筆實收均經正式回呼 |
| 終止後不因爭議或退款未成功恢復 | 產品符合：A-E01、A-E03 |
| 未知時占用、拒絕同額、有權威結果才解除 | **部分符合**。占用與解除成立；餘額足夠時同額仍可送出（G15） |
| 重複扣款退回後服務與收入保留，第二份契約款項不得誤退 | **部分符合**。退較早那筆時服務保留，跨契約退款被擋；G9、G10、G11、G13 未符合 |
| 拒付與退款核對且不雙重出款 | **部分符合**。先拒付後新申請、先全額退款後拒付都不會再出款；G17、G18、G19 未符合 |
| 每條子流程有未授權遭拒 | 符合，見上表 |
| 缺口有命令與輸出，不以略過或反向斷言充當通過 | 符合 |
| 零略過，三個模組全套通過 | 符合。缺口另計 21 項 |
| 文件列出 SHA、命令、對照表與分類 | 符合 |

## DEV-4 當時的模擬範圍與未驗項目

- 退款付款方是替身，由測試指定逾時、成功或失敗。C-E01 與 G20 另把查詢改為「查無資料」，C-N01 的重送案例把送出改為連線失敗。
- 對帳單內容直接登錄到替身。開戶、簽署與核定沿用 UX5-SUBSCRIPTION 的環境，其寫入點見[該文件 5.1](../ux5_subscription/ux5-subflow-behavior.md)。
- **跨程序持久化未驗**，屬 UX5-LEDGER。財務資料目前只在記憶體，本文結果不能證明重啟後仍會占用金額或防止重複出款。
- 退費公式與拒付政策尚未核定，測試金額都是合成值。
- 本卡未驗 PostgreSQL、瀏覽器畫面 S16.1 至 S16.3、真實金流與銀行回執。
- 母卡 UX5-REFUND 的狀態、相依與外部驗收全部保留。
