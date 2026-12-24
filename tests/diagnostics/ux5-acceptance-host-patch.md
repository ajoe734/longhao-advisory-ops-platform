# UX5-SUBSCRIPTION-DEV-4 ｜ 公司承接正式入口防重

[母卡 UX5-SUBSCRIPTION](../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) W02，UC-04-A/B，[S04.2](../../docs/ux-v5/text/S04_2.txt)。交付 [替換補丁](../../project/ux-v5-evidence/UX5-SUBSCRIPTION/acceptance-host.patch)、[宿主回歸](ux5-acceptance-host-patch.test.mjs) 和本文。**正式產品尚未整合，母卡及其外部驗收保留。** 目前直接跑未套用的正式檔仍會重現 DEV-3 的 11 個失敗。

## 版本與責任

- 指派工作樹的分支為 `codex/ux5-subscription-dev-4`。開工時遠端同名分支、PR、候選皆無，`git fetch origin` 後以 `git merge --ff-only origin/dev` 從 `2730a11cf12bb520bf14ed604cb1e2854e2649f2` 同步至 **`593d15abe76e1d1dad681184af57789ed136bd7f`**，補丁首行與測試固定此完整基準。對後續 dev `b70946a130429136c7cf75d9d01f04a08ffb3912` 的獨立 archive 另做 `git apply --check --whitespace=error`，退出 0，未改基準。
- [DEV-2 #364](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/364) `f1dac532558f9cdf8c663de2aa1c6bceda7a38ac` 和 [DEV-3 #379](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/379) `e7142e7a461221e8caac233fdce4fdd8adf4b254` 皆為基準祖先。兩次 `git merge-base --is-ancestor` 及兩組原檔 `git diff --exit-code` 均退出 0。ProgressPanel、DEV-2 測試與說明、DEV-3 診斷與說明均未修改。未動用或重套 supervisor 的三份草稿。
- 補丁及最終測試提交 `0acf354aab89751f3d999beae2def047b77a67a1`。補丁 SHA-256 `f961f26f39134ab156bd4b3a5f80f6fd0a2838b3da40d137be16c2f3bf5fbbe5`，測試 SHA-256 `909c1f9284e947a4fac92d9b1eaddda499e430519135511182f86349874457f7`。後續只加本文，含本文的完整候選 SHA 見同卡 handoff 與 [PR head](https://github.com/ajoe734/longhao-advisory-ops-platform/pulls?q=is%3Apr+head%3Acodex%2Fux5-subscription-dev-4)。
- 實作與測試均由 Codex 執行。已推送的前四筆 `38bfd3c0`、`8c4754a5`、`d0c9671d`、`e5fceb74` 沿用工作樹預設 Git 作者及提交者 Claude2，提交本文均記錄 `LLM-Agent: codex`。保留原歷史，從 `ba99a099` 起逐次指定 Codex。請依原生指派及實際執行紀錄核對獨審身份，作者欄不能作為審查證據。

## 接回位置與行為

補丁只含下列五個目標，合計增加 259 行、移除 41 行。正式分支上仍須由原生協調取得唯一寫入准入，核對當時基線與衝突後套用一次。不要另掛第二個承接工作台。

1. [App](../../apps/admin/src/App.tsx) 以所選身分建立 `authorizedFetch`，[registry](../../apps/admin/src/registry.json) 和 [SCREENS](../../apps/admin/src/screens/index.ts) 將 UI-04 導向 [SubscriptionApplicationScreen](../../apps/admin/src/screens/subscriptions.tsx)。只區分承接宿主與 ProgressPanel 的 React key，保留會員分流、進度查詢、Checkout 及既有掛載位置。
2. [AcceptanceWorkbench.submit](../../apps/admin/src/features/contracts_entitlements/AcceptanceWorkbench.tsx) 三個按鈕共用同步 ref 及 Promise 回呼。按鈕和 handler 同時檢查狀態、簽署、理由、可決策權限及接受門檻。原 processing 收據繼續顯示，回呼結束仍處理中時不能送出。付款 pending 允許符合門檻的接受。
3. [AcceptanceScreen.decide](../../apps/admin/src/screens/onboarding.tsx) 在第一個 await 前呼叫補丁新增的 `features/contracts_entitlements/acceptanceCommand.ts` 的 `acquire`。同一分頁按租戶和申辦 ID 佔用，切案、換人、換 fetcher 或失權時舊 GET 不得繼續 POST。重查原 M01 申辦，逐一核對案件、客戶、租戶、強 ETag、所看版本、方案、簽署、審查引用與狀態。版本改變或 412 須看新版再決定。未換版只可重查，保留理由。
4. [FetchM02Api.decideCompanyAcceptance](../../apps/admin/src/features/contracts_entitlements/api.ts) 仍用唯一 POST，保留原 If-Match、Idempotency-Key 及請求內容。只有承接命令指定專用回覆讀取，其他 M02 呼叫走原讀取。200 還須核對收據的案件、租戶、actor、決策、簽署證據、時間、版本及 ETag。未確定的回覆不顯示成功。
5. POST 前在 sessionStorage 保存原操作鍵、actor、決策和原版本，收到結果後記收據 ID 或可用的關聯識別。未保存就不送出。不保存授權值、理由、完整 body 或審查證據。釋放暫時執行權後，未確定的操作仍由原記錄封鎖。查詢原筆只 GET，不換鍵重送。不同 actor 不顯示原識別。已確認補件並重新讀到新版，才可另行點選新決策。

## 驗證對照

[DEV-3 原表](ux5-acceptance-command-reentry.md) 與 [21 案原檔](ux5-acceptance-command-reentry.test.mjs) 保留。原檔套用前後 SHA-256 同為 `5e94951ed359695a596059a8e9d0405c10dae2a5214daa0db71b10ee2f69d30a`。下表宿主編號依套用後 TAP，GET 只計 M01 原申請，POST 只計 M02 承接。

| 觸發與原始碼 | 未套用基準 | 套用補丁後與證據 |
|---|---|---|
| 原 21 案，Workbench 同輪雙擊、混點、跨輪及 processing | A 退出 1，10 過、11 個 ERR_ASSERTION，原表 2–4、6–8、10–13、21 失敗 | C 第 1 項及 D 獨立重跑 21/21。processing 三項均零回呼，原表 14 可恢復，21 不會提前解鎖 |
| 三種決策分別起手，對同一按鈕點兩次再點另兩項 | B 各 5 GET / 4 POST | C 2–4 各 2 GET / 1 POST，檢查去空白理由、授權、版本 7、鍵、原證據和接受欄位。POST 等待中再點仍無新命令 |
| 兩個同案宿主及 App UI-04 真正訂閱頁 | 分別 4 GET / 2 POST、4 GET / 3 POST | C 5、34 分別 3 GET / 1 POST、2 GET / 1 POST。包含兩個宿主各自首次讀取。App 的進度與工作台同時可見 |
| 切案、同 actor 換 session、移除職務、延遲回覆、M01 或 M02 拒絕 | 切案後舊讀取仍造成 1 POST，缺少失權隔離或收據恢復 | C 6–14 舊讀取 0 POST，新案可獨立決策。延遲收據只回原案，404、403 含無 JSON 都收起控制，僅讀者和會員不能決策 |
| 申辦、租戶、客戶、ETag、簽署、放行、終態變動及版本競爭 | 錯案仍送 1 POST，換版未要求重看 | C 15–23 重查不符 0 POST，412 只有原 1 POST。重查舊版仍鎖，新版可檢視原草稿，無自動送出 |
| 斷線、503、409、無效回覆、錯案／錯簽署／錯人收據、非契約 202 | 缺少原操作待查狀態 | C 24–33、36 每項只送原 1 POST。重建 React 與模組後以原鍵核對，版本增加及已承接投影均不冒認本筆成功。失權隱藏原鍵，重查失敗只重試 GET |
| 已確認補件後再決策、分頁無法落存 | 缺少收據重查與寫入前保護 | C 35、37 原版讀取不解鎖，明確重看新版並再點才各送一次，版本 7、8 各有自己的鍵。無法保存時 0 POST |
| 接回、獨審、CI | 母卡與原候選未改 | 本地三檔交付。待 Claude2 同 SHA 獨審及原生 CI，merge、正式產品接回及母卡驗收分開記錄 |

實作中間版 `d0c9671d3b8dc4a8940eddbc2c2e0a459ecd4bc3` 的窄測試發現換 session 殘留草稿、無 JSON 的 403 未隱藏控制、202 誤認完成。修正版 `e5fceb74726b6368394982941cd0856171bdf707` 以下列 C 命令加 `--test-name-pattern='pending M01 cannot post|non-JSON|unconfirmed response'` 重跑，退出 1 的 2 過 3 敗變為退出 0 的 5 過。最初合成攔截器錯擋第二案 POST 已先修正，該次失敗不列產品證據。

## 重跑

Node v22.23.5、React 19.3.1、Vite 8.3.8、jsdom 26.1.0、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0。需有基準 Git 物件及已裝好的 apps/admin 依賴。A、B 分開執行且預期退出 1。B 的 36 個新增案例在基準均觸發斷言，包含尚無相應畫面的等待失敗。C 退出 0，37/37，包含一項子程序完整跑原 21 案及 36 個宿主案例。全部略過 0。

```sh
# A
node --test --test-reporter=tap tests/diagnostics/ux5-acceptance-command-reentry.test.mjs
# B
UX5_BASELINE=1 node --test --test-reporter=tap tests/diagnostics/ux5-acceptance-host-patch.test.mjs
# C
node --test --test-reporter=tap tests/diagnostics/ux5-acceptance-host-patch.test.mjs
```

D 在另一個乾淨副本檢查套用與反向可套用性。下列檢查均退出 0。型別通過，原 21/21、DEV-2 13/13、UI registry 9/9，無略過。

```bash
set -euo pipefail
base=593d15abe76e1d1dad681184af57789ed136bd7f
patch="$PWD/project/ux-v5-evidence/UX5-SUBSCRIPTION/acceptance-host.patch"
mods=$(realpath apps/admin/node_modules)
tree=$(mktemp -d -t ux5-acceptance-check.XXXXXXXX)
echo "$tree"
git archive "$base" apps/admin tests/diagnostics/ux5-acceptance-command-reentry.test.mjs tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs qa/test_ui_registry.py design/tokens.json | tar -x -C "$tree"
(
  cd "$tree"
  git apply --check --whitespace=error "$patch"
  git apply --whitespace=error "$patch"
  git apply --reverse --check "$patch"
  ln -s "$mods" apps/admin/node_modules
  sha256sum tests/diagnostics/ux5-acceptance-command-reentry.test.mjs
  apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.app.json --tsBuildInfoFile "$tree/host.tsbuildinfo"
  echo 'tsc passed'
  node --test --test-reporter=tap tests/diagnostics/ux5-acceptance-command-reentry.test.mjs
  node --test --test-reporter=tap tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs
  python3 -B -m pytest -q -p no:cacheprovider qa/test_ui_registry.py
)
```

## 尚待驗證與限制

- 只模擬 HTTP 及合成身分，事件經 jsdom 表單、React、正式畫面及 fetch client。App 案回訂閱進度 200，其他案用既有作業員 404 分流，M03 獨立歷史查詢回 403。沒有啟動服務、瀏覽器或資料庫。請求次數不能證明 DB、退款、稽核或 outbox 副作用次數。
- [M01 get_application 與 _application_actions](../../apps/api/src/modules/customer_identity_application/service.py) 的員工讀取需 cms_operator，回傳的撤回權限只屬 M01。測試正向身分同具 company_acceptor。[M02 service](../../apps/api/src/modules/contracts_entitlements/service.py) 仍負責權限、職務分離、CAS 和審查驗證。未變更 [OpenAPI](../../api/openapi.yaml)、RBAC、事件、migration、正式參數或外部系統。
- 分頁內的防重記錄可跨元件重掛及模組重建。跨分頁、關閉分頁、清除儲存或跨裝置的持久唯一性仍需伺服器保證。[M01 投影](../../workers/tasks/customer_identity_application/consumer.py) 沒有操作鍵或決策收據對照，[RecoveryApi](../../apps/admin/src/features/recovery/api.ts) 只涵蓋簽署、交付、退款。結果未知時保留原識別，需由權責端核實，不以申辦新版代替原收據。
- 目前 CI 不會代跑此 diagnostics 補丁套件。審查需對同一候選另跑 C、D。正式接回後直接對整合版重跑原 21 案、宿主及相關回歸，另由授權環境驗證真實身分、持久化、瀏覽器與母卡完整流程。C 固定在開工基準上套一次，不能作為整合版已通過的證明。
