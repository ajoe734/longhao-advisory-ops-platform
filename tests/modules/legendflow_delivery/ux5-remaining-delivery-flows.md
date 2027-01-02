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

## G1 至 G9 正式探針與接回點

原樣抽出 DEV-15 的 11 個反例。基準退出 1，9 敗 2 過。實作版 `abc69c2a62850b0a0194d909d8a7188adfa47e3f` 退出 1，6 敗 5 過。保留失敗，不把替代測試計入原探針。

|探針|結果|正式入口與原因|
|---|---|---|
|G1|未過|M09 plugin._common_grant 需要 M07 common_report_authority。無正式分類證明時 403，測試權威可跨等級讀共同版本且無個人訊號。待 UX5-RESEARCH。|
|G2|未過|sales 未注入授權時 GET /deliveries 為 403。HistoryAuthority 逐頁驗租戶、人員、會員、效期、發布與報告版，僅回該版自報採納，遮蔽通路憑據與回執。CRM、採納資料、S00.2 及共用契約待接。|
|G3|未過|單獨 delivery_supervisor 未獲授權為 403。與 G2 同由 test_history_needs_current_authority_for_actor_member_and_version 驗證授權後查詢、過期與錯版。待 steward 核對角色及正式注入。|
|G4a|未過|舊探針要求暫停中有可執行動作。M09 不開放逕行復權，接收 M02 suspended → active 後才重驗。M02 正式入口與終止測資由 UX5-SUBSCRIPTION 持有。|
|G4b、G4c|已過|基準已擋過期死信及不可讀原報告，未重做。|
|G5|已過|撤回後 queue_notices 另建通知，晚到受領證據亦去重，通知不進建議 feed。|
|G6|已過|GET /deliveries 依 publication_id 於分頁前篩選，不混入其他發布件。|
|G7|已過|曾收件的已終止本人仍可收必要撤回通知，不取得新建議。|
|G8|未過|舊探針要求會員端三個不同 code。保留既有 403 report_access_not_entitled，區分安全 detail。內部 check_delivery_id 回原版可讀、不可讀、權益不足、撤回、更正、撤銷、變動或不可用，含查核稽核。|
|G9|未過|舊探針要求終止後可讀或另碼。依既有 DEV-15 拒讀契約保留 403，同本人歷史另提示紀錄保留。核定保留政策及會員錯誤契約待母卡確認。|

## G18 與退修重現

- 基準同一 OPS 探針退出 1，lookup/send 為 0/2。修後 `8d9172beafe87b97286e5232cd288a68b6704fc8` 及本輪實作版退出 0，首送 0/1，還原後 1/1。DispatchWorker 只經 process_job。送前先以租戶、原訊息及供應者鍵的雜湊保留嘗試代次。相同代次、未知或未結意圖只能查原鍵。接受證據限制後續矛盾回覆，不代替權威查詢。
- `1d2d28f8e51ef16cee13a78784f8b83b3a57842c` 加 test_ux5_restore_delivery.py -k contradictory 反例，原鍵但異筆拒絕誤列 failed，退出 1。修於 `1c3ad304a556007e1076f60c5eb23e76f8c81739`，worker 與人工查詢都維持 unknown。另覆蓋查詢斷線、逾時、無結果、異鍵、無法綁定的 reference。原發送總數保持一。
- `0f9cb6a36bd823b65346cd0c43abab05b44cff83` 用新增 M08 測試重現倒接舊版未拒絕，退出 1。修於 `77e7937d073538562c1a8bdfbda6145f0f513196`，M08 全量 108 過，至實作版 M08 後端及測試無差異。
- PG 提案試驗以原始派送前資料庫的複本重建宿主，兩次 worker 共用獨立派送紀錄與同一 fake 通路。驗證 1/1 及兩筆獨立回執，1 過。先前試稿誤用同一 event_id 觸發衝突，已改為獨立事件。正式部署須先確認所有程序共用鎖定且持久的 XDG_STATE_HOME/longhao/delivery.sqlite3，保留期涵蓋備份。此驗證限還原已有相同訊息 ID 的佇列，未涵蓋日誌一併遺失、導入前的舊件或從零重建新 ID。
- 合併後 OPS 接回 G18，確認還原邊界、權威鍵回覆與維運設定。外部 LegendFlow 仍缺固定實作的 provider contract 與真實收據。未操作外部專案、真人通路、真實簽署或發布。母卡 operational_acceptance_sha 及 ux_v5_acceptance_report 均保留。

## 重跑方式

