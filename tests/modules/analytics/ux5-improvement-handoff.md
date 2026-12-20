# UX5-KPI-DEV-18 ｜ S21.4 改善交接

接回 UX5-KPI、UC-21-H 第 4 步。基線 `19c8d8d13eef2b25ec8e1b9aa71f527f6944f171` 為同步時的 origin/dev，含 DEV-17 #339。這是第一次新增入口，基線沒有可執行的改善交接，沒有前輪退修。程式、測試和局部提案核驗版為 `b2dd9385770958102469d93a308dbf9412a1c959`。後續僅補本證據。完整候選 SHA 取本卡 handoff 與 PR head，獨審、CI checkout、merge 及驗收各以同一候選生命週期記錄為準。

## 交付位置與呼叫順序

- `apps/api/src/modules/analytics/improvement_handoff.py` 的 ImprovementHandoff.preview 接已驗證 Principal 和 Selection。未來中央入口須沿用 `analytics/http.py` 的 Depends(authenticate)，不得把 Principal 或 port 暴露成請求欄位。從 AnalyticsService.view 選定群組及 AnalyticsService.records 選定原件，使用原回應的 UTC as_of。只讀 module_data。
- submit 接同一選擇、預覽 fingerprint、措施與命令欄位。重新取得有權的完整群組，比對分頁與摘要、證據版本及指紋後才可交接。指紋供偵測變更，不能授權。只轉交選定原件的來源識別、時間與版本，移除導覽連結。目標讀回仍須按身分授權。
- `database/proposals/ux-v5/analytics/improvement-handoff-contract.json` 記錄局部輸入、結果與缺口。未改 OpenAPI、事件、中央產生器、共享路由、UI、資料表或 migration。沒有改善日誌，無資料遷移或回填。移除 adapter 即可撤回這個離線增量。
- `tests/modules/analytics/test_ux5_improvement_handoff.py` 以合成 Facts 輸入和合成 CommandPort 包住正式 AnalyticsService 與上述兩個入口。未啟動產品服務或外部整合。

## 實際承接盤點

| 來源與角色 | 已查命令與限制 | 本批行為 |
| --- | --- | --- |
| M10，sales_supervisor 可讀分層明細。module_facts.py 的 _assigned、_renewal 由 source_generation 鎖規則，保留來源群組、報價及原件版本 | crm/service.py 的 set_next_action 指向單一商機。crm/ux_sources.py 的 change_source_rule 限 draft、simulate、approve、return，會操作規則本身 | 只允許同來源升級率、規則整體成功率、續約率指向 M10。無可綁改善觀察期的命令 |
| M13，每戶服務成本。_unit_cost 的服務鏈與 M14 有效服務原件綁清冊版本。計算版本取 metric_version。實際成本明細僅 FINANCE 可見 | service_cases/service.py 的 create_service_case 是客服受理，沒有改善目標與觀察期 | 只將此指標對應 M13。清冊目前仍為合成提供端，無獨立核定分攤規則供驗證 |

兩個模組均未註冊正式 port。有效請求預設回 not_connected。未提供可靠服務或 cohort 綁定的其他指標不開放。主管稱謂不授予寫權，目標必須在 lookup 和 execute 核對租戶、執行者權限與責任人資格。目標須自行保證同鍵同內容重播、異內容衝突、expected_version、寫入與 audit/outbox 同交易。若收件狀態不明，回 unknown，原鍵查回，只有確定不存在才可執行。若來源已改版先停下核對原件，不能改鍵補送。

## 驗收對照

| 觸發情境 | 正式修改及測試 ID | 結果與界線 |
| --- | --- | --- |
| 來源固定、下鑽與錯版 | preview，test_bind_and_replay、test_stale_or_unverifiable、test_service_cost_requires_finance_detail_and_statement | 101 筆跨兩頁，選定原件 99，可追 batch。來源、期間、as_of、規則、群組、原件或第二頁變更與未成熟、缺口、樣本不足均在 port 前停止 |
| 責任、措施、目標及觀察期 | Request、submit，test_invalid_request、test_target_rejections | 拒絕錯模組、空白文字、無效 UUID、非法目標或期間。局部提案採台北半開日期，起日不得早於基準結束且須晚於快照當日。未代核公司期限 |
| 權限及歸屬 | AnalyticsService._context、records，test_no_detail_access、test_same_ids_in_other_tenant、test_service_cost_requires_finance_detail_and_statement | 同識別與同值跨租戶、停用、非人員、只有摘要或原件受限均無呼叫。拒收客戶端租戶、資格、績效及模式 |
| 命令邊界、無旁路 | CommandPort，test_no_target、test_target_rejections | 缺 port 無工作編號，責任人拒絕及版本衝突零寫入。原模組及資料庫無改動 |
| 重送與未知 | submit，test_bind_and_replay、test_unknown_reconcile_before_retry、test_unrelated_receipt_is_unknown | 合成端一次寫入，重送查回原件，異內容鍵衝突。逾時、空白編號或不相符回執不宣告成功。未驗真實併發及持久化 |
| 獨立交付 | Codex2 提交，指定 Antigravity 僅審本候選 | 等原生准入核對獨立性與容量、同 SHA 獨審和 hosted CI。母卡與原候選不變 |

## 本機驗證

工作樹根目錄、共用 .venv、Python 3.12.3。下列命令按順序列出重跑方式。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
python -m pytest -q -p no:cacheprovider tests/modules/analytics/test_ux5_improvement_handoff.py --tb=short
python -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/ qa/test_ux_v4_analytics.py
python -m json.tool database/proposals/ux-v5/analytics/improvement-handoff-contract.json >/dev/null
python scripts/validate_contracts.py
python scripts/validate_docs.py
python scripts/validate_sql.py
git diff --check origin/dev
```

- 窄測 45 passed，0 failed，0 skipped，exit 0。
- analytics 與 QA 合跑 173 passed，0 failed，0 skipped，293.20 秒，exit 0。FastAPI telemetry、Starlette TestClient 各一項棄用警告。
- JSON 解析、契約、文件、SQL 語法與空白檢查均 exit 0。涵蓋 240 個既有 API 操作、407 個 schema、64 個事件契約、7 個 SQL 檔。局部提案未發佈至中央契約。
- 未跑 PG、瀏覽器或外部驗收。S21.4 建立改善工作的畫面、中央接線、真實授權承接、實際原件查回、稽核與 outbox 原子性及第 5 步成熟後淨貢獻與品質驗證均留母卡。無新增畫面可截圖。
