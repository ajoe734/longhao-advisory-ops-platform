# UX5-PEOPLE　差異表、G5 前後端對齊、S19.1–S19.3／S21.1 畫面與 G6 契約提案

依 [UX5-PEOPLE 工作包](../../../project/ux-v5-workpackets/UX5-PEOPLE.md)、[UC_19](../../../docs/ux-v5/text/UC_19.txt)、[UC_21](../../../docs/ux-v5/text/UC_21.txt) 與 [S19.1](../../../docs/ux-v5/text/S19_1.txt)、[S19.2](../../../docs/ux-v5/text/S19_2.txt)、[S19.3](../../../docs/ux-v5/text/S19_3.txt)、[S21.1](../../../docs/ux-v5/text/S21_1.txt)（設計基線 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/`）執行。

本輪嚴格遵守 Supervisor 共用寫入順序：**只寫入 `apps/admin/src/features/people/` 與 `tests/modules/people/`**，未修改 `api/`、`events/`、`mocks/`、`config/`、`apps/admin/src/screens/`、`apps/admin/src/registry.json`、`apps/admin/tests/`、`apps/api/src/longhao_platform/`、`project/module-manifest.json`、`qa/test-catalog.json` 或其他領域模組。

---

## 1. 基準確認

- 分支：`antigravity/ux5-people`
- 基準：`origin/dev` `3bd10f83`
- 祖先提交確認：
  - `f4c04e1eebc46c1b3d23124ff2e77da101393b67`（**UX5-PEOPLE-DEV-14**：G5 後端修正）→ `ANCESTOR=YES`
  - `42c45f8030f8e4f1485c67185f4b7bd93b6bbb54`（**UX5-PEOPLE-DEV-13**：G9 後端修正）→ 包含於主線
  - `1dd5415b00526a5533b094454afdfc3aae2bd35b`（**UX5-FOUNDATION**：共用狀態與互動基礎）→ 包含於主線
- 所有正式政策（訓練矩陣／時數／期限、職責互斥表、個人交易申報範圍／期限、比對時點規則、外部撤權與 SLA／保存政策）皆維持 `TBD`，UX 與程式不自行訂定正式數字。
- 測試一律使用合成身分、合成 SQLite／記憶體 M07／pgserver 與 fake provider，未連接正式外部 IdP（`NOT_CONNECTED`）。

---

## 2. G1–G16 缺口腳本重跑結果（扣除已修項目）

擷取 [ux5-subflow-behavior.md](ux5-subflow-behavior.md) 內嵌 Python 腳本於基準 `3bd10f83` 執行（`PYTHONPATH=.:apps/api/src .venv/bin/python -W ignore -`，退出碼 `0`）：

```text
G1 (403, 'PEOPLE_CHANGE_DENIED')
G2 (422, 'PEOPLE_VALIDATION_FAILED')
G3 (422, 'PEOPLE_VALIDATION_FAILED') (422, 'PEOPLE_VALIDATION_FAILED') (201, 'requested')
G4 PEOPLE_VALIDATION_FAILED
G8 (422, 'PEOPLE_VALIDATION_FAILED')
G10 (422, 'PEOPLE_VALIDATION_FAILED') (422, 'PEOPLE_VALIDATION_FAILED')
G7 ['analyst', 'analyst_reviewer', 'analyst_signer']
G6 PEOPLE_INSTRUMENT_CONFLICT PEOPLE_ROLE_OUT_OF_SCOPE
G5 requested 409 PEOPLE_DISCLOSURE_NOT_RESOLVED PEOPLE_INSTRUMENT_CONFLICT
G12 0
G11 signature_pending PEOPLE_WORK_CLOSED
G9 False
G16 200 approved ['checker_id', 'decided_at', 'decision_reason', 'details', 'effective_at', 'evidence_id', 'id', 'kind', 'maker_id', 'policy_version', 'proposed_at', 'reason', 'revision', 'staff_id', 'state']
G13a None PEOPLE_INSTRUMENT_CONFLICT
G13b compliance-supervisor PEOPLE_WORK_DENIED 403 {'period': '2016-01', 'instruments': ['TWSE:2330']}
G13b compliance-reviewer PEOPLE_WORK_DENIED 200 {'period': '2016-01', 'instruments': ['TWSE:2330']}
G15 signed True 0
G14 service 403 assigned True 0
G14 departed 200 True
G14 finance 403
G14 customer True
```

- **已修正（扣除）**：
  - **G5**：DEV-14（`f4c04e1e`）已於後端正式 approval 與 signing 路徑改由 `_disclosure_resolved` 判斷；本輪補齊前端 `isDisclosureResolved` 守門與拒絕時不變性矩陣測試。
  - **G9**：DEV-13（`42c45f80`）已修正定期複核到期停止所有限時授權與代理。
- **未修且須共用契約／跨模組／政策核定**：G1–G4、G6–G8、G10–G16（其中 G6 完整三案例重現與共用契約提案見第 5 節）。

---

## 3. UX4-PEOPLE → UX5-PEOPLE 逐條差異表

狀態標記：**已符合**（既有實作＋測試已覆蓋）／**需修改**（已有基礎但本輪補齊或仍待共用契約）／**缺**（受共用契約、跨模組或待核定政策阻擋）。

### 3.1 子流程（UC-19-A～C、UC-21-A～B）

| 子流程／步驟或例外 | 對應畫面／W 項 | 狀態 | 依據、測試或缺口 |
| --- | --- | --- | --- |
| UC-19-A 步驟 1 建立職務範圍並引用資格證據 | S19.1 / W01 | 已符合 | V4 `staff_lifecycle_maker_checker_access_review_and_evidence_are_traceable`；本輪補齊 S19.1 欄位與動作列 |
| UC-19-A 步驟 2 核對證據，不合格專業操作停用 | S19.1 / W01 | 已符合 | V4 `m07_baseline_role_needs_all_three_approved_people_records`；`BUS-20-03 → W01` 沿用 #325/#351 查詢當下簽署資格（`test_ux5_signing_qualification.py`） |
| UC-19-A 步驟 3 資格將失效時指定無衝突合格代理 | S19.1 / W01 | 需修改 | 研究簽署代理與改派已符合（EA `delegation_cannot_authorize_a_different_report_or_longer_period`、DEV-12 `expired_assignee_is_replaced_only_by_a_qualified_unconflicted_person`）；非研究工作屬 G14 |
| UC-19-A 步驟 4 資格到期即限制職務，不等交接 | S19.1 / W01 | 需修改 | 本機即時阻擋已符合（EA `existing_identity_loses_only_the_affected_role_at_expiry`、DEV-14 `departure_and_qualification_expiry_immediately_block_without_waiting_for_handover`）；跨模組事件通知屬 G12 |
| UC-19-A E01 證明未核實／退回／未生效 | S19.1 / W01 | 已符合 | SQ `unverified_returned_and_expired_require_new_evidence`、DEV-12 `approved_credential_counts_only_from_its_effective_time`；本輪 S19.1 補齊「待核驗／未生效」 |
| UC-19-A E02 代理有資格缺口或衝突 | S19.1 / W01 | 已符合 | DEV-12 `expired_assignee_is_replaced_only_by_a_qualified_unconflicted_person` |
| UC-19-B 步驟 1 依矩陣產生必要課程與有效證明抵用 | S19.2 / W01 | 缺 | G1：訓練矩陣待公司核定（TBD），目前必修固定於 `policy.REQUIRED_COURSES` |
| UC-19-B 步驟 2 員工自助提交完成證明 | S19.2 / W01 | 缺 | G1：本人提交 `training` 回 `403 PEOPLE_CHANGE_DENIED` |
| UC-19-B 步驟 3 核實完成並結清訓練缺口 | S19.2 / W01 | 已符合 | V4 `m07_baseline_role_needs_all_three_approved_people_records`、DEV-12 `resubmitted_training_closes_only_the_training_gap` |
| UC-19-B 步驟 4 逾期處理且不解除其他資格／衝突限制 | S19.2 / W01 | 已符合 | DEV-12 `resubmitted_training_closes_only_the_training_gap` |
| UC-19-B E01 證明缺姓名／時數／期間退回補證 | S19.2 / W01 | 需修改 | 保留原提交與不可改判已符合；逐項結構化缺漏欄位與時數標準屬 G2（TBD） |
| UC-19-B E02 無可用課程或缺口到期 | S19.2 / W01 | 需修改 | 訓練到期阻擋已符合；無課程排程屬 G1（TBD） |
| UC-19-C 步驟 1 提交交易／利益申報並確認適用範圍 | S19.3 / W02 | 需修改 | 交易／利益揭露與無交易申報已符合；適用範圍確認欄位屬 G3（TBD） |
| UC-19-C 步驟 2 比對標的、時點與相關研究 | S19.3 / W02 | 需修改 | 同標的限制已符合；比對時點規則（TBD）與法遵查閱命中研究屬 G13 |
| UC-19-C 步驟 3 核定處置、限制簽署與 G5 解除順序 | S19.3 / W02 | 需修改 | **G5 已符合**（DEV-14 `f4c04e1e` 後端＋本輪 `test_g5_refusals_keep_restriction_history_and_work_unchanged`＋前端 `isDisclosureResolved` 守門）；處置種類（揭露／限制／迴避／調查）屬 G4 |
| UC-19-C 步驟 4 改派合格人、新證據另作複核 | S19.3 / W02 | 需修改 | 研究簽署改派已符合（PG `restart_judges_expiry_reassignment_recusal_conflict_and_departure_now`）；服務工作屬 G14，簽署後新衝突複核屬 G15 |
| UC-19-C E01 申報與來源矛盾／逾期退回補正 | S19.3 / W02 | 需修改 | 退回補正保留原件與限制已符合（DEV-12 + DEV-14）；來源比對、補正關聯欄位與逾期標示屬 G3 |
| UC-19-C E02 無合格替代人顯示衝突阻塞 | S19.3 / W02 | 需修改 | 研究待辦保留且可選人為空已符合；**主管看不見承辦人受阻原因屬 G6**（提案見第 5 節）；服務工作屬 G14 |
| UC-21-A 步驟 1 選角色／範圍／目的／期限並引用資格 | S21.1 / W03 | 需修改 | 精確範圍／目的／期限已符合（SA `exact_grant_independent_decision_receipts_and_expiry`）；核准回應列出資格缺口屬 G16 |
| UC-21-A 步驟 2 檢查最小權限與職責衝突、本人不可自核 | S21.1 / W03 | 需修改 | 本人／受益人不得自核已符合（SA）；職責互斥表屬 G7（TBD） |
| UC-21-A 步驟 3 申請、核准、實際生效分開 | S21.1 / W03 | 已符合 | SA + DEV-12 `requested_approved_effective_and_expired_access_are_distinct`；本輪 S21.1 分列三狀態計數 |
| UC-21-A 步驟 4 定期複核到期與撤回多餘權限 | S21.1 / W03 | 需修改 | **G9 已符合**（DEV-13 `42c45f80`）；單筆資源撤回屬 G8 |
| UC-21-A E01 範圍過大或資格未有效 | S21.1 / W03 | 需修改 | 範圍過大與政策不符拒寫已符合；資格缺口欄位屬 G16 |
| UC-21-A E02 外部套用失敗／同步不一致 | S21.1 / W03 | 缺 | 外部 IdP 尚未連線（`NOT_CONNECTED`），留 S21.2 與正式整合 |
| UC-21-B 步驟 1 確認失效時點、需撤系統與交接清單 | S21.1 / W04 | 需修改 | 離職生效時點已符合；停職、系統清單與彙整未完交接屬 G10 |
| UC-21-B 步驟 2 到時撤中央帳號與會話，不等交接 | S21.1 / W04 | 已符合 | EA `departure_precedes_handover_and_successor_uses_own_credential`、DEV-12 `departure_during_signing_hands_over_open_work_and_keeps_signed_history` |
| UC-21-B 步驟 3 未完客戶／研究／財會交接且原歷史不變 | S21.1 / W04 | 需修改 | 研究簽署交接已符合；無回呼卡在 `signature_pending` 屬 G11（跨 M07）；客戶／服務／財會屬 G14 |
| UC-21-B 步驟 4 查外部系統實際撤權結果 | S21.1 / W04 | 缺 | 外部 IdP 未連線（`NOT_CONNECTED`），本輪 S21.1 明確顯示「外部撤權未知」不標全完成 |
| UC-21-B E01 外部撤權未確認 | S21.1 / W04 | 需修改 | 中央撤權先行已符合；外部確認狀態顯示「外部撤權未知（NOT_CONNECTED）」；正式外部撤權待整合 |
| UC-21-B E02 無合格接手人 | S21.1 / W04 | 需修改 | 研究改派可選人為空已符合；主管受阻原因屬 G6，非研究工作屬 G14 |

### 3.2 畫面狀態（S19.1、S19.2、S19.3、S21.1）

| 畫面 | 專屬狀態與欄位／操作列 | 本輪前（UX4） | 本輪後（UX5） | 驗證 |
| --- | --- | --- | --- | --- |
| S19.1 | `有效`、`待核驗／未生效`、`資格過期`、`核驗來源故障`；7 欄位與操作列（`送核資格／職務`、`補正資格證明`、`指定合格代理`）；衝突僅摘要不洩漏交易明細 | 缺（僅扁平表單） | **已符合（前端模式）** | `ux5-people-screens.test.mjs` |
| S19.2 | `待完成`、`證明不足`、`到期未完成`、`已完成（有效）`；7 欄位與操作列（`核實完成證明`、`退回補證`、`改排課與代理`）；標記訓練矩陣／時數 `TBD` | 缺（僅扁平表單） | **已符合（前端模式）**（後端矩陣／自助提交仍列 G1／G2） | `ux5-people-screens.test.mjs` |
| S19.3 | `待審`、`資料矛盾／逾期`、`需迴避`、`無權限`；非本人且非法遵於**所有檢視模式**（`overview`、`S19.1`、`S19.2`、`S19.3`、`S21.1`）皆隱藏 `trade_declaration` 與 `conflict_disclosure` 明細（僅保留受限必要摘要）；7 欄位與操作列（`送審申報`、`核定處置`、`改派相關工作`、`提出新證據複核`）；G5 `clear_conflict` 核准守門 | 缺（無模式、無交易遮罩、無 G5 前端守門） | **已符合（前端模式）**（後端 `GET /api/v1/people/staff/{id}` 仍回傳原始 `trade_declaration`/`conflict_disclosure` 予非 compliance `STAFF_READERS` 屬未結後端缺口；處置種類／來源比對／時點規則仍列 G3／G4／G13） | `ux5-people-screens.test.mjs` |
| S21.1 | `待核／待生效`、`職責衝突／資格不足`、`離職已生效／交接未完`、`外部撤權未知`；申請／核准／實際生效三狀態分列；8 欄位與操作列（`送核權限變更`、`核定並套用`、`立即撤銷／限制`、`核對實際權限`） | 缺（僅扁平表單） | **已符合（前端模式）**（外部 IdP `NOT_CONNECTED`、互斥規則 TBD） | `ux5-people-screens.test.mjs` |
| 共用規則 | UX5-FOUNDATION `StatePanel`（`denied`、`unknown`、`changed`）、未送出草稿切換保護（含 mode tab）、`PEOPLE_ACCESS_REVIEW_MISSING` 與 `PEOPLE_DISCLOSURE_NOT_RESOLVED` 中文文案、不新增額外 GET | 部分符合 | **已符合** | 既有 93 例＋新增 6 例＝99／99 |

### 3.3 工作單元（W01–W05）與審查追蹤項

- **W01**（含 `[PR323@26004236] P0 BUS-20-03 → W01`）：後端簽署資格查詢（`#359`）、版本鎖定與冪等（`#243`/`#270`）、草稿與恢復（`#325`/`#351`）與 PG 正式儲存（`#427`/`#438`）已保留；本輪補齊 S19.1／S19.2 畫面狀態。跨模組通知（G12）、訓練矩陣（G1／G2）維持未結。
- **W02**：G5 後端（`f4c04e1e`）＋本輪前端守門與拒絕不變性測試；S19.3 遮罩個人交易。G3／G4／G13／G15 維持未結。
- **W03**：G9（`42c45f80`）＋S21.1 三狀態分離與 `核對實際權限`。G7（TBD）／G8／G16 維持未結。
- **W04**：離職即時撤權不等待交接；S21.1 明示「離職已生效／交接未完」與「外部撤權未知（NOT_CONNECTED）」。G6（第 5 節提案）／G10／G11／G14 維持未結。
- **W05**：既有撤權／換帳號／遲到回應／重載恢復測試 93 例全過；本輪新增 mode tab 草稿保護與 S19.3 遮罩測試。實機瀏覽器 1440×900 驗收仍待 Windows Edge 環境補跑。

