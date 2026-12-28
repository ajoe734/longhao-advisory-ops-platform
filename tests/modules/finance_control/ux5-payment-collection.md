# UX5-REFUND-DEV-6｜同一帳單的收款與遲到實收

[UX5-REFUND 原卡](../../../project/ux-v5-workpackets/UX5-REFUND.md) 的獨立開發項目。對應 [UC-11-F](../../../docs/ux-v5/text/UC_11.txt)、[UC-15-A](../../../docs/ux-v5/text/UC_15.txt)、[UC-16-B](../../../docs/ux-v5/text/UC_16.txt)。來源為 UX5-OPPORTUNITY 複核 `85685658d3984d3bac527622b085a2b6` 的 F-E01、F-E02 和 UX5-LEDGER 請求 `9fa1046c40284448a027aa3c78bbd227`。G12 對應既有退款行為測試的第二筆收款差異。

- 起點 `origin/dev` 為 `640649903569935fa3451967f363dddb0c3f2010`。開工前核對遠端 refs 與未關閉 PR 的檔案，只有既有 #589、#68 相交，無本卡分支或同範圍新候選。
- [服務](../../../apps/api/src/modules/finance_control/service.py) 和 [recovery 測資](../recovery/test_ux5_resolution.py) 版 `dd8c5864a8a3319a7bdb45f36fe3c07db0b2ad0d`。[收款測試](test_ux5_payment_collection.py) 與 [模組說明](../../../apps/api/src/modules/finance_control/README.md) 版 `a7a66efb85ee9261e0362c21ca0ff64b078400e4`。候選完整 SHA、分支及同版檢查以 PR 與本卡紀錄核對。
- HTTP 用 FastAPI TestClient。M14 的 `plugin.register`、`_context_resolver` 與 `M14Controller` 依登入者決定租戶、角色與服務身分。財會人員開單，支付介接服務送回呼，異人覆核保留款。身分、付款通知、稅碼、外部證據和受限付款人檢核為合成資料或替身。沒有真金流、退款、外部接線或瀏覽器操作。

## 修正前的正式入口

在起點用下列程式經 `POST /api/v1/finance/invoices`、`/finance/payment-intents`、`/webhooks/payments`，以原始服務實測。先獨立測失敗以免前兩組成功事件影響權益比對。程式退出 0，反例見表。另在同版服務上新增測試後、修改產品前執行 `python3 -m pytest -q tests/modules/finance_control/test_ux5_payment_collection.py -k memory --tb=short`，退出 1，三例失敗、零通過、零略過，三個 PG 參數未選取。該次測試檔封存於 `1ca474b59d442558943e40500def0640be46a994`，兩個 409 實得 201，事件布林值實得 true。

<details><summary>基準版重跑指令</summary>

```bash
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 - <<'PY'
from tests.diagnostics.test_ux5_opportunity_subflow_exceptions import (
    PlatformRuntime, PlatformConfig, TestClient, create_app, Seeder, existing_world,
    enrol, originals, renewal_invoice, payment_intent, payment_result,
)
import pytest
runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
with TestClient(create_app(runtime)) as client, pytest.MonkeyPatch.context() as patch:
    s = Seeder(client, existing_world(runtime))
    member = enrol(s, patch, "standard")
    before = originals(s, member)
    for case in ("failure", "pending", "partial"):
        bill = renewal_invoice(s, member, before[0])
        amounts = ["12000.00" if case == "partial" else "24000.00"]
        intents = [payment_intent(s, member, bill, amounts[0])]
        if case == "pending":
            intents.append(payment_intent(s, member, bill))
            amounts.append("24000.00")
        if case == "failure":
            print(case, payment_result(s, intents[0], "failed")["status"])
            s.world.tick()
            print("retry_allowed", [e["payload"]["retry_allowed"] for e in s.world.events
                                    if e["event_type"] == "finance.payment_failed"],
                  "entitlements unchanged", originals(s, member) == before)
            continue
        print(case, [payment_result(s, i, "paid", a)["status"] for i,a in zip(intents, amounts)])
        if case == "partial":
            print("second", payment_result(s, payment_intent(s, member, bill), "paid")["status"])
        state = s.world.modules["M14"].repository.snapshot()
        invoice = state.invoices[s.world.tenant_id, bill["id"]]
        print(invoice.total_amount, invoice.paid_amount, invoice.state, len(state.reconciliation_items))
PY
```

</details>

## 缺陷與驗證對照

