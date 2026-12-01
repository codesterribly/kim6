# KIMng implementation status

Updated: December 1, 2026

Design authority:

- [KIMng UI Design](KIMNG_UI_DESIGN.md)
- [KIMng Architecture](KIMNG_ARCHITECTURE.md)

This document records development status. It does not define
additional design requirements or authorize new work.

## Accepted and recently completed

| Area | Status |
|---|---|
| PDF conversion and image extraction | Accepted |
| Compression preview and encoded artifact reuse | Accepted; c547be2 |
| Icon reviewed-render reuse | Accepted; c6c4b86 |
| Icon generator | Further optimization shelved |
| Gallery adjacent-image preloading | Implemented; 862a450 |
| Recipe processing and planning optimization | Implemented; 96e45aa |
| Recipe lossless JPEG transforms | Implemented; 862a450 |

The accepted icon optimization reduced complex SVG folder
publication time by 37.44 percent and ZIP publication time
by 39.80 percent in the qualified benchmark.

## Active responsiveness and scalability campaign

| ID | Scope | Status |
|---|---|---|
| PERF-004A | Dispatcher helper overhead baseline | Qualified |
| PERF-004B | Combined Convert entry retrieval | Six-image live conversion passed |
| PERF-004F.1 | Selection preparation and protected PSD batch scan | Benchmark qualified; 1,000 images 51.646s to 4.291s; installed runtime verified |
| PERF-004F.2 | Remaining first-window latency | Still observed on homebase; unresolved |
| UI-001 | Shared sortable review tables and status filtering | Sorting confirmed on homebase; remaining filter qualification pending |
| UI-002 | Explicit independent partial-batch approval | Mixed-batch conversion succeeded on homebase; standard button wording restored locally |
| PERF-004G | Inspection and thumbnail scalability | Pending |
| UI-003 | Migration to compatible dialogs | Pending |

Installed Convert testing identified:

| Selected images | Ready | Blocked |
|---:|---:|---:|
| 6 | 6 | 0 |
| 128 | 122 | 6 |
| 524 | 511 | 13 |

The six-image conversion succeeded. Larger selections
experienced substantial delays before Review Changes
appeared, and blocked entries prevented partial approval.

The PSD batch signature scan and linear-time duplicate
detection changes require benchmarking and live acceptance.

The broader dispatcher optimization remains paused while
large-selection responsiveness is addressed.

## Convert responsiveness follow-up

Live testing confirmed sortable columns and successful independent
partial conversion. Initial window latency remains unresolved.

Destination changes previously repeated complete source inspection.
Identity-bound source observation reuse and batched selection identity
checks are implemented locally, pending qualification.

The standard Apply Changes button wording remains mandatory.

## Other performance candidates

| ID | Scope |
|---|---|
| PERF-005 | Web Export inspection reuse |
| PERF-006 | Resize decoding efficiency |
| PERF-007 | Collage composition efficiency |
| PERF-008 | Conversion inspection and processing efficiency |
| PERF-009 | Slideshow frame preparation and probing |
| PERF-010 | Contact sheet and PDF processing |

These are candidates, not authorized concurrent work.

## Existing implementations

The following functionality exists in the repository:

- Image conversion, compression and transformations.
- Crop, resize, rotate and flip.
- Image metadata removal and applicable rights/date actions.
- Standalone read-only Metadata Browser.
- Two-image metadata comparison.
- Metadata Editor read-only change planner.
- Browser/Editor Dolphin integration and metadata preferences.
- GPS viewing, maps, editing and proposed locations.
- Recipe library, editor, runner and built-in catalog.
- Gallery and photo story publication.
- Icon generation.
- Video conversion, utilities, contact sheets and slideshows.
- PDF and composed image publication workflows.

Implementation presence does not establish universal final
acceptance. Inspect the authoritative working tree before
classifying a particular feature or subworkflow.

## Deferred or cancelled

- Actual Metadata Editor writing remains separately deferred.
- CSV metadata import remains deferred.
- Broader video metadata editing remains deferred.
- Target-file-size compression remains cancelled.
- Icon renderer optimization remains shelved.
- Size-specific optical icon artwork is outside current scope.

Do not reopen deferred or cancelled work without authorization.

## Stabilization and verification

Known unrelated regression assertion discrepancies remain
deferred during active development.

Current implementation evidence is incomplete for some
recently added workflows. Do not infer acceptance from
successful installation, passing headless tests or an
implementation commit alone.

Record actual status changes here as each milestone
is qualified and explicitly accepted.

## Latest responsiveness qualification

- Direct installed-runtime copy measured with 160 disposable
  images: 582 ms from dispatcher entry to first paint.
- Initial planning requested at 609 ms, after first paint.
- Actual Dolphin invocation latency remains unresolved.
- Sortable columns and independent partial conversion passed
  live testing.
- Destination inspection reuse passed live testing. Ten-image
  component benchmark: 949 ms to 35 ms, with zero repeated
  source inspections.
- Shared compact result reporting and concise review summaries
  implemented locally; installed acceptance pending.
- Background thumbnail decoding and migration to other review
  dialogs remain outstanding.

### KDE service-menu launch latency

Status: Deferred external bottleneck; KIMng startup qualified.

- A direct dispatcher invocation with 160 images reached the first
  Qt paint in 582 ms.
- An instrumented Dolphin invocation with over 1,000 real images
  reached the first Qt paint in 736 ms.
- A subsequent 1,011-image invocation reached first Qt paint in
  726 ms and local X11 window mapping in 872 ms.
- The observed click-to-window delay was approximately 29 seconds.
  Most of that delay occurred outside the measured KIMng startup path.
- Disabling KDE recent-document recording in an isolated configuration
  eliminated most of the observed delay.
- The existing declarative Dolphin service-menu architecture is retained.
- No compiled action plugin, additional dependency, or automatic
  modification of desktop-wide preferences is authorized.
- Further investigation of KDE launch latency is deferred.
