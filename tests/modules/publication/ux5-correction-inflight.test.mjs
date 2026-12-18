// node --test tests/modules/publication/ux5-correction-inflight.test.mjs
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const { JSDOM } = require("jsdom");
const { window } = new JSDOM('<div id="root"></div>', { url: "https://synthetic.invalid/admin/" });
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.correction-inflight-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { workspace: "src/features/publication/CorrectionWorkspace.tsx", screen: "src/screens/research.tsx" },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] },
  },
});
const { CorrectionWorkspace } = require(join(outDir, "workspace.cjs"));
const { PublicationScreen } = require(join(outDir, "screen.cjs"));

const original = {
  id: crypto.randomUUID(), tenant_id: crypto.randomUUID(), report_version_id: crypto.randomUUID(),
  state: "published", version: 3, recipient_count: 17, valid_until: "2027-01-01T00:00:00Z",
  allowed_actions: ["link_publication_correction"],
};
const replacement = { ...original, id: crypto.randomUUID(), report_version_id: crypto.randomUUID(), allowed_actions: [] };
const ready = value => ({ kind: "ready", value });
const find = selector => document.querySelector(selector);
const field = () => find("#replacement-publication-id");
const reason = () => find("#correction-reason");
const lookup = () => find('form button[type="button"]');
const submit = () => find('form button[type="submit"]');
const click = button => act(() => button.click());

function dispatchSubmit() {
  const event = new window.Event("submit", { bubbles: true, cancelable: true });
  find("form").dispatchEvent(event);
  assert.ok(event.defaultPrevented);
}

function fill() {
  act(() => {
    for (const [input, value] of [[field(), " " + replacement.id + " "], [reason(), " correct "]]) {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
      input.dispatchEvent(new window.Event("input", { bubbles: true }));
    }
  });
}

function mount(t, onSubmit) {
  const app = createRoot(find("#root"));
  t.after(() => act(() => app.unmount()));
  const calls = [];
  const lookups = [];
  function render(source, result = ready(replacement)) {
    act(() => app.render(createElement(CorrectionWorkspace, {
      original: ready(source), replacement: result,
      onLookup: id => lookups.push(id),
      onReload: () => assert.fail("unexpected reload"),
      onSubmit: (...args) => {
        calls.push(args);
        return onSubmit(calls.length);
      },
    })));
  }
  function prepare(source) {
    render(source, null);
    fill();
    click(lookup());
    render(source, { kind: "loading" });
    render(source);
    assert.equal(submit().disabled, false);
  }
  prepare(original);
  return { app, calls, lookups, render, prepare };
}

test("two synthetic submits in one turn invoke the pending callback once", async t => {
  const pending = Promise.withResolvers();
  const { calls } = mount(t, () => pending.promise);
  act(() => {
    dispatchSubmit();
    dispatchSubmit();
  });
  assert.deepEqual({ invocations: calls.length, disabled: submit().disabled }, { invocations: 1, disabled: true });
  assert.match(find('form [role="status"]').textContent, /處理中/);
  await act(async () => pending.resolve());
  assert.equal(submit().disabled, false);
  assert.deepEqual(calls, [[replacement.id, replacement.report_version_id, "correct"]]);
});

test("reentrant submit, repeated mouse clicks and synthetic events share the same lock", async t => {
  const pending = Promise.withResolvers();
  const { calls, lookups, render } = mount(t, count => {
    if (count === 1) dispatchSubmit(); // Before the first handler even gets its promise.
    return pending.promise;
  });
  click(submit());
  render({ ...original });
  click(submit());
  act(dispatchSubmit);
  click(lookup());
  assert.equal(calls.length, 1);
  assert.deepEqual(lookups, [replacement.id]);
  for (const control of [field(), reason(), lookup(), submit()]) assert.ok(control.disabled);
  assert.ok(document.body.textContent.includes(replacement.report_version_id));
  assert.doesNotMatch(document.body.textContent, /角色不允許/);
  await act(async () => pending.resolve());
  assert.equal(calls.length, 1);
  assert.equal(submit().disabled, false);
  assert.equal(reason().value.trim(), "correct");
  assert.doesNotMatch(document.body.textContent, /處理中|成功/);
  await act(async () => submit().click());
  assert.equal(calls.length, 2);
});

for (const mode of ["reject", "throw", "sync"]) {
  test(mode + " keeps the draft, releases the guard and never resubmits automatically", async t => {
    const pending = Promise.withResolvers();
    const error = new Error("private error detail");
    const { calls } = mount(t, count => {
      if (count === 1 && mode === "reject") return pending.promise;
      if (count === 1 && mode === "throw") throw error;
    });
    await act(async () => {
      dispatchSubmit();
      dispatchSubmit();
    });
    if (mode === "reject") {
      assert.ok(submit().disabled);
      await act(async () => pending.reject(error));
    }
    assert.equal(calls.length, 1);
    assert.equal(submit().disabled, false);
    assert.equal(reason().value.trim(), "correct");
    assert.doesNotMatch(document.body.textContent, /處理中|成功|private error detail/);
    if (mode !== "sync") assert.match(find('form [role="alert"]').textContent, /確認.*結果/);
    await act(async () => submit().click());
    assert.equal(calls.length, 2);
    assert.equal(find('form [role="alert"]'), null);
  });
}

