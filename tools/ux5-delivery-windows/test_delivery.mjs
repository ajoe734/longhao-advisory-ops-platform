import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { crc32, deflateSync } from "node:zlib";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { BANNER, DELIVERY, PUBLICATION, brief, capture, fixture, names, refs, sample, server, specs, statusOf, validate } from "./delivery.mjs";

const PIN = "b922c77ee17be4fad2eca39dbaf1cd60c9a6e480";
const here = fileURLToPath(new URL(".", import.meta.url)), product = join(here, "../../../product");
const pinned = path => execFileSync("git", ["show", PIN + ":" + path],
  { cwd: existsSync(join(product, ".git")) ? product : here, encoding: "utf8", maxBuffer: 1e8 });
const KEY = "reconcile_delivery:0a1b2c3d-0000-4000-8000-000000000001";

test("the originals carry every required field of the pinned types", () => {
  for (const [file, type, fields] of [["publication", "Publication", PUBLICATION], ["legendflow_delivery", "Delivery", DELIVERY]]) {
    const body = pinned(`apps/admin/src/features/${file}/types.ts`).split(`export interface ${type} {\n`)[1].split("\n}")[0];
    const required = [...body.matchAll(/^ {2}(\w+):/gm)].map(m => m[1]);
    assert.deepEqual(fields.toSorted(), required.sort());
  }
  for (const name of names) {
    const data = fixture(name), read = path => server(name, data)({ phase: "formal", method: "GET", path })[1].items ?? [];
    for (const row of read("/api/v1/publications?limit=50")) for (const key of PUBLICATION) assert.notEqual(row[key], undefined, key);
    for (const row of read("/api/v1/deliveries?limit=50")) for (const key of DELIVERY) assert.notEqual(row[key], undefined, key);
  }
});

test("reads and actions follow the role matrix of the pinned product", () => {
  const matrix = Object.fromEntries(pinned("config/rbac-matrix.csv").split("\n").map(line => line.split(","))
    .map(([, operation, , , roles]) => [operation, roles?.split("|") ?? []]));
  for (const name of names) {
    const { roles } = specs[name], data = fixture(name), answer = server(name, data);
    const may = operation => roles.some(role => matrix[operation].includes(role));
    const [status, page] = answer({ method: "GET", path: "/api/v1/publications?limit=50" });
    assert.equal(status, may("list_publications") ? 200 : 403, name);
    for (const row of page.items ?? []) assert.equal(row.allowed_actions.includes("link_publication_correction"),
      row.state === "published" && may("link_publication_correction"));
    const [listed, deliveries] = answer({ method: "GET", path: "/api/v1/deliveries?limit=50" });
    assert.equal(listed, may("list_deliveries") ? 200 : 403, name);
    for (const row of deliveries.items ?? []) assert.equal(row.allowed_actions.includes("reconcile_delivery"),
      ["unknown", "failed"].includes(row.state) && may("reconcile_delivery"));
  }
});

test("only the original unknown delivery can be queried, with its version, and nothing is sent again", () => {
  for (const name of names) {
    const data = fixture(name), [row] = data.deliveries;
    const post = (path, match = '"4"') => server(name, data)({ method: "POST", path, match })[0];
    for (const path of ["/api/v1/dead-letters/x/redrive", "/api/v1/publications", "/api/v1/deliveries/y/reconciliation"])
      assert.equal(post(path), 403);
    if (!row) continue;
    assert.equal(post(`/api/v1/deliveries/${row.id}/reconciliation`), 202);
    assert.equal(post(`/api/v1/deliveries/${row.id}/reconciliation`, '"3"'), 412);
  }
  for (const [name, version] of [["S08.1-部分未知", 5], ["S08.1-部分未知-舊版重讀", 4]]) {
    const data = fixture(name), answer = server(name, data), id = data.deliveries[0].id;
    const listed = () => answer({ method: "GET", path: "/api/v1/deliveries?limit=50" })[1].items.find(r => r.id === id).version;
    assert.equal(listed(), 4);
    const [, reply] = answer({ method: "POST", path: `/api/v1/deliveries/${id}/reconciliation`, match: '"4"' });
    assert.deepEqual([reply.version, reply.state, reply.attempt_count, listed()], [5, "unknown", 2, version]);
  }
});

