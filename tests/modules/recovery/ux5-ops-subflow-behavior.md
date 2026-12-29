# UX5-OPS-DEV-25　UC-21-C 至 G 子流程逐案行為驗證

接回 [UX5-OPS 工作包](../../../project/ux-v5-workpackets/UX5-OPS.md)第 4 節的 UC-21-C 至 G，對應 W01、W02、W04、W05。原卡 UX5-OPS 的狀態、候選與外部驗收不變。

> **更新**：本文是 `ca809e94` 當時的結果。G1 至 G18 的現況、修正與剩餘條件以[原卡驗收對照](ux5-ops-acceptance.md)為準，下表與重現程式保留原文。

**十五案都有實際測試，但對照規格仍有十八項產品缺口（G1 至 G18），不能視為十五案全部驗收通過。** 建議先處理三項：

- G1：資安、個資與供應商三類事件未登錄正式目錄，正式組裝下所有命令都失敗。
- G18：用較早的備份還原後，備份之後已送出的交付會再送一次。
- G6：執行圍堵的人可以自己驗證修復，事件隨即顯示完成。

本卡新增測試與本文，並把測試檔登錄到 PostgreSQL 16 的 CI 清單，未改產品程式或契約。開工時 `tests/modules/recovery` 沒有同等的十五案對照。既有測試驗的是元件邊界，本卡沿用其設施，不重寫。

## 版本與執行結果

