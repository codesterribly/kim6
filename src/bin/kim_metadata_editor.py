#!/usr/bin/env python3
"""Standalone KIMng metadata editor.

Descriptive edits use mandatory combined review and protected,
create-only publication. Inspection and drafting remain read-only.
"""
from __future__ import annotations

from kim_ui import information_heading, information_warning, information_panel
from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

from kim_dialog_buttons import style_button, style_button_box
from kim_translation import N_, tr, trc, trn

from dataclasses import dataclass
from pathlib import Path
import json
import signal
import sys

try:
    from PySide6.QtCore import Qt, QThread, Signal, QTimer, QSize, QLocale, QSignalBlocker, QEvent, QItemSelectionModel
    from PySide6.QtGui import QImage, QPixmap, QIcon, QAction
    from PySide6.QtWidgets import (
        QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout,
        QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
        QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
        QScrollArea, QVBoxLayout, QWidget, QTreeWidget, QTreeWidgetItem,
        QGroupBox, QToolButton, QFrame, QCheckBox, QAbstractItemView,
        QSizePolicy, QTabWidget, QTableView, QHeaderView, QProgressBar, QStyle,
    )
except ModuleNotFoundError as exc:
    if exc.name and exc.name.startswith("PySide6"):
        print(tr("KIMng Metadata Editor requires PySide6. Install the KIMng Qt runtime and try again."), file=sys.stderr)
        raise SystemExit(2) from exc
    raise

from kim_metadata_reader import MetadataEntry, MetadataRecord, read_metadata, value_text, _source_path, _select_fields
from kim_process import inspection_context
from kim_location import proposal_problem, editor_gps_description
from kim_metadata_gps_actions import (gps_field, is_gps_entry, add_field_controls,
    GPSActionDelegate, GPSField, dispatch, field_actions)
from kim_metadata_sources import (
    MetadataSourcePreferences, MetadataRepresentation, TargetIdentity,
    SOURCE_PRIORITY_DEFAULT, OVERVIEW_DEFAULTS, metadata_representations, index_metadata_representations,
    ordered_representations, preferred_entry, preferred_representation, OverviewPreferences, overview_source,
    kimng_simple_field_label, metadata_alternatives, InspectionCache, _file_stamp, _record_stamp, _record_bytes,
)

from kim_metadata_inspection_ui import (
    ListThumbnails, MetadataDetailsDialog, MetadataOverview, MetadataWorker as InspectionWorker,
    OverviewFieldsDialog, OverviewSection, PinDelegate, PreviewLabel, PreviewWorker,
    TagFilterWorker, TagModel,
)


def kimng_source_display_text(value):
    """Remove redundant embedded-image wording in UI text."""
    text = str(value)
    return (
        text.replace(', Embedded image', '')
        .replace('Embedded image, ', '')
        .replace('Embedded image · ', '')
        .replace('Embedded image', '')
        .strip(' ,·')
    )


def update_iptc_byte_status(spec, value, label):
    if spec.iim_limit is None:
        label.hide()
        return
    values = [item for item in value.splitlines() if item] if spec.multiple else [value]
    count = max((len(item.encode("utf-8")) for item in values), default=0)
    if count >= int(spec.iim_limit * 0.8) or count > spec.iim_limit:
        if spec.multiple:
            label.setText(
                tr("{count} of {limit} UTF-8 bytes per entry").format(
                    count=count, limit=spec.iim_limit
                )
            )
        else:
            label.setText(
                tr("{count} of {limit} UTF-8 bytes").format(
                    count=count, limit=spec.iim_limit
                )
            )
        label.show()
    else:
        label.hide()


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    aliases: tuple[str, ...]
    xmp: str
    iim: str | None
    iim_limit: int | None
    exif: str | None = None
    multiline: bool = False
    multiple: bool = False
    language_alt: bool = False

    @property
    def exact_exif(self):
        return self.exif if not self.xmp and not self.iim else None


# Canonical six-field contract from §3.1. These names are intended targets;
# displaying them is not a claim that any write command has been qualified.
FIELD_SPECS = (
    FieldSpec("title", N_("Title"), ("Title", "ObjectName"), "XMP-dc:Title", "IPTC:ObjectName", 64,
              language_alt=True),
    FieldSpec("caption", N_("Description"), ("Description", "Caption-Abstract"),
              "XMP-dc:Description", "IPTC:Caption-Abstract", 2000, multiline=True, language_alt=True),
    FieldSpec("keywords", N_("Keywords"), ("Subject", "Keywords"), "XMP-dc:Subject", "IPTC:Keywords", 64,
              multiline=True, multiple=True),
    FieldSpec("creator", N_("Creator"), ("Creator", "By-line", "Artist"), "XMP-dc:Creator", "IPTC:By-line", 32,
              multiline=True, multiple=True),
    FieldSpec("copyright", N_("Copyright"), ("Rights", "CopyrightNotice"),
              "XMP-dc:Rights", "IPTC:CopyrightNotice", 128, language_alt=True),
    FieldSpec("usage", N_("Usage terms"), ("UsageTerms",),
              "XMP-xmpRights:UsageTerms", None, None, multiline=True, language_alt=True),
    FieldSpec("ifd0_artist", N_("Artist (EXIF IFD0)"), ("Artist",),
              "", None, None, exif="IFD0:Artist"),
    FieldSpec("ifd0_copyright", N_("Copyright (EXIF IFD0)"), ("Copyright",),
              "", None, None, exif="IFD0:Copyright"),
    FieldSpec("ifd0_description", N_("Description (EXIF IFD0)"), ("ImageDescription",),
              "", None, None, multiline=True, exif="IFD0:ImageDescription"),
    FieldSpec("ifd0_software", N_("Software (EXIF IFD0)"), ("Software",),
              "", None, None, exif="IFD0:Software"),
    FieldSpec("ifd0_document_name", N_("Document name (EXIF IFD0)"), ("DocumentName",),
              "", None, None, exif="IFD0:DocumentName"),
    FieldSpec("ifd0_host_computer", N_("Host computer (EXIF IFD0)"), ("HostComputer",),
              "", None, None, exif="IFD0:HostComputer"),
    FieldSpec("ifd0_processing_software", N_("Processing software (EXIF IFD0)"), ("ProcessingSoftware",),
              "", None, None, exif="IFD0:ProcessingSoftware"),
)


_OPERATION_LABELS = {
    "Leave unchanged": N_("Leave unchanged"),
    "Fill empty": N_("Fill empty"),
    "Replace": N_("Replace"),
    "Clear": N_("Clear"),
    "Add keywords": N_("Add keywords"),
    "Remove keywords": N_("Remove keywords"),
    "Replace keywords": N_("Replace keywords"),
}


def _operation_label(operation: str) -> str:
    label = _OPERATION_LABELS.get(operation)
    return tr(label) if label is not None else operation


def _result_label(result: str) -> str:
    if result == "No output planned":
        return tr("No output planned")
    return result


@dataclass
class Draft:
    operation: str = "Leave unchanged"
    value: str = ""
    target: TargetIdentity | None = None
    sync: bool = False
    create_counterpart: bool = False
    authorize_new_target: bool = False
    batch_preferred_source: bool = False


def _entry_value(entry: MetadataEntry) -> str:
    value = entry.value
    if isinstance(value, dict):
        if "x-default" in value:
            value = value["x-default"]
        elif len(value) == 1:
            value = next(iter(value.values()))
    if isinstance(value, list):
        return "\n".join(value_text(item) for item in value)
    return value_text(value)


def field_entries(record: MetadataRecord, spec: FieldSpec) -> list[MetadataEntry]:
    aliases = {name.casefold() for name in spec.aliases}
    return [entry for entry in record.entries if entry.name.casefold() in aliases
            and (not spec.exact_exif or (
                entry_source(record, entry) == "EXIF"
                and "IFD0" in entry.groups
            ))]


def entry_source(record: MetadataRecord, entry: MetadataEntry) -> str:
    if Path(entry.source).resolve(strict=False) != Path(record.path).resolve(strict=False):
        return "XMP sidecar"
    if any(str(group).casefold().startswith("xmp") for group in entry.groups):
        return "XMP"
    if any(str(group).casefold().startswith("iptc") for group in entry.groups):
        return "IPTC-IIM"
    if any(str(group).casefold().startswith("exif") for group in entry.groups):
        return "EXIF"
    return entry.group


def comparable_entries(entries: list[MetadataEntry], spec: FieldSpec) -> list[MetadataEntry]:
    if spec.exact_exif:
        return entries
    canonical = [entry for entry in entries if any(
        str(group).casefold().startswith(("xmp", "iptc")) for group in entry.groups)]
    if not spec.language_alt:
        return canonical
    defaults = [entry for entry in canonical if entry.language in (None, "x-default")]
    legacy = [entry for entry in canonical if any(
        str(group).casefold().startswith("iptc") for group in entry.groups)]
    return defaults + legacy


def field_state(record: MetadataRecord, spec: FieldSpec) -> tuple[str, str, str]:
    """Return status, readable values, and provenance without choosing a winner."""
    entries = field_entries(record, spec)
    if not entries:
        if record.error:
            return "Unreadable", record.error, ""
        return "Not present", "", ""
    comparison_entries = comparable_entries(entries, spec)
    values = [_entry_value(entry) for entry in comparison_entries]
    distinct = list(dict.fromkeys(values))
    if len(distinct) > 1:
        state = "Conflicting"
    elif not any(_entry_value(entry) for entry in entries):
        state = "Present but empty"
    else:
        state = "Present populated"
    lines = []
    sources = []
    for entry in entries:
        value = _entry_value(entry)
        source = entry_source(record, entry)
        sources.append(source)
        language = f" ({entry.language})" if entry.language and entry.language != "x-default" else ""
        lines.append(f"{source}{language}: {value if value else tr('(empty)')}")
    return state, "\n".join(lines), ", ".join(dict.fromkeys(sources))


def aggregate_field_state(paths: list[str], records: dict[str, MetadataRecord],
                          spec: FieldSpec) -> str:
    """Summarize a batch without collapsing absence, emptiness, or conflicts."""
    per_image = []
    value_keys = []
    for path in paths:
        record = records.get(str(Path(path).resolve(strict=False)))
        if record is None:
            per_image.append("Scanning")
            continue
        state, _shown, _sources = field_state(record, spec)
        if not record.error and not metadata_write_format(record):
            state = "Unsupported"
        per_image.append(state)
        if state == "Present populated":
            entries = comparable_entries(field_entries(record, spec), spec) or field_entries(record, spec)
            value_keys.append(tuple(_entry_value(entry) for entry in entries))
    if not per_image or "Scanning" in per_image:
        return trn(
            "Scanning · {done} of {total} image",
            "Scanning · {done} of {total} images",
            len(paths),
        ).format(done=len(records), total=len(paths))
    counts = {}
    for state in per_image:
        counts[state] = counts.get(state, 0) + 1
    if len(counts) > 1:
        labels = {
            "Not present": tr("not present"), "Present but empty": tr("empty"),
            "Present populated": tr("populated"), "Unreadable": tr("unreadable"),
            "Conflicting": tr("conflicting"), "Unsupported": tr("unsupported"),
        }
        detail = ", ".join(
            tr("{count} {state}").format(count=count, state=labels.get(state, state.casefold()))
            for state, count in counts.items()
        )
        return tr("Mixed ({detail})").format(detail=detail)
    state = per_image[0]
    if state == "Present populated" and len(set(value_keys)) > 1:
        return tr("Mixed ({count} populated with different values)").format(count=len(per_image))
    return _user_state(state)


def intended_targets(spec: FieldSpec) -> tuple[str, ...]:
    if spec.exact_exif:
        return (f"embedded {spec.exact_exif}",)
    xmp = f"embedded {spec.xmp}"
    if spec.language_alt:
        xmp += " (x-default)"
    if spec.iim:
        return (xmp, f"embedded {spec.iim}")
    return (xmp,)


def new_destination(path, spec, priority=SOURCE_PRIORITY_DEFAULT):
    """Choose a qualified embedded destination without creating it."""
    if spec.exact_exif:
        return TargetIdentity(
            "EXIF", str(Path(path).resolve(strict=False)),
            spec.exact_exif, None, (), True,
        )
    candidates = [source for source in priority
                  if source in ("Embedded XMP", "IPTC-IIM") and
                  (source == "Embedded XMP" or spec.iim)]
    source = candidates[0] if candidates else "Embedded XMP"
    qualified = spec.xmp if source == "Embedded XMP" else spec.iim
    language = "x-default" if source == "Embedded XMP" and spec.language_alt else None
    return TargetIdentity(source, str(Path(path).resolve(strict=False)), qualified,
                          language, (), True)


def detected_file_type(record: MetadataRecord) -> str | None:
    source_path = Path(record.path).resolve(strict=False)
    entries = [entry for entry in record.entries
               if entry.name.casefold() == "filetype" and "File" in entry.groups and
               Path(entry.source).resolve(strict=False) == source_path]
    values = {value_text(entry.value).strip().upper() for entry in entries}
    return next(iter(values)) if len(values) == 1 else None


# Containers with an existing encoded-content preservation verifier.
_METADATA_WRITE_EXTENSIONS = {
    "JPEG": frozenset({'.jpe', '.jpeg', '.jpg'}),
    "PNG": frozenset({'.png'}),
    "TIFF": frozenset({'.tif', '.tiff'}),
    "HEIC": frozenset({'.heic', '.heif'}),
    "HEIF": frozenset({'.heic', '.heif'}),
    "AVIF": frozenset({'.avif'}),
    "JP2": frozenset({'.jp2'}),
    "WEBP": frozenset({'.webp'}),
    "JXL": frozenset({'.jxl'}),
}


def metadata_write_format(record):
    if record is None or record.error:
        return None

    fmt = detected_file_type(record)

    if fmt == "EXTENDED WEBP":
        fmt = "WEBP"

    extensions = _METADATA_WRITE_EXTENSIONS.get(fmt, ())

    if Path(record.path).suffix.lower() in extensions:
        return fmt

    return None


def proposed_output(source: str | Path) -> Path:
    from kim_destination import DestinationReservations, allocate_derivative

    source = Path(source)
    target, _snapshot = allocate_derivative(
        str(source),
        f"{source.stem}-metadata{source.suffix}",
        "",
        DestinationReservations(),
        collision_policy="number",
    )
    return Path(target)


def _plan_draft(path, spec, drafts, mode, batch_sessions):
    resolved = str(Path(path).resolve(strict=False))
    if mode == "Individual":
        return drafts.get(resolved, {}).get(spec.key, Draft()), ""
    if mode == "Batch":
        return drafts.get("__batch__", {}).get(spec.key, Draft()), ""
    individual = drafts.get(resolved, {}).get(spec.key, Draft())
    batch_values = [session.get("fields", {}).get(spec.key) for session in batch_sessions
                    if resolved in session.get("paths", ()) and
                    session.get("fields", {}).get(spec.key, Draft()).operation != "Leave unchanged"]
    individual_active = individual.operation != "Leave unchanged"
    if individual_active and batch_values:
        return Draft(), tr("This field has both an Individual change and a Batch change")
    if len(batch_values) > 1:
        return Draft(), tr("This field is included in more than one Batch change")
    if batch_values:
        return batch_values[0], ""
    return individual, ""


def _targeted_plan_row(path, record, spec, draft, priority, *, proposed_out=None):
    """Plan one explicitly pinned representation, optionally with a qualified pair."""
    target = draft.target
    source_entries = field_entries(record, spec)
    representations = metadata_representations(record, spec)
    exact = next((item for item in representations if item.target.key == target.key), None)
    before = exact.value if exact else "Not present"
    if isinstance(before, list):
        before = "\n".join(value_text(item) for item in before)
    elif isinstance(before, dict):
        before = "\n".join(f"{language}: {value_text(value)}" for language, value in before.items())
    if before in (None, ""):
        before = tr("Present but empty") if exact else tr("Not present")
    target_names = [f"{target.source}: {target.qualified_tag}" +
                    (f" ({target.language})" if target.language else "")]
    untouched = [f"{item.source}: {item.qualified_tag}" +
                 (f" ({item.language})" if item.language else "")
                 for item in representations if item.target.key != target.key]
    issue = ""
    destinations = [target]
    if target.is_new and not draft.authorize_new_target:
        issue = tr("New destination {source}: {tag} requires explicit authorization").format(
            source=target.source, tag=target.qualified_tag
        )
    if not target.is_new and exact is None and draft.operation not in ('Clear', 'Remove keywords'):
        issue = tr("The selected source representation is no longer present. Choose and authorize a new target in Sources & targets.")
    if target.source == "EXIF":
        from kim_metadata_execution_plan import (
            QUALIFIED_EXACT_EXIF_CONTAINERS,
            QUALIFIED_EXACT_EXIF_TAGS,
        )
        if spec.exact_exif not in QUALIFIED_EXACT_EXIF_TAGS or target.qualified_tag != spec.exact_exif:
            issue = tr("This EXIF field has no approved editable mapping")
        elif metadata_write_format(record) not in QUALIFIED_EXACT_EXIF_CONTAINERS:
            issue = tr("Exact {tag} editing is currently qualified for JPEG, TIFF, PNG, WebP, AVIF, and HEIC images").format(tag=spec.exact_exif)
        elif target.language is not None:
            issue = tr("{tag} cannot have an XMP language target").format(tag=spec.exact_exif)
        elif not draft.value.isascii():
            issue = tr("{tag} requires ASCII text").format(tag=spec.exact_exif)
        elif exact and exact.ambiguous:
            issue = tr("Duplicate {tag} values require separate qualification").format(tag=spec.exact_exif)
    if draft.sync:
        if target.source not in ("Embedded XMP", "IPTC-IIM"):
            issue = tr("Sync IPTC and XMP applies only to embedded XMP and IPTC-IIM")
        elif spec.iim is None:
            issue = tr("This field has no supported IPTC-IIM counterpart")
        elif spec.language_alt and target.language not in (None, "x-default"):
            issue = tr("A language alternative cannot be synchronized to a language-neutral IPTC value")
        else:
            counterpart_source = "IPTC-IIM" if target.source == "Embedded XMP" else "Embedded XMP"
            counterpart_tag = spec.iim if counterpart_source == "IPTC-IIM" else spec.xmp
            counterpart = next((item for item in representations
                                if item.source == counterpart_source and
                                item.canonical_target == counterpart_tag and
                                (not spec.language_alt or item.language in (target.language, None, "x-default"))), None)
            if counterpart is None:
                if draft.operation in ("Clear", "Remove keywords"):
                    # Removing from an absent counterpart does not create it.
                    pass
                elif not draft.create_counterpart:
                    issue = tr("Creating the missing {source} counterpart requires separate authorization").format(
                        source=counterpart_source
                    )
                else:
                    destinations.append(TargetIdentity(
                        counterpart_source, str(Path(record.path).resolve(strict=False)),
                        counterpart_tag, target.language if counterpart_source == "Embedded XMP" else None,
                        (), True))
                    target_names.append(tr("New {source}: {tag}").format(
                        source=counterpart_source, tag=counterpart_tag
                    ))
            else:
                destinations.append(counterpart.target)
                target_names.append(f"{counterpart_source}: {counterpart.qualified_tag}" +
                                     (f" ({counterpart.language})" if counterpart.language else ""))
    if target.source == "XMP sidecar":
        issue = tr("A sidecar-capable save mode is unavailable in Phase 1")
    if exact and exact.ambiguous and draft.operation in ("Fill empty", "Add keywords", "Remove keywords"):
        issue = tr("This source contains multiple values; choose Replace or Clear deliberately")
    if record.error:
        issue = tr("Read blocked: {error}").format(error=record.error)
    if draft.operation in ("Replace", "Replace keywords") and draft.value == "":
        issue = tr("A blank value does not clear metadata; choose Clear explicitly")
    planned_value = draft.value
    current_values = list(exact.value) if exact and isinstance(exact.value, list) else (
        [exact.value] if exact and exact.value not in (None, "") else [])
    requested_values = [value for value in draft.value.splitlines() if value]
    if draft.operation == "Add keywords":
        planned_value = "\n".join(current_values + [value for value in requested_values if value not in current_values])
    elif draft.operation == "Remove keywords":
        planned_value = "\n".join(value for value in current_values if value not in requested_values)
    elif draft.operation == "Replace keywords":
        planned_value = "\n".join(requested_values)
    if draft.operation == "Fill empty" and exact and not exact.is_empty:
        return {"image": Path(path).name, "path": path, "field": tr(spec.label),
                "operation": tr("No change required"), "status": "noop", "before": str(before),
                "after": tr("Unchanged"), "warning": "", "sources": target.display,
                "targets": "; ".join(target_names), "sync": str(bool(draft.sync)),
                "untouched": "; ".join(untouched), "result": "No output planned"}
    if draft.operation == "Fill empty" and not draft.value:
        return {"image": Path(path).name, "path": path, "field": tr(spec.label),
                "operation": tr("No change required"), "status": "noop", "before": str(before),
                "after": tr("Unchanged"), "warning": "", "sources": target.display,
                "targets": "; ".join(target_names), "sync": str(bool(draft.sync)),
                "untouched": "; ".join(untouched), "result": "No output planned"}
    if draft.operation == "Clear" and not exact:
        return {"image": Path(path).name, "path": path, "field": tr(spec.label),
                "operation": tr("No change required"), "status": "noop", "before": str(before),
                "after": tr("Unchanged"), "warning": "", "sources": target.display,
                "targets": "; ".join(target_names), "sync": str(bool(draft.sync)),
                "untouched": "; ".join(untouched), "result": "No output planned"}
    if draft.operation in ("Add keywords", "Remove keywords") and spec.key != "keywords":
        issue = tr("Keyword operations are available only for Keywords")
    expected = planned_value.splitlines() if spec.multiple else draft.value
    all_destinations_same = bool(destinations) and all(
        next((item.value for item in representations
              if item.source == destination.source and
              item.canonical_target == destination.qualified_tag and
              item.language == destination.language), None) == expected
        for destination in destinations if not destination.is_new)
    if draft.operation in ("Replace", "Replace keywords", "Add keywords", "Remove keywords") and exact and all_destinations_same and not any(item.is_new for item in destinations):
        return {"image": Path(path).name, "path": path, "field": tr(spec.label),
                "operation": tr("No change required"), "status": "noop", "before": str(before),
                "after": tr("Unchanged"), "warning": "", "sources": target.display,
                "targets": "; ".join(target_names), "sync": str(bool(draft.sync)),
                "untouched": "; ".join(untouched), "result": "No output planned"}
    for destination in destinations:
        if destination.source == "IPTC-IIM" and spec.iim_limit and draft.operation != "Clear":
            values = [v for v in planned_value.splitlines() if v] if spec.multiple else [draft.value]
            if any(len(value.encode("utf-8")) > spec.iim_limit for value in values):
                issue = tr("Legacy IPTC limit is {limit} UTF-8 bytes").format(limit=spec.iim_limit)
    op_label = _operation_label(draft.operation)
    operation = tr("Blocked · {operation}").format(operation=op_label) if issue else op_label
    return {"image": Path(path).name, "path": path, "field": tr(spec.label),
            "operation": operation, "status": "blocked" if issue else "valid",
            "before": str(before), "after": tr("(cleared)") if draft.operation == "Clear" else planned_value,
            "warning": issue, "sources": target.display, "targets": "; ".join(target_names),
            "sync": str(bool(draft.sync)), "untouched": "; ".join(untouched),
            "result": (
                "No output planned"
                if issue
                else (
                    proposed_out()
                    if callable(proposed_out)
                    else (str(proposed_out) if proposed_out is not None else str(proposed_output(path)))
                )
            )}