test("the formal list never offers the link check, and notices name their originals", () => {
  const link = fixture("S08.2-舊連結權益不足"), answer = server("S08.2-舊連結權益不足", link);
  const list = phase => answer({ phase, method: "GET", path: "/api/v1/deliveries?limit=50" })[1].items;
  assert.ok(list("formal").every(row => !("link_check_available" in row) && !("report_version_id" in row)));
  assert.ok(list("synthetic").every(row => row.link_check_available && row.report_version_id));
  const { deliveries: [failed, arrived, first, second] } = fixture("S08.2-通知部分失敗");
  assert.deepEqual([failed.replaces_delivery_id, arrived.replaces_delivery_id], [first.id, second.id]);
  assert.deepEqual([failed.customer_id, arrived.customer_id], [first.customer_id, second.customer_id]);
  assert.deepEqual([failed.receipts.length, arrived.receipts.length, first.receipts.length], [0, 1, 1]);
  assert.notEqual(arrived.receipts[0].id, second.receipts[0].id);
});

function png(index) {
  const uint = n => Buffer.alloc(4).fill(0).map((_, i) => n >>> (24 - 8 * i));
  function chunk(name, bytes) {
    const data = Buffer.concat([Buffer.from(name), bytes]);
    return Buffer.concat([uint(bytes.length), data, uint(crc32(data))]);
  }
  const data = Buffer.alloc(900 * (1 + 1440 * 3));
  data.writeUInt32BE(index + 1, 1);
  return Buffer.concat([Buffer.from("89504e470d0a1a0a", "hex"),
    chunk("IHDR", Buffer.concat([uint(1440), uint(900), Buffer.from([8, 2, 0, 0, 0])])),
    chunk("IDAT", deflateSync(data)), chunk("IEND", Buffer.alloc(0))]);
}

// test_receipt.py asks for one round of its own identity in its own directory.
const given = JSON.parse(process.env.ROUND ?? "null");
const identity = given?.identity ?? { lane: "chrome", run: "7", attempt: "1" }, version = "139.0.12.0";
const digest = bytes => createHash("sha256").update(bytes).digest("hex");

/**
 * A page of two views for the real collector: the list on top, the detail of the opened delivery below
 * the fold. Each click opens the next phase. A picture depends on nothing but the text in view.
 */
function browserOf(name, { blank = false, flicker = false, controls: wrong } = {}) {
  const { phases, roles } = specs[name], order = Object.keys(phases), wide = "合成測試（" + roles.join(", ") + "）";
  return { version: () => version, async newPage() {
    let handle, seen, clicks = phases[order[0]].act ? -1 : 0, lowered = false, key;
    const list = () => phases[order[0]].phrases(seen).slice(0, name === names[0] ? 3 : 1);
    const detail = () => clicks < 0 || order[clicks] === "list" ? [] :
      phases[order[clicks]].phrases(seen, key).filter(phrase => !list().includes(phrase));
    const view = () => blank ? [] : lowered ? detail() : [wide, ...list()];
    const send = (method, path, headers = {}, body = null) => handle({ abort() {}, fulfill() {}, request: () => ({
      url: () => "https://synthetic.invalid" + path, method: () => method, headers: () => headers, postDataJSON: () => body }) });
    const reload = () => send("GET", "/api/v1/deliveries?limit=50");
    const offered = () => blank ? {} : wrong?.[order[clicks]] ?? phases[order[clicks]]?.controls ?? {};
    const button = label => ({ first: () => button(label), count: async () => Number(label in offered()),
      isEnabled: async () => offered()[label], async click() {
        if (blank) throw new Error("Timeout 8000ms exceeded.");
        clicks++;
        if (label !== "查詢供應商並對帳") return;
        key = KEY;
        await send("POST", `/api/v1/deliveries/${seen.deliveries[0].id}/reconciliation`,
          { "idempotency-key": KEY, "if-match": '"4"' }, { reason_code: "check_original" });
        await reload();
      } });
    return { setDefaultTimeout() {}, on() {}, close: async () => {}, waitForTimeout: async () => {},
      route: async (_, handler) => { handle = handler; },
      async goto() {
        for (const path of ["/internal/platform/dev-identities", "/health/ready"]) await send("GET", path);
        await reload();
      },
      async evaluate(run, arg) {
        if (Array.isArray(arg)) {
          if (arg[1]) lowered = detail().includes(arg[0]);
          return view().includes(arg[0]);
        }
        if (String(run).includes("navigator.language")) return "zh-TW";
        assert.match(String(run), /scrollTo/);
        lowered = false;
      },
      getByRole: (_, { name: label }) => button(label),
      getByText: () => ({ first: () => ({ async waitFor() { if (blank) throw new Error("Timeout 8000ms exceeded."); } }) }),
      locator: at => at === "tr" ? { filter: () => ({ getByRole: (_, { name: label }) => button(label) }) }
        : { fill: async () => {}, innerText: async () => blank ? "" : [wide, ...list(), ...detail()].join(" ") },
      screenshot: async () => {
        if (flicker) lowered = !lowered;
        return png(parseInt(digest(view().join("\n")).slice(0, 7), 16));
      },
      open: data => { seen = data; },
    };
  } };
}

