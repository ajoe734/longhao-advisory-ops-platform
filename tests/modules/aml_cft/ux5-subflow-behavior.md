# UX5-AML-DEV-12　UC-17-A、B、D 子流程與例外行為驗證

接回 [UX5-AML 工作包](../../../project/ux-v5-workpackets/UX5-AML.md) 第 4 節的 UC-17-A、B、D，對應 W01、W02、W03、W05。規格另據 [UC_17.txt](../../../docs/ux-v5/text/UC_17.txt)。原卡 UX5-AML 的狀態、候選及 `operational_acceptance_sha`、`ux_v5_acceptance_report` 不變。

本卡只有測試與說明，未改產品程式、共用契約或既有斷言。**九個案例都有實際測試，但對照規格仍有八項產品缺口（G1 至 G8），九案例不能視為全部驗收通過。** 最需優先處理的是 G1：AML 尚未放行或已拒絕時，退款仍會送往退款通路。

## 版本與執行結果

- 分支 `claude/ux5-aml-dev-12`，基底 `origin/dev@d15660944377d3404edb2dbf25505da8796eadf8`。
- 測試實跑版 `a8cd6e14c31aa7aa8559b2e6d516ec1e9e69897b`。其後只提交本文件，候選完整 SHA 記於 PR head 與 handoff 的 `candidate_sha`。可用 `git diff --exit-code a8cd6e14c31aa7aa8559b2e6d516ec1e9e69897b HEAD -- . ':!tests/modules/aml_cft/ux5-subflow-behavior.md'` 核對其餘內容相同。
- 環境為本 VM，Python 3.12.3、pytest 9.2.0。本卡案例全用合成資料、替身通路與記憶體儲存，未啟動伺服器、瀏覽器或 Compose。

```bash
# T：本卡新增案例
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_subflow_behavior.py
# R：tests/modules/aml_cft 全套（含 T）
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short tests/modules/aml_cft
# N：同目錄既有畫面測試，本卡未改
node --test --test-concurrency=2 --test-reporter=tap tests/modules/aml_cft/ux5-*.test.mjs
# G：缺口重現，由本文件末段取出，不進版本庫測試
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/aml_cft/ux5-subflow-behavior.md > /tmp/ux5_aml_gaps.py
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_aml_gaps.py
```

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 說明 |
| --- | --- | --- | --- | --- | --- |
| T | 0 | 12 | 0 | 0 | 十個測試函式，參數展開為 12 例 |
| R | 0 | 162 | 0 | 0 | 含 T 的 12 例。1 則 Starlette TestClient 棄用警告 |
| N | 0 | 207 | 0 | 0 | 既有 node 測試回歸 |
| G | 1 | 0 | 10 | 0 | 八項缺口的十例全部失敗，失敗處均為末行的規格斷言 |

新增案例沒有 `skip`、`xfail`。同一候選的 hosted CI 與 Claude2 獨審結果由候選流程記錄，本文件不預填。

## 九個案例對照

測試名稱省去 `test_`，未註明檔案者均在 [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)。`qa/test_ux_v5_aml.py` 在基底不存在，因此只能引用 `qa/test_ux_v4_aml.py`（下稱 v4）與本目錄既有測試。

| 案例 | 本卡測試 | 引用既有測試，不重寫 | 結論 |
| --- | --- | --- | --- |
| UX5-UC-17-A-N01 | `a_n01_company_acceptance_waits_for_the_exact_neutral_decision` | v4 `clean_then_match_return_and_clear_through_role_handoff`：正常結果自動留存且無案件、角色交接。v4 `explicit_screening_exceptions_start_restricted_review` | 通過 |
| UX5-UC-17-A-E01 | `a_e01_failed_recheck_is_never_a_pass_and_survives_the_retry`（timeout、error 兩例）、`a_e01_missing_data_or_no_reply_stays_unfinished_until_supplemented` | `test_uat.py` `uat_m04_004_provider_timeout_is_not_treated_as_clear` | 已測部分通過，「查原檢核」缺 G6 |
| UX5-UC-17-A-E02 | `a_e02_periodic_risk_gets_its_own_decision_beside_the_original`（approve、deny 兩例） | `test_uat.py` `uat_m04_006_list_version_refresh_blocks_and_keeps_v1_screening` | 通過，由承辦發起重檢。無週期排程，見 G8 |
| UX5-UC-17-B-N01 | `b_n01_supplemented_edd_keeps_one_transaction_and_other_services` | v4 `finance_referral_uses_only_confirmed_original_transaction`：原款、跨租戶、同鍵重播 | 已測部分通過，缺 G5、G7 |
| UX5-UC-17-B-E01 | `b_e01_unanswered_or_contradictory_evidence_keeps_the_restriction` | `test_uat.py` `uat_m04_009_edd_request_is_neutral_outside_the_workbench` | 通過 |
| UX5-UC-17-B-E02 | `b_e02_refund_review_returns_to_the_same_refund` | 同 B-N01 的 v4 轉介測試 | 原退款不重建已驗，「受款方式鎖待驗證」**未達成**，見 G1 |
| UX5-UC-17-D-N01 | `d_n01_release_is_a_new_effective_event_and_keeps_the_original` | `test_uat.py` `uat_m04_011_open_case_under_legal_hold_is_never_cleaned_up` | 已測部分通過，缺 G2、G4、G5、G8 |
| UX5-UC-17-D-E01 | `d_e01_insufficient_evidence_never_releases_and_business_cannot_override` | `test_security_automation.py` `clear_screening_never_auto_approves_while_a_case_is_unresolved` | 不會變成通過已驗，「維持原核定」**只部分達成**，見 G3 |
| UX5-UC-17-D-E02 | `d_e02_decision_stands_while_business_sync_is_down_then_same_event_applies` | `test_contract_worker_http.py` `outbox_dead_letter_query_and_safe_operator_redrive` | AML 核決與業務生效分開已驗，UC-21 跨模組重播列為整合缺口 |

