# F20 鍵盤焦點的代管 Windows 收證

任務 `UX4-UAT-F20-FOCUS-DEV-2`，成果接回原卡 `UX4-UAT-F20-FOCUS`。

**目前結論：收證與核驗都退出 0，但內表捲動仍缺證（`inner_scroll=evidence_missing`）。** 退出 0 只代表其餘機器檢查成立，不代表雙容器捲動通過。原卡驗收維持 `acceptance=pending`，截圖仍待獨立審查。

## 執行方式與環境限制

`.github/workflows/ux4-f20-focus-windows.yml` 在同庫 PR 變動本卡檔案時執行，也可在合併後手動觸發。工具固定為 `a858c51b66cf57fc249513804df15f2d771eb021`，受測產品固定為 `023a7f0279880436335ec121d4e6e81297397553`。工具內建的版本綁定與 1,192 個檔案的匯出核對照常執行。

- 這是 GitHub 代管的 Windows Server 虛擬機，不是實體桌面，也沒有人員在場操作。鍵盤事件由 Playwright 送進有畫面的 Edge。
- `--authorized-desktop` 在此只表示原卡 Supervisor 排定在本庫的代管 runner 執行，不代表有人授權或操作實體桌面。
- 只使用合成身分、假通道與 127.0.0.1，不使用 secrets。安裝套件時會連線 PyPI 與 npm。
- 收據摘要取自 `run_windows.py` 的主控台輸出，寫入工作摘要，再交給 `inspect_receipt.py`，不由證據檔重算。
- 成功或失敗都上傳原件，保留 90 天。`evidence/` 是工具封存的原件。失敗時外層另有 workflow 記錄的 `failure.txt` 與 `npm-logs/`。

## 工具版本更換與待裁定事項

| 工具提交 | 使用的 run | 內表沒有溢位時 |
| --- | --- | --- |
| `56ffbf8e36704c5a142ce68ea2858ad102896ce7` | 前四次，全部失敗 | 直接拒絕，`no real inner scroll` |
| `a858c51b66cf57fc249513804df15f2d771eb021` | 51670573757 起 | 六個寬度都量過且都是零時，標為 `evidence_missing`，其餘檢查照舊 |

受測產品的內表在各寬度都沒有溢位，舊版工具因此無法完成收證。Supervisor 裁定另開工具卡處理，修正由 `DEV-FIX-F4222930C2D7A30C`（#554）合併。workflow 只保留新版固定值。

**與驗收文字的差異：** 本卡驗收第一項仍寫工具固定為 `56ffbf8e`，實際使用 `a858c51b`，驗收文字未改。新版工具的證據是否滿足原驗收，由 Antigravity2 裁定。

## 執行紀錄

| Run／attempt | 本卡提交 | 結果 | 主控台收據 SHA-256 |
| --- | --- | --- | --- |
| [51612899188](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51612899188)／1 | `4947ecec` | 失敗，環境問題，停在 `admin` 安裝 | `878c6522840529e6950658f6432b9b1a7669628d4aa415514d7e2047afe9449e` |
| [51613249571](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51613249571)／1 | `f533304b` | 失敗，同上，補留 npm 紀錄 | `4a09377a553407f94cf10601abecd4c34ba000e60921975f4be34c32f20dbc3f` |
| [51621009475](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51621009475)／1 | `9e01d593` | 失敗，停在 `verify: no real inner scroll` | `30a7cbe1dfccd28e4f90aefaf2de86f68f47f89023f74cb871d435cb4e71c45e` |
| [51621935699](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51621935699)／1 | `89f1cdf0` | 失敗，同上 | `df156f346c2ed6e4996321adc5dcd627f5cc1b8889307d20449b73baba78ae85` |
| [51670573757](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51670573757)／1 | `eb2a6a05` | 收證與核驗都退出 0，`inner_scroll=evidence_missing` | `a7948578c39da9df8737811b3294fe9fbe6873bb7e17f161946bccb96ca5bbcf` |

前四次保留為失敗紀錄，不因更換工具改列為通過。前兩次是因為 npm 10 在 Windows 將 `npm install --prefix <目錄>` 視為全域安裝，workflow 已改用內附 npm 11 的 Node 24.24.0。

本 README 的提交會再觸發一次執行。該次的 run 與摘要記在 PR #547 與交審說明，不回寫本檔，以免候選版本一再變動。

## Run 51670573757 的結果

環境為 Windows 10.0.26100（映像 `windows-2025-vs2026` 20261213.340.1）、Edge 159.0.4402.55、Python 3.12.10、Node 24.24.0、npm 11.21.3、Playwright 1.59.1。產物 `ux4-f20-focus-windows-51670573757-1`（ID 17801608797）保留至 2027-03-24，壓縮檔 SHA-256 為 `40afa4d8bab0c6186b4a5fd08ab74ef3cda4ba6a3616b19d534a0cde40e2aa52`。

