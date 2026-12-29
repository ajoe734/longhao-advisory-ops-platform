# UX5 單畫面探測的代管 Windows Edge 收證

## UX5-UAT-DEV-26 固定版結果

[PR #730](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/730) 的 [run 52534003890，attempt 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/attempts/1) **失敗**。13 案局部通過，1 案工具受阻，沒有可歸類為產品斷言失敗的收據。母卡 `UX5-UAT` 仍未驗收。

- 產品與工具取自 dev #724 `85cef5e973762d90e51454e67bc95c5fff4c9895`。觸發收證的 workflow 提交為 `c435658ea64c19fd5aa11aa530e60ab3eff7d402`。後續回填提交只供交審，與收證提交分開。PR 的 paths 按累計差異判斷，故只排除 #730 從上述提交同步回填的事件，以免重送 14 案。略過不計成功。
- [逐案 manifest](../../project/ux-v5-evidence/UX5-UAT/windows-85cef5e9-manifest.json) 列工作、原件 ID、壓縮檔摘要、主控台收據摘要、正式重驗命令、斷言及缺口。三個退出碼依序為 run.py、代管 receipt.py、下載後 receipt.py。截圖數依序為 1280、1440、1600，均高 900。

| 案例 | 局部結果 | 退出碼 | 截圖數 |
| --- | --- | --- | --- |
| [S00.2](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534446007) | PASS | 0/0/0 | 4/4/4 |
| [S02.1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534445512) | PASS | 0/0/0 | 6/6/6 |
| [S03.1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534445946) | PASS | 0/0/0 | 4/4/4 |
| [S07.1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534445906) | PASS | 0/0/0 | 2/2/2 |
| [S08.1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534446132) | PASS | 0/0/0 | 6/6/6 |
| [S09.1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534446243) | PASS | 0/0/0 | 4/4/4 |
| [S14.2](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534445861) | BLOCKED | 2/2/2 | 5/10/5 |
| [S15.1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534446135) | PASS | 0/0/0 | 5/5/5 |
| [S15.2](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534446314) | PASS | 0/0/0 | 5/5/5 |
| [S17.3](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534446030) | PASS | 0/0/0 | 4/4/4 |
| [S18.3](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534445945) | PASS | 0/0/0 | 4/4/4 |
| [S19.1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534445876) | PASS | 0/0/0 | 5/5/5 |
| [S20.1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534445987) | PASS | 0/0/0 | 2/10/2 |
| [S21.4](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534445921) | PASS | 0/0/0 | 5/5/5 |

196 張 PNG 均用正式 `receipt.screenshot` 核對尺寸、結構與 CRC。168 張有收據摘要，S14.2 的 20 張只保留診斷用途。S20.1 另 8 張以主控台 `UC-20-B/C` 的摘要逐張核對。該 1440 補充紀錄顯示底稿回覆遺失後查回 1 筆，同鍵重播仍為 1 筆，另有改善證據退回與重送。這 8 張未列入正式收據，也不折算成流程通過。

### S14.2 工具受阻

[工作 162534445861](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52534003890/job/162534445861) 的 `run.txt` 顯示，1440 的年度邀約要模擬回覆遺失時，`tests/e2e/ux5_uat/service.mjs:463` 的 `route.fetch` 報 `getaddrinfo ENOTFOUND review-due.localhost`。Node 結束，`commands.service=1`，三寬查閱的 `service.json` 仍寫 PASS，缺少 flow。正式驗證因 `browser exit mismatch` 記 BLOCKED，executed=0。工具解析問題接回 UX5-UAT，畫面與業務回歸接回 UX5-SERVICE。

查閱階段各寬寫入數為 0，`service-world.json` 的 flow.http 為空。未證實回覆遺失後查原筆、同鍵重送、412 衝突、結案或重開。S03.1 只在首寬寫一次，S07.1 禁簽，S08.1 重試讀取，S20.1 的 409 是母體不足。這些觀測均無法證明結果未知、重送、版本衝突、權限不足時不重複簽署、出款、交付或開通。16 種組合仍缺命令及副作用計數。

### 重驗與交接

在上述受測提交的乾淨原生工作樹，將 DIR 設為絕對暫存目錄，MANIFEST 指向回填版檔案。逐案自對應 job 主控台核對 `console receipt SHA256`，以 manifest 的 archive_digest 核對下載的 ZIP，解壓到 `$DIR/<案例>/`，逐條執行 recheck。以下以 S14.2 示範下載及列印命令。

```bash
case_id=S14.2
id=$(jq -r --arg c "$case_id" '.probes[$c].artifact_id' "$MANIFEST")
gh api --allow-escape-sequences "repos/{owner}/{repo}/actions/artifacts/$id/zip" > "$DIR/$case_id.zip"
hash=$(jq -r --arg c "$case_id" '.probes[$c].archive_digest' "$MANIFEST")
echo "${hash#sha256:}  $DIR/$case_id.zip" | sha256sum -c - && unzip -q "$DIR/$case_id.zip" -d "$DIR/$case_id"
jq -r --arg c "$case_id" '.probes[$c].recheck' "$MANIFEST"
```

Claude 待逐張獨審原圖，首輪一併列出缺圖、遮擋、錯頁、斷言與計數問題。正式重驗時以收據狀態和主控台共同判讀，退出 2 也可能是無效原件。本案明確輸出 BLOCKED。代管虛擬機、合成身分與記憶體資料均不構成實體 Windows 桌面或供應商驗收。

以 case_id 回接 [DEV-24 索引](../../project/ux-v5-evidence/UX5-UAT/coverage-index.json) 的責任卡、步驟與要求。355 列中 13 列局部通過、1 列受阻、341 列未跑。manifest 的 not_run 逐條列出 89 個正常流程及其 199 個例外（含阻擋、退回及恢復均待驗）、46 個其他畫面和 [七鏈](../../docs/ux-v5/text/E2E.txt) 的 28 個待跑節點。未借用退款組或舊輪結果。全部 60 畫面仍缺完整三寬、鍵盤、11 狀態和互動規則核對。母卡保留所有相依及兩項正式驗收，待整合至 project/verification.md。

## UX5-UAT-DEV-23 歷史結果

任務 `UX5-UAT-DEV-23`，成果接回原卡 `UX5-UAT`。

**舊版結論：14 案中 13 案通過，S20.1 失敗。** S20.1 的三個寬度在瀏覽器內都通過，失敗在探測工具關閉自己的合成服務時逾時。同一受測版的前一輪則正常結束，所以是間歇問題。每案都只是合成資料的局部探測，收據一律標示 `coverage=PARTIAL`、`acceptance=NOT_RUN`，不登錄任何母卡驗收。

## 執行方式與環境限制

`.github/workflows/ux5-uat-edge-windows.yml` 在同庫 PR 變動本卡兩個檔案時執行，合併後也可手動觸發。

- 受測版固定為 dev 的合併提交 `4a331bb430843fbc0e629914972c15072fe8a8a7`（#573）。產品與探測都取自這一份 checkout，執行前核對 HEAD 等於固定 SHA、該提交在 dev 上，且工作樹沒有變動。PR 內的其他程式不會被執行。
- 每案一個獨立工作，先跑 `run.py`，再以它當次在主控台印出的收據摘要跑 `receipt.py`。摘要不由下載後的檔案重算。兩者都退出 0，且收據與 1280、1440、1600 三種寬度的截圖齊全，該案才算通過。
- 任一案失敗不影響其他案。成功或失敗都上傳原件並保留 90 天，內含 `commands.log`、`run.txt`、`check.txt` 和 `evidence/`。
- **這是 GitHub 代管的 Windows Server 虛擬機，不是實體桌面，也沒有人員在場操作。** 鍵盤與滑鼠事件由 Playwright 送進有畫面的 Edge。
- 只使用內建合成身分與 127.0.0.1，權限僅 `contents: read`，不使用 secrets。安裝套件時會連線 PyPI 與 npm。
- 退款組合 S16.2 與 S21.2 已由 `ci.yml` 在 Windows Edge 執行，這裡不重複。

### 舊版逐案結果

[Run 51757558363](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51757558363)，attempt 1，workflow 提交 `2824df0e73fc0f9727fdeebbce8b89d26557d924`。環境為 Windows 10.0.26100（映像 `windows-2025-vs2026` 20261213.340.1）、Edge 159.0.4402.55、Python 3.12、Node 22.23.5、Playwright 1.59.1。

| 案例 | 畫面原卡 | 結果 | `run.py`／`receipt.py` 退出碼 | 截圖 | 主控台收據 SHA-256 |
| --- | --- | --- | --- | --- | --- |
| S00.2 | `UX5-PROFILE` | 通過 | 0／0 | 12 | `42331489ce88f97d44be43609c7fdf8fd7c2aa2e61c346c2c9290b90460fc359` |
| S02.1 | `UX5-CATALOG` | 通過 | 0／0 | 18 | `5df0f4ea9e2aa2cd79f06f48c513021a3913b1387f42193a5b4d4153f1abce97` |
| S03.1 | `UX5-MATCH` | 通過 | 0／0 | 12 | `072094a0b2ebc1c824a9fd6ab7417cfa832b0fb8462dd740c02d079005f7ea0f` |
| S07.1 | `UX5-RESEARCH` | 通過 | 0／0 | 6 | `673d582478381cdc686bb10807794eac492377f14eafce4550656720d89224fa` |
| S08.1 | `UX5-DELIVERY` | 通過 | 0／0 | 18 | `b164a8d8ff0c85cedff6466fba50f3e83932f7beeea868294e7e3aa62dda1e58` |
| S09.1 | `UX5-MEMBER` | 通過 | 0／0 | 12 | `7ca585686f8dbe41c79423335418e8e9d92b9d1fbb807133870578dec2f50eb0` |
| S14.2 | `UX5-SERVICE` | 通過 | 0／0 | 15 | `566da9e59a02345c354b49ec979279be53ca00b63392400d40b16101b52352b7` |
| S15.1 | `UX5-LEDGER` | 通過 | 0／0 | 15 | `f90356f192ad7a2fdc38f00e6a90c8f768aa38de21b561bef367c51e212d124c` |
| S15.2 | `UX5-LEDGER` | 通過 | 0／0 | 15 | `19fcc0617deb047dbe36b12339fc277101b8a685d755b757b2e9fb63fb9a1da4` |
| S17.3 | `UX5-AML` | 通過 | 0／0 | 12 | `51cb1442f8198918ccd37c789d6a06b94bd98b85b80cd76d765659c3b78288b6` |
| S18.3 | `UX5-COMPLIANCE` | 通過 | 0／0 | 12 | `772b28bd9f1cf7cf4ff75482dbd56323780b33816eee0bd18390cae3a478fcbd` |
| S19.1 | `UX5-PEOPLE` | 通過 | 0／0 | 15 | `559777680bf1fd0e2d452fcfe9d2a068b77c64866e7ea67c1aa2d65f4f639271` |
| S20.1 | `UX5-AUDIT` | **失敗**，見下節 | 2／2 | 6 | `d3db5ddab034ae9dc445f0f497decfe9d2fc020e601f20338b9c5e6c7044a420` |
| S21.4 | `UX5-KPI` | 通過 | 0／0 | 15 | `2f080613547a092f7051bdbb9b04c3b4239d13df740ff7ee59caa85b5e020917` |

各案原件的名稱為 `ux5-uat-edge-<案例>-51757558363-1`，保留至 2027-03-25。下載後在 Linux 以同一受測版和同一摘要重驗，14 案的退出碼都與上表相同。

更新本頁會使 workflow 再執行一次。候選提交的 run、attempt 與收據摘要記在 PR #579 和交接紀錄，不與上表的原件混用。

## 失敗案 S20.1

- **第一個失敗斷言：** `run.py` 第 1571 行的 `fixture shutdown failed`。收據結果為 `BLOCKED`，`commands.fixture=1`，`commands.audit=0`。
- **已確認：** `audit.json` 的三個寬度都是 `PASS`，六張截圖齊全，但沒有產生 `audit-world.json`，因此副作用無法核對，不能算通過。最後一張截圖後約 16 秒才寫出收據，與工具等待 15 秒後強制結束服務相符。前一輪的同一步驟在 2 秒內完成。
- **尚未確認：** 服務為何沒有在 15 秒內結束。工具把服務的輸出丟棄，原件看不出卡在哪裡。產品程式沒有註冊關閉程序，所以目前判為探測工具問題，不是產品斷言失敗。
- **接回位置：** 探測工具 `tests/e2e/ux5_uat/run.py` 的 `serve` 與 `fixture` 接回 `UX5-UAT`，畫面證據仍屬 `UX5-AUDIT`。建議先保留服務的錯誤輸出，再修正關閉流程。本卡不改探測，也不放寬斷言。

## 前一輪紀錄

[Run 51755700711](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51755700711)，attempt 1，workflow 提交 `7889446519d9aee5ab6380ae76665181f126af91`。**14 個工作全部標為失敗，原因在本 workflow。** 缺圖檢查把 Windows 路徑的反斜線當成跳脫字元，誤報缺少截圖。當輪 14 案的 `run.py` 與 `receipt.py` 都退出 0，包含 S20.1。這一輪仍保留為失敗，也不拿它的 S20.1 收據補上表。各案的主控台收據 SHA-256 如下。

```text
S00.2  b9243082f06536548ba727edcea6888280fb8d8c90a892e4675fe928bf551991
S02.1  d050f0b863d4f25a4e94b2803499768d160d6ebba811052dc5ebefba059a318f
S03.1  6bc6420aa9ff807d256e771c5456ded3db34417c371fab1b7564c71ccea7c5b6
S07.1  dec52bd08e53f80bf9047cbe61babe6eeea7574f755a3255b28eac21d0f995ae
S08.1  5fb868c4493663d37c17313c7e3982417e7d6119c111ec2648db20f6791e94c8
S09.1  556beb395910b162031d31eba9d91350b17db7b9f7fe6cad5f52fca7cbe77779
S14.2  e899cf0529edbd646c0610263dc101fee2b6501c5bbca9ea6e432769fa3ff8c1
S15.1  301039ea493c64162a6d9a6dac59a23b4d24f040624664f88e0384bdc65a7a29
S15.2  b4723bb6b2a600050e8bdabec2bfa60799112cc42d5d7b59eaae7c1470166189
S17.3  95fa0597f7374521ea774777fe4907558893948aa3134cfd027aa8507351b99a
S18.3  da79fc0c87bcba7a63d425c197da76d2d1b81941c1097fddd7e17fd1a92ff1c4
S19.1  718fa84f91ede85caab361c46b376e0acb8612d98d50ffad36f76502aab49f44
S20.1  b58ef007e92e5aca056eddc4ea32e2332a45bf7602d53c08d2fcb92b11f8ba83
S21.4  0fae68d6918d0631d7ddad4c18e3e3c8c2cde4ac8a98ae0a6009ac8fd20d7393
```

## 覆核時請留意

實作者從上表那一輪每案看了一張截圖，共 14 張，三種寬度都有。內容與各案階段相符，未見空白頁或錯誤頁。這不能取代獨立審查。

- 洋紅色區塊是探測對身分選單的遮罩。
- `reconciliation-source-1440.png` 上方的財會連結彼此沒有間隔，讀起來像一整行字。探測不檢查這點，是否處理由 `UX5-LEDGER` 決定。
- `tests/e2e/ux5_uat/README.md` 記載 S07.1 的離線診斷為 FAIL。在這個受測版，未核實的憑證顯示「資格未確認」且簽署按鈕停用，該案通過。

## 改用各卡的實際合併版

這次結果只證明固定的受測版。各卡仍須在自己的最終合併版重跑。

1. 等該卡合併到 dev，取得完整 40 碼合併 SHA。
2. 從最新 dev 開分支，把 workflow 的 `TESTED_SHA` 改為該 SHA。只驗單卡時，可將 `case` 清單縮為該卡的案例。
3. 以同庫 PR 觸發執行。兩個 SHA 參數都會填入 `TESTED_SHA`，不必另外指定。
4. 從工作摘要逐案記下 run、attempt、主控台收據摘要與結果，下載原件並看圖。失敗的一輪照樣保留，不拼接不同輪次的收據。
5. 把結果記到原卡。單畫面探測通過不等於該卡驗收通過。

| 原卡 | 可重用的案例 |
| --- | --- |
| `UX5-UAT` | 上表全部 14 案，在最終整合版重跑 |
| `UX5-PROFILE` | S00.2 |
| `UX5-MATCH` | S03.1 |
| `UX5-CATALOG` | S02.1 |
| `UX5-DECISION` | 沒有。S05.1、S05.2 尚無探測，等新合併版產生後另行安排 |

## 未涵蓋範圍

以下都**仍為未執行**，本卡沒有登錄任何母卡驗收：

- 89 條子流程，包含 89 個正常案例與 199 個例外案例。
- 7 條端到端流程 E2E-01 至 E2E-07。
- 60 個畫面的完整驗收。上表 14 個畫面只驗了探測所選的查閱或操作，其餘欄位、動作與狀態未驗。
- 兩項正式驗收，以及實體 Windows 桌面、真實供應商和資料庫持久化。

另有 46 個畫面不在本 workflow 內。其中 S00.1、S16.2、S21.2 已有探測，由 `ci.yml` 執行。其餘 43 個沒有瀏覽器探測：

| 原卡 | 畫面 |
| --- | --- |
| `UX5-PROFILE` | S01.1、S01.2 |
| `UX5-CATALOG` | S02.2 |
| `UX5-MATCH` | S03.2 |
| `UX5-SUBSCRIPTION` | S04.1、S04.2、S04.3 |
| `UX5-DECISION` | S05.1、S05.2 |
| `UX5-RESEARCH` | S06.1、S06.2、S07.2 |
| `UX5-DELIVERY` | S08.2 |
| `UX5-MEMBER` | S09.2、S10.1、S10.2 |
| `UX5-OPPORTUNITY` | S11.1、S11.2、S11.3 |
| `UX5-ATTRIBUTION` | S12.1、S12.2、S12.3、S12.4 |
| `UX5-PRICING` | S13.1、S13.2、S13.3 |
| `UX5-SERVICE` | S14.1、S14.3 |
| `UX5-LEDGER` | S15.3 |
| `UX5-BONUS` | S15.4、S15.5 |
| `UX5-REFUND` | S16.1、S16.3 |
| `UX5-AML` | S17.1、S17.2 |
| `UX5-COMPLIANCE` | S18.1、S18.2 |
| `UX5-PEOPLE` | S19.2、S19.3、S21.1 |
| `UX5-AUDIT` | S20.2、S20.3 |
| `UX5-OPS` | S21.3 |
