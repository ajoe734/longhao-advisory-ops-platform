# UX5-PRICING-DEV-13｜S13.1 方案版本、核准與暫停規則

原卡為 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md)，接回位置是 W01、UC-13-A 與 S13.1。本卡交付 [plans.py](../../../apps/api/src/modules/pricing/plans.py) 的純規則、[測試](test_ux5_plan_versions.py)、[契約提案](../../../database/proposals/ux-v5/pricing/plan-version-contract.md)及本紀錄。目前沒有任何呼叫端，現有報價、訂閱、HTTP 與畫面的行為不變。FOUNDATION、SUBSCRIPTION 相依及原卡全部驗收保留。

## 基準與重複核對

分支 `claude2/ux5-pricing-dev-13`，基準為 `262249deea9d7060614ab30ed649146dd7ee499a`，即開工時的 `origin/dev`。以 `plans.py`、`S13.1`、`UC-13-A`、`offer_version`、`capacity`、`容量` 搜尋，未找到同等的方案版本。[subscriptions/service.py](../../../apps/api/src/modules/subscriptions/service.py) 的 `PLANS` 是示範目錄，沒有版本、核准或承接量。[quotes.py](../../../apps/api/src/modules/pricing/quotes.py) 只引用 `offer_version`，不判斷方案是否有效。

## 驗收對照

測試名省略 `test_`。

| 驗收項 | 結果 | 測試 |
|---|---|---|
| 1 保存內容、頻率、回覆範圍、費用、期間、契約關係、適合度、成本與容量依據 | 通過。欄位與報價用的 `FixedTerms` 對應 | `version_keeps_*`、`invalid_terms_*`、`quote_terms_outside_*`、`service_period_*` |
| 2 未核定時停在草案並列缺項（E01） | 通過。27 個未定欄位逐一驗證，另驗成本四列、分攤依據與四項核定 | `each_undecided_term_*`、`e01_*`、`unapproved_expired_*`、`flags_foreign_*` |
| 3 核准綁定摘要與證據，製單人不能自核，生效日不早於核定 | 通過。編輯者、送審人與退回前的製單人都算 | `approval_binds_*`、`no_contributor_*`、`effective_date_*`、`evidence_that_lapsed_*` |
| 4 修訂建新版，舊契約引用原版（E02） | 通過。只改價格時 `changed_parts` 只回費用，舊費用不變 | `revision_leaves_*`、`e02_*`、`service_change_*`、`an_expired_successor_*`、`return_needs_*` |
| 5 容量不足、暫停、來源不明時拒絕新業務並保留義務（E03） | 規則通過。`offer` 尚未接到報價與申辦命令 | `e03_*`、`unconfirmed_source_*`、`missing_reading_*`、`individual_amount_*` |
| 6 暫停須有權責與原因，恢復須有新核定版或恢復證據 | 通過。暫停前已核准的排程版不能當成恢復，早於目前狀態的簽署一律拒絕（F1） | `suspension_needs_*`、`only_matching_*`、`a_version_approved_*`、`a_suspension_signed_*`、`an_approval_signed_*` |
| 7 過期版本號、重送與時區 | 通過。重送同一決定回傳原物件，舊版本號一律拒絕 | `stale_versions_*`、`an_earlier_decision_*`、`history_recorded_*`、`same_instant_*`、`repeated_wall_clock_*`、`scheduled_then_*` |
| 8 新增與既有 pricing 全部通過且零略過 | 本機新增案例零略過。既有 32 例需要 hosted PostgreSQL，待同版 CI 補齊 | 下表 A、B、C |

所有核決、金額、容量與讀數都是合成值。測試直接呼叫正式規則，只以物件代替上游的查證結果，未驗證任何真實核決來源。

## 退修紀錄

Antigravity2 於 2026-12-23 退修候選 `77f17a548157ffa8545e785a1df7c186d1e9967e`。修正版程式與測試為 `5c8e9e7d1bd9dbb5749153c045ca58a27eed468b`。重現時先加入新測試，`plans.py` 仍為 `77f17a54` 的內容，執行命令 A 得 4 失敗、101 通過，退出 1。四例都是 `DID NOT RAISE`，即舊版接受了該拒絕的決定。加入修正後，同一命令 105 通過，退出 0。

