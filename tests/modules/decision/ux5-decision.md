# UX5-DECISION　決策收件、來源衝突與修復：差異表與驗收證據

設計依據為 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/` 的 UC_05、S05_1、S05_2 與 States。比較基準是 UX4-DECISION 與已合併的 UX5-DECISION-DEV 系列。本文的「修改前」指 `origin/dev@42e0dc43`。F1、F2 兩項是 PR #563 合併後由審查者裁定重開的缺口，「修改前」指合併版 `48759776`。F3 是 PR #580 合併後裁定重開的缺陷，見[期限格式的重現與修正](#f3-的重現與修正)。

DEV-10 的 [八案驗證](ux5-subflow-behavior.md)列出 G1 至 G11 共十一項缺口，DEV-11 修正了 [G6](ux5-recorded-gap-fix.md)。本卡處理其餘十項。沒有重寫已合格的收件、去重、簽章、冪等、儲存或命令防重。

測試檔縮寫：**V5** 是 [qa/test_ux_v5_decision.py](../../../qa/test_ux_v5_decision.py)，**SUB** 是 [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)，**SCR** 是 [ux5-source-repair-screen.test.mjs](ux5-source-repair-screen.test.mjs)，**REC** 是 [ux5-source-recovery.test.mjs](ux5-source-recovery.test.mjs)，**PG** 是 [test_ux5_postgres_recovery.py](test_ux5_postgres_recovery.py)，**1440** 是 [decision-layout.test.mjs](../../../apps/admin/tests/decision-layout.test.mjs)。

## 子流程差異

| 流程與步驟 | 修改前 | 本卡處理 | 證據 |
| --- | --- | --- | --- |
| A-1 接收並比對事件：驗證來源、法人、時點與欄位後去重 | 需修改（F1）。去重已符合，但首次收件的欄位或時點不合格時只回 422，不留紀錄 | 去重未改。首次收件的內容不合格時留隔離列與稽核，狀態碼與錯誤碼不變。界線見[首次收件的隔離](#首次收件的隔離) | SUB `a_n01`；V5 `refused_content_is_kept`（九例）、`member_content_refused` |
| A 流程圖「來源與欄位可核驗？」答否，隔離來源缺項，修正並重驗 | 需修改（F1、F2）。更正後重送可建案，但先前的隔離列一直停在待查 | 清單列出原因、異常分類與須更正的項目。同事件成功建案時解除它的全部隔離列，原因與收件時間保留 | V5 `a_corrected_company_or_member`、`one_corrected_event_resolves`、`a_receipt_names_what`；PG `refused_content_is_kept`；SCR 第 14 例；1440 |
| A-2 看得出未分派件、負責人與期限 | 缺（G10） | 清單新增負責人、分析師、期限與下一步。受阻的案件排最前，結案的排最後 | V5 `the_queue_names_the_owner`、`stopped_work_leads_the_queue`；SCR 第 1 例 |
| A-3 看方向、假設、風險與來源時點 | 缺（G8） | 候選報告帶出簽署證據所載的方向、假設、風險與適用時間 | V5 `a_usable_report_shows_what_it_supports` |
| A-4 延續同一研究工作 | 已符合 | 未改 | SUB `a_n01` |
| A-E01 來源未上架或投資公司不符 | 需修改（G5） | 模型來源被拒也留下隔離回執與稽核，並寫明由誰修正。修正後以原事件進案，只建一案 | SUB `a_e01`（三例）；SCR 第 3 例 |
| B-1 相同內容只新增回執 | 需修改（G11） | 每次重送的回執保有自己的時間，可在來源現況查得。案件版本與研究不變 | V5 `each_resend_adds_a_receipt` |
| B-2 不同內容隔離，不覆蓋原稿 | 已符合 | 未改 | SUB `b_n01` |
| B-3 查詢原事件 | 缺（G4） | 新增 `query_source`，只查詢並記錄，不處置衝突 | V5 `the_original_event_can_be_queried`；SCR 第 8 例 |
| B-4 採用經核驗版本 | 缺（G3） | 新增 `adopt_version`。只有來源確認、且不早於目前版本者可採用。被取代的版本完整保留 | V5 `a_confirmed_version_is_adopted`、`only_a_version_the_source_confirms`；PG `an_adopted_version`；SCR 第 6 例 |
| B-E01 查詢結果未知 | 已符合；已對客影響缺（G2） | 維持阻擋，顯示查詢時間並可續查。已對客影響另列 | V5 同 B-3；SUB `b_e01`；SCR 第 8、10 例 |
| C-1 顯示缺少哪份資料 | 已符合（DEV-11） | 另提供逐件附件狀態，缺件與查詢未完成分開 | V5 `the_status_view_tells_missing_from_unknown` |
| C-2 要求補齊具體項目 | 缺（G7） | 要求可逐項列出欄位、資料期、引用與回覆時間。畫面強制填寫項目與時間。回覆時間原本每次都被契約拒絕（F3），已修正 | V5 `missing_items_are_named`；SCR 第 5、15、16、18 例 |
| C-3 新資料新增版本，不回填時點 | 已符合 | 採版後，原時點仍留在被取代的版本 | V5 同上 |
| C-4 重驗後回研究，或不採用 | 不採用缺 | 新增 `decline`，終態不可重開，只能由新事件再開始 | V5 `a_declined_case_has_a_clear_end` |
| C-E01 撤銷且曾對客 | 需修改（G1）、缺（G2） | 來源通知由背景工作自動入案。撤銷後不能再寫稿、凍結、簽署或發布。列出發布件與受眾並連到發布詳情 | V5 `a_withdrawn_source_stops`、`a_withdrawal_after_publication`、`a_source_notice_closes`；SUB `c_e01`；SCR 第 11 例 |
| D-1 列可用報告及適用時間 | 缺（G8） | 同 A-3，並列出不適用者的狀態 | V5 `a_usable_report`、`an_excluded_report` |
| D-2、D-3 逐項比對後引用或補研 | 已符合 | 引用時一併留存支持範圍 | V5 `a_usable_report` |
| D-4 既有簽署不涵蓋新決策 | 已符合 | 畫面明示引用不等於簽署 | SUB `d_n01`；SCR 第 12 例 |
| D-E01 方向相反或假設過期 | 缺（G9） | 列出被排除的報告與原因，直接指定引用時也回具體原因。原報告閱讀資格不變 | V5 `an_excluded_report`；SUB `d_e01` |

## 畫面狀態差異

| 畫面 | 狀態 | 修改前 | 本卡處理 | 證據 |
| --- | --- | --- | --- | --- |
| S05.1 | 可檢視 | 需修改，缺負責人、期限、下一步 | 七欄清單與案件摘要列 | SCR 第 1 例；1440 |
| S05.1 | 來源衝突 | 需修改，用語為「異 hash 隔離」 | 顯示「來源衝突」與處置人 | SCR 第 1、13 例 |
| S05.1 | 沒有待辦／收件失敗 | 需修改，兩者只有文字差異 | 掛共用狀態元件。失敗時保留舊資料並標時點，遇拒絕存取則清除 | SCR 第 2 例 |
| S05.1 | 事件已更新 | 已符合；離開畫面會遺失草稿 | 草稿、篩選與捲動位置跨畫面保留，並比較版本 | SCR 第 4 例；REC |
| S05.2 | 待來源補齊 | 缺 | 共用「退回補正」狀態，列缺項與要求時間，不提供代填 | SCR 第 5 例 |
| S05.2 | 原事件查無 | 需修改 | 與逾時分開，提示不可自行建立來源事件 | SCR 第 6 例 |
| S05.2 | 衝突解決 | 需修改，只能維持原版 | 顯示採用版本、決定人、理由與被取代的版本 | SCR 第 6 例 |
| S05.2 | 來源撤銷 | 需修改，沒有對客影響 | 終態列影響與發布件。查不到時明示尚未查明 | SCR 第 11 例 |

採版與不採用都屬不可逆處置，送出前會先列影響對象、版本、生效時間與後果。取消則不送出（SCR 第 6 例）。

## 欄位清單核對

依 `S05_1.txt`、`S05_2.txt` 的欄位與操作列逐項核對。「部分」與「缺」都寫明理由與後續歸屬。

### S05.1

| 設計欄位／操作 | 現況 | 所在位置與說明 |
| --- | --- | --- |
| 頁首：物件、狀態、負責人、下一步、期限、資料時點 | 已符合 | 案件摘要列 |
| 待處理事件列表：時點、來源類型、標的、狀態 | 已符合 | 七欄清單。可依事件類型與關鍵字篩選，狀態只用於排序，沒有狀態篩選 |
| 事件編號／來源版本 | 已符合 | 清單第一欄與詳情。同內容重送只加回執 |
| 來源類型／Pool 法人 | 已符合 | 清單列類型與投資公司，詳情另列 Pool 或會員歸屬 |
| 標的、方向、前後配置 | 已符合 | 清單與權重差異表，全部唯讀 |
| 決策／來源資料／交易／收件時間 | 已符合 | 清單列資料、決策與收件時間，詳情另列模型成交。會員案件不顯示模型成交 |
| 合理分析依據／來源引用 | 部分 | 顯示決策理由、來源附件及逐件可讀狀態。來源事件契約沒有「關鍵假設」欄，系統無法自動標缺，由分析師在補充要求指明。來源契約是否增欄待核定，歸來源整合與研究主管 |
| 關聯研究及適用時點 | 已符合 | 清單列關聯連結，詳情列版本、方向、假設與適用時間 |
| 負責分析師與處理期限 | 部分 | 顯示負責人與研究主管核定的期限。指派只檢核資格與投組授權，**沒有檢核工作量**。工作量上限與自動分派規則尚未核定，核定後另案處理 |
| 附件角色與對外範圍 | 部分 | 顯示內部來源與共用正式研究的件數，並註明來源附件僅供內部取證。**缺「本人私密補充」件數**，因為平台目前沒有這種資料，須先在研究與簽署流程建立。歸 UX5-RESEARCH（S06.2、S07.1），交付範圍歸 UX5-DELIVERY（S08.1） |
| 本案上下文：來源法人或會員、版本及接收歷程 | 已符合 | 來源與時點、收件回執、處理紀錄 |
| 接手並檢視研究 | 已符合 | 接手時重驗來源與附件，已有負責人時同事不可接手 |
| 要求來源補齊 | 已符合 | 接手後可用，須逐項指明缺項 |
| 查看原案 | 已符合 | 重送不建新案，回執與被取代的版本都在同一案 |

### S05.2

| 設計欄位／操作 | 現況 | 所在位置與說明 |
| --- | --- | --- |
| 異常分類 | 退修時補上，原為缺 | 規則見下方。V5 `each_conflict_is_classified`、`the_time_order_class`、`the_holder_classifies`、`a_source_refused_before_any_case`；PG `an_adopted_version`；SCR 第 3、7 例；1440 |
| 原／新來源摘要與時間 | 已符合 | 版本對照區並列兩份摘要、差異欄位與時間 |
| 要求補充項目 | 已符合 | 須選欄位，可填資料期、引用與說明 |
| 原事件查詢結果 | 已符合 | 核驗結果、查詢時間與權威摘要。逾時列為待查 |
| 已簽研究／交付影響 | 已符合 | 來源現況區列已簽、未簽與已對客件數，並連到發布件。不會自動建立 UC-08 更正案 |
| 處置決定及理由 | 已符合 | 採新版、維持原版或不採用，理由必填 |
| 本案上下文：來源查詢結果、是否已衍生對客件 | 已符合 | 來源現況區 |
| 本案上下文：關聯事故 | 缺 | 平台沒有整合事故資料，也沒有事故與決策事件的關聯。歸 UX5-OPS（UC-21，S21.2、S21.3），建立事故後再由本頁引用 |
| 查詢原事件 | 已符合 | 查詢進行中不能重送 |
| 接受經核驗新版 | 已符合 | 只有來源確認且不較舊的版本可選 |
| 維持隔離 | 已符合 | 沒有獨立按鈕。未處置即維持隔離，續查與補充分類都不會解除。「維持原版」是另一種處置，會結束該筆衝突 |

異常分類的規則：

- **系統分類**由收件內容與核驗結果產生。每筆重送版本各自分類，可同時有多類：
  - 摘要不同為「同編號異內容」。
  - 時點順序不合為「時間倒置」。
  - 投資公司、會員或 Agent 不符為「法人或來源身分不符」。
  - 理由空白、附件無法核對或已要求補件為「缺欄或缺件」。
- 過期、撤銷與查詢未知不屬設計的四類。畫面顯示「未歸類」，原因留在阻擋與處理紀錄。
- **承辦補充**須選分類並寫理由，記錄人與時間，並寫入稽核。只能新增，不能改掉系統分類，也不能移除。「同編號異內容」由系統比對摘要判定，不開放人工選擇。
- 補充分類不處置衝突、不修改原始內容，也不改變下一步。
- 衝突待處置時由研究主管補充，因為已合併的案例（`qa/test_ux_v4_decision.py`）規定此時分析師沒有可用操作。待補證據、已退回來源與來源待查的案件，由案件負責人或研究主管補充。
- 建案前被拒的來源，隔離回執也顯示系統分類。因為還沒有案件，不能補充。
- 首次收件的內容不合格時，隔離列同樣帶系統分類。方向或持倉矛盾不屬設計的四類，顯示「未歸類」。

### 首次收件的隔離

以下都指尚未建案的事件。「留列」是指新增一筆隔離列與一筆稽核，不建案、不產生事件、不推播。同一內容以相同原因再送不會新增。

| 收件情形 | 回應 | 是否留列 | 異常分類 | 須更正或補上的項目 |
| --- | --- | --- | --- | --- |
| 理由空白 | 422 `DECISION_RATIONALE_REQUIRED` | 留 | 缺欄或缺件 | 決策理由 |
| 附件重複或無法核對 | 422 `DECISION_EVIDENCE_INVALID` | 留 | 缺欄或缺件 | 來源附件 |
| 時點順序不合或在未來 | 422 `DECISION_TIME_ORDER` | 留 | 時間倒置 | 事件所載的各個時點 |
| 方向與持倉變化不符 | 422 `DECISION_DIRECTION_MISMATCH` | 留 | 未歸類 | 決策方向、變動前後持倉 |
| 持倉重複或權重超出範圍 | 422 `DECISION_HOLDINGS_INVALID` | 留 | 未歸類 | 變動前後持倉 |
| 只缺必填內容（欄位不存在、為 null、空字串或空陣列），且可識別 | 422 `DECISION_SCHEMA_INVALID` | 留 | 缺欄或缺件 | 逐項列出缺少的欄位 |
| 來源未上架、投資公司或會員歸屬不符 | 403 或 409，未改 | 留（既有） | 依原因 | 不列，由權責人修正歸屬 |
| 缺欄但無法識別，或另有格式錯誤、未定義欄位 | 422 `DECISION_SCHEMA_INVALID` | 不留 | | |
| 簽章無效 | 401 | 不留 | | |
| 摘要與內容不符 | 422 `DECISION_HASH_MISMATCH` | 不留 | | |
| 來源查詢沒有回覆 | 503 | 不留 | | |

- **可識別**指事件編號（標準小寫 UUID）、事件版本、來源類型都在，且摘要與收到的內容相符。缺少任一項時，平台無法確認這是哪個事件，只能退回。
- 缺欄的收件尚未查核投資公司與會員歸屬。補齊後重送才會查核，屆時若歸屬不符會另留一列。
- 同一內容後來因不同原因被拒，沿用原列並換成目前的原因，另寫一筆稽核。收件時間不變。
- 內容不合格的收件不占用冪等鍵，來源可用原鍵送出更正內容。歸屬不符的收件仍占用原鍵，更正內容須換新鍵，這是既有行為。
- 已建案的事件若重送缺欄內容，仍以 422 退回，不留列，原案不受影響。
- 隔離列只有研究主管看得到，平台不提供代填。

## 完成條件對應

| 條件 | 證據 |
| --- | --- |
| 事件與研究工作唯一連結，責任人明確 | SUB `a_n01`；V5 `the_queue_names_the_owner` |
| 相同事件不重複研究、不重複推播 | SUB `b_n01`；V5 `each_resend_adds_a_receipt`，逐項比對十種資料筆數 |
| 內容衝突有核驗結論 | V5 `a_confirmed_version_is_adopted`、`the_original_event_can_be_queried` |
| 只把目前仍可支持的決策送覆核 | V5 `a_withdrawn_source_stops`。依舊版完成覆核的草稿，採版後設定發布範圍會被拒（409 `decision_version_changed`） |
| 過期和撤銷均有清楚終態 | V5 `a_source_notice_closes`（過期、撤銷各一例） |
| 可共用者一次形成研究，多名會員引用 | SUB `d_n01`；[test_ux5_shared_research_support.py](test_ux5_shared_research_support.py) |
| 不能把同標的當足夠依據 | V5 `an_excluded_report`；SUB `d_e01` |
| 時效由研究主管核定 | V5 `the_queue_names_the_owner`。系統不推算期限，未核定時顯示「待核定」 |

## 限制與待核定

- **時效規則**（BIZ-RES-01）仍待核定，自動分派規則也是。本卡只記錄研究主管對個案的核定。
- **採版權限**：設計寫「授權分析師」。本卡沿用既有衝突處置規則，由研究主管執行。「維運」查詢原事件的角色也未核定，目前由案件負責的分析師或研究主管操作。
- **送簽後才發生的來源衝突，維持原版也不會補發**。報告已送簽、供應商尚未回呼時若來源發生衝突，回呼完成後報告為 `signed`，但不建立發布件。之後研究主管「維持原版」也不會補建，再跑背景工作仍為 0 件，沒有衝突的對照組為 1 件（審查者於 `ef773162` 以探針重現，本卡未另寫案例）。
  - 原因：[audience.py](../../../apps/api/src/modules/publication/audience.py) 遇未處置衝突即不解析受眾。這是既有行為，本卡未改該檔。本卡在 `synthetic_projections.py` 新增的 `lost()` 檢查也把待處置衝突當成已失效，後續修正時兩處都要處理。
  - 後續：UC-07（UX5-RESEARCH）在簽署結果顯示「已簽但未發布」與原因，UC-08（UX5-DELIVERY）在衝突解除後重新解析受眾並補建發布件。
- **補件要求**：API 仍接受沒有項目的舊格式，因為已合併的 v4 案例與 Windows 驗收腳本使用它。畫面不允許這樣送出。這一點只部分滿足 G7。
- **會員案件交研究後不能換版**，因為會員研究包綁定原摘要。此時只能維持原版，或不採用並由來源建立新事件。
- 來源權威、會員歸屬與證據都是合成替身。真實 Pantheon 查詢與撤銷通知尚未接線，正式部署也還沒有排程來源通知工作。
- 本機依規定不能開瀏覽器，1440 版面案例在本機列為略過，由 hosted CI 以 Chrome 執行。Windows 驗收環境的真實瀏覽器驗收待合併後補跑。

## F1、F2 的重現與修正

審查者 Claude2 於 2026-12-25 裁定重開，兩項都屬驗收條件 2 的缺口。產品程式的修改都在 `a410792fd07da36deddbf368a9a91d968332f370`，其後更正文件、把 SCR 的新案例移到檔尾，並合併 `dev@e50bd7db`（`api/openapi.yaml` 的衝突由產生器重建）。

候選 SHA、本機與 hosted 的執行結果記在本次 PR 的驗收紀錄，因為寫回本文會改變候選 SHA。

| 項目 | 修改位置 | 舊版（`48759776` 套用新案例） | 修正版應有結果與案例 | 未驗與限制 |
| --- | --- | --- | --- | --- |
| F1 首次收件被拒不留紀錄 | `service.py` 的 `CONTENT_REFUSALS`、`_quarantine`、`keep_incomplete`；`http.py` 的 `_absent_fields`；`build_contracts.py` 的 `DECISION_QUARANTINE_REASON`、`DECISION_CORRECTION_FIELD`；`DecisionInbox.tsx`、`view.ts` | 九種內容各新增 0 筆，九例全部失敗。會員來源、他租戶讀取與原因更換三例也失敗。SCR 第 14 例失敗 | 各留一列與一筆稽核，不建案、不推播，同內容再送不增列。以原冪等鍵更正後建一案。V5 `refused_content_is_kept`（九例）、`member_content_refused`、`another_tenant_cannot_read`、`a_receipt_names_what`；SCR 第 14 例；1440 | 無法識別的收件仍不留列，界線見上表 |
| F2 更正後重送，隔離列不解除 | `service.py` 的 `ingest`：建案時解除同租戶同事件的全部未解除列 | 投資公司、會員歸屬及多列解除三例失敗，PostgreSQL 一例失敗 | 舊列解除，計數歸零，其他事件與其他租戶的列不變。V5 `a_corrected_company_or_member`（兩例）、`one_corrected_event_resolves`；PG `refused_content_is_kept` | 修正前已建案而仍卡住的舊列，要等來源再送一次該事件才會解除。平台目前只有合成資料，沒有另做回填 |

舊版共 16 個 pytest 案例與 1 個 SCR 案例失敗。維持原狀的界線案例（無法識別、簽章無效、摘要不符、來源查詢未知、已建案重送）在舊版與修正版都應通過。

`qa/test_ux_v4_decision.py` 沒有修改。

有一個既有案例因裁定而改變預期：DEV-11 的 [test_ux5_recorded_gap_fix.py](test_ux5_recorded_gap_fix.py)，`test_g6_intake_duplicate_mismatched_hash_and_duplicate_resend`。它原本要求附件重複或摘要不符的首次收件不增加任何資料，與 F1 第 1 點相反。兩處改為各增加一筆隔離列與一筆稽核，狀態碼、錯誤碼、錯誤內容與其他筆數的檢查都沒有動。

重現命令：

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
python -m pytest -q qa/test_ux_v4_decision.py qa/test_ux_v5_decision.py tests/modules/decision tests/modules/pantheon_intake
node --test tests/modules/decision/ux5-*.test.mjs
npm run build --prefix apps/admin && node --test apps/admin/tests/decision-layout.test.mjs   # 需要 Chrome
```

