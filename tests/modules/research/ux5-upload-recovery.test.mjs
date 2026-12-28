// node --test tests/modules/research/ux5-upload-recovery.test.mjs
// Render the actual workbench and API client. Only HTTP responses and jsdom's
// missing native FileList/arrayBuffer support are supplied by this fixture.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = await import(pathToFileURL(require.resolve("vite")));
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".research-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir, lib: { entry: "src/features/research/ResearchWorkbench.tsx", formats: ["es"], fileName: () => "workbench.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { ResearchWorkbench } = await import(pathToFileURL(join(outDir, "workbench.js")));

const path = "/api/v1/review-cases/case";
const error = (status, code) => Response.json({ code, detail: "合成錯誤", correlation_id: "ref-1" }, { status });
function snapshot(n, extra = {}) {
  const versions = Array.from({ length: n }, (_, i) => ({
    id: "v" + (i + 1), version_number: i + 1, version: 5, state: "draft",
    created_at: "2026-12-01T02:00:00Z", artifact: { id: "file" + (i + 1), filename: "稿" + (i + 1) + ".md" },
    channel_texts: [{ channel: "legendflow", body: "原訊號" + (i + 1) }], reviews: [],
    change_summary: "修訂" + (i + 1), report_content_sha256: "sha" + (i + 1),
  })).reverse();
  return {
    review_case_id: "case", candidate_id: "source", assignee_id: "analyst", source_ref: { system: "合成" },
    source_artifact: { id: "original", filename: "來源.txt" }, versions,
    report: { id: "report", current_version_id: "v" + n, title: "合成研究" },
    selected_version_id: "v" + n, preview: "完整稿" + n, allowed_upload: true, allowed_reviews: [],
    comparison_base_asset_id: n > 1 ? "file" + (n - 1) : "original",
    comparison: { change_count: 1, before_sha256: "sha" + (n - 1), after_sha256: "sha" + n,
      lines: [{ before_line: 1, before: "配置 5%", after_line: 1, after: "配置 8%", changed_numbers: true }] },
    ...extra,
  };
}
const read = (n, extra, etag = n + 10) => Response.json(snapshot(n, extra), { headers: { ETag: '"' + etag + '"' } });
const created = () => Response.json(snapshot(2), { status: 201, headers: { ETag: '"12"' } });

async function mount(t, fetch) {
  const { window } = new JSDOM("<main></main>");
  const { document } = window;
  Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
  globalThis.FormData = class extends window.FormData {
    constructor(form) { super(form); this.file = form.elements.file?.files[0]; }
    get(name) { return name === "file" ? this.file : super.get(name); }
  };
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); });
  const posts = [], reads = [];
  const fetcher = async (url, options = {}) => {
    if (options.method === "POST") posts.push({ url, headers: options.headers, body: options.body });
    else reads.push(url);
    return fetch(url, options, posts.length, reads.length);
  };
  await act(() => app.render(createElement(ResearchWorkbench, { fetcher, caseId: "case" })));
  return { posts, reads };
}
const field = name => document.querySelector('[name="' + name + '"]');
const page = () => document.body.textContent;
const button = text => [...document.querySelectorAll("button")].find(b => b.textContent.includes(text));
async function click(text) {
  const target = button(text);
  assert.ok(target && !target.matches(":disabled"), text);
  await act(async () => target.click());
}
async function change(target, value) {
  await act(async () => {
    target.value = value;
    target.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
}
async function choose(content = "修訂配置 9%\r\n") {
  const input = field("file");
  Object.defineProperty(input, "files", { configurable: true, value: [new File([content], "修訂.md")] });
  await act(async () => input.dispatchEvent(new window.Event("change", { bubbles: true })));
}
async function fill(content) {
  field("change_summary").value = "補充假設";
  field("signal_text").value = "新訊號";
  await choose(content);
}
async function submit(form = field("file").form) {
  await act(async () => form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true })));
}
function retained() {
  assert.equal(field("change_summary")?.value, "補充假設");
  assert.equal(field("signal_text").value, "新訊號");
  assert.equal(field("file").files[0]?.name, "修訂.md");
}

