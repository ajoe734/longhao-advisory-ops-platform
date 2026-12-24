# UX5-SERVICE-DEV-20　UC-14 五條子流程逐案行為驗證

接回 [UX5-SERVICE 工作包](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 第 4 節的 UC-14-A 至 UC-14-E，對應 W01 至 W05。規格另據 [UC_14.txt](../../../docs/ux-v5/text/UC_14.txt)。原卡 UX5-SERVICE 的狀態、候選與外部驗收不變。

本卡只有測試與說明，未改產品程式、共用契約、權限表或既有斷言。**二十案中十九案有實際測試並通過，E-E01 沒有對應功能，只有缺口紀錄。對照規格仍有十八項缺口（G1 至 G18），測試通過不等於該案驗收通過。** 逐案結論為已符合 3、需修改 16、缺 1。

請優先處理三項：

- **G1**：成本證據在正式路由為 404，前端的成本明細必定失敗。
- **G11**：M14 已確認的退款沒有送到客服案件，退款申訴無法結案。
- **G5**：研究更正後，案件原本引用的版本被改寫，申訴查不到客戶當時收到的版本。

## 版本與執行結果

- 分支 `claude2/ux5-service-dev-20`，已用一般 merge 併入 `origin/dev@9f242240df8eeb9b8d04905d643dabf1c0956235`，含 `ce66a284` 與 #494 的 CI 登錄修正。`origin/dev` 內沒有 UC-14 逐案測試。
- 測試實跑版 `b7908715bf1cbb4e781e2fdbb573ac1669768165`（上述 merge commit）。其後只提交本文件，候選完整 SHA 記於 PR head 與 handoff 的 `candidate_sha`。可用 `git diff --exit-code b7908715bf1cbb4e781e2fdbb573ac1669768165 HEAD -- . ':!tests/modules/service_cases/ux5-service-subflow-behavior.md'` 核對其餘內容相同。
- 前一候選 `c2a3f2528b4e48b5c85ff8f1ae08fe8779806537` 的 `ux5-uat` 失敗，原因是 `ci.yml` 漏登 `agora_review/test_ux5_agora_review_host.py` 與 `compliance/test_ux5_subflow_behavior.py`，與本卡檔案無關。#494 已補登。本次同步沒有動到後端、契約、權限表，本卡測試檔也未修改。
- 環境為本 VM，Python 3.12.3、pytest 9.2.0。全用合成資料、替身通路與記憶體儲存，未啟動伺服器、瀏覽器或 Compose，也未連外部服務或真實金流。

```bash
# C：PG16 儲存測試登錄檢查
PYTHONPATH=.:apps/api/src python -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
# T：本卡新增案例
PYTHONPATH=.:apps/api/src python -m pytest tests/modules/service_cases/test_ux5_service_subflow_behavior.py -q -rs --tb=short
# R：模組全套（含 T）
PYTHONPATH=.:apps/api/src python -m pytest tests/modules/service_cases -q -rs --tb=short
# G：缺口重現，由本文件末段取出，不進版本庫測試
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/service_cases/ux5-service-subflow-behavior.md > /tmp/ux5_service_gaps.py
PYTHONPATH=.:apps/api/src python -m pytest -q -s --tb=line -p no:cacheprovider --rootdir=. /tmp/ux5_service_gaps.py
```

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 說明 |
| --- | --- | --- | --- | --- | --- |
| C | 0 | 1 | 0 | 0 | 另有 45 例未選取。前一候選在此失敗 |
| T | 0 | 19 | 0 | 0 | 十九個測試函式 |
| R | 0 | 325 | 0 | 0 | 含 T 的 19 例。加入本卡前同目錄為 306 例全過 |
| G | 1 | 0 | 24 | 0 | 十八項缺口的 24 例全部失敗，失敗處均為末行的規格斷言 |

另跑 C 所在檔案的全部 46 例，本機為 44 過、2 失敗，兩例都不涉及本卡檔案，以 hosted `ux5-uat` 為準：

- `test_checkout_and_pair_across_tool_product_and_mixed_commits`：單獨重跑仍失敗，訊息為 `No module named 'pytest'`。該測試以 symlink 執行 `python3`，本機 venv 因此找不到套件。
- `test_pg16_module_storage_step_enforces_junit_counts_and_zero_skips[pass]`：單獨重跑通過。首次失敗的訊息未保留，原因未確認。

新增案例沒有 `skip`、`xfail`。同目錄的 node 畫面測試未受影響，本卡未執行。hosted CI 與 Antigravity2 獨審結果由候選流程記錄，本文件不預填。

另以記憶體內替換產品函式確認斷言有效，每項都讓對應案例失敗：略過退款閘門（C-E01、D-N01、D-E03）、退款重送前不查原筆（D-N01、D-E03）、重開時改動首次回覆期限（C-E03）、同意一律成立（E-E02）、撤回研究仍可引用（B-E01）、略過技術結果（C-N01、C-E02、C-E03）、不寫拒絕稽核（B-N01、D-E02）。

## 二十案對照

本卡測試省去 `test_`，均在 [test_ux5_service_subflow_behavior.py](test_ux5_service_subflow_behavior.py)。引用測試的檔名縮寫：AR＝[test_ux5_annual_review.py](test_ux5_annual_review.py)、CL＝[test_ux5_crm_annual_lifecycle.py](test_ux5_crm_annual_lifecycle.py)、CE＝[test_ux5_closure_evidence.py](test_ux5_closure_evidence.py)、SC＝[test_ux5_service_costs.py](test_ux5_service_costs.py)、V4＝`qa/test_ux_v4_service.py`、OP＝`tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py`。

| 案例 | 本卡測試 | 引用既有測試，不重寫 | 結論 |
| --- | --- | --- | --- |
| UX5-UC-14-A-N01 | `a_n01_due_review_is_booked_held_and_closed_on_one_obligation` | CL `original_schedule`：完成後的成本。AR `event_identity_and_business_identity_are_separate`：去重 | 需修改 G2 |
| UX5-UC-14-A-E01 | `a_e01_no_show_then_refusal_stays_on_the_original_obligation` | CL `original_schedule`：未回覆、改期、完成。AR `explicit_decline_reopen_and_new_service_instance` | 需修改 G2 |
| UX5-UC-14-A-E02 | `a_e02_unqualified_adviser_is_replaced_on_the_same_obligation` | AR `slot_authorization_capacity_and_revocation` | 需修改 G2、G3、G4 |
| UX5-UC-14-A-E03 | `a_e03_new_advice_waits_for_signed_research_then_returns_to_the_case` | `test_m13_security_automation.py` `hard_block_refuses_approval_and_send_of_new_investment_judgment_even_if_drafted` | 需修改 G17 |
| UX5-UC-14-B-N01 | `b_n01_member_question_is_explained_from_research_without_a_sale` | V4 `qualified_analyst_and_published_standard_member_fulfillment` | 需修改 G7、G9 |
| UX5-UC-14-B-E01 | `b_e01_withdrawn_research_is_refused_until_valid_research_replaces_it` | 無 | 需修改 G5、G6 |
| UX5-UC-14-B-E02 | `b_e02_boundary_is_answered_and_only_a_real_request_reaches_sales` | V4 `dual_queue_keeps_contract_and_contact_consent_bound` | 已符合。範圍畫面屬 S14.2，未驗 |
| UX5-UC-14-B-E03 | `b_e03_same_question_on_another_channel_joins_the_original` | V4 `cross_channel_replay_and_customer_safe_response_receipt` | 需修改 G8、G9 |
| UX5-UC-14-C-N01 | `c_n01_login_repair_stays_with_one_owner_until_it_is_confirmed` | CE `sixth_review_technical_handoff` | 需修改 G9、G10 |
| UX5-UC-14-C-E01 | `c_e01_unknown_payment_is_confirmed_on_the_original_transaction` | OP `gap_f_e01_an_unknown_payment_can_be_charged_again`：財會仍可對同一發票再開結帳，已另列缺口 | 需修改 G12。原款與權益已恢復，但案件無法結案 |
| UX5-UC-14-C-E02 | `c_e02_unreadable_report_is_restored_on_the_original_delivery` | 無 | 已符合。案件只能連發布編號，沒有 delivery ID 欄位 |
| UX5-UC-14-C-E03 | `c_e03_recurrence_reopens_the_original_case_and_needs_a_new_repair` | CE `reopened_repair_requires_fresh_result_even_at_same_time` | 需修改 G9、G18 |
| UX5-UC-14-D-N01 | `d_n01_complaint_closes_by_independent_review_after_the_refund_lands` | V4 `complaint_opener_cannot_assign_self_or_close_before_independent_review` | 需修改 G9、G11 |
| UX5-UC-14-D-E01 | `d_e01_unproven_delivery_blocks_the_claim_until_evidence_arrives` | CE `resolve_blocked_when_the_cited_notice_does_not_match_this_round_s_own_logged_contact` | 需修改 G5 |
| UX5-UC-14-D-E02 | `d_e02_conflicted_handler_is_replaced_and_cannot_decide` | 同 D-N01 的 V4 測試 | 需修改 G4 |
| UX5-UC-14-D-E03 | `d_e03_termination_takes_effect_while_the_refund_is_still_unknown` | CE `resolve_blocked_while_linked_refund_outcome_is_still_pending` | 需修改 G11、G14 |
| UX5-UC-14-E-N01 | `e_n01_activity_service_cost_and_consented_follow_up_stay_separate` | SC `two_customers_never_receive_the_full_activity_or_shared_hour_twice` | 需修改 G1、G15。步驟 1、2 沒有功能，步驟 6 屬 S12.3，未驗 |
| UX5-UC-14-E-E01 | 無，僅 G15 重現 | 無 | **缺** G15 |
| UX5-UC-14-E-E02 | `e_e02_no_consent_closes_normally_and_a_later_request_stands_alone` | OP `ok_a_e01_attendance_stays_and_a_later_request_is_its_own_event` | 已符合。手動商機可繞過同意，見 OP `gap_a_e01_manual_opportunity_bypasses_the_missing_consent` |
| UX5-UC-14-E-E03 | `e_e03_unsettled_cost_is_unknown_until_finance_settles_the_same_activity` | SC `rebuild_original_evidence_after_repricing_and_added_fulfillment` | 需修改 G1、G16 |

G13 是跨案例的稽核缺口，影響所有以角色拒絕的操作。

## 驗收項目與實際核對

案例由 `/api/v1` 路由或 S06 義務事件開始。例外如下，均未改寫儲存狀態：

- 年度排程與成本查詢沒有路由（G1、G2），改走模組自己的 `M13Controller`。可用時段由測試提供，成本權限由測試放進身分內容。
- 供應商端由已註冊的替身提供：顧問資格、通話證明、技術修復結果、財會費用與退款通路。A 組另固定時鐘。
- M14 退款結果未接到 M13（G11）。測試把 HTTP 讀回的退款狀態填入 M13 退款查詢埠，再讓原事件重試，因此**不能證明正式接線**。
- repository 快照只讀，用來計數與比對原件。

| 驗收 | 核對內容 |
| --- | --- |
| 改期、重開、跨通路 | 案件識別、建立時間、首次回覆與處置期限、客戶、契約在結案及重開後都不變。B-E03、C-E03 另核對原案編號。年度案重收義務仍為一案，`initial_due_at` 不變。首次處置紀錄在重開後逐欄相同 |
| 退款未知 | 契約 `terminated`、權益 `revoked`、退款 `reconciliation_required` 分開讀回。終止時間不隨退款變動。以 `confirmed_absent` 再執行仍只送出 1 次，全程一筆退款 |
| 負向權限 | 交易內的 M13 拒絕逐次核對狀態碼、錯誤碼、一筆同操作者同 correlation 的稽核，且業務資料完全相同。M14 拒絕只核對付款、退款及事件不變，因為沒有稽核（G13） |
| 結案條件 | 通知未經證實 409，證據不存在 422，沿用前一輪通知 409，技術或退款未定 409，補齊後原案才結案 |

## 成本證據實測

在實跑版以 `service-supervisor` 呼叫正式應用：

```text
GET /api/v1/service-cases/{已存在的案件}/costs
404 {"detail": "Not Found"}
```

客服、財務、平台管理與會員身分在較早的基底 `e4597d3e` 實測也相同，其後到實跑版未改 M13。這是路由不存在，不是案件不存在：M13 的 404 會帶 `resource_not_found`。

| 登錄項目 | 現況 |
| --- | --- |
| `apps/api/src/modules/service_cases/http.py` | `M13Controller` 可處理 `get_service_costs`，但 `ROUTES` 沒有此路徑 |
| `api/build_contracts.py`、`api/openapi.yaml` | 查無 `get_service_costs` |
| `config/rbac-matrix.csv` | 查無 `get_service_costs` |
| 權限來源 | 服務要求 `service_cost:read`，但 `plugin.py` 的身分解析從不帶入 scope。只補路由仍會是 403 |
| 前端 | `apps/admin/src/features/service_cases/api.ts` 第 45 行已呼叫此路徑 |

## 缺口

下列都以末段程式在實跑版重現。每個重現斷言的是規格預期，因此**目前全部失敗**，修好後應轉為通過。未註明模組者均在 `apps/api/src/modules/service_cases/`。

| 編號（案例） | 實際輸出 | 規格預期 | 應修改位置 |
| --- | --- | --- | --- |
| G1（E-N01、E-E03、S14.3） | 404，三處登錄皆無，scope 為空 | 主管可查成本明細 | `http.py` `ROUTES`、`plugin.py` 身分解析、契約產生器、OpenAPI、RBAC。需契約負責人 |
| G2（A 組，S14.1） | 沒有年度回顧的讀取與排程操作。預設組裝沒有可用時段來源，排程為 503 | 營運可安排、改期、讀回 | 同 G1 的登錄項目，及 `plugin.py` 的 `review_availability`。OP `gap_d_e03` 已記同一路由缺口 |
| G3（A-E02） | 替代顧問沿用原時段為 409 `annual_appointment_conflict`，到時履約為 409 `annual_review_not_scheduled` | 換人後回原排程 | `service.py` `update_annual_review`、`_review_ready` |
| G4（A-E02、D-E02） | 指派的 `reason_code` 沒有存下，也讀不到 | 保留轉交或改派理由 | `service.py` `assign_service_case` 寫入事件，並提供讀取 |
| G5（B-E01、D-E01） | 更正後 `linked_publication_id` 變成替代版，原版在案件內消失 | 舊引用保留，另記替代版 | `workers/tasks/service_cases/consumer.py` `publication.corrected` |
| G6（B-E01） | 撤回後案件不顯示狀態或原因。引用已撤回研究的回覆仍核准 201、送出 202 | 停用該版本並說明原因 | `service.py` `approve_service_response_draft`、`send_service_response`、`_case_outcome` |
| G7（B-N01） | 已有正式研究時，顧問擬稿 403，客服擬稿為 `requires_human` 且無內容 | 可用正式版本書面回覆 | `automation.py` `LocalDraftingAssistant`、`service.py` `draft_service_response` |
| G8（B-E03） | 同客戶另開第二案時沒有提示，也沒有關聯操作 | 提示可能同案，由客服關聯 | `service.py` `create_service_case` 與新關聯操作 |
| G9（B、C、D） | 原陳述與首次處置內容都有儲存，但客服無法讀回 | 可查原話與原修復結果 | `domain.py` `ServiceCase.to_api`、處置紀錄讀取、OpenAPI |
| G10（C-N01 步驟 5） | 帳務案記錄工時為 403 `case_fulfillment_not_authorized` | 行政客服投入也歸集成本 | `service.py` `_can_record_fulfillment`、`record_service_fulfillment` |
| G11（D-N01、D-E03） | 財會已為 `accounting_adjusted`，案件仍未連結，事件重試 10 次後失敗 | 退款確認後更新案件 | `plugin.py` 的 `FakeRefundOutcomes` 需換成讀取 M14 的轉接。與 UX5-REFUND 協調 |
| G12（C-E01） | 原款已確認付款，轉財會查詢的案件仍為 409 `refund_outcome_pending` | 查明原款後可結案 | `service.py` `_refund_result` 把一般財會轉交都視為退款，僅 `invoice_copy_only` 例外 |
| G13（全部） | 指派、轉交、建案及 M14 退款核准的角色拒絕均為 403，業務資料不變，稽核 0 筆 | 拒絕留有稽核 | `service.py` `_authorize_staff`、`_authorize_case_create`。`finance_control/service.py` `_authorize` |
| G14（D-E03） | 契約終止後案件沒有任何顯示，客服讀契約為 403 | 同案顯示契約終止與退款待查兩軸 | `consumer.py` 訂閱 `contract.terminated`，或案件讀取時查 M02 |
| G15（E-N01、E-E01） | 契約與操作都沒有出席資料。只有邀請名單也能建立活動後聯絡案，201 | 出席、缺席、意願分開記錄，未知不算出席 | 新增活動與出席紀錄，並由 `ServiceEvidencePort` 驗證出席。與 UX5-COMPLIANCE 的素材使用紀錄協調 |
| G16（E-E03） | 費用未結為 `unknown`，沒有預算或暫估欄位 | 顯示暫估並保存預算、暫估、實際差異 | `costs.py` `CostEvidence`、`ports.py` `FinanceCosts`。與 UX5-LEDGER 協調 |
| G17（A-E03） | 案件讀不到研究案件編號，發布連結仍為空，只有工時紀錄有發布編號 | 由服務案送 UC-06／07，核可後接回 | 新增研究需求轉交，連結 `review_case_id` |
| G18（C-E03） | 指標清單沒有重開率 | 重開率如實計算 | `apps/api/src/modules/analytics/domain.py` `DEFINITIONS`。與 UX5-KPI 協調 |

## 保留給原卡

S14.1 至 S14.3 畫面、整體 UAT、正式資料來源與供應商、PostgreSQL 下的本卡案例，以及原卡全部驗收條件均未由本卡完成。合併後由 Supervisor 依缺口表續派產品修正。

## 缺口重現程式

G16 的欄位名只作示意，實際名稱由契約負責人決定。

```python
import csv
import json
from pathlib import Path

import yaml

from longhao_platform import synthetic_seed
from modules.analytics.domain import DEFINITIONS
from tests.modules.service_cases.test_ux5_service_subflow_behavior import *  # noqa: F401,F403
from tests.modules.service_cases.test_ux5_service_subflow_behavior import _consent

for _name in [name for name in globals() if name.startswith("test_")]:
    del globals()[_name]  # Only the reproductions below run here.

ANY = (200, 201, 202, 403, 404, 409, 412, 422, 503)
ROOT = Path.cwd()


def operations(s):
    return {op["operationId"] for item in s.client.app.openapi()["paths"].values() for op in item.values()}


def registered(operation):
    contract = yaml.safe_load((ROOT / "api/openapi.yaml").read_text())
    listed = {op["operationId"] for item in contract["paths"].values() for op in item.values() if "operationId" in op}
    with open(ROOT / "config/rbac-matrix.csv") as source:
        granted = {cell for row in csv.reader(source) for cell in row}
    return {"openapi": operation in listed, "build_contracts": operation in (ROOT / "api/build_contracts.py").read_text(),
            "rbac": operation in granted}


def staff_view(s, case_id):
    """Everything the service desk can read back about one case."""
    path = f"/service-cases/{case_id}"
    headers = s.client.get("/api/v1" + path, headers={"Authorization": synthetic_seed.PERSONAS_BY_KEY[AGENT].authorization}).headers
    pages = [s.call(AGENT, "GET", path + part).body for part in ("", "/interactions", "/responses", "/fulfillments")]
    return json.dumps(pages, ensure_ascii=False) + str(dict(headers))


def withdraw(s, publication_id):
    path = f"/publications/{publication_id}"
    s.call("compliance-supervisor", "POST", path + "/withdrawal", {
        "reason_code": "source_data_error", "evidence_asset_id": s.asset("合成撤回決定").asset_id,
        "notify_recipients": False, "notice_template_version": "synthetic-v1",
    }, etag=s.call("analyst", "GET", path).etag)
    s.world.tick()


def draft_request(s):
    source = s.asset("合成核准知識").asset_id
    s.service("M13", "knowledge_base").approve(s.world.tenant_id, "kb-dev20", source)
    return {"knowledge_version": "kb-dev20", "approved_source_refs": [source], "intent": "approved_report_explanation",
            "requested_tone": "professional", "model_policy_version": "policy-v1"}


def test_g1_supervisor_reads_cost_evidence_over_http(scenario):
    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "contract", service_origin="contract_service",
                        contract_id=profile["contract_id"]).body["id"]
    answer = s.call(SUPERVISOR, "GET", f"/service-cases/{case_id}/costs", expect=ANY)
    scopes = staff_context(s.client.app.state.runtime, SUPERVISOR).scopes
    print("G1", answer.status, answer.body, registered("get_service_costs"), "scopes", set(scopes))
    assert answer.status == 200


def test_g2_staff_book_the_annual_review_over_http(annual):
    s = annual.s
    s.service("M13", "service").review_availability = None  # What the composed registration supplies by default.
    result = annual.act("update_annual_review", etag=detail(s, annual.case_id).etag, action="scheduled",
                        appointment_at=iso(annual.now + timedelta(days=1)))
    published = operations(s) & {"get_annual_review", "update_annual_review"}
    print("G2 published", sorted(published), "schedule", result.status)
    assert len(published) == 2 and result.status == 200


def test_g3_replacement_adviser_keeps_the_original_appointment(annual):
    s, slot = annual.s, annual.now + timedelta(days=1)
    annual.book("scheduled", slot)
    qualify(s, ANALYST, until=annual.now)
    qualify(s, "analyst-2", until=slot + timedelta(days=1))
    assign(s, annual.case_id, "analyst-2", "qualification_lapsed")
    s.service("M13", "service").review_availability.slots.add((s.world.tenant_id, annual.case_id, s.actor("analyst-2"), slot))
    kept = annual.act("update_annual_review", etag=detail(s, annual.case_id).etag, action="rescheduled",
                      appointment_at=iso(slot), reason="原顧問資格失效")
    annual.move_to(slot)
    work = s.call("analyst-2", "POST", f"/service-cases/{annual.case_id}/fulfillments", completion(slot),
                  etag=detail(s, annual.case_id).etag, expect=ANY)
    print("G3 same slot", kept.status, kept.body.get("code"), "work", work.status, work.body.get("code"))
    assert work.status == 201


def test_g4_reason_for_changing_the_handler_can_be_read_back(scenario):
    s, profile = scenario
    case_id, reason = complain(s, profile)["id"], "conflict_of_interest_declared"
    handoff(s, case_id, detail(s, case_id).etag, "compliance", s.asset("合成申訴證據").asset_id, target=s.actor(REVIEWER))
    assign(s, case_id, SUPERVISOR, reason)
    print("G4 stored", reason in str(m13(s)), "readable", reason in staff_view(s, case_id))
    assert reason in staff_view(s, case_id)


def test_g5_correction_keeps_the_version_the_customer_received(scenario):
    s, profile = scenario
    old = publish_research(s)
    case_id = complain(s, profile, publication_id=old["publication_id"])["id"]
    new = publish_research(s, instrument="2317", title="合成更正研究")
    path = f"/publications/{old['publication_id']}"
    s.call("analyst-reviewer", "POST", path + "/correction-links", {
        "replacement_publication_id": new["publication_id"], "replacement_report_version_id": new["report_version_id"],
        "reason_code": "synthetic_correction"}, etag=s.call("analyst", "GET", path).etag)
    s.world.tick()
    linked = detail(s, case_id).body["linked_publication_id"]
    print("G5 linked to replacement", linked == new["publication_id"], "original readable", old["publication_id"] in staff_view(s, case_id))
    assert old["publication_id"] in staff_view(s, case_id)


def test_g6_withdrawal_and_its_reason_are_shown_on_the_case(scenario):
    s, profile = scenario
    old = publish_research(s)
    case_id = open_case(s, profile["customer_id"], "contract", contract_id=profile["contract_id"],
                        publication_id=old["publication_id"]).body["id"]
    withdraw(s, old["publication_id"])
    view = staff_view(s, case_id)
    shown = "withdrawn" in view or "source_data_error" in view
    print("G6 withdrawal shown", shown)
    assert shown


def test_g6_reply_cannot_cite_withdrawn_research(scenario):
    s, profile = scenario
    old = publish_research(s)
    case_id = open_case(s, profile["customer_id"], "contract", contract_id=profile["contract_id"],
                        publication_id=old["publication_id"]).body["id"]
    withdraw(s, old["publication_id"])
    draft = s.call(AGENT, "POST", f"/service-cases/{case_id}/response-drafts", draft_request(s), etag=detail(s, case_id).etag)
    common = {"draft_content_sha256": sha256(draft.body["text"].encode()).hexdigest(), "approval_mode": "human_reviewed",
              "template_version": "manual", "publication_reference_ids": [old["publication_id"]],
              "valid_until": iso(s.now + timedelta(days=1))}
    approved = s.call("service-agent-2", "POST", f"/service-response-drafts/{draft.body['id']}/approval", {
        **common, "decision": "approve", "policy_version": "p1", "reason_code": "checked"}, etag=draft.etag, expect=ANY)
    binding = str(uuid4())
    s.service("M13", "channel_bindings").add(s.world.tenant_id, binding, profile["customer_id"], "email")
    sent = s.call(AGENT, "POST", f"/service-cases/{case_id}/responses", {
        **common, "draft_id": draft.body["id"], "approval_id": approved.body.get("id"), "channel_binding_id": binding,
        "channel": "email"}, etag=detail(s, case_id).etag, expect=ANY)
    print("G6 approval", approved.status, "send", sent.status)
    assert sent.status in (409, 422)


def test_g7_published_research_can_be_explained_in_writing(scenario):
    s, profile = scenario
    research = publish_research(s)
    case_id = open_case(s, profile["customer_id"], "research_question", persona=MEMBER, contract_id=profile["contract_id"],
                        publication_id=research["publication_id"]).body["id"]
    to_adviser(s, case_id)
    path, body = f"/service-cases/{case_id}/response-drafts", draft_request(s)
    by_adviser = s.call(ANALYST, "POST", path, body, etag=detail(s, case_id).etag, expect=ANY)
    by_agent = s.call(AGENT, "POST", path, body, etag=detail(s, case_id).etag, expect=ANY)
    print("G7 adviser", by_adviser.status, "agent", by_agent.status, by_agent.body["state"], by_agent.body["text"])
    assert by_adviser.status == 202 or by_agent.body["state"] == "drafted"


def test_g8_duplicate_case_points_to_the_first_one(scenario):
    s, profile = scenario
    first = open_case(s, profile["customer_id"], "contract", persona=MEMBER, contract_id=profile["contract_id"]).body
    second = open_case(s, profile["customer_id"], "contract", contract_id=profile["contract_id"], intake_channel="phone").body
    linked = first["id"] in staff_view(s, second["id"])
    print("G8 second case", second["state"], "points to first", linked)
    assert linked


@pytest.mark.parametrize("part", ["statement", "resolution"])
def test_g9_original_statement_and_first_resolution_can_be_read_back(scenario, part):
    s, profile = scenario
    if part == "statement":
        case_id, expected = complain(s, profile)["id"], "合成客服來源摘要"
    else:
        opened, _proof = repaired_login(s, profile)
        case_id, expected = opened["id"], "合成處置結果已告知客戶"
        s.call(MEMBER, "POST", f"/service-cases/{case_id}/reopen", {"reason_code": "same_problem"}, etag=detail(s, case_id).etag)
    print("G9", part, "stored", expected in str(m13(s)), "readable", expected in staff_view(s, case_id))
    assert expected in staff_view(s, case_id)


def test_g10_agent_records_time_spent_on_an_administrative_case(scenario):
    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "billing", contract_id=profile["contract_id"]).body["id"]
    answer = s.call(AGENT, "POST", f"/service-cases/{case_id}/fulfillments", {
        "occurred_at": iso(current_time()), "minutes_spent": 12, "outcome": "request_addressed",
        "outcome_summary": "合成帳務處理"}, etag=detail(s, case_id).etag, expect=ANY)
    print("G10", answer.status, answer.body.get("code"))
    assert answer.status == 201


def test_g11_confirmed_refund_reaches_the_case_without_manual_wiring(scenario):
    s, profile = scenario
    case_id = complain(s, profile, payment_id=profile["payment_id"])["id"]
    handoff(s, case_id, detail(s, case_id).etag, "compliance", s.asset("合成申訴證據").asset_id, target=s.actor(REVIEWER))
    refund_id, _count = refund_in_doubt(s, profile, case_id)
    callback, _receipt = confirmed_callback(s, refund_id, "36000.00")
    assert send_callback(s, callback)["status"] == "accepted"
    for _ in range(12):
        s.world.tick()
    linked = detail(s, case_id).body["linked_refund_id"]
    print("G11 finance", s.call(AGENT, "GET", f"/finance/refunds/{refund_id}").body["state"], "case", linked,
          [row["error"] for row in s.world.failures])
    assert linked == refund_id


def test_g12_a_confirmed_payment_query_can_be_closed_without_a_refund(scenario):
    s, profile = scenario  # The original payment is already confirmed as paid.
    case_id = open_case(s, profile["customer_id"], "billing", contract_id=profile["contract_id"],
                        payment_id=profile["payment_id"]).body["id"]
    handoff(s, case_id, detail(s, case_id).etag, "finance", s.asset("合成扣款畫面").asset_id)
    proof = delivery_receipt(s, send_reply(s, case_id, "billing_explanation"))
    answer = s.call(AGENT, "POST", f"/service-cases/{case_id}/resolution", closing(proof), etag=detail(s, case_id).etag, expect=ANY)
    print("G12", answer.status, answer.body.get("code"))
    assert answer.status == 200


@pytest.mark.parametrize("attempt", ["assignment", "escalations", "create", "refund_approval"])
def test_g13_role_refusals_are_audited(scenario, attempt):
    s, profile = scenario
    opened = open_case(s, profile["customer_id"], "billing")
    path, evidence, etag = f"/service-cases/{opened.body['id']}", s.asset("合成交接").asset_id, opened.etag
    module, persona, route, body = {
        "assignment": ("M13", AGENT, path + "/assignment", {"assignee_id": s.actor(AGENT), "reason_code": "self"}),
        "escalations": ("M13", "sales", path + "/escalations", {
            "target_queue": "finance", "reason_code": "x", "due_at": iso(s.now), "minimum_necessary_context_asset_id": evidence}),
        "create": ("M13", "sales", "/service-cases", {
            "intake_channel": "web", "category": "other", "subject": "x", "description": "x", "priority": "normal"}),
        "refund_approval": ("M14", AGENT, None, {"decision": "approve", "reason_code": "x", "evidence_asset_ids": [evidence]}),
    }[attempt]
    if route is None:
        request = refund_body(s, profile, "100.00", unearned="100.00")
        request["preview_sha256"] = s.call(AGENT, "POST", "/finance/refunds/preview", request).body["preview_sha256"]
        refund = s.call(AGENT, "POST", "/finance/refunds", request)
        route, etag = f"/finance/refunds/{refund.body['id']}/approval", refund.etag
    repository = s.world.modules[module].repository
    before = len(repository.snapshot().audit_events)
    answer = s.call(persona, "POST", route, body, etag=etag, expect=(403,))
    added = repository.snapshot().audit_events[before:]
    print("G13", attempt, answer.status, "audits", len(added))
    assert [row.actor_id for row in added] == [s.actor(persona)]


def test_g14_case_shows_the_contract_ended(scenario):
    s, profile = scenario
    case_id, path = complain(s, profile)["id"], f"/contracts/{profile['contract_id']}"
    s.call("contract-operator", "POST", path + "/termination", {
        "requested_at": iso(s.now), "effective_at": iso(s.now), "reason_code": "complaint_termination",
        "customer_request_evidence_id": s.asset("合成終止聲明").asset_id, "refund_evaluation_required": True,
    }, etag=s.call("contract-operator", "GET", path).etag)
    s.world.tick()
    denied, shown = s.call(AGENT, "GET", path, expect=ANY), "terminated" in staff_view(s, case_id)
    print("G14 contract read by agent", denied.status, "shown on case", shown)
    assert shown


def test_g15_attendance_is_recorded(scenario):
    s, _profile = scenario
    schemas = yaml.safe_load((ROOT / "api/openapi.yaml").read_text())["components"]["schemas"]
    fields = sorted(f"{name}.{field}" for name, schema in schemas.items() for field in schema.get("properties", {}) if "attend" in field)
    commands = sorted(name for name in operations(s) if "attend" in name)
    print("G15 fields", fields, "operations", commands)
    assert fields or commands


def test_g15_an_invitation_is_not_attendance(scenario):
    s, profile = scenario
    consent = _consent(s, profile["customer_id"], "marketing", "synthetic activity follow-up")
    answer = s.call(AGENT, "POST", "/service-cases", {
        "customer_id": profile["customer_id"], "intake_channel": "web", "category": "other",
        "service_origin": "consented_event_followup", "contact_consent_id": consent, "subject": "合成活動後聯絡",
        "original_content_asset_id": s.asset("合成邀請名單，未簽到").asset_id, "description": "只有邀請紀錄", "priority": "normal",
    }, expect=ANY)
    print("G15 invitation only", answer.status)
    assert answer.status in (409, 422)


def test_g16_budget_estimate_and_actual_are_kept_apart(scenario):
    s, profile = scenario
    opened, row = attended_service(s, profile, publish_research(s)["publication_id"])
    activity_costs(s, row, amount=None, complete=False)
    unsettled = costs(s, opened["id"])
    print("G16", unsettled["status"], sorted(unsettled))
    # Field names are illustrative; the contract owner decides them.
    assert unsettled["status"] == "estimated" and {"budget", "estimate"} <= set(unsettled)


def test_g17_new_advice_request_links_the_case_to_its_research(scenario):
    s, profile = scenario
    opened = open_case(s, profile["customer_id"], "research_question", service_origin="contract_service",
                       contract_id=profile["contract_id"]).body
    to_adviser(s, opened["id"])
    research = publish_research(s)
    s.call(ANALYST, "POST", f"/service-cases/{opened['id']}/fulfillments", explained(research["publication_id"]),
           etag=detail(s, opened["id"]).etag)
    view, linked = staff_view(s, opened["id"]), detail(s, opened["id"]).body["linked_publication_id"]
    print("G17", {key: research[key] in view for key in ("review_case_id", "publication_id")}, "case link", linked)
    assert research["review_case_id"] in view and linked == research["publication_id"]


def test_g18_reopen_rate_is_measured():
    named = [row for row in map(str, DEFINITIONS) if "重開" in row or "reopen" in row]
    print("G18 definitions", len(DEFINITIONS), "about reopening", len(named))
    assert named
```
