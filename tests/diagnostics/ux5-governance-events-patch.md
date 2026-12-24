# UX5-OPS-DEV-21｜三項治理事件契約與原子性

[UX5-OPS 工作包](../../project/ux-v5-workpackets/UX5-OPS.md) W02、W04、W05 的獨立提案。交付[補丁](../../project/ux-v5-evidence/UX5-OPS/governance-events.patch)、[隔離診斷](test_ux5_governance_events_patch.py)與本文。**共享契約尚未正式整合**。主工作樹仍有 64 個事件，未改母卡、既有候選、正式設定或外部專案。

## 版本與責任

- 開工時 `HEAD` 與更新後的 `origin/dev` 都是 `06d0491776937cead65fe0070522f4f9b6025ac1`。三項事件只見於提案、核心與測試，正式 generator 和 registry 都缺。交接前另核對 `18ddd44fa49d4af7a3cc3ba24efa424ca5aac6b1`，只有 #390 訂閱補丁三檔。該版封存副本也通過正反套用，以下行為測試固定於開工基準。
- [DEV-20 #360](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/360) 由 Codex2 實作，Antigravity 獨審與 CI 同版 `a3b5b111c6d06da2cc13613a24945f2ba1d574d7`，merge `13ae76ccc6c584826aa32bc585de3eaa32e18a0b`。核對為基準祖先，三個 recovery 程式、測試與提案目錄至基準無差異。保留[組裝提案](../../database/proposals/ux-v5/ops/trusted-governance-composition.md)、[獨審證據](../modules/recovery/ux5-trusted-governance.md)及所有來源。
- 僅加契約版 `172f17fcbbb0729189c45a279cef0908a9f8b26e`，完整補丁版 `9963c9ce94c169fc3e22ade2ffa08bf1aefc842b`，實測程式 head `49209fcb93465467689c92084695315b663b9e85`。補丁 SHA-256 `c0fc1578cdc871837a2868991166fb8f7bcf9eb366ce1c6149261fc9143a9360`。臨時副本套用後的 Git tree 為 `487bab1275b2fb2aa7116850e1a7f48fe30372f9`，反套用回到 `fd622047b0250a603eebf3236eba9a471e154985`。
- 收尾只補本文。含本文的完整候選 SHA 由 `codex/ux5-ops-dev-21` 的 PR 與 handoff 記錄。作者 Codex，請 Claude2 先核對本卡各提交的作者與角色，再獨審同一 SHA。審查、必要 CI 與合併待 lifecycle 收錄，DEV-20 的結果不計入本卡。

## 契約依據

臨時副本只改 18 檔。沿用 `api/build_contracts.py::evt` 及既有產生器，新增 `events/registry.json` 三列與各自的 `events/schemas/<event>.v1.schema.json`、`events/examples/<event>.v1.json`。其餘為 recovery 八個 Python 測試及兩個工作台橋接測試。舊 registry 列與順序不變。三項皆 M14、1.0.0、internal、consumers 空陣列，維持既有排序、至少一次交付與去重規則。未指定新訂閱者、政策或外送指令。

| 事件與 aggregate | 封閉 payload 及允許值依據 | 既有 POST 入口與合成操作人 |
| --- | --- | --- |
| `operations.security_incident_changed` → `security_incident` | 只含 action，見[資安提案](../../database/proposals/ux-v5/ops/security-incident-contract.md)及 `security_incident.py::_FIELDS`、`SecurityIncidents._handle` | `security-incidents/{incident_id}/actions`，compliance-reviewer 做 assess |
| `operations.privacy_request_changed` → `privacy_request` | action、status，見[個資提案](../modules/recovery/ux5-privacy-requests.md)、基準 `test_ux5_privacy_requests.py::catalog` 的 internal 與空 consumers、`privacy.py::_transition`、`PrivacyRequests._handle`。個資 audit 仍是 personal | `privacy-requests/{request_id}/actions`，cms-operator 做 receive |
| `operations.vendor_governance_changed` → `vendor_engagement` | action、status，見[供應商提案](../../database/proposals/ux-v5/ops/vendor-governance-contract.md)及 `vendor.py::_FIELDS`、`VendorGovernance._handle`。不納入唯讀狀態 review_required | `vendor-engagements/{engagement_id}/actions`，contract-operator 做 submit |

以上路徑前綴為 `/api/v1/operations/`。沿 DEV-20 的 `NativeSources.bootstrap`、`configure_trusted_governance`、`create_router(runtime, None)`、`create_app` 及程序內 TestClient 進入三個既有 HTTP adapter。合成 issuer、逐案權威、原件和回執供應測資。授權、來源核對、CommandBus、`InMemoryAtomicStore.execute`、`EventCatalog.require/validate` 均走原程式。正常測試只從預設 `PlatformConfig.event_registry_path` 載入正式生成物。

## 觸發、修正及驗證

| 驗收項及重現 | 套用後實測 | 命令 |
| --- | --- | --- |
| 正式目錄缺約。DEV-20 `test_official_rollback` 遍歷三案，皆 HTTP 500 `EVENT_CONTRACT_NOT_REGISTERED`，四類寫入均 0。只套新測試，原鍵正例首案因同一錯誤失敗 | `test_lost_store_cannot_recreate_original` 三案 200、v1、replayed=false。每案各一筆 aggregate、receipt、成功 audit、outbox。以 `store.receipt` 重讀原請求，核對 event_id、actor、tenant、案號、版本、精簡 payload 與 HTTP／audit／outbox correlation | A、B、C |
| 僅加契約後舊回滾兩例收到 200，舊組裝另報 `DUPLICATE_EVENT_CONTRACT` | 移除提案成功目錄。兩種組裝都在 tmp_path 從正式 registry 僅移除三事件，仍逐案 500 且四類寫入均 0。核心、HTTP、個資及供應商工作台缺約例明示空 EventCatalog。錯誤 schema 仍回滾，供應商不相容 schema 改寫入 tmp_path。恢復正式目錄後，原鍵可首次提交 | A、C、D |
| 原鍵、失權、競爭及恢復 | 同 runtime 重建 app，三案原鍵同文回原結果及 replayed=true。同鍵改版 409，新鍵舊版 412，兩 app 競爭一筆 200 一筆 412。跨租戶同人、換人、撤權均 403 且無版本或重播提示，每次只新增 denied audit。比對 aggregate、receipt、outbox 完整快照。空庫重啟有權威舊版仍拒絕重建 | A、C |
| 契約相容及回復 | 正反套用含 check、檔案內容與模式還原。連跑 generator 兩次，每次均與套用當下完全一致。驗證封閉欄位、錯誤信封、缺欄、未定義值與額外證據欄。14 模組、240 操作、407 API schema 不變，事件 64 → 67，正例 447 → 450，反例 475 → 484 | A、D |
| 原有恢復與工作台 | S21.2、S21.3 以 jsdom 驗證讀取、撤權、競爭、缺約提示與重播。缺約後沒有假成功或自動二次送件。S21.2 離線讀取邊界涵蓋 36 筆 HTTP、6 筆拒讀、互動寫入 0 | C、D |

## 可重跑命令與實跑結果

Git 2.43.0、Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、PyYAML 6.0.3、jsonschema 4.26.0、openapi-spec-validator 0.9.0、Node 22.23.5、npm 10.9.9。需本機具備基準 Git 物件與管理端依賴。A 在任務根目錄執行，B 至 D 均在臨時副本。B 故意重現失敗，獨立執行。

```bash
base=06d0491776937cead65fe0070522f4f9b6025ac1
root=$PWD
patch=$root/project/ux-v5-evidence/UX5-OPS/governance-events.patch
tmp=$(mktemp -d)
export PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONPATH=.:apps/api/src
suite=tests/modules/recovery
native=$suite/test_ux5_trusted_governance.py
# A
python3 -B scripts/validate_contracts.py
python3 -m pytest -q -s -p no:cacheprovider --tb=short tests/diagnostics/test_ux5_governance_events_patch.py

# B
mkdir "$tmp/red"
git archive "$base" | tar -xf - -C "$tmp/red"
(cd "$tmp/red" && git apply --include='tests/modules/recovery/*' --whitespace=error "$patch" &&
 python3 -m pytest -q -p no:cacheprovider --tb=short "$native::test_lost_store_cannot_recreate_original")

# C
mkdir "$tmp/applied"
git archive "$base" | tar -xf - -C "$tmp/applied"
(cd "$tmp/applied" && git apply --check --whitespace=error "$patch" &&
 git apply --whitespace=error "$patch" && git apply --reverse --check --whitespace=error "$patch" &&
 python3 -m pytest -q -p no:cacheprovider --tb=short "$suite" qa/test_ux_v4_recovery.py \
   qa/test_module_integration.py qa/test_synthetic_identities.py qa/test_event_ordering.py qa/test_platform_runtime.py &&
 python3 scripts/validate_docs.py)

# D
git clone -q --no-checkout --no-tags --no-hardlinks --single-branch "$root" "$tmp/checkout"
(
 set -e
 cd "$tmp/checkout"
 git switch -q --detach "$base"
 git apply --index --check --whitespace=error "$patch"
 git apply --index --whitespace=error "$patch"
 git diff --cached --check
 git write-tree
 cp -a "$(realpath "$root/apps/admin/node_modules")" apps/admin/node_modules
 python3 -m pytest -q -p no:cacheprovider --tb=short tests/e2e/ux5_uat/test_recovery.py
 npm run build --prefix apps/admin
 TZ=America/New_York node --test --test-concurrency=1 --test-reporter=spec tests/modules/recovery/*.test.mjs
 git apply --index --reverse --check --whitespace=error "$patch"
 git apply --index --reverse --whitespace=error "$patch"
 git diff --exit-code "$base"
 git write-tree
)
```

| 組別 | 通過 | 失敗或錯誤 | 略過 | 退出碼與限制 |
| --- | ---: | ---: | ---: | --- |
| A 定版 | 外層 1，內層基準 1、套用後 14 | 0 | 0 | 0，含 `python3 api/build_contracts.py` 兩次與 `python3 scripts/validate_contracts.py`。一般 CI 未單獨執行此診斷 |
| B 測試先行 | 0 | 1 | 0 | 1，首筆 assess 實收 500，預期 200 |
| C 完整 recovery 與五檔 QA | 779 | 0 | 0 | 0，390.53 秒。文件檢查退出 0，224 驗收案例、182 追蹤列 |
| D 離線 S21.2 | 82 | 0 | 0 | 0，31.81 秒。Git HEAD 仍是基準，套用差異由上列 tree 識別 |
| D recovery DOM | 115 | 0 | 0 | 0，80.22 秒。建置退出 0，無取消或待辦 |

各組含重疊案例，不累加。僅加契約版對兩個舊組裝回滾與空庫重啟測試共 3 敗，退出 1。修正後的缺約專項 12 過，退出 0。A 初跑內層 1、5 過，外層 1 敗，退出 1。反套用後內容相同但 VM umask 0002 使檔案從 0644 變 0664，已在子程序限定 0022 並保留完整模式比對。D 初跑純封存缺 Git HEAD，82 項初始化錯誤。改臨時 clone 後缺 jsdom，81 過 1 敗，兩輪退出 1。複製本機依賴後全過。pytest 提醒 TestClient 的 httpx 棄用，Vite 提醒區塊超過 500 kB。

## 接回界線

契約維護者須在接回當時的基準再核對與套用，重跑契約、HTTP 與工作台回歸。W02 仍待持久化、跨登入與跨程序復原。W04 保留十條 API／RBAC、共享掛載、正式來源、證據真實性與政策核定。W05 仍待 PG／RLS、應用與資料復原、outbox／inbox 重播及金額和交付核對。無 migration、DDL、正式啟用、真實通知或付款退款，未變更 production 和 synthetic 限制。未啟動服務、瀏覽器或 Compose，無實機截圖。E2E-07、母卡 `operational_acceptance_sha`、`ux_v5_acceptance_report` 及外部驗收均保留。