def build_plan(paths: list[str], records: dict[str, MetadataRecord],
               drafts: dict[str, dict[str, Draft]], mode: str,
               batch_sessions=(), source_drafts=(), priority=SOURCE_PRIORITY_DEFAULT) -> list[dict[str, str]]:
    """Build a view-only plan. No filesystem destination is opened or created."""
    plan = []
    for path in paths:
        resolved = str(Path(path).resolve(strict=False))
        record = records.get(resolved, MetadataRecord(resolved, error=tr("Metadata scan is incomplete.")))
        if not metadata_write_format(record):
            reason = (
                tr("Could not read image: {error}").format(error=record.error)
                if record.error
                else tr("No qualified metadata writer for this image format")
            )
            plan.append({"image": Path(path).name, "path": path, "field": tr("Image eligibility"),
                         "operation": tr("Blocked"), "status": "blocked", "before": tr("Not checked"),
                         "after": reason, "warning": reason, "sources": "",
                         "value": tr("Current: Not checked\nPlanned: {reason}").format(reason=reason),
                         "targets": tr("Not applicable"), "result": "No output planned"})
            continue
        out_cache = [None]

        def _get_out(p=path, cache=out_cache):
            if cache[0] is None:
                cache[0] = str(proposed_output(p))
            return cache[0]
        for spec in FIELD_SPECS:
            draft, draft_conflict = _plan_draft(path, spec, drafts, mode, batch_sessions)
            if draft.operation != "Leave unchanged" and mode == "Combined" and draft.target is None:
                batch_session = next((session for session in batch_sessions
                                      if resolved in session.get("paths", ()) and
                                      session.get("fields", {}).get(spec.key) is draft), None)
                pinned_targets = batch_session.get("targets", {}).get(spec.key, {}) if batch_session else {}
                source_policy = draft.batch_preferred_source or bool(spec.exact_exif)
                if not source_policy:
                    plan.append({"image": Path(path).name, "path": path, "field": tr(spec.label),
                                 "operation": tr("Blocked · {operation}").format(operation=_operation_label(draft.operation)),
                                 "status": "blocked",
                                 "before": _field_summary(record, spec)[1],
                                 "after": tr("Select the preferred-source target policy in Batch edit"),
                                 "warning": tr("Batch target is ambiguous until a source policy is selected"),
                                 "sources": "", "targets": tr("No target selected"), "result": "No output planned"})
                    continue
                if resolved in pinned_targets and pinned_targets[resolved] is None:
                    plan.append({"image": Path(path).name, "path": path, "field": tr(spec.label),
                                 "operation": tr("Blocked · {operation}").format(operation=_operation_label(draft.operation)),
                                 "status": "blocked",
                                 "before": _field_summary(record, spec)[1],
                                 "after": tr("Choose a specific source for this image"),
                                 "warning": tr("Preferred source is ambiguous for this image"),
                                 "sources": "", "targets": tr("Ambiguous source"), "result": "No output planned"})
                    continue
                pinned = pinned_targets.get(resolved)
                if pinned:
                    draft = Draft(draft.operation, draft.value, pinned, draft.sync,
                                  draft.create_counterpart, draft.authorize_new_target,
                                  draft.batch_preferred_source)
                else:
                    preferred, available = preferred_representation(record, spec, priority, QLocale().name())
                    if preferred:
                        draft = Draft(draft.operation, draft.value, preferred.target, draft.sync,
                                      draft.create_counterpart, draft.authorize_new_target,
                                      draft.batch_preferred_source)
                    elif available:
                        plan.append({"image": Path(path).name, "path": path, "field": tr(spec.label),
                                     "operation": tr("Blocked · {operation}").format(operation=_operation_label(draft.operation)),
                                     "status": "blocked",
                                     "before": _field_summary(record, spec)[1],
                                     "after": tr("Choose a specific source for this image"),
                                     "warning": tr("Preferred source is ambiguous for this image"),
                                     "sources": "", "targets": tr("Ambiguous source"), "result": "No output planned"})
                        continue
                    else:
                        draft = Draft(draft.operation, draft.value, new_destination(resolved, spec, priority), draft.sync,
                                      draft.create_counterpart, draft.authorize_new_target,
                                      draft.batch_preferred_source)
            targeted = []
            if draft.target is not None and draft.operation != "Leave unchanged":
                targeted.append(draft)
            targeted.extend(item for item_path, field_key, item in source_drafts
                            if str(Path(item_path).resolve(strict=False)) == resolved and
                            field_key == spec.key and item.operation != "Leave unchanged")
            if targeted:
                target_keys = [item.target.key for item in targeted]
                if len(set(target_keys)) != len(target_keys):
                    for item in targeted:
                        row = _targeted_plan_row(path, record, spec, item, priority, proposed_out="No output planned")
                        row.update(status="blocked",
                                   operation=tr("Blocked · {operation}").format(operation=_operation_label(item.operation)),
                                   warning=tr("More than one pending draft targets this representation"),
                                   result="No output planned")
                        plan.append(row)
                else:
                    plan.extend(_targeted_plan_row(path, record, spec, item, priority, proposed_out=_get_out) for item in targeted)
                continue
            state, existing, _sources = field_state(record, spec)
            display_before = existing if state == "Conflicting" else _field_summary(record, spec)[1]
            entries = field_entries(record, spec)
            targets = comparable_entries(entries, spec)
            issue = ""
            no_change = False
            if draft_conflict:
                plan.append({"image": Path(path).name, "path": path, "field": tr(spec.label),
                             "operation": tr("Blocked · Resolve overlapping drafts"), "status": "blocked",
                             "before": display_before or tr("Not present"), "after": draft_conflict,
                             "warning": draft_conflict, "sources": _sources,
                             "value": tr("Current: {current}\nPlanned: {planned}").format(
                                 current=display_before or tr("(not present)"), planned=draft_conflict
                             ),
                             "targets": ", ".join(intended_targets(spec)), "result": "No output planned"})
                continue
            if draft.operation == "Leave unchanged":
                plan.append({"image": Path(path).name, "path": path, "field": tr(spec.label),
                             "operation": tr("Leave unchanged"), "status": "unchanged",
                             "before": display_before or tr("Not present"), "after": tr("Unchanged"), "warning": "",
                             "sources": _sources,
                             "value": tr("Current: {current}\nNo change proposed").format(
                                 current=display_before or tr("(not present)")
                             ),
                             "targets": ", ".join(intended_targets(spec)), "result": "No output planned"})
                continue
            if record.error:
                issue = tr("Read blocked: {error}").format(error=record.error)
            elif state == "Conflicting":
                resolves_conflict = (draft.operation == "Clear" or
                                     (draft.operation in ("Replace", "Replace keywords") and bool(draft.value)))
                if not resolves_conflict:
                    issue = tr("Existing values conflict; choose Replace with a value or Clear to resolve explicitly")
            elif draft.operation in ("Replace", "Replace keywords") and draft.value == "":
                issue = tr("A blank value does not clear metadata; enter a value or choose Clear")
            elif draft.operation == "Fill empty" and state == "Present populated":
                no_change = True
            elif draft.operation == "Fill empty" and not (
                    [value for value in draft.value.splitlines() if value] if spec.multiple else draft.value):
                no_change = True
            elif draft.operation == "Fill empty" and state not in ("Not present", "Present but empty"):
                issue = tr("Fill empty does not apply to {state} values").format(state=state.casefold())
            elif draft.operation in ("Add keywords", "Remove keywords", "Replace keywords") and spec.key != "keywords":
                issue = tr("Keyword operations are available only for Keywords")
            elif draft.operation == "Replace" and targets and all(_entry_value(entry) == draft.value for entry in targets):
                no_change = True
            elif draft.operation == "Replace keywords" and targets:
                requested = [value for value in draft.value.splitlines() if value]
                if all(_entry_value(entry).splitlines() == requested for entry in targets):
                    no_change = True
            elif draft.operation == "Clear" and not targets:
                no_change = True
            elif draft.operation in ("Add keywords", "Remove keywords") and spec.key == "keywords":
                before = _entry_value(entries[0]).splitlines() if entries else []
                requested = [value for value in draft.value.splitlines() if value]
                if draft.operation == "Add keywords" and all(value in before for value in requested):
                    no_change = True
                elif draft.operation == "Remove keywords" and not any(value in before for value in requested):
                    no_change = True
            if spec.iim_limit is not None and draft.operation != "Clear" and not no_change:
                values = [v for v in draft.value.splitlines() if v] if spec.multiple else [draft.value]
                oversized = [len(v.encode("utf-8")) for v in values if len(v.encode("utf-8")) > spec.iim_limit]
                if oversized:
                    issue = tr("Legacy IPTC limit is {limit} UTF-8 bytes").format(limit=spec.iim_limit)
            if no_change and not issue:
                plan.append({"image": Path(path).name, "path": path, "field": tr(spec.label),
                             "operation": tr("No change required"), "status": "noop",
                             "before": display_before or tr("Not present"), "after": tr("Unchanged"), "warning": "",
                             "sources": _sources,
                             "value": tr("Current: {current}\nThe selected operation does not change this image").format(
                                 current=display_before or tr("(not present)")
                             ),
                             "targets": ", ".join(intended_targets(spec)), "result": "No output planned"})
                continue
            op_label = _operation_label(draft.operation)
            operation = tr("Blocked · {operation}").format(operation=op_label) if issue else op_label
            planned = issue or (tr("(cleared)") if draft.operation == "Clear" else draft.value)
            value = tr("Current: {current}\nPlanned: {planned}").format(
                current=display_before or tr("(not present)"), planned=planned
            )
            plan.append({"image": Path(path).name, "path": path, "field": tr(spec.label),
                         "operation": operation, "status": "blocked" if issue else "valid",
                         "before": display_before or tr("Not present"), "after": planned, "warning": issue,
                         "sources": _sources,
                         "value": value, "targets": ", ".join(intended_targets(spec)),
                         "result": "No output planned" if issue else _get_out()})
    return plan


def gps_review_rows(proposal):
    """Adapt a GPS proposal to the existing read-only ReviewDialog."""
    problem = proposal_problem(proposal)
    blockers = list(proposal['blocked']) + ([problem] if problem else [])
    status = 'blocked' if blockers else proposal['status']
    warning = '\n'.join(blockers + proposal['warnings'])
    path = proposal['source']
    rows = []
    for _image, field, before, after, detail in proposal['rows']:
        sidecar = field.startswith('Unchanged sidecar:')
        rows.append(dict(image=Path(path).name, path=path, field=field, gps=True,
                         operation=tr('Unchanged') if sidecar else tr('Propose GPS reconciliation'),
                         status='unchanged' if sidecar else status, before=before, after=after,
                         warning=detail if sidecar else warning + '\n' + detail,
                         sources=tr('Associated XMP sidecar') if sidecar else tr('Embedded image GPS'),
                         targets=tr('Unchanged sidecar') if sidecar else tr('Embedded EXIF GPS'),
                         result=''))
    from kim_location_ui import position_text
    existing = proposal.get('existing', {}).get('position')
    proposed = proposal.get('proposed', {}).get('position')
    for row in rows:
        row['gps_detail'] = True
    primary = dict(image=Path(path).name, path=path, field=tr('GPS location'), gps=True,
                   operation=tr('Change GPS location') if existing is not None else tr('Add GPS location'),
                   status=status,
                   before=position_text(existing) if existing is not None else tr('No camera GPS coordinates recorded.'),
                   after=position_text(proposed) if proposed is not None else tr('Unavailable'),
                   warning=warning,
                   sources=tr('Embedded image GPS; associated sidecars remain unchanged'),
                   targets=tr('Embedded EXIF GPS'), result='', details=rows,
                   identity=json.dumps({key: proposal.get(key) for key in
                                        ('freshness', 'embedded_provenance', 'sidecars', 'removed_fields')},
                                       ensure_ascii=False, indent=2))
    return [primary] + rows


PERMANENT_FIELDS = tuple(field for field in OVERVIEW_DEFAULTS
                         if field.label in ('Camera', 'Capture date', 'Location'))


EDITOR_FIELDS = tuple(dict.fromkeys(['FileType', 'ImageWidth', 'ImageHeight'] +
    [selector for field in PERMANENT_FIELDS for selector in field.selectors] +
                                       [alias for spec in FIELD_SPECS for alias in spec.aliases]))


class MetadataWorker(InspectionWorker):
    prepared = Signal(object, object, object)

    def __init__(self, paths, parent=None, fields=EDITOR_FIELDS):
        super().__init__(paths, parent, fields=fields)
        self.cached_record = None
        self.scope = "edit"
        self.previous_overview = None
        self.previous_stamp = None
        self.previous_coverage = frozenset()
        self.overview_coverage = frozenset()
        self.overview_selectors = ()
        self.completed.connect(self._prepare_records, Qt.DirectConnection)

    def _prepare_records(self, records, previews, error):
        # Run on the extraction thread; even one pinned structure can be large.
        if self.scope == "overview" and self.previous_overview is not None:
            previous = self.previous_overview
            selection = _select_fields(self.fields)
            editing = _select_fields(EDITOR_FIELDS)
            overview = _select_fields(self.overview_selectors)
            for path, record in tuple(records.items()):
                if record.error or previous.error:
                    self.overview_coverage = frozenset(self.fields)
                    continue
                if self.previous_stamp != self.stamps.get(path):
                    # The extraction is newer than its base. Retry from a fresh
                    # snapshot instead of labeling mixed versions as current.
                    return
                entries = []
                for index, entry in enumerate(previous.entries):
                    if index % 256 == 0 and self.isInterruptionRequested():
                        return
                    if not selection.includes(entry) and (editing.includes(entry) or overview.includes(entry)):
                        entries.append(entry)
                merged = MetadataRecord(path, entries + record.entries, record.sidecars, None,
                                        list(dict.fromkeys(previous.warnings + record.warnings)))
                records[path] = merged
                self.weights[path] = _record_bytes(merged)
                retained = frozenset(EDITOR_FIELDS) | frozenset(self.overview_selectors)
                self.overview_coverage = (self.previous_coverage & retained) | frozenset(self.fields)
        if not self.isInterruptionRequested():
            self.prepared.emit(records, previews, error)

    def run(self):
        if self.cached_record is None:
            return super().run()
        full = self.cached_record
        selection = _select_fields(self.fields)
        entries = []
        for index, entry in enumerate(full.entries):
            if index % 256 == 0 and self.isInterruptionRequested():
                return
            if selection.includes(entry):
                entries.append(entry)
        record = MetadataRecord(full.path, entries, full.sidecars, full.error, full.warnings)
        self.stamps[full.path] = self.cached_stamp
        self.weights[full.path] = _record_bytes(record)
        if not self.isInterruptionRequested():
            self.completed.emit({full.path: record}, {}, None)


class PreviewImages(InspectionCache):
    """Preserve Editor's image mapping while sharing validated preview caching."""
    def __init__(self):
        super().__init__(16, 16 * 1024 * 1024, preview=True)

    def __getitem__(self, key):
        return super().__getitem__(key)[0]

    def __setitem__(self, key, image):
        self.store(key, (image, ''), _file_stamp(key), image.sizeInBytes())


class FieldDetailsDialog(QDialog):
    def __init__(self, title, details, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("{title} details").format(title=title))
        self.resize(620, 420)
        layout = QVBoxLayout(self)
        label = QLabel(tr("Values by source. Different representations are shown separately."))
        label.setWordWrap(True)
        layout.addWidget(label)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(details or tr("No metadata values are present."))
        layout.addWidget(view, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        style_button_box(buttons)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class MetadataSettingsDialog(QDialog):
    """Isolated Settings → Metadata surface for future main-settings integration."""
    def __init__(self, preferences, parent=None):
        super().__init__(parent)
        self.preferences = preferences.reload()
        self.baseline = self.preferences.snapshot()
        self.setWindowTitle(tr("Metadata settings"))
        self.resize(500, 430)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(tr("Metadata reading priority")))
        layout.addWidget(QLabel(tr("The first available supported source is shown when editing an image.")))
        self.sources = QListWidget()
        self.sources.setAccessibleName(tr("Metadata reading priority"))
        self.sources.addItems(preferences.priority)
        layout.addWidget(self.sources, 1)
        controls = QHBoxLayout()
        self.up = QPushButton(tr("Move up"))
        self.down = QPushButton(tr("Move down"))
        self.reset = QPushButton(tr("Restore defaults"))
        controls.addWidget(self.up)
        controls.addWidget(self.down)
        controls.addWidget(self.reset)
        layout.addLayout(controls)
        self.sync_default = QCheckBox(tr("Sync IPTC and XMP by default"))
        self.sync_default.setChecked(preferences.sync_default)
        layout.addWidget(self.sync_default)
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        self.reset.clicked.connect(self._reset)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        style_button_box(buttons)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _move(self, delta):
        row = self.sources.currentRow()
        target = row + delta
        if not 0 <= row < self.sources.count() or not 0 <= target < self.sources.count():
            return
        item = self.sources.takeItem(row)
        self.sources.insertItem(target, item)
        self.sources.setCurrentRow(target)

    def _reset(self):
        self.sources.clear()
        self.sources.addItems(SOURCE_PRIORITY_DEFAULT)
        self.sync_default.setChecked(False)

    def _save(self):
        priority = [self.sources.item(index).text() for index in range(self.sources.count())]
        try:
            self.preferences.save(priority, self.sync_default.isChecked(), expected=self.baseline)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, tr("Cannot save metadata preferences"), str(error))
            return
        self.accept()


