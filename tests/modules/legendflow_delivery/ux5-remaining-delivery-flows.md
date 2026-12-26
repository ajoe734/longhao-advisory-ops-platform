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
git apply --check database/proposals/ux-v5/delivery/remaining-contract.patch
(cd "$R" && git apply --include=apps/admin/tests/ux5-delivery-history.mjs - < "$OLDPWD/database/proposals/ux-v5/delivery/remaining-contract.patch")
(cd apps/admin && npm run build && node --test "$R/apps/admin/tests/ux5-delivery-history.mjs" ../../tests/modules/{legendflow_delivery,publication}/*.test.mjs)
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
