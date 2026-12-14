# 龍好內部營運平台 UX v5 設計原稿

歸檔日期：2026-12-14（Asia/Taipei）；設計日期：2026-12-12。

這個目錄保存 Claude Design 專案「龍好內部營運平台 UX v5｜21 UC・60 畫面・89 具名子流程」（版本 `1797255766-7f64`）的完整原始檔與可讀文字版。文件歸檔不代表程式已實作、全量 UAT 已通過、公司政策已核定或正式服務已上線。畫面中的客戶、員工、案件、日期及狀態均為合成示例；待核定政策不代表已生效。

## 規模

21 個主 UC、89 條具名子流程、60 個畫面／抽屜／操作模式、7 張跨 UC 端到端關係圖、11 種共用狀態。

## 內容

| 路徑 | 內容 |
|---|---|
| [source/](source/Index.dc.html) | Claude Design 原始檔 87 個：Index、E2E、States、S00_1–S21_4 畫面、UC_01–UC_21 流程、canvas.json、lh.css、ds/longhao/tokens.json。原檔依 Claude Design runtime 繪製，直接用瀏覽器開啟時版面可能不完整；內容以 text/ 為準。 |
| [text/](text/Index.txt) | 每個原始檔的純文字版（含流程圖節點文字），供工程與 agent 閱讀、搜尋。 |
| [structure.json](structure.json) | UC → 子流程 → 畫面、畫面專屬狀態、設計依據、完成結果與負責任務。 |
| [coverage.md](coverage.md) | 89 條子流程與 60 個畫面的工程任務對照。 |
| [SHA256SUMS](SHA256SUMS) | source/ 逐檔校驗值，與 Claude Design 版本一致。 |

## 閱讀順序

1. [Index.txt](text/Index.txt)：13 項主導覽、畫面對照與 12 個批次。
2. [E2E.txt](text/E2E.txt)：七條跨部門端到端流程。
3. [States.txt](text/States.txt)：11 種共用狀態與互動規則（§2.1、§2.2）。
4. 依工作領域讀 `text/UC_xx.txt`（子流程逐步、例外、退回及恢復）與 `text/Sxx_y.txt`（欄位、操作列、專屬狀態）。

## 與 UX v4 的關係

UX v4（main 的 docs/ux-v4）每個 UC 一個原型畫面，已由 UX4-* 任務實作並進入 UAT。UX v5 把同樣的 21 個 UC 細分為 60 個畫面與 89 條具名子流程，並統一共用狀態與互動規則。工程依 [UX v5 工程派工與驗收](../../project/ux-v5-execution.md) 在既有實作上逐條補齊差異。

## 其他雲端檔案

Flowbook、Screens、Full Spec 與 Design Prompts 的 PDF／ZIP 匯出另存於 [Google Drive 系統設計資料夾](https://drive.google.com/drive/folders/1_iemBXbhQ2Y8GPkH-b-7IFZqsoVp1TpC)；公開 repository 不收 PDF 類二進位檔。