class SourceChooserDialog(QDialog):
    def __init__(self, spec, representations, active_target, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Other metadata sources for {field}").format(field=tr(spec.label)))
        self.resize(720, 430)
        self.selected = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(tr("Choose the representation to edit. Other values remain unchanged.")))
        self.list = QListWidget()
        self.list.setAlternatingRowColors(True)
        for representation in representations:
            value = representation.value
            if isinstance(value, list):
                value = "\n".join(value_text(item) for item in value)
            elif isinstance(value, dict):
                value = "\n".join(f"{language}: {item}" for language, item in value.items())
            text = tr("(present but empty)") if value in (None, "", [], {}) else value_text(value)
            provenance = (
                tr("Embedded image")
                if representation.source_path == str(Path(parent._active_path()).resolve(strict=False))
                else Path(representation.source_path).name
            )
            language = f" · {representation.language}" if representation.language else ""
            read_only = tr(" · read only") if not representation.editable else ""
            item = QListWidgetItem(f"{representation.source}{language}{read_only} · {provenance}\n{text}")
            item.setData(Qt.UserRole, representation)
            item.setToolTip(f"{representation.qualified_tag}\n{representation.source_path}")
            self.list.addItem(item)
            if representation.target.key == getattr(active_target, "key", None):
                self.list.setCurrentItem(item)
        layout.addWidget(self.list, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        style_button_box(buttons)
        choose = buttons.addButton(tr("Edit this source"), QDialogButtonBox.AcceptRole)
        self.choose_button = choose
        self.list.currentItemChanged.connect(self._update_choice)
        self._update_choice(self.list.currentItem(), None)
        choose.clicked.connect(self._choose)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _choose(self):
        item = self.list.currentItem()
        if item:
            self.selected = item.data(Qt.UserRole)
            self.accept()

    def _update_choice(self, item, _previous):
        self.choose_button.setEnabled(bool(item and item.data(Qt.UserRole).editable))


def _metadata_value(record, names):
    wanted = {name.casefold() for name in names}
    values = []
    for entry in record.entries:
        if entry.name.casefold() in wanted:
            text = value_text(entry.value)
            if text and text not in values:
                values.append(text)
    return " · ".join(values)


def _user_state(state):
    return {
        "Present populated": tr("Present"),
        "Present but empty": tr("Present but empty"),
        "Not present": tr("Not present"),
        "Unreadable": tr("Could not read"),
        "Conflicting": tr("Conflicting metadata values"),
        "Unsupported": tr("Unsupported"),
    }.get(state, state)


def _field_summary(record, spec):
    state, _details, _sources = field_state(record, spec)
    if state == "Conflicting":
        return state, tr("Conflicting metadata values")
    if state == "Unreadable":
        return state, tr("Could not read this image")
    if state != "Present populated":
        return state, _user_state(state)
    entries = field_entries(record, spec)
    primary = comparable_entries(entries, spec) or entries
    values = list(dict.fromkeys(_entry_value(entry) for entry in primary if _entry_value(entry)))
    if not values:
        return "Present but empty", tr("Present but empty")
    language_entries = [entry for entry in entries if entry.language and entry.language != "x-default"]
    suffix = (
        trn(
            " (+{count} translation)",
            " (+{count} translations)",
            len(language_entries),
        ).format(count=len(language_entries))
        if language_entries
        else ""
    )
    return state, values[0] + suffix




def candidate_conflict_entries(record, spec):
    entries = comparable_entries(field_entries(record, spec), spec)
    if not entries:
        entries = field_entries(record, spec)
    return entries






class ReviewDialog(QDialog):
    """Read-only, image-grouped review with a vertical value detail pane."""
    def __init__(
        self, plan, parent=None, selected_count=None,
        *, execution_contract=None, destination_directory="",
    ):
        super().__init__(parent)
        self.execution_contract = execution_contract
        self.destination_directory = destination_directory
        self.approved_contract = None
        self.plan = list(plan)
        plan = [row for row in self.plan if not row.get("gps_detail")]
        self.has_proposals = any(row.get("status") in ("valid", "blocked") or row.get("gps") or
                                 (row.get("status") == "noop" and row.get("field")) for row in plan)
        if not self.has_proposals:
            return
        self.setWindowTitle(tr("KIMng - Metadata Editor - Review Changes"))
        self.resize(1080, 700)
        self.setMinimumSize(760, 520)
        layout = QVBoxLayout(self)

        selected = selected_count if selected_count is not None else len({row.get("path", row["image"]) for row in plan})
        valid_rows = [row for row in plan if row.get("status") == "valid"]
        valid_images = {row.get("path", row["image"]) for row in valid_rows}
        partial_images = {
            row.get("path", row["image"])
            for row in valid_rows
            if row.get("preservation_warning")
        }
        blocked_rows = [row for row in plan if row.get("status") == "blocked"]
        blocked_images = {row.get("path", row["image"]) for row in blocked_rows}
        noop_count = sum(row.get("status") == "noop" for row in plan)
        proposed_rows = valid_rows + blocked_rows
        proposed_images = {row.get("path", row["image"]) for row in proposed_rows}
        parts = [
            trn("{count} selected image", "{count} selected images", selected).format(count=selected),
            trn(
                "{count} image has proposed changes",
                "{count} images have proposed changes",
                len(proposed_images),
            ).format(count=len(proposed_images)),
            trn(
                "{count} proposed operation",
                "{count} proposed operations",
                len(proposed_rows),
            ).format(count=len(proposed_rows)),
            tr("{images} ({operations})").format(
                images=trn(
                    "{count} blocked image",
                    "{count} blocked images",
                    len(blocked_images),
                ).format(count=len(blocked_images)),
                operations=trn(
                    "{count} blocked operation",
                    "{count} blocked operations",
                    len(blocked_rows),
                ).format(count=len(blocked_rows)),
            ),
        ]
        if noop_count:
            parts.append(
                trn(
                    "{count} no-op operation",
                    "{count} no-op operations",
                    noop_count,
                ).format(count=noop_count)
            )
        if partial_images:
            parts.append(
                tr("{count} Partial").format(count=len(partial_images))
            )
        self.summary = QLabel(" | ".join(parts))
        self.summary.setWordWrap(True)
        information_panel(self.summary, compact=True)
        layout.addWidget(self.summary)
        self.copy_notice = QLabel(
            tr("Originals untouched. New files only.")
            if execution_contract is not None
            else tr("Read-only plan. No images, copies, or sidecars will be created.")
        )
        self.copy_notice.setWordWrap(True)
        layout.addWidget(self.copy_notice)

        if partial_images:
            preservation_notice = QLabel(
                trn(
                    "{count} image: C2PA Content Credentials will be removed from new files.",
                    "{count} images: C2PA Content Credentials will be removed from new files.",
                    len(partial_images),
                ).format(count=len(partial_images))
            )
            preservation_notice.setWordWrap(True)
            layout.addWidget(preservation_notice)

        expansion_row = QHBoxLayout()
        self.expand_all_button = QPushButton(tr("Expand all"))
        self.collapse_all_button = QPushButton(tr("Collapse all"))

        self.expand_all_button.setAutoDefault(False)
        self.collapse_all_button.setAutoDefault(False)

        expansion_row.addWidget(self.expand_all_button)
        expansion_row.addWidget(self.collapse_all_button)
        expansion_row.addStretch(1)
        layout.addLayout(expansion_row)

        self.splitter = QSplitter(Qt.Vertical)
        self.tree = QTreeWidget()

        self.expand_all_button.clicked.connect(self.tree.expandAll)
        self.collapse_all_button.clicked.connect(self._collapse_changes)
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(False)
        self.tree.setMinimumHeight(150)
        self.detail = QWidget()
        detail_layout = QVBoxLayout(self.detail)
        detail_layout.setContentsMargins(4, 4, 4, 4)
        self.detail_heading = QLabel(tr("Select an image or field to inspect its plan."))
        information_heading(self.detail_heading)
        self.detail_heading.setWordWrap(True)
        detail_layout.addWidget(self.detail_heading)
        self.warning_label = QLabel()
        self.warning_label.setWordWrap(True)
        information_warning(self.warning_label)
        detail_layout.addWidget(self.warning_label)
        value_columns = QHBoxLayout()
        self.before_view = self._value_view()
        self.after_view = self._value_view()
        before_panel = self._value_panel(tr("Current"), self.before_view)
        after_panel = self._value_panel(tr("Proposed"), self.after_view)
        before_panel.setMinimumHeight(96)
        after_panel.setMinimumHeight(96)
        before_panel.setMaximumHeight(160)
        after_panel.setMaximumHeight(160)
        value_columns.addWidget(before_panel, 1)
        value_columns.addWidget(after_panel, 1)
        detail_layout.addLayout(value_columns, 1)
        self.result_label = QLabel()
        self.result_label.setWordWrap(True)
        detail_layout.addWidget(self.result_label)
        self.source_label = QLabel()
        self.source_label.setWordWrap(True)
        detail_layout.addWidget(self.source_label)
        self.technical_button = QToolButton()
        self.technical_button.setText(tr("Technical details"))
        self.technical_button.setCheckable(True)
        self.technical = QPlainTextEdit()
        self.technical.setReadOnly(True)
        self.technical.setMinimumHeight(96)
        self.technical.setMaximumHeight(150)
        self.technical.hide()
        self.technical_button.toggled.connect(self._toggle_technical_details)
        detail_layout.addWidget(self.technical_button)
        detail_layout.addWidget(self.technical)
        self.tree.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.detail.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.splitter.addWidget(self.tree)
        self.splitter.addWidget(self.detail)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        layout.addWidget(self.splitter, 1)

        self.items = []
        rows_by_image = {}
        for row in plan:
            key = row.get("path", row["image"])
            rows_by_image.setdefault(key, []).append(row)
        for key, rows in rows_by_image.items():
            statuses = {row.get("status") for row in rows}
            from kim_review_classification import BLOCKED, classify_preservation

            if "blocked" in statuses:
                image_status = BLOCKED
            elif "valid" in statuses:
                image_status = classify_preservation(
                    blocked=False, warnings=(key in partial_images,)
                )
            elif "noop" in statuses:
                image_status = "No change required"
            else:
                image_status = "Unchanged"
            first = rows[0]
            root_text = f"{first['image']} · {tr(image_status)}"
            parent_item = QTreeWidgetItem([root_text])
            parent_item.setData(0, Qt.UserRole, {"image": first["image"], "path": first.get("path", ""),
                                                 "status": image_status})
            self.tree.addTopLevelItem(parent_item)
            for row in rows:
                child = QTreeWidgetItem([row["operation"] if row.get("gps") else f"{row['field']} · {row['operation']}"])
                child.setData(0, Qt.UserRole, row)
                parent_item.addChild(child)
                self.items.append(child)
        self.tree.currentItemChanged.connect(self._show_item)

        if self.tree.topLevelItemCount():
            first_image = self.tree.topLevelItem(0)

            if self.tree.topLevelItemCount() == 1:
                first_image.setExpanded(True)

                first_change = next(
                    (
                        item for item in self.items
                        if item.data(0, Qt.UserRole).get("status")
                        in ("valid", "blocked", "noop")
                    ),
                    first_image.child(0),
                )

                self.tree.setCurrentItem(first_change)
            else:
                self.tree.collapseAll()
                self.tree.setCurrentItem(first_image)

        self.expand_all_button.setVisible(
            self.tree.topLevelItemCount() > 1
        )
        self.collapse_all_button.setVisible(
            self.tree.topLevelItemCount() > 1
        )

        self.writing_notice = QLabel(
            tr("Only qualified embedded descriptive metadata changes will be written.")
            if execution_contract is not None
            else tr("Metadata writing is not yet available. Your proposed changes remain in the Editor.")
        )
        self.writing_notice.setWordWrap(True)
        self.writing_notice.setVisible(
            execution_contract is None
        )
        layout.addWidget(self.writing_notice)

        self.exclusion_confirm = QCheckBox(
            tr("Exclude blocked images from this operation")
        )

        self.exclusion_confirm.setVisible(
            execution_contract is not None
            and execution_contract.blocked
        )

        layout.addWidget(self.exclusion_confirm)

        if execution_contract is not None:
            destination_row = QHBoxLayout()
            destination_text = QLabel(
                destination_directory or tr("Beside each source")
            )
            destination_text.setWordWrap(True)
            destination_text.setTextInteractionFlags(
                Qt.TextSelectableByMouse
            )
            destination_row.addWidget(destination_text, 1)

            change_destination = QPushButton(tr("Change Destination…"))
            change_destination.clicked.connect(
                self.choose_execution_destination
            )
            destination_row.addWidget(change_destination)

            beside_source = QPushButton(tr("Beside each source"))
            beside_source.setEnabled(bool(destination_directory))
            beside_source.clicked.connect(
                lambda: self.change_execution_destination("")
            )
            destination_row.addWidget(beside_source)
            layout.addLayout(destination_row)

        button_row = QHBoxLayout()
        self.back_button = QPushButton(tr("Back"))
        style_button(self.back_button, "back")
        self.back_button.clicked.connect(self.reject)
        button_row.addWidget(self.back_button)
        button_row.addStretch(1)

        buttons = QDialogButtonBox()
        self.apply_button = buttons.addButton(
            tr("Apply changes"), QDialogButtonBox.AcceptRole)
        style_button(
            self.apply_button, "apply", workflow_colors=True
        )
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.accept)
        self.exclusion_confirm.toggled.connect(
            self.update_execution_approval
        )
        self.apply_button.setAutoDefault(False)
        self.apply_button.setDefault(False)
        self.cancel_button = buttons.addButton(QDialogButtonBox.Cancel)
        style_button_box(buttons)
        buttons.rejected.connect(self.reject)

        button_row.addWidget(buttons)
        self.back_button.setDefault(True)
        layout.addLayout(button_row)
        self.update_execution_approval()
        self._detail_height_before_technical = None
        detail_hint = self.detail.sizeHint().height()
        self.splitter.setSizes([max(260, 560 - detail_hint), detail_hint])

    def _collapse_changes(self):
        current = self.tree.currentItem()

        if current is not None and current.parent() is not None:
            self.tree.setCurrentItem(current.parent())

        self.tree.collapseAll()

    def _toggle_technical_details(self, opened):
        sizes = self.splitter.sizes()
        total = sum(sizes)
        self.technical.setVisible(opened)
        if self.detail.layout() is not None:
            self.detail.layout().invalidate()
            self.detail.layout().activate()
        if total <= 0:
            return
        if opened:
            self._detail_height_before_technical = sizes[1]
            needed = max(sizes[1], self.detail.sizeHint().height())
            max_detail = max(self.detail.minimumSizeHint().height(), total - self.tree.minimumHeight())
            detail_h = min(needed, max_detail)
            self.splitter.setSizes([max(self.tree.minimumHeight(), total - detail_h), detail_h])
        else:
            target = (
                self._detail_height_before_technical
                if self._detail_height_before_technical is not None
                else self.detail.sizeHint().height()
            )
            self._detail_height_before_technical = None
            detail_h = max(self.detail.minimumSizeHint().height(), min(target, total - self.tree.minimumHeight()))
            self.splitter.setSizes([max(self.tree.minimumHeight(), total - detail_h), detail_h])

    def change_execution_destination(self, directory):
        self.destination_directory = directory
        self.done(131)

    def choose_execution_destination(self):
        from PySide6.QtWidgets import QFileDialog
        from kim_destination import validate_shared_directory

        directory = QFileDialog.getExistingDirectory(
            self,
            tr("Choose output directory"),
            self.destination_directory,
        )

        if directory:
            try:
                directory = validate_shared_directory(directory)
            except ValueError as exc:
                QMessageBox.warning(
                    self, tr("Invalid destination"), str(exc)
                )
                return

            self.change_execution_destination(directory)

    def update_execution_approval(self, *_):
        from kim_metadata_execution_plan import approved_editor_subset

        self.approved_contract = None

        if self.execution_contract is not None:
            try:
                self.approved_contract = approved_editor_subset(
                    self.execution_contract,
                    exclude_blocked=self.exclusion_confirm.isChecked(),
                )
            except ValueError:
                pass

        self.apply_button.setEnabled(
            self.approved_contract is not None
        )

    def accept(self):
        self.update_execution_approval()

        if self.approved_contract is not None:
            super().accept()

    def done(self, result):
        if (
            result != QDialog.DialogCode.Accepted
            or self.approved_contract is not None
        ):
            super().done(result)

    def exec(self):
        if not self.has_proposals:
            return QDialog.DialogCode.Rejected
        return super().exec()

    def open(self):
        if self.has_proposals:
            super().open()

    def show(self):
        if self.has_proposals:
            super().show()

    @staticmethod
    def _value_view():
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setMinimumHeight(70)
        view.setMaximumHeight(110)
        return view

    @staticmethod
    def _value_panel(title, view):
        panel = QGroupBox(title)
        box = QVBoxLayout(panel)
        box.addWidget(view)
        return panel

    def _show_item(self, item, _previous=None):
        if item is None:
            return
        row = item.data(0, Qt.UserRole)
        if not isinstance(row, dict) or "field" not in row:
            image_name = row.get("image", tr("Image")) if isinstance(row, dict) else tr("Image")
            image_status = tr(row.get("status", "")) if isinstance(row, dict) and row.get("status") else ""
            self.detail_heading.setText(f"{image_name} · {image_status}".strip(" ·"))
            siblings = [item.child(i).data(0, Qt.UserRole) for i in range(item.childCount())]
            blocked = [value for value in siblings if value.get("status") == "blocked"]
            valid = sum(value.get("status") == "valid" for value in siblings)
            noops = sum(value.get("status") == "noop" for value in siblings)
            unchanged = sum(value.get("status") == "unchanged" for value in siblings)
            warnings = tuple(dict.fromkeys(
                value["preservation_warning"]
                for value in siblings
                if value.get("preservation_warning")
            ))
            self.warning_label.setText(
                tr("This image has blocked operations. No output is planned.")
                if blocked else
                "\n".join(warnings) if warnings else
                tr("Expand the image to inspect its field details.")
            )
            self.before_view.setPlainText(tr("Current values are available under each field."))
            self.after_view.setPlainText(
                "\n".join([
                    trn("{count} valid change", "{count} valid changes", valid).format(count=valid),
                    trn("{count} no-op operation", "{count} no-op operations", noops).format(count=noops),
                    trn("{count} blocked operation", "{count} blocked operations", len(blocked)).format(count=len(blocked)),
                    trn("{count} unchanged field", "{count} unchanged fields", unchanged).format(count=unchanged),
                ])
            )
            output_value = next(
                (
                    value["result"] for value in siblings
                    if value.get("result")
                    and value["result"] != "No output planned"
                ),
                tr("No output planned"),
            )
            self.result_label.setText(
                tr("Output: {output}").format(output=_result_label(output_value))
                if self.execution_contract is not None
                else tr("Preview only. No output will be created.")
            )
            self.source_label.clear()
            technical = [
                tr("Full path: {path}").format(path=row.get('path', ''))
                if isinstance(row, dict) else "",
                self.copy_notice.text(),
            ]

            if self.execution_contract is not None:
                technical.append(
                    tr("Only qualified embedded descriptive metadata changes will be written.")
                )

            if warnings:
                technical.extend(warnings)

            self.technical.setPlainText(
                "\n".join(filter(None, technical))
            )
            return
        self.detail_heading.setText(f"{row['field']} · {row['operation']}")
        status = row.get("status", "unchanged")
        self.warning_label.setText(row.get("warning", "") or {
            "valid": tr("Valid proposed change. No file has been created."),
            "noop": tr("No change required. This operation will not create a copy."),
            "unchanged": tr("This field is unchanged."),
            "blocked": tr("This operation is blocked. No output is planned."),
        }.get(status, ""))
        self.before_view.setPlainText(row.get("before", ""))
        self.after_view.setPlainText(row.get("after", ""))
        self.source_label.clear()
        self.result_label.setText(
            tr("Output: {output}").format(output=_result_label(row.get("result", "No output planned")))
            if self.execution_contract is not None
            else tr("Preview only. No output will be created.")
        )
        technical = [tr("Image: {image}").format(image=row.get('image', ''))]
        if row.get("path"):
            technical.append(tr("Full path: {path}").format(path=row['path']))
        if row.get("targets"):
            technical.append(tr("Metadata targets: {targets}").format(targets=row['targets']))
        if row.get("sources"):
            technical.append(tr("Provenance: {sources}").format(sources=row['sources']))
        if row.get("untouched"):
            technical.append(tr("Existing representations left unchanged: {untouched}").format(untouched=row['untouched']))
        if "sync" in row:
            technical.append(tr("Sync IPTC and XMP: {sync}").format(sync=row['sync']))
        if row.get('identity'):
            technical.append(tr("Source and representation identity:\n{identity}").format(identity=row['identity']))
        for detail in row.get('details', []):
            technical.append(
                tr("{field}\nCurrent: {before}\nProposed: {after}\nProvenance: {sources}\nTargets: {targets}\n{warning}").format(
                    field=detail['field'],
                    before=detail['before'],
                    after=detail['after'],
                    sources=detail['sources'],
                    targets=detail['targets'],
                    warning=detail['warning'],
                )
            )
        if row.get('warning'):
            technical.append(tr("Warnings and blocked reasons: {warning}").format(warning=row['warning']))

        technical.append(self.copy_notice.text())

        if self.execution_contract is not None:
            technical.append(
                tr("Only qualified embedded descriptive metadata changes will be written.")
            )

        parent_item = item.parent()

        if parent_item is not None:
            warnings = tuple(dict.fromkeys(
                value["preservation_warning"]
                for value in (
                    parent_item.child(i).data(0, Qt.UserRole)
                    for i in range(parent_item.childCount())
                )
                if isinstance(value, dict)
                and value.get("preservation_warning")
            ))
            technical.extend(warnings)

        self.technical.setPlainText("\n".join(technical))



def _input_widget(spec, name):
    if spec.multiple or spec.multiline:
        widget = QPlainTextEdit()
        widget.setObjectName(name)
        widget.setPlaceholderText(tr("One value per line") if spec.multiple else "")
        widget.setMinimumHeight(50 if spec.multiple else 60)
        widget.setMaximumHeight(86 if spec.multiple else 100)
        return widget
    widget = QLineEdit()
    widget.setObjectName(name)
    return widget


def _editor_text(widget):
    return widget.toPlainText() if isinstance(widget, QPlainTextEdit) else widget.text()


def _set_editor_text(widget, value):
    widget.blockSignals(True)
    if isinstance(widget, QPlainTextEdit):
        widget.setPlainText(value)
    else:
        widget.setText(value)
    widget.blockSignals(False)




def _batch_value_summary(paths, records, spec, priority=SOURCE_PRIORITY_DEFAULT):
    labels, signatures = [], []
    for path in paths:
        record = records.get(str(Path(path).resolve(strict=False)))
        if record is None:
            state, value = "Scanning", ""
        elif record.error:
            state, value = "Unreadable", record.error
        elif not metadata_write_format(record):
            state, value = "Unsupported", tr("No qualified metadata writer")
        else:
            preferred, _all = preferred_representation(record, spec, priority, QLocale().name())
            if preferred:
                value = preferred.value
                if isinstance(value, list):
                    value = "\n".join(value_text(item) for item in value)
                state, value = ("Present populated", value_text(value)) if value not in (None, "", [], {}) else ("Present but empty", tr("Present but empty"))
            else:
                state, value = _field_summary(record, spec)
        signatures.append((state, value))
        labels.append((Path(path).name, state, value))
    if len(set(signatures)) > 1:
        return tr("Mixed values"), labels
    return (signatures[0][1] if signatures else tr("No images selected")), labels


def profile_batch_values(profile):
    """Translate supported, unqualified profile values to existing controls."""
    from kim_metadata_profiles import validate_metadata_profile
    profile = validate_metadata_profile(profile)
    aliases = {}
    for spec in FIELD_SPECS:
        if spec.exact_exif:
            continue
        for name in (*spec.aliases, spec.key, spec.label):
            aliases[name.casefold()] = spec
    aliases["copyright"] = next(s for s in FIELD_SPECS if s.key == "copyright")
    aliases["usageterms"] = next(s for s in FIELD_SPECS if s.key == "usage")
    values, problems = {}, []
    unspecified = 0
    for field in profile["fields"]:
        selector, value = field["selector"], field["value"]
        if value is None:
            unspecified += 1
            continue
        spec = (
            next((item for item in FIELD_SPECS
                  if item.exact_exif
                  and item.exact_exif.casefold() == selector.casefold()), None)
            if ":" in selector else aliases.get(selector.casefold())
        )
        if spec is None:
            problems.append(
                tr("{selector}: this exact source field is not yet writable through profile loading.").format(
                    selector=selector
                )
                if ":" in selector
                else tr("{selector}: this field is not yet supported by the batch editor.").format(
                    selector=selector
                )
            )
            continue
        if spec.key in values:
            problems.append(
                tr("{selector}: another profile field targets {field}").format(
                    selector=selector, field=tr(spec.label)
                )
            )
            continue
        items = value if isinstance(value, list) else [value]
        if (not spec.multiple and len(items) != 1) or (
            spec.multiple and any("\n" in v or "\r" in v for v in items)
        ):
            problems.append(
                tr("{selector}: value shape does not match {field}").format(
                    selector=selector, field=tr(spec.label)
                )
            )
            continue
        values[spec.key] = "\n".join(items) if spec.multiple else items[0]
    if problems:
        raise ValueError(
            tr("Cannot load this profile:\n{problems}").format(
                problems="\n".join(problems)
            )
        )
    return values, unspecified


