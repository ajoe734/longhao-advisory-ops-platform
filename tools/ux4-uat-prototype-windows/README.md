# UX4-UAT 原型導覽 231 項收證與核驗器

任務 `UX4-UAT-DEV-9`，成果接回原卡 `UX4-UAT`。**本工具完成不代表原卡 `UX4-UAT` 或 Figma 原型導覽驗收通過。**

## 固定版本與安全邊界

| 項目 | 值 |
| --- | --- |
| 工具基準／PR #120 候選 `C` | `6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`） |
| 受測產品合併版 `M` | `7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`） |
| 執行器版本 `runner_sha` | 與 `C`/`M` 分列，由每次執行獨立寫入 `prototype-receipt.json` 與 `prototype.json` |
| 原型檔案與參考 | `GSwi3e3SsSYtPKmw8ISYVe`（`0931ca7e4a5a62f2fe278617810eb6d373ec976d:docs/ux-v4/05-prototype-map-and-coverage.md`） |
| 收據格式 | `UX4-UAT-Prototype-Windows/1` |
| 權威清單 | 唯讀載入 `tests/e2e/ux4_uat/windows/coverage.json` 之 `UC-01.nav-index` 至 `UC-21.nav-10` 共 **231** 項 |
| 憑證與付費禁令 | 拒絕 `FIGMA_*`／`LONGHAO_*` 環境變數；不讀 cookie/token/憑證、不登入、不繞過驗證、不新增付費（強制記錄 `credentials_read: false`, `paid_action_attempted: false`） |
| Workflow 安全 | `permissions: contents: read`、限同庫 PR、全部 actions 固定完整 40 碼 SHA、不使用 secrets |

## 執行紀錄（Commit A 正式探測與 Commit B README-only 紀錄）

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `0dfa8436f298a8e7f6b4495617cdcea9fc45bd48` |
| Run／attempt | [51992237827](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51992237827)／1 |
| 主控台 Prototype Receipt SHA-256 | `d464d53f19c8b397f7d9ed6d216c165147c9f61bf49428b8188f3a80412d01a6` |
| `coverage.json` SHA-256 | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497` |
| `prototype.json` SHA-256 | `d85ac1e2947cf362e720653ae34935cc61d402008c31a23de3534d9212e39019` |
| 產物 | `ux4-uat-prototype-windows-51992237827-1`（ID `17928254272`，大小 `6407` bytes，ZIP SHA-256 `120bb0391fa45fbaa7a5debfabea3fff300602bbe89d766e94d29b337ab936e3`） |
| 執行模式 | `unauthenticated_probe`（Windows Edge `159.0.4402.55`、`credentials_read: false`、`paid_action_attempted: false`） |
| 231 項結果統計 | **`passed: 0`、`failed: 0`、`not_run: 231`**（未登入、未繞過驗證、未新增付費；`browser_pass: false`、`acceptance: "pending"`） |
| 離線嚴格核驗 | `run_prototype.py --verify` 退出 `0`；加上 `--reject-not-run` 會依規拒絕並退出 `1` |

## 執行模式

1. **`unauthenticated_probe`（預設，GitHub 代管 `windows-latest`）**
   - 僅偵測 Windows 與 Microsoft Edge 實體版本，不進行外部登入或抓取。
   - 逐項誠實記錄 `status: "not_run"` 並明列 `missing_prerequisites`；核驗器禁止在此模式下將任何項目標記為 `passed`。
2. **`existing_authorized_cdp`（本機操作者既有授權 Edge 工作階段）**
   - 僅接受 loopback `--cdp-url http://127.0.0.1:<port>`。
   - 只有在此模式且具備真實 UI 互動、可見斷言、`operator_session`、`prototype_version`、`node_id`、來源／目的畫面與前後 1440×900 PNG 摘要時，核驗器才允許 `passed`。

## 離線驗證指令

```sh
node --check tools/ux4-uat-prototype-windows/prototype.mjs
python3 -B -m py_compile tools/ux4-uat-prototype-windows/run_prototype.py tools/ux4-uat-prototype-windows/test_receipt.py
python3 -B -m unittest discover -s tools/ux4-uat-prototype-windows -p 'test_*.py' -v
```
