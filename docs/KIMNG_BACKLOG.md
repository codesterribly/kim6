# KIMng development backlog

Last reconciled: December 30, 2026

## Scope

This document contains actionable current and future work. Completed
assignments and historical investigations belong in Git history.

The complete local working tree is authoritative. Backlog inclusion alone
does not authorize implementation, commits or pushes.

## 1. Camera and preservation qualification

- **C07**: Qualify genuine DJI Osmo Action 6 D-Log M footage.
  Faithful remuxing of DJI telemetry and timecode remains blocked by
  backend capability.
- **C07-GPS**: Qualify coarse-coordinate Reduce using capture-native
  DJI Osmo Action 6 JPEGs with valid nonzero GPS fixes.
- **C08**: Qualify genuine Samsung signed Content Credentials media
  when a suitable fixture and supported verifier are available.
- **C09**: Qualify unsupported dependent-thumbnail MPF layouts and
  non-orthogonal transformations if compatible fixtures and a
  preservation contract become available.
- **PRES02**: Decide whether informational MPF disclosures should
  affect the shared preservation classification.
- **VIDEO-PRESERVATION**: Qualify remaining HDR mastering metadata and
  container-specific chroma-location behavior with genuine camera HDR
  media. Track AV1 mastering-display precision separately.

## 2. Execution and acceptance

- **Performance**: Investigate new measured cross-stage redundancies only.
  Preserve necessary source and output verification.
- **KDE-001**: Measure native Dolphin menu construction, KIO argument
  expansion and Wayland first paint for disposable large selections.
  Keep dispatch and inspection timings separate.

### Outstanding regression maintenance

- Replace stale DJI GPS Reduce test expectations and unsafe direct
  access to original camera fixtures. Preserve invalid-fix rejection
  and use disposable copies obtained through protected inspection.
- Qualify remaining legacy interactive publication drivers with bounded
  cancellation and teardown.
- Extend bounded interactive acceptance beyond the covered core paths,
  including destination recovery, source changes and late collisions.
- Confirm Resize and Rotate review-actionable milestones and Metadata
  Browser first-preview milestones in a native Wayland session.

## 3. Shared architecture and infrastructure

### REVIEW-01: Shared review lifecycle
- Investigate remaining measured review duplication and incremental
  eligibility accounting beyond the consolidated summary passes.
- Qualify remaining review navigation and destination lifecycle
  consumers where demonstrated defects remain.
- Preserve specialized previews, operation-specific validation
  and exact approved publication.

### ARCH-05A / ARCH-09: Configuration ownership
- Reconcile remaining multi-store checkpoint orchestration.
- Decide execution tracing inclusion in Reset All and selective
  configuration backup and restore before implementation.
- Preserve existing checked-write, locking and conflict detection
  contracts.

### Remaining module boundaries
- Assess independent Image Health export and correction-review
  orchestration where separation demonstrably reduces coupling.
- Assess Settings checkpoint-controller and page-construction
  boundaries without duplicating persistence contracts.

### Remaining native qualification
- Qualify Icon Generator logical directory aliases in native
  destination pickers.
- Measure and evaluate direct model sorting for the 10,000-row
  `TableModel` / `InventoryProxy` sorting bottleneck (`~810 ms`
  baseline due to PySide6 C++→Python virtual-method dispatch).
- Investigate additional inventory or processing bottlenecks only
  where measured evidence establishes a need.

## 4. UI and accessibility

- Shared review: Qualify remaining status presentation, warning
  accessibility, keyboard navigation and responsive geometry gaps.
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
