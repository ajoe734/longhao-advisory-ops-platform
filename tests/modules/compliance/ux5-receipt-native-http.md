# UX5-COMPLIANCE-DEV-6｜法遵命令收據的標準 HTTP 入口

在 [M14 路由](../../../apps/api/src/modules/compliance/http.py) 接入 `POST /api/v1/compliance/command-receipts:lookup`。以 [TestClient 回歸](test_ux5_receipt_native_http.py) 驗證合成身分和記憶體收據。原卡 [UX5-COMPLIANCE](../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md) 保留整合與外部驗收責任，未變更其狀態及候選。

## 版本與接線

- Codex 在 `codex/ux5-compliance-dev-6` 實作。起點及同步時的 `origin/dev` 皆為 `499bd658389fab981535ce327860f20e2c9b5293`。已確認包含 [DEV-4 收據服務](ux5-command-receipts.md)（#214，合併 `210a146684b0a8039736677f3271baf5b0d871bc`）與 [DEV-5 消費端](ux5-receipt-consumer.md)（#293，合併 `e9dc3ee762be0d3509bbc578daaa632c4ebd1680`）。
- [契約提案 §1–2](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md) 的五欄 JSON 對應 [ComplianceApi.lookupReceipt](../../../apps/admin/src/features/compliance/api.ts)。只收 `operation`、`aggregate_id`、`expected_version`、`idempotency_key`、`payload`。原鍵與本文留在 JSON，不需要業務寫入標頭。CREATE 以身分和原鍵推導 UUIDv5，版本 0。素材其餘動作取原 If-Match，制度兩命令取原 If-Match 減 1。
- `PlatformRuntime.bootstrap` → `compliance.http.register` → `create_app` 掛載既有 router。`lookup_receipt` 僅呼叫既有 [ComplianceService.lookup_command_receipt](../../../apps/api/src/modules/compliance/service.py) 查核命令。角色、物件、獨立核決、歷史證據比對及 [InMemoryAtomicStore.receipt](../../../apps/api/src/longhao_platform/store.py) 同鎖讀取均沿用原實作。沒有新增帳本、開關或重送路徑。
- 產品碼定版 `637e57637795c41cc01b1a0b65e01d73bca22abc`。最終測試提交 `2f78f68c353187d4cb3d4729f4aa336690cfcf56`。之後僅補本證據。正式候選完整 SHA 以本卡 handoff 和 PR head 對照，不能以測試提交或合併 SHA 替代。

## 驗收與重現結果

| 觸發與驗收 | 原始碼及測試依據 | 舊版與修正結果 | 檢查及限制 |
| --- | --- | --- | --- |
| 建立已提交但回應遺失 | `register.lookup_receipt`、`test_lost_create_response_on_standard_app` | 舊版建立 201，查原 404。新版不取建立回應的 ID 即可查回 200，原生路由只登錄一次 | A、B。未另掛路由。合成附件 |
| 七命令查回原收據 | `test_all_seven_commands_return_the_original_commits`、[DEV-4 fixture](test_ux5_command_receipts.py) | 原本只有服務可讀。新版依原鍵查回 CREATE、REVISE、SUBMIT、DECIDE、USE、PROPOSE、POLICY_DECIDE 共 11 筆，含退回、核准、撤回。核對原事件 ID、指紋、歷史結果及空的 `allowed_actions`。制度公開版誤作命令版時維持未知 | B、C。歷史核准不授予當下權限 |
| 同本文不同鍵序、錯版、異文、未命中 | `mutate` 與查原共用 `_COMMAND_SCHEMAS`、`_command_payload`。見 `test_wrong_or_incomplete_proof_is_indistinguishable_from_a_miss` | 先驗原 schema，再修剪頂層字串。鍵序與合法首尾空白等價。列舉值多空白、超長、改內文、錯物件、操作、鍵、版次或缺欄皆只回 200 `{"kind":"unknown"}` | B。沿用 `canonical_command_json`，未保存 HTTP 原始位元組 |
| 未登入、撤權、非人員、跨人、跨租戶 | `principal` 經 `runtime.authenticator` 和 People，服務再以 `_current_principal` 核對。見 `test_issuer_identity_and_roles_cannot_be_supplied_in_proof`、`test_live_people_change_blocks_same_identity` | 未登入 401。停用、非 human、僅稽核、錯角色及一般審查員查撤回 403。People HTTP 異人核准調職或離職後，同一憑證由受理轉 403。同角色換人、同人換租戶、本文夾帶身分皆不揭露結果 | B。合成 issuer，真實 IdP 未驗 |
| 未送出、失敗、缺證與零寫入 | `test_unsent_and_failed_submissions_never_dispatch_on_lookup`、`test_missing_receipt_or_revision_evidence_stays_unknown`、共用 `lookup` | 未送出、409、412、缺收據、缺事件、聚合或歷史回應缺版次摘要皆未知。還原證據後重查可受理。每次查原前後逐值比對聚合、收據、稽核、outbox、inbox，均無變動。委派原方法的 spy 逐次確認 `CommandBus.execute` 零呼叫 | B、C。限本次記憶體 store。共用 [correlation_middleware](../../../apps/api/src/longhao_platform/http.py) 仍會在合成 POST 後呼叫 `world.tick()`，未驗其他模組有待處理工作時的全域靜止 |
| 禁止快取與錯誤內容 | 同一 middleware、`platform_error`、`lookup` | accepted、unknown、JSON 語法錯誤 400、401、403 皆為 `Cache-Control: no-store`。錯誤有關聯 ID，未回傳收據、本文或歷史結果 | B。未修改共享 middleware |
| 獨審、CI 與接回 | 本卡 candidate lifecycle | 交接時待 Antigravity 唯讀獨審及 GitHub bus 同版 CI、合併 | 合併後由原流程記錄 candidate、review、CI 和 merge SHA，母卡驗收另列 |

