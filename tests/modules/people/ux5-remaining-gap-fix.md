# UX5-PEOPLE-DEV-14 解除利益衝突前須先完成原申報核定或補正核定

**開發證據**　修正 [UX5-PEOPLE-DEV-12 對照](ux5-subflow-behavior.md)記錄的 **G5** 一項，並同步更正 DEV-13 已修正之 **G9** 標示。接回母卡 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 第 4 節 UC-19-C 步驟 3 與 E01（W02）；G9 標示接回 UC-21-A 步驟 4（W03）。母卡的 `UX5-FOUNDATION` 相依、畫面驗收、外部身分系統撤權（`NOT_CONNECTED`）、整體 UAT 與正式驗收皆保留在 UX5-PEOPLE，其 ledger 的 `NOT_RUN_AT_ACCEPTANCE_SHA` 不因本卡改變。

- 分支：`antigravity2/ux5-people-dev-14`
- 基準：`origin/dev` `e5e42dcd915be1b046c60ebfe775e8c6c50dea1e`（已確認包含 DEV-13 合併提交 `42c45f8030f8e4f1485c67185f4b7bd93b6bbb54`）
- 測試檔：`tests/modules/people/test_ux5_subflow_behavior.py` 實際存在且無 `strict xfail` 標記，因此本卡未修改該測試檔。
- 只使用合成測資與合成授權政策，不直接連線 PostgreSQL；不訂定任何正式訓練時數、申報期限、職責互斥表或權限政策。

## 最新主線缺口重跑結果（G1 至 G16）

在基準 `e5e42dcd915be1b046c60ebfe775e8c6c50dea1e` 擷取 `tests/modules/people/ux5-subflow-behavior.md` 內嵌重現腳本，以 `PYTHONPATH=.:apps/api/src .venv/bin/python -W ignore -` 執行，退出碼 `0`：

```text
G1 (403, 'PEOPLE_CHANGE_DENIED')
G2 (422, 'PEOPLE_VALIDATION_FAILED')
G3 (422, 'PEOPLE_VALIDATION_FAILED') (422, 'PEOPLE_VALIDATION_FAILED') (201, 'requested')
G4 PEOPLE_VALIDATION_FAILED
G8 (422, 'PEOPLE_VALIDATION_FAILED')
G10 (422, 'PEOPLE_VALIDATION_FAILED') (422, 'PEOPLE_VALIDATION_FAILED')
G7 ['analyst', 'analyst_reviewer', 'analyst_signer']
G6 PEOPLE_INSTRUMENT_CONFLICT PEOPLE_ROLE_OUT_OF_SCOPE
G5 requested None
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

與 DEV-12 文件對照：除 **G9** 已由 DEV-13（`42c45f8030f8e4f1485c67185f4b7bd93b6bbb54`）修正而印出 `G9 False` 外，其餘 G1 至 G8、G10 至 G16 均與原表一致。G9 標示將於本卡一併同步更新至 `tests/modules/people/ux5-subflow-behavior.md`。

## 缺口選擇矩陣

依任務優先順序 **UC-21-B → UC-19-A → UC-19-C → UC-21-A → UC-19-B** 逐項檢視能否僅在 people 後端核准範圍內完整修正：

| 優先順序 | 缺口 | 決策 | 原因 |
| --- | --- | --- | --- |
| UC-21-B | 外部 IdP 撤權／會話撤銷 | 不選 | 外部身分系統未連線（`NOT_CONNECTED`），須保留在 UX5-PEOPLE |
| UC-21-B | G6 主管看不到承辦人受阻原因 | 不選 | `PeopleWorkItem` 為 `additionalProperties: false`；`signing_block` 在前端控制主管本人簽署狀態與「開啟簽署」連結，改語意會誤導，加欄位須改共用契約與前端 |
| UC-21-B | G10 停職、系統清單與未完交接清單 | 不選 | 異動種類、`departure` 欄位與回應欄位均受共用契約限定 |
| UC-21-B | G11 送簽後離職且無回呼無法交接 | 不選 | M07 `_signable_version` 僅接受 `ready_to_sign`；只改 people 無法讓接手人送簽，須跨 M07 收回逾期簽署會話 |
| UC-19-A / UC-21-B | G14 客戶、服務與財會工作交接 | 不選 | 屬 `ownership_pool`、`service_cases`、`finance_control`，跨領域模組 |
| UC-19-A | G12 資格與任職異動不通知其他模組 | 不選 | 須改平台事件契約、outbox 與接收端模組 |
| UC-19-C | **G5 原申報未核定或未補正核定即可核准 `clear_conflict` 並解除限制** | **選定** | 缺陷完全位於 `apps/api/src/modules/people/service.py`（`_validate_approval`、`_signing_denial`）與投影排序欄位（`policy.py` `Change`）；不須改 API 契約、前端、RBAC 或其他模組，亦不須自訂正式政策值 |
| UC-19-C | G3 補正關聯、逾期標示與來源比對 | 不選 | 申報欄位由共用契約限定，且申報期限與外部來源待核定 |
| UC-19-C | G4 核定處置種類（揭露／限制／迴避／調查） | 不選 | `PeopleChangeDecision.decision` 由共用契約限定 |
| UC-19-C | G13 時點比對與法遵審查人檢視命中研究 | 不選 | 時點規則待核定；開放法遵查閱待辦與報告須改 RBAC／共用契約／M07 授權邊界 |
| UC-19-C | G15 簽署後新衝突觸發複核 | 不選 | 須建立跨 M07／outbox 的複核工作契約 |
| UC-21-A | G9 複核到期後限時授權仍有效 | 不選（僅同步標示） | 已由 DEV-13（`42c45f80`）修正，本卡只同步更新 `ux5-subflow-behavior.md` |
| UC-21-A | G7 角色互斥檢查 | 不選 | 互斥表待公司核定 |
| UC-21-A | G8 只撤回單筆權限 | 不選 | `revoke` 契約欄位限定為 `role`，前端亦須配合 |
| UC-21-A | G16 核准時不列資格缺口 | 不選 | 核准回應欄位由共用契約限定，且申請與資格先後待核定 |
| UC-19-B | G1 訓練矩陣與員工自助提交 | 不選 | 訓練矩陣待核定，且涉及新資料與角色授權契約 |
| UC-19-B | G2 退回逐項缺漏欄位 | 不選 | `training` 契約欄位與時數標準待核定 |

## 最小重現（修正前）

在基準 `e5e42dcd915be1b046c60ebfe775e8c6c50dea1e` 執行以下命令，驗證原申報尚為 `requested` 與已被退回（`returned` 且無後續核准補正）兩種情況下，核准 `clear_conflict` 都會回傳 `200 approved` 並解除簽署限制：

```bash
PYTHONPATH=.:apps/api/src .venv/bin/python -W ignore - <<'EOF'
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_people import (
    OtherTenant, SIGNER, decide, frozen_report, propose, request_signature, signing_ready, staff, work,
)
from tests.modules.people.test_ux5_effective_authority import SUPERVISOR, change_work


