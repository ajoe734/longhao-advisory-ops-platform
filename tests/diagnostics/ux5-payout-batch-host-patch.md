# UX5-BONUS-DEV-5 發放批次查詢隔離與核定原件綁定

[UX5-BONUS](../../project/ux-v5-workpackets/UX5-BONUS.md) 的 UC-15-D／S15.4 開發補丁。正式 [PayoutPanel.tsx](../../apps/admin/src/features/commissions/PayoutPanel.tsx) 未修改，仍可重現 [DEV-4 的七項缺陷](ux5-payout-batch-binding.md)。本卡只交付[補丁](../../project/ux-v5-evidence/UX5-BONUS/payout-batch-host.patch)、[隔離測試](ux5-payout-batch-host-patch.test.mjs)及本紀錄。

## 版本與接續

| 階段 | 完整提交與核對結果 |
| --- | --- |
| DEV-4 | `7fa6fd08f5841e494246d0967aa8a7520f42c883` 已在基準內。原診斷保留。 |
| Claude2 交付 | 原紀錄初驗基準 `b70946a130429136c7cf75d9d01f04a08ffb3912`。接手時 `claude2/ux5-bonus-dev-5` 的 `d5b5b8f151145f6e45ccfb8bffc6152dd94f582c`，父提交 `0d93cc96779d0b1430e8d750521208b3893d57fe`。 |
| 本輪分支 | `codex/ux5-bonus-dev-5` 從 `553ea5ce4a74186443235e6d977eb1dcacbd7820` 接入原提交。合併 `1d73893eb5d90defab1491bb922764dbdfbc01e4` 的三檔與原提交逐檔相同，保留作者與歷史。未發現其他同目標補丁或 DEV-5 PR。 |
| 接手重現 | 原測試退出 0、20/20，但 before 斷言接受舊錯誤。`75996bcd9e642ba5e66fee81193a44dffddcfb83` 換成前後共用的十例後，同一份原補丁退出 1、7 過 3 敗。第 7 例在 B 畫面仍送 A/"3"/reject，第 8 例失權表單仍在，第 10 例處理中按鈕未停用。 |
| 修正與回歸 | `77871372739d6c42d2553be6333aa68836f0fcc9` 修正確認撤銷、重入及結果歸屬。`56e58d94cc3ca0b962d5f4703776895af8cd7a17` 追加結果與身分隔離測試，28/28。其補丁遇到建立途中改查其他 ID，202 收據會消失，追加第 30 例重現，預期 B、實際無 ID。 |
| 補丁與測試定版 | `9b6c5931c5262d3de2eb8f8a06206a4c29373077` 補上建立期間的查詢保護，30/30。最終候選含本紀錄，完整 SHA 以 PR head 與同次 handoff 為準。 |
| 後續 dev | `83027a6b4826dbed5de4aa86513474b6c4ad4454` 只前進分析模組與其測試。管理端、M12、診斷與 OpenAPI 無差異，另取此版副本通過套用及型別檢查。 |

## 正式入口與變更邊界

- `/commissions` 的 [CommissionsScreen](../../apps/admin/src/screens/operations.tsx) 依 fetcher 建立 `FetchM12Api`。[CommissionWorkbench](../../apps/admin/src/features/commissions/CommissionWorkbench.tsx) 在 API 身分變更時重掛 `WorkbenchSession`，把 `api` 與 `prefillRunId` 傳給 `PayoutPanel`。補丁只改這個子元件，原呼叫端與 props 維持相容。
- `refresh`、輸入編輯、建立及卸載使先前查詢失效。讀取成功須符合請求 ID、正整數版本和同版強 ETag，晚到的成功及錯誤都不得寫入。切換及重新查詢即撤銷舊確認，重新開表明示 ID 與版本，理由清空。
- `submitDecision` 核對可用動作、`approval_pending`、當前 ID、版本及查詢序號。同步鎖在產鍵前生效。核定通知保留送出原件與版本，晚到結果不得覆寫新查詢。無法核對的結果提示查原批次，只能手動查詢，不自動重送。原建立命令等待 202 時停用查詢，避免丟失新批次 ID。
- [FetchM12Api](../../apps/admin/src/features/commissions/api.ts) 保留 `GET /api/v1/commissions/payout-batches/{batch_id}` 及 `POST .../{batch_id}/approval`。核定帶 `If-Match`、`Idempotency-Key` 與 `{decision, reason_code}`。沿用 [OpenAPI](../../api/openapi.yaml)、[PayoutBatch](../../apps/admin/src/features/commissions/types.ts)、[failedState](../../apps/admin/src/features/commissions/viewState.ts)。[CommissionService](../../apps/api/src/modules/commissions/service.py) 以租戶、`commission_approver`、製作人、狀態、版本及控制總額管制核准，`_payout_actions` 提供允許動作。拒絕的 `reversed` 由 [domain.py](../../apps/api/src/modules/commissions/domain.py) 映射為 `failed`。
- 未修改 API、事件、RBAC 或 migration。`commission.payout_batch` 仍按租戶 UUID、批次 UUID 及整數版本識別。沒有新增支付、匯出或回執命令。

