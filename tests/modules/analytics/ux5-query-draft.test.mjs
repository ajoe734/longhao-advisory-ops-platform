import assert from "node:assert/strict";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { mount, until, dates, range, respond } from "./ux5-navigation-context.test.mjs";

const crm = "/crm/funnel";
const finance = "/finance/revenue";
const edited = ["2026-12-09", "2026-12-16", "2026-11-01", "2026-11-08"];
const metrics = v => v.reads.filter(r => r.path.startsWith("metrics"));
const mode = v => v.find(".analytics-controls select");
const canLeave = v => v.window.dispatchEvent(new v.window.Event("beforeunload", { cancelable: true }));

async function change(v, select, value) {
  select.value = value;
  select.dispatchEvent(new v.window.Event("change", { bubbles: true }));
  await delay(0);
}

async function roundTrip(v, route = crm) {
  v.window.location.hash = route === crm ? finance : crm;
  await until(() => v.find(".analytics table"));
  assert.equal(mode(v).value, "module_data");
  assert.equal(range(v)[2], "");
  const otherMode = mode(v);
  const count = metrics(v).length;
  v.window.history.back();
  await until(() => mode(v) && mode(v) !== otherMode);
  await delay(30);
  assert.equal(metrics(v).length, count, "returning to edits must not issue a query");
}

for (const route of [crm, finance]) {
  test(route + " keeps unsent mode and both ranges until explicit apply", async t => {
    const v = await mount(t, respond, "finance-operator", route);
    const initial = metrics(v).length;
    await change(v, mode(v), "mock_reconciliation");
    await v.setDates(edited);
    assert.equal(metrics(v).length, initial);
    await roundTrip(v, route);
    assert.deepEqual(range(v), edited);
    assert.equal(mode(v).value, "mock_reconciliation");
    assert.match(v.prompts[0], /保留草稿/);
    const start = metrics(v).length;
    v.button("比較同口徑群組").click();
    await until(() => v.find(".analytics-comparison"));
    assert.deepEqual(metrics(v).slice(start).map(({ params: p }) => [p.mode, p.period_start, p.period_end]),
      [["mock_reconciliation", ...edited.slice(0, 2)], ["mock_reconciliation", ...edited.slice(2)]]);
    assert.ok(canLeave(v));
    v.window.location.hash = route === crm ? finance : crm;
    await until(() => v.find(".analytics table") && mode(v).value === "module_data");
    v.window.history.back();
    await until(() => v.find(".analytics-comparison"));
    assert.deepEqual(range(v), edited);
    assert.equal(v.prompts.length, 1);
  });
}

for (const values of [["", ...edited.slice(1)], [...edited.slice(0, 3), ""],
  [edited[1], edited[0], ...edited.slice(2)], [...edited.slice(0, 2), edited[3], edited[2]]]) {
  test("incomplete or reversed range survives validation and return " + values.join("/"), async t => {
    const v = await mount(t, respond);
    await v.setDates(values);
    for (let attempt = 0; attempt < 2; attempt++) {
      const count = metrics(v).length;
      v.button("比較同口徑群組").click();
      await until(() => v.find("#analytics-range[role=alert]"));
      assert.equal(metrics(v).length, count);
      if (!attempt) await roundTrip(v);
      assert.deepEqual(range(v), values);
    }
  });
}

test("clear baseline is retained, discard restores the applied comparison", async t => {
  const v = await mount(t, respond);
  await v.compare();
  await until(() => v.find(".analytics-comparison"));
  v.button("清除基準").click();
  await delay(10);
  await roundTrip(v);
  assert.deepEqual(range(v), [...dates.slice(0, 2), "", ""]);
  assert.equal(canLeave(v), false);
  assert.ok(v.button("套用"));
  v.window.confirm = () => false;
  v.window.location.hash = finance;
  await until(() => v.find(".analytics table"));
  v.window.history.back();
  await until(() => v.find(".analytics-comparison"));
  assert.deepEqual(range(v), dates);
  assert.ok(canLeave(v));
});

test("cancel unload retains edits and A → B → A replaces both draft stores", async t => {
  const v = await mount(t, respond);
  const initial = range(v);
  await v.setDates(edited);
  assert.equal(canLeave(v), false);
  assert.deepEqual(range(v), edited);
  await roundTrip(v);
  for (const actor of ["delivery-operator", "finance-operator"]) {
    const count = metrics(v).length;
    await change(v, v.find(".identity select"), actor);
    await until(() => metrics(v).slice(count).some(r => r.actor === actor) && v.find(".analytics table"));
    assert.deepEqual(range(v), initial);
    assert.ok(canLeave(v));
    if (actor === "delivery-operator") await v.setDates(dates);
  }
});
