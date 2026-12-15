# PR #123 原始設計與現有匯出的對照

原始規格固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`；現有 PR #121 設計匯出位於 `docs/ux-v5/`，版本 `1797255766-7f64`。本次從原始 JSON 逐段對照步驟、結果、交接、證據及指標，不把畫面索引當完整功能。

## 實質遺漏：UC-11-C

原始規格有199段例外，PR121的structure合計198；UC11少一段。這是設計轉錄的遺漏，不能解讀成使用者刪除需求。

| 觸發 | 阻擋與結果 | 負責處理 | 允許恢復的條件 |
|---|---|---|---|
| 只有費用潛力、無新增服務需求 | 結束本次親帶升級評估，原服務持續 | 不自動另建調價案；僅另有合格下期報價／續約事件、資料用途及聯絡依據才連S13.2 | 保留本次S04結束原因；新報價工作須有自己觸發與版本，不偽稱服務升級 |


本次已把此條完整帶入 UX5-OPPORTUNITY 工作包與 flow ledger，並把canonical任務的exceptions_in_scope改回原稿18。PRICING同步保留進案來源／用途／聯絡依據。歷史Claude匯出與SHA256SUMS保持原件；不能為修文件直接改歷史設計的hash。

## 次要 CTA 不能只看畫面摘要

PR123 的58個模組畫面共有198個action；另有2個共用畫面6個action，合計204。部分PR121文字畫面只保留第一個CTA的確認摘要；逐字比對有146條模組action的完整後置句未出現在該畫面文字。這是摘要層級的差異，不等於已證明產品缺146功能。

本次screen-acceptance.json完整保留60個模式的460個欄位及204個action之啟用／送出後條件。Worker實作主要與次要CTA時必須按此契約和原稿判斷，不能只照匯出畫面的第一顆按鈕。

## 規格與政策權威

最新使用者明確決定、公司核定政策、API/schema、DB及驗收仍按 docs/19-document-control.md 分工。本次恢復原稿不等於替公司核定費率、期限、簽署方法或正式供應商配置。PR123仍是開啟中的歸檔PR；可讀固定SHA完成開發，不要等檔案合併才停工，也不得將其文檔CI算成產品交付。

來源：[PR123原始結構](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/Structured_Design_Data.json)；[PR121匯出結構](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/docs/ux-v5/structure.json)；[PR121 UC11文字](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/docs/ux-v5/text/UC_11.txt)。