test("invalid UTF-8 keeps the draft. A definite rejection permits correction, unchanged returns to review", async t => {
  const { posts } = await mount(t, (_, options, count) => options.method !== "POST" ? read(1)
    : count === 1 ? error(422, "RESEARCH_FILE_INVALID") : error(409, "RESEARCH_UNCHANGED"));
  await fill(Uint8Array.of(0xc3, 0x28));
  await submit();
  retained();
  assert.equal(posts.length, 0);
  assert.match(page(), /UTF-8.*重新選擇/);
  await choose();
  assert.equal(field("file").hasAttribute("aria-invalid"), false);
  await submit();
  assert.match(page(), /合成錯誤.*ref-1/);
  assert.doesNotMatch(page(), /結果未知/);
  retained();
  await choose("完整稿1");
  field("signal_text").value = "原訊號1";
  await submit();
  assert.match(page(), /無實質變更/);
  assert.doesNotMatch(page(), /基底版本過舊|結果未知/);
  assert.notEqual(posts[0].headers["Idempotency-Key"], posts[1].headers["Idempotency-Key"]);
  await click("返回原稿");
  assert.equal(posts.length, 2);
  assert.match(page(), /完整稿1/);
  assert.equal(field("change_summary").value, "");
});

for (const [status, code] of [[412, "RESEARCH_VERSION_STALE"], [409, "RESEARCH_BASE_MISMATCH"]]) {
  test(code + " compares against the original base and requires explicit confirmation and a separate submit", async t => {
    const { posts, reads } = await mount(t, (_, options, count, gets) =>
      options.method === "POST" ? (count === 1 ? error(status, code) : created()) : read(gets === 1 ? 1 : 2));
    await fill();
    await submit();
    retained();
    assert.match(page(), /基底版本過舊/);
    assert.match(page(), /基底 v1.*目前 v2/);
    assert.ok(reads.at(-1).includes("compare_from_asset_id=file1"));
    assert.ok(field("file").matches(":disabled"));
    await submit();
    assert.equal(button("重新套入"), undefined);
    await click("比較差異");
    assert.match(page(), /數值有變/);
    assert.match(page(), /原訊號1.*原訊號2/);
    await click("重新套入");
    retained();
    assert.equal(posts.length, 1);
    assert.ok(!field("file").matches(":disabled"));
    await choose("合併最新稿");
    await submit();
    assert.equal(posts.length, 2);
    assert.equal(posts[1].headers["If-Match"], '"12"');
    assert.notEqual(posts[1].headers["Idempotency-Key"], posts[0].headers["Idempotency-Key"]);
    assert.deepEqual(JSON.parse(posts[1].body), {
      base_version_id: "v2", filename: "修訂.md", content: "合併最新稿", change_summary: "補充假設", signal_text: "新訊號",
    });
  });
}

for (const loss of ["network", 408, 503]) {
  test("unknown " + loss + " keeps the original operation through a comparison refresh with a new ETag", async t => {
    const { posts } = await mount(t, (_, options, count, gets) => {
      if (options.method !== "POST") return read(gets === 1 ? 1 : 2);
      if (count > 1) return created();
      if (loss === "network") throw new TypeError("response lost");
      return error(loss, "TIMEOUT");
    });
    await fill();
    await submit();
    assert.match(page(), /結果未知/);
    assert.ok(field("file").matches(":disabled"));
    await submit();
    const compare = document.querySelectorAll("select")[1];
    await change(compare, "original");
    retained();
    assert.match(page(), /結果未知/);
    assert.equal(posts.length, 1);
    await click("恢復原筆上傳");
    assert.equal(posts.length, 2);
    assert.equal(posts[0].url, path + "/research-versions");
    assert.equal(posts[0].headers["If-Match"], '"11"');
    assert.ok(posts[0].headers["Idempotency-Key"]);
    assert.equal(JSON.parse(posts[0].body).base_version_id, "v1");
    assert.deepEqual(posts[1], posts[0]);
    assert.doesNotMatch(page(), /結果未知/);
    assert.equal(field("change_summary").value, "");
    assert.match(page(), /完整稿2/);
  });
}

test("an ordinary refresh cannot lose an unresolved request, and loss of access clears it", async t => {
  const { posts, reads } = await mount(t, (_, options, count, gets) => {
    if (options.method === "POST") throw new TypeError("response lost");
    return gets < 3 ? read(1, {}, gets + 10) : error(404, "RESEARCH_SOURCE_NOT_FOUND");
  });
  await fill();
  await submit();
  await change(document.querySelectorAll("select")[1], "original");
  assert.equal(reads.length, 2);
  retained();
  await change(document.querySelectorAll("select")[1], "");
  assert.equal(field("file"), null);
  assert.equal(button("恢復原筆上傳"), undefined);
  assert.doesNotMatch(page(), /完整稿1|補充假設/);
  assert.equal(posts.length, 1);
});

