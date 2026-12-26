# UX5-PEOPLE-DEV-12 人員資格與存取五條子流程的行為對照

**開發證據**　本卡只補後端行為測試並列出缺口，沒有修改產品程式。接回母卡 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 第 4 節的 UC-19-A、UC-19-B、UC-19-C、UC-21-A、UC-21-B（W01 至 W04）。畫面驗收、外部撤權、整體 UAT 與母卡驗收仍留在 UX5-PEOPLE，母卡 ledger 的 `NOT_RUN_AT_ACCEPTANCE_SHA` 不因本卡改變。最新重跑、完整 UX4→UX5 差異表、S19.1–S19.3／S21.1 前端模式與 G6 三案例契約提案見 [ux5-people-acceptance.md](ux5-people-acceptance.md)。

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

**涵蓋範圍**　表中測試的「工作」「待辦」「改派」「接手」都只指 M07 報告簽署。People 的待辦只讀 `research.list_for_tenant`，資格到期也只限制 `analyst_signer`。客戶、服務案件與財會工作不在這些測試的涵蓋範圍，見 G14。

### UC-19-A 到職、異動、資格失效與代理

| 步驟／例外 | 狀態 | 測試或缺口 |
| --- | --- | --- |
| 1 建立職務範圍並引用證據 | 既有 | V4 `staff_lifecycle_maker_checker_access_review_and_evidence_are_traceable` |
| 2 核對證據，不合格操作保持停用 | 既有 | V4 `m07_baseline_role_needs_all_three_approved_people_records` |
| 3 失效時由合格代理接手 | 既有＋新增，部分缺口 | 代理範圍與期限：EA `delegation_cannot_authorize_a_different_report_or_longer_period`。到期後改派並完成簽署：**新** `expired_assignee_is_replaced_only_by_a_qualified_unconflicted_person`。只涵蓋研究簽署：G14 |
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
| 1 申報交易或利益，可申報無交易並確認適用範圍 | 既有＋新增，部分缺口 | V4 `trade_conflict_recusal_and_reassignment_change_actual_signer`，**新** `corrected_declaration_keeps_the_returned_original_and_its_restriction`（交易案例的補正為無交易）。無交易申報沒有適用範圍的確認：G3 |
| 2 審查人比對標的、時點與相關研究 | 既有，部分缺口 | 同標的即限制簽署：V4 同上，SQ `conflict_recusal_and_reassignment_never_lend_a_signature`。時點沒有比對，審查人也看不到命中的研究：G13 |
| 3 核定並限制簽署 | 既有＋新增，部分缺口 | 限制與異人解除：SQ 同上。涉利人不得自行核定或解除：**新** `corrected_declaration_keeps_the_returned_original_and_its_restriction`、`conflicted_compliance_supervisor_cannot_release_their_own_restriction`。處置種類：G4。解除順序：G5 已由 UX5-PEOPLE-DEV-14 修正（[test_ux5_remaining_gap_fix.py](test_ux5_remaining_gap_fix.py)、[ux5-remaining-gap-fix.md](ux5-remaining-gap-fix.md)） |
| 4 研究／服務主管改派合格且無衝突者，新證據另作複核 | 既有，部分缺口 | 研究簽署的改派：V4 同上，PG `restart_judges_expiry_reassignment_recusal_conflict_and_departure_now`（不得改回迴避人）。服務任務：G14。簽署後才出現的衝突沒有複核：G15 |
| E01 退回補正，保留原時間與決定 | 新增，部分缺口 | **新** `corrected_declaration_keeps_the_returned_original_and_its_restriction`，補正漏列原標的也不解除原限制。補正與原件的關聯、逾期標示、與來源比對矛盾：G3 |
| E02 無合格替代人 | 新增，部分缺口 | **新** `expired_assignee_is_replaced_only_by_a_qualified_unconflicted_person`，研究簽署待辦保留且可選人為空。主管看不到承辦人受阻的原因：G6。服務任務的受阻顯示：G14 |

### UC-21-A 授權與定期複核

