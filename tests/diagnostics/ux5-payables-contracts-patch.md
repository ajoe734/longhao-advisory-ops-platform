# UX5-LEDGER-DEV-6 應付契約補丁與隔離驗證

原卡 [UX5-LEDGER](../../project/ux-v5-workpackets/UX5-LEDGER.md) 的 W03／W05，範圍限 UC-15-C 前兩步與 S15.3 的[契約提案](../../database/proposals/ux-v5/ledger/payables-contract.md)。本卡分支 `codex/ux5-ledger-dev-6`，初次交審，沒有相鄰退修候選。

## 基準與重現

`git fetch origin` 後的完整基準為 `0d93cc96779d0b1430e8d750521208b3893d57fe`。以下各版執行 `git merge-base --is-ancestor <SHA> <基準>` 均退出 0。

| 合併版 | 核對位置 |
| --- | --- |
| DEV-3 `8d21e252eaef885c203a5396abc2aa7c4114d7c8` | `apps/api/src/modules/payables/` 的 `composition.compose_payables`、`http.create_router`、`domain.Claim/Verification/Empty`、`ports.Originals`、`service.Payables.execute/_handle/_transition/read` |
| DEV-4 `1660f05b34c68665ce82644360c230beddfaf3d0` | `database/proposals/ux-v5/ledger/payables.sql` 的 `finance.payable`、`finance.payable_history` 與租戶、版本、覆核約束，仍為提案 |
| DEV-5 `06d0491776937cead65fe0070522f4f9b6025ac1` | `apps/admin/src/features/payables/api.ts` 的 `readPayable/decidePayable` 只讀既有案件、核對、送核與核准，工作頁測試經 `tests/modules/payables/ux5-payable-workbench.test.mjs` 組裝 |

基準的 `tests/modules/payables/test_commands.py::proposal` 複製收入事件再附加應付定義，命令、HTTP、PG 測試資料與工作頁橋接均依賴它。乾淨副本用 `Case(PlatformConfig(environment="test"))`、`TestClient(create_app(case.runtime))` 及 `test_http.write(client, case, 0)`，以預期 201 及 (1,1,1,1) 驗證，退出 1。實際為 500 `EVENT_CONTRACT_NOT_REGISTERED`，aggregate、receipt、audit、outbox 筆數 (0,0,0,0)。同版既有 payables 93 通過、契約 240 operations／407 schemas／64 events 及產生器 parity 均退出 0，這些檢查沒有驗到預設目錄的成功寫入。