/** The real collector on that page. The page reads the data the collector made through its first answer. */
async function captured(name, dir, options) {
  const browser = browserOf(name, options), { newPage } = browser, make = specs[name].data;
  let data;
  browser.newPage = async () => { const page = await newPage(); page.open(data); return page; };
  specs[name].data = () => data = make();
  try {
    return JSON.parse(JSON.stringify(await capture(browser, name, identity, "dist", dir)));
  } finally { specs[name].data = make; }
}

/** The record of a session in which every step went as specified. */
function session(name, dir, next) {
  const spec = specs[name], data = fixture(name), answer = server(name, data), order = Object.keys(spec.phases);
  const r = { name, identity, version, id: (data.deliveries[0] ?? data.publications[0]).id, route: spec.route(data),
    roles: spec.roles, data, locale: "zh-TW", requests: [], errors: [], texts: {}, shots: [],
    status: spec.missing ? "not_run" : "passed" };
  if (spec.missing) Object.assign(r, { missing: spec.missing, reason: spec.missing.reason });
  for (const phase of order) {
    const { api, controls = {}, phrases } = spec.phases[phase];
    const boot = phase === order[0] ? ["GET /internal/platform/dev-identities 200", "GET /health/ready 200"] : [];
    for (const line of [...boot, ...api?.(data) ?? []]) {
      const [method, path] = line.split(" ");
      const x = { phase, method, path, body: null, ...method === "POST" && { key: KEY, match: '"4"', body: { reason_code: "check_original" } } };
      const [status, body] = answer(x);
      r.requests.push({ ...x, status, response: brief(body) });
    }
    const visible = [...phase === "synthetic" ? [BANNER] : [], ...phrases(data, KEY)];
    r.texts[phase] = `合成測試（${spec.roles.join(", ")}） ` + visible.join(" ");
    // One picture of the page top with some of the phrases, one of the rest.
    for (const part of [visible.slice(0, 2), [...phase === "synthetic" ? [BANNER] : [], ...visible.slice(2)]]) {
      if (!part.length) continue;
      const image = png(next()), n = r.shots.length;
      const file = name + (phase === "synthetic" ? "-合成" : "") + (n ? "-" + (n + 1) : "") + ".png";
      writeFileSync(join(dir, file), image);
      r.shots.push({ file, phase, visible: part, controls, sent: r.requests.filter(x => x.method === "POST").length,
        digest: digest(image) });
    }
  }
  r.counts = { lookups: r.requests.filter(x => x.method === "POST").length, redrives: 0 };
  return JSON.parse(JSON.stringify(r));
}

