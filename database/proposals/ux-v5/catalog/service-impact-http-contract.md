# UX5-CATALOG-DEV-6｜S02.2 型錄服務影響查詢

[UX5-CATALOG 工作包](../../../../project/ux-v5-workpackets/UX5-CATALOG.md) W02 及 W04 的局部接線。由 `#/catalog` 選取一列的審查動作，在同頁確認版本後按「查詢服務影響」。此處只顯示 UC-02-B 步驟 2 與 UC-02-C 步驟 1–2 可由[既有服務](../../../../tests/modules/catalog/ux5-service-impact.md)證實的兩類關聯。母卡仍負責受眾處理方案、限制與恢復、待交付建議、重評、通知及外部驗收。未改母卡或其候選。

## 給 API 與授權 steward 的本機契約

`GET /api/v1/catalog/portfolios/{portfolio_id}/service-impact`，M05，operationId `preview_service_impact`。平台掛載 `/api/v1`，router 從 `/catalog` 開始。路徑的 `portfolio_id` 沿用型錄紀錄 ID，資料來源為 `catalog.portfolio_snapshot.id` 的 UUID 語義，與模型代號分開。無 request body，無命令、冪等鍵、If-Match 或回放表頭。使用者端與 controller 回應指定 `no-store`，controller 回傳 `X-Correlation-Id`。GET 不從 body 讀取身分或業務參數。

| Query 名稱 | 必要性及 wire 格式 | 傳入 PortfolioCatalogService.preview_service_impact |
|---|---|---|
| `expected_version` | 必填。十進位正整數，1 至 2147483647，不接受前置零、小數或符號 | 轉為 int，選中列的審查版本 `version` |
| `expected_portfolio_ref` | 必填。URL 編碼，解碼後 1 至 256 字元，不能全空白 | 原樣比對 `portfolio_ref` |
| `expected_source_snapshot_sha256` | 必填。64 位小寫十六進位 | 原樣比對來源快照摘要 |
| `expected_preview_sha256` | 首查省略。有據結果再次取證時帶 64 位小寫十六進位，不允許空值 | 與服務本次實際重查、重新授權所得摘要比對 |

只接受上表欄位，重複或額外參數回 422。版本範圍對應 [M05 SQL 提案](../../M05/002_portfolio_catalog.sql) 的 integer，模型長度沿用接入驗證。租戶、操作者、員工角色、用途與權限一律由可信 resolver 提供，摘要無授權效力。先經 `_require_staff`，角色至少含 `product_operator`、`research_supervisor`、`compliance_reviewer`、`compliance_supervisor` 其一，另需精確的 `catalog:service_impact:read` scope。provider 每次依完整上下文與模型重查物件範圍。現行 `pantheon_intake/plugin.py` 的 `_context_resolver` 沒有供應該 scope，`register` 也未注入 ServiceLinkPort。完整應用的合成人員即使能讀取型錄仍得到 403。

### 回應

HTTP 200 直接回傳 `project_service_impact` 的 JSON 物件。所有欄位都要存在。共同欄位為 `tenant_id`、`record_id`（UUID 字串）、`portfolio_ref`（字串）、`version`、`snapshot_version`（正整數）、`source_snapshot_sha256`（64 位小寫十六進位）、`published_listing_version`（正整數或 null）及 `pending_decisions`（字串陣列）。待判項目包括 `change_classification`、`new_subscription_handling`，有相應對象時另列 `existing_service_handling` 或 `pending_application_handling`。沒有客戶身分、聯絡方式或正式政策推論。

每個待判項目只能出現一次。若 HTTP 狀態為 206、待判項目缺漏或與關聯不符，面板顯示未知。各類引用依服務回傳的 UUID 排序。再次取證時，原摘要所對應的來源版本、觀測時間、有效期限及各類引用與版本都必須一致。若回應自相矛盾，清空預覽並停止這次確認。摘要仍只由服務端計算。

