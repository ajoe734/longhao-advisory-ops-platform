# UX5-MEMBER-DEV-11｜修正 G5：資料過期後，主管看得到過期的來源與時點

接回 [UX5-MEMBER](../../../project/ux-v5-workpackets/UX5-MEMBER.md) 的 UX5-MEMBER-W02、UC-09-B 步驟 1。缺口原文在 [UX5-MEMBER-DEV-10 的缺口表](ux5-member-subflow-behavior.md)。母卡、原候選與外部驗收都沒有變動。

**後續更新：G4 已由 UX5-MEMBER-DEV-12 修正，見[文末](#ux5-member-dev-12修正-g4資料過期後負責顧問仍可查看受限的工作區)。該節以前是 DEV-11 交審時的紀錄，缺口數以文末為準。**

## 七項需修改的重跑結果

版本：`origin/dev@e00cba932ce4ab94b0f447d6cc9e3358052622b9`，產品程式未修改。七項共 8 例，都停在 `SpecGap`，退出碼 1。

```bash
PYTHONPATH=.:apps/api/src python -m pytest -p no:cacheprovider -q --runxfail \
  tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py \
  -k "reference_belongs or advisor_still_sees or which_source_expired or marked_without or fresh_data_that or snapshot_behind or original_figure"
```

| 編號 | 主線實際輸出 | 能否在核准檔案內完整修正 |
|---|---|---|
| G2 | 200，兩位會員共用 `synthetic-member-agent-01` | 否。兩個工作區同時綁定時，只有資料庫的唯一限制擋得住，須改 migration 與 `postgres_repository.py` |
| G4 | 404 `MEMBER_WORKSPACE_NOT_FOUND` | 可以。只開放頁面仍不會顯示過期的是哪份資料，因此排在 G5 之後 |
| **G5** | `source_stale`，`portfolio` 為空，`source_history` 為空 | **可以，本卡選定** |
| G7（兩例） | `source_block` 為空，案件為 `opened` 與 `handed_off` | 否。須改 `decision/service.py` |
| G19 | 損益 -600，差額與原版都為空 | 後端可以，但 S10.2 要並列原版，仍須改 `apps/admin` 的型別與畫面 |
| G22 | `authorization_required`，`portfolio` 與 `source_history` 為空 | 否。來源介面只能以快照編號查詢，新增查詢要改 `synthetic.py` 與正式來源 |
| G23 | `member_binding` 沒有快照編號 | 否。須改 `decision/member_portfolio.py` 與共用契約 |

## 選擇 G5 的理由

- 七項中沒有「撤回後仍使用資料」或「自述當成成交」。與來源過期直接相關的是 G4、G5、G7。
- 主管是唯一能更換來源的角色，但過期後看不到要換的是哪一份。修正後可在同一頁核對並更換。
- 回應欄位與 `api/openapi.yaml` 不變。現有畫面已會顯示 `portfolio` 的資料時點與來源效期，不必修改 `apps/admin`。

## 修正內容

只改 `apps/api/src/modules/member_portfolio/service.py`。

- `_status` 是來源能否使用的唯一判斷，依序為服務、授權、來源歸屬、來源效期。`_summary` 與 `_binding` 原本各自判斷，兩段都已刪除。
- `detail` 只讀一次 Profile 版本，狀態、綁定與來源都依同一結果。原本讀三次，中途變更時可能互相矛盾。
- `source_stale` 只代表來源本身過期，授權仍涵蓋該來源。此時主管可看到來源與時點，但沒有綁定，因此不能收決策、讀執行結果或看客戶自述。
- 服務期間已到但權益仍被讀到時，狀態由 `source_stale` 改為 `service_inactive`。

殘留搜尋：模組內只有 `_status` 比對來源效期並回傳 `source_stale`，`_active_binding` 只有兩個呼叫端，都先確認狀態為 `active`。`_bind_source` 的授權檢查是寫入前置條件，有自己的錯誤碼，予以保留。

## 修正前後

新增案例在 [test_ux5_recorded_gap_fix.py](test_ux5_recorded_gap_fix.py)，都經正式 HTTP 入口。持倉來源、身分與決策儲存使用既有合成替身。服務期間與 Profile 中途變更兩例，以替換讀取結果製造時序。

```bash
PYTHONPATH=.:apps/api/src python -m pytest -p no:cacheprovider -q \
  tests/modules/member_portfolio/test_ux5_recorded_gap_fix.py
```

| 案例（省去 `test_`） | `e00cba93` 的 `service.py` | 修正後 |
|---|---|---|
| `the_supervisor_sees_the_expired_source_and_nothing_uses_it` | 失敗：`(None, [])` | 通過 |
| `the_supervisor_replaces_the_expired_source_once_and_both_stay_on_record` | 失敗：更換前看不到原來源 | 通過 |
| `an_expired_source_is_withheld_when_the_service_period_ended_too` | 失敗：`source_stale` | 通過 |
| `one_response_never_mixes_two_profile_versions` | 失敗：讀三次，來源為空 | 通過 |
| `an_expired_source_is_withheld_again_once_the_consent_no_longer_covers_it` | 通過 | 通過 |
| `an_expired_source_is_withheld_when_the_profile_changed` | 通過 | 通過 |
| `an_expired_source_is_withheld_when_the_service_is_suspended` | 通過 | 通過 |

修正前 4 失敗、3 通過，退出碼 1。後三例原本就通過，用來防止修正時放寬權限。另在暫存副本注入三種錯誤，都會使案例失敗：過期來源仍可使用、來源一律顯示給主管、忽略來源所屬的授權。

## 驗收條件的核對位置

| 條件 | 斷言 |
|---|---|
| 終態、版本、稽核、副作用 | 更換來源後為 `active`、版本加一，綁定、稽核、事件各一筆，其餘為零 |
| 自述、成交、模型分開，不足時未知 | 過期後主管看不到自述，本人看到的來源仍是 `member_self_report`，執行結果為 404。成交判讀由既有 execution outcome 測試覆蓋 |
| 撤回後不再利用，歷史可查 | 撤回後主管看不到來源，本人仍可讀來源與授權歷史。重新授權不回溯 |
| 越權、過期版本、重送 | 五種越權情境為 403 或 404，舊版本為 412，同鍵重送只建立一筆 |

## 實跑結果

Python 3.12.3、pytest 9.2.0、Node 22.23.5，全部在前景執行。版本為 `ddeff716`，已併入 `origin/dev@a858c51b`，之後只修改說明檔。Python 命令都先設 `PYTHONPATH=.:apps/api/src`，並加 `-p no:cacheprovider -q -rs`。

| 對象 | 退出碼 | 結果 |
|---|---|---|
| `test_ux5_recorded_gap_fix.py`（本卡新增） | 0 | 7 通過、0 略過 |
| `test_ux5_member_subflow_behavior.py`，依案例順序分四段 | 各 0 | 19 通過、23 xfail、0 略過。G5 為一般通過 |
| `test_ux5_authorization_recovery.py` | 0 | 11 通過、0 略過 |
| `test_ux5_execution_outcome_http.py` | 0 | 17 通過、0 略過 |
| `test_ux5_execution_outcomes.py` | 0 | 12 通過、0 略過 |
| `test_ux5_execution_view.py` | 0 | 23 通過、0 略過 |
| `test_ux5_http_preconditions.py` | 0 | 3 通過、0 略過 |
| `test_ux5_member_postgres_store.py` | 0 | 26 通過、0 略過 |
| **模組 Python 合計** | 0 | **118 通過、23 xfail、0 略過** |
| `qa/test_ux_v4_member_portfolio.py`、`qa/test_ux_v4_member_research.py` | 0 | 10 通過、0 略過 |
| `node --test tests/modules/member_portfolio/ux5-*.test.mjs` | 0 | 136 通過、0 略過 |
| `git diff --check`、`python3 -B scripts/check_public_repository.py` | 0 | 通過 |

模組沒有既有略過項目。剩餘 23 例 xfail 對應 22 項缺口：G1 至 G4、G6 至 G23，其中 G7 有兩例。標記限定 `SpecGap` 且為 strict，因此其他錯誤或意外通過都會使測試失敗。

主機負載高時，單檔也會超過十分鐘的前景上限。逾時的執行沒有測試失敗，都已改為較小的分段重跑到結束，上表只列完整結果。

移除標記前，`d358a5d3` 的 G5 案例是 `XPASS(strict)`，退出碼 1。[test_ux5_member_subflow_behavior.py](test_ux5_member_subflow_behavior.py) 的差異只有刪除 `@product_gap("G5", ...)` 一行，斷言與其他標記不變。

## 未驗證與接回

- 單次完整執行以同版 CI 為準，結果與獨立審查記在 PR 與 handoff。本卡沒有瀏覽器驗證。
- 重跑期間 dev 前進到 `6ab5e3f1`，改了匹配與客服模組，沒有改本模組，因此不再併入。與該版合併後的結果沒有在本機驗證，以 PR 的 CI 為準。
- 撤回後重新授權並綁定新來源時，主管看得到的 `source_history` 包含撤回前綁定的來源。`e00cba93` 在 `active` 狀態已是如此，修正後 `source_stale` 狀態也相同。是否只給目前授權下的歷史，請在母卡決定。
- G2、G4、G7、G19、G22、G23 與其餘 16 項缺口接回 UX5-MEMBER。母卡的相依、畫面與正式驗收都保留。

---

# UX5-MEMBER-DEV-12｜修正 G4：資料過期後，負責顧問仍可查看受限的工作區

接回 [UX5-MEMBER](../../../project/ux-v5-workpackets/UX5-MEMBER.md) 的 UX5-MEMBER-W02、UC-09-B 步驟 2。母卡、原候選與外部驗收都沒有變動。

**結果：來源過期後，負責顧問讀取工作區得到 200 與 `source_stale`，看得到過期的來源與時點，但不能使用它。剩餘 21 項缺口（22 例 xfail）：G1 至 G3、G6 至 G23，其中 5 項需修改、16 項為缺。**

## 修正前重現

版本 `origin/dev@4ff8006f2b6338b5d23136e5a79cbf461cf155b0`，已含 `42e0dc439afe59b8617a134c085e24e0ec4a2a34`，產品程式未修改。

```bash
PYTHONPATH=.:apps/api/src python -m pytest -p no:cacheprovider -q --runxfail \
  tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py -k advisor_still_sees
```

```text
E           test_ux5_member_subflow_behavior.SpecGap: (404, 'MEMBER_WORKSPACE_NOT_FOUND')
1 failed, 41 deselected, 2 warnings in 25.47s      （退出碼 1）
```

## 修正內容

產品程式只改 `apps/api/src/modules/member_portfolio/service.py`。回應欄位與 `api/openapi.yaml` 不變。

- `_visible_status` 取代 `_visible`：先核對讀者與工作區的關係，再讀一次 Profile 版本，由 `_status` 得出狀態。可見與否和回傳的狀態出自同一個結果。
- 負責顧問在 `active` 與 `source_stale` 可讀，其他狀態仍是 404。會員與主管的可見條件不變。
- `_summary` 不再自行讀取 Profile。清單與單筆讀取共用 `_visible_status`，因此結果一致。
- `SOURCE_COVERED` 是「授權仍涵蓋該來源」的唯一定義，可見判斷、來源顯示與主管的更換操作都引用它。來源效期仍只有 `_status` 判斷。

### 呼叫端核對

| 入口 | 過期時的結果 | 依據 |
|---|---|---|
| `list_workspaces`、`detail` | 負責顧問可讀 | `_visible_status`，本卡唯一放寬處 |
| `detail` 的決策與採納回報 | 空 | 需要 `active` 的綁定 |
| `detail` 的授權歷史 | 空 | 只給會員，未變更 |
| `execution_outcome` | 404 | `_record` 之後，`_binding` 仍要求 `active` |
| `execute`（授權、綁定、回報） | 顧問 403 | 角色檢查在讀取工作區之前 |
| `lookup_binding`、`_report_adoption` | 沒有綁定 | 不經過可見判斷，未變更 |

執行結果沒有併入單次讀取。它會刻意重讀 Profile，用來發現讀取期間的撤回或停權，每次讀取都必須是 `active`。既有競態測試也固定了顧問的五次讀取，因此保留。

## 修正前後

新增 6 個測試、共 9 例，都在 [test_ux5_recorded_gap_fix.py](test_ux5_recorded_gap_fix.py)，經正式 HTTP 入口。替身範圍與 DEV-11 相同。服務期間與 Profile 中途變更兩種情形，以替換讀取結果製造時序。

| 案例（省去 `test_`） | 舊版 `service.py`（`4ff8006f`） | 修正後 |
|---|---|---|
| `the_advisor_sees_the_expired_source_and_can_do_nothing_with_it` | 失敗：404 | 通過 |
| `an_expired_source_stays_closed_to_other_advisors_and_members` | 失敗：負責顧問的清單為空 | 通過 |
| `the_advisor_loses_the_expired_workspace_for_any_other_reason`（撤回、契約終止、Profile 變更、服務期滿，共 4 例） | 失敗：404，前置步驟就讀不到過期的工作區 | 通過 |
| `the_advisor_is_admitted_and_answered_from_one_profile_version` | 失敗：404 | 通過 |
| `a_source_that_expires_after_the_withdrawal_reopens_nothing` | 通過 | 通過 |
| `a_new_source_restores_the_advisor_without_the_old_decision` | 通過 | 通過 |

舊版共 7 失敗、2 通過，退出碼 1。後兩例原本就通過，用來防止放寬過度。

另在暫存副本注入六種錯誤，每種都使案例失敗，沒有提交：

| 注入的錯誤 | 失敗例數（共 9 例） |
|---|---|
| 顧問在任何狀態都可讀 | 5 |
| 不核對是否為負責顧問 | 2 |
| 過期時仍給決策與自述 | 1 |
| 過期時仍有綁定，可取得執行結果 | 1 |
| 清單只列 `active` | 3 |
| 可見與狀態各讀一次 Profile | 1 |

## 驗收條件的核對位置

「顧問案例」指 `the_advisor_sees_the_expired_source_and_can_do_nothing_with_it`。

| 條件 | 原始碼 | 證據 |
|---|---|---|
| 修正前重現 G4 | 舊 `_visible` | 上方命令與輸出 |
| 200、`source_stale`、來源與時點 | `_visible_status`、`detail` | 顧問案例，並核對回應契約 |
| 看不到決策與自述，不能取得執行結果或寫入 | `detail`、`_execution_context`、`execute` | 顧問案例：決策與回報編號不在回應內，執行結果 404，四種寫入 403，儲存內容不變 |
| 撤回、終止、Profile 變更後仍讀不到 | `_status`、`SOURCE_COVERED` | `any_other_reason` 四例，以及先撤回後過期的案例。重新授權也不會重新開放 |
| 未指派的顧問與其他會員遭拒 | `_visible_status` 的關係核對 | `stays_closed` 案例，含其他租戶。改派後原顧問也讀不到 |
| 清單與單筆一致 | 兩者共用 `_visible_status` | 顧問案例逐欄比對。拒絕案例同時核對兩個入口 |
| 同一個 Profile 版本 | `_visible_status` 只讀一次 | `one_profile_version` 案例：單筆與清單各讀一次 |
| 來源判斷只有一處 | `_status` | 殘留搜尋：模組內沒有 `_visible(`，只有 `_status` 比對來源效期並回傳 `source_stale` |
| 只移除 G4 的 xfail | [test_ux5_member_subflow_behavior.py](test_ux5_member_subflow_behavior.py) | 差異只有刪除 `@product_gap("G4", ...)` 一行 |
| 更換來源後恢復，舊決策不補發 | `_decisions` | `a_new_source_restores` 案例：背景作業後沒有新增決策或發送 |

## 實跑結果

Python 3.12.3、pytest 9.2.0、Node 22.23.5。程式與測試版本為 `4adf926219eedf14ba417b53477db5a98db0c391`。之後只併入 `origin/dev@998b0ce5`（CI 設定與測試執行工具，沒有改本模組）並修改說明檔。Python 命令都先設 `PYTHONPATH=.:apps/api/src`，並加 `-p no:cacheprovider -q -rs`，逐檔執行，沒有逾時。

| 對象 | 退出碼 | 結果 |
|---|---|---|
| `test_ux5_recorded_gap_fix.py` | 0 | 16 通過、0 略過（本卡新增 9 例） |
| `test_ux5_member_subflow_behavior.py` | 0 | 20 通過、22 xfail、0 略過。G4 為一般通過 |
| `test_ux5_authorization_recovery.py` | 0 | 11 通過、0 略過 |
| `test_ux5_execution_outcome_http.py` | 0 | 17 通過、0 略過 |
| `test_ux5_execution_outcomes.py` | 0 | 12 通過、0 略過 |
| `test_ux5_execution_view.py` | 0 | 23 通過、0 略過 |
| `test_ux5_http_preconditions.py` | 0 | 3 通過、0 略過 |
| `test_ux5_member_postgres_store.py` | 0 | 26 通過、0 略過 |
| **模組 Python 合計** | 0 | **128 通過、22 xfail、0 略過** |
| `qa/test_ux_v4_member_portfolio.py`、`qa/test_ux_v4_member_research.py` | 0 | 10 通過、0 略過 |
| `node --test tests/modules/member_portfolio/ux5-*.test.mjs` | 0 | 136 通過、0 略過 |
| `git diff --check` | 0 | 通過 |
| `python3 -B scripts/check_public_repository.py`（乾淨的 clone） | 0 | 通過 |

最後一項若在派工的工作目錄執行會失敗，原因是環境預先放置、未追蹤的 `apps/admin/node_modules` 連結，不屬於本卡差異。

## 未驗證與接回

- 同版 CI 與獨立審查的結果記在 PR 與 handoff。本卡沒有瀏覽器驗證，也沒有修改 `apps/admin`。
- 顧問在 `source_stale` 看得到的 `source_history` 與 `active` 時相同，可能包含撤回前綁定的來源。這是 DEV-11 已提出的問題，仍請在母卡決定。
- 顧問目前只能從工作區得知來源過期。受影響的決策仍沒有標示（G7），也不能請客戶更新資料（G6）。
- G2、G7、G19、G22、G23 與其餘 16 項缺口接回 UX5-MEMBER。本卡完成不代表母卡驗收通過。

---

# UX5-MEMBER-DEV-13｜併入 `_visible_record` 讀後重查並完成全部模組內缺口

基準 `origin/dev@5be3f5a444ff74f5df0a9fc0d9a275f8443db629`，分支 `antigravity2/ux5-member-dev-13`。

- 核對 `.artifacts/ux5-handoff-1227-13/member/member.patch`：基準 `5be3f5a4` 尚未含 `_visible_record` 讀後重查修補。本卡於 `service.py` 採納 `_visible_record` 邏輯並補齊 6 筆回歸測試（原始草稿目錄完整保留未動）。
- 補齊模組內全部可做缺口之直接實作與驗證：G1（`contract_operator`/`contract_supervisor` 遮罩狀態視圖）、G2（跨會員專屬 `agent_ref` 唯一性）、G3（首次空用途明確拒絕）、G6（資料更新請求）、G8（同時間戳來源矛盾暫停與新來源恢復）、G16（`internal_business_analysis` 雙重許可與 `_analysis_authorized_at` 連續鏈）、G17（報酬率基點 `TBD` 與模型／pool 分欄）、G18（資料差異回報）、G19（原版／前版並陳）、G21（外部參照回執遺失僅查原請求與 append-only `_latest_reference_requests` 收斂）、G22（`fresh_source_notice`）。
- 修正 G1 測試斷言（`test_the_supervisor_sees_the_expired_source_and_nothing_uses_it` 中 `contract-operator` 由 403 改為 200 遮罩狀態），並將 `test_g21_*`／`test_workers_*` 取得 `mp_svc` 的方式改由 `p.world.service("M02", "member_portfolio_binding")._lookup.__self__`。
- 實跑結果：`tests/modules/member_portfolio/test_ux5_recorded_gap_fix.py` **25 passed, 0 failed, 0 skipped**（259.08s）。


---

## Round 2 退修閉環對照（Codex #658 Findings 1–10，`AI_COLLABORATION_GUIDE.md` §0.7）

- 基準 SHA：`5be3f5a444ff74f5df0a9fc0d9a275f8443db629`
- 首輪退修候選：`4a56076f6ff419c0ce003356f7912a2ffc4bb609`（PR #658）
- Round 2 候選 SHA：以 `git rev-parse HEAD` == `origin/antigravity2/ux5-member-dev-13` == PR #658 head 為準
- 工具版本：Python 3.12.3、pytest 9.2.0、Node v22.23.5、PostgreSQL 16.2（`pgserver`）

| Finding | 舊版重現（#658） | Round 2 修正位置 | 正／負向驗證與結果 |
| --- | --- | --- | --- |
| 1. UC09-A G2/G21 持久化與 worker | PG `lock_prior_hash` 拋 OSError → 503 且 0 列，再送 `create=2`；`tasks.py:43` PG 缺 `outbox()` | `service.py` 先持久化唯一 `request_id` 再送出外部建立；`postgres_repository.py` 新增 `outbox()`；`tasks.py` 僅在 `not result.replayed` 計數 `settled` | `test_dev13_agent_claim...`：失敗 0 列 `create=0`；同鍵重送 `create=1, query=0`；重啟並行 worker `[1,0]`、`query>=1`（PASS） |
| 2. 申請／綁定／查原統一核驗 | `mapping_pending` 時 `POST /portfolio` 回 200；錯 `tenant_id` 仍確認；移除 `service_activation` 仍呼叫 provider；歷史 `agent_ref` 可被搶占 | `service.py` `_bind_source`／`_dispatch_reference_creation`／`_require_service_activation_capability`／`_ensure_agent_ref_unique` | `test_finding2_company_gate_receipt_mismatch_and_historical_agent_ref_uniqueness`、`test_finding2_historical_agent_ref_uniqueness`、`test_dev13_agent_claim...`（PASS） |
| 3. G1/G4/G5/G7/G22 多角色與讀後重核 | 未指派 `OTHER_ADVISOR + contract_operator` 可見持倉；`lookup_binding`／`detail` 等待時撤回仍回舊資料 | `service.py` `_visible_record`、`_can_read_portfolio_content`、`_service_key`、讀後重核 | `test_finding3_multirole_redaction_and_mid_read_rechecks`（雙角色遮罩、`profile_version` 與 `inputs.decisions` 暫停撤回皆回 `None`/404）（PASS） |
| 4. UC09-B/C G7/G8 矛盾／撤回窗／worker | 未存 `holdings_digest`；新來源自動解除矛盾；撤回期快照可綁定；freshness worker 觸發 `eligibility.contract()` | `service.py` 存 `holdings_digest`、強制 `conflict_resolution_reason`、`_current_grant_window` 回傳 `last_withdrawal`；`workers/tasks/member_portfolio/tasks.py` 僅做純本地檢查 | `test_finding4_holdings_digest_conflict_governance_and_post_withdrawal_window`、clean-room `qa/test_ux_v4_member_portfolio.py::test_owner_can_discover_and_withdraw_without_service_reads`（PASS） |
| 5. G3/G9/G10 事件語意／M14 主體／重試 | 首次拒絕與撤回一律登記 delete；M14 另造 subject；inbox 先標 seen | `consumer.py` 區分首次拒絕／部分撤回／終止／明示刪除、handler 成功後才標 seen；`postgres_repository.py` 新增 `privacy_request`/`remaining_review` 表（14 表）；`complete-flow.patch` `recovery/synthetic.py` 綁定真實 `subject_id` | `test_finding5_decline_partial_withdrawal_retry_and_concurrency`、clean-room G10（`detail["kind"]=="delete"`、HTTP 不含 PII、`stored.state["origin"]["subject_id"]==customer_id`）（PASS） |
| 6. G6/G18 補件／結案／PG 差異 | 空白原因／任意 UUID 200；移除 `REPORTING` 仍見 `adopted` 且 `POST /discrepancies` 200 | `service.py`／`http.py` 補齊 `supplement`/`resolve` CAS 生命週期、非空白與歸屬檢查、`REPORTING` 遮罩；PG 測試實寫與重啟 | `test_finding6_blank_inputs_reporting_mask_and_lifecycles`、`test_dev13_agent_claim...`（PASS） |
| 7. UC10-A/B G11–G15/G23 | `recipient` 取自 binding 自身；M13 放寬全域建案／重複開案 | `complete-flow.patch` `_resolve_member_publication` 檢查實際受眾與 `portfolio_kind`（`member` 不標 `shared`）；`service_cases/service.py` 限本人負責客戶 `research_question` 續接同案 | Clean-room `G14_M13_OK 201 200`、unassigned/other 403、subflow `--runxfail` 42/42（PASS） |
| 8. UC10-C G15–G20 政策／期間／KPI | `freshness_window_seconds`/`return_policy_approved` 未生效；商業期間未隔離；原版幣別依新版隱藏；KPI 歷史覆寫 | `outcomes.py`、`execution_view.py`、`service.py` (`_analysis_authorized_at`)、`ExecutionOutcomesPanel.tsx` (`original_currency`)、`complete-flow.patch` `benchmarks` 與 `analytics/module_facts.py` | `test_finding8_*`、`test_ux5_execution_outcomes.py`、`test_ux5_execution_view.py`（共享 `common_end`）、clean-room `G17_BENCHMARKS_OK model pool`、`G20_ALL_CHECKS_PASSED`（PASS） |
| 9. 四畫面 S09.1–S10.2 | `detail` 缺更新／差異 actions；測試自填 actions；`pending_unknown -> confirmed` 仍顯示尚未申請；`onboarding.tsx` 蓋掉原目錄 | `service.py` 精確輸出 `allowed_actions`；`MemberPortfolioScreen.tsx` 按 `id` 折疊並移除 bind 代權；補未知交付查原與 `commercialExecutionOutcome`；`complete-flow.patch` 保留 `EntitlementDirectory` 與接通 `DecisionDetails.tsx` | `ux5-execution-outcome-panel.test.mjs`（含真實 FastAPI HTTP JSON 餵入真實 `App` + JSDOM 1440×900 繁中）18/18；全套 `node --test` 142/142；`ONBOARDING_ENTITLEMENT_DIRECTORY_OK`、`S10_1_DECISION_DETAILS_OK`（PASS） |
| 10. 接合契約與證據 | OpenAPI 缺 UX5 欄位／路徑；`git diff --check` exit 2；tree hash 不可重現 | 重建 21 檔 `complete-flow.patch`（`api/build_contracts.py` 等，空 context 行正規化），排除 3 份報告檔計算 `CLEAN_ROOM_CODE_TREE` | `git apply --check` exit 0、`git diff --check` exit 0、`check_contract_generator_parity.py` PASS、`validate_contracts.py` PASS（334 ops, 647 schemas）；`PATCH_SHA256=604183cd...`、`CLEAN_ROOM_CODE_TREE=baf91b20...` |

### 限制與未驗證項目

- **VM 限制**：禁止啟動 `pnpm dev`、`pnpm exec playwright`、`playwright test`、`docker compose`。四畫面 1440×900 繁中實機瀏覽器截圖保留予母卡 `UX5-MEMBER`；本輪已以真實 FastAPI HTTP + JSDOM 1440×900 繁中驗證。
- **外部邊界**：所有外部 provider（Pantheon、對帳單、交付回執、身分）均為合成 adapter；未修改 Pantheon、LegendFlow 或 Agora/Servant；mock 通過不等於供應商契約通過。
- **業務政策**：新鮮度門檻、報酬公式、商業用途與 KPI 口徑維持 `TBD` 可配置預設值。
- **母卡保留**：`UX5-MEMBER` 對 `UX5-RESEARCH` 相依、`operational_acceptance_sha`、`ux_v5_acceptance_report` 維持保留。

## DEV-13 第三輪逐項回覆（保留第二輪編號）

對應 08:05:52 與 10:06:04 UTC 兩次退修。舊版依上表保留，以下為接續 a37af71e1045ecd7e3d70e1611232346012f459f 的增量。執行版本、命令與退出碼見[接合驗證](../../../database/proposals/ux-v5/member/complete-flow-verification.md)。[流程與 G 項對照](ux5-member-subflow-behavior.md)逐行列出重現選擇器。這裡的編號沿用退修原文。

重現點為 2db1692f237eaa5680385b92baac32ff5dc5654d。舊包套在 0fdd0d1f 時 analytics/domain.py 的 DEFINITIONS 已新增 direction，僅將舊包的三項指標插入新清單末端以解決 context 衝突。隔離組裝後使用 Portfolio 的 activate、receive、publish、workspace_decision 與當次版本、獨立鍵。重播測試另刻意沿用原鍵。先跑以下兩項才改服務，第一項 exit 1，輸出 `19 failed, 6 passed, 58 deselected`，第二項 exit 1，無交付查詢權仍有按鈕。後續另補重啟、競爭及缺少必要欄位案例。

```bash
M=tests/modules/member_portfolio
python -m pytest -q "$M"/test_ux5_{recorded_gap_fix,member_postgres_store}.py -k 'round3 or finding3' --tb=short
node --test --test-name-pattern='DEV-13' "$M/ux5-execution-outcome-panel.test.mjs"
```

| 編號 | 修正前實測 | 修改位置與界線 | 修正後回歸（測試名稱片段） |
|---|---|---|---|
| 1 | 已綁定再申請仍成功，過期、矛盾也能建立 | member_portfolio/service.py 的 _request_reference 與 detail 同步拒絕已有組合，先提交唯一請求 | round3_matrix、competing_mapping、dev13_agent_claim。兩庫先綁、先申請、同時競爭保留單一結果，衝突 409 或過期版本 412，提交失敗無外送 |
| 2 | 即時結算 ETag 3 對 GET 4，兩階段間撤回得到 (1, 412) | _dispatch_reference_creation 重核授權與主體，回傳已結算版本，未知只查原請求 | reference_receipt、withdraw_between_commits 得 (0, 409)，subject_change_before_dispatch、pending_across_withdrawal、g21_external 及 PG 重啟雙 worker。重新授權後原主體才可查詢 |
| 3 | 無指派的 advisor 加契約角色可見 authorization | detail 用與 portfolio 相同的可讀條件 | finding3 使用 member_portfolio_advisor，覆蓋 operator、supervisor、單角色、撤回與讀取中變更。G4、G5 保留已指派者可見過期來源的對照 |
| 4 | 首次通知失敗後再執行兩次回 [0, 0] | workers/tasks/member_portfolio/tasks.py 成功回呼後才記版本 | retry_restriction 得 [1, 0]，finding4 及 UC09-B 保留矛盾與恢復後禁止補送 |
| 5 | grant、withdraw 被判成 delete，同版兩筆刪除共用 ID，兩個 consumer 皆執行 | consumer.py 依事件工作區版本和授權版關聯請求，handoff_id 含請求 ID。共用 store 鎖或 PG 交易 advisory lock，插件以 tenant 讀 outbox | event_replay 正逆序、retry_after_review_commit、finding5。跨程序外部成功但本機未記錄時，仍需接收端依固定 ID 去重 |
| 6 | 不存在的證據得 (200, 4)；移除 REPORTING 後仍可見；撤回或無 provider 可結案 | service.py 列表、詳情與命令重驗本人、決策、目的及證據鏈 | round3_reporting 得 (409, 3)，撤權後清空、列表 403。verified_correction 拒錯摘要與 v3，接受連接 v1 的 v2。dev13_agent_claim 驗拒絕不耗版及重啟後歷史 |
| 7 | 續案無旗標、異題併案、撤回後仍可讀寫 | 接合包 service_cases 的 plugin.py 與 service.py 依有效指派、客戶、契約、出版與問題判定 | assembled_cases 得 201、200 continued、異題 201，撤回後寫 403 讀 404。合規歷史保留 |
| 8 | 政策過期仍計 1，第二次矛盾與同版刪除改寫歷史 | 接合包 analytics/module_facts.py 按 as_of 重播、套用有效窗、只取撤回回執 | assembled_history 兩段覆蓋均 0，刪除不改撤回。新增三指標後原上限 13 另造成四例失敗，產生器及產物改為 16，跨模組 18 過 |
| 9 | 補件固定文案、恢復後無結案、差異無更正、交付固定 v1 | MemberPortfolioScreen.tsx 和 types.ts 用獨立動作、實填補件與更正、實際 delivery_version，區分續案 | DEV-13 以 JSDOM 操作與 FastAPI 驗傳值及權限。S09.1、S09.2、S10.1、S10.2 均缺 1440×900 繁中實機原件 |
| 10 | 舊接合包套新基準衝突，組裝需強制忽略預期失敗 | complete-flow.patch 重新產生，product_gap 只在未接合時標記，移除手動重投影 | 組裝用正常 pytest，另驗契約與 21 檔重建。供應商、受控瀏覽器與獨審、同版 CI 仍各自取證 |