## 可重跑檢查

從工作樹根目錄執行。Python 3.12.3、pytest 9.2.0、Node 22.23.5。A 的失敗是修前重現。B、C 與 D 合計 202 個不同案例通過，0 失敗、0 略過。窄測重跑及互通探測不重複計數。

| 檢查 | 執行版本 | 結果 |
| --- | --- | --- |
| A 最小重現 | 在基準上新增測試，錨點 `2df85b6e43c5a65ab1b98f887aaadd4564279c47`。再把最終測試單檔放入基準的暫存匯出 | 兩次均 0 過、1 敗、0 略過，退出 1，`assert 404 == 200`，回應 `{"detail":"Not Found"}`。初版同案在 `637e5763` 1 過、0 敗、0 略過，退出 0 |
| B 原生 HTTP | `2f78f68c` | 8 過、0 敗、0 略過，退出 0 |
| C 既有 Python | `637e5763` 啟動，後續未改該批測試及產品碼 | 44 過、0 敗、0 略過，退出 0。原收據服務 20，UX5 恢復、適用與撤回 6，UX4 法遵 13，模組整合 5。B、C 均有既有 OpenTelemetry 和 Starlette httpx 棄用提示 |
| D 法遵 DOM | `c2edf858732b3feadb85f6e28eecd869c9bb67e4` 以 `git archive` 匯出前端與四套測試，使用預置依賴 | Vite 8.3.8 建置退出 0，主 JS 超過 500 kB 提示。jsdom 150 過、0 敗、0 略過，退出 0。HTTP 使用合成 fetch |
| E 現有契約及組裝 | `2f78f68c` | 均退出 0。既有 240 操作、407 schema、64 事件，正例 447、反例 475。合成模式載入 14 模組 |
| 文件與公開倉庫 | `2f78f68c` 加本證據 | `"$PY" scripts/validate_docs.py`、`"$PY" scripts/check_public_repository.py`、`git diff --check 499bd658` 均退出 0。僅變更本卡列出的路由、測試及本文 |

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
PY="$ORCH_STATUS_ROOT/.venv/bin/python"
NATIVE=tests/modules/compliance/test_ux5_receipt_native_http.py

# A，使用暫存目錄，不移動活躍工作樹
"$PY" -c '
import pathlib, subprocess, sys, tempfile
with tempfile.TemporaryDirectory() as tmp:
    base = "499bd658389fab981535ce327860f20e2c9b5293"
    test = "tests/modules/compliance/test_ux5_receipt_native_http.py"
    subprocess.run(["tar","-x"], input=subprocess.check_output(["git","archive",base]), cwd=tmp, check=True)
    pathlib.Path(tmp, test).write_bytes(subprocess.check_output(["git","show","2f78f68c:"+test]))
    sys.exit(subprocess.run([sys.executable,"-m","pytest","-q","-p","no:cacheprovider","--tb=short",
                              test+"::test_lost_create_response_on_standard_app"], cwd=tmp).returncode)
'

# B、C
"$PY" -m pytest -q -p no:cacheprovider --tb=short -rA "$NATIVE"
"$PY" -m pytest -q -p no:cacheprovider --tb=short -rA tests/modules/compliance/test_ux5_{command_receipts,command_recovery,policy_applicability,withdrawal_impact}.py qa/test_ux_v4_compliance.py qa/test_module_integration.py

# D
set -eo pipefail
git rev-parse HEAD
python3 -c '
import pathlib, subprocess, tempfile
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    admin = root / "apps/admin"
    src = subprocess.check_output(["git", "archive", "HEAD", "apps/admin", "tests/modules/compliance"])
    subprocess.run(["tar", "-x"], cwd=root, input=src, check=True)
    (admin / "node_modules").symlink_to(pathlib.Path("apps/admin/node_modules").resolve())
    subprocess.run(["node_modules/.bin/vite", "build", "--configLoader", "native"], cwd=admin, check=True)
    suites = sorted(root.glob("tests/modules/compliance/ux5-*.test.mjs"))
    assert len(suites) == 4
    subprocess.run(["node", "--test", "--test-concurrency=1", "--test-reporter=spec", *suites], cwd=root, check=True)
