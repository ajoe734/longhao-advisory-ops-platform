import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const repository = fileURLToPath(new URL("../../../", import.meta.url));

/** The composed API in one child process. Requests are answered in order. */
export async function backend(t, bridge = "opportunity_bridge.py") {
  const child = spawn(process.env.PYTHON ?? "python3", [`apps/admin/tests/${bridge}`], {
    cwd: repository, stdio: ["pipe", "pipe", "inherit"],
    env: { ...process.env, PYTHONPATH: ".:apps/api/src", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
  });
  let ended = false;
  t.after(async () => {
    ended = true;
    const closed = new Promise(resolve => child.on("close", resolve));
    // Drain queued requests before closing the stdio bridge.
    await turn;
    child.stdin.end();
    await closed;
  });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let turn = Promise.resolve();
  const ask = message => {
    // A page still open when its test ends may ask again. Nobody reads that answer.
    if (ended) return new Promise(() => {});
    const answer = turn.then(async () => {
      child.stdin.write(JSON.stringify(message) + "\n");
      const { value, done } = await lines.next();
      assert.ok(!done, "the API process stopped");
      return JSON.parse(value);
    });
    turn = answer.catch(() => {});
    return answer;
  };
  const { items: identities } = (await ask({ method: "GET", path: "/internal/platform/dev-identities", headers: {} })).body;
  return {
    http: ask,
    control: async (name, ...args) => (await ask({ control: name, args })).value,
    async api(actor, path, body, version) {
      const headers = { Authorization: identities.find(row => row.key === actor).authorization, "Content-Type": "application/json" };
      if (body) Object.assign(headers, { "Idempotency-Key": crypto.randomUUID(), "If-Match": `"${version}"` });
      return ask({ method: body ? "POST" : "GET", path: `/api/v1${path}`, headers, body: body && JSON.stringify(body) });
    },
    async generate(source) {
      const page = (await this.api("sales-supervisor", `/crm/sources/${source}`)).body;
      const rule = page.rules.find(row => row.number === page.active_rule);
      const done = await this.api("sales-supervisor", `/crm/sources/${source}/generations`, { number: rule.number }, rule.revision);
      assert.equal(done.status, 201, JSON.stringify(done.body));
      return done.body.decisions;
    },
  };
}
