# UX5-MEMBER-DEV-7 會員實績結果的用途授權讀取投影

接回原卡 [UX5-MEMBER](../../../project/ux-v5-workpackets/UX5-MEMBER.md)。讀 UX5-MEMBER-DEV-2
`cd25e5d2`／PR #179 與 UX5-MEMBER-DEV-6 `00ceb9c2`／PR #278 的交付，以及
260042368d5d516d5e514089d90e923645e75b72 的交接。基準觀測為 `origin/dev@c5543a84`。
開工時 `git fetch origin` 見 `origin/dev` 已前進一個不相關 commit
`74193271`（UX5-OPS-DEV-23，PostgreSQL 治理案件隔離還原），未觸及
`apps/api/src/modules/member_portfolio`、`tests/modules/member_portfolio`
或 `database/proposals/ux-v5/member`，已 `git merge origin/dev` 快轉同步。
本卡首輪，無本卡前次退修。查無任何後續交付已提供本投影：`execution_view.py`
在本卡之前不存在，`MemberPortfolioService` 之前也無 `execution_outcome_view`。

## 既有依據

- `outcomes.py` 的 `evaluate_execution` / `ExecutionOutcome` 已判讀自述、可信成交、
  未知、缺費用與更正鏈；`service.py` 的 `execution_outcome(principal, contract_id,
  decision_id, *, purpose)` 經 `_execution_context` 重用 `_record`、`_binding`、
  `_decisions`、`_published_for`，取證前後重查版本，兩個 `ExecutionPurpose`
  （`service`／`internal_business_analysis`）各自獨立授權，互不推導（見
  `test_business_requires_separate_reader_permission_and_never_reuses_reporting`）。
  本卡不改這條既有授權、來源查詢與計算路徑，只加一層只讀投影。
- `contracts_entitlements/plugin.py` 組裝 M02 時未注入 `executions`（`MemberPortfolioService(...)`
  呼叫未帶 `executions=`），`http.py` 也未提供任何 `execution-outcome` 路由；
  本卡新增程式碼同樣不接 HTTP、UI 或正式來源。
- [本庫契約提案](../../../database/proposals/ux-v5/member/execution-outcomes-contract.md)
  第 2 節已列出 S10.2 期望的最小投影欄位（decision_id、adoption_status、
  verified_execution、source_kind、period、net_profit_minor 可空、version、
  correction_reason、受限 evidence_ref 等），本卡依此實作並在該文件補記。

## 首個反例

以下在上述 base（merge 後 HEAD，等同 `74193271`）以 Python 3.12.3 實跑，`exit 0`
（`assert` 成功代表反例重現：缺口確實存在）。重用 DEV-2 的 `case`／`Statements`
合成來源與工作區，對既有 `ExecutionOutcome` 做樸素 `dataclasses.asdict` 序列化，
不經任何允許清單，直接洩漏 `member_id`、`customer_id`、原始對帳單 `fills`。
`execution_outcome` 本身設計為內部唯讀物件，從未保證可安全序列化；本卡之前
沒有任何模組提供該保證。