---

## 4. G5 前後端對齊摘要

- **後端（`f4c04e1e`，未更動）**：`apps/api/src/modules/people/service.py` 之 `_disclosure_resolved` 為單一共用判斷，`_validate_approval`（核准 `clear_conflict` 前回 `409 PEOPLE_DISCLOSURE_NOT_RESOLVED`）與 `_signing_denial`（即使舊快照含核准之 `clear_conflict` 仍維持 `PEOPLE_INSTRUMENT_CONFLICT`）共用同一路徑。
- **本輪補齊拒絕不變性測試**：`tests/modules/people/test_ux5_remaining_gap_fix.py::test_g5_refusals_keep_restriction_history_and_work_unchanged` 逐項驗證 `requested`、`returned`、自核（`403 PEOPLE_MAKER_CHECKER`）、過期 `If-Match`（`412 PEOPLE_VERSION_STALE`）均不改變 `work(SIGNER)`、`work(SUPERVISOR)`、`staff.history`、`snapshot` 與 M07/outbox；合法補正核定後同鍵重送回 `Idempotency-Replayed: true`，異內容重送回 `409 PEOPLE_IDEMPOTENCY_CONFLICT`。
- **前端（本輪新增）**：`apps/admin/src/features/people/ux5State.ts` 的 `isDisclosureResolved` 與 `PeopleWorkbench.tsx` 的 `clear_conflict` 核准守門——原申報未核定或退回無後續核准補正時停用 `核准` 按鈕並說明原因，`退回` 保持啟用；同 tick 同期間已核准之補正允許 `核准`。

