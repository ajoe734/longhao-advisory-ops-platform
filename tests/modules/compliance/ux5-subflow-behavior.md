# UX5-COMPLIANCE-DEV-17　UC-18-A、B、C 子流程逐案行為驗證

接回 [UX5-COMPLIANCE 工作包](../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md)第 4 節的 UC-18-A、B、C，對應 W01 至 W04。規格另據 [UC_18.txt](../../../docs/ux-v5/text/UC_18.txt)。原卡 UX5-COMPLIANCE 的狀態、候選與外部驗收不變。

> 本文是 DEV-17 當時的紀錄。G1 至 G11 的處理結果見[原卡驗收對照](ux5-compliance-acceptance.md)。

**九個案例都有實際測試，但對照規格仍有十一項產品缺口（G1 至 G11），不能視為九案全部驗收通過。** 建議先處理三項已會產生錯誤結果的缺口：

- G10：制度缺申報回執仍可核准，並立即生效。
- G9：影響評估漏列舊契約時，系統不提示也不阻擋。
- G5：撤回核准時，不會列出仍在通路上的使用位置。

本卡只新增測試與本文，未改產品程式、契約或 CI。

## 版本與執行結果

- 分支 `claude2/ux5-compliance-dev-17`，基底 `origin/dev@7f52a53d3e86917aae90d91aa07bfdd18d847d2f`，已含 `d450ff8262508ac62121b5b3d0d3453ad034a35f`。
- 測試實跑版 `dd5f473e232f1b55b4f7279f24bd3408ffd621aa`，其後只提交本文。候選完整 SHA 記於 PR head 與 handoff 的 `candidate_sha`。
- 環境為本 VM，Python 3.12.3、pytest 9.2.0、`pgserver` 內附的 PostgreSQL 16.2。全用合成資料，未啟動伺服器、瀏覽器或 Compose。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
# T：本卡新增案例
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance/test_ux5_subflow_behavior.py
# R：模組全套，含 T
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance
# Q：本文引用的既有 v4 案例
python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_compliance.py
# G：缺口重現，由本文末段取出，不屬於版本庫測試
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/compliance/ux5-subflow-behavior.md > /tmp/ux5_compliance_gaps.py
python3 -m pytest -q --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_compliance_gaps.py
```

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 說明 |
| --- | ---: | ---: | ---: | ---: | --- |
| 基底 R | 0 | 98 | 0 | 7 | 未加本卡案例 |
| T | 0 | 17 | 0 | 0 | 十個函式。A、B 七個各跑記憶體與 PostgreSQL，C 三個只跑記憶體 |
| R | 0 | 115 | 0 | 7 | 含 T 的 17 例，略過項與基底相同 |
| Q | 0 | 13 | 0 | 0 | 既有回歸 |
| G | 1 | 0 | 11 | 0 | G1 至 G10，共 11 例，全部在規格斷言處失敗 |

略過的 7 項是既有的 hosted 多連線 PostgreSQL 案例，**本機未驗**。本卡新增案例沒有 `skip` 或 `xfail`。同一候選的 hosted CI 與 Claude 獨審由候選流程記錄，本文不預填。

另以執行期替換產品函式的方式做了 10 種破壞，記憶體案例全部能偵測：略過素材或制度的異人檢查、略過複驗的異人檢查、取消偏離阻擋、略過止用完成檢查、待審制度提前適用、新版沿用舊核准、改寫舊版內容、每次查詢換新請求、結案時清除曝光紀錄、核准時改寫舊制度版。產品檔案沒有修改。

## 九案對照

測試名稱省去 `test_`，未註明檔案者都在 [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)。「已符合」只指所列行為。

| 案例 | 本卡測試 | 直接引用的既有測試 | 已符合 | 需修改 | 缺 |
| --- | --- | --- | --- | --- | --- |
| UX5-UC-18-A-N01 | `a_n01_only_the_approved_version_is_used_and_its_evidence_returns`、`a_n01_the_maker_cannot_approve_even_with_a_reviewing_role` | v4 `material_lifecycle_and_source_evidence` | 精確版本送審、異人核准、授權行銷取用並留證 | 無 | G1、G2 |
| UX5-UC-18-A-E01 | `a_e01_an_unsupported_claim_is_returned_and_only_a_new_version_can_pass` | 同上 | 退修後停用，新版重審，舊版與意見保留 | 無 | G1 |
| UX5-UC-18-A-E02 | `a_e02_another_channel_needs_its_own_version_and_approval` | 同上；`test_ux5_usage_review.py` `scope_deviation_keeps_the_use_as_a_case` | 通路改變須另立新版並重新核准 | 無 | G2，**到期部分未達成** |
| UX5-UC-18-B-N01 | `b_n01_matching_uses_keep_snapshot_source_and_cost_only` | `test_ux5_usage_review_http.py` `a_matched_use_keeps_the_published_shape_in_every_response` | 位置、快照、核准版本、來源碼與成本可追 | G11 | G3 |
| UX5-UC-18-B-E01 | `b_e01_a_rewritten_page_is_stopped_and_only_a_new_approval_goes_live` | 同檔 `new_use_stays_refused_after_a_takedown_and_history_is_unchanged`、`the_recorder_cannot_close_and_another_reviewer_can` | 止用、修訂重審、新版上線，原曝光紀錄不變 | G11 | 無 |
| UX5-UC-18-B-E02 | `b_e02_a_missing_takedown_receipt_keeps_the_review_unfinished` | `test_ux5_usage_review.py` `unknown_result_is_looked_up_by_the_original_request_only`、`each_channel_is_tracked_and_blocks_new_use_until_closed` | 偏離案件缺撤回回執時維持未完成，並查原請求 | G4、G5、G11 | G6 |
| UX5-UC-18-C-N01 | `c_n01_a_new_contract_version_applies_later_and_never_rewrites_history` | `test_ux5_policy_applicability.py` `applicable_policy_and_material_use_history` | 新版核准後才適用，舊使用仍引用原版 | G8 | G7 |
| UX5-UC-18-C-E01 | `c_e01_an_assessment_missing_old_contracts_is_returned_and_supplemented` | 同上（`return-v2-approve-v3`） | 覆核人可退回，補正後重核，兩版差異保留 | G9，**系統不會發現漏列** | 無 |
| UX5-UC-18-C-E02 | `c_e02_missing_training_or_approval_keeps_the_new_rules_unapplied` | v4 `policy_versions_and_fail_closed_service_gates` | 缺訓練附件不能送審；待審或退回時不適用 | G10，**缺回執仍會生效** | 無 |

v4 指 [qa/test_ux_v4_compliance.py](../../../qa/test_ux_v4_compliance.py)。DEV-6 至 DEV-13 的收據查原、讀取投影與草稿恢復不屬於九案行為，沒有重寫。

## 驗收項目與核對方式

| 驗收 | 核對內容 |
| --- | --- |
| 正式 HTTP 入口 | 狀態變更與讀回都經 `create_app` 掛載的 `/api/v1/compliance`。只有計數讀取 store 或資料表。替身為通路來源、附件與身分 |
| 狀態與版本 | 每個成功命令都核對版本恰好加一，並核對目標狀態、適用版次與歷史版本 |
| 原收據 | 後續版本產生後，以原鍵查得當時結果。偏離登錄尚無收據查詢規則，改以原鍵重送並確認零寫入 |
| 副作用次數 | 每個成功命令恰好增加一筆稽核、一筆收據和一則事件。例外是記憶體模式的四種偏離命令，因事件未登錄而沒有事件（G11）。被拒命令皆為零寫入，且除通路改變的核對外都不呼叫通路來源 |
| 無權限或職責衝突 | A：他人改稿、製作者自核、稽核代核。B：稽核登錄、業務止用、止用提出人自行結案。C：行銷提案、覆核員代核、提案人自核。拒絕後業務資料、收據與事件均未增加，由服務層判定的拒絕另留一筆拒絕稽核 |

PostgreSQL 案例使用全部正式 migration 與正式 repository，但事件登錄檔加入了提案事件，因此偏離部分屬於**預演**，不代表正式組裝可用。UC-18-C 本卡未在 PostgreSQL 執行；七個命令的保存由 `test_ux5_postgres_recovery.py` 驗證。

## 缺口

G1 至 G10 都以末段程式在實跑版重現。每例斷言規格預期，因此**目前全部失敗**，修好後應轉為通過。新欄位名稱只作示意，由契約負責人決定。

| 編號 | 分類 | 輸入 | 實際輸出 | 規格預期 | 涉及檔案 |
| --- | --- | --- | --- | --- | --- |
| G1（A-N01、E01） | 缺 | 送審時附上宣稱與研究來源 | 422 `COMPLIANCE_INVALID_REQUEST`。只有一個自由文字 `source_ref`，退回只能在理由中描述宣稱 | 宣稱、績效與研究引用可核對，退回指出具體宣稱 | `api/openapi.yaml` `ComplianceMaterialDraft`、`ComplianceMaterialDecision`；`apps/api/src/modules/compliance/service.py` `_revise`、`_decide`；`apps/admin/src/features/compliance/Materials.tsx` |
| G2（A-N01、E02） | 缺 | 送出有效期間；另把服務時鐘調到十年後登錄使用 | 有效期間 422。十年後仍回 201 | 期間隨版本核准，到期後不可使用，須另行申請延用 | 同上，加 `service.py` `_use`、`material_view`。期限數值待法遵核定 |
| G3（B-N01） | 缺 | 使用紀錄附講者、資格、活動時間與同意聯絡數 | 422 `COMPLIANCE_INVALID_REQUEST` | 活動證據與有效同意可查 | `api/openapi.yaml` `ComplianceMaterialUseRequest`；`service.py` `_use`、`_metrics`。同意名單與 UC-11 協調 |
| G4（B-E02） | 需修改 | 止用完成，但申報類型仍為 `TBD`，也沒有申報紀錄 | 結案 200，狀態 `closed` | 必要申報缺失時維持未完成 | `apps/api/src/modules/compliance/usage_review.py` `require_all_stopped`、`close_case`。何者須申報待法遵核定 |
| G5（B-E02） | 需修改 | 素材已在通路使用且相符，主管撤回核准 | 撤回 200，`deviations` 為空，沒有可止用的通路項目 | 逐通路列出待撤、已撤與未知 | `service.py` `_decide` 的撤回分支；`usage_review.py` `open_case` |
| G6（B-E02） | 缺 | 通路一直沒有回執，改送人工核驗附件或轉事故 | 附件 422，事故路徑 404。案件無法完成，也無法轉出 | 必要時人工核驗，證據不足轉 UC-21 | `usage_review.py` `VALIDATORS`、`record_lookup`；`apps/api/src/modules/compliance/http.py`。事故與 UX5-OPS 協調 |
| G7（C-N01 步驟 1） | 缺 | 制度提案附變更來源與「不適用」判斷 | 422 `COMPLIANCE_INVALID_REQUEST` | 來源可回溯，不適用也留下理由 | `api/openapi.yaml` `CompliancePolicyProposal`；`service.py` `_propose` |
| G8（C-N01 步驟 2） | 需修改 | 看板指定 `contract_supervisor` 負責契約，由該角色提案 | 403 `AUTHORIZATION_DENIED` | 各責任人填寫自己的影響項目 | `service.py` `POLICY_COMMANDS`；`apps/api/src/modules/compliance/policy.py` `DOCUMENTS`。角色範圍待權責核定 |
| G9（C-E01） | 需修改 | 舊契約 v1 已有使用紀錄，v2 的影響評估只寫「無」 | 核准 200，v1 變 `superseded`，v2 變 `approved`，沒有提示 | 顯示缺少過渡規則並退回補正 | `service.py` `_propose`、`_policy_decide`；`api/openapi.yaml` `CompliancePolicyProposal` |
| G10（C-E02） | 需修改 | 申報回執為空仍核准；另以同一附件充當制度文件、訓練證據與回執 | 前者 `approved` 並填入 `effective_at`。後者送審 201 | 標示待生效，前置齊全才生效；文件本身不能證明訓練完成 | `service.py` `_propose`、`_policy_decide`；`policy.py` `effective_references`；`CompliancePolicyVersion` 沒有待生效狀態或生效日。訓練完成來源與 UC-19 協調 |
| G11（B 全部） | 需修改 | 正式組裝在 PostgreSQL 登錄偏離；預設組裝登錄任何使用 | 前者 503 `COMPLIANCE_USAGE_REVIEW_PERSISTENCE_UNAVAILABLE`。後者一律 `content_unverified`，不會發現偏離 | 正式環境可發現並保存偏離 | `events/registry.json`、`apps/api/src/longhao_platform/app.py` 的來源組裝。接線見 [HTTP 契約](../../../database/proposals/ux-v5/compliance/usage-review-http-contract.md)第 6 節 |

G9 與 G10 影響的是合成制度的適用版本。對客顯示與服務啟用另由公司核定閘門控制，在這些情境仍維持 `TBD` 與關閉。

G11 是 DEV-16 已記錄的缺口，由既有測試重現：

```bash
python3 -m pytest -q -p no:cacheprovider tests/modules/compliance/test_ux5_usage_review_http.py \
  -k "postgres_refuses_deviations or without_a_host_source"
