# UX5-AML-DEV-13　UC-17 缺口修正

接回 [UX5-AML 工作包](../../../project/ux-v5-workpackets/UX5-AML.md) 第 4 節的 UC-17-A 至 UC-17-D。缺口編號 G1 至 G8 沿用 [DEV-12 說明](ux5-subflow-behavior.md)，G9 為本卡核對 UC-17-C 時新增。原卡 UX5-AML 的狀態、候選與外部驗收不變。

**本卡修好 G4、G9，以及 G3 中由檢核回報觸發的部分。G3 的供應商逾時路徑和 G1、G2、G5 至 G8 仍未修**，都需要本卡範圍外的檔案或核定。

## 版本

- 分支 `claude2/ux5-aml-dev-13`，基底 `origin/dev@756f85fe8504bfbd969621a65d7b43502b3f8430`。
- 修正與舊版對照的實跑版 `1754a79a432e7943e375129e21140add6edaf7d9`。前一候選 `370678c60adee1c461cd26888ba435236ffae098` 只比它多本文件。
- 目前測試實跑版 `7e0f6346f6af552283075b01cbffdbbe7fc2b194`，即前一候選合併 `origin/dev@9f242240df8eeb9b8d04905d643dabf1c0956235`（#494）。合併只帶入 `.github/workflows/ci.yml` 的 PG16 登錄修正與 `tests/e2e/ux5_uat/README.md`，AML 產品碼與測試不變。其後只提交本文件，候選完整 SHA 為 handoff 的 `candidate_sha`。以 `git diff --exit-code 7e0f6346f6af552283075b01cbffdbbe7fc2b194 HEAD -- . ':!tests/modules/aml_cft/ux5-subflow-gap-fixes.md'` 可核對其餘內容相同。
- 本 VM，Python 3.12、pytest 9.2.0、Node 22.23.5。全用合成資料與替身通路，未啟動伺服器、瀏覽器或 Compose。

## 逐案缺口與現況

來源案例在 `test_ux5_subflow_behavior.py` 或 DEV-12 說明末段的重現程式。「仍在」表示重現程式在實跑版仍失敗。

| 子流程 | 編號與來源案例 | 現況 |
| --- | --- | --- |
| UC-17-A | G6，A-E01：失敗的檢核查不到 | 仍在 |
| UC-17-A | G8，A-E02、D-N01：沒有下次檢核日與週期排程 | 仍在 |
| UC-17-B | G1，B-E02：AML 未放行時退款仍送出 | 仍在，**建議優先處理** |
| UC-17-B | G5，B-N01、D-N01：沒有限制範圍與解除條件 | 仍在 |
| UC-17-B | G7，B-N01：客戶收不到中性補證要求 | 仍在 |
| UC-17-C | G9，B-N01 步驟 4 接 C-E02：關係核決後，通路要求補正的申報無法在畫面辦理 | **已修** |
| UC-17-D | G2，D-N01：複核案沒有連到原限制 | 仍在 |
| UC-17-D | G3，D-E01：已拒絕關係收到 `clear` 或 `error` 會變成 pending | **已修檢核回報路徑**，逾時路徑仍在 |
| UC-17-D | G4，D-N01：解除後正常重檢反而變成 pending，且無案可辦 | **已修** |

## 修正內容

案例均在 [test_ux5_subflow_gap_fixes.py](test_ux5_subflow_gap_fixes.py)，名稱省去 `test_`。

| 編號 | 修改位置 | 修正後行為 | 案例 | 舊版結果 → 實跑版 |
| --- | --- | --- | --- | --- |
| G3 | `service.py` `receive_aml_screening` | 目前為 denied 時，`clear` 或 `error` 只留存檢核，不新增 clearance、不發事件。`error` 仍標記需人工處理。`possible_match` 等例外照舊開複核案 | `g3_denied_relationship_stays_denied_until_a_new_decision`，3 例 | 狀態為 pending → 通過 |
| G4 | `service.py` `_blocking_case_for` | 依 clearance 順序判斷：主管解除只涵蓋它之前的拒絕。未結案件、之後的新拒絕、沒有拒絕紀錄的已拒絕案件仍會阻擋 | `g4_released_restriction_no_longer_blocks_a_clean_recheck` | 狀態為 pending → 通過 |
| G9 | `service.py` `_case_actions`；`FilingWorkbench.tsx` `authority` | 結案後，承辦與非調查人的主管可見 `command_aml_filing`，畫面據此開放補正與覆核。調查與核決仍不可再做，申報不影響關係狀態 | `g9_…` 三個函式，4 例 | 動作清單為空 → 通過 |