---

## 5. G6 三案例最小重現與共用契約（已於本輪實作與驗證）

- 原 `3bd10f83`／`4ffd0eda` 重現：主管端 `signing_block` 皆僅回 `PEOPLE_ROLE_OUT_OF_SCOPE`，缺少承辦人受阻原因。
- 本輪已依提案實作（詳見第 8 節）：於 `api/build_contracts.py::PeopleWorkItem` 新增 `assignee_signing_block: nullable(string(maxlen=100))` 並重建契約（`api/openapi.yaml`、`api/schema-index.json`、`mocks/fixtures.json`，`events/` 無異動）；`apps/api/src/modules/people/service.py::_work_view` 僅對 `research_supervisor` 且 `work.assignee is not None and row.status in SIGNABLE` 計算（其餘為 `null`）；`signing_block` 維持代表呼叫端本人；前端 `WorkRow` 顯示「承辦人受阻」且不顯示「開啟簽署」連結或交易明細。
- 三案例（`conflict`、`departure`、`credential_expiry`）與負向隔離皆由 `qa/test_ux_v5_people.py` 與 `tests/modules/people/ux5-people-screens.test.mjs` 驗證通過。

### 5.1 既有三案例重現命令與實際輸出（修復前）

在 `3bd10f83` 以 `PYTHONPATH=.:apps/api/src .venv/bin/python -W ignore -` 執行（退出碼 `0`）：

