import { idempotencyKey } from "../../shell/runtime";

export type CommandKey = {
  label: string;
  scope: "target" | "request";
};

type Attempt = CommandKey & {
  path: string;
  body: string;
  version?: number;
  key: string;
  pending: boolean;
};

// Owned by one authorized AuditApi. Never persist a request or expose its
// contents to the view that remounts after a read.
export class CommandAttempts {
  private readonly entries = new Map<string, Attempt>();
  private readonly listeners = new Set<() => void>();

  subscribe = (notify: () => void) => {
    this.listeners.add(notify);
    return () => this.listeners.delete(notify);
  };

  unknown(path: string, nested: boolean) {
    const labels = new Set<string>();
    for (const attempt of this.entries.values()) {
      if (attempt.pending || !(attempt.path === path || (nested && attempt.path.startsWith(path + "/")))) continue;
      const version = attempt.version === undefined ? "" : `（原版本 ${attempt.version}）`;
      labels.add(attempt.label + version);
    }
    return [...labels].join("、");
  }

  begin(path: string, data: object, version: number | undefined, command: CommandKey) {
    const body = JSON.stringify(data);
    // Independently selectable requests have a finer identity than a single
    // decision on a target. Both use the same pending and recovery lifecycle.
    const identity = command.scope === "target" ? path : JSON.stringify([path, version, body]);
    const previous = this.entries.get(identity);
    if (previous?.pending) throw new Error("原請求仍在處理中，請稍後重新載入核對。");
    if (previous && previous.body !== body) {
      throw new Error("原請求結果未知，已停止送出。請核對原始內容，不能改用其他內容重試。");
    }
    const attempt: Attempt = previous ?? {
      ...command, path, version, body, key: idempotencyKey("uc20"), pending: true,
    };
    attempt.pending = true;
    this.entries.set(identity, attempt);
    this.notify();
    return {
      body: attempt.body, version: attempt.version, key: attempt.key,
      finish: (outcome: "success" | "rejected" | "unknown") => {
        // A refusal to replay (e.g. lost access) cannot settle a prior unknown.
        if (outcome === "success" || (outcome === "rejected" && !previous)) this.entries.delete(identity);
        else attempt.pending = false;
        this.notify();
      },
    };
  }

  private notify() {
    this.listeners.forEach(notify => notify());
  }
}
