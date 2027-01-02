# UX5-REFUND-DEV-8 退款還原防重

接回 `UX5-REFUND`（W01、W03、W04、W05）與 `UX5-OPS`（G17）。備份還原後，同一筆已核准退款不會再因換鍵而第二次出款。本卡不登錄母卡驗收。無 migration、OpenAPI 或 CI 設定變更。

分支 `claude/ux5-refund-dev-8`，基準 `e0506c1a83d43fb87cde634cbc2c8ef03eae5601`（含 #760 的 `efd828345f0b1e9db5bf5160c37717c4bb167c79`）。以 merge 承接 `antigravity2/ux5-refund-dev-8` 的 `53a6304762070d682f322ad50fd6620552e9ff3c`（#788）。首輪候選 `43efdc34c6c925f9d17e2c5fa3e6a35a610dfd23`（PR #790）由 Codex 退修五項，修正在 `0c214542`、`b473c8a8` 與 `e4f9b6cf4f299a8f7dcab32c509defefd3a08779`。第二輪候選 `1aa2c4e7f972fac5244b60fc1c5af747aa8ec994` 由 Claude2 退修兩項缺陷與一項紀錄，修正在 `6e2a7a98`。第三輪候選 `b642a72073a397e16ce7a0e6f10f4a9d848d5805` 由 Codex 退修六項，修正在 `32a26ec66a90baed905f71a8fd919c5637e7cb59`。第四輪候選 `f9ef3de765f5a15eb39008200f8c8b55e6432f87` 由 Claude2 退修三項缺陷與一項紀錄，修正在 `75979214631a92a2b4b7b73e39884ba9689e12b1`。程式與測試固定於該版，其後只補本紀錄。

## 原因與修正

原本的 `execute_refund` 看到 approved 且資料庫無鍵，就把新鍵查無結果當成首次出款。還原會抹掉鍵，所以這個判斷不成立。

- `ports.py` 的 `RefundDispatchJournal` 記在業務庫之外，做法同 `finance/journal.py` 的 `PaymentJournal`。檔案是 `$XDG_STATE_HOME/longhao/refund-dispatch.sqlite3`，未設定時用 `~/.local/state`。記憶體版 repository 則隨物件保存，不受快照還原影響。
- 申請退款時就記一列，核准時確認，兩者都在業務庫提交前寫入。`execute_refund` 在呼叫付款端前把鍵綁進該列。
- 首次出款須有一列從未用過的紀錄。原鍵重送須付款端明確回覆 `not_submitted`，且鍵與業務庫或日誌所存相同。已知原鍵時，換鍵在查詢前就拒絕。
- 沒有紀錄、條款不符、日誌不可信或設了 `LONGHAO_REFUND_LOOKUP_ONLY=1` 時，回 `409 refund_reconciliation_required`，不出款、不入帳，並保留待查標記。原鍵仍可查回並入帳。

## 第四輪退修

同一份新測試先在 `f9ef3de7` 的獨立副本執行，再跑修正版。舊版結果：記憶體與磁碟日誌 26 敗 7 過，PG 16.2 為 15 敗 2 過。修正版 33 過、17 過。記憶體測試在 `test_ux5_refund_restore_identity.py`。PG 測試中，第 1、2 項用真實 dump 還原，在 `test_ux5_finance_restore_drill.py`；重啟與第 3 項在 `test_ux5_postgres_persistence.py`。