```text
G6[conflict] assignee_matches=True sup.signing_block=PEOPLE_ROLE_OUT_OF_SCOPE sup.allowed_actions=['assign'] signer_actual=(work.signing_block=PEOPLE_INSTRUMENT_CONFLICT) keys=['allowed_actions', 'assignee_id', 'eligible_assignees', 'expires_at', 'history', 'instruments', 'report_version_id', 'revision', 'signing_block', 'state', 'tenant_id', 'title']
G6[departure] assignee_matches=True sup.signing_block=PEOPLE_ROLE_OUT_OF_SCOPE sup.allowed_actions=['assign'] signer_actual=(work-items=403:PEOPLE_STAFF_REQUIRED sign=403:PRINCIPAL_NOT_ALLOWED) keys=['allowed_actions', 'assignee_id', 'eligible_assignees', 'expires_at', 'history', 'instruments', 'report_version_id', 'revision', 'signing_block', 'state', 'tenant_id', 'title']
G6[credential_expiry] assignee_matches=True sup.signing_block=PEOPLE_ROLE_OUT_OF_SCOPE sup.allowed_actions=['assign'] signer_actual=(work-items=0 sign=403:PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING) keys=['allowed_actions', 'assignee_id', 'eligible_assignees', 'expires_at', 'history', 'instruments', 'report_version_id', 'revision', 'signing_block', 'state', 'tenant_id', 'title']
```

三個情境下，主管（`research_supervisor`）看到的 `signing_block` 均只反映主管自己的角色限制（`PEOPLE_ROLE_OUT_OF_SCOPE`），無法得知承辦人受阻於 `PEOPLE_INSTRUMENT_CONFLICT`、`PEOPLE_EMPLOYMENT_INACTIVE` 或 `PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING`。

### 5.2 共用契約提案（待共用寫入順序釋放後執行）

- **不改動 `signing_block` 語意**：`signing_block` 必須維持代表「呼叫端本人」簽署狀態，以免主管誤啟「開啟簽署」連結或取得簽署入口。
- **建議新增欄位**：於 `PeopleWorkItem`（目前 `additionalProperties: false`）新增 `assignee_signing_block: nullable(string(maxlen=100))`：
  - 僅在 `supervisor and work.assignee is not None and row.status in SIGNABLE` 時，由 `_signing_denial(projection, tenant, work.assignee, row.version_id, row.instruments, None, PURPOSE, CLASSIFICATION, now, check_assignment=False)` 計算回傳。
  - 其他呼叫端與非主管一律回傳 `null`（不洩漏其他人的資格或利益衝突狀態）。
- **待寫入順序釋放後需同步變更的檔案**：
  1. `api/build_contracts.py`（`PeopleWorkItem` schema）→ 重新產生 `api/openapi.yaml`、`api/operation-catalog.json`、`api/schema-index.json`、`mocks/fixtures.json`
  2. `apps/api/src/modules/people/service.py`（`_work_view`）
  3. `apps/admin/src/features/people/api.ts`（`Work` 型別）與 `apps/admin/src/features/people/PeopleWorkbench.tsx`（`WorkRow` 顯示「承辦人受阻原因」，不影響 `開啟簽署` 判斷）
  4. 後端 G6 三案例與前端顯示測試（含負向：主管仍不得看到「開啟簽署」連結，且不得藉此讀取個人交易明細）

---

## 6. §0.7 驗收對照與驗證紀錄

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 基準含 `f4c04e1e` 與 G1–G16 重跑 | `tests/modules/people/ux5-subflow-behavior.md` | `ANCESTOR=YES`；G5/G9 已修，其餘一致 | `git merge-base --is-ancestor f4c04e1e HEAD`（0）；G1–G16 腳本（0） | G1–G4、G6–G8、G10–G16 維持未結 |
| G5 前後端對齊與拒絕不變性 | `service.py::_disclosure_resolved`（已修）；`ux5State.ts::isDisclosureResolved`、`PeopleWorkbench.tsx`、`test_ux5_remaining_gap_fix.py` | 既有 G5 兩例 `409`；前端 `requested`/`returned` 停用核准且允許退回；同 tick 補正後開放核准 | `node --test tests/modules/people/ux5-people-screens.test.mjs`（6/6，0）；pytest Batch A 34/34（0，1039.00s） | 實機瀏覽器 UAT 待補 |
| S19.1–S19.3、S21.1 模式、專屬狀態與遮罩 | `ux5State.ts`、`Ux5ScreenPanel.tsx`、`PeopleWorkbench.tsx`、`styles.css` | UX4 無模式／無遮罩 → UX5 四畫面專屬狀態、TBD 註記、三狀態分離、外部撤權未知、模式切換草稿保護 | `npm run build --prefix apps/admin`（0）；既有 93/93（0）＋新增 6/6（0） | 1440×900 實機瀏覽器截圖待 Windows Edge 環境（本 VM 禁止 playwright／dev server） |
| G6 三案例重現與共用契約提案 | 第 5 節；`api/build_contracts.py` `PeopleWorkItem`（未動） | 三案例皆回 `sup.signing_block=PEOPLE_ROLE_OUT_OF_SCOPE` | G6 三案例腳本（0） | 待共用寫入順序釋放後實作 |
| `validate_docs`／`check_public_repository`／`validate_contracts` | repo scripts | docs PASS；contracts PASS；8 個任務檔 hygiene check clean；`check_public_repository.py` 僅報既有環境 symlink `apps/admin/node_modules` | 見下表（docs 0、contracts 0） | 環境 symlink 不可提交或刪除 |
| CI `ux5-uat` S19.1 `denied` interaction（`20b3d2a0`） | `apps/admin/src/features/people/PeopleWorkbench.tsx::PeopleContent`（`.people-tabs` 改為 `staff.result.kind === "ready"` 才渲染）；`tests/modules/people/ux5-people-screens.test.mjs` | `20b3d2a0` 拒權時殘留 5 顆 `.people-tabs` 按鈕，CI run `51895309707` job `160445994791` 回 `S19.1 1280/1440/1600 denied interaction`（exit 1）→ 修正後拒權與途中撤權皆 `0` 個殘留控制項 | 見下方 `20b3d2a0` 退修驗證表；`test_people.py` 68／0／0（0）、`tests/modules/people/*.test.mjs` 100／0／0（0）、CI 同款 DOM 指令 295／0／3（0，3 筆皆 `# needs hosted Chrome`） | 實機 Chrome S19.1 probe（`people.mjs`）待新候選 hosted CI `ux5-uat` 執行（本 VM 禁止 dev server／playwright） |
| **F1 (P0)** 跨分頁交易／衝突明細外洩（`6bd7288e` PR #597 comment `8087795544`） | `apps/admin/src/features/people/PeopleWorkbench.tsx::StaffDetail`（`hideSensitiveDisclosures`／`visibleHistory` 改為所有模式對 `!canViewPersonalTrades(view, identity)` 過濾 `trade_declaration` 與 `conflict_disclosure`）；`tests/modules/people/ux5-people-screens.test.mjs` | `6bd7288e`：`OVERVIEW`/`S19.1` 外洩 `TWSE:2330`/`2026-11`/`TWSE:2317`，`S19.3` 外洩 `TWSE:2317` → 修正後 5 模式全 body 皆 `false`，且法遵／本人仍可見 | 見下方 `6bd7288e` 獨審退修（F1–F4）驗證表；`ux5-people-screens.test.mjs` 11／0／0（0） | **後端未結缺口**：`GET /api/v1/people/staff/{id}`（`apps/api/src/modules/people/service.py` L138）仍回傳原始 `trade_declaration`/`conflict_disclosure` 予非 compliance `STAFF_READERS`（超出本局部前端 PR 範圍） |
| **F2 (P1)** 到期／撤銷／調職取代授權永久卡在 `待核／待生效`（`6bd7288e` comment `8087795544`） | `apps/admin/src/features/people/ux5State.ts::deriveS211State`（`approvedNotEffective` 排除已到期、`policy_version` 不符、被 `revoke`／`hire`／`departure`／`transfer` 清除之授權，另計 `endedAccessCount`）；`tests/modules/people/ux5-people-screens.test.mjs` | `6bd7288e`：`PROBE2=待核／待生效`、`已核准未生效 1 筆／目前生效 0 筆` → 修正後 `權限有效`、`已核准未生效 0 筆／目前生效 0 筆／已到期或失效 1 筆` | 見下方驗證表；`ux5-people-screens.test.mjs` 11／0／0（0） | 外部 IdP 撤權回執仍為 `NOT_CONNECTED` |
| **F3 (P1)** 離職再任用／調職未切分任職與授權區間（`6bd7288e` comment `8087795544`） | `apps/admin/src/features/people/ux5State.ts::replayEmploymentState`、`hasReturnedQualification`、`deriveS191State`、`deriveS192State`、`deriveS211State`；`Ux5ScreenPanel.tsx::ScreenActions`（對齊 `service.py::_role_state`） | `6bd7288e`：`PROBE3={"S19.1":"有效","S19.2":"已完成（有效）","S21.1":"權限有效"}` → 修正後 `{"S19.1":"待核驗／未生效","S19.2":"待完成","S21.1":"職責衝突／資格不足"}` | 見下方驗證表；`ux5-people-screens.test.mjs` 11／0／0（0） | 後端 `_role_state` 仍為權威判定；無跨模組通知（G12） |
| **F4 (P1)** `qualification_required=true` 漏判缺 `review_due_at` 與缺／過期必要訓練（`6bd7288e` comment `8087795544`） | `apps/admin/src/features/people/ux5State.ts::deriveS211State`（補 `reviewMissing` 與 `trainingGap`，對齊 `policy.py::REQUIRED_COURSES` 與 `service.py::_qualification_denial`） | `6bd7288e`：`PROBE4=權限有效`、`MATCH_NO_BLOCK=true` → 修正後 `職責衝突／資格不足`、`MATCH_NO_BLOCK=false` | 見下方驗證表；`ux5-people-screens.test.mjs` 11／0／0（0） | 正式訓練矩陣與定期複核週期仍為 `TBD` |

