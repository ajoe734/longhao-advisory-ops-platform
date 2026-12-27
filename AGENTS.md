# LongGood development instructions

## Mission and scope

Build all fourteen modules defined in `docs/01-product-scope.md`. The requested delivery is the complete operations platform. Start fourteen independent workstreams against the published contracts; integration dependencies must not be turned into serial development gates. Do not relabel the delivery as an MVP or omit finance, AML/CFT, CRM, commission, support or audit.

Read `docs/00-document-index.md`, `agents/PARALLEL_DEVELOPMENT.md` and your task packet before implementation. Latest explicit user decisions take precedence. Record unresolved business choices in `docs/18-decision-register.md`; implement configurable behavior and tests without pretending it is approved for production.

## External boundaries

LegendFlow owns the customer website. Pantheon owns research, Persona and its own trading pools. Agora/Servant supplies research conversations and revisions. Implement adapters only. Their proposed integration endpoints are local contract proposals until a pinned external implementation passes provider contract tests.

## Working agreement

- Use one worktree/branch per module, based on the common contract baseline. Follow the paths in the task packet. Do not reset another agent's work.
- API schemas, event schemas, core migration files, shared UI, lockfiles and CI have explicit stewards. Propose changes through the integration coordinator; merge compatible additions promptly while other modules continue against mocks.
- Business state changes require authenticated command handlers, server-side authorization, expected version, idempotency and audit/outbox atomicity. Database access follows module ownership.
- Customer signature precedes due diligence; company acceptance, effective contract and entitlement are distinct.
- Only an authorized professional may approve/sign a report. A verified final signature causes a deterministic authorized publication service to publish automatically. LLM agents cannot sign, approve or invoke publication authority; this does not prohibit system automation after approval.
- Preserve the exact report, recommendation, approved channel text and audience policy digest. A material revision requires a new review/signature version. Do not backdate research to a Persona trade.
- Do not award commission for assignment alone, nor equate missing weekly contact with seven days of lapsed service. Use versioned policy and finance-confirmed inputs.
- Do not send messages to real clients, initiate real payments/refunds, change production access or launch production integrations from test code. Tests use synthetic identities and fake providers.
- This is a public repository: no real PII, KYC, AML case data, source internal PDFs, secrets, signed private certificates or live payment/card details.

## Completion evidence

Provide changed paths, exact base/head, commands and actual test results, contract compatibility, migration evidence, screen states, negative paths, remaining production settings and implementation status. A mock success is not an external integration pass. A specification pass is not a completed product. Do not close issues #1–#14 solely because documentation has been written.

## Shared delivery gate

All fourteen modules, required end-to-end scenarios, authorization isolation, accounting reconciliation, commission reversals, signature/publication evidence and recovery drills must pass before full release. Partial PR merging is permitted to reduce conflicts; it does not shrink the committed scope.

## Explicit external-repository restriction

The user expressly forbids modifying Pantheon or LegendFlow. Work only in this operations-platform repository: integration specifications, mocks and local adapters are permitted. Do not create commits, PRs, issues requesting implementation, deployments or configuration changes in those external projects. Read-only source inspection is permitted when needed to map contracts. Record unavailable external endpoints as adapter gaps; do not implement them inside the external repositories. The same separation applies to Agora/Servant.

## Other project hosts

User instruction (2026-12-26): the five project hosts can log in to each other (`ssh drts`, `ssh longhao`, `ssh travel`, `ssh oday`, `ssh pantheon`). Being able to log in is not permission to change another project.

- On another project's host, only read, and only what the current task needs: code, cards, progress, logs and host status. Do not read or copy credentials, keys, tokens, `.env` files or personal data.
- To get something changed there, first look for an existing card on that project's board. If there is none, open one with that project's own board command and state the problem, the evidence, and the requesting project and task. That project assigns, implements, reviews and accepts the work under its own rules.
- Apart from opening that card, change nothing there: no files, branches, PRs, existing cards, configuration, services or data, and do not start or stop its workers.
- This applies to the Supervisor and every worker, including commands run through a third host. Only an explicit user instruction that names the project and the action is an exception. Where two rules differ, the stricter one applies.
- The external-repository restriction above still applies in full: for Pantheon and LegendFlow, reading is the only thing allowed and no card may be opened there. Report the need to the user instead.

## Choosing owners and reviewers

User instruction (2026-12-26): how to choose is a lasting rule and belongs here. Which account to use first changes often and does not.

- Choose an owner by the current priority order. The Supervisor reads it every round from `temporary-rules.json` in its state directory on this host. Each entry there has an expiry time and stops applying by itself. When there is no current entry, no account is preferred.
- Skip an account that has no free slot, is paused or out of quota, has no confirmed health, cannot push, may not hold the role, or already failed on the same defect. Take the next one. Do not hold work back to wait for a preferred account.
- Do not reassign a card only to follow the order once it is queued for dispatch, running, in review, in acceptance or approved, and never interrupt a worker for it.
- When choosing, take the owner and the reviewer from different model families whenever another family has capacity. Claude and Claude2 are one family, Codex and Codex2 are one family, Antigravity and Antigravity2 are one family. This project's own review-independence checks still apply. Existing valid assignments stay as they are.
- Do not write account names, quota status or a priority order into this section.