| 項目 | 結果 |
| --- | --- |
| 工具各步驟（node 至 fixture 共八項） | 全部退出 0 |
| `run_windows.py` | 退出 0，`outcome=smoke_only`、`acceptance=pending` |
| workflow 以主控台摘要執行 `inspect_receipt.py` | 退出 0 |
| 下載後以同一摘要在 Linux 重新核驗 | 退出 0 |
| 四次操作的焦點、回應、時間線、無重送 | 機器核對通過 |
| 查原與交接後關閉返回 | 機器核對通過，頁面捲動 383 px 還原 |
| 寬 320 關閉返回的頁面捲動 | 機器核對通過，4,011 px 還原 |
| 內表捲動 | **缺證**，六個寬度的 `extent` 都是 `[0, 0]` |

實作者已看過 16 張截圖。除 `queue.png` 是操作前的清單、沒有焦點框外，其餘焦點框可見，未見遮蔽。這不能取代獨立審查。覆核時請留意：

- 洋紅色區塊是工具的截圖遮罩，部分蓋住詳情下方的交接控制項，沒有蓋住焦點所在元件。
- `original-close.png` 與 `second-open.png` 雜湊相同。兩者之間畫面與捲動位置沒有改變，事件則各自記錄。

## 內表捲動缺證的原因

寬 320 的截圖可見表格超出畫面，但捲動的是整個頁面。依產品 CSS 判讀，這不是代管環境造成的。`.provider-recovery` 是 grid，其中的 `.panel` 沒有 `min-width: 0`，會被表格的最小寬度撐開，`.recovery-scroll` 因此跟著變寬而不溢位。它也沒有高度上限，所以不會垂直捲動。換成實體 Windows 桌面，預期結果相同，但未實測。

這項缺證須隨成果接回原卡，由 `UX4-UAT` 補證，本卡不處理。

## 原件雜湊

以下為 run 51670573757 的 `manifest.sha256` 全文，其 SHA-256 為 `28a7c4fbb38c8d6cea0ceae2baa4deb369a534534f33276f47c8d74dbfb03494`，並記在收據內。

```text
6960c2e3678e7490a797de12ee6ac539eba7c2ffe336338a87576a6277c58182  browser.json
8bfb1dea3912c711a3c56697f123a3fa619253adcfd93ed0b21fdee147a47755  events.jsonl
1e34d883d8712de5d05045d6cd259ddeecca03c1bd63cc041fcbb3b9d13503a5  handoff-ready.png
16bcf2af2ee0e229a9d760750fb4e23320050a81d0ea6d080fdc90165e83800c  handoff-shift.png
d8da7dcf36fcb3e9ce60c3649bee20ad5cb3b3a70228dcab26b1fe9fa2425a59  lookup-ready.png
f7ebb08eaafdcc15c292e3ea0b16329dff1c972c4ebcf8bd076bca901a149050  lookup-shift.png
bbbd22fc25fa494e88275837bb46098f0c0f4d42816834b231d508477910f1f7  move-again.png
a37b9d0886b8e891e1d8cb76fdfdfbe01f5c18f21b27eba6c42d2f54e78ef79e  move-ready.png
3b329265d5cde0d8095c0a67d31d1a053c75912b6287628428397c1d648cd8cf  move-shift.png
76c87b59454b1b24eeac9d827c4dbecee83d67ee4beb3aac5e1e7ce3b6abe934  original-close.png
ef07c8204923e93e3933c50c7ad737e995fe733362fb5d97bd45f3e49558108d  original-open.png
fcf0d1959dbc2ffe9372a8973eb427e831d8b1b582b81cf0d8759caf29bc0f7f  provider.json
d1a8ac4c52ac6b468ff892cccc1ff77eec509eb1d635969966fd64e5dacb3abe  queue.png
0e2270b628bdb6b5c363be1812e355b37386acf327d8eb16b2ddcf056ac8b32f  scroll-close.png
61742eb3ffd76c42461d800b9dc253b7df72ebcf3b897803c2eaa629b6085dab  scroll-open.png
a751aa42a65b55cdd35478758285eef3487fdeee7b5ef598f889a7bb3ae2a38c  second-close.png
76c87b59454b1b24eeac9d827c4dbecee83d67ee4beb3aac5e1e7ce3b6abe934  second-open.png
267656f6282bf036a0847642b326a664626023fe504e6cf16f57f657d88723fe  seed.json
0a0ee404fe94153c7de9eaf3172949b78d3a326fce598f8c061eb850672416fd  vanish-ready.png
740e8e286a54ae70a58e14a41828735ead3079f697c4fd61194fd999ea87cef3  vanish-shift.png
```

## 覆核與接回

在工具提交 `a858c51b` 的完整工作樹，備妥 `origin/dev` 歷史與 PR 117 head，下載產物後以上表的主控台摘要執行：

```sh
python3 -B tools/ux4-f20-focus/inspect_receipt.py <下載目錄>/evidence --sha256 <主控台摘要>
```

舊 run 的收據格式不同，須以 `56ffbf8e` 的工作樹核驗。

獨立審查者逐張核對焦點框、遮蔽、原列、篩選與捲動，並判斷代管環境的證據是否足以滿足原驗收。合併後，由 Supervisor 將 run、attempt、摘要、審查結論與內表捲動缺證接回 `UX4-UAT-F20-FOCUS`。本卡不登錄 `operational_acceptance_sha` 或 `ux_v4_acceptance_report`，也不代表整體 UX4-UAT 通過。
