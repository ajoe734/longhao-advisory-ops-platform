# UX5-RESEARCH-DEV-8 簽前資格與確切版本查詢

接回 UX5-RESEARCH W03/W04、PR323 `260042368d5d516d5e514089d90e923645e75b72` BUS-20-03、E2E-02。DEV-7 的 PR372 候選 c5f903fa 已合入本次 base `e1736cf22692877a839b35c8475b97bd029b4a34`。開工核對 Codex2 worker `codex-20261221T052808Z-69ae89ff` 在獨立工作樹 codex2-ux5-research-dev-8 執行，無 DEV-7 活躍工作樹或 worker，無本卡既有候選。分支 `codex2/ux5-research-dev-8`。程式與測試 head `68f9d00f23a25fd9c4f13af9323b0c59ff014512`，後續僅補此證據與契約提案。最終完整 SHA 以同卡 handoff 的 CANDIDATE_SHA、PR head 和測試讀回為準。

## 驗收與重現

基準上加入 test_ux5_signing_preview.py 第一案，執行 `python3 -B -m pytest -q tests/modules/report_signature/test_ux5_signing_preview.py --tb=short`，1 敗，實際路由 404。65540f95 同案 1 過。1eff24d6 尚無 typed client，加入新 Node 案例後執行 `node --test --test-name-pattern='and valid' tests/modules/report_signature/ux5-signing-preview.test.mjs`，退出 1，previewSigning 缺失。b1b8b4d8 起該檔 19 過。

| 驗收項 | 原始碼及可重跑測試 | 結果 |
| --- | --- | --- |
| 登入與隔離 | apps/api/src/modules/report_signature/http.py 的 create_fastapi_router、M07Controller，service.py 的 preview_signing、_check_access。test_ux5_signing_preview.py 的 authentication_scope、platform_auth、change_during_lookup | 實際 TestClient 路由與平台登入。未登入、非 staff、錯角色、跨租戶、偽造身分欄位、版本撤權均拒絕。 |
| 本人、利益衝突、未知 | _preview_qualification、qualifications.verify、_signing_denial。live_authorities、platform_auth_and_live_people_conflict | 合成本人有效。過期、異人、回傳主體不符、真實 People 程式處理合成利益申報後皆無效。來源失敗、缺政策或格式錯誤為未知。 |
| 同版證據、無副作用 | _signable_version、preview_exact_evidence、change_during_lookup、no_business_change | 同版報告、建議、通路、受眾與覆核一致。缺標籤、版本競爭、來源取代皆阻擋。無新增 session、命令收據、簽章、outbox 或發布。 |
| 簽署重新核對 | request_analyst_signature、command_rechecks_after_valid_preview | 有效查詢後仍拒絕舊 CAS、利益衝突及資格撤銷。恢復案例見下。 |
| 用戶端 | apps/admin/src/features/report_signature/api.ts 的 FetchM07Api.previewSigning、types.ts 的 SigningPreview，ux5-signing-preview.test.mjs | Vite 載入正式 client，合成 fetch。驗證三態、每項證據異動、缺失或新版 ETag、412、等待中原物件被改。單次查詢，不代換已閱內容。 |

## 本機命令

在程式與測試 head 執行，以下均退出 0。Python 3.12，Node 22.23.5。M07 71 過（含新增 15），恢復 8 過、8 未選，兩次均有 Starlette httpx 棄用提示。Node 80 過（含新增 19）。無跳過、無失敗。型別、差異與公開庫範圍檢查通過。

```sh
set -eo pipefail
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -B -m pytest -p no:cacheprovider -q tests/modules/report_signature --tb=short -rs
python3 -B -m pytest -p no:cacheprovider -q qa/test_ux_v4_recovery.py -k signature --tb=short -rs
node --test --test-reporter=spec tests/modules/report_signature/*.test.mjs | tail -10
npm --prefix apps/admin run typecheck
git diff --check e1736cf22692877a839b35c8475b97bd029b4a34 HEAD
python3 scripts/check_public_repository.py
```

## 接回與限制

見 [內部契約提案](../../../database/proposals/ux-v5/research/signing-preview-contract.md)。未改中央契約、事件、資料庫或 migration。未改 research.tsx、ProgressPanel 或畫面。SignScreen 仍須保存已閱 ETag，移除非空 ID 判合格與送出重新 GET 代換版本，直接接新查詢、差異重閱和 DEV-7 確認，不保留雙路徑。現有 getReportVersion 仍需 analyst 或覆核角色，單有 analyst_signer 的已閱內容取得權限須由宿主整合時核對。未執行瀏覽器、PG、外部資格登錄或真實專業簽署與發布。僅模組、平台合成情境與 client 行為證據。Antigravity 同候選獨審、CI、合併及母卡外部驗收待追蹤。