'

# E
"$PY" scripts/validate_contracts.py
"$PY" -m longhao_platform.main --check
```

## 母卡接回與未驗項

1. **S18.1–S18.3 的恢復流程仍缺可信身分投影。** 下方探測於 `c2edf858` 退出 0。實際 GET 缺 `X-Actor-Id`、`X-Tenant-Id`，DEV-5 的 `ComplianceApi` 會保留 unknown，11 筆皆未送查原。只在測試傳輸補上合成身分標頭後，11 筆請求對上原生 HTTP，實際回應及最新物件皆通過 `lookupReceipt` 與 `verifyCurrent`。尚待 steward 核定投影，再接回 [useCommands](../../../apps/admin/src/features/compliance/forms.tsx) 與整頁、跨分頁恢復及清理。
2. **契約和持久化待辦。** 執行期 FastAPI 已有操作，中央 OpenAPI、產生器、catalog 與 RBAC 尚未登錄。未改事件、資料表或 migration。PG 的 `core.idempotency_record`、RLS、跨程序恢復、到期和保存政策仍依[提案 §3](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md)另驗。若需回退，撤回路由變更並維持前端未知狀態，不重送業務命令。
3. **母卡保留完整驗收。** UC-18-A/B/C、E2E-06/07、真實身分與附件、通路撤下及申報回執、正式制度核定、1280／1440 瀏覽器、`operational_acceptance_sha` 及 `ux_v5_acceptance_report` 均未在本卡驗收。本機沒有啟動伺服器、瀏覽器或 Compose。

<details>
<summary>DEV-5 互通探測命令（沿用上方 Python 環境）</summary>

TestClient 執行實際 POST 和 GET，Node 以記憶體傳輸重播回應並核對送出的 JSON。身分標頭與表單回呼為測試替身。Node 的 TypeScript 轉換有實驗性功能提示。

```bash
set -o pipefail
"$PY" -c '
import contextlib, json
from tests.modules.compliance import test_ux5_receipt_native_http as n
with contextlib.contextmanager(n.platform.__wrapped__)() as env:
    client, runtime = env
    routes = [(r.path, r.methods) for router in runtime.routers for r in router.routes
              if getattr(r, "operation_id", None) == "lookup_compliance_command_receipt"]
    assert routes == [("/compliance/command-receipts:lookup", {"POST"})], routes
    assert client.app.openapi()["paths"][n.LOOKUP]["post"]["operationId"] == "lookup_compliance_command_receipt"
    for row in n.committed_commands.__wrapped__(env):
        actor, op, obj, *_ = row
        marker = next(k for k in (n.MARKETING,n.REVIEWER,n.SUPERVISOR) if n.PERSONAS_BY_KEY[k].id == actor.actor_id)
        proof = n.proof_for(row)
        answer = n.lookup(client, proof, marker)
        path = "/policies" if op in (n.PROPOSE,n.POLICY_DECIDE) else "/materials/" + str(obj)
        get = client.get(n.PREFIX + path, headers={"Authorization":n.PERSONAS_BY_KEY[marker].authorization})
        assert get.status_code == 200 and not ({"x-actor-id","x-tenant-id"} & set(get.headers))
        print(json.dumps([proof,answer,get.json(),path,str(actor.actor_id),str(actor.tenant_id)]))
' | node --experimental-transform-types --input-type=module -e '
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {ComplianceApi} from "./apps/admin/src/features/compliance/api.ts";
const rows = readFileSync(0,"utf8").trim().split("\n").map(s=>JSON.parse(s));
assert.equal(rows.length,11);
for (const [q,answer,current,path,actor,tenant] of rows) {
  for (const projected of [false,true]) {
    let calls = 0;
    const api = new ComplianceApi(async (url,init)=>{
      if (!init.method) return Response.json(current,{headers:projected?{"X-Actor-Id":actor,"X-Tenant-Id":tenant}:{}});
      calls++;
      assert.equal(url,"/api/v1/compliance/command-receipts:lookup");
      assert.equal(init.method,"POST");
      assert.deepEqual(JSON.parse(init.body),q);
      return Response.json(answer);
    });
    await api.get(path);
    const version = q.operation==="create_compliance_material"?undefined:q.expected_version + Number(path==="/policies");
    const res = await api.lookupReceipt({principal:api.principal,operation:q.operation,key:q.idempotency_key,
      version,materialId:version && path!=="/policies"?q.aggregate_id:undefined,body:JSON.stringify(q.payload)},
      (saved,by)=>by===actor && saved.version===answer.result.version,new AbortController().signal);
    assert.equal(calls,Number(projected));
    assert.equal(res.kind,projected?"accepted":"unknown");
    if (projected) assert.equal(await res.verifyCurrent(current),true);
  }
}
console.log("11 native replies consumed with simulated identity headers, 11 unknown without them");
'
```

</details>
