# F10 訂閱申辦格式錯誤的代管 Windows 收證

任務 `UX4-UAT-F10-VALIDATION-DEV-2`，成果接回原卡 `UX4-UAT-F10-VALIDATION`。

**目前結論：代管收證與機器核驗通過，等待獨立審查逐張看圖。** 工具的收據仍標示 `acceptance=pending`。另發現 404 提示離開視窗，見「覆核時請留意」。

## 執行方式與環境限制

`.github/workflows/ux4-f10-evidence-windows.yml` 在同庫 PR 變動本卡檔案時執行，也可在合併後手動觸發。工具固定為 `c2a055a0095bb01aca6c3477e7d6b3601fa7de5a`，受測產品固定為 `07b2ba8bffa8e5efe04810bde2725233ae4b5d59`。

- 這是 GitHub 代管的 Windows Server 虛擬機，不是實體桌面，也沒有人員在場操作。鍵盤與滑鼠事件由 Playwright 送進有畫面的 Edge。
- `--authorized-desktop` 在此只表示 Supervisor 排定在本庫的代管 runner 執行，不代表有人授權或操作實體桌面。
- 只使用合成身分與 127.0.0.1，不使用 secrets。安裝套件時會連線 PyPI 與 npm。
- 收據摘要取自 `capture.mjs` 的主控台輸出，寫入工作摘要，再交給 `verify.py check`，不由證據檔重算。
- 成功或失敗都上傳原件，保留 90 天。`evidence/` 是工具產生的原件。失敗時另附 `failure.txt` 與 `npm-logs/`，由 workflow 記錄。
- 使用 Node 24.24.0，因為 npm 10 在 Windows 將 `npm install --prefix <目錄>` 視為全域安裝，`capture.mjs` 的 `admin` 步驟會失敗。此原因由 `UX4-UAT-F20-FOCUS-DEV-2` 查明，內附的 npm 11 已修正。

## 執行紀錄

| 項目 | 結果 |
| --- | --- |
| Run／attempt | [51623875782](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51623875782)／1，本卡提交 `29c3486a6650b79189e276507cdf00981d6dd609` |
| 主控台收據 SHA-256 | `d7b6ccb710193b77d2180efbfdb956e9db6407046c7ae2954037b3602f30dbb6` |
| `verify.py bind` | 退出 0，工具與產品版本如上 |
| `capture.mjs` | 退出 0，安裝、建置與 blank、upgrade、desk 三輪共十個步驟皆退出 0 |
| `verify.py check` | 以主控台摘要核驗，退出 0。下載後在工具版工作樹用同一摘要重驗，也退出 0 |
| 原件 | `receipt.json`、三份輪次 JSON、39 張 PNG，共 43 個檔案 |
| 環境 | Windows 10.0.26100（映像 `windows-2025-vs2026` 20261213.340.1）、Edge 159.0.4402.55、Python 3.12.10、Node 24.24.0、npm 11.21.3、Playwright 1.59.1 |
| 產物 | `ux4-f10-evidence-windows-51623875782-1`（ID 17782189599），保留至 2027-03-24，壓縮檔 SHA-256 `ffefb426be0c8c2fe128bf6329e6e6034bf2ff2346039ee7763926cf2dbd8a7b` |

更新本頁會使 workflow 再執行一次。候選提交的 run、attempt 與收據摘要記在 PR 本文和交接紀錄，不與上表的原件混用。

## 覆核時請留意

實作者看過全部 30 張不重複的截圖，另外 9 張與其中某張逐位元組相同。這不能取代獨立審查。

- 兩次空白查詢與兩次 422 的提示都在視窗內，原值保留。第一次 422 後焦點回到原契約欄，第二次則留在使用者移去的查詢欄。
- **404 提示離開視窗。** 三輪的 `problem` 圖都看不到「找不到可升級的現有契約」，提示座標 y 為 -470，焦點落在 BODY。固定產品版的 `Checkout.tsx` 只在格式錯誤時復焦並捲動，其他錯誤顯示在面板頂端，最新 dev 的寫法相同。工具只核對 404 提示的文字，不要求可見，所以仍通過。這不屬於 F10-422 的格式提示，是否另開產品卡由 Supervisor 決定。
- `desk-sales.png` 另有一行 `ui_unexpected_error（unknown）`。依工具說明，員工頁的 `AcceptanceScreen` 有獨立請求，其訊息不代表訂閱 API 的結果。訂閱 API 的 403 顯示在上方。
- 相同的圖出自相同畫面：三輪的 `empty-1` 與 `empty-2` 共六張、三輪的 `bad`，以及 blank 與 desk 的 `draft` 和 `member-a`。各輪的事件、ID 與時間分別記錄。

## 原件雜湊

以下是上表 run 的原件。`receipt.json` 的值與主控台摘要一致，其餘與收據內的清單一致。

