# S15.5 雙政策試算契約提案

請 API steward 在 OpenAPI 的 `preview_commissions` 加入獨立的 request / 201 response 分支與產生器測試。現有 schema 尚未描述雙政策，嚴格 gateway 或產生的 client 須先更新。只擴充 POST /api/v1/commissions/previews，勿放寬正式 runs。無資料表、migration、事件或角色變更。

- 省略 compare_policy_id 時保留 CommissionRunRequest → CommissionPreview。新分支要求兩個不同的 UUID policy_id、compare_policy_id，沿用 period_start、period_end（不含）、revenue_cutoff_at 及選填 recognition_ids（唯一，至多一萬，空陣列表示全部），不接受 assumption_overrides_asset_id。
- 沿用 staffBearer、commission_operator、tenant、Idempotency-Key 與 m12.preview_commissions 稽核。一次取兩個政策版本，不變更政策。相同請求與鍵讀回原件，換參數沿用鍵衝突。重新試算使用新鍵，應重新核對共同基礎。
- 新 201 的完整欄位見 apps/admin/src/features/commissions/types.ts 的 PolicyComparison、ComparisonSide 及 apps/api/src/modules/commissions/service.py 的 _compare_policies。preview_id 對應一次試算。snapshot 含期間、截止與依 recognition_id 排序的 rows，每列記錄契約、客戶、時間、財會已扣適用退款的未稅收入、年期、連續性、歸屬、行銷歸因、轉換、業務及核定狀態。basis_sha256 是 canonical_hash({tenant, snapshot})，供核對，沒有跨供應商交易或簽章保證。
- a、b 各含同一 basis_sha256、政策 ID、政策版、資源版、內容摘要、生效範圍、狀態、未核定假設、同序 lines 與 control_total。頂層與兩側 live_payable 固定 false。delta 及 split_delta 為 B 減 A 的獎金池、行銷、業務及留存差額，金額沿用十進位字串與單一幣別。
- 無權 403、政策不存在 404、空集合／缺列／重複收入／混幣 409、格式錯誤 422、來源逾時 503。失敗無半份比較。無促成沿用 port 的 None 語義，維護歸屬本身不計業務獎金。
- 正式發布前待 steward 驗證單、雙回應與禁止將比較欄位送入 runs，並核實生產來源的時間與一致性保證。未決政策參數、審批及付款門檻不變。