function round(t, kept) {
  const dir = kept ?? mkdtempSync(join(tmpdir(), "offline-"));
  if (!kept) t.after(() => rmSync(dir, { recursive: true }));
  let index = 0;
  const rows = names.map(name => session(name, dir, () => index++));
  const samples = [false, true].flatMap(complete => refs.map(([name]) => ({ name, complete, identity, version, errors: [],
    client: 1122, content: 1122, left: 0, reason: complete, query: complete, requests: ["/internal/platform/dev-identities",
      "/health/ready", "/api/v1/deliveries?limit=50"].map(path => ({ method: "GET", path, status: 200 })) })));
  return { dir, record: { identity, version, rows, samples } };
}

const at = name => names.indexOf(name);
const missing = names.filter(name => specs[name].missing);
const [unknown, stale, unpaid, pending, noRight, noRead, withdrawn, notice, link] = ["S08.1-部分未知", "S08.1-部分未知-舊版重讀",
  "S08.1-權益不符", "S08.2-修訂待簽", "S08.2-修訂待簽-無更正權", "S08.2-修訂待簽-無讀取權", "S08.2-撤回完成", "S08.2-通知部分失敗",
  "S08.2-舊連結權益不足"].map(at);
const other = "00000000-0000-4000-8000-000000000009";

test("a whole round is trusted, and a state without an entry stays red", t => {
  const { dir, record } = round(t);
  assert.deepEqual(validate(record, identity, dir), missing);
  assert.equal(missing.length, 3);
});

test("every change of a recorded row is refused", t => {
  const { dir, record } = round(t);
  const post = r => r.requests.find(x => x.method === "POST"), last = r => r.requests.at(-1);
  const changes = [
    // Rows, identities, pictures and texts.
    rs => rs.pop(), rs => rs.push(rs[0]), rs => rs[0].texts.list = "", rs => delete rs[0].texts.detail,
    rs => rs[0].shots[0].digest = "0".repeat(64), rs => rs[0].identity = { ...identity, attempt: "2" }, rs => rs[0].version = "1.2.3.4",
    rs => rs[0].status = "not_run", rs => rs[0].locale = "en-US", rs => rs[1].shots[0].visible = [], rs => rs[1].shots[1].visible = [],
    rs => rs[2].shots.pop(), rs => rs[2].shots[1] = rs[3].shots[0], rs => rs[2].shots[1].digest = rs[2].shots[0].digest,
    rs => rs[4].shots = [], rs => rs[0].errors.push("x"), rs => rs[0].shots[0].controls = { [Object.keys(rs[1].shots[0].controls)[0]]: true },
    // Who, where, and which record.
    ...["roles", "route", "id", "data", "shots", "requests", "texts", "counts", "locale", "errors"].map(key => rs => delete rs[unknown][key]),
    rs => rs[pending].roles = ["analyst"], rs => rs[noRight].id = other, rs => rs[withdrawn].data.publications[0].version = 9,
    rs => delete rs[withdrawn].data.publications[0].signature_id, rs => rs[pending].data.publications[0].audience_snapshot_id = other,
    rs => rs[noRead].requests.at(-1).status = 200, rs => rs[noRead].texts.denied += " 受眾快照",
    rs => rs[notice].data.deliveries[0].replaces_delivery_id = other, rs => rs[notice].data.deliveries[1].customer_id = other,
    rs => rs[unpaid].data.deliveries[0].last_error_code = "entitlement_terminated",
    // The query: its order, version, key, body and the read after it.
    rs => rs[unknown].requests.pop(), rs => rs[unknown].requests.splice(-2, 1), rs => rs[unknown].requests.push(post(rs[unknown])),
    rs => rs[unknown].requests.push(rs[unknown].requests.splice(-2, 1)[0]), rs => rs[unknown].requests.splice(2, 1),
    rs => post(rs[unknown]).key = "", rs => post(rs[unknown]).match = '"5"', rs => post(rs[unknown]).status = 403,
    rs => post(rs[unknown]).body = { reason_code: "other" }, rs => post(rs[unknown]).phase = "before",
    rs => post(rs[unknown]).path = post(rs[unknown]).path.replace("reconciliation", "redrive"),
    rs => last(rs[unknown]).response.items.forEach(row => { row.version = 4; }),
    rs => last(rs[stale]).response.items.forEach(row => { row.version = 5; }),
    rs => rs[unknown].shots[0].sent = 1, rs => rs[unknown].shots.at(-1).sent = 0, rs => rs[unknown].counts.redrives = 1,
    rs => rs[unknown].shots = rs[unknown].shots.filter(shot => shot.phase === "after"),
    rs => rs[unknown].shots[0].controls = {}, rs => rs[unknown].texts.before += " " + rs[unknown].texts.after,
    // Another record behind the same picture.
    rs => last(rs[link]).path = last(rs[link]).path.replace(/publication_id=.*/, "publication_id=" + other),
    rs => last(rs[withdrawn]).path = "/api/v1/publications/" + other, rs => last(rs[pending]).status = 200,
    // Synthetic pictures and missing entries stay marked.
    rs => rs[link].status = "passed", rs => delete rs[link].missing, rs => rs[link].reason = "x", rs => rs[pending].status = "passed",
    rs => rs[link].shots.at(-1).visible = rs[link].shots.at(-1).visible.filter(x => x !== BANNER),
    rs => rs[link].texts.formal += " 查核原報告連結", rs => rs[link].requests.forEach(x => { x.phase = "synthetic"; }),
  ];
  changes.forEach((change, n) => {
    const copy = structuredClone(record);
    change(copy.rows);
    assert.throws(() => validate(copy, identity, dir), undefined, "change " + n);
  });
  for (const change of [
    s => s.length = 0, s => s.pop(), s => s.push(s[0]), s => s[0].identity = { ...identity, run: "8" }, s => delete s[0].identity,
    s => s[0].version = "1.2.3.4", s => s[0].left = null, s => s[0].requests.pop(), s => s[0].query = undefined,
  ]) {
    const copy = structuredClone(record);
    change(copy.samples);
    assert.throws(() => validate(copy, identity, dir), /samples/);
  }
  const copy = structuredClone(record);
  delete copy.samples;
  assert.throws(() => validate(copy, identity, dir), /samples/);
  writeFileSync(join(dir, "extra.png"), png(99));
  assert.throws(() => validate(record, identity, dir), /picture files/);
  rmSync(join(dir, "extra.png"));
  validate(record, identity, dir);
  writeFileSync(join(dir, names[0] + ".png"), png(200));
  assert.throws(() => validate(record, identity, dir));
});

