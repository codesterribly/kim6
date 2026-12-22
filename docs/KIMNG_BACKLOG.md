# KIMng development backlog

Last reconciled: December 14, 2026

## Authority and development discipline

This is the sole active development backlog. It contains
outstanding work, not implementation history.

The complete local development working tree is authoritative.
Inspect current source and concurrent changes before each
assignment.

Completed and accepted work is removed from this document.
Git history, architecture documentation and investigation
reports retain historical implementation evidence.

Distinguish confirmed defects, investigation candidates,
implementation, automated qualification and native acceptance.

An outstanding acceptance obligation does not mean that the
underlying functionality remains unimplemented.

Before implementation:

- Trace the actual execution path.
- Compare equivalent working workflows.
- Inventory and reuse compatible existing infrastructure.
- Establish the cause of defects and performance problems.
- Define the approved scope and focused qualification.
- Preserve concurrent and unrelated development.

Preserve source identity and filesystem attributes, mandatory
Review Changes, exact approved outputs, collision protection,
approved preservation guarantees, cancellation and publication
safety. Apply architecture A04A: maximize derivative preservation,
disclose unavoidable ancillary losses and block only when safe
execution or requested-operation correctness cannot be established.

Use bounded background work, incremental inventories and
viewport-limited previews for large selections. Support
10,000 or more images where operation constraints permit.

Do not introduce competing implementations, speculative
abstractions or file-length-driven restructuring.

Bash dispatches; Python owns processing.

Native acceptance is performed in the designated local
KDE Plasma 6 and Dolphin environment. Additional testing
environments require explicit approval.

Backlog inclusion does not authorize implementation,
unrelated changes, commits or pushes.

## 1. Correctness and stabilization

### PRES01: Derivative preservation policy migration

Priority: High. Architecture 1.6 and UI design 1.4 govern.

Inventory actual preservation-related blockers across Resize, Crop,
Rotate, Flip/Flop, Convert, Compress, Metadata Editor, metadata
removal, GPS, Web Export, creation and Recipes.

Separate unsupported execution from unsupported ancillary
preservation. Reuse existing qualified fallback paths.

PRES02: Consolidate compatible preservation classifications,
warnings, immutable plan binding and completion outcomes.

PRES03: Enable qualified partial-preservation alternatives
incrementally for affected operations.

Do not remove source, destination, requested-output or verification
protections. Do not silently expand approved losses. Coordinate
with camera compatibility and shared review assignments.

### CROP-HEIC: Apple HEIC Crop output discrepancy

Priority: High. Confirmed unresolved defect.

The Apple HEIC sample iphone IMG_1382.HEIC passes Crop
planning but fails output format or dimensions verification
with the manual 80-percent crop fixture.

Determine the actual orientation, encoded geometry,
decoded geometry and approved Crop coordinate relationships.

Compare existing qualified HEIC transformation paths.
Reuse authoritative orientation and geometry observations.

Preserve exact reviewed dimensions and qualified container
representations. Do not weaken publication verification.

### CROP-CAMERA: Camera metadata restoration diagnostics

Priority: High. Outstanding investigation.

Investigate the following observed Crop diagnostics:

- DJI JPEG MakerNotes during inspection and restoration.
- GoPro JPEG MakerNotes during inspection and restoration.
- Google Pixel JPEG GainMap trailer restoration.

Distinguish harmless backend diagnostics from actual
metadata or auxiliary-content loss.

Trace affected JPEG metadata inspection, reconstruction,
thumbnail regeneration and publication validation.

Reuse qualified camera-specific preservation infrastructure.
Do not suppress meaningful warnings or silently discard
proprietary metadata.

Use protected disposable camera fixtures.

Coordinate with C07, C08, C09 and PY-INSPECT-01.

### NA12: Metadata Compare Details action

Status: Implementation present; native acceptance outstanding.

Verify that Details opens the existing metadata details
dialog for the appropriate comparison record.

Confirm first-visible-row selection when necessary, correct
column handling and disabled state when no records exist.

Preserve accepted inventory layout and preview behavior.

### NA13: Direct Recipe Runner cancellation

Status: Implementation present; native acceptance outstanding.

Confirm cancellation of a directly launched named Recipe
returns to Dolphin rather than the generic Recipe selector.

Verify cancellation during inspection and execution,
worker cleanup, window close, Editor handoffs and explicit
Back navigation.

Preserve preferred destination inheritance.

### NA14: PDF destination alias presentation

Status: Implementation present; native acceptance outstanding.

Qualify PDF Pages and PDF Extract with representative
logical directory aliases, including aliases to mounted
filesystems where available.

Verify:

- User-selected logical destination spelling.
- Physical destination identity and exact output paths.
- Collision detection through equivalent directory aliases.
- Rejection of alias retargeting.
- Beside-each-source and shared destinations.
- Mixed eligible and blocked selections.
- PDF extraction masks and exact approved filenames.

Never infer an alias after its original spelling has been
discarded.

### Resize derivative publication qualification

Status: Remaining targeted qualification only.

Verify successful native publication where existing
acceptance evidence establishes eligibility and review
but not completed output.

Include mixed Ready, Skipped and Blocked selections,
exact approved dimensions, destination paths and
source attribute preservation.

Mixed-selection failure isolation, expandable inventory
layout and individual qualification have been accepted.
Do not reopen them without a demonstrated defect.

Coordinate with NA15.

### VIDEO-PRESERVATION: Remaining camera and HDR metadata qualification

Ordinary representation preservation, encoder selection,
explicit PQ and HLG signaling, color primaries and genuine
downscaling have permanent automated regression coverage.

Remaining investigation:

- Representative DJI D-Log M footage.
- Broader static and dynamic HDR metadata qualification.
- Semantic comparison of encoder-specific mastering metadata.
- Remaining container-specific chroma-location differences.
- Qualified representation alternatives under A04A.

Do not reopen accepted representation preservation without
new evidence.

### VIDEO-UI-02: Remaining preview reuse and real-media qualification

Synthetic inventory construction and filtering have been
qualified through 10,000 records. Representative preview
tests establish bounded concurrency, thumbnail dimensions,
source integrity and worker teardown.

Remaining follow-up:

- Reuse composed preview frames as inventory thumbnails.
- Qualify sustained large real-media selections and
  long high-resolution camera recordings.

Do not replace working inventory infrastructure without
a demonstrated defect or performance limitation.

## 2. Performance and runtime consolidation

### ME06: Shared Metadata Editor batch lifecycle

Status: Audit finding; implementation outstanding.

Consolidate equivalent Editor execution accounting with
execute_metadata_batch without weakening the sealed indexed
metadata execution contract.

Preserve cancellation, progress, exclusions, error notes,
timing diagnostics, exact outputs and independent failures.

Preserve the accepted batch-scoped read-only ExifTool
verification lifecycle and execution-owned private-stage
authorization. Reuse these services without introducing
another persistent process owner.

Retain independent pre-staging and final publication
verification. Do not reopen accepted ICC observation
consolidation or redundant contract-check removal without
new evidence.

### GUI02: Recipe Runner incremental classification counts

Priority: High. Reported quadratic processing defect.

Reuse existing incremental inventory counters. Eliminate
classification_counts over the complete inventory on each
inspection callback and progress update.

Account for replacement rows, cancellation, generation resets,
filtering and repeated inspection. Preserve exact approval gating.

Measure aggregate row visits and GUI responsiveness through
10,000-image inventories. Preserve warning and problem accounting.

### PY-JXL-02: Remaining JPEG XL staging optimization

Priority: Normal. Investigation candidate.

Metadata-bearing JPEG XL conversion retains the qualified
PNG intermediate. A representative 50MP source required
4.793 seconds for decoding and intermediate validation.

Investigate equivalent metadata-preserving raster staging
and elimination of remaining redundant decoding.

Preserve sample depth, channel semantics, orientation,
exact ICC retention, metadata, protected source access,
cancellation and complete output validation.

Do not reopen qualified profiled JPEG recompression or
single-decode conversion without new evidence.

### PY-BATCH-01: Remaining derivative concurrency expansion

Ordinary Convert, Resize, orthogonal transformations and
Compression already use qualified resource-aware concurrency.

Investigate remaining specialized representations only where
measured benefit and independent processing safety are established.

Preserve worker and encoder limits, bounded scratch storage,
cancellation, publication verification and exact reviewed outputs.
Do not repeat the accepted ordinary-image concurrency work.

### I03: Remaining integrated destination allocation qualification

Priority: High. Reconciliation and measurement.

The shared destination allocator has expanded reservation
and allocation infrastructure. Inspect the current
implementation before proposing further changes.

