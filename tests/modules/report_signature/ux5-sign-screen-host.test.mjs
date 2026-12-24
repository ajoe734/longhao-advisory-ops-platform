import { tmpdir } from "node:os";
import { execFileSync } from "node:child_process";
import assert from "node:assert/strict";
import { cp, mkdtemp, rm, symlink } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<main></main>", { url: "https://admin.invalid/" });
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

const tree = await mkdtemp(join(tmpdir(), "sign-host-"));
after(() => rm(tree, { recursive: true, force: true }));
const root = join(tree, "apps/admin");
await cp(fileURLToPath(new URL("src", admin)), join(root, "src"), { recursive: true });
// The live screen no longer matches this patch. Keep the pair on the source it was written for.
await cp(fileURLToPath(new URL("../../../project/ux-v5-evidence/UX5-RESEARCH/sign-screen-host.before.tsx", import.meta.url)),
  join(root, "src/screens/research.tsx"));
await symlink(fileURLToPath(new URL("node_modules", admin)), join(root, "node_modules"), "dir");
const patch = fileURLToPath(new URL("../../../project/ux-v5-evidence/UX5-RESEARCH/sign-screen-host.patch", import.meta.url));

async function bundle(name) {
  const outDir = join(root, name);
  await build({
    root, cacheDir: join(tree, "cache"), configFile: false, logLevel: "error",
    build: {
      outDir, emptyOutDir: true,
      lib: {
        cssFileName: "host",
        entry: { research: "src/screens/research.tsx", runtime: "src/shell/runtime.ts" },
        formats: ["cjs"], fileName: (_, entry) => entry + ".cjs",
      },
      rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] },
    },
  });
  return { ...require(join(outDir, "research.cjs")), ...require(join(outDir, "runtime.cjs")) };
}
const before = await bundle("before");
// Confine git to the disposable copy even when invoked by a hook.
const git = args => execFileSync("git", ["apply", ...args, patch], {
  cwd: tree, env: { PATH: process.env.PATH, GIT_CEILING_DIRECTORIES: tmpdir() },
});
assert.match(git(["--numstat"]).toString(), /^\d+\s+\d+\tapps\/admin\/src\/screens\/research\.tsx\n$/);
git(["--check"]);
git([]);
const patched = await bundle("after");

const template = require("./src/registry.json").find(row => row.id === "UI-16").path;

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const identity = {
  key: "synthetic-analyst", label: "合成分析師", group: "合成研究", actor_type: "human",
  actor_id: id(1), roles: ["analyst", "analyst_signer"], authorization: "synthetic-analyst",
};

const controlCredential = id(3);
const created = "2026-12-01T00:00:00Z";
const original = {
  id: id(10), tenant_id: id(11), report_id: id(12), version_number: 2, version: 4,
  created_at: created, updated_at: created, frozen_at: created, signed_at: null,
  state: "ready_to_sign", allowed_actions: ["request_analyst_signature"],
  source_candidate_id: id(13), source_artifact_ref: { system: "pantheon", external_id: "synthetic", kind: "report" },
  report_asset_id: id(14), report_content_sha256: "a".repeat(64),
  bundle_manifest_asset_id: id(15), bundle_manifest_sha256: "b".repeat(64),
  required_review_ids: [id(16)], recommendation_version_ids: [id(19)], signed_file_sha256: null, signature_id: null,
  valid_from: created, valid_until: "2099-12-31T00:00:00Z",
  decision_scope: {
    decision_case_id: id(17), event_id: id(18), event_sha256: "e".repeat(64),
    portfolio_kind: "model", portfolio_ref: "synthetic-model", instrument: { market: "TEST", instrument_code: "SYN" },
    data_at: created, decided_at: created,
  },
  channel_texts: [{
    channel: "sms", locale: "zh-TW", body: "已閱合成文案", body_sha256: "1".repeat(64),
    template_version: "1", recommendation_version_ids: [id(19)],
  }],
  audience_policy: {
    policy_id: id(20), policy_version: "1", service_codes: ["PREVIEW"], required_entitlement_state: "active",
    restriction_policy_version: "1", audience_policy_sha256: "2".repeat(64),
  },
};
const replacement = {
  ...original, version: 5, report_content_sha256: "c".repeat(64), bundle_manifest_sha256: "d".repeat(64),
  required_review_ids: [id(21)],
  channel_texts: [{ ...original.channel_texts[0], body: "未閱合成文案", body_sha256: "3".repeat(64) }],
  audience_policy: { ...original.audience_policy, service_codes: ["UNSEEN"], policy_version: "2", audience_policy_sha256: "4".repeat(64) },
};

