# UX5-CATALOG-DEV-8 型錄正式入口接回證據

[母卡 UX5-CATALOG](../../project/ux-v5-workpackets/UX5-CATALOG.md) W02、W04，S02.2，接回 `#/catalog` 的 PortfolioCatalogScreen。分支 `codex2/ux5-catalog-dev-8` 只交付[完整補丁](../../project/ux-v5-evidence/UX5-CATALOG/catalog-screen-host.patch)、[回歸探針](ux5-catalog-screen-host-patch.test.mjs)及本證據。正式入口仍待有寫權的整合線套用，未改 PROFILE、母卡、原候選或共享原檔。

## 基準與比對

- B 為派工後 fetch 的 origin/dev 及分支共同基準 `b70946a130429136c7cf75d9d01f04a08ffb3912`。最後 fetch 的 D 為 `0d85634aae5bb0537647ecfbdaaf04f843373155`，新增 #387 定價四檔。兩版執行 `git merge-base --is-ancestor d52d6e84b542d8b2c5bbff549bc95c8023c6ae3b <SHA>` 均退出 0，包含 DEV-7 #247 強 ETag。未改寫分支，另以 D 驗證接回。
- 探針 `01e051a9d6ad8546f86274079863b0e446c4cb22` 在 B 的三個操作皆因找不到面板原因欄失敗。首修 `c8c98611671d6cd10758e2d60ced31c000e82539` 連同型別檢查 4/4。擴充版 `7dc318d0c27884a6e46c2f4b5fddbd7e1c72ae5a` 再限制晚到狀態的版本。受測程式 H 為 `aabd00947976db4e45d761d7e39334919f3f9786`，其後只增本說明。最終候選全 SHA 見同分支 PR head 與 handoff，完整交付差異用 `git diff b70946a130429136c7cf75d9d01f04a08ffb3912...HEAD`。
- [原庫 PR203](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/203) 保持 OPEN，base `1a76a03465e084ac821163e8a2211bd7ff3fa3ee`，head `a4555f417f4452f9b510393d65c626211defb020`。以 `gh pr diff 203 | git patch-id --stable` 和 `git diff 1a76a034...a4555f41 | git patch-id --stable` 比對完整 496 行，皆為 `063e3d0f46af2b46cb1b110cfc183cf8bddf3341`。[ux5-uat 失敗](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50058873147/job/154324117403)，同 run 的 contracts-and-documentation 和 database-runtime-and-isolation 成功，均不轉作本卡證據。

| PR203 路徑尾段 | PR 增／刪 | PR head 至 B 增／刪 | 本補丁界線 |
| --- | --- | --- | --- |
| features/catalog/CatalogWorkbench.tsx | 11/2 | 109/54 | 保留 picked、核對詳情與開關。只接審查原因、選取有效性和列鎖 |
| features/catalog/PortfolioSourceDetails.tsx | 117/0 | 45/23 | 沿用來源缺漏、標籤與紀錄顯示，零變更 |
| tests/modules/catalog/ux5-source-details.md | 49/0 | 68/34 | 不覆蓋舊證據 |
| tests/modules/catalog/ux5-source-details.test.mjs | 254/0 | 144/23 | 原測試不改，包含於 72 例 |

## 接回內容與驗收

補丁 SHA-256 為 `ecfb6f48455f0824054a43cd25a7a66d1c935d0faca61ae4902d9967042aa4e8`。完整六檔差異為 +154/-79。以下路徑只存在於補丁內。UI 位於 apps/admin/src。App.tsx 依 identity.key 與 location 重掛，authorizedFetch 綁定身分。清單來自 FetchCatalogApi.list，動作按 API service.py 的 list_staff、_allowed_actions 和 review 決定，未依 UI 角色推定權限。

