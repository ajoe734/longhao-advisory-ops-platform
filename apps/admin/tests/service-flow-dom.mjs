// Runs serviceFlow() from tests/e2e/ux5_uat/service.mjs against the mounted App without a browser or a listener.
// The parent (tests/e2e/ux5_uat/test_service.py) answers each request line from the real composed API.
// This proves the script, labels and commands. Layout, focus and images still need the hosted browser.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { observe, saveElsewhere, serviceFlow } from "../../../tests/e2e/ux5_uat/service.mjs";

const admin = new URL("../", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), configFile: false, logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "App" } },
});
const code = bundle.output.find(item => item.type === "chunk").code;

const waiting = new Map();
let sequence = 0;
const lines = createInterface({ input: process.stdin });
lines.on("line", line => {
  const { id, ...reply } = JSON.parse(line);
  waiting.get(id)(reply);
  waiting.delete(id);
});
const say = value => process.stdout.write(JSON.stringify(value) + "\n");
function ask(request) {
  return new Promise(resolve => {
    waiting.set(++sequence, resolve);
    say({ id: sequence, ...request });
  });
}

const trace = { width: 1440, height: 900, started: new Date().toISOString(), shots: [], faults: [], confirms: 0, external_requests: 0 };
let window, armed;

async function until(find, what) {
  for (let i = 0; i < 1500; i++) {
    const found = find();
    if (found) return found;
    await delay(20);
  }
  assert.fail(`missing ${what} on ${trace.stage}: ${window.document.querySelector(".screen")?.textContent.slice(0, 1500)}`);
}
const all = selector => [...window.document.querySelectorAll(selector)];
const live = node => !node.matches(":disabled");

const ui = {
  async open(stage, actor, path) {
    trace.stage = stage + path;
    window?.close();
    const host = `${stage}.localhost`;
    ({ window } = new JSDOM('<div id="root"></div>', { url: `http://${host}/admin/?as=${actor}#${path}`, runScripts: "outside-only", pretendToBeVisual: true }));
    const page = window;
    Object.assign(page, { Headers, Request, Response, TextEncoder });
    Object.defineProperty(page, "crypto", { value: crypto });
    page.confirm = () => { trace.confirms++; return true; };
    page.fetch = async (input, init = {}) => {
      const target = new URL(input, page.location.href);
      const request = { host, method: init.method ?? "GET", path: target.pathname + target.search,
        headers: Object.fromEntries(new Headers(init.headers)), body: init.body ?? null };
      const fault = armed && request.path.endsWith(armed.suffix) ? armed : null;
      if (fault) {
        armed = null;
        trace.faults.push([fault.fate, request.method, fault.suffix]);
        if (fault.fate === "dropped") throw new TypeError("Failed to fetch");
      }
      const reply = await ask(request);
      if (fault) throw new TypeError("Failed to fetch");
      return new Response(reply.body, { status: reply.status, headers: reply.headers });
    };
    page.eval(code);
    await ui.see(".screen");
    return page.eval('fetch("/internal/service-flow").then(r => r.json())');
  },
  async click(scope, name) {
    const node = await until(() => name
      ? all(scope).flatMap(root => [...root.querySelectorAll("button")]).find(b => b.textContent.trim() === name && live(b))
      : all(scope).find(live), `${scope} ${name ?? ""}`);
    node.click();
    await delay(0);
  },
  async fill(selector, value) {
    const node = await until(() => all(selector).find(live), selector);
    if (node.tagName === "SELECT") assert.ok([...node.options].some(o => o.value === value && !o.disabled), `${selector} has no ${value}`);
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(node), "value").set.call(node, value);
    node.dispatchEvent(new window.Event(node.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
    await delay(0);
  },
  see: (scope, text = "") => until(() => all(scope).find(node => node.textContent.includes(text)), `${scope} ${text}`),
  async fault(fate, suffix) { armed = { fate, suffix }; },
  async elsewhere(...args) { assert.equal(await window.eval(`(${saveElsewhere})`)(args), 200); },
  async shot(name, target) {
    trace.stage = name;
    await ui.see(target);
    trace.shots.push({ name, ...window.eval(`(${observe})()`) });
  },
};

await serviceFlow(ui);
assert.ok(!armed);
delete trace.stage;
Object.assign(trace, { finished: new Date().toISOString(), result: "PASS" });
window.close();
lines.close();
say({ trace });
