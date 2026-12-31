# KIMng development backlog

Last reconciled: December 31, 2026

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

### Outstanding regression maintenance

- Resolve remaining Affix, Rename and derived policy-context regression
  failures. Qualify their interactive drivers with bounded cancellation
  and teardown.
- Verify remaining historical fault-injection hooks against the current
  Python execution boundaries and assert that the intended faults occur.
- Complete automated assertions of displayed interactive date-preview
  values.
- Extend bounded interactive acceptance where coverage remains incomplete,
  including destination recovery, source changes and late collisions.

## 3. UI and accessibility

- Shared review: Qualify remaining status presentation, warning
  accessibility and keyboard navigation gaps.
- Resolve outstanding Metadata Review responsive-layout assertions and
  the intermittent completion-dialog geometry assertion using measured
  layout contracts.
- Accessibility: Qualify accessible names, focus order, scaling,
  keyboard-only operation and screen-reader descriptions.
- Geographic publishing: Complete browser-rendered qualification of
  published geographic reports, including navigation, map rendering and
  offline behavior where promised.

## 4. Future functionality

### CONVERT-ENCODERS
- Qualify multipage bilevel TIFF Group4 and additional predictors (Zstd/LZMA/float).
- Qualify additional 32-bit TIFF layouts (RGB, alpha, multipage and
  non-default orientation) and additional compression settings.
- Qualify remaining AVIF transparency conversions (`8/16-bit → 10/12-bit`
  blocked by `libheif 1.23.4` shift scaling), independent HEIC alpha
  (blocked because installed `x265` lacks `lossless-alpha` and alters
  alpha even at quality 100), and profiled grayscale with alpha
  for WebP, AVIF and HEIC.
- Qualify currently unsupported cross-format animation conversions,
  including composited pixels, timing, disposal, blending, transparency
  and playback counts. Qualify remaining unsupported JPEG XL layouts.
- Qualify genuine HDR source conversion without clipping or unintended transfer-function changes.
- DDS block-compressed modes `dxt3`, `bc4`, `bc5`, and `bc7` (blocked
  because `ImageMagick 7.1.2-31` silently falls back to `DXT1`/`DXT5`).
- DDS Recipe integration (low priority): extend the existing qualified
  DDS conversion settings into authored Recipes without introducing a
  competing encoder configuration or execution path.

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

## 5. Shelved features

| ID | Description |
| --- | --- |
| CREATE-RAW | Qualified RAW development in Creation |
| CREATE-GALLERY-DOWNLOAD | Optional downloadable originals in HTML Gallery |
| CREATE-03E | Extreme-scale PDF optimization |
| F01 | Advanced metadata container qualification |
| F02 | Extended batch metadata qualification |
| F03 | RAW and XMP sidecar writing |
| F04 | Safe overwrite originals |

Shelved items are inactive and excluded from development planning.
Do not recommend or revisit them unless explicitly requested.

## 6. Localization

Dedicated localization work is deferred until the end of development.
Preserve the existing gettext infrastructure and catalog delivery.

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