const resource = "/api/v1/report-versions/" + original.id;
const accepted = {
  id: id(30), tenant_id: original.tenant_id, subject_id: original.id, purpose: "analyst_report",
  version: 1, status: "pending", allowed_actions: [], created_at: created, updated_at: created,
  expires_at: original.valid_until, provider_session_ref: "synthetic", redirect_url: "https://provider.invalid/",
};
const problem = (status, code) => ({
  type: "about:blank", title: code, status, code, detail: "合成拒絕", retryable: status === 503, correlation_id: id(status),
});
const confirm = () => [...document.querySelectorAll("button")].find(b => b.textContent.startsWith("確認簽署"));
const field = label => [...document.querySelectorAll("dt")].find(dt => dt.textContent === label)?.nextElementSibling.textContent;

const checkbox = () => document.querySelector('input[type="checkbox"]');
const button = text => [...document.querySelectorAll("button")].find(b => b.textContent === text);
const reply = row => Response.json(row, { headers: { ETag: '"' + row.version + '"' } });
const conflict = () => Response.json({ ...problem(412, "version_conflict"), current_version: 5 }, { status: 412 });

async function mount(t, host) {
  const app = createRoot(document.querySelector("main"));
  const calls = [];
  let actor, fetcher, mounted = true;
  const server = {
    row: original, calls,
    preview: reply,
    sign: () => {
      server.row = { ...original, state: "signature_pending", version: 5, allowed_actions: [] };
      return Response.json(accepted, { status: 202, headers: { ETag: '"1"', "Idempotency-Replayed": "false" } });
    },
    async render(next = identity, version = server.row.id) {
      if (actor !== next) fetcher = host.authorizedFetch(next);
      actor = next;
      await act(() => app.render(createElement(host.SignScreen, {
        path: template.replace(":id", version), template, identity: actor, fetcher,
      })));
    },
    async unmount() {
      if (mounted) await act(() => app.unmount());
      mounted = false;
    },
    counts(get, preview, sign) {
      assert.deepEqual(calls.map(c => c.kind).sort(), [
        ...Array(get).fill("GET"), ...Array(preview).fill("preview"), ...Array(sign).fill("sign"),
      ]);
    },
  };
  t.after(async () => {
    await server.unmount();
    window.sessionStorage.clear();
    for (const c of calls) {
      assert.equal(c.auth, c.expected);
      assert.equal(c.method, c.kind === "GET" ? "GET" : "POST");
      if (c.kind === "preview") {
        assert.deepEqual(c.body, { credential_id: c.body.credential_id });
        assert.equal(c.key, null);
        assert.equal(c.etag, c.reviewedTag);
      }
    }
  });
  t.mock.method(globalThis, "fetch", async (url, init) => {
    const row = server.row;
    const headers = new Headers(init.headers);
    const body = init.body && JSON.parse(init.body);
    const base = "/api/v1/report-versions/" + row.id;
    const recovery = url.startsWith("/api/v1/operations/recovery");
    const kind = recovery ? "GET" : url === base ? "GET" : url === base + "/signing-preview" ? "preview" :
      url === base + "/signature" ? "sign" : "unexpected";
    calls.push({ kind, url, method: init.method ?? "GET", body, raw: init.body,
      auth: headers.get("Authorization"), expected: actor?.authorization ?? null,
      etag: headers.get("If-Match"), reviewedTag: '"' + row.version + '"',
      key: headers.get("Idempotency-Key"), correlation: headers.get("X-Correlation-Id") });
    if (recovery) return server.recovery(url);
    if (kind === "GET") return server.read ? server.read(row) : reply(row);
    if (kind === "preview") return server.preview({
      ...row, actor_id: actor.actor_id, credential_id: body.credential_id, report_version_id: row.id,
      channels: row.channel_texts, audience_policy_sha256: row.audience_policy.audience_policy_sha256,
      qualification: "valid",
    });
    if (kind === "sign") return server.sign();
    throw new Error(url);
  });
  await server.render();
  assert.equal(field("內容雜湊"), original.report_content_sha256);
  return server;
}

