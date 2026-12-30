# KIMng development backlog

Last reconciled: December 29, 2026

## Scope

This document contains actionable current and future work. Completed
assignments and historical investigations belong in Git history.

The complete local working tree is authoritative. Backlog inclusion alone
does not authorize implementation, commits or pushes.

## 1. Camera and preservation qualification

- **C07**: Qualify representative DJI Osmo Action 6 D-Log M footage,
  10-bit color handling and remaining proprietary telemetry.
- **C07-GPS**: Qualify coarse-coordinate Reduce using capture-native
  DJI Osmo Action 6 JPEGs with valid nonzero GPS fixes. Resolve the
  MakerNote preservation blocker for GPS Remove without weakening
  fail-closed behavior.
- **C08**: Qualify Samsung signed Content Credentials policy and exact
  GPS rational representation preservation.
- **C09**: Qualify remaining Rotate, Flip, Flop, custom-angle Rotate and
  Crop cases for dependent-thumbnail MPF containers.
- **PRES02**: Complete demonstrated gaps in preservation classification,
  warning binding and completion reporting for compatible workflows.
- **VIDEO-PRESERVATION**: Qualify remaining HDR mastering metadata and
  container-specific chroma-location behavior using representative media.

## 2. Execution and acceptance

- **Performance**: Investigate new measured cross-stage redundancies only.
  Preserve necessary source and output verification.
- **PY-BATCH-01**: Expand concurrency only for independently safe
  representations with measured benefit.
- **KDE-001**: Investigate large-selection invocation latency if it
  remains reproducible.

### Outstanding regression maintenance

- Repair the historical Album two-by-two landscape layout test and
  Print preset interactive test timeout. Qualify remaining publication
  tests using bounded, exception-safe dialog drivers.
- Extend interactive acceptance automation beyond Rotate Apply/Cancel
  to remaining derivative and Creation workflows, including destination
  recovery, source changes and late collisions.

### Measured performance investigation candidates

- Rotation: investigate six full-decode observations for three
  JPEG sources. Preserve independent full source/output verification
  and lossless-transform safety; avoid competing EXIF parsers.

## 3. Shared architecture and infrastructure

### REVIEW-01 / ARCH-08: Shared review lifecycle
- Consolidate remaining demonstrated destination and review duplication.

- Share warning grouping, incremental eligibility counts and navigation.
- Preserve specialized previews, validation and exact approved publication.

### PLAN-01 / ARCH-07 / ARCH-05D: Planning contracts
- Clarify existing plan, entry, identity and validation contracts.
- Add precise types where useful without changing runtime behavior.
- Remove GUI dependencies from foundational helpers where justified.
- Qualify independent exact approved-target binding across remaining
  derivative consumers.
- Audit direct completed-file publication callers, particularly Recipe,
  for final source and destination revalidation before publication.

### ACTION-01: Action definitions
- Reconcile remaining CLI and desktop action inventories where
  duplicated definitions can diverge.
- Preserve desktop IDs, ordering, icons, translations and dispatch arguments.

### ARCH-05A / ARCH-09: Configuration ownership
- Reconcile remaining QSettings ownership and multi-store checkpoint
  orchestration with the shared headless configuration services.
- Implement shared checked metadata preference writes with field-level
  deltas and coordinated conflict detection across Settings, Browser
  and Editor, including Overview preferences.
- Reconcile CLI effective configuration reporting with actual runtime
  defaults, schema validation and environment precedence.
- Reconcile execution tracing coverage in Reset All and selective
  configuration backup/restore after approval of the product policy.
- Preserve defaults, validation, locking, atomic writes, unknown keys,
  environment overrides, backup/restore and concurrent-change detection.

### Directory presentation

- Qualify logical directory alias presentation in Icon Generator.
  Retain canonical destination binding and publication safety.

### Module boundaries
- Split oversized modules along established responsibilities where this
  reduces coupling.
- Remove superseded implementations. Avoid arbitrary file-size targets.

### Performance and execution candidates
- **PY-OBS-01**: Eliminate remaining measured cross-stage source
  inspection duplication beyond qualified header observations. Reuse
  only compatible identity-bound observations with appropriate scope
  and invalidation.
- **PY-CACHE-01**: Extend qualified geometry and preview observation
  reuse where repeated work remains measurable. Preserve memory bounds,
  cancellation and independent output verification.
- **PY-WORKER-01**: Consolidate remaining compatible worker scheduling
  implementations beyond Creation (`ImageSourceInspector`), including
  bounded admission, result delivery, cancellation and stale-result
  rejection.
- **CREATE-06 / GUI01**: Measure and correct remaining large-inventory
  responsiveness problems beyond the model-backed Compression Settings
  inventory. Avoid repeated allocation, full-table rescans and
  unbounded GUI work.

Use existing execution tracing. Preserve required verification.

## 4. UI and accessibility

- Shared review: Consistent status, warning grouping, destination controls,
  keyboard navigation and responsive geometry.
- Accessibility: Qualify accessible names, focus order, scaling,
  keyboard-only operation and screen-reader descriptions.
- Geographic publishing: Complete outstanding cross-publication visual
  qualification where applicable.
- Persist benign geometry and preferences. Reset destructive choices.

## 5. Future functionality

### CONVERT-ENCODERS
- Qualify additional TIFF compression and raster representations
  outside the established encoder contracts.
- Investigate higher-depth AVIF transparency, independent HEIC alpha and
  profiled grayscale where supported.
- Qualify animation interoperability and remaining JPEG XL layouts.
- Qualify Radiance HDR output and remaining DDS representations
  where supported by existing backends.
- Preserve precision, transparency, color interpretation and lossless guarantees.

### F05: Apple Live Photos
- Qualify additional paired still/movie operations.
- Extend representative resource and metadata compatibility coverage.
- Preserve associations, synchronization information and resource
  identity throughout supported processing.
- Qualify coordinated publication, collision handling, cancellation
  and incomplete-group reporting for additional paired operations.
- Reject ambiguous, incomplete or unsupported resource associations.

### F09: Metadata Profiles and Delivery Compliance
- Extend exact-source assignments beyond qualified ASCII JPEG
  IFD0 Artist, Copyright, ImageDescription and Software targets.
- Qualify additional metadata containers, field types, structured
  values and language alternatives.
- Extend delivery compliance rules and explicit target creation
  where supported by qualified metadata writers.
- Reuse existing profile import/export and Editor planning.
- Preserve pending drafts, combined review and transactional publication.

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

### L10N-02: Language catalog completion and review
- Spanish
- French
- German
- Brazilian Portuguese
- Simplified Chinese
- Japanese
- Italian
- Korean

Complete untranslated entries, review terminology and qualify
installed catalogs in native dialogs and Dolphin menus.
Track translation coverage separately from linguistic review.

### L10N-03: Locale-aware presentation
- Localize human-facing dates, times, numbers, plurals and units.
- Preserve unambiguous storage and interchange formats.
- Accommodate longer translated labels.

### L10N-04: Translation delivery
- Audit existing catalog extraction, merging, compilation,
  installation and removal for remaining coverage gaps.
- Preserve gettext overrides and English fallback.
- Complete translation contribution documentation and qualify
  catalog delivery across supported installation environments.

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