Rebenchmark the original workloads:

| Workload | Historical baseline |
|---|---:|
| 100 colliding filenames | 65.25 ms |
| 1,000 colliding filenames | 5,634.68 ms |
| 2,000 colliding filenames | 22,350.05 ms |
| 10,000 unique filenames | 3,227.31 ms |

Qualify scaling at 100, 1,000, 5,000 and 10,000 items.

Investigate only remaining measured defects.

Preserve exact numbering and collision policy, dangling
symlinks, directory identity, logical aliases, interleaved
filename families, private reservation ownership,
destination invalidation, cancellation and exact reviewed
publication.

Do not repeat implemented reservation work or skip
candidates based on stale filesystem observations.

### ARCH-11: Verified obsolete implementation removal

Priority: High.

Initial ordinary runtime candidates:

- kim_action_dialog.main(): approximately 187 lines.
- kim_preview.main(): approximately 143 lines.

Verify current static and dynamic callers, installer
inventories, service menus, public CLI documentation,
acceptance tooling and tests.

Remove obsolete internal adapters rather than maintaining
them solely for historical subprocess tests.

Migrate tests protecting active behavioral contracts.
Do not weaken or discard meaningful safety assertions.

Specialized camera implementation candidates require
separate camera-aware caller verification:

- kim_samsung_sef.rebuild_samsung_rotated_hdr: apparently
  superseded by the shared gain-map execution backend.
- kim_jpeg_lossless legacy CLI: main, _find_plan_entry
  and run_source_read, subject to installed, public and
  manual invocation verification.

Reconcile Settings capability detection, installer
inventories and historical existence-guard tests with
the active implementation before removing superseded code.

Preserve kim_live_photo.py as the existing F05 recognition
foundation.

Do not remove a function merely because a static import
inventory reports no callers.

### ARCH-07 and ARCH-05D: Foundational planning boundaries

Priority: High.

kim_preview combines foundational path, identity, allocation,
approval and publication services with operation planning,
inspection caches and Qt review presentation.

A previous symbol-level inventory identified 27 of 42
consumers that used foundational functionality only.

Separate compatible foundational responsibilities from
preview and image encoding dependencies.

Reuse kim_process, kim_destination, kim_image_encoding,
kim_image_cache and kim_review_ui where appropriate.

Preserve operation-specific eligibility, exact plan
authorization, protected inspection and publication semantics.

Remove superseded ownership and reverse dependencies.
Do not introduce compatibility wrappers or split large
modules solely to reduce individual file sizes.

Measure actual import reachability and runtime effects.

Coordinate with ARCH-12, I03, PY-CACHE-01 and CLI planning.

### PY-OBS-01: Cross-stage source observation reuse

Priority: High. Shared infrastructure investigation.

Inventory repeated source inspection across selection
admission, settings, previews, Review Changes and
approved execution.

Identify repeated format recognition, frame inspection,
dimensions, orientation, ICC extraction, metadata reads,
auxiliary-content detection and physical file identity.

Compare existing kim_process, kim_image_encoding,
kim_image_cache, kim_metadata_reader and operation-specific
observation and cache ownership.

Reuse authoritative observations where source identity,
inspection scope and representation remain compatible.

Distinguish inexpensive revalidation from expensive
reinspection and full decoding.

Maintain operation-specific eligibility and preservation
requirements. A shared format observation does not
establish that every operation supports the format.

Do not introduce a competing global inspection cache.

Require bounded memory, cancellation, invalidation,
protected source access and safe concurrent consumption.

Measure subprocess counts, repeated decodes, metadata
reads, filesystem operations, admission latency,
Review Changes latency and retained memory.

Preserve source attributes and exact reviewed output.
Do not replace execution verification with stale
planning observations.

Coordinate with PY-CACHE-01, PY-WORKER-01,
ARCH-07, CREATE-05 and PY-BATCH-01.

### PY-CACHE-01: Remaining compatible geometry observation reuse

The Resize frame-inspection disk JSON cache has been replaced by
the accepted bounded invocation-scoped memory cache.

Investigate only remaining independently demonstrated geometry
or cross-stage observation redundancy. Coordinate with PY-OBS-01.
Do not rebuild the accepted cache or repeat its qualification.

### ARCH-04 / GUI01: Virtualized transformation inventory

Priority: High. Candidate rejected during independent source audit.

The isolated asynchronous transformation implementation is not
approved for integration.

Correct dropped pending inspections after single-row edits,
per-request generation handling, stale A-B-A result delivery,
thumbnail memory accounting and unused synchronous helpers.

Replace unbounded QFrame row realization with existing compatible
native model/view inventory infrastructure. Preserve per-image
controls, orientation, previews, review and cancellation.

Measure first paint, interactive readiness, GUI heartbeat,
retained Qt resources and cancellation at representative sizes,
including 10,000 images. Require installed native acceptance.

### PY-CAP-01: Remaining ImageMagick capability consumers

Shared identity-aware single-flight capability caching is accepted.

Investigate only remaining independent probes or incomplete
consumer migration. Preserve executable/environment invalidation
and distinctions between backend and qualified operation support.

### PY-CAP-02: Remaining FFmpeg capability consumers

Shared backend capability caching is accepted. Verify remaining
composition and video consumers before proposing additional work.
Do not introduce a second registry or repeat accepted consolidation.

### PY-SORT-01: Natural filename sorting

Status: Investigated and rejected. Retain the established external
GNU version-sort invocation in kim_composition.

Replacing one `sort -z -t '\t' -k1,1V -k2,2V` subprocess with an
exact Python reimplementation required disproportionate code
complexity (+232 lines) and regressed large duplicate-basename
sorting performance (10,000 items). Existing approximate natural
sorting in kim_create_dialog is not semantically equivalent.

### PY-WORKER-01: Remaining inspection and worker consolidation

Priority: High.

Inspect ConversionInspectionPool, SourceHeaders,
GeometryPlan, ImageSourceInspector, InventoryAdmissionWorker,
ReviewPreparationWorker and other independent executor
or callable worker implementations.

Compare kim_process ordered_inspections, protected
subprocess ownership, kim_job lifecycle services and
existing bounded thumbnail scheduling.

Consolidate independently demonstrated duplication in:

- Bounded task admission.
- Cancellation and interruption handling.
- Ordered result delivery and incremental reporting.
- Per-source failure isolation.
- Worker and subprocess teardown.
- Stale-result rejection.
- Source identity and observation reuse.
- CPU, memory and scratch resource accounting.

Retain operation-specific eligibility, processing and
GUI behavior where their contracts differ.

Coordinate shared resource admission with PY-BATCH-01.
Do not establish a separate generic scheduler for each
operation or another competing executor framework.

Do not reopen accepted Recipe execution or standalone
Crop progress implementations without evidence.

Measure reduced process creation, repeated inspection,
GUI event-loop stalls and retained memory.

Require native acceptance for GUI lifecycle changes.

### PY-SAFETY-01: Protected inspection primitive adoption

Priority: Normal.

Investigate the independent protected metadata snapshot
implementation and remaining direct JPEG subprocess sites.

Reuse compatible kim_process identity, protected descriptor
and owned-process execution services.

Qualify exact source attribute preservation and cancellation
cleanup.

Treat metadata snapshot and JPEG process changes as
independent assignments.

RAW and sidecar writing remain deferred. Qualified embedded
descriptive metadata writing is available through Metadata Editor.

### PY-VIDEO-01: Remaining video launcher bootstrap consolidation

Priority: Normal.

Compare remaining video argument parsing, application
initialization and error presentation.

Video Audio, Video Frames and Video GIF already use
shared dependency diagnostics.

Do not repeat implemented dependency consolidation.

Reuse compatible startup and video workflow services.
Preserve invocation contracts, exit statuses,
operation-specific validation and cancellation.

Coordinate with ARCH-10.

### KDE-001: Large-selection Dolphin invocation latency

Status: External integration investigation; revalidate before
scheduling additional work.

Earlier native qualification isolated substantial delay in
Dolphin service-menu invocation using a minimal diagnostic
that performed no KIMng imports or image inspection.

Direct invocation with the same large selection reached
initial paint in less than half a second.

Reconcile current behavior with the installed KDE/KIO version
and any qualified upstream or local corrections.

Distinguish service-menu dispatch latency from KIMng startup,
selection admission, inspection and first interactive readiness.

Do not impose arbitrary image-count limits or introduce
speculative KIMng processing changes to address an external
dispatch bottleneck.

Remove this item if the current installed environment no
longer reproduces the problem.

## 3. Creation and large-selection responsiveness