```bash
PYTHONPATH=.:apps/api/src python3 - <<'PY'
from dataclasses import asdict, replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4
import pytest
from qa import test_ux_v4_member_portfolio as qa
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import utc_now
from modules.member_portfolio.ports import ExecutionAccess, ExecutionRevision, ExecutionTarget, MemberFill, PeriodFacts
from modules.member_portfolio.service import MemberPortfolioService
from modules.member_portfolio.synthetic import SyntheticMemberEligibility
from longhao_platform.bus import CommandBus

with pytest.MonkeyPatch.context() as patch:
    fixture = qa.scenario.__wrapped__(patch)
    s, runtime, _, entry = next(fixture)
    route = qa.workspace(entry)
    auth = qa.consent(s, route, s.call(qa.MEMBER, "GET", route).etag)
    bound = qa.bind(s, route, auth.etag, qa.source_for(s, entry))
    binding = qa.get_binding(s, s.call(qa.MEMBER, "GET", route).body["member_portfolio_ref"])
    decision = qa.decision_for(s, binding)
    reader = PERSONAS_BY_KEY[qa.ADVISOR].principal()
    target = ExecutionTarget(binding, decision)
    now = utc_now()
    grant = ExecutionAccess(uuid4(), target, reader.actor_id, "service", binding.bound_at,
                             now + timedelta(hours=1), None, uuid4(), 1, "a" * 64)
    row = ExecutionRevision(target, grant.source_id, "verified_member_statement", 1, "a" * 64, now,
                             (MemberFill(uuid4(), decision.published_at),), (),
                             PeriodFacts(decision.published_at, now, True, "TWD", 10000, 11000, 200, 100, True))

    class P:
        def access(self, t, r, p): return grant
        def revisions(self, a): return (row,)

    service = MemberPortfolioService(
        SimpleNamespace(store=runtime.store, commands=CommandBus(runtime.store)),
        SyntheticMemberEligibility(s.world), s.service("M02", "member_portfolio_inputs"), executions=P(),
    )
    outcome = service.execution_outcome(reader, binding.contract_id, decision.id)
    naive = asdict(outcome)
    leaked = []
    if str(binding.member_id) in str(naive): leaked.append("member_id present")
    if str(binding.customer_id) in str(naive): leaked.append("customer_id present")
    if "fills" in str(naive): leaked.append("raw fills present")
    print("naive top-level keys:", sorted(naive.keys()))
    print("leaked internal identifiers:", leaked)
    assert leaked, "Expected the naive serialization to leak internal identifiers/raw evidence"
    fixture.close()
PY
```

結果：`naive top-level keys` 含 `access`、`revisions`，`leaked internal identifiers`
為 `['member_id present', 'customer_id present', 'raw fills present']`，`exit 0`。

## 修正及驗收對照

產品程式版（測試一併提交）見本分支 PR head；本機 `git diff --quiet`
基準為合併後的 `74193271`。所有新增案例位於本目錄
`test_ux5_execution_view.py`，重用 `test_ux5_execution_outcomes.py` 的 `case`／
`Statements` 固定裝置（同一 HTTP 工作區 store、授權與 M01／M02 合成主檔），
不另建授權、來源查詢或計算路徑。

| 驗收項（task brief Acceptance） | 依據與修改位置 | 舊／新結果與測試識別 | 保留限制 |
| --- | --- | --- | --- |
| 投影沿既有 `execution_outcome` 授權及讀後版本重核取得結果 | `service.py` 新增 `execution_outcome_view` 僅呼叫既有 `execution_outcome` 再轉 `execution_view.project`，無新查詢 | `test_naive_serialization_leaks_identifiers_that_the_projection_must_not` 重現樸素序列化洩漏；`test_projection_matches_existing_execution_outcome_authorization_and_recheck` 證明投影與 `execution_outcome` 結果一致，且呼叫成本（provider 查詢次數）與單次 `execution_outcome` 呼叫相同，無額外路徑 | 僅驗合成來源與既有授權，未驗正式來源或瀏覽器 |
| 自述與可信成交分列且資料不足不生成獲利值 | `execution_view.project` 把 `adoption_status`／`execution_status`／`report_id`／`reported_at`／`reported_execution_at`（自述）與 `verified_execution`／`source_kind`／`net_profit_minor`／`gaps`（可信成交）列為互不覆寫的獨立欄位 | `test_self_report_and_verified_dealing_are_disjoint_and_gaps_withhold_profit` 證明改為不採納後自述翻轉但可信成交不受影響；缺成本仍可信但 `net_profit_minor` 為 `None` 且 `gaps` 含 `costs` | 合成計算口徑同 DEV-2，未算報酬率或服務歸因 |
| 服務用途與內部商業分析用途不得互相推導授權 | 沿用 `service.py` 既有 `_execution_context`／`evaluate_execution` 的目的匹配；投影層不新增判斷 | `test_business_purpose_never_carries_self_report_and_cannot_reuse_service_grant` 證明服務用途的授權不可被商業用途借用、反之亦然，且商業投影不帶 `adoption_status`／`report_id`／自述時間 | 商業角色核定、KPI／PRICING 接線仍待協調（契約提案第 3 點） |
| 覆蓋錯會員、錯租戶、撤權、來源不可用與讀取期間版本改變 | `_execution_context`、`_allowed`、`evaluate_execution` 既有檢查；投影層原樣轉傳例外或 `unavailable` | `test_wrong_member_wrong_tenant_and_revocation_are_covered` 覆蓋錯租戶 404、跨顧問 404、他會員 404、停用 403、撤權後 `access_denied`；`test_source_unavailable_surfaces_as_provider_unavailable_not_an_error` 覆蓋來源逾時 `provider_unavailable`；`test_version_change_during_read_is_rejected_not_silently_projected` 覆蓋讀取期間授權改版 | 僅驗合成 provider 例外與既有工作區命令，未驗正式來源斷線 |
| 更正版本可追溯且輸出不洩漏未授權原始資料 | `execution_view.project` 的 `version`／`previous_version`／`change_minor`／`evidence_ref`（既有 `evidence_sha256` 參照，非原始對帳單）；`correction_reason` 改由 `_correction_kind` 僅讀 `outcome.revisions` 既有結構化欄位分類（見下方第二輪 F1 修正），不再回傳來源自由文字 | `test_correction_chain_is_traceable_and_cancellation_withholds_profit` 驗證一版→二版（修正）→三版（全數撤銷）的 `version`/`previous_version`/`change_minor` 鏈、撤銷後 `net_profit_minor` 轉 `None`，以及 `correction_reason` 從 `None`→`valuation_adjusted`→`fill_cancelled` 且原始自由文字不外流；`test_correction_reason_never_echoes_a_source_controlled_fill_identifier` 專測 F1 反例；`test_projection_never_includes_raw_identifiers_or_statement_fields` 逐案核對輸出鍵集合固定且不含會員／客戶／投組參照、原始成交 UUID 或存取證明 ID | 上游持久化、正式 RLS 與保存政策仍待資料 steward 核定（契約提案第 4 點） |
| 同候選通過獨審及必要 CI 並記錄全部實跑與略過 | 無 HTTP、OpenAPI、事件、fixture、研究、決策、共享組裝或 subscriptions 草稿修改 | 下方命令 A／B／C／D 記錄全部實跑與 exit code；C／D 為既有公開契約與 DOM 測試的零迴歸確認（略過：無瀏覽器、無正式 PG、無外部 provider） | Antigravity 獨審、hosted CI、merge、驗收待 lifecycle 記錄，作者不代審 |

