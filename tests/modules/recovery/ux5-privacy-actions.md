# UX5-OPS-DEV-7｜UC-21-E 原案可用動作

本卡接回 [UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 S21.3、W01、W02、W04。保留母卡原候選、正式接線、`operational_acceptance_sha` 和 `ux_v5_acceptance_report`。本輪首次實作，沒有前輪退修。此處記錄本庫隔離驗證，外部作業未啟動。

## 基準與實際呼叫端

- 分支 `codex/ux5-ops-dev-7`。指定工作樹原位於 `25935ac0972df5abb41a4a05fb4514b514a3db3f`。查無既有任務遠端分支、PR 或候選，`git fetch origin`、`git merge --ff-only origin/dev` 後基準為 `84561a0df8bc2d6a5db201770eaf2c070e7fd797`。對基準執行 `git merge-base --is-ancestor`，DEV-4 [#175](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/175) 合併 `11ea5b36e515422542270679ff5df2c6c2ecf603` 與 DEV-5 [#205](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/205) 合併 `25935ac0972df5abb41a4a05fb4514b514a3db3f` 均退出 0。
- DEV-6 原生 `show UX5-OPS-DEV-6` 為 done。候選、Antigravity2 核准及 [成功 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50102733243) 都是 `27d7f50ec97dca9829afebf42a4cb3908909574e`。收據的合併可達性原記 unknown。另查 [#220](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/220) 已合併至前述基準，`git fetch origin refs/pull/220/head` 取得同一候選，`git diff --exit-code` 比對實際合併所改五檔，退出 0。
- [工作頁](../../../apps/admin/src/features/recovery/PrivacyRequestsWorkbench.tsx) 的 `RequestDetail` 依 [PrivacyView.allowed_actions](../../../apps/admin/src/features/recovery/privacyApi.ts)、角色與原案顯示按鈕。既有 [create_privacy_router](../../../apps/api/src/modules/recovery/privacy_http.py) 直接回傳 [PrivacyRequests.view](../../../apps/api/src/modules/recovery/privacy.py)。本次只改核心、[新增專項](test_ux5_privacy_actions.py)、[HTTP 提案](../../../database/proposals/ux-v5/ops/privacy-http-contract.md) 與本文件。
- [UC-21-E 原稿](../../../docs/ux-v5/text/UC_21.txt#L216)、[API 授權](../../../docs/09-api-events.md#L41) 與 [職責分離](../../../docs/11-security-rbac.md#L7) 對應已認證 Principal、[PrivacyAccess、PrivacyOriginals、PrivacyReceipts](../../../apps/api/src/modules/recovery/privacy_ports.py)。只有 `execute` 使用既有內部能力。讀取沿用同一份 Original，不寫回動作、不增角色、事件或資料欄位。無 migration。

## 反例

基準核心搭配重現提交 `252e58306b098de1d79fe5ac2edc09fe005a7366`。原案本人與範圍未驗，受理後 GET 200，承辦應可重查補正，但取 `view["allowed_actions"]` 發生 KeyError。下方專項命令於該提交只有此例，0 通過、1 失敗、0 略過，退出 1。修正 `aeca85547e1a7a98fee40e0d471ebfec2a63202f` 後同例 1 通過、0 失敗、0 略過，退出 0。舊版工作頁實跑另見下節。