- 分支 `claude2/ux5-ops-dev-25`，已正常合併 `origin/dev@274c02c4d09fea657f6d9ec00fad07b272385f8f`，含 `e473ef72d41cdaac74a100a8aac4aa52005e5c7e` 與 PR #494 的 `9f242240df8eeb9b8d04905d643dabf1c0956235`。
- 測試實跑版 `ca809e942bc9bb0c875bbb10c04117af43b0fa72`，其後只提交本文。候選完整 SHA 記於 [PR #496](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/496) head 與 handoff 的 `candidate_sha`。
- 前一候選 `3fda665292e311d3f0183fa38ba6114b0cbe7517` 的 `ux5-uat` 失敗，原因見下方「CI 登錄」。其結果不沿用。
- 環境為本 VM，Python 3.12.3、pytest 9.2.0、`pgserver` 內附的 PostgreSQL 16.2。全用合成資料。資料庫只在臨時目錄以 Unix socket 開啟，用完刪除。未啟動產品伺服器、瀏覽器或 Compose。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
# T：本卡新增案例
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/recovery/test_ux5_ops_subflow_behavior.py
# R：模組全套，含 T
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/recovery
# Q：既有 v4 恢復案例
python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_recovery.py
# P：PostgreSQL 16 清單盤點
python3 -m pytest -q -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py::test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests
# G：缺口重現，由本文末段取出，不屬於版本庫測試
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/recovery/ux5-ops-subflow-behavior.md > /tmp/ux5_ops_gaps.py
PYTHONPATH=$PYTHONPATH:tests/modules/recovery python3 -m pytest -q --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_ops_gaps.py
```

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 說明 |
| --- | ---: | ---: | ---: | ---: | --- |
| 基底 R | 0 | 739 | 0 | 18 | 未加本卡案例，在原基底 `e90f23f6` 執行。合併的 `274c02c4` 未改 `tests/modules/recovery`、`apps/api`、`scripts` 或 `qa` |
| T | 0 | 16 | 0 | 0 | 十五個函式，G-E02 分已接受與逾時兩例 |
| R | 0 | 755 | 0 | 18 | 含 T 的 16 例，略過項與基底相同 |
| Q | 0 | 16 | 0 | 0 | 無 |
| P | 0 | 1 | 0 | 0 | 補登前退出 1，見下節 |
| G | 1 | 0 | 18 | 0 | G1 至 G18，全部在規格斷言處失敗 |

略過的 18 項是既有的 hosted 限定 PostgreSQL 案例，**本機未驗**。本卡新增案例沒有 `skip` 或 `xfail`。

補登前的版本 `6582283a` 另在測試行程內替換產品函式，做了 13 種破壞，對應案例全部轉為失敗：未知退款未查原筆就重送、略過版本比對、略過異人核准、範圍未明仍可核准、通知未達仍算完成、更正不需新版本、略過本人驗證、副本未確認就可回覆、退出只列最後一版、條款不足仍可核准、停止付款當作退出證明、略過備份雜湊、未知交付直接重送。C-N01 與 G-N01 沒有做破壞測試。產品檔案沒有修改。

### CI 登錄

G-E02 會啟動 PostgreSQL，因此本卡測試檔必須列入 `pg16-module-storage` 的 `TARGETS`。[ci.yml](../../../.github/workflows/ci.yml) 只新增這一行，55 檔變 56 檔。[UX5 UAT 說明](../../e2e/ux5_uat/README.md) 的盤點同步更新。

| 檢查 | 補登前 | 補登後 `ca809e94` |
| --- | --- | --- |
| P（本機） | 合併 dev 後失敗，`unregistered` 只列本卡測試檔，`stale` 為空 | 通過 |
| hosted `database-runtime-and-isolation` | 未執行本卡檔案 | 本卡檔案 16 例全過，含 G-E02 的已接受與逾時兩例，0 略過。全部 56 檔共 1486 例，0 失敗、0 略過 |
| hosted `ux5-uat` 的離線套件 | 前一候選 1 失敗、1170 通過。未登錄三檔，除本卡外的兩檔已由 PR #494 補登 | 1171 通過 |

hosted 結果來自 [run 51498082327](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51498082327)，服務庫與 initdb 叢集都是 PostgreSQL 16.16。JUnit 在 artifact `pg16-module-storage-51498082327-1`，保留 14 天。這是實跑版的結果，最終候選的 CI 另由候選流程記錄。

本機 `tests/e2e/ux5_uat` 全套為 1167 通過、4 失敗，都因子行程找不到 pytest。把虛擬環境加入 PATH 後，其中 3 例通過。剩下的 `test_checkout_and_pair_across_tool_product_and_mixed_commits` 以符號連結呼叫 `python3`，本機虛擬環境無法支援，該例在上述 hosted 工作通過。

## 十五案對照

測試名稱省去 `test_`，都在 [test_ux5_ops_subflow_behavior.py](test_ux5_ops_subflow_behavior.py)。「已符合」只指所列行為。

| 案例 | 本卡測試 | 已符合 | 需修改 | 缺 |
| --- | --- | --- | --- | --- |
| UX5-UC-21-C-N01 | `c_n01_an_unknown_refund_finishes_from_its_original_without_a_second_effect` | 查原筆、交接、覆核，驗證回呼後才完成。出款一次、分錄一筆、權益不變 | 無 | G2、G3 |
| UX5-UC-21-C-E01 | `c_e01_an_unavailable_result_stays_unknown_and_keeps_its_amount_blocked` | 維持未知，已用額持續阻擋超額退款。即使呼叫者誤稱未執行，也只查原筆而不再出款 | 無 | G2 |
| UX5-UC-21-C-E02 | `c_e02_a_stale_version_never_replaces_the_newer_decision` | 舊版 412，較新的交接決定保留，重讀後才可續行 | G4 | 無 |
| UX5-UC-21-D-N01 | `d_n01_containment_repair_and_notification_each_need_their_own_evidence` | 圍堵、保全、異人核准、修復、通知各需證據，分軸完成 | G1、G6 | G5 |
| UX5-UC-21-D-E01 | `d_e01_an_unknown_scope_is_never_reported_as_recovered` | 已知與待查分列，不能核准或完成。新版不改原判斷 | G1、G7 | 無 |
| UX5-UC-21-D-E02 | `d_e02_a_failed_repair_or_unknown_notice_stays_open_until_both_are_verified` | 修復失敗或通知未達都不完成，失敗紀錄保留，只查原通知 | G1 | 無 |
| UX5-UC-21-E-N01 | `e_n01_a_correction_adds_a_version_and_keeps_the_advice_it_was_based_on` | 更正產生新版，建議依據保留，送達後才給客服結果 | G1 | G5 |
| UX5-UC-21-E-E01 | `e_e01_an_unverified_person_or_scope_gets_no_data_until_it_is_supplemented` | 身分或範圍不明時不建立處理與回覆，補正後同案續行，受理時間不變 | G1 | G8 |
| UX5-UC-21-E-E02 | `e_e02_retained_data_and_unconfirmed_copies_are_never_reported_as_deleted` | 逐類列保留理由，副本未確認不能回覆，不宣稱已刪除 | G1 | G9 |
| UX5-UC-21-F-N01 | `f_n01_a_wider_scope_is_reassessed_and_exit_covers_every_approved_version` | 擴大範圍後舊核准失效並重評，退出涵蓋每個核准版本 | G1、G10 | G5、G11 |
| UX5-UC-21-F-E01 | `f_e01_insufficient_terms_block_access_until_a_new_assessment_is_approved` | 條款不足不得接入，新評估核准後才可用，原評估仍保存 | G1 | G12 |
| UX5-UC-21-F-E02 | `f_e02_exit_stays_open_while_any_deletion_or_revocation_is_unproven` | 缺任一證明都不完成退出，停止付款不算刪除證明 | G1 | G13 |
| UX5-UC-21-G-N01 | `g_n01_restored_copies_match_and_keep_permissions_without_publishing_again` | M10 與 People 還原後逐項相符，撤銷的權限不恢復，不重複發布 | 無 | G14、G15、G17 |
| UX5-UC-21-G-E01 | `g_e01_a_damaged_batch_is_named_and_another_recovery_point_is_verified` | 指出損毀或缺少的檔案，改用另一份備份可驗證，原損毀批次不變 | 無 | G14、G16 |
| UX5-UC-21-G-E02 | `g_e02_a_restored_delivery_is_checked_with_the_provider_and_never_sent_again`，已接受與逾時各一 | 交付資料經 `pg_dump` 還原到新庫，已送出者不重送，未知者先查原筆 | G18 | G17，核准後還原並換鍵會重複退款 |

直接相關的既有測試：C 為 [test_ux5_command_recovery.py](test_ux5_command_recovery.py) 與 v4 案例，含簽署與交付。D、E、F 為各自的 `*_http.py` 與 [test_ux5_governance_composition.py](test_ux5_governance_composition.py)。G 為三個 `*restore_drill.py`。C-E02 的草稿保留與新舊差異由 [ux5-command-recovery.test.mjs](ux5-command-recovery.test.mjs) 的 `412 preserves the handoff draft until comparison and explicit confirmation` 驗證，本卡未重跑該檔。

## 驗收項目與核對方式

| 驗收 | 核對內容 |
| --- | --- |
| 正式入口，不改寫狀態 | C、D、E、F 的狀態變更都經 `create_app` 掛載的 HTTP 路由，讀回也用 GET。G 用演練命令、其備份與還原函式及 M09 正式 host。只有計數、F-E01 的原評估與資料列比對直接讀取儲存 |
| 結果未知與版本衝突 | C-E01、C-E02、D-E02、F-E02、G-E02 |
| 副作用次數 | D、E、F 每個成功命令恰好增加一版、一筆稽核、一則事件。被拒命令不增加版本與事件，403 另留一筆拒絕稽核。C 核對出款呼叫與分錄次數，G-E02 核對送出次數為零 |
| 未授權角色遭拒 | C：業務、平台管理、退款服務。D：業務、客戶作業員，另拒絕自行核准。E：業務、客服、法遵主管受理，另拒絕承辦核准。F：業務、客戶作業員，另拒絕自行核准。G：還原後的非承辦業務、跨租戶、已撤權者，以及業務與財務讀取交付 |

模擬範圍：外部供應商、證據來源、回執與案件職權都是本機替身。D、E、F 使用含三個提案事件的暫存目錄，屬於**預演**，不代表正式組裝可用（G1）。G-E02 沿用的 M09 種子沒有上游簽章與受眾資料，因此還原時恰有四個 `publication` 外鍵無法重建。測試只容許這四個，其他還原錯誤都會失敗。

## 缺口

G1 至 G18 都以末段程式在實跑版重現。每例斷言規格預期，因此**目前全部失敗**，修好後應轉為通過。新欄位、動作與路徑名稱只作示意，由契約負責人決定。

`recovery/` 指 `apps/api/src/modules/recovery/`。

| 編號 | 分類 | 輸入 | 實際輸出 | 規格預期 | 根因與建議修正檔案 |
| --- | --- | --- | --- | --- | --- |
| G1（D、E、F） | 需修改 | 用正式事件目錄送出三類案件的第一個命令 | 三者皆 500 `EVENT_CONTRACT_NOT_REGISTERED` | 命令成功並保存事件 | 事件仍是提案。`events/registry.json`、`events/schemas/`、`api/openapi.yaml`，依 `database/proposals/ux-v5/ops/` 的三份 HTTP 契約。DEV-20 已記錄 |
| G2（C-N01、E01） | 缺 | 查得原結果後提出恢復方案 | 422 `RECOVERY_ACTION_INVALID` | 可選補回執、重播、修資料或人工處置，並送核、結案與記錄根因 | `recovery/http.py` `ActionInput`、`recovery/service.py` `_handle_command` 只有查詢與交接 |
| G3（C-N01） | 缺 | 查付款、發布與 LegendFlow 同步的恢復清單 | 三者皆 422 | 各類未知結果都可在同一工作台處理 | `recovery/sources.py` `READ_ROLES`、`RecoverySources` 只有簽署、交付、退款 |
| G4（C-E02） | 需修改 | 操作者讀到「未知」後，原退款由回呼改為「失敗」，再用舊版本交接 | 200，交接成立 | 412，要求重讀 | `recovery/service.py` `_view`、`act` 的版本只計調查紀錄，不含原業務版本 |
| G5（D、E、F） | 缺 | 開啟三類案件的清單 | 三者皆 404，只能輸入 UUID 查單筆 | S21.2、S21.3 左側清單可找到待辦 | `recovery/security_incident_http.py`、`privacy_http.py`、`vendor_http.py` 沒有清單路由 |
| G6（D-N01） | 需修改 | 同一人圍堵後再驗證修復 | `complete` 為 `true` | 驗證由另一人執行 | `recovery/security_incident.py` `_record` 的 `verify` 只看授權，未比對圍堵者 |
| G7（D-E01） | 需修改 | 圍堵後影響範圍擴大，重新評估 | `contained` 變為 `false` | 原圍堵仍有效時持續顯示，並標示新範圍待補 | `security_incident.py` `_axes` 只看最新版本。原紀錄仍在調查明細。呈現方式待資安核定 |
| G8（E-E01） | 缺 | 身分未驗，客服查原案 | 只有 `needs_supplement`，沒有待補項目 | 客服可告知請求者要補什麼 | `recovery/privacy.py` `case_view`。限回傳項目代碼，不含證據 |
| G9（E-E02） | 缺 | 回覆完成後保存期屆滿，再處理保留的契約資料 | `refresh` 為 409 `PRIVACY_ALREADY_PROCESSED`，`assess` 為 409 `PRIVACY_ASSESSMENT_UNAVAILABLE` | 到期後按政策再處理 | `privacy.py` `_require_unprocessed`、`_assessment_material`。保存期限依 OPS-02 核定 |
| G10（F-N01） | 需修改 | 同一供應商與服務用另一案號再送審 | 200，狀態 `review` | 先連既有供應商，避免重複採購 | `recovery/vendor.py` `_validate_submission`。`vendor_ports.py` 只在註解要求來源唯一 |
| G11（F-N01） | 缺 | 核定後讀取範圍的到期日 | 沒有到期欄位，核准不會到期 | 到期前重評續約 | `vendor_ports.py` `VendorScope`、`vendor.py` `eligible` |
| G12（F-E01） | 缺 | 退回補件並重送後，讀取原評估 | 回應沒有原評估，只存在內部狀態 | 原評估可查 | `vendor.py` `view` 只回傳最新提案 |
| G13（F-E02） | 缺 | 退出證明一直不齊，轉事故處理 | 422 `VENDOR_INPUT_INVALID` | 必要時轉事故 | `vendor.py` `_FIELDS`。與 UC-21-D 銜接 |
| G14（G-N01、E01） | 缺 | 尋找演練的申請與核准入口 | 沒有任何路由。演練只能由命令列執行，不記名、無核准，也不能選復原點 | 維運選範圍與復原點，核決人核定，獨立驗證 | `scripts/recovery_drill.py` `main`、`run_drill`，另需 `recovery/` 新增服務與路由 |
| G15（G-N01） | 缺 | 讀取成功報告的 RTO、RPO 目標 | 只有實測毫秒，沒有目標或「目標未核定」 | 實測與核定目標比較，未核定時明示 | `recovery_drill.py` `run_drill`。數值依 OPS-01 核定，不可自訂 |
| G16（G-E01） | 缺 | 讀取損毀備份的失敗報告 | 只有檔名原因，沒有復原點、批次雜湊或損失窗口，也不保存 | 原失敗、批次與損失窗口可查 | `recovery_drill.py` `main` 的 `DrillError` 分支 |
| G17（G-N01、E02） | 部分通過 | 演練財務資料 `--source finance` | PostgreSQL 真實備份還原後，供應商付款與同鍵退款各送一次。核准後送出前的備份換鍵會退款兩次 | 還原後任何重試都不得重複出款 | [UX5-OPS-DEV-29 演練](ux5-finance-restore-drill.md)。`execute_refund` 從未保存原鍵的版本接受新鍵，交 Supervisor 接 UX5-REFUND |
| G18（G-E02） | 需修改 | 交付排入佇列後備份，之後才送出，再由備份還原並執行 worker | 查詢 0 次，**再送出 1 次** | 先向通路核對原結果 | `apps/api/src/modules/legendflow_delivery/service.py` `process_job` 只在狀態為未知時先查。還原後需先封鎖送出並全數核對。沿用同一冪等鍵，通路若會去重可減輕影響 |

## 未執行與保留給原卡

- 治理資料的 `pg_dump` 還原（`test_ux5_governance_restore_drill.py`）及多連線案例限定 hosted 工作，**本機未執行**，計入上表略過數。
- 刪除只到預覽。OPS-02 核定前不啟用實際刪除，不列為缺口。
- S21.2、S21.3 畫面整合、瀏覽器驗證、真實供應商與通知回執、正式備份與跨模組還原，以及最終驗收都留在 UX5-OPS。
- 同版 hosted CI 與 Claude 獨審由候選流程記錄，本文不預填。合併後由 Supervisor 依缺口表續派。

## 缺口重現程式

```python
import json
from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4

from fastapi.testclient import TestClient

from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import iso
from longhao_platform.types import utc_now
from modules.legendflow_delivery.ports import FakeChannelSendPort
from qa.test_ux_v4_recovery import QUEUE, act, platform
from scripts import recovery_drill as drill
from test_ux5_governance_composition import (
    CHECKER, CONTRACT, INCIDENT, OWNER, PRIVACY, REVIEWER, VENDOR, auth, incident_catalog, local_state, post,
    privacy_catalog, proposal_config, sources, vendor_catalog,
)
from test_ux5_ops_subflow_behavior import (
    OPERATOR, cluster, copied, desk, drilled, incident, m09, pg, privacy, refund, vendor,
)


def test_g1_the_official_registry_accepts_governance_commands(sources):
    runtime = sources.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        seen = [post(client, f"{root}/{uid}", auth(who), body) for root, uid, who, _, body in sources.cases]
    assert [row.status_code for row in seen] == [200] * 3, [row.json()["code"] for row in seen]


def test_g2_a_recovery_plan_can_be_proposed_for_approval(refund):
    found = refund.act(refund.read(), OPERATOR)
    response = act(refund.client, "refund", found, OPERATOR, "propose_plan", plan="attach_receipt")
    assert response.status_code == 200, response.text


def test_g3_payments_publications_and_sync_have_recovery_cases(platform):
    client, _ = platform
    seen = {kind: client.get(QUEUE, params={"kind": kind}, headers=auth(who)).status_code for kind, who in (
        ("payment", OPERATOR), ("publication", "compliance-reviewer"), ("legendflow_sync", "delivery-operator"))}
    assert set(seen.values()) == {200}, seen


def test_g4_a_change_of_the_original_makes_the_held_version_stale(refund):
    held = refund.act(refund.read(), OPERATOR)
    refund.seed.call("payment-adapter", "POST", "/webhooks/refunds", {
        "event_id": str(uuid4()), "refund_id": refund.uid, "provider_refund_ref": "synthetic-original",
        "status": "failed", "amount": refund.amount, "provider_occurred_at": iso(utc_now()),
        "evidence_asset_id": refund.seed.asset("synthetic failed callback").asset_id,
    })
    assert (held.json()["state"], refund.read().json()["state"]) == ("unknown", "failed")
    response = act(refund.client, "refund", held, OPERATOR, "handoff", reason="provider_confirmation_required")
    assert response.status_code == 412, (response.status_code, response.json()["domain_state"])


def test_g5_each_workbench_lists_its_own_cases(sources, desk):
    client = desk(INCIDENT, uuid4(), REVIEWER).client
    seen = {path: client.get(path, headers=auth(who)).status_code
            for path, who in ((INCIDENT, REVIEWER), (PRIVACY, OWNER), (VENDOR, CONTRACT))}
    assert set(seen.values()) == {200}, seen


def test_g6_the_person_who_contained_an_incident_cannot_verify_its_repair(incident, sources):
    sources.grant(REVIEWER, incident.uid, "verify")
    incident.assess()
    incident.prove("contain", "contained")
    incident.prove("preserve", "preserved")
    incident.prove("approve", "approved", CHECKER)
    incident.prove("verify", "passed", REVIEWER)
    assert incident.lookup("delivered")["complete"] is False


def test_g7_containment_stays_visible_when_the_scope_grows(incident):
    incident.change(unresolved=("groups",))
    incident.assess()
    incident.prove("contain", "contained")
    incident.change(revision=2, groups=("fixture-group", "vendor-log-group"), unresolved=())
    assert incident.assess()["contained"] is True


def test_g8_the_service_case_names_what_the_requester_must_supplement(privacy):
    privacy.change(verified_subject_id=None)
    privacy.desk.act(OWNER, "receive")
    assert privacy.case().get("missing") == ["identity"], privacy.case()


def test_g9_data_is_handled_again_once_its_retention_ends(privacy):
    contract = privacy.item("contract", purpose="service", retention="retain")
    privacy.change(kind="delete", scope=(privacy.item("contact"), contract))
    privacy.desk.act(OWNER, "receive")
    privacy.approved()
    privacy.desk.act(OWNER, "process")
    privacy.observe(privacy.pending("deletion_preview", "contact"), "confirmed")
    privacy.answered()
    privacy.change(scope=(privacy.item("contact"), replace(contract, retention="clear")))
    seen = [post(privacy.desk.client, privacy.desk.path, auth(who), {"action": action}, version=privacy.desk.version,
                 key=str(uuid4())) for who, action in ((OWNER, "refresh"), (REVIEWER, "assess"))]
    assert 200 in [row.status_code for row in seen], [row.json()["code"] for row in seen]


def test_g10_the_same_vendor_service_is_not_approved_twice(sources, desk, vendor, monkeypatch):
    vendor.submit()
    vendor.approve()
    first, other = vendor.source.source, uuid4()
    second = replace(first, engagement_id=other)
    terms = replace(vendor.source.terms, engagement_id=other, scope_digest=second.digest, assessment_id=uuid4())
    monkeypatch.setattr(vendor.source, "scope", lambda tenant, uid: second if uid == other else first, raising=False)
    monkeypatch.setattr(vendor.source, "assessment", lambda *args: terms if args[1] == other else vendor.source.terms)
    sources.grant(CONTRACT, other, "view", "submit")
    response = post(vendor.desk.client, f"{VENDOR}/{other}", auth(CONTRACT),
                    {"action": "submit", "scope_digest": second.digest}, key=str(uuid4()))
    assert response.status_code == 409, response.text


def test_g11_an_approved_scope_states_when_it_expires(vendor):
    vendor.submit()
    scope = vendor.approve()["scope"]
    assert "valid_until" in scope, sorted(scope)


def test_g12_the_returned_assessment_can_still_be_read(vendor):
    vendor.source.evaluate(exit=None)
    first = vendor.submit()["assessment"]["assessment_id"]
    vendor.source.evaluate()
    assert first in json.dumps(vendor.submit())


def test_g13_an_unproven_exit_can_be_escalated_to_an_incident(vendor):
    vendor.submit()
    vendor.approve()
    vendor.desk.act(CONTRACT, "begin_exit")
    response = post(vendor.desk.client, vendor.desk.path, auth(CONTRACT), {"action": "escalate"},
                    version=vendor.desk.version, key=str(uuid4()))
    assert response.status_code == 200, response.text


def test_g14_a_drill_is_requested_and_approved_by_named_roles(platform):
    client, _ = platform
    paths = [path for path in client.app.openapi()["paths"] if "drill" in path or "backup" in path]
    assert paths


def test_g15_a_report_compares_the_result_with_the_approved_target(capsys):
    report = drilled(capsys)
    assert {"rto_target", "rpo_target"} <= set(report), sorted(report)


def test_g16_a_failed_batch_reports_its_recovery_point_and_loss_window(capsys):
    report = drilled(capsys, "--fault", "corrupt-db", code=1)
    assert "recovery_point_utc" in report, report


def test_g17_a_payout_store_can_be_backed_up_and_restored(capsys):
    assert drill.main(["--source", "finance"]) == 0, capsys.readouterr().err


def test_g18_a_delivery_sent_after_the_backup_is_looked_up_before_sending(pg):
    channel = FakeChannelSendPort()
    live = m09._host(pg.dsn, channel_send=channel)
    live.service(environment="test").dispatch_publication(m09.TENANT, m09.PUBLICATION_X, correlation_id=str(uuid4()))
    dsn, _ = copied(pg)
    live.dispatch_worker(environment="test").run_once("after-backup", m09.TENANT)
    channel.send, channel.lookup = Mock(wraps=channel.send), Mock(wraps=channel.lookup)
    m09._host(dsn, channel_send=channel).dispatch_worker(environment="test").run_once("restored", m09.TENANT)
    assert (channel.lookup.call_count, channel.send.call_count) == (1, 0)
```