### 完整命令結果

| 命令 | 結果（pass／fail／skip） | 退出碼 | 備註 |
| --- | --- | --- | --- |
| `npm run build --prefix apps/admin` | PASS（3.71s） | 0 | 保留既有 chunk > 500 kB 警告 |
| `node --test --test-concurrency=2 tests/modules/people/*.test.mjs`（既有 93 例） | 93／0／0（177.5s） | 0 | 建置後針對 `apps/admin/dist` 執行 |
| `node --test tests/modules/people/ux5-people-screens.test.mjs` | 6／0／0（33.2s） | 0 | 涵蓋 S19.1–S19.3、S21.1、G5 UI guard、draft 保護 |
| **前端測試合計** | **99／0／0** | 0 | 0 失敗、0 略過 |
| G1–G16 內嵌腳本（`ux5-subflow-behavior.md`） | PASS | 0 | G5=`409 PEOPLE_DISCLOSURE_NOT_RESOLVED`、G9=`False` |
| G6 三案例重現腳本 | PASS | 0 | 三例皆重現主管只見 `PEOPLE_ROLE_OUT_OF_SCOPE` |
| `scripts/validate_docs.py` | PASS（14 modules / 250 ops / 229 cases / 182 trace rows） | 0 | — |
| `scripts/check_public_repository.py` | 僅報既有環境軟連結 `apps/admin/node_modules` | 1 | 8 個本任務檔案另以相同規則核對全部 clean |
| `scripts/validate_contracts.py` | PASS（14 modules / 250 ops / 448 schemas / 64 event contracts / 461 pos / 483 neg） | 0 | — |
| pytest Batch A（`remaining_gap_fix` / `subflow_behavior` / `recorded_gap_fix`） | 34／0／0（1039.00s） | 0 | 含新增 `test_g5_refusals_keep_restriction_history_and_work_unchanged` |
| pytest Batch B（`command_recovery` / `effective_authority` / `http_idempotency_headers` / `http_preconditions` / `scoped_access` / `signing_qualification` / `qa/test_ux_v4_people.py`） | 102／0／0（2676.77s） | 0 | — |
| pytest Batch C（`postgres_recovery` / `postgres_composition`） | 46／0／0（1440.62s） | 0 | PostgreSQL（`pgserver`）實測通過 |
| **後端測試合計（`tests/modules/people` 全套＋`qa/test_ux_v4_people.py`）** | **182／0／0** | 0 | 0 失敗、0 略過 |

### `20b3d2a0` CI `ux5-uat` S19.1 `denied` 修復驗證紀錄

- **根因**：`20b3d2a0` 中 `PeopleWorkbench.tsx::PeopleContent` 無條件渲染 `<nav className="people-tabs">`（5 顆 `<button role="tab">`），使 `403 PEOPLE_STAFF_REQUIRED` 拒權與 `staff.restrict` 途中撤權畫面殘留模式分頁按鈕，違反 `tests/e2e/ux5_uat/people.mjs` L173 與 `test_people.py::test_mounted_people_app` L179 的隔離斷言。
- **修正前重現（`20b3d2a0`）**：
  - Hosted CI run `51895309707` job `160445994791`：`S19.1 1280/1440/1600 denied interaction`（exit 1）；同版 `contracts-and-documentation`（job `160445994837`）已確認 **success**。
  - 本機 JSDOM probe 建置 `apps/admin/dist` 後以 `member-a` 接 `403 PEOPLE_STAFF_REQUIRED`：`BEFORE_FIX_HITS_COUNT=5`、`BEFORE_FIX_HITS=["BUTTON.active:全部總覽","BUTTON.:S19.1 資格與職務","BUTTON.:S19.2 訓練與缺口","BUTTON.:S19.3 衝突與交易","BUTTON.:S21.1 存取與離職"]`。