def fresh():
    runtime = PlatformRuntime.bootstrap(authenticator=OtherTenant())
    return runtime, Seeder(TestClient(create_app(runtime)), existing_world(runtime))


for case in ("requested", "returned"):
    _runtime, seed = fresh()
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)
    disclosure = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
    if case == "returned":
        decide(seed, disclosure, reviewer="compliance-supervisor", outcome="return")
    clearance = propose(seed, "clear_conflict", {"disclosure_id": disclosure.body["id"]}, maker="compliance-reviewer")
    result = decide(seed, clearance, reviewer="compliance-supervisor", expect=(200, 409))
    original = next(row for row in staff(seed).body["history"] if row["id"] == disclosure.body["id"])
    block = work(seed, SIGNER, version)["signing_block"]
    sign = request_signature(seed, version, content, etag, expected=(202, 403))
    print(
        case,
        "original_state=", original["state"],
        "clear_decision=", result.status, result.body.get("code", result.body.get("state")),
        "signing_block=", block,
        "request_signature=", sign.status, sign.body.get("code", sign.body.get("status")),
    )
EOF
```

基準 `e5e42dcd915be1b046c60ebfe775e8c6c50dea1e` 輸出（退出碼 `0`）：

```text
requested original_state= requested clear_decision= 200 approved signing_block= None request_signature= 202 pending
returned original_state= returned clear_decision= 200 approved signing_block= None request_signature= 202 pending
```

## 修正前新增測試失敗結果

在尚未修改任何產品程式前，執行 `PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q -ra --tb=short tests/modules/people/test_ux5_remaining_gap_fix.py`（退出碼 `1`）：

- `test_clear_conflict_requires_decided_disclosure_for_both_declaration_kinds[conflict_disclosure]`：FAIL（核准 `clear_conflict` 回傳 `200 approved` 而非 `409`）
- `test_clear_conflict_requires_decided_disclosure_for_both_declaration_kinds[trade_declaration]`：FAIL（核准 `clear_conflict` 回傳 `200 approved` 而非 `409`）
- `test_returned_disclosure_requires_subsequent_approved_correction_before_clearance[conflict_disclosure]`：FAIL（退回後無核准補正時核准 `clear_conflict` 回傳 `200 approved` 而非 `409`）
- `test_returned_disclosure_requires_subsequent_approved_correction_before_clearance[trade_declaration]`：FAIL（退回後無核准補正時核准 `clear_conflict` 回傳 `200 approved` 而非 `409`）
- `test_persisted_legacy_clear_conflict_for_unresolved_disclosure_still_blocks_signing`（單跑 `-k legacy` 驗證，退出碼 `1`）：FAIL（`AssertionError: assert None == 'PEOPLE_INSTRUMENT_CONFLICT'`）
- 其餘 4 項（退回過早 `clear_conflict`、補正後仍含同標的、離職與憑證到期不待交接立即阻擋）於修正前通過，用以確認修正不影響既有行為。

修正前執行既有 `tests/modules/people/test_ux5_subflow_behavior.py tests/modules/people/test_ux5_recorded_gap_fix.py`：24 passed, 0 failed, 0 skipped（192.61s，退出碼 `0`）。

> 修正與完整回歸結果將於產品程式提交後補齊於本檔。