async function enter(value = controlCredential) {
  const input = document.querySelector("input:not([type=checkbox])");
  assert.equal(input.disabled, false);
  await act(() => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  });
}

async function consent() {
  assert.equal(checkbox()?.checked, false);
  assert.equal(confirm().disabled, true);
  await act(() => checkbox().click());
  assert.equal(confirm().disabled, false);
}

function blocked() {
  assert.equal(confirm().disabled, true);
  assert.equal(checkbox(), null);
  assert.match(field("有效資格"), /資格未確認/);
}

async function probe(t, host, drift) {
  const server = await mount(t, host);
  if (!drift) server.preview = row => reply({ ...row, qualification: "invalid" });
  await enter();
  const enabled = Boolean(checkbox());
  if (enabled) await consent();
  if (drift) server.row = replacement;
  await act(() => confirm().click());
  return { enabled, server, posts: server.calls.filter(c => c.kind === "sign") };
}

for (const drift of [false, true]) {
  test("baseline reproduces " + (drift ? "unseen replacement" : "nonempty credential"), async t => {
    const { enabled, server, posts } = await probe(t, before, drift);
    assert.equal(enabled, true);
    server.counts(4, 0, 1);
    assert.equal(posts[0].etag, drift ? '"5"' : '"4"');
    assert.equal(posts[0].body.report_content_sha256, (drift ? replacement : original).report_content_sha256);
  });
}

for (const drift of [false, true]) {
  test("patched blocks " + (drift ? "unseen replacement" : "nonempty credential"), async t => {
    const { enabled, server, posts } = await probe(t, patched, drift);
    assert.equal(enabled, drift);
    assert.deepEqual(posts, []);
    server.counts(drift ? 2 : 1, 1, 0);
    blocked();
  });
}

const click = element => act(() => element.click());
const later = () => Promise.withResolvers();
async function ready(t) {
  const server = await mount(t, patched);
  await enter();
  await consent();
  server.counts(1, 1, 0);
  return server;
}

function checkOriginal(server) {
  const posts = server.calls.filter(c => c.kind === "sign");
  assert.equal(posts.length, 1);
  const [post] = posts;
  assert.equal(post.url, resource + "/signature");
  assert.equal(post.etag, '"4"');
  assert.match(post.key, /^request_analyst_signature:[\da-f-]{36}$/);
  assert.match(post.correlation, /^[\da-f-]{36}$/);
  assert.deepEqual(post.body, {
    report_content_sha256: original.report_content_sha256, bundle_manifest_sha256: original.bundle_manifest_sha256,
    required_review_ids: original.required_review_ids, credential_id: controlCredential, signing_intent_confirmed: true,
  });
  return post;
}