| 步驟／例外 | 狀態 | 測試或缺口 |
| --- | --- | --- |
| 1 角色、範圍、目的與期限，引用任職及資格 | 既有，部分缺口 | SA `exact_grant_independent_decision_receipts_and_expiry`、`unconfigured_or_mixed_scope_is_closed_without_writes`。申請與核准不引用資格：G16 |
| 2 本人不得自核 | 既有 | SA `exact_grant_independent_decision_receipts_and_expiry`（提出人）、`approval_cannot_start_at_expiry_or_by_the_beneficiary`（受益人） |
| 2 角色互斥檢查 | 缺口 | G7 |
| 3 申請、核准、生效與到期分開 | 既有＋新增 | SA `exact_grant_independent_decision_receipts_and_expiry`。先核准、後生效、再到期：**新** `requested_approved_effective_and_expired_access_are_distinct` |
| 4 定期複核與撤回多餘權限 | 既有＋新增，部分缺口 | 逾期即停：V4 `periodic_review_expiry_cas_and_idempotent_replies`。複核退回、縮減後重新核准：**新** `returned_periodic_review_expires_until_access_is_narrowed`。單筆撤回：G8。非簽署職權複核到期停止：G9 已由 UX5-PEOPLE-DEV-13（`42c45f80`）修正（[test_ux5_recorded_gap_fix.py](test_ux5_recorded_gap_fix.py)、[ux5-recorded-gap-fix.md](ux5-recorded-gap-fix.md)） |
| 跨租戶 | 既有 | SA `exact_grant_independent_decision_receipts_and_expiry`（核准），PC `cross_tenant_denied_and_revocation_persists_across_restart`（讀取、申請、核准） |
| E01 範圍過大或資格未有效 | 既有＋新增，部分缺口 | 範圍過大：SA `unconfigured_or_mixed_scope_is_closed_without_writes`，**新** `returned_periodic_review_expires_until_access_is_narrowed`。核准時不列資格缺口：G16 |
| E02 外部套用不一致 | 不在本卡 | 外部系統未連接，留在 UX5-PEOPLE 與 S21.2 |

### UC-21-B 離職撤權與交接

| 步驟／例外 | 狀態 | 測試或缺口 |
| --- | --- | --- |
| 1 失效時點 | 既有，部分缺口 | EA `departure_precedes_handover_and_successor_uses_own_credential`。停職、系統清單與未完成交接清單：G10 |
| 2 舊會話讀寫遭拒 | 既有＋新增 | EA 同上、`departing_supervisor_cannot_keep_using_a_resolved_principal`、`departure_while_waiting_for_command_receipt`。簽署途中離職的回呼與 M07 報告讀取：**新** `departure_during_signing_hands_over_open_work_and_keeps_signed_history` |
| 3 未完客戶、研究、財會等工作交合格人，原簽署歷史不變 | 既有＋新增，部分缺口 | 只涵蓋研究簽署。尚未送簽的交接：EA `departure_precedes_handover_and_successor_uses_own_credential`。已簽報告不變、送簽中的工作交接並由接手人簽署完成、異租戶不得改派：**新** `departure_during_signing_hands_over_open_work_and_keeps_signed_history`。沒有回呼時無法交接：G11。客戶、服務及財會工作：G14 |
| 4 外部系統撤權結果、E01 | 不在本卡 | 外部撤權未連接，留在 UX5-PEOPLE 與 S21.2 |
| E02 沒有合格接手人 | 新增，部分缺口 | 研究簽署與 UC-19-C E02 為相同的改派路徑：**新** `expired_assignee_is_replaced_only_by_a_qualified_unconflicted_person`。受阻原因：G6。其他工作：G14 |

## 缺口

以下行為均以文末腳本實際重現（DEV-12 初始結果見當時版本，後續修正已就地標示於表格），只有引用程式符號或測試名稱之處為讀碼結果。缺口沒有寫成略過或預期失敗的測試。**G5**（UX5-PEOPLE-DEV-14）與 **G9**（UX5-PEOPLE-DEV-13，`42c45f80`）已於主線修正；剩餘優先判斷的現有流程問題為 G6、G11 與 G14 的「可改派給離職者」。其餘多為尚未建立的能力，部分須先有核定政策。本檔原卡 DEV-12 不改產品，後續修正由獨立 DEV 卡執行並接回母卡。