## 同組十例實測

Node v22.23.5、Vite 8.3.8、React 19.3.1、jsdom 26.1.0。測試在暫存副本掛載正式 `CommissionWorkbench` 與其 `PayoutPanel`，僅替換 `FetchM12Api` 的網路端，控制 Promise 順序。記錄實際路徑、版本、JSON、產鍵次數與相異鍵數，不輸出鍵值。A、B 為合成 UUID 尾碼 01、02，起始版本 3、8。`PAYOUT_BASELINE` 只決定是否套用補丁，兩版共用相同的產品斷言。

| DEV-4 情境 | 正式未套用 | 隔離套用後 |
| --- | --- | --- |
| 1 B 先回、A 晚到 | 已顯示 B 又退回 A | 查詢欄及結果保持 B |
| 2 A 先回、B 未回 | 中途顯示 A，最後才變 B | 中途查詢欄 B、無結果 ID、顯示「載入中…」，最後為 B |
| 3 B 成功後 A 錯誤 | B 消失，出現 `ui_unexpected_error` | B 保留，無警示 |
| 4 初查無權 | 無核定入口，0 筆 | 相同 |
| 5 取消 | 關表、保留 A，0 筆 | 相同 |
| 6 單次核准 | A/"3"/approve，1 筆，成功關表 | 相同，顯示已核准 |
| 7 A 選拒絕後查 B | 舊理由 `CHECK_A` 送到 B/"8"/reject | 舊表消失，0 筆、0 鍵。重新開表預設核准、空理由，明示 B 版本 8。輸入 `CHECK_B` 才送 B/"8"/approve 一筆 |
| 8 查無核定權的 B | 舊表仍送 B/"8"/approve | 無核定入口、無舊表，0 筆、0 鍵 |
| 9 同一 act 連點 | 2 筆、2 鍵 | A/"3"/approve 1 筆、1 鍵 |
| 10 處理中另一次點擊 | 2 筆、2 鍵 | 按鈕停用，另派送 submit 事件仍共 1 筆、1 鍵 |

第 7 例明確採用 DEV-4 文件允許的「切換即撤銷、重新確認」分支。另在已套用副本執行未改動的 `ux5-payout-batch-binding.test.mjs`，退出 1、9 過 1 敗。該檔第 7 例直接對已撤銷的表單呼叫 `querySelector` 而發生 TypeError，保留這個不相容結果。接回時需由原交付線同步更新該舊案例。上表的第 7 例另驗撤銷與重新送出的完整契約。

### 額外 20 例

| 測試序號及位置 | 補丁版實測 |
| --- | --- |
| 11–13、29，`editQuery`／`refresh`／`DecisionForm` | 編輯即撤銷，同批次失權或版本變更也不沿用。重新確認可送新版拒絕。錯 ID、缺 ETag 或版本不合均無核定入口。 |
| 14–16，`submitDecision`／`failedState` | 403 隱藏內容、412 提示目前版本、422 顯示錯誤。保留 A 版本 3 的核定脈絡，查回版本 5 並重新確認才送新命令。 |
| 17–22，`matchesBatch`／`DecisionNotice` | 斷線、503、錯批次、錯租戶、舊版本與決定不符都顯示結果未知，保留送出前狀態。手動 GET 原批次讀回已核准，始終 1 筆、1 鍵。 |
| 23–27，回應順序與解鎖 | A 的成功、拒絕或未知各自標明原件，不污染 B。處理中開始的查詢不能解除同版保護，較新的 A 版本 5 不退回 4。 |
| 28，`WorkbenchSession` | 更換 API 卸載後，舊查詢及命令回應均未出現在新身分畫面。 |
| 30，`submitCreate` | 合成 202 仍為組裝中的 B，舊查詢無法取代收據，無核定入口。 |