| 退修項 | 修正位置與做法 | 回歸（記憶體與磁碟；PG） | `f9ef3de7` | 修正後 |
| --- | --- | --- | --- | --- |
| 1 自製回執使已出款無法入帳 | `service.finalize` 不再以 `new_id()` 補回執，付款端沒給就留空。`ports.record_known` 改以「已確認」標記不得重送，不再依賴有無回執。`_fits_receipt` 只比對付款端真正給過的回執 | `confirmed_without_a_receipt_is_booked_once`（查詢、回呼、仍無回執 × 記憶體、磁碟）、`gave_later_is_fixed`；同名（× 日誌保留、遺失） | 日誌保留時，查回 `receipt-a` 仍 `reconciliation_required`，回呼被隔離，分錄 0。日誌遺失時可入帳 | 查回或回呼後入帳一次，記 `receipt-a`。仍無回執時也只入帳一次，回執留空。之後換回執、或他筆用同一回執，都不入帳 |
| 1 的保留行為 | 已確認但無回執的退款，還原後付款端改稱 `failed` 仍視為矛盾，不釋放金額 | `without_a_receipt_cannot_fail` | 通過 | 通過 |
| 2 核准前資格不符，原筆查不回 | `service.approve_refund`。可能已送出的退款遇資格不符、過期或付款不可退時，可核准「只查原」，`approved_amount` 留空。`_execute_refund` 見到空的核准金額就不出款 | `payer_no_longer_eligible`（不符、過期 × 日誌保留、遺失 × 記憶體、磁碟）、`callback_settles_a_restored_request`；同名（再 × 查詢、回呼） | 核准回 `payment_not_refundable`，查詢 0 次、分錄 0 | 換 B 被拒。A 查回並入帳一次，核准金額補為 40 |
| 2 不授權新出款 | 付款端證明原鍵未送達時，退回重新覆核，不沿用只查原的核准 | `approval_to_look_up_never_pays`（4 種）、`eligibility_outage`、`never_sent_is_not_approved_for`；`approval_to_look_up_survives_a_restart`（2 種） | 資格不符 2 種停在核准，爭議 2 種以原核准送出 A | 資格恢復後 A 仍零送出，回 `refund_reapproval_required`。可駁回，或資格符合時重新核准後送出一次 |
| 3 誤用鍵使首次退款永久待查 | `service._execute_refund` 的 `unproven`。日誌已證明從未送出時，只拒絕該鍵。日誌不可信、無紀錄，或付款端指明該鍵就是本筆時，仍標待查 | `key_of_another_transfer`（3 種回覆 × 2）、`refused_key_still_blocks`（2 種）；`key_of_another_transfer_..._after_a_restart` | 該列 `held=True`，正確的新鍵也被拒 | 該鍵回 `refund_reconciliation_required`，新鍵可首送一次 |
| 4 紀錄補正 | 見「限制與待接回」 | 不適用 | 漏列 | 已列入 |

舊版失敗有兩處不代表審查所述的同一結果。「仍無回執」的 4 種在舊版也只入帳一次，失敗點是回執欄留有自製值。爭議的 2 種由測試把付款狀態改回可退款，正式流程的 `disputed` 沒有這條轉換，此案例只驗只查原的核准不會出款。

另以記憶體版隨機序列核對：核准、駁回、出款、斷線、資格變動、備份、還原與日誌遺失混合，每輪 8 至 30 步。修正版 1500 輪無雙付、錯帳或卡住，也沒有在資格不符或只查原核准時出款。同一程式在 `f9ef3de7` 有 114 輪查不回原筆。程式為一次性探測，未納入候選。

### 第 2 項核准語意差異，請 steward 核定

| 項目 | 原本 | 現在 |
| --- | --- | --- |
| 適用範圍 | 可能已送出的退款，資格不符一律不能核准 | 只限日誌記為已送出、待查或無紀錄者，可核准只查原 |
| 核准的意義 | 授權出款 | 只查原時 `approved_amount` 為空，只授權以原鍵查回並入帳 |
| 新出款 | 執行時重查資格 | 只查原的核准一律不得出款，即使資格後來恢復 |
| 從未送出的退款 | 資格不符不得核准 | 不變 |
| 資格來源暫時不可用 | `503 refund_eligibility_unavailable` | 不變，稍後重試 |
| 覆核、執行分離 | 覆核人須異於製單人，執行者須為服務且異於覆核人 | 不變，傳票仍記實際覆核人 |

`approved_amount` 在 OpenAPI 與資料庫原本就可空，無契約或 migration 變更。需要覆核步驟，是因為還原到核准前已遺失原覆核人，而傳票須有異於製單人的覆核人。若 steward 不同意，退回 `approve_refund` 的例外處理即可，代價是這類退款在資格恢復前無法入帳。

## 第三輪獨審退修

同一份新測試先在 `b642a720` 的獨立副本執行，再跑修正版。副本只補了測試檔匯入所需的兩個名稱，未改舊版行為。舊版結果：記憶體與磁碟日誌 22 敗 5 過，PG 16.2 為 15 敗 1 過，失敗都是下表缺陷，過的都是保留行為。修正版 27 過、16 過。

記憶體測試在 `test_ux5_refund_restore_identity.py`。PG 測試中，第 1、2、3、6 項用真實 dump 還原，在 `test_ux5_finance_restore_drill.py`。第 4、5 項在 `test_ux5_postgres_persistence.py`。