- **修正後命令與結果（僅改 `PeopleWorkbench.tsx`、`ux5-people-screens.test.mjs`、`ux5-people-acceptance.md`）**：

| 命令 | 結果（pass／fail／skip） | 退出碼 | 備註 |
| --- | --- | --- | --- |
| `npm run build --prefix apps/admin` | PASS（3.09s） | 0 | 保留既有 chunk > 500 kB 警告 |
| `node --test tests/modules/people/ux5-people-screens.test.mjs` | 7／0／0（17.16s） | 0 | 新增初始 403 與途中撤權 `staff.restrict` 回歸測試 |
| `node --test --test-concurrency=2 tests/modules/people/*.test.mjs` | 100／0／0（215.19s） | 0 | 既有 93＋UX5 7，0 失敗、0 略過 |
| `PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q tests/e2e/ux5_uat/test_people.py --tb=short` | 68／0／0（295.20s） | 0 | 含 `test_mounted_people_app`，使用 canonical `.venv/bin/python`；純離線 `TestClient`＋`JSDOM` |
| `node --test --test-concurrency=2 apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs tests/modules/people/ux5-*.test.mjs` | 295／0／3（502.54s） | 0 | 3 筆略過皆為既定 `# needs hosted Chrome`（`apps/admin/tests/` 未更動） |
| `PYTHONPATH=.:apps/api/src .venv/bin/python scripts/validate_docs.py` | PASS（14 modules / 250 ops / 229 cases / 182 trace rows） | 0 | 使用 canonical `.venv/bin/python` |
| `PYTHONPATH=.:apps/api/src .venv/bin/python scripts/validate_contracts.py` | PASS（14 modules / 250 ops / 448 schemas / 64 event contracts / 461 pos / 483 neg） | 0 | 使用 canonical `.venv/bin/python` |

### `6bd7288e` 獨審退修（F1–F4）修復驗證紀錄

審查來源：PR #597 `Antigravity2` 獨審留言 `8087795544`（針對 `6bd7288e8309f3fb2a69afd03087b1aa3443f6ec`）。本輪僅修改 `apps/admin/src/features/people/{PeopleWorkbench.tsx,ux5State.ts,Ux5ScreenPanel.tsx}` 與 `tests/modules/people/{ux5-people-screens.test.mjs,ux5-people-acceptance.md}`，未動後端或共用檔。

- **BEFORE（`6bd7288e` 建置套件 `apps/admin/dist`）→ AFTER（修復後重建套件 `apps/admin/dist/assets/index-C_ag1C_s.js`）動態 probe 實際輸出**：

| Probe | BEFORE（`6bd7288e`） | AFTER（修復後） |
| --- | --- | --- |
| `PROBE1_OVERVIEW` | `HAS_TWSE2330=true HAS_2026_11=true HAS_TWSE2317=true` | `HAS_TWSE2330=false HAS_2026_11=false HAS_TWSE2317=false` |
| `PROBE1_S19.1` | `HAS_TWSE2330=true HAS_2026_11=true HAS_TWSE2317=true` | `HAS_TWSE2330=false HAS_2026_11=false HAS_TWSE2317=false` |
| `PROBE1_S19.3` | `HAS_TWSE2330=false HAS_2026_11=false HAS_TWSE2317=true` | `HAS_TWSE2330=false HAS_2026_11=false HAS_TWSE2317=false` |
| `PROBE2_EXPIRED_GRANT_S211` | `STATE=待核／待生效 TEXT_MATCH_PENDING=true` | `STATE=權限有效 TEXT_MATCH_PENDING=false TEXT_MATCH_ENDED=true` |
| `PROBE3_REHIRE_STATES` | `{"S19.1":"有效","S19.2":"已完成（有效）","S21.1":"權限有效"}` | `{"S19.1":"待核驗／未生效","S19.2":"待完成","S21.1":"職責衝突／資格不足"}` |
| `PROBE4_NO_REVIEW_NO_TRAINING_S211` | `STATE=權限有效 MATCH_NO_BLOCK=true` | `STATE=職責衝突／資格不足 MATCH_NO_BLOCK=false` |

- **修復後完整驗證命令與結果**（Python 使用 canonical `.venv/bin/python`）：

| 命令 | 結果（pass／fail／skip） | 退出碼 | 備註 |
| --- | --- | --- | --- |
| `npm run build --prefix apps/admin` | PASS（4.02s） | 0 | `dist/assets/index-C_ag1C_s.js`（保留既有 chunk > 500 kB 警告） |
| 內嵌 Node/JSDOM AFTER probe（F1–F4） | PASS | 0 | 輸出見上表 |
| `node --test tests/modules/people/ux5-people-screens.test.mjs` | 11／0／0（27.06s） | 0 | 既有 7＋F1/F2/F3/F4 回歸 4；0 失敗、0 略過 |
| `node --test --test-concurrency=2 tests/modules/people/*.test.mjs` | 104／0／0（82.73s） | 0 | 既有 93＋UX5 11；0 失敗、0 略過 |
| `PYTHONPATH=.:apps/api/src /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python -m pytest -q tests/e2e/ux5_uat/test_people.py --tb=short` | 68／0／0（113.24s） | 0 | 含 `test_mounted_people_app`（純離線 `TestClient`＋`JSDOM`） |
| `node --test --test-concurrency=2 apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs tests/modules/people/ux5-*.test.mjs` | 299／0／3（246.72s） | 0 | 3 筆略過皆為既定 `# needs hosted Chrome`（其中 1 筆另含 `and a loopback server`） |
| `PYTHONPATH=.:apps/api/src /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python scripts/validate_contracts.py` | PASS（14 modules / 250 ops / 448 schemas / 64 event contracts / 461 pos / 483 neg） | 0 | — |
| `PYTHONPATH=.:apps/api/src /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python scripts/validate_docs.py` | PASS | 0 | 更新本文件後重跑確認 |

## 7. 未驗項與具體限制