| 欄位 | status 為 known | status 為 unknown |
|---|---|---|
| `reason` | null | `unavailable`、`expired`、`incomplete` 或 `unverified` |
| `association_snapshot` | `source_version` 正整數、`observed_at` 和 `valid_until` 為 UTC date-time（Z），`complete` 固定 true。觀測時間 ≤ 現在 < 截止時間 | null |
| `active_services`、`pending_applications` | 各自為 `{count, items}`，count 為非負整數且等於明細長度。每列為 `{id, version}`，同類別內 UUID 非零且唯一，版本為正整數。經完整取證的空集合才顯示 0 件 | 兩欄均為 null |
| `preview_sha256` | 64 位小寫十六進位，綁定來源、受眾與授權上下文 | null |

沿用平台驗證與 controller 的 problem 回應。未驗身由平台拒絕。403 表示人員、scope 或 provider 拒絕。跨租戶查無紀錄回 404，隔離回 409。審查版本、模型、來源摘要或最新紀錄不符、再次取證變動或無法證明原摘要回 412。查詢格式錯誤回 422。首查來源缺失回 200 unknown。以拒絕稽核記錄 403，不增加業務回執、審查歷程或 outbox。

### 正式畫面與相容性

- [HTTP adapter](../../../../apps/api/src/modules/catalog/http.py) 的 `CatalogController._dispatch` 僅解析查詢並轉交既有 service。無第二份預覽計算。未修改 service、plugin、RBAC、OpenAPI、事件或 migration，無回填。回退可一併移除本地路由與面板接線。
- `PortfolioCatalogScreen` 仍使用當次身分的 `FetchCatalogApi`。在 [api.ts](../../../../apps/admin/src/features/catalog/api.ts) 的 `list` 產生 [CatalogListRow](../../../../apps/admin/src/features/catalog/types.ts)，每列的 `readServiceImpact` 綁同一用戶端與原列，呼叫 `previewServiceImpact`。不預載關聯、不儲存全域身分，清單 JSON 與 POST payload 無變更。無查詢連線的獨立清單顯示未知。
- [CatalogWorkbench](../../../../apps/admin/src/features/catalog/CatalogWorkbench.tsx) 核對選取序號、清單、列、權限與完整版本綁定。[CatalogReviewConfirmation](../../../../apps/admin/src/features/catalog/CatalogReviewConfirmation.tsx) 清楚區別尚未查詢、查詢中、已知、未知、拒絕及來源變動。顯示引用、版本、台北時間與期限。到期清除，重讀先清空。換列、取消、重新載入、身分切換時卸載並取消請求，即使遲到成功也不得送出。
- 已知結果可按「重新查證服務影響」。有據時按原確認鍵也會帶預覽摘要重查，失敗即停止該次確認，不自動補送。使用者仍可按原型錄權限獨立審查，預覽沒有新增業務核准門檻。沿用 `review_portfolio_catalog` 的原因、證據、If-Match、Idempotency-Key 與 412 比較。預覽不核定處理方式、不改權益或對外送信。
- 登錄仍待 API steward 在 `api/build_contracts.py` 增加上述 GET、參數、已知／未知聯集及 problem responses，同步 `api/openapi.yaml`、`api/operation-catalog.json`、`api/schema-index.json`、`mocks/fixtures.json` 並跑 generator parity。授權 steward 須核定 `config/rbac-matrix.csv`、可信 scope 與用途來源及撤權。資料 steward 須確認跨模組 ServiceLinkPort 的資料歸屬、完整性、再授權及時效契約，更新 adapter ports 和 projection map。本次未連真實 provider，未驗 PG、RLS 或跨庫一致性。

## 重現與驗證紀錄

隔離分支 `codex/ux5-catalog-dev-6`，起點 B 為同步時的 `origin/dev`，即 `86c3b8b199fa336f9dde632b2fec8b149e41ceaf`。後續 fetch 看到 `3dbc951e4965f99d525264a8f5762ff76420f0aa` 僅動 recovery 與隱私權提案，未改寫已發布歷史。下表記錄受測的程式與測試 head，文件提交另由本卡狀態記錄。各次檢查點尚未鎖定交審。