UC-17-C 不在本卡重測，既有證據為 [DEV-3 生命週期](ux5-filing-lifecycle.md)、[HTTP](ux5-filing-http.md)、[儲存提案](ux5-filing-schema.md)、[持久化恢復](ux5-persistence-recovery.md)、[正式入口](ux5-filing-native-entry.md)與[合成通路](ux5-filing-composition.md)。

## 驗收項目與實際核對

所有命令與回讀都走 `/api/v1` HTTP 路由。例外有三處：法律保全沒有 HTTP 路由，直接呼叫正式 `apply_legal_hold`；保存清理直接執行正式 `RetentionSweeper`；M02 閘門狀態與事件去重讀模組元件。repository 快照只讀，用來計數與比對原件。

| 驗收 | 核對內容 |
| --- | --- |
| 角色與版本 | 承辦代核決 403，舊 ETag 412，已核決案再核決 409。公司承接引用被取代的 clearance 為 412 `stale_assessment`，pending 時 422，兩者都不建契約；用當前核准版承接後恰有一份契約 |
| 供應商失敗或結果未知 | 逾時與 error 都由 approved 退為 pending。對失敗檢核遲到的 `clear` 回 `duplicate`，不改原件。以新政策版與新名單版重檢後才 approved，失敗檢核逐欄不變，clearance 依序為 approved、pending、approved |
| 第三人付款轉介 | 案件沿用同一客戶、申請與原付款。核決後兩種財務角色再送，案件、clearance 與 outbox 數量不變。同鍵重播帶 `Idempotency-Replayed: true`，全程一案、一則轉介案件事件 |
| 原退款 | 同鍵退款重播得原識別，另送同款退款 409 `refund_amount_exceeds_payment`，指定其他受款帳號 422。AML 核決後原退款內容與 ETag 不變，沿原識別出款一次，清單仍只有一筆 |
| 證據不足維持限制 | 無證據與不存在的證據均 422，逾 EDD 期限仍 pending，待補項目逐項保留。過期與當期的 `clear` 都不會讓已拒絕關係變成 approved |
| 非專責角色 | 業務、客服、財務、CMS、承接、法遵主管、平台管理共 10 個角色，各試讀案件、查案件、讀申報、調查、核決、建申報 6 種操作，全部 403。回應不含命中、證據或申報內容，案件、動作、clearance、申報均無變動 |
| 原件讀回與歷史 | 解除為新 clearance 與新事件，原案內容、ETag、原 clearance 序列不變。原案仍 rejected，法律保全下清理仍跳過 |
| 核決與生效分開 | 轉送中斷時 AML 端已 cleared，M02 仍讀到舊 pending。恢復後套用同一 clearance 識別、版本與事件識別，再次消費回 `duplicate`，不增加工作或核決 |

## 缺口

下列都以末段程式在實跑版重現。每個重現斷言的是規格預期，因此**目前全部失敗**，修好後應轉為通過。交回原卡 UX5-AML 續派，跨模組者需相關卡共同處理。

