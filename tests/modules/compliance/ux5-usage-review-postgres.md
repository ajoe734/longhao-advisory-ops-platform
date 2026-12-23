# UX5-COMPLIANCE-DEV-15｜使用比對與偏離案件的 PostgreSQL 保存

接回 **UX5-COMPLIANCE** 的 UC-18-B（S18.2、W02、W03）持久化部分。原卡及其候選未改，本文不代表母卡通過。

## 結論

- **相符使用已可保存。** 正式組裝下，換程序後可讀回相同版本、讀回依據與處理狀態。
- **偏離案件在正式組裝下仍不能保存。** `0006` 要求每個命令都有 outbox 事件，現有事件契約沒有偏離或止用。開案、止用、查詢、結案維持 503 且零寫入。
- 只要核定並登錄[持久化契約](../../../database/proposals/ux-v5/compliance/persistence-contract.md)所列的一個事件，現有程式即可保存，不需新增資料表、授權或 RLS。下表標示「預演」的案例，是用暫存事件登錄檔加入該事件後，經正式服務、repository、全部編號 migration 與 longhao_m14 角色實跑，`events/` 未改。**預演通過不代表正式可用。**

## 現況與呼叫路徑

- 偏離案件與比對依據在 `compliance_material` 狀態的 `usage_deviations`、`usage_matches`，不是獨立物件。
- 入口為 `ComplianceService.execute`，經 `PostgresRepository.scope`、CommandBus 到 `PostgresRepository.execute`。
- 已掛載的 `http.register` 未注入 `usage_source`，止用、查詢與結案命令也沒有 HTTP 路由，目前只有領域服務可呼叫。

修正前有三個阻擋點：服務在 PostgreSQL 模式一律拒絕相符與偏離、repository 要求全部狀態都出現在公開回應、偏離命令沒有事件。前兩項已修正，第三項待事件核定。

## 逐項驗證

案例在 [test_ux5_usage_review_postgres.py](test_ux5_usage_review_postgres.py)。替身為受信來源、合成附件與合成稽核鏈前筆摘要。

| 驗收 | 案例 | 組裝 | 舊版 → 新版 |
| --- | --- | --- | --- |
| 新程序讀回相符使用，後續撤回仍保留，查原 accepted | `test_matched_use_is_stored_…` | 正式 | 503 → 通過 |
| 無事件契約時明確拒絕且零寫入 | `test_deviations_stay_refused_…` | 正式 | 通過 → 通過，只補回歸 |
| 開案、止用、複驗分由不同程序接續，讀回一致 | `test_review_continues_across_processes_…` | 預演 | 503 → 通過 |
| 同鍵重送取回原結果且無新增，異文 409 | 上列兩個跨程序案例 | 正式、預演 | 503 → 通過 |
| 狀態、稽核、outbox、收據同一交易，四表寫入及提交失敗皆回滾 | `test_each_command_rolls_back_…` | 預演 | 503（拒絕碼不符）→ 五個命令各五個失敗點通過 |
| 雙程序競爭只有一方成立，舊版本 412，同鍵一次寫入一次重播 | `test_two_processes_on_one_case_…` | 預演 | 零寫入 → 開案、止用、查詢、結案皆通過 |
| 缺回執不能結案，四種參與人不得複驗，跨租戶遭拒 | `test_missing_receipts_…` | 預演 | 503 → 通過 |

雙程序案例先確認兩個後端都在等鎖才放行。四表同交易以 `xmin` 核對。

### 受預演影響的驗收項

目標案例 6 項中，2 項用正式組裝，4 項是預演。以下驗收項是否滿足，由獨審判定。

| 驗收項 | 正式組裝已證明 | 只有預演證據 |
| --- | --- | --- |
| 1. 先記錄修正前結果 | 全部 | 無 |
| 2. 新連線、新程序讀回 | 相符使用 | 偏離案件、逐通路止用、異人複驗 |
| 3. 同一交易提交，失敗全部回滾 | 相符使用的四表同交易 | 五個命令（含相符使用）在各失敗點的回滾，四種偏離命令的四表同交易 |
| 4. 原鍵重送與同鍵異文 | 相符使用 | 開案、止用、查詢、結案 |
| 5. 雙程序競爭與舊版本 | 無 | 開案、止用、查詢、結案 |
| 6. 缺回執、自行複驗、跨租戶 | 無。偏離命令一律先回 503 | 全部 |
| 7. PostgreSQL 16 實跑零略過及既有回歸 | 實跑與回歸 | 目標案例中的 4 項 |

## 實跑結果

Python 3.12.3、pytest 9.2.0、PostgreSQL 16.2（本機 `pgserver` 內附），在工作樹根目錄執行。資料庫為暫存目錄與私有 Unix socket，用後刪除。找不到執行檔時測試失敗，不會略過。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance/test_ux5_usage_review_postgres.py
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance qa/test_ux_v4_compliance.py \
  qa/test_module_integration.py qa/test_event_ordering.py qa/test_platform_runtime.py
```

| 版本 | 範圍 | 通過 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: |
| 重現提交 `44ce75e8`，產品碼同 `15bf3d69`（含 `27dc222a`） | 本卡案例 | 1 | 5 | 0 |
| `77e8c931` | 本卡案例 | 6 | 0 | 0 |
| `77e8c931` | 上列第二個指令 | 112 | 1 | 7 |
| `189387498444fd3cddd13a9e7f1046e7e990384f` | 本卡案例 | 6 | 0 | 0 |
| `189387498444fd3cddd13a9e7f1046e7e990384f` | 上列第二個指令 | 113 | 0 | 7 |

- `77e8c931` 失敗的一項是 DEV-14 的 `test_postgres_mode_refuses_reviews_before_connecting`，它斷言 PostgreSQL 必須拒絕相符使用，與本卡目標相反。
- 經 Supervisor 擴充 `write_scopes` 後，該案例與 `test_postgres_refusal_leaves_no_rows_…` 都由 `(REWRITTEN, APPROVED)` 改為 `(REWRITTEN,)`。偏離仍須拒絕且零寫入的斷言未動，相符使用成功寫入由 `test_matched_use_is_stored_…` 覆蓋。
- `18938749` 之後只改本文，產品碼與測試相同。候選 SHA 以 handoff 與 PR head 為準。
- 略過的 7 項是既有的 hosted 多連線案例，含上述 `test_postgres_refusal_leaves_no_rows_…`，**本機未驗**，由候選同版 CI 補足，結果記於 handoff。DEV-14 的 hosted 執行使用 PostgreSQL 18.7，因此 PostgreSQL 16 的證據來自本機。

## 接回原卡仍缺

- 核定並登錄 `compliance.usage_review_changed`，登錄後以正式組裝重跑預演案例。
- HTTP 與畫面接線。受信來源須改為交易外讀取，見契約的「接線前須處理」。
- S18.1 至 S18.3 差異表、制度核定（申報類型、保存期限、有效期、止用角色）及外部驗收。
