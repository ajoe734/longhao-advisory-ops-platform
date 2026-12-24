# UX5-PRICING-DEV-16　報價依核准方案與容量把關

修正 [DEV-15 缺口表](ux5-pricing-subflow-behavior.md)的 G2：未核准、超負荷或暫停的方案仍可報價，客戶接受後也照樣放行。成果接回 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 W01、W04、W05，原卡狀態、相依與正式驗收不變。

新案例 38 個全部通過，`tests/modules/pricing` 全套退出 0。92 個既有 PostgreSQL 案例在本機略過，須以候選版本的 hosted PG16 結果為準。

## 選擇理由

- 基準 `origin/dev@b5437d063c807591f95df925000bb54d2dda9246`，含 `2cf110159d551cbc4bdf4f6fd3df5a834225ef86`。DEV-15 的 22 個缺口案例以 `--runxfail` 重跑，全部仍可重現。
- UC-13-E 過期或撤回後仍可接受：已符合，不重做。
- UC-13-C 核准與接受的版本一致：舊版同意已被拒絕，只缺澄清紀錄（G8）。
- UC-13-A 容量或成本依據失效：沒有任何把關，就是 G2。它會讓公司賣出無法履行的服務，涵蓋 A-N01、A-E03、D-E03、E-E01 四案，產品修正只需 pricing 後端。

## 修正內容

接法依[方案契約](../../../database/proposals/ux-v5/pricing/plan-version-contract.md)。`QuoteAuthority` 新增必要的唯讀方法 `plan`，取回本租戶的方案與當次容量讀數。缺少此方法時 `compose_pricing` 回 503，不掛載路由。

| 步驟 | 方案不可承接 | 讀數或依據失效 |
| --- | --- | --- |
| 建立、修訂、核准 | `409 QUOTE_PLAN_BLOCKED`，`detail` 為原因，零寫入 | `503 QUOTE_AUTHORITY_UNAVAILABLE`，零寫入 |
| 對客預覽 | `409 QUOTE_PREVIEW_UNAVAILABLE`，`detail` 為原因 | 同上 |
| 接受重查 | `200`，`accepted: false`，另加 `blocked` 說明原因 | 同上 |
| 退回、撤回、客戶回執、讀歷史 | 照常 | 照常 |

- 原因有 `not_found`、`not_effective`、`expired`、`suspended`、`capacity_insufficient`、`terms_mismatch: 欄位`。別的租戶的方案視為 `not_found`。
- 客戶的接受回執照樣保存。`blocked` 表示客戶已同意，但公司目前不能承接。接受仍不等於契約生效。
- 每次建立、修訂與核准都把方案版本摘要、方案狀態版與讀數編號存入該版報價狀態。兩個儲存庫共用同一份編碼，PostgreSQL 不需改表。舊資料沒有這個欄位也能讀取，報價摘要不變。
- 方案核准不等於個別報價授權。沒有現行公司政策時仍只能試算。
- `commands.py` 的核准、預覽與接受重查原本只查政策，三處都改為同時查方案。搜尋 `apps/api/src`，`customer_preview`、`accepted_for_application`、`revise` 與 `decide` 只經 `QuoteCommands` 呼叫，沒有繞過關卡的舊路徑。

## 重現與結果