for (const [reason, preview] of Object.entries({
  unknown: row => reply({ ...row, qualification: "unknown" }),
  offline: () => { throw new TypeError("offline"); },
  actor: row => reply({ ...row, actor_id: id(56) }),
  bundle: row => reply({ ...row, bundle_manifest_sha256: replacement.bundle_manifest_sha256 }),
  audience: row => reply({ ...row, audience_policy_sha256: replacement.audience_policy.audience_policy_sha256 }),
  channel: row => reply({ ...row, channels: replacement.channel_texts }),
  etag: row => Response.json(row, { headers: { ETag: '"5"' } }),
})) {
  test("previous valid cleared on " + reason, async t => {
    const server = await ready(t);
    server.preview = preview;
    await enter(id(4));
    blocked();
    await click(confirm());
    server.counts(1, 2, 0);
  });
}

test("same credential again cannot reuse consent or late valid", async t => {
  const server = await ready(t);
  const old = later();
  server.preview = async row => { await old.promise; return reply(row); };
  await enter(id(4));
  blocked();
  server.preview = row => reply({ ...row, qualification: "unknown" });
  await enter();
  await act(() => old.resolve());
  blocked();
  server.preview = reply;
  await enter("");
  await enter();
  await consent();
  server.counts(1, 4, 0);
});

test("same case reload clears consent and reads the changed package before another confirmation", async t => {
  const server = await ready(t);
  await click(button("重載版本"));
  await consent();
  server.row = replacement;
  await click(button("重載版本"));
  assert.equal(field("內容雜湊"), replacement.report_content_sha256);
  assert.match(document.body.textContent, /未閱合成文案.*UNSEEN/);
  await consent();
  server.counts(3, 3, 0);
});

test("new identity, logout and return with the same display name", async t => {
  const server = await ready(t);
  await server.render({ ...identity, actor_id: id(50), authorization: "synthetic-second" });
  await consent();
  await server.render(null);
  assert.equal(confirm(), undefined);
  await server.render();
  await consent();
  server.counts(3, 3, 0);
});

for (const phase of ["read", "preview", "sign"]) {
  test("switch away and back ignores late " + phase, async t => {
    const server = await ready(t);
    const old = later();
    if (phase === "read") {
      server.read = () => old.promise;
      await click(button("重載版本"));
      server.read = null;
    } else if (phase === "preview") {
      server.preview = () => old.promise;
      await enter(id(4));
      server.preview = reply;
    } else {
      server.sign = () => old.promise;
      await click(confirm());
      checkOriginal(server);
    }
    server.row = { ...original, id: id(42) };
    await server.render();
    await consent();
    server.row = original;
    await server.render();
    await consent();
    await act(() => old.resolve(phase === "read" ? reply(replacement) : conflict()));
    assert.equal(field("內容雜湊"), original.report_content_sha256);
    assert.equal(confirm().disabled, false);
    assert.equal(document.querySelector('[role="alert"]'), null);
    server.counts(phase === "preview" ? 3 : 4, phase === "preview" ? 4 : 3, phase === "sign" ? 1 : 0);
  });
}

test("unmount discards pending qualification", async t => {
  const server = await mount(t, patched);
  const old = later();
  server.preview = async row => { await old.promise; return reply(row); };
  await enter();
  blocked();
  await server.unmount();
  await act(() => old.resolve());
  assert.equal(confirm(), undefined);
  server.counts(1, 1, 0);
});

for (const late of [false, true]) {
  test("valid_until boundary, pending preview = " + late, async t => {
    t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: Date.parse(original.valid_until) - 1000 });
    const server = await mount(t, patched);
    const wait = later();
    if (late) server.preview = async row => { await wait.promise; return reply(row); };
    await enter();
    if (!late) await consent();
    await act(() => t.mock.timers.tick(999));
    assert.equal(confirm().disabled, late);
    await act(() => t.mock.timers.tick(1));
    await act(() => wait.resolve());
    blocked();
    await click(confirm());
    server.counts(1, 1, 0);
  });
}

