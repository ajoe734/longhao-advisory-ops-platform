// Mount the shipped App and routes. Only the DOM and HTTP transport are synthetic.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../../apps/admin/", import.meta.url));
const require = createRequire(join(root, "package.json"));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<div id='root'></div>", { url: "https://admin.invalid/" });
Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const outDir = await mkdtemp(join(root, "node_modules/.identity-readiness-"));
after(async () => {
  window.close();
  await rm(outDir, { recursive: true, force: true });
});
await require("vite").build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: { entry: "src/App.tsx", formats: ["cjs"], fileName: () => "app.cjs" },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] },
  },
});
const { App } = require(join(outDir, "app.cjs"));

async function mount(t, route) {
  window.localStorage.clear();
  window.history.replaceState(null, "", "/admin/?as=service-agent#" + route);
  const app = createRoot(document.querySelector("#root"));
  t.after(() => act(async () => app.unmount()));
  const reads = [];
  const requests = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    if (url === "/health/ready") {
      return Response.json({ status: "ready", modules: [{ module_id: "M08", status: "loaded" }] });
    }
    if (url === "/internal/platform/dev-identities") {
      const pending = Promise.withResolvers();
      requests.push(pending);
      return pending.promise;
    }
    reads.push([url, new Headers(init.headers).get("Authorization")]);
    return Response.json({ items: [], next_cursor: null });
  });
  await act(async () => app.render(createElement(App)));
  assert.match(document.body.textContent, /14\/14 模組已載入/);
  assert.equal(requests.length, 1);
  assert.deepEqual(reads, []);
  assert.match(document.querySelector("main .screen [data-state=loading]")?.textContent ?? "", /工作身分/);
  return { reads, requests };
}

function persona(key, role, id) {
  return {
    key, label: key, group: "測試", roles: [role], actor_type: "human",
    actor_id: "00000000-0000-4000-8000-00000000000" + id,
    authorization: "Bearer synthetic-" + key,
  };
}
const service = persona("service-agent", "service_agent", 1);
const sales = persona("sales", "sales", 2);
const admin = persona("platform-admin", "platform_admin", 3);

for (const [route, endpoint] of [
  ["/publications/synthetic-id", "/api/v1/publications?limit=50"],
  ["/work", "/api/v1/work-items"],
]) {
  async function resolveAndSwitch({ reads, requests }) {
    await act(async () => {
      requests.at(-1).resolve(Response.json({ items: [admin, service, sales] }));
    });
    assert.deepEqual(reads, [[endpoint, service.authorization]]);
    const select = document.querySelector(".identity select");
    assert.equal(select.value, service.key);
    await act(async () => {
      select.value = sales.key;
      select.dispatchEvent(new window.Event("change", { bubbles: true }));
    });
    assert.deepEqual(reads, [[endpoint, service.authorization], [endpoint, sales.authorization]]);
  }

  test(route + " waits for identity after readiness", async t => {
    await resolveAndSwitch(await mount(t, route));
  });

  for (const [name, response] of [
    ["failed", () => new Response(null, { status: 503 })],
    ["unavailable", () => new Response(null, { status: 404 })],
    ["empty", () => Response.json({ items: [] })],
    ["invalid authorization", () => Response.json({ items: [{ ...service, authorization: " " }, admin] })],
  ]) {
    test(route + " retries after " + name, async t => {
      const state = await mount(t, route);
      await act(async () => { state.requests[0].resolve(response()); });
      assert.deepEqual(state.reads, []);
      const panel = document.querySelector("main .screen [data-state=failed]");
      assert.match(panel?.textContent ?? "", /IDENTITY_UNAVAILABLE/);
      await act(async () => panel.querySelector("button").click());
      assert.equal(state.requests.length, 2);
      assert.match(document.querySelector("main .screen [data-state=loading]").textContent, /工作身分/);
      assert.deepEqual(state.reads, []);
      await resolveAndSwitch(state);
    });
  }
}