根目錄執行，PY 指向含專案相依與測試用 PG 的 Python。兩模組的同名 conftest 須分程序執行，一起選案曾有八個收集錯誤。暫存探針用 importlib，避免暫存目錄同名套件遮蔽 workers。開發中曾因參數順序語法錯誤中止收集，修正後重跑。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
export XDG_STATE_HOME=$(mktemp -d)
L=tests/modules/legendflow_delivery
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/recovery/probe_ux5_open_gaps.py -k test_g18 --tb=short
"$PY" -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/publication
"$PY" -m pytest -q -rs --tb=short --durations=8 -p no:cacheprovider "$L"
python3 -m pytest -q -p no:cacheprovider --tb=short "$L"/{test_ux5_restore_delivery,test_ux5_remaining_delivery_flows,test_ux5_partial_recovery,test_contract_worker_http,test_uat,test_security_automation,test_ui_contract}.py
"$PY" -m pytest -q -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
R=$(mktemp -d)
awk '/^```python$/{p=1;next}/^```$/{p=0}p' "$L/ux5-delivery-subflow-behavior.md" > "$R/test_gaps.py"
"$PY" -m pytest -q --import-mode=importlib --tb=short -p no:cacheprovider --rootdir=. "$R/test_gaps.py"
# DEV-21 已整合並移除舊提案，現行命令見文末。
(cd apps/admin && npm run build && node --test ../../tests/modules/{legendflow_delivery,publication}/*.test.mjs)
```

提案 PG 及暫存重產命令另見 remaining-contract.md。暫存重產 513 schemas、252 paths、275 operations、70 events、275 fixtures，核對三參數、七欄位及兩角色。Node 22.23.5 建置通過，有大於 500 kB 的既有分塊警告。含提案 jsdom 一案共 60 過、零略過。快速組 95 過，儲存測試選案檢查 1 過 48 未選。G18 1 過 3 未選。新 Python 案位於兩模組 test_*.py。

## 交審核對

|驗收項|版本、位置及結果|未驗限制|
|---|---|---|
|M09 正式全量|第一輪 0f9cb6a3 起跑 358 過。實作版 768315d2 全量 365 過，退出 0，零略過。JUnit 確認 restore 9 及 remaining 9 均入選。含 PG、重啟、租約、去重、原子性、權限、版本、DEV-15 全案及 DEV-16 預檢。|早期一輪與開發重疊，以末版為準。|
|M08 正式全量|77e7937d 的 publication 108 過，退出 0，零略過，含新增更正時序 1 案。後端及測試與實作版逐檔相同。|專業簽署由研究端負責。|
|舊 G 探針|768315d2 再跑 5 過 6 敗，退出 1，失敗仍為 G1、G2、G3、G4a、G8、G9，細目見上表。|跨模組、正式授權及會員契約尚待接回。|
|G18、PG 提案、建置、DOM 及快速回歸|768315d2 上述命令各退出 0。實作版後只改本證據。git diff --check 及 git apply --check 通過。|合併後 OPS 依同一探針補驗。|
|共用契約相容|主線後續 #606 bbf3943ec4b0f4f7c337aa195a81c73bf6b945a2 為人事變更。改以該版 git archive 暫存套 patch 並重產，514 schemas，其餘計數不變，三參數、七欄位及角色檢查退出 0。|未直接異動共用檔，仍待 steward 整合。|
|operational_acceptance_sha、ux_v5_acceptance_report|保留 UX5-DELIVERY，由原流程記錄同版候選、CI、獨審與合併證據。|真實供應者、瀏覽器及跨模組 E2E 均未列通過。|

請 Antigravity2 一輪列出所有問題與同類反例，後續退修沿本檔補證。此交付只申請模組開發獨審。

## PR #608 首次 CI 退修

基準仍為 2e94ae10e62dfd48aa2bf3ff6a0bf4be040c53d3。前候選 6c98d4ef3ec6a3481bb274824bce83b1d8a2300f 的 [CI 51938297645](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51938297645) 觸發退修。末版程式及測試 d4c97e5822f5e24fbc509dc0e68b9be7a5ab2ca1，之後僅增本節，候選與 generation 見 handoff。

|觸發及來源|正式入口與修正|重現與結果|
|---|---|---|
|160582791159 恢復對帳兩次確認同一效果|legendflow_delivery/service.py 的 process_job 記錄實際送出逾時，reconcile_delivery 以同租戶同訊息的 attempt 供 _lookup 判斷。僅原送出逾時且無供應者錯誤碼時允許舊介面不回傳鍵的成功確認。異鍵、已知異筆、還原後只有查詢紀錄及拒絕回覆均無此例外。|前候選本地 looking_up_an_accepted 退出 1，accepted 為 0 而非 2。e9a1e277 復測 1 過，末版與 G18 合跑 2 過，31 未選。|
|供應者自稱本地送出逾時|_lookup 拒絕外來保留錯誤碼。test_ux5_restore_delivery.py 的 test_lookup_error_cannot_fabricate_original_send_timeout 驗證未綁定成功與異筆拒絕皆維持未知，send 僅一次。|4dc73cb1caef458ab3182044c4f3247752e72fc0 加同一測例退出 1，誤判 accepted。末版還原檔 10 過。|
|160582791478 S08.1 清單及拒讀契約|list_deliveries 維持無篩選一般交付欄位與 403 文案。通知、指定發布、會員或查核仍有明細。features/legendflow_delivery/api.ts 的 listDeliveries 保留現行二參數宿主請求及本地篩選，提案宿主第三參數明示範圍時使用伺服器篩選。|前候選 read_boundary 在 test_delivery.py:68 退出 1。e9a1e277 清單已符，拒讀比對仍失敗。4dc73cb1 離線 83 過，含掛載與共用測資。末版僅另改供應者查詢及其負例。|

沿用上文環境與命令。補跑如下，修後各退出 0。

```sh
python3 -m pytest -q -p no:cacheprovider tests/modules/recovery/test_ux5_resolution.py tests/modules/recovery/probe_ux5_open_gaps.py -k 'looking_up_an_accepted or test_g18' --tb=short
python3 -m pytest -q -p no:cacheprovider tests/e2e/ux5_uat/test_delivery.py tests/e2e/ux5_uat/test_runner.py::test_all_selected_share_member_fixture --tb=short -x
python3 -m pytest -q -p no:cacheprovider tests/modules/legendflow_delivery/test_ux5_restore_delivery.py --tb=short
```

M09 早輪 e9a1e277 起跑 365 過，末版 366 過，M08 108 過，均零略過。末版 build 通過，既有分塊警告，Node 59 過及提案 jsdom 1 過，git apply --check 通過。無新增 migration。共用宿主、PG 通知提案、舊 G 探針限制及母卡驗收如上。新 CI、Antigravity2 獨審與合併未計通過。

## PR #608 Antigravity2 獨審退修 F1 到 F4

基準 2e94ae10e62dfd48aa2bf3ff6a0bf4be040c53d3。沿用 codex2/ux5-delivery-dev-17 及 #608。
退修 43cfea0a8688948dae2a1518f54689a451c4984a，先只加測試 0a4f199425353605b91f68c9ce4ac9507259771e。
後端修正 9be09eb133acf750d20751ab3ce30bd045e4bcde，畫面 e4ebf21507c9de6c25f4ab53bab04f4d854fb895。
全量首版 a2c27a86eca2de5e4ff43dbeacd995977ccf1d37，末版實作與測試 3aae0fe67b7b590c508188897dd46ddbf32d2865。其後僅追加本證據，完整候選 SHA 由 handoff 記錄。

|獨審觸發|正式入口與修正邊界|相同案例前後|
|---|---|---|
|F1 還原 failed 再人工補查未知或異鍵|service.py 的 process_job 使用 _send_generation，只取同租戶原訊息最後一筆 rejected 的序號。一般件、通知、死信共用，補查次數只供稽核。ports.py 的 claim 仍在送前原子競爭。|test_failed_backup_lookup_does_not_authorize_new_send 四組原本 send=3，修後 send=2、lookup=2。追加 test_dead_letter_redrive_cannot_reuse_rejection_after_restore，五次拒絕後可重驅，逾時還原再重驅維持六送。|
|F2 回執送達後還原，原鍵遭矛盾拒絕|receive_message_receipt 驗簽、通路及原參照後，accepted、sent、delivered、read 寫 confirm。process_job 送出與查詢、reconcile_delivery 也在業務提交前保存否決證據。外部日誌可在 DB 回滾後保留，只能阻止送出，不能自行確認送達。|test_confirmed_webhook_survives_restore 原為 failed，修後兩輪查詢維持 unknown，僅首送一次。|
|F3 送前副本已過期、終止、撤回或更正|prepare 和 cancel_queued_deliveries 在抑制前呼叫 SendJournal.requires_lookup。PG consumer 一併載入 attempts。日誌不可讀時只查原鍵。|test_restore_resolves_before_suppression 四組原先逾期或抑制，修後均查一次、總送一次。撤回及更正待晚到 delivered 回執才建立一筆關聯通知。test_unavailable_journal_cannot_suppress_or_send 以不可開啟的 SQLite 路徑驗證不送、不取消。|
|F4 服務回傳、逾時與恢復版本|process_job 正規化非法 send 結果，初次查詢與補查沿用相同本地逾時條件。resume_held 遞增 job.version。|test_immediate_lookup_validation 原為 KeyError 及未確認，修後非法值 unknown、原送出逾時可接舊介面接受回覆。test_resume_rechecks_live_report_before_sending 版本由不變改為加一，仍重驗可讀性。|
|F4 清單與更正|舊宿主 GET 僅 limit，舊 DOM 假資料多給明細。remaining-contract.patch 改從指定 publication 進入套用提案的宿主，清單及查核皆斷言 publication_id。保留無篩選契約。CorrectionWorkspace 的 replacementMatchesInput 阻止沿用原簽章。|提案 ux5-correction-state.test.mjs 同簽章反例舊元件退出 1，11 過 1 敗。修後 12 過，按鈕與合成提交均拒絕。提案清單 DOM 1 過。舊測資有省略簽章的情形，正式簽章與授權由 M08 後端重驗。|

沿用上文重跑方式及 remaining-contract.md 暫存提案指令。補充命令如下。

```bash
export XDG_RUNTIME_DIR=$(mktemp -d)
python3 -m pytest -q -p no:cacheprovider --tb=short "$L"/test_ux5_{restore_delivery,remaining_delivery_flows}.py
git diff --check 43cfea0..HEAD
```

- 兩檔先退出 1，12 敗 18 過。後端修正後退出 0，30 過。追加死信及日誌失效後單跑 restore 23 過。全程使用合成身分及 fake 通路。
- 另以 git archive fd6ec34fca9cbdfd98ca35b4dddf50cd88ffdab2 暫存副本跑 G18 退出 1，lookup/send 為 0/2。修後 recovery 加 G18 共 2 過，31 未選，退出 0，G18 為 1/1。covers_all_storage 1 過 48 未選。DEV 至 DEV-16、十三案及 G1 至 G9 沿上表。舊探針在主線 9 敗 2 過，在 a2c27a86 為 6 敗 5 過，均退出 1，仍為 G1、G2、G3、G4a、G8、G9。暫存主線首次少 tests/e2e 收集失敗，補齊後重跑才計入。
- git apply --check、建置與原宿主 Node 59 過，套提案後建置及兩組 DOM 均退出 0。建置仍提示分塊大於 500 kB。提案重產 513 schemas，fd6ec34f 補建暫存 mocks 目錄後為 514，均 252 paths、275 operations、70 events、275 fixtures。核對查詢三參數與七欄。無現役 migration 或外部改動。共用宿主、PG 通知索引、獨立持久化日誌、真實 provider、瀏覽器及跨模組驗收仍由原卡接回。
- 首輪 PG 共用測試鎖等待，終止本任務兩個等待程序，退出 143，M09 僅 119 過，提案未跑。改用各自暫存 XDG_RUNTIME_DIR 重跑，PG 提案備份還原與通知 1 過，退出 0。
- a2c27a86 的 M08 108 過、UAT 83 過，退出 0。該版起跑的 M09 全量 378 過 1 敗，退出 1。test_worker_crash_after_send_recovers_lease_by_lookup_only 單跑同樣失敗。出站交易回滾時，未提交的暫時參照誤擋原鍵查得的正式參照。3aae0fe6 的 process_job 在 send 受理後、交易前先寫無參照的重送否決，交易成功才補參照。SendJournal.confirm 只允許補空值。新增 test_acceptance_veto_precedes_outbox_commit 驗證回滾後拒絕不能解鎖、原鍵確認仍可收斂。
- 3aae0fe6 重跑下列組合 25 過 71 未選，退出 0。另重跑提案 PG 1 過、G18 與 recovery 2 過、UAT 83 過，均退出 0。M08 程式、UI、提案與前次驗證相同。

```bash
python3 -m pytest -q -p no:cacheprovider --tb=short "$L"/test_ux5_{restore_delivery,persistent_composition}.py -k 'worker_crash_after_send or restore_delivery'
```

3aae0fe6 的 M09 全量按上文命令加獨立 XDG_RUNTIME_DIR 重跑，380 過、零略過、退出 0，耗時 436.30 秒。僅有 Starlette 測試客戶端棄用警告。git diff --check 及 git apply --check 通過。待同候選 CI、Antigravity2 獨審及合併，母卡外部驗收未動。

## UX5-DELIVERY-DEV-18 回填

原卡 UX5-DELIVERY，基準 origin/dev 11b71a98245df5eada29bdf0d4fb805ab79a22a2，分支 codex2/ux5-delivery-dev-18。程式版 4f7c2654bd049344f21ca0585fd4b4a8608b9c9f，補跨租戶測試與操作說明至 db629080bbc108e7ed49a06e3c33fa80fcaa0d23。含本證據的候選由 PR head 及 handoff 完整 SHA 指定。核對 git diff --name-only 11b71a98 HEAD 與 git diff --exit-code db629080 HEAD -- . ':!tests/modules/legendflow_delivery/ux5-remaining-delivery-flows.md'。沿上文 #134 至 #608、DEV-15 十三案、DEV-16 及 DEV-17 退修對照，依本卡 inventory、project/ux-v5-workpackets/UX5-DELIVERY.md、flow-acceptance.json、screen-acceptance.json 及 docs/ux-v5/text/{UC_08,S08_1,S08_2}.txt 更新。以下「已符」只涵蓋所述工程行為，尚無正式驗收 SHA。

|UC-08|已符部分及回歸|尚缺與接回|
|---|---|---|
|A-N01|W01／02，受眾及權益快照、唯一私人收件者、核定版本、送前重驗及分開回執。G2 銷售僅見指定會員逐版回報，unknown 保留未知。|G1 正式研究分類與簽署權威由 RESEARCH 接回。G2 CRM 指派、採用及 S00.2、共用宿主待接。|
|A-E01|終止僅停該人，暫停再啟用仍重查原件、用途及時效。|G4a 正式復權事件與 UC-04 由 SUBSCRIPTION 接回。|
|A-E02|撤回用途或改 Profile 停私人建議，保留原簽版，受阻不發送。|S09.2／S10.1 新判斷及跨模組畫面待驗。|
|B-N01|W03 原鍵補查、確定失敗才重驅、清單重讀。G3 限主管授權版本，G18 空白、重建及回滾測試見日誌證據。|主管入口、原篩選及正式通路查回待整合驗收。|
|B-E01|G4b／c，過期移除動作，禁由命令重送，不可讀阻擋。|轉研究重審動線待驗。|
|B-E02|已送未讀仍成功，無補送權。|實際通路讀取能力未驗。|
|C-N01|W04，G5／6，依發布件篩選受影響者，未送停止，結果未知只查，通知另建原件關聯。|RESEARCH 新版再簽與正式通知索引及組裝。|
|C-E01|未簽與同簽章替換均擋，失敗僅重驅該人該通知，保留版本衝突。|S07.1 退回補正、核決與回原件待正式接線。|
|C-E02|撤回留史，無直接復活動作，再發布要新決策。|正式新版鏈及外部舊 URL 待驗。|
|C-E03|G7，終止不給新訊號，必要通知僅原本人，晚到回執去重。|PG notice.sql 與正式通知文案、回執契約。|
|D-N01|G8，原件精確版本、摘要、會員權益及可讀性，內部只查不發票，修復再查同版。|G1 及 S21.2 修復接線，不能以新版本替換。|
|D-E01|G9，終止後留存交付證據，僅本人可辨識自身歷史。下載維持 403。|具名歷史閱讀與保存政策未核定。|
|D-E02|私人投組、補充、未指派分析師及跨戶隔離，拒絕時不簽票。|實機權限變更及外部會員端待驗。|

### 本輪新增發現與退修追溯

- 87524f8c 上 test_ux5_remaining_delivery_flows.py 新增四案先跑退出 1，4 敗。G2 缺 report_version_id，G3 下一頁對縮小後的授權仍回傳已移除版本，G8 不符發布或會員仍查報告兩次，G9 權益已終止但投影尚未收到事件時本人只見一般拒絕。service.py 的 list_deliveries 共用 matches 過濾明細與查核，逐頁依 HistoryAuthority 重新比對，sales 只顯示獲授權的版本與採納，主管不能忽略指定版本。request_member_report_access 只有本租戶本人既有受理、送出或送達證據才提示歷史。持續 403 report_access_not_entitled，不簽票。修後合跑 73 過。
- #608 CI 160582791159、供應者偽造逾時與 F1 至 F4 由 restore_delivery、remaining_delivery_flows、journal_loss 重驗。保留最後確切拒絕代次、回執否決、撤回前查原件、不可讀日誌、交易回滾及舊參照相容性。原稿與第二次查詢退修的基準、呼叫數及恢復操作見 [G18](ux5-journal-recovery.md)。160582791478 與 F4 清單沿用已發布無篩選欄位、會員拒讀碼，提案 DOM 同時斷言 customer_id 及 publication_id。
- [remaining-contract](../../../database/proposals/ux-v5/delivery/remaining-contract.md) 及同名 patch 由 steward 接回。已更新工作台主管角色提案、查詢 DOM 及可重跑 PG 還原。現役 shared、API、事件及 PG migration 均未改。補丁僅在暫存副本套用，通知索引未部署。真實通路 NOT_CONNECTED。

### S08.1、S08.2 與共同狀態

核對 DeliveryMonitor、RedriveReconciliation、CorrectionWorkspace、PublicationMonitor 及 screens/research.tsx。S08.1 有發布、會員、通路、逐筆權益與原交付、四段結果、停止原因及原交易查詢。全部成功不需人工結案，部分未知查原筆，權益不符重驗，報告不可讀阻擋。仍須在正式畫面核對標的／方向／條件、權益時點、應收與排除分母、送前限制及失敗重試預覽，不能用可見列合計代替。S08.2 有處置類型、原因、新舊關聯、撤回及原版查核。修訂待簽、撤回完成、通知部分失敗與舊連結權益不足分開。仍須串接緊急停止及影響預覽、研究退回再簽、核准通知文字、附件對外範圍及舊連結策略。

|共同狀態|S08.1 操作核對點|S08.2 操作核對點|
|---|---|---|
|初次載入|清單載入中不可提交|原件待讀不可處置|
|真正空清單|清除篩選、原件不存在|無受影響者與查詢失敗分開|
|載入失敗|重讀、舊資料禁變更|保留草稿，原版重查|
|必填／跨欄錯誤|原因、原件及重試條件|理由、替換版與新簽章|
|權限不足|隱藏命令、重新授權|禁止撤回、代客簽票|
|他人已修改|412 後重讀原筆|衝突後重新選版|
|外部處理中|阻擋連點，202 不解鎖|處理中互斥、修訂待簽|
|結果未知|僅查原鍵|分開查通知回執|
|退回補正|無效或過期轉重審|回研究修訂，不沿用原簽章|
|恢復完成|重讀逐筆結果|原版修復重查，通知逐人恢復|
|不採用／撤回／終止|不採用不等於未讀，終止停新訊號|撤回留史，保留必要通知證據|

以上為核對點。候選工程證據是合成 DOM 及後端測試，非逐格實機通過。原稿 e6860703a5c3fa1743d0031928b95c8d03653df6 為設計參照。此版 1440×900 jsdom 不量測佈局，未取得同版 Chromium 或 Windows Edge 畫面原件。VM 禁止啟動預覽與瀏覽器服務。母卡仍須實機核對 1280、1440、1600 寬度、繁中、焦點、鍵盤、截圖、送出請求、清單重讀及回原件。

### DEV-18 執行記錄

使用專案 venv，PYTHONPATH=.:apps/api/src，LONGHAO_DECISION_SQLITE_PATH=:memory:，每組獨立 mktemp -d 設為 XDG_RUNTIME_DIR、XDG_STATE_HOME，pytest 均使用 python -B -m pytest -p no:cacheprovider -q --tb=short。L=tests/modules/legendflow_delivery。下列組別重疊，不加總，未選與略過分列。

|執行版及命令（pytest 只列參數）|結果與限制|
|---|---|
|11b71a98 → e75cadf6 → 4f7c2654，附件三探針|原件、兩個重送、202、順序與併發重啟見 [G18](ux5-journal-recovery.md)。各腳本自身斷言退出 0。|
|4f7c2654，$L/test_ux5_{journal_loss,restore_delivery,remaining_delivery_flows,partial_recovery,redrive_preflight}.py|82 過，退出 0。新增跨租戶用例後 db629080 同內容另跑前三檔 66 過，退出 0，兩租戶同通路鍵各查 1 送 1。|
|4f7c2654，tests/modules/recovery/test_ux5_resolution.py tests/modules/recovery/probe_ux5_open_gaps.py -k 'looking_up_an_accepted or test_g18'|2 過，31 未選，退出 0。|
|4f7c2654，tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage|1 過，48 未選，退出 0。|
|87524f8c 工作期間及 bdbe90c1，依上文 awk 原樣抽出 DEV-15 的 test_gaps.py 後以 --import-mode=importlib --rootdir=. 執行|兩次各 5 過 6 敗，退出 1。G4b、G4c、G5、G6、G7 過。G1 缺 M07 授權，G2、G3 正式宿主未注入，G4a 未提供逕行復權動作，G8、G9 仍為既有 403。舊探針預期與權責差異沿上表，未改斷言。|
|4f7c2654，remaining-contract.md 可拋棄 PG 指令|4 過，退出 0。舊通知提案一案與新增原 schema 三案。M09Host 使用原角色，分別在排隊前、排隊後備份，空白卷、同鍵新 ID、雙重遺失後受控重建各 3 查 3 送。|
|e75cadf6，cd apps/admin 後 npm run build 及 node --test ../../tests/modules/{legendflow_delivery,publication}/*.test.mjs|59 過，零略過，退出 0。現役 UI 至候選無變更。|
|bb9fbdf1 加候選 patch，remaining-contract.md 暫存重產與 DOM 命令|git apply --check、建置與產生器退出 0，555 schemas、268 paths、295 operations、74 events、295 fixtures。更正 12 過，1440×900 查核 1 過，零略過，退出 0。建置仍有大分塊提示。|
|e75cadf6 與 bdbe90c1，$L/test_ux5_{host_composition,persistent_composition,postgres_recovery,postgres_repository}.py -rs|PG 各 174 過，零略過，退出 0，後者 622.93 秒。兩輪均使用隔離 pgserver 及模組 fixture，非正式環境。|
|e75cadf6 起跑，$L -rs 並以 --ignore 排除上列四個 PG 檔|非 PG 227 過，零略過，退出 0，1300.91 秒。開發期間長測，不當成末版全量。後續修改的程式及測試按上述 82、66 項重跑。|
|bdbe90c1，tests/e2e/ux5_uat/test_delivery.py tests/e2e/ux5_uat/test_runner.py::test_all_selected_share_member_fixture -x|離線 83 過，零略過，退出 0。未呼叫真實服務。|

Python 警告為 FastAPI／Starlette 相依棄用提醒。未啟動產品、預覽或 Docker Compose。現有 apps/admin/node_modules 連結不納入提交。原 OPS、供應者與母卡候選未改。

- operational_acceptance_sha 由 UX5-DELIVERY 在正式合併版收證。交 OPS 依 G18 手冊在隔離環境驗證還原、外部副作用與原件。子卡不代填。
- ux_v5_acceptance_report 由母卡整合 RESEARCH、SUBSCRIPTION、CRM、共用 host 與 SQL、歷史政策、通路契約、實機原件及 E2E-02／04／07，分列本次舊探針失敗及未驗條件。請 Claude 依同一候選一次列全問題與同類反例。獨審、必要 CI、合併與正式驗收均待原流程登錄。

## DEV-18 首輪獨審退修核對

Claude 退回 PR #635 的 26b6b90c2cc990013dfe13abf8217c5733cf8d38。基準 origin/dev 11b71a98245df5eada29bdf0d4fb805ab79a22a2。下列實作最末版為 d48e1b7dd9f25ca43ae9eb18459e6a3ad2bd5bff，之後補操作文件與結果。沿用上節 venv、環境及 pytest 前綴，均為隔離合成資料。結果按實際執行版本分列，組別重疊不加總。

|項目|重現與修改|重跑命令與結果|
|---|---|---|
|F1 首次升級|26b6b90c 的舊卷無切換介面。以 SendJournal.reserve("legacy","old","key") 建一列後在拋棄卷移除 provider_guard，qa/test_ux_v4_delivery.py 1 敗 1 過，退出 1，正常卷 2 過。be0c6632 在 ports.py 加 restrictions、cutover 與記憶體日誌，service.py 僅合成組合使用記憶體。conftest.py 的復原 fixture 明定使用磁碟。|$L/test_ux5_journal_loss.py -k 'upgrade or offline_cutover' 4 過 26 未選，退出 0。舊表有、無紀錄、漏列、錯摘要、未啟用隔離、舊鍵原 ID 與換 ID、核准後新發布均驗。另按 [OPS 操作](ux5-journal-recovery.md) 實跑合成清冊，兩項限制轉只查，再轉空 tuple，舊鍵拒絕、新鍵可 claim，退出 0。|
|F2 主管授權撤至零|be0c6632 在清單縮空後仍回下一頁一筆。672c7408 於 HistoryGrant 新增 all_publications，list_deliveries 僅承認明示全範圍且未混用逐版清單的主管授權。sales 不得使用。|$L/test_ux5_remaining_delivery_flows.py -k history 4 過 9 未選，退出 0。空清單游標頁及首頁均零，混用或撤權拒絕。正式 HistoryAuthority 仍待接線。|
|F3 受理參照|be0c6632 的空白、整數、201 字元、缺值皆誤記 accepted。與 F2 合跑 -k 'authority_limits or invalid_send_reference' 共 6 敗 36 未選，退出 1，含 sales 尚無新欄位一案。d48e1b7d 的 process_job 與 _lookup 共用 _valid_outcome，先寫禁送，無效參照不綁定。|$L/test_ux5_restore_delivery.py -k 'invalid_send_reference or immediate_lookup' 6 過 23 未選，退出 0。無效回覆維持 unknown，還原後原鍵確認真參照，查 2 送 1。|
|F4 原 OPS 探針|26b6b90c 同卷兩次，第一次通過，第二次 accepted 為零而失敗。相同合成鍵不能跨獨立測試共用日誌。|d48e1b7d 依 OPS 操作每輪獨立 XDG_STATE_HOME，tests/modules/recovery/probe_ux5_open_gaps.py -k test_g18 連兩輪各 1 過 3 未選，退出 0。|
|F5 併發與重啟|舊附件斷言未處理 worker_lease_lost，Claude 於 26b6b90c 四輪三敗。新探針以原腳本副本對照每個程序的真實 fake 呼叫及原件。|d48e1b7d 初測四輪 Python 皆退出 0，三輪失去租約，重啟累計查 1 送 1，另一輪查 2 送 1。初次 jq 摘要欄位錯誤退出 5，改讀 observations 後原四份 JSON 均讀回，退出 0。下列另列修正版命令整組重跑。|

以下在 d48e1b7d 執行，另註者除外。

- 依 F5 修正版命令重跑四輪，退出 0。順序每輪 8 程序查 7 送 1，併發含重啟每輪 3 程序，第 1、4 輪失去租約查 1 送 1，第 2、3 輪查 2 送 1。每輪原鍵、唯一收據、受理參照、卷身分與重啟結果均通過。
- $L/test_ux5_{journal_loss,restore_delivery,remaining_delivery_flows,partial_recovery,redrive_preflight}.py -rs 89 過零略過，退出 0。含事件入口、回滾、異鍵、跨租戶與通路、還原和重建。
- 舊卷 qa/test_ux_v4_delivery.py 2 過，退出 0。remaining-contract.md 可拋棄 PG 測試 4 過，退出 0。git apply --check database/proposals/ux-v5/delivery/remaining-contract.patch 通過。僅有 SQLite 受控切換，無現役 PG migration、UI 或 API 契約變更。
- $L/test_{contract_worker_http,platform_integration,security_automation,uat,ui_contract,ux5_common_report_access,ux5_delivery_subflow_behavior,ux5_report_eligibility}.py -rs 156 過零略過，退出 0。與上列五檔共覆蓋本模組非 PG 13 檔 245 案。
- $L/test_ux5_{host_composition,persistent_composition,postgres_recovery,postgres_repository}.py -rs 174 過零略過，退出 0，568.79 秒。隔離 pgserver、正式 schema 及 repository，供應者為合成替身。
- F1 的 be0c6632db358fc5fb524af12f893aa6d568791a 啟動舊卷四檔 qa/test_ux_v4_delivery.py qa/test_cross_module_runtime.py qa/test_synthetic_world.py tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py，共 40 過、22 個既有 product_gap 預期失敗、零非預期失敗、零略過，退出 0。此組在 F2、F3 開發期間執行，末版另重跑上述 v4 兩案。
- 退修前 26b6b90c 的 PR 6 項 CI 均成功。新候選需另收同版 CI、Claude 獨審、合併與母卡正式驗收。未重跑實機瀏覽器，畫面沿上節分版證據。真實通路、跨機持久卷、舊件清冊與核准、歷史閱讀政策、G1 至 G9 宿主接線依上表保留。大量受眾的逐筆 SQLite 預留延遲尚未做容量評估。

## UX5-DELIVERY-DEV-21 正式接線與重驗

2027-01-02，接回 UX5-DELIVERY W02、W04。以上 DEV-17、DEV-18 的「提案」和 patch 命令均為當時紀錄。
[現行契約與回退說明](../../../database/proposals/ux-v5/delivery/remaining-contract.md) 列出全部欄位、來源及正式環境缺口。
本輪未接觸外部專案、真實收件人或 UX4 凍結版。母卡的 operational_acceptance_sha 和 ux_v5_acceptance_report 留給原卡。

### 起點、復原與獨審

- `origin/dev` 基準 `72ec973a42b4e3a4f9af4533e1ce490bb896a286`。指定工作樹 `codex/ux5-delivery-dev-21` 快轉接續 `codex2/ux5-delivery-dev-21@81cf0a7b1bd7026e2e152e9e9855e17f07b5ea3d`，原 ref 保留。
- 前次 run `codex-20270102T003157Z-5f220a69` 的 38 是租約變更計數。核對 003755Z 復原 manifest，三份稿共 51059 bytes，無 skipped 或 warnings。套回 plugin.py、test_ux5_postgres_recovery.py 及新 test_ux5_history_authority_host.py，逐檔比對，`5c10092e` 固定。相依套件連結未納入。
- `81cf0a7b` Git 作者欄為 Claude2，與當時 repo 預設作者一致。原 run 的 item_16 提交命令、`LLM-Agent: codex2` 及復原稿對應實作者 Codex2，後續為 Codex。未見 Claude 參作證據。release 的 `_source_independent` 與 `task_is_dispatch_eligible_for_agent` 在 `f0be2bbe` 預檢均判 Codex2、Codex 不合格，Claude 合格。交審以 PR 最終 SHA 另核，候選 SHA、分支、快速檢查及獨審結果由同一張卡記錄。
- 重查當時看板，DELIVERY-DEV-16 至 20 依序已合併 `bf405c5f`、`63967ad1`、`e57fda92`、`33f6414a`、`8bba80d0`。SUBSCRIPTION-DEV-7、9 與 MEMBER-DEV-13 已合併 `d19c46b1`、`5f0687d5`、`64e71ab3`。KPI-DEV-31 `b2e57e53` 與 RESEARCH-DEV-19 `557e7250` 在審，均不代替本卡驗證。

### 逐項驗收與退修追溯

依據為 DEV-20 [第十次收證](../../../tools/ux5-delivery-windows/README.md) run 52722977011/1 及本輪實測。D 指 `apps/api/src/modules/legendflow_delivery`，A 指 `apps/admin`，L 指本檔目錄。命令代號對應下節。舊版以基準或列明的相鄰提交重現。首次送審前尚無本卡 reviewer 退修。

|驗收與觸發情境|正式依據與修復位置|修前 → 修後|命令、版本及結果|限制與接回處|
|---|---|---|---|---|
|1 G2、G3 被拒|D/plugin.py `register`、D/composition.py `M09Host.service` 注入 `ScopedHistoryAuthority.resolve`|舊版皆 403。新宿主有 M11 指派時兩案皆 200，無指派 G2 仍 403|P 原始輸出與補指派對照見下，H 正式 HTTP|舊 G2 未建立指派，不能憑會員 ID 開權|
|2 本人負責會員、每頁重驗|D/composition.py `ownership` 先後核對 M10 `OwnershipProjection`。D/service.py `list_deliveries` 核租戶、角色、會員、時限。A/src/features/customer_identity_application/Customer360.tsx `SalesHistory`|S00.2 以現有路由及登入 fetcher 查該會員，獲准才顯示入口。跨租戶、無會員、換人、查詢中轉派、過期、未生效、入池、缺權威均拒絕。下一頁再次授權|H、U 通過。舊稿 `5c10092e` 缺池設定回 422，補正式設定後才測轉派|不擴大客戶 360 的 KYC 權限，無全域業務入口。正式來源待配置|
|3 採納依據|D/plugin.py `SyntheticHistorySources.self_reports` 讀取綁定與本人回報，依發布和報告版本對照。L/test_ux5_history_authority_host.py|只有已讀仍 unknown。非本人回報 404，本人先後回報 adopted、not_adopted 均反映。業務無回執明細、供應商識別碼及動作|H。初稿先綁定再指派使客戶版號過期回 409，`866b7187` 按實際順序先指派再綁定|合成 M02 缺 consumer 時由 `decision_for` 注入相同發布與版本的決策輸入，回報與查詢走原 HTTP|
|4 主管範圍|D/composition.py `supervisor_grant`、D/service.py `covered` 以及 A/src/shell/workbench.tsx|先前角色缺席。受限範圍只列指定版本，空集合回零筆，主管不能查核原連結|H、M09。舊 subflow、redrive 兩個主管 403 在服務時鐘前進 300 秒後授權已逾 30 秒，原斷言均過|合成主管列舉本租戶版本，正式範圍由宿主供給|
|5 S08.1 權益時點、S08.2 原版查核|D/service.py `list_deliveries`、`_check_original_link`，A/src/screens/research.tsx `DeliveryWorkspace`、`deliverySession`|原本一般列表缺查核入口。現由拒絕嘗試的 finished_at 顯示權益時點。`check_delivery_id` 搭配原發布，分可讀、不可讀、權益不足、撤回、更正，查核留稽核並顯示同一回應的時間|H、U。`14443b8a` 建置配延遲回覆反例退出 1，重開同一列誤掛舊時點。`872f098e` 限原畫面存續時接收，退出 0|不以清單時間冒充檢查時間。通知無查核入口。修訂待簽屬 UX5-RESEARCH|
|6 G8 會員拒讀|既有 `request_member_report_access` 與 G8，內部查核只給客服及交付操作角色|三種拒讀沿用 403 `report_access_not_entitled`，舊探針要求三碼仍敗。內部查核不發票、不請求會員 URL|P 原斷言 1 != 3，H、M09、U 正反例通過|G9 仍拒絕，待具名歷史閱讀與保存政策|
|7 兩份畫面樣本|A/tests/delivery.mjs、delivery-monitor-layout.mjs，另有 A/tests/ux5-delivery-history.mjs 與 tests/modules/publication/ux5-correction-state.test.mjs|`5c10092e` 分別於 64 等不到 reason、76 null.closest 退出 1。補 actor_type、actor_id、tenant_id、content_sha256、版本和相異簽章，保留原斷言，加同簽章拒絕|U 建置及兩份 jsdom 皆過。UAT null、short、long 保留，採合法 100 字元不斷行錯誤碼，額外輸出寬度並斷言內容寬度大於容器|Windows Edge 三案 skip，VM 未量測像素、焦點與鍵盤。合併後以新產品 SHA 由 tools/ux5-delivery-windows 重收三平台|
|8 通知儲存與還原|database/proposals/ux-v5/delivery/notice.sql、L/test_ux5_postgres_recovery.py `test_notice_after_restore_has_separate_receipt`|舊 schema 兩種事件在 consume 均失敗。加兩個部分唯一索引及目的檢查後，原件和通知各一次送出、各一次還原查原，回執及 reference 相異，重播為 duplicate|B、H 可拋棄 PG16.2，正式 PostgresRepository 與受限角色。另測空卷、重建及雙重遺失|已驗 SQL 提案，未改核心 migration。供應商為 fake，外部未連線|
|9 相容契約|api/build_contracts.py、api/openapi.yaml、api/operation-catalog.json、config/rbac-matrix.csv，H `test_history_contract_roles_and_query`|只增 sales、delivery_supervisor、三選填 UUID 及九個選填回應欄位。D/http.py 和 ports.py 原有解析與埠可沿用|C 退出 0，重產無額外差異。`f0be2bbe` 移除已整合 patch，更新 remaining-contract.md|未更動事件、既有必要欄位、簽核或發布權限|
|10 回歸、同版 CI 及獨審|M08、M09、H、U、C。CI 測試收錄規則 `discover_module_postgres_test_files`|收錄檢查 `866b7187` 退出 1 報 unregistered。`14443b8a` 兩個需 PG 的授權案移入已列管的 PG 檔，原斷言保留，重跑 1 過|M08 240、M09 432 含 H 均過，G18 4 過。分組結果及警告如下|尚須同候選快速檢查及 Claude 一輪完整獨審，核准後由流程執行完整 CI，無母卡驗收|

### 重跑指令及結果

由根目錄以 Python 3.12.3、PostgreSQL 16.2、Node 22.23.5 執行。PY、TSX 指已安裝相依的 Python 與 tsx loader。獨立程序各用暫存 XDG 目錄。原始日誌位於工作機 `/tmp/ux5d21-codex`，暫存檔可能清理，關鍵輸出保留如下。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
export XDG_STATE_HOME=$(mktemp -d) XDG_RUNTIME_DIR=$(mktemp -d)
L=tests/modules/legendflow_delivery
run_delivery_suite() { "$PY" -B -m pytest -q -rs --tb=short -p no:cacheprovider "$@"; }

# P 原稿與修正後各自執行。基準在 git archive 72ec973a 的隔離副本。
R=$(mktemp -d)
awk '/^```python$/{p=1;next}/^```$/{p=0}p' "$L/ux5-delivery-subflow-behavior.md" > "$R/test_gaps.py"
run_delivery_suite --rootdir=. --import-mode=importlib "$R/test_gaps.py"
mkdir "$R/assigned"
cp "$R/test_gaps.py" "$R/assigned/test_gaps.py"
cat > "$R/assigned/conftest.py" <<'PY'
"""Install a real CRM assignment as fixture input for DEV-15 G2 only."""
import pytest
from longhao_platform.synthetic_seed import assign_owner, seed_business_configuration


@pytest.fixture(autouse=True)
def assigned_customer(request, monkeypatch):
    if request.node.name != "test_g2_sales_can_query_customer_deliveries_with_adoption_field":
        return
    onboard = request.module.onboard_customer

    def onboard_assigned(seed, *args, **kwargs):
        member = onboard(seed, *args, **kwargs)
        seed_business_configuration(seed)
        assign_owner(seed, member["customer_id"], "sales")
        return member

    monkeypatch.setattr(request.module, "onboard_customer", onboard_assigned)
PY
cmp "$R/test_gaps.py" "$R/assigned/test_gaps.py"
run_delivery_suite --rootdir=. --import-mode=importlib "$R/assigned/test_gaps.py" -k 'test_g2 or test_g3'

# B 反例只在暫存基準副本執行，保留同一測試與 schema，只略過新增 DDL。
mkdir "$R/base"
git archive 72ec973a | tar -x -C "$R/base"
sed '/^    pg.db.execute(Path("database\/proposals\/ux-v5\/delivery\/notice.sql").read_text())$/d' \
  "$L/test_ux5_postgres_recovery.py" > "$R/base/$L/test_notice_pre.py"
(cd "$R/base" && run_delivery_suite "$L/test_notice_pre.py" -k notice_after_restore)

# M08 與 M09，含 H
run_delivery_suite tests/modules/publication
run_delivery_suite "$L"/test_ux5_{host_composition,persistent_composition,postgres_repository}.py
run_delivery_suite "$L"/test_ux5_delivery_subflow_behavior.py
run_delivery_suite "$L"/test_{contract_worker_http,platform_integration,security_automation,uat,ui_contract}.py \
  "$L"/test_ux5_{common_report_access,journal_loss,partial_recovery,redrive_preflight,remaining_delivery_flows,report_eligibility,restore_delivery}.py
run_delivery_suite "$L"/test_ux5_{history_authority_host,postgres_recovery}.py
run_delivery_suite tests/modules/recovery/probe_ux5_open_gaps.py -k test_g18
run_delivery_suite qa/test_ux_v4_delivery.py
run_delivery_suite tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage

# C
"$PY" api/build_contracts.py
git diff --exit-code HEAD -- api/ config/ events/ mocks/
git status --short
"$PY" scripts/validate_contracts.py
"$PY" scripts/validate_sql.py
"$PY" scripts/validate_docs.py

# U
(cd apps/admin && npm run build &&
  TSX_TSCONFIG_PATH=tsconfig.app.json node --import "$TSX" tests/delivery.mjs &&
  node --test --test-concurrency=2 tests/ux5-delivery-history.mjs tests/delivery-monitor-layout.mjs \
    ../../tests/modules/{legendflow_delivery,publication}/*.test.mjs)
```

P 檔案與前次 `/tmp/ux5d21/test_gaps.py`、補指派副本 SHA-256 皆為 `38036c926cf005cf3c1fec0ced17d52d22d4a85dafd719dbee6a7ff7100ca5f9`。
前次 `before` 為 5 敗、5 過、1 error（G4a 佈置），`pg` 為 8 過。其餘未完稿無結論。此次 `baseline` 失敗輸出節錄如下。

```text
../test_gaps.py:53: in test_g2_sales_can_query_customer_deliveries_with_adoption_field
    assert resp.status_code == 200, resp.json()
E   AssertionError: {'type': 'https://problems.example.invalid/m09/forbidden', 'title': 'Forbidden', 'status': 403, 'detail': 'actor is not authorized for this operation', ...}
E   assert 403 == 200
../test_gaps.py:62: in test_g3_supervisor_can_list_dead_letter_deliveries_over_http
    assert resp.status_code == 200, resp.json()
E   AssertionError: {'type': 'https://problems.example.invalid/m09/forbidden', 'title': 'Forbidden', 'status': 403, 'detail': 'actor is not authorized for this operation', ...}
E   assert 403 == 200
6 failed, 5 passed, 2 warnings in 288.73s (0:04:48)
```

- P 原樣 `72ec973a` → `f5d152a5` 的 `baseline`、`after` 均退出 1，6 敗 5 過 → 5 敗 6 過。G3 轉過。G4b、G4c、G5、G6、G7 仍過。G1 共同研究權威 403 歸 UX5-RESEARCH，G4a 暫停權益無恢復動作歸 UX5-SUBSCRIPTION。G2 未指派、G8 三碼、G9 歷史權益依上表保留失敗。
- P 同一份補指派佈置 `assigned_before` 基準退出 1，2 敗 9 未選。`assigned_g23` 在 `b4dbbd32`、`assigned_final` 在 `f0be2bbe` 均退出 0，2 過 9 未選。實際走 M11 到 M10，未替換授權、查詢或斷言。
- B `before_pg` 在基準以 `f5d152a5` 版測試略過 notice.sql，兩案均報 `DependencyUnavailableError: M09 persistence unavailable`，退出 1。`pg_recovery` 加 DDL 9 過，`host_final` 在 `866b7187` 8 過。移檔後 H `pg_host_final` 在 `14443b8a` 合跑 17 過（6 項宿主與 11 項 PG），退出 0，無略過。
- M08 `5c10092e` 的 `m08` 240 過。M09 `f5d152a5` 起分組 `m09_pg` 170 過、`m09_uc` 14 過（含 UC-08 十三案）、`m09_rest` 231 過，含 H 共 432，均退出 0、無略過。`866b7187` 的 `g18` 4 過 22 未選，`v4` 2 過。`integration_final` 1 過 49 未選。FastAPI、Starlette 有棄用警告。
- C `866b7187` 重產 726 schemas、338 paths、374 operations、84 events、374 fixtures。驗證 682 正例及 691 反例，SQL 14 檔、文件 264 案追溯，全退出 0。無額外產物。SQL 語法檢查不涵蓋本提案的實際資料行為，另見 B 與 H。
- U `old-delivery`、`old-layout` 是修正前失敗輸出。`872f098e` 的 `build_final`、`delivery_final`、`dom_final` 皆退出 0，建置有既有分塊大於 500 kB 提示。DOM 62 過、0 敗、3 略過，無實機瀏覽器證據。

### PR #798 完整檢查退回後的修復

2027-01-02，基準 `72ec973a42b4e3a4f9af4533e1ce490bb896a286`，原候選
`43508163ec2a03d54be4fd6614fe770f1e4ad75c`。Claude 的上一輪核准及
[快速檢查](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53228924530/job/164837080273)
只屬於原候選。其[完整檢查第 1 次執行](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53240812195/job/164875407837)
有 5 項必要工作成功，`ux5-uat` 失敗。對應附件 `ux5-uat-53240812195-1`，ID `18442024041`。
第 17 步 `Run and verify the S08.1 Chrome publication and member receipt probe` 首敗，退出 1。
第 20 步 `Check UX5 runner and receipts offline` 也退出 1。去識別化摘錄如下。

```text
S08.1 1280 deliveries timeout
S08.1 1440 deliveries timeout
S08.1 1600 deliveries timeout
FAIL {'PASS': 0, 'FAIL': 1, 'BLOCKED': 0, 'NOT_RUN': 354} receipt SHA256 9cef0e25ab550df507c5ed5bef4b6563d2e0382fe77c3c44fd43a837c743c439
test_delivery.py:117 observations -> test_delivery.py:68 exercise
test_runner.py:280 test_all_selected_share_member_fixture -> test_delivery.py:68 exercise
assert body["items"] == [pub if phase == "publication" else row]
AssertionError: At index 0 diff
1 failed, 1269 passed, 2 warnings, 82 errors
```

`tests/e2e/ux5_uat` 下的 `delivery.mjs` 用 `visit` 等待完全相同的 URL。
`run.py` 的 `DeliveryWorld` 從發布、交付及回執建立預期值。`receipt.py` 的 `delivery_evidence`
核對 GET、拒絕內容、讀取次數和稽核。基準與 UX5-UAT-DEV-29 的
`c3ad7d99394b7d7521078f4fa16e6b0df7b961b8` 各以獨立 checkout 跑下列 R 加
`test_delivery.py::test_mounted_delivery_app`，各 3 過、退出 0。DEV-29 的旅程修改沒有改變這份
S08.1 契約。本卡未改 runner、receipt、journeys 或其測試。

|觸發與驗收|正式路徑及修復|修前實測|修後實測|未驗項|
|---|---|---|---|---|
|第 17 步，客服從發布詳情追蹤收件人（5、7、10）|A/src/screens/research.tsx `DeliveryWorkspace` 依 `FetchM09Api.listDeliveries` 的兩種查詢方式保留客服本機篩選。A/tests/delivery.mjs 驗首尾頁、游標與快照|原候選搭配新增分頁斷言的 U 退出 1。首尾頁均多出 `publication_id`，未命中 `/api/v1/deliveries?limit=50`|修復一的 delivery.mjs 與 T 均過，仍排除不同發布與跨租戶版本|VM 未啟動 Chrome，三寬必須在新版完整檢查驗證|
|第 20 步，客服回執及業務切換（1–6、9、10）|D/service.py `list_deliveries` 保留一般客服回執、原 403 和參考碼。原版查核與通知仍附所需欄位。L/test_ux5_history_authority_host.py 驗業務缺值、空值、只給發布及兩種合法查核範圍|原候選 R 退出 1，1 敗 1 設定錯誤。H 新斷言在舊碼 2 敗，回執多五欄、403 detail 變成 `assigned customer required`|修復一 H 窄測 2 過，T 83 過。沒有開放業務全域導覽或放寬會員讀權|原 G8、G9 裁定及正式權威來源限制照前表|
|從客服回執開啟 S08.2 後立即查核（5、7）|A/src/screens/research.tsx 以原發布、會員與交付重新查詢。按鈕可用前以 `useLayoutEffect` 註冊同筆回應的時間。A/tests/delivery.mjs 驗請求、狀態、檢查時間及零命令|修復一搭配新增 U 案例，已顯示「舊連結權益不足」但缺時間。連跑三次均退出 1|修復二相同案例連跑三次均退出 0。另驗更換交付後不顯示前筆延遲回覆|未連線外部通路|
|補驗與獨審（1–10）|沿用前表 P、H、M08、M09、U、C。無新 schema 或 migration 差異|原核准候選完整檢查失敗。首次本機全套離線測試跨過第二次提交，兩例因版本改變而失敗，詳見下方|修復一 M08 240 過，M09 各組 170、14、231、18，共 433 過。修復二 U、C 與補指派 G2、G3 均過|新候選另由 Claude 獨審，核准後交原流程跑必要六項。未進行母卡三平台或外部驗收|

#### 版本、命令與驗證邊界

- 修復一 `222745a8676f7d56843b265ef138e547186b3852`。修復二 `d918d8e574c993d33c7d24df448bf8cef50e9295` 只追加客服首次點擊的訂閱時序和畫面測試。後續提交只更新驗收與契約說明。最後候選、快檢與審查結果以本卡同 SHA 記錄為準。
- 舊候選、基準與 DEV-29 的比較均採 Python 3.12.3、pytest 9.2.0、Node 22.23.5，安裝相依沿用工作機版本。下列命令沿用上節環境與 `run_delivery_suite`。R 為原失敗最小組，H 為新增反例，T 為完整受影響組，F 為 CI 第 20 步。分組回歸使用暫存 XDG 目錄。

```bash
UAT=tests/e2e/ux5_uat
OUT=$(mktemp -d)
# R
python3 -m pytest -q "$UAT/test_delivery.py::test_delivery_read_boundary" \
  "$UAT/test_runner.py::test_all_selected_share_member_fixture" --tb=short --junitxml="$OUT/min.xml"
# H
python3 -m pytest -q "$L/test_ux5_history_authority_host.py" \
  -k 'service_receipt or crm_assignment' --tb=short
# T
python3 -m pytest -q "$UAT/test_delivery.py" "$UAT/test_runner.py::test_all_selected_share_member_fixture" \
  --tb=short --junitxml="$OUT/narrow.xml"
# F，須在固定 HEAD 下執行
python3 -m pytest -q "$UAT" --tb=short --junitxml="$OUT/ux5.xml" &&
  grep -q ' skipped="0"' "$OUT/ux5.xml"
```

- H 窄測與 T 在修復一退出 0。M08、M09 分組及 T 從修復一啟動，期間第二次提交未動後端或 UAT 程式。M09 含 PostgreSQL 16.2 真實 repository、同受眾更正及撤回通知、還原後僅查原件。修復二另跑 P 補指派 2 過、G18 4 過、v4 2 過、CI 收錄 1 過。原探針 SHA-256 仍為 `38036c926cf005cf3c1fec0ced17d52d22d4a85dafd719dbee6a7ff7100ca5f9`。以上退出 0，無略過。
- 修復二重跑 U，建置及 `delivery.mjs` 退出 0，DOM 62 過、0 敗，3 個 Windows Edge 案例略過。建置仍有既有分塊大小提示。C 隔離副本重產 726 schemas、338 paths、374 operations、84 events、374 fixtures，`git diff --exit-code HEAD` 與未追蹤檔案檢查無差異。契約 682 正例與 691 反例、SQL 14 檔及文件 264 案追溯均退出 0。
- F 初跑在修復一啟動，修復二提交後 `test_analytics_dispatch_and_recheck[failure]` 和 `[missing]` 皆報 `UX5 setup failed: wrong tool checkout`，1350 過、2 敗、退出 1。`test_analytics.py:112` 在模組前取得工具 SHA，`receipt.py:117` 在 CLI 再驗 HEAD。固定修復二的獨立 checkout 以 `python3 -m pytest -q tests/e2e/ux5_uat/test_analytics.py --tb=short` 重跑，54 過、退出 0。同一固定副本重跑 F，JUnit 確認 1352 過、0 敗、0 錯誤、0 略過，含 S08.1 的 82 例及共用情境，退出 0。離線套件仍有兩項棄用警告。
- 本機只用合成身分、TestClient、jsdom、可拋棄資料庫及假外部通路。第 17 步三寬 Chrome 與完整 CI 留待新候選獨審後的正式工作流程，母卡 UX5-DELIVERY 仍須依 W02、W04 在合併後以產品 SHA 接回三平台驗收。
