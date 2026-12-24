import { idempotencyKey, type DevIdentity } from "../../shell/runtime";
import type { ApiProblem, MaintenanceAssignment, PoolEntry } from "./types";
import { isAllowed } from "./viewState";

const operation = "claim_pool_customer";
type Source = Pick<DevIdentity, "key" | "actor_id"> & { tenant_id: string };
type Entry = Pick<PoolEntry, "tenant_id" | "id" | "customer_id" | "version" | "state" | "allowed_actions">;
type Target = Readonly<{
  tenant_id: string;
  actor_id: string;
  identityKey: string;
  customer_id: string;
  pool_entry_id: string;
}>;

export type ClaimCommand = Readonly<Target & {
  operation: typeof operation;
  version: number;
  ifMatch: string;
  dueAt: string;
  key: string;
  body: string;
}>;

// Both terminal replies must identify the original command. A lookup error,
// missing receipt or denial of access to a receipt is never a rejection of it.
export type ClaimReply =
  | { kind: "accepted"; command: ClaimCommand; status: 201; assignment: MaintenanceAssignment }
  | ({ kind: "rejected"; command: ClaimCommand } & Pick<ApiProblem, "status" | "code" | "current_version">)
  | { kind: "unknown" | "denied" };

export interface ClaimRecoveryPorts {
  store: {
    read(scope: string): string | null;
    /** Atomically replace exactly before. Null means absent. Fail closed on unavailable storage. */
    compareAndSet(scope: string, before: string | null, after: string | null): boolean;
  };
  /** Live, object-scoped grant for the mounted session. Return null while stale or revoked.
   * A claim grant must additionally cover the specified current pool version. */
  authorize(target: Target, access: "read" | "claim", version: number): (Source & Pick<DevIdentity, "actor_type" | "roles">) | null;
  send(command: ClaimCommand): Promise<ClaimReply>;
  /** Read-only authoritative receipt lookup. Never POST on a miss. */
  lookup(command: ClaimCommand): Promise<ClaimReply>;
}

type Conflict = { kind: "conflict"; status: 409 | 412; version: number; dueAt: string; currentVersion?: number };
type Stored = { kind: "unknown"; command: ClaimCommand } | { kind: "closed" } | Conflict;
type Settlement =
  | { kind: "denied" }
  | { kind: "unknown"; version: number; dueAt: string }
  | { kind: "accepted"; assignmentId: string }
  | { kind: "rejected"; status: number }
  | Conflict;
export type ClaimResult = Settlement | { kind: "idle" | "invalid" | "blocked" | "closed" };

const uuid = (value: string) => typeof value === "string" && /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/.test(value);
const versioned = (value: number) => Number.isSafeInteger(value) && value > 0;

// Same Taipei wall time and field order as CompanyPoolContent.claim. Never
// reinterpret a restored deadline using the current browser timezone.
function deadline(local: string) {
  if (typeof local !== "string" || !/^(?!0000)\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d{1,3})?)?$/.test(local)) return;
  const seconds = local.length === 16 ? local + ":00" : local;
  const date = new Date(seconds + "Z");
  if (Number.isFinite(date.valueOf()) && date.toISOString().startsWith(seconds)) return seconds + "+08:00";
}

function commandFor(target: Target, version: number, dueAt: string, key: string): ClaimCommand {
  return Object.freeze({
    ...target, operation, version, ifMatch: `"${version}"`, dueAt, key,
    body: JSON.stringify({ salesperson_id: target.actor_id, first_contact_due_at: dueAt, reason_code: "pool_claim" }),
  });
}

// Detect corruption of even a well-formed UUID/key/version. A checksum is
// local integrity evidence only. It cannot authenticate a server receipt.
async function encode(target: Target, record: Stored) {
  const data = new TextEncoder().encode(JSON.stringify([target, record]));
  const hash = await crypto.subtle.digest("SHA-256", data);
  return JSON.stringify({ record, checksum: Array.from(new Uint8Array(hash)) });
}

async function restore(target: Target, raw: string): Promise<Stored> {
  const { record } = JSON.parse(raw) as { record: Stored };
  if (record.kind === "unknown") {
    const { version, dueAt, key } = record.command;
    if (!versioned(version) || !uuid(key.slice(operation.length + 1)) || !key.startsWith(operation + ":")
      || deadline(dueAt.slice(0, -6)) !== dueAt) throw new Error("Invalid claim");
    record.command = commandFor(target, version, dueAt, key);
  } else if (record.kind === "conflict") {
    const { status, version, dueAt, currentVersion } = record;
    if (![409, 412].includes(status) || !versioned(version) || deadline(dueAt.slice(0, -6)) !== dueAt ||
      (currentVersion !== undefined && !versioned(currentVersion))) throw new Error("Invalid conflict");
  } else if (record.kind !== "closed") {
    throw new Error("Invalid claim state");
  }
  if (await encode(target, record) !== raw) throw new Error("Claim changed");
  return record;
}

