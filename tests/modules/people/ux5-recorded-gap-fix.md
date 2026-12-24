# UX5-PEOPLE-DEV-13 定期複核到期後停止限時授權

**開發證據**　修正 [UX5-PEOPLE-DEV-12 對照](ux5-subflow-behavior.md)記錄的 G9 一項。接回母卡 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 第 4 節 UC-21-A 步驟 4（W03）。母卡相依、畫面驗收、外部撤權與正式驗收都保留在 UX5-PEOPLE，其 ledger 的 `NOT_RUN_AT_ACCEPTANCE_SHA` 不因本卡改變。

- 分支 `claude2/ux5-people-dev-13`，基準 `origin/dev` `2d34b6945754124e747c3e20050a52d30ca67670`，已含 `262249deea9d7060614ab30ed649146dd7ee499a`。
- 只用合成測資與合成授權政策。複核週期、訓練時數、申報範圍與權限矩陣仍為 TBD，本卡沒有訂定任何正式值。

## 缺口清單與選擇

在基準版執行 DEV-12 文件的重現程式（退出 0），G1 至 G16 的輸出都與該文件相同，沒有一項已被修正。DEV-12 沒有以 `xfail` 標示缺口，因此沒有標記需要移除。

依本卡順序 UC-19-A、UC-21-B、UC-21-A 逐項判斷能否只在 people 後端模組內完整修正：

| 順序 | 缺口 | 判斷 | 原因 |
| --- | --- | --- | --- |
| UC-19-A | G12 任職與資格異動不通知其他模組 | 不選 | 需要平台事件契約、outbox 與各模組的接收端 |
| UC-19-A、UC-21-B | G14 客戶、服務與財會工作的交接 | 不選 | 工作與承辦人屬 `service_cases`、`ownership_pool`、`finance_control`，部分尚無負責卡 |
| UC-21-B | G6 主管看不到承辦人受阻的原因 | 不選 | `signing_block` 在畫面上是「本人簽署狀態」，也控制「開啟簽署」連結。改義會誤導主管，另加欄位則違反 `PeopleWorkItem` 的 `additionalProperties: false`，須改共用契約與前端 |
| UC-21-B | G10 停職、系統清單與未完成交接清單 | 不選 | 異動種類、`departure` 欄位與回應欄位都由共用契約限定 |
| UC-21-B | G11 送簽後離職且沒有回呼時無法交接 | 不選 | M07 `_signable_version` 只接受 `ready_to_sign`。只放寬 People 改派，接手人仍無法送簽，須由 M07 收回過期的簽署會話 |
| UC-21-A | G7 角色互斥 | 不選 | 互斥表待核定 |
| UC-21-A | G8 只撤回一筆權限 | 不選 | `revoke` 的欄位由共用契約限定，前端也須提供選擇 |
| UC-21-A | **G9 複核到期後限時授權仍有效** | **選定** | 判斷完全在 `policy.StaffState` 與 `PeopleService._role_state`。期限取自已獨立核准的 `review_due_at`，不需新政策值，回應欄位不變 |
| UC-21-A | G16 核准時不列資格缺口 | 不選 | 核准回應欄位由共用契約限定。改為拒絕核准則需先核定申請與取得資格的先後 |
| 其他 | G1 至 G5、G13、G15 | 不選 | 屬 UC-19-B、UC-19-C，不在本卡的優先範圍。G5 仍是現有流程的行為問題，建議另行安排 |

## 最小重現

人員的定期複核到期後，原限時授權仍可使用，該人還能作為新代理的被代理人。在工作樹根目錄把以下程式由標準輸入交給 `PYTHONPATH=.:apps/api/src python3 -W ignore -` 執行。

```python
from datetime import timedelta

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_people import CHECKER, HR, OtherTenant, approved, iso
from tests.modules.people.test_ux5_scoped_access import (
    DECISION, POLICY, PROXY, SALES, SUBJECT, active, approve, command, path,
)

runtime = PlatformRuntime.bootstrap(authenticator=OtherTenant())
seed = Seeder(TestClient(create_app(runtime)), existing_world(runtime))
service, due = runtime.people, seed.now + timedelta(minutes=10)
service.clock, service.access_policies = lambda: seed.now, {seed.world.tenant_id: POLICY}


def post(actor, route, body):
    return seed.client.post("/api/v1/people" + route, json=body, headers={
        "Authorization": PERSONAS_BY_KEY[actor].authorization, "If-Match": '"1"', "Idempotency-Key": "g9-" + actor})


grant = approve(seed, command(seed))
approved(seed, "review", {"review_due_at": iso(due)}, subject=SUBJECT)
pending = post(HR, path(seed, PROXY), command(seed, delegator=SUBJECT)).json()
service.clock = lambda: due
print("GET /staff/{id} effective_access still lists the grant:", active(seed) == [grant["id"]])
print("has_scoped_grant:", service.has_scoped_grant(
    PERSONAS_BY_KEY[SUBJECT].principal(), role=SALES.role, purpose=SALES.purpose,
    classification=SALES.classification, resource_id=SALES.resource))
result = post(CHECKER, f"/changes/{pending['id']}/decision", DECISION)
print("POST delegation decision:", result.status_code, result.json().get("code", result.json().get("state")))
```

