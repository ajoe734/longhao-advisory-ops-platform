# F20 鍵盤焦點的代管 Windows 收證

任務 `UX4-UAT-F20-FOCUS-DEV-2`，成果接回原卡 `UX4-UAT-F20-FOCUS`。

**目前結論：收證未通過，雙容器捲動仍缺證。** 其餘焦點流程在代管 Windows 的有畫面 Edge 跑完，機器核對通過。`run_windows.py` 因受測產品的內表在各寬度都沒有溢位而退出 1，本卡不放寬斷言。

## 執行方式與環境限制

`.github/workflows/ux4-f20-focus-windows.yml` 在同庫 PR 變動本卡檔案時執行，也可在合併後手動觸發。工具固定為 `56ffbf8e36704c5a142ce68ea2858ad102896ce7`，受測產品固定為 `023a7f0279880436335ec121d4e6e81297397553`。工具內建的版本綁定與 1,192 個檔案的匯出核對照常執行。

- 這是 GitHub 代管的 Windows Server 虛擬機，不是實體桌面，也沒有人員在場操作。鍵盤事件由 Playwright 送進有畫面的 Edge。
- `--authorized-desktop` 在此只表示原卡 Supervisor 排定在本庫的代管 runner 執行，不代表有人授權或操作實體桌面。
- 只使用合成身分、假通道與 127.0.0.1，不使用 secrets。安裝套件時會連線 PyPI 與 npm。
- 收據摘要取自 `run_windows.py` 的主控台輸出，寫入工作摘要，再交給 `inspect_receipt.py`，不由證據檔重算。
- 成功或失敗都上傳原件，保留 90 天。`evidence/` 是工具封存的原件，外層的 `failure.txt` 與 `npm-logs/` 由 workflow 另外記錄。

## 執行紀錄

| Run／attempt | 本卡提交 | 結果 | 主控台收據 SHA-256 |
| --- | --- | --- | --- |
| [51612899188](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51612899188)／1 | `4947ecec` | 環境問題，停在 `admin` 安裝 | `878c6522840529e6950658f6432b9b1a7669628d4aa415514d7e2047afe9449e` |
| [51613249571](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51613249571)／1 | `f533304b` | 同上，補留 npm 紀錄 | `4a09377a553407f94cf10601abecd4c34ba000e60921975f4be34c32f20dbc3f` |
| [51621009475](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51621009475)／1 | `9e01d593` | 流程跑完，停在 `verify: no real inner scroll` | `30a7cbe1dfccd28e4f90aefaf2de86f68f47f89023f74cb871d435cb4e71c45e` |

前兩次失敗是因為 npm 10 在 Windows 將 `npm install --prefix <目錄>` 視為全域安裝，改到工作目錄尋找 `package.json`。workflow 改用 Node 24.24.0，內附的 npm 11.21.3 已修正此行為，也符合工具的 Node 22.12 以上要求。工具未修改。

第三次的環境為 Windows 10.0.26100（映像 `windows-2025-vs2026` 20261213.340.1）、Edge 159.0.4402.55、Python 3.12.10、Node 24.24.0、npm 11.21.3、Playwright 1.59.1。產物 `ux4-f20-focus-windows-51621009475-1`（ID 17782666739）保留至 2027-03-24，壓縮檔 SHA-256 為 `0c9f400655fe563019777771b47b55e71a9ee077b38baad7bd72830205bae8fc`。

## 第三次執行的結果

| 項目 | 結果 |
| --- | --- |
| 工具各步驟（node 至 fixture 共八項） | 全部退出 0 |
| `run_windows.py` | 退出 1，`outcome=failed`、`acceptance=pending` |
| workflow 的 `inspect_receipt.py` 步驟 | 未執行，因前一步失敗 |
| 下載後以主控台摘要執行 `inspect_receipt.py` | 退出 1，`not a completed Windows capture` |
| 事件順序、時間、篩選、16 張圖的格式與尺寸（`events_by_name`） | 離線重跑通過 |
| 四次操作的焦點、回應、時間線、無重送（`verify_actions`） | 離線重跑通過 |
| 查原與交接後關閉返回（`verify_returns` 的 original、second） | 通過，頁面捲動 383 px 還原 |
| 雙容器捲動（`verify_returns` 的 scroll） | **缺證**，內表位移為 0 |

實作者已逐張看過 16 張截圖，焦點框可見，未見焦點遭遮蔽，但這不能取代獨立審查。覆核時請留意：

- 洋紅色區塊是工具的截圖遮罩，部分蓋住詳情下方的交接控制項，沒有蓋住焦點所在元件。
- `original-close.png` 與 `second-open.png` 雜湊相同，`scroll-open.png` 與 `scroll-close.png` 也相同。兩組前後的畫面與捲動位置本來就一致，事件則各自記錄。

