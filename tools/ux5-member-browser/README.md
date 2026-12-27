# UX5-MEMBER-DEV-13 四畫面驗證

PR #668 的 GitHub 託管工作 `UX5 member assembled browser` 檢出 PR head，在一次性副本套用 `database/proposals/ux-v5/member/complete-flow.patch` 並編譯管理端。僅允許同庫任務分支往 dev 的 PR。測試使用合成授權及資料，瀏覽器僅連到該 runner 的 loopback，禁止連到外部服務。VM 不開伺服器或執行瀏覽器。

在乾淨組裝副本且已安裝 API 與測試依賴時，離線檢查使用下列命令。保持 MEMBER_CAPTURE 未設定。

```sh
PYTHONPATH=.:apps/api/src:tests/modules/member_portfolio python -m pytest -q tools/ux5-member-browser/test_receipt.py
node --test tools/ux5-member-browser/test_member.mjs
```

離線驗證核對 M02 會員本人、M05 分析師的來源快照、私人交付、未取得成交證據與其他會員拒絕。只有 hosted 工作能提供畫面原件。成功後下載對應 run 的 `member-<完整 head>-<attempt>`，核對 receipt.json 中的 head、套用後 git write-tree、run、attempt、決策與版本，以及每張 PNG 的 SHA-256。原件保留 14 天，需由驗收方依母卡流程保存。

| 1440×900 zh-TW 原件 | 操作與核對 |
|---|---|
| S09.1 | 會員開啟親帶契約，核對可使用與版本 |
| S09.2 | 展開啟用條件抽屜 |
| S10.2 | 檢視交付回執，提交一次本人採納，核對執行狀態未知、未獲成交查閱授權且報酬為空 |
| denied、recovered | 換至另一會員確認無該案，再切回原會員重新讀取採納結果 |
| S10.1 | 分析師進入該決策案，核對同一來源快照 |

瀏覽器僅准一筆採納 POST，核對 If-Match、冪等鍵及 executed_at 為 null。回讀版本須只增一版。缺圖、錯版或測試失敗均不可作通過證據。這組畫面只涵蓋上述操作，無法替代正式環境、供應商或母卡驗收。
