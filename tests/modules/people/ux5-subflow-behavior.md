# UX5-PEOPLE-DEV-12 人員資格與存取五條子流程的行為對照

**開發證據**　本卡只補後端行為測試並列出缺口，沒有修改產品程式。接回母卡 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 第 4 節的 UC-19-A、UC-19-B、UC-19-C、UC-21-A、UC-21-B（W01 至 W04）。畫面驗收、外部撤權、整體 UAT 與母卡驗收仍留在 UX5-PEOPLE，母卡 ledger 的 `NOT_RUN_AT_ACCEPTANCE_SHA` 不因本卡改變。

- 分支 `claude2/ux5-people-dev-12`，基準 `origin/dev` `15bf3d69`，已含 PEOPLE-DEV-11 合併版 `6449b1bd`。
- 變更只有[新增測試](test_ux5_subflow_behavior.py)與本檔。
- 測試沿用既有 `people`、`scoped` 裝置，經 `TestClient(create_app(runtime))` 的正式路由操作，儲存為合成 SQLite，M07 為記憶體儲存與假簽署 provider。會調整的只有時鐘、合成憑證登錄與裝置內的合成授權政策，沒有直接改寫人員或報告狀態。
- 訓練週期、時數、資格對照、申報期限與職責互斥表都等待公司核定，測試中的日期只是合成值。

## 逐步對照

來源縮寫，後接省略 `test_` 的函式名稱：

- V4 [qa/test_ux_v4_people.py](../../../qa/test_ux_v4_people.py)
- EA [test_ux5_effective_authority.py](test_ux5_effective_authority.py)
- SA [test_ux5_scoped_access.py](test_ux5_scoped_access.py)
- SQ [test_ux5_signing_qualification.py](test_ux5_signing_qualification.py)
- PG [test_ux5_postgres_recovery.py](test_ux5_postgres_recovery.py)
- PC [test_ux5_postgres_composition.py](test_ux5_postgres_composition.py)
- **新** [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)

G 編號見下節「缺口」。

### UC-19-A 到職、異動、資格失效與代理

| 步驟／例外 | 狀態 | 測試或缺口 |
| --- | --- | --- |
| 1 建立職務範圍並引用證據 | 既有 | V4 `staff_lifecycle_maker_checker_access_review_and_evidence_are_traceable` |
| 2 核對證據，不合格操作保持停用 | 既有 | V4 `m07_baseline_role_needs_all_three_approved_people_records` |
| 3 失效時由合格代理接手 | 既有＋新增 | 代理範圍與期限：EA `delegation_cannot_authorize_a_different_report_or_longer_period`。到期後改派並完成簽署：**新** `expired_assignee_is_replaced_only_by_a_qualified_unconflicted_person` |
| 4 到期即限制職務 | 既有，部分缺口 | EA `existing_identity_loses_only_the_affected_role_at_expiry`。異動不通知其他模組：G12 |
| E01 證明未核實或退回 | 既有 | SQ `unverified_returned_and_expired_require_new_evidence` |
| E01 證明已核准但未生效 | 新增 | **新** `approved_credential_counts_only_from_its_effective_time` |
| E02 代理有資格缺口或衝突 | 新增 | **新** `expired_assignee_is_replaced_only_by_a_qualified_unconflicted_person`，兩種缺陷各一例，拒絕時工作與歷史不變 |

### UC-19-B 訓練、補證與職務缺口

| 步驟／例外 | 狀態 | 測試或缺口 |
| --- | --- | --- |
| 1 依矩陣產生必要課程、有效證明抵用 | 缺口 | G1 |
| 2 員工提交完成證明 | 缺口 | G1，目前只能由人資代為提出 |
| 3 核實後結清該缺口 | 既有＋新增 | V4 `m07_baseline_role_needs_all_three_approved_people_records`，**新** `resubmitted_training_closes_only_the_training_gap` |
| 4 不解除其他資格或衝突限制 | 新增 | **新** `resubmitted_training_closes_only_the_training_gap`，分別留下憑證、定期複核、利益衝突三種限制 |
| E01 退回補證並保留原提交 | 新增，部分缺口 | 同上，原件內容、決定與兩筆不可改回執逐欄相同，已退回者不可改判。逐項標示缺少姓名、時數或期間：G2 |
| E02 訓練到期 | 既有 | V4 `eligibility_expires_between_real_signature_request_and_callback`，EA `existing_identity_loses_only_the_affected_role_at_expiry` |
| E02 無可用課程的排程 | 缺口 | G1 |

