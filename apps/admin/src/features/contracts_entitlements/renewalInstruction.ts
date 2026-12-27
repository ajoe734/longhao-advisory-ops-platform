import { instantMicros } from "../analytics/AnalyticsTime";
import type { Contract, RenewalInstruction } from "./types";

export const evidenceUuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

// GET includes previous service periods. Match the authoritative latest end
// exactly, keeping repeated service codes distinct by contract service UUID.
export function latestServices(contract: Contract) {
  const { services, service_selections: selections, service_ends_at: end } = contract;
  if (!end || !Array.isArray(services) || !services.length || !Array.isArray(selections) || !selections.length) return null;
  const boundary = instantMicros(end);
  if (boundary === null) return null;
  const seen = new Set<string>();
  const group = [];
  for (const service of services) {
    const id = service?.contract_service_id;
    const start = instantMicros(service?.service_period_start);
    const until = instantMicros(service?.service_period_end);
    if (typeof id !== "string" || !evidenceUuid.test(id) || seen.has(id.toLowerCase())
      || start === null || until === null || start >= until || until > boundary) return null;
    seen.add(id.toLowerCase());
    if (until === boundary) group.push(service);
  }
  const first = group[0];
  if (!first || group.length !== selections.length) return null;
  const start = instantMicros(first.service_period_start);
  const codes = selections.map(term => term.service_code).sort();
  const actual = group.map(row => row.service_code).sort();
  if (!group.every((row, index) => row.service_code && actual[index] === codes[index]
    && instantMicros(row.service_period_start) === start)) return null;
  return group;
}

export function renewalPeriod(contract: Contract) {
  const end = contract.service_ends_at;
  const group = latestServices(contract);
  if (!end || !group) return null;
  const first = group[0];
  if (!first || typeof first.auto_renew !== "boolean") return null;
  const decision = first.renewal_instruction ?? null;
  if (decision !== null && decision !== (first.auto_renew ? "authorized" : "declined")) return null;
  if (!group.every(row => row.auto_renew === first.auto_renew
    && (row.renewal_instruction ?? null) === decision)) return null;
  group.sort((a, b) => a.contract_service_id < b.contract_service_id ? -1 : 1);
  return { ids: group.map(row => row.contract_service_id), codes: group.map(row => row.service_code),
    start: first.service_period_start, end,
    decision, autoRenew: first.auto_renew, canAuthorize: group.every(row => row.can_authorize_renewal === true) };
}

export type RenewalPeriod = NonNullable<ReturnType<typeof renewalPeriod>>;

export function matchesPeriod(original: RenewalPeriod, fresh: RenewalPeriod | null) {
  return !!fresh && instantMicros(original.start) === instantMicros(fresh.start)
    && instantMicros(original.end) === instantMicros(fresh.end)
    && original.ids.length === fresh.ids.length
    && original.ids.every((id, i) => id === fresh.ids[i] && original.codes[i] === fresh.codes[i]);
}

export function canRecord(contract: Contract, period: RenewalPeriod, decision: RenewalInstruction["decision"]) {
  return contract.allowed_actions.includes("record_renewal_instruction")
    && !contract.terminated_at && !contract.termination_effective_at && !["expired", "terminated"].includes(contract.state)
    && (decision === "authorized" ? period.canAuthorize && !period.autoRenew : period.decision !== "declined");
}