| 退修項 | 修正位置與做法 | 回歸（記憶體與磁碟；PG） | `b642a720` | 修正後 |
| --- | --- | --- | --- | --- |
| 1 日誌複本被當成可信而雙付 | `ports._change`、`_trusted`、`_identity`。每次提交都換新標記檔，標記記下提交前日誌檔的 inode 與變更時間，同一筆提交再把標記檔的 inode 與變更時間寫進日誌。兩者都由系統設定，複本帶不走，因此不再有「未完成」的標記。有資料而無標記也不可信 | `journal_copied_at_any_moment`（文字匯出、A 認領提交前、另一申請提交後）；同名 3 種 | 送出 A、B | B 回 `refund_reconciliation_required`，A 查回，借貸各 40。之後的新申請照常首送 |
| 1 的保留行為：程序中斷 | 提交前或提交後終止的程序，原檔仍可自證 | `process_that_stops_around_a_journal_commit`，以子程序在兩個時點實際終止 | 未列為重現 | 原檔不誤標待查，同一時點的複本全部待查 |
| 2 還原後超退 | `service._check_remaining`。日誌改記付款、金額與幣別，不再只存雜湊。試算、申請、出款都扣除業務庫已遺失而日誌記為已送出或待查的退款。庫內仍在的案件只算一次 | `store_lost_still_reduces`、`doubtful_refund_the_store_lost`、`not_paid_beyond_the_payment`；`payouts_the_restored_store_lost` | 可退 105，實收 130 | 可退 65，90 回 `refund_amount_exceeds_payment`，30 可正常出款。還原前已核准的 90 也不得送出 |
| 3 同款同額錯綁 | `service._provider_reference`、`_names_refund`、`_fits_terms`。送給付款端的 `reference` 改為「原付款/退款」，查詢結果須原樣帶回，才可在沒有原鍵紀錄時綁定 | `transfer_of_a_lost_refund`（B 確認、B 失敗）、`only_repeats_the_terms`；同名 2 種 | 第一案記入 `receipt-b`，或變 `failed` 後可再以 C 出款 | B 不綁鍵、不入帳、不解除待查，C 被拒。A 查回並記 `receipt-a` |
| 4 同一回執兩張傳票 | `service.finalize` 的 `receipt_is_free`。送出前先讀日誌中他筆的回執，最終交易內再比對業務庫。衝突時留待查並寫稽核 | `journal_was_gone_after_the_submission`、`only_the_journal_remembers`、`two_commands_with_one_receipt`（首次、查原）；`shared_receipt`、`two_processes_with_one_receipt` | 兩張各 40 | 一張 40，另一筆 `reconciliation_required`。重播結果相同且日誌不記該回執。取得自己的回執後可入帳 |
| 5 已明確未送出仍不能駁回 | `ports.withdraw`。日誌遺失時，依業務庫原鍵與付款端對該鍵的 `not_submitted` 補記撤回 | `attested_key_can_be_decided_on`（reject、request_changes、approve）、`without_the_providers_word`；同名 3 種 | `refund_result_pending` | 可駁回後重新申請，或重核後以 A 合法送出一次，換 B 被拒。沒有證明時仍不得駁回 |
| 6 拒付後原筆查不回 | `service._execute_refund`、`finalize`、`receive_refund_webhook`。拒付只擋新出款。已有送出紀錄或無法證明未送出時，先查原 | `dispute_after_a_restore`、`callback_settles`、`disputed_payment_gets_no_new_payout`；`dispute_before_the_first_lookup`（日誌保留、遺失 × 查詢、回呼） | `payment_not_refundable`，零查詢，回呼被隔離 | A 查回並只入帳一次，付款仍為 `disputed`，B 被拒。日誌記得原鍵時，正確回呼也可入帳 |

盤點第 6 項同類路徑時另修一項。業務庫還原到**核准前**，接著收到拒付，舊版既不能核准也不能駁回，原案永遠查不回。現在可能已送出的退款遇拒付仍可核准以便查原，任何新出款在執行時再擋。該輪未涵蓋付款人資格不符，由第四輪第 2 項補上。從未送出的退款遇拒付，核准仍回 `payment_not_refundable`。回歸為 `before_the_approval_does_not_hide`（2 種）與 `never_sent_is_not_approved`。

沿用測試有三處調整：

- `two_unkeyed` 原本斷言兩筆都查不回。現在付款端可指明退款，改為原案查回、另一筆仍被拒。
- `process_that_stops` 原本改寫標記內容來模擬中斷，改為實際終止子程序。
- 兩個直接呼叫假付款端的 PG 測試改傳新的 `reference`。

## 第二輪獨審退修

新測試先放到 `1aa2c4e7` 的獨立副本執行，再跑修正版。舊版結果：記憶體與磁碟日誌 25 敗 60 過，PG 16.2 真實 dump 還原 14 敗 26 過，失敗都是下表缺陷。修正版依序 85 過、40 過。測試在 `test_ux5_refund_restore_identity.py` 與 `test_ux5_finance_restore_drill.py`。