- G9 案例把伺服器實際回應交給正式 App（vite 組建，jsdom 執行），再把畫面送出的命令送回伺服器。用新 `service.py` 配舊 `FilingWorkbench.tsx` 時，3 例敗在「沒有補正表單」，證明畫面也需要改。
- 另有 1 例守門案例 `g4_rejected_case_without_a_recorded_denial_keeps_blocking`，修正前後都通過，不算修正證據。
- 畫面另以案件紀錄排除「調查人兼任主管」。暫時移除該條件時，`g9_only_an_independent_supervisor_reviews_after_the_decision` 會失敗。
- 已移除：以「曾經拒絕」一律阻擋重檢的判斷、結案即清空全部動作的分支、申報畫面只認調查與核決動作的判斷，以及 `test_ux5_subflow_behavior.py` 中描述 G3 舊行為的註解。該檔斷言未改。
- 未結案案件的 `allowed_actions` 不變。沒有改樣式、OpenAPI、資料表或事件格式。

## 執行結果

```bash
export PATH="$AI_STATUS_ROOT/.venv/bin:$PATH" PYTHONPATH=.:apps/api/src
python -m pytest -q -rs tests/modules/aml_cft/test_ux5_subflow_gap_fixes.py                                   # T
python -m pytest -q -rs tests/modules/aml_cft                                                                 # R，含 T
node --test --test-concurrency=2 tests/modules/aml_cft/ux5-*.test.mjs                                         # N
python -m pytest -q -rs qa/test_ux_v4_aml.py qa/test_ux_v5_foundation.py qa/test_ui_registry.py               # Q
(cd apps/admin && npx tsc -b && npx vite build) && node --test apps/admin/tests/foundation.test.mjs           # F
python -m pytest -q -rs tests/e2e/ux5_uat/test_ci_integration.py tests/e2e/ux5_uat/test_aml.py                # C
# G：DEV-12 的缺口重現。P：本文件末段的 PG 與逾時探測
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/aml_cft/ux5-subflow-behavior.md > /tmp/ux5_aml_gaps.py
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/aml_cft/ux5-subflow-gap-fixes.md > /tmp/ux5_aml_probe.py
python -m pytest -q -p no:cacheprovider --rootdir=. /tmp/ux5_aml_gaps.py
python -m pytest -q -p no:cacheprovider --rootdir=. /tmp/ux5_aml_probe.py
```

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 說明 |
| --- | ---: | ---: | ---: | ---: | --- |
| T，產品碼為 756f85fe | 1 | 1 | 8 | 0 | 通過者為守門案例 |
| T | 0 | 9 | 0 | 0 | |
| R，僅基底既有案例 | — | 162 | 0 | 0 | 修正前同次執行，另有本卡當時 7 例失敗 |
| R | 0 | 171 | 0 | 0 | 162 例既有加 9 例新增 |
| N | 0 | 207 | 0 | 0 | |
| Q | 0 | 42 | 0 | 0 | |
| F | 0 | 108 | 0 | 1 | 略過者為既有案例，本卡未改該檔 |
| G | 1 | 3 | 7 | 0 | 通過 G3 兩例與 G4。修正前 10 例全失敗 |
| P | 1 | 1 | 1 | 0 | PG 通過，逾時失敗，見下節 G3 |
| C | 1 | 77 | 1 | 0 | 見下段。合併 #494 前為 76 通過、2 失敗 |

重做舊版對照時，請匯出到另一個目錄，不要重設工作樹：先 `git archive` 候選，再以 `git archive 756f85fe apps/api apps/admin` 覆蓋這兩個目錄，連結 `apps/admin/node_modules` 後執行 T。

T 至 C 的修正後結果，除「R，僅基底既有案例」與 F 外，都在合併後的實跑版重跑過。F 沿用 `1754a79a` 的結果，因為合併沒有改 `apps/admin`。

C 剩下的失敗是 `test_checkout_and_pair_across_tool_product_and_mixed_commits`。它在本 VM 以沒有 pytest 的 Python 執行子程序，錯誤為 `ModuleNotFoundError: No module named 'pytest'`，不涉及本卡檔案。

前一候選的 hosted `ux5-uat`（[job 159085037223](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51478509518/job/159085037223)）為 1170 通過、1 失敗。上述案例在該處通過，唯一失敗是 PG16 登錄清單漏列別卡兩檔。#494 已補登，合併後該案例在本機通過。新候選的 hosted 結果由 PR #500 收錄。

新增案例不啟動 PostgreSQL，不需登錄 pg16。PG 探測因此只留在本文件，未進測試目錄。

## 未修缺口與所需範圍

