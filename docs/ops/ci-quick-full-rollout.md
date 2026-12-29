# CI 先快後完整上線後的實卡紀錄

切換後到取樣截止共有 6 個看板卡 PR 合併，6 個都符合「審查前只有快檢、核准後同版完整檢查一次、六項全過才合併」。每推送一版的平均執行分鐘數沒有明顯下降（後 57.7，前 58.7），因為 6 個候選中有 5 個的快檢跑了全部 33 個模組。

本頁由 `CI-FULL-CHECK-AFTER-REVIEW-20261227-DEV-3` 整理，接回母卡 `CI-FULL-CHECK-AFTER-REVIEW-20261227` 的 Step C。本頁不登錄母卡的 `operational_acceptance_sha`。流程說明見 [ci-quick-full-split.md](ci-quick-full-split.md)。

時刻都是 2026 年 UTC，分鐘數四捨五入到一位小數，合計先以秒加總再換算，因此可能與各列相加差 0.1。

## 選樣

- 切換點是 [PR #672](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/672) 的合併 `04403c090d633c0a865cdd1f23fa7d3928461351`（12-28 07:53:07）。
- 取樣截止是 `origin/dev` 的 `59835aaa1682fb0a9835142a5fd50ed126597fe9`（12-29 00:56:28）。
- 切換後樣本是兩點之間 dev 第一親歷史上的全部提交，共 6 個，都是看板卡 PR，沒有排除任何一個。
- 改制前樣本是 #672 之前緊鄰的 6 個提交，也都是看板卡 PR。#672 本身是切換 PR，兩組都不列入。

```bash
git log --first-parent --format='%H %cI %s' 04403c090d633c0a865cdd1f23fa7d3928461351..59835aaa1682fb0a9835142a5fd50ed126597fe9
git log --first-parent -6 --format='%H %cI %s' 04403c090d633c0a865cdd1f23fa7d3928461351~1
```

## 切換後的六張卡

|PR|看板卡|分支|候選 SHA|合併 SHA|合併時刻|
|---|---|---|---|---|---|
|#692|UX5-ATTRIBUTION-DEV-17|`codex/ux5-attribution-dev-17`|`639bb8a5ec6aa7efaab7a5d53ebc6682585a5134`|`640649903569935fa3451967f363dddb0c3f2010`|12-28 19:42:42|
|#700|UX5-MATCH|`codex/ux5-match`|`574fce786f6f89f42dd9d8cc0ecbe46ef6cc7f33`|`2a030e36f08a5d74f531d3a3b5dbe49d29c6cc85`|12-28 23:29:59|
|#710|UX4-UAT-DEV-9|`codex/ux4-uat-dev-9`|`77519e200daa860e15c2cd79fa3887ce763f40d8`|`3159bad800123a0b39ce2516c6ef86162b9bb122`|12-28 23:36:27|
|#696|DEV-FIX-8EEC1887D0A0D0D6|`codex2/dev-fix-8eec1887d0a0d0d6`|`7ef8b3651a326387d499f932edaf8214c9f2bcbc`|`dfc10b4e691d7ac868839a0c70d33f781fa0c782`|12-29 00:10:04|
|#709|DEV-FIX-2C91DB66F98DC4E4|`codex2/dev-fix-2c91db66f98dc4e4`|`8320e4ddc1a8351c3198b58761d49c0be828054f`|`ab48535151957c954e97ae22657d25526b6c2ac5`|12-29 00:41:51|
|#697|UX5-CATALOG-DEV-16|`codex/ux5-catalog-dev-16`|`c9210eb9a86a8b99bfd3aa3b5c08444cc5957eeb`|`59835aaa1682fb0a9835142a5fd50ed126597fe9`|12-29 00:56:28|

### 先後順序

下表列出每個進入完整檢查的 SHA。交審與核准時刻取自看板的原生活動紀錄 `candidate_handoff` 與 `candidate_approved`，其餘取自 GitHub。完整檢查的 attempt 都是 1，事件都是 `workflow_dispatch`，活動紀錄都有對應的 `candidate_full_check_requested`（request 1）。

|PR|候選|快檢 run 與完成時刻|交審|核准與審查者|完整檢查 run|完整檢查起訖|結論|同 SHA 完整次數|合併|
|---|---|---|---|---|---|---|---|---|---|
|#692|`483c93246d73`|[52264421712](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52264421712)，12-28 10:33:53|12-28 10:34:41|12-28 14:46:01，Claude|[52318781277](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52318781277)|12-28 14:47:52 至 12-28 15:39:47|failure|1|未合併，另交新 SHA|
|#692|`639bb8a5ec6a`|[52334035226](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52334035226)，12-28 17:22:46|12-28 17:24:59|12-28 18:28:13，Claude|[52358703905](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52358703905)|12-28 18:31:00 至 12-28 19:39:30|success|1|12-28 19:42:42|
|#700|`574fce786f6f`|[52375059359](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52375059359)，12-28 20:58:32|12-28 21:01:21|12-28 22:36:28，Codex2|[52400760804](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52400760804)|12-28 22:38:07 至 12-28 23:25:24|success|1|12-28 23:29:59|
|#710|`77519e200daa`|[52385405241](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52385405241)，12-28 21:54:39|12-28 21:59:51|12-28 22:15:25，Claude|[52397584373](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52397584373)|12-28 22:18:22 至 12-28 23:27:46|success|1|12-28 23:36:27|
|#696|`7ef8b3651a32`|[52393679445](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52393679445)，12-28 22:45:15|12-28 22:45:38|12-28 22:56:04，Claude|[52403849734](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52403849734)|12-28 22:58:16 至 12-29 00:07:08|success|1|12-29 00:10:04|
|#709|`8320e4ddc1a8`|[52408351879](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52408351879)，12-28 23:28:30|12-28 23:29:07|12-28 23:43:42，Claude|[52411034392](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52411034392)|12-28 23:45:46 至 12-29 00:37:02|success|1|12-29 00:41:51|
|#697|`c9210eb9a86a`|[52399940598](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52399940598)，12-28 23:23:42|12-28 23:24:49|12-28 23:27:49，Codex2|[52409226322](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52409226322)|12-28 23:33:12 至 12-29 00:53:27|success|1|12-29 00:56:28|

|PR|審查前只有快檢|核准後同版完整檢查一次|六項全過才合併|
|---|---|---|---|
|#692|達成，兩個 SHA 都是|達成，兩個 SHA 各一次|達成。`483c93246d73` 的 `ux5-uat` 失敗，沒有合併，改交 `639bb8a5ec6a` 重新審查|
|#700|達成|達成|達成|
|#710|達成|達成|達成|
|#696|達成|達成|達成|
|#709|達成，先前兩個退修版本也只有快檢|達成|達成|
|#697|達成，先前一個退修版本也只有快檢|達成|達成|

#710 與 #697 在審查前另跑了自己的 Windows 收證工作流程。它們不屬於六項完整檢查，分鐘數在比較表另列。

### 完整檢查的六項結論

每格是結論與執行分鐘數。各工作的 head SHA 都等於該列的 SHA，同一 run 的 `quick-checks` 都是 `skipped`。

|PR|run|head SHA|contracts|uat|database|browser refund Linux|browser refund Windows|browser diagnostics|執行合計|排隊合計|
|---|---|---|---|---|---|---|---|---|---|---|
|#692|[52318781277](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52318781277)|`483c93246d73a1cf0aeacc69bf93283753849e60`|success 51.8|failure 19.2|success 8.3|success 1.6|success 2.4|success 1.9|85.2|1.0|
|#692|[52358703905](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52358703905)|`639bb8a5ec6aa7efaab7a5d53ebc6682585a5134`|success 68.3|success 17.9|success 11.7|success 1.3|success 2.4|success 1.6|103.2|0.6|
|#700|[52400760804](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52400760804)|`574fce786f6f89f42dd9d8cc0ecbe46ef6cc7f33`|success 47.1|success 16.8|success 12.7|success 1.6|success 2.3|success 2.1|82.5|0.7|
|#710|[52397584373](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52397584373)|`77519e200daa860e15c2cd79fa3887ce763f40d8`|success 69.2|success 14.5|success 9.1|success 1.0|success 2.4|success 1.7|97.8|0.8|
|#696|[52403849734](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52403849734)|`7ef8b3651a326387d499f932edaf8214c9f2bcbc`|success 68.7|success 13.7|success 13.7|success 1.2|success 2.4|success 2.1|101.8|1.9|
|#709|[52411034392](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52411034392)|`8320e4ddc1a8351c3198b58761d49c0be828054f`|success 51.1|success 15.1|success 11.8|success 1.4|success 1.8|success 2.2|83.4|0.8|
|#697|[52409226322](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52409226322)|`c9210eb9a86a8b99bfd3aa3b5c08444cc5957eeb`|success 80.1|success 19.6|success 9.2|success 1.4|success 2.7|success 2.1|115.1|0.8|

### 各版本的快檢

這些 run 的事件都是 `pull_request`，attempt 都是 1，六項完整工作在其中都是 `skipped`。`cancelled` 是同一 PR 推送新版時取消的舊快檢。

|PR|版本 SHA|快檢 run|結論|執行|排隊|
|---|---|---|---|---|---|
|#692|`483c93246d73a1cf0aeacc69bf93283753849e60`|[52264421712](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52264421712)|success|76.5|0.1|
|#692|`639bb8a5ec6aa7efaab7a5d53ebc6682585a5134`|[52334035226](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52334035226)|success|70.4|0.1|
|#700|`0afacda443d7741693cbae992cf8b225b20744ba`|[52302547987](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52302547987)|cancelled|4.5|0.1|
|#700|`03fe7f527541cf7290b0994c318c0f4be4238d68`|[52303280131](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52303280131)|cancelled|3.7|0.1|
|#700|`50f007325a7ae61063d7545d59f5b38816b3a857`|[52303913260](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52303913260)|failure|65.5|0.1|
|#700|`33d52c0a8e585690a69e316404739e40cdf32eb3`|[52317128498](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52317128498)|cancelled|17.1|0.1|
|#700|`6737bd57849a08886c7e669afcfd0ae10eb613bf`|[52320090468](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52320090468)|failure|77.5|0.1|
|#700|`574fce786f6f89f42dd9d8cc0ecbe46ef6cc7f33`|[52375059359](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52375059359)|success|53.6|0.0|
|#710|`e634016640070159afaff36e03f68b3d3c7efee9`|[52382567312](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52382567312)|cancelled|4.3|0.1|
|#710|`22c538433364107dcdb16a98016367f45a9fda74`|[52383251957](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52383251957)|cancelled|7.0|0.1|
|#710|`45050e6e6b992fed6f193c5e8b098b81ffcfdcc4`|[52384395380](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52384395380)|cancelled|5.8|0.1|
|#710|`77519e200daa860e15c2cd79fa3887ce763f40d8`|[52385405241](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52385405241)|success|49.0|0.1|
|#696|`36913956f3c73046ddf19a8967dd641733926d9b`|[52274247281](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52274247281)|failure|66.2|0.1|
|#696|`f8b97abcba7bae21aa2c34558159f4f5ac1f529b`|[52294811225](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52294811225)|failure|54.7|0.0|
|#696|`7ef8b3651a326387d499f932edaf8214c9f2bcbc`|[52393679445](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52393679445)|success|50.6|0.1|
|#709|`c9e6a94643c09828f8a8f70fd59b21b0a4404563`|[52367250515](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52367250515)|success|1.2|0.1|
|#709|`d0eed7a1bd4e9f873e88eadbf7240e727a0c8537`|[52373242703](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52373242703)|success|0.9|0.1|
|#709|`8320e4ddc1a8351c3198b58761d49c0be828054f`|[52408351879](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52408351879)|success|1.1|0.0|
|#697|`c68333446be3f7f1193c8179dfecae66b87ea09c`|[52279550545](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52279550545)|cancelled|3.0|0.0|
|#697|`77422984b083685c9a11be6f18385710170372c0`|[52279976540](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52279976540)|cancelled|4.0|0.0|
|#697|`d85e98c392153b19b2f2c512d8a6e1cbb30a3037`|[52280588438](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52280588438)|failure|48.7|0.1|
|#697|`12e884dcf2dfe6ea1db0844c8920e38ec06379db`|[52388679489](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52388679489)|success|48.6|0.1|
|#697|`e37caf1a06e2051dd17cfd3c0b93638eb7a93621`|[52398651401](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52398651401)|cancelled|3.3|0.1|
|#697|`ae4159da081e6726ae40c5239623e1abb311a978`|[52399145720](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52399145720)|cancelled|4.9|0.1|
|#697|`c9210eb9a86a8b99bfd3aa3b5c08444cc5957eeb`|[52399940598](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52399940598)|success|50.5|0.1|

## 分鐘數比較

### 計算方式

- 執行分鐘數是各工作 `started_at` 至 `completed_at` 的加總，`skipped` 不計。
- 排隊分鐘數是各工作 `created_at` 至 `started_at` 的加總，另列。
- 有些工作還沒分到執行機就被取消（`runner_id` 為 0）。GitHub 仍會填 `started_at` 與 `completed_at`，但那段時間是等待，因此移出執行分鐘數，單獨列一欄。若照字面併入執行，改制前合計會再多 638.2 分鐘，切換後不變。
- PR 累計包含建立 PR 至合併之間的全部 run，含失敗、取消與退修版本。

### 結果

|組別|PR|版本數|快檢次數／分鐘|完整次數／分鐘|ci.yml 執行合計|其他工作流程執行|PR 累計執行|排隊（全部工作流程）|未分到執行機即取消|
|---|---|---|---|---|---|---|---|---|---|
|後|#692|2|2／146.8|2／188.4|335.2|0.0|335.2|1.6|0.0|
|後|#700|6|6／221.9|1／82.5|304.4|0.0|304.4|1.0|0.0|
|後|#710|4|4／66.0|1／97.8|163.8|15.6|179.4|1.2|0.0|
|後|#696|3|3／171.5|1／101.8|273.2|0.0|273.2|2.0|0.0|
|後|#709|3|3／3.2|1／83.4|86.5|0.0|86.5|1.0|0.0|
|後|#697|7|7／162.9|1／115.1|278.0|75.6|353.6|2.0|0.0|
|後|合計|25|25／772.3|7／669.0|1441.3|91.3|1532.5|8.9|0.0|
|前|#678|3|0／0.0|3／302.1|302.1|0.0|302.1|56.8|0.0|
|前|#671|9|0／0.0|9／469.2|469.2|170.0|639.1|661.6|24.0|
|前|#665|5|0／0.0|5／321.8|321.8|0.0|321.8|582.0|223.3|
|前|#660|7|0／0.0|7／329.6|329.6|0.0|329.6|830.4|274.9|
|前|#669|2|0／0.0|2／197.1|197.1|0.0|197.1|89.1|0.0|
|前|#668|9|0／0.0|9／436.1|436.1|9.7|445.8|424.2|116.0|
|前|合計|35|0／0.0|35／2055.9|2055.9|179.7|2235.6|2644.1|638.2|

|每組 6 個 PR|後|前|
|---|---|---|
|推送版本數|25|35|
|ci.yml 執行合計|1441.3|2055.9|
|每個版本平均|57.7|58.7|
|最後合併版本的執行分鐘數，依表中順序|173.6、136.1、146.8、152.3、84.4、165.6|100.1、106.8、77.1、77.8、103.9、100.0|
|最後合併版本平均|143.1|94.3|

- 切換後 ci.yml 合計較少，但版本數也較少。每個版本平均只差約 1 分鐘，這組樣本看不出每次推送有節省。
- 一次就通過的版本現在要先跑快檢、再跑完整檢查，所以合併版本的平均執行分鐘數比改制前高 48.8。
- 改制前在審查期間就跑完整檢查，切換後 18 個未進入完整檢查的版本只花了快檢的分鐘數。
- 沒被取消的快檢，除 #709 約 1 分鐘外，都要 48.6 至 77.5 分鐘。以選案程式對六個候選的變更清單重算，#709 只改派工器，選到 0 個模組。其餘 5 個至少有一個檔案不是 `tests/modules/<模組>/test_*.py`，因此選到全部 33 個模組。觸發的檔案包括工作流程、契約產生程式與模組目錄內的說明文件，#696 只改了一個 `.md`。

### 限制

- 每組只有 6 個 PR，卡片大小、改動範圍與退修次數都不同，不能據此推估整體節省。
- 兩組都有被新推送取消、只跑了一部分的 ci.yml run（後 25 個中 10 個，前 35 個中 20 個），會拉低每個版本的平均。
- 兩組的排隊時間相差很大（後 8.9、前 2644.1），但沒有同期執行機用量的資料，不能歸因於這次切換。
- 只計樣本內的 PR。有些卡先前另有 PR，例如 `UX5-MEMBER-DEV-13` 的 #658 與 `UX4-UAT-DEV-9` 的 #625，那些分鐘數沒有計入。

## 改制前的六張卡

|PR|看板卡|分支|候選 SHA|合併 SHA|合併時刻|
|---|---|---|---|---|---|
|#678|UX5-ATTRIBUTION-DEV-16|`codex2/ux5-attribution-dev-16`|`d96f159f6661b2ab6c278c98ecf13edc03973e34`|`e387f25eb416adcd5584625d7ddde341617442c0`|12-28 05:46:11|
|#671|UX5-MATCH-DEV-22|`antigravity/ux5-match-dev-22`|`73cfe2eca74e9a9dc035aee5d404e6aaf6c4e77d`|`b47ee98f00f36b95aa99692839711df82f946b35`|12-28 05:51:03|
|#665|UX5-LEDGER|`codex2/ux5-ledger`|`24c2c462c7b7e91c04c868c043fe0a3196e3680f`|`6cedab03d3c9bda14ef764d2d8a70116c26b909a`|12-28 05:56:44|
|#660|UX5-REFUND-DEV-5|`codex2/ux5-refund-dev-5`|`ce02f0c5bb53b400e65b5dbcaadc04c9c832ac1c`|`19266ee6639b80f3bb87728a92e5b2091919efba`|12-28 06:18:13|
|#669|DEV-FIX-E93A2DFE0BD72A47|`claude/dev-fix-e93a2dfe0bd72a47`|`180829a796d6f64681fe5470f5be8d15fd20a5d4`|`21d2b05b80d60f425a0929ddfa2d0c3a504f98b3`|12-28 06:19:58|
|#668|UX5-MEMBER-DEV-13|`codex2/ux5-member-dev-13`|`3c05b2f8920cc0f8846f60d51d38ece468bf4408`|`64e71ab37992415c4fefa7ef52a0a13a6b97f50a`|12-28 06:30:02|

當時 PR 事件直接跑六項完整檢查，與審查同時進行。六個候選都在完整檢查結束前就取得核准，六項成功後才合併。

|PR|候選完整檢查 run|事件|起訖|核准與審查者|六項結論|執行|排隊|同 SHA 完整次數|
|---|---|---|---|---|---|---|---|---|
|#678|[52224592573](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52224592573)|pull_request|12-28 04:30:10 至 12-28 05:43:54|12-28 04:50:56，Antigravity|六項 success|100.1|0.5|1|
|#671|[52224687930](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52224687930)|pull_request|12-28 04:30:52 至 12-28 05:44:40|12-28 04:45:47，Codex2|六項 success|106.8|0.6|1|
|#665|[52228508597](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52228508597)|pull_request|12-28 05:02:39 至 12-28 05:53:03|12-28 05:24:40，Antigravity|六項 success|77.1|14.5|1|
|#660|[52231833726](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52231833726)|pull_request|12-28 05:28:40 至 12-28 06:14:23|12-28 05:48:15，Antigravity|六項 success|77.8|3.0|1|
|#669|[52228673073](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52228673073)|pull_request|12-28 05:04:03 至 12-28 06:15:46|12-28 05:30:23，Antigravity|六項 success|103.9|17.8|1|
|#668|[52229972785](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52229972785)|pull_request|12-28 05:14:28 至 12-28 06:26:36|12-28 05:58:23，Antigravity|六項 success|100.0|0.9|1|

各版本的完整檢查如下。

|PR|版本 SHA|完整檢查 run|結論|執行|排隊|未分到執行機即取消|
|---|---|---|---|---|---|---|
|#678|`dae8aace09cf26963c49e4ee133aab3915a758c7`|[52138603893](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52138603893)|failure|106.8|44.5|0.0|
|#678|`580fe6a5c5964ddc82082c5283398b519593c382`|[52149002298](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52149002298)|failure|95.3|11.8|0.0|
|#678|`d96f159f6661b2ab6c278c98ecf13edc03973e34`|[52224592573](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52224592573)|success|100.1|0.5|0.0|
|#671|`cb76324d1ac8e6b6f8dc7ed6b4d43738b8f886d3`|[52125340714](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52125340714)|cancelled|34.0|100.9|0.0|
|#671|`0bc63b379c5bf52635ac8e15b10096fdf8d5220c`|[52128743739](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52128743739)|cancelled|29.8|109.0|0.0|
|#671|`a547c002d2fdd334076fa1652207e78bc3a23be4`|[52132236740](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52132236740)|cancelled|63.7|126.6|0.0|
|#671|`3a596d90517c0538a6adf046b64b5409bb578854`|[52138479795](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52138479795)|cancelled|6.5|29.3|24.0|
|#671|`cf30e7d012c9e1d430a46ad65613fe1d4f79dea4`|[52139988987](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52139988987)|cancelled|26.9|25.6|0.0|
|#671|`e8c33f6ab123eb4497de937629de66c57231ea12`|[52141324421](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52141324421)|cancelled|89.1|49.1|0.0|
|#671|`6c4efa4c37daee542f1f0ae853b0bfef3be399fd`|[52148759508](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52148759508)|cancelled|37.8|14.5|0.0|
|#671|`77d0d5ecb6c77ac30be52cfdb311a27f9968b032`|[52150432843](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52150432843)|failure|74.5|11.5|0.0|
|#671|`73cfe2eca74e9a9dc035aee5d404e6aaf6c4e77d`|[52224687930](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52224687930)|success|106.8|0.6|0.0|
|#665|`e28a71a21b7c2ac234467c693f70cbad5f051019`|[52089039852](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52089039852)|cancelled|55.7|341.0|0.0|
|#665|`47f269f87b19efbbdc9067bf7fb76c2dd2c86e2d`|[52099170233](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52099170233)|cancelled|9.6|0.1|223.3|
|#665|`e5ce2ebc25372f4ebb2bb04b52c110e1c08bed42`|[52104246986](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52104246986)|failure|92.5|140.3|0.0|
|#665|`c1fe12e65abaefa108af65c4320450ae910574b8`|[52114179417](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52114179417)|failure|87.0|86.1|0.0|
|#665|`24c2c462c7b7e91c04c868c043fe0a3196e3680f`|[52228508597](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52228508597)|success|77.1|14.5|0.0|
|#660|`261c5338996ef716b95de27edd7eb099a75fc73c`|[52078497248](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52078497248)|cancelled|30.8|185.9|0.0|
|#660|`682de1ca39f3b18ca037c688369d8a81033f91ae`|[52083787134](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52083787134)|cancelled|26.6|58.9|99.0|
|#660|`808786dea94cea036677d14b3b72d1774c9a22af`|[52087536340](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52087536340)|cancelled|42.7|301.4|0.0|
|#660|`7b9e1792e3009fa6b817717ee70b0b05700f60b1`|[52095508599](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52095508599)|cancelled|12.2|18.6|175.9|
|#660|`2f89d0abf6ec647911f2e63e6151fd9151ff2f9f`|[52099435958](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52099435958)|failure|69.3|257.3|0.0|
|#660|`d43ce0a81c1d957dec34825b53fbbb5f7c640e93`|[52227520536](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52227520536)|cancelled|70.2|5.3|0.0|
|#660|`ce02f0c5bb53b400e65b5dbcaadc04c9c832ac1c`|[52231833726](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52231833726)|success|77.8|3.0|0.0|
|#669|`6d9c9fbed062ab4a45da5faf79b554ce96e2bd96`|[52119810660](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52119810660)|failure|93.2|71.4|0.0|
|#669|`180829a796d6f64681fe5470f5be8d15fd20a5d4`|[52228673073](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52228673073)|success|103.9|17.8|0.0|
|#668|`719967072f72c7e0ef3ef785bda0003e5850da6c`|[52119522914](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52119522914)|cancelled|0.0|0.0|35.8|
|#668|`8bc07e25935f09ebfe6c332a0f76d65dcc5ab7b3`|[52120253844](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52120253844)|cancelled|5.3|24.6|41.9|
|#668|`a9c68a97f411311990bcbd716feaf2bd771b2a66`|[52121969489](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52121969489)|cancelled|10.4|65.4|38.3|
|#668|`25ffc8874665a8ef857fec0f4585864ce8939669`|[52124340030](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52124340030)|cancelled|54.7|24.2|0.0|
|#668|`206fad2f326c78fa463404c8de2e500f3ce548bd`|[52126964118](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52126964118)|cancelled|57.9|68.1|0.0|
|#668|`107f594da165bb241ae62789c3c57b267c7e01d7`|[52132213858](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52132213858)|cancelled|41.8|109.4|0.0|
|#668|`ee0be6710455f50ec2f067b762f746e0035e82d7`|[52136605383](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52136605383)|failure|76.3|44.4|0.0|
|#668|`4a47490a956aee019e4447ed66759d44f937c2c3`|[52144384660](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52144384660)|failure|89.6|34.7|0.0|
|#668|`3c05b2f8920cc0f8846f60d51d38ece468bf4408`|[52229972785](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52229972785)|success|100.0|0.9|0.0|

## 手動執行與其他觸發條件

|項目|結果|
|---|---|
|切換前的手動完整檢查|[52032635069](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52032635069)，attempt 1，在 `dev` 的 `8da16ff86ff1bacd72d298b10f28f764b8e021fe` 以 `workflow_dispatch` 執行，12-27 00:38:11 至 01:33:08，六項都成功，執行 67.7、排隊 95.6 分鐘。活動紀錄沒有派工器的請求|
|切換後的 `workflow_dispatch`|樣本內 7 次都由派工器請求，六項工作都有執行。樣本外的 [52384897587](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52384897587)（分支 `claude/ux5-pricing-dev-20`，SHA `3cfe851595cb294f4a7053c52f6dd1d5a3089bc8`，12-28 21:02:21）沒有派工器的請求紀錄，結論是 failure|
|啟動者身分|未知。派工器與人員共用同一個 GitHub 帳號，只能用活動紀錄有無請求來區分|
|push main|實際執行未知。切換後沒有 push main 的 run，最近一次是切換前的 [48929686560](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/48929686560)（12-12 04:15:20）。觸發條件沒有改變|
|收證工作流程|切換前已有的 16 個工作流程檔（含 ci.yml），`on` 與 `concurrency` 在 #672 之前與取樣截止版本完全相同。期間新增 3 個檔案，來自 #710 與 #697|
|取消規則|同一 PR 的新推送會取消舊快檢，見上方快檢表。完整檢查進行中又有新推送的情況沒有出現在樣本，未知|
|完整檢查內的通過、略過與 xfail 數|未知。本次只取工作層級的結論，沒有取得執行日誌|

```bash
repo=repos/ajoe734/longhao-advisory-ops-platform
gh api "$repo/actions/runs/52032635069/jobs?filter=all" --jq '.jobs[]|[.name,.conclusion,.head_sha,.started_at,.completed_at]|@tsv'
gh api "$repo/actions/workflows/ci.yml/runs?event=push&branch=main&per_page=5" --jq '.workflow_runs[]|[.id,.head_sha,.conclusion,.created_at]|@tsv'
gh api "$repo/actions/workflows/ci.yml/runs?event=workflow_dispatch&per_page=30" --jq '.workflow_runs[]|[.id,.head_branch,.head_sha,.conclusion,.created_at]|@tsv'
```

## 派工器先載入、ci.yml 後切換

|時刻|事件|依據|
|---|---|---|
|12-27 00:29:23|#633 合併為 `3f31a4c281a75cd51cf0608b10cc696e7e1dd027`，派工器加入完整檢查的合併條件|GitHub PR|
|12-27 03:47:31|前一版 `cee8d164daae97ce22281425637b6d55ffc498a4` 停止，該版不含 `3f31a4c2`|活動紀錄 `supervisor_stopped`|
|12-27 03:47:46|首次記錄派工器執行 `432dddcad0b3a369e2374fd427ff7284d66e6311`，該版含 `3f31a4c2`|活動紀錄 `approval_release_mismatch`|
|12-27 03:48:34|首次出現分列快檢與完整檢查的看板紀錄|活動紀錄 `candidate_reconciled`|
|12-27 13:17:47|首次記錄派工器執行 `585325920c8e4d5ee404c2b9a28dc3a7c94e13b5`，該版含 `3f31a4c2`|活動紀錄 `approval_release_mismatch`|
|12-28 07:53:07|#672 合併為 `04403c090d633c0a865cdd1f23fa7d3928461351`，ci.yml 切換|GitHub PR|
|12-28 19:44:52|`58532592` 停止，之後換到 `a3738cf1` 與 `21d2b05b`，兩版都含 `3f31a4c2`|活動紀錄與版本歷史|

派工器修正先合併並載入，約 28 小時後才切換 ci.yml，順序符合要求。版本是否包含修正以 `git merge-base --is-ancestor 3f31a4c281a75cd51cf0608b10cc696e7e1dd027 <版本>` 核對。

03:47:31 換版時有無執行中的 worker 未知。`UX5-MATCH`、`UX5-SERVICE` 與 `UX5-LEDGER` 各有一個 worker 在換版前幾分鐘仍有紀錄，之後沒有結束紀錄，無法判斷換版當下是否還在執行。

## 已知異常：看板的 unknown

六張卡合併後，看板都把快檢與完整檢查記成 `unknown`，理由是 `Ambiguous pull-request context`。截至 12-29 01:39，六張卡仍停在 `integrating`。上方結論都以 GitHub 的原始 run 核對，沒有把 `unknown` 當成通過或失敗。

- 原因是快檢 run 在合併後失去 PR 連結。合併前最後一次紀錄，六張卡都是快檢 success、完整檢查 success。
- 目前執行的 `21d2b05b80d60f425a0929ddfa2d0c3a504f98b3` 有這個問題。更早的 `58532592` 也有，#672 合併後在 12-28 07:55:30 出現相同紀錄。
- 修正是 #709，已合併為 `ab48535151957c954e97ae22657d25526b6c2ac5`，取樣時尚未載入。換版由 Supervisor 處理。

## 重跑查詢

### GitHub 分鐘數與結論

以下程式只讀 GitHub。把它存成 `minutes.py`，分別以兩組 PR 編號執行。輸出的三個數字依序是執行、排隊、未分到執行機即取消的分鐘數。

```bash
python3 minutes.py 692 700 710 696 709 697
python3 minutes.py 678 671 665 660 669 668
```

```python
import json, subprocess, sys
from collections import defaultdict
from datetime import datetime
REPO = "repos/ajoe734/longhao-advisory-ops-platform"
def get(path, key=None):
    out = subprocess.check_output(["gh", "api", "--paginate", "--slurp", f"{REPO}/{path}"], text=True)
    return [row for page in json.loads(out) for row in (page[key] if key else page)]
def seconds(a, b):
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds()
def m(value):
    return f"{value / 60:.1f}"
for number in sys.argv[1:]:
    pr = json.loads(subprocess.check_output(["gh", "api", f"{REPO}/pulls/{number}"], text=True))
    commits = {c["sha"] for c in get(f"pulls/{number}/commits?per_page=100")}
    runs = [r for r in get(f"actions/runs?branch={pr['head']['ref']}&per_page=100", "workflow_runs")
            if pr["created_at"] <= r["created_at"] <= pr["merged_at"]]
    total = defaultdict(lambda: [0, 0, 0, 0])
    print(f"## #{number} {pr['head']['ref']} head={pr['head']['sha']} merge={pr['merge_commit_sha']} at={pr['merged_at']}")
    for run in sorted(runs, key=lambda r: (r["created_at"], r["id"])):
        assert run["head_sha"] in commits, run["id"]
        jobs = [j for j in get(f"actions/runs/{run['id']}/jobs?filter=all&per_page=100", "jobs")
                if j["conclusion"] != "skipped"]
        assert all(j["head_sha"] == run["head_sha"] for j in jobs), run["id"]
        workflow = run["path"].rsplit("/", 1)[-1]
        kind = workflow if workflow != "ci.yml" else \
            "quick" if {j["name"] for j in jobs} == {"quick-checks"} else "full"
        # runner_id 0: cancelled while still queued. That is waiting, not execution.
        ran = [j for j in jobs if j["runner_id"]]
        row = [sum(seconds(j["started_at"], j["completed_at"]) for j in ran),
               sum(seconds(j["created_at"], j["started_at"]) for j in ran),
               sum(seconds(j["started_at"], j["completed_at"]) for j in jobs if not j["runner_id"])]
        total[kind] = [a + b for a, b in zip(total[kind], [1, *row])]
        print(run["id"], run["run_attempt"], run["event"], kind, run["head_sha"], run["conclusion"],
              run["created_at"], run["updated_at"], *map(m, row), sep="\t")
        if kind == "full":
            for j in sorted(jobs, key=lambda j: j["name"]):
                print("", j["name"], j["conclusion"], m(seconds(j["started_at"], j["completed_at"])),
                      "no-runner" if not j["runner_id"] else "", sep="\t")
    for kind, (count, *row) in sorted(total.items()):
        print("TOTAL", kind, count, *map(m, row), sep="\t")
```

### 看板時刻

活動紀錄只存在派工器主機，不在 repo。`ORCH_STATUS_ROOT` 設為看板所在的目錄。改制前的紀錄在 `ai-activity-log-20261228T110149939301Z.jsonl.gz`。

```bash
python3 - <<'PY'
import gzip, json, os
from pathlib import Path
root = Path(os.environ["ORCH_STATUS_ROOT"])
archive = root / "ai-activity-log-archive/ai-activity-log-20261228T110149939301Z.jsonl.gz"
cards = {"UX5-ATTRIBUTION-DEV-17", "UX5-MATCH", "UX4-UAT-DEV-9", "DEV-FIX-8EEC1887D0A0D0D6",
         "DEV-FIX-2C91DB66F98DC4E4", "UX5-CATALOG-DEV-16", "UX5-ATTRIBUTION-DEV-16", "UX5-MATCH-DEV-22",
         "UX5-LEDGER", "UX5-REFUND-DEV-5", "DEV-FIX-E93A2DFE0BD72A47", "UX5-MEMBER-DEV-13"}
kinds = {"candidate_handoff", "candidate_approved", "reopen", "candidate_full_check_requested",
         "candidate_full_check_observed", "candidate_auto_merge_requested", "candidate_reconciled"}
rows = set()
for source in (gzip.open(archive, "rt"), open(root / "ai-activity-log.jsonl")):
    with source:
        for line in source:
            row = json.loads(line)
            if row.get("task_id") in cards and row["type"] in kinds:
                rows.add((row["task_id"], row["ts"], row["type"], row["agent"], row["message"][:120]))
for row in sorted(rows):
    print(*row, sep="\t")
PY
```

## 母卡缺口對照

|母卡缺口|本頁結果|仍缺|
|---|---|---|
|至少三張實卡紀錄|6 張，全部符合三項判定|無|
|每個 PR 的分鐘數與改制前比較|兩組各 6 個 PR|只代表這兩組樣本|
|手動完整檢查|`52032635069` 六項成功，切換後 `workflow_dispatch` 可執行六項|切換後沒有非派工器啟動且成功的紀錄|
|push main 與收證工作流程的觸發條件不變|設定比對相同|切換後沒有 push main 的實際執行|
|先載入派工器修正再切換|時序與版本歷史相符|換版時有無執行中的 worker 未知|
|`operational_acceptance_sha`|未填|合併後由 Supervisor 接回母卡處理|
