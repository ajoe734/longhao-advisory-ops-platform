# UX5-MEMBER-DEV-11｜修正 G5：資料過期後，主管看得到過期的來源與時點

接回 [UX5-MEMBER](../../../project/ux-v5-workpackets/UX5-MEMBER.md) 的 UX5-MEMBER-W02、UC-09-B 步驟 1。缺口原文在 [UX5-MEMBER-DEV-10 的缺口表](ux5-member-subflow-behavior.md)。母卡、原候選與外部驗收都沒有變動。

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
