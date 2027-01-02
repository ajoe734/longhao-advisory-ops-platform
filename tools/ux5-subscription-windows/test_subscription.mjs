// Offline tests of the state plan and its verdicts. No browser is started.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import test from "node:test";
import { PRODUCT, answers, evaluate, judge, layoutImages, observeState, operations, plan, respond, sizes } from "./subscription.mjs";

const ledger = JSON.parse(readFileSync(new URL("../../project/reviews/2026-12-15-ux5/screen-acceptance.json", import.meta.url), "utf8"));

/** The observation this image would have if the product showed exactly what is wanted. */
function shown(want, as, route, [width, height]) {
  const control = (key, more) => {
    const [, kind, name] = key.match(/^(\w+):(.*)$/);
    return { kind, name, enabled: true, checked: null, value: null, ...more };
  };
  const rows = new Map();
  const put = (key, more) => rows.set(key, { ...(rows.get(key) ?? control(key)), ...more });
  for (const [key, state] of Object.entries(want.controls)) if (state !== "absent") put(key, { enabled: state });
  for (const [key, value] of Object.entries(want.values)) put(key, { value });
  for (const key of want.checked) put(key, { checked: true });
  return {
    texts: want.texts.map(text => ({ text, exposed: true })), text: want.texts.join(" "), page: want.texts.join(" "), controls: [...rows.values()],
    blocking: want.blocking ?? [], route, role: as, language: "zh-TW", lang: "zh-Hant", zone: "Asia/Taipei", viewport: [width, height, 1], width: [width, width],
  };
}
const meta = { product: PRODUCT, tool: "a".repeat(40), run: "42", attempt: "1",
  target: { os: "win32", channel: "chrome", locale: "zh-TW", zone: "Asia/Taipei", sizes } };

function complete(id, size = sizes[0]) {
  const want = plan[id];
  return { id, size: size.join("x"), meta, steps: [...want.steps], errors: [], toolErrors: [], mismatch: "",
    calls: structuredClone(want.calls),
    shots: want.shots.map(item => ({ name: item.name, file: `${id}-${size[0]}-${item.name}.png`, sha256: createHash("sha256").update(`${id}-${size[0]}-${item.name}`).digest("hex"), ...shown(item, want.as, want.route, size) })) };
}
const row = (id, trace, size = sizes[0]) => {
  const key = `${id}-${size[0]}`;
  return evaluate({ [key]: trace }, meta).find(item => item.key === key);
};

test("fixed product, workflow and strict CLI commands agree", () => {
  const oldProduct = "23ea2716f75d9005f353707b8cdbd6fbc7df1f28";
  assert.equal(PRODUCT, "72ec973a42b4e3a4f9af4533e1ce490bb896a286");
  const workflow = readFileSync(new URL("../../.github/workflows/ux5-subscription-windows.yml", import.meta.url), "utf8");
  assert.ok(workflow.includes("PRODUCT_SHA: " + PRODUCT));
  assert.ok(!workflow.includes(oldProduct));
  assert.ok(workflow.includes("TOOL_SHA: ${{ github.event.pull_request.head.sha || github.sha }}"));
  assert.deepEqual([...workflow.matchAll(/run_subscription\.py (.+?) \\/g)].map(match => match[1]), ["collect", "verify", "verdict"]);
  for (const flags of ['--product-sha "$PRODUCT_SHA" --tool-sha "$TOOL_SHA"', '--run "$GITHUB_RUN_ID" --attempt "$GITHUB_RUN_ATTEMPT"']) {
    assert.equal(workflow.split(flags).length - 1, 3);
  }
  for (const change of [{ product: oldProduct }, { product: "b".repeat(40) }, { tool: PRODUCT }, { tool: "main" }, { attempt: "0" }, { run: "" }, { target: {} }]) {
    assert.throws(() => evaluate({}, { ...meta, ...change }), /mismatch/);
  }
  for (const change of [{ product: oldProduct }, { tool: "b".repeat(40) }, { attempt: "2" }, { run: "43" }]) {
    assert.equal(row("denied", { ...complete("denied"), meta: { ...meta, ...change } }).status, "tool_error");
  }
});

