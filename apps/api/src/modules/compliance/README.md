# UC-18 正式服務核定

公司核定由組裝層注入 CompanyApprovalPort。實作必須查驗當前核定權威、來源證據及撤銷／取代狀態，再回傳 VerifiedCompanyApproval。系統逐次驗證租戶、服務能力、用途、正式核定證據雜湊及有效期間。來源未設定、查不到核定、資料失效或來源錯誤時拒絕。開發或測試要演練啟用時，須明確注入提供測試核定證據的 authority。合成素材及制度覆核屬演練，能力判定和 GET /api/v1/compliance/service-gates 均以注入的同一核定來源為準。

模型型錄對客讀取使用 model_signal_subscription 的 customer_display。親帶專屬投組的會員讀取、補充採納記錄、授權及綁定使用 dedicated_member_portfolio，授權撤回保留既有流程。對客與啟用分別判定。M02 閘門目前辨識的模型訂閱代碼為 MODEL_SIGNAL_SUBSCRIPTION。既有 Member 的 MEMBER_PORTFOLIO 依專屬投組能力判定。M02 簽署文件包的提供、公司承接與權益評估以對應的核定用途檢查。權益評估從即時 port 取得判定，與版次、原核定引用及證據一併留存。

未合併的專屬 Subscription 入口在上架展示、選擇服務或啟用前應使用同一 gate。若另從內部服務開放 Member 或 Catalog 的資料，也須在各自的對客／啟用權威入口檢查。公司核定來源目前未接線，驗證用的是合成權威與測試 TestClient。