| 退修項 | 修正位置與做法 | 回歸（記憶體與磁碟；PG） | `1aa2c4e7` | 修正後 |
| --- | --- | --- | --- | --- |
| 1 撤回送出標記的退款在還原後不占用同額 | `ports._hold_unsent`。日誌不可信或只查模式時，所有未送出的列都標待查，不再只限無鍵者 | `withdrawn_key_may_have_been_sent`：直接申請、先駁回 × 標記檔、只查模式 × 記憶體、磁碟，共 8 種；`withdrawn_key_restored_with_its_journal`，4 種 | 同額新案可申請，獨審實測送出 A、B | 申請與駁回都回 `refund_result_pending`，換 B 被拒。A 查回後解除，累計只送 A，借貸各 40 |
| 1 的保留行為：A 從未送達 | `claim_for_submit`、`withdraw`、`reserve`、`record_known` 與 `service.can_retry_absent`。待查而未送出的列，仍可憑付款端對原鍵的 `not_submitted` 重送或退回覆核 | `withdrawn_key_that_never_arrived`：日誌還原、只查模式、較舊、遺失 × 核准時是否在只查模式 | 8 種有 5 種不能重送或駁回 | 8 種都可用 A 重送一次，或駁回後以 B 首送一次 |
| 2 已駁回案永久占用同額 | `service._check_same_amount`。駁回是終態，且當時已有未送出的依據，所以只在日誌明記已送出時占用 | `rejected_refund_keeps_its_amount_free`：日誌完好、遺失、只查模式、搬移 × reject、request_changes × 從未送出、曾撤回，共 16 種；PG 為後三種日誌，共 12 種。`journal_knows_as_sent` 驗仍須占用 | `refund_result_pending` | 可重新申請並只送 B 一次 |
| 3 紀錄補正 | 見「限制與待接回」的兩項 | 正式 service 探測 | 漏列 | 已列入 |

盤點同類路徑時另發現一項雙付，一併修正。業務庫還原到申請之前，日誌還原到申請之後、送出之前，原案只剩日誌中一列未送出的紀錄，舊版不占用同額。在 `1aa2c4e7` 實測送出 A、B 各 40，還原庫借貸只有 40。現在業務庫已無原案時，待查列也占用同額。回歸為 `refund_only_a_restored_journal_remembers`（4 種；PG 2 種）。日誌可信時不受影響。

已駁回案的信任範圍：本卡之後的駁回都須有未送出的依據。首次部署前的駁回沒有日誌可核對，沿用舊版結果，不占用同額。

## 首輪獨審退修

同一份新測試先跑 `43efdc34` 再跑修正版。舊版除下表註明者外，都是因該缺陷失敗，不是缺套件或 fixture 錯誤。記憶體測試在 `test_ux5_refund_restore_identity.py`，PG 16.2 測試在 `test_ux5_finance_restore_drill.py`（真實 dump 還原，第 1 至 3 項）與 `test_ux5_postgres_persistence.py`（第 4、5 項）。

| 退修項 | 修正位置與做法 | 回歸（記憶體；PG） | `43efdc34` | 修正後 |
| --- | --- | --- | --- | --- |
| 1 同額占用失效 | `service._check_same_amount`。試算、申請、出款都同時看業務庫與日誌。已送出、待查或沒有紀錄的同額案會擋下新案與已核准的兄弟案。申請案被還原抹掉時，日誌仍占用該金額。可能已送出的退款也不得駁回，以免釋放金額 | `restored_refund_still_occupies`、`refund_the_restore_removed`、`approved_sibling`、`cannot_be_rejected`；`restored_approval_still_occupies`（日誌保留、遺失） | 同額新案可申請 | `refund_result_pending`。原鍵查回後解除，第二筆同額與其他金額可正常出款 |
| 2 舊日誌當首次出款 | `ports._change`、`_trusted`。日誌旁的 `refund-dispatch.mark` 記下代數與檔案變更時間（ctime），第三輪已改為雙向互指。單檔、整個目錄或搬移後的還原都會對不上，此時所有無鍵退款持久待查。只查模式對舊列也同樣標記 | `restored_to_before_the_payout`（4 種還原）、`lookup_only_mode_marks`；`journal_from_the_same_backup`（3 列） | B 送出，或 `held=False` | 只送 A，B 回 `refund_reconciliation_required`。還原後新申請的退款照常首送 |
| 3 錯筆入帳 | `service._names_refund`、`_fits_terms`、`_fits_receipt`、`_receipt_is_free`。業務庫或日誌沒有原鍵時，付款端回覆須帶原付款、金額、幣別，且全部相符（第三輪起另須指明退款）。回執須與本筆已知回執一致，查詢與送出得到的回執也不得屬於他筆。通知回呼已指明退款，核對金額與本筆已知回執 | `receipt_of_another_refund`、`does_not_name_its_transfer`、`two_unkeyed`、`changed_receipt`、`already_booked_for_another`；`receipt_of_another_refund`（一般、只查） | 40 元案記入 `receipt-b` | 不綁鍵、不入帳。各自的原鍵仍可查回，入帳 40 與 10 |
| 4 送出途中被重送 | `ports.sending`。同一付款的查原、認領、送出與寫回由跨程序檔案鎖互斥，程序死亡時由系統釋放 | `while_another_command_is_sending`；`refund_in_transit`、`process_that_died_while_sending` | A 查兩次、送兩次 | 第二個命令回 `refund_result_pending`，A 查一次、送一次。程序被終止後，原鍵憑 `not_submitted` 可再送 |
| 5 確認未寫入日誌 | `service._note_refund_result`。業務庫提交後依其內容補寫日誌，同命令或同事件重播時再補一次。送出後日誌全斷也先保留結果 | `confirmation_the_journal_missed`、`confirmation_the_store_lost`；`journal_missed_..._after_a_restart` | 重播成功但 `held=False`、回執為空 | 重播後 `held=True`、回執已補，不再查詢、不重送、不重記帳 |

