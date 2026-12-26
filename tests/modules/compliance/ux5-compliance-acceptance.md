# UX5-COMPLIANCE　原卡驗收對照

接回 [UX5-COMPLIANCE 工作包](../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md)。設計來源為 `440793a2:docs/ux-v5/` 的 UC-18、S18.1、S18.2 與 S18.3。對照基準是已合併的 UX4-COMPLIANCE 與 DEV-6 至 DEV-18。

**結論：UC-18-A、B、C 都能從正式產品入口用合成案件走完，DEV-17 列出的 G1 至 G11 都已處理。本卡還不能算完成**：1440×900 真實瀏覽器與兩程序 PostgreSQL 案例尚未驗，另有四項限制需要他卡或公司決定（見「仍缺」）。

## 差異表：子流程與例外

「原狀」是本卡開工時對 `origin/dev` 的判定，「現況」是本候選。測試名稱省去 `test_`：

- **S**：[test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)，A、B 與撤回案例各跑記憶體與 PostgreSQL
- **P**：[test_ux5_usage_policy_gap_fix.py](test_ux5_usage_policy_gap_fix.py)
- **U**：[compliance-usage.test.mjs](../../../apps/admin/tests/compliance-usage.test.mjs)，內建 App 接正式 API

| 案例 | 原狀 | 現況 | 本次補上 | 證據 |
| --- | --- | --- | --- | --- |
| A 步驟 1 提交版本與範圍 | 缺（G1、G2） | 已符合 | 逐項宣稱與來源、揭露、有效期。畫面缺有效期不能送審 | S `a_pool_result…`，U 第 4、6 例 |
| A 步驟 2 法遵比對 | 需修改（G1） | 已符合 | 缺來源的宣稱不能核准 | 同上 |
| A 步驟 3 修訂並看差異 | 需修改 | 已符合 | 版本比較標示變更項目與增刪文字 | U 第 4 例 |
| A 步驟 4 核准版本與範圍 | 需修改（G2） | 已符合 | 核准隨版本保存有效期與送件判斷 | S `an_expired_approval…`、`a_n01…` |
| A-E01 來源不足 | 需修改（G1） | 已符合 | 退回指明第幾項宣稱。pool 或模型績效改標客戶實績時擋下 | S `a_pool_result…`、`a_e01…` |
| A-E02 到期或通路改變 | 需修改（G2） | 已符合 | 到期後不能新增使用，舊核准不沿用 | S `an_expired_approval…`、`a_e02…` |
| B 步驟 1 回存使用與活動 | 缺（G3） | 已符合 | 講者、資格、場次、出席與同意聯絡分開保存 | S `an_event_keeps…` |
| B 步驟 2 核對內容與申報 | 需修改（G4、G11） | 已符合 | 比對通路實際內容，逐案記錄申報判斷與回執，由他人確認使用 | U 第 3、7 例，S `an_event_without…` |
| B 步驟 3 逐通路撤回 | 缺（G5） | 已符合 | 撤回核准後列出每個仍在線的位置，分列待撤、未知、已停止 | S `withdrawing_lists…`、`each_channel_answers…`，U 第 1 例 |
| B 步驟 4 歸集成本與同意 | 需修改（G3） | 部分 | 同意者去重後計算每人成本，出席不算商機。成本仍為人工登錄 | S `an_event_keeps…` |
| B-E01 通路擅改內容 | 需修改（G11） | 已符合 | 預設合成環境也能發現並保存偏離 | S `b_e01…`，U 第 2 例 |
| B-E02 回執或申報缺失 | 缺（G4、G6） | 部分 | 未知時查原要求，再由未參與者人工核驗。缺申報回執不能結案。轉事故只留紀錄 | S `each_channel_answers…`，U 第 1 例 |
| C 步驟 1 適用判斷與來源 | 缺（G7） | 已符合 | 記錄變更來源。不適用也留理由，且不影響現行版 | S `a_change_that_does_not_apply…` |
| C 步驟 2 各責任人填影響 | 需修改（G8） | 已符合 | 六類影響逐項判斷。責任職務只能準備自己的文件 | S `named_impacts…`、`a_responsible_role…` |
| C 步驟 3 核定版本與過渡 | 需修改（G9、G10） | 已符合 | 核定與生效分開，列出未齊前置與責任職務 | S `named_impacts…`，U 第 5 例 |
| C 步驟 4 查核後生效 | 需修改（G10） | 已符合 | 前置齊全且到生效日，才由未參與準備者標為生效 | P `an_approval_without…`，S `c_n01…` |
| C-E01 漏舊契約或在途案件 | 需修改（G9） | 已符合 | 已有生效版時，缺過渡規則不能核定 | S `c_e01…` |
| C-E02 前置未完成 | 需修改（G10） | 已符合 | 標「已核定待生效」，現行版繼續適用 | P、S `c_e02…`，U 第 5 例 |

