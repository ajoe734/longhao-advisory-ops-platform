import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { crc32, deflateSync } from "node:zlib";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fixture, refs, sample, states, statusOf, validate } from "./delivery.mjs";

const names = Object.keys(states);
test("synthetic boundary permits only the unknown original query", () => {
  for (const name of names) {
    const f = fixture(name);
    const request = path => new URL(path, "https://synthetic.invalid");
    assert.equal(f.answer("POST", request(f.lookup))[0], f.index === 1 ? 202 : 403);
    for (const path of ["/api/v1/dead-letters/x/redrive", "/api/v1/publications", "/api/v1/deliveries/y/reconciliation"])
      assert.equal(f.answer("POST", request(path))[0], 403);
    assert.equal(f.answer("GET", request("/api/v1/deliveries?check_delivery_id=other"))[0], 403);
  }
});

function png(index) {
  const uint = n => Buffer.alloc(4).fill(0).map((_, i) => n >>> (24 - 8 * i));
  function chunk(name, bytes) {
    const data = Buffer.concat([Buffer.from(name), bytes]);
    return Buffer.concat([uint(bytes.length), data, uint(crc32(data))]);
  }
  const data = Buffer.alloc(900 * (1 + 1440 * 3));
  data[1] = index + 1;
  return Buffer.concat([Buffer.from("89504e470d0a1a0a", "hex"),
    chunk("IHDR", Buffer.concat([uint(1440), uint(900), Buffer.from([8, 2, 0, 0, 0])])),
    chunk("IDAT", deflateSync(data)), chunk("IEND", Buffer.alloc(0))]);
}

test("verify raw bytes, assertions, request envelope and same-round coverage", t => {
  const dir = mkdtempSync(join(tmpdir(), "offline-"));
  t.after(() => rmSync(dir, { recursive: true }));
  const identity = { lane: "chrome", run: "7", attempt: "1" }, version = "139.0.12.0";
  const rows = names.map((name, i) => {
    // One picture of the page top with the first phrase, one of the rest.
    const shots = [states[name].slice(0, 1), states[name].slice(1)].map((visible, n) => {
      const image = png(2 * i + n), file = name + (n ? "-2" : "") + ".png";
      writeFileSync(join(dir, file), image);
      return { file, visible, digest: createHash("sha256").update(image).digest("hex") };
    });
    const requests = [{ path: [4, 5].includes(i) ? "/api/v1/publications/a" : "/api/v1/deliveries",
      method: "GET", status: 200 }];
    if (i === 7) requests.push({ path: "/api/v1/deliveries?check_delivery_id=a", method: "GET", status: 200 });
    if (i === 1) requests.push({ path: "/api/v1/deliveries/a/reconciliation", method: "POST", status: 202,
      match: '"4"', key: "abc", body: { reason_code: "check_original" }, state: "unknown" });
    return { name, id: "a", identity, version, locale: "zh-TW", status: "passed", errors: [], requests,
      counts: { lookups: +(i === 1), redrives: 0 }, assertions: states[name], text: states[name].join(" "), shots };
  });
  const record = { identity, version, rows };
  validate(record, identity, dir);
  for (const change of [
    rs => rs.pop(), rs => rs.push(rs[0]), rs => rs[0].assertions.pop(), rs => rs[0].text = "",
    rs => rs[0].shots[0].digest = "0".repeat(64), rs => rs[0].identity = { ...identity, attempt: "2" },
    rs => rs[0].status = "not_run", rs => rs[1].requests.pop(), rs => rs[1].requests[1].key = "",
    rs => rs[1].requests.push(rs[1].requests[1]), rs => rs[1].requests[1].status = 403,
    // A phrase only in the page text, a picture of nothing, another state's or a dropped picture.
    rs => rs[1].shots[0].visible = [], rs => rs[1].shots[1].visible = [], rs => rs[2].shots.pop(),
    rs => rs[2].shots[1] = rs[3].shots[1], rs => rs[2].shots[1].digest = rs[2].shots[0].digest, rs => rs[4].shots = [],
    rs => rs[5].status = "error",
  ]) {
    const copy = structuredClone(record);
    change(copy.rows);
    assert.throws(() => validate(copy, identity, dir));
  }
  // All red rows are reported together.
  const copy = structuredClone(record);
  for (const i of [2, 6]) Object.assign(copy.rows[i], { status: "failed", errors: ["AssertionError: x"] });
  assert.throws(() => validate(copy, identity, dir), error => [2, 6].every(i => error.message.includes(names[i])));
  writeFileSync(join(dir, "extra.png"), png(99));
  assert.throws(() => validate(record, identity, dir), /picture files/);
  rmSync(join(dir, "extra.png"));
  validate(record, identity, dir);
  writeFileSync(join(dir, names[0] + ".png"), png(2));
  assert.throws(() => validate(record, identity, dir));
});

test("only an assertion counts as a failed state", () => {
  let error;
  try { assert.ok(false); } catch (e) { error = e; }
  assert.equal(statusOf(error), "failed");
  assert.equal(statusOf(Object.assign(new Error("Timeout 8000ms exceeded."), { name: "TimeoutError" })), "error");
});

test("samples differ only in the fields required for a command and allow no write", () => {
  const get = (answer, path) => answer("GET", new URL(path, "https://synthetic.invalid"));
  for (const [, ref] of refs) {
    const [old, complete] = [false, true].map(flag => sample(ref, flag));
    const keys = (answer, path) => Object.keys(get(answer, path)[1].items[0]).sort();
    const added = path => keys(complete, path).filter(key => !keys(old, path).includes(key));
    assert.deepEqual(added("/api/v1/deliveries"), ["content_sha256", "tenant_id"]);
    assert.deepEqual(added("/internal/platform/dev-identities"), ["actor_type"]);
    assert.equal(get(old, "/api/v1/deliveries")[1].items[0].provider_message_ref, ref);
    assert.equal(complete("POST", new URL("https://synthetic.invalid/api/v1/deliveries/x/reconciliation"))[0], 403);
  }
});
