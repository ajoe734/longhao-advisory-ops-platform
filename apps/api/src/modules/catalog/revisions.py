"""UC-02-B: what changed between two revisions, and which evidence a revision still lacks.

These are pure comparisons of frozen snapshots. They recommend a classification.
Research may raise it, never lower it.
"""

from __future__ import annotations

from typing import Any


ROUTINE = "routine_snapshot"
DESCRIPTION = "description_correction"
MATERIAL = "material_change"

# A change here can alter suitability or what the contract promised.
_MATERIAL_FIELDS = (
    ("legal_entity", "external_id"), ("legal_entity", "legal_name"), ("legal_entity", "jurisdiction"),
    ("pool", "external_id"), ("agent", "external_id"),
    ("portfolio", "strategy_category"), ("portfolio", "market"),
    ("risk_snapshot", "risk_level"), ("client_description", "risk_disclosure_version"),
    ("display_rights", "evidence_ref"),
)
_DESCRIPTION_FIELDS = (("portfolio", "display_name"), ("client_description", "version"), ("client_description", "text"))


def _changed(before: dict[str, Any], after: dict[str, Any], fields: tuple[tuple[str, str], ...]) -> list[str]:
    return [
        f"{entity}.{name}" for entity, name in fields
        if (before.get(entity) or {}).get(name) != (after.get(entity) or {}).get(name)
    ]


def material_changes(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    return _changed(before, after, _MATERIAL_FIELDS)


def classify(
    before: dict[str, Any], after: dict[str, Any], *, received: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Compare a revision with the one it would replace.

    ``received`` is the snapshot ``before`` was first received as. Pantheon keeps
    sending its own text after staff corrected the client description, so repeating
    that text is not a new change.
    """
    material = material_changes(before, after)
    description = _changed(before, after, _DESCRIPTION_FIELDS)
    if description and received is not None and not _changed(received, after, _DESCRIPTION_FIELDS):
        description = []
    if received is not None and material == ["client_description.risk_disclosure_version"] and not _changed(
        received, after, (("client_description", "risk_disclosure_version"),),
    ):
        material = []
    if material:
        return MATERIAL, material + description
    return (DESCRIPTION, description) if description else (ROUTINE, [])


def performance_supported(snapshot: dict[str, Any]) -> bool:
    """A return may only be presented as a real result with its fee basis and trade evidence."""
    performance = snapshot["performance_snapshot"]
    return bool(performance.get("verified") and performance.get("fee_basis") and performance.get("trade_evidence_ref"))


def missing_evidence(snapshot: dict[str, Any]) -> list[str]:
    """What the source still owes before anyone may approve it for customers."""
    performance = snapshot["performance_snapshot"]
    return [
        name for name, value in (
            ("display_rights", snapshot.get("display_rights")),
            ("performance_fee_basis", performance.get("fee_basis")),
            ("performance_trade_evidence_ref", performance.get("trade_evidence_ref")),
        ) if not value
    ]
