# UX5-COMPLIANCE-DEV-7｜以法遵讀取者身分查回原命令

[UX5-COMPLIANCE 工作包](../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md) 的 S18.1 素材版本、S18.2 使用與撤回、S18.3 制度改版共用這條恢復流程。當合成命令回應遺失時，既有消費器可用授權 GET 綁定本人與租戶，查回受理收據，再讀當前物件。身分、原始證據或當下權限不足時，保持未知或拒絕。母卡與其候選未改動。

## 版本與範圍

- 分支 `codex/ux5-compliance-dev-7` 從 `fb1f19634ba237fce4f33bbd133ea158e3d4c856` 快轉至同步時的 `origin/dev`，本次 base 為 `cfeb8845d10fe7d418db947666402e1915a4cf85`。已核對包含 [DEV-5 消費器](ux5-receipt-consumer.md)（#293，合併 `e9dc3ee762be0d3509bbc578daaa632c4ebd1680`）與 [DEV-6 查原路由](ux5-receipt-native-http.md)（#310，合併 `f799236bb96951b6e6c0c30e7d64d753aa8140dc`）。
- 初次重現 `e041c3b79acf0a08c5e79e0e7a5b99a9adafec36`。產品修改僅 [http.py](../../../apps/api/src/modules/compliance/http.py)，定版 `a833e8f9fe24d1980ce24637d083eaa889ca8b1c`。完整回歸起點 `047e1cddd3526e4215b85719e1958ae10a7ccdbe`。最終測試 head `579d80b2accb5151185da5dca8b9cecfeee98ca9`，只調整 [Python 測試與傳輸](test_ux5_principal_projection.py) 及 [Node 互通測試](ux5-principal-projection.test.mjs)。其後僅補本文。完整候選 SHA 記在 PR head 及本卡 handoff，與合併 SHA 分列。
- 檢查到 `origin/dev` 的 `723698e80e39266ba5c0df249bea68774b44b00f` 另有申報 UAT 與成本分攤調整，法遵路徑無異動。保留上述基準。

## 身分與收據如何接回

[PlatformRuntime.bootstrap](../../../apps/api/src/longhao_platform/app.py) 掛載原 M14 router。[PeopleAuthenticator.authenticate](../../../apps/api/src/modules/people/integration.py) 依當下人事狀態解出 principal，`register.principal` 沿用 `READERS`、啟用及 human 檢查。[ComplianceService](../../../apps/api/src/modules/compliance/service.py) 以同一 principal 執行 `queue`、`material` 或 `policies`。成功後 `_read_response` 以讀取者的 UUID 設定 `X-Actor-Id`、`X-Tenant-Id` 及 `Cache-Control: no-store`，沿用 `_response` 的 ETag。錯誤沿用 [共用中介層](../../../apps/api/src/longhao_platform/http.py) 的禁止快取及關聯 ID。

[ComplianceScreen](../../../apps/admin/src/screens/compliance.tsx) 依工作階段的 fetcher 建立 [ComplianceApi](../../../apps/admin/src/features/compliance/api.ts)。[Materials](../../../apps/admin/src/features/compliance/Materials.tsx) 先讀清單，選取素材再讀明細。[Policies](../../../apps/admin/src/features/compliance/Policies.tsx) 讀制度看板。[ActionForm 與 useCommands](../../../apps/admin/src/features/compliance/forms.tsx) 保存送出時的 principal、原鍵、本文、版本與表單核對函式。查詢原筆時依序使用 `lookupReceipt`、授權 GET、`verifyCurrent`。歷史收據的 `allowed_actions` 保持空陣列。可操作項目取自當前 GET。

## 逐項驗證