class BatchEditDialog(QDialog):
    """Separate batch drafting action. It never writes files."""
    def __init__(self, paths, records, existing=None, parent=None, priority=SOURCE_PRIORITY_DEFAULT,
                 sync_default=False):
        super().__init__(parent)
        self.paths = list(paths)
        self.records = records
        self.existing = existing or {}
        self.priority = priority
        self.sync_default = sync_default
        self.controls = {}
        self.setWindowTitle(tr("KIMng - Batch edit images"))
        self.resize(900, 680)
        self.setMinimumSize(680, 480)
        layout = QVBoxLayout(self)

        heading = QLabel(
            trn(
                "Batch edit {count} image",
                "Batch edit {count} images",
                len(self.paths),
            ).format(count=len(self.paths))
        )
        information_heading(heading)
        layout.addWidget(heading)
        self.image_list = QListWidget()
        self.image_list.setMaximumHeight(72)
        for path in self.paths:
            item = QListWidgetItem(Path(path).name)
            item.setToolTip(path)
            self.image_list.addItem(item)
        layout.addWidget(self.image_list)

        blocked = [path for path in self.paths
                   if (self.records.get(str(Path(path).resolve(strict=False))) is None
                       or self.records[str(Path(path).resolve(strict=False))].error
                       or not metadata_write_format(self.records[str(Path(path).resolve(strict=False))]))]
        self.blocked_notice = QLabel()
        self.blocked_notice.setWordWrap(True)
        self.blocked_notice.setText(
            trn(
                "{count} selected image will remain blocked in Review changes.",
                "{count} selected images will remain blocked in Review changes.",
                len(blocked),
            ).format(count=len(blocked))
            if blocked
            else ""
        )
        self.blocked_notice.setVisible(bool(blocked))
        layout.addWidget(self.blocked_notice)
        self.target_policy = QCheckBox(tr("Use each image’s preferred source and show every target in Review changes"))
        self.target_policy.setObjectName("batch_preferred_source_policy")
        if self.existing:
            self.target_policy.setChecked(any(draft.batch_preferred_source
                                              for draft in self.existing.values()))
        layout.addWidget(self.target_policy)
        self._build_profile_controls(layout)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        scroll.setAlignment(Qt.AlignTop)
        self._batch_scroll = scroll
        self._batch_cards = []
        self._batch_columns = 0
        self._batch_reflow_pending = False
        fields = QGridLayout(content)
        self._batch_grid = fields
        fields.setAlignment(Qt.AlignTop)
        fields.setHorizontalSpacing(12)
        fields.setContentsMargins(2, 2, 2, 4)
        fields.setSpacing(5)
        for spec in FIELD_SPECS:
            card = QFrame()
            card.setFrameShape(QFrame.StyledPanel)
            card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
            box = QVBoxLayout(card)
            box.setContentsMargins(8, 5, 8, 5)
            header = QHBoxLayout()
            label = QLabel(tr(spec.label))
            information_heading(label, increase=0)
            header.addWidget(label)
            summary, _values = _batch_value_summary(self.paths, records, spec, self.priority)
            state = QLabel(summary)
            state.setWordWrap(True)
            header.addWidget(state, 1)
            box.addLayout(header)

            controls = QWidget()
            control_layout = QVBoxLayout(controls)
            control_layout.setContentsMargins(0, 2, 0, 0)
            operation = QComboBox()
            operation.setObjectName(f"batch_operation_{spec.key}")
            for canonical_op in ("Leave unchanged", "Fill empty", "Replace", "Clear"):
                operation.addItem(_operation_label(canonical_op), canonical_op)
            edit = _input_widget(spec, f"batch_value_{spec.key}")
            if isinstance(edit, QPlainTextEdit):
                lines = 3 if spec.multiple else 4
                height = int(
                    edit.fontMetrics().lineSpacing() * lines
                    + edit.document().documentMargin() * 2
                    + edit.frameWidth() * 2 + 4
                )
                edit.setMinimumHeight(height)
                edit.setMaximumHeight(height)
                edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            sync = QCheckBox(tr("Sync IPTC and XMP"))
            sync.setChecked(False)
            sync.setEnabled(bool(spec.iim))
            counterpart = QCheckBox(tr("Create missing counterparts"))
            counterpart.hide()
            sync.toggled.connect(counterpart.setVisible)
            new_target = QCheckBox(tr("Allow a new destination for images where this field is missing"))
            byte_status = QLabel()
            byte_status.hide()
            clear_note = QLabel(tr("Clear removes applicable values from every eligible image in this batch."))
            clear_note.setWordWrap(True)
            clear_note.hide()
            operation.setSizeAdjustPolicy(QComboBox.AdjustToContents)
            operation.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            header.insertWidget(2, operation)
            control_layout.addWidget(edit)
            control_layout.addWidget(sync)
            control_layout.addWidget(counterpart)
            control_layout.addWidget(new_target)
            control_layout.addWidget(clear_note)
            control_layout.addWidget(byte_status)
            box.addWidget(controls)
            self._batch_cards.append(card)

            previous = self.existing.get(spec.key)
            if previous:
                prev_index = operation.findData(previous.operation)
                if prev_index < 0:
                    operation.addItem(_operation_label(previous.operation), previous.operation)
                    prev_index = operation.findData(previous.operation)
                operation.setCurrentIndex(prev_index)
                _set_editor_text(edit, previous.value)
                sync.setChecked(previous.sync)
                counterpart.setChecked(previous.create_counterpart)
                new_target.setChecked(previous.authorize_new_target)
            def update_operation(value, edit=edit, clear_note=clear_note, sync=sync,
                                 counterpart=counterpart, new_target=new_target,
                                 controls=controls):
                active = value != "Leave unchanged"
                controls.setVisible(True)
                edit.setEnabled(active and value != "Clear")
                clear_note.setVisible(value == "Clear")
                for control in (sync, counterpart, new_target):
                    control.setVisible(active and (control is not counterpart or sync.isChecked()))
                self._update_batch_action()
            operation.currentIndexChanged.connect(
                lambda _index, op=operation, fn=update_operation: fn(op.currentData())
            )
            edit.textChanged.connect(lambda *_args, s=spec, w=edit, label=byte_status:
                                     update_iptc_byte_status(s, _editor_text(w), label))
            edit.textChanged.connect(self._update_batch_action)
            update_operation(operation.currentData())
            self.controls[spec.key] = {
                "spec": spec, "controls": controls,
                "operation": operation, "edit": edit, "byte_status": byte_status,
                "sync": sync, "counterpart": counterpart,
                "new_target": new_target,
            }
        scroll.setWidget(content)
        QTimer.singleShot(0, self._reflow_batch_fields)
        layout.addWidget(scroll, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        style_button_box(buttons)
        add = buttons.addButton(tr("Add batch changes"), QDialogButtonBox.AcceptRole)
        self.add_button = add
        add.setDefault(True)
        add.clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        add.setIcon(QIcon.fromTheme("list-add", self.style().standardIcon(QStyle.SP_ArrowForward)))
        buttons.button(QDialogButtonBox.Cancel).setIcon(QIcon.fromTheme("dialog-cancel", self.style().standardIcon(QStyle.SP_DialogCancelButton)))
        layout.addWidget(buttons)
        self.scope_summary = QLabel()
        layout.addWidget(self.scope_summary)
        self.discard_requested = False
        if self.existing:
            discard = buttons.addButton(tr("Discard batch changes"), QDialogButtonBox.DestructiveRole)
            discard.setIcon(QIcon.fromTheme("edit-delete"))
            discard.clicked.connect(self.discard_changes)
        self._update_batch_action()

    def discard_changes(self):
        self.discard_requested = True
        QDialog.accept(self)

    def _update_batch_action(self):
        if not hasattr(self, "add_button"):
            return
        fields = self.selected_fields()
        self.add_button.setEnabled(bool(fields) and len(set(self.paths)) >= 2)
        self.scope_summary.setText(
            tr("Selected images: {images} · Proposed fields: {fields}").format(
                images=len(set(self.paths)), fields=len(fields)
            )
        )

    def accept(self):
        if not self.selected_fields() or len(set(self.paths)) < 2:
            return
        super().accept()



    def selected_fields(self):
        result = {}
        for spec in FIELD_SPECS:
            control = self.controls[spec.key]
            operation = control["operation"].currentData()
            if operation == "Leave unchanged":
                continue
            value = "" if operation == "Clear" else _editor_text(control["edit"])
            result[spec.key] = Draft(operation, value, sync=control["sync"].isChecked(),
                                      create_counterpart=control["counterpart"].isChecked(),
                                      authorize_new_target=control["new_target"].isChecked(),
                                      batch_preferred_source=self.target_policy.isChecked())
        return result


    def _build_profile_controls(self, layout):
        from kim_metadata_profiles import available_metadata_profiles
        from kim_settings_file import read_metadata_profile_document

        group = QGroupBox(tr("Metadata profile"))
        box = QVBoxLayout(group)
        row = QHBoxLayout()
        label = QLabel(tr("&Profile:"))
        row.addWidget(label)
        self.profile_choice = QComboBox()
        label.setBuddy(self.profile_choice)
        self.profile_choice.addItem(tr("Choose a profile…"), None)
        try:
            profiles = available_metadata_profiles(read_metadata_profile_document())
            problem = ""
        except (OSError, ValueError) as exc:
            profiles, problem = [], str(exc)
        for profile in profiles:
            self.profile_choice.addItem(profile["name"], profile)
        self.profile_choice.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.profile_choice.setMinimumContentsLength(24)
        self.profile_choice.setMaximumWidth(
            self.fontMetrics().horizontalAdvance("M" * 38) + 48
        )
        self.profile_choice.view().setMaximumWidth(
            self.profile_choice.maximumWidth()
        )
        row.addWidget(self.profile_choice)

        self.profile_details = QPushButton(tr("Edit profile…"))
        self.profile_details.clicked.connect(self._show_batch_profile_details)
        self.profile_details.setIcon(QIcon.fromTheme("document-edit"))
        row.addWidget(self.profile_details)
        self.profile_new = QPushButton(
            QIcon.fromTheme("document-new"), tr("New profile…")
        )
        self.profile_new.clicked.connect(self._new_batch_profile)
        row.addWidget(self.profile_new)
        row.addStretch(1)
        box.addLayout(row)

        row = QHBoxLayout()
        label = QLabel(tr("&Operation:"))
        row.addWidget(label)
        self.profile_operation = QComboBox()
        self.profile_operation.addItem(tr("Add missing"), "Fill empty")
        self.profile_operation.addItem(tr("Add or replace"), "Replace")
        label.setBuddy(self.profile_operation)
        self.profile_operation.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.profile_operation.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        row.addWidget(self.profile_operation)
        self.profile_load = QPushButton(tr("Load values"))
        self.profile_load.clicked.connect(self._load_profile_values)
        row.addWidget(self.profile_load)
        row.addStretch(1)
        box.addLayout(row)

        self.profile_notice = QLabel(problem)
        self.profile_notice.setTextFormat(Qt.PlainText)
        self.profile_notice.setWordWrap(True)
        box.addWidget(self.profile_notice)
        layout.addWidget(group)
        self.profile_choice.currentIndexChanged.connect(self._refresh_profile_preview)
        self._refresh_profile_preview()
        if problem:
            self.profile_notice.setText(problem)

    def _refresh_profile_preview(self, *_):
        profile = self.profile_choice.currentData()
        self.profile_details.setEnabled(profile is not None)
        self.profile_load.setEnabled(False)
        if profile is None:
            self.profile_notice.setText(
                tr("Load profile values into the fields below, then review the proposed changes.")
            )
            return
        try:
            values, unspecified = profile_batch_values(profile)
        except ValueError as exc:
            self.profile_notice.setText(str(exc))
            return
        self.profile_notice.setText(
            tr("{with_values}; {without_values} will be left unchanged. Destination permissions remain explicit.").format(
                with_values=trn(
                    "{count} field with a value",
                    "{count} fields with values",
                    len(values),
                ).format(count=len(values)),
                without_values=trn(
                    "{count} field without a value",
                    "{count} fields without values",
                    unspecified,
                ).format(count=unspecified),
            )
        )
        self.profile_load.setEnabled(bool(values))

    def _show_batch_profile_details(self):
        from kim_ui import edit_metadata_profile
        edit_metadata_profile(self.profile_choice, self)

    def _new_batch_profile(self):
        from kim_ui import edit_metadata_profile
        edit_metadata_profile(self.profile_choice, self, create=True)

    def _load_profile_values(self):
        profile = self.profile_choice.currentData()
        if profile is None:
            return
        try:
            values, unspecified = profile_batch_values(profile)
        except ValueError as exc:
            self.profile_notice.setText(str(exc))
            return
        for key, value in values.items():
            control = self.controls[key]
            _set_editor_text(control["edit"], value)
            op_index = control["operation"].findData(self.profile_operation.currentData())
            if op_index >= 0:
                control["operation"].setCurrentIndex(op_index)
            update_iptc_byte_status(
                control["spec"], value, control["byte_status"]
            )
        self._update_batch_action()
        self.profile_notice.setText(
            trn(
                "Loaded {count} field. Check the values and target permissions below before adding batch changes.",
                "Loaded {count} fields. Check the values and target permissions below before adding batch changes.",
                len(values),
            ).format(count=len(values))
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if (
            hasattr(self, "_batch_grid")
            and not self._batch_reflow_pending
        ):
            self._batch_reflow_pending = True
            QTimer.singleShot(0, self._reflow_batch_fields)

    def _reflow_batch_fields(self):
        self._batch_reflow_pending = False
        if not hasattr(self, "_batch_grid"):
            return

        minimum_column = (
            self.fontMetrics().horizontalAdvance("M" * 52) + 80
        )
        available = self._batch_scroll.viewport().width()
        margins = self._batch_grid.contentsMargins()
        available -= margins.left() + margins.right()
        columns = (
            2 if available >= (
                minimum_column * 2
                + self._batch_grid.horizontalSpacing()
            ) else 1
        )
        if columns == self._batch_columns:
            return

        while self._batch_grid.count():
            self._batch_grid.takeAt(0)

        self._batch_grid.setColumnStretch(0, 1)
        self._batch_grid.setColumnStretch(1, 1 if columns == 2 else 0)
        self._batch_grid.setColumnMinimumWidth(1, 0)

        for index, card in enumerate(self._batch_cards):
            self._batch_grid.addWidget(
                card, index // columns, index % columns,
                Qt.AlignTop,
            )

        self._batch_columns = columns




class EditorImageList(QListWidget):
    """Native selection keeps its focus/anchor, independently of the edited image."""
    editingRowChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.editing_row = -1
        self._selecting = False
        self.currentRowChanged.connect(self._current_changed)

    def set_editing_row(self, row):
        if row != self.editing_row:
            self.editing_row = row
            self.editingRowChanged.emit(row)

    def _current_changed(self, row):
        if not self._selecting:
            self.set_editing_row(row)

    def mousePressEvent(self, event):
        self._selecting = bool(event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier))
        try:
            super().mousePressEvent(event)
            if not self._selecting and self.indexAt(event.position().toPoint()).isValid():
                self.set_editing_row(self.currentRow())
        finally:
            self._selecting = False

    def keyPressEvent(self, event):
        self._selecting = bool(event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier))
        try:
            super().keyPressEvent(event)
            if not self._selecting:
                self.set_editing_row(self.currentRow())
        finally:
            self._selecting = False


