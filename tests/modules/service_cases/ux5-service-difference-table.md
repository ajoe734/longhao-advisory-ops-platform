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
| D-6 保留重開與改善關聯 | 需修改（G9） | 重開後仍可讀前次處置。DEV-22 已合入稽核端，宿主接線仍缺，見 B3 | C `original_words…` |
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
| 改善原因能回到制度 | 退回、重開與交接理由可查。重大性由內稽判定，轉介接線待整合 | C `progress_and_returned…` |
| 活動服務與銷售成效分開 | 履約成果與商機筆數分別核對 | B `e_n01`、`e_e02`；C `attendance…` |

## 未完成與限制

這些項目需要其他模組或環境，本卡沒有以替代做法宣稱完成。

| 項目 | 原因 | 需要 |
| --- | --- | --- |
| 1440×900 真實瀏覽器畫面 | 本 VM 不得啟動瀏覽器或伺服器，本機只有 jsdom 流程。Chrome 由 PR 的 `ux5-uat` 執行，見 [ux5-service-uat-evidence.md](ux5-service-uat-evidence.md) | Windows Edge 於合併後補跑 |
| G18 重開率、準時履約率 | 指標定義在 `analytics/domain.py`，不在本卡範圍 | UX5-KPI |
| D-6 重大缺失轉改善案 | DEV-22 的宿主接線仍在補丁內 | 見 B3 |
| 研究需求自動出現在研究佇列 | 目前記在服務案，由顧問在研究工作台處理；M07 沒有接收需求的契約 | UX5-RESEARCH |
| E-5 自動轉入 S02 來源 | S02 來源由 M10 擁有；本卡只控制可否建立後續聯絡案 | UX5-OPPORTUNITY |
| 約定顧問會議的到期義務 | M02 目前只提供年度回顧義務，M13 不從預約反推契約義務 | M02（UX5-SUBSCRIPTION）提供約定會議義務 |
| 顧問時段、會議長度 | 預設為合成時段，公司尚未核定。防重複只比對相同開始時間 | 排程來源 |
| `persistence.sql` 併入正式 migration | 仍為 proposal | 資料負責人 |

## #673 同步後盤點與退修對照

原候選 `5ed0c694eec6497be54cf2bb48094f27c3968a43` 合入 `562b9208c53ce31f21b87e36b9c8174ebcdab7f2` 得 `6bc0e652be08731df79c9a559e467f6385054bc6`。保留 Antigravity 舊簽核。上表的「基準」與 G1 至 G19 仍為歷史對照。以下覆核全部 27 步、15 例外及 15 種畫面狀態。已符合指服務模組的實作範圍，瀏覽器原件另驗。

| 流程 | 步驟所在畫面 | 同步後判斷 |
| --- | --- | --- |
| A | S14.1 第 1–2 步、S14.2 第 3 步、S14.3 第 4–5 步 | 年度回顧與 E01–03 已有實作。第 1 步需移除無義務的手動年度回顧選項，保留原案標籤。約定會議仍缺 B2 |
| B | S14.2 第 1–4 步、S14.3 第 5 步 | 同案辨識、版本判讀、發布前阻擋與 E01–03 沿用。第 4 步自動接收研究需求仍缺上游契約 |
| C | S14.2 第 1–4 步、S14.3 第 5 步 | 原案查詢、轉交與 E01–03 的處理已符合。第 5 步保留 F2。E03 跨案重開率見 G18 |
| D | S14.2 第 1–4 步、S14.3 第 5–6 步 | 分級、利益衝突、退款確認與 E01–03 沿用。第 6 步重開已符合，改善轉介缺正式掛載 |
| E | S14.1 第 1–2 步、S14.2 第 3 步、S14.3 第 4 步、S11.1 第 5 步、S12.3 第 6 步 | 第 1–4 步與 E03 沿用。第 5 步及 E01–02 需停用附件取代出席的路徑。S02 自動轉入與第 6 步效益由原模組提供，未在此證實 |