### CREATE-06: Integrated inventory performance qualification

Priority: Normal.

Creation uses model-backed inventory infrastructure
and has passed representative native acceptance.

Rebenchmark the final integrated implementation.

Measure admission, duplicate admission, sorting,
membership changes, reordering, thumbnail scheduling
and GUI event-loop latency independently.

Use representative 10,000-item selections where
operation constraints permit.

Preserve composition ordering, drag-and-drop membership,
identity deduplication and operation-specific limits.

Maintain incremental counters and viewport-bounded work.

Do not rebuild accepted inventory architecture without
a demonstrated defect.

Synthetic candidate benchmarks do not establish final
integrated performance.

### Resize inventory responsiveness

Priority: Normal.

The previous model migration was rejected during native
acceptance. The established item-based inventory has
corrected mixed-selection admission and expandable layout.

Rebenchmark current first paint, interactive readiness,
protected inspection and geometry planning independently.

Reuse compatible bounded admission or model-backed
infrastructure only where measured benefit is established.

Preserve per-image eligibility, geometry, progress,
thumbnails, ordering and Review Changes navigation.

Require native acceptance. Synthetic table construction
benchmarks alone are insufficient.

### CREATE-05: Shared preview and image preparation

Priority: Normal.

Consolidate independently demonstrated duplication in:

- Thumbnail and original-image caches.
- Fit/fill image placement.
- Page geometry.
- Annotation tiles.
- Protected image preparation.
- Selection-to-review observation reuse.
- Compatible Animation and Slideshow preview services.

Include the current Crop, Resize and Compression preview
implementations in the reuse inventory.

Preserve distinct preview sizes, image identities,
orientation, color handling, playback and frame semantics.

Keep specialized metadata and map-tile caches separate
unless concrete compatibility is demonstrated.

Do not introduce a competing preview framework.

Measure actual avoided processing and memory bounds.

### CREATE-03: Reliable bounded PDF composition

Priority: Normal. Lower priority than ordinary image workflows.

Qualify bounded document rendering and assembly for
practical photographic workloads.

Inspect Album, Print PDF and Contact Sheet page preparation,
ImageMagick invocation limits and document assembly.

Preserve specialized page layouts, annotations, ordering,
dimensions and complete output decoding and verification.

Avoid unbounded process arguments, simultaneously decoded
images and whole-document memory accumulation.

Reuse protected input, staging, cancellation and publication.

Replace existing Album image-count restrictions only after
demonstrating safe supported resource bounds.

Extreme-scale optimization remains deferred under CREATE-03E.

## 4. Architecture and shared UI

### ARCH-08 and UI-CONSISTENCY: Shared review lifecycle

Priority: High.

Inspect the current integrated Crop review and shared
kim_review_ui components before designing further changes.

Consolidate remaining compatible Resize, Compression,
Convert, Creation, Video and other review responsibilities:

- Grouped details and preservation warnings.
- Incremental eligibility and status counts.
- Shared inventory filtering and presentation.
- Destination change invalidation and replanning.
- Authoritative inspection reuse.
- Exact approval and worker lifecycle.
- Adaptive geometry and useful vertical space allocation.
- Readable filename, dimension and status columns.

Use Status consistently for inventory headings.

Show No output and appropriate unavailable dimensions
for blocked items.

Group identical reasons without hiding affected filenames
or exact output paths.

Keep optional Details closed by default.

Use native Breeze warning indicators and natural
singular/plural wording.

Standardize Apply Changes and compatible navigation.
Remove obsolete disabled overwrite controls only where
their removal preserves the existing safety policy.

Preserve specialized operation previews, composition
ordering and existing Cancel and Back contracts.

Do not introduce a universal review dialog.

Qualify mixed eligibility, destination changes, repeated
navigation and normal/maximized window behavior.

### ARCH-05A and ARCH-09: Configuration ownership

Priority: High.

Location UI and Location Map import Settings GUI code
for configuration reading and persistence.

Separate compatible configuration policy and persistence
from graphical Settings presentation.

The existing literal settings reader does not by itself
own the complete configuration authority.

Preserve:

- Authoritative defaults and validation.
- Schema and unknown-key retention.
- Atomic writes and file locking.
- Concurrent modification detection.
- Configuration backup and restoration.
- Environment override precedence.
- Privacy profiles and location units.
- Existing Settings, GPS and map behavior.

Do not introduce competing configuration parsers,
validators or persistence engines.

Do not simply relocate eight functions without tracing
their actual dependencies.

Avoid arbitrary Settings page splitting.

Measure fresh imports, first window and first-use costs.

### ARCH-05B: Shared metadata presentation

Priority: Normal.

Metadata Editor imports substantial inspection and
presentation functionality from Metadata Browser.

Investigate shared ownership of compatible:

- Inspection and preview workers.
- Metadata inspection caches.
- Tag models and filtering.
- Source identity helpers.
- Overview presentation.
- Delegates and details dialogs.

Preserve duplicate tags, group provenance, structured
values, language alternatives and sidecars.

Preserve protected source inspection, pending drafts
and the Editor's read-only planning boundary.

Do not import one complete application merely to provide
foundational shared widgets.

### ARCH-05C: Icon and Recipe dependencies

Priority: Normal.

Icon Generator imports image inspection, color-profile
handling, format selection, protected input and directory
identity services from Recipe implementation modules.

Investigate compatible shared ownership of these services.

Preserve distinct Icon and Recipe eligibility rules.
Do not migrate operation-specific metadata projection
or processing policy into generic inspection.

Coordinate with ARCH-07 and ARCH-12.

### ARCH-10: Remaining shared startup diagnostics

Priority: Normal.

Inspect remaining Convert, Resize, Transform, Compression
and compatible video startup responsibilities.

Video Audio, Video Frames and Video GIF already use
shared dependency checks.

Investigate remaining duplicated display detection,
translation setup, dependency qualification and error
presentation.

Reuse kim_diagnostics and existing application services.

Preserve native parented errors, exit statuses and
cancellation distinctions.

Do not load Qt merely to diagnose unavailable Qt
components or run full installation diagnostics during
ordinary application startup.

Coordinate with PY-VIDEO-01.

### ARCH-12: Foundational dependency boundaries

Priority: Normal.

Investigate remaining inappropriate dependencies between
entry points, GUI applications, headless planners and
processing services.

Current candidates include:

- Icon format discovery and SVG rendering.
- Video Frames/GIF importing Video Contact Sheet.
- Metadata planning importing GUI source-policy services.
- Foundational preview dependencies.
- Configuration ownership.

Coordinate foundational work with ARCH-05, ARCH-07,
ARCH-08 and ARCH-09.

Measure actual runtime consequences.

Do not eliminate legitimate deferred dependencies or
introduce arbitrary lazy imports merely to improve
a static import graph.

Metadata-writing-dependent changes remain deferred unless
independently needed by an approved read-only workflow.

### ARCH-13: Logical directory alias consistency

Priority: High.

Audit derivative workflows for consistent logical source
and target presentation, physical collision identity,
reviewed directory binding and exact publication.

Reuse existing shared path infrastructure.

Qualify directory aliases, equivalent physical
destinations and alias retargeting.

Do not broaden final-component source symlink support
or change global path policy without qualification.

Coordinate with I03 and NA14.

### Output-policy reconciliation

Priority: Normal. Investigation.

Settings currently restricts selectable output policy to
create-new-files behavior.

Audit remaining KIM_POLICY consumers, including dedicated
Rename, Dates and metadata actions.

Distinguish obsolete transformation overwrite options
from intentionally supported original-update operations.

Preserve explicit action-specific authorization.
Do not enable general overwrite-originals functionality.

Reconcile defaults, validation, environment handling,
documentation and remaining UI choices only within
separately approved scope.

Retain active copyright environment overrides.

## 5. Additional improvement candidates

These require concrete reproduction against current source
before implementation.

| ID | Candidate | Required evidence |
|---|---|---|
| I01 | Watermark UI | Specific unresolved usability defects. |
| I02 | Convert large-batch layout | Reproduce spacing and scrolling problems with representative selections. |
| I04 | Filesystem alias compatibility | Specific unsupported scenarios outside ARCH-13. |
| I05 | PSD-derived JPEG recognition | Reproduce incorrect content-format recognition. |
| I06 | Native dialog geometry | Specific current the development environment presentation defects. |

Remove candidates that no longer reproduce.

Do not initiate open-ended optimization or UI redesign
from this table.

## 6. Camera compatibility and preservation

Use the locally configured protected camera fixture library.
Its filesystem location is environment-specific and is not
part of the public development specification.

