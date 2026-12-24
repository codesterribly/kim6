"""Shared preservation classification for reviewed derivatives.

Presentation classification only. Does not authorize publication,
change approval plans, or suppress validation failures.
"""

FULL = "Ready"
PARTIAL = "Partial"
BLOCKED = "Blocked"


def classify_preservation(*, blocked=False, warnings=()):
    """Return the A04A-010 preservation class from normalized flags."""

    if blocked:
        return BLOCKED

    if warnings:
        return PARTIAL

    return FULL


def classify_row(row):
    """Return the preservation class of a completed Review Changes row."""

    if row.problems:
        return BLOCKED

    if row.properties.get("_cancelled"):
        return None

    # Existing planning warnings are treated conservatively:
    # any actionable entry with a warning is Partial.
    # Future typed warning provenance may distinguish purely
    # informational notices without changing this contract.
    return classify_preservation(blocked=False, warnings=row.warnings)
