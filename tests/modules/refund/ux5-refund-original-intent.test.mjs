// Built admin App -> stdio -> real M14 FastAPI router. No listener or external provider.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash, webcrypto } from "node:crypto";
import { once } from "node:events";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import { test } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const root = new URL("../../../", import.meta.url);
const admin = new URL("apps/admin/", root);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(row => row.isEntry).code;
const bridge = String.raw`
import json, sys
from tests.modules.refund.test_refund_intent import finance_client, paid_draft
with finance_client(full=True) as (demo, repo, provider, runtime):
    drafts = [paid_draft(demo) for _ in range(5)]
    before = repo.snapshot()
    outbox = runtime.store.outbox()
    print(json.dumps(drafts))
    for line in sys.stdin:
        request = json.loads(line)
        if request.get("competing"):
            draft = drafts[request["index"]]
            demo.call("finance-operator", "POST", "/finance/refunds", {
                **draft, "customer_request_evidence_id": demo.asset("distinct request").asset_id,
            }, expect=(201,))
            print("{}")
            continue
        result = demo.client.request(**request)
        state = repo.snapshot()
        assert state.journals == before.journals and state.outbox == before.outbox and runtime.store.outbox() == outbox
        assert not provider.submit_calls
        assert all(row.status == "approval_pending" and row.provider_idempotency_key is None for row in state.refunds.values())
        successes = [a.aggregate_id for a in state.audit_events if a.action == "m14.request_refund" and a.outcome == "success"]
        assert sorted(successes) == sorted(row.id for row in state.refunds.values())
        print(json.dumps(dict(body=result.json(), status=result.status_code, headers=dict(result.headers),
                              applications=[row.original_payment_id for row in state.refunds.values()])))
`;

const refunds = "/api/v1/finance/refunds";
const submitLabel = "送交獨立覆核";
const retryLabel = "依原試算恢復送核";
const sha256 = raw => createHash("sha256").update(raw).digest("hex");