| 編號 | 預期（母卡第 4 節） | 實際 |
| --- | --- | --- |
| G1 | 依訓練矩陣指派課程，員工提交完成證明，無課程時顯示排程問題 | 沒有指派或課程資料。本人提交 `training` 得 403 `PEOPLE_CHANGE_DENIED`。必修課程固定在 `policy.REQUIRED_COURSES`。矩陣待核定 |
| G2 | 退回時指出缺少姓名、時數或期間 | `training` 只接受 `course_code`、`valid_until`，帶入時數或完成日得 422。缺項只能寫在退回理由。時數標準待核定 |
| G3 | 補正連回原申報，標示逾期及與來源的矛盾，無交易時確認適用範圍 | 申報只收月份與標的，沒有來源資料可比對。指定原件或確認範圍的欄位都得 422，兩份申報只能靠人員與時間推斷。申報 2020-01 期間得 201，沒有逾期標示。申報期限待核定 |
| G4 | 核定揭露、限制、迴避或調查 | 決定只有核准與退回，其他值得 422 |
| G5 | 申報先補正、核定，再決定是否解除限制 | **已由 UX5-PEOPLE-DEV-14 修正**。`_validate_approval` 與 `_signing_denial` 皆改由 `_disclosure_resolved` 檢查原申報核定或退回後之同類（交易申報含同期間）核准補正；未核定或未補正核定前核准 `clear_conflict` 回傳 `409 PEOPLE_DISCLOSURE_NOT_RESOLVED` 且維持 `PEOPLE_INSTRUMENT_CONFLICT`（詳見 [ux5-remaining-gap-fix.md](ux5-remaining-gap-fix.md) 與 [test_ux5_remaining_gap_fix.py](test_ux5_remaining_gap_fix.py)） |
| G6 | 主管看到待辦因衝突或離職受阻 | 承辦人看到 `PEOPLE_INSTRUMENT_CONFLICT`，主管看到的 `signing_block` 是主管自己的 `PEOPLE_ROLE_OUT_OF_SCOPE`，沒有承辦人的受阻原因 |
| G7 | 檢查職責衝突 | 同一人可核准為 `analyst`、`analyst_reviewer`、`analyst_signer`，沒有衝突提示。互斥表待核定 |
| G8 | 只撤回多餘的一筆權限 | `revoke` 只收 `role`，會撤掉該角色全部授權，保留的範圍須重新申請與核准 |
| G9 | 定期複核到期後，權限須重新確認 | **已由 UX5-PEOPLE-DEV-13（`42c45f80`）修正**。`StaffState.review_expired`、`effective_access` 與 `_can_delegate` 在複核到期後同步停止所有限時授權與代理，重現腳本輸出 `G9 False`（詳見 [ux5-recorded-gap-fix.md](ux5-recorded-gap-fix.md) 與 [test_ux5_recorded_gap_fix.py](test_ux5_recorded_gap_fix.py)） |
| G10 | 支援停職，並列出需撤系統與未完成交接 | `suspension` 得 422，`departure` 不接受系統清單，也沒有依人員彙整的未完工作 |
| G11 | 離職者未完工作可以交接 | 送簽後離職且 provider 一直沒有回呼時，簽署會話過期後待辦仍為 `signature_pending`，改派得 409 `PEOPLE_WORK_CLOSED`。有回呼時會退回可簽並可交接，已由新增測試涵蓋。此項跨 M07 |
| G12 | 資格與任職變化通知權限及相關模組 | 核准離職後，平台 outbox 新增 0 筆。各模組須在操作當下查詢，沒有主動通知 |
| G13 | 審查人比對標的、時點與相關研究，命中為待判斷 | (a) 簽署人申報 2016-01 的 `TWSE:2330` 交易後，`signing_block` 由空值變成 `PEOPLE_INSTRUMENT_CONFLICT`。`_signing_denial` 只比標的，不看 `period`。(b) `compliance-supervisor`、`compliance-reviewer` 讀待辦都得 403 `PEOPLE_WORK_DENIED`，人員歷史只有申報內容，沒有命中的研究。`compliance-supervisor` 讀報告版本也得 403，`compliance-reviewer` 須先知道版本編號才能讀取。時點規則待核定，本檔不定值 |
| G14 | 未完客戶、服務、財會工作交合格人，無合格人時顯示受阻 | 見下節「研究簽署以外的交接」 |
| G15 | 已作決定保存，新證據另作複核 | 簽署完成後核准同標的利益申報，報告仍為 `signed`，主管看到的待辦前後相同，outbox 新增 0 筆，沒有產生複核工作 |
| G16 | 申請引用任職及資格，資格未有效時列出缺口 | 對沒有任何資格紀錄的人申請 `analyst_signer`，核准得 200 `approved`，申請與核准回應都沒有資格缺口。實際簽署仍由資格檢查擋下 |

### 研究簽署以外的交接（G14）

People 沒有這些工作的彙整或交接入口，`service_cases`、`finance_control`、`ownership_pool` 也沒有引用 People 的任職狀態。離職者的舊會話仍會遭拒，缺的是工作交接。

