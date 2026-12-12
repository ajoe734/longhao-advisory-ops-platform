import assert from "node:assert/strict";
import test from "node:test";
import { MemberPortfolioApi, MemberWorkspaceError } from "../src/features/member_portfolio/api.ts";

test("the workbench loads member references and writes the exact shown workspace version", async () => {
  const calls = [];
  const fakeFetch = async (url, options) => {
    calls.push({ url, options });
    return Response.json({ version: 4 });
  };
  const api = new MemberPortfolioApi(fakeFetch);
  const contract = "9d4b028d-9869-422c-8268-412424d707ac";
  const decision = "afc8eb63-7fb3-4af9-b608-e9de53e302ee";
  const row = await api.get(contract);
  const path = `/decisions/${decision}/adoption-reports`;
  await api.mutate(contract, path, row.version, "same-request-001", { adoption: "adopted", executed_at: null });
  assert.equal(calls[0].url, `/api/v1/member-portfolio-workspaces/${contract}`);
  assert.equal(calls[1].url, `${calls[0].url}${path}`);
  assert.deepEqual(calls[1].options.headers, {
    "Content-Type": "application/json", "If-Match": '"4"', "Idempotency-Key": "same-request-001",
  });
  assert.deepEqual(JSON.parse(calls[1].options.body), { adoption: "adopted", executed_at: null });
});

test("server refusal stays actionable rather than turning into an empty workspace", async () => {
  const api = new MemberPortfolioApi(async () => Response.json({ code: "STALE_AGGREGATE_VERSION" }, { status: 412 }));
  await assert.rejects(() => api.get("synthetic"), (error) => (
    error instanceof MemberWorkspaceError && error.status === 412 && error.code === "STALE_AGGREGATE_VERSION"
  ));
});