| 原退修與來源 | 本版核對與邊界 |
| --- | --- |
| #575 `20ad7a9e` F1、F2 | S14.3 五狀態沿用。逐筆 `allowed_actions` 控制本人校正，`CostEvidence.query` 與 `hasCostEvidence` 保留補連前的行政工時。S14.2 多階併案回最早原案。見上表 A-4、C-5、B-1 |
| `30d5f814` → `2aa55ba7` A1 | 保留 `ServiceFlow.evidence`、`SERVICE_PATHS`、工時 ID、逐筆版本、時區與寫入順序負例。見 `test_service.py` |
| `b1cfdcb7` → `a301d025` B1 | S14.1 五狀態沿用。S14.2 佇列與歷程採繁中對照，保留自由文字，受限轉交只顯示「專責處理中」。S14.3 沿用結案與重開間距。見 U、`service.mjs` 與 `receipt.py` |
| B2 | M02 UX5-SUBSCRIPTION 仍須提供約定會議的到期義務。預約不產生契約義務 |
| E-5 | `6bc0e652` 以有效同意及附件略過活動，POST 回 201。C 的 `test_source_asset_cannot_replace_verified_activity_attendance` 在該版退出 1。`f957c7f8` 起 `create_service_case` 拒絕缺活動的請求，核對當期同意及 `_follow_up_activity`。附件選填。既有呼叫者須傳 `activity_id`，缺出席回 409，拒絕稽核一次。未知結果仍以原鍵重送，確定拒絕才允許改值換鍵 |
| Analytics 原 422 | `2a3368bc` 已在同步版。以 `PYTHONPATH=apps/api/src:. python -m pytest -q tests/modules/analytics/test_ux5_remaining_product_gaps.py::test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering` 在 `6bc0e652` 實跑 1 過，退出 0。先前退出 130 不計 |

### B3 服務轉介與統計唯讀

`f566baa1` 包含內稽程式、測試與 [31 檔補丁](../../../project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch)。[DEV-22 接回清單](../audit/ux5-service-referral-integration.md) 列明全部路徑。主線 `audit/http.py:register` 需目錄有 `audit.service_referral_changed` 才呼叫 `connect_service_cases`。目前事件未登錄，M13 未掛載 `get_audit_referral_events`，Analytics 的 `M13_READ_ONLY_AUDIT_ACTIONS` 也尚未列入此操作。不可只接查詢而改變歷史統計。

須由 Supervisor 協調共用 API、事件、RBAC、fixtures、QA 目錄與 RESEARCH 的寫入順序，另由持有者接回 `apps/api/src/modules/analytics/module_facts.py`、`workers/tasks/finance_control/consumer.py`、`workers/tasks/service_referral_events.py`、`database/migrations/0011_audit_service_referral.sql`、兩個 audit 測試與 `.github/workflows/ci.yml`。本卡未修改上述路徑。補丁檢查及隔離測試不代表正式宿主已接通。

### 正式驗收

- `operational_acceptance_sha` 未登錄。新候選需重新獨審及完整 CI，合併後固定實際產品 SHA，收集 Chrome 與 Windows Edge 繁中 1440×900 全流程、拒絕、未知及恢復原件。
- `ux_v5_acceptance_report` 未登錄。依 [驗收探針](ux5-service-uat-evidence.md) 逐件核對原件、實跑數及未滿足條件後交獨審。舊核准與離線測試均不抵用。

### Claude2 獨審 f59b1d9b 後的 F1–F3

退修來源為 UX5-SERVICE 代次 `f8456b29ccf848078d69f8ba015e1b27`，原候選 `f59b1d9bbb0d41fc1d1f0a7dea8de3dd17972e03`。PR #673 的共同基點為 `562b9208c53ce31f21b87e36b9c8174ebcdab7f2`。本輪程式及測試版為 `5e0a4924beadf3d66fbf2427ea390a48ff768c20`。交審 SHA 另含本表，以原卡 handoff 為準。