| 工作 | 實際 | 負責卡 |
| --- | --- | --- |
| 服務案件 | 承辦離職後，案件仍為 `assigned` 且承辦人不變，研究主管的 People 待辦為 0 筆。客服主管可用 M13 `assign_service_case` 自行改派，但一般案件不檢查任職，改派回離職者也得 200。只有研究提問、年度回顧與申訴會核對 M13 自己的合格名單 | [UX5-SERVICE](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 UC-14-A-E02、UC-14-D-E02 負責資格失效與利益衝突的改派，沒有寫明離職交接，須由 Supervisor 指定 |
| 客戶維護歸屬 | M11 另有自己的離職登錄 `POST /ownership/departures`，登錄後客戶回公司庫且離職者不可再獲派，既有測試為 [test_m11_uat.py](../ownership_pool/test_m11_uat.py) `uat_m11_002_departure_returns_to_pool_immediately`、[test_authorization.py](../ownership_pool/test_authorization.py) `departed_salesperson_cannot_be_assigned_a_new_customer`。但 People 核准離職不會帶到 M11，只在 People 離職的業務仍可獲派為客戶維護人 | [UX5-ATTRIBUTION](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) W05、UC-12-A 步驟 5 與 E01、UC-12-F |
| 財會 | 財會改善責任人離職後，本人補證得 403。`finance_control` 的 `_CONTROL_ACTIONS` 只有補證、申請結案、核准、退回與重開，沒有更換責任人。本卡只查核控制例外這一種財會工作 | UX5-LEDGER、UX5-REFUND、UX5-AUDIT 都沒有寫明離職交接，目前無明確負責卡，須由 Supervisor 指定 |

### 最小重現

在工作樹根目錄把下列區塊存成檔案，以 `PYTHONPATH=.:apps/api/src python3 <檔案>` 執行。每行印出缺口編號與實際結果。

```python
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder, assign_owner, onboard_customer, seed_business_configuration, seed_configuration
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_people import *
from qa.test_ux_v4_service import open_case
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
print("G3", ask("trade_declaration", {**trade, "corrects_id": str(uuid4())}, SIGNER), ask("trade_declaration", {**trade, "scope_confirmed": True}, SIGNER),
      ask("trade_declaration", trade, SIGNER))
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
premature = decide(s, propose(s, "clear_conflict", {"disclosure_id": row.body["id"]}, maker="compliance-reviewer"),
                   reviewer="compliance-supervisor", expect=(409,))
print("G5", next(x["state"] for x in staff(s).body["history"] if x["id"] == row.body["id"]),
      premature.status, premature.body["code"], work(s, SIGNER, version)["signing_block"])
decide(s, row, reviewer="compliance-supervisor")
approved(s, "clear_conflict", {"disclosure_id": row.body["id"]}, maker="compliance-reviewer", reviewer="compliance-supervisor")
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

r, s = fresh()
version, content, etag = frozen_report(s)
result = decide(s, propose(s, "grant", scope(version, s.now + timedelta(days=20)), subject=PROXY))
print("G16", result.status, result.body["state"], sorted(result.body))
signing_ready(s, content["credential_id"])
change_work(s, SUPERVISOR, version, 1, "assign", SIGNER)
before = work(s, SIGNER, version)["signing_block"]
row = propose(s, "trade_declaration", {"period": "2016-01", "instruments": ["TWSE:2330"]}, maker=SIGNER)
print("G13a", before, work(s, SIGNER, version)["signing_block"])
for reviewer in ("compliance-supervisor", "compliance-reviewer"):
    items = s.call(reviewer, "GET", "/people/work-items", expect=(403,))
    report = s.call(reviewer, "GET", f"/report-versions/{version}", expect=(200, 403))
    seen = next(x for x in staff(s, reviewer).body["history"] if x["id"] == row.body["id"])
    print("G13b", reviewer, items.body["code"], report.status, seen["details"])
decide(s, row, reviewer="compliance-supervisor")
approved(s, "clear_conflict", {"disclosure_id": row.body["id"]}, maker="compliance-reviewer", reviewer="compliance-supervisor")
request = request_signature(s, version, content, etag)
s.call("signature-adapter", "POST", "/webhooks/analyst-signatures", callback_body(s, SIGNER, version, request, content),
       headers=s.webhook_headers("m07-signature-provider", signature="valid"))
before, events = work(s, SUPERVISOR, version), len(r.store.outbox(UUID(s.world.tenant_id)))
approved(s, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER, reviewer="compliance-supervisor")
print("G15", before["state"], work(s, SUPERVISOR, version) == before, len(r.store.outbox(UUID(s.world.tenant_id))) - events)

r, s = fresh()
config = seed_configuration(s)
seed_business_configuration(s)
customer = onboard_customer(s, config, "member-a", "合成客戶", "+886900000101")["customer_id"]
case = open_case(s, customer, "billing")
route = f"/service-cases/{case.body['id']}"


def hand_to(etag, who):
    return s.call("service-supervisor", "POST", f"{route}/assignment",
                  {"assignee_id": s.actor(who), "reason_code": "synthetic_handover"}, etag=etag)


hand_to(case.etag, "service-agent")
finding = s.call("internal-auditor", "POST", "/audit/control-exceptions", {
    "control_code": "SYNTHETIC", "severity": "low", "description": "合成財會改善", "due_at": iso(s.now + timedelta(days=4)),
    "evidence_asset_ids": [s.asset("finance control").asset_id], "remediation_owner_id": s.actor("audit-finance-owner")})
for leaver in ("service-agent", "sales", "audit-finance-owner"):
    approved(s, "departure", {}, subject=leaver)
case = s.call("service-supervisor", "GET", route)
print("G14 service", s.call("service-agent", "GET", route, expect=(403,)).status, case.body["state"],
      case.body["assignee_id"] == s.actor("service-agent"), len(s.call(SUPERVISOR, "GET", "/people/work-items").body["items"]))
back = hand_to(hand_to(case.etag, "service-agent-2").etag, "service-agent")
print("G14 departed", back.status, back.body["assignee_id"] == s.actor("service-agent"))
denied = s.call("audit-finance-owner", "POST", f"/audit/control-exceptions/{finding.body['id']}/actions", {
    "action": "add_remediation_evidence", "reason_code": "synthetic", "evidence_asset_ids": [s.asset("more").asset_id],
}, etag=finding.etag, expect=(403,))
print("G14 finance", denied.status)
print("G14 customer", bool(assign_owner(s, customer, "sales")))
```

## 退修紀錄

候選 `b0e43af7` 經 Claude 獨審退修，只改本檔，測試檔不變。

| 退修項 | 處理 | 證據 |
| --- | --- | --- |
| F1 UC-19-C 步驟 2 漏列時點與審查人比對 | 還原母卡步驟，改標「既有，部分缺口」，新增 G13 | 重現腳本 `G13a`、`G13b` |
| F2 UC-21-B 步驟 3 只涵蓋研究簽署 | 標明涵蓋範圍，新增 G14 並列出負責卡。UC-19-C 步驟 4、E02 與其他改派步驟一併標明 | 重現腳本 `G14` 四行 |
| 反向變異段的檔案路徑 | 改為 `apps/api/src/modules/people/service.py` | 下節 |

依同一標準重核其他步驟，另補 UC-19-C 步驟 1 與 E01（併入 G3）、步驟 4 的新證據複核（G15），以及 UC-21-A 步驟 1 與 E01 的資格引用（G16）。

## 驗證結果

測試版本為 `355bd1861921b40798a9d163b272bcd72ea0cf61`，其後只加入本檔。環境為 Python 3.12.3、pytest 9.2.0。完整候選 SHA 見本卡 handoff 與 PR head，同版 CI 與獨立審查結果由該候選另行記錄。

| 命令 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs tests/modules/people qa/test_ux_v4_people.py`，含新增 12 例與 PostgreSQL 案例 | 160／0／0，1099 秒 | 0 |
| 上節重現腳本，由本檔擷取後執行 | G1 至 G16 的結果如缺口表 | 0 |
| `python scripts/validate_docs.py`、`python scripts/check_public_repository.py` | 通過 | 0 |

另在暫存副本逐次改壞 `apps/api/src/modules/people/service.py` 的一條規則，只跑對應的新增案例，確認案例能攔下錯誤。產品檔未變更。

| 改壞的規則 | 失敗的新增案例 |
| --- | --- |
| 退回的申報不再限制簽署 | `corrected_declaration_…` 2 例 |
| 異動對象可核定自己的案件 | `conflicted_compliance_supervisor_…` |
| 核准後不等生效時間 | `approved_credential_…`、`requested_approved_effective_…` |
| 退回視同核准 | `resubmitted_training_…` 2 例、`returned_periodic_review_…` |
| 指派不檢查資格與衝突 | `expired_assignee_…` 2 例 |
| 訓練核准同時延長定期複核 | `resubmitted_training_…` 1 例 |
| 離職後仍視為在職 | `departure_during_signing_…` |