| 驗收或觸發 | 依據與測試位置 | 修前及修後結果 | 命令與界限 |
| --- | --- | --- | --- |
| 三條授權 GET 缺身分 | `list_materials`、`get_material`、`get_policies`，Python `test_reads_project_only_the_authenticated_reader` | 基準三者都是 200、no-store，交給消費器皆無 principal、零查原、unknown。修正後行銷、法遵覆核、法遵主管及稽核皆取得本人的 actor 與 tenant UUID，兩項標頭各出現一次。清單沒有 ETag，明細和看板保留版本 ETag | A、B、C。合成登入 |
| 偽造標頭、拒絕、跨租戶 | Python `test_denials_never_echo_identity_or_grant_access`、`test_same_actor_in_another_tenant_only_sees_own_scope`、`test_service_gate_writes_and_lookup_do_not_project_a_reader` | 客戶端自報 actor 無法改變身分或本文。自報租戶由既有合成 issuer 拒絕 400。匿名 401、無權或停用 403、跨租戶明細 404、外租戶游標 422 均無投影。同 actor 換租戶只見本租戶空清單及基線制度，原收據 unknown。稽核讀取未取得命令權限。服務閘門、建立及查原回應不帶兩個標頭 | B、C。跨租戶、非人員與停用沿用 DEV-6 合成 issuer |
| 同一授權回應接通原查詢 | Node `native GET`，以標準 `bootstrap(PlatformConfig(environment="test"))` 和 `TestClient(create_app(runtime))` 執行 | 修前清單讀後 `principal === undefined`、unknown。修後以清單、明細或看板綁定，CREATE、REVISE、SUBMIT、DECIDE、USE、PROPOSE、POLICY_DECIDE 共 11 筆 accepted。逐筆驗五欄請求、歷史結果、重讀路徑與目前版本證據，含退回、核准、撤回 | A、C、D。未添加測試身分回應標頭 |
| 缺證、換人及撤權 | Node `missing identity`、`a different authorized reader`、`anonymous and unauthorized`、`incomplete or mismatched`、`live People transfer`，Python `test_people_revocation_removes_projection_on_all_three_reads` | 首讀雙標頭均缺時維持 unknown，缺一或綁定後消失則拒絕。新 fetcher 不繼承舊命令，同 fetcher 換人拒絕。匿名或無權首讀不送查原。缺附件欄位或異文只回 unknown。經 People 異人核准調職後，同憑證三條 GET 與查原皆 403 | B、C、D。缺標頭案例只移除真實回應標頭 |
| 查原無業務寫入，獨審與 CI | Python `_transport`、DEV-4 `_snapshot`、Node `session` | 僅放行法遵 GET 與既有 `POST /api/v1/compliance/command-receipts:lookup`。每次請求前後聚合、收據、稽核、outbox、inbox 逐值相同，`CommandBus.execute` 零呼叫。無重送命令或附件 | B、C、D。只計測試資料建立及人事異動以外的查詢。合成 POST 仍執行共用 `world.tick()`。同候選獨審、CI 及合併待原生流程記錄 |

Node 直接載入既有 TypeScript 消費器。測試以標準輸入輸出把請求送到同一個 TestClient，保留其狀態碼、標頭及本文。測試替代 shell 加入合成授權，並以原提交結果比對表單回呼。未替換認證、GET、收據查核、消費器或當前證據驗證。DEV-5 的 jsdom 回歸另掛載建置後的 App，使用合成 HTTP。

## 可重跑命令與結果

在工作樹根目錄執行，Python 3.12.3、pytest 9.2.0、Node 22.23.5、TypeScript 7.0.2、Vite 8.3.8。下列回歸通過數不重複累加專項重跑。

| 檢查 | 提交與結果 |
| --- | --- |
| A 修前重現 | 初次錨點的 Python、Node 各 1 敗，退出 1。再將 `579d80b2` 兩檔測試放進 base 暫存匯出，各 0 過、1 敗、0 略過，退出 1。Python 取得空的 actor 標頭列表，Node 回報 `/materials → unknown` 且 principal 未定義。下方外層腳本驗兩個退出碼後退出 0 |
| B Python 回歸 | `047e1cdd` 共 57 過、0 敗、0 略過，退出 0。DEV-4 收據 20、DEV-6 HTTP 8、本卡 5、其他法遵 UX5 6、UX4 法遵 13、模組整合 5。已核對至 `579d80b2` 產品及既有測試無差異 |
| C 專項重跑 | 產品提交 `a833e8f9` 的修前兩案各 1 過。最終測試 `579d80b2` 的 Python 5 過、Node 6 過，均 0 敗、0 略過，退出 0 |
| D 前端回歸 | `047e1cdd` 331 過，補匿名與缺證後 `579d80b2` 332 過，均 0 敗、0 略過，退出 0。含 [DEV-5](ux5-receipt-consumer.test.mjs)、其餘法遵、foundation、身分載入、發布及交付。型別與建置均退出 0。主檔超過 500 kB 提示。另有 Node 型別轉換實驗性提示及 OpenTelemetry、Starlette httpx 棄用警告 |
| E 契約及組裝 | `047e1cdd` 及 `579d80b2` 加本文件均退出 0。240 操作、407 schema、64 事件，正例 447、反例 475。合成模式載入 14 模組。文件、公開倉庫及差異檢查通過 |