### UC-19-C 個人交易、利益衝突與迴避

| 步驟／例外 | 狀態 | 測試或缺口 |
| --- | --- | --- |
| 1 申報交易或利益，可申報無交易 | 既有＋新增 | V4 `trade_conflict_recusal_and_reassignment_change_actual_signer`，**新** `corrected_declaration_keeps_the_returned_original_and_its_restriction`（交易案例的補正為無交易） |
| 2 比對標的與研究 | 既有 | V4 同上，SQ `conflict_recusal_and_reassignment_never_lend_a_signature` |
| 3 核定並限制簽署 | 既有＋新增，部分缺口 | 限制與異人解除：SQ 同上。涉利人不得自行核定或解除：**新** `corrected_declaration_keeps_the_returned_original_and_its_restriction`、`conflicted_compliance_supervisor_cannot_release_their_own_restriction`。處置種類：G4。解除順序：G5 |
| 4 改派合格且無衝突者 | 既有 | V4 同上，PG `restart_judges_expiry_reassignment_recusal_conflict_and_departure_now`（不得改回迴避人） |
| E01 退回補正，保留原時間與決定 | 新增，部分缺口 | **新** `corrected_declaration_keeps_the_returned_original_and_its_restriction`，補正漏列原標的也不解除原限制。補正與原件的關聯、逾期標示：G3 |
| E02 無合格替代人 | 新增，部分缺口 | **新** `expired_assignee_is_replaced_only_by_a_qualified_unconflicted_person`，待辦保留且可選人為空。主管看不到承辦人受阻的原因：G6 |

### UC-21-A 授權與定期複核

| 步驟／例外 | 狀態 | 測試或缺口 |
| --- | --- | --- |
| 1 角色、範圍、目的與期限 | 既有 | SA `exact_grant_independent_decision_receipts_and_expiry`、`unconfigured_or_mixed_scope_is_closed_without_writes` |
| 2 本人不得自核 | 既有 | SA `exact_grant_independent_decision_receipts_and_expiry`（提出人）、`approval_cannot_start_at_expiry_or_by_the_beneficiary`（受益人） |
| 2 角色互斥檢查 | 缺口 | G7 |
| 3 申請、核准、生效與到期分開 | 既有＋新增 | SA `exact_grant_independent_decision_receipts_and_expiry`。先核准、後生效、再到期：**新** `requested_approved_effective_and_expired_access_are_distinct` |
| 4 定期複核與撤回多餘權限 | 既有＋新增，部分缺口 | 逾期即停：V4 `periodic_review_expiry_cas_and_idempotent_replies`。複核退回、縮減後重新核准：**新** `returned_periodic_review_expires_until_access_is_narrowed`。單筆撤回：G8。非簽署職權不受複核期限約束：G9 |
| 跨租戶 | 既有 | SA `exact_grant_independent_decision_receipts_and_expiry`（核准），PC `cross_tenant_denied_and_revocation_persists_across_restart`（讀取、申請、核准） |
| E01 範圍過大或資格未有效 | 既有＋新增 | SA `unconfigured_or_mixed_scope_is_closed_without_writes`，**新** `returned_periodic_review_expires_until_access_is_narrowed` |
| E02 外部套用不一致 | 不在本卡 | 外部系統未連接，留在 UX5-PEOPLE 與 S21.2 |

### UC-21-B 離職撤權與交接

| 步驟／例外 | 狀態 | 測試或缺口 |
| --- | --- | --- |
| 1 失效時點 | 既有，部分缺口 | EA `departure_precedes_handover_and_successor_uses_own_credential`。停職、系統清單與未完成交接清單：G10 |
| 2 舊會話讀寫遭拒 | 既有＋新增 | EA 同上、`departing_supervisor_cannot_keep_using_a_resolved_principal`、`departure_while_waiting_for_command_receipt`。簽署途中離職的回呼與 M07 報告讀取：**新** `departure_during_signing_hands_over_open_work_and_keeps_signed_history` |
| 3 合格人接手，原簽署歷史不變 | 既有＋新增 | 尚未送簽的交接：EA `departure_precedes_handover_and_successor_uses_own_credential`。已簽報告不變、送簽中的工作交接並由接手人簽署完成、異租戶不得改派：**新** `departure_during_signing_hands_over_open_work_and_keeps_signed_history`。沒有回呼時無法交接：G11 |
| 4 外部系統撤權結果、E01 | 不在本卡 | 外部撤權未連接，留在 UX5-PEOPLE 與 S21.2 |
| E02 沒有合格接手人 | 新增，部分缺口 | 與 UC-19-C E02 相同的改派路徑：**新** `expired_assignee_is_replaced_only_by_a_qualified_unconflicted_person`。受阻原因：G6 |