/** Replace rows of a whole round by what the collector itself records. */
async function recapture(dir, record, rows) {
  for (const [i, options] of rows) {
    for (const shot of record.rows[i].shots) rmSync(join(dir, shot.file));
    record.rows[i] = await captured(names[i], dir, options);
  }
}

test("a view that returns in a later phase is recorded as the same picture", async t => {
  const { dir, record } = round(t, given?.dir), { rows } = record;
  await recapture(dir, record, [[0], [unknown], [notice]]);
  const file = (i, n) => names[i] + (n ? "-" + (n + 1) : "") + ".png";
  assert.deepEqual([0, unknown, notice].map(i => rows[i].shots.map(s => [s.phase, s.same, s.visible.length > 0, s.sent])), [
    [["list", undefined, true, 0], ["detail", file(0, 0), false, 0], ["detail", undefined, true, 0]],
    [["before", undefined, true, 0], ["before", undefined, true, 0], ["after", file(unknown, 0), false, 1], ["after", undefined, true, 1]],
    [["failed", undefined, true, 0], ["failed", undefined, true, 0], ["arrived", file(notice, 0), false, 0],
      ["arrived", undefined, true, 0], ["original", file(notice, 0), false, 0], ["original", undefined, true, 0]]]);
  assert.deepEqual(validate(record, identity, dir), missing);
  writeFileSync(join(dir, "browser.json"), JSON.stringify(record));
  if (given) return;

  // Put another picture in place of one, with every file, digest and link in agreement.
  const bytes = new Map(rows.flatMap(r => r.shots.map(s => [s.file, readFileSync(join(dir, s.file))])));
  const put = (r, n, from) => {
    writeFileSync(join(dir, r.shots[n].file), bytes.get(from.file));
    r.shots[n].digest = from.digest;
    r.shots.forEach((shot, k) => {
      const same = r.shots.slice(0, k).find(s => s.digest === shot.digest)?.file;
      if (same) shot.same = same; else delete shot.same;
    });
  };
  const forged = [
    // The link itself.
    [rs => delete rs[0].shots[1].same, /earlier picture/], [rs => rs[0].shots[2].same = file(0, 0), /earlier picture/],
    [rs => rs[notice].shots[4].same = file(notice, 2), /earlier picture/],
    // A detail shown by the list, a list shown by a detail, the state before the query as the one after it and back.
    [rs => put(rs[0], 2, rs[0].shots[0]), /list has no 交付/], [rs => put(rs[0], 0, rs[0].shots[2]), /list has no 交付/],
    [rs => put(rs[unknown], 3, rs[unknown].shots[1]), /before has no|after has no/],
    [rs => put(rs[unknown], 1, rs[unknown].shots[3]), /before has no|after has no/],
    [rs => put(rs[notice], 5, rs[notice].shots[3]), /has no/], [rs => put(rs[notice], 3, rs[notice].shots[1]), /has no/],
    [rs => rs[0].shots[1].visible = [rs[0].shots[2].visible[0]], /list has no 交付/],
    // Even a text that lists everything at once leaves the phase without a picture of its own.
    [rs => { put(rs[0], 2, rs[0].shots[0]); rs[0].texts.list += " " + rs[0].texts.detail; }, /same phase/],
    [rs => {
      put(rs[0], 2, rs[0].shots[0]);
      rmSync(join(dir, rs[0].shots.pop().file));
      rs[0].shots[1].visible = specs[names[0]].phases.detail.phrases(rs[0].data);
      rs[0].texts.list += " " + rs[0].texts.detail;
    }, /no picture of its own for detail/],
    // The same moment twice, another session, a formal page as the marked one, and the count of what was sent.
    [rs => put(rs[notice], 1, rs[notice].shots[0]), /same phase/], [rs => put(rs[0], 1, rs[notice].shots[0]), /repeats/],
    [rs => put(rs[link], 2, rs[link].shots[0]), /has no 合成畫面|but not 交付/], [rs => rs[unknown].shots[2].sent = 0, /sent before/],
    [rs => put(rs[unknown], 2, rs[stale].shots[0]), /repeats/],
  ];
  for (const [change, message] of forged) {
    const copy = structuredClone(record);
    change(copy.rows);
    assert.throws(() => validate(copy, identity, dir), message);
    for (const [name, image] of bytes) writeFileSync(join(dir, name), image);
  }
  assert.deepEqual(validate(record, identity, dir), missing);
});

