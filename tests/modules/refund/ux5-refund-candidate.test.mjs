// Isolated, listener-free S16 screen checks. DOM assertions do not certify browser layout.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync, spawnSync } from "node:child_process";
import { readFileSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../../", import.meta.url));
const tmp = mkdtempSync(join(tmpdir(), "refund-screen-"));
after(() => rmSync(tmp, {recursive: true, force: true}));
const admin = join(tmp, "apps/admin");
const require = createRequire(join(root, "apps/admin/package.json"));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
// Python verifies the full tree. Here we build only the actual admin subtree.
const base = "423b9079a68d6175e3a73fc34d47acb5d93732ae";
const patch = join(root, "database/proposals/ux-v5/refund/refund-lifecycle.patch");
const bytes = readFileSync(patch);
assert.equal(createHash("sha256").update(bytes).digest("hex"),
  "5ec5e3269009bf1fb2d5023bca74ad5f26589151e5865c0a51ca4587a120b61c", "refund proposal integrity");
// Only the temporary repository receives objects, FETCH_HEAD and shallow metadata.
const env = {...process.env, GIT_TERMINAL_PROMPT: "0", GIT_NO_REPLACE_OBJECTS: "1"};
for (const key of ["GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
  "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_SHALLOW_FILE"]) {
  delete env[key];
}
const git = (...args) => execFileSync("git", args, {cwd: tmp, env, encoding: "utf8"}).trim();
git("init", "--quiet");
const local = spawnSync("git", ["-C", root, "cat-file", "-e", base + "^{commit}"], {env});
try {
  const source = local.status === 0 ? root : git("-C", root, "remote", "get-url", "origin");
  // Keep the origin URL out of command-line diagnostics.
  execFileSync("git", ["fetch", "--quiet", "--no-tags", "--depth=1", "baseline", base], {
    cwd: tmp, timeout: 90000,
    env: {...env, GIT_CONFIG_COUNT: "1", GIT_CONFIG_KEY_0: "remote.baseline.url", GIT_CONFIG_VALUE_0: source},
  });
} catch (cause) {
  throw new Error("cannot fetch pinned refund baseline " + base, {cause});
}
assert.equal(git("rev-parse", "FETCH_HEAD^{commit}"), base);
assert.equal(git("rev-parse", base + "^{tree}"), "1461d856180e6071b4fe34615fdc1ccf76a953fe");
execFileSync("tar", ["-x", "-C", tmp], {
  input: execFileSync("git", ["archive", base, "apps/admin"], {cwd: tmp, env, maxBuffer: 64 << 20}),
});
execFileSync("git", ["apply", "--include=apps/admin/**", "--whitespace=error"], {cwd: tmp, env, input: bytes});
const files = [...bytes.toString().matchAll(/^index \w+\.\.(\w+) \d+\n--- a\/apps\/admin\/.+\n\+\+\+ b\/(.+)$/gm)];
assert.equal(files.length, 7);
for (const [, hash, file] of files) {
  assert.equal(git("hash-object", "--no-filters", file), hash, file);
}
assert.doesNotMatch(readFileSync(join(admin, "src/screens/operations.tsx"), "utf8"), /\bRefundScreen\b/);
symlinkSync(join(root, "apps/admin/node_modules"), join(admin, "node_modules"), "dir");
writeFileSync(join(admin, "probe.tsx"), `
  import { createRoot } from "react-dom/client";
  import { FinanceRefundScreen } from "./src/screens/finance";
  const root = createRoot(document.getElementById("root")!);
  window.show = props => root.render(<FinanceRefundScreen key={props.path} {...props}/>);
`);
const [bundle] = await build({
  root: admin, logLevel: "error", define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: {entry: "probe.tsx", formats: ["iife"], name: "RefundScreen"} },
});
const script = bundle.output.find(chunk => chunk.isEntry).code;
const id = "00000000-0000-4000-8000-000000000021";
const money = {amount:"100", currency:"TWD"};
const source = {payment_id:id, settlements:[], recognitions:[], original_payment:money,
  invoice:{id, customer_id:id, contract_id:id, total_amount:money, lines:[{invoice_line_id:id}]}};
const draft = {id, original_payment_id:id, version:3, requested_amount:money, allocations:[],
  state:"approval_pending", allowed_actions:["approve_refund"]};

function screen(t, role, respond, detail = false) {
  const {window} = new JSDOM('<main id="root"></main>', {
    url:"https://example.invalid/admin/", runScripts:"outside-only", pretendToBeVisual:true,
  });
  t.after(() => window.close());
  Object.defineProperties(window, {innerWidth:{value:1440}, innerHeight:{value:900}});
  window.Headers = Headers;
  const prompts = [];
  window.confirm = message => { prompts.push(message); return true; };
  window.eval(script);
  const calls = [];
  const fetcher = async (url, init) => {
    const call = {url, method:init.method, headers:init.headers, body:init.body && JSON.parse(init.body)};
    calls.push(call);
    return Response.json(respond(call), {headers:{ETag:'"3"', "X-Refund-Intent-Scope":"a".repeat(64)}});
  };
  const path = "/finance/refunds";
  window.show({fetcher, identity:{roles:[role]}, path:detail ? path+"/"+id : path, template:path+"/:id"});
  const doc = window.document;
  const find = selector => doc.querySelector(selector);
  const button = label => [...doc.querySelectorAll("button")].find(b => b.textContent === label);
  async function until(condition) {
    for (let n=0; n<300; n++) {
      if (condition()) return;
      await delay(10);
    }
    assert.fail(doc.body.textContent);
  }
  function fill(input, value) {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
    input.dispatchEvent(new window.Event("input", {bubbles:true}));
  }
  return {calls, prompts, find, button, until, fill, doc};
}