## 缺口

以下行為均以文末腳本在本分支實際重現，沒有寫成略過或預期失敗的測試。G5、G6、G11 建議優先判斷，屬現有流程中的行為問題。其餘多為尚未建立的能力，部分須先有核定政策。本卡不改產品，由 Supervisor 依母卡另行安排。

| 編號 | 預期（母卡第 4 節） | 實際 |
| --- | --- | --- |
| G1 | 依訓練矩陣指派課程，員工提交完成證明，無課程時顯示排程問題 | 沒有指派或課程資料。本人提交 `training` 得 403 `PEOPLE_CHANGE_DENIED`。必修課程固定在 `policy.REQUIRED_COURSES`。矩陣待核定 |
| G2 | 退回時指出缺少姓名、時數或期間 | `training` 只接受 `course_code`、`valid_until`，帶入時數或完成日得 422。缺項只能寫在退回理由。時數標準待核定 |
| G3 | 補正連回原申報，並標示逾期 | 指定原件的欄位得 422，兩份申報只能靠人員與時間推斷。申報 2020-01 期間得 201，沒有逾期標示。申報期限待核定 |
| G4 | 核定揭露、限制、迴避或調查 | 決定只有核准與退回，其他值得 422 |
| G5 | 申報先補正、核定，再決定是否解除限制 | 原申報仍為 `requested` 時，核准 `clear_conflict` 就會解除限制，原申報停在待核。`_validate_approval` 只核對同一人與申報種類，未核對原申報狀態 |
| G6 | 主管看到待辦因衝突或離職受阻 | 承辦人看到 `PEOPLE_INSTRUMENT_CONFLICT`，主管看到的 `signing_block` 是主管自己的 `PEOPLE_ROLE_OUT_OF_SCOPE`，沒有承辦人的受阻原因 |
| G7 | 檢查職責衝突 | 同一人可核准為 `analyst`、`analyst_reviewer`、`analyst_signer`，沒有衝突提示。互斥表待核定 |
| G8 | 只撤回多餘的一筆權限 | `revoke` 只收 `role`，會撤掉該角色全部授權，保留的範圍須重新申請與核准 |
| G9 | 定期複核到期後，權限須重新確認 | 複核期限只約束簽署職務，其他限時授權在複核逾期後仍有效至本身期限 |
| G10 | 支援停職，並列出需撤系統與未完成交接 | `suspension` 得 422，`departure` 不接受系統清單，也沒有依人員彙整的未完工作 |
| G11 | 離職者未完工作可以交接 | 送簽後離職且 provider 一直沒有回呼時，簽署會話過期後待辦仍為 `signature_pending`，改派得 409 `PEOPLE_WORK_CLOSED`。有回呼時會退回可簽並可交接，已由新增測試涵蓋。此項跨 M07 |
| G12 | 資格與任職變化通知權限及相關模組 | 核准離職後，平台 outbox 新增 0 筆。各模組須在操作當下查詢，沒有主動通知 |

### 最小重現

在工作樹根目錄把下列區塊存成檔案，以 `PYTHONPATH=.:apps/api/src python3 <檔案>` 執行。每行印出缺口編號與實際結果。