### 實跑命令與結果

```bash
# A：本卡新增投影測試
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/member_portfolio/test_ux5_execution_view.py --tb=short
# B：本卡 + 既有 DEV-2 判讀 + QA 會員合成 + E2E 綁定回執，零迴歸
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/member_portfolio/ qa/test_ux_v4_member_portfolio.py tests/e2e/ux4_uat/test_bound_receipts.py --tb=short
# C：既有 DOM 恢復測試（無 HTTP/UI 改動，確認零迴歸）
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs tests/modules/member_portfolio/ux5-report-evidence.test.mjs tests/modules/member_portfolio/ux5-source-draft-retention.test.mjs
# D：公開契約驗證（本卡未動 OpenAPI/事件）
python3 scripts/validate_contracts.py
```

- A：`exit 0`，9 passed，0 failed，0 skipped，約 63 秒。
- B：`exit 0`，44 passed，0 failed，0 skipped，318.56 秒（含本目錄全部既有
  member_portfolio 測試、QA 會員合成工作區及 E2E 綁定回執），證明本卡未影響
  既有公開回應與回執。Starlette TestClient 有一則 httpx 棄用警告（既有已知項，
  非本卡新增）。
- C：`exit 0`，Node v22.23.5，121 passed，0 failed，0 skipped，10.16 秒。使用
  JSDOM 與合成 fetch，未啟動伺服器；確認本卡未改動 DOM 消費端。
- D：`exit 0`，14 模組、240 operations、407 schemas、64 event contracts、447
  正例及 475 反例（既有計數，與 DEV-2 文件記錄的基準一致，差異屬 trunk 其他
  卡的既有變動，非本卡新增）。本卡未修改任何 OpenAPI、event catalog 或
  generator 輸入。

## 第二輪：Codex 首輪獨審退修（PR #409，base `74193271`，candidate `9a81d80d`）

