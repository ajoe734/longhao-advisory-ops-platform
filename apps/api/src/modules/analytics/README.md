# Frame 21 經營分析與單位服務經濟

UC-12、15、21 的入口為 `#/crm/funnel` 和 `#/finance/revenue`。以台北日期查詢半開期間，最長 366 天。概覽、明細和財務表共用 `as_of`。來源時間與版本在明細列出。讀取沿用登入者租戶、職權及案件歸屬，不接受使用者指定租戶。載入失敗可重試，分層不足列原因，無權限的指標不提供明細。沒有新增資料表、遷移、寫入命令或事件。

## 六來源相容性

原 PR #70 的 `9b3712daf86d04221843029c376672d327296dc3` 保留於分支歷史。整合點 `4aab0c61b8383370e4dab79da2ffdc3b1fd2a8df` 已合併 `dev@1cf5a796f79cb334e4d4be60ecb00059b2916558`，含 OPS `74f8b31c2333977d035994ee60a502097bcd6000`。下表對應 `module_facts.py` 與 `qa/test_ux_v4_analytics.py`。

| 來源 | 分母、版本與證據 | 可見範圍與限制 |
| --- | --- | --- |
| CRM c32b03e | M10 以 source_decisions、generation_id、assignment.cohort、rule_number、revision 核對。按指派日入期，至 mature_at 才納入有效指派，核准轉換每機會最多一次。升級只算 S03、S04。S05 按 M02 權益到期日、方案及月份去重 | 業務主管可下鑽，行銷限摘要。缺到期資格、批次或 minimum_sample 不足時保留缺口 |
| SERVICE 73c3355 | M13 FulfillmentRecord v1 依 occurred_at 入期、recorded_at 截止，案件或工時本身無法提供單價。每戶成本以有效契約期間與同一份清冊核對，同鏈同戶一次 | 服務主管查履約，財會查成本單據，服務人員限摘要。未提供工時單價時不推估金額 |
| FINANCE 656f2e5 | M14 settlement_import 以 matched_count 對 declared_count，退款由請求至外部確認，另列核准稽核。認列保留 policy_version 和契約服務鍵，收現及退款須有截止前確認事件 | 財會經辦與覆核。未對清批次不估結算淨額。未取得預收或發佣資料時維持空值 |
| DELIVERY 1cf5a79 | M08 subscription:v1 快照雜湊及候選會員、權益版本對照應送清單。M09 依授權、接受嘗試、有效送達回執計算每次發布的會員數，重播不重算 | 交付操作員及客服人員。未收到回執列待確認 |
| AUDIT 1199ea2 | M14 audit_plan 建立至 evidence_pack.ready_at 的經過分鐘。比對 scope_sha256、樣本集合與包版本，未封包不進完成分母 | 僅該案主查或複查的 internal_auditor。權責人、同租戶其他稽核員和異租戶均不能看來源 |
| OPS e2d9eae、74f8b31 | M07 簽章、M09 交付、M14 退款按原筆追蹤。未知查詢重試合併，查詢或交接不當作成功。以原筆核對結果或已套用的回執結束 | 分別限分析覆核、交付操作、財會身分。使用 RecoverySources 及 provider_recovery 時序，不傳金鑰、查詢內容或交接原因 |

另由 `portfolio.py` 讀 M03 有效評估及推薦，只有適合度審查員可讀。M02 實際訂閱須同交接、客戶、評估版本及截止前的已確認回執。研究主管及分析覆核員依 M05 visible_to 取得決策。以首個驗證通過的 M07 簽署計時，M08 正式發布再核對決策雜湊、研究版本及有效期間。未發布的決策不進正式對客分母。

## 核算與修復證據