| 觸發與定位 | 舊版重現與修改邊界 | 本輪證據 |
| --- | --- | --- |
| F1　E-5 會員出席且同意後無法受理 | U 的 follow-up 測試找不到按鈕。活動列只有客戶末六碼，受理表單要求三個 ID。由 `ServiceActivities.tsx::ActivityDetail` 在客服有受理權、活動未取消、出席、同意且有同意 ID 時開啟 `CaseIntake.tsx::IntakeForm`。現有未決請求優先，仍須人工送出 | U 核對三個 ID、未出席、缺同意、取消、主管無入口及失聯原鍵重送。離線 `service.mjs::serviceFlow` 分兩場測不同意及同意，後者 POST 201。由 `run.py::ServiceFlow.evidence` 與 `receipt.py::service_flow` 核對活動、客戶、同意、案件來源、畫面路由與銷售資料未變。原後端權益和有效同意檢核不變 |
| F2　S14.2 確定拒絕誤導重送 | U 的 16 項英文 detail 拒絕案例未顯示原因。`ServiceFulfillmentWorkbench.tsx::readable` 沿用 `useCommand.ts::refusal`，補十個原因，保留 412 與未決處理 | U 逐項核對拒絕與未列代碼。排程已核准回覆送出原研究 ID，收到 publication_not_usable 後重讀，撤回警示顯示問題版本。元件測試替代 HTTP 回應 |
| F3　S14.3 暫估及實際成本漏出分攤代碼 | U 的 CODE 檢查捕捉原代碼。`ServiceCostEvidence.tsx::CostSummary` 顯示加權最大餘數法，仍驗證原版本 | U 與 `ux5-cost-workbench.test.mjs` 分別核對暫估、實際明細。首輪整批 155 過 1 敗，舊測試要求顯示原代碼，已改查中文並排除原代碼 |

重現命令為 `node --test apps/admin/tests/service-workspace.test.mjs`。在原候選只加入 `11148b51` 的測試，28 過、18 敗，退出 1。修正後分別以 `--test-name-pattern` 選取 UC-14-E、S14.2 refusal、unsettled activity，2、16、1 項通過，退出 0。後續補實際回覆表單送出及 403、422 情境。離線收據須先提交工具檔，首次在未提交時拒絕 modified receipt.py，提交後單跑 `test_service_originals_and_browser_assertions` 通過。

| 回歸命令 | 結果與範圍 |
| --- | --- |
| `node --test --test-concurrency=2 apps/admin/tests/service-workspace.test.mjs tests/modules/service_cases/*.test.mjs` | 5e0a4924，156 過，0 略過，退出 0 |
| `cd apps/admin && node_modules/.bin/tsc -b` | 本輪產品碼 b287a147，退出 0 |
| `PYTHONPATH=apps/api/src:. python3 -m pytest -q tests/e2e/ux5_uat/{test_service,test_receipt,test_ci_integration}.py --tb=short` | 5e0a4924，307 過，退出 0，含上輪環境未能驗證的 checkout_and_pair。Starlette TestClient 棄用警告 1。合成來源、jsdom、記憶體儲存、空白圖片，不計正式瀏覽器驗收 |
| `PYTHONPATH=apps/api/src:. python3 -m pytest -q tests/modules/service_cases qa/test_ux_v{4,5}_service.py` | b287a147 起跑，390 過，退出 0，Starlette TestClient 棄用警告 1。本輪未改產品後端及 Python 模組測試 |
| `git diff --check f59b1d9b` | 退出 0 |

產品 API、事件、權限、資料表與 migration 無變更。僅離線驗收收據新增兩張流程圖、兩筆寫入與結果，舊收據不能代替本版。B2、B3 仍依上表協調。hosted PG 多連線、同版完整 CI、合併及兩項正式驗收仍待執行，未登錄 `operational_acceptance_sha` 或 `ux_v5_acceptance_report`。

### DEV-22 隔離接線回歸