```python
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_people import *
from tests.modules.people.test_ux5_effective_authority import PROXY, SUPERVISOR, at, qualified_proxy, scope
from tests.modules.people.test_ux5_scoped_access import POLICY, SUBJECT, active, approve, command


def fresh():
    runtime = PlatformRuntime.bootstrap(authenticator=OtherTenant())
    return runtime, Seeder(TestClient(create_app(runtime)), existing_world(runtime))


def ask(kind, details, maker=HR):
    result = propose(s, kind, details, maker=maker, expected=(201, 403, 422))
    return result.status, result.body.get("code", result.body.get("state"))


r, s = fresh()
training = {"course_code": "analyst_report", "valid_until": iso(s.now + timedelta(days=5))}
trade = {"period": "2020-01", "instruments": []}
print("G1", ask("training", training, SIGNER))
print("G2", ask("training", {**training, "hours": 3, "completed_on": "2026-12-01"}))
print("G3", ask("trade_declaration", {**trade, "corrects_id": str(uuid4())}, SIGNER), ask("trade_declaration", trade, SIGNER))
row = propose(s, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
print("G4", decide(s, row, reviewer="compliance-supervisor", outcome="restrict", expect=(422,)).body["code"])
print("G8", ask("revoke", {"role": "analyst_signer", "resource_id": str(uuid4())}))
print("G10", ask("suspension", {}), ask("departure", {"systems": ["crm"]}))
approved(s, "transfer", {"roles": ["analyst", "analyst_reviewer", "analyst_signer"]})
print("G7", staff(s).body["staff"]["roles"])

r, s = fresh()
version, content, etag = frozen_report(s)
signing_ready(s, content["credential_id"])
change_work(s, SUPERVISOR, version, 1, "assign", SIGNER)
row = propose(s, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
print("G6", work(s, SIGNER, version)["signing_block"], work(s, SUPERVISOR, version)["signing_block"])
approved(s, "clear_conflict", {"disclosure_id": row.body["id"]}, maker="compliance-reviewer", reviewer="compliance-supervisor")
print("G5", next(x["state"] for x in staff(s).body["history"] if x["id"] == row.body["id"]), work(s, SIGNER, version)["signing_block"])
request_signature(s, version, content, etag)
before = len(r.store.outbox(UUID(s.world.tenant_id)))
approved(s, "departure", {})
print("G12", len(r.store.outbox(UUID(s.world.tenant_id))) - before)
approved(s, "grant", scope(version, s.now + timedelta(days=20)), subject=PROXY)
qualified_proxy(s)
session, = s.world.modules["M07"].repository.snapshot().signature_requests.values()
at(r, s, session.expires_at + timedelta(minutes=1))
print("G11", work(s, SUPERVISOR, version)["state"], change_work(s, SUPERVISOR, version, 2, "assign", PROXY, expected=(409,)).body["code"])

r, s = fresh()
r.people.clock = lambda: s.now
r.people.access_policies = {s.world.tenant_id: POLICY}
grant = approve(s, command(s))
approved(s, "review", {"review_due_at": iso(s.now + timedelta(minutes=1))}, subject=SUBJECT)
r.people.clock = lambda: s.now + timedelta(minutes=2)
print("G9", active(s) == [grant["id"]])
```

## 驗證結果

測試版本為 `355bd1861921b40798a9d163b272bcd72ea0cf61`，其後只加入本檔。環境為 Python 3.12.3、pytest 9.2.0。完整候選 SHA 見本卡 handoff 與 PR head，同版 CI 與獨立審查結果由該候選另行記錄。

| 命令 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs tests/modules/people qa/test_ux_v4_people.py`，含新增 12 例與 PostgreSQL 案例 | 160／0／0，1099 秒 | 0 |
| 上節重現腳本，由本檔擷取後執行 | 12 項結果如缺口表 | 0 |
| `python scripts/validate_docs.py`、`python scripts/check_public_repository.py` | 通過 | 0 |

另在暫存副本逐次改壞 `modules/people/service.py` 的一條規則，只跑對應的新增案例，確認案例能攔下錯誤。產品檔未變更。

| 改壞的規則 | 失敗的新增案例 |
| --- | --- |
| 退回的申報不再限制簽署 | `corrected_declaration_…` 2 例 |
| 異動對象可核定自己的案件 | `conflicted_compliance_supervisor_…` |
| 核准後不等生效時間 | `approved_credential_…`、`requested_approved_effective_…` |
| 退回視同核准 | `resubmitted_training_…` 2 例、`returned_periodic_review_…` |
| 指派不檢查資格與衝突 | `expired_assignee_…` 2 例 |
| 訓練核准同時延長定期複核 | `resubmitted_training_…` 1 例 |
| 離職後仍視為在職 | `departure_during_signing_…` |
