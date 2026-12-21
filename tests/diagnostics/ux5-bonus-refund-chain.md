# UX5-BONUS-DEV-3 兩次部分退款與原獎金

接回 UX5-BONUS 的原件追調驗收，UX5-REFUND 可共用 UC16 證據。未修改兩張母卡或其候選。Antigravity 獨審、同 SHA CI、合併與母卡外部驗收待 lifecycle 收錄。

## 版本與缺口

- 隔離分支 `codex2/ux5-bonus-dev-3`，起點 `origin/dev` = `e1736cf22692877a839b35c8475b97bd029b4a34`。已 fetch，`git merge-base --is-ancestor 5231007c720ba37ae7da05507a67e74fe66d3ab4 HEAD` 退出 0。含退款修復 `6a4818de528357b060ed33eddd78bdbdb3074d4d`。
- M12 `tests/modules/commissions/test_uat.py` 007–009 用 seed_refund。M14 `tests/modules/finance_control/test_m14_uat.py` 005–007 驗分權、重試及分攤。`tests/modules/refund/test_refund_intent.py` 驗送核意圖。`qa/test_ux_v4_finance.py::test_uc16_earned_refund_reaches_original_commission_once` 只追單次成功。基準缺跨筆證據，無已知產品失敗或退修。
- 首輪 `4ccac4bf8111ffdd685598b5e620529932d60fd6` 兩例通過。加上第二次入帳後重送前一筆及 M12 跨角色拒絕，實跑程式 head `f7e8f53b3888284def4c5630c3b449f18da32348`，測試 blob `b96f4d0dfc4b396722259a8a755830c897fb61fc`。其後僅新增本文。交審完整 SHA 見本卡 CANDIDATE_SHA 及 PR head，候選 checkout 用 `git rev-parse HEAD`、`git diff --exit-code f7e8f53b HEAD -- tests/diagnostics/test_ux5_bonus_refund_chain.py` 核對。

## 可重跑案例

```text
tests/diagnostics/test_ux5_bonus_refund_chain.py::test_two_partial_refunds[unpaid]
tests/diagnostics/test_ux5_bonus_refund_chain.py::test_two_partial_refunds[paid]
```

兩例各自用 FastAPI TestClient、合成認證、記憶體 repository 和 FakeRefundProvider。從 `apps/api/src/longhao_platform/synthetic_seed.py` 的 onboard_customer、assign_owner、close_month 建立付款、認列及核准獎金，不呼叫預建待核退款的完整 demo。沿用 UC16 的 refund_body、confirmed_callback、send_callback。僅 paid 經批次 approval 及 payroll-adapter acknowledgement 全行接受。

| 驗收與測試位置 | 正式路徑與實測結果 |
| --- | --- |
| 原契約、認列、受領人與政策，test_two_partial_refunds | M14 revenue_recognitions 與 M12 計算快照、核准 run、policy_id、有效期間及 policy_version 1 相符。兩個受領人分別追至原 entry，原件、認列、政策與原批次行保留。 |
| 未知、失敗、權限、版本，submit | `apps/api/src/modules/finance_control/service.py` 的 preview_refund、request_refund、approve_refund、execute_refund。製作人執行 403，服務用核准前 ETag 412 stale_version，均未送 provider。500 和 300 先 timeout 進 reconciliation_required，中間另送 100 明確 failed。三案各送一次，確認前 M12 trace 404，effects 比對付款、認列、分錄、原件、應付、草稿、調整與兩端 outbox 無新增或改寫，允許稽核和命令收據。 |
| 兩次成功與累計，test_two_partial_refunds | receive_refund_webhook → _finalize_refund_confirmed。每次 accounting_adjusted，TWD 借 service_revenue、貸 cash_refunded 各 500、300，累計 800。兩個 finance.refund_confirmed 經 `longhao_platform/synthetic_projections.py` 的 project_confirmed_refund 和 `workers/tasks/commissions/consumer.py` 的 CommissionEventConsumer.consume 產生草稿，核對 allocation_snapshot_id。 |
| 未付與已付，approve_adjustments | `apps/api/src/modules/commissions/service.py` 的 get_refund_commission_trace、create_commission_adjustment。財會人員送調整 403，獎金作業員按原件核可。合成池 10%、首年 30/70，行銷 −15、−9，業務 −35、−21。四筆 commission.adjustment_recorded。未付 ledger_offset 使 _payable_entry_amount 各減 24、56，已付 manual_review 禁止自動扣抵。核對的是重算應付及原批次快照，未執行後續追償或批次重製。 |
| 重播，兩例 | 退款執行和調整原鍵重送，第二次入帳後再送兩筆執行及 webhook，並將原 envelope 交 M12 consumer，回 duplicate。業務快照一致。 |

## 執行紀錄

```bash
python3 -m pytest --collect-only -q tests/diagnostics/test_ux5_bonus_refund_chain.py
python3 -m pytest -q tests/diagnostics/test_ux5_bonus_refund_chain.py --tb=short -x
export PYTHONPATH=.:apps/api/src
for suite in tests/modules/commissions/test_uat.py tests/modules/finance_control/test_m14_uat.py tests/modules/refund/test_refund_intent.py qa/test_ux_v4_finance.py tests/diagnostics/test_ux5_bonus_refund_chain.py; do
  echo "$suite"
  python3 -m pytest -q --tb=short -rs "$suite"
  echo "exit=$?"
done
```

收集 2 例、單跑 2 passed，退出 0。初次以同一程序執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short -rs tests/modules/commissions/test_uat.py tests/modules/finance_control/test_m14_uat.py tests/modules/refund/test_refund_intent.py qa/test_ux_v4_finance.py tests/diagnostics/test_ux5_bonus_refund_chain.py` 退出 2，既有兩組 UAT 的裸 conftest 匯入撞到 qa/conftest.py（APPROVER、RECOGNITION_POLICY_VERSION）。依 CI 的分程序方式重跑上述迴圈，各退出 0，依次 12、16、4、6、2 passed，共 40 passed、0 failed、0 skipped。TestClient 有 Starlette httpx 棄用警告。CI 的 modules 迴圈未涵蓋 diagnostics，須按上列命令獨立重現。

本次只增測試和證據，沿用現有 HTTP 與事件契約，沒有 schema 或 migration 差異。未跑 PG、瀏覽器畫面、真實 PSP、銀行或薪資系統，未啟動服務。費率、追償核決、供應商設定與對帳仍依母卡正式驗收。