合併後須在新的 merge SHA 重跑驗收，S05.1、S05.2 的 Windows 真實瀏覽器驗收也以該 SHA 執行。

## F3 的重現與修正

審查者 Claude2 裁定重開：合併版 `5c92bb0d` 的畫面送不出「要求來源補齊」與「核定本案處理期限」。畫面送 `+08:00`，契約 `DecisionInboxAction.due_at` 只收 `Z`，每次都是 422。先前的 DOM 案例模擬 API，還把錯誤格式寫成預期值，所以沒有抓到。

產品修改只在 `DecisionDetails.tsx`，契約與 API 都沒有改：

- `dueTime` 以固定的 `+08:00` 把台北時間換成 UTC `Z`，不依瀏覽器時區。空值、無效日期與不存在的日子（例如 2 月 30 日）得到空字串，不拋錯，送出鈕停用。
- `dueInput` 是反向換算。還原未完成操作時用它，期限欄仍顯示原本的台北時間。

第 15 例的內容由畫面實際送出，再由 [ux5_screen_commands.py](ux5_screen_commands.py) 交給 `api/openapi.yaml` 的 `DecisionInboxAction` 與組裝後的正式路由，不是比對字串。該例另送一筆 `+08:00` 對照，確認契約仍會拒絕。

| 必要回歸 | SCR 案例 | 舊版（`5c92bb0d` 的畫面，套用新案例） | 修正版 |
| --- | --- | --- | --- |
| 兩個操作送出的內容通過正式契約 | 第 15 例 | 失敗：契約指出 `due_at`，路由回 422 `DECISION_SCHEMA_INVALID` | 通過：兩個操作都是 200，存下的期限等於所填的台北時間 |
| 預期值改為代表 `2099-01-01T01:00:00Z` 的 UTC 值 | 第 5 例 | 失敗：送出 `2099-01-01T09:00:00+08:00` | 通過 |
| 結果未知後返回案件，顯示原台北時間，重送相同 | 第 16、17 例 | 通過（舊格式直接截取剛好正確） | 通過 |
| 非台北時區結果不變 | 第 15 例（台北、UTC、紐約），第 16、17 例（紐約） | 第 15 例失敗，原因同上 | 通過。所填時間落在紐約日光節約跳過的時段 |
| 空值與無效日期不拋錯，也不可送出 | 第 18 例 | 失敗：2 月 30 日可以送出 | 通過 |

