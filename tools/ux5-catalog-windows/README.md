# UX5-CATALOG-DEV-16 · Windows 合成收證

接回 UX5-CATALOG。基底 `04403c090d633c0a865cdd1f23fa7d3928461351`，受測產品固定為 [#654 合併版](https://github.com/ajoe734/longhao-advisory-ops-platform/tree/313f3a1fdd0eb69b8635773cbe96caff33ff767c)。依 [原驗收紀錄](../../tests/modules/catalog/ux5-catalog-acceptance.md)、[UC-02](../../docs/ux-v5/text/UC_02.txt)、[S02.1](../../docs/ux-v5/text/S02_1.txt) 與 [S02.2](../../docs/ux-v5/text/S02_2.txt) 核對。產品的 `apps/admin/tests/catalog-layout.test.mjs` 留存全頁原圖，補測以同版 `catalog-host.mjs#backend` 走建置後的 App 與正式 HTTP handler。下表列收證要求，實際結果以同一輪兩瀏覽器的收據為準。

| UC-02 | 主案檢查點 | 補測動作與判定 |
| --- | --- | --- |
| A-N01 | S02.1-source、S02.2-denied、S02.1-sync-unknown | 產品、研究、法遵依序決定。核定不代替分析師確認。原筆兩次查同步由無回執轉會員可見，沒有再核定 |
| A-E01 | S02.1-quarantined、S02.2-quarantined、S02.1-repaired | 另測展示權、費用、交易證據缺漏時禁止送審。補證另版核定，保留舊件 |
| A-E02 | S02.2-returned-schedule 僅涵蓋排程 | 研究退回附理由，產品修改說明，原 Pool 另版重送與核定 |
| B-N01 | S02.2-risk | 風險調高，未備方案擋下。核定後僅交接受影響服務與待簽件 |
| B-E01 | S02.2-copy-1/2、S02.1-copy-1/2 | 純說明修正另版核定，無全員重評 |
| B-E02 | S02.1-recheck、S02.2-recheck | 處理未決先暫停，研究重查後核定處理計畫，個案待決仍未恢復 |
| C-N01 | S02.2-limited、S02.2-resumed | 新售與既有服務分別處理，僅恢復指定有效服務，過時訊號不補發 |
| C-E01 | S02.2-limited | 研究確認之前仍受限，確認後由法遵主管另決 |
| C-E02 | S02.2-resumed、S02.2-no-active-services | 已終止或退訂者不恢復，核對原決定及排除清單 |

| 畫面 | 原圖與文字依據 |
| --- | --- |
| S02.1 待審 | S02.1-source 另取 pending-review，待核定版本、必要資料齊備 |
| S02.1 資料暫不可得 | performance-unavailable，來源資料載入失敗、最後可靠時點。沿用 catalog-subflows 的績效缺值投影，禁止以零代替 |
| S02.1 來源未驗證 | source-unverified，缺展示權、績效費用口徑及交易證據，禁止送審 |
| S02.1 暫停新訂閱 | new-subscriptions-limited，既有服務待人工評估、歷史可查 |
| S02.2 可核定 | approvable，法遵可選核定或退回，核對差異與影響 |
| S02.2 來源改變 | source-changed，送審後來源已變更，舊件不能核定，保留 409 |
| S02.2 權限不足 | denied，只顯示審查摘要。另由缺 scope 身分讀服務影響，保留拒絕狀態 |
| S02.2 同步未知 | 原產品由 S02.2 核定，S02.1 的 ListingOverview 顯示 sync-unknown 與查原目錄同步。並取同筆 S02.2 核准摘要及查回前後原圖，區分畫面位置 |

本卡不更動產品、測試、契約、migration 或公司設定。正式身分、外部固定實作、供應商與公司政策仍待驗。母卡依獨審與同版結果處理 `operational_acceptance_sha` 和 `ux_v5_acceptance_report`，本工具不登錄驗收。
