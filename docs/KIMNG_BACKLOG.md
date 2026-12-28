# KIMng development backlog

Last reconciled: December 27, 2026

## Scope

This document contains actionable current and future work. Completed
assignments and historical investigations belong in Git history.

The complete local working tree is authoritative. Backlog inclusion alone
does not authorize implementation, commits or pushes.

## 1. Camera and preservation qualification

- **DJI GPS Remove (C07/C09)**: Blocked by ExifTool MakerNotes offset
  warnings. Enable only after safe removal preserves MPF alignment and
  container validity.
- **DJI GPS Reduce**: Complete interactive Dolphin acceptance if it has
  not already been recorded.
- **C07**: Qualify representative DJI Osmo Action 6 D-Log M footage,
  10-bit color handling and remaining proprietary telemetry.
- **C08**: Qualify Samsung signed Content Credentials policy and exact
  GPS rational representation preservation.
- **C09**: Qualify remaining Rotate, Flip, Flop, custom-angle Rotate and
  Crop cases for dependent-thumbnail MPF containers.
- **PRES02**: Complete demonstrated gaps in preservation classification,
  warning binding and completion reporting for compatible workflows.
- **PRES03**: Qualify safe partial-preservation alternatives for
  specialized camera and geometry representations.
- **VIDEO-PRESERVATION**: Qualify remaining HDR mastering metadata and
  container-specific chroma-location behavior using representative media.

## 2. Execution and acceptance

- **Contact Sheet**: Confirm the optimized annotated tile path in native
  Dolphin use. Functional acceptance was reported. Record the reduced
  subprocess count if quantitative confirmation is still needed.
- **Performance**: Investigate new measured cross-stage redundancies only.
  Preserve necessary source and output verification.
- **PY-BATCH-01**: Expand concurrency only for independently safe
  representations with measured benefit.
- **KDE-001**: Investigate large-selection invocation latency if it
  remains reproducible.

## 3. Shared architecture and infrastructure

### REVIEW-01 / ARCH-08: Shared review lifecycle
- Consolidate compatible destination controls, replanning and review wiring.
- Share warning grouping, incremental eligibility counts and navigation.
- Preserve specialized previews, validation and exact approved publication.

### PLAN-01 / ARCH-07 / ARCH-05D: Planning contracts
- Clarify existing plan, entry, identity and validation contracts.
- Add precise types where useful without changing runtime behavior.
- Remove GUI dependencies from foundational helpers where justified.

### ACTION-01: Action definitions
- Reduce demonstrated duplication between CLI and desktop action definitions.
- Start with Convert/Compress.
- Preserve desktop IDs, ordering, icons, translations and dispatch arguments.

### ARCH-05A / ARCH-09: Configuration ownership
- Separate configuration policy and persistence from Settings presentation.
- Preserve defaults, validation, locking, atomic writes, unknown keys,
  environment overrides, backup/restore and concurrent-change detection.

### ARCH-05B: Metadata presentation
- Consolidate compatible Browser and Editor inspection workers, tag models,
  filtering, caches and detail presentation.
- Preserve duplicate tags, provenance, language alternatives, sidecars
  and pending Editor drafts.

### ARCH-05C / ARCH-12: Icon and Recipe boundary
- Remove Icon's dependency on Recipe-specific image helpers.
- Reuse foundational image inspection and identity services.
- Keep operation-specific eligibility separate.

### ARCH-10 / PY-VIDEO-01: Startup diagnostics
- Consolidate compatible startup checks, translation initialization and
  parented error reporting.
- Keep ordinary Dolphin startup lightweight.

### ARCH-13: Directory aliases
- Resolve demonstrated logical-directory presentation inconsistencies.
- Preserve physical collision checks and reviewed directory bindings.

### Module boundaries
- Split oversized modules along established responsibilities where this
  reduces coupling.
- Remove superseded implementations. Avoid arbitrary file-size targets.

### Performance and execution candidates
- PY-OBS-01: Reuse compatible identity-bound source observations.
- PY-CACHE-01: Reuse qualified geometry and preview observations.
- PY-WORKER-01: Consolidate compatible bounded worker scheduling.
- PY-CAP-01 / PY-CAP-02: Consolidate remaining ImageMagick and FFmpeg
  capability discovery consumers.
