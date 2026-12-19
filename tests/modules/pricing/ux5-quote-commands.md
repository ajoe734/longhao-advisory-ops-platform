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
