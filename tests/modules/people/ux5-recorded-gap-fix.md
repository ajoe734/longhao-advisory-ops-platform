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