```

## 保留給原卡

公司核定、S18.1 至 S18.3 畫面與瀏覽器驗證、真實通路與申報回執、UC-18-C 案例的 PostgreSQL 執行，以及最終驗收均未由本卡完成。合併後由 Supervisor 依上表決定續派。

## 缺口重現程式

```python
from datetime import timedelta

from modules.compliance import service
from modules.compliance.policy import DOCUMENTS
from qa.test_ux_v4_compliance import REVIEWER, SUPERVISOR, asset, use, write
from tests.modules.compliance.test_ux5_policy_applicability import SCOPE, versions
from tests.modules.compliance.test_ux5_subflow_behavior import (
    CLOSE, PLACEMENT, RECHECK, REWRITTEN, TAKEDOWN, UNSUPPORTED, board_of, desk, enacted, judged, material,
    new_service_material, page, policy, propose, ruling, stopped, usage,
)


def test_g1_a_claim_carries_its_source_and_the_return_names_it(desk):
    claims = [{"text": "年化報酬 18%", "source_ref": None}]
    response = write(desk.client, "/materials", {**material(desk, UNSUPPORTED), "claims": claims})
    assert response.status_code == 201, response.text


def test_g2_an_expired_approval_no_longer_covers_a_use(desk, monkeypatch):
    period = {"valid_from": "2026-01-01T00:00:00Z", "valid_until": "2026-12-31T00:00:00Z"}
    declared = write(desk.client, "/materials", {**material(desk), **period})
    view = desk.approved()
    later = service.utc_now() + timedelta(days=3650)
    monkeypatch.setattr(service, "utc_now", lambda: later)
    used = write(desk.client, f"/materials/{view['id']}/uses", use(desk.client, view["versions"][0]), version=3)
    assert (declared.status_code, used.status_code) == (201, 409), (declared.text, used.json().get("uses"))