## 重跑與退出碼

從庫根執行。兩項未套用檢查各退出 1，均為 3 過 7 敗，第 1、2、3、7、8、9、10 例都是 `ERR_ASSERTION`。補丁版同組退出 0、10/10，全套退出 0、30/30。四次均無跳過、取消或待辦。TAP 的 `intermediate`、`screen`、`generated`、`distinctKeys` 及 `actual` 可重現上表。

```sh
testfile=tests/diagnostics/ux5-payout-batch-host-patch.test.mjs
node --test --test-reporter=tap tests/diagnostics/ux5-payout-batch-binding.test.mjs
PAYOUT_BASELINE=1 node --test --test-reporter=tap --test-name-pattern='^DEV-4 ' "$testfile"
node --test --test-reporter=tap --test-name-pattern='^DEV-4 ' "$testfile"
node --test --test-reporter=tap "$testfile"
```

補丁 SHA-256 為 `bb81a958013c1f11493c3ffdd26e65d47faef2733f293d9302ce1cd335bdec7c`。`git apply --numstat` 僅列 `118 24 apps/admin/src/features/commissions/PayoutPanel.tsx`。兩個基準的來源 blob 都是 `bd0bb4863de6f1a6240a39498dc01556cb5eaafc`，套用後為 `c1ab14b0c57fde4913e9bd0cb27b38709a794650`。套用、反向檢查、TypeScript 7.0.2 與差異空白檢查均退出 0。

```sh
patch="$PWD/project/ux-v5-evidence/UX5-BONUS/payout-batch-host.patch"
git apply --check --index --whitespace=error "$patch"
git diff --check origin/dev...HEAD
(
  set -eu
  copy=$(mktemp -d)
  trap 'rm -rf "$copy"' EXIT
  git archive 553ea5ce4a74186443235e6d977eb1dcacbd7820 apps/admin | tar -xf - -C "$copy"
  cp -a "$(realpath apps/admin/node_modules)" "$copy/apps/admin/node_modules"
  git -C "$copy" apply --check --whitespace=error "$patch"
  git -C "$copy" apply --whitespace=error "$patch"
  git -C "$copy" apply --check -R "$patch"
  cd "$copy/apps/admin"
  node_modules/.bin/tsc -b --force
)
```

Python 3.12.3、pytest 9.2.0。最初合併兩目錄執行遇同名 `conftest.py`，收集退出 2。按 CI 分開執行後，佣金 36 過、財務 6 過、既有工作台政策比較 1 過，均退出 0。財務測試有 Starlette TestClient 棄用警告。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -p no:cacheprovider tests/modules/commissions --tb=short
python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_finance.py --tb=short
node --test --test-reporter=tap tests/modules/commissions/ux5-policy-comparison.test.mjs
```

## 仍待驗收

Antigravity 須獨審同一 PR head，CI、合併及後續驗收由既有流程記錄。此處只驗本地元件、合成 fetch 與既有模組回歸。未啟動服務、瀏覽器或資料庫，未驗真實 HTTP 授權、持久去重、實際發放或薪酬回執。

正式接回由 UX5-BONUS 原交付線與 ATTRIBUTION 協調 `PayoutPanel.tsx` 寫入權，在當時基準重驗套用、權限、原件讀回與操作流程。母卡仍保留 FOUNDATION、ATTRIBUTION、LEDGER 相依、政策核定、REQ-M12-011 職責分離與回執、S15.4／S15.5、E2E-03／05、`operational_acceptance_sha` 及 `ux_v5_acceptance_report`。