Codex 對本卡上一候選 `9a81d80d8535f38b7d4ca7254361eb2ec71cec04` 獨審退修兩項，列於
task brief `next`。兩項均只落在本卡既有唯讀投影層（`execution_view.py`），
未動 `service.py:414-419` 的既有讀取路徑、`outcomes.py` 的既有判讀，或任何
授權／計算路徑；`outcomes.py` 不在本卡 `write_scopes`，F1 的分類改在
`execution_view.py` 內僅讀既有 `ExecutionOutcome.revisions` 推導，未改該檔案。

### F1（高）：`currency`／`correction_reason` 直接回顯來源可控字串

`execution_view.py`（退修前）第 48、55 行把 `period.currency` 與
`current.evidence.correction_reason` 原樣塞進投影。`outcomes.py` 只檢查
`period.currency != "TWD"` 時標 `valuation` 缺口（第 77-79 行）、`correction_reason`
只檢查非空字串（第 113-114 行），兩者都不限制或清理*內容*，即使缺口已標示，
原始字串仍整段外流。

以下在 base `74193271`（本卡既有 `case`／`Statements` 固定裝置、PY 3.12.3）
對 candidate `9a81d80d` 的 `execution_view.project` 實跑，`exit 1`（反例重現：
缺口已標示但仍外流來源字串）：

```bash
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q --tb=line \
  tests/modules/member_portfolio/test_ux5_execution_view.py -k \
  "correction_reason_never_echoes or currency_only_passes"
```

- `test_correction_reason_never_echoes_a_source_controlled_fill_identifier`：
  仿更正測試建立 `v2`（`previous_sha256=r.evidence_sha256`、
  `evidence_sha256='b'*64`、`cancelled_fill_ids=(fid,)`、
  `correction_reason=f'Reversal of fill {fid}'`），`service` 與
  `internal_business_analysis`（各自獨立 grant）兩用途的 `json.dumps(view)`
  在 candidate `9a81d80d` 皆含原始成交 UUID（`AssertionError: ... not in ...`，
  見下方「舊／新結果」）。
- `test_currency_only_passes_a_legal_code_never_the_tainted_source_string`：
  從 `v1` 單獨把 `period.currency` 改成
  `f'TWD ({case.binding.customer_id})'`，兩用途在 candidate `9a81d80d` 皆有
  `valuation` 缺口、`net_profit_minor` 為 `None`，但 `currency` 仍含客戶 UUID。

修正：`execution_view.py` 新增 `_LEGAL_CURRENCY_CODES = frozenset({"TWD"})`，
`currency` 只在等於合法代碼時才輸出，否則 `None`（與 `_period_result` 的
`valuation` 判定同一口徑，不新增業務規則）；新增 `_correction_kind(revisions)`
只讀既有 `ExecutionOutcome.revisions`（`outcomes.py` 已產出的
`AssessedRevision.evidence.cancelled_fill_ids`／`.period`），對相鄰兩版的
結構化欄位比對後分類為 `None`／`fill_cancelled`／`valuation_adjusted`／`other`，
取代原本直接回顯的 `evidence.correction_reason` 自由文字。

舊／新結果（同一 `case` 固定裝置，僅暫換 `execution_view.py` 內容驗證，
未改動其他任何檔案）：

| 反例 | candidate `9a81d80d`（修正前） | 本候選（修正後） |
| --- | --- | --- |
| `correction_reason` 洩漏成交 UUID | `AssertionError`：`json.dumps(view)` 含 `b88ee045-...`（成交 UUID） | `correction_reason == "fill_cancelled"`，UUID 不在輸出中 |
| `currency` 洩漏客戶 UUID | `AssertionError`：`json.dumps(view)` 含 `284a02d2-...`（客戶 UUID），值為 `"TWD (284a02d2-...)"` | `currency is None`，`valuation` 缺口與 `net_profit_minor is None` 不變 |

### F2（中）：`_iso` 對無時區時間呼叫 `astimezone` 套用主機時區

`execution_view.py`（退修前）第 17-18、46-47 行的 `_iso` 對任何非 `None`
的 `datetime` 直接呼叫 `.astimezone(timezone.utc)`。Python 對 naive
datetime 的 `astimezone()` 會假設其為*主機*本地時間再轉換，而非失敗關閉；
`outcomes.py` 第 71-76、119 行只在 `period.start`／`period.end` 缺時區時標
`period` 缺口，不會把該筆列拒於 `invalid_source`（只有「帶時區且早於
`authorized_at`」才整筆拒用，見第 119 行），缺口與欄位值互不影響——投影因此
仍會輸出一個隨主機 `TZ` 而變、且可能早於授權起點的 `Z` 時間。

