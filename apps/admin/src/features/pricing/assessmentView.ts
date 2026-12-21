// Host projection of pricing.assessment.Assessment. Decimals arrive as format(d, "f").
const costs = {
  on_renewal: "續約履約成本", already_weighted: "已加權履約成本", contact: "接洽成本",
  shared_fixed: "共同固定成本分攤", other_unconditional: "其他無條件成本",
};
const gaps = {
  ...costs, fulfilment: "履約成本", fixed_fee: "固定費",
  retention_probability: "留存機率", allocation_basis: "分攤依據",
};
const sources = {
  verified_customer: "已驗證客戶來源", self_reported: "客戶自述",
  pool: "投資池", model: "模型", unknown: "未知",
};

function check(condition: unknown): asserts condition {
  if (!condition) throw new Error("Invalid assessment");
}
function record(value: unknown): Record<string, unknown> {
  check(value && typeof value === "object" && !Array.isArray(value));
  return value as Record<string, unknown>;
}
function label(value: unknown) {
  check(typeof value === "string" && value && value.trim() === value);
  return value;
}
function lookup(map: Record<string, string>, key: unknown) {
  check(typeof key === "string" && Object.hasOwn(map, key));
  return map[key]!;
}
function decimal(value: unknown, pattern = /^-?\d+(?:\.\d+)?$/) {
  if (value == null) return null;
  const text = label(value);
  check(pattern.test(text));
  return text;
}
const money = /^\d{1,14}(?:\.\d{1,6})?$/;
function day(value: unknown) {
  const text = label(value);
  check(/^\d{4}-\d\d-\d\d$/.test(text) && new Date(text).toISOString().startsWith(text));
  return text;
}

function forecast(input: unknown) {
  const f = record(input);
  const s = record(f.scenario);
  const start = day(s.start), end = day(s.end), currency = label(s.currency);
  check(start < end && /^[A-Z]{3}$/.test(currency));
  const fee = decimal(s.fixed_fee, money);
  const retention = decimal(s.retention_probability, /^(?:0(?:\.\d+)?|1(?:\.0+)?)$/);
  const basis = s.allocation_basis == null ? null : label(s.allocation_basis);
  const refs = new Set<string>();
  const kinds = new Set<string>();
  check(Array.isArray(s.costs) && Array.isArray(f.missing_inputs));
  const lines = s.costs.map((item: unknown) => {
    const row = record(item);
    const ref = label(row.ref), kind = label(row.kind);
    check(!refs.has(ref));
    refs.add(ref);
    kinds.add(kind);
    return { ref, kind: lookup(costs, kind), amount: decimal(row.amount, money) };
  });
  const missing = f.missing_inputs.map((key: unknown) => {
    const name = label(key);
    return name.startsWith("cost:") && refs.has(name.slice(5))
      ? "成本 " + name.slice(5) : lookup(gaps, name);
  });
  const complete = !missing.length && fee !== null && retention !== null && basis !== null
    && lines.every(line => line.amount !== null)
    && (kinds.has("on_renewal") || kinds.has("already_weighted"))
    && ["contact", "shared_fixed", "other_unconditional"].every(kind => kinds.has(kind));
  return { start, end, currency, fee, retention, basis, lines, missing,
    version: label(s.assumptions_version), contribution: complete ? decimal(f.expected_contribution) : null };
}

export function assessmentView(input: unknown) {
  const a = record(input);
  check(a.mode === "internal_simulation");
  const original = forecast(a.original), proposal = forecast(a.proposal);
  check(original.start === proposal.start && original.end === proposal.end && original.currency === proposal.currency);
  const delta = original.contribution === null || proposal.contribution === null ? null : decimal(a.delta);
  const evidence = record(a.evidence ?? {});
  const source = lookup(sources, evidence.source ?? "unknown");
  const purpose = evidence.purpose ?? "unknown";
  check(["commercial_assessment", "unknown", "other"].includes(label(purpose)));
  const at = evidence.as_of == null ? null : label(evidence.as_of);
  if (at) {
    check(/^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(at)
      && !isNaN(Date.parse(at)));
    day(at.slice(0, 10));
  }
  return { original, proposal, delta, declining: delta?.startsWith("-") && /[1-9]/.test(delta),
    policy: a.policy_version == null ? "未知" : label(a.policy_version), source, at,
    usage: purpose === "commercial_assessment" ? "商業評估" : purpose === "other" ? "用途受限" : "用途未知，使用受限",
    quality: evidence.source === "verified_customer" && at ? "來源已驗證" : "實績來源未知" };
}
