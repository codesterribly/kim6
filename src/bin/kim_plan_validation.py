"""Headless validation of the shared invocation-private review plan format."""
import hashlib
import json
import os
from typing import Any, Literal, Required, TypedDict

from kim_destination import DestinationEntry, verify_entry
from kim_process import identity, trace_span
from kim_review_classification import verify_reviewed_classification


class BasePlanEntry(DestinationEntry, total=False):
    """Shared planning entry dictionary; workflows extend with operation fields."""

    rows: list[Any]
    args: list[str]
    metadata_format: str
    skip_reason: str
    preservation_class: Literal["Ready", "Partial", "Blocked"]
    preservation: dict[str, Any]
    action: str
    method: Literal["lossless", "preserved", "reencode"]
    method_summary: str
    method_reason: str
    exif_orientation: Any
    atime_ns: int
    preview_source: dict[str, Any]


class ExcludedPlanEntry(TypedDict, total=False):
    """Excluded, skipped, or blocked source recorded alongside active entries."""

    source: str
    identity: list[int]
    status: Literal["skip", "error"]
    reason: str
    collision_skip: bool


class ReviewPlan(TypedDict, total=False):
    """Invocation-private review data. Validation alone does not grant approval."""

    operation: str
    policy: Literal["create", "overwrite"]
    total: int
    config: dict[str, Any]
    entries: Required[list[BasePlanEntry]]
    excluded_entries: list[ExcludedPlanEntry]
    destination: str
    preservation_digest: str
    approved_targets_digest: str


def verify_dependencies(plan: ReviewPlan) -> None:
    config = plan.get('config') or {}

    if config.get('kind') in (
        'reference-to-exif',
        'reference-to-file',
    ):
        reference = config.get('reference_path')

        if (
            not reference
            or not os.path.isabs(reference)
            or os.path.islink(reference)
        ):
            raise ValueError(
                'Reference must be a regular local image file.'
            )

        selected = {
            entry['source'] for entry in plan['entries']
        }

        if reference not in selected and any(
            entry.get('target') == reference
            for entry in plan['entries']
        ):
            raise ValueError(
                'A separate reference cannot be an output target.'
            )

        if identity(reference) != config.get('reference_identity'):
            raise ValueError(
                'Reference image changed after preview. '
                'Review again.'
            )

    if plan.get('operation') == 'location':
        from kim_location import verify_dependencies as verify_location
        verify_location(plan)


class PreservationDigestRecord(TypedDict):
    """Canonical per-entry preservation fields bound into approval digests."""

    source: str | None
    preservation_class: str | None
    warnings: list[str]


def preservation_approval_digest(plan: ReviewPlan) -> str:
    """Hash reviewed preservation classifications and warning disclosures."""
    frozen: list[PreservationDigestRecord] = [
        {
            'source': entry.get('source'),
            'preservation_class': entry.get('preservation_class'),
            'warnings': list(entry.get('warnings') or ()),
        }
        for entry in plan.get('entries', ())
    ]
    return hashlib.sha256(
        json.dumps(frozen, sort_keys=True).encode('utf-8')
    ).hexdigest()


def approved_targets_digest(plan: ReviewPlan) -> str:
    """Hash the exact ordered source-to-target bindings for active entries."""
    frozen = [
        {
            'source': entry.get('source'),
            'target': entry.get('target'),
        }
        for entry in plan.get('entries', ())
    ]
    return hashlib.sha256(
        json.dumps(frozen, sort_keys=True).encode('utf-8')
    ).hexdigest()


@trace_span("review.validation", detail=False)
def verify_plan(plan: ReviewPlan) -> None:
    """Revalidate reviewed inputs without authorizing or publishing outputs."""
    entries = plan.get('entries')
    if not isinstance(entries, list):
        raise ValueError('Expected a reviewed entry list.')
    if not entries:
        raise ValueError('No selected images.')
    if any(not isinstance(entry, dict) for entry in entries):
        raise ValueError('Invalid reviewed entry.')
    verify_dependencies(plan)
    if 'preservation_digest' in plan:
        if plan['preservation_digest'] != preservation_approval_digest(plan):
            raise ValueError(
                'Approved preservation disclosures or classification changed; '
                'review a fresh plan.'
            )
    if 'approved_targets_digest' in plan:
        if plan['approved_targets_digest'] != approved_targets_digest(plan):
            raise ValueError(
                'Approved output filename or destination changed; '
                'review a fresh plan.'
            )
    for entry in entries:
        if (
            plan.get('operation') == 'compress'
            and entry.get('status') == 'skip'
        ):
            if (
                plan.get('config', {}).get('collision_policy') != 'skip'
                or entry.get('target')
                or 'publication' in entry
                or 'destination' in entry
                or not entry.get('skip_reason')
                or identity(entry['source']) != entry.get('identity')
            ):
                raise ValueError('Invalid skipped Compression entry.')
            continue

        verify_entry(entry)
        if 'preservation_class' in entry:
            verify_reviewed_classification(
                entry['source'], entry['preservation_class'], entry.get('warnings') or [],
            )