| 情境 | 路徑與處置 | 修正前 → 修正後 | 對應測試 |
| --- | --- | --- | --- |
| F-E01 在原筆結果未知時再開 | `create_payment_intent.mutate` 依 tenant、invoice_id 與付款持久狀態查找，無視 checkout 顯示的過期時間 | 原兩筆回呼皆 accepted，應收 24000、實收 48000、paid、0 差異 → pending、authorized 或過期未決回 409 `invoice_payment_unresolved`，detail 有原付款 ID，只有一筆付款。跨租戶 404、未授權 403，均不透露 ID | `test_unanswered_checkout…`、`test_expired_checkout…` |
| F-E01 分次後超額 | `Invoice.total_amount - paid_amount` 以 Decimal 計算。原幣別檢查及已付清的拒絕仍在 | 先收 12000 再收 24000，實收 36000、paid、0 差異 → 第二次全額或多 0.000001 回 409 `payment_exceeds_invoice_balance`。12000 加 12000 可由 partially_paid 轉 paid，無差異 | `test_partial_capture…` |
| 競爭與回放 | `_run_command` 在同一 atomic 內先讀租戶、操作者、操作與鍵的收據，才執行新命令。兩個獨立 HTTP client 用 Barrier 同步 | 不同鍵一筆 201、一筆 409。同鍵同文兩筆 201、只一筆新付款及一筆回放。重送原回應一致，異文衝突 | `test_simultaneous_checkouts_and_replay` |
| G12 歷史付款遲到 | `receive_payment_webhook` 和 `_decide_third_party` 共用 `_confirm_payment`。只佈置舊第二筆 pending 和其供應商索引，入帳均經正式入口 | 原兩例 0 差異 → 已收足時預期 0、實收 24000，列 duplicate。已收一半時預期 12000、實收 24000，列 amount_mismatch。保留實收 48000 或 36000，差額只算本筆。相同或新事件 ID 重送不再入帳。來源可追到原付款、帳單、提供者交易和證據，沒有自動退款或認列收入 | `test_late_capture…`，recovery 的 `test_two_collections_on_one_invoice_block_closure_until_one_is_refunded` 保留原先拒絕結案與退款後可結案斷言 |
| 第三人付款 | 有 payer_ref 先隔離。確認另一筆後仍有應收且待查款未決，再開會指回原付款 | 保留期間無實收增額。檢核通過、覆核者以 If-Match 配對後才入帳，原調查已解決，溢收另列待處理 | `test_held_third_party_receipt…` |
| F-E02 重扣未核定 | `receive_payment_webhook` 發出 `finance.payment_failed`。持續使用 v1 schema 和原安全理由，M02 仍擁有權益 | retry_allowed 由 true 改 false。失敗重報只發一件，可依授權另發新命令。透過合成整合環境傳遞事件，M02 的有效契約和有效權益前後相同 | `test_failure_does_not_authorize_retry…`、`test_failure_leaves_existing_contract…` |

差異沿用 `ReconciliationItem`，業務日取提供者收款日。一般帳單以 `create_invoice` 寫在同租戶同帳單 `ServiceSchedule.approved_by` 的開單人為 owner，記錄入帳身分為 created_by。若歷史資料缺排程，保留入帳身分為來源及責任 ID，仍進 finance_operator 佇列。此時來源可能是介接服務，實際人員分派須由財會核對。分派規則與重扣、寬限政策均未聲稱公司已核定。

## 交易、持久化與範圍

- `InMemoryRepository.atomic` 沿用 RLock 和交易副本。`PostgresRepository.for_tenant(...).atomic` 沿用 READ COMMITTED 的租戶 advisory lock，取得鎖後才載入。拒絕回滾，`_audit_failure` 另留拒絕稽核。成功入帳、對帳差異、收件、稽核、冪等與 outbox 一起提交。
- PG 使用現有 `test_ux5_postgres_persistence.py` 的隔離 fixture、PostgreSQL 16.2 私有 socket、正式編號 migrations、M14/001 與 [ledger 補充 SQL](../../../database/proposals/ux-v5/ledger/finance-control-persistence.sql)，經 M14Host 與非繞過 RLS 的模組角色。重啟會立即停止測試叢集、重開並重建 HTTP 宿主。`_load_billing` 以同租戶同帳單有 paid_at 的付款重建實收，`_load_settlements` 讀回差異。記憶體僅驗同一 store，不主張程序重啟持久化。
- 沿用 [OpenAPI](../../../api/openapi.yaml) 的 PaymentIntentCreate、Problem 409、CallbackReceipt、ReconciliationItem 與既有事件。沒有 schema、資料表、鎖、退款路徑、前端或持久化寫入順序變更。S15.1 可由清單與原件 API 查核，S16.3 正式畫面與 hosted 驗收仍歸原卡。

## 本機執行與交接

Python 3.12.3。窄範圍使用以下指令，`a7a66efb85ee9261e0362c21ca0ff64b078400e4` 退出 0，收款 19 例加 recovery 1 例，20 通過、0 略過、0 失敗。先前在 `5bc1a954dc1171357c4ff8a09b1caf2264d5e0b4` 有 19 通過、1 失敗，原因是第二租戶沒有操作人員，拒絕稽核的外鍵失敗而回 422。以正式 schema 補該隔離測試的合成身分後，`-k expired` 兩例通過，404 及不洩露原付款的斷言保留。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/finance_control/test_ux5_payment_collection.py \
  tests/modules/recovery/test_ux5_resolution.py::test_two_collections_on_one_invoice_block_closure_until_one_is_refunded --tb=short
