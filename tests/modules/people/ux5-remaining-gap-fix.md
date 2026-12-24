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

> 修正與完整回歸結果已補齊如下（產品／測試／缺口表版本 `b748a3b3b12538cb0b05706530e4599062588271`）。

## 修正摘要

本卡僅變更核准範圍內的 5 個檔案（`policy.py`、`service.py`、`test_ux5_remaining_gap_fix.py`、`ux5-remaining-gap-fix.md`、`ux5-subflow-behavior.md`），未修改 `apps/admin`、共用契約產生檔、`app.py`、`registry.json`、`rbac-matrix.csv`、`ci.yml` 或其他領域模組：

- `apps/api/src/modules/people/policy.py`：`Change` 新增 `proposed_revision: int = 0` 與 `decided_revision: int = 0`，保留既有歷史快照預設 `0` 之相容性。
- `apps/api/src/modules/people/service.py`：
  - `request_change` 記錄 `proposed_revision = next_revision`（沿用單調遞增的 `projection.revisions[staff_id]`）。
  - `decide_change` 記錄 `decided_revision = projection.revisions[change.staff_id]`。
  - 新增單一共用判斷 `_disclosure_resolved(events, original, now)`：原申報為 `approved` 時須 `decided_at is not None` 且 `_effective_at(original) <= now`；原申報為 `returned` 時須有後續核准的同租戶、同種類（`trade_declaration` 另須同 `period`）且已生效之補正申報；當兩者皆具正數 revision 時以 `candidate.proposed_revision > original.decided_revision` 判斷先後（避免同時刻平手與時鐘回撥），歷史快照無 revision 時退回 `candidate.proposed_at > original.decided_at`。
  - `_validate_approval`（核准 `clear_conflict` 前）：核對 `original.tenant == change.tenant`、`original.staff_id == change.staff_id`、`original.kind in SELF_REPORTS`，並以 `_disclosure_resolved` 擋下未核定或未完成補正核定的解除申請（`409 PEOPLE_DISCLOSURE_NOT_RESOLVED`）。
  - `_signing_denial`：取代原本只看 `clear_conflict` 是否 `approved` 的舊判斷，改由同一個 `_disclosure_resolved` 檢查；即使歷史持久化快照存在修正前核准的 `clear_conflict`，仍維持 `PEOPLE_INSTRUMENT_CONFLICT`。
  - 已以 `git grep` 確認 `apps/api/src/modules/people/` 內無並存新舊兩套 `clear_conflict` 判斷路徑。
- `tests/modules/people/ux5-subflow-behavior.md`：同步標示 **G5**（本卡 `UX5-PEOPLE-DEV-14` 已修正）與 **G9**（`UX5-PEOPLE-DEV-13` `42c45f80` 已修正），並更新內嵌重現腳本之 G5 預期與 G15 前置核定，使腳本與主線實際結果一致。

### 修正版測試調整

- `tests/modules/people/test_ux5_remaining_gap_fix.py` 的 `test_returned_disclosure_requires_subsequent_approved_correction_before_clearance`：
  - 凍結雙時鐘改用 `at(runtime, seed, runtime.people.clock())`，避免在 `signing_ready` 之後把時鐘撥回 `seed.now` 造成已核定資格早於凍結時刻。
  - 將「不同申報種類不得抵用」斷言對稱涵蓋 `trade_declaration` 與 `conflict_disclosure` 兩種類別。

## 修正後最小重現與缺口表重跑

### 1. G5 最小重現（修正版 `b748a3b3b12538cb0b05706530e4599062588271`）

以與上節相同的最小重現命令執行（退出碼 `0`）：

```text
requested original_state= requested clear_decision= 409 PEOPLE_DISCLOSURE_NOT_RESOLVED signing_block= PEOPLE_INSTRUMENT_CONFLICT request_signature= 403 PEOPLE_INSTRUMENT_CONFLICT
returned original_state= returned clear_decision= 409 PEOPLE_DISCLOSURE_NOT_RESOLVED signing_block= PEOPLE_INSTRUMENT_CONFLICT request_signature= 403 PEOPLE_INSTRUMENT_CONFLICT
```

### 2. 更新後 `ux5-subflow-behavior.md` 內嵌腳本（退出碼 `0`）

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

## 修正前後對照與完整驗證結果

產品、測試與缺口表提交為 `b748a3b3b12538cb0b05706530e4599062588271`（環境：Python 3.12.3、主倉庫 `.venv/bin/python`，含 `pgserver`）。所有 Python 測試皆以分段執行並等待結束：

