"""Shared preservation classification for reviewed derivatives.

Classification of warnings and consistency checks for reviewed derivatives.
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


def verify_reviewed_classification(source: str, reviewed_class: str, warnings: list[str]) -> None:
    """Require a publishable classification to agree with its disclosures."""
    if reviewed_class != classify_preservation(warnings=warnings):
        raise ValueError(
            'Reviewed preservation class does not match warnings: ' + source
        )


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
