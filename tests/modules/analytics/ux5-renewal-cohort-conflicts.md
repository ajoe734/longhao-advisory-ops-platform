# UX5-KPI-DEV-23 續約到期權益與 S05 證據

原卡 UX5-KPI，合併後接回 W02／UC-21 S21.4。保留原卡候選與外部驗收。開工時查核在辦清單，只有本卡在辦，分支無遠端 head、既有 PR 或退修。#70 已提供正式讀取路徑。指定查證點 `99e319ce1f463cae770209a0259631201502eb54` 至本次 origin/dev 基線 `90a5117d93fd14afa86fa371d5d6d3234b2a0e9e` 的 analytics 後端無差異。

## 修正邊界

- [UC-11](../../../docs/ux-v5/text/UC_11.txt) 的可續約到期件與 [UC-21](../../../docs/ux-v5/text/UC_21.txt) 的可比較分母，從 M02 Entitlement 篩選期間內已到期、有付款條件的權益。不同權益即使客戶、方案、到期月及規則相同仍逐筆保留。沿用既有指標標籤及已核准 renewal 判準，未擴充自助續約資料來源。
- [ModuleFacts.metric → _renewal](../../../apps/api/src/modules/analytics/module_facts.py) 只讀租戶內 M10 StoreState。依 [ux_sources.py](../../../apps/api/src/modules/crm/ux_sources.py) 的寫入方式，逐筆核對事件鍵、契約、客戶、權益、到期瞬間、條件、收據、批次租戶／識別／來源／事件成員／產生時間。分層用 SourceDecision.rule_number，因為事件適用規則按 occurred_at 選取，執行批次的當期規則可不同。
- 每個權益比較規則、資格、服務限制、商機與是否有符合時間及客戶的核准續約。按訊號 ID 排列證據，不以先後裁決。不同訊號可在同一批次，保留 source_decision 與去重後的 source_generation。矛盾時只列零分母 diagnostic。[AnalyticsService.view、records](../../../apps/api/src/modules/analytics/service.py) 共用 gaps，整體及各組皆不可比較。
- 資料集版本 m02/m10-expiry-s05-v2。沿用 OpenAPI AnalyticsRecord／AnalyticsSource、sales_supervisor 下鑽與 ImprovementHandoff 的來源版本欄位。無 migration、中央契約、CRM 寫入、共享畫面或外部操作。原始資料用合成身分與 M02、M10 記憶體 repository，未執行 PG、瀏覽器或外部驗收。

## 重現與回歸

Python 3.12.3、pytest 9.2.0。工作樹根目錄執行。首次未指定 PYTHONPATH 時引用其他安裝路徑，收集失敗，退出 2。以下均顯式指定本工作樹。重現提交 `db78c50c8d7226299f0f10f274457c70f3ea9335` 只有測試，修正與測試提交 `7654b4fc8926d96b357eb2ce99ad20ef5e821b66`。其後僅增加本證據，交審完整 SHA 以 PR head 與機器交接紀錄核對。

```sh
export PYTHONPATH=apps/api/src
P=tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py
python3 -m pytest -q "$P" --tb=short -x
python3 -m pytest -q "$P" --tb=short -rs
python3 -m pytest -q tests/modules/analytics/ --ignore="$P" --tb=short -rs
python3 -m pytest -q qa/test_ux_v4_analytics.py --tb=short -rs
```

| 驗收與觸發 | [正式服務回歸](test_ux5_renewal_cohort_conflicts.py) | 結果 |
| --- | --- | --- |
| 同權益順序、原時區與等價時區、同時刻及相差一微秒 | test_conflict | 基線首例退出 1，交換後 (0, []) 與 (1, [])。修正後兩順序摘要與明細完整相等，診斷列保留兩批次 |
| 衝突與有效列並存 | test_same_run_conflict_preserves_both_decisions_and_blocks_other_groups | 同批兩訊號均可查，其他組不顯示比率 |
| 重播、不同權益及未轉換 | test_replay_and_distinct_entitlements_in_same_group | 三訊號兩權益，0/2 |
| 到期、快照及租戶 | test_cutoff_and_tenant_isolation、test_approved_renewal_window | 截止前尚未到期無樣本，截止當下可計，晚到或異租戶無影響。核准時間過早或過晚 0/1，有效 1/1 |
| 排除、錯配及批次不一致 | test_no_eligible_expiry、test_missing_match、test_bad_generation_cannot_hide_behind_valid_decision | 零樣本無比率，缺證及錯配明示缺口 |
| 同 SHA 獨審及 CI | Codex 與 GitHub bus | 待交接後核對，未宣告合併或母卡驗收 |

修正後上述後三條 pytest 命令各退出 0，新增 21 通過、既有 analytics 180 通過、QA 22 通過（含 test_renewal_requires_expiry_and_not_just_assignment），共 223 通過、0 失敗、0 略過。後兩組各有一則 Starlette TestClient 的 httpx 棄用警告。git diff --check 通過。