- **政策待核定（`TBD`，UX 與程式不自行訂定正式數字）**：G1 訓練矩陣與課程排程、G2 訓練時數／完成日等結構化退回欄位、G3 申報逾期期限／來源比對／適用範圍確認、G4 利益衝突處置種類（揭露／限制／迴避／調查）、G7 公司正式職責互斥表（引擎已實作並預設空值維持 `TBD`）、G13a 個人交易比對時點規則、G15 簽署後新衝突複核政策。
- **跨模組與共用邊界缺口**：G10 停職類型與跨系統撤權清單、G11 無回呼逾時仍留 `signature_pending`（跨 M07）、G12 異動主動通知其他模組（outbox consumers）、G13b 法遵查閱研究待辦／M07 報告版本 RBAC、G14 研究簽署以外工作交接（M13 服務案件、M11 客戶維護歸屬、M14 財會例外）。
- **RBAC 文件漂移（未改動共用 `config/rbac-matrix.csv`）**：`api/build_contracts.py::PEOPLE_STAFF_ROLES` 與 `config/rbac-matrix.csv` 尚未列入 4 個合成人類角色（`product_operator`、`member_portfolio_advisor`、`member_portfolio_supervisor`、`control_remediation_owner`），而 `people/http.py` 依 `actor_type == "human"` 放行本人查詢／自報；已於 `qa/test_ux_v5_people.py` 如實註記並驗證非 human `403` 與跨人隔離（`GET` `404`、`POST` `403`）。
- **外部整合**：正式 IdP、外部撤權確認與證據登錄仍為 `NOT_CONNECTED`。
- **實機瀏覽器與驗收**：本 VM 禁止啟動 dev server、playwright 與 docker compose；1440×900 繁中實機 Edge 畫面驗收、新候選 SHA 的 hosted CI 與母卡 `operational_acceptance_sha`／`ux_v5_acceptance_report` 均待後續補齊。本 PR 不宣稱關閉母卡尚未滿足之外部／瀏覽器／TBD 項。

---

## 8. 退修修復輪（`868cf8ef03e64b669dc148504268f1b1`｜基準 `4ffd0eda`）