```bash
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q --tb=line \
  tests/modules/member_portfolio/test_ux5_execution_view.py -k \
  "period_endpoints_without_timezone"
```

- `test_period_endpoints_without_timezone_withhold_as_null_not_host_local_time`：
  令 `old = p.grant.valid_from - timedelta(days=1)`（早於授權起點），先驗證
  帶時區版本確實觸發既有 `invalid_source`（既有行為不變），再替換為
  `old.replace(tzinfo=None)`：`period` 缺口如預期出現，但 candidate `9a81d80d`
  的 `period_start` 仍輸出 `2026-12-20T09:54:54...Z`（在本機 `TZ=Asia/Taipei`
  下實測得到，實際字串隨主機時區而變）而非 `None`。同一函式對 naive
  `period.end` 有相同問題。

修正：`_iso` 先檢查 `value.utcoffset() is None`（與 `outcomes.py` 既有
`_aware` 同一判準），缺時區一律回 `None`，缺口與 `net_profit_minor`
留白不變。另補 `test_period_endpoints_convert_a_valid_non_utc_offset_to_utc`
正例：來源以合法 `+08:00` 偏移回報同一時刻的 `period.start`／`period.end`，
投影正確轉為 UTC `Z`，`net_profit_minor` 不受影響（`700`，與既有基準一致）；
此正例在修正前後皆通過，確認修正只排除 naive 情形，不影響既有合法時區換算。

舊／新結果：

| 反例 | candidate `9a81d80d`（修正前） | 本候選（修正後） |
| --- | --- | --- |
| naive `period.start`（授權前時點） | `AssertionError`：`period_start` 為 `'2026-12-20T09:54:54...Z'`，應為 `None` | `period_start is None`，`period` 缺口與空損益不變 |
| naive `period.end` | 同上模式（host-TZ 推算的 `Z` 字串） | `period_end is None` |
| 合法 `+08:00` → UTC（正例） | 通過（修正前後皆正確） | 通過，與 `_iso(r.period.start/end)` 結果一致 |

以上「修正前」結果取自暫時以
`git show 9a81d80d8535f38b7d4ca7254361eb2ec71cec04:apps/api/src/modules/member_portfolio/execution_view.py`
覆蓋本機檔案後，對本候選新增的四個測試單獨執行（`-k` 篩選）：3 failed、
1 passed（`convert_a_valid_non_utc_offset`，確認既有合法換算本就正確，F2
只影響 naive 情形），`exit 1`；驗證後以 `diff` 核對已還原為本候選修正版
（無殘留覆蓋），`apps/api/src/modules/member_portfolio/outcomes.py`／
`service.py` 全程未被此驗證步驟觸碰。

### 本輪完整回歸（修正後，同 PR head，F1／F2 修正合併執行）

```bash
# A'：本卡投影測試（9 原有 + 4 新增 F1/F2 反例 = 13）
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q --tb=short tests/modules/member_portfolio/test_ux5_execution_view.py
# B'：同 B，零迴歸
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q --tb=short tests/modules/member_portfolio/ qa/test_ux_v4_member_portfolio.py tests/e2e/ux4_uat/test_bound_receipts.py
# C'：同 C，零迴歸（無 HTTP/UI 改動）
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs tests/modules/member_portfolio/ux5-report-evidence.test.mjs tests/modules/member_portfolio/ux5-source-draft-retention.test.mjs
# D'：同 D，本卡未動 OpenAPI/事件
python3 -B scripts/validate_contracts.py
# E'：本卡新增兩個檔案的空白／換行檢查
git diff --check
```

- A'：`exit 0`，13 passed，0 failed，0 skipped，約 70 秒。
- B'：`exit 0`，48 passed（較上輪 44 passed 增加本卡新增的 4 項 F1／F2
  反例測試；既有 44 項結果不變），0 failed，0 skipped，約 359 秒。同一則
  既有 httpx 棄用警告，非本輪新增。
