# UX5-DELIVERY-DEV-17 交付、還原與逐案對照

原卡 UX5-DELIVERY 保留 E2E-02、04、07 與外部驗收。分支 codex2/ux5-delivery-dev-17，基準 dev `2e94ae10e62dfd48aa2bf3ff6a0bf4be040c53d3`，本輪實作與測試版 `768315d20e15f9cd6b0ad5db6068c2f078d9ebfb`。含證據的候選完整 SHA 見 PR 與 handoff，獨審、同版 CI、合併由候選流程登錄。開工查分支、工作樹、PR 與派工，沿用唯一指定工作樹，未改母卡或其他候選。路徑清單可執行 `git diff --name-only 2e94ae10 HEAD`。

## 既有交付重驗

UX4 #86 `1cf5a796` 已有自動發布、受眾快照及逐人回執。以下沿用其正式入口。比對工作包 UX5-DELIVERY、UC_08、DEV-15 十三案及原 QA 記錄。版本皆為 dev 合併點。

|交付|原修正及本輪回歸入口|
|---|---|
|DEV #134 73e45155|原筆查詢、部分失敗，test_ux5_partial_recovery.py 與 ux5-partial-recovery.test.mjs|
|2 #168 2a075c6e|整頁重讀保留命令與重新授權，ux5-document-reload-recovery.test.mjs|
|3 #182 cc55ffff|正式研究和私人建議分離，test_ux5_report_eligibility.py|
|4 #245 5632b5f6|更正衝突、過期與撤權，ux5-correction-state.test.mjs|
|5 #275 3078c903|過期清單禁變更，ux5-publication-monitor-state.test.mjs|
|6 #279 997dcbe2|連點與處理中互斥，ux5-correction-inflight.test.mjs|
|7 #357 c85b65b7|共同研究跨等級與私密隔離，test_ux5_common_report_access.py|
|8 #414 d35864a0|M09 PG 交易與原筆恢復，test_ux5_postgres_repository.py、test_ux5_postgres_recovery.py|
|9 #430 29606ee5|M08 PG 更正與撤回重啟，publication 模組 PG 測試|
|10 #442 c1cc483b|M08 正式組裝及單筆失敗隔離，publication 持久化組裝測試|
|11 #449 71740ed6|M09 批次租約與隔離，test_ux5_persistent_composition.py|
|12 #458 4bd35c77|M09 宿主與 PG，test_ux5_host_composition.py|
|13 #473 5504fa13|M08 發布歷史與持久化，publication 儲存測試|
|14 #479 9c91d3b2|M08 正式宿主，publication 宿主測試|
|15 #490 92b8ae8e|test_ux5_delivery_subflow_behavior.py 原檔唯讀，逐案對照如下|
|16 #600 bf405c5ffa9b996b7b4e6fa66f24799bd566fd07|死信時效與報告可讀性，test_ux5_redrive_preflight.py、G4b/c。既有六檢查與 in_dev 保留|

## 十三案差異

案號省略 UX5-UC-08 前綴，與 DEV-15 的 test_uc08 同名案對照。「需修改」含其他權責仍須接線的步驟。自動化只使用合成資料及 fake。

|案|基準判斷|步驟、例外與本輪終態|
|---|---|---|
|A-N01|需修改|S08.1 ①模型快照／唯一本人 ②送前重驗契約、目的、時效 ③確切報告及建議分流 ④受理、送達、已讀各自留證。⑤ S00.2 sales 限當下指派對象與正式版採納資料，G1/G2 尚缺權威來源。|
|A-E01|需修改|終止只停該人，回 UC-04。暫停後同契約、同人、同權益恢復才重排未送原件，逾期不補，送前再查原報告。test_resume_rechecks_live_report_before_sending。正式恢復由 M02 接回。|
|A-E02|需修改|用途撤回或 Profile 變更只停私人項，保留原簽版，回 S09.2／S10.1，須新判斷。DEV-15 consent_withdrawn、profile_changed，G4b/c 保留。|
|B-N01|需修改|S08.1 ①篩選待查或失敗 ②原鍵補查，未知留待查 ③僅明確失敗且重驗通過才重驅 ④回原篩選看原筆。G3 主管接線待整合，G18 增補還原。|
|B-E01|已符合|逾期不給重送，保留漏送，轉分析師重審。DEV-16 G4b/c。|
|B-E02|已符合|已送達未讀仍屬成功，不因未讀重送。DEV-15 B-E02。|
|C-N01|缺|S08.2 ①按發布件查受影響人與原紀錄 ②更正／撤回事件停止待送，未明項只查 ③保留理由與新舊關聯 ④ S07.1 修訂與簽署由 UX5-RESEARCH 接回 ⑤按原收件人建獨立通知。G5/G6，PG 需先整合索引提案。|
|C-E01|缺|未簽回研究，禁止倒接舊版或沿用原簽署。通知失敗只重驅該人該通知，含 412、越權、冪等重播。test_correction_chronology_and_command_isolation、test_only_failed_notice_redriven_for_former_recipient。|
|C-E02|已符合|撤回留史，不復活舊件，重新決策與審查。DEV-15 C-E02。|
|C-E03|缺|終止後不重啟服務，必要通知只給原本人。原件與通知各有回執，涵蓋更正／撤回及決定前後才到的收件證據。test_original_and_necessary_notice_have_separate_receipts 四組，G7。|
|D-N01|缺|S08.2 ①查原交付及版本 ②共通與私密分權 ③查摘要、可讀性、撤回及更正 ④ S21.2 修原連結 ⑤重驗原版與歷史關聯，不換新版。test_exact_link_check_distinguishes_repair_rights_and_withdrawal，G1/G8。|
|D-E01|需修改|終止後保留客服證據，會員下載仍拒絕，回核歷史閱讀政策。DEV-15 D-E01、G9。|
|D-E02|已符合|他戶私人投組、補充及未指派分析師均拒絕，不簽票、不洩露 URL，留拒絕稽核。DEV-15 D-E02、DEV-7。|

## 畫面及契約

- S08.1 已有列表、逐人回執、查詢與重驅。需修改的全部成功、部分未知、權益不符、報告連結不可讀由 DeliveryMonitor 和 RedriveReconciliation 顯示，摘要限可見資料。保留共用載入、空白、錯誤、過期、衝突、權限、確認與重讀流程。
- S08.2 原有更正及撤回。補修訂待簽、撤回完成、通知部分失敗、舊連結權益不足及版本關聯。客服／營運查核不簽會員票券。共用 screens 掛接與 1440×900 繁中 DOM 測試交 steward。VM 禁止啟動瀏覽器服務，無實機截圖、焦點與排版驗收。
- 見 database/proposals/ux-v5/delivery/remaining-contract.md 及同名 patch。GET /deliveries 選填過濾及查核、角色矩陣、host、產生器、共用畫面、測試與通知 SQL 僅提案。原 PG 唯一鍵及目的限制會擋第二筆通知，整合前禁止單獨部署 consumer。現役 migrations、共用契約與事件格式未改。通知沿用 inbox 交易與狀態 outbox，原版、原交付及回執保留。只有明確應通知且有收件證據才建通知，單純受理不推定送達。
