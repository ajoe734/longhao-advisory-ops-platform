# UX v5｜同版E2E、正式接線與交付判斷

## 1. 已有的實際證據

- #149已合併UX5 runner及收據基礎。
- #181候選 `f8f0f7aa87778dcc6580ba13ba993fd41bc0d15b` 的run **49786201894** 已成功。UX5 job checkout與候選一致：59個runner pytest、822個Node/DOM測試零skip；Chrome158在1280/1440/1600三寬的S00.1讀取/篩選正例及刻意失敗負例。
- 正例收據為 `PARTIAL / PASS:1 / NOT_RUN:354 / acceptance:NOT_RUN`。1個PASS只是S00.1的一部分probe，不能換算為1/355產品完成率。
- 瀏覽器使用正式App及 `/admin/?as=service-agent#/work`，但provider為synthetic、儲存memory，runner禁止非GET/HEAD；不含簽章/報價/退款等寫入。
- #181把npm/jsdom安裝提前，補回目前dev CI略過的17項M01 DOM案例。#173一般回歸為1,155頂層pytest/17skip，#181一般回歸為1,172/0skip；77個UX4 subtests另計。
- #181尚未合併；一般回歸checkout `1c913719` 與UX5專項checkout `f8f0f7aa`不同，不能相互替代。當前dev exact SHA無獨立Actions run，符合目前非dev push觸發方式，不代表CI故障。

完整原始log、job、artifact元資料、scope與三組PR承接證據見 [ci-and-dispatch-evidence.md](ci-and-dispatch-evidence.md) 及 [JSON](ci-and-dispatch-evidence.json)。本次讀實際既有CI；未重新執行產品或瀏覽器測試。

## 2. 七條業務旅程

沿用 [12/15完整E2E定義](../2026-12-15-ux5/e2e-acceptance-plan.md)，本次補進度與未完成部分，不重新定義另一套流程。

| E2E | 操作旅程 | 本次確認仍需完成的重點 |
|---|---|---|
| E2E-01 | 完整網站註冊→資料核對→匹配→承接/契約/付款條件→有效權益 | #185接正式入口、固定Profile人審結果與下游；各條件獨立狀態，多契約例外 |
| E2E-02 | Pantheon決策→原稿採用或可選修訂→本人確切簽署→自動發布→共用報告/私人建議 | 原稿首版、已閱版本、#182模型/方案閱讀牆、未可讀不先交付、更正撤回 |
| E2E-03 | 合格來源→分派/需求→固定報價→客戶接受→契約→收入/成本/獎金/KPI | S06不直接商機；S13三模式；成熟已指派分母；正式成本及帳務全鏈 |
| E2E-04 | 契約義務/客戶詢問→同案跨角色服務→完成/重開→成本 | 年度回顧生成履約義務；#133接完整義務/日程；工時及正式成本來源 |
| E2E-05 | 終止/退費/重複款/拒付→核決/原回執→收入/獎金調整 | 終止與退款時間分離、重複扣款不終止服務、E與佣金追調各一次 |
| E2E-06 | AML/資格/衝突→受限處理/申報/補正→獨立稽核 | #178申報UI/API/持久化、#174正式契約、#180母體/原件及獨立複查 |
| E2E-07 | 外部未知/撤權/版本衝突→原請求查詢→恢復/隔離→稽核 | 沿用已合併恢復；補正式跨程序持久化、事件重播、資安/個資/供應商/DR |

各domain owner沿原workpacket實作自己的正常、例外、退回、恢復與副作用斷言；UAT-PREP負責框架、同輪資料、CI及證據校驗。不得把所有業務寫入案例推給PREP或等待全部模組完成才開始。

## 3. 驗收必須保留的欄位

- 原89 flow / 199 exception / 60 mode / 7 journey識別與實際route、actor、testID。
- product_sha、tool_sha、candidate SHA、CI實際checkout、merge SHA、operational_acceptance_sha分欄。
- 同run/tenant的合成customer、contract、portfolio、report-version、payment等關聯。
- 操作前後原件、權限/政策/來源版、原command/idempotency鍵、audit/outbox/inbox與副作用計數。
- 實際帳務/權益/交付結果；截圖或頁面顯示不能單獨證明。
- provider_mode、persistence_mode、執行環境與缺少的外部條件。
- PASS/FAIL/BLOCKED/NOT_RUN/N/A附明確理由及獨立審查；skip、工具無法跑、未知不能改成PASS。

最終同SHA驗收使用整合後版本。只載入14模組的 `readiness.release_gate_passed` 不是全產品發布核准：目前公式僅 `loaded == 14 and not broken`，synthetic環境也可符合。

## 4. 交付狀態

| 面向 | 目前證據判定 | 剩餘要求 |
|---|---|---|
| 原設計/拆工 | 24任務/117W、89/199/60/7完整 | 沿用，逐項附實測證據 |
| 產品方向 | 大致對齊，但S06及#182共用報告有已核實偏差 | 按ACT-01/02修業務規則及測試 |
| 正常業務路徑 | 多模組已有基礎及局部增量 | 原稿採用、Profile核對、S13報價、AP成本、申報/治理正式入口 |
| UI及業務E2E | #181只有S00.1局部讀取probe，完整驗收未證明 | 真操作、寫入/副作用、必要角色/狀態/三寬/Windows Edge |
| 正式內部接線 | 部分SQLite演練，核心plugins主要memory/fake | 本庫正式repository、內部權威ports、交易/事件/重啟 |
| 外部provider | 有本庫port/mock；真外部未接項仍在 | 固定外部契約版本與可取得sandbox，未取得列NOT_CONNECTED |
| 公司正式設定 | 價格/獎金/AML/簽署/保存等依既有decision register | 政策版本與適用範圍核定；不攔其他工程 |
| 現場supervisor | 本輪未讀live/archive/active release | NOT_OBSERVED，不從昨日NOT_IMPORTED或PR數推現場 |
| main發布 | main/dev歷史分歧98/5 | 正常人員promotion；保留有效舊文件，v5語意不被UX4覆蓋 |

這些面向用於完整交付判定，不縮減十四模組，也不額外要求使用者逐項批准才繼續原授權工程。