舊版結果：記憶體 26 敗 18 過，其中 1 敗是單元測試用到新方法 `note`，不列為重現。另 3 個測試只驗新日誌標記，舊版不適用。PG 還原 6 敗 1 過，過的是日誌不存在加只查模式。PG 持久化 3 敗 1 過，過的是程序死亡後恢復，屬保留行為。

`b473c8a8` 的 `recovery` 全套曾有 3 敗：回呼也檢查回執是否屬於他筆，誤擋共用同一測試回執的正常退款。`e4f9b6cf` 改為只在查詢與送出時檢查。

演練腳本改為六列各用一份送出後日誌的獨立複本，並逐列輸出業務庫借貸。

承接 `53a63047` 時已先修三項，仍由原測試覆蓋：核准提交後才預留日誌、業務庫已存原鍵卻不能憑證明重送、重新核准時漏帶原鍵。

## 六列結果

隔離 PostgreSQL 16.2，每列為同一筆 TWD 40。A、B 是 `provider-key-1`、`provider-key-2`。次數包含還原前的第一次送出。

| 還原版本 | 重試 | 基準：查詢／送出 | 修正後：查詢／送出 | 分錄 | 修正後結果 |
| --- | --- | --- | --- | ---: | --- |
| approved | A | A、A／A | A、A／A | 1 | `accounting_adjusted` |
| approved | B | A、B／**A、B** | A／A | 0 | `provider_idempotency_key_mismatch` |
| submitted | A | A、A／A | A、A／A | 1 | `accounting_adjusted` |
| submitted | B | A／A | A／A | 0 | `provider_idempotency_key_mismatch` |
| reconciliation_required | A | A、A／A | A、A／A | 1 | `accounting_adjusted` |
| reconciliation_required | B | A／A | A／A | 0 | `provider_idempotency_key_mismatch` |

業務庫與日誌都遺失時，approved 換 B 查詢 A、B，送出仍只有 A，結果 `refund_reconciliation_required`。接著用 A 查回，累計送出仍一次，分錄一筆。借貸合計各 40.000000。

## 驗收對照

命令皆以 `PYTHONPATH="$PWD/apps/api/src:$PWD"` 從 repo 根目錄執行。

| 驗收項 | 測試與修改位置 | 結果 |
| --- | --- | --- |
| 基準重現 | `pytest --runxfail tests/modules/recovery/test_ux5_finance_restore_drill.py::test_approved_restore_changed_key_must_never_pay_twice`，在 `e0506c1a` | 退出 1，`DuplicateApprovedRefund`，查詢與送出均為 A、B。`scripts/recovery_drill.py --source finance` 的 `refund_duplicate_detected` 為 true |
| 六列最多出款一次 | `test_ux5_finance_restore_drill.py`；記憶體版 `test_six_row_restore_matrix_in_memory` | 檔案共 64 過；六列全過，每列使用獨立日誌並核對借貸 |
| 查無不等於未送出 | `test_approved_restore_without_journal_or_lookup_only_stops_changed_key`、`test_a_new_approval_carries_the_stored_key_into_a_lost_journal` | 通過，零次新送出 |
| 正常首次、查原、未送出恢復、AML 重查、職責分離 | `test_a_stored_key_the_provider_never_received_can_be_sent_once_more`、`test_ux5_refund_guards.py`、`test_explicit_failure_and_dispute_and_sod_regressions` | 通過 |
| 重啟、並行、同鍵重播 | `test_ux5_postgres_persistence.py`，各命令用獨立 repository，重啟為 PG immediate stop | 55 過，出款與分錄各一次 |
| 移除 strict xfail | `test_ux5_finance_restore_drill.py` 已無 `DuplicateApprovedRefund` | 原防重斷言實跑通過 |
| 同候選快檢、完整 CI、Codex 獨審 | 候選流程 | 待交審後執行，本紀錄不代填 |