| 驗收／觸發 | 原始碼與修改 | B → 套用 H 結果 | 檢查與限制 |
| --- | --- | --- | --- |
| 1 來源詳情獨立 | 上表四檔、原確認元件最近提交 ccd0aa59f31810341eae1f059304152399eeca21 | PR203 沒有確認元件或正式 host 的差異 | 完整 diff 比對及 S，未動原 PR |
| 2 正式入口 | screens/catalog.tsx +61/-30 移除 confirmImpact、prompt、舊 correction 與直接 reload，保留 StatePanel 比較。features/catalog/CatalogReviewConfirmation.tsx +14/-6 沿用原標題、版本、影響查證、取消及焦點 | B 確認後另開提示。H 同一面板輸入原因，暫停顯示生效與上架影響 | R、N、S、F，JSDOM |
| 3 取消與單次提交 | features/catalog/CatalogWorkbench.tsx +37/-14，reviewBinding、currentReview、confirm 與每租戶每筆鎖。onConfirm 傳 trim 後原因，onReview 加 reason、isCurrent | B 無欄位。H 核定、退修、暫停取消皆零 POST，空白停用，連點一次資產一次命令，ID、If-Match、鍵、body 逐一核對 | N 前三個互動案例及 S |
| 4 失權與 412 | CatalogSession.review、takeDraft、refresh，GET 原 ID 比較狀態、來源摘要、風險。只允許仍授權退修者明按套入，下一次選取比對租戶、ID、模型、版本、快照、揭露及狀態 | B 原流程只比 id/version。H 同版保留原因，異租戶、快照、更新版、撤權、錯筆及重讀 403/503 均不沿用。重選確認才以新鍵送 v4 | N 的 412、denied，S、F |
| 5 晚到與未知 | Workbench.sequence 及 needsRefresh，證據後、命令後、412 重讀後再檢查。已送出未確認的原版須重讀 | H 換身分或改選後不續送上傳中的舊件，舊 POST 或 GET 不取代其他確認，v3 晚到不鎖 v4。斷線及上傳失敗均無自動重送 | N 的 late、reload、identity、unknown、upload，S。重讀清單無法證明外部受理 |
| 6 隔離回歸 | apps/admin/tests/foundation.test.mjs +5/-8，tests/modules/catalog/ux5-review-inflight.test.mjs +34/-18、ux5-service-impact-ui.test.mjs +3/-3 改操作欄位、檢查不開舊彈窗、重讀鎖及版本遞增回應 | 初跑 S 61 過 11 敗，其中 2 缺 design/tokens.json，9 依賴舊提示、解鎖或同版成功 fixture。補齊 design 並移植上述測試後全過 | N、S、F，Antigravity 與 hosted CI 待同 SHA 排隊 |

## 重跑紀錄

Node 22.23.5。於倉庫根目錄備妥 admin 相依套件。R 與 N 使用 H 同一份探針。R 在 B 退出 1，通過／失敗／略過為 1/21/0，型別通過，21 例都在首個面板欄位斷言停止，不能據此宣稱舊版逐項發生後續競態。N 於 B、D 均退出 0，22/0/0，含暫存目錄 git apply --check、git apply 及 tsc -p tsconfig.app.json 指定暫存 tsBuildInfoFile。S 與 F 在 D 套用後分別 72/0/0、3/0/0，退出 0。Vite build 退出 0，有大於 500 kB 的 chunk 警告。git diff --check 通過。

```bash
p=project/ux-v5-evidence/UX5-CATALOG/catalog-screen-host.patch
d=tests/diagnostics/ux5-catalog-screen-host-patch.test.mjs
CATALOG_BASELINE=1 node --test "$d"  # R 預期失敗
node --test "$d"                    # N
v=$(mktemp -d)
git archive 0d85634aae5bb0537647ecfbdaaf04f843373155 apps/admin tests/modules/catalog design | tar -x -C "$v"
git archive HEAD "$p" "$d" | tar -x -C "$v"
ln -s "$PWD/apps/admin/node_modules" "$v/apps/admin/node_modules"
(
  cd "$v" || exit 1
  node --test "$d" &&
  git apply --check "$p" && git apply "$p" &&
  node --test tests/modules/catalog/*.test.mjs && # S
  cd apps/admin && node_modules/.bin/vite build &&
  node --test --test-name-pattern='^catalog ' tests/foundation.test.mjs # F
)
```

測試用 Vite 記憶體建置 src/main.tsx，合成身分與 HTTP 替身，保留真實 React、工作台、確認、FetchCatalogApi 和命令序列。未啟動伺服器、瀏覽器或 Docker。無 API、資料表、migration、RBAC、事件或正式設定變更。沿用 review_portfolio_catalog 的強 If-Match、Idempotency-Key 及 action/reason_code/evidence_ref。未驗 PG、正式身分、真實附件、跨頁去重、外部 provider 或全量 UAT。預覽權與審查權仍分開。正式接回線須在新候選重跑上述套用後測試、獨審及 CI，另由母卡保留業務與外部驗收。
