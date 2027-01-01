# UX5-SUBSCRIPTION-DEV-8 · S04 合併版 Windows Chrome 原件

接回 [UX5-SUBSCRIPTION](../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 的 S04.1 至 S04.3。產品固定為 `18fa6b77ae42e27f3bc12a7f709d011ba43b42c8`。本卡只新增本目錄五檔與[工作流](../../.github/workflows/ux5-subscription-windows.yml)，不改產品、產品測試或原卡候選。

**結論：工具檢查通過，產品判決失敗。** 版面測試兩種尺寸都通過，13 個專屬狀態 12 項通過、1 項失敗（S04.2 無權限），沒有未執行或工具錯誤。這項失敗登記在 `run_subscription.py` 的 `KNOWN_DEFECTS`。工作流最後一步核對實際失敗是否與登記完全相同，相同才放行並顯示警告，所以**工作流綠燈不代表產品通過**，產品結果以收據為準。多出失敗、原因改變、有未執行項，或登記的缺陷已消失，都會紅燈。

## 原件

|項目|值|
|---|---|
|產品 SHA|`18fa6b77ae42e27f3bc12a7f709d011ba43b42c8`|
|工具 SHA|`e25562631ca2e31356bdfcb3aa6e18abac967a5a`|
|執行|[53121526555](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53121526555)，第 1 次|
|產物|`ux5-subscription-chrome-53121526555-1`（artifact 18393079854），自 2027-01-01 起保留 90 天|
|產物 ZIP SHA-256|`8bc55e259233effcfdf672098470d481acaf9bc12c59b8e54b8d2296b071e18d`|
|收據 SHA-256（取自 Collect 日誌）|`de1cda46df97b04f25f4b9d226d063385c46f87150ef87791ed1973c2c7c9d73`|
|瀏覽器|託管 Windows，Chrome 159.0.8154.59|

收據綁定工具 `e2556263` 與執行 53121526555。填寫本頁的提交只改 README，其餘五檔與 `e2556263` 相同，用下列命令核對，應無輸出：

```sh
git diff --stat e25562631ca2e31356bdfcb3aa6e18abac967a5a HEAD -- \
  .github/workflows/ux5-subscription-windows.yml tools/ux5-subscription-windows \
  ':!tools/ux5-subscription-windows/README.md'
```

之後的提交會自動再收一輪，那些執行的編號不寫回本頁。不同輪的檔案不可混用。

產物的 `evidence/` 內容：

- `report.md`：逐項結果與圖檔連結，從這裡開始看。
- `receipt.json`：雙 SHA、run、attempt、逐項斷言、每個檔案的 SHA-256。
- `layout.tap`、`layout-<產品 SHA>/`：產品原測試的完整 TAP 與 26 張圖，每種尺寸 13 張。
- `<狀態>.json`、`<狀態>-<步驟>.png`：補拍的操作步驟、合成回應、畫面觀察與 1440×900 原圖。

## 13 個專屬狀態

依據為[畫面清單](../../project/reviews/2026-12-15-ux5/screen-acceptance.json)的 `specific_states`。產品測試的 13 個圖名只有 `S04.2-denied` 直接對應一個專屬狀態，其餘 12 項由 `subscription.mjs` 載入同一份建置補拍。

|畫面|狀態|結果|原件|看到的內容|
|---|---|---|---|---|
|S04.1|正常自動推進|通過|`auto-matrix` `auto-summary` `auto-panel`|沒有阻塞項，等待服務起始，到期自動重驗。條件矩陣內沒有手動通過鈕|
|S04.1|款項待查|通過|`payment-matrix` `payment-summary` `payment-panel`|只有財會收款阻塞，帶原款項 ID，請勿再次付款，沒有 AML 原因|
|S04.1|簽署結果未知|通過|`signature-matrix` `signature-lookup`|查詢後顯示原簽署事件與最後查詢時間，查明前不可重簽|
|S04.1|前台未開通|通過|`website-matrix` `website-notice`|權益已開通，LegendFlow 待查原回執，由資訊維運處理，不需再付款或簽署|
|S04.1|資料載入錯誤|通過|`outage-unavailable` `outage-restored`|503 時顯示無法確認與最後成功時點，不顯示待簽或未付款。重新查詢後恢復|
|S04.2|待決定|通過|`undecided-reason`（兩個步驟畫面相同，共用一張）|列出待決原因，三種決定可選，未選前不能送出|
|S04.2|客戶更新條件|通過|`changed-conflict` `changed-kept` `changed-reloaded`|版本 7 改為 10 時提示內容已改變，草稿保留，重載後才能送出|
|S04.2|暫無合格容量|通過|`capacity-none` `capacity-later` `capacity-consented`|沒有安排時不能承接。改較晚起始須先填客戶同意證據|
|S04.2|無權限|**失敗**|`layout-<產品 SHA>/S04.2-denied-1440`|有「待授權承接人處理」與財會不能替代承接，但沒有轉派操作|
|S04.3|等待客戶同意|通過|`consent-waiting` `consent-service` `consent-cancelled`|新價未生效，原服務使用中，可取消新價並回到原費用|
|S04.3|終止已生效，退款待查|通過|`refund-timeline`|權益截止與退款狀態兩行並列，可重新查詢退款，沒有恢復服務的操作|
|S04.3|續約尚未開始|通過|`upcoming-renewal`|原期間使用中，新期間等待起始，各有日期|
|S04.3|原契約仍並行|通過|`parallel-remaining`|選單約終止時，仍列出另一契約的有效權益|

### 失敗項的最小重現

清單對「無權限」的恢復要求是「可轉派，不允許由財會收款確認替代承接」。

1. 以 `contract-operator` 開啟 `#/applications/00000000-0000-4000-8000-000000000001`，申辦在等公司承接。
2. 按「處理公司承接決定」。
3. 抽屜只有「關閉」可按，沒有「轉派」或「轉授權角色接手」。

產品版的 `apps/admin/src/shell/states.tsx:39` 只在收到 `transfer` 時顯示「轉授權角色接手」，`apps/admin/src/features/contracts_entitlements/AcceptanceWorkbench.tsx:83` 沒有傳入。「我的工作」的轉派清單（`apps/admin/src/shell/assignment.tsx:51` 的 `COMMANDS`）也不含公司承接。修正屬 UX5-SUBSCRIPTION，本卡不改產品。

## 看圖時另外發現的問題

以下不在工具的斷言內，不影響上表結果，請原卡判斷是否處理。

- `capacity-none`：已選「沒有可行的承接安排」，對客說明預覽仍寫「公司可提供您申辦的服務」。此時確認承接已停用，不會送出。
- 抽屜往下捲時，內容會從固定標題列上緣露出，例如 `capacity-none`、`S04.2-1440`、`S04.3-instruction-1280`。
- `S04.2-unknown` 兩種尺寸的畫面都停在抽屜底部，只看到欄位與按鈕停用。「決策結果未知，勿重送」在抽屜頂端，不在可見範圍內，送出後須往上捲才看得到。
- 契約頁主畫面直接顯示 `effective`、`active` 與 UTC 時間，例如 `consent-waiting`。抽屜內多為繁中與臺北時間，但 `S04.3-unknown` 的送出時間仍是 UTC。
- 抽屜的單選鈕與文字分成兩行，選項不易對應，例如 `undecided-reason`。
- 產品版面圖的日期欄顯示英文 `mm/dd/yyyy`，因為該測試使用託管 Chrome 的英文介面。補拍已改用繁中介面，日期欄為繁中。

## 重現

離線檢查不啟動瀏覽器，在工具 checkout 根目錄執行。需要 Node 22、Python 3.12、`PyYAML==6.0.3`、`jsonschema==4.26.0`。

```sh
cd tools/ux5-subscription-windows
node --check subscription.mjs
node --test test_subscription.mjs
python3 -B -m unittest -v test_receipt
```

瀏覽器收證只在託管 Windows 執行。同庫對 `dev` 的 PR 改到本目錄或工作流就會觸發，也可在 Actions 頁手動執行，同時只跑一輪。

核對下載的原件時，`TOOL`、`RUN`、`ATTEMPT` 與摘要都取自該輪的工作日誌，不可用自己算的摘要代替。`verify` 會從原件重算每一項判決。

```sh
gh run download "$RUN" -D /tmp/s04
python3 -B tools/ux5-subscription-windows/run_subscription.py verify \
  --output "/tmp/s04/ux5-subscription-chrome-$RUN-$ATTEMPT/evidence" \
  --tool-sha "$TOOL" --run "$RUN" --attempt "$ATTEMPT" --sha256 "$DIGEST"
```

`verify` 只回答工具是否可信：0 通過，2 工具或原件有問題。把 `verify` 換成 `verdict` 會連產品一起判定，產品失敗或有未執行項時退出 1，目前就是 1。再加 `--check-known-defects` 則與工作流相同，失敗與登記完全相符時退出 0。

## 驗收對照

|驗收|證據|
|---|---|
|實際 checkout 固定產品，收據分列雙 SHA、run、attempt|工作流 Bind 步驟、`receipt.json` 的 `meta`、`revisions.txt`|
|產品原測試在 Windows Chrome 實跑，TAP 與 26 張圖逐張摘要|`layout.tap` 為 2 過 0 略過，`receipt.json` 的 `layout`|
|13 個專屬狀態各有原件，不以其他狀態代替|上表。同一張圖不能由兩個狀態使用，見 `test_two_states_cannot_claim_one_layout_image`|
|拒絕混版、缺圖、重複圖、略過、摘要不符|`test_receipt.py` 的 `Receipt` 各反例|
|產品失敗照實保留|收據的 `product_verdict` 為 `failed`。登記以外的任何差異都是紅燈，見 `test_only_the_registered_defect_is_let_through`|
|產品 checkout 收證前後無修改|`run_subscription.py` 的 `checkouts` 前後各查一次，工作流收證後再查一次，反例見 `Checkout`|

## 範圍

- API 回應全為合成資料，由瀏覽器內攔截提供，不經後端、資料庫、簽署商或金流。形狀沿用產品測試，並以產品版 `api/openapi.yaml` 檢查，不接受契約沒有的欄位。
- 13 個補拍狀態都不送出命令，只證明畫面與可用操作，不證明後端行為。
- 專屬狀態只收 1440×900。1280×800 只有產品測試的 13 張圖。
- 本卡沒有登錄任何驗收。原卡的 `operational_acceptance_sha`、`ux_v5_acceptance_report` 與畫面清單仍待 UX5-SUBSCRIPTION 的獨立審查者核驗後登錄。終止後的退款評估清單 G2 屬 UX5-REFUND。
