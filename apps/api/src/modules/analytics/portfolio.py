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


def decisions(cases, versions, signatures, publications, period, basis):
    """Count a decision once, using its first verified signature / first formal publication."""
    signed = defaultdict(list)
    published = defaultdict(list)
    for report in versions:
        scope = report.decision_scope
        if not scope:
            continue
        case = cases.get(scope["decision_case_id"])
        if not case or case.received_at > period.as_of:
            continue
        signature = signatures.get(report.signature_id)
        valid = (case.candidate_id == report.source_candidate_id
                 and scope["event_id"] == case.event["event_id"]
                 and scope["event_sha256"] == case.event["payload_sha256"]
                 and scope["portfolio_ref"] == case.source.portfolio_ref
                 and signature is not None and signature.report_version_id == report.id
                 and signature.bundle_sha256 == report.bundle_manifest_sha256
                 and signature.content_sha256 == report.report_content_sha256
                 and signature.verified_at <= period.as_of
                 and datetime.fromisoformat(case.event["decided_at"]) <= signature.signed_at <= period.as_of)
        if valid:
            signed[case.id].append((signature.signed_at, report.id, signature.id))
        for publication in publications.get(report.id, ()):
            if publication.published_at and publication.published_at <= period.as_of:
                linked = bool(valid and publication.signature_id == signature.id
                              and signature.verified_at <= publication.published_at
                              and report.valid_from <= publication.published_at < report.valid_until)
                published[case.id].append((publication.published_at, report.id, publication.id, linked))

    rows = []
    for case in cases.values():
        started = datetime.fromisoformat(case.event["decided_at"])
        if case.received_at > period.as_of:
            continue
        refs = [Evidence("M05", "decision_event", case.event["event_id"], started, str(case.event["event_version"]))]
        if basis:
            if not published[case.id]:
                continue
            at, report, publication, linked = min(published[case.id])
            if not period.contains(at):
                continue
            refs.extend((Evidence("M07", "report_version", report, at, report),
                         Evidence("M08", "publication", publication, at, report)))
            rows.append(Sample(case.id, at, Decimal(int(linked)), Decimal(1), tuple(refs)))
        elif period.contains(started):
            if signed[case.id]:
                at, report, signature = min(signed[case.id])
                refs.append(Evidence("M07", "verified_signature", signature, at, report))
                minutes = Decimal(str((at - started).total_seconds())) / 60
                rows.append(Sample(case.id, started, minutes, Decimal(1), tuple(refs)))
            else:
                rows.append(Sample(case.id, started, ZERO, ZERO, tuple(refs), state="pending"))
    return Dataset("m05/m07/m08-decision-scope-v1", tuple(rows))