def test_g3_an_event_use_keeps_speakers_time_and_consent(desk):
    view = desk.approved()
    event = {"speakers": [{"name": "合成講者", "credential_ref": "synthetic"}], "held_at": "2026-12-01T06:00:00Z",
             "consented_contacts": 3}
    response = write(desk.client, f"/materials/{view['id']}/uses", {**use(desk.client, view["versions"][0]), **event}, version=3)
    assert response.status_code == 201, response.text


def stopped_case(desk):
    view = desk.approved()
    desk.publish(view, page(placement=PLACEMENT, content=REWRITTEN))
    view, _ = usage(desk, view, view["versions"][0], deviates=True)
    review = desk.review(view["id"])
    return view, desk.step(TAKEDOWN, review, SUPERVISOR)


def test_g4_a_missing_filing_keeps_the_review_unfinished(desk):
    _view, review = stopped_case(desk)
    desk.source.results[PLACEMENT] = stopped()
    review = desk.step(RECHECK, review, SUPERVISOR)
    assert review["policy_status"]["filing_type"] == "TBD"
    closed = desk.send(CLOSE, review["material_id"], desk.body(CLOSE, review), REVIEWER, review["version"])
    assert closed.status_code == 409, closed.json()["deviations"][0]["state"]


def test_g5_withdrawing_an_approval_lists_every_live_placement(desk):
    view = desk.approved()
    row = view["versions"][0]
    desk.publish(view, page(placement=PLACEMENT))
    view, _ = usage(desk, view, row)
    body = ruling(desk, row, "withdraw", "合成撤回", SUPERVISOR)
    assert write(desk.client, f"/materials/{view['id']}/decisions", body, SUPERVISOR, version=4).status_code == 200
    review = desk.review(view["id"])
    targets = [item["placement_ref"] for case in review["deviations"] for item in case["targets"]]
    assert targets == [PLACEMENT], review["deviations"]