| 版本 | 實跑結果（通過／失敗／略過） |
|---|---|
| A `e7d7a50af3cf415cf034e895087e8ab9eb01296c` | B 只加探針。H 加 `--tb=short` 得 0／3／0，exit 1。controller 不接收 query，router 及完整 App 都是 404。U 得 0／1／0，exit 1，正式面板只顯示舊提示 |
| C `cab2ea60975a75b65dee333ff1307efaa5983ee4` | H 原三例 3／0／0，加入邊界後 21／0／0，exit 0 |
| D `5635ec69555cf03c26ddfb4f962b46dfe86d94e9` | U 同一例 1／0／0，typecheck exit 0。舊版確認與進行中回歸 24／1／0，exit 1，見下方範圍衝突 |
| E `91f1cd88a4bcd2914460a7d571b64da1892c0db4` → F `5be781e11b2fd1b46b219a8ca741a60e9a0b910e` | U 加 `--test-name-pattern="other tenant"`，未識別待判項未被拒絕，0／1／0 exit 1。增加列舉、日期正規化及版本檢查後 1／0／0 exit 0。F 的 P 77／0／0，DOM 172／1／0，build 成功。共享契約檢查 exit 0，14 模組、240 操作、407 schemas、64 事件、447 正例、475 反例，只驗既有已登錄契約 |
| G `3590cb6ceca3cb4fd857191f89eba4f612768212` | U 12／0／0、P 77／0／0，均 exit 0。build exit 0，Vite 提示 chunk 大於 500 kB。第一次 DOM 與 build 並行 exit 1，foundation 依賴 dist，該次出現多項失敗，輸出截斷未採計總數。改為 build 完成後再跑整組 DOM，174 實跑，173／1／0，exit 1，唯一失敗為舊文案斷言。P 有一項既有 Starlette TestClient 的 httpx 棄用警告 |
| I `a49e03d413f88d7dda37889a11f0997f57fad8a3` | G 加本提案。下方確認面板單例 0／1／0，exit 1。再次 fetch 時 `origin/dev` 為 `d9ebf77c9f5bb2ef658862c737068c9ab16fc8b8`，新增隱私權和 UAT 工作，沒有型錄異動 |
| J `30d29d0dc4e49e1eb1897f38c576fbde75a0248c` | 僅加正式 App 案例。下方窄測 0／5／0，exit 1。206 或漏列新訂閱仍顯示零，重複待判項或漏列既有服務仍顯示引用。同摘要下引用版本變動，確認時仍開啟一次理由輸入 |
| K `8c5ecc41a3ce089ec6814857397a64b5375b38dc` | `api.ts` 的 `previewServiceImpact`、`usableImpact` 檢查 200 和待判項完整性。`CatalogReviewConfirmation.tsx` 的 `readImpact` 透過 `sameEvidence` 核對再次取證。窄測 5／0／0，exit 0。typecheck exit 1，兩處 TS2532 指出對照列可能不存在 |
| L `f76299aa04aff1d335976eca0c7970c7829cc917` | `sameEvidence` 先核對引用存在。窄測 5／0／0、U 17／0／0、P 77／0／0，均 exit 0。typecheck、build、共享契約與 diff 檢查 exit 0，契約數同 F，警告同 G。建置後整組 DOM 178／1／0，exit 1，僅下方第 90 行失敗。U 已包含在整組 DOM 中 |

在工作樹根目錄使用 Python 3.12.3、pytest 9.2.0、Node 22.23.5、Vite 8.3.8。H 使用 FastAPI TestClient 與合成 ActorContext、ServiceLinkPort、時鐘，另由完整平台 resolver 實測拒絕。U 使用 Vite 記憶體建置正式 App，JSDOM 只替換 HTTP、身分與輸入提示。兩類測試未啟動網路伺服器。

