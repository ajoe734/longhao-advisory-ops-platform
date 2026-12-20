# UX5-KPI-DEV-20｜改善交辦 HTTP 與來源授權

接回 [UX5-KPI](../../../project/ux-v5-workpackets/UX5-KPI.md) 的 UC-21-H 第 4 步、S21.4。原卡、候選與外部驗收維持原狀。獨審由 Antigravity 進行。

## 基線與修改

- DEV-18 已合併為 `476be57c5fba9fd23e0b05ad5089ed38ca6738f8`。DEV-19 已合併為本卡 base `fc17fafbc751ddc89afdda33d33844ee240643b6`。本卡分支 `codex2/ux5-kpi-dev-20`，實作與測試 head `14ad9ca957234a3b70710f1e107fca47f70dd05e`。最終含證據的完整 SHA 記於 PR head 與同版 handoff 的 CANDIDATE_SHA。
- [analytics_router](../../../apps/api/src/modules/analytics/http.py) 沿用 [create_app](../../../apps/api/src/longhao_platform/http.py) 的 /api/v1 掛載、current_principal 及 platform_error。兩個 POST 只接受 JSON 物件，不接受查詢參數。租戶、人員、角色取自 authenticate。新增的 improvement_ports 為伺服器依賴，預設空集合。
- [局部提案](../../../database/proposals/ux-v5/analytics/improvement-handoff-contract.json) 補 transport 與兩項 POST。/api/v1/analytics/improvements/preview 送 Selection 取 Snapshot，/api/v1/analytics/improvements/submit 送 Request 取 Result。保留 [DEV-18](../../../apps/api/src/modules/analytics/improvement_handoff.py) 的嚴格驗證、重新讀取、指紋、查原與命令邏輯。expected_version 必須明確提供。
- [HTTP 測試](test_ux5_improvement_handoff_http.py) 在 FastAPI TestClient 走正式 app、router、認證、錯誤處理、AnalyticsService 和 ImprovementHandoff。沿用 [合成 fixture](test_ux5_improvement_handoff.py) 的身分、時鐘、101 筆資料及可選 SyntheticTarget。專測關閉其他模組探索，另跑完整掛載檢查。本文為第四個變更檔。無 migration、UI、共用 HTTP、RBAC 或中央產生器變更。

## 情境與證據

| 觸發 | HTTP 實測結果 |
| --- | --- |
| 預覽、未配置承接端 | 僅加測試的 5a880ee3e5ee0966a48b6b67763d2dcc29a8aa72 兩項皆 404。313abd7f9ad961c04b2970129a12ca5071ed199d 兩項皆 200，預覽回版本及無私有連結的證據，提交回 not_connected 與 null work_id |
| 認證、明細拒權、租戶標頭 | 兩入口各回 401、403、400，核對 problem+json 與 correlation_id，無承接呼叫 |
| 相同紀錄換租戶或換人、預覽後來源改版 | 409 IMPROVEMENT_SOURCE_CHANGED，無承接呼叫 |
| 非法或錯配模組、版本缺漏或型別錯誤、頂層及巢狀身分欄位、port、查詢參數 | 422 IMPROVEMENT_INVALID，無承接呼叫 |
| synthetic 責任人拒權 | 403 TARGET_DENIED，只有 lookup |
| synthetic 版本衝突 | 版本 7 原樣傳入，409 VERSION_CONFLICT，無寫入 |
| synthetic 查原逾時 | unknown，工作編號為空，未執行 execute |
| synthetic 執行後逾時 | unknown，同鍵查回原工作，只執行一次 |
| synthetic 同鍵重播 | 相同請求回相同 confirmed 編號，異內容回 409 KEY_REUSED |

## 限制與接回

FastAPI 實際路徑、方法、operationId、回應模型及 DEV-18 模型欄位與提案相符。中央 api/operation-catalog.json 尚缺 preview_analytics_improvement 和 submit_analytics_improvement。中央 OpenAPI、fixtures、RBAC 登錄仍待整合協調。DEV-19 AnalyticsImprovementHandoff.tsx 的 ImprovementPort 尚待正式 transport 與授權目標版本。M10、M13 尚無實際承接命令。目標授權、持久化、去重、稽核及 outbox 原子性和成熟後成效驗證仍留母卡。未跑 PG、瀏覽器、外部系統，無新畫面。獨審與 hosted CI 由同候選流程另記。

## 可重跑檢查

Python 3.12.3，Node v22.23.5。於工作樹根目錄執行，以下 pytest 共用環境與選項。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
python3 -m pytest -q -p no:cacheprovider tests/modules/analytics/test_ux5_improvement_handoff_http.py --tb=short
python3 -m pytest -q -p no:cacheprovider --tb=short -rs qa/test_ux_v4_analytics.py
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/
python3 -m pytest -q -p no:cacheprovider --tb=short -rs qa/test_module_integration.py tests/modules/analytics/test_ux5_improvement_handoff_http.py
NODE_OPTIONS=--max-old-space-size=4096 node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs
python3 -m json.tool database/proposals/ux-v5/analytics/improvement-handoff-contract.json >/dev/null
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
git diff --check fc17fafbc751ddc89afdda33d33844ee240643b6
```

| 檢查與版本 | 通過 | 失敗 | 略過 | exit |
| --- | ---: | ---: | ---: | ---: |
| HTTP 最小重現 5a880ee3 | 0 | 2 | 0 | 1 |
| HTTP 最小重現 313abd7f | 2 | 0 | 0 | 0 |
| QA analytics 313abd7f，後續未改產品程式 | 22 | 0 | 0 | 0 |
| HTTP 29 項及全模組掛載 5 項 14ad9ca9 | 34 | 0 | 0 | 0 |
| analytics Python 14ad9ca9，含 HTTP 29 項 | 180 | 0 | 0 | 0 |
| analytics Node 313abd7f，套件內容未變 | 1161 | 0 | 0 | 0 |

Python 與 QA 合計 202 項，掛載檢查額外 5 項。HTTP 29 項不重複加計。Starlette TestClient 使用 httpx 有一項棄用警告。Node 取消 0。JSON 解析、中央生成一致性、契約驗證（240 operations、407 schemas、64 event contracts）、文件及空白檢查均 exit 0。回退可移除兩個路由和依賴並還原局部提案，無資料遷移。