## 回歸

每列獨立程序執行，`PYTHONPATH="$PWD/apps/api/src:$PWD" python3 -B -m pytest -p no:cacheprovider -q --tb=short <範圍>`。

| 範圍（均在 `75979214`） | 退出碼 | 通過 / 失敗 / 略過 / xfail |
| --- | --- | --- |
| `tests/modules/finance_control`，含 PG 持久化 | 0 | 397 / 0 / 0 / 0 |
| `tests/modules/recovery`，含財務還原 | 0 | 959 / 0 / 19 / 0 |
| `tests/modules/refund`、`tests/modules/bonus` | 0 | 38 / 0 / 0 / 24 |
| `tests/diagnostics/*financ*.py` | 0 | 76 / 0 / 0 / 0 |
| `qa` 的 v4 finance、v4 recovery、v4 analytics、v5 ledger、UI registry | 0 | 86 / 0 / 0 / 0 |
| `qa/test_ux_v5_ops.py` | 0 | 24 / 0 / 0 / 0 |
| `tests/modules/aml_cft` | 0 | 245 / 0 / 0 / 0 |
| `tests/modules/service_cases` | 0 | 375 / 0 / 0 / 0 |
| `tests/modules/analytics` | 0 | 404 / 0 / 0 / 13 |
| `tests/modules/ux5_ledger` | 0 | 51 / 0 / 0 / 0 |
| `tests/modules/ux5_subscription` | 0 | 107 / 0 / 0 / 0 |
| `tests/modules/finance`、`contracts_entitlements` | 0 | 183 / 0 / 0 / 0 |
| `python3 scripts/recovery_drill.py --source finance` | 0 | `status=passed`，`refund_duplicate_detected=false` |

`ux5_ledger` 與 `ux5_subscription` 有同名測試檔，放在同一程序會在收集時報錯，須分開執行。第三輪另在本機跑 `scripts/run_quick_checks.py --base origin/dev --candidate HEAD`，版本 `ea1e6150c1c112703ccc1abaeea9cfd6139945c6`，**整體退出 1**。34 組中 33 組通過，`finance` 組 91 過、1 敗、2 錯。失敗點是 `test_a_stopped_database_is_an_outage_and_not_an_empty_list` 重啟 PostgreSQL 時 `pg_ctl start` 失敗，另兩個錯誤是資料庫未啟動的連帶結果。該組測試與其產品碼均不在本卡變更內，同 SHA 單獨重跑 94 過、退出 0。當時的伺服器日誌已隨暫存目錄清除，根因未證實。同 SHA 快檢以 PR 的 hosted 結果為準。

退款的 12 項 xfail 是母卡既有待辦（G2 至 G22），本卡未增減。

## 限制與待接回

