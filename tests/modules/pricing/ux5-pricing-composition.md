# UX5-PRICING-DEV-10｜M02 報價與內部評估的宿主組裝

> DEV-20 起，平台由 [host.py](../../../apps/api/src/modules/pricing/host.py) 的 `install_pricing` 呼叫 `compose_pricing`。
> 接線補丁與現況見 [host-handoff.md](../../../project/ux-v5-evidence/UX5-PRICING/host-handoff.md)。以下保留 DEV-10 紀錄。

接回 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 W02（S13.2、UC-13-B）及 W04／W05（S13.3、UC-13-C／E 的報價與同意重查）。本次新增 [composition.py](../../../apps/api/src/modules/pricing/composition.py)、[組裝專測](test_ux5_pricing_composition.py) 與本紀錄。母卡、訂閱草稿、共用 app／plugin、正式設定、畫面、API／事件登錄及 migration 均未改動。

## 基準與接線位置

- 分支 `codex/ux5-pricing-dev-10`。派工時 HEAD 與 `origin/dev` 同為 `d2ebc218f5b67be2ef9e2897703c52c2518316e2`。對 [DEV-6 #347](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/347) 的 `8b5056e836665094cd57529adbe88b3df2d575e4` 與 [DEV-9 #400](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/400) 的上述基準各跑 `git merge-base --is-ancestor <SHA> HEAD`，均退出 0。回歸時 dev 前進到 `44e2f7212a1e37fa69c30656f146ee640ffcc0c9`，差異只涉及派工工具及其測試，保留原分支歷史。
- 程式與測試 head `fe5bc1c5a3d4193636f632e03a9f9f8fa015e34b`。後續只加本紀錄。含紀錄的完整候選 SHA 由本卡 handoff 的 `candidate_sha`、遠端分支及 PR head 對讀。基準 `git grep -n 'compose_pricing' HEAD -- apps/api/src` 退出 1。當時兩個工廠只有測試手工組裝，隔離 runtime 經 TestClient 直接 GET 下列兩個根路徑皆為 404。首輪新增入口，無前輪退修。
- 正式宿主應在 [PlatformRuntime](../../../apps/api/src/longhao_platform/app.py) 已完成身分設定、[create_app](../../../apps/api/src/longhao_platform/http.py) 尚未遍歷 `runtime.routers` 時呼叫一次。由 M02 接線處移除被取代的手工組裝，保留既有訂閱職責。不可另外向 app 加掛相同路由。宿主提供的實例須符合下方介面。

```python
from modules.pricing.composition import compose_pricing

services = compose_pricing(
    runtime,
    quote_authority=quote_authority,
    quote_repository=quote_repository,
    assessment_authority=assessment_authority,
    assessment_source=assessment_source,
)
```

[QuoteCommands](../../../apps/api/src/modules/pricing/commands.py) 使用 `QuoteAuthority`、[QuoteRepository](../../../apps/api/src/modules/pricing/repository.py) 與預設平台 UTC 時鐘。測試明確傳入可控的 `clock`。[AssessmentService](../../../apps/api/src/modules/pricing/assessment_service.py) 使用 `AssessmentAuthority` 與 `AssessmentSource`。回傳的 `PricingServices.quotes` 和 `.assessments` 就是交給兩個工廠的服務。預檢核對同步方法，未呼叫來源或開啟交易。來源內容、即時權限、版本和業務條件仍由各原服務逐次核對。

[報價路由](../../../apps/api/src/modules/pricing/http.py) 保留 `/pricing/quotes/{quote_id}` 的四項 POST 與三項 GET。[評估路由](../../../apps/api/src/modules/pricing/assessment_http.py) 保留 `GET /pricing/opportunities/{opportunity_id}/assessment`。兩者使用同一 `runtime.authenticator`，先加入一個本地 APIRouter，再經 `runtime.include_router` 掛載一次。前綴 `/api/v1`、共用依賴、追蹤與 Problem 由平台加上。組裝鎖只保護 runtime 的註冊標記，呼叫宿主時不持鎖。若宿主拋錯，只撤銷本次的群組和標記。

## 驗收對照

下表的測試名稱均指專測 A。五表依序為 `quote_head`、`quote_history`、`quote_command`、`quote_audit`、`quote_outbox`。正向交易使用測試明確注入的既有 SQLite 檔案 adapter，以獨立連線比較筆數與原列。合成範圍為身分、授權、政策、核決與回執原件、評估快照及時間。故障案例另注入宿主掛載失敗、來源逾時和資料庫斷線。

| 驗收或觸發情境 | 原始碼與測試定位 | 實跑結果及界線 |
|---|---|---|
| 同一宿主與認證 | `compose_pricing`、`both_routers`、`quote_review_preview` | 未認證兩側皆 401。已認證建立 201、評估 200，觀察到平台身分投影在報價查一次、評估查兩次。八項操作均經 TestClient。 |
| 四個介面實際被使用 | `QuoteCommands.execute/get`、`AssessmentService.read`、上述兩例 | 指定核決與條件使預覽為 1789.25 TWD，內部理由及評估欄位未出現。同意 v3 有效，修訂 v4 後不沿用，歷史 v3 仍可查。五表為 1、4、4、4、4。評估授權查兩次、指定 ref 讀一次，回傳注入的工作階段、來源與政策版本。 |
| 缺件與故障 | `_require`、`missing_or_incomplete_port`、`missing_terms`、`disconnected_postgres` | 缺認證器、任一介面或方法不可呼叫均在掛載前拒絕，原路由不變。缺條件 422，報價權威故障 503，均零寫入。無核定政策僅試算、預覽 409。DEV-6 PostgresQuoteRepository 只替換 psycopg.connect 模擬斷線，讀寫皆 503，無本機回退。 |
| 同步服務誤接非同步來源（自查） | `_synchronous`、`async_source`，命令 D | `c6c58e2034534f86e4b5cc3070365ed6d6693016` 加此例，async def load 通過 callable 檢查，當時新增 1 組路由。修正後 `928e97c74667046b51d91e6a5eca257bd6da64bc` 回 503 ASSESSMENT_AUTHORITY_UNAVAILABLE，0 路由，A 再驗通過。 |
| 重入、失敗回復 | `failed_install`、`existing_manual_router`、`concurrent_and_repeated` | 兩執行緒只有一次註冊，重入回 PRICING_ALREADY_CONFIGURED。第二個儲存庫五表皆 0。直接掛過任一工廠亦拒絕。模擬宿主 append 後遞迴重入並拋錯，保留無關路由，重試後兩側可用。 |
| 租戶、撤權、版本與重播 | `cross_tenant`、`competing_creates`、`quote_review_preview` | 同人跨租戶 404，停權 403，撤銷指派後原鍵 404。恢復授權後原鍵重播原結果，五表逐列不變。同鍵競爭只有一次新寫入，異鍵同版分別 201／412，兩組五表均各 1。改內容 409。過期版本回執 412，修正版本後同鍵可提交。 |
| 評估零寫入 | `assessment_rechecks`、`assessment_alongside_discovered_modules` | 來源或權威逾時 503，舊版及讀取中換版 412，途中撤權 404，無資料 200 unknown。無報價讀寫及平台命令，五表、平台稽核與 outbox 快照不變。另以模組探索載入合成環境，比對成功及撤權後的 M01、M02、M10、M12、M14、訂閱、事件與失敗紀錄，皆無差異。 |
| 同候選獨審與必要 CI | 本卡 handoff、PR checks 與 [CI](../../../.github/workflows/ci.yml) 的 Module test suites | 待原生派工核對容量與作者獨立性，Claude 唯讀獨審，GitHub bus 核對同候選 CI 與合併。未在本機代驗。 |

## 驗證命令與限制

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Node v22.23.5。從工作樹根目錄執行。

```sh
export PYTHONPATH=.:apps/api/src
# A
python3 -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/pricing/test_ux5_pricing_composition.py
# B
python3 -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/pricing
# C
node --test tests/modules/pricing/*.test.mjs
# D
python3 -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/pricing/test_ux5_pricing_composition.py -k async_source
# E
python3 scripts/validate_contracts.py
python3 scripts/check_public_repository.py
git diff --check d2ebc218...HEAD
```

| 命令 | 執行版本 | 退出碼 | 通過 | 失敗 | 略過 |
|---|---|---:|---:|---:|---:|
| B 基準 | d2ebc218 | 0 | 239 | 0 | 32 |
| D 修前加新案例 | c6c58e20 | 1 | 0 | 1 | 0 |
| D 修後 | 928e97c7 | 0 | 1 | 0 | 0 |
| A | fe5bc1c5 | 0 | 24 | 0 | 0 |
| B（含 A） | fe5bc1c5 | 0 | 263 | 0 | 32 |
| C | fe5bc1c5 | 0 | 60 | 0 | 0 |

D 兩次均另有 21 例未選取。pytest 每次有一則既有 Starlette TestClient 的 httpx 棄用警告。B 略過的 32 例均在 [DEV-6](test_ux5_quote_persistence.py)，需要 hosted PostgreSQL 16+ 暫存叢集與雙連線。既有單使用者離線套用 0001–0004、報價提案及合成種子已跑，無正式 PG 連線。E 在程式 head 各退出 0，契約 240 操作、407 schema、64 事件，公開庫定向檢查 2041 檔。C 使用 jsdom 及程序內測試，未啟動產品服務、瀏覽器或 Compose。

正式使用前仍需依 [持久化交接](ux5-quote-persistence.md) 提供 PG 最小權限、交易內稽核鏈頭與可信 QuoteAuthority，依 [評估契約](../../../database/proposals/ux-v5/pricing/assessment-read-contract.md) 核實工作階段、用途及快照一致性。介面預檢無法證明提供者可信。未接正式應用或外部供應者，未核定政策或執行對客操作。UC-04 消耗同版同意、申辦與權益、S13.1–3 正式畫面、實機及母卡 `operational_acceptance_sha`、`ux_v5_acceptance_report` 保留。回退時移除宿主呼叫並重建 app，保留既有報價證據與命令紀錄。
