# UX5-PRICING-DEV-16　報價依核准方案與容量把關

選定 [DEV-15 缺口表](ux5-pricing-subflow-behavior.md)的 G2：未核准、超負荷或暫停的方案仍可報價，客戶接受後也照樣放行。

## 選擇理由

- 基準 `origin/dev@b5437d063c807591f95df925000bb54d2dda9246`。DEV-15 的 22 個缺口案例以 `--runxfail` 重跑，全部仍可重現。
- 指定優先項中，UC-13-E 過期或撤回後仍可接受已符合。UC-13-C 舊版同意已被拒絕，只缺澄清紀錄（G8）。UC-13-A 容量或成本依據失效沒有任何把關，就是 G2。
- G2 是會讓公司賣出無法履行服務的缺口，一次涵蓋 A-N01、A-E03、D-E03、E-E01 四案，修正只需 pricing 後端。

## 修正前重現

產品碼仍為基準版時，新測試 31 失敗、4 通過。方案已達容量上限仍可建立報價：

```text
E   AssertionError: {"quote_id":"0c2606b4-…","version":1,"number":1,"digest":"37280b74…","status":"pending_approval"}
E        +        where json = <Response [201 Created]>.json
```