class MetadataEditor(QMainWindow, ListThumbnails):
    HORIZONTAL_SPLITTER_KEY = "metadata/editorHorizontalSplitterSizesV2"
    IMAGE_SPLITTER_KEY = "metadata/editorImagePanelSplitterSizesV2"
    EDIT_TAB, OVERVIEW_TAB, ALL_TAB, ADVANCED_TAB = range(4)

    def __init__(self, paths, preferences=None, *, current_path=None):
        super().__init__()
        self.paths = list(dict.fromkeys(_source_path(Path(path).expanduser()) for path in paths))
        self.records = InspectionCache(32, 32 * 1024 * 1024)
        self._representation_indexes = {}
        self.previews = PreviewImages()
        self.thumbnails = InspectionCache(128, 4 * 1024 * 1024, preview=True)
        self.thumbnail_workers = set()
        self._thumbnail_seen = {}
        self._thumbnail_cursor = 0
        self._icon_paths = set()
        self._path_rows = {path: row for row, path in enumerate(self.paths)}
        self.preferences = preferences or MetadataSourcePreferences()
        self.overview_preferences = OverviewPreferences(self.preferences.settings)
        self.full_records = InspectionCache(4, 64 * 1024 * 1024)
        self.overview_cache = InspectionCache(32, 16 * 1024 * 1024)
        self._overview_scopes = {}
        self._active_overview = None
        self._displayed_overview = None
        self.preview_workers = set()
        self._preview_failures = {}
        self._active_preview = None
        self._active_record = None
        self._active_full = None
        self._load_generation = 0
        self._closing = False
        self._all_requested = None
        self._inspection_record = None
        self._inspection_filter = None
        self._inspection_filter_pending = False
        self._planning_records = {}
        self._pending_action = None
        self._load_paths = []
        self.source_targets = {}
        self.source_drafts = []
        self.sync_overrides = {}
        self.creation_authorizations = {}
        self.counterpart_authorizations = {}
        self.drafts: dict[str, dict[str, Draft]] = {}
        self.batch_sessions = []
        self.gps_drafts = {}
        self._gps_dialog = None
        self._gps_inspection = None
        self._gps_snapshots = {}
        self.worker = None
        self.close_after_worker = False
        self._refreshing = False
        self.setWindowTitle(tr("KIMng Metadata Editor"))
        self.resize(1120, 780)
        self.setMinimumSize(760, 560)

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(10, 7, 10, 5)

        top = QHBoxLayout()
        self.image_heading = QLabel(tr("Loading images…"))
        information_heading(self.image_heading)
        top.addWidget(self.image_heading, 1)
        self.batch_button = QPushButton(tr("Edit selected images…"))
        self.batch_button.setEnabled(False)
        self.batch_button.hide()
        self.batch_button.clicked.connect(self.batch_edit_selected)
        layout.addLayout(top)

        self.splitter = QSplitter(Qt.Horizontal)
        self.left_panel = QWidget()
        self.left_panel.setMinimumWidth(0)
        left = QVBoxLayout(self.left_panel)
        left.setContentsMargins(12, 12, 10, 12)
        left.setSpacing(6)
        self.image_list_panel = QWidget()
        image_list_layout = QVBoxLayout(self.image_list_panel)
        image_list_layout.setContentsMargins(0, 0, 0, 0)
        image_list_layout.addWidget(QLabel(tr("Images")))
        self.file_list = EditorImageList()
        self.image_list = self.file_list
        self.file_list.setIconSize(QSize(48, 36))
        self.file_list.setUniformItemSizes(True)
        self.file_list.verticalScrollBar().valueChanged.connect(lambda: self._pump_thumbnails())
        self.file_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.file_list.editingRowChanged.connect(self._image_changed)
        self.file_list.itemSelectionChanged.connect(self._selection_changed)
        image_list_layout.addWidget(self.file_list, 1)
        selection_actions = QHBoxLayout()
        for text, callback in ((tr("Select all"), self.file_list.selectAll),
                               (tr("Clear selection"), self.file_list.clearSelection)):
            button = QPushButton(text)
            button.clicked.connect(callback)
            selection_actions.addWidget(button)
        image_list_layout.addLayout(selection_actions)
        self.selection_summary = QLabel()
        image_list_layout.addWidget(self.selection_summary)
        self.batch_button.setIcon(QIcon.fromTheme("document-edit"))
        image_list_layout.addWidget(self.batch_button)
        self.image_list_panel.setMinimumHeight(120)

        self.preview = PreviewLabel(responsive=True)
        self.preview.setText(tr("Image preview"))
        self.preview.setFrameShape(QFrame.StyledPanel)
        self.preview.setFrameShadow(QFrame.Sunken)
        self.preview.setAutoFillBackground(True)

        palette = self.preview.palette()
        palette.setColor(
            self.preview.backgroundRole(),
            self.palette().color(self.backgroundRole()),
        )
        self.preview.setPalette(palette)
        left.addWidget(self.preview, 3)
        nav = QHBoxLayout()
        self.previous_button = QPushButton(tr("Previous"))
        self.previous_button.clicked.connect(lambda: self.navigate(-1))
        self.next_button = QPushButton(tr("Next"))
        self.next_button.clicked.connect(lambda: self.navigate(1))
        nav.addWidget(self.previous_button)
        nav.addWidget(self.next_button)

        self.image_info = QLabel(tr("Reading image information…"))
        self.image_info.setWordWrap(True)
        left.addWidget(self.image_info)
        left.addLayout(nav)
        left.addWidget(self.image_list_panel, 2)
        self.splitter.addWidget(self.left_panel)

        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setFrameShape(QFrame.NoFrame)
        self.form_scroll.setMinimumWidth(640)
        self.form_content = QWidget()
        self.fields_layout = QVBoxLayout(self.form_content)
        self.fields_layout.setContentsMargins(4, 1, 4, 4)
        self.fields_layout.setSpacing(5)
        self.field_controls = {}
        self.advanced_scroll = QScrollArea()
        self.advanced_scroll.setWidgetResizable(True)
        advanced = QWidget()
        self.advanced_layout = QVBoxLayout(advanced)
        self.sources_targets_help = QLabel("")
        self.sources_targets_help.setTextFormat(Qt.PlainText)
        self.sources_targets_help.setWordWrap(True)
        self.sources_targets_help.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )
        self.advanced_layout.addWidget(self.sources_targets_help)
        self.sources_gps_section = QGroupBox(tr('GPS location'))
        source_gps_layout = QVBoxLayout(self.sources_gps_section)
        self.sources_gps_status = QLabel()
        self.sources_gps_status.setTextFormat(Qt.PlainText)
        self.sources_gps_status.setWordWrap(True)
        from kim_ui import information_summary
        information_summary(self.sources_gps_status, increase=0)
        source_gps_layout.addWidget(self.sources_gps_status)
        self.sources_gps_actions = QHBoxLayout()
        source_gps_layout.addLayout(self.sources_gps_actions)
        self.sources_gps_representations = QVBoxLayout()
        source_gps_layout.addLayout(self.sources_gps_representations)
        self.advanced_layout.addWidget(self.sources_gps_section)
        self.advanced_scroll.setWidget(advanced)
        self.loading_label = QLabel(tr('Loading metadata…'))
        self.loading_label.setTextFormat(Qt.PlainText)
        self.fields_layout.addWidget(self.loading_label)
        self.retry_metadata = QPushButton(tr('Retry metadata'))
        self.retry_metadata.setIcon(QIcon.fromTheme('view-refresh'))
        self.retry_metadata.clicked.connect(self._retry_metadata)
        self.retry_metadata.hide()
        self.fields_layout.addWidget(self.retry_metadata)
        self.target_notice = QLabel(tr('Changes require review and are saved to new image files.'))
        self.target_notice.setWordWrap(True)
        self.fields_layout.addWidget(self.target_notice)
        pin_row = QVBoxLayout()
        pin_row.setSpacing(5)
        pin_help = QLabel(
            tr("You can pin fields in the All Fields tab to display them in both Browser and Editor.")
        )
        pin_help.setTextFormat(Qt.PlainText)
        pin_help.setWordWrap(True)
        pin_row.addWidget(pin_help)
        configure = QPushButton(tr("Configure fields…"))
        configure.setIcon(QIcon.fromTheme("configure"))
        configure.clicked.connect(self._configure_editor_pins)
        pin_row.addWidget(configure, 0, Qt.AlignLeft)

        self.capture_section = QGroupBox(
            tr('Camera, Capture and Location')
        )
        self.capture_section.setTitle('')
        capture_layout = QVBoxLayout(self.capture_section)

        capture_heading = QLabel(
            tr('Camera, Capture and Location')
        )
        capture_heading_font = capture_heading.font()
        capture_heading_font.setBold(True)
        capture_heading.setFont(capture_heading_font)
        capture_layout.addWidget(capture_heading)
        self.capture_values = {}
        capture_form = QFormLayout()
        for field in PERMANENT_FIELDS:
            value = QLabel(tr('Loading…'))
            value.setTextFormat(Qt.PlainText)
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            capture_form.addRow(tr(field.label), value)
            self.capture_values[field.key] = value
        capture_layout.addLayout(capture_form)
        self.gps_section = QGroupBox(tr('GPS location'))
        gps_layout = QVBoxLayout(self.gps_section)
        self.gps_status = QLabel(tr('Checking GPS location…'))
        self.gps_status.setTextFormat(Qt.PlainText)
        self.gps_status.setWordWrap(True)
        from kim_ui import information_summary
        information_summary(self.gps_status, increase=0)
        self.gps_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        gps_actions = QHBoxLayout()
        from PySide6.QtGui import (
            QPixmap as GlobePixmap,
            QPainter as GlobePainter,
            QPen as GlobePen,
            QPalette as GlobePalette,
        )
        self.view_gps_button = QToolButton()
        self.view_gps_button.setObjectName("viewGpsMapButton")
        globe_image = GlobePixmap(24, 24)
        globe_image.fill(Qt.transparent)
        painter = GlobePainter(globe_image)
        painter.setRenderHint(GlobePainter.Antialiasing)
        pen = GlobePen(self.palette().color(GlobePalette.WindowText))
        pen.setWidthF(1.6)
        painter.setPen(pen)
        painter.drawEllipse(2, 2, 20, 20)
        painter.drawEllipse(8, 2, 8, 20)
        painter.drawLine(2, 12, 22, 12)
        painter.drawLine(4, 7, 20, 7)
        painter.drawLine(4, 17, 20, 17)
        painter.end()
        self.view_gps_button.setIcon(QIcon(globe_image))
        self.view_gps_button.setIconSize(QSize(24, 24))
        self.view_gps_button.setMinimumSize(30, 30)
        self.view_gps_button.setAutoRaise(True)
        self.view_gps_button.setToolTip(tr('View the selected image GPS location on the map'))
        self.view_gps_button.setAccessibleName(tr('View on map'))
        self.view_gps_button.setFocusPolicy(Qt.StrongFocus)
        self.view_gps_button.clicked.connect(self.view_gps_on_map)
        gps_actions.addWidget(self.view_gps_button)
        self.add_gps_button = QPushButton(tr('Add GPS location…'))
        from kim_metadata_gps_actions import configure_gps_location_button
        configure_gps_location_button(self.add_gps_button, False)
        self.add_gps_button.clicked.connect(self.add_gps_location)
        gps_actions.addWidget(self.add_gps_button)
        self.discard_gps_button = QPushButton(tr('Discard change'))
        self.discard_gps_button.clicked.connect(self.discard_gps_proposal)
        self.discard_gps_button.hide()
        gps_actions.addWidget(self.discard_gps_button)
        gps_actions.addStretch(1)
        gps_layout.addLayout(gps_actions)
        gps_layout.addWidget(self.gps_status)
        self.gps_representation_actions = QVBoxLayout()
        gps_layout.addLayout(self.gps_representation_actions)
        capture_layout.addWidget(self.gps_section)
        self.fields_layout.addLayout(pin_row)
        self._pin_signature = None
        self._readonly_pins = {}
        self._pin_order = []
        self.editable_fields_host = QWidget(self.form_content)
        self.editable_fields_host.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.editable_grid = QGridLayout(self.editable_fields_host)
        self.editable_grid.setContentsMargins(0, 0, 0, 0)
        self.editable_grid.setHorizontalSpacing(10)
        self.editable_grid.setVerticalSpacing(6)
        self.editable_grid.setColumnStretch(0, 1)
        self.editable_grid.setColumnStretch(1, 1)
        self.editable_positions = {
            "title": (0, 0, 1, 1),
            "creator": (0, 1, 1, 1),
            "copyright": (1, 0, 1, 1),
            "usage": (1, 1, 1, 1),
            "caption": (2, 0, 1, 2),
            "keywords": (3, 0, 1, 2),
        }
        self.fields_layout.addWidget(self.editable_fields_host)
        self.readonly_fields_host = OverviewSection(self.form_content)
        self.fields_layout.addWidget(self.readonly_fields_host)
        self._build_fields()
        self.advanced_layout.addStretch(1)
        self.fields_layout.addWidget(self.capture_section)
        self.fields_layout.addStretch(1)
        self._refresh_editor_pins()
        self.form_scroll.setWidget(self.form_content)
        self.tabs = QTabWidget()
        from kim_metadata_gps_actions import metadata_sources_button
        self.metadata_sources_button = metadata_sources_button(
            self.tabs, self.open_metadata_settings
        )
        self.tabs.setCornerWidget(
            self.metadata_sources_button, Qt.TopRightCorner
        )
        self.tabs.addTab(self.form_scroll, tr('Edit metadata'))
        self.overview = MetadataOverview(self.preferences, self.overview_preferences, self)
        self.overview.view_gps_on_map = self.view_gps_on_map
        self.overview.configuration_changed.connect(self._reload_overview_preferences)
        self.overview.retry.connect(self._retry_overview)
        self.tabs.addTab(self.overview, tr('Overview'))
        self._build_all_fields()
        self.tabs.addTab(self.advanced_scroll, tr('Sources && targets'))
        self.tabs.currentChanged.connect(self._editor_tab_changed)
        self.splitter.addWidget(self.tabs)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 4)
        self.splitter.setHandleWidth(7)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setSizes([220, 880])
        layout.addWidget(self.splitter, 1)

        self._initialize_metadata_sidebar()

        self.current_preview_path = None

        footer = QHBoxLayout()
        self.pending_label = QLabel(tr("Pending changes: {count}").format(count=0))
        footer.addWidget(self.pending_label, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        style_button_box(self.buttons)
        self.review_button = self.buttons.addButton(tr('Review changes'), QDialogButtonBox.AcceptRole)
        from kim_dialog_buttons import style_button
        style_button(self.review_button, 'review', workflow_colors=True)
        self.review_button.setDefault(True)
        self.review_button.clicked.connect(self.review_changes)
        self.buttons.rejected.connect(self.close)
        footer.addWidget(self.buttons)
        layout.addLayout(footer)
        self.statusBar().showMessage(tr("Metadata changes require review. New files only."))

        if self.paths:
            for path in self.paths:
                item = QListWidgetItem(Path(path).name)
                item.setData(Qt.UserRole, path)
                item.setSizeHint(QSize(0, 40))
                item.setToolTip(path)
                self.file_list.addItem(item)
            initial_row = 0
            if current_path is not None:
                target = _source_path(Path(current_path).expanduser())
                if target in self._path_rows:
                    initial_row = self._path_rows[target]
            self.file_list.setCurrentRow(initial_row)
        else:
            self.image_heading.setText(tr("No images selected"))
            self.review_button.setEnabled(False)
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
        self._selection_changed()
        self._refresh_pending()
        QTimer.singleShot(0, self._restore_splitter_sizes)

    def _build_all_fields(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.all_status = QLabel(tr('Open All fields to inspect complete metadata.'))
        self.all_status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.all_status)
        controls = QHBoxLayout()
        self.all_search = QLineEdit()
        self.all_search.setPlaceholderText(tr('Search all tag names, values, groups or identifiers'))
        self.all_search.textChanged.connect(self._search_all_fields)
        controls.addWidget(self.all_search, 1)
        self.all_progress = QProgressBar()
        self.all_progress.setRange(0, 0)
        self.all_progress.setMaximumWidth(100)
        self.all_progress.hide()
        controls.addWidget(self.all_progress)
        self.all_cancel = QPushButton(tr('Cancel loading'))
        self.all_cancel.clicked.connect(self._cancel_all_fields)
        controls.addWidget(self.all_cancel)
        self.all_retry = QPushButton(tr('Load all fields'))
        self.all_retry.clicked.connect(lambda: self._editor_tab_changed(self.ALL_TAB))
        self.all_retry.hide()
        controls.addWidget(self.all_retry)
        layout.addLayout(controls)
        self.all_model = TagModel(False, self)
        self.all_table = QTableView()
        self.all_table.setModel(self.all_model)
        GPSActionDelegate(self.all_table, self, lambda index: gps_field(index.model().record, index.data(Qt.UserRole))
                          if isinstance(index.data(Qt.UserRole), MetadataEntry) else None)
        self.all_table.setWordWrap(False)
        self.all_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.all_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.all_table.verticalHeader().setDefaultSectionSize(26)
        self.all_table.verticalHeader().hide()
        self.all_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.all_table.selectionModel().currentChanged.connect(self._inspect_entry)
        layout.addWidget(self.all_table, 1)
        self.all_details = QPlainTextEdit()
        self.all_details.setReadOnly(True)
        self.all_details.setMaximumHeight(160)
        layout.addWidget(self.all_details)
        self.all_pin = QAction(tr('Show in Browser overview'), self)
        self.all_pin.setIcon(QIcon.fromTheme('list-add'))
        self.all_pin.setEnabled(False)
        self.all_pin.triggered.connect(self._pin_entry)
        self.all_model.pin_preferences = self.overview_preferences
        self.all_model.pin_destination = 'Browser overview'
        delegate = PinDelegate(self.all_table, self.overview_preferences, 'Browser overview')
        delegate.toggled.connect(lambda index: self._pin_entry(index.data(Qt.UserRole)))
        details = QPushButton(tr('Details'))
        details.setIcon(QIcon.fromTheme('dialog-information'))
        details.clicked.connect(lambda: MetadataDetailsDialog(metadata_alternatives(self._inspected_entry, self._inspection_record), self).exec()
                                if getattr(self, '_inspected_entry', None) else None)
        layout.addWidget(details, 0, Qt.AlignRight)
        configure = QPushButton(tr('Configure overview fields…'))
        configure.clicked.connect(lambda: OverviewFieldsDialog(self.overview_preferences, self).exec())
        layout.addWidget(configure, 0, Qt.AlignLeft)
        self.tabs.addTab(panel, tr('All fields'))

    def _inspect_entry(self, current, _previous=None):
        entry = current.data(Qt.UserRole) if current.isValid() else None
        self._inspected_entry = entry
        self.all_pin.setEnabled(entry is not None)
        text = (
            trn(
                'Structured value ({count} element)',
                'Structured value ({count} elements)',
                len(entry.value),
            ).format(count=len(entry.value))
            if isinstance(entry.value, (dict, list))
            else value_text(entry.value)
        ) if entry else ''
        if len(text) > 1000:
            text = text[:999] + '…'
        self.all_details.setPlainText(
            tr('{name}\nSource: {source}\n{group} · {language}\n{value}').format(
                name=entry.name,
                source=entry.source,
                group=entry.group,
                language=entry.language or tr("No language qualification"),
                value=text,
            )
            if entry else ''
        )
        pinned = entry is not None and self.overview_preferences.is_pinned(entry, self._inspection_record)
        self.all_pin.setText(tr('Remove from Browser overview') if pinned else tr('Show in Browser overview'))

    def _pin_entry(self, entry=None):
        entry = entry if isinstance(entry, MetadataEntry) else getattr(self, '_inspected_entry', None)
        if entry is not None and self._inspection_record is not None:
            try:
                pinned = self.overview_preferences.toggle_entry(entry, self._inspection_record)
                self._inspect_entry(self.all_table.currentIndex())
                self.all_table.viewport().update()
                self._update_overview()
                self._refresh_editor_pins()
                self._pump_load()
                self.statusBar().showMessage(
                    tr('Added to Browser overview') if pinned else tr('Removed from Browser overview'),
                    3500,
                )
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, tr('Cannot change overview fields'), str(exc))

    def _editor_tab_changed(self, index):
        self._reload_overview_preferences()
        if index == self.ALL_TAB:
            current = self._full_record(self._active_path())
            if current is not None and current.error:
                self.full_records.pop(self._active_path(), None)
                self._active_full = None
            self._all_requested = self._active_path()
            if self.worker is not None and (self.worker.fields is not None or self.worker.paths != [self._active_path()]):
                self.worker.requestInterruption()
                self._load_generation += 1
            self._update_all_fields()
            if self._inspection_record is not None and self._inspection_filter is None:
                self._search_all_fields()
        else:
            self._all_requested = None
            if self._inspection_filter is not None:
                self._inspection_filter.requestInterruption()
                self._inspection_filter_pending = False
            if self.worker is not None and self.worker.fields is None:
                self.worker.requestInterruption()
                self._load_generation += 1
        self._pump_load()

    def _reload_overview_preferences(self):
        if self._closing:
            return
        self.overview_preferences.reload()
        previous_priority = tuple(self.preferences.priority)
        self.preferences.reload()
        if tuple(self.preferences.priority) != previous_priority:
            self._refresh_individual(self._active_path())
            self._refresh_pending()
        self._inspect_entry(self.all_table.currentIndex())
        self.all_table.viewport().update()
        self._update_overview()
        self._refresh_editor_pins()
        self._pump_load()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow() and hasattr(self, 'all_table'):
            QTimer.singleShot(0, self._reload_overview_preferences)

    def _cancel_all_fields(self):
        self._all_requested = None
        if self.worker is not None and self.worker.fields is None:
            self.worker.requestInterruption()
            self._load_generation += 1
        self.all_status.setText(tr('Complete metadata loading canceled.'))
        self.all_progress.hide()
        self.all_cancel.hide()
        self.all_retry.show()

    def _overview_snapshot(self, path):
        record = self.overview_cache.get(path)
        if record is None and self._active_overview and self._active_overview[1].path == path:
            stamp, active = self._active_overview
            if stamp == _record_stamp(path, active.sidecars):
                record = active
        scope = self._overview_scopes.get(path)
        if record is not None and scope and scope[0] is record:
            return record, scope[1]
        record = self._record(path)
        return record, frozenset(EDITOR_FIELDS) if record is not None else frozenset()

    def _overview_missing(self, path):
        record, covered = self._overview_snapshot(path)
        if record is not None and record.error:
            return ()
        logical = set()
        qualified = set()
        for selector in covered:
            selection = _select_fields((selector,))
            logical.update(selection.logical_names)
            qualified.update(selection.qualified)
        missing = []
        for selector in self.overview_preferences.selectors:
            selection = _select_fields((selector,))
            if selection.logical_names:
                present = selection.logical_names <= logical
            else:
                languages = [field.language.casefold() for field in self.overview_preferences.fields
                             if field.selector.casefold() == selector.casefold() and field.language]
                present = all(parts in qualified or parts[-1] in logical or any(
                    parts[-1].endswith("-" + language) and
                    parts[-1][:-(len(language) + 1)] in logical for language in languages)
                    for parts in selection.qualified)
            if not present:
                missing.append(selector)
        return tuple(missing)

    def _store_overview(self, path, record, coverage, stamp, weight):
        self.overview_cache.store(path, record, stamp, weight)
        self._active_overview = (stamp, record)
        wanted = frozenset(EDITOR_FIELDS) | frozenset(self.overview_preferences.selectors)
        self._overview_scopes[path] = (record, frozenset(coverage) & wanted)
        keep = set(self.overview_cache) | {path}
        self._overview_scopes = {key: value for key, value in self._overview_scopes.items() if key in keep}

    def _update_overview(self):
        if self.tabs.currentIndex() != self.OVERVIEW_TAB:
            return
        path = self._active_path()
        record, _covered = self._overview_snapshot(path)
        if self._overview_missing(path):
            record = None
        key = (path, id(record), tuple(self.overview_preferences.fields), tuple(self.preferences.priority))
        if key != self._displayed_overview:
            self._displayed_overview = key
            self.overview.set_record(record)

    def _retry_overview(self):
        path = self._active_path()
        self.overview_cache.pop(path, None)
        self._overview_scopes.pop(path, None)
        self._active_overview = None
        if self._record(path) is not None and self._record(path).error:
            self._retry_metadata()
        self._displayed_overview = None
        self._update_overview()
        self._pump_load()

    def _full_record(self, path):
        record = self.full_records.get(path)
        if record is not None:
            return record
        if self._active_full and self._active_full[1].path == path:
            stamp, record = self._active_full
            if stamp == _record_stamp(path, record.sidecars):
                return record
        return None

    def _update_all_fields(self):
        if self.tabs.currentIndex() != self.ALL_TAB:
            return
        record = self._full_record(self._active_path())
        if record is None:
            if self._inspection_record is not None:
                self.all_model.set_record(None)
                self._inspection_record = None
            if self._all_requested:
                self.all_status.setText(tr('Loading all metadata…'))
                self.all_progress.show()
                self.all_cancel.show()
                self.all_retry.hide()
            return
        self.all_progress.hide()
        self.all_cancel.hide()
        self.all_retry.setVisible(bool(record.error))
        self.all_status.setText(
            record.error
            or trn(
                '{count} complete metadata entry',
                '{count} complete metadata entries',
                len(record.entries),
            ).format(count=len(record.entries))
        )
        if record is not self._inspection_record:
            self._inspection_record = record
            self.all_model.set_record(record)
            self._search_all_fields()

    def _search_all_fields(self, *_args):
        if self._inspection_record is None:
            return
        if self._inspection_filter is not None:
            self._inspection_filter.requestInterruption()
            self._inspection_filter_pending = True
            return
        self._inspection_filter_pending = False
        if not self.all_search.text().strip():
            self.all_model.set_record(self._inspection_record)
            return
        worker = TagFilterWorker(self._inspection_record, self.all_search.text(), None, False, self)
        self._inspection_filter = worker
        worker.completed.connect(lambda record, rows: self._inspection_matches(worker, record, rows), Qt.QueuedConnection)
        worker.finished.connect(lambda: self._inspection_finished(worker), Qt.QueuedConnection)
        worker.start()

    def _inspection_matches(self, worker, record, rows):
        if not self._closing and self.tabs.currentIndex() == self.ALL_TAB and not worker.isInterruptionRequested() and record is self._inspection_record:
            self.all_model.set_record(record, rows)
            self.all_status.setText(
                trn(
                    '{shown} of {total} metadata entry',
                    '{shown} of {total} metadata entries',
                    len(record.entries),
                ).format(shown=len(rows), total=len(record.entries))
            )

    def _inspection_finished(self, worker):
        self._inspection_filter = None
        worker.deleteLater()
        if self._closing:
            self._finish_close()
        elif self._inspection_filter_pending:
            self._search_all_fields()

    def _record(self, path):
        if path is None:
            return None
        record = self.records.get(path)
        if record is not None:
            return record
        if self._active_record and self._active_record[1].path == path:
            stamp, record = self._active_record
            if stamp == _record_stamp(path, record.sidecars):
                return record
        if path in self._planning_records:
            stamp, record = self._planning_records[path]
            if stamp == _record_stamp(path, record.sidecars):
                return record
            del self._planning_records[path]
        full = self._full_record(path)
        if full is not None:
            if full.error:
                return full
            selection = _select_fields(EDITOR_FIELDS)
            record = MetadataRecord(path, [entry for entry in full.entries if selection.includes(entry)],
                                    full.sidecars, full.error, full.warnings)
            stamp = _record_stamp(path, record.sidecars)
            weight = self.full_records._items[path][2] if path in self.full_records._items else self.records.budget + 1
            self.records.store(path, record, stamp, weight)
            self._active_record = (stamp, record)
            return record
        return None

    def _retry_metadata(self):
        path = self._active_path()
        self._gps_snapshots.pop(path, None)
        self.records.pop(path, None)
        self._planning_records.pop(path, None)
        self._representation_indexes.pop(path, None)
        self._active_record = None
        full = self._full_record(path)
        if full is not None and full.error:
            self.full_records.pop(path, None)
            self._active_full = None
        self._load_generation += 1
        if self.worker is not None:
            self.worker.requestInterruption()
        self._image_changed(self.file_list.editing_row)

    def _preview_image(self, path):
        image = self.previews.get(path)
        if image is not None:
            return image
        if self._active_preview and self._active_preview[0] == path:
            _path, stamp, image = self._active_preview
            if stamp == _file_stamp(path):
                return image
        return None

    def _wanted_previews(self):
        return (self._active_path(),) if self._active_path() else ()

    def _preview_for(self, path):
        image = self._preview_image(path)
        return (image, "") if image is not None else None

    def _preview_failure(self, path):
        return self._preview_failures.get(path)

    def _ensure_preview(self):
        path = self._active_path()
        if self._closing or not path or self._preview_image(path) is not None or path in self._preview_failures:
            return
        if len(self.preview_workers) >= 2 or any(job.path == path and not job.isInterruptionRequested() for job in self.preview_workers):
            return
        worker = PreviewWorker(path, self)
        self.preview_workers.add(worker)
        worker.completed.connect(self._preview_ready, Qt.QueuedConnection)
        worker.finished.connect(lambda: self._preview_finished(worker), Qt.QueuedConnection)
        worker.start()

    def _preview_ready(self, path, value, stamp):
        if self._closing or path != self._active_path() or stamp != _file_stamp(path):
            return
        image, error = value
        if error:
            self._preview_failures[path] = error
            self.preview.setText(error)
            return
        self.previews.store(path, value, stamp, image.sizeInBytes())
        self._active_preview = (path, stamp, image)
        self._store_thumbnail(path, image, stamp)
        self._refresh_preview()
        self._pump_thumbnails()

    def _preview_finished(self, worker):
        self.preview_workers.discard(worker)
        worker.deleteLater()
        if self._closing:
            self._finish_close()
        else:
            self._ensure_preview()
            self._pump_thumbnails()

    def _next_load(self):
        path = self._active_path()
        if self.tabs.currentIndex() == self.ALL_TAB and self._all_requested == path and self._full_record(path) is None:
            return path, None
        if path and self._record(path) is None:
            return path, EDITOR_FIELDS
        if path and self.tabs.currentIndex() == self.OVERVIEW_TAB:
            missing = self._overview_missing(path)
            if missing:
                return path, missing
        if (path and self.tabs.currentIndex() == self.EDIT_TAB
                and self._record(path) is not None
                and self._full_record(path) is None):
            extra = {
                name for field in self.overview_preferences.fields
                if self._pin_spec(field) is None
                for name in field.selectors
            }
            missing = tuple(
                name for name in self._overview_missing(path)
                if name in extra
            )
            if missing:
                return path, missing
        for candidate in self._load_paths:
            if self._record(candidate) is None:
                return candidate, EDITOR_FIELDS
        return None

    def _pump_load(self):
        if self._closing or self.worker is not None:
            return
        desired = self._next_load()
        if desired is None:
            if self._pending_action:
                action = self._pending_action
                self._pending_action = None
                self._load_paths = []
                QTimer.singleShot(0, self.batch_edit_selected if action == 'batch' else self.review_changes)
            return
        path, fields = desired
        generation = self._load_generation
        worker = MetadataWorker([path], self, fields=fields)
        if fields is not None and fields != EDITOR_FIELDS:
            worker.scope = "overview"
            previous, coverage = self._overview_snapshot(path)
            stamp = _record_stamp(path, previous.sidecars) if previous is not None else None
            if previous is None or self._overview_snapshot(path)[0] is not previous:
                worker.deleteLater()
                QTimer.singleShot(0, lambda: self._image_changed(self.file_list.editing_row))
                return
            worker.previous_overview = previous
            worker.previous_stamp = stamp
            worker.previous_coverage = coverage
            worker.overview_selectors = self.overview_preferences.selectors
            full = self._full_record(path)
            if full is not None and not full.error:
                worker.cached_record = full
                worker.cached_stamp = _record_stamp(path, full.sidecars)
        if fields is None:
            worker.derived_fields = EDITOR_FIELDS
        self.worker = worker
        worker.prepared.connect(lambda records, _previews, _error: self._receive_load(worker, generation, records), Qt.QueuedConnection)
        worker.finished.connect(lambda: self._worker_finished(worker), Qt.QueuedConnection)
        worker.start()

    def _receive_load(self, worker, generation, records):
        if self._closing or generation != self._load_generation:
            return
        for path, record in records.items():
            stamp = worker.stamps.get(path)
            if not record.error and stamp != _record_stamp(path, record.sidecars):
                continue
            if record.error:
                stamp = _record_stamp(path, record.sidecars)
            if worker.scope == "overview":
                self._store_overview(path, record, worker.overview_coverage, stamp, worker.weights[path])
                continue
            if worker.fields is None:
                existing = self._record(path)
                self.full_records.store(path, record, stamp, worker.weights[path])
                self._active_full = (stamp, record)
                if path in worker.derived_records and (existing is None or existing.error):
                    subset = worker.derived_records[path]
                    self.records.store(path, subset, stamp, worker.derived_weights[path])
                    self._active_record = (stamp, subset)
                    self._representation_indexes.pop(path, None)
            else:
                self.records.store(path, record, stamp, worker.weights[path])
                self._representation_indexes.pop(path, None)
                if path == self._active_path():
                    self._active_record = (stamp, record)
                if path in self._load_paths or path in self._proposal_paths():
                    self._planning_records[path] = (stamp, record)
        self._image_changed(self.file_list.editing_row)
        self._selection_changed()
        self._update_all_fields()

    def _proposal_paths(self):
        paths = set(self._descriptive_proposal_paths()) | set(self.gps_drafts)
        return [path for path in self.paths if path in paths]

    def _plan_records(self, paths):
        return {path: record for path in paths if (record := self._record(path)) is not None}

    def _prune_record_working_set(self):
        keep = set(self._load_paths) | set(self._proposal_paths())
        for path in tuple(self._planning_records):
            if path not in keep:
                del self._planning_records[path]
        indexed = set(self.records) | {self._active_path()}
        for path in tuple(self._representation_indexes):
            if path not in indexed:
                del self._representation_indexes[path]

    def _request_paths(self, paths, action):
        missing = [path for path in paths if self._record(path) is None]
        if not missing:
            return False
        self._pending_action = action
        self._load_paths = list(paths)
        for path in paths:
            record = self._record(path)
            if record is not None:
                self._planning_records[path] = (_record_stamp(path, record.sidecars), record)
        self.statusBar().showMessage(tr('Loading metadata for the selected operation…'))
        self._pump_load()
        return True

    @staticmethod
    def _pin_spec(field):
        if field.source or field.language or ":" in field.selector:
            return None
        return {
            "title": "title",
            "description": "caption",
            "keywords": "keywords",
            "creator": "creator",
            "copyright": "copyright",
            "usageterms": "usage",
        }.get(field.selector.casefold())

    def _gps_inspected(self):
        worker, self._gps_inspection = self._gps_inspection, None
        worker.wait()
        if not self._closing and not worker.isInterruptionRequested():
            self._gps_snapshots[worker.path] = worker.snapshot
            while len(self._gps_snapshots) > 4:
                self._gps_snapshots.pop(next(iter(self._gps_snapshots)))
        worker.deleteLater()
        if self._closing: self._finish_close()
        else: self._refresh_gps_section()

    def _refresh_gps_section(self):
        if not hasattr(self, 'gps_status') or self._closing: return
        path = self._active_path()
        snapshot = self._gps_snapshots.get(path)
        if snapshot and 'freshness' in snapshot and proposal_problem(snapshot):
            self._gps_snapshots.pop(path, None); snapshot = None
        proposal = self.gps_drafts.get(path)
        self.view_gps_button.setVisible(bool(path))
        self.discard_gps_button.setVisible(proposal is not None)
        self.add_gps_button.setVisible(bool(snapshot and not snapshot['blocked']) or proposal is not None)
        self.add_gps_button.setEnabled(bool(snapshot) and not snapshot['blocked'])
        from kim_metadata_gps_actions import configure_gps_location_button
        configure_gps_location_button(
            self.add_gps_button,
            bool(proposal or (
                snapshot and snapshot.get('existing')
                and snapshot['existing']['position'] is not None
            ))
        )
        text = (
            editor_gps_description(snapshot)
            if snapshot
            else tr('Checking GPS location…')
            if path
            else tr('Select an image to inspect its GPS location.')
        )
        if proposal:
            from kim_location_ui import position_text
            text += (
                '\n' + tr('Current: {position}').format(position=position_text(proposal['existing']['position']))
                if proposal.get('existing', {}).get('position') is not None
                else '\n' + tr('Current: no embedded camera coordinates.')
            )
            text += '\n' + tr('Proposed: {position}').format(position=position_text(proposal['proposed']['position']))
            problem = proposal_problem(proposal)
            if problem: text += '\n' + problem
            if proposal.get('blocked'): text += '\n' + '\n'.join(proposal['blocked'])
        visible_gps_status = kimng_source_display_text(text)
        self.gps_status.setText(visible_gps_status)
        self.sources_gps_status.setText(visible_gps_status)
        MetadataOverview._clear_layout(self.sources_gps_actions)
        if path:
            context = gps_field(MetadataRecord(path))
            actions = field_actions(self, context)
            self.view_gps_button.setEnabled(True)
            self.view_gps_button.setToolTip(
                tr("View the selected image GPS location on the map")
            )
            self.add_gps_button.setVisible(True)
            self.add_gps_button.setToolTip(actions[1][3])
            add_field_controls(self.sources_gps_actions, self, context)
            self.sources_gps_actions.addStretch(1)
        self.all_table.viewport().update()
        signature = (path, id(snapshot), id(proposal))
        if getattr(self, '_gps_field_signature', None) != signature:
            self._gps_field_signature = signature
            self._refresh_gps_representations(path, snapshot, proposal)
            self._displayed_overview = None
            self._update_overview()
            self._refresh_editor_pins()
        if path and snapshot is None:
            if self._gps_inspection:
                if self._gps_inspection.path != path: self._gps_inspection.requestInterruption()
            else:
                from kim_location_dialog import GPSInspectionWorker
                self._gps_inspection = GPSInspectionWorker(path, self)
                self._gps_inspection.finished.connect(self._gps_inspected)
                self._gps_inspection.start()

    def _refresh_gps_representations(self, path, snapshot, proposal):
        """Keep alternative/proposed coordinates beside their own map controls."""
        from kim_location_ui import position_text
        fields = []
        if snapshot:
            sources = [(path, snapshot.get('existing'))] + [
                (item['source'], item.get('existing')) for item in snapshot.get('sidecars', [])]
            for source, info in sources:
                for record in (info or {}).get('records', []):
                    if source == path and record['category'] == 'camera' and info.get('position') is not None:
                        continue  # The main camera action row already covers this record.
                    provenance = (
                        tr('Embedded image')
                        if source == path
                        else tr('Sidecar {name}').format(name=Path(source).name)
                    )
                    provenance += ' · ' + record['category'] + ' · ' + record['source']
                    position = record['position'] if not info['categories'][record['category']]['issues'] else None
                    fields.append((False, GPSField(path, position, False, provenance,
                        tr('This representation is read-only. Only verified embedded camera GPS can be proposed.'))))
        if proposal:
            fields.append((True, GPSField(path, proposal['proposed']['position'], False,
                                   tr('Proposed embedded camera GPS (unwritten)'))))
        for layout in (self.gps_representation_actions, self.sources_gps_representations):
            MetadataOverview._clear_layout(layout)
            for is_proposed, field in fields:
                row = QHBoxLayout()
                value = QLabel(
                    kimng_source_display_text(field.provenance)
                    + ' · '
                    + (
                        position_text(field.position)
                        if field.position is not None
                        else tr('Incomplete coordinate pair')
                    )
                )
                value.setTextFormat(Qt.PlainText)
                value.setWordWrap(True)
                row.addWidget(value, 1)
                if is_proposed:
                    button = QToolButton()
                    button.setText(tr('View on map'))
                    button.setIcon(QIcon.fromTheme('globe'))
                    button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
                    button.setAutoRaise(True)
                    button.clicked.connect(lambda checked=False, target=field: dispatch(self, target, field_actions(self, target)[0]))
                    row.addWidget(button)
                else:
                    add_field_controls(row, self, field)
                layout.addLayout(row)

    def discard_gps_proposal(self):
        path = self._active_path()
        if path not in self.gps_drafts: return
        answer = QMessageBox.question(self, tr('Discard GPS proposal'),
                                      tr('Discard this unwritten GPS proposal? Other metadata drafts will be kept.'),
                                      QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel)
        if answer == QMessageBox.Discard:
            del self.gps_drafts[path]
            self._refresh_pending()

    def focus_image_path(self, path):
        """Focus an already-loaded image without changing selection or drafts."""
        target = _source_path(Path(path).expanduser())
        row = self._path_rows.get(target)
        if row is None:
            return False
        self.file_list.setCurrentRow(row, QItemSelectionModel.NoUpdate)
        self.file_list.set_editing_row(row)
        self.file_list.scrollToItem(self.file_list.item(row))
        return True

    def apply_external_gps_proposal(self, path, proposal):
        """Attach a validated GPS proposal to an already-loaded image without losing drafts."""
        if self._closing or self._gps_dialog is not None:
            return False
        target = _source_path(Path(path).expanduser())
        if target not in self._path_rows or proposal is None or proposal.get('source') != target:
            return False
        if target in self.gps_drafts:
            answer = QMessageBox.question(
                self, tr('Replace GPS proposal'),
                tr('Replace the existing GPS proposal with a newly inspected proposal?'),
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Yes:
                self.focus_image_path(target)
                self.show()
                self.raise_()
                self.activateWindow()
                self.form_scroll.ensureWidgetVisible(self.gps_section)
                return False
        self.gps_drafts[target] = proposal
        self.focus_image_path(target)
        self._refresh_pending()
        self._refresh_gps_section()
        self.show()
        self.raise_()
        self.activateWindow()
        self.form_scroll.ensureWidgetVisible(self.gps_section)
        return True

    def add_gps_location(self, initial_position=None):
        if self._closing or self._gps_dialog is not None: return
        path = self._active_path()
        if not path: return
        snapshot = self._gps_snapshots.get(path)
        if not snapshot or snapshot['blocked'] or ('freshness' in snapshot and proposal_problem(snapshot)):
            self._refresh_gps_section()
            return
        existing = self.gps_drafts.get(path)
        if existing is not None:
            answer = QMessageBox.question(
                self, tr('Replace GPS proposal'),
                tr('Replace the existing GPS proposal with a newly inspected proposal?'),
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Yes: return
        initial = None
        if existing is not None:
            initial = dict(existing['input'])
        elif (
            isinstance(initial_position, (tuple, list))
            and len(initial_position) == 2
            and all(isinstance(v, (int, float)) for v in initial_position)
        ):
            initial = dict(snapshot.get('initial') or {})
            initial['method'] = 'manual'
            initial['latitude'] = str(initial_position[0])
            initial['longitude'] = str(initial_position[1])
            initial.setdefault('altitude', '')
            initial.setdefault('direction', '')
        from kim_location_dialog import LocationDialog
        dialog = LocationDialog('apply', [path], 'proposal', None, initial=initial)
        dialog.setParent(self, dialog.windowFlags())
        dialog.finished.connect(dialog.deleteLater)
        self._gps_dialog = dialog
        try:
            accepted = dialog.exec() == QDialog.Accepted
            if accepted and not self._closing and dialog.proposal is not None:
                if dialog.proposal.get('source') != path:
                    QMessageBox.warning(self, tr('GPS proposal mismatch'),
                                        tr('GPS proposal belongs to a different image.'))
                else:
                    problem = proposal_problem(dialog.proposal)
                    if problem:
                        QMessageBox.warning(self, tr('GPS proposal changed'), problem)
                    else:
                        self.gps_drafts[path] = dialog.proposal
                        self._refresh_pending()
        finally:
            self._gps_dialog = None
            dialog.reject()
            if self._closing: self._finish_close()

    def _descriptive_proposal_paths(self):
        paths = {path for path, fields in self.drafts.items()
                 if any(draft.operation != 'Leave unchanged' for draft in fields.values())}
        paths.update(path for path, _key, draft in self.source_drafts if draft.operation != 'Leave unchanged')
        paths.update(path for session in self.batch_sessions if session['fields'] for path in session['paths'])
        return [path for path in self.paths if path in paths]

    def _combined_plan(self):
        paths = self._descriptive_proposal_paths()
        plan = build_plan(paths, self._plan_records(paths), self.drafts, 'Combined', self.batch_sessions,
                          self.source_drafts, self.preferences.priority)
        for path in self.paths:
            if path in self.gps_drafts: plan.extend(gps_review_rows(self.gps_drafts[path]))
        return plan

    def _view_camera_gps_field(self):
        path = self._active_path()
        if path:
            context = gps_field(MetadataRecord(path))
            dispatch(self, context, field_actions(self, context)[0])

    def edit_gps_from_report(self, path, position):
        """Return GPS editing to this Editor and retain its drafts."""
        if self._closing or path != self._active_path():
            return

        self.add_gps_location(initial_position=position)

    def view_gps_on_map(self):
        """Inspect GPS without changing the Editor's pending drafts."""
        path = self._active_path()
        if not path:
            QMessageBox.information(
                self, tr("View on map"), tr("Select an image first.")
            )
            return

        try:
            from kim_location_dialog import LocationDialog
            dialog = LocationDialog("report", [path], "create", None)
            dialog.set_report_edit_handler(
                self.edit_gps_from_report
            )
            dialog.exec()
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(
                self, tr("View on map"),
                tr("Could not open the GPS viewer: {error}").format(error=exc)
            )

    def _configure_editor_pins(self):
        if OverviewFieldsDialog(
                self.overview_preferences, self
        ).exec() == QDialog.Accepted:
            self._reload_overview_preferences()

    def _unpin_supported_field(self, key):
        for field in self.overview_preferences.fields:
            if self._pin_spec(field) == key:
                self._unpin_editor_field(field)
                return

    def _unpin_editor_field(self, field):
        try:
            self.overview_preferences.remove_field(field)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr('Cannot change overview fields'), str(exc))
            return
        self._refresh_editor_pins()
        self._refresh_pending()
        self._update_overview()
        self._pump_load()

    def _new_readonly_pin(self, field):
        """Compact read-only presentation shared with Browser conventions."""
        from kim_ui import information_caption, information_value
        card = QFrame()
        information_panel(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 9, 12, 10)
        layout.setSpacing(6)

        heading = QHBoxLayout()
        heading.setSpacing(12)

        title = QLabel(kimng_simple_field_label(field.label))
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(True)
        information_caption(title)
        heading.addWidget(title)

        details = QToolButton()
        details.setIcon(QIcon.fromTheme(
            "dialog-information",
            self.style().standardIcon(QStyle.SP_MessageBoxInformation)
        ))
        details.setAutoRaise(False)
        details.setToolTip(tr("View {field} details").format(field=field.label))
        details.setAccessibleName(tr("View {field} details").format(field=field.label))
        details.setEnabled(False)
        details.clicked.connect(
            lambda _checked=False, selected=field:
            self._readonly_pin_details(selected)
        )
        heading.addWidget(details)

        gps_actions = QHBoxLayout()
        gps_actions.setSpacing(6)

        pin = QToolButton()
        pin.setIcon(QIcon.fromTheme(
            "pin", QIcon.fromTheme("emblem-favorite")
        ))
        pin.setAutoRaise(True)
        pin.setToolTip(tr("Unpin from Browser and Editor"))
        pin.setAccessibleName(tr("Unpin {field}").format(field=field.label))
        pin.clicked.connect(
            lambda _checked=False, selected=field:
            self._unpin_editor_field(selected)
        )
        heading.addWidget(pin)
        heading.addLayout(gps_actions)
        heading.addStretch(1)
        layout.addLayout(heading)

        value = QLabel(tr("Not present"))
        value.setObjectName("readonlyMetadataValue")
        value.setTextFormat(Qt.PlainText)
        value.setWordWrap(True)
        value.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
        )
        value.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Preferred
        )
        information_value(value, increase=2)
        layout.addWidget(value)

        provenance = QLabel()
        provenance.setTextFormat(Qt.PlainText)
        provenance.setWordWrap(True)
        layout.addWidget(provenance)

        self._readonly_pins[field.key] = {
            "card": card,
            "value": value,
            "source": provenance,
            "details": details,
            "gps_actions": gps_actions,
        }
        return card

    def _readonly_pin_details(self, field):
        path = self._active_path()
        if not path:
            return
        record = self._full_record(path)
        if record is None:
            record, _coverage = self._overview_snapshot(path)
        if record and not record.error:
            entries = field.entries(record)
            if entries:
                MetadataDetailsDialog(
                    entries, self, field.label
                ).exec()

    def _refresh_editor_pins(self):
        if not hasattr(self, "_pin_signature"):
            return
        fields = tuple(self.overview_preferences.fields)
        if fields != self._pin_signature:
            for control in self.field_controls.values():
                card = control["card"]
                self.editable_grid.removeWidget(card)
                self.fields_layout.removeWidget(card)
                card.hide()

            for widgets in self._readonly_pins.values():
                card = widgets["card"]
                self.readonly_fields_host.grid.removeWidget(card)
                card.hide()
                card.deleteLater()

            self.readonly_fields_host.fields.clear()
            self.readonly_fields_host.columns = 0
            self._readonly_pins.clear()
            self._pin_order.clear()

            for field in fields:
                if field in PERMANENT_FIELDS or field.key == next(f.key for f in OVERVIEW_DEFAULTS if f.label == 'GPS position'):
                    continue
                key = self._pin_spec(field)
                card = (
                    self.field_controls[key]["card"]
                    if key else self._new_readonly_pin(field)
                )
                if key in self.editable_positions:
                    self.editable_grid.addWidget(
                        card, *self.editable_positions[key])
                elif key:
                    self.fields_layout.insertWidget(
                        self.fields_layout.indexOf(self.capture_section),
                        card)
                else:
                    wide = (
                        len(field.label) > 45
                        or any(
                            "gps" in selector.casefold()
                            for selector in field.selectors
                        )
                    )
                    self.readonly_fields_host.add_field(card, wide)
                card.show()
                self._pin_order.append((field, card, key))

            self.readonly_fields_host.setVisible(bool(self._readonly_pins))
            self._pin_signature = fields

        path = self._active_path()
        base = self._record(path) if path else None
        record = self._full_record(path) if path else None
        if record is None and path:
            record, _coverage = self._overview_snapshot(path)

        missing = (
            set(self._overview_missing(path))
            if path and self._full_record(path) is None
            else set()
        )

        for field in PERMANENT_FIELDS:
            value = self.capture_values[field.key]
            if not record:
                text = tr('Loading…')
            elif record.error:
                text = tr('Metadata unavailable')
            else:
                formatted = self.overview._camera_values(field.label, field.selectors, record)
                entries = field.entries(record)
                sources = list(dict.fromkeys(overview_source(entry, record) for entry in entries))
                text = ' | '.join(formatted) if formatted else tr('Not present')
            value.setText(text)

        for field, card, key in self._pin_order:
            card.setVisible(bool(base and not base.error))
            if key:
                continue

            widgets = self._readonly_pins[field.key]
            value = widgets["value"]
            source = widgets["source"]
            source.hide()
            details = widgets["details"]

            MetadataOverview._clear_layout(widgets['gps_actions'])
            details.setEnabled(False)
            source.clear()
            value.setToolTip("")

            if not base or not record:
                value.setText(tr("Loading…"))
                continue
            if record.error:
                value.setText(tr("Metadata unavailable"))
                continue
            if any(name in missing for name in field.selectors):
                value.setText(tr("Loading pinned value…"))
                continue

            entries = field.entries(record)
            if not entries:
                value.setText(tr("Not present"))
                # Camera GPS actions remain available in the
                # permanent GPS location section, including Add GPS.
                continue

            # GPSAltitude's overview selector also retrieves its reference.
            # That reference is detail data, not a competing altitude value.
            candidates = [item for item in entries if item.name == 'GPSAltitude'] if field in OVERVIEW_DEFAULTS and field.label == 'GPS altitude' else entries
            chosen = preferred_entry(
                candidates, record, self.preferences.priority,
                language_alt=True, locale=QLocale().name()
            )
            if chosen is None and len(candidates) == 1:
                chosen = candidates[0]

            # Match Browser Overview for composite camera fields.
            # Never combine a source- or language-qualified pin with
            # values from another metadata representation.
            if (
                not field.source
                and not field.language
                and field.label in (
                    "Camera",
                    "Image dimensions",
                    "GPS position",
                    "GPS altitude",
                )
            ):
                formatted = self.overview._camera_values(
                    field.label, field.selectors, record
                )
                text = (
                    " | ".join(formatted)
                    if formatted
                    else _entry_value(chosen)
                    if chosen is not None
                    else tr("Multiple representations. See Details.")
                )
            else:
                text = (
                    _entry_value(chosen)
                    if chosen is not None
                    else tr("Multiple representations. See Details.")
                )
            text = str(text)
            value.setText(
                text[:500] + "…" if len(text) > 500 else text
            )
            value.setToolTip(text[:1000])

            # Metadata source details remain available in
            # All fields and the field-details dialog.
            source.clear()
            source.hide()
            actions = widgets['gps_actions']
            MetadataOverview._clear_layout(actions)
            gps_entries = [item for item in entries if is_gps_entry(item)]
            if gps_entries:
                context = gps_field(record, chosen) if chosen is not None else GPSField(path, None, False,
                    tr('Multiple GPS representations'),
                    tr('Choose an exact representation in All fields to inspect its coordinates. Editing is unavailable for this ambiguous field.'))
                if context is not None and not context.camera:
                    add_field_controls(actions, self, context)
                    actions.addStretch(1)
            details.setEnabled(True)

    def _build_fields(self):
        for spec in FIELD_SPECS:
            card = QFrame(self.form_content)
            card.setFrameShape(QFrame.StyledPanel)
            box = QVBoxLayout(card)
            box.setContentsMargins(8, 4, 8, 5)
            box.setSpacing(3)
            heading = QHBoxLayout()
            title = QLabel(tr(spec.label))
            information_heading(title, increase=0)
            heading.addWidget(title)
            pin = QToolButton()
            pin.setIcon(QIcon.fromTheme(
                "pin", QIcon.fromTheme("emblem-favorite")
            ))
            pin.setAutoRaise(True)
            pin.setToolTip(tr("Unpin from Browser and Editor"))
            pin.setAccessibleName(tr("Unpin {field}").format(field=tr(spec.label)))
            pin.clicked.connect(
                lambda _checked=False, key=spec.key:
                self._unpin_supported_field(key)
            )
            heading.addWidget(pin)
            state = QLabel()
            state.setWordWrap(True)
            heading.addStretch(1)
            sync = QCheckBox(tr("Sync IPTC and XMP"))
            sync.setChecked(self.preferences.sync_default and bool(spec.iim))
            sync.setEnabled(bool(spec.iim))

            clear = QPushButton(tr("Clear…"))
            clear.setMaximumWidth(82)
            clear.hide()
            heading.addWidget(clear)
            details = QPushButton(tr("Other metadata sources (0)"))
            details.setMaximumWidth(230)

            heading.addWidget(details)
            box.addLayout(heading)
            advanced = QGroupBox(tr(spec.label))
            advanced_box = QVBoxLayout(advanced)
            advanced_box.addWidget(state)
            advanced_box.addWidget(sync)
            self.advanced_layout.addWidget(advanced)
            advanced.hide()

            conflict = QWidget()
            conflict_layout = QVBoxLayout(conflict)
            conflict_layout.setContentsMargins(0, 0, 0, 0)
            conflict_layout.setSpacing(2)
            conflict.hide()
            advanced_box.addWidget(conflict)

            edit = _input_widget(spec, f"individual_{spec.key}")
            if isinstance(edit, QPlainTextEdit):
                heights = {
                    "creator": (30, 42),
                    "usage": (38, 58),
                    "caption": (68, 120),
                    "keywords": (58, 100),
                }
                minimum, maximum = heights.get(
                    spec.key, (42, 86))
                edit.setMinimumHeight(minimum)
                edit.setMaximumHeight(maximum)
            edit.setEnabled(False)
            box.addWidget(edit)
            note = QLabel()
            note.setWordWrap(True)
            note.hide()
            advanced_box.addWidget(note)
            byte_status = QLabel()
            byte_status.setWordWrap(True)
            byte_status.hide()
            advanced_box.addWidget(byte_status)
            create_target = QCheckBox(tr("Create a new Embedded XMP value"))
            create_target.hide()
            advanced_box.addWidget(create_target)
            create_counterpart = QCheckBox(tr("Create the missing IPTC or XMP counterpart"))
            create_counterpart.hide()
            advanced_box.addWidget(create_counterpart)
            control = {"spec": spec, "card": card, "state": state, "clear": clear,
                       "pin": pin,
                       "details": details, "conflict": conflict, "conflict_layout": conflict_layout,
                       "edit": edit, "note": note, "byte_status": byte_status,
                       "advanced": advanced, "sync": sync, "create_target": create_target,
                       "create_counterpart": create_counterpart}
            self.field_controls[spec.key] = control
            clear.clicked.connect(lambda _checked=False, s=spec: self.clear_individual(s))
            details.clicked.connect(lambda _checked=False, s=spec: self.choose_source(s))
            sync.toggled.connect(lambda checked, s=spec: self.individual_sync_changed(s, checked))
            create_target.toggled.connect(lambda checked, s=spec: self.new_target_changed(s, checked))
            create_counterpart.toggled.connect(lambda checked, s=spec: self.counterpart_changed(s, checked))
            if isinstance(edit, QPlainTextEdit):
                edit.textChanged.connect(lambda s=spec, w=edit: self.individual_changed(s, _editor_text(w)))
            else:
                edit.textChanged.connect(lambda value, s=spec: self.individual_changed(s, value))

    def _active_path(self):
        row = self.file_list.editing_row
        return self.paths[row] if 0 <= row < len(self.paths) else None


    def _restore_splitter_sizes(self):
        self._limit_metadata_sidebar()
        self._refresh_preview()


    def resizeEvent(self, event):
        super().resizeEvent(event)

        if not hasattr(self, "current_preview_path"):
            return

        QTimer.singleShot(0, self._limit_metadata_sidebar)
        QTimer.singleShot(0, self._refresh_preview)

    def _refresh_preview(self):
        path = self.current_preview_path
        image = self._preview_image(path)
        thumbnail = self.thumbnails.get(path) if path else None

        if image is None and thumbnail is not None:
            image = thumbnail[0]

        if image is None:
            return

        if image.isNull():
            self.preview.set_image(image)
            self.preview.setText(tr("Preview unavailable"))
            return

        self.preview.set_image(image)

    def navigate(self, direction):
        row = self.file_list.editing_row
        target = row + direction
        if 0 <= target < len(self.paths):
            self.file_list.setCurrentRow(target, QItemSelectionModel.NoUpdate)
            self.file_list.set_editing_row(target)
            self.file_list.scrollToItem(self.file_list.item(target))

    def _selection_changed(self, *_args):
        if not hasattr(self, "batch_button"):
            return
        count = len(self.file_list.selectedItems())
        if self._pending_action == 'batch':
            selected = {item.data(Qt.UserRole) for item in self.file_list.selectedItems()}
            if selected != set(self._load_paths):
                self._pending_action = None
                self._load_paths = []
        self.selection_summary.setText(
            trn("{count} image selected", "{count} images selected", count).format(count=count)
        )
        self.batch_button.setToolTip(
            tr("Edit {count} selected images").format(count=count)
            if count >= 2
            else tr("Select two or more images with Ctrl+click or Shift+click")
        )
        self.batch_button.setEnabled(count >= 2)
        self.batch_button.setVisible(True)

    def _field_draft(self, path, spec):
        return self.drafts.get(path, {}).get(spec.key)

    def _representations(self, path, spec):
        record = self._record(path)
        if record is None:
            return []
        cached = self._representation_indexes.get(path)
        if cached is None or cached[0] is not record:
            cached = (record, index_metadata_representations(record, FIELD_SPECS))
            self._representation_indexes[path] = cached
        return cached[1][spec.key]

    def _active_representation(self, path, spec):
        representations = self._representations(path, spec)
        selected = self.source_targets.get(path, {}).get(spec.key)
        if selected:
            found = next((item for item in representations if item.target.key == selected.key), None)
            if found:
                return found
        draft = self._field_draft(path, spec)
        if draft and draft.target:
            found = next((item for item in representations if item.target.key == draft.target.key), None)
            if found:
                return found
            if draft.operation != 'Leave unchanged':
                return None
        # Keep the index independent of priority and locale changes.
        preferred, _all = preferred_representation(
            self._record(path), spec, self.preferences.priority, QLocale().name(),
            representations=representations)
        if preferred:
            return preferred
        return None

    def _proposed_target(self, path, spec):
        return new_destination(path, spec, self.preferences.priority)

    def _field_value(self, path, spec):
        draft = self._field_draft(path, spec)
        if draft is not None:
            return draft.value
        representation = self._active_representation(path, spec)
        if not representation:
            return ""
        value = representation.value
        if isinstance(value, list):
            return "\n".join(value_text(item) for item in value)
        if isinstance(value, dict):
            language = representation.language or "x-default"
            value = value.get(language, value.get("x-default", next(iter(value.values()), "")))
        return value_text(value)

    @staticmethod
    def _representation_value(representation):
        if not representation:
            return ""
        value = representation.value
        if isinstance(value, list):
            return "\n".join(value_text(item) for item in value)
        if isinstance(value, dict):
            language = representation.language or "x-default"
            value = value.get(language, value.get("x-default", next(iter(value.values()), "")))
        return value_text(value)

    def open_metadata_settings(self):
        from kim_settings_dialog import MetadataSettingsTab
        from kim_dialog_buttons import style_button_box
        self.preferences.reload()
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("KIMng - Metadata sources"))
        dialog.resize(460, 340)
        layout = QVBoxLayout(dialog)
        tab = MetadataSettingsTab(
            self.preferences, dialog, sources_only=True
        )
        layout.addWidget(tab, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel |
            QDialogButtonBox.RestoreDefaults
        )
        style_button_box(buttons)
        buttons.button(
            QDialogButtonBox.RestoreDefaults
        ).clicked.connect(tab.restore_defaults)

        baseline = tab.snapshot()

        def save_sources():
            try:
                self.preferences.save(priority=tab.snapshot()[0], expected=baseline)
            except (OSError, ValueError) as error:
                QMessageBox.warning(dialog, tr("Cannot save metadata preferences"), str(error))
                return
            dialog.accept()

        buttons.accepted.connect(save_sources)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            # Settings affect future default selection; explicitly selected
            # targets and pending drafts remain pinned to their original source.
            self._refresh_individual(self._active_path())
            self._refresh_pending()

    def choose_source(self, spec):
        path = self._active_path()
        record = self._record(path) if path else None
        if not record:
            return
        representations = ordered_representations(
            self._representations(path, spec), self.preferences.priority, QLocale().name())
        if not representations:
            return
        current = self._active_representation(path, spec)
        dialog = SourceChooserDialog(spec, representations,
                                     current.target if current else None, self)
        if dialog.exec() != QDialog.Accepted or not dialog.selected:
            return
        if current and dialog.selected.target.key == current.target.key:
            return
        draft = self._field_draft(path, spec)
        if draft and draft.operation != "Leave unchanged":
            box = QMessageBox(self)
            box.setWindowTitle(tr("Pending edit for this source"))
            box.setText(
                tr("Keep the pending {field} edit for {source}?").format(
                    field=tr(spec.label),
                    source=draft.target.display if draft.target else tr("the current source"),
                )
            )
            keep = box.addButton(tr("Keep original draft"), QMessageBox.AcceptRole)
            discard = box.addButton(tr("Discard and switch"), QMessageBox.DestructiveRole)
            cancel = box.addButton(tr("Cancel"), QMessageBox.RejectRole)
            style_button(cancel)
            box.exec()
            clicked = box.clickedButton()
            if clicked == cancel:
                return
            if clicked == keep:
                self.source_drafts.append((path, spec.key, draft))
            elif clicked != discard:
                return
            self.drafts.get(path, {}).pop(spec.key, None)
        self.source_targets.setdefault(path, {})[spec.key] = dialog.selected.target
        self._refresh_individual(path)
        self._refresh_pending()


    def individual_sync_changed(self, spec, checked):
        path = self._active_path()
        if not path:
            return
        self.sync_overrides.setdefault(path, {})[spec.key] = bool(checked)
        draft = self._field_draft(path, spec)
        if draft and draft.operation != "Leave unchanged":
            draft.sync = bool(checked)
        self._refresh_individual(path)
        self._refresh_pending()

    def new_target_changed(self, spec, checked):
        path = self._active_path()
        draft = self._field_draft(path, spec) if path else None
        if checked and draft and draft.target and not draft.target.is_new and not self._representations(path, spec):
            draft.target = self._proposed_target(path, spec)
        target = (draft.target if draft and draft.target else
                  self._active_representation(path, spec).target if path and self._active_representation(path, spec)
                  else self._proposed_target(path, spec) if path else None)
        if path and target:
            self.creation_authorizations.setdefault(path, {}).setdefault(spec.key, {})[target.key] = bool(checked)
        if draft:
            draft.authorize_new_target = bool(checked)
            self._refresh_individual(path)
            self._refresh_pending()

    def counterpart_changed(self, spec, checked):
        path = self._active_path()
        draft = self._field_draft(path, spec) if path else None
        target = (draft.target if draft and draft.target else
                  self._active_representation(path, spec).target if path and self._active_representation(path, spec)
                  else self._proposed_target(path, spec) if path else None)
        if path and target:
            self.counterpart_authorizations.setdefault(path, {}).setdefault(spec.key, {})[target.key] = bool(checked)
        if draft:
            draft.create_counterpart = bool(checked)
            self._refresh_pending()

    def _field_is_editable(self, path):
        record = self._record(path)
        return bool(record and not record.error and metadata_write_format(record))

    def _image_changed(self, row):
        path = self.paths[row] if 0 <= row < len(self.paths) else None
        token = (path, _file_stamp(path) if path else None)
        if token != getattr(self, '_selection_token', None):
            self._selection_token = token
            self._load_generation += 1
            self._preview_failures.clear()
            self._active_preview = None
            self._active_record = None
            self._active_full = None
            for worker in self.preview_workers:
                if worker.path != path:
                    worker.requestInterruption()
            if self.worker is not None:
                self.worker.requestInterruption()
            if self._inspection_filter is not None:
                self._inspection_filter.requestInterruption()
            self._inspection_record = None
            self.all_model.set_record(None)
            self._all_requested = path if self.tabs.currentIndex() == self.ALL_TAB else None
        self.current_preview_path = path
        if path:
            if self._preview_image(path) is None and self.thumbnails.get(path) is None:
                self.preview.set_image(QImage())
                self.preview.setText(tr("Loading preview…"))
            else:
                self._refresh_preview()
            record = self._record(path)
            if record is None:
                self.image_info.setText(
                    tr("{name}\nReading image information…").format(name=Path(path).name)
                )
                fmt, dims = tr("Reading…"), ""
            else:
                fmt = detected_file_type(record) or tr("Unknown format")
                width = _metadata_value(record, ("ImageWidth", "ExifImageWidth", "SourceImageWidth"))
                height = _metadata_value(record, ("ImageHeight", "ExifImageHeight", "SourceImageHeight"))
                dims = f"{width} × {height}" if width and height else tr("Dimensions unavailable")
                if record.error:
                    dims += tr(" · Could not read metadata")
                elif not metadata_write_format(record):
                    dims += tr(" · Read-only inspection")
                self.image_info.setText(f"{Path(path).name}\n{fmt} · {dims}")
            self.image_heading.setText(
                tr("Editing image {current} of {total}").format(
                    current=row + 1, total=len(self.paths)
                )
            )
            self.previous_button.setEnabled(row > 0)
            self.next_button.setEnabled(row < len(self.paths) - 1)
        else:
            self.image_heading.setText(tr("No images selected"))
            self.image_info.setText("")
            self.preview.set_image(QImage())
            self.preview.setText(tr("Image preview"))
        self._refresh_individual(path)
        self._refresh_pending()
        record = self._record(path)
        self.loading_label.setText(record.error if record and record.error else tr('Loading metadata…'))
        self.loading_label.setVisible(record is None or bool(record.error))
        self.retry_metadata.setVisible(bool(record and record.error))
        self._refresh_editor_pins()
        self.target_notice.setVisible(bool(record and not record.error))
        self._refresh_pending()
        self._update_all_fields()
        self._update_overview()
        self._ensure_preview()
        self._pump_thumbnails()
        self._pump_load()

    def _clear_layout(self, layout):
        while layout.count():
            child = layout.takeAt(0)
            widget = child.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()
            elif child.layout():
                self._clear_layout(child.layout())

    def _refresh_conflicts(self, path, spec, record, control, state):
        layout = control["conflict_layout"]
        self._clear_layout(layout)
        if not record or state != "Conflicting":
            control["conflict"].hide()
            return
        label = QLabel(tr("Choose a stored value or type an intended replacement."))
        label.setWordWrap(True)
        layout.addWidget(label)
        entries = candidate_conflict_entries(record, spec)
        representations = {}
        for entry in entries:
            source = entry_source(record, entry)
            text = _entry_value(entry)
            key = (source, text)
            representations[key] = representations.get(key, 0) + 1
        for (source, text), occurrences in representations.items():
            row = QHBoxLayout()
            repeated = (
                trn(
                    " ({count} entry)",
                    " ({count} entries)",
                    occurrences,
                ).format(count=occurrences)
                if occurrences > 1
                else ""
            )
            value = QLabel(f"{source}{repeated}: {text}")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            row.addWidget(value, 1)
            use = QPushButton(tr("Use this value"))
            use.clicked.connect(lambda _checked=False, s=spec, v=text:
                                self.choose_conflict_value(s, v))
            row.addWidget(use)
            layout.addLayout(row)
        layout.activate()
        control["conflict"].setMinimumHeight(layout.sizeHint().height())
        control["conflict"].show()

    def _refresh_individual(self, path):
        self._refreshing = True
        record = self._record(path) if path else None
        editable = bool(path and self._field_is_editable(path))

        if record and not record.error and not editable:
            self.target_notice.setText(
                tr("Read-only: metadata writing is not supported for this image format.")
            )
        else:
            self.target_notice.setText(
                tr("Changes require review and are saved to new image files.")
            )

        for spec in FIELD_SPECS:
            control = self.field_controls[spec.key]
            representation = self._active_representation(path, spec) if record else None
            representations = self._representations(path, spec) if record else []
            target = representation.target if representation else (
                self._proposed_target(path, spec) if path and not representations else None)
            if record:
                value = self._field_value(path, spec)
                if record.error:
                    label = tr("Could not read")
                elif not editable:
                    label = tr("Read only")
                elif representation and representation.editable:
                    label = tr("Editing: {source}").format(source=representation.source) + (
                        f" · {representation.language}" if representation.language else "")
                elif representation:
                    label = tr("From: {source} · read only").format(source=representation.source)
                elif representations:
                    label = tr("Choose a metadata source with a single value")
                else:
                    label = tr("Target: {source}").format(source=target.source) if target else tr("Not present")
            else:
                value, label = "", tr("Loading…")
            control["state"].setText(label)
            control["details"].setText(tr("Sources…"))
            control["details"].setToolTip(
                trn(
                    "Inspect or choose among {count} metadata representation",
                    "Inspect or choose among {count} metadata representations",
                    len(representations),
                ).format(count=len(representations))
            )
            control["details"].setEnabled(bool(representations))
            control["details"].setVisible(bool(representations))
            _set_editor_text(control["edit"], value)
            control["edit"].setEnabled(editable and
                                       ((bool(representation) and representation.editable) or not representations))
            control["conflict"].hide()
            has_target = bool(representation and representation.editable)
            control["clear"].setVisible(editable and has_target)
            draft = self._field_draft(path, spec) if path else None
            if draft and draft.operation == "Clear":
                note = tr("Marked to clear. The change remains pending until Review changes.")
            elif not representation and representations:
                note = tr("The preferred source has multiple values. Inspect the alternatives before editing.")
            elif not representation and record and not record.error:
                note = tr("Choose where to store this field in Sources & targets before reviewing.")
            elif value == "" and representation and representation.value not in ("", None, [], {}):
                note = tr("A blank input will not clear metadata. Use Clear to remove it.")
            elif record and not editable:
                note = tr("Editing requires a qualified image format.")
            else:
                note = ""
            control["note"].setText(note)
            control["note"].setVisible(bool(note))
            sync_allowed = (not representation or (representation.editable and
                           representation.source in ("Embedded XMP", "IPTC-IIM")))
            control["sync"].setEnabled(bool(spec.iim) and editable and sync_allowed)
            if not sync_allowed:
                control["sync"].setToolTip(tr("Sync applies to embedded XMP and IPTC-IIM only."))
            else:
                control["sync"].setToolTip("")
            if draft and draft.operation != "Leave unchanged":
                desired_sync = draft.sync
            elif path and spec.key in self.sync_overrides.get(path, {}):
                desired_sync = self.sync_overrides[path][spec.key]
            else:
                desired_sync = self.preferences.sync_default and bool(spec.iim)
            blocker = QSignalBlocker(control["sync"])
            control["sync"].setChecked(desired_sync)
            del blocker
            is_new = bool(draft and draft.target and draft.target.is_new) or (not representation and not representations)
            proposed_target = draft.target if draft and draft.target and draft.target.is_new else target
            control["create_target"].setText(
                tr("Allow new {source} target").format(source=proposed_target.source)
                if proposed_target else tr("Allow new target")
            )
            control["create_target"].setVisible(editable and is_new)
            create_authorized = (draft.authorize_new_target if draft and draft.target and draft.target.key == proposed_target.key
                                 else self.creation_authorizations.get(path, {}).get(spec.key, {}).get(proposed_target.key, False)
                                 if path and proposed_target else False)
            blocker = QSignalBlocker(control["create_target"])
            control["create_target"].setChecked(bool(create_authorized))
            del blocker
            counterpart_missing = False
            if spec.iim and control["sync"].isChecked():
                active_source = representation.source if representation else proposed_target.source
                counterpart_source = "IPTC-IIM" if active_source == "Embedded XMP" else "Embedded XMP"
                counterpart_tag = spec.iim if counterpart_source == "IPTC-IIM" else spec.xmp
                counterpart_missing = not any(item.source == counterpart_source and
                                               item.canonical_target == counterpart_tag
                                               for item in representations)
            control["create_counterpart"].setVisible(
                editable and bool(spec.iim) and control["sync"].isChecked() and counterpart_missing)
            counterpart_authorized = (draft.create_counterpart if draft and draft.target and draft.target.key == target.key
                                      else self.counterpart_authorizations.get(path, {}).get(spec.key, {}).get(target.key, False)
                                      if path and target else False)
            blocker = QSignalBlocker(control["create_counterpart"])
            control["create_counterpart"].setChecked(bool(counterpart_authorized))
            del blocker
            counts_for_iptc = bool(target and target.source == "IPTC-IIM") or control["sync"].isChecked()
            if counts_for_iptc:
                update_iptc_byte_status(spec, value, control["byte_status"])
            else:
                control["byte_status"].hide()
        self._refreshing = False

    def individual_changed(self, spec, value):
        if self._refreshing:
            return
        path = self._active_path()
        record = self._record(path) if path else None
        if not record or not self._field_is_editable(path):
            return
        representation = self._active_representation(path, spec)
        target = representation.target if representation else self._proposed_target(path, spec)
        baseline = self._representation_value(representation)
        if not value:
            operation = "Leave unchanged"
        elif value == baseline:
            operation = "Leave unchanged"
        elif not representation or representation.is_empty:
            operation = "Fill empty"
        else:
            operation = "Replace"
        control = self.field_controls[spec.key]
        authorize_new = control["create_target"].isChecked()


        self.drafts.setdefault(path, {})[spec.key] = Draft(
            operation, value, target, control["sync"].isChecked(),
            control["create_counterpart"].isChecked(),
            authorize_new)
        note = self.field_controls[spec.key]["note"]
        if not value and baseline:
            note.setText(tr("A blank input will not clear metadata. Use Clear to remove it."))
            note.show()
        else:
            note.clear()
            note.hide()
        update_iptc_byte_status(spec, value, self.field_controls[spec.key]["byte_status"])
        self._refresh_pending()

    def choose_conflict_value(self, spec, value):
        widget = self.field_controls[spec.key]["edit"]
        if isinstance(widget, QPlainTextEdit):
            widget.setPlainText(value)
        else:
            widget.setText(value)

    def clear_individual(self, spec):
        path = self._active_path()
        if not path or path not in self.records:
            return
        answer = QMessageBox.question(
            self, tr("Clear metadata"),
            tr("Clear {field} for {name}? This creates a pending proposal for review.").format(
                field=tr(spec.label), name=Path(path).name
            ),
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if answer != QMessageBox.Yes:
            return
        representation = self._active_representation(path, spec)
        if representation is None:
            return
        control = self.field_controls[spec.key]
        self.drafts.setdefault(path, {})[spec.key] = Draft(
            "Clear", "", representation.target, control["sync"].isChecked(),
            control["create_counterpart"].isChecked())
        self._refresh_individual(path)
        self._refresh_pending()

    def show_individual_details(self, spec):
        path = self._active_path()
        record = self._record(path) if path else None
        if not record:
            return
        state, details, sources = field_state(record, spec)
        text = details or tr("{state}: no stored value").format(state=_user_state(state))
        text += "\n\n" + tr("Sources: {sources}").format(sources=sources or tr('None'))
        text += "\n" + tr("Canonical targets: {targets}").format(targets=', '.join(intended_targets(spec)))
        FieldDetailsDialog(tr(spec.label), text, self).exec()

    def batch_edit_selected(self):
        if self._closing:
            return
        selected = {item.data(Qt.UserRole) for item in self.file_list.selectedItems()}
        paths = [path for path in self.paths if path in selected]
        if len(paths) < 2:
            return
        if self._request_paths(paths, 'batch'):
            return
        key = tuple(paths)
        existing = next((session for session in self.batch_sessions
                         if tuple(session["paths"]) == key), None)
        dialog = BatchEditDialog(paths, self._plan_records(paths), existing["fields"] if existing else {}, self,
                                 self.preferences.priority, self.preferences.sync_default)
        if dialog.exec() != QDialog.Accepted:
            self._prune_record_working_set()
            return
        fields = {} if getattr(dialog, "discard_requested", False) else dialog.selected_fields()
        if existing:
            self.batch_sessions.remove(existing)
        if fields:
            pinned_targets = {}
            for spec in FIELD_SPECS:
                draft = fields.get(spec.key)
                if not draft or not (draft.batch_preferred_source or spec.exact_exif):
                    continue
                previous = existing.get("fields", {}).get(spec.key) if existing else None
                same_draft = bool(previous and
                                  (draft.operation, draft.value, draft.sync,
                                   draft.create_counterpart, draft.authorize_new_target,
                                   draft.batch_preferred_source) ==
                                  (previous.operation, previous.value, previous.sync,
                                   previous.create_counterpart, previous.authorize_new_target,
                                   previous.batch_preferred_source))
                if same_draft and spec.key in existing.get("targets", {}):
                    pinned_targets[spec.key] = dict(existing["targets"][spec.key])
                    continue
                per_image = {}
                for path in paths:
                    record = self._record(str(Path(path).resolve(strict=False)))
                    if not record or record.error or not metadata_write_format(record):
                        continue
                    preferred, available = preferred_representation(
                        record, spec, self.preferences.priority, QLocale().name())
                    if preferred:
                        per_image[str(Path(path).resolve(strict=False))] = preferred.target
                    elif available:
                        per_image[str(Path(path).resolve(strict=False))] = None
                    else:
                        per_image[str(Path(path).resolve(strict=False))] = new_destination(
                            path, spec, self.preferences.priority)
                pinned_targets[spec.key] = per_image
            self.batch_sessions.append({"paths": tuple(paths), "fields": fields,
                                       "priority": tuple(self.preferences.priority),
                                       "targets": pinned_targets})
        self._refresh_pending()

    def _refresh_sources_targets(self):
        """Present current sources and controls for proposed changes."""
        if not hasattr(self, "sources_targets_help"):
            return

        path = self._active_path()
        record = self._record(path) if path else None
        changed = []
        descriptions = []

        for spec in FIELD_SPECS:
            control = self.field_controls[spec.key]
            draft = self._field_draft(path, spec) if path else None
            pending = bool(
                draft is not None
                and draft.operation != "Leave unchanged"
            )

            control["advanced"].setVisible(pending)

            if pending:
                changed.append(tr(spec.label))

            if record is None or record.error:
                continue

            active = self._active_representation(path, spec)
            available = self._representations(path, spec)

            if active is not None:
                description = active.source
                if active.language:
                    description += f" ({active.language})"
                if not active.editable:
                    description += tr(" (read-only)")
                if len(available) > 1:
                    other = len(available) - 1
                    description += trn(
                        ", {count} other representation",
                        ", {count} other representations",
                        other,
                    ).format(count=other)
            elif available:
                sources = ", ".join(sorted({
                    item.source for item in available
                }))
                description = tr(
                    "Multiple values ({sources}), choose a source on Edit metadata"
                ).format(sources=sources)
            else:
                description = tr("Not present")

            if pending:
                if draft.target is not None:
                    description += tr(" | Proposed target: {source}").format(source=draft.target.source)
                    if draft.target.language:
                        description += f" ({draft.target.language})"
                    if draft.target.is_new and not draft.authorize_new_target:
                        description += tr(" (authorization required)")
                else:
                    description += tr(" | Change proposed")

            descriptions.append(f"{tr(spec.label)}: {description}")

        lines = [
            tr("Changes require review and are saved to new image files."),
            "",
        ]

        if path is None:
            lines.append(tr("Select an image to inspect its metadata sources."))
        elif record is None:
            lines.append(tr("Loading metadata for this image…"))
        elif record.error:
            lines.append(tr("Metadata could not be read for this image."))
        else:
            priority = " > ".join(
                str(item) for item in self.preferences.priority
            )
            lines.extend([
                tr("Metadata reading priority"),
                priority or tr("Not configured"),
                "",
                tr("Common metadata fields"),
                *descriptions,
                "",
                tr("Camera, GPS, and other technical metadata are available in Overview and All fields."),
            ])

            if changed:
                lines.extend([
                    "",
                    tr("Proposed changes: {fields}").format(fields=", ".join(changed)),
                    tr("Review the storage targets and any required permissions below before opening Review changes."),
                ])
            elif path in self._proposal_paths():
                lines.extend([
                    "",
                    tr("Additional changes are pending for this image."),
                    tr("Their exact targets appear in Review changes."),
                ])
            else:
                lines.extend([
                    "",
                    tr("No changes proposed for this image."),
                    tr("Edit a field on Edit metadata to review its storage target here."),
                ])

        self.sources_targets_help.setText("\n".join(lines))

    def _refresh_pending(self):
        self._refresh_gps_section()
        if not hasattr(self, "pending_label"):
            return
        self._refresh_sources_targets()
        self._prune_record_working_set()
        paths = self._proposal_paths()
        if not paths:
            self.pending_label.setText(tr('Pending changes: {count}').format(count=0))
            self.review_button.setEnabled(False)
            return
        plan = [row for row in self._combined_plan() if not row.get("gps_detail")]
        valid = sum(row.get("status") == "valid" for row in plan)
        blocked = sum(row.get("status") == "blocked" for row in plan)
        count = valid + blocked + sum(bool(row.get('gps')) and row.get('status') == 'noop' for row in plan)
        self.review_button.setEnabled(count > 0)
        if not count:
            self.pending_label.setText(tr("Pending changes: {count}").format(count=0))
            return
        summary = trn(
            "Pending changes: {count} change",
            "Pending changes: {count} changes",
            count,
        ).format(count=count)
        if blocked:
            summary += tr(" · {count} blocked").format(count=blocked)
        self.pending_label.setText(summary)

    def _scan_complete(self, records, previews):
        # Records are extraction snapshots. A refresh can reuse an object, so
        # invalidate its derived values even when its identity is unchanged.
        for path in records:
            self._representation_indexes.pop(path, None)
        self.records.update(records)
        self.previews.update(previews)
        self._image_changed(self.file_list.editing_row)
        self._selection_changed()
        self.statusBar().showMessage(tr("Metadata changes require review. New files only."))

    def _worker_finished(self, worker=None):
        worker = worker or self.worker
        if worker is not self.worker:
            return
        self.worker = None
        worker.deleteLater()
        if self._closing:
            self._finish_close()
        else:
            self._image_changed(self.file_list.editing_row)
            self._pump_load()

    def _finish_close(self):
        if self._gps_dialog is None and self._gps_inspection is None and self.worker is None and not self.preview_workers and self._inspection_filter is None and not self.thumbnail_workers:
            self.close()

    def snapshot_execution_contract(self, destination_directory=None):
        """Create an inspection-only M1 contract, never a publication plan.

        Protected SHA-256 inspection is intentionally not triggered by normal
        GUI refresh or Review Changes. Later milestones must use a worker.
        """
        from kim_metadata_execution_plan import build_execution_contract
        return build_execution_contract(
            self._proposal_paths(),
            self._plan_records(self._descriptive_proposal_paths()),
            self.drafts, self.batch_sessions, self.source_drafts,
            self.gps_drafts, self.preferences.priority,
            destination_directory=destination_directory,
            locale=QLocale().name())

    def review_changes(self):
        if self._closing:
            return
        paths = self._proposal_paths()
        if self._request_paths(self._descriptive_proposal_paths(), 'review'):
            return
        plan = self._combined_plan()
        if not any(row.get("status") in ("valid", "blocked") or row.get("gps") for row in plan):
            self._refresh_pending()
            return
        self.review_and_publish_metadata(paths)

    def review_and_publish_metadata(self, paths):
        """Prepare and approve immutable create-only changes."""
        from copy import deepcopy
        from kim_job import (
            create_job_progress_dialog,
            run_progress_worker,
        )
        from kim_metadata_workflow import run_metadata_worker, finish_metadata_batch
        from kim_metadata_execution_plan import (
            _snapshot,
            _sidecar_names,
            build_execution_contract,
            qualify_editor_review,
            editor_review_rows,
            open_execution_session,
            execute_approved_image,
        )
        from kim_process import ProcessCancelled, checkpoint

        drafts = deepcopy(self.drafts)
        sessions = deepcopy(self.batch_sessions)
        source_drafts = deepcopy(self.source_drafts)
        gps_drafts = deepcopy(self.gps_drafts)
        priority = tuple(self.preferences.priority)
        locale = QLocale().name()

        destination = ""

        class PrepareWorker(QThread):
            def __init__(worker):
                super().__init__()
                worker.contract = None
                worker.rows = None
                worker.error = None

            def run(worker):
                try:
                    with inspection_context(
                        cancelled=worker.isInterruptionRequested
                    ):
                        snapshots = {}

                        for path in paths:
                            checkpoint()
                            snapshots[path] = (
                                _snapshot(path),
                                tuple(
                                    _snapshot(name)
                                    for name in _sidecar_names(path)
                                ),
                            )

                        records = read_metadata(
                            paths, fields=EDITOR_FIELDS
                        )

                        contract = build_execution_contract(
                            paths, records, drafts, sessions,
                            source_drafts, gps_drafts, priority,
                            destination_directory=destination or None,
                            locale=locale,
                        )

                        for image in contract.images:
                            checkpoint()

                            if snapshots.get(image.source) != (
                                image.identity, image.sidecars
                            ):
                                raise ValueError(
                                    tr("Image or sidecars changed during review preparation: {source}").format(
                                        source=image.source
                                    )
                                )

                        contract = qualify_editor_review(contract)

                        worker.contract = contract
                        worker.rows = editor_review_rows(
                            contract, records
                        )

                except ProcessCancelled:
                    pass
                except Exception as exc:
                    worker.error = str(exc)

        while True:
            worker = PrepareWorker()

            progress_dialog = create_job_progress_dialog(
                tr("Preparing metadata review…"),
                tr("Cancel"), 0, 0, self,
            )

            run_progress_worker(progress_dialog, worker)

            if worker.error:
                QMessageBox.warning(
                    self, tr("Metadata review"), worker.error
                )
                return

            if (
                worker.contract is None
                or worker.isInterruptionRequested()
            ):
                return

            review = ReviewDialog(
                worker.rows,
                self,
                len(paths),
                execution_contract=worker.contract,
                destination_directory=destination,
            )

            result = review.exec()

            if result == 131:
                destination = review.destination_directory
                continue

            if (
                result != QDialog.Accepted
                or review.approved_contract is None
            ):
                return

            approved = review.approved_contract
            break

        entries = [
            {
                "source": image.source,
                "target": image.output.path,
                "status": "change",
            }
            for image in approved.images
        ]

        selected = {entry["source"] for entry in entries}

        excluded = [
            {
                "source": image.source,
                "status": "error",
                "error": "; ".join(
                    change.reason for change in image.changes
                    if change.status == "blocked"
                ),
            }
            for image in worker.contract.images
            if image.source not in selected
            and any(
                change.status == "blocked"
                for change in image.changes
            )
        ]

        preservation_warnings = {
            image.source for image in approved.images
            if image.c2pa_removed
        }

        def work(*, cancelled, progress, finished):
            from kim_metadata_execution import execute_metadata_batch

            session = None

            def open_session():
                nonlocal session
                session = open_execution_session(
                    approved, approved_seal=approved.seal,
                )

            def apply_image(entry):
                return execute_approved_image(
                    session, entry["source"],
                    approved_seal=approved.seal,
                )

            def annotate_result(result):
                if result.get("ok") and result["source"] in preservation_warnings:
                    from kim_jpeg_descriptive import CREDENTIAL_COMPLETION_NOTICE

                    result["warning"] = "; ".join(filter(
                        None, (
                            result.get("warning", ""),
                            CREDENTIAL_COMPLETION_NOTICE,
                        )
                    ))

            execute_metadata_batch(
                batch,
                apply_image,
                cancelled=cancelled,
                progress=progress,
                finished=finished,
                verify=open_session,
                annotate_result=annotate_result,
            )

        batch = {"entries": entries}

        results, error, active = run_metadata_worker(
            tr("Write metadata"), batch, work
        )

        completed = {
            result["source"] for result in results
            if result.get("ok")
        }

        for path in completed:
            self.drafts.pop(path, None)

        self.source_drafts[:] = [
            item for item in self.source_drafts
            if item[0] not in completed
        ]

        remaining_sessions = []

        for session in self.batch_sessions:
            remaining = tuple(
                path for path in session["paths"]
                if path not in completed
            )

            if remaining:
                session["paths"] = remaining

                for targets in session.get("targets", {}).values():
                    for path in completed:
                        targets.pop(path, None)

                remaining_sessions.append(session)

        self.batch_sessions[:] = remaining_sessions

        self._image_changed(self.file_list.editing_row)
        self._refresh_pending()

        finish_metadata_batch(
            tr("Write metadata"), batch, excluded, results, error, active
        )

    def closeEvent(self, event):
        paths = self._proposal_paths()
        plan = self._combined_plan() if paths else []
        if self.gps_drafts or any(row.get("status") in ("valid", "blocked") for row in plan):
            answer = QMessageBox.question(
                self, tr("Pending changes"),
                tr("Your proposed changes have not been written. Keep editing or discard them?"),
                QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Discard:
                event.ignore()
                return
            self.drafts.clear()
            self.source_drafts.clear()
            self.batch_sessions.clear()
            self.gps_drafts.clear()
        self._closing = True
        if self._gps_inspection is not None: self._gps_inspection.requestInterruption()
        if self._gps_dialog is not None: self._gps_dialog.reject()
        self._pending_action = None
        for worker in tuple(self.thumbnail_workers):
            worker.requestInterruption()
        for worker in self.preview_workers:
            worker.requestInterruption()
        if self._inspection_filter:
            self._inspection_filter.requestInterruption()
        if self.worker:
            self.worker.requestInterruption()
            if not self.worker.isRunning():
                self.worker.deleteLater()
                self.worker = None
        if self._gps_dialog is not None or self._gps_inspection is not None or self.worker is not None or self.preview_workers or self._inspection_filter is not None or self.thumbnail_workers:
            event.ignore()
            return
        super().closeEvent(event)


    def _limit_metadata_sidebar(self, *_):
        if not hasattr(self, "splitter"):
            return

        if not hasattr(self, "left_panel"):
            return

        available = (
            self.splitter.contentsRect().width()
            - self.splitter.handleWidth()
        )

        if available <= 0:
            return

        target = max(
            1,
            min(
                round(available * 0.30),
                max(1, available - 480),
            ),
        )

        self.left_panel.setMinimumWidth(0)
        self.left_panel.setMaximumWidth(16777215)

        self.left_panel.setMinimumWidth(target)
        self.left_panel.setMaximumWidth(target)

        self.splitter.setSizes([
            target,
            available - target,
        ])

    def _initialize_metadata_sidebar(self):
        self.left_panel.setSizePolicy(
            QSizePolicy.Ignored,
            QSizePolicy.Expanding,
        )

        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)

        QTimer.singleShot(0, self._limit_metadata_sidebar)


def main(argv=None):
    from kim_selection import expand_selection_arguments, qualify_arguments

    argv = expand_selection_arguments(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--"]:
        argv = argv[1:]

    try:
        qualified = qualify_arguments(
            "metadata-edit", ["--", *argv]
        )
    except (OSError, ValueError):
        raise

    if qualified is None:
        return 0

    argv = qualified[1:]

    if not argv:
        raise ValueError(
            tr("Select at least one image.")
        )

    shutdown_requested = False

    def request_shutdown(_signum, _frame):
        nonlocal shutdown_requested
        shutdown_requested = True

    signal.signal(signal.SIGINT, request_shutdown)
    app = QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)
    app.setApplicationName("KIMng Metadata Editor")
    app.setOrganizationName("KIMng")
    window = MetadataEditor(argv)
    window.show()
    shutdown_timer = QTimer()
    shutdown_timer.setInterval(100)
    def process_shutdown_request():
        if shutdown_requested:
            shutdown_timer.stop()
            window.close()
    shutdown_timer.timeout.connect(process_shutdown_request)
    shutdown_timer.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