```bash
# H
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q -ra -p no:cacheprovider tests/modules/catalog/test_ux5_service_impact_http.py --tb=short
# U
node --test --test-reporter=spec tests/modules/catalog/ux5-service-impact-ui.test.mjs
# J 至 L 的窄測
node --test --test-reporter=spec --test-name-pattern="incomplete preview|a repeated digest" tests/modules/catalog/ux5-service-impact-ui.test.mjs
npm --prefix apps/admin run typecheck
# P
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q -ra -p no:cacheprovider tests/modules/catalog qa/test_ux_v4_catalog.py
# build 完成後才執行 DOM
npm --prefix apps/admin run build
node --test --test-reporter=spec tests/modules/catalog/*.test.mjs apps/admin/tests/foundation.test.mjs
python3 -B scripts/validate_contracts.py
git merge-base --is-ancestor 86c3b8b199fa336f9dde632b2fec8b149e41ceaf HEAD
git diff --check 86c3b8b199fa336f9dde632b2fec8b149e41ceaf HEAD
```

### 驗收對照

| 項目 | 位置、情境與結果 | 限制 |
|---|---|---|
| 1 HTTP 直通既有查詢 | [H](../../../../tests/modules/catalog/test_ux5_service_impact_http.py) 的 `controller_reads_bound_source`、`wrong_binding`、`invalid_or_ambiguous`、`new_catalog_snapshot` 驗證 A → C，G 回歸通過 | 正式契約登錄待接 |
| 2 正式確認面板 | [U](../../../../tests/modules/catalog/ux5-service-impact-ui.test.mjs) 的 `actual confirmation`、`unknown explains` 驗證 A → D → G。清單到查詢均使用同身分 GET，揭示兩類引用、來源時點、待判項，完整空集合才顯示零 | 僅為合成 HTTP 回應 |
| 3 換版、換身分、失效與遲到 | H `rechecks_known_then_expired`，U `visible snapshot expires`、`late successful verification`、`revoked actions`、`other tenant` 在 G 通過。即使供應端不理會 abort，舊回應也無法覆寫新版或送審 | 未驗真實分散式撤權時效 |
| 4 授權 | H `composed_resolver`、`revocation_rechecks`、`cross_tenant` 在 G 通過。合成授權正例，真正組裝的現行權限路徑 403，角色名、header 或 body 不得補 scope | 尚無正式權限映射或 provider |
| 5 業務零寫入 | H 比對完整 CatalogRepository 快照，拒絕只增加無物件 ID 的稽核。U `recheck removes`、`explicit recheck`、`explicit review` 通過。查詢零 POST，確認成功才有原本一次證據上傳及一次版本化審查。查詢拒絕不自動移除原審查權 | 記憶體 repository 與合成回執 |
| 2、3、5 不完整或矛盾的回應 | J → L 的 U `incomplete preview` 與 `a repeated digest`。無件數、無引用、無理由輸入、零 POST。L 也重跑上述 1–5 的正反例 | 合成 HTTP 異常回應，未觀察到正式 provider 送出此類回應 |
| 2、5 清單無查詢連線 | 下方 M → N 修正獨立確認測試。未知原因可見，無舊提示、假零件數或查詢按鍵。選列零次、確認一次 `onReview` | 只在獨立列缺少 `readServiceImpact` 時適用。正式 App 的 GET 與 POST 次數另由 U 驗證 |
| 6 交回母卡 | N 重跑 1–5 通過。待同一候選的 Antigravity2 獨審、CI 與正常整合 | 未驗 Windows 1440×900、瀏覽器鍵盤／縮放、外部接線。母卡 `operational_acceptance_sha` 及 `ux_v5_acceptance_report` 均保留 |

### 舊文案斷言的定位與修正

