# UX5-LEDGER 差異表：對照 UX4-FINANCE

[工作包](../../../project/ux-v5-workpackets/UX5-LEDGER.md) · [原缺口清單 G1 至 G23](../ux5_ledger/ux5-subflow-behavior.md) · [持久化驗證](../finance_control/ux5-finance-control-persistence.md)

基準是開工時 `origin/dev` 上的 UX4-FINANCE 與 DEV-3 至 DEV-10。「已符合」沿用原實作，「需修改」與「缺」都已在本分支補上，除非註明未完成。全部使用合成資料與替身，不代表真實金流、銀行或會計系統通過。

測試代號：**S** 是 [test_ux5_subflow_behavior.py](../ux5_ledger/test_ux5_subflow_behavior.py)，**Q** 是 [test_ux_v5_ledger.py](../../../qa/test_ux_v5_ledger.py)，**D** 是 [expenditure.test.mjs](../../../apps/admin/tests/expenditure.test.mjs)。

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
| B-3 預覽與憑證調整 | 需修改 | 批次明細列出契約、期間、例外及預收。稅務憑證系統沒有來源可接，畫面只引用既有發票 | D `close: a batch…` |
| B-4 覆核入帳 | 需修改 | 分錄日期落在認列期間 | S `january_revenue_is_dated…` |
| B-E01 日期或政策缺失 | 需修改 | 未核定政策拒絕試算，補件後可重算 | S `an_unknown_policy…`、`recalculated_once…` |
| B-E02 已關帳期間 | 缺 | 鎖定原期，由覆核人指定承接日期另立調整 | S `a_closed_period_refuses…` |
| C-1 建立請款 | 需修改 | 正式掛載應付路由，可從原憑證建立請款 | D `a received voucher…` |
| C-2 主管核對 | 已符合 | 沿用 DEV-3、DEV-5 | payables 套件 |
| C-3 付款批次 | 缺 | 顯示遮罩帳戶、幣別總額與筆數。同一應付只有一筆有效指令 | Q `a_claim_is_paid_once…` |
| C-4 異人放行並追回執 | 缺 | 先保存授權再送付款端，有銀行明細才標已付款 | Q `the_preparer_never…`、`a_crash_after_authorization…` |
| C-E01 缺驗收、疑似重複 | 需修改 | 指出既有應付，製單人比對後才能入批 | Q `a_lookalike_claim…` |
| C-E02 帳戶變更、付款未知 | 缺 | 帳戶未核實或入批後變更不出款。未知只能查原筆，確認未執行才以原指令重送 | Q `a_changed_account…`、`an_unknown_payment…`、`never_ran…` |
| E-1 歸類一次 | 缺 | 分攤、資產、保證金三選一 | Q `a_shared_cost…` |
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

## 入口與未完成

- S15.2 的認列批次、覆核、關帳、匯出與更正都在 `#/finance/close`。
- S15.3 暫用 `#/finance/close?view=expenditure`，完整的 S15.1 暫用 `#/finance/reconciliation?view=differences`，兩者都可從月結頁進入。預設的 `/finance/reconciliation`、`/finance/revenue` 維持原樣，因為 `tests/e2e/ux5_uat/` 的探測逐字比對這兩頁與財會導覽，修改它們需要擴充本卡範圍。
- **付款批次、分攤、預算、資產與保證金只存在記憶體，重啟後遺失。** 尚無資料表，組裝層只接受合成環境。
- 1440×900 的真實瀏覽器驗收未執行。DOM 測試用 jsdom，不驗版面。
- 會計科目與成本中心沒有核定對照表，畫面標示待設定。

## 需要公司或其他卡處理

| 事項 | 目前作法 |
| --- | --- |
| 核決金額、付款日程、資產化門檻、折舊、分攤政策、會計科目 | 一律標 TBD，不預設數值 |
| 認列捨入單位（BIZ-FIN-01） | 暫以記帳單位累計截位，TWD 到元，其他幣別到百分位。各期加總仍等於原未稅額 |
| 相似憑證條件 | 暫以同供應商、同額、同期間提示 |
| 預算分層 | 暫以未稅額計算，剩餘額扣已付款與已核准未付款 |
| M12 獎金拆分的捨入 | 未修。`commissions/calculation.py` 分別四捨五入行銷與銷售份額，合計可能超過獎金池而讓整批失敗。未稅額 657.534164、費率 10%、三七拆分可重現（19.73 加 46.03 大於 65.75）。請 UX5-BONUS 處理 |
