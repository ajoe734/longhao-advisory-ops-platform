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

前版指定回歸使用專案的分組執行器。首批由 `dd8c5864` 啟動但中斷，未計入通過數。前版 `eed2bf9e` 的模組快檢與分檔 QA 數字列在 [#711](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/711)。以下是指定範圍的本機重跑方式。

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

### #711 接回四段交接（2026-12-30）

本輪承接 [#711](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/711) 的 `eed2bf9e3e59d4cf06a74b32091f21409943877d`（下稱前版），前次 [quick-checks](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52386803825/job/162041013144) 已失敗，尚未鎖候選。同步基準為 `287bdc8b1a5fb90ffef316f8f27e7a5f00068a04`（下稱 dev）。本輪測試對應的程式版 `3012fc3f819a716f8e1844d641997407bfa4ef9b` 採用相同 M14 產品碼（service.py blob `dce07c424930d2006f42da98088869774f7bff0f`）。後續證據提交及同版 CI 結果見 PR 的本輪表。

在 dev 的 `git archive` 副本重跑上方「基準版重跑指令」退出 0。先後兩筆通知均 accepted，應收 24000、實收 48000。先付 12000 再付 24000，實收 36000。兩張帳單均 paid、差異 0。失敗事件 `retry_allowed=true`，權益未變。符合 UC-11-F 例外 1、2 要處理的缺口。

| 項目 | 程式依據與交接位置 | 原版 → 修正與驗證 | 尚未完成 |
| --- | --- | --- | --- |
| 第一段，H2 與六筆退款案例 | [QA](../../../qa/test_ux_v5_opportunity.py) 的 `test_h2_unresolved_then_paid_outranks_failure` 與 [退款](../refund/test_ux5_refund_subflow_behavior.py) 的 `Desk.second` | 前版第二次 POST 被拒。第一筆仍走 HTTP，只以 M14 的 atomic 佈置歷史未決款和供應商索引。M10 `synthetic_sources.renewal` 先依建立時間再按 ID 排序，H2 讓第二筆晚一微秒，兩種成功次序都驗未決優先及付清後保留成功原筆。退款部分已由 [#729](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/729) 的 `d19c46b186d32c8309926b79bd62725393971951` 接入，未重套 | 不改 #688 或 [#735](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/735) 的 `qa/test_ux_v4_crm.py` |
| 第二段，G12 | `_confirm_payment` 及 `test_gap_b_n01_a_second_charge_on_a_settled_invoice_is_flagged` | dev 原本因沒有 duplicate 而 xfail。換上前版 M14 服務，保留標記跑 `-k b_n01_a_second_charge` 得 XPASS(strict)，退出 1。確認原 required 成立後才移除 G12 標記。另由收款測試核對原付款、責任人、實收、差額及一次入帳 | G9 至 G11 仍為原卡待處理的 xfail |
| 第三段，F-E01、F-E02 | [診斷](../../diagnostics/test_ux5_opportunity_subflow_exceptions.py) 的 `payment_intent`、`test_ok_f_e01_*`、`test_ok_f_e02_*` | 原先期待重複開單成功與可重試。改驗 409 指回原筆，付款、帳單、索引與 outbox 不變，另有原操作人一筆 denied 稽核。原付款成功後只收 24000。失敗事件綁原筆且 retry_allowed 為 false，未展期、未派案，未核定政策待辦保留。2 過、0 敗、0 略過，退出 0 | 重扣與寬限政策仍待核定 |
| 第四段，S11.2 | `apps/admin/tests/opportunity_bridge.py` 的 `Controls.pay_renewal`，由 `source-opportunity.test.mjs` 兩個 `S11.2 stops offers` 呼叫 | dev 套用前版服務但保留原 bridge，兩例都在第 52 行第二次開單回 409，退出 1。只在匯出副本套 PR 第四段，dev 及修正版各 2 過、0 敗、0 略過，退出 0。全額待開通指回成功款，部分付款指回失敗款，兩者皆禁止提案 | MATCH 持有該檔，本輪未寫入分支。等待 Supervisor 安排單一寫入者接回後重驗。jsdom 與 stdio TestClient 不涵蓋正式瀏覽器 |
| M11 | [歸屬測試](../ownership_pool/test_ux5_attribution_subflow_behavior.py) 的 C-E02、C-E03 | 2 過。未知付款先拒絕成交，原案在查明後續辦。退款後仍檢查 403、422、負額調整、原歸屬與原分母 | 整組見同版 CI |

兩份既有檔案逐一比較 Python AST 的 `assert` 及 `required(...)` 呼叫，前版、dev、執行版內容與次數一致（QA 227、退款 175）。未改公開 API、事件、資料庫、權限、產品畫面或外部服務。整合前後的驗證分開記錄，各組有重疊，不重複加總。

| 執行環境 | 選取與結果 |
| --- | --- |
| 前版原工作樹 | 退出 1，11 敗、2 過、0 略過。退款 6 敗、H2 2 敗、CRM 1 敗（內層 jsdom 12 過、2 敗），均因第二次開單 409。舊診斷 F-E01/F-E02 各 1 敗，另選到的 QA B-N01 及 F-E04 各 1 過 |
| dev 原服務與歷史測資 | 第一段原提案及 #729，5 過（包括額外選到的 QA B-N01）、G9–G12 共 4 xfail、0 敗、0 略過，退出 0。最終 H2 時間排序版另跑 2 過，退出 0。僅換入本輪診斷與收款測試，以下負向選取 7 敗、0 過、0 略過，退出 1，包含應回 409 卻回 201、未指回原付款及 true 不符 false |
| dev 加本輪程式和測試 | 兩個 H2、六個退款案例、M11 兩例合計 7 過、G9–G11 共 3 xfail、0 敗、0 略過，退出 0。另測的 2 個診斷與下列收款測試涵蓋上述 7 個負向對照，同一組原斷言皆通過 |
| 記憶體與私有 socket PG | PG 16.2 的 9 例、記憶體對照 9 例、權益及 recovery 各 1 例，合計 20 過、0 敗、0 略過，退出 0。兩個 store 都驗同鍵重播、異鍵競爭、第三人待查與遲到實收，PG 另驗重啟 |

原提案的記憶體試跑詳見 [前版證據](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/eed2bf9e3e59d4cf06a74b32091f21409943877d/tests/modules/finance_control/ux5-payment-collection.md)。本輪修正版隔離副本與上述程式版逐檔比對 apps、qa、tests、workers、api、database、events、config，僅第四段測試橋接檔與本文件相異。pytest 所用服務與測試碼一致。

重跑使用 `PYTHONPATH=.:apps/api/src`、Python 3.12.3、pytest 9.2.0、Node 22.23.5。隔離以 `git archive` 匯出 dev，套用表中對應檔案。第二、三段只能配合產品修正。第四段只套在要驗證交接的副本中。每個 pytest 行程另加 `--junitxml=<暫存目錄>/<組名>.xml`。收款及 recovery 沿用上方窄測，另加 `-p no:cacheprovider`。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
checks=(python3 -m pytest -q -p no:cacheprovider --tb=short)
refund=tests/modules/refund/test_ux5_refund_subflow_behavior.py
qa=qa/test_ux_v5_opportunity.py
diag=tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py
# 前版
"${checks[@]}" "$refund" "$qa" tests/modules/crm/test_ux5_opportunity_screens.py "$diag" \
  -k 'b_n01 or b_e02_an_open or h2_unresolved or test_opportunity_screens or gap_f_e0'
# dev 與歷史測資，保留 G12 標記
"${checks[@]}" "$refund" "$qa" -k 'b_n01 or b_e02_an_open or h2_unresolved' -rx
"${checks[@]}" "$qa" -k h2_unresolved
# dev 原服務，換入修正版的兩份測試做負向對照
"${checks[@]}" "$diag" tests/modules/finance_control/test_ux5_payment_collection.py \
  -k 'ok_f_e01 or ok_f_e02 or (memory and (unanswered or partial_capture or failure_does_not or late_capture))'
# 修正版
"${checks[@]}" "$diag" -k 'ok_f_e01 or ok_f_e02'
"${checks[@]}" "$refund" "$qa" tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py \
  -k 'test_b_n01_one_of_two or gap_b_n01 or b_e02_an_open or h2_unresolved or c_e02_an_unknown_payment or c_e03_refund_and_termination' -rx
# 隔離副本
node --test --test-name-pattern='S11.2 stops offers' apps/admin/tests/source-opportunity.test.mjs
```

### G12 續驗，覆核後仍須查到遲到的原付款（2026-12-30）

在 [#711](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/711) 的 `69042bb30e40da9ec57cec2dd67495cbe9141d49`，S15.1 [差異明細](../../../apps/admin/src/features/finance/Differences.tsx) 的「原付款 ID」可編輯。兩筆實收各 24000 時，用第一筆 ID 覆核第二筆的差異，`POST /finance/reconciliation-items/{item_id}/resolution` 回 200 並結案。`GET /source` 的 `original_payment` 也就指向第一筆，第二筆的收款證據從該差異消失。帳單實收仍為 48000。

| 情境 | 依據與處置 | 舊版 → 修正版 | 驗證範圍 |
| --- | --- | --- | --- |
| 兩筆各 24000，重複收款 24000 | `resolve_reconciliation_item` 核對版本、角色、金額與幣別後，`_link_reconciled_settlement` 再核對付款來源。沒有銀行明細且已有付款 ID 的差異只能配回原筆 | 等額錯配回 200 → 409 `reconciliation_payment_mismatch`。差異、版本及附件不動，仍可按原版本覆核遲到款 | 記憶體、PostgreSQL 16.2，合成帳單與通知，正式 HTTP 及 repository |
| 兩筆各 18000，第二筆超過剩餘 6000 的應收，溢收 12000 | 同一條件保護 `amount_mismatch`。金額相等不足以判定付款來源 | 等額錯配回 200 → 409。合法配對後原件仍指向遲到款的提供者交易與覆核附件，實收仍為 36000 | 兩種差異均查核合法覆核，PG 另在重啟後讀回 |

以 `e78e677d5eb69bedef4b4c616eee4973532d3397` 新增測試，服務與 `69042bb3` 相同。以下指令退出 1，4 敗、0 過、0 略過，全部實得 200。修正服務版 `c27f78bf406e0f37ce3946c8e63ca568462435cd` 同指令退出 0，4 過、0 敗、0 略過。兩次各有 19 例未選取。Python 3.12.3、pytest 9.2.0。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
python3 -m pytest -q -p no:cacheprovider --tb=short \
  tests/modules/finance_control/test_ux5_payment_collection.py -k cannot_be_matched
```

[PG 寫入](../../../apps/api/src/modules/finance_control/postgres_repository.py) 的 `_flush_settlements` 依 `source_line` 區分銀行匯入與付款通知。保留匯入明細配對及第三人查驗的原路徑，未配對的銀行明細仍可由異人覆核連回付款。未改公開契約、事件、資料表、畫面或退款核決。此處只驗證 API，畫面欄位由讀碼核對。分支最終版本、回歸及尚未接回的共用測資見 PR。

### Claude2 接手複驗（2026-12-30）

由 `codex/ux5-refund-dev-6` 的 `6c81f652b773ec62077f8b7bc5b0e1f0e6ca6d83` 直系承接到 `claude2/ux5-refund-dev-6`，再以 `17bf69a12c466e13cf3b184044d1e9c13dfec9af` 普通 merge dev `b9898150`，帶入 [#735](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/735)。產品碼與測試沒有再改。Python 3.12.3、pytest 9.2.0、Node 22.23.5，均為本機執行。

| 版本與選取 | 退出碼 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: |
| `6c81f652`，收款全檔（含 PG）、recovery 指定案例、F-E01/F-E02、H2 | 0 | 28 | 0 | 0 |
| dev `287bdc8b` 原服務，換入同一份收款（只選記憶體）、recovery、H2 測試 | 1 | 4 | 10 | 0 |
| `6c81f652`，QA 全 42 檔 | 1 | 629 | 1 | 0 |
| `17bf69a1`，第一列選取加 `qa/test_ux_v4_crm.py` 全檔 | 0 | 36 | 0 | 0 |
| `6c81f652` 匯出副本，兩例 S11.2，未套第四段 | 1 | 0 | 2 | 0 |
| 同一副本套第四段，兩例 S11.2 | 0 | 2 | 0 | 0 |
| 同一副本套第四段，`tests/modules/crm/` 整組 | 0 | 235 | 0 | 0 |

- 原服務通過的 4 例是同鍵重播、recovery 與兩例 H2，這些行為本來就成立，也證明歷史資料佈置在修正前後都能通過。
- QA 唯一失敗是 `test_rule_simulation_independent_approval_and_historic_cohorts` 的跨年分組，合入 #735 後該檔通過。QA 全套未在 `17bf69a1` 重跑。
- 對 dev `287bdc8b` 以 AST 比較 `assert` 與 `required(...)`，QA 227、退款 175、recovery 70 項均無移除。
- 當時尚缺第四段，快檢的 CRM 組會失敗。`0d761b0f` 起已不需要，見下節。

### 交審版複驗（2026-12-30）

程式與測試版為 `a2926d9bf0bfef5fd95fa1ea8e5065757b11913c`，其後只有本文件的提交。產品碼與 `6c81f652` 相同，`service.py` 未再改。以下均為本機執行，Python 3.12.3、pytest 9.2.0、PG 16.2、Node 22.23.5。

**第四段不再需要。** `0d761b0f` 將歷史未決付款的佈置集中到[診斷檔](../../diagnostics/test_ux5_opportunity_subflow_exceptions.py)的 `historical_checkout`，收款、recovery、退款共用。`payment_intent` 先走 HTTP，只有 409 `invoice_payment_unresolved` 正確指回同帳單的未決原付款、且金額未超過剩餘應收時，才佈置第二筆。其他拒絕一律失敗，由 `test_setup_*` 8 例查核。驗證拒絕本身使用不佈置資料的 `request_payment_intent`。因此 `apps/admin/tests/opportunity_bridge.py` 與 `qa/test_ux_v5_opportunity.py` 對 dev 均無差異，S11.2 與 H2 直接通過。上文第一段的 QA 差異和第四段只作歷史紀錄，不必再接。

#### 指定十組加 QA

| 組 | 案例 | 通過 | 失敗 | 略過 | xfail |
| --- | ---: | ---: | ---: | ---: | ---: |
| qa | 631 | 631 | 0 | 0 | 0 |
| matching | 395 | 382 | 0 | 13 | 0 |
| analytics | 401 | 388 | 0 | 0 | 13 |
| recovery | 910 | 890 | 0 | 19 | 1 |
| refund | 41 | 21 | 0 | 0 | 20 |
| ux5_subscription | 76 | 76 | 0 | 0 | 0 |
| bonus | 21 | 9 | 0 | 0 | 12 |
| crm | 235 | 235 | 0 | 0 | 0 |
| finance，首輪 | 94 | 91 | 3 | 0 | 0 |
| finance，單獨重跑 | 94 | 94 | 0 | 0 | 0 |
| ux5_ledger | 49 | 49 | 0 | 0 | 0 |
| finance_control（收款 31 例，其中 PG 11） | 111 | 111 | 0 | 0 | 0 |

- 首輪整體退出 1，共 2964 例，2883 過、3 敗、32 略過、46 xfail。finance 以重跑計則為 2886 過、0 敗。
- finance 的 3 項集中在 `test_ux5_spending_postgres.py`。`test_a_stopped_database_is_an_outage_and_not_an_empty_list` 立即停止私有 PG 後重開，`pg_ctl start` 返回失敗，後兩例因資料庫仍在復原而無法佈置。該例首輪 65.7 秒，超過 `pg_ctl` 預設等候的 60 秒，重跑 39.2 秒通過。當時本機同時跑多組，判斷為負載造成的啟動逾時。私有叢集的紀錄已隨測試清除，無法再查。該檔與其叢集程式不在本卡改動內。
- 略過的 32 例是 matching 與 recovery 的多連線 PG 測試，須由授權的 hosted 工作執行，本機未驗。
- xfail 都是既有標記，本卡只移除 G12 一項。

#### 修正前服務與反例

兩份 `git archive` 副本使用 `a2926d9b` 的全部測試，只換 `service.py`。「原服務」為 dev `b9898150` 的版本。「移除未決檢查」只刪去 `create_payment_intent` 的未決付款迴圈，其餘修正保留。

| 選取 | 原服務 | 移除未決檢查 | 修正版 |
| --- | --- | --- | --- |
| 收款全檔、F-E01/F-E02/F-E04、H2 等 38 例 | 25 敗、13 過 | 13 敗、25 過 | 38 過 |
| `tests/modules/recovery/test_ux5_resolution.py` | 29 過 | 29 過 | 隨 recovery 組通過 |
| `tests/modules/refund/test_ux5_refund_subflow_behavior.py` | 1 敗（G12）、15 過、20 xfail | 16 過、20 xfail | 隨 refund 組通過 |
| S11.2 兩例（node） | 2 過 | 2 過 | 全檔 14 過 |

各格均 0 略過。修正版的診斷全檔另跑 21 過、0 敗、0 略過。

- 原服務的 25 敗都是產品行為不符：再開付款得 201、並行兩筆皆 201、超額得 201、遲到實收沒有差異、`retry_allowed` 為 true。沒有環境或匯入錯誤。
- 移除未決檢查的 13 敗涵蓋未決、過期未決、並行、遲到實收及第三人待查後再開單，記憶體與 PG 都有，另含診斷 F-E01。
- H2、recovery、S11.2 及其餘退款斷言在修正前後都通過。G12 是本卡補上的行為，原服務失敗屬預期。
- 對起點 `64064990` 與 dev `b9898150` 以 AST 比較 `assert` 與 `required(...)`，QA 227、退款 175、recovery 70 項，無移除也無新增。

回歸沿用上方分組指令，改用執行器預設的共享並行數。其餘指令如下，兩份副本在各自目錄執行。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
checks=(python3 -m pytest -q -p no:cacheprovider)
diag=tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py
"${checks[@]}" tests/modules/finance_control/test_ux5_payment_collection.py "$diag" qa/test_ux_v5_opportunity.py \
  -k 'test_ux5_payment_collection or f_e0 or h2_unresolved'
"${checks[@]}" tests/modules/recovery/test_ux5_resolution.py
"${checks[@]}" tests/modules/refund/test_ux5_refund_subflow_behavior.py
"${checks[@]}" "$diag"
node --test --test-name-pattern='S11.2 stops offers' apps/admin/tests/source-opportunity.test.mjs
```

#### 驗收對照

| 驗收項 | 證據 |
| --- | --- |
| 正式 HTTP 重現三例 | 「修正前的正式入口」及上表原服務欄 |
| 未決再開回 409 並指出原付款 | `test_unanswered_checkout…`、`test_expired_checkout…`、`test_ok_f_e01_an_unknown…` |
| 不超過剩餘應收，分次可付清 | `test_partial_capture…` |
| 並行只成功一筆，同鍵重送不新增 | `test_simultaneous_checkouts_and_replay`，記憶體與 PG |
| 歷史重複付款遲到成功 | `test_late_capture…` 兩組、`test_held_third_party_receipt…`、`test_ok_f_e01_two_old_checkouts…`、G12 |
| `retry_allowed` 為 false 且不延長權益 | `test_failure_does_not…`、`test_failure_leaves…`、`test_ok_f_e02…` |
| 契約、事件、資料表不變 | 對 dev 的差異不含 `api/`、`events/`、`database/`、`config/`、前端與 workers |
| QA 與退款交接差異 | 退款已在本分支接回，QA 不需差異，原斷言比較見上 |
| 指定模組與 QA 回歸 | 上表 |
| 不改他卡候選、驗收與持有檔案 | 只改本卡 `write_scopes` 內的檔案，`opportunity_bridge.py` 與 F-E04 未動 |
| 必要 CI 與 Claude 獨審 | 交審後依同一候選 SHA 記錄，本文件不預填 |

### 原卡與驗收界線

- 請 Supervisor 將本表 F-E01、F-E02、G12 及第三人待查結果接回 UX5-BONUS 範圍內的 `tests/modules/finance/ux5-ledger-difference.md`。合入後重訂 UX5-LEDGER 與 DEV-11 的收證版本，通知 UX5-OPPORTUNITY 重驗 UC-11-F。舊 `6cedab03` 的收證不涵蓋這次修改。
- 本卡沒有改 UX5-LEDGER 的候選、審查請求或驗收欄位。UX5-REFUND 原卡仍負責 G1、G17/G18/G15/G9/G10、G11 至 G13 其餘項目、G20、退款持久化、hosted PG、正式 UI 及外部驗收。DEV-4 與 DEV-5 的既有成果不重複認列。
- 指定 Claude 進行獨立審查，首輪一次列齊所有發現及同類問題。快檢、同一候選完整 CI、審查、合併與原卡驗收各依生命週期記錄。本機測試不代替任何一關。