test("a row that broke keeps its last look and stays red, not untrusted", async t => {
  const { dir, record } = round(t), { rows } = record;
  await recapture(dir, record, [[0, { controls: { detail: {} } }], [unknown, { blank: true }], [notice, { blank: true }]]);
  assert.deepEqual([0, unknown, notice].map(i => rows[i].status), ["failed", "error", "error"]);
  assert.equal(rows[0].shots.at(-1).same, rows[0].shots.at(-2).file);
  assert.equal(rows[unknown].shots[0].digest, rows[notice].shots[0].digest);
  assert.deepEqual(validate(record, identity, dir), names.filter((name, i) => [0, unknown, notice].includes(i) || specs[name].missing));
  for (const [change, message] of [
    [rs => rs[0].shots.at(-1).visible.pop(), /but not/], [rs => Object.assign(rs[0], { status: "passed", errors: [] }), /same phase/],
    [rs => rs[notice].shots[0].visible = ["通知失敗 1 筆"], /repeats/], [rs => rs[notice].status = "passed", /repeats/],
  ]) {
    const copy = structuredClone(record);
    change(copy.rows);
    assert.throws(() => validate(copy, identity, dir), message);
  }
  // A page that never settles leaves neither a picture nor a pass.
  await recapture(dir, record, [[0, { flicker: true }]]);
  assert.deepEqual([rows[0].status, rows[0].shots.length], ["error", 0]);
  assert.match(rows[0].errors[0], /does not settle/);
  assert.ok(validate(record, identity, dir).includes(names[0]));
});

