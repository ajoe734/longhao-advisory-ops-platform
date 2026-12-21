# Subscription progress initial-load recovery draft

Recovered from the Supervisor workspace. Original draft notes follow.
Base: `848e0e3baa067b5a76df39090d689dec351228a2`. Changes are uncommitted drafts.

`ProgressPanel.tsx` returned before rendering the retry button when the initial
GET failed. The error branch now renders the existing error and a GET-only retry
button. Successful progress rendering and command handlers retain their existing
path. The existing effect cleanup prevents a late response for an earlier
application from restoring its data.

Changed paths:

- `apps/admin/src/features/subscriptions/ProgressPanel.tsx`
- `tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs`
- `tests/modules/contracts_entitlements/ux5-progress-load-recovery.md`

Validation on this draft with Node v22.23.5 and installed admin dependencies:

```sh
node tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs
apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.app.json --tsBuildInfoFile /tmp/longhao-subscription-supervisor-app.tsbuildinfo
apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.node.json --tsBuildInfoFile /tmp/longhao-subscription-supervisor-node.tsbuildinfo
git diff --check
```

The plain Node command executed three named cases: 3 passed, 0 failed, 0 skipped.
Member and staff each recover after two synthetic 503 responses; all three
requests are GET without body or idempotency key. An application change ignores
the old pending response and preserves the existing staff 404 behavior. The two
TypeScript commands and diff check exited zero. With the original single-line
early return restored temporarily, all three cases failed and Node exited 1;
the draft was restored afterward.

The standard `npm run typecheck --prefix apps/admin` could not write incremental
cache files through the read-only dependency link. The commands above redirect
only that cache into `/tmp`. The dependency link is removed after validation.
In this environment `node --test` returned a file-level pass without the three
named cases; that result is excluded. Run the explicit plain Node command and
require all three named cases in the receipt.

Handoff: continue the existing UX5-SUBSCRIPTION development line after
UX5-SUBSCRIPTION-DEV (`f1a83913ca8fbf06055d6e2a60c9ea3d2fd6dfcc`). The prior
delivery contained diagnostics only; this draft changes the product path.
The native manager must resolve the existing PRICING file-scope admission and
verify a single writer before assigning incorporation. Compare these three
drafts against the normally synchronized candidate; preserve any newer work.
Have the assigned owner incorporate the minimal diff into its isolated branch,
run the named tests and affected subscriptions regression, then submit a fresh
candidate for independent review and CI. Do not copy local dependencies.

No API, event, RBAC, database or migration change. Synthetic fetch and jsdom
prove component behavior only. No candidate/head, hosted CI, browser layout,
Windows Edge evidence, independent review, merge or operational acceptance is
claimed. Parent dependencies, company-policy decisions and all UC-04 acceptance
requirements remain in force.