- C'：`exit 0`，Node v22.23.5，121 passed，0 failed，0 skipped，約 13 秒，
  與上輪計數一致，確認本輪未改 DOM 消費端或 HTTP。
- D'：`exit 0`，14 模組、240 operations、407 schemas、64 event contracts、
  447 正例及 475 反例，與上輪計數一致，本輪未改 OpenAPI／事件。
- E'：`exit 0`，無空白或換行問題。

未驗項與限制：僅驗合成來源與既有授權（同上輪），未跑正式 PG、瀏覽器或
外部 provider；未啟動本機服務（依本 VM 限制）。退修前同 SHA 的 hosted CI
結果由 GitHub bus 另記，不在本機覆蓋範圍。

## 第三輪：Codex 第二輪獨審退修（PR #409，base `74193271`，candidate `893e2985`，generation `08f106de7316497681ceec4506d7a230`）

首輪 `9a81d80d` 的 F1（原始識別碼外流）／F2（naive 時區套用主機時間）在本輪
審查確認已消除。Codex 以正式入口（`case`／`Statements`、`view_of(case,
purpose=purpose)`，`service` 與 `internal_business_analysis` 各自獨立
`ExecutionAccess`）重現以下兩項，均只落在本卡既有唯讀投影層
（`execution_view.py`），未要求也未觸碰 `service.py:414-419`、`outcomes.py`
的既有授權／判讀或公開契約；`outcomes.py` 不在本卡 `write_scopes`。

### F3（中）：`_correction_kind` 未檢查成交是否改變即先比對 `period`

退修前 `execution_view.py`（candidate `893e2985`）第 38-43、51-53 行的
`_correction_kind` 只比對 `cancelled_fill_ids` 的新增撤銷，其餘情形一律落到
「`period` 是否變動」分支，從未檢查成交集合本身是否改變；契約提案限定
`valuation_adjusted` 為「成交未變、僅 `period` 變動」。

以下在 base `74193271` 對 candidate `893e2985` 的 `execution_view.project`
實跑（先用 `git show 893e2985:…/execution_view.py` 暫換本機檔案，驗證後以
`diff` 核對已還原為本候選修正版，`outcomes.py`／`service.py` 全程未被此
驗證步驟觸碰），`exit 1`（反例重現）：

```bash
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q --tb=line \
  tests/modules/member_portfolio/test_ux5_execution_view.py -k \
  "mixed_fill_and_valuation or adding_the_first_dealing_fill or period_end_overflowing"
```

- `test_mixed_fill_and_valuation_change_is_other_not_valuation_adjusted`
  （`service`／`internal_business_analysis` 各一）：`f=r.fills[0]`、
  `late=MemberFill(uuid4(), f.executed_at)`，`v2` 在無撤銷的情況下新增
  `late`（`fills=(f, late)`）並同時把 `period.costs_minor` 改為 `200`，
  損益 `700->600`、差額 `-100`。candidate `893e2985` 判為
  `valuation_adjusted`（`AssertionError: assert 'valuation_adjusted' ==
  'other'`），正確值應為 `other`（成交集合已變）。
- `test_adding_the_first_dealing_fill_is_other_not_valuation_adjusted`
  （兩用途各一）：`v1` 無成交、`costs_minor=0`，`v2` 補回原始成交並把
  `costs_minor` 改為 `100`，`verified_execution` 由 `None`（未知）翻轉為
  `True`。candidate `893e2985` 同樣誤判為 `valuation_adjusted`。

修正：`execution_view.py` 的 `_correction_kind` 改先比對
`frozenset(current.active_fills) == frozenset(previous.active_fills)`（讀
`outcomes.py` 已產出、`_history` 逐版去重後的 `AssessedRevision.active_fills`，
不新增查詢或判讀路徑），兩版成交集合相同時才進一步比對 `period`；否則（成交
集合有變，或兩者皆非但確有更正）一律分類為 `other`；`fill_cancelled` 的
撤銷優先權不變。另補 3 項邊界回歸：`test_only_adding_a_fill_without_a_
valuation_change_is_other`（純新增成交、`period` 未變，仍須判 `other`，
不可因 `period` 相同而落回 `valuation_adjusted`）、
`test_duplicate_fill_entries_still_match_prior_version_for_classification`
（同一成交在新版重複列出兩次，經 `outcomes.py` 既有去重後與前版集合相同，
應仍判 `valuation_adjusted`，確認比對口徑是「去重後集合」而非原始序列）、
`test_cancellation_takes_priority_over_a_concurrent_fill_addition`（同版
既新增成交又撤銷既有成交，`fill_cancelled` 優先於 `other`）。

