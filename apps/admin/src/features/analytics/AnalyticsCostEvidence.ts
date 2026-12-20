import { useLayoutEffect, useState } from "react";
import { isAmount } from "./AnalyticsComparison";
import { sameUtcInstant } from "./AnalyticsTime";
import type { Metrics, RecordPage } from "./AnalyticsWorkbench";

type Row = RecordPage["records"][number];
type Evidence = {
  summary: Metrics | undefined;
  lastPage?: RecordPage;
  records: ReadonlyMap<string, Row>;
  conflict: boolean;
};

// AnalyticsRecord requires strings of at most 120 characters. Compare the
// nonnegative cost fields at decimal_wire precision without rounding either row.
function costUnits(value: Row["numerator"]) {
  if (!isAmount(value) || value.length > 120 || value.startsWith("-")) return null;
  const [whole, fraction = ""] = value.split(".");
  return BigInt(whole + fraction.padEnd(6, "0"));
}

function sameDecimal(a: Row["numerator"], b: Row["numerator"]) {
  const units = costUnits(a);
  return units !== null && units === costUnits(b);
}

// A missing customer count stays missing on reread. Preserve the empty
// denominator so costConflict still excludes it from count reconciliation.
function sameDenominator(a: Row["denominator"], b: Row["denominator"]) {
  return (a === "" && b === "") || sameDecimal(a, b);
}

function sameRecord(a: Row, b: Row) {
  return sameUtcInstant(a.at, b.at) && a.group === b.group && a.state === b.state &&
    sameDecimal(a.numerator, b.numerator) && sameDenominator(a.denominator, b.denominator) &&
    a.sources.length === b.sources.length && a.sources.every((ref, i) => {
      const other = b.sources[i]!;
      return ref.module === other.module && ref.resource === other.resource && ref.id === other.id &&
        ref.version === other.version && sameUtcInstant(ref.at, other.at) && ref.link === other.link;
    });
}

// One hook per comparison side. Each authenticated overview response owns a fresh
// scope, including on reapply or reread of the same URL. useDrill has already
// checked the period, snapshot, metric and source versions before accepting a page.
export function useCostEvidence(summary: Metrics | undefined, page: RecordPage | undefined) {
  const [saved, setSaved] = useState<Evidence>({ summary, records: new Map(), conflict: false });
  let current: Evidence = saved.summary === summary ? saved : { summary, records: new Map(), conflict: false };
  if (summary && page?.metric === "service_cost_per_customer" && page !== current.lastPage && !current.conflict) {
    const records = new Map(current.records);
    let conflict = false;
    for (const row of page.records) {
      const prior = records.get(row.id);
      // Even a first occurrence reaches customerCount, which expects a wire string.
      if (!row.id.trim() || typeof row.denominator !== "string" || (prior && !sameRecord(prior, row))) {
        conflict = true;
        break;
      }
      if (!prior) records.set(row.id, row);
    }
    current = { summary, lastPage: page, records, conflict };
  }
  // Include the incoming rows before painting, then keep only committed reads.
  useLayoutEffect(() => {
    if (saved !== current) setSaved(current);
  }, [current, saved]);
  return current;
}
