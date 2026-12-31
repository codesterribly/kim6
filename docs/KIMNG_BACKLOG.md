# KIMng development backlog

Last reconciled: December 30, 2026

## Scope

This document contains exclusively unfinished current and future work.
Completed features and historical investigations belong in permanent
documentation and Git history.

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
- Native qualification remains for remaining specialized review dialogs
  (including caller-owned `kim_video_dialog.frame_review` destination
  re-submission and `kim_story_publish` destination changes) where live
  source-change and late-collision behavior should be confirmed in Dolphin.
- Add bounded, asynchronous planned-image previews to recipe-backed Web
  Export review without duplicating preview pipelines or weakening
  mandatory review.

### GPS Viewer capacity
- Qualify read-only GPS reports beyond the current `MAX_FILES = 1000`
  cap (targeting 10,000+ entries) independently of executable editing
  limits, using bounded inspection and presentation.

### Remaining native qualification
- Qualify Icon Generator logical directory aliases in native
  destination pickers.
- Investigate additional inventory or processing bottlenecks only
  where measured evidence establishes a need.

## 4. UI and accessibility

- Shared review: Qualify remaining status presentation, warning
  accessibility, keyboard navigation and responsive geometry gaps.
- Accessibility: Qualify accessible names, focus order, scaling,
  keyboard-only operation and screen-reader descriptions.
- Geographic publishing: Complete outstanding cross-publication visual
  qualification where applicable.

## 5. Future functionality

### CONVERT-ENCODERS
- Qualify additional TIFF compression and raster representations
  (such as bilevel Group4, predictors where supported by libtiff, and
  floating-point/32-bit TIFF).
- Qualify remaining AVIF transparency conversions (`8/16-bit → 10/12-bit`
  blocked by `libheif 1.23.4` shift scaling), independent HEIC alpha
  (blocked because installed `x265` lacks `lossless-alpha` and alters
  alpha even at quality 100), and profiled grayscale with alpha.
- Qualify animation interoperability and remaining JPEG XL layouts.
- Radiance HDR (`.hdr`) output (blocked on non-HDRI
  `ImageMagick 7.1.2-31 Q16`, which hard-clips linear float values
  above `1.0` and mis-transforms linear inputs); revisit only if an HDRI
  build or qualified float backend is approved.
- DDS block-compressed modes `dxt3`, `bc4`, `bc5`, and `bc7` (blocked
  because `ImageMagick 7.1.2-31` silently falls back to `DXT1`/`DXT5`).

### F05: Apple Live Photos (read-only compatibility only)
Standalone Live Photo actions are not part of KIMng. Any future change
requires explicit approval.
- Support HEIC Live Photos whose single `Exif` item carries multi-target
  `cdsc` references (e.g. `IMG_6635.heic`, currently blocked in
  `kim_live_photo._primary_exif`) for read-only recognition compatibility.
- Preserve associations, synchronization information and resource identity
  within existing KIMng operations; reject ambiguous or unsupported links.

### F09: Metadata Profiles and Delivery Compliance
- Extend exact-source assignments beyond the qualified JPEG/TIFF `IFD0`
  ASCII targets.
- Qualify PNG (new `eXIf` chunk introduces `File:ExifByteOrder` under
  strict metadata-scope verification), WebP, AVIF, and HEIC exact-source
  EXIF `IFD0` creation, plus additional field types, structured values,
  and language alternatives for writing.
- Extend delivery compliance rules and explicit target creation where
  supported by qualified metadata writers.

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

### L10N-01: Remaining string coverage
- Audit and wrap remaining dynamic/table strings, installer/uninstaller
  messages, and other Python/desktop modules not yet covered.

### L10N-02: Language catalog completion and review
- Spanish, French, German, Brazilian Portuguese, Simplified Chinese,
  Japanese, Italian, and Korean.
- Complete untranslated entries, review existing fuzzy drafts (notably
  Spanish), verify terminology, and qualify installed catalogs in native
  dialogs and Dolphin menus. Track coverage separately from linguistic
  review.

### L10N-03: Remaining locale-aware formatting
- Extend shared formatting helpers (`format_number`, `format_percent`,
  `format_duration`) to remaining dialogs and human-facing dates/times,
  distances, elevations, and progress rates while preserving explicit
  Imperial/Metric preferences and machine-readable interchange formats.

### L10N-04: Native translation delivery qualification
- Supply human-reviewed translations and re-merge `po/kimng.pot` as
  catalogs evolve.
- Qualify catalog delivery and native localized menus across supported
  installation environments.

### L10N-05: Documentation and RTL
- Translate the offline User Guide and public documentation incrementally.
- Qualify Arabic and other right-to-left layouts and mixed-direction paths.