基準版 `2d34b694` 的輸出，退出 0：

```text
GET /staff/{id} effective_access still lists the grant: True
has_scoped_grant: True
POST delegation decision: 200 approved
```

修正版 `b394b046` 的輸出，退出 0：

```text
GET /staff/{id} effective_access still lists the grant: False
has_scoped_grant: False
POST delegation decision: 409 PEOPLE_DELEGATOR_UNAUTHORIZED
```

## 修正

- `PeopleService._role_state` 只在一處判斷複核是否到期，存入 `StaffState.review_expired`。`_qualification_denial` 改讀這個結果，刪除原本只供簽署職務使用的時間比較。
- `StaffState.effective_access` 在複核到期後回傳空集合，本人持有的限時授權與代理因此停止。人員明細的「目前生效」與 `has_scoped_grant` 都讀這個結果。
- `PeopleService._can_delegate` 在被代理人離職或複核到期時一律拒絕，不論其職權來自限時授權、人員目錄或核准的調任。由其授出的代理與待核的新代理因此同時停止。這一項在 `36d32ba2` 只涵蓋限時授權，見[退修 F1](#退修-f1任職職務授出的代理)。
- 代理核准的拒絕碼仍為 `PEOPLE_DELEGATOR_UNAUTHORIZED`，說明文字補上「定期複核」。
- 到期不寫入任何資料。獨立核准新的複核後，原授權只在自己的期限內恢復。

共用契約、前端、`registry.json` 與 `ci.yml` 都沒有變更。

### 保留的界線

- 沒有複核紀錄的人員，非簽署限時授權仍依自身期限有效。是否一律先複核，須等待公司核定。簽署職務維持必須先有複核。
- 複核到期不收回任職核定的一般職務（例如 `analyst`、`sales`），只停止以該職務授出的代理。既有測試 V4 `periodic_review_expiry_cas_and_idempotent_replies` 與 EA `existing_identity_loses_only_the_affected_role_at_expiry` 已固定此行為，是否擴大屬權限矩陣的決定。
- `has_scoped_grant` 只回傳是否有權，目前沒有其他模組的正式路由呼叫它。HTTP 的拒絕原因由代理核准與 M07 送簽兩個入口驗證。

## 退修 F1：任職職務授出的代理

審查對象 `36d32ba27243893c6a120ecd960cd72d2e7664a1`，審查者 Antigravity2，結論為退修。

被代理人的職務若來自人員目錄或調任，`_can_delegate` 走 `origin.roles` 分支直接成立，不經過 `effective_access`，所以複核到期後代理仍有效。原測試的被代理人都持有限時授權，沒有測到這條路徑。

把最小重現程式中 `post` 函式之後的內容換成以下程式即可重現。調任案例另把 `DELEGATOR` 改為 `SUBJECT`，並先執行 `approved(seed, "transfer", {"roles": [SALES.role]}, subject=SUBJECT)`。

```python
DELEGATOR = "sales"
live = approve(seed, command(seed, delegator=DELEGATOR), PROXY)
approved(seed, "review", {"review_due_at": iso(due)}, subject=DELEGATOR)
pending = post(HR, path(seed, "delivery-operator"), command(seed, delegator=DELEGATOR)).json()
service.clock = lambda: due
print("GET /staff/{id} effective_access still lists the delegation:", active(seed, PROXY) == [live["id"]])
print("has_scoped_grant:", service.has_scoped_grant(
    PERSONAS_BY_KEY[PROXY].principal(), role=SALES.role, purpose=SALES.purpose,
    classification=SALES.classification, resource_id=SALES.resource))
result = post(CHECKER, f"/changes/{pending['id']}/decision", DECISION)
print("POST delegation decision:", result.status_code, result.json().get("code", result.json().get("state")))
```

目錄與調任兩種來源的結果相同，兩版都退出 0：

| 入口 | 舊版 `36d32ba2` | 修正版 `bc49a540` |
| --- | --- | --- |
| `GET /staff/{id}` 仍列出該代理 | `True` | `False` |
| `has_scoped_grant` | `True` | `False` |
| `POST /changes/{id}/decision` | `200 approved` | `409 PEOPLE_DELEGATOR_UNAUTHORIZED` |

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令與退出碼 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| F1 | `service.py` `PeopleService._can_delegate` 的第一個拒絕條件加入 `origin.review_expired`。`StaffState.effective_roles` 不變 | T `lapsed_review_stops_delegations_from_an_appointed_role` 兩例（`sales` 目錄職務、`analyst` 調任取得 `sales`）：舊版 2 敗，都在到期後代理仍列為有效處失敗；修正版 2 過 | `python3 -m pytest -q -ra --tb=short tests/modules/people/test_ux5_recorded_gap_fix.py -k appointed_role`，舊版退出 1，修正版退出 0 | 只用合成政策與測資。複核週期與可代理職權仍待核定 |

同一案例也確認：沒有複核紀錄時代理照常有效；到期不寫入資料，也不收回被代理人自己的任職職務；提出人自核續期回 403 且代理仍停止；由另一人核准續期後，原代理恢復，待核代理也可核准。

## 驗收對照

T 為[新增測試](test_ux5_recorded_gap_fix.py)，函式名稱省略 `test_`。

| 驗收項 | 證據 |
| --- | --- |
| 缺口清單、選定項目與理由 | 上節表格 |
| 修正前以正式入口重現 | 最小重現的基準版輸出，退修 F1 的舊版輸出，以及下節的舊版對照 |
| 修正後通過，核對版本、稽核與副作用次數 | T `lapsed_review_stops_a_live_grant_until_an_independent_renewal`：到期前後的投影、命令紀錄與人員版本不變。重新複核後恰好新增申請與核准各一筆，版本由 5 到 7，重開儲存後結果相同 |
| 複核到期影響代理 | T `lapsed_delegator_review_stops_live_and_pending_delegations`（限時授權）、`lapsed_review_stops_delegations_from_an_appointed_role`（目錄與調任職務）、`grant_approved_after_the_lapse_waits_for_the_review` |
| 資格過期、撤權、離職後遭拒並回覆原因 | T `signing_after_authority_ends_is_refused_with_a_reason`（送簽 403，M07 版本、簽署請求、outbox 等不變）、`ended_authority_cannot_back_a_pending_delegation`（代理核准 409，投影與命令紀錄不變） |
| 未授權角色、過期版本、同命令重送 | T `lapsed_review_…`：本人申請 403、提出人自核 403、人資核准 403、申請與核准的舊版本 412。申請與核准重送都只留一筆，重送舊的授權核准不會恢復權限 |
| strict xfail | DEV-12 沒有此標記，不適用 |

送簽四例與撤權、離職的代理核准兩例在基準版即通過，用來確認修正沒有改變既有拒絕，不作為 G9 的重現。

## 驗證結果

產品與測試版本為 `bc49a540`，其後只更新本檔。以下各項都在這個版本重新執行。環境為 Python 3.12.3、pytest 9.2.0、Node 22.23.5。候選完整 SHA、獨立審查與同版 CI 由本卡 handoff 與 PR 記錄。

| 命令 | 結果 | 退出碼 |
| --- | --- | --- |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -ra --tb=short tests/modules/people qa/test_ux_v4_people.py` | 172 過、0 敗、0 略過，2161 秒，含新增 12 例與 PostgreSQL 案例 | 0 |
| 新增測試搭配 `git archive 2d34b694 apps/api/src/modules` 取出的舊模組 | 6 敗、6 過，6 例都在複核到期後仍有權限處失敗 | 1 |
| 新增測試搭配退修候選 `36d32ba2` 的舊模組（同方式取出） | 2 敗、10 過，2 例即 F1 | 1 |
| 以本版模組執行 `qa/test_ux_v4_recovery.py qa/test_ux_v4_shell.py` | 25 過、0 略過 | 0 |
| `npm run build --prefix apps/admin` 後 `node --test --test-concurrency=2 tests/modules/people/*.test.mjs` | 93 過、0 略過。測試需要先建置 `apps/admin/dist` | 0 |
| `scripts/validate_docs.py`、`scripts/check_public_repository.py`、`scripts/validate_contracts.py` | 通過 | 0 |

## 待 Supervisor 處理

`tests/modules/people/ux5-subflow-behavior.md` 不在本卡寫入範圍，內容未更動。其中 UC-21-A 步驟 4 與 G9 列仍寫「非簽署職權不受複核期限約束」，重現程式的 G9 在修正後會印出 `False`。該檔記錄的是 DEV-12 當時版本，若要標示 G9 已由本卡修正，請補上此路徑的寫入範圍。DEV-12 的測試不需修改，全套已通過。