`python3` 須有 pytest 與 fastapi。Node 測試也會呼叫它，本機要先把 `.venv/bin` 放進 `PATH`。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/pricing/test_ux5_recorded_gap_fix.py
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/pricing
node --test tests/modules/pricing/*.test.mjs
python3 -m pytest -q --runxfail --tb=line -p no:cacheprovider tests/modules/pricing/test_ux5_pricing_subflow_behavior.py
```

| 版本 | 範圍 | 退出碼 | 結果 |
| --- | --- | ---: | --- |
| 基準 | 全套 pytest | 0 | 381 通過、22 xfail、92 略過 |
| 基準 | DEV-15 缺口重現（`--runxfail`） | 1 | 22 失敗、12 通過 |
| `7f4cc7eb`，產品碼同基準 | 新案例 | 1 | 31 失敗、4 通過 |
| `e727f2eb` 乾淨匯出 | 新案例 | 0 | 38 通過、0 略過 |
| `e727f2eb` 乾淨匯出 | 全套 pytest | 1 | 317 通過、54 失敗、67 錯誤、3 xfail、92 略過 |
| `5e306120` | 新案例 | 0 | 38 通過、0 略過 |
| `5e306120` | 全套 pytest | 0 | 425 通過、17 xfail、92 略過 |
| `5e306120` | Node | 0 | 85 通過、0 略過 |
| `5e306120` | `tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py` | 0 | 18 通過 |
| `5e306120` 的測試搭配 `7f4cc7eb` 的產品碼 | 缺口與組裝兩檔 | 1 | 6 失敗、36 通過、17 xfail |

`5e306120` 已合併 `origin/dev@cbeb4d58`，其後只改本文件。最後一列的 6 個失敗是 G2 的 5 例與缺少 `plan` 介面的 1 例，換回修正後的產品碼全部通過。

修正前，容量已滿的方案仍可建立報價：

```text
E   AssertionError: {"quote_id":"0c2606b4-…","version":1,"number":1,"digest":"37280b74…","status":"pending_approval"}
E        +        where json = <Response [201 Created]>.json
```

修正後同一案例回 `409 QUOTE_PLAN_BLOCKED`、`capacity_insufficient`。

| 驗收 | 測試（省略 `test_`） |
| --- | --- |
| 八種不可售狀態，重送仍拒絕，恢復後同一命令只建立一次 | `a_plan_that_cannot_take_new_business_opens_no_quote` |
| 版本、稽核與副作用次數，核准與接受同一摘要 | `approval_and_consent_name_the_same_version_and_the_plan_behind_it` |
| 接受後失去容量，契約與權益不變 | `an_accepted_quote_keeps_the_answer_and_shows_the_plan_is_blocked` |
| 未核定政策只可試算 | `an_approved_plan_is_not_a_policy_for_individual_quotes` |
| 未授權角色、跨租戶、過期版本 | `role_owner_and_version_are_checked_before_the_plan_is_read` |
| 兩個儲存庫行為一致，交易衝突重試會重讀方案 | `both_repositories_refuse_and_continue_alike`、`a_retry_after_a_conflict_reads_the_plan_again` |

略過的 92 例都在既有的 `test_ux5_quote_persistence.py` 與 `test_ux5_plan_persistence.py`，需 hosted PostgreSQL 16，本 VM 未執行。新案例的 PostgreSQL 部分用替身連線跑正式轉接層，不驗證 SQL、RLS 或資料表限制，這些仍以 CI 的 `pg16-module-storage` 為準。

## 既有測試的調整

`e727f2eb` 使三個既有測試檔失敗，Supervisor 已補入範圍，於 `a21bf3df` 更新。斷言都沒有放寬，其他缺口的 xfail 未動。

| 檔案 | 修改 |
| --- | --- |
| `test_ux5_quote_commands.py` | 共用替身 `Sources` 補 `plan`，回傳同租戶的合成核准方案。PostgreSQL 案例也用這個替身 |
| `test_ux5_pricing_subflow_behavior.py` | 移除 G2 的四個 strict xfail 標記，共 5 例。合成方案改用報價所屬租戶，因為別的租戶的方案會被拒絕 |
| `test_ux5_pricing_composition.py` | 缺少介面的案例加入 `plan` |

## 接回原卡

- 仍可重現：G1、G3 至 G16，共 17 個 xfail。內容與所需檔案見 DEV-15 缺口表。
- 正式的方案來源尚未接線，須由宿主提供 `plan`，依租戶、服務與方案版本取回方案及即時容量。
- 關卡不保留名額。兩筆報價可同時通過，UC-04 建立申辦時仍須鎖定並扣減容量。
- 接受重查只在讀取當下有效。UC-04 消耗時須在自己的交易內重查。
- 方案改版後，舊版報價會以 `terms_mismatch: offer_version` 停止。是否放行待公司核定撤銷政策。
- 工作台收到 `blocked` 時仍顯示「目前沒有有效的同版接受證據」，須由 S13.3 畫面改為顯示原因。
- [HTTP 契約提案](../../../database/proposals/ux-v5/pricing/quote-http-contract.md)須補 `blocked` 與 `QUOTE_PLAN_BLOCKED`，方案契約提案的「沒有任何呼叫端」也已過時。兩檔不在本卡範圍。