| 編號 | 需要的檔案或核定 | 未在本卡處理的原因 |
| --- | --- | --- |
| G1 | `apps/api/src/modules/finance_control/` 的 `service.py`、`ports.py`、`domain.py` | 屬財務模組，需與 UX5-REFUND 協調 |
| G2 | `aml_cft/postgres_repository.py`、資料表、`api/openapi.yaml` 的 `AmlCase` | 案件關聯需要保存與契約欄位 |
| G3 逾時路徑 | `workers/tasks/aml_cft/tasks.py` `_mark_manual_required` | 供應商逾時由 worker 直接寫入 pending。應加上與 `receive_aml_screening` 相同的 denied 判斷。目前結果是 pending，**不會誤放行** |
| G5 | OpenAPI 核決本文、資料表、BIZ-AML-01 | 範圍選項與解除條件待法遵核定 |
| G6 | `api/openapi.yaml`、`api/build_contracts.py`、`longhao_platform/work_items.py` | 需新增公開路由或工作項目，並與 UX5-OPS 協調 |
| G7 | 新的中性事件契約、申請端畫面 | 跨模組契約 |
| G8 | BIZ-AML-01、`workers/tasks/aml_cft/tasks.py` | 複核週期待核定，不能自訂日期 |

UC-17-C 另有兩項限制：

- 結案後不能再加入新證據（`case_already_resolved`），所以補正稿只能引用案件原有證據。解法與 G2 的關聯複核相同。
- 沒有任何路徑會把案件設為 `closed`。「回執、處置、保存與後續工作皆確定才結案」以及申報時限來源，都待政策核定。

`apps/api/src/modules/aml_cft/README.md` 仍寫著每次 `clear` 或 `error` 都建立新 clearance，G3 修正後在 denied 時不再成立。該檔不在本卡範圍，請併入 G3 逾時路徑的後續卡更新。

## PG 與逾時探測

第一例使用拋棄式 PostgreSQL、正式 migration 與 `PostgresRepository`。第二例斷言規格預期，因 G3 逾時路徑未修而**目前失敗**。

```python
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

from modules.aml_cft.domain import utc_now
from qa.test_ux_v4_aml import check_status, scenario  # noqa: F401
from tests.modules.aml_cft.test_ux5_persistence_recovery import (  # noqa: F401
    ADAPTER, APP, CUSTOMER, HIT, KYC, NOTE, OFFICER, REVIEWER, pg,
)
from tests.modules.aml_cft.test_ux5_subflow_behavior import denied_payment_case, screen


def test_g3_g4_and_g9_on_the_real_store(pg):
    def check(result):
        service, key = pg.service(), str(uuid4())
        ref = service.start_aml_screening(OFFICER, dict(
            application_id=APP, customer_id=CUSTOMER, kyc_submission_id=KYC, screening_policy_version="test-v1",
            scope=["sanctions"], restricted_identity_asset_id=HIT, reason_code="test"), idempotency_key=key).data["id"]
        now = utc_now()
        service.receive_aml_screening(ADAPTER, dict(
            screening_id=ref, event_id=str(uuid4()), provider_ref="test", list_version="list-1",
            screened_at=(now - timedelta(minutes=1)).isoformat(), result=result, restricted_result_asset_id=HIT,
            result_sha256=sha256(HIT.encode()).hexdigest()), webhook_timestamp=str(int(now.timestamp())),
            webhook_nonce="n" * 32, integration_key_id="synthetic", idempotency_key=key)
        return ref

    def decide(decision):
        case, = pg.service().list_aml_cases(OFFICER, state_filter="open").data["items"]
        pg.service().decide_aml_case(REVIEWER, case["id"], dict(
            decision=decision, risk_level="high", reason_code="test", restricted_evidence_ids=[NOTE]),
            expected_version=case["version"], idempotency_key=str(uuid4()))
        return case["id"]

    def status():
        return pg.db.execute("""SELECT decision, version FROM aml.business_clearance WHERE application_id=%s
                                ORDER BY version DESC LIMIT 1""", (APP,)).fetchone()

    check("possible_match")
    case = decide("deny")
    standing = status()
    assert standing[0] == "denied"
    for result in ("clear", "error"):
        ref = check(result)
        assert status() == standing
        assert pg.db.execute("SELECT expires_at, manual_required FROM aml.screening WHERE id=%s", (ref,)
                             ).fetchone() == (None, result == "error")
    assert pg.service().get_aml_case(OFFICER, case).data["allowed_actions"] == ["command_aml_filing"]
    check("edd_required")
    decide("approve")
    check("clear")
    assert status()[0] == "approved"
    check("possible_match")
    decide("deny")
    check("clear")
    assert status()[0] == "denied"


def test_g3_timeout_keeps_the_denial(scenario):
    s, config = scenario
    entry, _case = denied_payment_case(s, config)
    s.service("M04", "screening").failure_mode = "timeout"
    screen(s, entry, policy="policy-review")
    assert check_status(s, "sales", entry["application_id"]) == "denied"
```