- `module_data` 透過 SyntheticWorld 讀正式模組。三鏈測試使用合成 M02 公司承接及生效事件、M14 正式消費器、開票、付款回執、收入試算和覆核入帳。`ModuleFacts._statement` 讀 `cost_statement_port.py` 的 `CostStatementPort`，不再直接讀 SyntheticWorld 的 services 字典；沒有隱式預設，未明確注入時成本與淨貢獻維持未知。呼叫端須明確建構並注入 `SyntheticWorldCostStatementPort`（唯一仍讀該字典的位置，只在呼叫端明確注入時使用），只注入有租戶、期間、版本及有效服務清單的 CostStatement。`cost_statement_port.matches` 是唯一的租戶、期間、`as_of`、版本核對關卡，對任何來源一致套用，並集中拒絕空白或非字串版本、超過 160 字元（下鑽回應 `AnalyticsSource.version` 的最嚴欄位長度）的版本，以及無法比對的時間；每筆成本的 `evidence.version`（下鑽與經濟分析均直接吐出）與清冊頂層版本套用同一條長度上限，不是只核對頂層版本；空白或非字串的成本憑據版本不在此核對，留給 `service.py::period_costs` 以既有、更精確的缺口訊息逐筆處理。來源故障或核對失敗一律回傳未知，不回落讀該字典。同一 `ModuleFacts` 實例對同一租戶、期間只讀一次來源，摘要、下鑽及財務表共用同一候選，不因重讀或交錯查詢其他期間而混入不同版本；讀取以鎖序列化，並行查詢同一快照不會各自讀到不同候選。此快取依 (租戶, 期間) 各自保留，且有上限（`ModuleFacts._SNAPSHOT_CACHE_LIMIT`），避免常駐於 `http.py` 的單一實例隨請求數無界累積——但該上限只擋 `CostStatement` 本體（`costs` 清單可任意大）的無界成長，淘汰一筆快照只是多一次來源讀取，不代表允許重讀拿到不同版本：`ModuleFacts._statement_fingerprints` 另外以極小的 (版本, 入帳時間) 記錄每個快照第一次解析到的結果，之後任何重讀若與此記錄不符，一律視為未知而非改採新值，單純調高 `_SNAPSHOT_CACHE_LIMIT` 無法解決這點，因為任何有限容量都有可達到的淘汰邊界。此記錄本身也是獨立、有上限的 LRU（`ModuleFacts._FINGERPRINT_LIMIT`，遠大於 `_SNAPSHOT_CACHE_LIMIT`），淘汰方式與主快取相同；維持遠大於主快取的上限，是因為記錄只在每次來源實際重新解析時更新位置，不像主快取每次命中都更新，所以同一業務操作仍在進行中、可能重讀同一快照的情境下，記錄比主快取項目晚非常多次其他快照解析才會被淘汰，而長期未再被觸及（遠超過上限次數）的快照本就不該視為同一次重讀。先前版本不對此記錄設上限，等同把 `_SNAPSHOT_CACHE_LIMIT` 要擋的無界累積換了一個字典重新出現——多數請求省略 `as_of` 時以目前時刻為值，幾乎每筆請求都是獨一無二的快照，因此每次成功解析都會留下一筆永久記錄。尚未成功解析過的快照（來源持續拋錯、不符或缺件）不會留下記錄，日後來源恢復仍可正常解析。但指紋 LRU 本身的淘汰邊界重新打開了同一個版本漂移缺口，只是門檻換成 `_FINGERPRINT_LIMIT`：`known = self._statement_fingerprints.get(snapshot)` 在指紋被淘汰後同樣回傳 `None`，與「從未解析過」無法區分，若照搬「`known is None` 即視為首次解析」的規則，淘汰後的重讀會被當成首次解析而照單全收，單純再調高 `_FINGERPRINT_LIMIT` 也只是再換一個可達到的邊界，不會消除問題；要精確區分兩者，等同要永久記住每個曾經淘汰過的快照鍵，又是這個類別本該避免的無界成長。`ModuleFacts._evicted_fingerprints` 是固定大小（位元數與讀取次數無關）的 Bloom filter：指紋被淘汰時把該快照的雜湊位元標記進去，之後任何 `known is None` 的快照只要被此 filter 判定「可能已淘汰」，一律視為未知而拒絕，不再當作首次解析；沒有偽陰性（曾經標記過的快照不會事後又變回「未標記」）。但 Bloom filter 的位元只會被設定、不會被清除，若不加管理，偽陽性率會隨此實例生命週期內累積標記的淘汰次數單調上升、沒有上限——第六輪候選未對此設限：直接以正式 `_snapshot_filter_bits` 實測（非 mock、非重寫雜湊邏輯），累積淘汰約 48 萬次後，filter 對「此實例從未解析過的全新快照」誤判「可能已淘汰」的機率即過半，約 160 萬次後逼近百分之百。這不是第六輪文件與程式註解原先宣稱的「極少數真正全新的快照、偶發」，而是長駐 `http.py:163` 的單一實例在累積到足量請求後，對幾乎所有快照（不分是否曾經解析過）一律回傳未知，此劣化在那個版本下不可逆，唯一恢復方式是重啟整個行程。`_mark_fingerprint_evicted` 現在在每次標記前檢查：若自上次清空以來的標記數已達到 `_EVICTED_FILTER_RESET_AFTER`（依 Bloom filter 偽陽性率公式 `p = (1 - e^(-kn/m))^k`，針對固定上限 `_EVICTED_FILTER_FALSE_POSITIVE_CEILING` 反解得出），即整體清空此 filter 再標記，讓偽陽性率在此實例整個生命週期內都維持在此上限之下，不隨累積淘汰次數無界上升。代價也隨之調整，不再是單純「指紋一旦被淘汰就不再復原」：清空會連同清空遠早於此次清空、尚未再被觸及的指紋標記，使那些快照重新具備「被誤判為未標記」的可能，窄幅重新打開指紋 LRU 淘汰邊界本身要擋的版本漂移缺口（第六輪 finding）——但只限於淘汰已久、要再經過又一輪上限次數其他快照解析才會被下一次清空影響到的快照，不是像清空前那樣，波及範圍隨累積量無界擴大到所有快照。精確區分「漂移」與「穩定後重讀」仍需要保留已淘汰的確切指紋內容，而不只是「鍵是否曾出現」，同樣需要無界記憶體，故不在此方向嘗試。非 `SyntheticWorldCostStatementPort` 的注入來源視為尚無核定分攤政策的正式來源，摘要、下鑽與經濟分析三個讀取入口一律停採分攤、維持成本與淨貢獻未知，不代為採計，改善預覽（`improvement_handoff.py`）因此也查無完整分層而無法以此為核定基準。該清冊尚無正式供應端，正式 M14 供應端、宿主注入（`http.py:163`）與正式政策核定仍待後續卡片接線（見 `tests/modules/analytics/ux5-authoritative-cost-statement.md`）。服務代碼 RESEARCH_ACCESS 在兩個合成目錄含義不同，僅依可辨認的固定報價映射。生產方案、成本動因、關帳及費率均待核定。
- 三鏈測試收現 109200，未稅認列 104000。研究 300.01 重送後仍只分攤一次，再計 AI 150、資料 90、人工 300、履約 60。按最大餘數分配至分，三鏈貢獻 842.85、33985.71、68271.43，合計 103099.99。錯租戶、缺服務戶、錯期間、缺認列或衝突單據均不計貢獻。
- `mock_reconciliation` 是獨立的 2026 年 12 月固定資料，來源標記 MOCK。該例貢獻 4999.99，僅供核對演算法。
- `9b3712d → a4b72ba` 的來源別名、不同金額、期間外重播與缺收入四例由失敗轉通過。M10 在獨立上游 c32b03e 的七筆指派由零筆待處理修為七筆，整合後經 HTTP 再驗。整合點 `4aab0c6 → 4a5f4d2` 的退款缺核准、稽核空白與重試重算三例轉通過。
- `4a5f4d2 → 924de99` 補齊三鏈原本全空的收現歸屬。`34600ff` 補匹配訂閱，`07b1fce` 補決策簽章，`8a3bbec` 補到期分母，`a8e6942` 補簽章退款復原查核。`a8e6942 → d145788` 修正晚到回執污染歷史快照，並驗回應 schema 與稽核隔離。