第 16、17 例在舊版就會通過，因此另以兩種不完整的修法確認新案例有鑑別力：只改送出、不改還原時，第 16、17 例失敗，期限欄顯示 `01:00`；改用瀏覽器時區換算時，第 15 至 17 例失敗。

未驗：Windows Edge 的真實瀏覽器驗收與來源撤銷，由 UX5-DECISION-DEV-12 在新的合併版重跑。候選 SHA 的本機與 hosted 結果記在本次 PR。

重現命令：

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1   # python3 須為已安裝專案套件的環境
node --test tests/modules/decision/ux5-source-repair-screen.test.mjs
```

## PR #563 的執行結果

本節是 F1、F2 修正前的紀錄，不能當作目前版本的驗收結果。

產品程式最後一次變更在 `1317fcbf1db0adfb8fef0f8b67046c36f9516bd5`，其後只更正本文。候選 SHA 以 PR #563 的 head 與 handoff 紀錄為準。

下列 hosted 結果都來自 [run 51708902191](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51708902191)，六個 job 全部通過。該 run 由 PR 觸發，契約與模組 job 取出的是 `1317fcbf` 併入 `dev@15473b76` 的合併版 `67cd03e1`。

| 檢查 | 結果 |
| --- | --- |
| `ux5-uat`，含 Chrome 1440×900 與 1280×800 | Node／DOM 3433 通過、0 失敗、0 略過。S05.1、S05.2 與查詢未知三個畫面都沒有橫向溢出 |
| `database-runtime-and-isolation`，PostgreSQL 16 | 56 檔 1487 案，0 失敗、0 略過。其中決策模組 68 案 |
| `contracts-and-documentation` 的 `qa` 全套，含 V5 的 26 案 | 329 通過 |
| 同一 job 的全部模組套件 | 0 失敗。其中決策模組 168 通過 |
| 三個 `ux5-browser-evidence` | 通過。內容是退款與診斷探針，不是本卡畫面的驗收 |

本機在 `1317fcbf` 另跑：

| 檢查 | 結果 |
| --- | --- |
| V5 與決策模組 pytest，含本機 PostgreSQL | 194 通過（V5 26、決策模組 168）、0 失敗、0 略過 |
| `ux5-*.test.mjs` | 37 通過、0 失敗、0 略過 |
| 契約、產生器一致性、文件、SQL、公開版本庫、TypeScript | 結束碼皆為 0 |

### PR #563 的退修項目

審查者 Claude2 於 `ef773162` 提出三項，修正都在 `1317fcbf`。

| 項目 | 修改位置 | 舊版 → 修正版 | 證據 | 未驗與限制 |
| --- | --- | --- | --- | --- |
| R1 誤提交 `apps/admin/node_modules` 連結 | 自版本庫移除（`021af276`） | `ef773162` 有 mode 120000 的連結 → 無此項目 | `git ls-tree 1317fcbf apps/admin/node_modules` 無輸出；`git diff --name-only 42e0dc43 1317fcbf` 沒有該路徑 | `.gitignore` 與公開版本庫檢查仍不擋符號連結，不在本卡範圍，由 Supervisor 協調 |
| R2 缺「異常分類」，且未逐欄核對 | `intake.py`、`service.py`、`SourceRepair.tsx`、`DecisionDetails.tsx`、`build_contracts.py` | 沒有此欄 → 系統分類加承辦補充 | V5 `each_conflict_is_classified` 等四例；PG `an_adopted_version`；SCR 第 3、7 例；上方欄位清單核對 | 仍為部分或缺的欄位已列原因與歸屬 |
| R3 送簽後衝突，維持原版不補發 | 未改程式 | 文件核對，不適用 | 「限制與待核定」第三項 | 由 UC-07、UC-08 後續處理 |

實作期間以測試先重現、再修正的缺陷有兩項，都在 SCR：

- 「查詢原事件」本身結果未知時，查回原筆後不能重送，案件會卡住（第 10 例）。
- 只查詢、沒有輸入內容時，離開會誤問是否保留草稿（第 9 例）。

重現命令：

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
python -m pytest -q qa/test_ux_v5_decision.py tests/modules/decision
node --test tests/modules/decision/ux5-*.test.mjs
npm run build --prefix apps/admin && node --test apps/admin/tests/decision-layout.test.mjs   # 需要 Chrome
```

尚未執行：Windows 驗收環境的真實瀏覽器驗收，以及合併後在 merge SHA 重跑的驗收。