test("UX5-REFUND-W01/W03 original submission recovery", async t => {
  const child = spawn("python3", ["-B", "-u", "-c", bridge], {
    cwd: root, stdio: ["pipe", "pipe", "inherit"], env: { ...process.env, PYTHONPATH: ".:apps/api/src" },
  });
  const closed = once(child, "close");
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let window, failure, fault, release, held;
  const posts = [], queries = [], impacts = [], previews = [];
  t.after(async () => {
    release?.();
    window?.close();
    child.stdin.end();
    assert.equal((await closed)[0], 0);
    if (failure) throw failure;
  });

  async function exchange(request) {
    if (request) child.stdin.write(JSON.stringify(request) + "\n");
    const line = await lines.next();
    assert.ok(!line.done, "synthetic runtime closed");
    return JSON.parse(line.value);
  }
  const drafts = await exchange();
  const find = selector => window.document.querySelector(selector);
  const button = label => [...window.document.querySelectorAll("main button")].find(b => b.textContent === label);
  const pending = () => Object.entries(window.localStorage).filter(([k]) => k.startsWith("longhao.refund.v1."));
  async function until(check) {
    for (let i = 0; i < 750; i++) {
      if (failure) throw failure;
      if (check()) return;
      await delay(10);
    }
    assert.fail("Timed out waiting for " + check);
  }
  function fill(field, value) {
    assert.ok(field && !field.matches(":disabled"));
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, value);
    field.dispatchEvent(new window.Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  }
  function click(label) {
    const control = button(label);
    assert.ok(control && !control.matches(":disabled"), label);
    control.click();
  }

  async function fetcher(url, { method = "GET", headers, body } = {}) {
    let drop = false;
    try {
      const sent = Object.fromEntries(new Headers(headers));
      const submit = method === "POST" && url === refunds;
      const lookup = url.endsWith("/refund-intent");
      assert.ok((method === "GET" && (url === "/internal/platform/dev-identities" || url === "/health/ready" ||
        url.startsWith("/api/v1/finance/"))) || submit || (method === "POST" && url === refunds + "/preview"));
      if (submit) {
        const key = sent["idempotency-key"];
        const pointer = pending().map(([, raw]) => JSON.parse(raw)).find(row => row.key === key);
        assert.equal(pointer?.sha256, sha256(body), "pointer must exist before sending the exact body");
        assert.equal(pointer.preview, JSON.parse(body).preview_sha256);
        assert.equal(sent["x-refund-intent-sha256"], pointer.sha256);
        posts.push({ key, body });
        if (fault === "before") { fault = null; drop = true; }
      }
      if (lookup) {
        assert.equal(method, "GET");
        assert.equal(body, undefined);
        assert.equal(sent["x-refund-intent-key"], posts.at(-1).key);
        assert.equal(sent["x-refund-intent-sha256"], sha256(posts.at(-1).body));
        if (fault === "missing") sent["x-refund-intent-key"] = "unknown-key";
      }
      if (!drop) {
        const result = await exchange({ url, method, headers: sent, content: body });
        if (submit) {
          Object.assign(posts.at(-1), { id: result.body.id, status: result.status });
          if (fault === "hold") {
            held = true;
            await new Promise(resolve => { release = resolve; });
          }
          if (fault === "after") { fault = null; drop = true; }
        } else if (lookup) {
          queries.push(result);
          if (fault === "corrupt") result.body.body += " ";
        } else if (url.endsWith("/impact")) impacts.push(result);
        else if (url.endsWith("/preview")) previews.push(result);
        if (!drop) return Response.json(result.body, { status: result.status, headers: result.headers });
      }
    } catch (error) {
      failure = error;
      throw error;
    }
    throw new window.TypeError("synthetic delivery interrupted");
  }

  async function mount() {
    const old = window;
    ({ window } = new JSDOM('<div id="root"></div>', {
      url: "https://example.invalid/admin/?as=finance-operator#/finance/refunds",
      runScripts: "outside-only", pretendToBeVisual: true,
    }));
    if (old) {
      for (const [k, v] of Object.entries(old.localStorage)) window.localStorage.setItem(k, v);
      old.close();
    }
    window.fetch = fetcher;
    Object.defineProperty(window.crypto, "subtle", { value: webcrypto.subtle });
    window.TextEncoder = TextEncoder;
    window.eval(script);
    await until(() => find("main .lookup input[name=id]"));
  }
  async function load(draft) {
    const field = find("main .lookup input[name=id]");
    fill(field, draft.original_payment_id);
    field.form.querySelector("button").click();
  }
  async function edit(draft) {
    await mount();
    await load(draft);
    await until(() => find("main input[name=reason]:enabled"));
    fill(find("main input[name=reason]"), draft.reason_code);
    fill(find("main input[name=policy]"), draft.calculation_policy_version);
    fill(find("main input[name=evidence]"), draft.customer_request_evidence_id);
    fill(find("main fieldset fieldset select"), draft.allocations[0].invoice_line_ref);
    fill(find("main fieldset fieldset input"), "100");
    click("試算");
    await until(() => button(submitLabel));
  }
  async function detail(draft, post) {
    await until(() => impacts.at(-1)?.body.refund.id === post.id && find(".screen").textContent.includes("待獨立覆核"));
    const { body, applications } = impacts.at(-1);
    assert.equal(window.location.hash, "#/finance/refunds/" + post.id);
    assert.equal(body.refund.original_payment_id, draft.original_payment_id);
    assert.equal(body.customer_request_evidence_id, draft.customer_request_evidence_id);
    assert.equal(body.journal, null);
    assert.equal(applications.filter(id => id === draft.original_payment_id).length, 1);
    assert.deepEqual(pending(), []);
  }

  await t.test("lost 201, lookup miss, then original receipt after full remount", async () => {
    const draft = drafts[0];
    await edit(draft);
    fault = "after";
    click(submitLabel);
    await until(() => find('[data-state="unknown"]'));
    assert.equal(posts[0].status, 201);
    assert.equal(pending().length, 1);
    for (const privateValue of [draft.reason_code, draft.customer_request_evidence_id, draft.original_payment_id]) {
      assert.ok(!JSON.stringify(pending()).includes(privateValue));
    }
    for (const field of window.document.querySelectorAll("main fieldset input, main fieldset select")) {
      assert.ok(field.matches(":disabled"));
    }
    button("試算").click();
    assert.ok(!button(submitLabel));
    fault = "missing";
    click("查詢原筆");
    await until(() => queries.length && find('[data-state="unknown"]'));
    assert.equal(queries[0].status, 404);
    assert.ok(!button(retryLabel) && !button(submitLabel));
    fault = null;
    await mount();
    await load(draft);
    await detail(draft, posts[0]);
    assert.equal(queries.at(-1).body.status, "accepted");
    assert.equal(queries.at(-1).body.refund.id, posts[0].id);
    assert.equal(posts.length, 1);
    assert.equal(previews.length, 1);
  });

  await t.test("unconsumed server reservation permits only manual exact recovery", async () => {
    const draft = drafts[1];
    await edit(draft);
    fault = "before";
    click(submitLabel);
    await until(() => find('[data-state="unknown"]'));
    fault = "corrupt";
    const count = queries.length;
    click("查詢原筆");
    await until(() => queries.length > count && find('[data-state="unknown"]'));
    assert.ok(!button(retryLabel), "a change to the exact recovered bytes must prevent replay");
    fault = null;
    await mount();
    await load(draft);
    await until(() => button(retryLabel));
    const original = find('[aria-label="原送核試算"]').textContent;
    for (const text of [draft.reason_code, draft.customer_request_evidence_id, draft.calculation_policy_version,
      "100 TWD", draft.allocations[0].invoice_line_ref]) assert.ok(original.includes(text));
    assert.equal(queries.at(-1).body.status, "retry_allowed");
    assert.equal(posts.length, 2);
    assert.ok(!button(submitLabel));
    click(retryLabel);
    await until(() => posts[2]?.id);
    assert.equal(posts[1].key, posts[2].key);
    assert.equal(posts[1].body, posts[2].body);
    await detail(draft, posts[2]);
  });

  await t.test("late response cannot redirect another maker, original recovers on payment reload", async () => {
    const draft = drafts[2];
    await edit(draft);
    fault = "hold";
    click(submitLabel);
    await until(() => held && find('[data-state="pending"]'));
    const count = queries.length;
    fill(find(".identity select"), "other-maker");
    await until(() => !find("main input[name=reason]"));
    release();
    fault = null;
    await load(draft);
    await until(() => find("main input[name=reason]:enabled"));
    assert.equal(find("main input[name=reason]").value, "");
    assert.equal(window.location.hash, "#/finance/refunds");
    assert.equal(queries.length, count);
    assert.equal(pending().length, 1);
    fill(find(".identity select"), "finance-operator");
    await until(() => !find("main input[name=reason]"));
    await load(draft);
    await detail(draft, posts[3]);
    assert.equal(posts.length, 4);
  });

  await t.test("stale preview returns without accepting a second application or silently resubmitting", async () => {
    const draft = drafts[3];
    await edit(draft);
    await exchange({ competing: true, index: 3 });
    click(submitLabel);
    await until(() => find('[data-state="returned"]'));
    assert.equal(posts[4].status, 409);
    assert.equal(queries.at(-1).body.code, "refund_preview_stale");
    assert.equal(queries.at(-1).applications.filter(id => id === draft.original_payment_id).length, 1);
    assert.equal(find("main input[name=reason]").value, draft.reason_code);
    assert.ok(!button(submitLabel));
    assert.deepEqual(pending(), []);
    click("試算");
    await until(() => button(submitLabel));
    assert.equal(previews.at(-1).body.available_payment_amount.amount, "950");
    assert.equal(posts.length, 5);
  });

  await t.test("storage failure blocks the first POST", async () => {
    await edit(drafts[4]);
    window.Storage.prototype.setItem = () => { throw new Error("storage unavailable"); };
    click(submitLabel);
    await until(() => find("main [role=alert]")?.textContent.includes("無法安全保存"));
    assert.ok(!button(submitLabel));
    assert.equal(posts.length, 5);
  });
});