def test_g6_a_channel_without_receipts_can_be_verified_by_hand_or_escalated(desk):
    _view, review = stopped_case(desk)
    review = desk.step(RECHECK, review, SUPERVISOR)
    assert review["deviations"][0]["targets"][0]["status"] == "unknown"
    proof = {"evidence_asset_id": asset(desk.client, "合成通路人工核驗", SUPERVISOR)["asset_id"]}
    checked = desk.send(RECHECK, review["material_id"], {**desk.body(RECHECK, review), **proof}, SUPERVISOR, review["version"])
    escalated = write(desk.client, f"/materials/{review['material_id']}/usage-review/incidents",
                      {"case_id": review["deviations"][0]["id"]}, SUPERVISOR, version=review["version"])
    assert checked.is_success or escalated.is_success, (checked.text, escalated.text)


def test_g7_the_change_records_its_source_and_a_not_applicable_reason(desk):
    body = {**policy(desk, "contract"), "change_source_ref": "synthetic-notice-1", "applies": False}
    response = write(desk.client, "/policies/versions", body, REVIEWER, version=1)
    assert response.status_code == 201, response.text


def test_g8_the_responsible_role_completes_its_own_document(desk):
    line = next(row for row in board_of(desk)["lines"] if row["document"] == "contract")
    assert line["responsible_role"] == "contract_supervisor"
    response = write(desk.client, "/policies/versions", policy(desk, "contract"), "contract-supervisor", version=1)
    assert response.status_code == 201, response.text


