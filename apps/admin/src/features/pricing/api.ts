import type { Money } from "../subscriptions/api";

export interface QuoteHead {
  quote_id: string;
  version: number;
  etag: string;
  number: number;
  digest: string;
}

const outcomes = ["sent", "delivered", "read", "unknown", "accepted", "rejected"] as const;
export type Outcome = typeof outcomes[number];
export interface QuoteRead extends QuoteHead {
  review: "approve" | "return" | null;
  reason: string | null;
  withdrawn: boolean;
  receipts: Outcome[];
}

export interface QuoteDocument {
  quote_id: string;
  version: number; // terms number, never the aggregate version
  service_code: string;
  service_scope: string;
  fixed_price: Money;
  billing_interval: "month" | "year" | "one_time";
  relationship: "parallel" | "replace" | "next_term";
  service_start: string;
  service_end: string;
  start_condition: string;
  withdrawal_condition: string;
  valid_from: string;
  valid_until: string;
}

export class QuoteError extends Error {
  constructor(readonly status: number, readonly code: string, readonly reference = "未提供") {
    super(code);
  }
}

export const validId = (id: string) => typeof id === "string" &&
  /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(id);

export const validVersion = (v: number) => Number.isInteger(v) && v > 0 && v < 2 ** 31;

export function validHead(head: QuoteHead, id: string) {
  return head?.quote_id === id && validVersion(head.version) && head.etag === `"${head.version}"`
    && validVersion(head.number) && head.number <= head.version
    && typeof head.digest === "string" && /^[a-f0-9]{64}$/.test(head.digest);
}

function check(condition: unknown): asserts condition {
  if (!condition) throw new QuoteError(0, "INVALID_QUOTE_RESPONSE");
}

async function request(fetcher: typeof fetch, id: string, suffix: string, init: RequestInit = {}) {
  check(validId(id));
  const response = await fetcher("/api/v1/pricing/quotes/" + id + suffix, {
    method: "GET", cache: "no-store", credentials: "same-origin", ...init,
  });
  const value = await response.json().catch(() => null);
  if (!response.ok) {
    const ref = response.headers.get("X-Correlation-Id") ?? value?.correlation_id;
    throw new QuoteError(response.status, value?.code, validId(ref) ? ref : undefined);
  }
  check(value?.quote_id === id && response.status === (init.method === "POST" && !suffix ? 201 : 200));
  return { value, headers: response.headers };
}

export async function readQuote(fetcher: typeof fetch, id: string, version?: number): Promise<QuoteRead> {
  check(version === undefined || validVersion(version));
  const { value, headers } = await request(fetcher, id, version === undefined ? "" : "?version=" + version);
  const head = { ...value, etag: headers.get("ETag") };
  check(validHead(head, id) && (version === undefined || head.version === version)
    && [null, "approve", "return"].includes(value.review) && typeof value.withdrawn === "boolean"
    && (value.reason === null || typeof value.reason === "string")
    && Array.isArray(value.receipts) && value.receipts.every((r: Outcome) => outcomes.includes(r))
    && (!value.receipts.length || value.review === "approve"));
  return head;
}
