"""Tenant-bound matching cohorts and signed Decision evidence."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from hashlib import sha256

from .domain import Dataset, Evidence, Sample, ZERO


def matching(workspaces, subscriptions, tenant, period, acceptance):
    rows = []
    versions = set()
    for customer, workspace in workspaces.items():
        runs = [run for run in workspace.runs if period.contains(run.evaluated_at) and run.decision.valid_evaluation]
        if not runs:
            continue
        versions.update(run.decision.rule_version for run in runs)
        evidence = [Evidence("M03", "matching_assessment", run.decision.assessment_ref, run.evaluated_at,
                             f"{run.decision.rule_version}@{run.version}") for run in runs]
        if not acceptance:
            rows.append(Sample(evidence[0].id, runs[0].evaluated_at,
                               Decimal(int(any(run.decision.eligible for run in runs))), Decimal(1), tuple(evidence)))
            continue

        # One recommendation per member, portfolio and cohort, even after re-evaluation.
        recommended = defaultdict(list)
        for run, ref in zip(runs, evidence, strict=True):
            for portfolio in run.decision.eligible:
                recommended[run.cohort, portfolio].append(ref)
        accepted = {}
        for handoff in workspace.handoffs.values():
            if handoff.run not in runs:
                continue
            app_id = subscriptions.handoffs.get((tenant, customer, handoff.id))
            key = tenant, app_id
            selection = subscriptions.records.get(key)
            sync = subscriptions.sync.get(key, {})
            receipt = sync.get("receipt")
            if (not selection or selection.customer_id != customer or selection.handoff_id != handoff.id
                    or selection.evaluation_version != handoff.run.version or sync.get("state") != "acknowledged"
                    or not receipt or receipt["application_id"] != app_id or not receipt["entitlement_ids"]):
                continue
            at = datetime.fromisoformat(receipt["received_at"])
            if not handoff.run.evaluated_at <= at <= period.as_of:
                continue
            for portfolio in set(handoff.portfolio_refs).intersection(receipt["portfolio_refs"]):
                accepted[handoff.run.cohort, portfolio] = Evidence("M02", "subscription_receipt", app_id, at,
                                                                  str(handoff.run.version))
        for key, refs in recommended.items():
            cohort, portfolio = key
            identifier = sha256(f"{customer}/{cohort}/{portfolio}".encode()).hexdigest()
            refs.append(Evidence("M03", "recommended_portfolio", portfolio, refs[0].at, cohort))
            if key in accepted:
                refs.append(accepted[key])
            rows.append(Sample(identifier, refs[0].at, Decimal(int(key in accepted)), Decimal(1), tuple(refs), cohort))
    return Dataset("m03/m02:" + ("+".join(sorted(versions)) or "matching-v1"), tuple(rows))