for (const change of ["version", "revocation"]) {
  test(change + " while pending requires current permission and a fresh replacement lookup", async t => {
    const pending = Promise.withResolvers();
    const { calls, render } = mount(t, () => pending.promise);
    click(submit());
    const updated = change === "version" ? { ...original, version: 4 } : { ...original, allowed_actions: [] };
    render(updated);
    act(dispatchSubmit);
    assert.ok(lookup().disabled);
    assert.ok(submit().disabled);
    if (change === "revocation") {
      render(original);
      assert.ok(lookup().disabled, "grant restoration cannot release a pending request");
      render(updated);
    }
    await act(async () => pending.resolve());
    assert.doesNotMatch(document.body.textContent, /處理中/);
    if (change === "revocation") {
      assert.ok(lookup().disabled);
      act(dispatchSubmit);
    }
    const authorized = change === "version" ? updated : original;
    render(authorized);
    assert.equal(lookup().disabled, false);
    assert.ok(submit().disabled);
    click(lookup());
    act(dispatchSubmit);
    const fresh = { ...replacement, report_version_id: crypto.randomUUID() };
    render(authorized, ready(fresh));
    assert.equal(calls.length, 1);
    await act(async () => submit().click());
    assert.deepEqual(calls[1], [fresh.id, fresh.report_version_id, "correct"]);
  });
}

test("switching original isolates the next draft and its pending callback from a late rejection", async t => {
  const first = Promise.withResolvers();
  const next = Promise.withResolvers();
  const { calls, prepare, render } = mount(t, count => count === 1 ? first.promise : next.promise);
  click(submit());
  const another = { ...original, id: crypto.randomUUID(), version: 1 };
  render(another);
  assert.equal(field().value, "");
  assert.equal(reason().value, "");
  prepare(another);
  click(submit());
  await act(async () => first.reject(new Error("previous request")));
  assert.equal(find('[role="alert"]'), null);
  assert.ok(submit().disabled);
  act(dispatchSubmit);
  await act(async () => next.resolve());
  assert.equal(submit().disabled, false);
  assert.equal(calls.length, 2);
});

test("late rejection after unmount does not affect a remounted workspace", async t => {
  const pending = Promise.withResolvers();
  const { app, calls, render } = mount(t, () => pending.promise);
  click(submit());
  act(() => app.render(null));
  assert.equal(find("form"), null);
  render(original, null);
  await act(async () => pending.reject(new Error("unmounted")));
  assert.equal(find('[role="alert"]'), null);
  assert.equal(field().value, "");
  assert.equal(lookup().disabled, true);
  assert.equal(reason().disabled, false);
  assert.equal(calls.length, 1);
});

for (const status of [200, 503]) {
  test("PublicationScreen sends one versioned command and owns the HTTP " + status + " outcome", async t => {
    const app = createRoot(find("#root"));
    t.after(() => act(() => app.unmount()));
    const response = Promise.withResolvers();
    const path = "/publications/" + original.id;
    const posts = [];
    let reads = 0;
    const corrected = { ...original, version: 4, state: "corrected", allowed_actions: [], correction_publication_id: replacement.id };
    const fetcher = async (url, init) => {
      if (init.method === "POST") {
        posts.push({ url, init });
        return response.promise;
      }
      if (url === "/api/v1" + path) return Response.json(++reads === 1 ? original : corrected);
      if (url === "/api/v1/publications/" + replacement.id) return Response.json(replacement);
      if (url.startsWith("/api/v1/publications?")) return Response.json({ items: [original] });
      throw new Error("unexpected read");
    };
    await act(async () => app.render(createElement(PublicationScreen, {
      path, template: "/publications/:id", fetcher, identity: { roles: ["analyst_reviewer"] },
    })));
    fill();
    await act(async () => lookup().click());
    click(submit());
    click(submit());
    act(dispatchSubmit);
    assert.equal(posts.length, 1);
    assert.ok(submit().disabled);
    const [{ url, init }] = posts;
    assert.equal(url, "/api/v1" + path + "/correction-links");
    assert.equal(init.headers["If-Match"], '"3"');
    assert.match(init.headers["Idempotency-Key"], /^link_publication_correction:.+/);
    assert.deepEqual(JSON.parse(init.body), {
      replacement_publication_id: replacement.id, replacement_report_version_id: replacement.report_version_id,
      reason_code: "correct",
    });
    await act(async () => response.resolve(Response.json(status === 200 ? corrected : {
      status, code: "service_unavailable", correlation_id: "synthetic-503", retryable: true,
    }, { status })));
    assert.equal(posts.length, 1);
    assert.doesNotMatch(document.body.textContent, /處理中|成功/);
    if (status === 200) {
      assert.equal(reads, 2);
      assert.match(document.body.textContent, /狀態：corrected/);
      assert.ok(submit().disabled);
    } else {
      // correct() catches this API error and fulfills its Promise<void>.
      assert.equal(reads, 1);
      assert.match(find('[role="alert"]').textContent, /service_unavailable.*synthetic-503/);
      assert.equal(reason().value.trim(), "correct");
      assert.equal(submit().disabled, false);
    }
  });
}