for (const stage of ["preview", "sign"]) {
  test(stage + " 412 requires catch-up then fresh consent", async t => {
    const server = await mount(t, patched);
    server[stage] = conflict;
    await enter();
    if (stage === "sign") {
      await consent();
      await click(confirm());
      checkOriginal(server);
    }
    assert.match(document.body.textContent, /版本衝突/);
    blocked();
    server.preview = reply;
    await click(button("重載版本"));
    assert.equal(confirm().disabled, true);
    server.row = replacement;
    await click(button("重載版本"));
    await consent();
    assert.match(checkbox().labels[0].textContent, /重新檢視/);
    server.counts(stage === "sign" ? 4 : 3, 3, stage === "sign" ? 1 : 0);
  });
}

for (const key of ["version", "report_content_sha256", "bundle_manifest_sha256", "required_review_ids"]) {
  test("target GET changed " + key, async t => {
    const server = await ready(t);
    server.row = { ...original, [key]: replacement[key] };
    await click(confirm());
    blocked();
    assert.match(document.body.textContent, /請重新檢視/);
    server.counts(2, 1, 0);
  });
}

test("double activation sends original once then reloads", async t => {
  const server = await ready(t);
  const submit = confirm();
  await act(() => { submit.click(); submit.click(); });
  checkOriginal(server);
  server.counts(3, 1, 1);
  assert.deepEqual(server.calls.map(c => c.kind), ["GET", "preview", "GET", "sign", "GET"]);
  assert.equal(window.sessionStorage.length, 0);
  assert.equal(confirm().disabled, true);
});

test("lost reply keeps original and queries without retry", async t => {
  const server = await ready(t);
  server.sign = () => { throw new TypeError("offline"); };
  await click(confirm());
  const post = checkOriginal(server);
  const storage = window.sessionStorage;
  assert.equal(storage.length, 1);
  const raw = storage.getItem(storage.key(0));
  const saved = JSON.parse(raw);
  for (const key of ["etag", "key", "correlation"]) assert.equal(saved[key], post[key]);
  assert.equal(saved.body, post.raw);
  blocked();
  await click(button("查詢原筆簽署"));
  assert.match(document.body.textContent, /簽署結果待查/);
  assert.equal(storage.getItem(storage.key(0)), raw);
  server.counts(3, 1, 1);

  const detail = {
    kind: "signature", id: id(61), version: 2, related_id: original.id, correlation_id: post.correlation,
    state: "waiting", domain_state: "pending", timeline: [], allowed_actions: [],
  };
  const list = "/api/v1/operations/recovery?kind=signature&q=" + original.id;
  const lookup = "/api/v1/operations/recovery/" + detail.id + "?kind=signature";
  server.recovery = url => url === list ? Response.json({ items: [detail], next_after: null }) : reply(detail);
  server.row = { ...original, version: 5, state: "signature_pending", allowed_actions: [] };
  await click(button("查詢原筆簽署"));
  assert.match(document.body.textContent, /原筆簽署尚待確認/);
  assert.deepEqual(server.calls.slice(-3).map(c => c.url), [resource, list, lookup]);
  blocked();
  server.row = { ...original, version: 6, state: "signed", signature_id: id(62), allowed_actions: [] };
  Object.assign(detail, { version: 3, state: "succeeded", domain_state: "verified" });
  await click(button("查詢原筆簽署"));
  assert.deepEqual(server.calls.slice(-3).map(c => c.url), [resource, lookup, resource]);
  assert.equal(storage.length, 0);
  assert.equal(confirm().disabled, true);
  server.counts(9, 1, 1);
});

test("wrong original ETag cannot be reconstructed from version", async t => {
  const server = await ready(t);
  server.read = row => Response.json(row, { headers: { ETag: '"3"' } });
  await click(button("重載版本"));
  blocked();
  server.counts(2, 1, 0);
});

for (const missing of ["allowed_actions", "required_review_ids"]) {
  test("no lookup or command without " + missing, async t => {
    const server = await ready(t);
    server.row = { ...original, [missing]: [] };
    await click(button("重載版本"));
    blocked();
    server.counts(2, 1, 0);
  });
}