- **上線前須把日誌放在持久的本機磁碟區**，連同 `.mark` 與 `.senders` 由所有 API 程序共用，並與業務庫分開備份。
- **兩種還原偵測不到**：整個區塊裝置的快照，以及把原目錄改名移開、之後再改名移回。兩者都保留原檔的 inode 與變更時間。這類還原須先設 `LONGHAO_REFUND_LOOKUP_ONLY=1` 再啟動任何程序。
- 程序若在 SQLite 寫入日誌檔的途中終止，會留下 hot journal，下次開啟時的回復會改變日誌檔的 ctime。此時所有未送出的退款都轉為待查，正常首次出款也回 `refund_reconciliation_required`（第四輪審查以 cache spill 加強制結束模擬）。只有提交前或提交後終止的程序可以自證。
- 複製日誌、以備份覆寫，或變更日誌、標記檔的權限，都會被當成還原。已核准未送出的退款會全部待查，屬刻意的保守處理。
- **業務庫與日誌一起還原到退款申請之前，不在防重範圍。** 兩邊都沒有原案的紀錄，以相同內容重新申請會再出款，實測送出 A、B 各 40。這種還原須先以付款端紀錄核對還原時點之後的退款，再開放申請。
- 已確認出款的退款，若業務庫還原到申請之前，日誌會扣住該金額，但原案已不存在，無法以原鍵查回或補記分錄，須人工補帳。沒有系統入口，請 steward 決定。
- 付款端已明確回覆 `failed` 的退款，若業務庫還原到申請之前，日誌仍記為已送出，同額申請會一直回 `refund_result_pending`，該金額也會一直從可退餘額扣除，沒有解除入口。請 steward 一併決定。
- 日誌先於業務庫寫入。申請在兩者之間中斷會留下沒有原案的紀錄，日誌可信時不影響。之後若日誌被還原或開過只查模式，該付款的同額申請也會待查，金額同樣從可退餘額扣除，解除方式同上。
- 已駁回案若日誌還原到鍵仍記為已送出的時點，仍占用同額，因為日誌明記已送出。
- 待查而從未送出的退款沒有解除入口，也不能駁回。有原鍵者例外，付款端明確回覆未送出後即可重送或駁回。日誌遺失、只查模式期間新申請，以及首次部署時已存在的未送出退款，都屬此類。需另定具名核對程序，請 steward 決定。
- **付款端契約請 steward 核定**：`reference` 的內容由原付款識別改為「原付款識別/退款識別」，共 73 字元。付款端須保存，並在查詢結果原樣帶回，連同金額與幣別。`RefundProviderResult` 的三個欄位仍為選填，`submit` 簽章與 OpenAPI 均不變。付款端若不帶回，日誌遺失後連原鍵也不能入帳，只能待查。若付款端有長度限制，須另定可逆的短識別。
- 付款端對不同退款回覆同一回執時，後到者停在 `reconciliation_required`，須由付款端更正或以具名回呼確認。具名回呼沿用既有規則，不因回執與他筆相同而隔離。
- 同一付款的退款一次只處理一筆，不同金額同時執行時，後到者會收到 `refund_result_pending`，稍後可重試。
- 業務庫還原到核准前時，退款回呼仍會隔離，因為傳票還沒有覆核人。覆核人核准（含只查原）後，可用原鍵查回；日誌保留時，新的回呼也可入帳。
- 只查原的核准若沒有人知道原鍵，會停在待查，與其他無紀錄的退款相同。
- 付款端沒有給回執的退款，`provider_refund_ref` 留空，畫面顯示「—」。部署前已以自製識別入帳的舊資料無法與真回執區分，未回頭修改。
- 以上均為合成身分與假付款端。S16.1 至 S16.3 畫面、UC-16 營運驗收、Windows 原件、政策核定及兩項 required_acceptance 仍屬母卡。

---

以下為 UX5-OPS-DEV-29 的歷史紀錄，其中 approved 換鍵的風險已由上文修正。

# UX5-OPS-DEV-29 財務還原演練

接回 UX5-OPS 的 G17（G-N01、G-E02）。本機 PostgreSQL 16.2 的合成演練確認一項未解風險。**核准後、送出前的備份若遺失退款鍵，換鍵重試會再出款。** 請 Supervisor 交 UX5-REFUND 接回，協調持有 `finance_control/service.py` 的 UX5-REFUND-DEV-6。本卡不改產品、不登錄母卡驗收，也不取代 #670。

## 如何重現

從 repo 根目錄執行。最小測試會建立相同的隔離資料庫，輸出 xfail 的查詢與送出紀錄。

```sh
export PYTHONPATH="$PWD/apps/api/src:$PWD"
python3 -m pytest -q -rx tests/modules/recovery/test_ux5_finance_restore_drill.py::test_approved_restore_changed_key_must_never_pay_twice
python3 scripts/recovery_drill.py --source finance
```

`status=passed` 與退出碼 0 表示備份還原完成。換鍵安全性另看 `refund_duplicate_detected`（本次 true）及 `refunds.approved.changed`，不得據此放行退款。每列從同一假付款端已收原請求的歷史獨立開始，使用不同命令冪等鍵。A、B 分別是 `provider-key-1`、`provider-key-2`。表中次數包含第一次送出，金額均為同一筆 TWD 40。

| 還原版本 | 重試 | 累計查詢 | 累計送出 | 結果 |
| --- | --- | --- | --- | --- |
| approved | A | 2（A、A） | 1（A） | 已調帳 |
| approved | B | 2（A、B） | 2（A、B） | 兩筆假付款，還原庫僅一張傳票 |
| submitted | A | 2（A、A） | 1（A） | 已調帳 |
| submitted | B | 1（A） | 1（A） | 拒絕換鍵 |
| reconciliation_required | A | 2（A、A） | 1（A） | 已調帳 |
| reconciliation_required | B | 1（A） | 1（A） | 拒絕換鍵 |