| 編號 | 輸入 | 實際結果 | 規格預期 | 應修改位置 |
| --- | --- | --- | --- | --- |
| G1（B-E02） | 對有待核退款的原付款轉介 AML，案件為 pending 或 denied 時核准並執行退款 | 兩種狀態都核准成功，退款通路各收到 1 次提交 | 驗證前鎖定受款方式，核准後才回 S16.2 出款 | `apps/api/src/modules/finance_control/service.py` 的退款核准與 `execute_refund`，及 `ports.py` 增加中性狀態查詢。`domain.py` 的 `Refund` 也沒有受款方式及驗證狀態。與 UX5-REFUND 協調 |
| G2（D-N01 步驟 1） | 原案已拒絕後出現新證據 | 原案新增動作為 409 `case_already_resolved`；新檢核另開一案，內容沒有原案識別 | 在原案下建立關聯複核，帶入原限制 | `apps/api/src/modules/aml_cft/service.py` `_open_or_attach_case`、`_case_detail`，`domain.py` `AmlCaseFile`，`postgres_repository.py`，OpenAPI `AmlCase` |
| G3（D-E01） | 已拒絕關係收到一筆 `clear` 或 `error`，無人核決 | 中性狀態由 denied 變 pending。不會放行，但原核定不再顯示 | 維持原核定範圍直到新核決 | `service.py` `receive_aml_screening` 的 `blocking_case` 與 error 分支。逾時路徑 `workers/tasks/aml_cft/tasks.py` `_mark_manual_required` 應一併核對 |
| G4（D-N01） | 經複核案解除後，下一次檢核結果為 `clear` | 狀態由 approved 變 pending，且沒有任何未結案件可處理。M02 `_gates_satisfied` 只接受 approved，權益條件隨之不成立 | 已解除的限制不應再阻擋正常重檢 | `service.py` `_blocking_case_for` 把已被後續核決取代的 rejected 案仍視為阻擋。與 G2 的關聯一起修 |
| G5（B-N01 步驟 3、4，D-N01 步驟 1、3） | 核決拒絕後讀回案件 | 只有整個申請層級的 approve、deny、request_information，沒有限制範圍或解除條件 | 分層限制新承接、收退款或特定交付，並記解除條件 | `service.py` `decide_aml_case`，`domain.py` `AmlCaseFile` 與 `BusinessClearance`，OpenAPI 核決本文。範圍選項待 BIZ-AML-01 核定 |
| G6（A-E01） | 供應商回報 error 後，承辦查找該檢核 | 無檢核查詢路由（404），案件清單、狀態清單與工作項目都沒有該檢核 | 可查原檢核，或轉同步事故 | `http.py` `ROUTES`、`service.py` 增加受限檢核查詢，`apps/api/src/longhao_platform/work_items.py`。事故轉送與 UX5-OPS 協調 |
| G7（B-N01 步驟 2） | 承辦送出 `request_edd` | 客戶讀到的申請除版本外不變，只發出案件與 clearance 兩種事件 | 客戶經網站收到中性補證要求 | `service.py` `add_aml_case_action` 與新中性事件契約，由申請端顯示 |
| G8（A-E02 觸發、D-N01 步驟 4） | 主管核准解除 | `next_review_due_at` 為空。worker 內也沒有依週期或名單更新建立檢核的工作 | 更新下次檢核與保存狀態 | `service.py` `decide_aml_case`、`workers/tasks/aml_cft/tasks.py`。週期待 BIZ-AML-01 核定 |

另有兩項整合界線未以本卡重現：D-E02 的 UC-21 事故畫面查詢與重播需 UX5-OPS 串接；法律保全沒有 HTTP 入口，`service.py` 已註明等待共用保全 API。

## 保留給原卡

FOUNDATION 相依、S17.1 至 S17.3 畫面、正式供應商與政策（BIZ-AML-01）、PostgreSQL 下的本卡九案例，以及原卡全部驗收條件均未由本卡完成。

## 缺口重現程式

G5 的欄位名只作示意，實際名稱由契約負責人決定。

