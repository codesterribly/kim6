"""Shared preservation classification for reviewed derivatives.

Presentation classification only. Does not authorize publication,
change approval plans, or suppress validation failures.
"""

from collections import Counter

FULL = "Ready"
PARTIAL = "Partial"
BLOCKED = "Blocked"

PRESERVATION_CLASSES = (FULL, PARTIAL, BLOCKED)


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
    if row.warnings:
        return PARTIAL

    return FULL


def classification_counts(rows):
    counts = Counter({name: 0 for name in PRESERVATION_CLASSES})

    for row in rows:
        classification = classify_row(row)

        if classification is not None:
            counts[classification] += 1

    return counts