The fixture library is strictly read-only. All processing
and publication qualification uses disposable copies.

Inspect actual container and metadata representations.
Do not infer camera-original behavior from application
exports.

Include native Canon EOS 90D JPEG and associated CR3
resources where available. Use the JPEG for applicable
preservation qualification and the CR3 for protected
identification, read-only inspection and supported preview
qualification. This does not authorize RAW transformation
or writing.

Unsupported ancillary preservation is not a permanent
processing prohibition. Apply A04A and qualify safe reviewed
fallbacks while retaining all original-file protections.

### Compatibility expansion candidates

| ID | Area | Remaining scope |
|---|---|---|
| C01 | HEIC | Additional unsupported auxiliary and container layouts. |
| C02 | Samsung HDR | Additional unqualified representations and preservation combinations. |
| C03 | Pixel HDR | Additional unqualified gain-map layouts. |
| C04 | Motion Photo | Additional unqualified container layouts. |
| C05 | Portrait and depth images | Preservation of currently blocked auxiliary layouts. |
| C06 | HDR/Motion Photo compression | Qualified auxiliary-content-preserving compression. |

Do not rebuild existing supported camera processing.

### C07: DJI Osmo Action 6 compatibility

Status: Approved compatibility qualification.

Establish actual remaining support gaps in:

- JPEG recognition, decoding, inspection and previews.
- Supported RAW recognition and read-only inspection.
- Metadata Browser and Compare.
- EXIF, XMP, ICC and proprietary metadata.
- Convert, Compress, Resize, Crop and transformations.
- GPS inspection and preservation.
- GPS metadata changes and dependent-thumbnail MPF integrity.
- HEVC MP4 video, existing transcode and compression actions.
- Frame extraction and GIF creation.
- Dimensions, orientation, timing and audio preservation.
- 10-bit and D-Log M color handling.
- Proprietary telemetry and auxiliary content.

Reuse existing protected ImageMagick, ExifTool and FFmpeg
services.

Do not silently discard telemetry, auxiliary content or
color information when preservation is required.

Specifically qualify GPS metadata changes on disposable
dependent-thumbnail JPEG copies. Determine whether EXIF
rewriting changes MPF offsets, proprietary segment placement
or required container alignment without detection.

Reuse existing dependent-thumbnail inspection and verification.
Treat this as an investigation until reproduced.

This assignment does not authorize broader video editing,
direct RAW writing or metadata-writing expansion.

### C08: Samsung descriptive SEF remaining qualification

Remaining obligations:

- Installed acceptance where not already confirmed.
- Focused synthetic regression coverage.
- Compatible shared JPEG inspection and thumbnail
  regeneration.
- Explicit signed Content Credentials policy qualification.
- Exact GPS rational representation preservation,
  independently of numerical coordinate equivalence.

Preserve qualified descriptive SEF trailer retention.

Do not reopen already qualified geometry transformations
without a demonstrated defect.

### C09: GoPro/DJI dependent-thumbnail MPF processing

Status: Compression and proportional Resize implemented
for qualified dependent-thumbnail representations.

The existing kim_jpeg_gainmap backend provides container
inspection, reconstruction and independent verification.

Do not rebuild these implementations.

Remaining obligations:

- Reconcile existing backend and native qualification.
- Add focused regression coverage for qualified positive
  processing paths and unsupported container rejection.
- Investigate remaining Rotate, Flip, Flop, custom-angle
  and Crop preservation requirements.
- Qualify additional camera representations only from
  actual inspected resources.
- Verify metadata-only changes preserve dependent-image
  relationships, MPF offsets and proprietary alignment.

Preserve primary and dependent image relationships,
geometry, metadata, profiles and container validity.

Reuse existing JPEG, MPF, thumbnail and metadata
infrastructure.

Coordinate with C07, CROP-CAMERA and PY-INSPECT-01.

### NA15: Remaining Pixel JPEG Resize qualification

Status: Implemented; remaining output qualification.

Qualified HDR Resize uses the existing gain-map backend.
Identified HDR and Motion Photo JPEGs whose auxiliary
representation cannot be preserved can produce standard
JPEG derivatives through explicitly reviewed authorization.

Preserve source identity, original bytes and attributes,
qualified HDR preservation and warnings about discarded
gain maps, motion content and invalidated credentials.

Remaining obligations:

- Establish successful native publication where not
  already verified.
- Verify reviewed dimensions, retained metadata and ICC.
- Verify preserved gain-map geometry and container
  integrity where HDR preservation applies.
- Verify discarded auxiliary references and payloads
  are absent from standard JPEG derivatives.

Do not rebuild accepted qualification or fallback paths.

Unknown auxiliary layouts require qualified preservation or
safe primary-image isolation with explicitly reviewed losses
under A04A.
Embedded motion-video preservation during Resize and
additional Samsung auxiliary representations remain
separate compatibility assignments.

## 7. Approved future functionality

### CONVERT-ENCODERS: Qualified encoder controls and output capabilities

Remaining scope:

- Custom AVIF and HEIC quality, AV1 speed, HEVC preset and
  8/10/12-bit opaque output accepted. Portable metadata retention
  accepted. Native qualification established exact 8-bit AVIF
  alpha encoding and shared integration accepted through native Dolphin testing.
- Deferred: higher-depth AVIF transparency, independent HEIC
  alpha preservation, profiled grayscale and additional source layouts.
- Explicit lossless same-format and multipage TIFF recompression:
  qualified unsigned 8/16-bit RGB and grayscale pages; per-page
  decoded samples, precision, orientation and ICC verified.
  Native Dolphin acceptance completed. Remaining: TIFF JPEG
  compression and additional raster representations.
- WebP and JPEG XL modes implemented for qualified still images in
  Compress and Recipe conversion and compression. Native Dolphin
  acceptance remains open for mixed selections, previews, settings,
  review, cancellation, saved Recipes and transformed JPEG XL outputs.
  JPEG XL recompression excludes reconstruction data, non-normal
  orientation and unsupported metadata boxes. Additional layouts and
  metadata policies require separate qualification.
- Qualified animation interoperability.
- First-class OpenEXR output.
- Radiance HDR output only with qualified HDR and
  color-management behavior.
- Basic DDS and remaining PAM capabilities where existing
  backends provide qualified support.

Reuse shared capability discovery, encoder configuration,
protected inspection, Review Changes, execution and publication.

Integrate compatible controls with Compress and Recipes
rather than establishing competing format configurations.

Each control must have explicit eligibility, validated
values, appropriate defaults, accurate review disclosures
and independently verified output semantics.

Do not silently reduce sample depth, discard transparency,
change color interpretation or weaken lossless guarantees.

Do not introduce native PSD, PSB, XCF, OpenRaster, DNG or SVG
output, custom texture and mipmap pipelines, or unapproved
dependencies.

Do not reopen already qualified PAM support merely to
implement another encoder interface.

### CONVERT-XCF: Full GIMP XCF input support

Status: Convert implemented and qualified.

Convert uses optional GIMP 3 rendering for protected XCF composite
preparation. Qualification covers representative 8-bit, 16-bit and
floating-point inputs and supported raster outputs. The original
document remains unchanged.

Remaining scope: evaluate and qualify compatible Resize, Crop,
Rotate, Flip, Flop, Compress, Recipes and creation workflows
individually. Convert qualification does not establish support
for those workflows.

Inventory existing decoder capabilities, supported XCF
versions, compression methods, document properties and
resource constraints before selecting an implementation.

Reuse existing PSD and specialized-document processing
infrastructure wherever its contracts are compatible.
Do not assume that PSD and XCF have interchangeable
document structures or normalization requirements.

Required capabilities:

- Content-based XCF identification and protected inspection.
- Qualified composite rendering with correct layer
  compositing, visibility, masks, opacity, blend behavior
  and supported document effects.
- Correct canvas geometry, transparency, embedded color
  profiles and supported sample depths.
- Bounded decoding of large documents and rejection of
  corrupt, malformed or unsupported representations.
- Native thumbnail generation and original-image previews.
- Shared Review Changes integration and accurate output
  previews.
- Conversion to compatible supported raster output formats.
- Integration with compatible Resize, Crop, Rotate, Flip,
  Flop, Compress, Recipes and creation workflows.
- Consistent source eligibility and meaningful reasons for
  unsupported operations or document features.
- Exact preservation of original XCF bytes and protected
  source attributes during read-only processing.

Qualify representative XCF versions and supported compressed
variants. Include layered documents, masks, transparency,
profiles, non-default precision, large canvases and malformed
fixtures.

Determine which document features the selected backend can
render faithfully. Do not silently accept a partial or
incorrect composite as complete document rendering.