function resultFor(original: ClaimCommand, reply: ClaimReply): Settlement {
  const { version, dueAt } = original;
  const unknown = { kind: "unknown", version, dueAt } as const;
  if (reply?.kind === "denied") return { kind: "denied" };
  if (reply?.kind !== "accepted" && reply?.kind !== "rejected") return unknown;
  const fields = Object.keys(original) as (keyof ClaimCommand)[];
  if (!fields.every(field => reply.command?.[field] === original[field])) return unknown;
  if (reply.kind === "accepted") {
    const a = reply.assignment;
    if (reply.status !== 201 || !a || !uuid(a.id) || !versioned(a.version) ||
      a.tenant_id !== original.tenant_id || a.customer_id !== original.customer_id ||
      a.source_pool_entry_id !== original.pool_entry_id || a.salesperson_id !== original.actor_id ||
      a.state !== "active" || a.valid_until !== null || a.reason_code !== "pool_claim" ||
      a.commission_entitlement_granted !== false) return unknown;
    return { kind: "accepted", assignmentId: a.id };
  }
  // Only known M11 rejections are final. In particular, idempotency_conflict
  // says nothing about whether the request that first used the key committed.
  const { status, code } = reply;
  if ((status === 409 && code === "pool_entry_not_available") || (status === 412 && code === "stale_version")) {
    const currentVersion = reply.current_version ?? undefined;
    if (currentVersion != null && !versioned(currentVersion)) return unknown;
    return { kind: "conflict", status, version, dueAt, ...(currentVersion === undefined ? {} : { currentVersion }) };
  }
  if ((status === 422 && code === "validation_failed") || (status === 428 && code === "precondition_required")) {
    return { kind: "rejected", status };
  }
  return unknown;
}

export function createClaimRecovery(source: Source, entry: Entry, ports: ClaimRecoveryPorts) {
  const target: Target = Object.freeze({
    tenant_id: source.tenant_id, actor_id: source.actor_id, identityKey: source.key,
    pool_entry_id: entry.id, customer_id: entry.customer_id,
  });
  const { version } = entry;
  const valid = uuid(target.actor_id) && uuid(target.tenant_id) && uuid(target.customer_id) && uuid(target.pool_entry_id)
    && typeof target.identityKey === "string" && !!target.identityKey.trim()
    && target.tenant_id === entry.tenant_id && versioned(version);
  const claimable = entry.state === "available" && Array.isArray(entry.allowed_actions) && isAllowed(entry.allowed_actions, operation);
  // A refreshed row, edited deadline or different route must hit the same slot.
  const scope = JSON.stringify(["longhao.admin.claim.v1", target.tenant_id, target.actor_id, target.identityKey, target.pool_entry_id]);

  function authorized(access: "read" | "claim" = "read") {
    if (!valid || (access === "claim" && !claimable)) return false;
    try {
      const now = ports.authorize(target, access, version);
      return now?.tenant_id === target.tenant_id && now.actor_id === target.actor_id && now.key === target.identityKey
        && now.actor_type === "human" && Array.isArray(now.roles) && now.roles.includes("sales");
    } catch {
      return false;
    }
  }

  function replace(before: string | null, after: string | null) {
    return ports.store.compareAndSet(scope, before, after) === true && authorized() && ports.store.read(scope) === after;
  }

  async function execute(action: "inspect" | "submit" | "recover", local?: string): Promise<ClaimResult> {
    if (!authorized()) return { kind: "denied" };
    let raw = ports.store.read(scope);
    const saved = raw === null ? null : await restore(target, raw);
    if (!authorized()) return { kind: "denied" };
    if (ports.store.read(scope) !== raw) return { kind: "blocked" };
    if (saved?.kind === "closed") return saved;
    if (saved?.kind === "conflict" && (action !== "submit" || version <= saved.version ||
      version < (saved.currentVersion ?? 0))) return saved;

    let command: ClaimCommand;
    if (saved?.kind === "unknown") {
      command = saved.command;
      if (action !== "recover") return { kind: "unknown", version: command.version, dueAt: command.dueAt };
    } else {
      if (action !== "submit") return { kind: "idle" };
      const dueAt = deadline(local ?? "");
      if (!dueAt) return { kind: "invalid" };
      if (!authorized("claim")) return { kind: "denied" };
      command = commandFor(target, version, dueAt, idempotencyKey(operation));
      const pending = await encode(target, { kind: "unknown", command });
      if (!authorized("claim")) return { kind: "denied" };
      if (!replace(raw, pending)) return { kind: "blocked" };
      raw = pending;
    }

    if (!authorized(action === "submit" ? "claim" : "read")) return { kind: "denied" };
    let reply: ClaimReply;
    try {
      reply = action === "submit" ? await ports.send(command) : await ports.lookup(command);
    } catch {
      reply = { kind: "unknown" };
    }
    if (!authorized()) return { kind: "denied" };
    const result = resultFor(command, reply);
    if (result.kind === "denied") return result;
    if (result.kind === "unknown") return ports.store.read(scope) === raw ? result : { kind: "blocked" };

    // Never erase a newer attempt if an older send or lookup settles late.
    // Success closes this entry. Only an explicit newer submission may replace a conflict.
    const after = result.kind === "rejected" ? null :
      await encode(target, result.kind === "conflict" ? result : { kind: "closed" });
    if (!authorized()) return { kind: "denied" };
    return replace(raw, after) ? result : { kind: "blocked" };
  }

  const run = (action: "inspect" | "submit" | "recover", local?: string) =>
    execute(action, local).catch((): ClaimResult => ({ kind: "blocked" }));
  return {
    inspect: () => run("inspect"),
    submit: (firstContactDueAt: string) => run("submit", firstContactDueAt),
    recover: () => run("recover"),
  };
}