- CREATE-06 / GUI01: Address demonstrated large-inventory responsiveness
  and incremental presentation gaps.
- PY-SORT-01: Resolve demonstrated natural-sort inconsistencies.

Use existing execution tracing. Preserve required verification.

## 4. UI and accessibility

- Transform dialog: Improve visual grouping of the eight action buttons.
- Shared review: Consistent status, warning grouping, destination controls,
  keyboard navigation and responsive geometry.
- Set Dates and Video Contact Sheet: Resolve remaining confirmed
  inconsistencies with shared destination and review behavior.
- Accessibility: Qualify accessible names, focus order, scaling,
  keyboard-only operation and screen-reader descriptions.
- Geographic publishing: Complete outstanding cross-publication visual
  qualification where applicable.
- Persist benign geometry and preferences. Reset destructive choices.

## 5. Future functionality

### CONVERT-ENCODERS
- Qualify TIFF JPEG compression and additional raster representations.
- Investigate higher-depth AVIF transparency, independent HEIC alpha and
  profiled grayscale where supported.
- Qualify animation interoperability and remaining JPEG XL layouts.
- Qualify Radiance HDR output, DDS and remaining PAM capabilities where
  supported by existing backends.
- Preserve precision, transparency, color interpretation and lossless guarantees.

### F05: Apple Live Photos
- Build on existing protected still/movie resource recognition.
- Validate associations and resource identity.
- Review complete resource groups and exact destinations together.
- Qualify supported paired operations and coordinated publication.
- Reject ambiguous or incomplete associations.

### F08: Image Journey Map
- Apply system-preferred measurement units consistently to published statistics.
- Address demonstrated static HTML inventory and publication-size issues.
- Complete outstanding cross-publication visual acceptance.
- Preserve geographic privacy disclosures and offline basemap limitations.

### F09: Metadata Profiles and Delivery Compliance
- Extend qualified exact-source assignments beyond implemented targets.
- Qualify additional field types, language alternatives and explicit
  creation consent.
- Reuse existing profile import/export and Editor planning.
- Preserve pending drafts, combined review and transactional publication.

### F14: Image Privacy Inspection
- Build on existing read-only privacy inspection.
- Qualify remaining sensitive metadata and auxiliary-content detection.

## 6. Deferred features

| ID | Description |
| --- | --- |
| CREATE-RAW | Qualified RAW development in Creation |
| CREATE-GALLERY-DOWNLOAD | Optional downloadable originals in HTML Gallery |
| CREATE-03E | Extreme-scale PDF optimization |
| F01 | Advanced metadata container qualification |
| F02 | Extended batch metadata qualification |
| F03 | RAW and XMP sidecar writing |
| F04 | Safe overwrite originals |

Deferred items require explicit approval before implementation.

## 7. Localization

### L10N-01: Translation coverage
- Audit Python, Bash, desktop menus, dialogs, warnings and CLI help.
- Extend existing gettext infrastructure and translation templates.
- Support plural forms, context and translator comments.
- Keep machine-readable identifiers and structured output stable.

### L10N-02: Initial language catalogs
- Spanish
- French
- German
- Brazilian Portuguese
- Simplified Chinese
- Japanese
- Italian
- Korean

Track untranslated entries and linguistic review separately.

### L10N-03: Locale-aware presentation
- Localize human-facing dates, times, numbers, plurals and units.
- Preserve unambiguous storage and interchange formats.
- Accommodate longer translated labels.

### L10N-04: Translation delivery
- Support catalog extraction, merging and compilation.
- Integrate installation and removal of compiled catalogs.
- Preserve gettext overrides and English fallback.
- Document translation contributions.

### L10N-05: Documentation and RTL
- Translate the offline User Guide and public documentation incrementally.
- Qualify Arabic and other right-to-left layouts.
- Preserve readable mixed-direction filenames and paths.

## 8. Shared implementation requirements

- Reuse protected inspections and identity-bound observations.
- Reuse scheduling, cancellation, preview and publication services.
- Preserve operation-specific policy.
- Avoid duplicate metadata readers, map engines and configuration systems.
- Support 10,000 or more items where operation constraints permit.
- Prefer bounded memory and incremental presentation.
- Report production code growth and removed duplication.
