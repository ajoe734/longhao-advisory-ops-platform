# UX5-PRICING-DEV-3｜固定報價命令與交易證據

接回 [UX5-PRICING W04／W05](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 [S13.3](../../../docs/ux-v5/text/S13_3.txt) 與 UC-04 接受證據重查。分支 `codex/ux5-pricing-dev-3` → `dev`。基準及起始 origin/dev 為 `2315035d1fb08a8d95e3335b7362685ed96d67fc`，即 [DEV-2](ux5-quote-versions.md) 合併版。程式與測試 head 為 `f173d356eb7df6ebcdca27345fc20694ea338fea`，後續僅補兩份文件。含文件的完整候選 SHA 以 PR head 及本卡 handoff 的 candidate_sha 對讀，合併 SHA 另記。首輪無前次退修。

## 依據與入口

- 開始前查 `git log --all -- <五檔>`、19 個工作樹的五檔、進行中任務 write_scopes、定價系列任務、遠端同名分支和 PR。五檔無既有實作或其他寫入者。母卡涵蓋提案目錄且在 backlog，本次只新增指定提案。
- 以 `git grep -inE 'pricing\.quotes|fixed_quote|quote_version|accepted_quote|quoted_price|報價' 2315035d -- apps/api/src apps/admin/src api/openapi.yaml database/migrations tests/modules` 查重。既有 [Quote](../../../apps/api/src/modules/pricing/quotes.py) 為純領域規則，未找到等效命令。[SubscriptionCreate](../../../apps/api/src/modules/subscriptions/http.py) 僅接 plan_id、handoff_id 和 preceding_contract_id。[Subscriptions._terms、create、guard_terms](../../../apps/api/src/modules/subscriptions/service.py) 管既有方案與申辦。M01／M02 的 quoted_price 屬 service_selections，未改上述入口。
- 本卡五檔為 [commands.py](../../../apps/api/src/modules/pricing/commands.py)、[repository.py](../../../apps/api/src/modules/pricing/repository.py)、[命令測試](test_ux5_quote_commands.py)、本紀錄及 [PG 差異提案](../../../database/proposals/ux-v5/pricing/quote-transactions.md)。沿用 longhao_platform.types 的 Command、Principal、CommandResult、PlatformError 和 store.IDEMPOTENCY_PATTERN。參照 people.repository 和 decision.repository 的交易模式。未將新操作另註冊到僅供記憶體使用的 InMemoryAtomicStore。
- 唯一寫入口為 `QuoteCommands.execute(command, principal)`。aggregate_type 固定為 fixed_quote。create_quote 僅收 opportunity_id 和 terms_ref，revise_quote 僅收 terms_ref，decide_quote、receive_quote_receipt 僅收 evidence_id。由呼叫端認證後提供當次 Principal。QuoteAuthority.scope 必須即時查職務、操作權、對象、機會、前約及用途。fixed_terms 解析該機會的不可變對客文件。current_policy、verified_review、verified_receipt 分別查核政策、本人核決權與原件、送達文件與本人決定。測試 Sources 僅代替這些上游，不代替核權比對、領域行為或交易。
- 暫用已有角色名稱做保守分工。sales 限負責機會的提案、修訂與內部查閱，sales_supervisor 可在獲授權範圍查閱和獨立核決，contract_operator 可預覽及重查接受證據，service 身分的 legendflow_adapter 只送回執引用。正式角色對照、授權帶、容量、對客文案、證明來源及時效待核定。未授權者預設拒絕。

## 逐項驗證

下表測試名稱省略 test_ 或使用可搜尋片段。A 直接呼叫上述命令與真實檔案型 SQLite 儲存庫。基準缺此命令，舊版行為界線見 D。除兩項自查修正外均為新增功能，無舊版同名函式可比較。

| 驗收／情境 | 來源與測試 | 結果及未驗界線 |
|---|---|---|
| 1 領域規則與版本 | `_apply` 直接用 QuoteVersion、Quote.revise／decide／receive／status。preview 與 accepted_for_application 呼叫同名領域能力。A 的 policy_approval、withdrawal、late_receipt、conflict、unknown_lookup | 無政策只能試算，退回後修訂保留原理由，撤回或過期禁用。未知回執待查，同 ID 不同內容或不同決定保留兩筆，舊成功重播不能消除衝突。 |
| 2 角色及歸屬 | `_authorize`、`_scope`、`_read`。A 的 role_assignment、same_ids、ownership_drift、revision_maker、checker_must | 同 ID、同鍵兩租戶互不讀取。停用、角色撤銷、改派、跨客戶、換前約、撤操作授權均拒絕相應讀寫或重播。改派後仍以歷史提案人防自審。 |
| 3 服務端查證 | `_validate`、`_policy_and_time`、QuoteAuthority。A 的 payload_cannot、verified_receipt、policy_is_current、cannot_rebind | 夾帶 verified、角色、核決、費用、結果等欄位回 422。假原件、換人、錯版、舊核決或重綁 ID 被拒。預覽無內部理由。截止前一微秒接受，截止瞬間重查失效，逾時抵達不能接受。未驗外部驗簽。 |
| 4 持久化 CAS | `_Transaction.load／_advance`。D → A 的 two_connections | 兩執行緒、兩儲存庫連線用 barrier 同時核決 v1，成功一筆，另一筆 412。重開只見 v1 和勝出的 v2。SQLite 由 BEGIN IMMEDIATE 序列化，更新另比對 tenant、ID、版號與影響列數。未驗 PG 併發。 |
| 5 冪等 | `execute／replay`。A 的 key_cannot、simultaneous、unknown_lookup | 同鍵並行只得一個原始事件，另一筆 replayed。換 actor、操作、目標、預期版或內容回 409。換鍵重收完全相同證據只有新命令結果，不增版本或事件。 |
| 6 同交易提交 | `_transaction／save／_advance／_record`。A 的 each_write_failure、failed_initial_insert、minimal_audit_chain | 對首建 INSERT 及接受時的 head UPDATE、history、audit、outbox、command INSERT 各設 SQLite AFTER trigger 主動 ABORT。首建五表皆空。接受失敗時依 head、history、command、audit、outbox 順序仍為 (1,2,2,2,2)，原快照未變。移除故障後原鍵可成功至 (1,3,3,3,3)。核對稽核鏈、事件 ID、payload 雜湊及 pending 狀態。 |
| 7 重開復原 | `_restore／replay`。A 的 restart_history、withdrawal、conflict | 每次交易都關閉連線，另建儲存庫重讀同一檔案。條件版 1 的草稿、核決、接受三筆完整還原，條件版 2 是 v4。清空上游回執後仍能重播 v3 原結果及事件 ID。 |
| 8 既有業務隔離 | A 的 failure_and_replay、B、C | 既有合成在效會員經未驗回執失敗、接受及重播，M01／02／10／12／14 快照、訂閱請求與紀錄、world 事件無變動。既有申辦仍拒絕自報接受。未建立契約、付款或新權益。 |
| 9 回歸與獨審 | A 至 E，PR 與 dispatch 記錄 | 本機通過。待 Antigravity2 同候選獨審、hosted CI 及合併，未授予外部或產品驗收。 |
| 自查兩個輸入邊界 | E 的 trace_references、history_version | 自由文字可寫追蹤欄位，過大版號會引發 SQLite OverflowError。修正 `_validate` 及 `_read`，限 UUID 與整數版號，非法輸入回 422。 |

## 可重現命令與實跑

Python 3.12.3、pytest 9.2.0、SQLite 3.45.1。於工作樹根目錄執行，使用 pytest 暫存檔案與行程內 TestClient，未啟動伺服器。

```bash
export PYTHONPATH=.:apps/api/src
# A
python3 -m pytest -q -rs --tb=short tests/modules/pricing/test_ux5_quote_commands.py
# B
python3 -m pytest -q -rs --tb=short tests/modules/pricing
# C
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_subscriptions.py
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 scripts/check_public_repository.py
git diff --check 2315035d1fb08a8d95e3335b7362685ed96d67fc...HEAD
# D 只測純領域物件的界線，預期斷言失敗
PYTHONPATH=.:apps/api/src:tests/modules/pricing python3 - <<'PY'
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from test_ux5_quote_versions import DRAFT, POLICY, START, APPROVAL
def decide(i):
    return DRAFT.decide(replace(APPROVAL, evidence_id=str(i)),expected_version=1,policy=POLICY,now=START)
with ThreadPoolExecutor(2) as pool:
    results=list(pool.map(decide, (1,2)))
print([(q.version,q.review.evidence_id) for q in results])
assert len(results)==1, "only one decision may commit"
PY
# E
python3 -m pytest -q -rs --tb=short tests/modules/pricing/test_ux5_quote_commands.py -k 'trace_references or history_version or simultaneous'
```

- D 在基準輸出 `[(2, '1'), (2, '2')]`，退出 1。兩份候選物件均能生成，沒有資料庫提交。先加測試 `938b6fbc845f89331116c9a09e37cb8d98f8c209`，A 缺新命令模組導致收集失敗，退出 2，實跑 0。加入交易和命令後 `b956cdcb3c3041563d61f1c652b0a8fd3e0e665f` 首批 7 通過，退出 0。
- E 在 `1f608bd486f2f3536668dfb11e3b1f13407040ac` 為 3 失敗、1 通過、退出 1。修正 `fd33ae91f7348480dfbfeee4b792afbfebd4872c` 後 4 通過、退出 0。各 39 未選、0 略過。
- 程式與測試 head 上 A 45、B 130（含 A 及既有 85）、C 5 通過，各 0 失敗、0 略過、退出 0。三次各有一則既有 Starlette TestClient httpx 棄用警告。去重共 135 項。契約檢查 14 模組、240 操作、407 schema、64 事件、447 正例及 475 反例，SQL 語法檢查 7 檔 2,600 statements，公開倉庫定向檢查及空白檢查皆退出 0。

## 母卡接回與剩餘驗收

合併後由 UX5-PRICING 接回 S13.3 的 HTTP／畫面、伺服器認證與正式上游查證，登錄事件並接入 UC-04。UC-04 需在消費交易內重驗最新報價、原申辦及同意證據，按租戶、報價、條件版唯一連接，另檢查簽約、承接、款項條件。接受結果、歷史讀取與 outbox 均不能代替消費授權。其後追蹤 effective_contract、earned_revenue 及 contribution。本卡沒有 HTTP 掛載、客戶訊息、subscriptions 改動、PG 或 UI 變更。未驗正式 DB、瀏覽器、LegendFlow、跨模組 E2E、UAT 或生產政策。回退可卸除未掛載的命令與本機 adapter，保留已寫歷史與原件。

---

## UX5-PRICING-DEV-19｜固定報價與申辦進度條件一致性修復及完整 UC-13 驗收缺口對照

接回母卡 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 W04／W05（S13.3、UC-13-C／D／E 與 UC-04 進度一致性查核）並完成整份 UC-13／S13.1–S13.3 差異盤點。本卡保留母卡狀態、候選與外部驗收不變，不代行外部操作，不另建契約成立路徑。

### 1. 基線、唯一寫入者核對與補件來源比對

- 分支：`antigravity/ux5-pricing-dev-19` → `dev`。基準 `origin/dev`：`423b9079a68d6175e3a73fc34d47acb5d93732ae`（已含 DEV-18 合併版 #637 `5623205b58a12676da8ee16575c5a3007e29ac21`）。
- 以 `git diff --stat` 核對自 `432dddcad0b3a369e2374fd427ff7284d66e6311`（補件基準）及 `5623205b`（DEV-18 合併）至 `423b9079` 期間，`apps/api/src/modules/pricing/`、`tests/modules/pricing/`、`apps/admin/src/features/pricing/` 及 `apps/api/src/modules/subscriptions/` 均無任何變更。
- 核對 `ai-status.sh list --status in_progress`、`review`、`integrating` 及 `gh pr list --state open`，確認無其他進行中任務或 PR 持有本卡修改檔案（`UX5-PRICING` 母卡為 `backlog`）。
- 依 `.artifacts/ux5-cross-1227-15/pricing/` 執行 `sha256sum -c SHA256SUMS`，20 檔全部 OK。本卡**未直接重套** `changes.patch`，而是依實際 `api/build_contracts.py` 定義的 `Money` 精度契約（`DEC = ^-?(?:0|[1-9]\d{0,13})(?:\.\d{1,6})?$`）與 `SubscriptionProgress` 欄位（`preceding_contract_id`、`package_version_id`、`billing_interval`、`fixed_total: {amount, currency}`、`customer_signature`、`checks`、`company_acceptance`、`payment`、`contract_state`、`contract_id`），在 `commands.py` 額外補齊：
  - `result` 與嵌套映射（`fixed_total`、`customer_signature`、`checks`、`payment`）的 `Mapping` 檢查。
  - 所有識別與列舉欄位的嚴格 `type(...) is str` 檢查（排除 `bool`、`int`、`str` 子類與空/空白 `contract_id`）。
  - `_fixed_amount_matches` 複用 `plans.py` 的 ASCII regex `_AMOUNT = r"(?:0|[1-9][0-9]{0,13})(?:\.[0-9]{1,6})?"` 與 `Decimal(...).is_finite()` 精確比較（排除 Unicode 數字、指數格式、正負號、前導零、逗號、空白、超過 6 位小數、`NaN`/`Infinity`、`float`/`int`/`bool`/`Decimal` 型別）。
  - `except` 補齊 `InvalidOperation`（避免 `Decimal` 非法輸入逸出）。
- **額外 1 行 fixture 對齊說明**：[test_ux5_pricing_subflow_behavior.py](test_ux5_pricing_subflow_behavior.py) L878 的 `test_application_conditions_use_the_bound_progress_only` 原合成 `progress` 字典缺 `fixed_total` 與 `billing_interval`。因本卡啟用正式契約欄位檢查，只補齊該 1 行 `"fixed_total": {"amount": "1200.00", "currency": "TWD"}, "billing_interval": "year",`（未更動任何既有斷言，已核無其他活動寫入者）。
- **受測程式與測試版（`CODE_SHA`）**：`344af339cc583ea3156197d0f974b766a78facd9`。本文件更新後的完整候選 SHA 以 PR head 及 `ai-status.sh handoff` 的 `candidate_sha` 為準。

### 2. 正式入口與同類呼叫端盤點

以 `git grep -n -E 'fixed_total|application_conditions|contract_impact|def application\(' -- apps/api/src/modules/pricing/` 核對：

- `GET /api/v1/pricing/quotes/{quote_id}/acceptance`（[http.py#acceptance](../../../apps/api/src/modules/pricing/http.py)）→ `service.application(accepted.snapshot)`
- `GET /api/v1/pricing/quotes/{quote_id}`（[http.py#read](../../../apps/api/src/modules/pricing/http.py) → `QuoteCommands.details`）→ `self.application(quote.snapshot)`
- 兩條讀取路徑共用唯一實作 `QuoteCommands.application`，搭配 [composition.py#subscription_progress](../../../apps/api/src/modules/pricing/composition.py)（以 `(tenant_id, customer_id, opportunity_id, quote_id, digest)` 綁定伺服器端申辦並呼叫 `subscriptions.progress(..., customer=snapshot.customer_id)`）。
- 舊版僅核對 `preceding_contract_id` 與 `package_version_id` 的邏輯已完全取代，模組內無殘留重複判斷或第二條契約成立路徑。
- `accepted_for_application` 仍優先重驗現行 `VerifiedPolicy`、方案容量與聯絡權限；政策缺席時回 `accepted: false`，不會因申辦進度看似生效而繞過政策限制。
- 資料不符或無法核實時回傳 `application_conditions=["unknown"]` 與 `contract_impact="verify_before_action"`（一般未撤回內部 GET 維持既有契約不輸出 `contract_impact`），保留客戶 `accepted` 原件，不寫入資料庫、不重扣款、不重建申辦。

### 3. 交付品質與交接證據表（AI_COLLABORATION_GUIDE §0.7）

環境：本 VM 專案 `.venv`（Python 3.12.3、pytest 9.2.0、Node），合成資料與行程內 TestClient／SQLite，未啟動產品伺服器、瀏覽器或 Docker Compose。`T=tests/modules/pricing`。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現（`423b9079`）→ 修正版結果（`344af339`） | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 1. 金額／幣別／週期不一致及缺欄回待核且保留原 accepted | [commands.py](../../../apps/api/src/modules/pricing/commands.py) `QuoteCommands.application`；[test_ux5_application_terms.py](test_ux5_application_terms.py) | RED：real M02 `36000.01` 回 7 項普通待辦而非 `["unknown"]`；各 HTTP 反例回 `[]`（`77 failed, 72 passed`，exit 1）→ GREEN：`accepted=True`、`application_conditions=["unknown"]`、`contract_impact="verify_before_action"`；還原後恢復 `[]`／`contract_review`，DB 與 `untouched(host)` 不變 | `PYTHONPATH=.:apps/api/src:tests/modules/pricing python -m pytest -q -rs -p no:cacheprovider $T/test_ux5_application_terms.py $T/test_ux5_quote_commands.py` → exit `0`（`149 passed, 0 failed, 0 skipped`） | 真實 M02 `Subscriptions.create` 尚未支援接收 `accepted_quote`（G9 留 `UX5-SUBSCRIPTION`）；申辦綁定於測試中以合成字典注入 |
| 2. 合法等值金額依 6 位小數契約比較且拒非法型別／非有限值 | `commands.py#_fixed_amount_matches` 複用 `plans.py#_AMOUNT` 與 `Decimal.is_finite()`，嚴格 `type(...) is str` + `InvalidOperation` | RED：`bool`、`int`、`float`、`Decimal`、`NaN`、`Infinity`、指數、`+`/`-`、前導零、逗號、空白、Unicode 數字、7 位小數、`contract_id=True` 等均未攔截 → GREEN：全部回 `["unknown"]`；`36000`／`36000.0`／`36000.00`／`36000.000000`、`1200`／`1200.0`／`1200.00`／`1200.000000` 及零元 `"0"`／`"0.00"`／`"0.000000"` 皆正確通過 | 同上 `149 passed`（exit `0`）；另於 `344af339` 唯讀重跑 `.artifacts/ux5-cross-1227-15/pricing/test_bound.py` → exit `0`（`2 passed`：`36000` 正常 7 待辦、`36000.01` 回 `["unknown"]`／`verify_before_action`） | 政策面金額容差／四捨五入規則未核定，本卡不訂新容差 |
| 3. 全部同類讀取端沿同一正式路徑且移除被取代邏輯 | `http.py#acceptance`、`http.py#read` → `QuoteCommands.details` → `QuoteCommands.application`；`composition.py#subscription_progress` | 已以 `git grep` 確認模組內僅單一定義與單一呼叫核心；跨客戶（`customer=` 不符）回 `["unknown"]`，異摘要無綁定回 `["application"]`／`no_application`；撤回已接受報價遇不符回 `verify_before_action`；政策移除時 `accepted=False` | 同上 `149 passed`；`git grep` 見第 2 節 | 正式宿主的 `resolve_application` 實作待 `UX5-SUBSCRIPTION` G9 整合 |
| 4. 回歸、契約、SQL、文件、公開倉庫檢查（實跑／略過／預期失敗分列） | `test_ux5_pricing_subflow_behavior.py` L878 1 行 fixture 對齊；其餘全套未改 | 全套定價無非預期回歸；G9／G10／G15 三項 strict xfail 照常 | `pytest -q -rs $T` → exit `0`（`622 passed, 98 skipped, 3 xfailed`；98 略過皆為需 hosted PG16 雙連線：方案 61、報價 37）；`pytest -q --runxfail $T/test_ux5_pricing_subflow_behavior.py` → exit `1`（`46 passed, 3 failed`：僅 G9 `422 extra_forbidden`、G10 `201 issued`、G15 機會 `open`）；`pytest -q -rs qa/test_ux_v4_subscriptions.py` → exit `0`（`5 passed`）；`node --test $T/*.test.mjs` → exit `0`（`104 passed, 0 failed, 0 skipped`）；`validate_contracts.py` exit `0`（14 模組／321 ops／627 schemas／76 events／584 正例／597 反例）；`validate_sql.py` exit `0`（14 檔／2819 語句）；`validate_docs.py` exit `0`（253 驗收／182 追蹤）；`git diff --check origin/dev` exit `0`；`check_public_repository.py` exit `1`（僅因工作樹既有未追蹤 symlink `apps/admin/node_modules`，追蹤檔 2,583 檔等價檢查 PASS） | Hosted PG16 雙連線／RLS、steward 正式契約/migration 與 CI 完整檢查待同候選獨審後執行 |
| 5. 完整 UC-13 差異表與跨模組缺件誠實揭露 | 見第 4 節 | 已依 `UX4-SUBSCRIPTION`、DEV-1～DEV-18 及本卡實測逐條核對 | 文件 `tests/modules/pricing/ux5-quote-commands.md` | 需由 `Codex2` 對同版候選獨立審查 |

註：`pytest` 每次執行皆含 2 則既有相依套件棄用警告（`opentelemetry._logs`、`starlette.testclient` `httpx`），非本次變更引入。

### 4. 完整 UC-13 差異表（對照 `UX4-SUBSCRIPTION` 及 DEV-1～DEV-19）

狀態定義：**已符合**（本庫正式邏輯與實跑證據具備，若屬提案層或合成替身另行註記）、**需修改**（已有部分實作，仍缺正式接線／契約／畫面／外部整合或政策）、**缺**（跨模組核心功能或交付物尚未實作）。

#### 4.1 子流程步驟與例外（UC-13-A～E）

| 子流程／項目 | 狀態 | 既有實作與證據 | 仍缺／跨模組受阻 |
| --- | --- | --- | --- |
| **UC-13-A** 步驟 1–5（定義服務與頻率、成本與容量估算、原約關係、核准固定費與生效日、新有效版本） | 需修改 | `plans.py`、`plan_repository.py`、`http.create_plan_router`（DEV-13／14／18）；`test_ux5_plan_versions.py`、`test_ux5_plan_persistence.py`、`test_gap_a_n01_*` | 方案 API 尚未登錄正式 `api/openapi.yaml`／`app.py`；61 項 PG16 雙連線測試待 hosted |
| **UC-13-A-E01** 成本或容量缺依據停草案 | 已符合 | `PlanTerms.missing()`、`review_plan_incomplete` | 正式成本／容量權威來源待接 |
| **UC-13-A-E02** 調價不改內容不溯及舊約 | 已符合 | `e02_price_only_revision_does_not_claim_more_service_or_touch_old_fees` | — |
| **UC-13-A-E03** 超負荷停止新承接／候補 | 需修改 | `QuoteCommands._gate` 阻擋超負荷／暫停報價與預覽（DEV-16／18） | 候補流程與正式容量即時來源待接 |
| **UC-13-B** 步驟 1–5（查資料品質、選下期或升級、比較留存與成本、檢視預期效益、送報價核准） | 需修改 | `assessment.py`、`assessment_service.py`、`assessment_http.py`、`PricingJournal` 保存選擇（DEV-1／5／8～12／18）；`b_n01_*`、`test_gap_b_n01_*` | 正式資料治理來源與 `api/openapi.yaml` 尚未登錄；授權帶轉送核決者未實作 |
| **UC-13-B-E01** 資料用途未涵蓋限制使用 | 已符合 | `DisclosurePolicy` 區分遮蔽 404 與核定本人 403 `ASSESSMENT_PURPOSE_RESTRICTED`（DEV-18） | 正式披露政策預設關閉，待治理核定 |
| **UC-13-B-E02** 實績未知標可信度不造數 | 已符合 | `test_ux5_assessment_authority.py`、`test_ux5_assessment_http.py`、`ux5-value-assessment-panel.test.mjs` | — |
| **UC-13-B-E03** 政策未核定僅可試算 | 已符合 | `test_b_e03_*`、`test_policy_check_not_bypassed_by_matching_effective_progress` | 正式公司政策待核定（維持 TBD） |
| **UC-13-C** 步驟 1–5（檢視條件與權限、核准／退回修訂、對客預覽、送 LegendFlow、檢查版本與有效期） | 需修改 | `QuoteCommands`、`http.create_quote_router`、`/send` 與 `delivery_request`（DEV-2～4／6／18）；`c_n01_*`、`test_gap_c_n01_*` | 外部 LegendFlow 真實傳送／驗簽與正式 `api/openapi.yaml`／`pricing.quote_changed` 事件待接 |
| **UC-13-C-E01** 主管退回後須修訂新版並保留歷史 | 已符合 | `Quote.revise` 擋無變更重提，`diff` 與原理由保留（DEV-18） | — |
| **UC-13-C-E02** 客戶接受舊版或過期版阻擋並留澄清 | 已符合 | `QuoteCommands._clarify` 依時間序核對首次核准原件並保留澄清紀錄、回 409（DEV-18） | — |
| **UC-13-C-E03** 送達／接受回執未知待查不重送 | 已符合 | `delivery_request` 登記後僅 `lookup`；`unknown` 重送不增版號／事件 | 外部供應商真實查回待接 |
| **UC-13-D** 步驟 1–6（連 UC-04 原申辦、檢核條件、權益關係、預收與認列、促成歸屬、履約義務） | 缺 | 報價端接受證據與 **DEV-19 條件一致性查核**已完成（`test_ux5_application_terms.py`、`test_bound.py`） | **G9** 申辦接收 `accepted_quote` 並唯一消費（`UX5-SUBSCRIPTION`）；**G10** 無契約拒建應收（`UX5-LEDGER`）；歸屬／履約全鏈整合待各卡完成 |
| **UC-13-D-E01** 付款未知或條件未齊顯示缺項 | 需修改 | **DEV-19** 已確保 `QuoteCommands.application` 對金額／幣別／週期／綁定／型別不符回 `["unknown"]` 並保留 `accepted` 原件 | **G11** 正式申辦綁定來源仍待 `UX5-SUBSCRIPTION`（G9）接線 |
| **UC-13-D-E02** 升級取代日期重疊或空窗提示 | 需修改 | 報價端 `assess_period_conflict` 已提示 `overlap`／`break`／`unknown`（DEV-17） | 契約端防重疊／空窗仍保留於 UC-04 G9 |
| **UC-13-D-E03** 容量臨時不足提示風險 | 已符合 | `test_gap_d_e03_*`、`test_an_accepted_quote_keeps_the_answer_and_shows_the_plan_is_blocked` | 正式替代方案與退費流程待宿主串接 |
| **UC-13-E** 步驟 1–5（辨識報價／已簽約、記錄拒絕原因、比較替代條件、維持原約、回寫原批次） | 需修改 | 過期即時計算（G13）、`customer_reason` 與內部理由分離（G14）、原約不變（DEV-18） | **G15** CRM 原機會回寫結果與批次分母統計（`UX5-OPPORTUNITY`） |
| **UC-13-E-E01** 核准後容量不足停未送／標待處理 | 已符合 | `test_gap_e_e01_*`、`test_a_stopped_plan_never_prevents_a_withdrawal` | — |
| **UC-13-E-E02** 已簽約要求取消須提示轉 UC-04／16 | 需修改 | `read` 顯示 `contract_impact="contract_review"`；**DEV-19** 確保進度不符時回 `"verify_before_action"` | 正式跨模組申辦與契約連結待 **G9／G11**（`UX5-SUBSCRIPTION`） |
| **UC-13-E-E03** 拒絕後跨業務再報價抑制 | 需修改 | `QuoteCommands` 同租戶同客戶同服務拒絕阻擋與 `cleared_refusals`（G16，DEV-18） | CRM 端重複機會合併與跨渠道聯絡抑制待 `UX5-OPPORTUNITY`／CRM 實接 |

#### 4.2 畫面狀態（S13.1～S13.3）與 UX5-FOUNDATION 規則

| 畫面／規則 | 狀態 | 既有證據 | 仍缺 |
| --- | --- | --- | --- |
| **S13.1** 服務方案及容量版本（草案、有效、容量不足、版本失效、載入失敗） | 需修改 | `ServicePlanWorkbench` 掛載 `StatePanel`、`ActionBar`、`confirmImpact`，涵蓋 `draft`/`effective`/`capacity_insufficient`/`expired`/`suspended`/`source_unavailable`；1440×900 JSDOM 輸出於 [ux5-fixed-quote-workbench.md](ux5-fixed-quote-workbench.md)（104 項 Node 測試 PASS） | 正式路由／宿主尚未接線；無真實瀏覽器 1440×900 截圖與 Playwright 行為測試 |
| **S13.2** 內部價值評估與固定報價工作頁（僅可試算、資料未知、預期效益下降、超出授權帶、客戶需求已變） | 需修改 | `ValueAssessmentPanel` 呈現僅試算、資料未知、預期效益下降、用途受限、載入失敗與保存競爭（104 項 Node 測試 PASS） | 「超出授權帶轉送核決者」與「客戶需求已變」之完整宿主互動及真實瀏覽器測試仍缺 |
| **S13.3** 報價核准、客戶決定與申辦銜接（待核准、待客戶決定、接受但尚未成立、拒絕／過期、回執未知） | 需修改 | `FixedQuoteWorkbench` 呈現上述狀態、未成立條件清單、`contract_impact`、期間衝突、澄清紀錄與查原件不重送（104 項 Node 測試 PASS） | 正式宿主未接通 `onViewApplication` 至真實 UC-04；無真實瀏覽器測試 |
| **UX5-FOUNDATION** 共用狀態與互動規則 | 需修改 | 已使用 `StatePanel`、`ActionBar`、`confirmImpact`；負向權限、撤權遮蔽、結果未知、競爭 409／412 與重掛隔離均於 JSDOM 測試通過 | 待正式 App shell 掛載後於真實環境驗收 |
| **1440×900 繁中畫面與行為測試** | 缺 | 既有僅為 JSDOM 合成測試（`tests/modules/pricing/*.test.mjs`）；本 VM 禁止啟動 dev server／Playwright | 尚無 `qa/test_ux_v5_pricing.py` 或 `apps/admin/tests/ux5/UX5-PRICING/` 真實瀏覽器測試與截圖 |

#### 4.3 設計規則與五項完成結果

| 項目 | 狀態 | 證明／缺件 |
| --- | --- | --- |
| 設計規則：公司核定方案、固定報價授權帶、資料目的、未核定僅可試算 | 需修改 | 政策缺席僅可試算、未核准方案阻擋、資料用途遮蔽均已測通；正式公司授權帶／門檻／核決政策仍 TBD |
| 完成結果 1：可報價服務有可履行內容、核定價格及容量依據 | 需修改 | `Plan` 與 `QuoteCommands._gate` 已驗證；正式成本／容量資料來源待接 |
| 完成結果 2：有可解釋商業假設的提案，不改價、不扣款、不承諾績效 | 已符合（合成層） | `test_b_n01_*`、`test_gap_b_n01_an_assessment_can_be_saved` 與對客預覽欄位白名單 |
| 完成結果 3：公司核准與客戶接受指向同一個固定報價版本 | 已符合（合成層） | `test_approval_and_consent_name_the_same_version_and_the_plan_behind_it`、`test_cannot_rebind_used_evidence_to_revision` |
| 完成結果 4：一次成交形成一致契約、權益、款項、歸屬及服務義務，未成立不提前算業績 | 缺（跨模組） | 報價接受本身不產生副作用已證，**DEV-19** 已補條件不一致不得誤報成立；全鏈成立仍受阻於 **G9／G11**（`UX5-SUBSCRIPTION`）、**G10**（`UX5-LEDGER`）與 UC-12 歸屬 G11 |
| 完成結果 5：無成交提案有清楚終點，保留現有權益及真實績效分母 | 需修改 | 拒絕／過期／撤回不改原約已證；真實績效分母回寫受阻於 **G15**（`UX5-OPPORTUNITY`） |

### 5. 母卡接回、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 狀態

- **不得登錄整體驗收**：本卡為獨立開發修復子卡，未更新母卡 `UX5-PRICING` 的 `operational_acceptance_sha` 或宣告整體驗收通過。
- **本卡候選交接**：待 `Codex2` 對同一候選 SHA 獨立審查、必要完整 CI 通過並合併後，由 Supervisor／母卡接回該 merge SHA 與本節證據。
- **跨模組與外部剩餘缺件**：
  1. `UX5-SUBSCRIPTION`：**G9／G11** 同意證據唯一消費、正式申辦寫入與 `resolve_application` 綁定。
  2. `UX5-LEDGER`：**G10** 無契約拒建應收。
  3. `UX5-OPPORTUNITY`：**G15** 原商機拒絕回寫與跨渠道聯絡抑制。
  4. Steward：`api/openapi.yaml`、`events/`、`config/rbac-matrix.csv`、`app.py` 掛載與正式 PG migration／RLS 套用。
  5. Hosted／真實驗收環境：PG16 雙連線 98 項（方案 61、報價 37）、真實 LegendFlow 傳送／驗簽、1440×900 繁中瀏覽器測試（`qa/test_ux_v5_pricing.py` 或 `apps/admin/tests/ux5/UX5-PRICING/`）與正式政策核定。
- **回退方式**：僅需還原 `commands.py` 單一函式檢查變更與對應測試，不涉及任何資料庫 schema、外部契約或既有原件異動。