test("the plan covers the 13 states of S04.1 to S04.3 in the ledger's order", () => {
  const targets = ledger.screens.filter(screen => screen.owner_task_id === "UX5-SUBSCRIPTION")
    .flatMap(screen => screen.specific_states.map(state => [screen.screen_id, state.state]));
  assert.equal(targets.length, 13);
  assert.deepEqual(Object.values(plan).map(want => [want.screen, want.state]), targets);
  assert.deepEqual(sizes, [[1440, 900], [1280, 800]]);
  assert.deepEqual(evaluate({}, meta).map(item => item.status), Array(26).fill("not_run"));
  const layoutSource = readFileSync(new URL("../../apps/admin/tests/subscription-layout.test.mjs", import.meta.url), "utf8");
  const expectedImages = [...layoutSource.matchAll(/await check\([\w.]+, (.+?)\);/g)]
    .flatMap(match => [...match[1].matchAll(/"([^"]+)"/g)].map(item => item[1]));
  assert.deepEqual([...layoutImages].sort(), [...expectedImages].sort());
  assert.deepEqual(plan.capacity.shotGroups, { none: 1, later: 2, consented: 3 });
  assert.ok(plan.capacity.shots.every(item => Array.isArray(item.layout) && item.layout.length === 0));
  const layoutUsers = new Map();
  for (const [id, want] of Object.entries(plan)) {
    for (const item of want.shots) {
      for (const image of item.layout) {
        assert.ok(layoutImages.includes(image), `${id}:${item.name} unknown layout image ${image}`);
        const users = layoutUsers.get(image) ?? new Set();
        users.add(id);
        layoutUsers.set(image, users);
      }
    }
  }
  for (const [image, users] of layoutUsers.entries()) {
    assert.equal(users.size, 1, `layout image ${image} mapped to multiple states: ${[...users].join(",")}`);
  }
});

for (const size of sizes) for (const id of Object.keys(plan)) {
  test(`${size.join("x")} ${id}: a complete observation passes and each missing part fails`, () => {
    const good = row(id, complete(id, size), size);
    assert.deepEqual([good.status, good.reason], ["passed", ""]);
    const broken = mutate => {
      const trace = complete(id, size);
      mutate(trace);
      const result = row(id, trace, size);
      assert.equal(result.status, "failed", String(mutate));
      assert.notEqual(result.reason, "");
    };
    plan[id].shots.forEach((want, i) => {
      want.texts.forEach((text, n) => {
        broken(trace => { trace.shots[i].texts[n].exposed = false; });
        broken(trace => trace.shots[i].texts.splice(n, 1));
        broken(trace => { trace.shots[i].text = trace.shots[i].text.replaceAll(text, ""); });
        broken(trace => { trace.shots[i].page = trace.shots[i].page.replaceAll(text, ""); });
      });
      for (const text of want.absent) {
        broken(trace => { trace.shots[i].page += text; });
        broken(trace => { trace.shots[i].text += text; });
      }
      for (const [key, state] of Object.entries(want.controls)) {
        const [, kind, name] = key.match(/^(\w+):(.*)$/);
        const extra = { kind, name, enabled: true, checked: null, value: null };
        broken(trace => {
          const { controls } = trace.shots[i];
          const found = controls.find(item => item.kind === kind && item.name === name);
          if (state === "absent") controls.push(extra);
          else found.enabled = !state;
        });
        if (state !== "absent") broken(trace => { trace.shots[i].controls = trace.shots[i].controls.filter(item => item.kind !== kind || item.name !== name); });
      }
      for (const key of Object.keys(want.values)) broken(trace => { trace.shots[i].controls.find(item => key.endsWith(":" + item.name)).value = "別的內容"; });
      for (const key of want.checked) broken(trace => { trace.shots[i].controls.find(item => key === item.kind + ":" + item.name).checked = false; });
      if (want.forbid) broken(trace => trace.shots[i].controls.push({ kind: "button", name: want.forbid.split("|")[0], enabled: false }));
      if (want.blocking) broken(trace => { trace.shots[i].blocking = [...want.blocking, "KYC"]; });
      if (want.buttons === 0) broken(trace => trace.shots[i].controls.push({ kind: "button", name: "通過", enabled: true }));
      broken(trace => trace.shots.splice(i, 1));
      broken(trace => { trace.shots[i].viewport = [...sizes.find(other => other !== size), 1]; });
      broken(trace => { trace.shots[i].language = "en-US"; });
      broken(trace => { trace.shots[i].role = "someone-else"; });
      broken(trace => { trace.shots[i].width = [1500, 1440]; });
    });
    broken(trace => trace.steps.pop());
    broken(trace => { trace.calls[0].response = null; });
    broken(trace => { trace.calls[0].status = 503; });
    for (const path of plan[id].reads) broken(trace => { trace.calls = trace.calls.filter(call => call.path !== path); });
    broken(trace => trace.calls.push({ method: "POST", path: "/api/v1/x", status: null }));
    broken(trace => trace.errors.push("TypeError"));
    broken(trace => { trace.mismatch = "等到抽屜"; });
  });
}

test("capacity none/later forbid affirmative promises, consented stays positive, and all three have zero POST", () => {
  const oldProduct = "23ea2716f75d9005f353707b8cdbd6fbc7df1f28";
  const nonePromise = "公司可提供您申辦的服務，服務自約定條件完成後開始。";
  const laterPromise = "公司可提供您申辦的服務，服務自 2099年2月1日 上午9:00（臺北） 起。";
  const blocked = "目前無法確認承接，暫不顯示承接通知。";
  const consentId = "00000000-0000-4000-8000-000000000062";
  for (const size of sizes) {
    const good = row("capacity", complete("capacity", size), size);
    assert.deepEqual([good.status, good.reason], ["passed", ""]);
    assert.equal(good.checks["沒有送出命令"], true);

    const mutate = (fn, pattern) => {
      const trace = complete("capacity", size);
      fn(trace);
      const result = row("capacity", trace, size);
      assert.equal(result.status, "failed", String(fn));
      assert.match(result.reason, pattern);
    };
    const shotOf = (trace, name) => trace.shots.find(item => item.name === name);
    const controlOf = (shot, kind, label) => shot.controls.find(item => item.kind === kind && item.name.startsWith(label));

    // Historical #782 bug: disabled button with affirmative promise in none/later.
    mutate(trace => {
      const none = shotOf(trace, "none");
      none.text += " " + nonePromise;
      none.page += " " + nonePromise;
    }, /沒有「公司可提供您申辦的服務」/);
    mutate(trace => {
      const later = shotOf(trace, "later");
      later.text += " " + laterPromise;
      later.page += " " + laterPromise;
    }, /沒有「公司可提供您申辦的服務」.*沒有「服務自 2099年2月1日」/);
    // Scoped text-only leak, empty/missing text or page, and enabled button.
    for (const name of ["none", "later"]) {
      mutate(trace => { shotOf(trace, name).text += " " + nonePromise; }, /沒有「公司可提供您申辦的服務」/);
      mutate(trace => { shotOf(trace, name).text = ""; }, /沒有「公司可提供您申辦的服務」/);
      mutate(trace => { delete shotOf(trace, name).text; }, /沒有「公司可提供您申辦的服務」/);
      mutate(trace => { shotOf(trace, name).page = ""; }, /沒有「公司可提供您申辦的服務」/);
      mutate(trace => { delete shotOf(trace, name).page; }, /沒有「公司可提供您申辦的服務」/);
      mutate(trace => { controlOf(shotOf(trace, name), "button", "確認承接").enabled = true; }, /停用 button:確認承接/);
    }
    // Positive case requirements on consented.
    mutate(trace => { controlOf(shotOf(trace, "consented"), "button", "確認承接").enabled = false; }, /可用 button:確認承接/);
    mutate(trace => { controlOf(shotOf(trace, "consented"), "text", "客戶同意新起始的證據 ID").value = ""; }, new RegExp(consentId));
    mutate(trace => { controlOf(shotOf(trace, "consented"), "text", "客戶同意新起始的證據 ID").value = "wrong-id"; }, new RegExp(consentId));
    mutate(trace => { shotOf(trace, "consented").texts[0].exposed = false; }, /看得到「公司可提供您申辦的服務/);
    mutate(trace => {
      const consented = shotOf(trace, "consented");
      consented.text += " " + blocked;
      consented.page += " " + blocked;
    }, /沒有「目前無法確認承接，暫不顯示承接通知。」/);
    // Codex2 #800 Finding 1: texts[] untouched while text/page preview contradicts or adds extra promise.
    const mar1Promise = "服務自 2099年3月1日 上午9:00（臺北） 起。";
    const consentedNotice = "公司可提供您申辦的服務，服務自 2099年2月1日 上午9:00（臺北） 起。";
    for (const name of ["none", "later"]) {
      mutate(trace => {
        const s = shotOf(trace, name);
        s.text = s.text.replace(blocked, mar1Promise);
        s.page = s.page.replace(blocked, mar1Promise);
      }, /看得到「目前無法確認承接，暫不顯示承接通知。」.*沒有「服務自」/);
      mutate(trace => { shotOf(trace, name).text = shotOf(trace, name).text.replace(blocked, mar1Promise); }, /看得到「目前無法確認承接/);
      mutate(trace => { shotOf(trace, name).page = shotOf(trace, name).page.replace(blocked, mar1Promise); }, /看得到「目前無法確認承接/);
      mutate(trace => {
        const s = shotOf(trace, name);
        s.text += " " + mar1Promise;
        s.page += " " + mar1Promise;
      }, /沒有「服務自」/);
    }
    mutate(trace => {
      const c = shotOf(trace, "consented");
      c.text = c.text.replace("2099年2月1日", "2099年3月1日");
      c.page = c.page.replace("2099年2月1日", "2099年3月1日");
    }, /看得到「公司可提供您申辦的服務，服務自 2099年2月1日/);
    mutate(trace => { shotOf(trace, "consented").text = shotOf(trace, "consented").text.replace("2099年2月1日", "2099年3月1日"); }, /看得到「公司可提供您申辦的服務/);
    mutate(trace => { shotOf(trace, "consented").page = shotOf(trace, "consented").page.replace("2099年2月1日", "2099年3月1日"); }, /看得到「公司可提供您申辦的服務/);
    for (const extra of [mar1Promise, "服務自約定條件完成後開始。", consentedNotice]) {
      mutate(trace => { shotOf(trace, "consented").text += " " + extra; }, /沒有額外承諾/);
      mutate(trace => { shotOf(trace, "consented").page += " " + extra; }, /沒有額外承諾/);
    }
    // Zero POST side effect across the capacity preview flow.
    mutate(trace => { trace.calls.push({ method: "POST", path: "/api/v1/applications/00000000-0000-4000-8000-000000000001/company-acceptance", status: 200 }); },
      /沒有送出命令/);

    // Cross-size and mixed run/attempt/old product SHA must be tool_error.
    const otherSize = sizes.find(item => item !== size);
    assert.equal(row("capacity", complete("capacity", otherSize), size).status, "tool_error");
    for (const change of [{ product: oldProduct }, { tool: "b".repeat(40) }, { run: "99" }, { attempt: "2" }]) {
      assert.equal(row("capacity", { ...complete("capacity", size), meta: { ...meta, ...change } }, size).status, "tool_error");
    }
  }
});

test("JS evaluate rejects missing, invalid, cross-size, cross-state, and semantically incompatible shot references", () => {
  const oldProduct = "23ea2716f75d9005f353707b8cdbd6fbc7df1f28";
  const digest = value => createHash("sha256").update(value).digest("hex");
  for (const size of sizes) {
    const [width] = size;
    const otherWidth = sizes.find(item => item !== size)[0];
    const bad = (mutate, id = "capacity") => {
      const trace = complete(id, size);
      mutate(trace);
      assert.equal(row(id, trace, size).status, "tool_error", `${id}-${width}: ${String(mutate)}`);
    };
    bad(trace => { delete trace.shots[0].file; });
    bad(trace => { trace.shots[0].file = ""; });
    bad(trace => { delete trace.shots[0].sha256; });
    bad(trace => { trace.shots[0].sha256 = "abc"; });
    bad(trace => { trace.shots[0].sha256 = "A".repeat(64); });
    bad(trace => { trace.shots[0].sha256 = "z".repeat(64); });
    bad(trace => { trace.shots[0].file = `capacity-${otherWidth}-none.png`; });
    bad(trace => { trace.shots[0].file = `denied-${width}-denied.png`; });
    bad(trace => { trace.shots[0].file = `capacity-${width}-later.png`; });
    bad(trace => { trace.shots[0].file = `layout-${PRODUCT}/S04.2-denied-${otherWidth}.png`; });
    bad(trace => { trace.shots[0].file = `layout-${oldProduct}/S04.2-denied-${width}.png`; });

    // Codex2 #800 Round-2 Repro #1: S04.3-termination layout image cannot stand in for capacity consented.
    bad(trace => { trace.shots[2].file = `layout-${PRODUCT}/S04.3-termination-${width}.png`; });
    bad(trace => {
      trace.shots[2].file = `layout-${PRODUCT}/S04.3-termination-${width}.png`;
      trace.shots[2].sha256 = digest("synthetic-termination-" + width);
    });
    // Incompatible layout images for capacity none/later/consented.
    for (const i of [0, 1, 2]) {
      for (const img of ["S04.2-denied", "S04.2", "S04.3-termination"]) {
        bad(trace => { trace.shots[i].file = `layout-${PRODUCT}/${img}-${width}.png`; });
      }
    }
    // Codex2 #800 Round-2 Repro #2 & mutual reuse across capacity steps.
    bad(trace => {
      trace.shots[2].file = trace.shots[0].file;
      trace.shots[2].sha256 = trace.shots[0].sha256;
    });
    bad(trace => {
      trace.shots[1].file = trace.shots[0].file;
      trace.shots[1].sha256 = trace.shots[0].sha256;
    });
    bad(trace => {
      trace.shots[2].file = trace.shots[1].file;
      trace.shots[2].sha256 = trace.shots[1].sha256;
    });
    // Own filename with duplicate sha256 from another step must also be tool_error.
    bad(trace => { trace.shots[2].sha256 = trace.shots[0].sha256; });
    bad(trace => { trace.shots[1].sha256 = trace.shots[0].sha256; });

    // Cross-phase dedup inside one state (intervening action occurred) must be tool_error.
    bad(trace => {
      trace.shots[1].file = trace.shots[0].file;
      trace.shots[1].sha256 = trace.shots[0].sha256;
    }, "signature");
    bad(trace => {
      trace.shots[1].file = trace.shots[0].file;
      trace.shots[1].sha256 = trace.shots[0].sha256;
    }, "outage");
    bad(trace => {
      trace.shots[2].file = trace.shots[0].file;
      trace.shots[2].sha256 = trace.shots[0].sha256;
    }, "changed");
    bad(trace => {
      trace.shots[2].file = trace.shots[0].file;
      trace.shots[2].sha256 = trace.shots[0].sha256;
    }, "consent");

    // Legal positive cases: compatible layout images and same-phase dedup.
    const shared = `layout-${PRODUCT}/S04.2-denied-${width}.png`;
    const denied = complete("denied", size);
    denied.shots[0].file = shared;
    assert.equal(row("denied", denied, size).status, "passed");

    const website = complete("website", size);
    website.shots[0].file = `layout-${PRODUCT}/S04.1-website-unknown-${width}.png`;
    assert.equal(row("website", website, size).status, "passed");

    const parallel = complete("parallel", size);
    parallel.shots[0].file = `layout-${PRODUCT}/S04.3-termination-${width}.png`;
    assert.equal(row("parallel", parallel, size).status, "passed");

    // Incompatible layout image for denied must be tool_error.
    bad(trace => { trace.shots[0].file = `layout-${PRODUCT}/S04.3-termination-${width}.png`; }, "denied");

    for (const [id, srcIdx, dstIdx] of [["undecided", 0, 1], ["changed", 0, 1], ["consent", 0, 1]]) {
      const trace = complete(id, size);
      trace.shots[dstIdx].file = trace.shots[srcIdx].file;
      trace.shots[dstIdx].sha256 = trace.shots[srcIdx].sha256;
      assert.equal(row(id, trace, size).status, "passed", `${id}-${width} same-phase dedup`);
    }

    // Same-state dedup with mismatched digest must be tool_error.
    const undecided = complete("undecided", size);
    undecided.shots[1].file = undecided.shots[0].file;
    undecided.shots[1].sha256 = "1".repeat(64);
    assert.equal(row("undecided", undecided, size).status, "tool_error");

    // undecided must NOT steal S04.2-denied layout image, whether alone or alongside denied.
    const thief = complete("undecided", size);
    thief.shots[0].file = shared;
    assert.equal(row("undecided", thief, size).status, "tool_error");
    const both = evaluate({ [`denied-${width}`]: denied, [`undecided-${width}`]: thief }, meta);
    assert.equal(both.find(item => item.key === `undecided-${width}`).status, "tool_error");
    assert.match(both.find(item => item.key === `undecided-${width}`).reason, /圖名不符/);
    assert.equal(both.find(item => item.key === `denied-${width}`).status, "passed");
  }
});

test("another state's observation cannot stand in for this one", () => {
  for (const id of Object.keys(plan)) {
    for (const from of Object.keys(plan)) {
      if (from === id) continue;
      assert.equal(row(id, complete(from)).status, "tool_error");
      assert.equal(row(id, { ...complete(from), id }).status, "tool_error", from + " wrong shot file as " + id);
      const renamed = { ...complete(from), id, shots: complete(from).shots.map(item => ({ ...item, file: `${id}-${sizes[0][0]}-${item.name}.png` })) };
      assert.equal(row(id, renamed).status, "failed", from + " as " + id);
    }
  }
});

test("a broken tool is told apart from a product that does not show the state", () => {
  const trace = complete("denied");
  trace.shots = [];
  assert.equal(row("denied", { ...trace, toolErrors: ["Error: browser closed"] }).status, "tool_error");
  assert.equal(row("denied", { ...trace, mismatch: "等到抽屜" }).status, "failed");
});

test("an unreadable observation fails every check instead of passing by absence", () => {
  const [want] = plan.payment.shots;
  assert.ok(Object.values(judge(want, {}, "contract-operator", plan.payment.route, sizes[0])).every(ok => ok === false));
});

test("synthetic answers never accept a command and name what they do not know", () => {
  const world = { progress: answers().find(([name]) => name === "SubscriptionProgress")[1] };
  const path = "/api/v1/subscriptions/applications/" + world.progress.application_id;
  assert.equal(respond(world, "POST", path), null);
  assert.equal(respond(world, "GET", path).body, world.progress);
  assert.equal(respond({ ...world, outage: true }, "GET", path).status, 503);
  assert.equal(respond(world, "GET", "/api/v1/unknown").unhandled, true);
});

test("only an enabled transfer after the pending application GET 200 proves S04.2 denied", () => {
  const trace = complete("denied");
  const review = trace.calls.find(call => call.path.endsWith("/company-acceptance"));
  assert.equal(review.method, "GET");
  assert.equal(review.status, 200);
  assert.match(trace.steps.at(-3), /GET .*company-acceptance 200/);
  assert.deepEqual(trace.steps.slice(-2), ["等到「轉授權角色接手」可用", "截圖 denied"]);
  for (const change of [{ status: 403 }, { method: "POST" }, { response: { ...review.response, version: 10 } }]) {
    assert.equal(row("denied", { ...trace, calls: [trace.calls[0], { ...review, ...change }] }).status, "failed");
  }
  trace.shots[0].controls = [{ kind: "button", name: "關閉", enabled: true }];
  assert.match(row("denied", trace).reason, /可用 button:轉授權角色接手/);
  assert.equal(row("denied", complete("denied", sizes[1])).status, "tool_error");
});

test("the operator waits for the correct response and enabled transfer before the shot", async () => {
  const events = [];
  const path = "https://synthetic.invalid" + plan.denied.reads.find(path => path.endsWith("/company-acceptance"));
  const dialog = {
    locator: selector => selector,
    getByRole(role, options) {
      assert.equal(role, "button");
      assert.deepEqual(options, { name: "轉授權角色接手", exact: true });
      return { and(selector) {
        assert.equal(selector, "button:enabled");
        return { waitFor: () => events.push("enabled") };
      } };
    },
  };
  const page = {
    locator: selector => selector === "dialog[open]" ? dialog : { waitFor() {} },
    goto() {},
    waitForResponse(match) {
      events.push("listen");
      const response = (url, method, status) => ({ url: () => url, request: () => ({ method: () => method }), status: () => status });
      assert.equal(match(response(path, "POST", 200)), false);
      assert.equal(match(response(path, "GET", 403)), false);
      assert.equal(match(response(path + "?transfer_id=other", "GET", 200)), false);
      assert.equal(match(response(path, "GET", 200)), true);
      return Promise.resolve().then(() => events.push("received"));
    },
    getByRole(role, options) {
      assert.equal(role, "button");
      assert.deepEqual(options, { name: "處理公司承接決定", exact: true });
      return { click: () => events.push("click") };
    },
  };
  for (const step of operations("denied", page)) {
    if (step.shot) events.push(step.shot);
    else await step.run();
  }
  assert.deepEqual(events, ["listen", "click", "received", "enabled", "denied"]);
});

test("the Python verdict rejects failed and missing observations in either size", () => {
  const traces = {};
  for (const size of sizes) for (const id of Object.keys(plan)) traces[`${id}-${size[0]}`] = complete(id, size);
  const check = (expected, product) => {
    const states = evaluate(traces, meta);
    const layout = sizes.map(size => ({ size: size.join("x"), status: "passed" }));
    const result = spawnSync(process.platform === "win32" ? "python" : "python3",
      ["-B", "-c", "import sys, json, run_subscription as r; sys.exit(r.verdict(json.load(sys.stdin)))"],
      { cwd: new URL(".", import.meta.url), encoding: "utf8", input: JSON.stringify({ tool_check: "passed", product_verdict: product, states, layout }) });
    assert.equal(result.stderr, "");
    assert.equal(result.status, expected);
  };
  check(0, "passed");
  traces["denied-1440"].shots[0].controls = [];
  check(1, "failed");
  traces["denied-1440"] = complete("denied");
  delete traces["denied-1280"];
  check(1, "incomplete");
  check(1, "passed");
});

test("a browser context loads the supplied build and keeps the actual response for each viewport", async t => {
  const { mkdtempSync, rmSync } = await import("node:fs");
  const { tmpdir } = await import("node:os");
  const { join } = await import("node:path");
  const out = mkdtempSync(join(tmpdir(), "s04-"));
  t.after(() => rmSync(out, { recursive: true, force: true }));
  const dist = join(out, "product", "dist");
  for (const size of sizes) {
    let route, receive, loaded, closed = false;
    const trace = { ...complete("auto", size), calls: [], shots: [], steps: [] };
    const request = async path => {
      const req = { url: () => "https://synthetic.invalid" + path, method: () => "GET", postData: () => null };
      await route({
        request: () => req, abort: async () => {},
        fulfill: async reply => {
          if (reply.path) loaded = reply.path;
          else receive({ request: () => req, status: () => reply.status, json: async () => reply.json });
        },
      });
    };
    const page = {
      on(name, fn) { if (name === "response") receive = fn; },
      route(pattern, fn) { route = fn; },
      async goto(url) {
        await request(new URL(url).pathname);
        await request(plan.auto.reads[0]);
      },
      locator: () => ({ waitFor() {} }), setDefaultTimeout() {},
      evaluate: async () => ({}), screenshot: async () => Buffer.from("synthetic"),
    };
    const browser = { newContext: async options => {
      assert.deepEqual(options.viewport, { width: size[0], height: size[1] });
      assert.equal(options.locale, "zh-TW");
      return { newPage: async () => page, close: async () => { closed = true; } };
    } };
    await observeState(trace, browser, dist, out, [], size);
    assert.deepEqual(trace.toolErrors, []);
    assert.equal(loaded, join(dist, "index.html"));
    assert.deepEqual(trace.calls, plan.auto.calls);
    assert.deepEqual(trace.steps, plan.auto.steps);
    assert.equal(closed, true);
  }
});

test("capture.take only reuses compatible layout images and same-phase shots", async t => {
  const { existsSync, mkdtempSync, rmSync } = await import("node:fs");
  const { tmpdir } = await import("node:os");
  const { join } = await import("node:path");
  const out = mkdtempSync(join(tmpdir(), "s04-dedup-"));
  t.after(() => rmSync(out, { recursive: true, force: true }));
  const dist = join(out, "product", "dist");
  const sameBytes = Buffer.from("identical-synthetic-png");
  const sameSha = createHash("sha256").update(sameBytes).digest("hex");
  const runCapture = async (id, layout) => {
    const size = sizes[0];
    const trace = { ...complete(id, size), calls: [], shots: [], steps: [] };
    const noopLocator = {
      waitFor: async () => {},
      click: async () => {},
      check: async () => {},
      fill: async () => {},
      and: () => noopLocator,
      first: () => noopLocator,
      getByRole: () => noopLocator,
      getByLabel: () => noopLocator,
      getByText: () => noopLocator,
      locator: () => noopLocator,
    };
    const page = {
      on() {},
      route() {},
      goto: async () => {},
      waitForResponse: async () => ({}),
      locator: () => noopLocator,
      getByRole: () => noopLocator,
      getByText: () => noopLocator,
      setDefaultTimeout() {},
      evaluate: async () => ({}),
      screenshot: async () => sameBytes,
    };
    const browser = { newContext: async () => ({ newPage: async () => page, close: async () => {} }) };
    await observeState(trace, browser, dist, out, layout, size);
    assert.deepEqual(trace.toolErrors, []);
    return trace;
  };
  const width = sizes[0][0];
  const wrongLayout = [{ file: `layout-${PRODUCT}/S04.3-termination-${width}.png`, sha256: sameSha }];
  const cap = await runCapture("capacity", wrongLayout);
  assert.deepEqual(cap.shots.map(item => item.file), [
    `capacity-${width}-none.png`,
    `capacity-${width}-later.png`,
    `capacity-${width}-consented.png`,
  ]);
  for (const file of cap.shots.map(item => item.file)) {
    assert.equal(existsSync(join(out, file)), true);
  }

  const deniedLayout = [{ file: `layout-${PRODUCT}/S04.2-denied-${width}.png`, sha256: sameSha }];
  const denied = await runCapture("denied", deniedLayout);
  assert.deepEqual(denied.shots.map(item => item.file), [`layout-${PRODUCT}/S04.2-denied-${width}.png`]);

  const undecided = await runCapture("undecided", deniedLayout);
  assert.deepEqual(undecided.shots.map(item => item.file), [
    `undecided-${width}-reason.png`,
    `undecided-${width}-reason.png`,
  ]);
});