| 命令 | 結果（通過／失敗／略過） | 耗時 | 退出碼 |
| --- | --- | --- | --- |
| 修正前對照：`git archive e5e42dcd apps/api/src/modules` 解壓至暫存目錄並確認 `modules.people.service.__file__` 指向該目錄後，跑 `pytest -q -ra --tb=short tests/modules/people/test_ux5_remaining_gap_fix.py` | 4／5／0（失敗恰為 5 項 G5 案例） | 95.52s | 1 |
| `pytest -q -ra --tb=short tests/modules/people/test_ux5_remaining_gap_fix.py`（`b748a3b3`） | 9／0／0 | 124.83s | 0 |
| `pytest -q -ra --tb=short tests/modules/people/test_ux5_subflow_behavior.py tests/modules/people/test_ux5_recorded_gap_fix.py`（`b748a3b3`） | 24／0／0 | 233.66s | 0 |
| `pytest -q -ra --tb=short tests/modules/people/test_ux5_command_recovery.py tests/modules/people/test_ux5_effective_authority.py tests/modules/people/test_ux5_http_idempotency_headers.py tests/modules/people/test_ux5_http_preconditions.py tests/modules/people/test_ux5_scoped_access.py tests/modules/people/test_ux5_signing_qualification.py qa/test_ux_v4_people.py`（`b748a3b3`） | 102／0／0 | 997.40s | 0 |
| `pytest -q -ra --tb=short tests/modules/people/test_ux5_postgres_recovery.py tests/modules/people/test_ux5_postgres_composition.py`（`b748a3b3`） | 46／0／0 | 544.14s | 0 |
| 合計：`tests/modules/people` 全套＋`qa/test_ux_v4_people.py` | **181／0／0**（無既有或新增略過項） | — | 0 |
| `scripts/validate_docs.py` | PASS（14 modules、240 ops、224 cases、182 trace rows） | — | 0 |
| `scripts/check_public_repository.py` | PASS（2289 files） | — | 0 |
| `scripts/validate_contracts.py` | passed（14 modules、240 ops、407 schemas、64 event contracts、447 pos／475 neg） | — | 0 |

修正前對照（`e5e42dcd`）失敗的 5 項案例（注：初試僅解壓 `apps/api/src/modules/people` 漏了 `modules/__init__.py`，因 Python namespace package 落回當前工作樹而無效；改以 `git archive e5e42dcd apps/api/src/modules` 並斷言 `modules.people.service.__file__` 位於暫存目錄後取得有效對照）：

- `test_clear_conflict_requires_decided_disclosure_for_both_declaration_kinds[conflict_disclosure]`（`200` 而非 `409`）
- `test_clear_conflict_requires_decided_disclosure_for_both_declaration_kinds[trade_declaration]`（`200` 而非 `409`）
- `test_returned_disclosure_requires_subsequent_approved_correction_before_clearance[conflict_disclosure]`（`200` 而非 `409`）
- `test_returned_disclosure_requires_subsequent_approved_correction_before_clearance[trade_declaration]`（`200` 而非 `409`）
- `test_persisted_legacy_clear_conflict_for_unresolved_disclosure_still_blocks_signing`（`None` 而非 `'PEOPLE_INSTRUMENT_CONFLICT'`）

既有略過項目：**無（0 skipped）**。

