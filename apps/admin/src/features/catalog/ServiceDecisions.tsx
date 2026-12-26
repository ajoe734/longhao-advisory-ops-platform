import type { ExclusionReason, ImpactGroup, ResumeCommand } from "./types";
import type { Fields, Issue } from "./useFields";

export const exclusions: Record<ExclusionReason, string> = {
  contract_terminated: "契約已終止", member_unsubscribed: "會員已退訂", pending_individual_review: "待個別審查",
};

type Services = ImpactGroup["items"];
type Read = (name: string) => string;

export function undecidedServices(services: Services, value: Read): Issue[] {
  return services.filter(({ id }) => !value("service:" + id)).map(({ id }) => ({ name: "service:" + id, message: `請決定服務 ${id}` }));
}

export function serviceDecisions(services: Services, value: Read): Pick<ResumeCommand, "resumed_service_refs" | "excluded_service_refs"> {
  const resumed = services.filter(({ id }) => value("service:" + id) === "resume").map(({ id }) => id);
  return {
    resumed_service_refs: resumed,
    excluded_service_refs: services.filter(({ id }) => !resumed.includes(id))
      .map(({ id }) => ({ service_ref: id, reason: value("service:" + id) as ExclusionReason })),
  };
}

/** Every verified service is resumed or excluded by name. There is no bulk choice. */
export function ServiceDecisions({ services, fields: { control, note } }: { services: Services; fields: Fields }) {
  return services.length > 0 && <div className="catalog-table-scroll"><table className="data">
    <caption>既有服務 {services.length} 件。請逐件確認契約是否仍有效</caption>
    <thead><tr><th scope="col">服務</th><th scope="col">決定</th></tr></thead>
    <tbody>{services.map(({ id, version }) => <tr key={id}>
      <th scope="row">{id}（v{version}）</th>
      <td><select aria-label={`服務 ${id} 的決定`} {...control("service:" + id)}>
        <option value="">請選擇</option>
        <option value="resume">契約有效，恢復服務</option>
        {Object.entries(exclusions).map(([reason, label]) => <option key={reason} value={reason}>不恢復，{label}</option>)}
      </select>{note("service:" + id)}</td>
    </tr>)}</tbody>
  </table></div>;
}