```python
from qa.test_ux_v4_aml import auth, case_action, check_status, decision, scenario  # noqa: F401
from tests.modules.aml_cft.test_ux5_subflow_behavior import (
    cases_for, denied_payment_case, iso, onboard_customer, pytest, read_case, refer, refund_body, report,
    restricted, review_case, screen, timedelta,
)


@pytest.mark.parametrize("outcome", ["pending", "denied"])
def test_g1_refund_is_not_sent_while_aml_has_not_released_it(scenario, outcome):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成缺口甲", "+886900000101")
    body = refund_body(s, entry, "36000.00", unearned="34285.71", tax="1714.29")
    body["preview_sha256"] = s.call("finance-operator", "POST", "/finance/refunds/preview", body).body["preview_sha256"]
    refund = s.call("finance-operator", "POST", "/finance/refunds", body)
    refer(s, entry["payment_id"])
    case_id = cases_for(s, entry["payment_id"])[0]["id"]
    noted = case_action(s, case_id, read_case(s, case_id).etag, "request_edd", restricted(s, "合成受款帳戶待驗證"))
    if outcome == "denied":
        decision(s, case_id, noted.etag, "deny", restricted(s, "合成拒絕依據"))
    assert check_status(s, "finance-operator", entry["application_id"]) == outcome
    provider, path = s.service("M14", "refund_provider"), f"/finance/refunds/{refund.body['id']}"
    provider.register("refund-gap-g1", "timeout")
    any_result = (200, 201, 202, 403, 409, 422)
    approved = s.call("finance-checker", "POST", f"{path}/approval", {
        "decision": "approve", "reason_code": "synthetic_checker_review", "evidence_asset_ids": [s.asset("合成覆核").asset_id],
    }, etag=refund.etag, expect=any_result)
    s.call("refund-service", "POST", f"{path}/execution", {
        "approval_record_id": refund.body["id"], "original_payment_id": entry["payment_id"],
        "provider_idempotency_key": "refund-gap-g1", "last_provider_status": "not_submitted",
    }, etag=approved.etag or refund.etag, expect=any_result)
    assert provider.submit_calls == []


def test_g2_review_is_linked_to_the_original_restriction(scenario):
    s, config = scenario
    entry, original_id = denied_payment_case(s, config)
    review_id, _asset = review_case(s, entry, original_id, "edd_required", list_version="list-v18")
    assert original_id in str(read_case(s, review_id).body)


@pytest.mark.parametrize("result", ["clear", "error"])
def test_g3_denied_stays_denied_without_a_new_decision(scenario, result):
    s, config = scenario
    entry, _original_id = denied_payment_case(s, config)
    report(s, screen(s, entry, policy="policy-review")["id"], result, list_version="list-v18")
    assert check_status(s, "sales", entry["application_id"]) == "denied"


def test_g4_clean_recheck_after_release_keeps_the_release(scenario):
    s, config = scenario
    entry, original_id = denied_payment_case(s, config)
    review_id, _asset = review_case(s, entry, original_id, "edd_required", list_version="list-v18")
    proof = restricted(s, "合成解除證據")
    noted = case_action(s, review_id, read_case(s, review_id).etag, "record_investigation", proof)
    decision(s, review_id, noted.etag, "approve", proof)
    assert check_status(s, "sales", entry["application_id"]) == "approved"
    report(s, screen(s, entry, policy="policy-v3")["id"], "clear", list_version="list-v19")
    assert {row["state"] for row in cases_for(s, entry["application_id"])} == {"rejected", "cleared"}  # Nobody has work to do.
    assert check_status(s, "sales", entry["application_id"]) == "approved"


def test_g5_restriction_records_its_scope_and_release_conditions(scenario):
    s, config = scenario
    _entry, original_id = denied_payment_case(s, config)
    # Field names are illustrative; the contract owner decides them.
    assert {"restriction_scope", "release_conditions"} <= set(read_case(s, original_id).body)


def test_g6_officer_can_find_the_failed_check(scenario):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成缺口乙", "+886900000101", stop_after="accepted")
    failed_id = screen(s, entry, policy="policy-v2")["id"]
    report(s, failed_id, "error", list_version="list-v18")
    headers = auth("aml-officer")
    seen = [s.client.get(f"/api/v1{path}", headers=headers) for path in (
        f"/aml/screenings/{failed_id}", "/aml/cases", "/aml/check-statuses", "/work-items")]
    assert any(failed_id in row.text for row in seen if row.status_code == 200)


def test_g7_customer_is_told_that_something_must_be_supplied(scenario):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成缺口丙", "+886900000101")
    refer(s, entry["payment_id"])
    case_id = cases_for(s, entry["payment_id"])[0]["id"]
    path, sent = f"/applications/{entry['application_id']}", {row["event_id"] for row in s.world.events}
    before = s.call("member-a", "GET", path).body
    s.call("aml-officer", "POST", f"/aml/cases/{case_id}/actions", {
        "action": "request_edd", "reason_code": "payer_relationship", "restricted_note_asset_id": restricted(s, "合成補證問題"),
        "due_at": iso(s.now + timedelta(days=3)),
    }, etag=read_case(s, case_id).etag)
    after = s.call("member-a", "GET", path).body
    changed = {key for key in after if after[key] != before.get(key)} - {"version", "updated_at", "business_clearance_id"}
    events = {row["event_type"] for row in s.world.events if row["event_id"] not in sent}
    assert changed or events - {"aml.case_changed", "business_clearance.changed"}


def test_g8_release_schedules_the_next_review(scenario):
    s, config = scenario
    entry, original_id = denied_payment_case(s, config)
    review_id, _asset = review_case(s, entry, original_id, "edd_required", list_version="list-v18")
    proof = restricted(s, "合成解除證據")
    noted = case_action(s, review_id, read_case(s, review_id).etag, "record_investigation", proof)
    decision(s, review_id, noted.etag, "approve", proof)
    assert read_case(s, review_id).body["next_review_due_at"]
```