## 差異表：畫面

| 畫面 | 專屬狀態 | 欄位與操作 |
| --- | --- | --- |
| S18.1 | 四項已符合：待審／核准、退修、到期／撤回、預覽失敗。內容未載入時只能退回 | 已符合。清單可依六種狀態篩選，只篩選本頁 |
| S18.2 | 四項已符合：相符、改文／錯標、撤回未知、零使用／讀取故障。讀取失敗不顯示為沒有使用 | 已符合。每個動作只在後端允許目前讀取者執行時出現 |
| S18.3 | 三項已符合：設計中／待核定、前置未完成、生效後更正 | 已符合。更正一律另立新版 |

載入、空清單、失敗、權限、版本衝突、處理中、未知、退回、恢復與終態沿用 UX5-FOUNDATION 的 `StatePanel` 與既有命令恢復機制。

申報類型、保存期限、有效期與公司核定一律顯示 `TBD`。有效期由申請人填寫，系統沒有預設值。

## 收尾時另外修正的缺陷

| 觸發情境 | 修正前 | 修正後 |
| --- | --- | --- |
| 活動、送件判斷、變更來源等成組欄位只填一半 | 該組被靜默丟掉，其餘照常送出並顯示成功。以 `a19099e5` 的產品碼執行 U 第 6 例可重現：講者資料遺失 | 不送出，指出缺哪一項，已填內容保留 |
| 活動現場的使用沒有場次與講者 | 仍可確認使用 | 409 `COMPLIANCE_ACTIVITY_EVIDENCE_MISSING`，畫面說明原因 |
| 未填有效期的草稿 | 畫面可以送審 | 不提供送審，說明須另立新版 |
| 退回時沒有指出具體問題 | 可以送出 | 至少一項具體問題才能送出 |

## 缺口的前後對照