Review must explicitly disclose flattening and loss of
editable layers, masks, text, channels and other native
document structures in raster derivatives.

The remaining workflow integrations require their own qualification.
Native XCF document editing remains outside scope.

Native XCF generation, in-place XCF modification and
editable layer preservation in raster derivatives are
outside scope.

Any additional dependency requires the established
dependency inventory, justification and approval process.

### F05: Apple Live Photo processing

Extend existing read-only paired-resource recognition
into qualified processing and preservation.

Reuse the existing JPEG/HEIC and MOV association
implementation.

Preserve explicit resource association, review,
identity verification and collision-safe publication.

Reject ambiguous or unsupported associations.

Qualify still-image identifier preservation and companion
resource integrity before enabling paired processing.

Allocate and review the complete output pair together.
Stage and validate both resources before publication
wherever the operation contract permits.

Define pair-level collision, cancellation and partial-failure
behavior without claiming unsupported multi-file atomicity.

Do not rebuild association detection.

### F06: Image Integrity and Format Validation

Combine content-based format identification, image integrity
inspection and reviewed correction of incorrect extensions.

Initial scope is read-only analysis of selected images and
explicitly selected directory contents.

Report:

- Actual image format and filename extension discrepancies.
- Empty, truncated, malformed and incompletely decodable files.
- Image dimensions, frame structure and relevant container validity.
- Malformed metadata, ICC profiles and auxiliary structures where
  existing qualified validators establish their validity.
- Unsupported representations separately from confirmed damage.
- Inspection limitations and actionable failure reasons.

Distinguish inexpensive structural inspection from complete
decode verification. Reuse existing protected inspection,
format identification, container validation and decode services.

Expose incremental results through compatible existing inventory,
filtering, progress and reporting components.

Add reviewed extension correction only after read-only
inspection is qualified. Reuse existing Rename planning,
collision handling and source identity verification.

An incorrect extension must not itself establish that an
image is corrupt. Do not rewrite image content to correct
its filename.

Automatic image repair, deletion and original-content
replacement are outside initial scope.

Qualify representative valid, malformed, truncated, incorrectly
named, unsupported and auxiliary-bearing images. Preserve source
bytes and filesystem attributes throughout inspection.

#### F06 implementation checkpoint

Status: accepted on December 15, 2026.
Implemented within the approved scope, focused automated
qualification passed, installed and live-tested in Dolphin
on natacha.

Implemented:

- Content-based image format and extension qualification.
- Structural inspection and qualified pixel decoding.
- Technical, metadata, ICC, animation, embedded preview,
  auxiliary-container and sidecar diagnostics where supported.
- Diagnostic severity, evidence, coverage and finding grouping.
- Collection summaries and portable reports.
- Metadata Browser integration.
- Reviewed filename-extension correction.
- Optional persistent qualified inspection observations.
- Shared protected inspection, metadata reading, preview
  rendering, scheduling and compatible existing validators.

The approved F06 implementation includes the applicable
A26-A34, A36 and A38-A41 work.

Excluded from this implementation:

- A35: User-visible fingerprinting and fingerprint manifests.
- A37: Archive verification.
- Automatic image-content repair, deletion and replacement.

The excluded features remain deferred and require separate
authorization. Do not treat the completion of F06's approved
scope as implementation of these features.

Qualification:

- 83 focused regression tests passed.
- Representative 109-file structural and metadata equivalence.
- Protected source bytes and filesystem attributes preserved.
- 10,000-item synthetic scheduler and collection aggregation
  qualification.
- 256 real PNG structural and decoding observations qualified.
- 288 cache qualification combinations equivalent.
- Single-pass ExifTool invocation count reduced by 47.2%.
- Serial inspection qualification time reduced by 42.1%.

The timing improvement applies to the measured inspection
harness rather than overall GUI latency.

Final acceptance and regression qualification:

- Live Dolphin acceptance completed on December 15, 2026.
- Mixed-format collection: 100 images inspected in 18.1 seconds.
- Results: 67 clean, 15 advisories, 16 warnings, two incomplete,
  zero damaged or empty images and zero failed checks.
- All 83 focused Image Health and cache tests passed.
- Python syntax validation passed for 114 files.
- Bash syntax and installation verification passed.
- Broader shared infrastructure qualification ran 101 tests
  and reported five failures and 14 errors, including
  subtest failure records.
- Isolated comparison against baseline commit
  `a1b4cfc0c64426274d4bef4bd7cda661948e99ac`
  reproduced all 19 failure records with identical signatures.
- No new, changed or unclassified failure signatures were found
  in the affected baseline comparison.
- Translation regeneration is deferred until the end of the
  wider feature development program.

The accepted F06 scope is complete. The deferred fingerprinting
and archive-verification features remain outside that scope.

#### Pre-existing regression and performance debt

The F06 baseline comparison identified the following existing
issues for separately authorized investigation:

- Modernize obsolete GPS and metadata-removal test interfaces.
  Preserve source identity, destination validation, collision,
  cancellation and publication safety assertions.
- Investigate the two GIF metadata-removal dispatcher timeouts.
  Determine whether the cause is the test harness or production
  dispatch behavior before changing either.
- Requalify recipe and logo subprocess accounting against the
  current shared execution paths.
- Investigate quadratic metadata presentation inventory
  traversal. The controlled test recorded 55, 5,050 and 125,250
  visits for inventories of 10, 100 and 500 rows respectively.
  Establish the actual live execution boundary and consolidate
  compatible incremental presentation infrastructure.

These failures were reproduced before and after F06.
Baseline equivalence does not establish that the underlying
functionality is correct.

Do not weaken assertions or remove meaningful safety tests
merely to restore a passing test suite. Keep this work separate
from the accepted F06 implementation.

### F07: Image Statistics

Provide read-only statistical analysis of selected photographs
and explicitly selected directory contents.

Initial equipment and photographic statistics:

- Camera manufacturers and models.
- Lens identification and equipment combinations.
- Focal length and qualified 35mm-equivalent focal length.
- Aperture, shutter speed, ISO and exposure compensation.
- Capture dates, shooting intervals and session distributions.
- Image formats, dimensions, sample depths and storage usage.

Geographic and trip statistics:

- Geographic coverage and recorded locations.
- Available altitude observations and elevation ranges.
- Shooting sessions grouped by time and location.
- Distance, duration and elevation statistics from qualified GPX
  tracks where supplied.

Distinguish recorded tracks from estimates derived from sparse
photograph locations. Do not manufacture missing capture times,
equipment details or geographic observations.

Reuse Metadata Browser inspection, representation resolution,
protected observations, GPS services and compatible inventory
filtering.

Provide interactive statistical views linked to the relevant
image subsets, with portable report export.

Use incremental aggregation and bounded background inspection.
Do not retain full decoded images merely to calculate statistics.

Coordinate geographic analysis with F08. Do not establish
separate photographic statistics engines in different dialogs.

Implementation and acceptance checkpoint, December 15, 2026:

**Status: Implemented, automated-qualified and native Dolphin accepted.**

- Protected image and sidecar observations with source preferences,
  identity retention and directory-scoped sidecar indexing.
- Equipment, exposure, technical, storage, geographic, capture-date,
  shooting-session and qualified GPX statistics.
- Exact and grouped exposure distributions, year/month/day date grouping,
  and numerically sortable storage distributions.
- Native categorized application with grouped overview, aligned metrics,
  dedicated inspection progress, linked searchable and sortable inventory,
  shared asynchronous previews and explicit diagnostic presentation.
- Contextual integration with existing Metadata Browser, GPS Browser,
  date, GPS editing, conversion, resize, compression and Image Health
  workflows.
- Explicit collection refresh and portable HTML/JSON reports with
  create-only publication.
- Automated 10,000-image aggregation, presentation, search and reporting
  qualification.
- Source identity preservation and cooperative cancellation qualified.
- Standalone shooting intervals removed during live acceptance.
- F08 must reuse the existing observations, geographic qualification
  and applicable collection analysis rather than introducing an
  independent inspection or statistics engine.

### F08: Image Journey Map

Extend existing Location and GPS map infrastructure to visualize
the geographic and chronological relationships between selected
photographs.

Initial functionality:

- Multiple image locations and geographic clustering.
- Chronological location navigation.
- Linked map, image inventory, thumbnails and capture timeline.
- Filtering by date, camera and geographic area.
- Clear handling of missing or conflicting geographic metadata.
- Optional chronological connections between image locations.

Subsequent functionality:

- GPX track overlays and synchronized track navigation.
- Elevation profiles.
- Recorded camera direction indicators.
- Qualified KML, KMZ, GPX waypoint and GeoJSON exports.
- Portable HTML photographic journey reports.
- Shared trip statistics with F07.

Reuse the existing map engine, GPS observations, GPX parser,
map cache, thumbnail workers and compatible HTML Gallery
preparation and publication services.

Do not create a separate map application backend, independent
tile cache or duplicate geographic inspection pipeline.

Distinguish actual tracks from inferred connections between
photographs. Do not infer camera direction from travel direction.

Preserve geographic privacy, existing map preferences, units
and provider restrictions. Geographic exports must explicitly
identify included location information and image resources.

Initial visualization is read-only. Export operations require
qualified destination allocation, review and publication.

#### F08 qualification checkpoint

Implementation and focused automated qualification completed.

- Native Journey Map collection, filters, timeline and GPX workflow.
- Geographic exports and mandatory review.
- Offline journey reports through the existing Story publisher.
- Geographic content in Photo Story and Image Gallery.
- Direct observation reuse from Image Statistics and Journey Map.
- Cross-page geographic navigation and elevation presentation.
- Shared publication safety gates and privacy policies.

Native KDE acceptance remains pending. Detailed offline cartographic
basemaps remain an outstanding presentation enhancement.

#### F08 geographic presentation refinement

**December 15, 2026 checkpoint:** Implemented, automated-qualified
and reviewed successfully in native use by the maintainer.

The presentation expansion includes native thumbnail markers,
shared thumbnail scheduling, published thumbnail maps, expandable
location galleries, offline Natural Earth geography and interactive
browser navigation. The 10,000-location Chrome qualification passed.

The shared website publication workflow now honors the existing
After Report and completion settings. Folder and archive destination
resolution passed targeted qualification.

Remaining follow-up work, separate from this checkpoint:

- Apply system-preferred measurement units consistently to published
  geographic statistics.
- Review large static HTML inventories and publication size.
- Retain country-level offline basemap limitations explicitly.
- Preserve Recipe diagnostic failures for separate investigation;
  do not change Recipe behavior as part of F08.
- Complete any remaining cross-publication visual acceptance.



Presentation refinement implementation is complete. Native thumbnail
markers and published thumbnail maps passed focused qualification.
The interactive offline map passed real Chrome qualification at
10,000 locations.

Final combined native visual acceptance remains pending.


Approved December 15, 2026, following native testing.

- Grouped publication configuration and consistent terminology.
- Appropriate output directory and output file controls.
- Shared numbered, image-preview and simple location marker styles.
- Native map thumbnail clusters using existing protected thumbnail
  infrastructure and bounded visible-region preparation.
- Small representative image groups with exact cluster membership.
- Published thumbnail clusters and expandable location galleries.
- Reuse existing published thumbnail assets.
- Interactive geographic zoom and pan in offline publications.
- A suitably licensed offline geographic basemap with attribution.
- Combined native, browser, privacy and scalability qualification.

F08 remains open pending implementation and acceptance of these
presentation improvements.

#### F08 geographic publishing integration

Approved December 15, 2026.

Share qualified geographic and chronological observations across
Image Journey Map, Image Statistics, Photo Story and HTML Gallery.

- Portable HTML journey reports with geographic maps, image links,
  capture timelines, dates, locations and optional recorded tracks.
- Photo Story overall and chapter geographic presentation.
- Optional Gallery geographic browsing and location captions.
- Direct transfer of current observation snapshots between applications.
- Explicit disclosure of coordinate precision, dates, places, filenames,
  altitude, image resources and recorded tracks.
- Reuse existing image preparation, destination allocation,
  Review Changes and atomic create-only website publication.
- Offline operation without unauthorized tile redistribution.
- Distinguish recorded GPX tracks from image-location connections.
- Shared indexed rendering and bounded collection processing.

### F09: Metadata Profiles, Audit and Delivery Compliance

Integrate reusable metadata and technical compliance profiles
with Metadata Browser and Metadata Editor.

Initial implementation is read-only auditing of selected
images and explicitly selected directory contents.

Support qualified rule types:

- Required and forbidden metadata fields.
- Exact values and permitted value sets.
- Text and filename patterns.
- Numeric ranges and technical image requirements.
- Explicit metadata representation and language requirements.
- Consistency between selected metadata representations.
- Dimensions, format, file size and ICC requirements.
- Geographic privacy and delivery restrictions.

Report per-image and per-rule compliance, including missing,
conflicting, unsupported and uninspectable representations.

Integrate compliance status, filtering and details into
existing Metadata Browser inventory and presentation.
Allow reusable profiles to be saved, imported and exported
through compatible existing configuration services.

After read-only auditing is qualified, extend profiles with
optional metadata template assignments.

Reuse existing Editor semantics for Leave unchanged, Fill empty,
Replace and Clear. Preserve explicit representation and language
targets, alternate values, sidecar policy and pending drafts.

Transfer proposed corrections into existing Metadata Editor
planning. Require combined Review Changes and the qualified
metadata execution contract before writing.

Do not silently repair images during an audit or interpret a
failed compliance rule as authorization to change metadata.

Delivery compliance combines qualified metadata rules with
technical image requirements and exportable reports.

Do not create a second metadata editor, writer, inspection
engine or independent metadata precedence policy.

### F14: Image Privacy and Redaction

Provide selection-oriented photographic privacy inspection
and reviewed image redaction.

Initial privacy inspection:

- Report embedded GPS and location descriptions.
- Identify camera and lens serial numbers.
- Identify potentially sensitive descriptive metadata.
- Identify embedded thumbnails and auxiliary representations
  that may retain sensitive information.
- Report unsupported or uninspectable representations.

Qualified privacy corrections:

- Selective removal of sensitive metadata using existing
  metadata assignment and removal infrastructure.
- Manual rectangular and freeform redaction regions.
- Opaque masking, pixelation and blur.
- Optional application of consistent regions across
  compatible selected images.
- Original and planned image previews.
- Verification of redacted derivatives and relevant
  embedded representations.

Reuse Metadata Browser, Metadata Editor, metadata removal,
GPS services, Crop selection controls, shared image
transformations, Review Changes and protected publication.

Distinguish visual concealment from irreversible redaction.
Do not claim that blur or pixelation guarantees anonymity.

Prevent embedded thumbnails, previews or auxiliary images
from retaining unredacted content in qualified outputs.

Initial implementation: read-only privacy inspection,
followed by qualified manual opaque masking.

Automatic face detection and recognition are outside
initial scope. Do not introduce AI dependencies.

Preserve originals and require explicit review of every
derivative operation.

### F06-F09 and F14: Shared infrastructure and code-growth constraints

Infrastructure reuse and minimal net production code growth
are explicit acceptance requirements for these programs.

Before implementation:

- Inventory exact compatible functions, classes, modules,
  validators, workers, caches, models and dialogs.
- Identify existing consumers and independently demonstrated
  duplication.
- Prefer extension and consolidation of established components
  over parallel implementations.
- Reuse authoritative identity-bound observations across
  inspection, analysis, presentation and compatible review.
- Exhaust existing dependencies before proposing additions.
- Define the genuinely new functionality and justify each
  substantial new module or service.

Do not introduce competing inspection, decoding, metadata,
map, cache, worker, configuration, review or publication
frameworks.

Use compatible native Qt infrastructure and existing
KIMng presentation conventions. Keep operation-specific
rules separate where their contracts differ.

Consolidate compatible classification, filtering, aggregation
and reporting only when concrete shared behavior is established.
Do not create speculative generic frameworks in anticipation
of future features.

Measure added and removed production lines, net growth,
new modules, functions, classes and dependencies. Report
test growth separately.

Prefer changes that also eliminate existing redundant
processing or ownership. Do not sacrifice correctness,
maintainability or meaningful test coverage to reduce
line counts.

Support selections of 10,000 or more images where operation
constraints permit. Require bounded memory, incremental
updates, responsive cancellation and protected source access.

Coordinate with PY-OBS-01, PY-WORKER-01, PY-CACHE-01,
ARCH-05A, ARCH-05B, ARCH-07, ARCH-08, ARCH-09 and CREATE-05.

Do not make completion of unrelated architectural cleanup
a prerequisite for useful incremental implementation.

Qualify each read-only feature before enabling corrections,
metadata writing or derivative publication. Subsequent
implementation assignments require explicit scope approval.

## 8. CLI and developer tooling

Status: Approved future development; proposed interfaces
require implementation qualification.

Bash remains a thin launcher. Python owns inspection,
planning, diagnostics and structured reporting.

CLI functionality must not add unnecessary imports,
subprocesses or inspection to ordinary Dolphin startup.