| Finding | 原始碼依據與修改位置 | 舊版 `77f17a54` → 修正版 `5c8e9e7d` | 測試 | 未驗項與限制 |
|---|---|---|---|---|
| F1(a) 後版核准生效後，才送入較早簽署的暫停 | `Plan.decide` 在重送判斷後比對 `decided_at` 與 `updated_at`，慣例同 `quotes.py` 的撤回 | 接受暫停但後版仍在售 → 拒絕。以最新狀態重簽後，後版停售 | `a_suspension_signed_before_the_successor_*` | 純規則，無儲存 |
| F1(b) 後版已核准待生效，才送入較早簽署的暫停 | 同上 | 接受暫停但漏掉排程版 → 拒絕。重簽後兩版都停售 | `a_suspension_signed_before_a_scheduled_*` | 同上 |
| F1(c) 暫停入庫後，送入入庫前簽署的核准 | 同上 | 接受核准並解除暫停 → 拒絕，含入庫前一微秒。入庫後簽署的核准仍可恢復 | `an_approval_signed_*` | 同上 |
| F1 重送 | 檢查放在重送判斷之後 | 重送在兩版都回傳原物件。換證據編號的舊簽署由接受改為拒絕 | `an_earlier_decision_*` | 同上 |
| F1 歷史載入 | `Plan.__post_init__` 與 `_check_controls` 未改 | 兩版都通過，結果相同 | `history_recorded_*` | 載入時無法辨識繞過 `decide` 的資料，已寫入契約提案 |
| F2 基準 SHA 誤植 | 本檔與契約提案 | 不存在的修訂 → `262249deea`，與 `git rev-parse bcf94f21^` 一致 | 不適用，內容核對 | 無 |

連帶影響：編輯草案也會推進 `updated_at`，因此暫停簽署後若有人改了草案，該暫停會被拒絕，須重新簽署。處理端的要求見契約提案。

## 執行結果

Python 3.12.3、pytest 9.2.0、Node v22.23.5。程式與測試版本為 `5c8e9e7d1bd9dbb5749153c045ca58a27eed468b`，之後只改兩份文件。候選完整 SHA 見本卡 handoff 與 PR head。

```bash
# 系統 python3 沒有測試套件，先讓 python3 指向已裝 requirements-dev.txt 的環境
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/pricing/test_ux5_plan_versions.py  # A
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/pricing                            # B
node --test tests/modules/pricing/*.test.mjs                                                  # C
python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_subscriptions.py                   # D
python3 scripts/validate_contracts.py && python3 scripts/validate_docs.py && python3 scripts/check_public_repository.py  # E
```

| 命令 | 通過 | 失敗 | 略過 |
|---|---:|---:|---:|
| B 基準 `262249deea` | 263 | 0 | 32 |
| A | 105 | 0 | 0 |
| B（含 A） | 368 | 0 | 32 |
| C | 85 | 0 | 0 |
| D | 5 | 0 | 0 |

- B 略過的 32 例都在 [test_ux5_quote_persistence.py](test_ux5_quote_persistence.py)，本機沒有可拋棄的 PostgreSQL。該檔在 GitHub Actions 缺少 PostgreSQL 時會失敗而非略過，因此以同版 CI 的 Module test suites 步驟為準。
- 首輪執行 C 時有 17 例失敗，原因是測試會啟動 `python3`，而系統版缺少 pytest 與 fastapi。指向正確環境後全部通過，產品檔未改。
- E 三項均退出 0。
- 首輪以 `bcf94f21` 在暫存副本中逐一破壞 29 條規則，例如自核、摘要綁定、暫停範圍、容量上限與版本比對，新測試全部攔下。初次有 2 條未攔下，已補斷言。本輪未重跑這項變異檢查，新規則以上節的失敗轉通過為證。

## 未驗與接續

儲存、並行寫入、容量扣減、HTTP、權限對應、S13.1 畫面、報價端接線都未實作，項目與負責人見[契約提案](../../../database/proposals/ux-v5/pricing/plan-version-contract.md)。正式金額、授權帶與容量門檻待公司核定。Antigravity2 獨審、同版 CI、瀏覽器與母卡驗收均待後續。回退只需移除本卡四個檔案。