舊／新結果：

| 反例 | candidate `893e2985`（修正前） | 本候選（修正後） |
| --- | --- | --- |
| 新增成交＋估值同動（兩用途） | `correction_reason == 'valuation_adjusted'`（誤判） | `correction_reason == 'other'`，`net_profit_minor`/`change_minor` 為 `(600, -100)` 不變 |
| 首次成交＋費用同動（兩用途） | `correction_reason == 'valuation_adjusted'`（誤判） | `correction_reason == 'other'`，`verified_execution is True` 不變 |
| 純新增成交、`period` 未變 | 未測（退修前無此案例） | `correction_reason == 'other'` |
| 同一成交重複列出兩次 | 未測 | `correction_reason == 'valuation_adjusted'`（去重後集合相同） |
| 同版新增＋撤銷並存 | 未測 | `correction_reason == 'fill_cancelled'`（撤銷優先） |

### F4（低）：`_iso` 對換算 UTC 會溢位的帶時區端點中斷整筆讀取

退修前 `_iso`（candidate `893e2985`）對 `value.utcoffset() is not None`
的端點直接呼叫 `.astimezone(timezone.utc)`，未預期該呼叫在源時刻貼近
`datetime.max`／`datetime.min` 且帶負（或正）時區偏移、換算後超出
`datetime` 可表示範圍時會拋 `OverflowError`，使整筆讀取中斷而非如其他
缺值／缺時區情形一樣留白。

```bash
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q --tb=line \
  tests/modules/member_portfolio/test_ux5_execution_view.py -k \
  "period_end_overflowing or period_end_in_range"
```

- `test_period_end_overflowing_utc_conversion_withholds_as_null_not_raising`
  （`service`／`internal_business_analysis` 各一）：
  `end = datetime.fromisoformat("9999-12-31T23:59:59-05:00")`，
  `c.read(purpose=purpose)` 本身正常得到 `current.gaps == ("period",)`、
  `net_profit_minor is None`（`outcomes.py` 既有缺口判讀不受影響），但
  `view_of(case, purpose=purpose)` 在 candidate `893e2985` 的 `_iso` 內
  對該端點呼叫 `astimezone(timezone.utc)` 直接拋
  `OverflowError: date value out of range`（兩用途皆如此，整筆讀取連同
  `period_start`、其餘可讀欄位一併中斷，而非如預期僅該欄位留白）。

修正：`_iso` 的 `astimezone` 呼叫改以 `try/except OverflowError` 包裹，
溢位時回 `None`（與缺時區、缺值同一行為：只留白該欄位，不中斷整筆讀取，
也不吞除 `OverflowError` 以外的其他業務例外）。另補
`test_period_end_in_range_offset_still_converts_to_utc` 正例：同為
`9999-12-31` 但偏移改為 `+08:00`（UTC 等效時刻為
`9999-12-31T15:59:59Z`，在可表示範圍內），確認修正只攔截真正溢位的端點，
不影響既有合法時區換算（與 F2 的 `+08:00` 正例同一精神，驗證修正未收窄
既有合法輸入的行為）。

舊／新結果：

| 反例 | candidate `893e2985`（修正前） | 本候選（修正後） |
| --- | --- | --- |
| `period.end` 帶 `-05:00`、UTC 等效溢位（兩用途） | `OverflowError: date value out of range`（整筆讀取中斷） | `period_end is None`，`period` 缺口與 `net_profit_minor is None` 不變，其餘欄位正常輸出 |
| 同日期帶 `+08:00`（UTC 等效在範圍內，正例） | 未測（退修前無此案例） | `period_end == '9999-12-31T15:59:59Z'`，正確轉換 |

### 本輪完整回歸（F3／F4 修正後，同 PR head）