for (const review of [true, false]) {
  test((review ? "review" : "scope") + " still retries the same command and reloads on 412", async t => {
    const roles = review ? { allowed_reviews: ["professional"] } : { allowed_publication_scope: true };
    const { posts, reads } = await mount(t, (_, options, count) => options.method !== "POST"
      ? read(1, { ...roles, allowed_upload: false }) : count === 1 ? error(503, "UNAVAILABLE") : error(412, "STALE"));
    assert.equal(field("file"), null);
    const form = document.querySelector("form");
    if (review) {
      await change(form.querySelector("select[required]"), "return");
      field("note").value = "補充來源";
    } else {
      field("rationale").value = "更新依據";
      field("policy_id").value = "00000000-0000-0000-0000-000000000001";
      field("policy_version").value = "1";
      field("service_codes").value = "SYNTHETIC";
      field("restriction_policy_version").value = "2";
    }
    await submit(form);
    assert.equal(posts[0].url, path + "/research-versions/v1/" + (review ? "review" : "publication-scope"));
    assert.equal(posts[0].headers["If-Match"], review ? '"5"' : '"11"');
    assert.ok(posts[0].headers["Idempotency-Key"]);
    assert.ok(form.querySelector("fieldset").disabled);
    await click(review ? "重試同一筆覆核" : "重試同一筆範圍確認");
    assert.deepEqual(posts[1], posts[0]);
    assert.equal(reads.length, 2);
    assert.match(page(), /版次已更新/);
  });
}

test("a downloaded historical revision cannot silently become the current upload base", async t => {
  const { posts, reads } = await mount(t, url => {
    if (url.endsWith("/research-artifacts/file1")) return new Response("完整稿1");
    if (url.endsWith("/research-artifacts/file2")) return new Response("完整稿2");
    if (url.includes("version_id=v1")) return read(2, { selected_version_id: "v1", preview: "完整稿1", allowed_upload: false }, "100000000000000012");
    return read(2);
  });
  // jsdom cannot save a native download. The real download request still runs.
  window.HTMLAnchorElement.prototype.click = () => {};
  await click("下載目前預覽");
  await change(document.querySelector("select"), "v1");
  assert.match(page(), /完整稿1/);
  await click("下載目前預覽");
  assert.equal(reads.at(-1), path + "/research-artifacts/file1");
  await change(document.querySelector("select"), "v2");
  assert.match(page(), /完整稿2/);
  assert.match(page(), /基底 v1.*目前 v2/);
  assert.ok(field("file").matches(":disabled"));
  await submit();
  assert.equal(posts.length, 0);
  await click("比較差異");
  await click("重新套入");
  assert.ok(!field("file").matches(":disabled"));
  assert.equal(posts.length, 0);
});

test("a failed comparison read keeps inputs but never confirms a different base", async t => {
  const { posts } = await mount(t, (url, options, count, gets) => {
    if (options.method === "POST") return error(412, "RESEARCH_VERSION_STALE");
    if (gets === 1) return read(1);
    if (gets === 2) return error(503, "UNAVAILABLE");
    return read(3, url.includes("compare_from_asset_id=file1") ? { comparison_base_asset_id: "file1" } : {});
  });
  await fill();
  await submit();
  await click("重新載入");
  retained();
  assert.equal(button("重新套入"), undefined);
  assert.ok(field("file").matches(":disabled"));
  await click("比較上傳基底");
  await click("比較差異");
  assert.match(page(), /基底 v1.*目前 v3/);
  await click("重新套入");
  retained();
  assert.equal(posts.length, 1);
});

test("a recovery that meets a version race must compare before starting another operation", async t => {
  const { posts } = await mount(t, (url, options, count, gets) => {
    if (url.endsWith("/research-artifacts/original")) return new Response("原稿");
    if (options.method !== "POST") return read(gets === 1 ? 1 : 2);
    return count === 1 ? error(408, "TIMEOUT") : error(412, "RESEARCH_VERSION_STALE");
  });
  window.HTMLAnchorElement.prototype.click = () => {};
  await fill();
  await submit();
  await click("下載原研究文件");
  await click("恢復原筆上傳");
  assert.equal(posts.length, 2);
  assert.deepEqual(posts[1], posts[0]);
  retained();
  assert.doesNotMatch(page(), /結果未知/);
  assert.match(page(), /基底 v1.*目前 v2/);
  assert.ok(field("file").matches(":disabled"));
  await click("比較差異");
  await click("重新套入");
  assert.equal(posts.length, 2);
  retained();
});
