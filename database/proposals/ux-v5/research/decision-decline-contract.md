# UC-06-C｜不採用時同步停止決策案與取鎖順序（M05／M06／M07 介面）

UX5-RESEARCH W06、UC-06-C 步驟 5 的現行契約。原先提議新增 `close_from_research`，沒有採用。不採用只有 `DecisionInbox.act` 的 `decline` 一條路徑，資料表不變。

## 行為

- 研究主管，或 M06 目前受派的分析師，可以在決策頁 `decline`，或在研究頁「不採用」。研究頁先以同一個 `act` 結束決策案，再結束 M06 覆核案。
- M07 有版本為 `signature_pending` 或已簽時，兩個入口都拒絕。待查須先查原簽署，已簽須走正式撤回或更正。
- 決策案已結束而 M06 暫時失敗時，回 503。同人、同鍵、同理由、同 `If-Match` 重送會補完結案，稽核仍各一筆。
- 會員案只有原命令可以這樣續跑，一般讀取維持 404。

## 取鎖順序

所有路徑依同一順序取得，後面的不得反向取前面的：

`事件轉送 → M13 客服 → M08 發布 → M07 報告 → M06 覆核 → M05 決策收件匣 → M05 候選來源`

| 路徑 | 做法 | 程式 |
| --- | --- | --- |
| 決策清單、單案、來源狀態 | 先取得 M05 快照並釋放，再查 M06、M07、M08 | `decision/service.py` `list_cases`、`get_case`、`source_status` |
| 決策命令（含派案、交接、引用研究、採用新版、不採用） | 先依順序取得，再於 M05 交易內核對版本、受派人與簽署狀態並寫入 | `DecisionInbox.act` → `ResearchState.hold` |
| 研究頁不採用 | 同上，一直保持到 M06 結案；沒有決策事件的研究也適用 | `ResearchWorkbench.step` |
| 建立報告版本 | 會員版在 M07 交易內登錄簽署包原件，所以先依順序取得 | `_create_version`、`set_publication_scope` |
| 送簽、凍結、建立版本的來源檢查 | 持有 M07，再查 M06、M05 | `DecisionResearchPort.guard`、`authorize_report` |
| 發布前核對是否已有新版 | 持有 M08，再查 M07 | `ReplacedPackageGuard` |
| 簽署整包與簽署結果頁 | 與其他 M07 端點一樣在事件迴圈執行，不與命令並行 | `research/http.py` |

### 整合事故復原與會員來源檢查

`origin/dev` 原有一組反向取鎖，已在本卡修正：

- 修正前，復原命令 `act_on_provider_recovery_case` 先持有平台儲存（`store.execute`）再查 M07；復原清單與單案則持有 M07 再讀平台儲存。兩者同時處理會員簽署時可能互等。
- 修正後，簽署類復原命令由 `RecoveryWorkbench.act` 依序取得 M07、M06、決策收件匣，再進入平台儲存。其他類別的命令不變。

`tests/modules/research/test_ux5_signature_recovery_lock.py` 檢查此順序。這項保護只涵蓋合成組裝：查詢期間仍持有這些鎖，因此 `RecoverySources` 只接受合成供應商。正式環境的網路查詢與 PostgreSQL 主機須另訂做法。

## 正式環境須補的條件

`hold_research` 以各模組儲存層的 `read` 擋住同一程序內的寫入，適用目前唯一的組裝方式（合成環境）。PostgreSQL 的 `read` 是快照，不會擋寫入。正式主機若把 M05 接到 M06、M07，須在 `DecisionInbox.research_state` 提供自己的 `hold`，依上列順序取得各模組既有的租戶 advisory lock。未提供時只有 M05 自己的規則，不會查 M07 的簽署狀態。
