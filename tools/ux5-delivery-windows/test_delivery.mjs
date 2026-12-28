import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { crc32, deflateSync } from "node:zlib";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fixture, states, validate } from "./delivery.mjs";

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
  data[1] = index;
  return Buffer.concat([Buffer.from("89504e470d0a1a0a", "hex"),
    chunk("IHDR", Buffer.concat([uint(1440), uint(900), Buffer.from([8, 2, 0, 0, 0])])),
    chunk("IDAT", deflateSync(data)), chunk("IEND", Buffer.alloc(0))]);
}

test("verify raw bytes, assertions, request envelope and same-round coverage", t => {
  const dir = mkdtempSync(join(tmpdir(), "offline-"));
  t.after(() => rmSync(dir, { recursive: true }));
  const identity = { lane: "chrome", run: "7", attempt: "1" }, version = "139.0.12.0";
  const rows = names.map((name, i) => {
    const image = png(i);
    writeFileSync(join(dir, name + ".png"), image);
    const requests = [{ path: [4, 5].includes(i) ? "/api/v1/publications/a" : "/api/v1/deliveries",
      method: "GET", status: 200 }];
    if (i === 7) requests.push({ path: "/api/v1/deliveries?check_delivery_id=a", method: "GET", status: 200 });
    if (i === 1) requests.push({ path: "/api/v1/deliveries/a/reconciliation", method: "POST", status: 202,
      match: '"4"', key: "abc", body: { reason_code: "check_original" }, state: "unknown" });
    return { name, id: "a", identity, version, locale: "zh-TW", status: "passed", errors: [], requests,
      counts: { lookups: +(i === 1), redrives: 0 }, assertions: states[name], text: states[name].join(" "),
      digest: createHash("sha256").update(image).digest("hex") };
  });
  const record = { identity, version, rows };
  validate(record, identity, dir);
  for (const change of [
    rs => rs.pop(), rs => rs.push(rs[0]), rs => rs[0].assertions.pop(), rs => rs[0].text = "",
    rs => rs[0].digest = "0".repeat(64), rs => rs[0].identity = { ...identity, attempt: "2" },
    rs => rs[0].status = "not_run", rs => rs[1].requests.pop(), rs => rs[1].requests[1].key = "",
    rs => rs[1].requests.push(rs[1].requests[1]), rs => rs[1].requests[1].status = 403,
  ]) {
    const copy = structuredClone(record);
    change(copy.rows);
    assert.throws(() => validate(copy, identity, dir));
  }
  writeFileSync(join(dir, names[0] + ".png"), png(2));
  assert.throws(() => validate(record, identity, dir));
});