## 雙容器捲動缺證的原因

`events.jsonl` 的六筆 `layout`（寬 1440、800、480、390、360、320）的 `extent` 都是 `[0, 0]`。寬 320 的截圖可見表格超出畫面，但捲動的是整個頁面。

依產品 CSS 判讀，這不是代管環境造成的。`.provider-recovery` 是 grid，其中的 `.panel` 沒有 `min-width: 0`，會被表格的最小寬度撐開，`.recovery-scroll` 因此跟著變寬而不溢位。它也沒有高度上限，所以不會垂直捲動。換成實體 Windows 桌面，預期結果相同，但未實測。

須由 Supervisor 擇一決定，兩者都超出本卡範圍：

1. 另開產品卡讓內表在窄畫面自行捲動，再以新產品版本更新工具綁定並重新收證。最新 dev 的 `recovery/styles.css` 與固定版相同，需一併確認。
2. 認定固定版沒有內表捲動情境，另開工具卡調整該項驗收與斷言。

## 原件雜湊

以下為第三次執行的 `manifest.sha256` 全文，其 SHA-256 為 `8a5067b93fb2d6661de0b161549b26c08f4b1211bce1b5932ed39ef0960a9541`，並記在收據內。

```text
7bf6f92c4842ba586187cf82e9447102b3ce525e5a461ec2c7aa18546c5e0309  browser.json
3bb2e095ec3d12927c746ce190861579e836d1b3a97fb59a719a12f2cc1ce70c  events.jsonl
3cff566964598c2c8494a870b494387e851bad744c7d85a1b62b354750881be9  failure.txt
8b0af3e6b6bbb5fb176f65d7f844d02ec0422ae47d00aafa7118f75e39b38d38  handoff-ready.png
f6609b277fde30b98a4a439e015a35a2e4a38ae8dc6d3d82fd8a5af8ba321e95  handoff-shift.png
af231224878b2fd86d486e7617e5ed5b5474c9eba52226fa140e148336da5da4  lookup-ready.png
f33c31b0022909d33aba9bc25b968b8e6154c47b6ff86832868a75c7fcf31cc8  lookup-shift.png
e45983975ba218b35ff6527c239d83f1e5c092dc12e073f394839cead517fe32  move-again.png
9c38c2a18bed1b3fc61b25388b11beae827a15e879ce884c5727cdfef9a24045  move-ready.png
8b50a8082e7a18f2c5bc06ec67e17f851710880fafd2139bef7a86da648833b9  move-shift.png
6daf597d7c691788e325e2a4ad4738594f140564fe031d364c078cc537063c5f  original-close.png
fc4ddd46e58b29d67f0feb971f68ba27bd25d009dd4961d5da29cc1ec6481eda  original-open.png
8a1a111a6c89ca6c124a2d2a578dbf23db98ed49954dc8e0a21a65337a06976c  provider.json
a54a2ef1ffe2363d07abffa4e2bb7c24b26f18be1fd1c89a9c21c3b0a776f580  queue.png
344052513eeaa4fb52efe84837497c0f7b86141898d1101164c59894f3b606db  scroll-close.png
344052513eeaa4fb52efe84837497c0f7b86141898d1101164c59894f3b606db  scroll-open.png
7c4ae698934037a2413e9923447bb853314122f3e3ae77c76f5f8f6461c21e03  second-close.png
6daf597d7c691788e325e2a4ad4738594f140564fe031d364c078cc537063c5f  second-open.png
3eeab947b8374e0b7b2f557bb91ac431c1e361dc3c57fd20225a53d413a94a67  seed.json
76e71e4ce0572c2361bb11706cb4c3bfc71c4098be63e71012c28095a8fa2166  vanish-ready.png
b57b519c107898d4a259e2202d53265d01617e481f23748001d3dd90ca4cf2dd  vanish-shift.png
```

## 覆核與接回

在工具提交 `56ffbf8e` 的完整工作樹，下載產物後以上表的主控台摘要執行：

```sh
python3 -B tools/ux4-f20-focus/inspect_receipt.py <下載目錄>/evidence --sha256 <主控台摘要>
```

獨立審查者逐張核對焦點框、遮蔽、原列、篩選與捲動，並判斷代管環境的證據是否足以滿足原驗收。補齊捲動證據、審查與合併後，由 Supervisor 將 run、attempt、摘要與審查結論接回 `UX4-UAT-F20-FOCUS`。本卡不登錄 `operational_acceptance_sha` 或 `ux_v4_acceptance_report`，也不代表整體 UX4-UAT 通過。
