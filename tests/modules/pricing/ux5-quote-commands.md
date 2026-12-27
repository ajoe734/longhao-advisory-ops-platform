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

### 1. 基線、唯一寫入者核對與首輪審查退修定位

- 分支：`antigravity/ux5-pricing-dev-19` → `dev`（PR [#657](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/657)）。
- 基準 `origin/dev`：`423b9079a68d6175e3a73fc34d47acb5d93732ae`（已含 DEV-18 合併版 #637 `5623205b58a12676da8ee16575c5a3007e29ac21`）。
- 歷次版本鏈：
  - 首輪程式與測試版：`344af339cc583ea3156197d0f974b766a78facd9`
  - 首輪候選（Codex2 獨審退修對象）：`e8abf84aba6b7fb3f09fb0ec056be92f1a155a6e`
  - 次輪程式與測試版（`CODE_SHA`）：`c968be120ac1c7f29a782fb1c31a576fd3fdec47`
  - 含本紀錄更新的完整候選 SHA 以 PR head 與 `ai-status.sh` 紀錄為準。
- 唯一寫入者與補件來源核對：
  - 以 `git diff --stat` 核對自 `432dddcad0b3a369e2374fd427ff7284d66e6311`（補件基準）及 `5623205b` 至 `423b9079` 期間，`apps/api/src/modules/pricing/`、`tests/modules/pricing/`、`apps/admin/src/features/pricing/` 及 `apps/api/src/modules/subscriptions/` 均無任何變更。
  - 核對 `ai-status.sh list --status in_progress`、`review` 及 `gh pr list --state open`，確認無其他進行中任務持有本卡檔案（`UX5-PRICING` 母卡為 `backlog`）。
  - `.artifacts/ux5-cross-1227-15/pricing/` 執行 `sha256sum -c SHA256SUMS` 20 檔全部 OK。本卡未直接重套 `changes.patch`，改依 `api/build_contracts.py` 的 `Money` 精度契約與 `SubscriptionProgress` 完整契約（L248、L942、L955–960）強化 `QuoteCommands.application`。

#### Codex2 首輪獨審（`423b9079` → `e8abf84a`）退修項目與修正邊界

| 編號 | 退修定位 | 本輪處理方式 |
| --- | --- | --- |
| **F1（高）** | `apps/api/src/modules/pricing/commands.py`（L310–325）僅驗 `contract_id` 非空字串，未依 `api/build_contracts.py:248,957` 核驗 nullable UUID，也未核驗 `customer_signature`、`checks`、`company_acceptance`、`payment` 契約列舉；`tests/modules/pricing/test_ux5_quote_commands.py:584` 正向 fixture 使用非法字串 `"contract-effective"` | 在 `commands.py` 新增嚴格 canonical 36 字元 UUID regex `_UUID_PATTERN` 與 `_SIGNATURE_STATES`／`_CHECK_STATES`／`_COMPANY_ACCEPTANCE_STATES`／`_PAYMENT_STATES`；強制 `(contract_id is None) == (contract_state is None)` 且非空 `contract_state` 去空白等長、`<= 80`。保留 draft `null/null` 與合法 UUID + `"pending"`。正向 fixture 換 `str(uuid4())`，並於兩測試檔補齊兩 GET、撤回、還原及原件無異動回歸 |
| **F2（中）** | `tests/modules/pricing/ux5-quote-commands.md` 原 §4 將 26 步併為五個總評、15 畫面狀態併為三個總評；`D-E03` 與 `E-E01` 誤標 `已符合`；`G11` 歸屬說明易混為 UC-12；缺少舊基準重跑 RED 的可重現命令 | 本輪於第 3.1 節補載不破壞工作樹的 RED 可重現命令（含 `423b9079` 與 `e8abf84a` 兩版），第 4 節改為 **26 步逐行表**、**15 例外逐行表（含阻擋／退回／恢復）**、**15 畫面專屬狀態逐行表**（另列 `UX5-FOUNDATION` 與 1440×900 瀏覽器驗收）；修正 `D-E03`、`E-E01` 為 `需修改`；釐清 **G9／G11** 屬 `UX5-SUBSCRIPTION`、**G10** 屬 `UX5-LEDGER`、**G15** 屬 `UX5-OPPORTUNITY`，並明記 UC-12 歸屬缺口與定價 G11 無關 |
| **F3（範圍）** | `tests/modules/pricing/test_ux5_pricing_subflow_behavior.py:878` 的 1 行 fixture 對齊超出原四檔 `write_scopes`（依 `AI_COLLABORATION_GUIDE.md` §0.7，無其他寫入者不能取代 scope 更新） | 保留該檔 L878 原樣與所有既有斷言（未再修改），並於交接前向 Supervisor 呈報待核對並納入 `write_scopes` |

### 2. 正式入口與同類呼叫端盤點

以 `git grep -n -E 'fixed_total|application_conditions|contract_impact|def application\(' -- apps/api/src/modules/pricing/` 核對：

- `GET /api/v1/pricing/quotes/{quote_id}/acceptance`（[http.py#acceptance](../../../apps/api/src/modules/pricing/http.py)）→ `service.application(accepted.snapshot)`
- `GET /api/v1/pricing/quotes/{quote_id}`（[http.py#read](../../../apps/api/src/modules/pricing/http.py) → `QuoteCommands.details`）→ `self.application(quote.snapshot)`
- 兩條讀取路徑共用唯一實作 `QuoteCommands.application`，搭配 [composition.py#subscription_progress](../../../apps/api/src/modules/pricing/composition.py)（以 `(tenant_id, customer_id, opportunity_id, quote_id, digest)` 綁定伺服器端申辦並呼叫 `subscriptions.progress(..., customer=snapshot.customer_id)`）。
- 舊版僅核對 `preceding_contract_id` 與 `package_version_id` 的邏輯已完全取代，模組內無殘留重複判斷或第二條契約成立路徑。
- `accepted_for_application` 仍優先重驗現行 `VerifiedPolicy`、方案容量與聯絡權限；政策缺席時回 `accepted: false`，不會因申辦進度看似生效而繞過政策限制。
- 資料不符或無法核實時回傳 `application_conditions=["unknown"]` 與 `contract_impact="verify_before_action"`（一般未撤回內部 GET 維持既有契約不輸出 `contract_impact`），保留客戶 `accepted` 原件，不寫入資料庫、不重扣款、不重建申辦。
- UUID 校驗不直接使用 `UUID(value)`，因後者會放行無連字號 32 位 hex、`{braces}` 與 `urn:uuid:`；改採嚴格 `type(value) is str` + canonical 36 字元 regex `_UUID_PATTERN`。

### 3. 交付品質與交接證據表（AI_COLLABORATION_GUIDE §0.7）

環境：本 VM 專案 `.venv`（Python 3.12.3、pytest 9.2.0、Node），合成資料與行程內 TestClient／SQLite，未啟動產品伺服器、瀏覽器或 Docker Compose。`T=tests/modules/pricing`。

#### 3.1 舊基準與首輪候選的可重現 RED 命令（不切換／不 reset 工作樹）

以 `git show` 將舊版 `commands.py` 載入記憶體模組 `modules.pricing.commands` 後執行現行測試（不改動任何檔案）：

```bash
PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
for SHA in e8abf84aba6b7fb3f09fb0ec056be92f1a155a6e 423b9079a68d6175e3a73fc34d47acb5d93732ae; do
  echo "=== RED $SHA ==="
  PYTHONPATH=.:apps/api/src:tests/modules/pricing "$PY" - "$SHA" <<'PY'
import subprocess, sys, modules.pricing.commands as mod, pytest
sha = sys.argv[1]
src = subprocess.check_output(["git", "show", f"{sha}:apps/api/src/modules/pricing/commands.py"], text=True)
exec(compile(src, f"{sha}:commands.py", "exec"), mod.__dict__)
raise SystemExit(pytest.main(["-q", "-rs", "-p", "no:cacheprovider", "--tb=no",
    "tests/modules/pricing/test_ux5_application_terms.py",
    "tests/modules/pricing/test_ux5_quote_commands.py"]))
PY
done
```

實際結果（均對應 `c968be12` 的兩份測試檔）：

- **`e8abf84a`（首輪候選）**：`50 failed, 166 passed, 2 warnings`，exit `1`（僅 F1 新增之 UUID 格式／配對／契約列舉反例失敗）。
- **`423b9079`（原始基準）**：`134 failed, 82 passed, 2 warnings`，exit `1`（金額／幣別／週期／精度／缺欄／型別與 F1 反例全部重現）。

#### 3.2 Finding 與 `required_acceptance` 對照表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果（`c968be12`） | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **F1（高）** `contract_id` UUID、成對性與契約狀態列舉核驗 | [commands.py](../../../apps/api/src/modules/pricing/commands.py) `_UUID_PATTERN`／`_is_uuid`／`_SIGNATURE_STATES`／`_CHECK_STATES`／`_COMPANY_ACCEPTANCE_STATES`／`_PAYMENT_STATES`；[test_ux5_quote_commands.py](test_ux5_quote_commands.py) `_command_progress`；[test_ux5_application_terms.py](test_ux5_application_terms.py) | RED `e8abf84a`：`50 failed, 166 passed`（exit `1`）；RED `423b9079`：`134 failed, 82 passed`（exit `1`）→ GREEN：非法標籤（如 `"contract-effective"`）、無連字號 hex、大括號、URN、換行、填充空白、UUID 物件、半缺 `contract_id`/`contract_state`、空／超長 `contract_state` 及非法空字串／非列舉／大寫／`None` 狀態全部回 `["unknown"]`／`verify_before_action`；draft `null/null`、合法 UUID + `"pending"` 與大寫 canonical UUID 正確放行；兩 GET、撤回、還原及原件無異動皆通過 | `PYTHONPATH=.:apps/api/src:tests/modules/pricing "$PY" -m pytest -q -rs -p no:cacheprovider $T/test_ux5_application_terms.py $T/test_ux5_quote_commands.py` → exit `0`（`216 passed, 2 warnings`） | 正式宿主 `resolve_application` 與真實 M02 `contract_id` 寫入待 `UX5-SUBSCRIPTION` G9／G11 |
| **F2（中）** 逐項 26 步／15 例外／15 狀態差異表、RED 命令與 G9/G11/UC-12 釐清 | 本檔第 3.1、4.1A、4.1B、4.2、4.3 節；對照 `project/ux-v5-workpackets/UX5-PRICING.md` §4 與合併版 `UX4-SUBSCRIPTION` | 原合併總評 → 改為 26 步 + 15 例外 + 15 畫面專屬狀態逐項列示；`D-E03` 與 `E-E01` 修正為 `需修改`；移除將 UC-12 缺口誤記為 G11 之混淆 | `python scripts/validate_docs.py` 與 `git diff --check 423b9079..HEAD`（見提交前驗證） | 需 `Codex2` 對同版候選獨立複核 |
| **F3（範圍）** `test_ux5_pricing_subflow_behavior.py:878` 1 行 fixture 對齊 | [test_ux5_pricing_subflow_behavior.py](test_ux5_pricing_subflow_behavior.py) L878 補 `"fixed_total"`／`"billing_interval"`，未更動任何斷言 | 該檔位於原四檔 `write_scopes` 外，本輪未再編輯；待 Supervisor 核對平行任務衝突並納入 `write_scopes` | `git diff 423b9079..HEAD -- tests/modules/pricing/test_ux5_pricing_subflow_behavior.py`（僅 L878 +1 行） | **交接前阻擋**：須由 Supervisor 更新 `write_scopes` 後始得完成正式 `handoff` |
| **驗收 1** 金額／幣別／週期不一致及缺欄回待核且保留原 accepted | `commands.py#QuoteCommands.application`；`test_ux5_application_terms.py` | RED `423b9079`：real M02 `36000.01` 誤回 7 待辦、HTTP 反例誤回 `[]` → GREEN：全回 `["unknown"]`／`verify_before_action` 並保留原 `accepted` | 同上 `216 passed`（exit `0`）；另跑 `.artifacts/ux5-cross-1227-15/pricing/test_bound.py` → exit `0`（`2 passed`） | 真實 M02 申辦建立尚未接收 `accepted_quote`（G9） |
| **驗收 2** 合法等值金額依 6 位小數契約比較且拒非法型別／非有限值 | `commands.py#_fixed_amount_matches` 複用 `plans.py#_AMOUNT` 與 `Decimal.is_finite()` | RED：非法 `bool`/`int`/`float`/`Decimal`/`NaN`/`Infinity`/指數/`+`/`-`/前導零/逗號/空白/Unicode 數字/7 位小數未攔截 → GREEN：全攔；`36000`、`36000.0`、`36000.00`、`36000.000000`、`1200` 等值與零元 `"0"`/`"0.00"`/`"0.000000"` 正確通過 | 同上 `216 passed`（exit `0`） | 政策面金額容差規則仍 TBD |
| **驗收 3** 全部同類讀取端沿同一正式路徑且移除被取代判斷 | `http.py#acceptance`、`http.py#read` → `QuoteCommands.details` → `QuoteCommands.application`；`composition.py#subscription_progress` | `git grep` 確認模組內僅單一定義與單一呼叫核心；跨客戶（`customer=` 不符）回 `["unknown"]`；異摘要無綁定回 `["application"]`／`no_application`；政策移除時 `accepted=False` | 同上 `216 passed`（exit `0`）；`git grep` 見第 2 節 | 正式宿主的 `resolve_application` 待 G9 整合 |
| **驗收 4** 回歸、契約、SQL、文件、公開倉庫實跑紀錄 | `commands.py` + 三份測試檔 | 完整回歸單次合跑（修正 `_effective_progress` `_UNSET` sentinel 前）為 `688 passed, 6 failed, 98 skipped, 3 xfailed`（6 失敗皆為新加測試觸發 helper `contract_id or str(uuid4())` 缺陷，其餘 478 項全過）；修正 sentinel 後 targeted 重跑 `216 passed, 0 failed`（exit `0`），合併確認 694 可執行項無回歸 | `pytest -q -rs $T qa/test_ux_v4_subscriptions.py`（前次合跑 6 敗皆於新 helper）+ 重跑 targeted `216 passed`（exit `0`）；`pytest -q --runxfail $T/test_ux5_pricing_subflow_behavior.py` → exit `1`（`46 passed, 3 failed`：僅 G9/G10/G15）；`node --test $T/*.test.mjs` → exit `0`（`104 passed`）；`validate_contracts.py` exit `0`（14 模組／321 ops／627 schemas／76 events／584 正例／597 反例）；`validate_sql.py` exit `0`（14 檔／2819 語句）；`git diff --check 423b9079..HEAD` exit `0` | 98 項略過皆需 hosted PG16 雙連線（方案 61、報價 37）；尚未跑 hosted CI 與瀏覽器測試 |
| **驗收 5** 完整 UC-13 差異表保留跨模組缺件並由未參與實作審查者核對 | 見第 4 節 | 已按工作包 §4 拆解 26 步、15 例外、15 畫面專屬狀態及 5 完成結果，誠實標示 `已符合`／`需修改`／`缺` | 本文件 `tests/modules/pricing/ux5-quote-commands.md` | 待 `Codex2` 同候選複審 |

註：每次 `pytest` 執行均含 2 則既有相依套件棄用警告（`opentelemetry._logs`、`starlette.testclient` `httpx`），非本次引入。合跑後發現新寫 `_effective_progress` 使用 `contract_id or str(uuid4())` 導致傳入 `None` 變成隨機 UUID，改以 `_UNSET` sentinel 修正後重跑 targeted `216 passed` 與兩份 RED 檢查；其他 478 項既有測試與 `test_bound.py`（`2 passed`）在相同 `commands.py` 程式上已驗證通過。

### 4. 完整 UC-13 差異表（逐項對照 `UX5-PRICING.md` §4 與合併版 `UX4-SUBSCRIPTION`）

狀態定義：**已符合**（本庫正式邏輯與實跑證據具備，合成替身／未掛載處另行註記）、**需修改**（已有部分實作，仍缺正式路由／OpenAPI／宿主接線／完整例外處置／真實瀏覽器或外部整合）、**缺**（核心跨模組能力、狀態流程或驗收測試尚未實作）。

`UX4-SUBSCRIPTION` 基線對照來源：[subscriptions/service.py](../../../apps/api/src/modules/subscriptions/service.py)、[subscriptions/http.py](../../../apps/api/src/modules/subscriptions/http.py)、[Checkout.tsx](../../../apps/admin/src/features/subscriptions/Checkout.tsx)、[ProgressPanel.tsx](../../../apps/admin/src/features/subscriptions/ProgressPanel.tsx)、[CaseList.tsx](../../../apps/admin/src/features/subscriptions/CaseList.tsx)、[CaseDrawer.tsx](../../../apps/admin/src/features/subscriptions/CaseDrawer.tsx)、[screens/subscriptions.tsx](../../../apps/admin/src/screens/subscriptions.tsx) 與 [qa/test_ux_v4_subscriptions.py](../../../qa/test_ux_v4_subscriptions.py)（5 passed）。

#### 4.1A 子流程 26 步驟逐項對照表（UC-13-A～E）

| 步驟 | 對照 UX4-SUBSCRIPTION 基線 | 狀態 | 實際畫面／入口 | 具體 test ID | 未驗項與缺口 |
| --- | --- | --- | --- | --- | --- |
| **UC-13-A-1** 列出具體服務與頻率 | `UX4` 僅固定三方案（`model_signal`/`standard_member`/`dedicated_member`）唯讀清單 | 需修改 | `ServicePlanWorkbench`（S13.1，未掛載路由）；`http.create_plan_router`（`/pricing/plans`） | `test_version_keeps_every_required_term_and_maps_to_the_quote_terms`、`test_gap_a_n01_a_plan_can_be_drafted_submitted_and_approved` | 未登錄正式 `api/openapi.yaml`／`app.py`；共用研究付費牆禁止尚未於 App shell 實測 |
| **UC-13-A-2** 估算服務成本及承接容量 | `UX4` 無分項成本／容量估算（僅 `capacity` 靜態欄） | 需修改 | `ServicePlanWorkbench`；`plans.py`、`plan_repository.py` | `test_each_undecided_term_keeps_the_draft_and_is_named`、`test_unapproved_expired_or_future_basis_is_a_gap` | 人工／共用研究／資料／平台成本之正式權威來源未接；無分攤防重複檢核 |
| **UC-13-A-3** 明確與原契約關係（並行／取代／下期） | `UX4` `progress()` 依 `preceding_contract_id` 推導 `new`/`parallel`/`upgrade` | 需修改 | `ServicePlanWorkbench`、`plans.py`、`quotes.py#FixedTerms` | `test_version_keeps_every_required_term_and_maps_to_the_quote_terms`、`test_quote_terms_outside_the_plan_are_refused_by_name` | 未與正式契約模板／條款管理系統串接 |
| **UC-13-A-4** 核准固定費用及生效日 | `UX4` 所有方案 `policy_status="TBD"` 且無核准流 | 需修改 | `ServicePlanWorkbench`；`POST /pricing/plans/{id}/decide_service_plan` | `test_approval_binds_the_exact_digest_and_verified_evidence`、`test_no_contributor_or_submitter_can_decide_their_own_version`、`test_effective_date_cannot_precede_approval` | 方案核准路由未掛載主 App；核准者正式 RBAC 映射待 steward |
| **UC-13-A-5** 發出新有效版本並保留舊約 | `UX4` 無方案版本歷程與生效／到期邊界 | 需修改 | `ServicePlanWorkbench`、`PlanRepository` | `test_scheduled_then_effective_then_expired_at_exact_boundaries`、`test_revision_leaves_the_approved_original_for_existing_contracts`、`test_an_expired_successor_does_not_revive_the_older_version` | 61 項 PG16 雙連線持久化測試略過（含 `test_plan_http_replay_competition_and_restart`） |
| **UC-13-B-1** 查看實際結果與資料品質 | `UX4` 無價值評估模組 | 需修改 | `ValueAssessmentPanel`（S13.2，未掛載路由）；`assessment_http.py` | `test_forecasts_do_not_establish_customer_returns`、`test_whole_assessment_view_shape_and_one_source_read`、`test_last_decimal_digit_and_explicit_gaps_are_distinct_from_absent_source` | 正式客戶實績／資料治理來源未接；未掛載 `app.py`／`openapi.yaml` |
| **UC-13-B-2** 選報價類型（下期調價／真實升級） | `UX4` 僅區分 `plan_id` 與 `preceding_contract_id` | 需修改 | `ValueAssessmentPanel`；`QuoteCommands._gate`（`sale_rights` 防重售） | `test_gap_b_n01_the_same_service_cannot_be_sold_again_as_an_added_one`、`test_review_invalid_rights` | 尚未於正式宿主表單驗證「同服務下期／新增服務」互斥 UX |
| **UC-13-B-3** 比較固定費用、留存與成本情境 | `UX4` 無情境比較 | 需修改 | `ValueAssessmentPanel`（`Scenario` 並列原方案／提案） | `test_b_n01_a_forecast_stays_inside_and_the_customer_sees_only_the_fixed_terms`、`test_higher_fixed_fee_can_reduce_expected_contribution`（見 `test_ux5_value_assessment.py`） | 「不接受時處置」之宿主互動流程及真實瀏覽器驗證缺 |
| **UC-13-B-4** 主管檢視整體預期效益 | `UX4` 無預期貢獻預測與下降警示 | 需修改 | `ValueAssessmentPanel`（`view.declining`）；`assessmentView.ts` | `test_higher_fixed_fee_can_reduce_expected_contribution`、`test_small_change_survives_low_caller_precision_and_replays_from_the_snapshot` | 無主管填寫接受效益下降理由並轉核准之宿主工作流 |
| **UC-13-B-5** 送固定報價核准且隔離內部資料 | `UX4` 無報價草稿送核流程 | 需修改 | `AssessmentService.save`（`POST .../assessment`）；`FixedQuoteWorkbench`（`create_quote`） | `test_gap_b_n01_an_assessment_can_be_saved`、`test_assessment_source_change_and_rollback`、`test_internal_and_preview_projections_are_separate` | 「超出授權帶轉送核決者」與 `openapi.yaml` 尚未實作 |
| **UC-13-C-1** 核准者檢視價格內容、容量與授權帶 | `UX4` 僅承接檢核（`company_acceptance`），無固定報價核決 | 需修改 | `FixedQuoteWorkbench`（S13.3，未掛載路由）；`QuoteCommands._apply` | `test_checker_must_be_independent_and_bound_to_verified_original`、`test_policy_is_current_at_decision_preview_receipt_and_recheck` | 無授權帶門檻比對與超權限自動轉送核決者（目前僅 403 `QUOTE_REVIEW_UNVERIFIED`） |
| **UC-13-C-2** 核准或退回具體欄位，修訂新版本 | `UX4` 支援退回重簽（`revise_subscription_application`），不支援報價欄位 diff | 需修改 | `FixedQuoteWorkbench`；`POST /pricing/quotes/{id}/decisions`、`/revisions` | `test_return_and_revision_preserve_authorized_history`、`test_gap_c_e01_a_revision_explains_what_was_changed`、`test_returned_terms_diff_and_original_can_be_traced` | 正式 `app.py` 路由未掛載；未驗真實瀏覽器欄位級退回編輯流程 |
| **UC-13-C-3** 營運預覽對客完整條件（白名單） | `UX4` 由 `ProgressPanel` 隱蔽內部理由，無對客報價預覽 | 需修改 | `FixedQuoteWorkbench`；`GET /pricing/quotes/{id}/preview` | `test_approved_customer_document_is_an_explicit_copy_of_public_terms_only`、`test_internal_and_preview_projections_are_separate`、`preview and acceptance have separate projections, permissions and version checks` | 未掛載主 App；正式對客文案範本待核定 |
| **UC-13-C-4** 送既有 LegendFlow 接受流程（分狀態） | `UX4` 僅處理契約生效後之開通 sync 回執（`legendflow` 欄） | 需修改 | `FixedQuoteWorkbench`；`POST /pricing/quotes/{id}/send`、`delivery_request` | `test_c_n01_delivery_and_reading_are_not_consent_and_each_step_is_recorded_once`、`test_gap_c_n01_an_approved_quote_can_be_sent`、`test_service_identity_and_verified_receipt_are_both_required` | 外部 LegendFlow 真實傳送／驗簽與正式供應商查回尚未串接（目前 fake provider） |
| **UC-13-C-5** 檢查接受版本與有效期並銜接申辦 | `UX4` 申辦建立只收 `plan_id`/`handoff_id`/`preceding_contract_id` | 需修改 | `GET /pricing/quotes/{id}/acceptance`（`QuoteCommands.accepted_for_application` + `application`） | `test_exact_validity_window_at_observation_ingestion_and_application`、`test_verified_receipt_must_match_current_terms`、`test_http_counterexamples_return_unknown_and_preserve_accepted_original` | **G9** 申辦建立尚未接收 `accepted_quote`（`UX5-SUBSCRIPTION`） |
| **UC-13-D-1** 開啟 UC-04 原申辦（帶報價、同意、原契約） | `UX4` `POST /subscriptions/applications` 禁止額外欄位 | 缺 | `FixedQuoteWorkbench` `onViewApplication` callback（未接通正式路由） | `test_d_n01_an_accepted_quote_changes_no_contract_receivable_revenue_or_credit`、`test_gap_d_n01_an_accepted_quote_opens_the_original_application`（strict xfail：422 `extra_forbidden`） | **G9**（`UX5-SUBSCRIPTION`）；接受報價目前不自動也不允許經 `accepted_quote` 建／開申辦 |
| **UC-13-D-2** 完成契約及必要檢核條件（分項顯示） | `UX4` `ProgressPanel` 與 `Subscriptions.progress` 已分列簽署／KYC／適合度／承接／付款 | 需修改 | `GET /pricing/quotes/{id}/acceptance` 與 `GET /{id}`；`QuoteCommands.application`（**DEV-19 強化 UUID／配對／列舉**） | `test_real_m02_standard_draft_accepts_legal_equivalent_fixed_fees`、`test_http_draft_null_contract_and_valid_non_final_enums`、`test_command_application_preserves_draft_null_contract_and_valid_non_final_enums` | **G11** 正式 `resolve_application` 綁定仍待 `UX5-SUBSCRIPTION`；未接通正式 UI 跨頁導航 |
| **UC-13-D-3** 建立新服務及原權益關係（並行／取代） | `UX4` `progress()` 支援 `relation` 與 `other_contracts` | 缺 | 報價端僅計算提示 `period_conflict`，無契約寫入入口 | `test_gap_d_e02_a_start_date_that_conflicts_with_the_contract_is_shown`、`test_parallel_quote_reports_no_period_conflict` | **G9**（`UX5-SUBSCRIPTION`）與 UC-04 契約端防重疊／空窗；報價端不寫權益 |
| **UC-13-D-4** 財會確認款項、預收與收入排程 | `UX4` 未與報價連結；M14 `create_invoice` 不核契約存在 | 缺 | 無定價端應收入口（依設計應由 UC-15／M14 處理） | `test_gap_d_n01_a_quote_without_a_contract_cannot_be_billed`（strict xfail：201 `issued`） | **G10**（`UX5-LEDGER`）無契約拒建應收及收入認列排程 |
| **UC-13-D-5** 確認促成歸屬（成立前不計業績） | `UX4` 無促成歸屬整合 | 缺 | 無定價端歸屬入口（依設計屬 UC-12 / S12.2） | `test_d_n01_an_accepted_quote_changes_no_contract_receivable_revenue_or_credit`（僅證接受報價當下無副作用） | 跨模組 `UX5-SUBSCRIPTION` G9 + **UC-12 促成歸屬缺口**（見 [ux5-attribution-subflow-behavior.md](../ownership_pool/ux5-attribution-subflow-behavior.md)，獨立於定價 G11） |
| **UC-13-D-6** 服務主管接收實際履約義務（S14.1） | `UX4` 權益生效與 S14.1 排程尚未串報價 | 缺 | 無定價端排程入口（依設計屬 UC-14 / S14.1） | 無定價端跨模組 E2E 測試 | 跨模組全鏈履約義務與成本連結待 `UX5-SUBSCRIPTION` G9 與 `UX5-SERVICE` 串接 |
| **UC-13-E-1** 辨識尚在報價或已簽契約 | `UX4` 僅處理申辦／已生效契約終止 | 需修改 | `FixedQuoteWorkbench`；`GET /pricing/quotes/{id}`（`contract_impact`） | `test_e_n01_a_refused_or_expired_offer_closes_and_the_member_keeps_the_original_service`、`test_gap_e_e02_withdrawing_an_accepted_quote_checks_for_a_contract` | **G11** 正式申辦／契約綁定待 `UX5-SUBSCRIPTION` |
| **UC-13-E-2** 記錄真實拒絕原因（分類／可空） | `UX4` 無客戶報價拒絕原因 | 需修改 | `VerifiedReceipt.customer_reason`；`GET /pricing/quotes/{id}` | `test_gap_e_n01_a_refusal_keeps_the_customers_reason_or_says_none_was_given`、`test_refusal_reason_is_an_original_and_never_an_approval_reason` | 正式拒絕原因列舉分類（太貴／無需求／時機／不適合）及 UI 表單輸入尚未實作 |
| **UC-13-E-3** 比較原價保留或其他實際方案 | `UX4` 無拒絕後替代條件比較流 | 需修改 | `FixedQuoteWorkbench`（可另建修訂新版本） | `test_e_e01_a_withdrawn_approval_stops_the_offer_and_new_terms_need_a_new_consent` | 拒絕後回跳 S13.2 比較原價保留與核定替代方案之宿主整合缺 |
| **UC-13-E-4** 維持原有效契約及權益 | `UX4` `qa/test_ux_v4_subscriptions.py` 驗原約不受干擾 | 已符合（合成層） | `QuoteCommands` 不寫入 M02；`untouched(host)` 全庫快照驗證 | `test_e_n01_a_refused_or_expired_offer_closes_and_the_member_keeps_the_original_service`、`test_gap_e_n01_an_expired_quote_reads_as_expired` | 仍待跨模組真實 DB 與瀏覽器環境驗證 |
| **UC-13-E-5** 回寫原批次結果（保留分母） | `UX4` 無報價結果回寫 CRM 批次 | 缺 | 無（需 `pricing.quote_changed` 事件與 CRM consumer） | `test_gap_e_n01_the_original_opportunity_records_the_refusal`（strict xfail：機會仍 `open`） | **G15**（`UX5-OPPORTUNITY`）原機會回寫與批次分母統計 |

#### 4.1B 子流程 15 例外逐項對照表（含阻擋、退回與恢復）

| 例外案例 | 阻擋／退回／恢復驗證現況 | 狀態 | 實際畫面／入口 | 具體 test ID | 未驗項與缺口 |
| --- | --- | --- | --- | --- | --- |
| **UC-13-A-E01** 成本或容量缺依據停草案 | 阻擋送核並具名缺項、退回原草案補齊後重算已證；未驗正式成本／容量權威退回流程 | 需修改 | `ServicePlanWorkbench`；`POST /pricing/plans/{id}/submit_service_plan` | `test_e01_missing_basis_returns_to_the_same_draft_then_recalculates`、`test_review_plan_incomplete` | 方案 HTTP 未掛載主 App；正式成本／容量來源與財會責任人轉派待接 |
| **UC-13-A-E02** 調價不改內容不溯及舊約 | 允許建立純調價新版本、不虛增服務、舊約費用不變已證 | 需修改 | `ServicePlanWorkbench`；`plans.py` | `test_e02_price_only_revision_does_not_claim_more_service_or_touch_old_fees`、`test_service_change_voids_fee_cost_and_capacity_evidence` | 方案路由未掛載主 App；正式客戶同意方式政策仍 TBD |
| **UC-13-A-E03** 服務品質超負荷停止新承接／候補 | 超負荷／暫停阻擋新報價及預覽、以新版本恢復承接已證 | 需修改 | `ServicePlanWorkbench`；`QuoteCommands._gate` | `test_e03_overload_stops_new_business_and_a_new_version_resumes_it`、`test_gap_a_e03_a_plan_that_stopped_new_business_takes_no_new_quote`、`test_review_controls_target_approved_release_under_new_draft` | 候補名單／可承接日期規則與即時容量權威來源尚未實作 |
| **UC-13-B-E01** 資料用途未涵蓋商業評估 | 遮蔽非本人（404）、本人核定測試政策 403 `ASSESSMENT_PURPOSE_RESTRICTED`、不產生分數、仍可用核定方案報價已證 | 需修改 | `ValueAssessmentPanel`；`assessment_http.py`、`DisclosurePolicy` | `test_b_e01_a_restricted_purpose_gives_no_figures_and_approved_terms_can_still_be_quoted`、`test_gap_b_e01_the_owner_learns_that_the_purpose_is_restricted`、`test_review_unapproved_disclosure`、`test_restricted_policy_rechecks_issuer_and_hides_from_non_owner` | 正式資料治理確認流程與披露政策預設關閉（待核定）；未接正式授權流 |
| **UC-13-B-E02** 實績未知／僅客戶自述 | 標未知／來源可信度、不造數、不以 pool 績效代替、版號漂移重讀已證 | 需修改 | `ValueAssessmentPanel`；`assessment_service.py` | `test_forecasts_do_not_establish_customer_returns`、`test_renewal_unknowns_are_not_erased_by_zero_probability_or_pool_results`、`test_version_drift_and_limited_purpose_never_expose_previous_reply`、`gaps, restricted use, unverified source and absent snapshot stay distinct` | 正式實績來源更新與重評通知待宿主串接 |
| **UC-13-B-E03** 個別固定報價政策未核定 | 阻擋核准／預覽／收同意／建應收、僅能試算，政策核定後須修訂新版再確認已證 | 需修改 | `ValueAssessmentPanel`、`FixedQuoteWorkbench`；`QuoteCommands._apply` | `test_b_e03_without_an_approved_policy_a_quote_is_only_a_trial_until_it_is_confirmed_again`、`test_trial_cannot_be_promoted_by_supplying_a_policy_on_a_later_call`、`test_policy_check_not_bypassed_by_matching_effective_progress` | 正式公司政策、授權帶與核決者權限仍 TBD |
| **UC-13-C-E01** 主管退回價格或內容 | 退回阻擋對客、禁無變更重提、新版本帶 `diff` 與原理由歷史保留已證 | 需修改 | `FixedQuoteWorkbench`；`POST .../decisions`、`/revisions` | `test_gap_c_e01_a_revision_explains_what_was_changed`、`test_returned_terms_diff_and_original_can_be_traced`、`test_return_and_revision_preserve_authorized_history` | 正式主 App 未掛載；S13.2↔S13.3 退回導航與欄位級標記待宿主接通 |
| **UC-13-C-E02** 客戶接受舊版或過期版 | 阻擋自動成立（409）、`QuoteCommands._clarify` 依時間序保留澄清紀錄、禁改綁已用證據、須新同意已證 | 需修改 | `FixedQuoteWorkbench`；`QuoteCommands._clarify` | `test_c_e02_consent_to_an_old_or_expired_version_opens_nothing_until_a_new_consent`、`test_gap_c_e02_consent_to_an_old_version_is_left_for_clarification`、`test_review_withdrawn_consent`、`test_cannot_rebind_used_evidence_to_revision` | 營運發送澄清對客通知的真實 LegendFlow 通道待接 |
| **UC-13-C-E03** 送達／接受回執未知 | 登記送出後逾時僅 `lookup` 不重送；未知重送／重播不增版號／不視為同意，查明回同版已證 | 需修改 | `FixedQuoteWorkbench`；`delivery_request` | `test_c_e03_an_unknown_reply_waits_for_the_original_event_on_the_same_version`、`test_unknown_lookup_replay_and_expiry_do_not_confer_consent`、`an unresolved receipt followed by read is still unknown, query only the original` | 外部供應商真實 `lookup` 與對帳尚未接入（目前 fake provider） |
| **UC-13-D-E01** 付款未知或必要條件未齊 | DEV-19 已確保金額／幣別／週期／UUID／配對／列舉不符回 `["unknown"]`／`verify_before_action` 並保留 `accepted` 原件；合法未齊回具體待辦項 | 需修改 | `GET /pricing/quotes/{id}/acceptance`、`GET /{id}`；`QuoteCommands.application` | `test_gap_d_e01_an_accepted_quote_lists_the_open_conditions`、`test_http_counterexamples_return_unknown_and_preserve_accepted_original`、`test_http_draft_null_contract_and_valid_non_final_enums`、`test_real_m02_standard_draft_marks_36000_01_mismatch_unknown` | **G11** 正式申辦綁定與「允許後收款之已成立契約不倒退」全鏈仍待 `UX5-SUBSCRIPTION`（G9） |
| **UC-13-D-E02** 升級取代日期與原契約衝突 | 報價端 `assess_period_conflict` 已計算並提示 `overlap`／`break`／`unknown` 天數，修訂保留舊衝突歷程 | 需修改 | `FixedQuoteWorkbench`（`period_conflict`）；`quotes.py` | `test_gap_d_e02_a_start_date_that_conflicts_with_the_contract_is_shown`、`test_overlap_and_break_are_reported_without_blocking_approval_or_touching_side_effects`、`test_revision_to_aligned_preserves_prior_overlap_history` | 契約端防重疊／空窗仍留 UC-04 G9；費用影響計算公式待核定 |
| **UC-13-D-E03** 服務容量臨時不足 | **僅驗阻擋，未驗完整例外處置**：現有測試只證明已接受報價在方案暫停後保留原接受並回 `QUOTE_PLAN_BLOCKED`；**未證明**顯示已承諾開始日、未履行風險說明，以及替代安排／客戶同意調整／退費的處置與恢復 | **需修改** | `GET /pricing/quotes/{id}/acceptance`（`blocked=true`） | `test_gap_d_e03_lost_capacity_is_shown_on_an_accepted_quote`、`test_an_accepted_quote_keeps_the_answer_and_shows_the_plan_is_blocked`（見 `test_ux5_recorded_gap_fix.py`） | 缺承諾開始日與未履行風險呈現、替代／改期／退費工作流及回原案明確處置紀錄 |
| **UC-13-E-E01** 公司已核准但容量突然不足 | **僅驗未送阻擋與人工撤回，未驗已送自動標示**：現有測試只證明未送報價預覽／送出被擋、人工撤回後須新版本重同意；**未證明**已送達／待客戶決定之報價在容量不足時自動標示「待處理」並維持舊回執不變 | **需修改** | `FixedQuoteWorkbench`；`QuoteCommands._gate`、`preview` | `test_gap_e_e01_lost_capacity_stops_an_unsent_quote`、`test_e_e01_a_withdrawn_approval_stops_the_offer_and_new_terms_need_a_new_consent`、`test_a_stopped_plan_never_prevents_a_withdrawal`（見 `test_ux5_recorded_gap_fix.py`） | 缺容量不足觸發已送報價自動標示「待處理」及通知主管檢視狀態機／UI |
| **UC-13-E-E02** 客戶已簽約才要求取消 | 撤回已接受報價時回 `contract_impact`（`contract_review`／`verify_before_action`／`application_review`）；DEV-19 補齊異常進度下回 `verify_before_action` 與還原回歸 | 需修改 | `GET /pricing/quotes/{id}`；`FixedQuoteWorkbench` | `test_gap_e_e02_withdrawing_an_accepted_quote_checks_for_a_contract`、`test_withdrawn_accepted_quote_with_mismatched_progress_reports_verify_before_action`、`test_withdrawn_accepted_quote_rejects_non_uuid_and_illegal_enums_and_recovers` | **G9／G11** 正式申辦與轉跳 UC-04／UC-16 終止退款流程待 `UX5-SUBSCRIPTION`／`UX5-REFUND` 串接 |
| **UC-13-E-E03** 拒絕後又收到另一業務催銷 | 同租戶同客戶同服務拒絕阻擋另一業務報價及預覽／送出，支援 `cleared_refusals` 解除已證 | 需修改 | `QuoteCommands._apply`／`execute`、`QuoteScope.cleared_refusals` | `test_gap_e_e03_a_refused_customer_is_not_quoted_again_by_someone_else`、`test_review_other_refusal_blocks_preview_and_application`、`test_live_contact_denial_blocks_approved_send_and_previews` | CRM 端重複機會合併、待辦抑制與重啟條件審核待 `UX5-OPPORTUNITY`／CRM 實接 |

#### 4.2 畫面 15 專屬狀態逐項對照表（S13.1～S13.3）與共用規則

| 畫面 | 專屬狀態 | 對照 UX4-SUBSCRIPTION 基線 | 狀態 | 實際元件／鍵值 | 具體 test ID | 未驗項與缺口 |
| --- | --- | --- | --- | --- | --- | --- |
| **S13.1** | 草案 | `UX4` 無方案草案編輯 UI | 需修改 | `ServicePlanWorkbench`（`planStates.draft = "方案草案"`） | `test_ux5_fixed_quote_workbench`: `S13.1 create survives GET 404, confirms impact and validates the receipt` | 未掛載主 App 路由；無真實瀏覽器 1440×900 驗收 |
| **S13.1** | 有效 | `UX4` 僅固定三方案唯讀顯示 | 需修改 | `ServicePlanWorkbench`（`planStates.effective = "可承接"`） | `S13.1 synthetic 1440×900 DOM requires current version and stops after conflict` | 未掛載主 App 路由；核定者與生效日正式資料源待接 |
| **S13.1** | 容量不足 | `UX4` 無容量不足狀態與恢復流 | 需修改 | `ServicePlanWorkbench`（`planStates.capacity_insufficient = "容量不足"`、`suspended = "暫停新承接"`） | `S13.1 synthetic 1440×900 DOM requires current version and stops after conflict` | 缺「可承接日期及候補規則」顯示與真實瀏覽器驗收 |
| **S13.1** | 版本失效 | `UX4` 無方案失效／取代狀態 | 需修改 | `ServicePlanWorkbench`（`planStates.expired = "已到期"`、`superseded = "已有新版"`） | `S13.1 keeps the prior summary on read failure and clears it on denial` | 缺「舊報價依有效期與撤銷政策判斷」之跨頁導覽與真實瀏覽器驗收 |
| **S13.1** | 載入失敗 | `UX4` `ProgressPanel` 有重試狀態 | 需修改 | `ServicePlanWorkbench`（`StatePanel kind="failed"`） | `S13.1 keeps the prior summary on read failure and clears it on denial`、`S13.1 clears costs on fetcher change and locks unknown writes through remount` | 無真實瀏覽器驗收 |
| **S13.2** | 僅可試算 | `UX4` 無試算模式 | 需修改 | `ValueAssessmentPanel`（提示「政策尚未核定，僅供內部試算」）；`FixedQuoteWorkbench`（`statusText.internal_simulation`） | `assess → read-only scenarios, classified costs and policy boundary`、`an evidence reference alone cannot replace an approved policy` | 未掛載主 App 路由；無真實瀏覽器驗收 |
| **S13.2** | 資料未知 | `UX4` 無實績／用途未知面板 | 需修改 | `ValueAssessmentPanel`（`state === "unknown"`、`state === "restricted"`） | `gaps, restricted use, unverified source and absent snapshot stay distinct`、`unknown source renders distinctly from a denial or a transient failure, but only when its ETag matches the requested revision` | 正式資料治理確認流程與真實瀏覽器驗收缺 |
| **S13.2** | 預期效益下降 | `UX4` 無貢獻比較與下降警示 | 需修改 | `ValueAssessmentPanel`（`view.declining` → `預期效益下降`） | `the assigned owner sees the route's exact forecasts, provenance and decline with no write controls` | 缺主管填寫具體理由後核准之宿主互動及真實瀏覽器驗收 |
| **S13.2** | 超出授權帶 | `UX4` 無報價授權帶 | **缺** | 尚無對應 UI 狀態／按鈕（`ValueAssessmentPanel` 與 `FixedQuoteWorkbench` 均未實作） | 無（後端亦僅 403 `QUOTE_REVIEW_UNVERIFIED`） | 需公司先核定授權帶與超額核決路由，再補 UI 與轉送測試 |
| **S13.2** | 客戶需求已變 | `UX4` 無客戶需求變更重評流程 | **缺** | 尚無對應 UI 狀態／快照保留提示 | 無 | 需補需求異動事件、保留舊快照及重送新版本互動與測試 |
| **S13.3** | 待核准 | `UX4` 僅承接待核，無報價待核 | 需修改 | `FixedQuoteWorkbench`（`statusText.pending_approval = "待核准"`） | `approve only the reviewed terms, preserving the independent aggregate ETag`、`authority must match the exact original, role and version before POST` | 未掛載主 App 路由；無核決者與待決理由之正式宿主資料源 |
| **S13.3** | 待客戶決定 | `UX4` 僅有簽署中狀態 | 需修改 | `FixedQuoteWorkbench`（`statusText.awaiting_customer = "待客戶決定"`、`delivery_requested`） | `S13.3 sends only the pinned digest after customer preview and never resends`、`preview and acceptance have separate projections, permissions and version checks` | 真實 LegendFlow 送達回執未接；無真實瀏覽器驗收 |
| **S13.3** | 接受但尚未成立 | `UX4` `ProgressPanel` 分列條件但無報價銜接 | 需修改 | `FixedQuoteWorkbench`（`view.kind === "acceptance"` + `Conditions`、`statusText.accepted`） | `test_http_draft_null_contract_and_valid_non_final_enums`、`test_http_counterexamples_return_unknown_and_preserve_accepted_original`、`unavailable preview without an original locator still permits manual acceptance checks` | **G9／G11** 正式申辦導航（`onViewApplication`）未接通；無真實瀏覽器驗收 |
| **S13.3** | 拒絕／過期 | `UX4` 僅處理申辦退回／撤回 | 需修改 | `FixedQuoteWorkbench`（`statusText.rejected`、`statusText.expired`） | `S13.3 keeps the decision, reason and old consent separate`、`service-only receipt: unknown keeps original contract, never opens an application`（及 `rejected` 同組測試） | 拒絕後引導原價保留／重提新版本之宿主流程與真實瀏覽器驗收缺 |
| **S13.3** | 回執未知 | `UX4` `legendflow` 僅開通回執未知 | 需修改 | `FixedQuoteWorkbench`（`statusText.unknown`、`StatePanel kind="unknown"`） | `an unresolved receipt followed by read is still unknown, query only the original`、`receipt switch during pending and after unresolved outcome cannot dispatch a second request` | 真實供應商 `lookup` 與跨重載未決命令恢復未接；無真實瀏覽器驗收 |
| 共用 | **UX5-FOUNDATION** 共用狀態與互動規則 | `UX4` 使用既有 `StatePanel` | 需修改 | 三元件均掛載 `StatePanel`、`ActionBar`、`confirmImpact` | 104 項 Node/JSDOM 測試（含 403/404/409/412/503、撤權、重掛隔離） | 待正式 App shell 掛載後於真實環境驗收 |
| 實機 | **1440×900 繁中真實瀏覽器畫面與行為測試** | `UX4` 有 `qa/test_ux_v4_subscriptions.py`（HTTP 級） | **缺** | 既有僅 JSDOM 合成輸出（[ux5-fixed-quote-workbench.md](ux5-fixed-quote-workbench.md)） | 無（本 VM 禁止啟動 dev server／Playwright） | 尚無 `qa/test_ux_v5_pricing.py` 或 `apps/admin/tests/ux5/UX5-PRICING/` 真實 Chromium／Edge 截圖與行為測試 |

#### 4.3 設計規則與五項完成結果

| 項目 | 狀態 | 證明／缺件 |
| --- | --- | --- |
| 設計規則：公司核定方案、固定報價授權帶、資料目的、未核定僅可試算 | 需修改 | 政策缺席僅可試算、未核准方案阻擋、資料用途遮蔽均已測通；正式公司授權帶／門檻／核決政策仍 TBD |
| 完成結果 1：可報價服務有可履行內容、核定價格及容量依據 | 需修改 | `Plan` 與 `QuoteCommands._gate` 已驗證；正式成本／容量資料來源待接 |
| 完成結果 2：有可解釋商業假設的提案，不改價、不扣款、不承諾績效 | 已符合（合成層） | `test_b_n01_a_forecast_stays_inside_and_the_customer_sees_only_the_fixed_terms`、`test_gap_b_n01_an_assessment_can_be_saved` 與對客預覽欄位白名單 |
| 完成結果 3：公司核准與客戶接受指向同一個固定報價版本 | 已符合（合成層） | `test_verified_receipt_requires_original_binding`、`test_cannot_rebind_used_evidence_to_revision` |
| 完成結果 4：一次成交形成一致契約、權益、款項、歸屬及服務義務，未成立不提前算業績 | 缺（跨模組） | 報價接受本身不產生副作用已證，**DEV-19** 已補條件／UUID／配對／列舉不一致不得誤報成立；全鏈成立仍受阻於 **G9／G11**（`UX5-SUBSCRIPTION`）、**G10**（`UX5-LEDGER`）及 **UC-12 促成歸屬缺口**（見 [ux5-attribution-subflow-behavior.md](../ownership_pool/ux5-attribution-subflow-behavior.md)，獨立於定價 G11） |
| 完成結果 5：無成交提案有清楚終點，保留現有權益及真實績效分母 | 需修改 | 拒絕／過期／撤回不改原約已證；真實績效分母回寫受阻於 **G15**（`UX5-OPPORTUNITY`） |

### 5. 母卡接回、F3 `write_scopes` 與 `operational_acceptance_sha` / `ux_v5_acceptance_report` 狀態

- **F3 `write_scopes` 待核准**：`tests/modules/pricing/test_ux5_pricing_subflow_behavior.py` L878 僅補齊 1 行 `"fixed_total": {"amount": "1200.00", "currency": "TWD"}, "billing_interval": "year",` 以對齊正式契約（未動任何既有斷言，亦未於本輪再修改該檔）。依 `AI_COLLABORATION_GUIDE.md` §0.7 與 Codex2 F3，本輪交由 Supervisor 核對平行任務衝突並將該檔納入 `UX5-PRICING-DEV-19` 的 `write_scopes` 後再完成正式 `handoff`。
- **不得登錄整體驗收**：本卡為獨立開發修復子卡，未更新母卡 `UX5-PRICING` 的 `operational_acceptance_sha` 或宣告 `ux_v5_acceptance_report` 通過。
- **跨模組與外部剩餘缺件**：
  1. `UX5-SUBSCRIPTION`：**G9／G11** 同意證據唯一消費、正式申辦寫入與 `resolve_application` 綁定。
  2. `UX5-LEDGER`：**G10** 無契約拒建應收。
  3. `UX5-OPPORTUNITY`：**G15** 原商機拒絕回寫與跨渠道聯絡抑制。
  4. `UC-12 促成歸屬`：獨立於定價 G11 的歸屬缺口（見 [ux5-attribution-subflow-behavior.md](../ownership_pool/ux5-attribution-subflow-behavior.md)）。
  5. Steward：`api/openapi.yaml`、`events/`、`config/rbac-matrix.csv`、`app.py` 掛載與正式 PG migration／RLS 套用。
  6. Hosted／真實驗收環境：PG16 雙連線 98 項（方案 61、報價 37）、真實 LegendFlow 傳送／驗簽、1440×900 繁中瀏覽器測試（`qa/test_ux_v5_pricing.py` 或 `apps/admin/tests/ux5/UX5-PRICING/`）與正式政策核定。
- **回退方式**：僅需還原 `commands.py` 單一函式檢查變更與對應測試，不涉及任何資料庫 schema、外部契約或既有原件異動。
