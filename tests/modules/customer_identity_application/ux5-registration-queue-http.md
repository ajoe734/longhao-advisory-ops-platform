# UX5-PROFILE-DEV-6｜M01 網站待核對收件清單 HTTP 隔離驗證

接回 [UX5-PROFILE W01](../../../project/ux-v5-workpackets/UX5-PROFILE.md) 的 UC-01-A／E02、S00.2 → S01.1。可由 M01 controller 查詢本租戶最新收件摘要。**一般 router 尚未掛載清單。** [契約及接線提案](../../../database/proposals/ux-v5/profile/registration-queue-http-contract.md)保留正式接入、我的工作和 Customer360 驗收。

## 基準、候選與變更

- `codex/ux5-profile-dev-6` 開工時與 `origin/dev` 同為 `97c6a00a93e119031b54fced6e287d331b38e745`。`git merge-base --is-ancestor b065469877cd265e05d8e8b2d3a4f18190ab9e37 HEAD` 退出 0。該合入點是 [DEV-5 #185](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/185)，候選 `230c149d259bce1953b11852c4d98f751484d828` 的[清單服務及原驗收](ux5-registration-queue.md)。已核對相鄰 #127、#140、#144、#161、#185，開工時本分支無既有 PR 或舊候選。其後 `origin/dev` 的 #201 僅涉 AML，保留原基準。
- [http.py](../../../apps/api/src/modules/customer_identity_application/http.py) 新增 `M01Controller._dispatch` 讀取分支、`_list_registrations` 與清單專用的重複 query 檢查。沿用 [service.py](../../../apps/api/src/modules/customer_identity_application/service.py) 的 `list_legendflow_registrations`、`_authorize_registration_reader`、`_registration_summary` 及 [StoreState](../../../apps/api/src/modules/customer_identity_application/repository.py) 的最新版本指標與未結要求。其餘三個檔案為[專測](test_ux5_registration_queue_http.py)、本文和契約提案。
- 實作、專測與提案實跑 head 為 `b988890e07a01123962f3f1b9217a6e6cfb94c16`。送審提交僅新增本文。完整候選 SHA 記於 PR 及原生 handoff 的 `CANDIDATE_SHA`。在本分支以 `git log -1 --format=%H -- tests/modules/customer_identity_application/ux5-registration-queue-http.md` 讀回，對照遠端分支和 PR head。機器交接由 Codex 送 Antigravity2，獨審、CI 實跑 SHA 與 merge SHA 由原流程分別登錄。

## PR #207 同步後的驗證

- [PR #207](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/207) 的原候選 `f65d3eec92ff3e83690854f59699833ce4602819`（generation `9576a25c04064483bc0fdb71e0757a77`）由 Antigravity2 於 2026-12-17 12:54 UTC 核准。[原 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50056808144) 的契約文件及資料庫工作通過，[ux5-uat 第 11 步](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50056808144/job/154317047110) 失敗。原核准與 CI 僅對應舊版。
- 接回原工作樹時，本機、遠端分支與 PR head 一致，無已追蹤的未提交差異。保留既有 `apps/admin/node_modules` 連結。執行 `git fetch origin`、`git merge origin/dev`，新 base 為 [#215](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/215) `1655fc684ba181d263b225b89002ddeeb2c1ed8e`，實跑 head 為 `763cbab4cd932b1b97fe5e88c32671db04c33aa9`。第一親本為原候選，第二親本為新 base。兩次 `git merge-base --is-ancestor` 分別確認 #185 及 #215，均退出 0。
- 相對新 base 仍只有本卡四檔。HTTP、專測和契約提案與原候選逐檔相同。同步後送審提交只更新本文。完整新候選以本分支 `git log -1 --format=%H -- tests/modules/customer_identity_application/ux5-registration-queue-http.md`、PR head 與原生 handoff 交叉核對。Antigravity2 依新 SHA 及 generation 重新獨審，CI 與合併由 GitHub bus 分別記錄。

### 失敗定位與修正邊界

[會員測試](../member_portfolio/ux5-authorization-recovery.test.mjs) 的 `mountApp` 在第 1667 行匯入 `app.js`。`App.tsx` 經 `SCREENS`、`suitabilityMatching.tsx`、`MatchingScreen.tsx` 載入 `ClarificationDrawer.tsx` 的 `createPortal`。舊建置打包了 CommonJS 的 React DOM，匯入 ES 模組時無法呼叫 `require("react")`。[#215 的修正](../../../project/ux-v5-evidence/UX5-MEMBER/dom-build-boundary.md) 在 `test.before` 的 `rolldownOptions.external` 加入 `react-dom`。本分支直接採用該修正，`git diff --exit-code origin/dev -- tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs .github/workflows/ci.yml` 退出 0。

| 驗證項目 | 實跑與觀察 |
| --- | --- |
| 舊版 CI 與本機重現 | CI 共 963 例，916 通過、47 失敗、0 略過。本機在原候選執行下方會員命令，退出 1，85 例中 38 通過、47 失敗、0 略過。兩者從 `PR131 late list resend denial clears remounted detail and retains report` 開始，47 筆均指向上述匯入錯誤 |
| 同步後完整會員檔 | 同命令退出 0，85 通過、0 失敗、0 略過。比對兩次 TAP 的 85 行 `# Subtest:`，名稱與順序相同 |
| M01 與 Profile | 依後文 H、M、Profile 及 M01 Node 原命令分別重跑，退出均為 0。HTTP 22、M01 128（含 HTTP）、Profile 13、Node 45 全通過，均 0 失敗、0 略過。三組 pytest 各有原棄用警告 |
| admin 建置與 DOM 首跑 | 建置退出 0。完整 DOM 與 M01 的 [admin_bundle](test_ui_contract.py) 重建同一個 dist 目錄重疊。退出 1，975 通過、30 失敗、0 略過。第 79–108 例均在 [foundation.test.mjs](../../../apps/admin/tests/foundation.test.mjs) 的 `mount` 讀取 `dist/index.html` 時發生 ENOENT。此次未執行後續三項 TAP 檢查 |
| 依序重建與完整 DOM | 先等 M01 和首輪 DOM 結束，再單獨建置及執行完整命令。建置、Node、三項 TAP 檢查均退出 0。1,005 通過、0 失敗、0 略過、0 取消、0 待辦，含前次失敗的 30 例。兩次 TAP 案例名稱與順序一致 |
| 契約與提案 | 後文 C 退出 0，240 operations、407 schemas、64 events，正例 447、反例 475。記憶體合入提案並以 `openapi_spec_validator.validate` 驗證 OpenAPI 3.1，退出 0。新增 1 路徑、2 schemas，12 個引用均可解析，讀者角色與單筆一致 |
| 其他檢查 | `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py`（1,584 個路徑）、`python3 scripts/validate_sql.py`（7 檔、2,600 個語句）、`python3 -m longhao_platform.main --check`（14 模組 ready，M01 loaded）、`git diff --check origin/dev...HEAD` 均退出 0。SQL 僅驗語法 |

使用後文環境與預裝相依套件。npm 10.9.9、Vite 8.3.8、React 和 React DOM 19.3.1、jsdom 26.1.0。`npm list --prefix apps/admin --depth=0` 回報連結目錄有額外套件且缺 Playwright，未改動共用相依。本機前端僅執行離線建置及 jsdom。建置提示壓縮後的 JS 區塊超過 500 kB。先完成 M01，再依序執行[工作流程](../../../.github/workflows/ci.yml)的建置及 DOM 命令，避免同時重建。

```bash
set -euo pipefail
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs
npm run build --prefix apps/admin
RUNNER_TEMP=$(mktemp -d)
node --test --test-concurrency=2 --test-reporter=tap \
  apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs \
  apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs \
  tests/modules/*/ux5-*.test.mjs | tee "$RUNNER_TEMP/ux5.tap"
grep -Exq '# tests [1-9][0-9]*' "$RUNNER_TEMP/ux5.tap"
grep -Fxq '# skipped 0' "$RUNNER_TEMP/ux5.tap"
grep -Fxq '# todo 0' "$RUNNER_TEMP/ux5.tap"
```

## 驗收對照

下表的 R、H、M 等代號對應下節命令和版本。基準的所有清單讀取均缺少分派，R 為最小反例。同步後沿用相同案例，結果見上節。

| 觸發及驗收 | 來源與測試入口 | 原版 → 本輪結果 | 證據與未驗項 |
| --- | --- | --- | --- |
| 既有清單服務無 HTTP 分派 | `test_controller_exposes_existing_queue_without_command_headers` 先經正式收件入口寫入兩版，經 service 和 `M01Controller.handle` 查詢 | 服務已回第 2 版，controller 回 422 `operation_not_found` → 200，整頁等同原服務。無命令前提、ETag 或重播標頭 | R、H。正式 GET 未開 |
| 缺身分、偽造宣告與撤權 | `test_missing_identity_denied_and_revoked_reader_leak_no_rows`、`test_empty_and_filtered_pages_use_only_verified_tenant` | 無驗證結果 401。撤角色、一般業務、同名角色的客戶或服務身分 403。首查及原游標都拒絕。偽造 header 不改 actor／租戶。兩租戶同收件 ID 各只見自己資料，外租戶客戶條件等同查無符合項 | H。測試替代登入解析，未驗 IdP 或正式租戶 header 政策 |
| 角色與未結狀態隔離 | `test_only_operator_can_see_or_filter_corrections`、`test_correction_change_invalidates_only_visible_snapshot` | 僅 cms_operator 可見或篩選。其餘五種讀者省略欄位，明示 true／false 均 403。建立更正後承辦續頁 409，主管原游標仍可用 | H、M。更正命令只用於準備狀態 |
| 無效篩選及分頁 | `test_invalid_query_values_*`、`test_unknown_or_repeated_*`、`test_controller_rejects_*`、`test_signed_pages_*` | 只收五種單值字串。錯誤列舉、UUID、非小寫布林、非十進位或超限、空值、重複、未知參數、竄改或跨用途／讀者／條件／租戶游標均 422。合法交集與 false 不被忽略，1 → 200 續頁固定 as_of 且無重列 | H。router 保留重複參數供 controller 拒絕，避免字典只留下最後一值 |
| 同時刻換版 | `test_same_time_revision_requires_restart_without_new_work` | 已讀或未讀收件在同一時刻換版均回 409 `registration_list_changed`，重取首查才見新版 | H。未驗跨程序併發 |
| 空清單與來源損壞 | `test_empty_and_filtered_pages_*`、`test_broken_latest_index_*` | 真空頁 200、next_cursor=null。最新實體缺件或指向另一租戶回 503 `dependency_unavailable`，即使篩選本來無命中也不退讀舊版。僅此操作的依賴失敗計為 registration_source | H。未驗 PostgreSQL／RLS |
| 稽核、錯誤內容與副作用 | `queue.read` 的每次隔離請求及 `response_schemas` | 每次 200 含空頁只新增一筆 `m01.list_legendflow_registrations`，核對 actor、tenant、purpose、correlation、result 與空 aggregate ID／版號。取出此筆後完整 StoreState 等於請求前。錯誤時完整狀態不變，Problem 無摘要、筆數或當前版本。更正、工作、outbox、冪等收據均無新增，無通知或核對命令 | H、M。成功採提案 schema，錯誤採正式 Problem 驗證 |
| 正式契約與平台入口 | `test_normal_router_does_not_mount_proposed_get`、既有 18 路由斷言、[接線清單](../../../database/proposals/ux-v5/profile/registration-queue-http-contract.md) | 一般 M01 router 的清單 404，單筆 200。只於測試建構 router 時暫掛 `GET /api/v1/legendflow/registrations`，發出請求前已還原 ROUTES | H、M、C。未改共用產生器、正式路由、App、RBAC、畫面或 registry |
| 同候選獨審與 CI | 原生 handoff、PR head、GitHub bus | 舊版已審，CI 失敗。本輪須另核對同版獨審與 CI | Antigravity2 依容量與原生作者資格排程，owner 不代審或合併 |

## 首輪實跑命令與結果

工作樹根目錄使用 Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、httpx 0.28.1、Node 22.23.5。合成身分、原 M01 InMemoryRepository、固定時鐘、合成證據及本地替身。隔離 FastAPI TestClient 以合成工作階段解析當次 ActorContext，服務授權及交易、controller 和 router 皆執行原始碼。既有 UI 回歸使用離線 build 與 jsdom。沒有啟動產品、預覽、瀏覽器測試伺服器或 Compose。

```bash
export PYTHONPATH=.:apps/api/src
suite=tests/modules/customer_identity_application
testfile=$suite/test_ux5_registration_queue_http.py
```

| 版本及命令 | 退出碼及觀察 |
| --- | --- |
| R　基準加入最小反例 `f8bf151395cf41f1ad90555d69c83c990f197934`，`python3 -m pytest -q -rs --tb=short "$testfile"` | 1，0 通過、1 失敗、0 略過。加入分派後同命令 0，1 通過、0 失敗、0 略過。分派提交 `19b1dc29b423e5a409fc71299347d818d7e08d59` |
| H　實跑 head，`python3 -m pytest -q -rs --tb=short "$testfile"` | 0，22 通過、0 失敗、0 略過 |
| M　實跑 head，`python3 -m pytest -q -rs --tb=short "$suite"` | 0，128 通過、0 失敗、0 略過，含 H |
| 實跑 head，`python3 -m pytest -q -rs --tb=short qa/test_ux_v4_profile.py` | 0，13 通過、0 失敗、0 略過 |
| 實跑 head，`node --test "$suite"/ux5-*.test.mjs` | 0，45 通過、0 失敗、0 略過、0 取消 |
| C　實跑 head，`python3 scripts/validate_contracts.py` | 0，既有 240 operations、407 schemas、64 events，447 正例、475 反例。正式清單未登錄 |
| 提案獨立核對，PyYAML 載入 YAML 區段，`Draft202012Validator.check_schema`、`jsonpointer.resolve_pointer` 在記憶體比對既有 OpenAPI | 0，新增路徑 1、schema 2，12 個引用可解析，角色同既有詳情。未寫回產物 |
| `python3 scripts/validate_docs.py` | 本文加入前退出 1，提案連到待寫入的本文，後續公開檢查當次未執行。補齊本文後重跑退出 0，14 模組、240 操作、224 驗收案例、182 追蹤列 |
| `python3 scripts/check_public_repository.py` | 補齊本文後退出 0，檢查 1577 個路徑。工作樹既有的 `apps/admin/node_modules` 連結未納入提交 |

各 Python 測試套件各有一項 Starlette TestClient 使用 httpx 的棄用警告。較早的 `2adfa4b54d580f10b616dd643b2474bb12707a93` 專項 21、M01 127、Profile 13、Node 45 通過，0 略過。上表已重跑增加更正可見性與 schema 驗證的版本。

## 接回母卡

正式接入須核定契約與平台掛載，統一 middleware、回應及稽核關聯 ID。我的工作目前續頁會送額外 as_of，須保留同一授權範圍、僅送游標與原條件，處理 409 重查與撤權丟棄。Customer360 尚待從工作項目帶入客戶、收件及版本，重讀比對，再呈現空頁、拒絕、衝突或來源異常。畫面與瀏覽器驗收未執行。

本卡無 migration、資料回填或外部操作。保留正式 PostgreSQL／RLS、金鑰設定、跨程序持久化與 LegendFlow 驗收，外部狀態為 `NOT_CONNECTED`。未產生有效 Profile 或人工結論。原卡候選、`operational_acceptance_sha`、`ux_v5_acceptance_report` 和後續 E2E 維持原流程。