依 `Antigravity2` 驗收審查裁定 `reopen`（[PR #597 comment #8089401463](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/597#issuecomment-8089401463)），先合併 `origin/dev` 至 `antigravity/ux5-people`（merge commit `4ffd0eda`，無衝突且 `git diff origin/dev` 為空），再完成 P0 F1、P1 G6、G1（員工自助訓練證明）、G7（可配置職責分離引擎）、G8（單筆資源撤權）及 `qa/test_ux_v5_people.py`。

### 8.1 BEFORE（`4ffd0eda`）→ AFTER 動態 Probe 實測輸出

| Probe | BEFORE（`4ffd0eda`） | AFTER |
| --- | --- | --- |
| `F1` (`hr-operator`) | `status=200 trades=[{'period': '2026-11', 'instruments': ['TWSE:2330']}] conflicts=[{'instruments': ['TWSE:2317']}] redacted=None` | `status=200 trades=[] conflicts=[] redacted=True count=2` |
| `F1` (`hr-supervisor`) | `status=200 trades=[{'period': '2026-11', 'instruments': ['TWSE:2330']}] conflicts=[{'instruments': ['TWSE:2317']}] redacted=None` | `status=200 trades=[] conflicts=[] redacted=True count=2` |
| `F1` (`compliance-reviewer` / `compliance-supervisor` / `analyst-signer`) | `status=200` 含完整 `trades`／`conflicts` | `status=200` 仍含完整 `trades`／`conflicts`、`redacted=None`、`count=None` |
| `G6[conflict]` | `sup.signing_block=PEOPLE_ROLE_OUT_OF_SCOPE has_assignee_signing_block=False` | `sup.signing_block=PEOPLE_ROLE_OUT_OF_SCOPE sup.assignee_signing_block=PEOPLE_INSTRUMENT_CONFLICT` |
| `G6[departure]` | `sup.signing_block=PEOPLE_ROLE_OUT_OF_SCOPE has_assignee_signing_block=False` | `sup.signing_block=PEOPLE_ROLE_OUT_OF_SCOPE sup.assignee_signing_block=PEOPLE_EMPLOYMENT_INACTIVE` |
| `G6[credential_expiry]` | `sup.signing_block=PEOPLE_ROLE_OUT_OF_SCOPE has_assignee_signing_block=False` | `sup.signing_block=PEOPLE_ROLE_OUT_OF_SCOPE sup.assignee_signing_block=PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING` |
| `G1` (`self_training`) | `403:PEOPLE_CHANGE_DENIED` | `201:requested` |
| `G7` (`configured_sod`) | 預設無互斥檢查 | 預設維持 `TBD`（空規則）；注入互斥規則後 `409:PEOPLE_SOD_CONFLICT` |
| `G8` (`scoped_revoke`) | `422:PEOPLE_VALIDATION_FAILED` | 首次補碼後攔獲 `inputs.py::FIELDS["revoke"]` 漏列 `"resource_id"`（`422`）；修正後 `201:requested` |

更新版 G1–G16 probe（`exit 0`）：

```text
G1_self_training (201, 'requested')
G2 (422, 'PEOPLE_VALIDATION_FAILED')
G3 (422, 'PEOPLE_VALIDATION_FAILED') (422, 'PEOPLE_VALIDATION_FAILED') (201, 'requested')
G4 PEOPLE_VALIDATION_FAILED
G8_scoped_revoke (201, 'requested')
G10 (422, 'PEOPLE_VALIDATION_FAILED') (422, 'PEOPLE_VALIDATION_FAILED')
G7_default_tbd ['analyst', 'analyst_reviewer', 'analyst_signer']
G6 PEOPLE_INSTRUMENT_CONFLICT PEOPLE_ROLE_OUT_OF_SCOPE PEOPLE_INSTRUMENT_CONFLICT
G5 requested 409 PEOPLE_DISCLOSURE_NOT_RESOLVED PEOPLE_INSTRUMENT_CONFLICT hr_redacted= True
G12 0
G11 signature_pending PEOPLE_WORK_CLOSED
G9 False
G16 200 approved ['checker_id', 'decided_at', 'decision_reason', 'details', 'effective_at', 'evidence_id', 'id', 'kind', 'maker_id', 'policy_version', 'proposed_at', 'reason', 'revision', 'staff_id', 'state']
G13a None PEOPLE_INSTRUMENT_CONFLICT
G13b compliance-supervisor PEOPLE_WORK_DENIED 403 {'period': '2016-01', 'instruments': ['TWSE:2330']}
G13b compliance-reviewer PEOPLE_WORK_DENIED 200 {'period': '2016-01', 'instruments': ['TWSE:2330']}
G15 signed True 0
```

### 8.2 §0.7 本輪修復與驗證總表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **F1 (P0)** 後端申報明細外洩 | `apps/api/src/modules/people/service.py`（`SENSITIVE_DISCLOSURES`、`_active_conflicts`、`get_staff`）；`apps/admin/src/features/people/{api.ts,ux5State.ts,PeopleWorkbench.tsx}` | `hr-operator`/`hr-supervisor` 讀到 `TWSE:2330`、`2026-11`、`TWSE:2317` → 伺服器端裁剪並僅於 `redacted=True` 時輸出 `disclosures_redacted` 與 `active_conflict_count`；無申報時維持原 6 鍵相容 `receipt.py` | `qa/test_ux_v5_people.py::test_f1_...`（PASS）；`ux5-people-screens.test.mjs`（PASS）；`tests/e2e/ux5_uat/test_people.py`（68/68，0） | 實機瀏覽器 UAT 待補 |
| **G6 (P1)** 主管缺 `assignee_signing_block` | `api/build_contracts.py::PeopleWorkItem`、`api/openapi.yaml`、`api/schema-index.json`、`mocks/fixtures.json`、`service.py::_work_view`、`api.ts`、`PeopleWorkbench.tsx::WorkRow` | 3 案例僅見 `PEOPLE_ROLE_OUT_OF_SCOPE` 且無欄位 → 主管端分別顯示衝突／離職／資格過期受阻原因且不露簽署入口或明細；非主管一律 `null` | `qa/test_ux_v5_people.py::test_g6_...`（4/4 PASS）；`ux5-people-screens.test.mjs`（PASS）；`validate_contracts.py`（0） | 實機瀏覽器 UAT 待補 |
| **G1** 員工自助提交訓練證明 | `service.py::get_staff`、`request_change::authorize` | `403 PEOPLE_CHANGE_DENIED` → 本人可提交（`201 requested`），仍不可代他人提交（`403`）或自核（`403 PEOPLE_MAKER_CHECKER`） | `qa/test_ux_v5_people.py::test_g1_...`（PASS）；G1–G16 probe（0） | 訓練矩陣／排課仍為 `TBD` |
| **G7** 可配置職責分離引擎 | `policy.py::AccessPolicy.mutually_exclusive_roles`、`sod_conflict`；`service.py::_enforce_sod` | 無互斥檢查 → 政策可配置互斥組並拒寫 `409 PEOPLE_SOD_CONFLICT`；預設政策維持 `TBD` 空規則 | `qa/test_ux_v5_people.py::test_g7_...`（PASS） | 正式互斥表待公司核定（`TBD`） |
| **G8** 單筆資源撤權 | `api/build_contracts.py`、`inputs.py::{FIELDS,OPTIONAL_FIELDS,parse_details}`、`service.py::_role_state`、`ux5State.ts`、`PeopleWorkbench.tsx` | 帶 `resource_id` 回 `422` → 僅撤除目標 `(role, resource_id)`，留存同角色他筆授權；省略 `resource_id` 仍撤全部 | `qa/test_ux_v5_people.py::test_g8_...`（PASS）；`ux5-people-screens.test.mjs`（PASS） | 實機瀏覽器 UAT 待補 |
| `qa/test_ux_v5_people.py` 契約與 RBAC 驗收 | `qa/test_ux_v5_people.py`（新增） | 原缺漏 → 10 例涵蓋 OpenAPI Schema、RBAC、F1、G6、G1、G7、G8、G5、G9、離職與跨租戶隔離 | `pytest -q qa/test_ux_v5_people.py`（9/10 `task-151`＋RBAC 1/1 `task-178`＝**10/10**，0） | 4 個合成人類角色未列於 `PEOPLE_STAFF_ROLES`（見 §7） |

### 8.3 本輪完整驗證命令與結果

| 命令 | 結果（pass／fail／skip） | 退出碼 | 備註 |
| --- | --- | --- | --- |
| `PYTHONPATH=.:apps/api/src .venv/bin/python api/build_contracts.py` | PASS（514 schemas / 252 paths / 275 ops / 70 events / 275 fixtures） | 0 | `events/` 無異動 |
| `PYTHONPATH=.:apps/api/src .venv/bin/python scripts/validate_contracts.py` | PASS（14 modules / 275 ops / 514 schemas / 70 events / 499 pos / 514 neg） | 0 | — |
| `PYTHONPATH=.:apps/api/src .venv/bin/python scripts/validate_docs.py` | PASS（14 modules / 275 ops / 241 cases / 182 trace rows） | 0 | — |
| `npm run build --prefix apps/admin` | PASS（3.11s，`dist/assets/index-BkRwZFsX.js`） | 0 | 保留既有 chunk > 500 kB 警告 |
| `node --test --test-concurrency=2 tests/modules/people/*.test.mjs` | **107／0／0**（99.2s） | 0 | 含新增 F1 server-redacted、G6 WorkRow、G8 S21.1 |
| CI 同款 DOM 指令（`apps/admin/tests/...`＋`tests/modules/people/ux5-*.test.mjs`） | **356／0／7**（418.3s） | 0 | 7 筆略過皆為 `# needs hosted Chrome`（1 筆含 `and a loopback server`） |
| `pytest -q qa/test_ux_v4_people.py tests/e2e/ux5_uat/test_people.py`（`task-112`） | **80／0／0**（v4 12/12＋UAT 68/68） | 0 | 同批次初版 `qa/test_ux_v5_people.py` 7/10（3 筆測試斷言修正見下兩列） |
| `pytest -q qa/test_ux_v5_people.py tests/modules/people/test_ux5_subflow_behavior.py`（`task-151`） | **21／1／0**（subflow **12/12**、v5 9/10） | 1 | 唯一失敗為 RBAC 測試 `persona.actor_id` → `persona.principal().actor_id` |
| `pytest -q qa/test_ux_v5_people.py -k test_people_rbac_matrix_matches_openapi_and_enforces_401_403`（`task-178`） | **1／0／0**（85.1s） | 0 | 合算 `qa/test_ux_v5_people.py` **10/10** |
| 非 PG `tests/modules/people/` 全套 9 檔（`task-117`） | **123／1／0**（2338.3s） | 1 | 唯一失敗為修復前 `test_ux5_subflow_behavior.py:145`，已於 `task-151` 複驗 **12/12** 通過；其餘 8 檔 **112/0/0** |
| `pytest -q tests/modules/people/test_ux5_postgres_recovery.py tests/modules/people/test_ux5_postgres_composition.py`（`task-148`） | **46／0／0**（1171.0s） | 0 | PostgreSQL（`pgserver`）實測通過 |
| 本機 14 個變更／新增檔案機敏資訊與 symlink 檢查 | `issues=[]` | 0 | 未觸碰既有環境軟連結 `apps/admin/node_modules` |

- **後端總計（最新狀態合算）**：`qa/test_ux_v5_people.py`（10）＋`qa/test_ux_v4_people.py`（12）＋`tests/e2e/ux5_uat/test_people.py`（68）＋`tests/modules/people/` 11 檔（12 + 112 + 46）＝ **260／0／0**。
- **尚未執行／外部限制**：新候選 SHA 之 hosted CI（含 `ux5-uat` 實機 Chrome `people.mjs`）、Windows Edge 1440×900 實機瀏覽器 UAT（VM 限制）與外部 IdP（`NOT_CONNECTED`）。