test("a red row is still read in full, and hides no fault of another", t => {
  const { dir, record } = round(t);
  Object.assign(record.rows[0], { status: "failed", errors: ["AssertionError: x"] });
  Object.assign(record.rows[notice], { status: "error", errors: ["TimeoutError: x"] });
  assert.deepEqual(validate(record, identity, dir), names.filter((_, i) => [0, notice].includes(i) || specs[names[i]].missing));
  for (const change of [
    rs => rs[0].shots[0].digest = "0".repeat(64), rs => rs[0].shots[0].visible = ["x"], rs => rs[0].shots.pop(), rs => rs[0].errors = [],
    rs => delete rs[0].shots, rs => rs[0].roles = [], rs => rs[0].requests[2].response.items.pop(), rs => rs[0].identity.run = "8",
    rs => rs[unpaid].identity = { ...identity, run: "8" }, rs => rs[unpaid].shots[0].digest = "0".repeat(64), rs => delete rs[0].data,
  ]) {
    const copy = structuredClone(record);
    change(copy.rows);
    assert.throws(() => validate(copy, identity, dir));
  }
});

test("the reader ends with 1 only beside its list of red rows", t => {
  const { dir, record } = round(t);
  const run = (raw = JSON.stringify(identity)) => spawnSync(process.execPath, [join(here, "delivery.mjs"), "verify", dir, raw], { encoding: "utf8" });
  assert.equal(run().status, 2);
  writeFileSync(join(dir, "browser.json"), JSON.stringify(record));
  const good = run();
  assert.deepEqual([good.status, JSON.parse(good.stdout)], [1, { red: missing }]);
  assert.deepEqual([run("{").status, run(JSON.stringify({ ...identity, run: "8" })).status], [2, 2]);
  record.rows[0].shots[0].digest = "0".repeat(64);
  Object.assign(record.rows[0], { status: "failed", errors: ["x"] });
  writeFileSync(join(dir, "browser.json"), JSON.stringify(record));
  assert.deepEqual([run().status, run().stdout], [2, ""]);
  // A browser that never started leaves an honest round in which nothing ran.
  const idle = mkdtempSync(join(tmpdir(), "offline-"));
  t.after(() => rmSync(idle, { recursive: true }));
  const rows = names.map(name => ({ name, identity, status: "not_run", reason: "Browser unavailable" }));
  assert.deepEqual(validate({ identity, version: null, samples: [], rows }, identity, idle), names);
  rows[0].status = "passed";
  assert.throws(() => validate({ identity, version: null, samples: [], rows }, identity, idle));
});

test("only an assertion counts as a failed state", () => {
  let error;
  try { assert.ok(false); } catch (e) { error = e; }
  assert.equal(statusOf(error), "failed");
  assert.equal(statusOf(Object.assign(new Error("Timeout 8000ms exceeded."), { name: "TimeoutError" })), "error");
});

test("samples differ only in the fields required for a command and allow no write", () => {
  const get = (answer, path) => answer({ method: "GET", path })[1].items[0];
  for (const [name, ref] of refs) {
    const [old, complete] = [false, true].map(flag => sample(name, ref, flag));
    const added = path => Object.keys(get(complete, path)).filter(key => !(key in get(old, path))).sort();
    assert.deepEqual(added("/api/v1/deliveries?limit=50"), ["content_sha256", "tenant_id"]);
    // delivery-monitor-layout.mjs already has an actor_id, delivery.mjs has not.
    assert.deepEqual(added("/internal/platform/dev-identities"), name === "delivery.mjs" ? ["actor_id", "actor_type"] : ["actor_type"]);
    assert.equal(get(old, "/api/v1/deliveries").provider_message_ref, ref);
    assert.equal(complete({ method: "POST", path: "/api/v1/deliveries/x/reconciliation" })[0], 403);
  }
});