1. `_refund_backups` 用 `Durable`、正式 `PostgresRepository` 與 `FinanceControlService` 建立已付款發票及核准退款，備份 approved。第一次以 A 執行，假端收到款項指令時在回覆前備份 submitted，逾時寫回後備份 reconciliation_required。假端隨後確認 A。
2. 還原 approved 後，`execute_refund.prepare` 看到空的 `provider_idempotency_key`，將呼叫端的 B 寫入。第二階段只查 B，查無便送 B。原付款、幣別及金額均相同。另兩個還原點已保存 A，換鍵先報 `provider_idempotency_key_mismatch`。
3. 建議由服務依租戶、退款識別及不可變核准版本固定付款鍵，首次執行與災後重試都驗證同一鍵。既有未綁鍵資料須以獨立紀錄核對原筆，無法證明時限查原及人工對帳，禁止憑新鍵查無即送。修正後重新跑六列及未知結果重試，移除只捕捉 `DuplicateApprovedRefund` 的 strict xfail。其他例外仍失敗，意外通過也會令套件失敗。

## 驗證範圍

| 項目 | 原始碼與實測 |
| --- | --- |
| 入口 | 基準 `cd2aae3afd514c33dc0ace52c0a6bfc90af3cece` 的 `scripts/recovery_drill.py --source finance` 退出 2。現由同一 main 及 SOURCES 分派至 `scripts/recovery_finance_drill.py`。原三種來源無行為調整。 |
| 資料與權限 | 沿用兩個 PostgreSQL 測試檔的來源 fixture，套用 numbered migrations、M14/001、finance-control-persistence 與 spending-persistence 提案。只有來源初始化沿用範本。每次還原都以 pg_dump -Fc 與 pg_restore --single-transaction 寫入新空庫。逐一比較 35 張 finance 表的筆數、numeric 欄總額與完整列摘要，逐傳票查借貸，完成版一張傳票兩行，借貸各 40。還原後以無權角色、其他租戶操作付款和退款均拒絕（403、404）。 |
| 供應商 | `_supplier` 透過掛載的 HTTP 端點重送同一放行命令。庫外日誌與假付款端保留，放行前版本只查原筆，完成版回放原回執，均為 paid、同一指令、累計一次。另將日誌也回退並啟用只查模式，結果 unknown、payment_terms_unproven，累計仍一次。 |
| 故障 | 共用 _damage、_verify_manifest 與 SHA-256。損壞或遺失 dump／balances、版本不符皆於建庫前失敗。預建 finance schema 製造真實還原衝突，查 core、finance 無殘表並刪除失敗目標。逐例比較前後資料庫清單。缺工具退出 1。 |

只在私有 Unix socket、臨時日誌及合成身分下執行，未使用真實付款服務、正式資料或手動指定 DSN。無 UI、契約、migration 或 CI 設定變更。外部付款端查原能力、日誌獨立保存、正式備援目標及跨模組還原仍待原卡驗收。治理 PG 仍限 hosted。

## 執行紀錄

本次首次交審，程式與測試固定於 `de3b1f33ec90011b55e24ddc34cb108c823c3dd6`，後續僅補本紀錄。兩個財務既有套件及其他來源在開發期間執行，未改其測試與產品。候選完整 SHA、同版快檢與 PR 由交接紀錄對照。下表依序列通過、失敗、略過、預期失敗。CLI 每次算一例。

| 命令 | 退出碼 | 通過 / 失敗 / 略過 / xfail |
| --- | --- | --- |
| `PYTHONPATH=apps/api/src:. python3 -m pytest -q -rx tests/modules/recovery/test_ux5_finance_restore_drill.py` | 0 | 13 / 0 / 0 / 1 |
| `python3 scripts/recovery_drill.py --source m10` | 0 | 1 / 0 / 0 / 0 |
| `python3 scripts/recovery_drill.py --source people` | 0 | 1 / 0 / 0 / 0 |
| `python3 scripts/recovery_drill.py --source governance` | 1 | 0 / 1 / 0 / 0，hosted_postgres_required |
| `python3 scripts/recovery_drill.py --source finance` | 0 | 1 / 0 / 0 / 0，含換鍵重複警示 |
| `PYTHONPATH=apps/api/src:. python3 -m pytest -q tests/modules/recovery/test_ux5_{,people_,governance_}restore_drill.py` | 0 | 60 / 0 / 8 / 0，治理 hosted 限制 |
| `python3 -m pytest -q tests/modules/finance/test_ux5_spending_postgres.py` | 0 | 46 / 0 / 0 / 0 |
| `python3 -m pytest -q tests/modules/finance_control/test_ux5_postgres_persistence.py` | 0 | 27 / 0 / 0 / 0 |
| `git diff cd2aae3 --check` | 0 | 差異檢查通過 |

既有三檔初跑未設 PYTHONPATH，退出 2，收集錯誤 3、實跑 0。指定此工作樹的 API 後重跑如表。快檢使用 `PYTHONPATH="$PWD/apps/api/src:$PWD" python3 scripts/run_quick_checks.py --base cd2aae3 --candidate HEAD`。完整 CI 在 Codex 獨審後由候選流程啟動。