def test_g9_an_assessment_that_omits_the_old_contract_is_flagged(desk):
    board = enacted(desk, DOCUMENTS)
    view, row = new_service_material(desk)
    usage(desk, view, row)
    board, _ = propose(desk, board, policy(desk, "contract", "無"))
    body = ruling(desk, versions(board)[1], "approve", "合成核定", SUPERVISOR, service_scope=SCOPE, document="contract")
    response = write(desk.client, "/policies/decisions", body, SUPERVISOR, version=board["version"])
    assert response.status_code == 409, [row["state"] for row in versions(response.json())]


def test_g10_a_missing_filing_receipt_keeps_the_version_pending(desk):
    board, _ = propose(desk, board_of(desk), {**policy(desk, "contract"), "filing_receipt_asset_id": None})
    board = judged(desk, board, "contract", "approve")[0]
    [row] = versions(board)
    assert row["filing_receipt"] is None and row["effective_at"] is None, (row["state"], row["effective_at"])


def test_g10_the_document_itself_is_not_proof_of_training(desk):
    body = policy(desk, "contract")
    body["training_asset_id"] = body["filing_receipt_asset_id"] = body["document_asset_id"]
    response = write(desk.client, "/policies/versions", body, REVIEWER, version=1)
    assert response.status_code == 422, versions(response.json())[0]["state"]
```