## 重跑與驗收

```sh
python3 -m pytest -q qa/test_ux_v4_analytics.py --tb=short
LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -m pytest -q qa/test_ux_v4_{crm,service,finance,delivery,audit,recovery}.py --tb=short
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
npm run build --prefix apps/admin
```

## UX5-KPI-DEV-26 單一正式分析路徑與政策開關

在保留既有 `v4_published` 公開契約相容性（`api/openapi.yaml`、`qa/test_ux_v4_analytics.py`、`test_ux5_renewal_cohort_conflicts.py`、`test_ux5_improvement_handoff_http.py`）的前提下，本模組以版本化不可變 `AnalyticsPolicy`（`domain.py`）統一驅動單一分析、改善交接與缺口派工路徑：

- **預設（`DEFAULT_POLICY`）即啟用且相容 v4 契約**：`source`/`service`/`rule_version` 讀取前篩選（G5a–c）、指派群組退款前歷史快照重建（G7）、指派紀錄逐案商機連結（G9a）、未分組指標（`research_basis_completeness` → `M06`、`automatic_reconciliation_rate` → `M14`）改善交接（G10a–b）、已確認 `earned_reversal_amount` 自已認列收入扣除且不重複計算（G14）、獨立資料缺口派工 `POST /analytics/data-gaps/dispatch`（G4）與改善觀察期比較 `POST /analytics/improvements/compare`（G13a）。
- **擴充契約與可配置治理選項（`UX5_EXTENDED_POLICY`，待 steward 整合與治理核定）**：S05 續約 `minimum_sample` 適用範圍（G1）、授權客戶實績 `CustomerResultPort` 隔離模型池（G2）、獨立預測 `ForecastPort`（G3）、紀錄 `outcome` 與 `context`（G6a–c、G9b–c）、直接／共用成本分類與守恆（G8）、M13 品質指標（`complaint_rate`、`first_contact_resolution_rate`、`obligation_completion_rate`）、M13 年度回顧不可還原收件表示驗證來源 `AnnualReviewReceiptPort`（`annual_review_receipt_source`；同 `(tenant, event_id)` 的 `inbox` 與所有成功 `receive_annual_review_due` 冪等收據須嚴格符合 `[0-9a-f]{64}` 且摘要一致；未提供或回 `None` 時非標準表示維持 `unavailable`，僅既有收據可直接確證之標準表示走 `_obligation_digest_matches`；查詢拋錯或證據無效／跨租戶／逾期／超界時間則立即 fail-closed 絕不回退）與 M02 留存率治理閘門（`retention_rate`，預設未核定維持 `unavailable`）（G12a–d），以及 `policy_state`（僅當 `module_data`、政策核定且成本清冊具核定分攤政策時為 `approved`，`mock_reconciliation` 恆為 `TBD`）（G13b）。
- **契約增量提案**：集中於 [remaining-contracts.md](../../../../../database/proposals/ux-v5/analytics/remaining-contracts.md) 與 `remaining-contracts.patch`。正式外部來源與母卡 `UX5-KPI` 驗收狀態仍待上游模組、共享整合、Windows Edge 與治理核定完成。

PR #70 記錄候選 SHA 與執行結果。VM 僅做 in-process TestClient、合約和建置檢查。候選尚需 Antigravity 同 SHA 審查、hosted CI 及正常合併。合併後另以 merge SHA 重驗並填 operational_acceptance_sha、ux_v4_acceptance_report。Windows Edge、OPS 原驗收及真實外部供應端均不由本機測試替代。