Reuse existing authoritative operation services.

### CLI-01: Execution tracing and profiling

Priority: High.

Proposed interface:

    kim_all trace ACTION [arguments...]

Provide opt-in instrumentation of actual execution stages:

- Dispatcher and interpreter startup.
- Runtime imports and dependency qualification.
- Selection admission.
- First visible window and interactive readiness.
- Source inspection and metadata extraction.
- Preview decoding, preparation and presentation.
- Review planning and validation.
- Processing, encoding and publication.
- Cancellation and cleanup.
- External subprocess counts and durations.
- Cache hits, misses and repeated observations.

Distinguish elapsed time, exclusive time and overlapping
worker activity.

Tracing must impose negligible overhead when inactive.

Support readable and structured reports, representative
large selections and privacy-conscious output.

Omit sensitive filenames, full paths and metadata values
from default tracing reports. Distinguish complete aggregate
counts from sampled detailed events.

Disclose instrumentation boundaries and uncounted subprocess
paths. Measure disabled-tracing overhead rather than assuming
it is negligible.

Consider compatible Chrome Trace Event or Perfetto exports.

### CLI-02: Protected media inspection

Priority: High.

Proposed interface:

    kim_all inspect -- FILE [FILE...]

Expose existing protected inspection for images and video.

Report format, extension, dimensions, orientation,
bit depth, color information, metadata representations,
sidecars, HDR and auxiliary content, Motion Photo and
Live Photo associations, MPF/SEF structure, video streams,
source identity and operation eligibility.

Distinguish absent information from unsupported
representations.

Preserve original SHA-256, size, atime, mtime and ctime.

Avoid precise GPS disclosure by default, including
location-bearing metadata structures and alternate
representations.

Use an explicitly permitted default reporting inventory.
Do not rely solely on suppressing latitude and longitude
fields.

Do not introduce a competing metadata reader, detector
or eligibility engine.

### CLI-03: Runtime capability discovery

Priority: High.

Proposed interfaces:

    kim_all capabilities
    kim_all capabilities --format jpeg
    kim_all capabilities --format avif
    kim_all capabilities --video
    kim_all capabilities --preservation

Expose available decoders, encoders, codecs, containers,
dependencies and qualified preservation capabilities.

Distinguish installed backend capabilities from qualified
KIMng operation support.

Reuse Settings, diagnostics and capability registries.
Coordinate with PY-CAP-01 and PY-CAP-02.

### CLI-04: Read-only processing plans

Priority: High.

Proposed interface:

    kim_all plan ACTION [settings...] -- FILE [FILE...]

Expose authoritative graphical-workflow planning
without executing or publishing derivatives.

Report eligibility, resolved settings and provenance,
planned operations, exact dimensions, output filenames,
destinations, collisions, preservation requirements,
warnings and supported resource estimates.

Do not mutate originals, create outputs or establish
a competing execution policy.

Initial scope is derivative workflows.

Exported plans are informational reports, not independent
execution or publication authorization.

Serialized-plan execution, metadata writing and
original replacement require separate authorization.

### CLI-05: Version and installed build identification

Proposed interface:

    kim_all --version

Report installed version, revision, build fingerprint
and relevant runtime identity.

Reuse the installed manifest.

Distinguish clean source revisions from modified builds.

Do not require Qt, processing tools or complete
installation diagnostics for version reporting.

### CLI-06: Discoverable action inventory

Proposed interface:

    kim_all actions

Expose active public operations and invocation contracts.

Consolidate existing operation metadata rather than
creating another manually synchronized command registry.

Reconcile dispatcher routing, Dolphin menus, backend
entry points and documentation.

Reduce embedded dispatcher help through this shared
command-discovery mechanism.

Retire public invocation contracts only through
explicitly approved changes.

### CLI-07: Operation explanation

Proposed interface:

    kim_all explain ACTION

Expose operation purpose, settings, eligibility,
dependencies, preservation and review requirements.

Where useful, identify entry points, shared planning
services, preview ownership, processing and publication
backends and installed documentation.

Reuse authoritative operation metadata.

Do not create a separate architecture database.

### CLI-08: Installed doctor

Proposed interface:

    kim_all doctor

Expose established installation diagnostics without
requiring the original source checkout.

Report dependencies, runtime integrity, build identity,
service menu ownership and duplicate installations.

Reuse existing doctor infrastructure.

Do not perform automatic repairs, privileged actions
or package installation.

### CLI-09: Effective configuration reporting

Proposed interfaces:

    kim_all config
    kim_all config show
    kim_all config explain KEY

Expose validated effective configuration and provenance.

Distinguish defaults, persisted settings, environment
overrides, explicit invocation settings and invalid values.

Reuse authoritative schema and settings resolution.

Initial scope is read-only.

Exclude credentials and sensitive configuration from
default reports.

### CLI-10: Structured JSON reporting

Cross-cutting requirement.

Proposed interfaces:

    kim_all --json actions
    kim_all --json capabilities
    kim_all --json inspect -- FILE
    kim_all --json plan ACTION [arguments...]

Provide versioned schemas, stable identifiers,
deterministic ordering where appropriate, structured
warnings, documented exit statuses and bounded memory.

Distinguish unavailable, unsupported, blocked and failed.

Keep structured stdout JSON-only and separate diagnostic
output.

Support Unicode paths and privacy-conscious defaults.

Design the reporting contract before implementing
individual CLI commands.

### CLI sequencing

1. Shared reporting and structured-output contracts.
2. CLI-01 tracing.
3. CLI-02 inspection.
4. CLI-03 capabilities.
5. CLI-04 planning.
6. CLI-05 through CLI-09 using compatible shared services.

CLI-10 applies throughout.

Coordinate tracing with measurable performance assignments
when independently authorized.

## 9. Maintenance and release preparation

### BC-Q03: Documentation reconciliation

Reconcile KIMNG_ARCHITECTURE.md and KIMNG_UI_DESIGN.md
with actual current execution, preview, review,
destination and dependency ownership.

Remove obsolete implementation descriptions and
superseded interfaces.

Maintain established architectural and UI requirements.

### QA01: Focused obsolete test migration

Status: Partially integrated. Remaining candidate corrections
require independent source review and qualification.

Migrate obsolete Bash-oriented tests, desktop Exec expectations,
protected inspection adapters and execution cancellation tests.

Retain meaningful source, destination, metadata, privacy,
performance and failure-injection assertions. Do not replace
behavioral checks with weaker parser-only checks.

Retain the accepted desktop Exec correction and metadata removal
regression. Reconcile remaining candidate tests against current
production behavior. Coordinate with GUI02. Keep genuine production
defects separate from test maintenance.

### Targeted test maintenance

Investigate remaining test failures only where they
obstruct meaningful development or demonstrate real
runtime defects.

Outstanding candidates:

- Historical Compression navigation and adapter tests.
- Previously identified Settings failures.
- Obsolete Bash-oriented test fixtures.
- Creation selection-count assertion.
- Remaining stale IPTC digest policy, if reproducible.
- Metadata batch safety dispatcher timeouts in
  test_metadata_batch_safety.py.
- GPS format eligibility and configuration-directory
  expectations in test_metadata_gps_formats.py.
- DJI blocked-plan execution expectations in
  test_camera_jpeg_preservation.py.
- Compression and Convert cancellation boundary
  failures in test_cancellation.py.

These metadata-related historical failures were reproduced
before the accepted performance changes. Establish whether
each failure reflects an obsolete test harness, changed
qualified behavior or an independent production defect.

Reproduce against current source before treating any
historical failure as outstanding.

Preserve meaningful behavioral and safety assertions.
Do not initiate a broad test-repair campaign merely
to clear old failure counts.

Conversion production-boundary test maintenance:

- Consolidate obsolete Bash and delegate adapters around
  actual Python execution boundaries and reference codecs.
- Verify that injected encoder, metadata-reader and decoder
  faults reach their intended production boundary before
  treating passing tests as evidence of fault handling.
- Requalify the remaining historical metadata and decoder
  fault-injection cases whose intended failures were not
  independently established.
- Add focused permanent regression coverage for direct
  JPEG reconstruction, JPEG XL stored/displayed geometry,
  oriented raster fallback, identity-bound verification
  reuse and cancellation without unintended fallback.

### Release readiness

- Complete outstanding installed native acceptance.
- Replace outdated public documentation screenshots.
- Reconcile public documentation and offline User Guide.
- Verify public installation and distribution.
- Verify installer, manifest, doctor and uninstaller
  against the release candidate.
- Record actual release qualification results outside
  this active backlog.

