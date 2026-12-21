# UX5-RESEARCH-DEV-10 正式 SignScreen 宿主補丁

接回 UX5-RESEARCH W03、W04／BUS-20-03／S07.1，對應 M07-001、002、003、005、007、009、011。Codex2 唯一寫入，指定原生工作樹與分支 `codex2/ux5-research-dev-10`。起始無同名遠端或 PR。派工與 start 後 show 核對 owner Codex2、reviewer Antigravity。工作樹預設 Git 作者為 Claude2，本卡所有提交單獨指定 Codex2，未變更共享設定。審前須由 Antigravity 再核對實際候選作者、獨立性與原生准入，無容量留待審。

- fetch 後 origin/dev 與起始 HEAD 均為 `2730a11cf12bb520bf14ed604cb1e2854e2649f2`。對 `1e0a29e89b8a34ae3fad1fa804eafb605eee1dba` 執行 git merge-base --is-ancestor 至 origin/dev 退出 0。
- 補丁與測試 head `beca7fe9097e09ba71684ddc55607710ef128b38`。後續只提交本證據。含證據的完整候選 head 見同卡 handoff CANDIDATE_SHA 與 PR 本文。
- [steward patch](../../../project/ux-v5-evidence/UX5-RESEARCH/sign-screen-host.patch) SHA-256 `f72a9852d34358d35b05a4adcdd5fb819c14e9279d5a851af53d69013731ab41`。僅 apps/admin/src/screens/research.tsx 的 import 和 SignScreen，133 增、22 刪。保留 screens/index.ts UI-16 與其他畫面。共享原檔、DEV-9 控制器及母卡未改。

## 接回與本機重跑

在上述基準的乾淨副本執行。下列命令從交付分支根目錄建立暫存樹。先跑測試，測試本身會在獨立副本檢查並套用一次。接回時由 steward 在其工作樹使用相同的 git apply --check 與 git apply，並將雙版本探針的舊版來源固定在上述基準，避免對已接回的宿主重複套用。

```bash
set -e
p="$PWD/project/ux-v5-evidence/UX5-RESEARCH/sign-screen-host.patch"
sha256sum "$p"
for suite in sign-screen-host signing-preview-session signature-request-recovery; do
  node --test --test-reporter=spec "tests/modules/report_signature/ux5-$suite.test.mjs"
done
tree=$(mktemp -d)
trap 'rm -rf "$tree"' EXIT
apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.app.json --tsBuildInfoFile "$tree/base.tsbuildinfo"
git diff --check 2730a11cf12bb520bf14ed604cb1e2854e2649f2 HEAD
git diff --exit-code 2730a11cf12bb520bf14ed604cb1e2854e2649f2 -- apps/admin/src
mkdir -p "$tree/apps/admin"
cp -r apps/admin/{src,tsconfig.app.json,package.json} "$tree/apps/admin"
ln -s "$(realpath apps/admin/node_modules)" "$tree/apps/admin/node_modules"
(
  cd "$tree"
  git apply --check "$p"
  git apply "$p"
  apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.app.json --tsBuildInfoFile "$tree/host.tsbuildinfo"
)
```

Node v22.23.5，以上檢查退出 0。宿主 31 過（含兩項舊版反例）、DEV-9 會話 44 過、原筆恢復 12 過，合計 87 過、0 敗、0 略過。原樹和補丁樹 TypeScript、兩項 diff 均通過。[宿主測試](ux5-sign-screen-host.test.mjs) 在系統暫存目錄複製 src，依賴用連結，建置及快取均在暫存樹。Vite 分別編譯兩份正式 research.tsx 和 runtime.ts。JSDOM 掛載 SignScreen，沿用 authorizedFetch、FetchM07Api、SignatureConfirmation、SigningPreviewSession 與 signatureRequestRecovery.ts。僅使用合成帳號、HTTP 替身、分頁儲存和期限測試時鐘。

## 逐項證據

下表次數依序為 GET、POST signing-preview、POST signature。舊入口行為由 `6d0647e4dba4e25972d033f5acdc90689991f89f` 的兩項 baseline probe 首次確認。另於暫存副本用上列測試 head 把測試中從 `// Confine` 至 `const patched = await bundle("after");` 的套用區塊替換為 `const patched = before;`，跑 `node --test --test-reporter=spec --test-name-pattern='^patched blocks' tests/modules/report_signature/ux5-sign-screen-host.test.mjs`。舊版退出 1，0 過、2 敗、0 略過，分別實得 enabled=true 及多出一筆未閱送簽。正式雙版本測試的相同兩項修正版斷言均過。

| 觸發 | 實際呼叫端與修復 | 宿主結果 |
| --- | --- | --- |
| 非空憑證 | signer 移除非空推定。完整 UUID 觸發 session.preview，僅目前 review.qualification 為 valid 才顯示已閱框 | 舊 4/0/1，補丁 invalid 1/1/0。已有勾選後換憑證，unknown、離線、異人、包、通路、受眾、ETag 不符各 1/2/0 |
| 讀取及送簽 | 保存 getReportVersion 整份 Versioned；sign 僅以該次 review.submit(true, key) 交付。刪除重抓代換，保留 API target GET | 舊 4/0/1，將已閱 4 偷換為 5。補丁整包或版次、兩摘要、覆核任一改變各 2/1/0。初讀 ETag 不符不重建，缺權限或覆核不預覽 |
| 切回同值、卸載、期限 | live ref、版面 effect 清理及 session.invalidate。簽前保留 DEV-7 勾選與獨立確認。長期限分段計時 | 同案重載、已閱包更新、憑證切回、同名換本人及登出後須再勾選。晚到讀取、資格、卸載後結果無效。期限前 1 ms 可確認，當下清除；到期才回 valid 仍停用 |
| 前案送簽未回 | 初版補丁 `70bbe41898881b13df28ee2f33b6136d66ab10d0` 跑 28 項時 27 過、1 敗、0 略過，子元件 pending 阻塞新案。修復 `8482c7f9dcad25afdecb5ed38083c115278d7fe6` 依案件與登入重建子元件 | 28 過，晚到 412 不干擾新案或切回後的勾選。同案重載保留衝突下限 |
| 預覽或簽署 412 | m07Failed(failure, reviewed.value) 顯示衝突，SignatureConfirmation 重載比較 | 舊版 4 仍不能簽，追到 5 須重新檢視。兩次重載後分別 3/3/0、4/3/1 |
| 連點及回覆遺失 | 原 idempotencyKey、SignatureRequestUnknown、api.recoverSignatureRequest | 連點 3/1/1 含成功重載，逐欄比對原五欄本文、If-Match "4"、key 和 correlation。遺失後分頁保留同一原文及識別，查原筆從版本未前進、待查至 verified 後清除，含恢復 GET 共 9/1/1 |

## 尚待交付

本卡僅交補丁。送交 API 後無法由 UI 撤銷已交付命令，仍由伺服器核驗授權、版本、期限及簽章。沿用既有契約，未動事件、資料庫、migration 或設定，無資料回滾。未執行瀏覽器、PG、外部供應商或正式簽署／發布。資格來源、真實供應商與產品驗收仍待確認。相同候選的獨審、hosted CI 與合併待 lifecycle 收錄。共享檔 steward 接回後才重跑 PREP #358 原失敗步驟及三寬證據，母卡 UX5-RESEARCH 保留原交付及外部驗收。