[確認測試第 90 行](../../../../tests/modules/catalog/ux5-review-confirmation.test.mjs#L90) 的 `a row action only opens review` 使用沒有查詢方法的獨立列，原本要求確認面板保留「服務影響需另行評估」。G 的實際結果為服務影響未知且提示清單沒有查詢連線。正式 App 另有 U 驗證按鍵與實際送出的參數。當時既有測試不在本卡 write_scopes，依協作規範 §0.7 請 Supervisor 擴入同一張卡。

I 的單例以原檔重現。L 另以標準輸入測試建議的斷言，9／0／0，exit 0。這項探針只定位衝突，未改檔，原始 DOM 回歸仍有一例失敗。

```bash
node --test --test-reporter=spec --test-name-pattern="a row action only opens review" tests/modules/catalog/ux5-review-confirmation.test.mjs

# L 的定位探針
set -o pipefail
cd tests/modules/catalog
sed '/^  assert.match(panel.textContent, \/服務影響需另行評估\/);$/c\
  assert.match(panel.textContent, /服務影響未知，這份清單未提供查詢連線/);\
  assert.doesNotMatch(panel.textContent, /服務影響需另行評估|既有服務 0 件|待簽申辦 0 件/);\
  assert.equal(ui.button("查詢服務影響"), undefined);' ux5-review-confirmation.test.mjs |
  node --input-type=module --test-reporter=spec
```

本次派工已將該測試列入 write_scopes。M 為接回的 `35d3d2b59ef9c1f5e6686774e5ff8332f1b40487`。先以原檔執行上方單例，於第 90 行重現舊提示斷言失敗，0／1／0，exit 1。實際文字為「服務影響未知，這份清單未提供查詢連線」。當時無 PR 或鎖定候選。為納入現行 CI，合併 `origin/dev` 的 `d9ebf77c9f5bb2ef658862c737068c9ab16fc8b8` 得 `184ab54c030b748ae00e8eb8840b8ae8f651b74c`，無衝突，型錄程式與測試未變。

N 為 `094ad67b7aabc8f7fc9be96ca1443efcffd65d8a`。只替換上述獨立列的斷言，另排除「重新查證服務影響」。保留模型甲、審查 v7、快照 v3、來源摘要及確認後以原列送出一次 `compliance_approved`。沿用 `CatalogReviewConfirmation` 既有無連線分支，未新增替代入口、修改授權或恢復舊提示。

| 檢查 | N 實跑結果（通過／失敗／略過） | 退出碼 |
|---|---|---|
| 上方單例、`node --test --test-reporter=spec tests/modules/catalog/ux5-review-confirmation.test.mjs` | 1／0／0、9／0／0 | 0、0 |
| P | 77／0／0，含 H 21 例及完整 resolver 的 403。Starlette 警告同 G | 0 |
| 上方 typecheck、build | 219 個模組，主檔 898.73 kB，Vite 大小提示同 G | 0、0 |
| build 結束後的完整 DOM | 179／0／0，含確認 9 例與 U 17 例，不重複計數 | 0 |
| 上方共享契約、基線祖先、差異檢查及 `git diff --check origin/dev...HEAD` | 契約計數同 F，B 為祖先，無空白錯誤。相對 dev 僅本卡 9 個檔案 | 均為 0 |

以本次 Supervisor release 的 `validate_task_eligibility` 和 `task_is_dispatch_eligible_for_agent` 讀取本卡，Codex（owner）與 Antigravity2（reviewer）均符合指定角色。`git log --format='%h %an %cn' origin/dev..HEAD` 至 N 的 15 筆提交中，13 筆沿用共用 Git 預設 Claude2，2 筆為 Codex。15 筆任務標記均為 `LLM-Agent: codex`，未見 Antigravity2 參與實作。已發布歷史保留。N 後只更新本提案，交審完整 SHA、PR head 及同版重跑結果記於 PR 和本卡 handoff。獨審、同版 CI 及合併結果由原生流程另記。
