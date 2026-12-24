import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const base = "593d15abe76e1d1dad681184af57789ed136bd7f";
const repo = fileURLToPath(new URL("../../", import.meta.url));
const patch = join(repo, "project/ux-v5-evidence/UX5-ATTRIBUTION/sales-row-host.patch");
const original = "tests/diagnostics/ux5-sales-row-concurrency.test.mjs";
const dir = mkdtempSync(join(tmpdir(), "sales-row-"));
after(() => rmSync(dir, { recursive: true, force: true }));
const admin = join(dir, "apps/admin");
const archive = execFileSync("git", ["archive", base, "apps/admin/src", "apps/admin/package.json",
  "apps/admin/tsconfig.app.json", "apps/admin/tsconfig.json", "apps/admin/tsconfig.node.json", original], { cwd: repo, maxBuffer: 32 << 20 });
execFileSync("tar", ["xf", "-"], { cwd: dir, input: archive });
symlinkSync(realpathSync(join(repo, "apps/admin/node_modules")), join(admin, "node_modules"), "dir");
assert.equal(readFileSync(patch, "utf8").split("\n")[0], "Base-commit: " + base);

seven(false);
console.log("DEV-9 base: 3 pass, 4 assertion failures (1, 2, 3, 5)");
for (const flags of [["--check"], []]) {
  execFileSync("git", ["apply", ...flags, "--whitespace=error", patch], { cwd: dir });
}
const require = createRequire(join(admin, "package.json"));
const { window } = new (require("jsdom").JSDOM)("<div id='app'></div>", { url: "https://synthetic.invalid/" });
const { document, FormData } = window;
Object.assign(globalThis, { window, document, FormData, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const [bundle] = await require("vite").build({
  root: admin, configFile: false, logLevel: "error",
  build: {
    write: false, minify: false,
    lib: { entry: "src/screens/operations.tsx", formats: ["es"] },
    rolldownOptions: {
      external: ["react", "react/jsx-runtime"],
      output: { codeSplitting: false, paths: name => pathToFileURL(require.resolve(name)).href },
    },
  },
});
const code = bundle.output.find(chunk => chunk.isEntry).code;
const { WorklistScreen, OpportunityScreen } = await import("data:text/javascript;base64," +
  Buffer.from(code).toString("base64"));

function seven(patched) {
  const env = { ...process.env };
  delete env.NODE_ENV;
  delete env.NODE_TEST_CONTEXT;
  const result = spawnSync(process.execPath, ["--test", "--test-reporter=tap", original],
    { cwd: dir, encoding: "utf8", env });
  const log = result.stdout + result.stderr;
  assert.equal(result.status, patched ? 0 : 1, log);
  assert.match(log, /^# tests 7$/m);
  assert.match(log, patched ? /^# pass 7$/m : /^# pass 3$/m);
  assert.deepEqual([...log.matchAll(/^not ok (\d+) -/gm)].map(m => Number(m[1])), patched ? [] : [1, 2, 3, 5], log);
  if (!patched) assert.equal(log.match(/ERR_ASSERTION/g)?.length, 4, log);
}

test("DEV-9 unchanged after patch: 7/7", () => seven(true));
test("patched admin TypeScript", () => {
  execFileSync(join(admin, "node_modules/.bin/tsc"),
    ["-p", "tsconfig.app.json", "--tsBuildInfoFile", join(dir, "check.tsbuildinfo")], { cwd: admin });
});

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const now = "2026-12-01T00:00:00Z";
const rows = [0, 1].map(i => ({
  id: id(10 + i), tenant_id: id(2), customer_id: id(20 + i), opportunity_id: id(30 + i),
  allowed_actions: ["set_next_action"], worklist: "renewal", state: "open", reason_codes: ["renewal"],
  owner_id: i ? id(3) : null, action_type: i ? "meeting" : "call", due_at: i ? now : "2026-12-02T00:00:00Z",
}));
const opportunity = i => ({ ...rows[i], id: id(30 + i), version: 7, service_code: "synthetic", type: "renewal" });
const json = (body, status = 200, etag = '"7"') => Response.json(body, { status, headers: { ETag: etag } });
const failure = (status, code) => json({ status, code, current_version: 8 }, status);

async function mount(t, { detail = false, source = false, items = rows, allowed = true } = {}) {
  const app = document.getElementById("app");
  const root = createRoot(app);
  const calls = [];
  const unexpected = [];
  const fetcher = async (url, init = {}) => {
    const path = url.split("?")[0];
    const method = init.method ?? "GET";
    if (path === "/api/v1/crm/sources/S01" && method === "GET") return failure(403, "fixture");
    const request = { path, method, ...init, ...Promise.withResolvers() };
    calls.push(request);
    if (path === "/api/v1/crm/worklists" && method === "GET") return json({ items, as_of: now, next_cursor: null });
    const current = { ...opportunity(0), allowed_actions: allowed ? ["set_next_action"] : [] };
    if (path === "/api/v1/crm/opportunities/" + id(30) + "/source-case" && method === "GET") {
      return source ? json({ opportunity: current, offer: { amount: 10, currency: "TWD" }, source: "S01",
        activities: [], allowed_actions: [], assigned_at: now, mature_at: now }) : failure(404, "missing");
    }
    for (const i of [0, 1]) {
      const route = "/api/v1/crm/opportunities/" + id(30 + i);
      if (path === route && method === "GET") {
        if (detail && initial) { initial = false; return json(current); }
        return request.promise;
      }
      if (path === route + "/next-actions" && method === "POST") return request.promise;
    }
    unexpected.push([method, url]);
    return failure(500, "unexpected");
  };
  let initial;
  const render = async (actor = 1) => {
    initial = true;
    await act(async () => root.render(createElement(detail ? OpportunityScreen : WorklistScreen, {
      fetcher, identity: actor ? { actor_id: id(actor), key: "sales", roles: ["sales"] } : null,
      path: "/crm/opportunities/" + id(30), template: "/crm/opportunities/:id",
    })));
  };
  t.after(async () => {
    await act(async () => root.unmount());
    assert.deepEqual(unexpected, []);
    t.diagnostic(calls.map(c => c.method + " " + c.path).join(", "));
  });
  await render();
  const buttons = () => [...app.querySelectorAll("tbody tr button")];
  const click = (...indices) => act(async () => { for (const i of indices) buttons()[i].click(); });
  const locked = () => buttons().map(b => b.disabled);
  const gets = () => calls.filter(c => c.method === "GET" && (c.path.endsWith(id(30)) || c.path.endsWith(id(31))));
  const posts = () => calls.filter(c => c.method === "POST");
  const counts = () => [calls.filter(c => c.method === "GET").length, posts().length];
  const reload = () => act(async () => [...app.querySelectorAll("button")].find(b => b.textContent === "重載並比較").click());
  return { app, render, click, locked, gets, posts, counts, reload };
}
const finish = (request, response) => act(async () => request.resolve(response));

for (const first of [0, 1]) {
  test("worklist double clicks, concurrent rows and refresh, first " + first, async t => {
    const h = await mount(t);
    await h.click(0, 0, 1, 1);
    assert.deepEqual(h.locked(), [true, true]);
    assert.deepEqual(h.counts(), [3, 0]);
    for (const i of [0, 1]) {
      assert.ok(h.gets()[i].path.endsWith(id(30 + i)));
      await finish(h.gets()[i], json(opportunity(i), 200, '"v' + i + '"'));
      const post = h.posts()[i];
      assert.equal(post.path, h.gets()[i].path + "/next-actions");
      assert.equal(post.headers["If-Match"], '"v' + i + '"');
      assert.match(post.headers["Idempotency-Key"], /^set_next_action:.+/);
      assert.deepEqual(JSON.parse(post.body), { owner_id: rows[i].owner_id ?? id(1),
        action_type: rows[i].action_type, due_at: rows[i].due_at, reason_code: "claimed_from_workbench" });
    }
    assert.notEqual(...h.posts().map(p => p.headers["Idempotency-Key"]));
    await finish(h.posts()[first], json(rows[first]));
    assert.deepEqual(h.locked(), [first !== 0, first !== 1]);
    await h.click(1 - first);
    assert.deepEqual(h.counts(), [4, 2]);
    await finish(h.posts()[1 - first], json(rows[1 - first]));
    assert.deepEqual(h.locked(), [false, false]);
    assert.deepEqual(h.counts(), [5, 2]);
  });
}

test("worklist denial, missing link and no identity never issue an opportunity GET", async t => {
  const h = await mount(t, { items: [{ ...rows[0], allowed_actions: [] }, { ...rows[1], opportunity_id: null }] });
  await h.click(0, 1);
  assert.deepEqual(h.locked(), [true, true]);
  assert.deepEqual(h.counts(), [1, 0]);
});

test("logout disables otherwise assignable rows and invalidates the pending GET", async t => {
  const h = await mount(t);
  await h.click(0);
  await h.render(null);
  await finish(h.gets()[0], json(opportunity(0)));
  await h.click(0, 1);
  assert.deepEqual(h.locked(), [true, true]);
  assert.deepEqual(h.counts(), [3, 0]);
});

test("fresh permissions, 403 and absent ETag block POST and allow retry", async t => {
  const h = await mount(t);
  for (const response of [json({ ...opportunity(0), allowed_actions: [] }), failure(403, "denied"),
    json(opportunity(0), 200, "")]) {
    await h.click(0);
    await finish(h.gets().at(-1), response);
    assert.deepEqual(h.locked(), [false, false]);
    assert.ok(h.app.querySelector(".action-error"));
  }
  assert.deepEqual(h.counts(), [4, 0]);
});

test("412 releases only A, retry reads a fresh version while B remains locked", async t => {
  const h = await mount(t);
  await h.click(0, 1);
  await finish(h.gets()[0], json(opportunity(0)));
  await finish(h.posts()[0], failure(412, "version_conflict"));
  assert.deepEqual(h.locked(), [false, true]);
  assert.match(h.app.textContent, /version_conflict/);
  await h.click(0, 1);
  await finish(h.gets()[2], json(opportunity(0), 200, '"8"'));
  assert.equal(h.posts()[1].headers["If-Match"], '"8"');
  assert.notEqual(...h.posts().map(p => p.headers["Idempotency-Key"]));
  await finish(h.posts()[1], json(rows[0]));
  assert.equal(h.app.querySelector(".action-error"), null);
  assert.deepEqual(h.locked(), [false, true]);
  await finish(h.gets()[1], failure(403, "denied"));
  assert.deepEqual(h.locked(), [false, false]);
  assert.deepEqual(h.counts(), [5, 2]);
});

for (const change of ["actor", "reload"]) {
  for (const stage of ["GET", "POST success", "POST failure"]) {
    test(change + " isolates old " + stage + " from the same row", async t => {
      const h = await mount(t);
      await h.click(0);
      if (stage !== "GET") await finish(h.gets()[0], json(opportunity(0)));
      if (change === "actor") await h.render(9);
      else {
        await h.click(1);
        await finish(h.gets()[1], failure(403, "reload_fixture"));
        await h.reload();
      }
      await h.click(0);
      const before = h.counts();
      if (stage === "GET") await finish(h.gets()[0], json(opportunity(0)));
      else await finish(h.posts()[0], stage === "POST success" ? json(rows[0]) : failure(412, "obsolete"));
      await h.click(0);
      assert.deepEqual(h.counts(), before);
      assert.deepEqual(h.locked(), [true, false]);
      assert.equal(h.app.querySelector(".action-error"), null);
      await finish(h.gets().at(-1), json(opportunity(0)));
      assert.equal(JSON.parse(h.posts().at(-1).body).owner_id, id(change === "actor" ? 9 : 1));
      await finish(h.posts().at(-1), json(rows[0]));
      assert.deepEqual(h.counts(), [change === "actor" ? 5 : 6, stage === "GET" ? 1 : 2]);
    });
  }
}

const formOf = h => h.app.querySelector('[aria-labelledby="next-action-form"] form');
function submitTwice(h) {
  const form = formOf(h);
  form.elements.owner_id.value = id(5);
  form.elements.action_type.value = "meeting";
  form.elements.due_at.value = "2026-12-03T11:00";
  form.elements.reason_code.value = "follow_up";
  return act(async () => {
    form.requestSubmit();
    form.requestSubmit();
  });
}

for (const source of [false, true]) {
  test("detail permission hides the update form, source=" + source, async t => {
    const h = await mount(t, { detail: true, source, allowed: false });
    assert.equal(formOf(h), null);
    assert.match(h.app.textContent, /不允許指定下一步/);
    assert.deepEqual(h.counts(), [source ? 1 : 2, 0]);
  });

  test("detail synchronous submit, conflict and retry, source=" + source, async t => {
    const h = await mount(t, { detail: true, source });
    for (const i of [0, 1]) {
      await submitTwice(h);
      assert.equal(formOf(h).querySelector("button").disabled, true);
      if (!source) await finish(h.gets()[i + 1], json(opportunity(0), 200, '"fresh"'));
      assert.deepEqual(h.counts(), [source ? 1 : 3 + i, i + 1]);
      const post = h.posts()[i];
      assert.equal(post.headers["If-Match"], source ? '"7"' : '"fresh"');
      assert.match(post.headers["Idempotency-Key"], /^set_next_action:/);
      assert.deepEqual(JSON.parse(post.body), { owner_id: id(5), action_type: "meeting",
        due_at: new Date("2026-12-03T11:00").toISOString(), reason_code: "follow_up" });
      await finish(post, i ? json(rows[0]) : failure(412, "version_conflict"));
      if (!i) {
        assert.match(h.app.textContent, /version_conflict/);
        assert.equal(formOf(h).querySelector("button").disabled, false);
      }
    }
    assert.deepEqual(h.counts(), [source ? 2 : 5, 2]);
    if (!source) await finish(h.gets().at(-1), json(opportunity(0)));
    assert.ok(formOf(h));
    assert.equal(h.app.querySelector(".action-error"), null);
  });
}

test("detail actor change during fallback ETag fetch cannot POST for old actor", async t => {
  const h = await mount(t, { detail: true });
  await submitTwice(h);
  await h.render(9);
  await submitTwice(h);
  await finish(h.gets()[1], json(opportunity(0)));
  assert.deepEqual(h.counts(), [6, 0]);
  assert.equal(formOf(h).querySelector("button").disabled, true);
  await finish(h.gets()[3], json(opportunity(0)));
  await finish(h.posts()[0], failure(403, "denied"));
  assert.deepEqual(h.counts(), [6, 1]);
  assert.equal(formOf(h).querySelector("button").disabled, false);
});

test("detail manual reload isolates the previous POST from the new form", async t => {
  const h = await mount(t, { detail: true, source: true });
  await submitTwice(h);
  await finish(h.posts()[0], failure(412, "version_conflict"));
  await submitTwice(h);
  await h.reload();
  await submitTwice(h);
  assert.deepEqual(h.counts(), [2, 3]);
  await finish(h.posts()[1], json(rows[0]));
  assert.equal(formOf(h).querySelector("button").disabled, true);
  assert.deepEqual(h.counts(), [2, 3]);
  await finish(h.posts()[2], failure(412, "current_conflict"));
  assert.match(h.app.textContent, /current_conflict/);
  assert.equal(formOf(h).querySelector("button").disabled, false);
});