```bash
set -eo pipefail
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PATH="$ORCH_STATUS_ROOT/.venv/bin:$PATH"

# A
python3 -c '
import pathlib, subprocess, tempfile
base = "cfeb8845d10fe7d418db947666402e1915a4cf85"
py = "tests/modules/compliance/test_ux5_principal_projection.py"
js = "tests/modules/compliance/ux5-principal-projection.test.mjs"
with tempfile.TemporaryDirectory() as root:
    subprocess.run(["tar", "-x"], cwd=root, input=subprocess.check_output(["git", "archive", base]), check=True)
    for p in (py, js):
        pathlib.Path(root, p).write_bytes(subprocess.check_output(["git", "show", "HEAD:" + p]))
    for cmd in (["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short",
                 py + "::test_reads_project_only_the_authenticated_reader"],
                ["node", "--test", "--test-reporter=spec", "--test-name-pattern=native GET", js]):
        code = subprocess.run(cmd, cwd=root).returncode
        print("regression exit", code, flush=True)
        assert code == 1
'

# B
python3 -m pytest -q -p no:cacheprovider --tb=short -rA tests/modules/compliance/ qa/test_ux_v4_compliance.py qa/test_module_integration.py

# C
python3 -m pytest -q -p no:cacheprovider --tb=short -rA tests/modules/compliance/test_ux5_principal_projection.py
node --test --test-reporter=spec tests/modules/compliance/ux5-principal-projection.test.mjs

# D
git rev-parse HEAD
node --version
python3 -c '
import pathlib, subprocess, tempfile
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    admin = root / "apps/admin"
    subprocess.run(["tar", "-x"], cwd=root, input=subprocess.check_output(["git", "archive", "HEAD"]), check=True)
    (admin / "node_modules").symlink_to(pathlib.Path("apps/admin/node_modules").resolve())
    subprocess.run(["node_modules/.bin/tsc", "--version"], cwd=admin, check=True)
    subprocess.run(["node_modules/.bin/tsc", "--project", "tsconfig.app.json", "--noEmit", "--tsBuildInfoFile", "/dev/null"], cwd=admin, check=True)
    subprocess.run(["node_modules/.bin/vite", "build", "--configLoader", "native"], cwd=admin, check=True)
    suites = [str(p) for name in ("compliance", "publication", "legendflow_delivery")
              for p in sorted((root / "tests/modules" / name).glob("ux5-*.test.mjs"))]
    subprocess.run(["node", "--test", "--test-concurrency=2", "--test-reporter=spec", "apps/admin/tests/foundation.test.mjs",
                    "tests/modules/analytics/ux5-identity-readiness.test.mjs", *suites], cwd=root, check=True)
' | grep -v '^✔'

# E
python3 scripts/validate_contracts.py
python3 -m longhao_platform.main --check
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git diff --check cfeb8845d10fe7d418db947666402e1915a4cf85
```

## 交接與未驗項

1. **中央契約待接回。** 兩項回應標頭為本庫局部增量。請 integration steward 在 `api/build_contracts.py` 和 `api/openapi.yaml` 的三個 GET 200 回應登錄 UUID 與禁止快取規則，同步 SDK、`api/operation-catalog.json` 和契約測試。依 [DEV-4 提案](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md) 補查原操作、五欄請求、accepted／unknown 回應與 `config/rbac-matrix.csv` 的既有權限界限。平台 steward 核對實際登入與閘道傳遞。未改共用契約、認證、角色、事件或 migration，未宣稱外部提供者已接受。若回退本次 GET 修改，缺投影時消費器會保持未知。
2. **同候選交審。** 由 Antigravity 依原生佇列獨審相同候選，等待 GitHub bus 記錄同版 CI 與合併，再把本證據接回母卡 UC-18-A/B/C 的 W01–W04。保留 AUDIT 的審查順序。
3. **母卡保留範圍。** 此處使用合成身分與附件及記憶體 store。PG 的 `core.idempotency_record`、RLS、保存期限、跨程序及整頁／跨分頁恢復待驗。未在 VM 開服務、瀏覽器或 Compose。真實 IdP、通路止用、申報原件、公司核定、1280／1440 畫面、E2E-06/07、`operational_acceptance_sha` 及 `ux_v5_acceptance_report` 仍由母卡驗收。
