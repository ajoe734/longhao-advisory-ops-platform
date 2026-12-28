import test from "node:test";
import assert from "node:assert/strict";
import { checks, behavior, inventory, original, png, replay, states, verify } from "./ledger.mjs";

const post = {
  method: "POST",
  path: "/api/v1/finance/payment-batches",
  status: 201,
  key: "synthetic",
  version: '"0"',
  body: "{}",
  lost: true,
};
const second = { ...post, lost: false };
test("same operation and exactly one effect", () => {
  replay([post, second], "/payment-batches", 1);
  for (const change of [
    { key: "other" },
    { version: "2" },
    { path: "other" },
    { lost: true },
    { status: 400 },
    { body: "changed" },
  ]) {
    assert.throws(() => replay([post, { ...second, ...change }], "/payment-batches", 1));
  }
  assert.throws(() => replay([post, second, second], "/payment-batches", 1));
  assert.throws(() => replay([post, second], "/payment-batches", 2));
});
test("permission denial never leaks requests through expenditure", () => {
  const row = { actor: "sales", id: "3-denied", calls: [], text: "支出與應付僅限財會角色" };
  behavior(row);
  assert.throws(() => behavior({ ...row, calls: [post] }));
  assert.throws(() => behavior({ ...row, text: "操作失敗" }));
  assert.throws(() => behavior({ ...row, actor: "finance-checker" }));
});
test("missing, corrupt or substituted originals", () => {
  assert.throws(() => original(".", { id: "missing-image" }), /ENOENT/);
  assert.throws(() => png(Buffer.from("89504e470d0a1a0a", "hex")));
  assert.throws(() => png(Buffer.alloc(128)));
});
test("empty, duplicate, mixed or incomplete evidence fails", () => {
  assert.throws(() => inventory([]));
  const rows = Object.keys(checks).map((id) => ({ id, status: "passed" }));
  inventory(rows);
  assert.throws(() => inventory([...rows.slice(1), rows[1]]));
  assert.equal(states(rows).filter((s) => s.status === "passed").length, 40);
  assert.throws(() => verify(".", { context: { run: "1-1" } }, { run: "1-2" }));
  const design = states([]);
  assert.equal(design.length, 45);
  assert(design.every((s) => s.status !== "passed"));
  assert(
    design.some(
      (s) => s.state === "超預算／帳戶變更" && s.status === "not_run" && s.reason.includes("spending_inbox"),
    ),
  );
});