首推 `a00881d03072407dbb3987ec405a130e73e1f2b3` 的 [快檢 52590570162](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52590570162) 僅 audit 組失敗。工作台第一行新增匯入，導致原補丁第一段無法套用。`git apply --check project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch` 在該版退出 1。最終程式版 `4048066a3ea719f0d44462e16edb1d3baab8b56b` 只將 refusal 匯入移到同目錄匯入群，補丁未改，重跑退出 0。

- `PYTHONPATH=apps/api/src:. python3 -m pytest -q -s tests/modules/audit/test_ux5_service_referral_integration.py::test_isolated_host` 退出 0。外層 1 過，隔離內層 45 過、1 略過（多連線 PostgreSQL 限授權 hosted runner）。仍須完成 B3 正式接線。
- 在 `apps/admin` 執行 `node_modules/.bin/tsc -b && node --test tests/service-workspace.test.mjs`，退出 0，46 過。上表整批結果保留原執行版。候選另含本段證據。

### 2026-12-30｜PR #673 完整 CI 退修

[52633699864](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52633699864) 的候選 `fa685e569592d3e55601ef3fdb5d62a2d2153764` 在 QA 629/630、Node 3799/3800。兩個失敗都能單獨重現。本輪不改服務產品、API、事件、權限或 migration。

| 觸發情境／驗收 | 依據與修正 | 重現與驗證 | 限制 |
| --- | --- | --- | --- |
| UX5 UAT 缺 Profile 的釐清未送達 | `shell/runtime.ts:idempotencyKey` 的隨機原鍵在 `MatchingScreen.tsx` 未知結果中可見。鍵含 412 即令全頁字串條件提前成立。採用 MATCH `2d2a135098cd1834721aa55affbaef97d6774f4f` 同一測試檔，兩處改等明確衝突警示及可操作的重新整理。 | 舊版在首次請求前令 jsdom 的 crypto.randomUUID 回傳 412 前綴，按重新整理報 undefined.click，exit 1。修正版 `a01be16ee5e0656f26c96c2618764051b6de3d2a` 同探針 21 過，下列固定前綴 21 過、一般鍵含服務組 177 過，均 exit 0、0 略過。 | Node 22.23.5、1440×900 jsdom、合成 HTTP。未執行瀏覽器。 |
| contracts-and-documentation 跨年分派 | M10 `source_policy.py:cohort_month` 依臺北分派月份分組。12/30 加兩日，規則一分母分成 6 與 1。沿用 [#735](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/735) 固定來源時鐘及同月、跨年的不同預期。 | 下列 pytest 在舊版 1 敗，exit 1。以 `git show 1c1062628e90481906e0248a60de25ba026bc3fa:qa/test_ux_v4_crm.py` 的暫存副本對 a01be16e 跑同節點，2 過，exit 0，Starlette TestClient 棄用警告 1。 | Python 3.12，合成來源。 |
| operational_acceptance_sha、ux_v5_acceptance_report | UC-14-A 至 E、S14.1 至 S14.3 與 B2、B3 限制沿用上表。 | 本輪未核發。 | 新候選仍需獨審、完整 CI、合併及授權環境驗收。 |

```sh
node --import="data:text/javascript,import c from 'node:crypto';let n=0;c.randomUUID=()=>'41200000-0000-4000-8000-'+String(++n).padStart(12,'0')" --test apps/admin/tests/matching-context.test.mjs
node --test --test-concurrency=2 apps/admin/tests/{matching-context,service-workspace}.test.mjs tests/modules/service_cases/*.test.mjs
PYTHONPATH=apps/api/src:. python3 -m pytest -q qa/test_ux_v4_crm.py::test_rule_simulation_independent_approval_and_historic_cohorts --tb=short
```

正式同步後，`c54437d3867a7609b7c056c585e1520f1bc3d776` 已合入 dev `b989815019f4606d9bb993c9b1b41913a5886f5d`（#735）。上列 pytest 直接執行兩個分組案例，2 過、0 略過、1 個相同棄用警告，exit 0。`git diff --check origin/dev...HEAD` 與 `git apply --check project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch` 均 exit 0。最終 SHA 見 #673 同版快檢與交接。