## 驗收對照（§0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 1. 說明文件列出既有缺口表重跑結果、選定項目與理由 | `tests/modules/people/ux5-remaining-gap-fix.md`、`tests/modules/people/ux5-subflow-behavior.md` | 基準 `e5e42dcd` 逐項重跑 G1–G16，確認 G9 已由 DEV-13（`42c45f80`）修正，其餘仍存在，選定 G5 | 本檔「最新主線缺口重跑結果」與「缺口選擇矩陣」；內嵌腳本於 `b748a3b3` 退出 `0` | 正式訓練時數、申報期限、職責互斥表與權限政策仍為 TBD |
| 2. 選定缺口在修正前從正式 HTTP／服務入口重現失敗並保留命令與輸出 | `service.py::_validate_approval`、`_signing_denial`；HTTP `POST /api/v1/people/changes/{id}/decision`、`POST /api/v1/report-versions/{id}/signature` | `e5e42dcd`：`requested` 與 `returned` 皆回 `200 approved` 且 `signing_block= None`、送簽 `202 pending` → `b748a3b3`：皆回 `409 PEOPLE_DISCLOSURE_NOT_RESOLVED`、`signing_block= PEOPLE_INSTRUMENT_CONFLICT`、送簽 `403` | 最小重現命令（退出 `0`）＋ `git archive e5e42dcd apps/api/src/modules` 跑 `test_ux5_remaining_gap_fix.py`（4 passed／5 failed，退出 `1`） | 合成 SQLite／M07 記憶體儲存與假簽署 provider |
| 3. 修正後同一案例通過且核對終態、版本、稽核紀錄與副作用次數 | `policy.py::Change`、`service.py::request_change`／`decide_change`／`_disclosure_resolved`／`_validate_approval`／`_signing_denial` | `b748a3b3`：拒絕時投影、版本、稽核紀錄、M07 狀態與 outbox 皆不變；核定原申報（或退回後完成補正核定）後核准 `clear_conflict` 回 `200 approved`、`revision=2`、稽核恰增 1 筆 `people.change_approved`，重開 SQLite 終態一致且可送簽 | `test_ux5_remaining_gap_fix.py` 9／0／0（124.83s，退出 `0`，`b748a3b3`） | 正式環境為 PostgreSQL，已另跑 `test_ux5_postgres_*.py`（46／0／0）驗證 `Change` 序列化相容 |
| 4. 未授權角色、本人自核、過期版本遭拒，同命令重送不重複建立資料 | `service.py::request_change`／`decide_change`／`_command`、`repository.py::SQLitePeopleRepository.command` | 提出／核定未授權角色回 `403`、本人自核回 `403 PEOPLE_MAKER_CHECKER`、過期 ETag 回 `412 PEOPLE_VERSION_STALE`、異租戶回 `404`；同鍵同內容重送回 `Idempotency-Replayed: true` 不增列，異內容重送回 `409 PEOPLE_IDEMPOTENCY_CONFLICT` | `test_clear_conflict_requires_decided_disclosure_for_both_declaration_kinds` 2 例於 `b748a3b3` 通過（退出 `0`） | 無 |
| 5. 資格失效或撤權後立即限制受影響操作且不因交接未完而延後 | `service.py::access_principal`／`_signing_denial`／`_authority_denial`／`_disclosure_resolved` | `departure` 與 `credential_expiry` 發生後，即使待辦仍指派給 `SIGNER`，送簽／讀待辦／迴避／查詢資格立即遭拒且不寫入業務變化 | `test_departure_and_qualification_expiry_immediately_block_without_waiting_for_handover` 2 例於 `b748a3b3` 通過（退出 `0`） | 外部 IdP 撤權未連線（`NOT_CONNECTED`），保留於 UX5-PEOPLE |
| 6. 被取代的判斷與呼叫端已移除且模組內沒有新舊兩套路徑 | `service.py::_validate_approval`、`_signing_denial`、`_disclosure_resolved` | 舊的僅查 `clear_conflict.state == "approved"` 集合判斷已原地取代為 `_disclosure_resolved`，無雙軌並存 | `git grep -n "clear_conflict\|_disclosure_resolved\|PEOPLE_DISCLOSURE_NOT_RESOLVED\|PEOPLE_INSTRUMENT_CONFLICT" apps/api/src/modules/people/`（退出 `0`） | 無 |
| 7. 缺口表標示與主線實際結果一致且未放寬任何既有斷言 | `tests/modules/people/ux5-subflow-behavior.md`（UC-19-C 步驟 3、UC-21-A 步驟 4、缺口表 G5／G9、內嵌腳本） | G5 標記已由 UX5-PEOPLE-DEV-14 修正、G9 標記已由 UX5-PEOPLE-DEV-13（`42c45f80`）修正；未放寬任何既有測試斷言 | 內嵌腳本於 `b748a3b3` 退出 `0`（`G5 requested 409 PEOPLE_DISCLOSURE_NOT_RESOLVED PEOPLE_INSTRUMENT_CONFLICT`、`G9 False`）；`test_ux5_subflow_behavior.py` 既有案例全過 | 剩餘未修缺口 G1–G4、G6–G8、G10–G16 均維持原標示 |
| 8. `tests/modules/people` 全套與 `qa/test_ux_v4_people.py` 退出 `0`，新增零略過並另列既有略過 | 分段執行 4 組 pytest 指令 | 9 + 24 + 102 + 46 = **181／0／0**，既有與新增皆零略過 | 各組指令與耗時見上表（全部退出 `0`，`b748a3b3`） | 僅使用合成測資；未執行瀏覽器／`apps/admin` UAT（本卡未改前端） |
| 9. 差異只含核准範圍並由未參與實作與推送者獨立審查且同版 CI 通過 | `git diff --stat e5e42dcd..HEAD`（僅 5 個 `write_scopes` 檔案） | `validate_docs`／`check_public_repository`／`validate_contracts` 全數通過（退出 `0`）；依交接說明第 8 點留在本地乾淨分支待推送與獨審 | 待 Claude2 接續推送本分支並由未參與實作與推送之審查者獨審、觸發同版 hosted CI | 本環境無 GitHub 推送憑證，尚未推送／開 PR／執行 hosted CI |

## 接回母卡與交付狀態

- **原卡與接回位置**：
  - **G5** 接回 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 第 4 節 **UC-19-C 步驟 3 與 E01（W02）**。
  - **G9** 缺口表標示同步接回 **UC-21-A 步驟 4（W03）**。
  - 母卡 `UX5-PEOPLE` 的 `UX5-FOUNDATION` 相依、畫面驗收、外部身分系統撤權（`NOT_CONNECTED`）、其餘未修缺口（G1–G4、G6–G8、G10–G16）及 ledger `NOT_RUN_AT_ACCEPTANCE_SHA` 全部保留。
- **推送與審查交接（依任務說明第 8 點）**：本執行環境沒有 GitHub 推送憑證，已依指示不反覆嘗試推送、不呼叫 `handoff`／`done`。全部變更已提交於分支 `antigravity2/ux5-people-dev-14`（工作樹保持乾淨，僅保留環境軟連結 `apps/admin/node_modules`），請 Supervisor 安排 Claude2 接續推送同一分支，並改派未參與實作與推送的合格審查者執行同版獨立審查與 hosted CI。
