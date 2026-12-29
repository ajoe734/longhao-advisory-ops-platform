# 龍好 UX v5：原始交付文件與完整設計包

設計原稿日期：2026-12-12（Asia/Taipei）。本次歸檔日期：2026-12-14（Asia/Taipei）。

這個目錄保存已交付的內部營運系統 UX v5 設計：**21 個主用例、89 個具名子流程、7 個跨部門總覽，共 96 張流程圖，以及 60 個畫面／操作模式**。完整文字、Mermaid 圖源、逐案規格、提示詞與設計資料可在本 repository 直接檢視；兩冊 PDF 及含所有檔案的 ZIP 另由下載入口提供。

## 一、四份主要文件與整包下載

| 文件 | 用途與內容 | 取得方式 |
|---|---|---|
| Longhao_UX_v5_Flowbook.pdf | 154 頁 A3 橫式流程圖冊；先看跨部門關係，再依 UC 書籤查看正常、例外、退回與恢復的具名流程。 | [Google Drive PDF](https://drive.google.com/file/d/1ka4IRoOfvlwDOgwqZgZWjmhNnPFVGbWX/view?usp=drivesdk) |
| Longhao_UX_v5_Screens.pdf | 183 頁 A3 橫式線框與操作規格；對照每個模式的欄位、按鈕、前置條件、狀態與操作結果。 | [Google Drive PDF](https://drive.google.com/file/d/1SeYCUjAPb0aeuLzeBX-ULKCvCVWwZRg5/view?usp=drivesdk) |
| [Longhao_UX_v5_Full_Spec.md](package/Longhao_UX_v5_Full_Spec.md) | 完整文字與 Mermaid 圖源，含全部用例、逐步操作、例外與成效口徑；可搜尋及逐行審閱。 | 本 repo 文字副本；[Google Drive 副本](https://docs.google.com/document/d/1fQFwTglsOYaZXxkAtJH6qDjD2UE4HDMY/edit?usp=drivesdk&ouid=101038667981636376109&rtpof=true&sd=true) |
| [Longhao_UX_v5_Design_Prompts.md](package/Longhao_UX_v5_Design_Prompts.md) | 給 Claude Design 與 Google Stitch 的主提示詞、12 個設計批次及跨流程檢查要求。 | 本 repo 原格式文件；[Google Drive 副本](https://docs.google.com/document/d/1bY7HzcGhXOnXHyXWcmHEWbo8bO3hnCel/edit?usp=drivesdk&ouid=101038667981636376109&rtpof=true&sd=true) |
| Longhao_UX_v5_Design_Package.zip | 含四份主要文件、Coverage、逐案稿及結構化資料，共 36 個檔案。 | [完整 ZIP](https://drive.google.com/file/d/1DmAEOP_Y6N8-xwe2RilwI-BcAC0e0NvU/view?usp=drivesdk) |
| [Longhao_UX_v5_Coverage.csv](package/Longhao_UX_v5_Coverage.csv) | 89 個子流程的入口、步驟數、畫面、結果、交接、證據與成效口徑，供逐案核對。 | 本 repo 原格式文件；[Google Drive 副本](https://drive.google.com/file/d/1F7uAlULDQbAYpT6jYaE-L5DWJhpVrAoX/view?usp=drivesdk) |

Google Drive 存放位置為 [Dropbox / Paul / 投顧公司 / 龍好資訊系統](https://drive.google.com/drive/folders/1_iemBXbhQ2Y8GPkH-b-7IFZqsoVp1TpC)。檔案沿用該資料夾既有存取權限，未因本索引而改成公開分享。

**GitHub PDF／ZIP 二進位附件尚未上傳。** 六份完整交付文件已在上方 Google Drive 連結；現有 GitHub 提供原稿與實際的 Drive 下載入口。本次沒有建立 GitHub release 或附件，也沒有將兩份 PDF 或 ZIP bytes 當成 Git source 檔案提交。

## 二、建議閱讀與設計交接順序

1. 先讀 [商業與 UI 原則](package/00_Business_UI_Principles.md)，理解內部系統、LegendFlow、Pantheon、公司政策與角色責任的界線。
2. 用流程圖冊理解來源事件、員工動作、系統結果及跨部門交接；用 [頁碼索引](package/Page_Index.md) 定位各 UC。
3. 對照畫面規格與 [完整文字稿](package/Longhao_UX_v5_Full_Spec.md)，審查欄位來源、操作前置條件、正常狀態及恢復方式。
4. 把 [設計提示詞](package/Longhao_UX_v5_Design_Prompts.md) 與下表指定的 UC 原稿逐批交給設計工具；不要只以主畫面或儀表板代替完整流程。
5. 依 [Coverage](package/Longhao_UX_v5_Coverage.csv) 與 [設計核對說明](package/Review_Notes.md) 審閱。表中的設計覆蓋與操作描述不等於產品測試執行結果。

| 用例原稿 | 主題 | 具名子流程 | 模組畫面／模式 |
|---|---|---:|---:|
| [UC-01](package/use_cases/UC-01_Design.md) | 網站資料接收、客戶核對與更正 | 4 | 2 |
| [UC-02](package/use_cases/UC-02_Design.md) | 既有模型組合目錄與上架生命週期 | 3 | 2 |
| [UC-03](package/use_cases/UC-03_Design.md) | 適合度、既有組合匹配與重評 | 3 | 2 |
| [UC-04](package/use_cases/UC-04_Design.md) | 申辦、契約承接、付款與權益啟用 | 4 | 3 |
| [UC-05](package/use_cases/UC-05_Design.md) | Pantheon 決策接收、來源校驗與研究關聯 | 4 | 2 |
| [UC-06](package/use_cases/UC-06_Design.md) | 研究檢視、可選外部編修與退修 | 4 | 2 |
| [UC-07](package/use_cases/UC-07_Design.md) | 帳號關聯簽署與自動發布 | 4 | 2 |
| [UC-08](package/use_cases/UC-08_Design.md) | 研究共用庫、建議交付、回執與更正撤回 | 4 | 2 |
| [UC-09](package/use_cases/UC-09_Design.md) | 會員專屬組合啟用、資料授權與維護 | 3 | 2 |
| [UC-10](package/use_cases/UC-10_Design.md) | 專屬建議、研究依據與客戶實際結果 | 3 | 2 |
| [UC-11](package/use_cases/UC-11_Design.md) | 業務機會的產生、排除與聯絡依據 | 6 | 3 |
| [UC-12](package/use_cases/UC-12_Design.md) | 分派、實際轉換歸屬與業務成效 | 6 | 4 |
| [UC-13](package/use_cases/UC-13_Design.md) | 核定服務方案、內部價值評估與固定顧問費報價 | 5 | 3 |
| [UC-14](package/use_cases/UC-14_Design.md) | 顧問履約、客服分流與服務成本 | 5 | 3 |
| [UC-15](package/use_cases/UC-15_Design.md) | 財會與獎金：收款、收入、支出、結算 | 7 | 5 |
| [UC-16](package/use_cases/UC-16_Design.md) | 終止、退款與拒付 | 3 | 3 |
| [UC-17](package/use_cases/UC-17_Design.md) | AML受限例外與申報 | 4 | 3 |
| [UC-18](package/use_cases/UC-18_Design.md) | 廣告、活動素材與制度改版 | 3 | 3 |
| [UC-19](package/use_cases/UC-19_Design.md) | 人員資格、訓練、個人交易與利益衝突 | 3 | 3 |
| [UC-20](package/use_cases/UC-20_Design.md) | 獨立稽核、證據與缺失改善 | 3 | 3 |
| [UC-21](package/use_cases/UC-21_Design.md) | 權限、系統營運、資安個資與經營分析 | 8 | 4 |

另有 2 個共用畫面模式，合計 60 個。設計資料共含 **460 個欄位定義、199 項例外／退回／恢復描述、719 個子流程節點**；這些是設計結構的計數，不是測試通過率。

## 三、原稿與工程／驗收的關係

本次工作是將既有設計原稿完整歸檔及提供可查閱的下載位置。**沒有修改應用程式碼、API、資料庫、CI、正式公司政策或現有測試結果，也沒有因檔案上傳而宣告工程或 UAT 完成。**

另一條工作線的 [PR #121：UX v5 設計原稿歸檔與 23 項執行任務](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/121) 保存 Claude Design 匯出的原始檔與文字版，並建立覆蓋對照和 23 項工程任務定義；其範圍位於 `docs/ux-v5/` 與相應的 `project/ux-v5-*` 文件。本目錄 `docs/ux-v5-originals/` 保存先前交付的四份主要文件與完整 36 檔交接包，提供原稿、下載和校驗入口。兩條工作可互相引用；本次不覆寫 PR #121 的匯出、任務或分支，也不把對方的工作計入本次歸檔成果。任務定義與實作完成仍須分開驗證。

既有開發與驗收以 [UX v4 工程計畫](../../project/ux-v4-execution.md) 與 [UX4 UAT](../../qa/ux4-uat.md) 追蹤。v5 提供較完整的使用者決策、具名分支、欄位和恢復操作；後續應逐項建立 v5 UC／子流程 → 現有畫面及 API → 驗收證據的對照。兩個版本的同名 UC 或畫面編號不能只憑名稱推定語義完全相同，也不能直接把原稿的「設計完成」改成「實作通過」。

歸檔遵循 [文件與需求變更控制](../19-document-control.md)：最新使用者決策定義範圍；公司核定 policy 定義正式參數；API、資料、程式與驗收各自維持相應證據。設計中的待核定價格、費率、窗口、保存期限、簽署程序及容量仍為待核定項。舊 Figma 檔沒有在這次歸檔中自動更新。

## 四、檔案完整性與封裝差異

本 repository 的 `package/` 保存整理後交接包中的 **34 個非 PDF 文件**。GitHub 文字副本依既有格式檢查，將 CSV 的 CRLF 換成 LF、移除 Markdown 末尾多餘空行，並以反斜線保留原本雙空白的 Markdown 硬換行；設計內容、欄位及流程不變。Google Drive 與完整 ZIP 保留交付檔案原始位元，沒有套用這些 GitHub 格式調整。文件格式僅有 Markdown、CSV、JSON；完整 ZIP 的其他 2 個檔案是兩冊 PDF。

比對最初 ZIP 與獨立交付文件時，發現畫面規格 PDF 的封裝 metadata 不同：獨立版含 Content Credentials 嵌入資料。兩版均為 183 頁，逐頁文字、全部頁面在 54 DPI 的渲染、145 個書籤及其位置一致。這是此次比對的範圍；未驗證 Content Credentials 的簽章真偽，也不把它解讀為較新的設計內容。

為讓整包與獨立下載保持一致，這次發布的 ZIP 僅調整兩個成員：

1. `Longhao_UX_v5_Screens.pdf` 換成已獨立交付的原始檔案 bytes。
2. `Manifest.json` 更新該 PDF 的大小及 SHA-256。

其他 34 個 ZIP 成員保持原位元；原始 ZIP 保留，沒有覆寫。GitHub 的文字副本另採上述純格式正規化，來源與入庫檔案的大小、SHA-256 分開記錄於 publication manifest。`package/Manifest.json` 保留完整 ZIP 的校驗資料，用於核對 ZIP 原檔；核對 GitHub 文字副本時請使用外層 publication manifest。

`package/screenbook_pages.json` 保存頁碼索引產生時的 PDF SHA-256，因此仍記錄原始封裝的 `98690997bf8b5c534c29bea267452442377b70aadffb2ad29de9c57db5b7cce3`。頁碼與設計未改；**目前下載檔案的位元校驗請以 [publication-manifest.json](publication-manifest.json) 及整理後 ZIP 的 [Manifest.json](package/Manifest.json) 為準**，現行畫面規格 PDF SHA-256 為 `734da2ac5a44e11e200fab4b58cf5dd30dc88f47ee236a19c718eea88b121674`。

[publication-manifest.json](publication-manifest.json) 記錄每個入庫文件的 bytes／SHA-256、主要下載檔、原始與整理後 ZIP 的差異，以及來源一致性檢查。它是這次發布的校驗清單；不覆寫原設計包中的歷史 metadata。

## 五、結構化資料

| 檔案 | 內容 |
|---|---|
| [Structured_Design_Data.json](package/Structured_Design_Data.json) | 21 個 UC 的來源、觸發、責任、畫面、欄位、操作、狀態與具名子流程。 |
| [Common_Screens.json](package/Common_Screens.json) | 2 個共用畫面／模式。 |
| [Overview_Flows.json](package/Overview_Flows.json) | 7 個跨部門總覽的節點、連線及說明。 |
| [flowbook_pages.json](package/flowbook_pages.json) | 流程圖冊的頁碼與書籤對照。 |
| [screenbook_pages.json](package/screenbook_pages.json) | 畫面圖冊的頁碼與書籤對照；其 PDF hash 是上節說明的生成時 metadata。 |
| [Manifest.json](package/Manifest.json) | 完整 ZIP 內的 35 個其他成員之 bytes／SHA-256，不包含 Manifest 自身。 |

文件中的客戶及操作範例以合成識別與角色代稱呈現。此次做了檔案完整性與指定敏感資訊的靜態檢查；沒有執行正式金流、簽署、交易、外部供應商接線或產品驗收。