```bash
# A''：本卡投影 + 既有判讀測試（13 原有 + 6 新增 F3/F4 反例共 10 筆參數化案例 = 23；
#      加 test_ux5_execution_outcomes.py 既有 12 = 35）
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short -ra \
  tests/modules/member_portfolio/test_ux5_execution_view.py tests/modules/member_portfolio/test_ux5_execution_outcomes.py
# B''：同 B'，零迴歸
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short -ra \
  tests/modules/member_portfolio/ qa/test_ux_v4_member_portfolio.py tests/e2e/ux4_uat/test_bound_receipts.py
# C''：同 C'，零迴歸（無 HTTP/UI 改動）
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs tests/modules/member_portfolio/ux5-report-evidence.test.mjs tests/modules/member_portfolio/ux5-source-draft-retention.test.mjs
# D''：同 D'，本卡未動 OpenAPI/事件
python3 -B scripts/validate_contracts.py
# E''：本卡新增兩個檔案的空白／換行檢查
git diff --check
```

- A''：`exit 0`，35 passed，0 failed，0 skipped（`test_ux5_execution_view.py`
  單獨跑為 23 passed，較上輪 13 passed 增加本輪 6 個新測試函式展開的 10 筆
  參數化案例；`test_ux5_execution_outcomes.py` 既有 12 passed 不變）。
- B''：`exit 0`，58 passed（較上輪 48 passed 增加本輪 10 筆新案例；既有
  48 項結果不變），0 failed，0 skipped，約 399 秒。同一則既有 httpx 棄用
  警告，非本輪新增。
- C''：`exit 0`，Node v22.23.5，121 passed，0 failed，0 skipped，約 15 秒，
  與上輪計數一致，確認本輪未改 DOM 消費端或 HTTP。
- D''：`exit 0`，14 模組、240 operations、407 schemas、64 event contracts、
  447 正例及 475 反例，與上輪計數一致，本輪未改 OpenAPI／事件。
- E''：`exit 0`，無空白或換行問題。

未驗項與限制：僅驗合成來源與既有授權（同前兩輪），未跑正式 PG、瀏覽器或
外部 provider；未啟動本機服務（依本 VM 限制）。退修前同 SHA 的 hosted CI
結果由 GitHub bus 另記，不在本機覆蓋範圍。

## 接回範圍

首輪改動為 `apps/api/src/modules/member_portfolio/{execution_view.py,service.py}`、
本目錄新增測試、本文件，以及[契約與接線提案](../../../database/proposals/ux-v5/member/execution-outcomes-contract.md)
的補記段落。Codex 兩輪退修（F1／F2，F3／F4）皆只再改 `execution_view.py`、
本目錄測試與上述契約文件的對應段落；`service.py:414-419` 的既有讀取路徑與
`outcomes.py` 的既有授權／判讀邏輯三輪皆未改動（`outcomes.py` 本不在本卡
`write_scopes`，F1、F3 的分類皆改在 `execution_view.py` 內僅讀既有
`ExecutionOutcome.revisions`／`AssessedRevision.active_fills` 推導，未新增
查詢或路徑）。原卡 UX5-MEMBER 保留 UC-09／UC-10 全流程、E2E、S09.1、S09.2、
S10.1、S10.2 正式畫面／瀏覽器、外部提供者契約、目的與計算方法核定、資料
保存、消費端整合及最終驗收。本機沒有正式來源、瀏覽器或外部驗收結果。未
修改原卡、舊候選、共享產生器、既有公開回應、其他卡檔案或本專用工作區
`subscriptions` 草稿。

---

## UX5-MEMBER-DEV-13 更新

- `execution_view.py` 擴充 G17（`member_return_bps`、`return_method_status="TBD"`、`model_reference`、`pool_reference`）與 G19（`original_version`、`original_net_profit_minor`、`original_period_start`、`original_period_end`、`previous_net_profit_minor`、`previous_period_start`、`previous_period_end`），維持去識別化與不洩漏原始自由文字／成交 UUID。
- `test_ux5_execution_view.py` 5 項商業用途投影測試同步補齊工作區 `COMMERCIAL` 授權前提，保留未授權前 `access_denied` 負向驗證。
- `execution_outcomes` + `execution_view` + `execution_outcome_http` + `http_preconditions` 實跑見 `complete-flow-verification.md`（修正 `_analysis_authorized_at` 後 `partial_withdrawal` 與 `business_requires_separate` 皆通過，2 passed, 0 failed）。
