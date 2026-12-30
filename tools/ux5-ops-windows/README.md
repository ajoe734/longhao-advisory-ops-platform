# UX5-OPS Windows 驗收

在 G17 與 G18 經核對後，由收證人員在 GitHub Actions 選取
`UX5 OPS Windows Edge evidence`。選用已審查且含本工具的 ref，
`product_sha` 填入受測的完整 dev 合併 SHA。確認工作流已在預設分支可供 dispatch。
工具與產品分別 checkout，收據保留兩個 SHA。只使用合成測試環境與本機回環位址。
本 VM 不啟動瀏覽器或服務。

```sh
node --test tools/ux5-ops-windows/test_ops.mjs
python3 -B tools/ux5-ops-windows/test_receipt.py
```

上述離線檢查只驗證命令與收據防線。Windows 作業才實際啟動 Edge，
執行 [七組操作](../../apps/admin/tests/ux5/UX5-OPS/journeys.mjs)，
無權讀取須依序保留恢復清單、資安事件清單、個資請求三張拒絕畫面。其餘涵蓋投遞未知查原與異人結案、供應商退出、資安圍堵與保全、
個資補正、演練退回、失敗後改點還原及獨立驗證。
只在 fake channel 預置已接受的原結果。關閉測試服務後核對原通路與原鍵查詢恰好一次、未重送、原案保存同一參照。核對 receipt.json 的 cases.delivery.provider，缺證或不符均失敗。
角色、保存期限、備援目標與通報政策仍待核定。

下載 `ux5-ops-<run_id>-<attempt>` 後核對工作流結論、日誌中的收據 SHA-256、
receipt.json 的 product、tool、run、attempt 和案例狀態。人工逐張確認
1440×900 畫面文字、遮蔽、操作結果與裁切。失敗也可能上傳部分檔案。
這些截圖不證明 PostgreSQL 還原、實際出款或外部供應商整合成功。
