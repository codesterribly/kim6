# KIMng development backlog

Last reconciled: December 31, 2026

## Scope

This document contains exclusively unfinished current and future work.
Completed features and historical investigations belong in permanent
documentation and Git history.

The complete local working tree is authoritative. Backlog inclusion alone
does not authorize implementation, commits or pushes.

## 1. Camera and preservation qualification

- **C08**: Qualify genuine Samsung signed Content Credentials media
  when a suitable fixture and supported verifier are available.
- **C09**: Qualify unsupported dependent-thumbnail MPF layouts and
  non-orthogonal transformations if compatible fixtures and a
  preservation contract become available.
- **PRES02**: Decide whether informational MPF disclosures should
  affect the shared preservation classification.
- **VIDEO-PRESERVATION**: Static HDR10, AV1 mastering-display fixed-point quantization,
  and container chroma-location behavior are qualified; HDR10+ and Dolby Vision
  (Profiles 5, 8.1, 8.4) conversion fail closed before review. Remaining open work:
  preserving (rather than refusing) HDR10+ / Dolby Vision dynamic metadata if
  supported by future backends, and verifying VFR iPhone PQ `.mov` excerpt timing.

## 2. Execution and acceptance

- Qualify shared interactive test-driver deadlines and teardown after
  approval, including subsequent nested modal dialogs.

## 3. UI and accessibility

- Complete native Metadata Review responsive-layout qualification
  and resolve the intermittent compact completion-dialog geometry
  assertion in test_gui_acceptance.py.
- Complete native accessibility qualification of shared review and
  representative dialogs, including focus order, keyboard-only
  operation, scaling and screen-reader descriptions. Tab and Shift+Tab
  do not reliably leave the focused file list in native Review Changes.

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
| C07 | DJI Osmo Action 6 D-Log M qualification; no suitable footage available |
| C07-GPS | DJI Osmo Action 6 GPS reduction qualification; no onboard GPS or suitable fixture |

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
