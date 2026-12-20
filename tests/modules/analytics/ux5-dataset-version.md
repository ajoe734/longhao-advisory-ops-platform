# UX5-KPI-DEV-17 資料集來源版本缺漏

本卡接回 [UX5-KPI-W01](../../../project/ux-v5-workpackets/UX5-KPI.md)（UC-21-H、[S21.4](../../../docs/ux-v5/text/S21_4.txt)）。母卡與其候選保持原狀。隔離分支 `codex2/ux5-kpi-dev-17` 在 `git fetch origin` 後以 `git merge --ff-only origin/dev` 同步至 DEV-16 合併點 B。當時 `git diff B..origin/dev` 為空，已審候選 `7113440e455d2d8f3b3c32ac1eaf7e041df2e1ef` 至 B 的 analytics 服務與測試無差異。未取用 Supervisor 診斷副本。

- B（舊版）`b3bf38077d5f80ef7284a3aab552affdbd9d4ac7`
- A（修正與最小反例）`b90d14fc32830280823ea6ae6416bc452204749f`
- C（補齊回歸）`c7bf08ca19c044f04b289b9db01a728b265ea47e`

## 契約與修正

`longhao_platform.http.create_app` 裝配 `analytics_router`。透過 TestClient 呼叫正式 GET `/api/v1/analytics/metrics` 與 `/api/v1/analytics/metrics/{metric_id}/records`，沿用 DEV-16 的 `make_http_app`、合成身分、固定時鐘及租戶限定 MockFacts。QA 的 `read` 依 OpenAPI 驗證成功回應。授權、查詢、統計及序列化均走正式程式。

[service.py](../../../apps/api/src/modules/analytics/service.py) 的 `AnalyticsService._read` 原先驗證樣本證據，仍採用缺少版本的整份 Dataset。現在非字串、空字串或 strip 後為空時加入「資料集缺少來源版本，待核對。」並沿用 issues 去重及清空列的流程，保留其他缺口。`view` 經 summarize 回傳 unavailable，`records` 無可分頁資料。依 `AnalyticsRecordResult.source_version` 字串契約，兩端以空字串表示缺漏，未補造版本。restricted 仍為 null。有效版本、授權來源及前端未變更，無中央 schema、事件、資料表或 migration 變更。

## 驗收證據

| 觸發情境 | [正式 HTTP 回歸](test_ux5_dataset_version.py)與結果 | 驗證範圍 |
|---|---|---|
| 僅改 signal_processing_time 的 Dataset.version | test_http_dataset_version 在 B 的空字串及空格、Tab、全形空白混合值均回 complete、32.5、total 2、實際兩筆。A 兩例均回 unavailable，值與分子分母為 null，觀察及待處理均 0，明細空且無下一頁 | analyst-reviewer、mock_reconciliation、2026-12、as_of 與時鐘固定 2027-01-02 00:00 UTC |
| 同快照恢復與其他指標 | 同案核對 research_basis_completeness 維持 complete 且內容相等，還原版本後整份摘要與明細等於基線 | A、C |
| 分組 | test_group_requires_dataset_version_even_for_previous_selection 驗證 same_source_upgrade_rate 缺版本時所有組及明細清空，舊 S03 查詢 404，恢復後內容相等 | C |
| 權限、租戶、合法 unavailable 與零寫入 | test_missing_version_preserves_access_tenant_and_read_only_boundaries 驗證 None、財務 restricted 與 403、未登入 401、偽造租戶 400。異租戶僅見原版本及租戶缺口。讀取前後 M05、M07、M08、M10、M14 repository、audit 與 outbox 相等 | C，合成 runtime |
| 接回母卡 | 最終文件提交後以 handoff、遠端與 PR head 核對完整 SHA。待 Codex 獨審、同版必要 CI 及合併後接回 W01 | 公司政策、實際來源、指定環境與 Windows 畫面驗收留母卡。未跑瀏覽器、PG 或供應商驗收 |

## 命令與結果

使用工作區共用 .venv（Python 3.12.3）與 Node v22.23.5，在工作樹根目錄執行。B 在改服務前加入 A 的測試執行第一條 pytest。重現時可將 B 用 git archive 解到空暫存目錄，再以 git show 取 A 的同名測試檔放入該目錄。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
python -m pytest -q -p no:cacheprovider tests/modules/analytics/test_ux5_dataset_version.py --tb=short
node --test tests/modules/analytics/ux5-{snapshot-consistency,data-gaps,period-comparison}.test.mjs
python -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/ qa/test_ux_v4_analytics.py
```

- 最小反例 B 兩例因實際值與明細不符預期失敗（exit 1），A 通過 2、失敗 0、略過 0（exit 0）。
- A 前端 Node/jsdom 通過 133、失敗 0、略過 0（exit 0），涵蓋摘要、明細版本缺漏及不可比較狀態。
- C analytics 與 QA 合跑通過 128、失敗 0、略過 0（249.72 秒，exit 0）。FastAPI telemetry 與 Starlette TestClient 各一項棄用警告。