test("S16.1 maker selects a receipt, checker cannot start a draft", async t => {
  const respond = c => c.url.endsWith("/trace") ? source : {items:[]};
  const maker = screen(t, "finance_operator", respond);
  await maker.until(() => maker.find(".lookup input[name=id]"));
  maker.fill(maker.find(".lookup input[name=id]"), id);
  maker.button("查詢").click();
  await maker.until(() => maker.button("試算"));
  assert.match(maker.doc.body.textContent, /替代受款未開放/);
  const checker = screen(t, "finance_checker", respond);
  await checker.until(() => checker.button("重查拒付"));
  assert.equal(checker.find(".lookup input[name=id]"), null);
});

test("S16.2 displayed version and evidence are submitted once, unknown is read-only", async t => {
  let state = draft;
  const ui = screen(t, "finance_checker", c => {
    if (c.method === "POST") state = {...draft, state:"reconciliation_required", allowed_actions:[]};
    return {refund:state, source, approval_evidence_asset_ids:[]};
  }, true);
  await ui.until(() => ui.button("送出覆核決定"));
  assert.equal(ui.doc.forms.length, 1);
  assert.equal(ui.doc.querySelectorAll("input[name=evidence]").length, 1);
  ui.fill(ui.find("form input"), "checked");
  assert.ok(ui.button("送出覆核決定").disabled);
  ui.fill(ui.find("input[name=evidence]"), id);
  ui.button("送出覆核決定").click();
  ui.button("拒絕")?.click();
  await ui.until(() => ui.doc.body.textContent.includes("外部結果未知"));
  ui.button("重查進度").click();
  await ui.until(() => ui.calls.length >= 4);
  assert.equal(ui.button("送出覆核決定"), undefined);
  const posts = ui.calls.filter(c => c.method === "POST");
  assert.equal(posts.length, 1);
  assert.equal(ui.prompts.length, 1);
  assert.equal(posts[0].url, "/api/v1/finance/refunds/"+id+"/approval");
  assert.equal(posts[0].headers.get("If-Match"), '"3"');
  assert.ok(posts[0].headers.get("Idempotency-Key"));
  assert.deepEqual(posts[0].body, {decision:"approve", reason_code:"checked", evidence_asset_ids:[id]});
});

for (const [label, decision, consequence] of [
  ["退回重算", "request_changes", "退回製作人重算"],
  ["拒絕", "reject", "拒絕本次退款申請"],
]) {
  test("S16.2 " + decision + " confirms the selected consequence", async t => {
    const ui = screen(t, "finance_checker", () => ({refund:draft, source, approval_evidence_asset_ids:[]}), true);
    await ui.until(() => ui.button(label));
    ui.fill(ui.find("input[name=reason]"), "review");
    ui.fill(ui.find("input[name=evidence]"), id);
    ui.button(label).click();
    await ui.until(() => ui.calls.some(c => c.method === "POST"));
    assert.ok(ui.prompts[0].includes(consequence));
    assert.deepEqual(ui.calls.find(c => c.method === "POST").body,
      {decision, reason_code:"review", evidence_asset_ids:[id]});
  });
}

test("S16.3 reply is bound to notice and version, restricted users have no reply action", async t => {
  const row = {payment_id:id, notice_id:id, version:3, state:"open", notice_evidence_id:id,
    requires_matching:true, reply_due_at:"2026-12-30T12:00:00Z",
    supplements:[{notice_id:"extra", notice_evidence_id:"proof-extra"}],
    refund_receipts:[{refund_id:"refund-1", provider_refund_ref:"receipt-1"}]};
  for (const can_reply of [false,true]) {
    const ui = screen(t, can_reply ? "finance_checker" : "finance_operator", c =>
      ({items:c.url.endsWith("/disputes") ? [{...row,can_reply}] : []}));
    await ui.until(() => ui.doc.body.textContent.includes("通知證據"));
    for (const text of ["拒付資料與原付款不符", row.reply_due_at, "proof-extra", "refund-1", "receipt-1"]) {
      assert.ok(ui.doc.body.textContent.includes(text), text);
    }
    if (!can_reply) {
      assert.equal(ui.button("記錄拒付回覆"), undefined);
      continue;
    }
    ui.fill(ui.find("input[name=asset]"), "proof-for-dispute-1");
    row.version++;
    row.notice_evidence_id = "updated-proof";
    ui.button("重查拒付").click();
    await ui.until(() => ui.doc.body.textContent.includes("updated-proof"));
    assert.equal(ui.find("input[name=asset]").value, "");
    ui.fill(ui.find("input[name=asset]"), id);
    ui.button("記錄拒付回覆").click();
    await ui.until(() => ui.calls.some(c => c.method === "POST"));
    const post = ui.calls.find(c => c.method === "POST");
    assert.equal(post.url, "/api/v1/finance/disputes/"+id);
    assert.equal(post.headers.get("If-Match"), '"4"');
    assert.deepEqual(post.body, {action:"reply", notice_id:id, evidence_asset_ids:[id]});
  }
});