[DEV-17 的重現程式](ux5-subflow-behavior.md#缺口重現程式)在 `a09d2b27`（法遵模組與契約和 `origin/dev@78ecd95b` 相同）是 10 例失敗、1 例通過，通過的是 DEV-18 已修的附件重複使用。

同一程式在候選是 6 例失敗、5 例通過。**這 6 例不代表缺口仍在**，而是程式本身不適用：

- G1、G2、G3、G6、G7 使用當時的示意欄位名稱，與正式契約不同。
- G9 引用的共用測試資料現在已預設帶過渡規則。

這 6 項改由上表的正式案例驗證：G1、G2、G3、G7 看 `a_pool_result…` 等條件案例，G6 看 `each_channel_answers…`，G9 看 `c_e01…`，都在 S。

## 仍缺

| 項目 | 現況與需要的條件 |
| --- | --- |
| 1440×900 真實瀏覽器 | **未驗**。本 VM 不得啟動瀏覽器測試。U 只設定視窗大小，不能證明版面，由 Windows 驗收環境補跑 |
| 兩程序 PostgreSQL 競爭 | **本機未通過**，超過 60 秒啟動上限，以同版 hosted CI 為準。詳見「本機結果」 |
| 轉 UC-21 事故 | 本案留下轉出紀錄並維持未結，`incident_ref` 為空。UX5-OPS 尚無對應的受理入口，需兩卡協調 |
| 活動成本來源 | 成本由行銷登錄，尚未連到 UC-15 支出 |
| 真實通路與申報 | 只有合成通路。接真實來源前，須先把讀取移出交易，見[持久化契約](../../../database/proposals/ux-v5/compliance/persistence-contract.md#接線前須處理) |
| 後端仍接受未申報有效期 | 為相容 v4 契約保留，畫面不提供送審，舊資料標示「未申報有效期」。是否改為後端必填待契約負責人決定 |

待法遵核定的事項見[使用比對契約](../../../database/proposals/ux-v5/compliance/usage-review-contract.md#6-待核定)。止用、核驗與制度準備的角色對應目前只用於合成環境。

## 驗收項目

| 驗收 | 證據 | 狀態 |
| --- | --- | --- |
| 差異表 | 本文 | 已附 |
| 子流程走通、例外可操作 | S、P、U | 合成環境通過，部分項目如上 |
| 畫面欄位、條件與操作 | U | JSDOM 通過，真實瀏覽器未驗 |
| 期限與層級不冒充法定值 | S `an_expired_approval…`，U 第 1、5 例 | 通過 |
| 每次使用有確切核准版本，異常可止用，同一適用版本 | S `a_n01…`、`b_n01…`、`c_n01…`、`withdrawing_lists…` | 通過 |
| 負向權限、結果未知與恢復 | U 第 1、2、5 例，S `stale_versions…` | 通過 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 合併後填寫 | 未到 |

## 重現命令

先啟用已安裝 `requirements-dev.txt` 的 Python 環境。Node 案例會讀 `apps/admin/dist`，**修改畫面後必須先建置**。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 api/build_contracts.py && git diff --exit-code -- api events mocks
python3 scripts/validate_contracts.py && python3 scripts/validate_docs.py && python3 scripts/validate_sql.py
npm run build --prefix apps/admin
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance
python3 -m pytest -q -rs -p no:cacheprovider qa
python3 -m pytest -q -rs -p no:cacheprovider tests/e2e/ux5_uat tests/e2e/ux4_uat
node --test --test-concurrency=2 apps/admin/tests/*.test.mjs tests/modules/compliance/ux5-*.test.mjs
```

## 本機結果

兩個實測版本都匯出到獨立目錄執行。`91f7a75b` 是 `8cf28a94` 併入 `origin/dev@2e94ae10`，法遵產品碼相同。最終候選再併入只改 people 的 `bbf3943e`，之後只改本文，沒有重跑下表。

| 檢查 | 版本 | 通過 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: |
| compliance Python 全套 | `8cf28a94` | 139 | 1 | 7 |
| qa 全套 | `8cf28a94` | 395 | 0 | 1 |
| 子流程、使用比對 HTTP、前置規則與相關 qa 共 7 檔 | `91f7a75b` | 118 | 0 | 0 |
| 管理端與 compliance Node | `91f7a75b` | 453 | 0 | 7 |

- 失敗的 1 例是 `two_processes_on_one_case…`，訊息為 `did not observe two blocked PostgreSQL backends`。用暫時副本只把等待上限由 60 秒放寬到 420 秒就通過（費時 200 秒），其餘斷言不變。因此判斷是本機負載造成啟動逾時，仍須以 hosted CI 為準。
- compliance 略過的 7 例都是限 hosted 的多連線 PostgreSQL 案例。Node 略過的 7 例需要 hosted Chrome。
- qa 略過的 1 例需要 git 歷史，已在工作樹補跑通過。
- `tests/e2e/ux5_uat` 只跑了 S18.3 與 CI 登錄檢查兩檔：90 例通過、1 例失敗。失敗原因是新增的 PostgreSQL 測試檔未登錄，併入已登錄的檔案後，該檢查已通過。其餘 UAT 由 hosted CI 執行。

候選完整 SHA 與同版 hosted CI 記在任務交接，避免補記結果時改變候選。