```text
d4335486b84a31d34984c1cc6f400f8b3de1b52a1e8a19b01e266af5a2c44b1d  blank-bad.png
dff00fb5542e682a3a4c423feb2cdb8448c31fe466ce138292038e928def73ce  blank-corrected.png
fd9207556a1a482907219fb4ca960a399878b19f753c32f7598af4e008f01273  blank-draft.png
a50d0aee5ee3ae4ce02cfd6f17093932ec87b238a7cb6688d914579192c5268d  blank-edited.png
97664b2ae2a79822c1ab401004abcf1a91ff4704b2808af71594fda153ccb541  blank-empty-1.png
97664b2ae2a79822c1ab401004abcf1a91ff4704b2808af71594fda153ccb541  blank-empty-2.png
edbd87c6e864bf22bd5c4d6f3c5ec0754130f54fbea7aeb45593cae5f5e99a92  blank-invalid.png
60cde4d8bf7042aab2d718d3be604fdfb16f8a733230852fc8e1503b529d20f7  blank-member-a.png
8f19aa68750859a663c53da5c8bd489692aa0e5f08312cea3ba7d2d9769e3446  blank-moved.png
8af0a4db0d73e3123e3f20efdfbad75cb409a250f6f39a85a2d318f23801bdc9  blank-problem.png
cfc6b96e3835dd7bdd57a239556ac304c5d36446b360a248033d6126c6e0b48d  blank-protected.png
6d6c94377ac5b442c226753ec87aa06fb1ac849b64cad4fda7e2834e00a911ba  blank-unknown.png
b14e32cda6b68e411bc140505dbb9f2f3d6b514f3b52f9e0500489311203bc2f  blank.json
d4335486b84a31d34984c1cc6f400f8b3de1b52a1e8a19b01e266af5a2c44b1d  desk-bad.png
50f61df140a016ddbff80473beca64d15d1a3e8dde09b3eb26a3451c356eea12  desk-contract-operator.png
2f720ed023bfec92b900636642af2399ffe66a802af1045661317efc19a72728  desk-corrected.png
fd9207556a1a482907219fb4ca960a399878b19f753c32f7598af4e008f01273  desk-draft.png
6e741239ea6abbe8e800a48003f40b413137fd22d93299cc3b85625e39068b68  desk-edited.png
97664b2ae2a79822c1ab401004abcf1a91ff4704b2808af71594fda153ccb541  desk-empty-1.png
97664b2ae2a79822c1ab401004abcf1a91ff4704b2808af71594fda153ccb541  desk-empty-2.png
c760e8e81189899214e4e59024e589d2208f132162ee8077548df906589bbc79  desk-invalid.png
60cde4d8bf7042aab2d718d3be604fdfb16f8a733230852fc8e1503b529d20f7  desk-member-a.png
c4e8b961b5d34faa4ca4f951acf512b719687ddf48c60785eaba26a90a989a2a  desk-member-b.png
ad2c1980158367f7b2eac47943ec2fc565e7d414cd015c4dd71922c24cef67fa  desk-moved.png
400a183fd6a6fd8541d057133fea2b1771649796ee14b4a944c0f2e72c1bbe97  desk-problem.png
e97fc93ae5bdefd1e4df312f3cf577ca6a9b2ac473fd079767e6b0ae4ba62521  desk-protected.png
0a662e1c56c017e3c42fbd475818ba14fe20b750285410913f8746f7f8f6a61f  desk-sales.png
b721614fed99d558b642ef166323e2a393fd8479c851cb32cf0d50a942bc9057  desk-unknown.png
8bba810b1871bb520427ba2b378749c48dc9a912bcaa71bd700d331952013795  desk.json
d7b6ccb710193b77d2180efbfdb956e9db6407046c7ae2954037b3602f30dbb6  receipt.json
d4335486b84a31d34984c1cc6f400f8b3de1b52a1e8a19b01e266af5a2c44b1d  upgrade-bad.png
93b9cb39a6204dd22da41a10dbe57fa1cd840ffacd756a73f6783fc27212f90b  upgrade-corrected.png
a891fc931091e30003ff73ea321e9f7279c093f83e87df17d2d19d308c64010b  upgrade-draft.png
c8c475dcfe303a7456ab055bfe35a9a179885cf38e91f9c550ad356d6fc05592  upgrade-edited.png
97664b2ae2a79822c1ab401004abcf1a91ff4704b2808af71594fda153ccb541  upgrade-empty-1.png
97664b2ae2a79822c1ab401004abcf1a91ff4704b2808af71594fda153ccb541  upgrade-empty-2.png
f2ebc8354b5d25bf4cfd81bbe6d8e87565c9ea8fbadd7dca41e5c56dc1c210ab  upgrade-invalid.png
6ff99d40a546a7188c0b38b9693995af11fca260aba5913a1c4dd76866715df1  upgrade-member-a.png
5c0109ec692274af989c30397197c337966fac8c2ca6b6595d48f45859376c68  upgrade-moved.png
98f836955c8581926b7b80c700993b2f735160b96859311d914bd589f7fd4e7a  upgrade-problem.png
ff441d47e81f606970c8ab7d4f8012fef1826290a17ea62823a0ca1f3d6da463  upgrade-protected.png
efbc532715caf0bd1bf3f98d3a4b765b0d7345e728b7372d8a1b911f63425ee4  upgrade-unknown.png
21428deafb14aab872d116b17ca44de9102b6d5e68249f95863bf0f0e67eab49  upgrade.json
```

## 覆核與接回

在工具提交 `c2a055a0` 的完整工作樹，依 `tools/ux4-f10-evidence/README.md` 取得 dev 歷史與 PR 118 head，再以主控台摘要核驗下載的原件：

```sh
python3.12 -I -X utf8 -B tools/ux4-f10-evidence/verify.py check <下載目錄>/evidence \
  --tool-sha c2a055a0095bb01aca6c3477e7d6b3601fa7de5a --sha256 <主控台摘要>
```

獨立審查者逐張核對提示字樣、焦點框、遮蔽與操作脈絡，並判斷代管環境的證據是否滿足原驗收。合併後由 Supervisor 將 run、attempt、摘要與審查結論接回 `UX4-UAT-F10-VALIDATION`。本卡不登錄 `operational_acceptance_sha` 或 `ux_v4_acceptance_report`，也不代表整體 UX4-UAT 通過。
