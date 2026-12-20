export function validDay(day: string): boolean {
  const instant = Date.parse(day);
  return /^\d{4}-\d{2}-\d{2}$/.test(day) && !day.startsWith("0000") && Number.isFinite(instant) &&
    new Date(instant).toISOString().slice(0, 10) === day;
}

// domain.wire emits up to six fractional digits. Parse the offset on whole seconds
// and keep the fraction out of Date so a one-microsecond difference survives.
export function instantMicros(at: string): bigint | null {
  const parts = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(Z|[+-]\d{2}:\d{2})$/.exec(at);
  if (!parts || !validDay(at.slice(0, 10)) || Number(at.slice(11, 13)) > 23) return null;
  const millis = Date.parse(parts[1]! + parts[3]!);
  if (!Number.isFinite(millis)) return null;
  return BigInt(millis) * 1000n + BigInt((parts[2] ?? "").padEnd(6, "0"));
}

// OpenAPI restricts AnalyticsRecord.at and AnalyticsSource.at to UTC Z timestamps.
export function utcInstantMicros(at: string): bigint | null {
  return at.endsWith("Z") ? instantMicros(at) : null;
}

export function sameUtcInstant(a: string, b: string): boolean {
  const left = utcInstantMicros(a);
  const right = utcInstantMicros(b);
  return left !== null && right !== null && left === right;
}