## 10. Deferred and shelved work

These are not active implementation assignments.
Renewed approval is required before development.

| Feature | Disposition |
|---|---|
| GPU worker integration | Shelved |
| CREATE-RAW: RAW Creation support | Deferred |
| CREATE-GALLERY-DOWNLOAD: Downloadable originals | Deferred |
| CSV metadata import | Deferred |
| Broader video editing | Deferred |
| Video metadata writing | Deferred |
| Dedicated color-management settings | Shelved |
| F01: Advanced metadata container qualification | Deferred |
| F02: Extended batch metadata qualification | Deferred |
| F03: RAW and XMP sidecar writing | Deferred; lowest priority |
| F04: Safe overwrite originals | Deferred; lowest priority |
| CREATE-03E: Extreme-scale PDF optimization | Deferred; lowest priority |

Previously declined features are not active proposals.

### CREATE-RAW: Qualified RAW image development

Disposition: Deferred. Not an active implementation assignment.

Consider admitting supported CR2, CR3 and other camera RAW
images into compatible Creation workflows.

Establish actual decoder and qualification limitations.
Reuse existing protected RAW inspection, decoding,
orientation, color handling and composition preparation.

Develop private raster intermediates appropriate to the
requested output resolution.

Distinguish full RAW development from embedded JPEG
preview extraction and disclose applicable limitations.

Preserve original RAW bytes, filesystem attributes,
source identity, bounded resources and reviewed output.

RAW writing, native RAW output and original replacement
remain outside scope.

### CREATE-GALLERY-DOWNLOAD: Optional downloadable originals

Disposition: Deferred. Not an active implementation assignment.

Consider optional downloadable originals in HTML Gallery,
including qualified RAW files.

Use browser-compatible display derivatives separately
from byte-identical downloadable originals.

The option must default to disabled.

Review Changes must disclose original-file inclusion,
storage requirements and possible privacy exposure,
including retained GPS and camera metadata.

Reuse existing gallery, archive, destination and
publication infrastructure.

Require safe relative download paths, collision protection,
URL encoding, complete output inventory and original-copy
verification.

Do not introduce an independent gallery generator or
modify original files.

### F01: Advanced metadata container qualification

Qualify advanced image variants beyond ordinary still-image
metadata writing. Include auxiliary images, HDR payloads,
animation and proprietary container structures where applicable.

Reuse existing container inspection and preservation services.
Do not infer advanced-container safety from ordinary decoded
image equivalence.

Extend legacy IPTC encoding and IPTC/XMP synchronization only
through explicitly qualified representation and assignment
contracts.

### F02: Extended batch metadata qualification

Extend qualification of existing batch execution to additional
mixed-source, mixed-representation, cancellation, partial-failure
and large-selection cases.

Preserve explicit operation semantics, per-image validation,
create-only publication and accurate result accounting.

### F03: RAW and XMP sidecar writing

Depends on F01.

Extend qualified writing to supported RAW resources
and explicitly associated XMP sidecars.

Preserve representation and language targeting.
Never silently retarget assignments or modify
unrelated sidecars.

Require transaction and rollback qualification.

### F04: Safe overwrite originals

Implement separately approved original replacement
for currently create-only transformation workflows.

Require explicit replacement authorization,
verified staging, source identity, transactional
replacement and failure handling.

Do not confuse this feature with existing dedicated
Rename, Dates or metadata original-update operations.

Recipes remain derivative-only.

### CREATE-03E: Extreme-scale PDF optimization

Qualify documents containing 10,000 or more source images.

Require bounded resources, responsive cancellation,
complete document verification and exact publication.

Ordinary PDF reliability remains under CREATE-03.

Do not weaken validation or remove resource restrictions
without demonstrated safe replacement behavior.

## 11. Recommended development sequence

Subject to individual assignment approval and reconciliation
with concurrent development.

Prioritize measured performance, shared infrastructure,
elimination of redundant processing and removal of verified
obsolete implementations.

Consolidation should reduce duplicated responsibility or
processing, not merely redistribute source lines.

### Grouped development programs

Group related assignments where they share actual execution
boundaries, reusable infrastructure or qualification fixtures.

Each program remains subject to explicit scope approval.
Inspect concurrent development before implementation.
Prefer consolidated automated qualification and minimal
representative native acceptance over repetitive manual tests.

1. GUI02 and ARCH-04 / GUI01:
   Recipe Runner and transformation inventory scalability.
   Correct independently demonstrated asynchronous defects
   and quadratic processing.

2. PY-OBS-01 and PY-CACHE-01:
   Cross-stage source observation and geometry reuse.
   Eliminate demonstrated redundant inspection and decoding.

3. PY-WORKER-01 and PY-BATCH-01:
   Shared worker lifecycle, resource admission and remaining
   specialized concurrency.

4. ME06:
   Consolidate the remaining Metadata Editor batch lifecycle.
   Preserve accepted metadata verification and publication.

5. I03 and ARCH-13:
   Destination allocation scaling, collision protection and
   logical directory alias consistency.

6. ARCH-07, ARCH-05D and ARCH-11:
   Foundational planning boundaries and verified obsolete
   implementation removal.

7. PY-CAP-01, PY-CAP-02, ARCH-10 and PY-VIDEO-01:
   Remaining backend capability and startup consolidation.

8. ARCH-08, UI-CONSISTENCY and CREATE-05:
   Shared review lifecycle, preview and composition preparation.

9. ARCH-05A, ARCH-05B, ARCH-05C, ARCH-09 and ARCH-12:
   Remaining configuration, presentation and foundational
   dependency ownership.

10. PRES01, PRES02, PRES03, CROP-HEIC and CROP-CAMERA:
    Bounded preservation policy migration and confirmed
    camera-related correctness defects.

11. CONVERT-ENCODERS and PY-JXL-02:
    Qualified encoder controls, additional output capabilities
    and remaining JPEG XL optimization.

12. CLI-01 through CLI-10:
    Shared reporting, tracing, inspection, capabilities,
    planning and developer tooling. Pull forward tracing
    independently when needed for measured performance work.

13. CONVERT-XCF:
    Convert qualified. Other compatible workflows remain pending.

14. F05:
    Qualified Apple Live Photo paired-resource processing.

15. F06:
    Image integrity inspection, followed by qualified extension
    correction using existing Rename infrastructure.

16. F09:
    Metadata Profiles and read-only compliance auditing.
    Integrate template assignments and reviewed correction
    after audit qualification.

17. F07 and F08:
    Shared photographic statistics and geographic analysis.
    Establish equipment and trip statistics, then multi-image
    journey visualization and qualified geographic exports.

18. F14:
    Image privacy inspection and reviewed manual redaction.
    Reuse metadata inspection, selection controls,
    transformation and publication infrastructure.

### Independent qualification and maintenance

Complete remaining native acceptance obligations when their
associated workflows are under active development.

Rebenchmark CREATE-06, Resize inventory responsiveness and
KDE-001 against the current integrated implementation.

Investigate remaining camera compatibility, video preservation,
composed-preview thumbnail reuse, protected inspection and
sorting candidates independently. Do not reopen accepted
implementations without concrete evidence.

Integrate focused QA01 corrections where needed to establish
meaningful qualification. Keep production defects separate
from obsolete test maintenance.

Resolve practical PDF reliability after higher-priority
ordinary image workflows.

Complete documentation reconciliation, public installation
qualification and release preparation after stabilization.

Deferred RAW Creation, gallery downloads, advanced metadata
writing and other deferred features remain outside this sequence.

Remove each assignment when its remaining obligations
are complete. Do not append completion reports, previous
roadmaps or historical acceptance inventories.

### Metadata profile and GPS checkpoint follow-up

Accepted native work includes mixed create-only GPS reduction review,
Back navigation, map layout stabilization, contextual batch-action
placement and direct profile editing through central Settings.

Remaining profile work:
- Qualify explicitly source-targeted assignments, including IFD0:Artist,
  through existing metadata planning and execution contracts.
- Extend beyond the current six descriptive batch fields only where
  writing, representation and value semantics are qualified.
- Complete the remaining approved profile operations and import/export.

Regression checkpoint, December 20, 2026:
- Metadata Settings, Metadata Editor and profile-draft suites pass.
- Settings fixtures use unified profiles and current navigation.
- Preflight no-write behavior and late publication failures are covered.
- Planner tests retain language provenance, reject format/extension
  mismatches and exercise real shared-allocator collisions.
- The obsolete modal review callback no longer hangs the Editor suite.
- Explicit new-target consent passed native acceptance.
- Exact-source profile assignments, including IFD0:Artist, remain unfinished.
