// Exercise the mounted intake and production HTTP client with synthetic transport only.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<body></body>", { url: "https://example.invalid/" });
const { document, FormData } = window;
Object.assign(globalThis, { window, document, FormData, IS_REACT_ACT_ENVIRONMENT: true });
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = require("vite");
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".intake-command-"));
after(async () => {
  window.close();
  await rm(outDir, { recursive: true, force: true });
});
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir, lib: {
      entry: { intake: "src/features/service/CaseIntake.tsx", api: "src/features/service/api.ts" },
      formats: ["es"], fileName: (_, name) => name + ".js",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { CaseIntake } = await import(pathToFileURL(join(outDir, "intake.js")));
const { ServiceWorkspaceApi } = await import(pathToFileURL(join(outDir, "api.js")));

const id = "00000000-0000-4000-8000-000000000001";
const success = (replay = false) => Response.json({ id }, {
  status: 201, headers: { "Idempotency-Replayed": String(replay), ETag: '"1"' },
});
const problem = status => Response.json({
  status, code: "synthetic", detail: "合成拒絕", correlation_id: "trace", retryable: false,
}, { status });

function provider(...responses) {
  const posts = [], reads = [];
  const api = new ServiceWorkspaceApi(async (path, init) => {
    if (init?.method !== "POST") {
      reads.push(path);
      throw Error("unexpected read");
    }
    const post = { path, key: new Headers(init.headers).get("Idempotency-Key"), body: init.body };
    posts.push(post);
    return responses.shift()(post);
  });
  return { api, posts, reads };
}

async function mount(t, http) {
  window.location.hash = "/support";
  const host = document.body.appendChild(document.createElement("main"));
  const app = createRoot(host);
  t.after(() => { act(() => app.unmount()); host.remove(); });
  const render = (api = http.api) => act(async () => {
    app.render(api && createElement(CaseIntake, { api }));
  });
  const form = () => host.querySelector("form");
  const field = name => form().elements.namedItem(name);
  const submit = (times = 1) => act(async () => {
    for (let i = 0; i < times; i++) form().requestSubmit();
  });
  await render();
  host.querySelector("details").open = true;
  field("subject").value = " 合成案件 ";
  field("description").value = "合成摘要";
  return { host, render, field, submit };
}

test("same turn double submit and pending submit issue one command", async t => {
  const wait = Promise.withResolvers();
  const http = provider(() => wait.promise);
  const ui = await mount(t, http);
  await ui.submit(2);
  assert.equal(http.posts.length, 1);
  await ui.submit();
  assert.equal(http.posts.length, 1);
  await act(async () => wait.resolve(success()));
  assert.equal(window.location.hash, "#/support/" + id);
  await ui.submit();
  assert.equal(http.posts.length, 1);
});

test("committed POST loses response, explicit recovery preserves bytes and key", async t => {
  const committed = new Set();
  const http = provider(post => {
    committed.add(post.key);
    throw TypeError("lost response");
  }, post => {
    committed.add(post.key);
    return success(true);
  });
  const ui = await mount(t, http);
  await ui.submit();
  assert.equal(http.posts.length, 1);
  await ui.submit(2);
  assert.equal(committed.size, 1);
  assert.equal(http.posts.length, 2);
  assert.deepEqual(http.posts[1], http.posts[0]);
  assert.equal(http.posts[0].path, "/api/v1/service-cases");
  assert.match(http.posts[0].key, /^create_service_case:.+/);
  assert.deepEqual(JSON.parse(http.posts[0].body), {
    intake_channel: "web", customer_id: null, category: "billing", service_origin: null,
    subject: "合成案件", description: "合成摘要", priority: "normal",
  });
  assert.deepEqual(http.reads, []);
  assert.equal(window.location.hash, "#/support/" + id);
});

for (const status of [408, 503, "missing id"]) {
  test("unknown " + status + " freezes original even after rejected replay", async t => {
    const http = provider(() => status === "missing id" ? Response.json({}) : problem(status),
      () => problem(403), () => success(true));
    const ui = await mount(t, http);
    await ui.submit();
    assert.equal(window.location.hash, "#/support");
    assert.match(ui.host.querySelector('[role="alert"]').textContent, /未確認/);
    assert.ok(ui.field("subject").disabled);
    ui.field("subject").value = "修改";
    await ui.submit();
    assert.match(ui.host.querySelector('[role="alert"]').textContent, /重送遭拒/);
    await ui.submit();
    assert.equal(http.posts.length, 3);
    assert.deepEqual(http.posts.slice(1), [http.posts[0], http.posts[0]]);
    assert.equal(window.location.hash, "#/support/" + id);
    assert.deepEqual(http.reads, []);
  });
}

test("initial validation rejection allows correction with fresh key", async t => {
  const http = provider(() => problem(422), () => success());
  const ui = await mount(t, http);
  await ui.submit();
  assert.equal(ui.field("subject").value, " 合成案件 ");
  assert.equal(ui.field("subject").disabled, false);
  ui.field("subject").value = "已修正";
  await ui.submit();
  assert.equal(http.posts.length, 2);
  assert.notEqual(http.posts[0].key, http.posts[1].key);
  assert.equal(JSON.parse(http.posts[1].body).subject, "已修正");
  assert.equal(window.location.hash, "#/support/" + id);
});

for (const change of ["unmount", "replace"]) {
  for (const result of ["success", "failure"]) {
    test(change + " ignores late " + result, async t => {
      const wait = Promise.withResolvers();
      const http = provider(() => wait.promise);
      const ui = await mount(t, http);
      await ui.submit();
      const next = provider(() => success());
      await ui.render(change === "unmount" ? null : next.api);
      await act(async () => wait.resolve(result === "success" ? success() : problem(422)));
      assert.equal(window.location.hash, "#/support");
      assert.ok(!ui.host.querySelector('[role="alert"]'));
      if (change === "replace") {
        assert.equal(ui.field("subject").value, "");
        ui.field("subject").value = "新案件";
        ui.field("description").value = "新摘要";
        await ui.submit();
        assert.equal(next.posts.length, 1);
        assert.notEqual(next.posts[0].key, http.posts[0].key);
      }
    });
  }
}

test("queue remount restores consent evidence only for the original API without auto-replay", async t => {
  const http = provider(() => problem(503), () => success(true));
  const ui = await mount(t, http);
  const origin = ui.host.querySelector("select");
  await act(async () => {
    assert.equal(origin.querySelector('option[value="annual_review"]'), null);
    origin.value = "consented_event_followup";
    origin.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
  const fields = {
    customer: "00000000-0000-4000-8000-000000000002",
    consent: "00000000-0000-4000-8000-000000000003",
    activity: "00000000-0000-4000-8000-000000000005",
    source: "00000000-0000-4000-8000-000000000004",
    priority: "urgent", channel: "phone",
  };
  assert.ok(ui.field("activity").validity.valueMissing);
  assert.equal(ui.field("source").required, false);
  for (const [name, value] of Object.entries(fields)) ui.field(name).value = value;
  await ui.submit();
  await ui.render(null);
  await ui.render();
  assert.equal(http.posts.length, 1);
  assert.deepEqual(http.reads, []);
  assert.equal(ui.host.querySelector("select").value, "consented_event_followup");
  for (const [name, value] of Object.entries(fields)) {
    assert.equal(ui.field(name).value, value);
    assert.ok(ui.field(name).disabled);
  }
  assert.equal(ui.field("subject").value, "合成案件");
  assert.equal(ui.field("description").value, "合成摘要");
  const button = ui.host.querySelector("button");
  assert.equal(button.textContent, "重送原請求");
  ui.host.querySelector("details").open = true;
  await act(async () => button.click());
  assert.equal(http.posts.length, 2);
  assert.deepEqual(http.posts[1], http.posts[0]);
  const body = JSON.parse(http.posts[1].body);
  assert.equal(body.activity_id, fields.activity);
  assert.equal(body.contact_consent_id, fields.consent);
  assert.equal(body.original_content_asset_id, fields.source);
  assert.equal(body.customer_id, fields.customer);
  assert.equal(body.service_origin, "consented_event_followup");
  assert.equal(window.location.hash, "#/support/" + id);
  await ui.render(null);
  await ui.render();
  assert.equal(ui.field("subject").value, "");
  assert.equal(ui.field("subject").disabled, false);
});

test("attendance refusal keeps the activity editable and requests a fresh decision", async t => {
  const http = provider(() => Response.json({
    status: 409, code: "activity_attendance_unconfirmed", detail: "confirmed attendance is required",
    correlation_id: "trace", retryable: false,
  }, { status: 409 }), () => success());
  const ui = await mount(t, http);
  const origin = ui.host.querySelector("select");
  await act(async () => {
    origin.value = "consented_event_followup";
    origin.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
  ui.field("customer").value = "00000000-0000-4000-8000-000000000002";
  ui.field("consent").value = "00000000-0000-4000-8000-000000000003";
  ui.field("source").value = "00000000-0000-4000-8000-000000000004";
  await ui.submit();
  assert.equal(http.posts.length, 0);
  ui.field("activity").value = "00000000-0000-4000-8000-000000000005";
  await ui.submit();
  assert.match(ui.host.textContent, /確認出席後/);
  assert.equal(ui.field("activity").disabled, false);
  ui.field("activity").value = "00000000-0000-4000-8000-000000000006";
  await ui.submit();
  assert.notEqual(http.posts[0].key, http.posts[1].key);
  assert.equal(JSON.parse(http.posts[1].body).activity_id, ui.field("activity").value);
  assert.equal(window.location.hash, "#/support/" + id);
});

test("initial rate limit is an explicit refusal, with no automatic retry", async t => {
  const http = provider(() => problem(429), () => success());
  const ui = await mount(t, http);
  await ui.submit();
  assert.equal(http.posts.length, 1);
  assert.equal(ui.field("subject").disabled, false);
  assert.equal(ui.field("subject").value, " 合成案件 ");
  assert.match(ui.host.querySelector('[role="alert"]').textContent, /429.*稍後/);
  ui.field("subject").value = "更正主旨";
  await ui.submit();
  assert.notEqual(http.posts[1].key, http.posts[0].key);
  assert.equal(JSON.parse(http.posts[1].body).subject, "更正主旨");
});

for (const status of [201, 422, 503]) {
  for (const during of [true, false]) {
    test(`queue resolves ${status} ${during ? "while unmounted" : "after remount"}`, async t => {
      const wait = Promise.withResolvers();
      const http = provider(() => wait.promise, () => success(status === 503));
      const ui = await mount(t, http);
      await ui.submit();
      await ui.render(null);
      if (!during) {
        await ui.render();
        await ui.submit(2);
        assert.equal(http.posts.length, 1);
        const button = ui.host.querySelector("button");
        assert.ok(button.disabled);
        assert.equal(button.textContent, "受理中…");
        assert.ok(ui.field("subject").disabled);
        assert.equal(ui.host.querySelector('[role="alert"]'), null);
      }
      await act(async () => wait.resolve(status === 201 ? success() : problem(status)));
      if (during) await ui.render();
      assert.equal(window.location.hash, "#/support");
      assert.equal(http.posts.length, 1);
      assert.equal(ui.host.querySelector("button").disabled, false);
      assert.equal(ui.field("subject").disabled, status === 503);
      if (status === 503) {
        assert.match(ui.host.textContent, /尚未確認/);
        assert.equal(ui.field("subject").value, "合成案件");
        await ui.submit(2);
        assert.deepEqual(http.posts, [http.posts[0], http.posts[0]]);
      } else {
        assert.doesNotMatch(ui.host.textContent, /尚未確認|重送原請求/);
        if (status === 201) assert.equal(ui.field("subject").value, "");
        if (!during && status === 422) assert.equal(ui.field("subject").value, "合成案件");
        ui.field("subject").value = "下一次提交";
        ui.field("description").value = "合成摘要";
        await ui.submit();
        assert.equal(http.posts.length, 2);
        assert.notEqual(http.posts[1].key, http.posts[0].key);
      }
      assert.equal(window.location.hash, "#/support/" + id);
    });
  }
}