```

指定回歸使用專案的分組執行器。各目錄獨立 pytest 程序，使用未改的 qa、refund，不套下述差異。首批從 `dd8c5864` 啟動，此後服務與 recovery 相同，收款新增案例另經上述窄測。各組 exit code、實跑、通過、失敗、skip、xfail 及檢查連結列於[本卡 PR](https://github.com/ajoe734/longhao-advisory-ops-platform/pulls?q=is%3Apr+head%3Acodex%2Fux5-refund-dev-6) 的回歸表，與下方提案試跑分開記錄。

```bash
PYTHONPATH=.:apps/api/src python3 - "$(mktemp -d)" <<'PY'
import sys
from pathlib import Path
from scripts.run_module_tests import Group, run_groups, counts
groups = [Group("qa", ("qa/",))] + [Group(m, (f"tests/modules/{m}/",)) for m in
    "matching analytics recovery refund ux5_subscription bonus crm finance ux5_ledger finance_control".split()]
results = run_groups(groups, Path(sys.argv[1]), jobs=4)
for r in results:
    print(r.group.name, r.returncode, counts(r.xml))
sys.exit(int(any(r.returncode or not counts(r.xml) for r in results)))
PY
```

### 一次接回的測資差異

PR 附三段 unified diff，請 Supervisor 安排各檔原持有者各自單一寫入。本卡只在記憶體用 `compile` 載入建議測資，沒有覆寫工作樹的 qa、refund 或 diagnostics。基準服務由 `git show 640649903569935fa3451967f363dddb0c3f2010:apps/api/src/modules/finance_control/service.py` 於匯入時載入，修正版直接匯入工作樹的服務。兩次各用新的 Python 行程，以 `pytest.main(["-q", "-p", "no:cacheprovider", "--tb=short", "-rx", *targets])` 選取下表節點。比對 qa 與 refund 的 AST，全部 assert 和 required 呼叫相同。首次載入舊服務時發生循環匯入，未執行測試，改在正常模組匯入順序載入後重跑。

| 持有者與目標 | 基準服務 | 修正服務 | 交接內容 |
| --- | --- | --- | --- |
| UX5-UAT 的 `qa/test_ux_v5_opportunity.py`，`test_h2_unresolved_then_paid_outranks_failure` | 2 通過 | 2 通過 | 第一筆走 HTTP，第二筆佈置歷史未決款，保留兩種回呼次序與所有斷言 |
| UX5-SUBSCRIPTION 的 `tests/modules/refund/test_ux5_refund_subflow_behavior.py`，六個呼叫 `desk.second(charges=2)` 的節點 | 2 通過、G9 至 G12 共 4 xfail | 3 通過、G9 至 G11 共 3 xfail | 相同歷史佈置。僅修正版再移除 G12 的 strict xfail 標記，保留檢查 duplicate 的 required，避免已修復案例被視作 XPASS(strict) |
| UX5-SUBSCRIPTION 的 `tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py` | 反例見上 | 2 通過 | 將 F-E01、F-E02 的舊缺口預期改為正向驗證，不改其他案例 |

基準共 8 例，4 通過、4 xfail。修正版含 diagnostics 共 10 例，7 通過、3 xfail。兩次均退出 0，0 skip、0 fail。此數字只代表建議接回後的指定案例。既有 CI 的 `scripts/run_quick_checks.py` 會為產品路徑選取所有模組，包括 refund。完整檢查另含 qa，兩者都必須保留實際失敗。

### 原卡與驗收界線

- 請 Supervisor 將本表 F-E01、F-E02、G12 及第三人待查結果接回 UX5-BONUS 範圍內的 `tests/modules/finance/ux5-ledger-difference.md`。合入後重訂 UX5-LEDGER 與 DEV-11 的收證版本，通知 UX5-OPPORTUNITY 重驗 UC-11-F。舊 `6cedab03` 的收證不涵蓋這次修改。
- 本卡沒有改 UX5-LEDGER 的候選、審查請求或驗收欄位。UX5-REFUND 原卡仍負責 G1、G17/G18/G15/G9/G10、G11 至 G13 其餘項目、G20、退款持久化、hosted PG、正式 UI 及外部驗收。DEV-4 與 DEV-5 的既有成果不重複認列。
- 指定 Claude 進行獨立審查，首輪一次列齊所有發現及同類問題。快檢、同一候選完整 CI、審查、合併與原卡驗收各依生命週期記錄。本機測試不代替任何一關。
