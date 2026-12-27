# UX5-SERVICE　UC-14 差異表與驗收證據

對照基準為已合併的 UX4-SERVICE 與 UX5-SERVICE-DEV-8 至 DEV-21（`origin/dev` `15473b76`）。設計來源為 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/` 的 `UC_14`、`S14_1`、`S14_2`、`S14_3`。原有缺口 G1 至 G19 的重現見 [ux5-service-subflow-behavior.md](ux5-service-subflow-behavior.md)。

- 「基準」是修改前的狀態：已符合／需修改／缺。只補「需修改」與「缺」，已符合的功能沿用。
- 測試代號：**C** `test_ux5_case_continuity.py`、**B** `test_ux5_service_subflow_behavior.py`、**P** `test_ux5_persistence_recovery.py`、**Q** `qa/test_ux_v5_service.py`、**U** `apps/admin/tests/service-workspace.test.mjs`。
- 全部使用合成資料與替身通路，沒有連接外部系統。設計中的期限、金額與門檻未核定，一律視為 TBD。

## 子流程步驟

| 步驟 | 基準 | 本次處理 | 測試 |
| --- | --- | --- | --- |
| A-1 義務產生一次工作 | 年度回顧已符合，約定顧問會議缺上游義務 | 年度回顧沿用，會議待 M02 提供 | B `a_n01` |
| A-2 安排合格顧問與時段 | 缺（G2 無路由、無時段來源） | 履約日程、可約時段、安排與改期；同一顧問同時段不得重複約定 | C `schedule_shows…`、`annual_booking…`、`one_adviser…`；Q；U |
| A-3 進行約定服務 | 已符合 | 沿用 | B `a_n01` |
| A-4 確認對客摘要與實際投入 | 需修改 | 工時由通話或會議紀錄帶入，校正需理由並保留原值；事後只有原執行人可校正自己的紀錄，客服讀得到顧問的履約但不能校正 | C `time_comes_from…`、`only_the_performer…`、`the_service_desk_reads…`；U |
| A-5 更新義務完成與成本 | 需修改（G1 成本 404） | 成本路由與主管權限；校正後不重複計入 | C `time_comes_from…`；Q |
| B-1 收件並連會員契約 | 需修改（G8） | 提示可能同案，由客服確認後關聯；多次併案都歸到最早原案，不會循環；已確認併入的案件全部列出，只有同案建議限 20 筆 | C `second_report…`、`joining_a_case…`、`a_chain_of_reports…`、`every_confirmed_report…`；U |
| B-2 判斷專業需求與權益 | 需修改 | 可改分類；跨專業或申訴需重新指派合格承辦；未連契約時先說明服務邊界 | C `reclassifying…`、`changing_the_category…`；U |
| B-3 查看引用報告 | 需修改（G5、G6） | 顯示有效、撤回、更正、過期，並保留客戶當時版本 | C `correction_keeps…`、`withdrawn_research…` |
| B-4 準備適當回覆 | 需修改（G7、G17） | 指派顧問可引用正式研究撰寫；新建議送研究，發布前擋結案 | C `adviser_answers…`、`new_advice…`；U |
| B-5 交付後確認結果與成本 | 已符合 | 沿用 | B `b_n01` |
| C-1 辨識問題與原始物件 | 需修改（G19） | 連原交付、付款、契約，可補連原契約與原付款 | C `case_follows…`、`refund_blocks_only…`；U |
| C-2 查可見的實際狀態 | 需修改（G9、G14） | 同頁顯示契約、款項、退款、交付；讀不到與沒有分開 | C `contract_end…`；U |
| C-3 轉交權責子任務 | 需修改（G4） | 保存並顯示交接與改派理由，客服保留主責 | C `reasons_for…` |
| C-4 處理原筆結果 | 需修改（G12） | 付款查詢只等原付款，不再誤等退款 | C `payment_inquiry…`、`customer_refund…` |
| C-5 確認處置與子任務 | 需修改（G10） | 行政客服工時計入本案，不扣契約服務；記工時後才補連契約也照常計入 | C `administrative_work…`、`work_recorded_before…` |
| D-1 保存原陳述與請求 | 需修改（G9） | 原話唯讀顯示 | C `original_words…`；U |
| D-2 分級並指派獨立處理者 | 已符合 | 沿用；改為申訴時清除原承辦 | B `d_e02`；C `reclassifying…` |
| D-3 收集原契約、研究、交付證據 | 需修改（G5、G14、G19） | 見 B-3、C-1、C-2；受限事項只顯示中性狀態 | C `restricted_review…`；U |
| D-4 形成處置方案 | 已符合 | 沿用 | B `d_n01` |
| D-5 確認已執行處置 | 需修改（G11） | 讀 M14 原退款；確認後自動更新案件 | C `confirmed_refund…` |
| D-6 保留重開與改善關聯 | 需修改（G9） | 重開後仍可讀前次處置。改善案轉交未做，見「未完成」 | C `original_words…` |
| E-1 關聯活動、受眾與預算 | 缺（G15） | 活動須有正式研究、合格會員與預算 | C `attendance…`；Q；U |
| E-2 確認參加與權益 | 缺（G15） | 出席、缺席、意願各自登錄並留歷次紀錄 | C `attendance…`；U |
| E-3 使用正式研究服務 | 已符合 | 沿用 | B `e_n01` |
| E-4 確認成果及實際成本 | 需修改（G16） | 預算、暫估、實際分開 | C `estimate_budget…`；U |
| E-5 只轉有意願者 | 需修改（G15） | 未確認出席或未同意時不得建立後續聯絡案。S02 自動轉入屬 M10，見「未完成」 | C `attendance…` |
| E-6 比較成熟來源效益 | 不屬本模組（S12.3） | 提供漏斗連結 | — |

## 例外

| 案例 | 基準 | 本次處理 | 測試 |
| --- | --- | --- | --- |
| A-E01 未出席或改期 | 需修改 G2 | 原到期日不變，改期需原因，未回覆需送達回執 | B `a_e01`；U |
| A-E02 顧問資格失效 | 需修改 G2、G3、G4 | 日程標示失效；接手者可沿用原約定時段 | C `replacement_adviser…`；U |
| A-E03 產生新個別建議 | 需修改 G17 | 見 B-4 | C `new_advice…` |
| B-E01 研究撤回或過期 | 需修改 G5、G6 | 核准與送出都擋下；尚未交給通路的回覆一併取消 | C `withdrawn_research…` |
| B-E02 超出契約範圍 | 需修改 G13（DEV-21 已補稽核） | 補畫面說明 | B `b_e02`；U |
| B-E03 跨通路重複 | 需修改 G8、G9 | 只提示，不比對未確認身分的人 | C `second_report…`；U |
| C-E01 款項未知 | 需修改 G12 | 顯示待查，不標失敗，不要求再付 | C `payment_inquiry…`；U |
| C-E02 研究連結失效 | 需修改 G19 | 追蹤同一交付，保留受影響時間 | C `case_follows…` |
| C-E03 修復後再發 | 需修改 G9、G18 | 可讀前次結果。重開率屬 M14 分析，見「未完成」 | B `c_e03`；C `original_words…` |
| D-E01 證據缺漏或矛盾 | 需修改 G5 | 保留客戶收到的版本 | B `d_e01`；C `correction_keeps…` |
| D-E02 利益衝突 | 需修改 G4 | 改派理由可讀 | B `d_e02`；C `reasons_for…` |
| D-E03 退款未知但已終止 | 需修改 G11、G14 | 兩個狀態分開顯示；終止依本人對該契約的終止原件生效，原件不存在時不終止 | B `d_e03`；C `contract_end…`；U |
| E-E01 出席缺漏 | 缺 G15 | 未登錄一律為未知 | C `attendance…`；U |
| E-E02 沒有聯絡意願 | 需修改 G13、G15 | 活動照常完成，不建立後續案 | B `e_e02`；C `attendance…` |
| E-E03 費用未結 | 需修改 G1、G16 | 標為暫估，總額留空 | C `estimate_budget…`；U |

## 畫面狀態

| 畫面與狀態 | 基準 | 本次畫面 | 測試 |
| --- | --- | --- | --- |
| S14.1 正常待安排 | 缺 | 義務來源、原到期日、服務期限、可約時段 | U |
| S14.1 沒有到期工作 | 缺 | 只有來源完整時才顯示 | C `schedule_never…`；U |
| S14.1 客戶未回覆／拒絕 | 缺 | 待客戶視圖與歷程；拒絕在原案結案 | U；B `a_e01` |
| S14.1 容量超過 | 缺 | 顯示服務期限與處理方式，不能送出 | C `schedule_shows…`；U |
| S14.1 來源同步失敗 | 缺 | 標示不完整，不顯示零工作 | C `schedule_never…`；U |
| S14.2 處理中 | 需修改 | 原話、下一步、各原物件狀態；佇列、案件歷程與成本明細都用臺北時間 | U |
| S14.2 待其他部門 | 需修改 | 轉交對象、理由與主責 | U |
| S14.2 研究不適用／已撤回 | 缺 | 標明問題版本，不帶入新回覆 | C `withdrawn_research…`；U |
| S14.2 受限事項 | 需修改 | 一般服務頁歷程與交接佇列只顯示「專責處理中」，不含原因或轉交對象 | C `restricted_review…`；U |
| S14.2 對話載入失敗 | 已符合 | 沿用；脈絡缺漏時不提供操作 | U |
| S14.3 可結案 | 已符合 | 沿用 | `ux5-closure-evidence.test.mjs` |
| S14.3 仍待退款／技術結果 | 需修改 | 另加付款、研究、退回補正 | U |
| S14.3 工時異常 | 需修改 | 帶入來源、校正需理由、保留原值；校正表單逐筆依執行人提供 | C `time_comes_from…`、`only_the_performer…`；U |
| S14.3 客戶無回覆 | 已符合 | 沿用 | `test_ux5_closure_evidence.py` |
| S14.3 同問題重開 | 已符合 | 沿用；併入原案者回原案處理 | C `second_report…` |

## 完成結果

| 要求 | 查證方式 | 測試 |
| --- | --- | --- |
| 到期義務有完成、拒絕或改期結果 | 日程 `ended` 視圖與義務歷程 | B `a_n01`、`a_e01`；C `schedule_shows…` |
| 投入成本與後續需求可追溯 | 成本查詢逐筆列出工時、來源與校正；案件列出來源活動 | C `time_comes_from…`、`estimate_budget…` |
| 專業回答有研究依據 | 草稿、核准與送出引用同一發布版本 | C `adviser_answers…`、`new_advice…` |
| 行政問題以同一案件解決 | 同案讀回原話、交接、款項與交付 | C `original_words…`、`case_follows…` |
| 申訴公平、補救可查 | 獨立處理者、原退款確認後才能結案 | B `d_n01`、`d_e02`；C `confirmed_refund…` |
| 改善原因能回到制度 | **部分完成**：退回原因、重開原因與交接理由可查，尚未自動送入改善案 | C `progress_and_returned…` |
| 活動服務與銷售成效分開 | 履約成果與商機筆數分別核對 | B `e_n01`、`e_e02`；C `attendance…` |

## 未完成與限制

這些項目需要其他模組或環境，本卡沒有以替代做法宣稱完成。

| 項目 | 原因 | 需要 |
| --- | --- | --- |
| 1440×900 真實瀏覽器畫面 | 本 VM 不得啟動瀏覽器或伺服器，本機只有 jsdom 流程。Chrome 由 PR 的 `ux5-uat` 執行，見 [ux5-service-uat-evidence.md](ux5-service-uat-evidence.md) | Windows Edge 於合併後補跑 |
| G18 重開率、準時履約率 | 指標定義在 `analytics/domain.py`，不在本卡範圍 | UX5-KPI |
| D-6 重大缺失轉改善案 | M13 保留理由與稽核事件，未建立 M14 改善案 | Supervisor 另派 M13 → M14 接點，見下方 |
| 研究需求自動出現在研究佇列 | 目前記在服務案，由顧問在研究工作台處理；M07 沒有接收需求的契約 | UX5-RESEARCH |
| E-5 自動轉入 S02 來源 | S02 來源由 M10 擁有；本卡只控制可否建立後續聯絡案 | UX5-OPPORTUNITY |
| 約定顧問會議的到期義務 | M02 目前只提供年度回顧義務，M13 不從預約反推契約義務 | M02（UX5-SUBSCRIPTION）提供約定會議義務 |
| 舊的活動後聯絡入口仍接受來源證據 | 既有相容契約未填活動 ID 時，仍以同意與來源證據核對，不核對出席 | 契約負責人決定是否停用 |
| 顧問時段、會議長度 | 預設為合成時段，公司尚未核定。防重複只比對相同開始時間 | 排程來源 |
| `persistence.sql` 併入正式 migration | 仍為 proposal | 資料負責人 |

### D-6 改善案接點（待 Supervisor 登錄追蹤卡）

M13 原案歷程保留退回補正、重開與轉法遵理由（`returned`、`reopened`、`escalated` 的 `reason_code`）。受限轉交的原因僅留在受限紀錄，一般頁不揭露。可用原案與版本查核 `m13.return_service_case`、`m13.reopen_service_case`、`m13.escalate_service_case` 的稽核結果、執行人、時間及關聯編號。稽核結果與原案理由分開查核。

建議 M14 接收租戶、原案 ID 與版本、來源事件 ID（去重）、事件類別與時間、稽核關聯編號、重大缺失判定及分級、授權可見的原因分類與證據引用、責任單位及改善期限。受限證據只傳授權引用。由 M14 回傳改善案 ID、狀態及驗證結果供原案追蹤。此接點尚未實作，M13 不推定重大缺失，也不代建改善案。
