// #755 acceptance, request 42b99448795c4191ad2296daef60ef61. Real App and handler, synthetic inputs.
import assert from "node:assert/strict";
import test from "node:test";
import { mount, until } from "./catalog-host.mjs";

const A = "model-a", B = "model-b";
const approved = 'h.accept(approved())\nh.accept(approved("model-b"))';
const higher = 'source("model-a", 2, risk_level="high", risk_disclosure_version="risk-disclosure-v2", description_text="高風險新版")';
const copy = { text: "僅甲舊版", version: "copy-A", risk_disclosure_version: "risk-A", reason_code: "update_A" };
const read = (scope, name) => scope().querySelector(`[name="${name}"]`).value;
const values = (scope, expected) => {
  for (const [name, value] of Object.entries(expected)) assert.equal(read(scope, name), value, name);
};
function prompts(ui, keep = true) {
  const messages = [];
  ui.window.confirm = message => { messages.push(message); return keep; };
  return messages;
}
async function revise(ui, version = 1) {
  await ui.open(A, version);
  await ui.click("建立說明新版", ui.details);
  await until(ui.revision);
}
async function save(ui) {
  await ui.click("存成新版草稿", ui.revision);
  await until(() => ui.rows().length === 3 && ui.details());
  return ui.server.run('result=next([r["risk_disclosure_version"],r["change_classification"]] for r in h.list_staff().json()["items"] if r["description_version"]=="copy-A")');
}

for (const mode of ["direct", "keep", "v2", "return", "pause"]) {
  test(`#755 ${mode}`, async t => {
    const review = ["return", "pause"].includes(mode);
    const ui = await mount(t, { as: review ? "supervisor" : "product", prepare: approved });
    const asked = prompts(ui);
    if (review) {
      const choose = () => ui.choose(A, mode === "pause" ? "評估暫停影響" : "退回修正");
      await choose();
      await ui.set(ui.review, { note: "補正A" });
      await ui.open(B);
      await choose();
      assert.equal(read(ui.review, "note"), "補正A");
      assert.equal(asked.length, 1);
      assert.equal(ui.server.posts("/reviews").length, 0);
      return;
    }
    await revise(ui);
    await ui.set(ui.revision, copy);
    if (mode !== "direct") {
      await ui.open(B);
      if (mode === "v2") {
        await ui.server.run(higher);
        await ui.reload();
        await revise(ui, 2);
        assert.equal(read(ui.revision, "text"), "高風險新版");
        return;
      }
      await revise(ui);
      await ui.set(ui.revision, { version: "copy-A" });
    }
    assert.deepEqual(await save(ui), ["risk-A", "material_change"]);
    assert.equal(asked.length, mode === "direct" ? 0 : 1);
    const { client_description, reason_code } = JSON.parse(ui.server.posts("/description-revisions")[0].body);
    assert.deepEqual({ ...client_description, reason_code }, copy);
  });
}
