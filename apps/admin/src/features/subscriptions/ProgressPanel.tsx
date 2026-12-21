import { useEffect, useState, type FormEvent } from "react";
import { ActionError, describe } from "../../screens/common";
import { idempotencyKey } from "../../shell/runtime";
import { request, SubscriptionApiError, type Progress } from "./api";

const labels: Record<string, string> = {
  withdrawn: "已放棄", draft: "草稿", pending: "待處理", verified: "已驗證", passed: "通過", failed: "未通過", accepted: "已承接", rejected: "拒絕",
  changes_requested: "待補件", locked: "尚未開通", active: "已開通", closed: "已關閉", unknown: "待查原回執",
  acknowledged: "已收到合成回執", confirmed: "已確認", effective: "已生效",
};

const label = (state: string) => labels[state] ?? state;

export function ProgressPanel({ id, fetcher, member }: { id: string; fetcher: typeof fetch; member: boolean }) {
  const [progress, setProgress] = useState<Progress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [signingUrl, setSigningUrl] = useState<string | null>(null);
  const path = "/applications/" + encodeURIComponent(id);
  useEffect(() => {
    let active = true;
    setProgress(null);
    setError(null);
    request<Progress>(fetcher, "/subscriptions" + path).then(result => {
      if (active) setProgress(result.value);
    }).catch(failure => {
      if (active && (member || !(failure instanceof SubscriptionApiError && failure.status === 404))) setError(describe(failure));
    });
    return () => { active = false; };
  }, [fetcher, path, reload, member]);

  if (!progress) return error ? <section className="panel" aria-label="訂閱進度載入失敗">
    <ActionError error={error} />
    <button type="button" onClick={() => setReload(value => value + 1)}>重新查詢</button>
  </section> : <ActionError error={error} />;
  const invoke = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (failure) {
      setError(describe(failure));
    } finally {
      setBusy(false);
    }
  };

  const sign = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const consentId = new FormData(event.currentTarget).get("consent");
    if (busy || !progress.package_sha256) return;
    void invoke(async () => {
      const result = await request<{ redirect_url: string }>(fetcher, path + "/customer-signature", {
        body: { package_version_id: progress.package_version_id, package_sha256: progress.package_sha256,
          electronic_signing_consent_id: consentId, return_route: "application_progress" },
        key: idempotencyKey("create_customer_signature"), etag: '"' + progress.application_version + '"',
      });
      setSigningUrl(result.value.redirect_url);
    });
  };

  return <section className="panel" aria-labelledby="subscription-progress">
    <h2 id="subscription-progress">訂閱進度</h2>
    <ActionError error={error} />
    <button type="button" onClick={() => setReload(value => value + 1)}>重新查詢</button>
    <dl>
      <dt>申辦狀態</dt><dd>{label(progress.state)}</dd>
      <dt>方案成交總額</dt><dd>{progress.fixed_total ? progress.fixed_total.amount + " " + progress.fixed_total.currency : "待核定"}</dd>
      <dt>客簽</dt><dd>{label(progress.customer_signature.state)} {progress.customer_signature.at}</dd>
      <dt>KYC</dt><dd>{label(progress.checks.kyc)}</dd>
      <dt>適合度</dt><dd>{label(progress.checks.suitability)}</dd>
      <dt>AML 業務准入</dt><dd>{label(progress.checks.business_clearance)}</dd>
      <dt>公司承接</dt><dd>{label(progress.company_acceptance)}</dd>
      <dt>契約生效</dt><dd>{progress.contract_id ?
        <a href={"#/contracts/" + progress.contract_id}>{label(progress.contract_state ?? "pending")}</a> : "待處理"} {progress.effective_at}</dd>
      <dt>財會收款</dt><dd>{label(progress.payment.state)} {progress.payment.id}</dd>
      <dt>訊號權益</dt><dd>{label(progress.entitlement.state)} {progress.entitlement.active_ids.join("、")}</dd>
      <dt>LegendFlow 同步</dt><dd>{label(progress.legendflow.state)} {progress.legendflow.receipt?.receipt_ref}
        {progress.legendflow.receipt && <span> · {progress.legendflow.receipt.received_at}</span>}</dd>
      {progress.shared_model_ref && <><dt>共用模型</dt><dd>{progress.shared_model_ref}</dd></>}
      {progress.preceding_contract_id && <><dt>原契約</dt><dd><a href={"#/contracts/" + progress.preceding_contract_id}>{progress.preceding_contract_id}</a></dd></>}
    </dl>
    {!!progress.portfolios.length && <ul aria-label="申辦的模型">
      {progress.portfolios.map(row => <li key={row.portfolio_ref}>{row.portfolio_ref} · 上架 v{row.listing_version} · 方案 {row.offer_version}</li>)}
    </ul>}
    {member && progress.state === "draft" && progress.package_sha256 && <form onSubmit={sign}>
      <label>電子簽署同意證據 ID <input name="consent" required /></label>
      <button type="submit" disabled={busy}>建立契約客簽</button>
      {signingUrl && <p>簽署端回傳連結 <code>{signingUrl}</code></p>}
    </form>}
    {member && progress.can_withdraw && <button disabled={busy} onClick={() => {
      void invoke(async () => {
        await request(fetcher, path + "/withdrawal", {
          body: { reason_code: "member_declined_subscription" }, key: idempotencyKey("withdraw_application"),
          etag: '"' + progress.application_version + '"',
        });
        setReload(value => value + 1);
      });
    }}>放棄本次申辦</button>}
  </section>;
}
