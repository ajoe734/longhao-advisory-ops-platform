# UX5-KPI-DEV-5 成本來源證據

接回原卡 UX5-KPI 的 [UC-21-H](../../../docs/ux-v5/text/UC_21.txt) 與
[S21.4](../../../docs/ux-v5/text/S21_4.txt) 服務單位經濟及來源下鑽（/crm/funnel）。
本卡未修改母卡、舊候選或外部專案。正式成本政策仍為 TBD，完整營運驗收未通過。

## 版本與重現

分支 `codex2/ux5-kpi-dev-5`。開工 fetch 後 HEAD 與 origin/dev 都是
`ca89fd8075b9b8302b6e776c6f1e85a732fd9359`。已核對原生 owner 派工與 start，
工作樹只有預置的未追蹤 apps/admin/node_modules 連結，未納入提交。
首次交付，無前輪退修。修正與最小反例為 `1b67872d51eea08b9efc540922013ea593a49385`，
完整程式與專測 head 為 `2cb4db5e18f31748f45dde80280bd5c80374f25d`。
其後只增加本文件，最終 SHA 以 PR head 與原生交接為準。

期間 [2026-12-01, 2027-01-01)，快照 2026-12-12T10:20:00Z。
直接呼叫 AnalyticsService.economics，僅替換 MockFacts 的 labor.evidence.version 為空字串，
基準輸出 complete、4999.99。下列第一條 pytest 在基準加入最小測試後退出 1，
預期 unavailable，實得 complete。修正後第二條退出 0，10 passed。
完整專測第三條退出 0，19 passed。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
t=tests/modules/analytics/test_ux5_cost_source_evidence.py
python3 -m pytest -q -p no:cacheprovider --tb=short -rs "$t"::test_empty_labor_version
python3 -m pytest -q -p no:cacheprovider --tb=short -rs "$t" tests/modules/analytics/test_ux5_cost_completeness.py
python3 -m pytest -q -p no:cacheprovider --tb=short -rs "$t"
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/ qa/test_ux_v4_analytics.py
```

## 驗收對照

以下程式位於 apps/api/src/modules/analytics，測試對照上方 t。
domain.py 的 CostInput.at 選取業務期間，Evidence.at 另驗快照。來源鍵為 module、resource、id。
service.py 的 _source_key 及 _valid_revision 沿用財務驗證，period_costs 在分攤前檢查每筆期間內匯入。
缺證優先於衝突，兩者皆交回空清單及缺口，不讓無效幣別遮蔽獨立帳款。沿用 allocate。

| 觸發與測試 | 修正位置與實測 |
| --- | --- |
| test_empty_labor_version、test_unproven_source、test_missing_document | AnalyticsService.economics 遇空白識別、版本、無文件、時間缺失、無時區或晚一微秒即停止分攤。整體及各鏈成本與貢獻為 null，認列收入保留 5800，三鏈為 600、1800、3400。 |
| test_reversing_disputed_imports | period_costs 檢查同匯入 ID 異文件、異 ID 金額或版本衝突、混入缺證。對調後三個讀取結果相同。 |
| test_cutoff_same_instant | 截止瞬間 UTC 與台北時間重播僅分攤一次。人工 170 與 0 的貢獻各為 4999.99 與 5169.99，下鑽保留有效零成本來源。 |
| test_http_evidence_recovery_permissions_and_tenant_isolation | longhao_platform.http.create_app 及 analytics_router 透過 TestClient 讀 metrics、records、service-economics。MockFacts.metric 與 ModuleFacts._unit_cost 缺證時摘要 unavailable、明細空白、缺口相同。M14 使用合成 CostStatement，先於服務戶核對拒算。恢復 mock 後同快照回復原值。 |
| 同一 HTTP 測試 | finance-operator 成功並驗 OpenAPI 回應，member-a 403、偽造租戶標頭 400、另一租戶財務身分無本戶資料或缺證訊息。前後 M10、M14 repository、audit、outbox 相同。 |

HTTP、event、schema、權限與資料庫結構無變更，無 migration。測試只注入合成來源及身分，
未起服務、未跑瀏覽器或 PG，無畫面修改或真實供應商驗收。Antigravity 獨審、同 SHA 必要 CI 與合併待原生流程記錄。

## 整組回歸

Python 3.12.3 在上述程式 head 執行第四條命令，涵蓋 cost_source_evidence、
cost_completeness、source_cutoff、ledger_source_cutoff、snapshot_consistency 與
qa/test_ux_v4_analytics.py。退出 0，97 passed、0 failed、0 skipped，217.86 秒。
唯一警告為 Starlette TestClient 使用 httpx 的棄用提示。git diff --check 通過。
