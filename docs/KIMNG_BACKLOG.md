# KIMng development backlog

Last reconciled: December 8, 2026

## Authority and maintenance

This document is the single authoritative active development
backlog for KIMng.

Historical implementation queues, migration milestones,
architecture audits, previous development conversations and
superseded proposals are not additional active backlogs.

The authoritative implementation is the complete working tree
on natacha, including uncommitted changes. Committed source
on recovery/kim-all provides the shared repository reference.

Before proposing development work:

1. Read this document.
2. Inspect the relevant current implementation.
3. Reconcile implementation and acceptance evidence.
4. Do not reopen completed or accepted features.
5. Do not classify outstanding acceptance as missing functionality.
6. Do not add speculative features without explicit approval.

When a milestone is completed, update this document in the
same development batch. Remove completed work from the active
queue rather than retaining it indefinitely.

Implementation, automated qualification, installed qualification
and user acceptance are distinct states.

The backlog does not authorize overlapping development,
unrelated refactoring, commits or pushes.

## 1. New functionality

### F05: Apple Live Photo processing

Extend existing read-only Apple Live Photo recognition
into qualified paired-resource processing.

The existing association implementation already inspects
JPEG/HEIC still resources and supplied MOV candidates,
validates identifiers and rejects ambiguous associations.

Do not rebuild association recognition.

Remaining work is qualified processing and preservation
of reliably associated resources, with explicit review
and publication safeguards.

## 2. Confirmed product defects

No unresolved product defects are currently recorded in this table.

Preserve already accepted behavior.

Collage shuffle ordering and frozen execution have received
focused qualification. Do not reopen shuffle implementation
unless a new defect is demonstrated.

D03 graphical Collage review enforcement is implemented and
qualified. Preserve the established noninteractive CLI policy.

### Native stabilization: December 7, 2026

The previous native correction batch has been implemented
and checkpointed. Subsequent natacha testing confirmed
the principal workflow corrections.

Accepted or functioning in native testing:

- NA01: Full-resolution HEIC previews in GPS workflows.
- NA02: GPS reduction of previously blocked GoPro images;
  real derivative publication qualified and accepted through D04.
- NA03: Metadata Compare inventory layout.
- NA04: Metadata Compare preview size and responsiveness.
- NA05: Explicit Resize inventory states and ordinary
  supported-image processing.
- NA06: Recipe Runner preferred destination inheritance.
- NA07: PDF Album workflow and inspection presentation.
- NA08: PDF destination initialization.
- NA09: PDF publication through directory aliases.
- NA10: PDF settings, review and selected-output previews.

Do not reopen these implementations without specific new
evidence. The remaining exceptions and qualification
obligations are recorded below.

Convert and Compress remain accepted.

#### NA12: Metadata Compare Details action

Status: Implemented; native confirmation outstanding.

The existing Details action silently returned when no
comparison row was current.

The correction selects the first visible comparison row
when necessary, normalizes the selected column and updates
button availability when the comparison model changes.

Acceptance:

- Details opens the existing metadata details dialog.
- Selected comparison rows produce the appropriate details.
- No available comparison records disables the action.
- Accepted preview sizing and inventory layout are preserved.

#### NA13: Direct Recipe Runner cancellation

Status: Implemented; native confirmation outstanding.

A named recipe launched directly from its Dolphin service
menu returned to the generic recipe selector when cancelled.

Direct named launches now have an explicit launch lifecycle.
Cancel and window close terminate the direct invocation
through existing worker cancellation and cleanup handling.

Acceptance:

- A direct named-recipe launch opens the intended runner.
- Cancellation returns to Dolphin.
- Cancellation during inspection terminates safely.
- Normal Recipe Runner navigation remains intact.
- Recipe Editor handoffs and explicit Back navigation
  retain their established behavior.
- Preferred destination inheritance remains intact.

#### NA14: PDF destination alias presentation

Status: Implemented; native confirmation outstanding.

PDF publication safely resolves directory aliases, but
review previously exposed only the canonical physical path.

Keep user-facing destination paths separate from canonical
publication paths and reviewed directory identities.

The correction applies to PDF Pages and PDF Extract.

Acceptance:

- A selected destination such as /home/coolian/down is
  displayed using that logical path.
- Physical destination information is available in details
  or tooltips.
- Canonical target and directory identity checks remain.
- Collision warnings use actual approved output identities.
- Alias retargeting cannot silently redirect publication.
- Beside each source and shared destinations remain correct.

If the caller has already discarded the original alias,
do not guess which alternative spelling the user intended.

#### Remaining stabilization qualification

- Confirm NA12 through NA14 in installed KDE/Dolphin.
- Confirm PDF review and execution agree for alias
  destinations, masks, mixed eligible/blocked selections
  and exact approved filenames.
- Confirm Resize state reporting and exclusion behavior for
  mixed eligible, unchanged and blocked selections.

Native observations and focused component tests are not
substitutes for unperformed end-to-end qualification.

Pixel Ultra HDR resizing is separately recorded as NA15
under compatibility and capability expansion. Its existing
fail-closed restriction is intentional.

## 3. Improvement candidates requiring verification

These are investigation candidates, not confirmed missing
features or authorized implementation tasks.

| ID | Candidate | Required evidence |
|---|---|---|
| I01 | Watermark UI improvements | Inspect existing functionality and identify concrete usability problems. |
| I02 | Convert large-batch spacing and scrolling | Reproduce the original 655-image problem against the current implementation. |
| I03 | Large-batch responsiveness | Profile current behavior with representative selections. |
| I04 | Filesystem alias compatibility | Identify specific remaining unsupported scenarios. |
| I05 | PSD-derived JPEG recognition | Reproduce the original content-format recognition problem. |
| I06 | Native dialog geometry | Identify remaining actual natacha/homebase presentation discrepancies. |

Remove candidates that no longer reproduce.

Do not convert these entries into broad refactoring projects.
Do not repeatedly investigate accepted behavior without
new evidence.

Performance improvements belong under I03 or a subsequently
approved, measurable investigation. There is no standing
authorization for another system-wide optimization campaign.

## 4. Compatibility expansion

The following capabilities already have existing implementations.
Only additional unqualified representations remain candidates
for future support.

| ID | Area | Remaining scope |
|---|---|---|
| C01 | HEIC | Additional unsupported auxiliary-content and container representations. |
| C02 | Samsung HDR | Additional unqualified representations and preservation combinations. |
| C03 | Pixel HDR | Additional unqualified representations and gain-map layouts. |
| C04 | Motion Photo | Additional unqualified container layouts. |
| C05 | Portrait and depth images | Qualified preservation of currently blocked auxiliary layouts. |
| C06 | HDR/Motion Photo compression | Preserve auxiliary content during compression where technically possible. |
| C07 | DJI Osmo Action 6 | Qualify actual camera images and video against existing workflows. |

Do not reopen native HEIC transformation, ordinary Samsung
HDR, qualified Pixel HDR or qualified Motion Photo support
as new foundational features.

Unsupported representations remain fail-closed until
individually qualified.

### C07: DJI Osmo Action 6 compatibility

Status: Approved compatibility qualification.
Prioritize after remaining native stabilization.

Qualify DJI Osmo Action 6 images and videos using the
protected local camera fixture library:

    /home/coolian/tmp/picexamples/

The fixture library is strictly read-only. All publication
and transformation tests use protected disposable copies
outside the fixture directory.

Initial scope:

- JPEG recognition, inspection, decoding and previews.
- RAW recognition and supported read-only inspection.
- Metadata Browser and Compare.
- EXIF, XMP, ICC and proprietary metadata inspection.
- Existing image conversion and compression workflows.
- Resize, Crop, Rotate, Flip and Flop.
- GPS inspection and qualified preservation.
- HEVC video in MP4 containers.
- Existing video conversion and compression actions.
- Video frame extraction and animated GIF creation.
- Video dimensions, aspect ratio, orientation and timing.
- Audio stream preservation where required by the action.
- Qualification of 10-bit and D-Log M color handling.
- Inspection of proprietary telemetry and auxiliary content.

Reuse existing ImageMagick, ExifTool, FFmpeg, protected
inspection, preview and publication infrastructure.

First establish existing support and identify actual
compatibility gaps. Introduce DJI-specific processing
only where demonstrated container or metadata behavior
requires it.

Distinguish camera-original resources from DJI Mimo
exports. Do not infer original-camera container semantics
from application-generated derivatives.

Unsupported preservation requirements remain fail-closed.
Do not silently discard telemetry, auxiliary resources,
color information or proprietary metadata when preservation
is required by the selected operation.

This assignment does not reactivate deferred general
metadata writing, direct RAW writing or overwrite-originals
functionality.

Broader video editing and general video metadata writing
remain deferred. Existing video actions are included only
for camera compatibility qualification.

### NA15: Pixel Ultra HDR-aware Resize

Status: Deferred capability extension; not implemented.

Native Resize correctly blocks JPEG auxiliary layouts
that the ordinary raster encoder cannot preserve.

Two actual Pixel JPEGs were inspected on December 7, 2026.
Both contain a 4080x3072 primary JPEG, a second MPF image,
HDR gain-map metadata and Google HDR container information.
The inspected images did not report appended Motion Photo
video. Their original filesystem attributes were preserved.

The existing kim_jpeg_gainmap.py backend already provides
qualified container inspection, component reconstruction,
HDR parameter handling, metadata signatures, JPEG encoding,
primary metadata normalization and output verification.

Its existing geometry transformations are rotations and
reflections, not arbitrary resizing.

Extend the existing backend rather than creating another
HDR container encoder.

Initial scope:

- Qualified Pixel Ultra HDR JPEGs with gain maps.
- Resize the primary image and corresponding gain map with
  compatible geometry and spatial alignment.
- Preserve authoritative HDR parameters and applicable
  descriptive metadata, profiles and container structure.
- Update geometry-dependent metadata and MPF/container
  offsets and lengths accurately.
- Reuse the shared Resize admission, preview, review,
  execution, cancellation and publication infrastructure.
- Disclose primary and gain-map re-encoding in Review Changes.
- Verify exact approved dimensions and retained HDR structure.
- Verify source preservation and collision-safe publication.
- Preserve ordinary JPEG Resize behavior.

Keep unsupported layouts fail-closed.

Motion Photo resizing, Samsung SEF-specific resizing,
arbitrary auxiliary-image layouts and broader HDR format
expansion are outside the initial implementation scope.

Do not infer support from the existence of a working
lossless rotation backend. Do not silently remove HDR data.

Implementation requires separate scope approval.

## 5. Shelved and deferred work

| Feature | Disposition |
|---|---|
| GPU worker integration | Shelved |
| CSV metadata import | Deferred |
| Broader video processing | Deferred |
| Video metadata editing | Deferred |
| Dedicated color-management settings | Shelved |
| F01: Metadata Editor writing | Deferred; lowest priority |
| F02: Batch metadata writing | Deferred; lowest priority |
| F03: RAW and XMP sidecar writing | Deferred; lowest priority |
| F04: Safe overwrite originals | Deferred; lowest priority |
| CREATE-03E: Extreme-scale PDF optimization | Deferred; lowest priority |

These items must not be automatically moved into the
active development queue.

Previously declined dedicated storage protection settings,
separate preferred measurement-unit settings and separate
recipe/preset backup functionality are not active proposals.

### Deferred implementation policy

The following assignments were explicitly deferred on
December 8, 2026.

They remain valid future functionality but must follow
active stabilization, ordinary workflow improvements,
compatibility development and release preparation.

Do not treat their existing specifications as authorization
to implement them.

Existing Metadata Editor planning, batch planning, GPS
execution, derivative creation and original-preservation
behavior remain supported and unchanged.

### F01: Metadata Editor writing

Status: Deferred; lowest development priority. Requires renewed approval.

Implement actual execution of the existing Metadata Editor
change plans.

The existing Editor already provides protected inspection,
editable proposals, explicit storage representations,
language selection, pending changes, GPS integration and
combined read-only Review Changes.

Reuse that implementation. Do not build another Editor.

Remaining work:

- Execute explicitly approved metadata proposals.
- Validate exact requested metadata assignments.
- Preserve unrelated metadata and encoded image content.
- Implement transactional publication and rollback protection.
- Retain mandatory review and source identity verification.

Metadata writing requires its established separate
implementation authorization.

### F02: Batch metadata writing

Status: Deferred; lowest development priority. Requires renewed approval.

Execute the existing batch metadata change plans.

Batch planning and controls already exist, including
Leave unchanged, Fill empty, Replace and Clear.

Remaining work is safe execution, validation, transaction
handling and accurate per-image result accounting.

Depends on F01.

### F03: RAW and XMP sidecar writing

Status: Deferred; lowest development priority. Requires renewed approval.

Extend qualified metadata writing to supported RAW resources
and associated XMP sidecars.

Preserve explicit storage and language targeting.
Never silently retarget an assignment or modify unrelated
sidecars.

Qualify source protection, supported representations,
transaction handling and rollback.

Depends on F01.

### F04: Overwrite originals

Status: Deferred; lowest development priority. Requires renewed approval.

Restore safe original replacement for image transformation
workflows where overwrite is currently disabled.

This does not mean rebuilding existing original-update
support for Rename, Dates or dedicated metadata actions.

Implement separately approved replacement authorization,
verified staging, source identity checks, transactional
replacement and failure handling.

Recipes remain derivative-only.

### CREATE-03E: Extreme-scale PDF optimization

Status: Deferred; lowest development priority.
Requires renewed approval.

Optimization specifically targeting PDF documents containing
10,000 or more source images is not an active requirement.

Retain the future objective of bounded resource consumption,
responsive cancellation, complete document verification
and exact publication for extreme-scale documents.

Ordinary PDF reliability remains active under CREATE-03.
This deferral does not authorize unbounded image decoding,
unsafe resource usage or weakened output verification.

Do not remove the existing Album image-count limit until
ordinary supported resource bounds have been demonstrated.

Do not introduce another document-processing framework
solely to support extreme-scale workloads.

## 6. Maintenance and release readiness

These are not new feature development.

- Perform installed KDE/Dolphin acceptance.
- Replace outdated public-documentation screenshots and make
  final release-related documentation updates.
- Verify public installation and distribution.
- Address legacy test failures only when they expose a
  real runtime defect or obstruct meaningful development.

Existing deferred test maintenance:

- Historical Compression navigation presentation assertions.
- Six verified pre-existing Settings test failures.
- Remaining obsolete Bash-oriented test fixtures.
- December 8, 2026 creation Qt smoke-test debt:
  ordered-animation model.moveRows assertion, creation-workflow
  selection-count assertion and PSD advisory filtering assertion.
  The PSD case suppresses a stale IPTC digest diagnostic;
  determine whether this reflects an intended existing policy
  or a runtime defect before changing either code or assertions.
- Retain the passing focused Gallery/Collage, Slideshow and
  GPS qualification evidence. Do not represent it as a fresh
  complete-suite pass after subsequent native UI edits.

Do not schedule standalone test-repair campaigns merely
to clear historical failures.

The bounded backend consolidation campaign in Section 10 is
approved. Its scope does not authorize unrelated architecture
cleanup or reopening accepted functionality.

## 7. Completed scope: do not reopen

This section records completed implementation scope to prevent
historical backlog entries from being resurrected.

An implemented feature may still require installed acceptance
of subsequent shared-runtime changes. That does not make the
feature unimplemented.

### Consolidation test maintenance

- BC-Q01: Active Rename planning test preserves repeated dispatcher
  inputs, blocks duplicate and hard-linked sources, admits distinct
  sources and preserves original contents; focused regression passed.
- BC-Q02: Logical `magick identify` format-list tests verify configured
  default and routed responses before the real fallback. The directly
  affected functional audit tests use `magick identify`; focused tests
  and Python compilation passed. The adapter required no further edit.

### Public documentation

- Initial public documentation and offline User Guide reconciliation
  accepted. Prior qualification: 10 documentation contract tests,
  15 isolated manual installation tests, 94 reconciled Dolphin
  actions and nine generated HTML reference pages. Installer crew
  artwork and its offline packaging were also accepted.
- Outdated screenshots and final release documentation updates remain.
  Installed KDE/Dolphin qualification remains separate.

### Metadata and GPS

- D04: GoPro GPS derivative preservation and publication.
  Real-fixture production publication and native acceptance
  completed December 8, 2026. Preserved primary and dependent
  MPF JPEG content, embedded EXIF thumbnail, proprietary APP6,
  opaque MakerNotes, ICC profiles, decoded image content and
  original filesystem attributes. Corrected the invalid primary
  MPF length only in the private derivative.
  Opaque retained content is not certified location-free.
- NA11: Shared GPS workflow action button colors accepted
  December 8, 2026.

- Metadata Browser.
- Metadata Compare.
- Metadata Editor read-only change planner.
- Existing Dolphin dispatcher entry points.
- Browser-to-Editor transfer.
- Browser View on map.
- Editor View on map and GPS editing integration.
- Editor Add GPS location.
- GPS proposal transfer and retained descriptive drafts.
- Combined metadata and GPS review.
- Existing batch metadata planning controls.
- Protected metadata inspection and shared inspection caching.
- GPS inspection reuse and shared process handling.
- Apple Live Photo read-only association recognition.
- Live Photo shared identity-helper migration.

Actual metadata writing under F01 through F03 is deferred.
Other explicitly listed processing capabilities remain subject
to their respective active or deferred assignments.

### Recipes

- Recipe library organization and descriptions.
- Recipe search.
- Recipe Editor and Runner.
- Reusable and conditional parameters.
- Advanced settings.
- Remembered answers.
- Recipe schema 4.
- Individual portable JSON import/export.
- Complete Recipe library bundle import/export.
- Existing eight built-in Recipes across three categories.
- Existing Web Export Recipe and workflow defaults.

Do not reopen obsolete Recipe schema migrations, earlier
catalog expansion proposals or existing exchange functionality.

### Image processing and composition

- D01 / F06: GIF canvas clipping corrected using shared
  Fit, Fill and Preserve geometry for GIF and APNG.
  Canvas mode, dimensions and actual frame count are disclosed
  before publication. Native acceptance completed December 8, 2026.
- D05: GIF aggregate pixel-cache exhaustion corrected using
  incremental indexed-frame preparation and assembly.
  Exact centisecond delays, loop semantics, multi-frame GIF
  input handling and full-stream validation retained.
  Focused production rendering and native acceptance
  completed December 8, 2026.

- D03: Mandatory graphical modern and legacy Collage review.
  Legacy representative preview and approval/cancellation
  lifecycles received focused Qt qualification.
- CREATE-01: Python-owned creation dispatch and processing;
  superseded substantive Bash Collage and Slideshow routes removed.
- CREATE-02: Shared creation readiness and destination validation,
  including Collage and Album integration.
- CREATE-04: Structured composition progress for the identified
  measurable stages, including GIF/APNG native acceptance.
- CREATE-06 admission component: asynchronous initial and
  subsequent admission, bounded batch delivery, cancellation,
  physical source identity deduplication and duplicate-only
  refresh elimination. Remaining measured GUI stalls are
  retained in the active CREATE-06 assignment.
- December 8, 2026 native corrections N01 through N06:
  shared drag-and-drop membership preservation, picker thumbnail
  cache retention, long filename captions, animation progress,
  selectable read-only review values and compact destination
  presentation. All six accepted on natacha.


- BC01: Obsolete conversion preview removed. 163 runtime lines eliminated.
  Active conversion encoder preserved byte-for-byte.
  46 directly relevant automated tests passed.
  Convert and Compress accepted on natacha, December 7, 2026.
  Historical navigation failures reproduced before and after;
  legacy Compression adapter failures remain qualification debt.

- Python-first Compression, Convert and Resize.
- Python-first Rotate, Flip and Flop.
- Shared source inspection, naming, destination, staging,
  publication, progress and cancellation infrastructure.
- Shared Review Changes and destination invalidation.
- Existing All-images settings tab.
- Icon Generator and SVG conversion.
- Native HEIC transformation for qualified representations.
- Qualified Samsung HDR, Pixel HDR and Motion Photo handling.
- Python composition processing for Album, Collage,
  Contact Sheet, Print PDF, TIFF Join, Gallery,
  GIF/APNG creation and MP4 Slideshow.
- Determinate Slideshow encoding progress.
- Gallery template installation and isolated packaging.
- Collage shuffle ordering and frozen execution.
- PSD normalization in GIF, APNG and Slideshow.
- Shared composition cancellation and publication safety.

Previously recorded GIF and graphical Collage defects
have been resolved. Do not infer additional feature work
from historical migration milestones.

### Settings and installation

- Settings search.
- Keyboard navigation and accessibility.
- Configuration Backup/Restore.
- System Information and Diagnostics.
- Support Reports.
- Cache Management.
- Settings persistence and validation improvements.
- Completion Notifications.
- Open After Report.
- Web Export default settings.
- Installer dry-run.
- Incremental installation.
- Installed build manifest.
- Doctor mode.
- Improved uninstaller.

Do not reopen these completed implementation programs.

## 8. Development sequence

Recommended sequence, subject to separate scope approval:

1. Complete outstanding NA12 through NA14 native acceptance.
   Then qualify DJI camera compatibility under C07.
2. Complete CREATE-03 reliable bounded PDF processing.
3. Resolve demonstrated CREATE-06 GUI responsiveness problems.
4. Apply CREATE-05 rendering and preparation consolidation
   where it provides concrete benefits within approved work.
5. Qualify Pixel Ultra HDR-aware Resize.
6. Qualify HDR-preserving compression.
7. Address individually approved compatibility improvements.
8. Extend Apple Live Photo processing where justified by
   concrete user workflows.
9. Complete remaining release qualification, screenshots
   and final documentation updates.
10. Reconsider deferred functionality only after active
    priorities are complete and explicit approval is renewed.

Lowest-priority deferred implementation sequence:

1. F01: Metadata Editor writing.
2. F02: Batch metadata writing.
3. F03: RAW and XMP sidecar writing.
4. F04: Safe overwrite originals.
5. CREATE-03E: Extreme-scale PDF optimization.

The existing Metadata/GPS integration and Recipe implementations
are not prerequisite development projects because they already
exist.

Deferred features are not release-blocking requirements for
the current development sequence.

## 9. Backlog change discipline

Every future backlog update must distinguish:

- New functionality.
- Confirmed reproducible defects.
- Unverified improvement candidates.
- Compatibility expansion.
- Maintenance and acceptance.
- Shelved or declined work.

A feature may only be reopened when new evidence establishes
a concrete missing capability or regression.

Historical documents are evidence, not executable development
queues. If an older document conflicts with this reconciled
backlog, consult the current implementation and update the
backlog explicitly rather than silently resurrecting old work.

Do not maintain parallel active backlogs.

## 10. Approved backend consolidation campaign

Approved December 7, 2026.

Based on the bounded Antigravity architecture audit at
27972ce95459a8a794f1e8738b3c6b39d250616d, independently
reconciled against committed source at
b2afa38c860cf96903d1f68f1f1eb9ec2a216ef9.

The purpose is meaningful net runtime code reduction,
shared implementation ownership, reduced subprocess
overhead and elimination of unnecessary dependencies.

The complete current working tree remains authoritative.
Revalidate relevant definitions, callers and concurrent
changes before implementation.

### Campaign boundaries

- Protect concurrent Settings consolidation and associated
  diagnostics, reporting, manual viewer and installer work.
- Protect concurrent Animation and Collage development.
- Do not introduce new metadata-writing functionality.
- Preserve accepted UI and execution behavior.
- Reuse existing shared primitives.
- Do not introduce competing infrastructure.
- Do not weaken source protection, verification, review,
  cancellation or publication contracts.
- Do not reopen deferred video or GPU development.
- Keep private untracked utilities excluded.

### BC02: Consolidate GPS execution into Python

Status: Implemented and native GPS workflows accepted.
Real GoPro derivative publication qualified and accepted
through D04 on December 8, 2026.

Move remaining action_location and metadata_publish_one
processing from kim_all into existing Python metadata
execution infrastructure.

Reuse compatible existing functions including:

- execute_staged_metadata()
- execute_metadata_batch()
- image_fingerprint()
- color_profiles()
- verify_encoded_data()
- verify_preservation()
- stage_verified_copy()

Consolidate GPS snapshot preparation and remove superseded
shell-only fingerprint adapters where proven unnecessary.

Preserve GPS-specific metadata assignment verification,
source identity, encoded image preservation, ICC profiles,
container checks, existing create and original-update
authorization, nanosecond timestamps, cancellation,
publication and completion accounting.

Do not enable Metadata Editor writing or change the
accepted GPS interface.

Acceptance:

- Existing GPS actions retain supported behavior.
- Shared Python execution owns processing.
- Bash remains a thin dispatcher.
- Focused source-integrity and publication qualification.
- Native Dolphin acceptance.
- Actual net runtime and subprocess reductions recorded.

Estimated runtime reduction: 320 to 380 lines.
Estimated interpreter reduction: seven to eight per image.

### BC03: Remove obsolete process CLI and Bash interfaces

Status: Implemented; focused regression qualification passed. Remaining duplicate-source test coverage reconciliation is recorded below.

Investigate and remove proven obsolete interfaces from
kim_process.py, kim_all and kim_job_process.py.

Candidates include legacy inspection CLI modes,
unused resize observation helpers, selection identity
transport, unreachable tool wrappers and run-stdin
dispatch paths.

Preserve active any-psd dispatch and all required imported
library functions, including APNG and WebP inspection.

Reassess remaining callers after BC02 rather than assuming
the original audit inventory remains exhaustive.

Acceptance:

- No active direct or indirect callers removed.
- No obsolete compatibility wrappers retained solely for
  historical internal test interfaces.
- Active PSD, APNG, WebP and process cancellation contracts
  remain qualified.
- Python compilation and Bash syntax checks pass.
- Actual net runtime reduction recorded.

Estimated runtime reduction: approximately 95 lines,
subject to additional proven dead code after BC02.

### BC04: Batch PDF image-listing inspection

Status: Implemented; range listing and extraction inventory qualification passed. Native PDF workflow functioning.

Replace repeated per-page pdfimages -list invocations
with compatible range inspection in kim_pdf_extract.py.

Preserve per-page grouping, ordering, masks, empty pages,
extraction ordinals, reviewed output names, malformed
listing rejection and protected PDF inspection.

The audit measured 210.8 ms for 20 page-specific
invocations versus 11.0 ms for one range invocation.
This is synthetic component-level evidence, not an
end-to-end workflow performance guarantee.

Acceptance:

- Equivalent planned extraction inventories.
- Identical reviewed filenames and extraction ordering.
- Correct handling of empty pages and image masks.
- Protected source inspection.
- Native extraction qualification.
- Actual subprocess reduction recorded.

### BC05: Consolidate PDF process and publication ownership

Status: Implemented; bounded execution, staging and publication qualified. Native PDF workflows functioning; final destination alias confirmation remains under NA14.

Consolidate compatible process execution, cancellation,
private staging and publication in kim_pdf_pages.py and
kim_pdf_extract.py.

Reuse existing kim_process.py primitives, including:

- run_process()
- run_bounded_process()
- private_stage_workspace()
- publish_completed_file()

Preserve protected descriptor-based input, bounded
output where necessary, responsive cancellation,
existing error reporting, destination identity,
exact approved filenames and collision-safe publication.

Do not introduce a separate PDF publication framework.
Do not weaken output validation or replace required
complete decoding with header-only inspection.

Acceptance:

- Eliminate superseded subprocess and publication code.
- Qualify cancellation and delegate process cleanup.
- Verify source integrity and late collision rejection.
- Verify staging cleanup and destination safety.
- Native PDF Pages and PDF Extract acceptance.
- Actual net runtime reduction recorded.

Estimated runtime reduction: 130 to 160 lines.

### BC06: Dependency consolidation

Status: Implemented; focused image decoding and dependency qualification passed. Remaining adapter and consumer reconciliation is recorded below.

Remove unnecessary standalone identify executable
requirements where ImageMagick 7 magick identify is
qualified as equivalent.

Reassess Pandoc as a runtime dependency. Preserve its
maintainer documentation-generation role.

Account for all consumers of kim_dependencies.sh,
including Settings Diagnostics, Doctor, installation,
action admission and shared image inspection.

Do not remove actual image inspection capability or
change missing-dependency behavior unintentionally.

Acceptance:

- Supported image inspection succeeds without the
  standalone identify compatibility executable.
- Existing PSD and protected-stdin adapters remain valid.
- Installer, Diagnostics and Doctor accurately report
  required runtime capabilities.
- Maintainer documentation generation remains available.
- Actual dependency and runtime reductions recorded.

Estimated runtime reduction: approximately 16 lines.

### Consolidation checkpoint and remaining obligations

BC01 is accepted and recorded in completed scope.
BC02 through BC06 implementation has been checkpointed.

Measured focused qualification:

- BC01: 163 runtime lines removed; 46 focused tests passed.
- Shared Metadata Reader: 22 focused tests passed.
- Selective metadata inspection: measured 3.08x improvement.
- Complete metadata inspection: measured 2.36x improvement.
- BC04: 20 per-page listing subprocesses reduced to one
  range listing invocation.
- BC04 synthetic listing-stage improvement: 112.91x.
  This is not an end-to-end PDF workflow speedup.
- BC06: 17 images decoded without standalone identify;
  eight focused image encoding tests passed.
- PDF previews and extraction inventory qualified using a
  two-page synthetic fixture, including cancellation and
  source-attribute preservation.
- Previously blocked GoPro metadata inspection succeeds
  and retains the expected opaque MakerNotes digest.
- Subsequent D04 production publication and native acceptance
  confirmed qualified GoPro GPS derivative preservation.
- Modified Python compilation, Bash syntax and diff checks
  passed before the stabilization checkpoint.

The stabilization batch includes new functionality and
documentation as well as consolidation. Do not claim that
the complete checkpoint achieved a net runtime reduction
without measuring the relevant implementation boundaries.

Remaining consolidation maintenance:

#### BC-Q03: Documentation reconciliation

Reconcile KIMNG_ARCHITECTURE.md and KIMNG_UI_DESIGN.md
with actual consolidated execution, preview, destination
and dependency ownership. Public documentation's accepted
initial reconciliation is recorded in Section 7.

Existing architectural requirements remain authoritative.
No additional policy framework is necessary.

After outstanding qualification is completed, remove
accepted campaign items from the active queue and retain
only concise completion records in Section 7.

## 11. Remaining creation architecture work

Reconciled December 8, 2026 against the accumulated
natacha working-tree implementation, focused qualification
reports and native acceptance of corrections N01 through N06.

Committed recovery/kim-all remains the shared baseline;
the accepted working-tree changes have not yet been checkpointed.

The complete working tree on natacha remains authoritative.
Revalidate definitions, callers and concurrent edits before
implementation.

The accepted creation configuration and review interfaces
are documented in KIMNG_UI_DESIGN.md. Do not reopen them
merely because implementation consolidation remains.

The existing architecture requirements are sufficient:

- A02-S01 through A02-S08: shared ownership and reuse.
- A02-P01 through A02-P11: scalability and responsiveness.
- A02-C01 through A02-C06: creation inventory, ordering,
  qualification and blocked-source exclusion.

No new architecture policy or competing framework is
required.

| ID | Work | Implementation status |
|---|---|---|
| CREATE-03 | Reliable bounded PDF processing | Required |
| CREATE-05 | Preview and image preparation reuse | Partial |
| CREATE-06 | Measured GUI stalls and remaining redundant processing | Partial |





### CREATE-03: Reliable bounded PDF processing

Status: Required.

Verified constraints:

- kim_composition.py enforces a 200-image Album limit.
- kim_album_dialog.py retains the matching UI limit.
- kim_composition.py invokes montage for Album/Print.
- kim_composition.py assembles all Contact Sheet
  page files in one ImageMagick invocation.
- kim_composition.py performs complete document
  decoding and verifies page count and geometry.

Album, Print PDF and Contact Sheet should share bounded
document assembly and verification infrastructure while
retaining their specialized layouts.

Unlike single-canvas Collage, PDF Album has no inherent
single-canvas capacity restriction.

Remaining work:

- Render and assemble documents using bounded page or
  document batches.
- Avoid unbounded process arguments, simultaneous decoded
  images and whole-document memory accumulation.
- Reuse existing protected input, staging, cancellation and
  publication primitives.
- Retain complete output validation through appropriately
  bounded decoding.
- Verify exact page order, count, dimensions, annotations
  and layout.
- Replace the Album cap only after measured qualification
  establishes safe supported resource limits.
- Support practical photographic workloads within
  demonstrated resource constraints.
- Extreme-scale optimization targeting 10,000 or more
  images is deferred under CREATE-03E.

Acceptance:

- Demonstrated memory and subprocess bounds.
- Responsive cancellation and staging cleanup.
- Complete document validation without header-only
  substitution.
- Correct publication and no source changes.
- Representative practical-document qualification.
- Existing PDF layout behavior retained.

This is not the already implemented PDF Pages/PDF Extract
process-consolidation work under BC04 and BC05.



### CREATE-05: Preview and image preparation reuse

Status: Partially implemented; integrate with approved development
where concrete duplication, performance or correctness benefits
are demonstrated. Not an independent open-ended cleanup campaign.

Collage already uses collage_slots() for shared preview
and execution geometry. Preserve this correction.

Relevant existing implementation:

- kim_composition.py:1612, collage_slots().
- kim_composition.py:865, render_image_tile().
- Existing shared image observation, thumbnail, protected
  decoding and annotation infrastructure.

Remaining work:

- Evaluate compatible fit/fill image placement consumers.
- Consolidate compatible page geometry calculation.
- Reuse existing annotation tiles and preparation routines.
- Reuse authoritative qualified image observations without
  unsafe stale-cache assumptions.
- Reconcile specialized Animation and Slideshow rendering
  with compatible shared preview infrastructure where
  independently useful.
- Preserve accepted playback, color management, frame
  preservation, orientation and operation-specific policy.

Acceptance:

- Concrete duplicated implementations identified and removed.
- Preview geometry agrees with approved execution.
- Reuse preserves quality and specialized format behavior.
- No competing preview framework is introduced.
- Measure actual avoided processing and runtime changes.

### CREATE-06: Measured GUI stalls and remaining redundant processing

Status: Partially implemented.

Completed:

- Shared asynchronous initial and subsequent admission.
- Bounded outstanding batch delivery and cancellation.
- Source device/inode identity deduplication.
- Revalidation of existing identities during subsequent admission.
- Duplicate-only admission avoids membership refresh.
- Native drag-and-drop and picker cache corrections.

Measured remaining issue:

An admission-only measurement on December 8, 2026, before the
final source-identity correction, recorded:

| Operation | Admission duration | Maximum GUI event-loop gap |
|---|---:|---:|
| Initial 5,000 images | 752 ms | 334 ms |
| Additional 5,000 images | 1,062 ms | 612 ms |
| Duplicate admission | 732 ms | 669 ms |

Dispatch returned in approximately 0.09 to 0.30 milliseconds.

The duplicate admission also exposed incorrect use of a
destination-entry identity helper for source deduplication.
That defect has been corrected and focused identity checks pass.
Duplicate-only full membership refresh has also been removed.

Repeat scale measurements are outstanding. The earlier results
exclude image decoding, thumbnail preparation and actual rendering.

Remaining work:

- Measure final sorting, row insertion and membership refresh
  independently before making further performance changes.
- Eliminate demonstrated full-inventory GUI stalls.
- Keep incremental counters, bounded viewport work and
  coalesced presentation updates.
- Avoid repeated full-inventory scans where authoritative
  transaction-local observations remain sufficient.
- Investigate measured large mixed-format processing costs.
- Audit remaining redundant processing and dead helpers only
  within the approved creation scope.
- Preserve source identity, inspection, cancellation and review
  guarantees.
- Remove superseded code rather than accumulating competing
  implementations.

Acceptance:

- Responsive initial and subsequent large-inventory admission.
- Correct order, membership and deduplication.
- Measured GUI event-loop responsiveness, not merely fast dispatch.
- Safe cancellation and no late worker updates.
- Native KDE/Dolphin acceptance.
- No unrelated refactoring.

### Creation work sequencing and scope boundaries

The accepted dispatcher, readiness, progress and native
presentation corrections are complete implementation scope.

Remaining development sequence, subject to approval:

1. CREATE-03: reliable bounded PDF composition and assembly
   for practical photographic workloads.
2. CREATE-06: isolate and eliminate demonstrated GUI inventory stalls.
3. CREATE-05: consolidate individually demonstrated compatible
   rendering and preparation work within approved assignments.

CREATE-03E extreme-scale PDF optimization is deferred.

Coordinate overlapping cleanup within those assignments.
Do not implement the same consolidation twice.

I03 remains the general investigation category for performance
issues outside these verified creation paths.

D04 GPS publication and NA11 GPS workflow styling have
been accepted. Neither is outstanding creation work.

Outstanding NA12 through NA14 installed acceptance obligations
remain valid until individually confirmed.

Do not initiate another broad automated qualification campaign
solely to repair historical test infrastructure.

These entries do not authorize a system-wide optimization
campaign, wholesale UI redesign, unrelated development,
commits or pushes.

### Existing video orchestration modernization

Status: Implemented and accepted on natacha.

Completed:

- Shared protected FFmpeg transport and progress.
- Video Slideshow orchestration.
- Frame extraction and automatic thumbnails.
- Video Contact Sheets.
- Audio extraction and removal.
- Animated GIF creation.
- H.264, H.265 and AV1 video conversion/compression.
- Shared reviewed derivative publication.
- Shared video settings, filename editing and review.
- Shared current-item progress and batch reporting.
- Removal of superseded Bash video implementations.

Do not reopen these completed workflows as new migration
assignments. Address demonstrated defects through ordinary
stabilization.

Broader video editing, video metadata writing and hardware
acceleration remain separate deferred functionality.
DJI compatibility work under C07 remains independently active.

### C08: Samsung descriptive SEF compatibility

Backend implementation and real-camera qualification completed
for the supported descriptive SEF representation:

- Resize: accepted.
- Compression: backend-qualified.
- Orthogonal rotation, Flip, Flop and orientation correction:
  all 36 real-camera cases passed.
- Custom-angle rotation: positive and negative fractional
  rotation qualified.
- JPEG Crop: six reviewed derivatives independently verified.
- Exact descriptive SEF trailer retention verified.
- All 21 disposable camera source resources remained unchanged.

Remaining obligations:

- Installed KDE/Dolphin acceptance where outstanding.
- Focused synthetic regression coverage.
- Shared JPEG inspection and thumbnail-regeneration consolidation.
- Explicit signed Content Credentials policy qualification.
- Exact GPS rational representation preservation through shared
  metadata infrastructure, separately from accepted numerical
  equivalence.

C09 GoPro/DJI dependent-thumbnail MPF processing remains separate.
Four representative MPF containers have been structurally
inspected; implementation has not begun.

## 12. CLI and Developer Tooling

Status: Approved backlog functionality; implementation pending.

Approved December 8, 2026.

### Purpose

Develop kim_all into a first-class optional command-line
frontend for KIMng users, developers and automation.

The migration of Dolphin operations to direct Python entry
points removes the need for the dispatcher to participate in
ordinary graphical application startup.

Use this separation to expose existing KIMng functionality
through a coherent, discoverable command-line interface.

Do not rebuild the former monolithic Bash implementation.
Bash remains a thin launcher; Python owns processing,
inspection, diagnostics, planning and presentation.

CLI functionality must not impose additional startup work,
imports, subprocesses or inspection on ordinary Dolphin
invocations.

The command names below are proposed interfaces, not
implemented or finalized syntax.

### CLI-01: Execution tracing and performance profiling

Priority: High.

Proposed interface:

    kim_all trace ACTION [arguments...]

Provide opt-in instrumentation of existing application
execution paths.

Record relevant stages independently:

- Dispatcher and interpreter startup.
- Runtime imports and dependency qualification.
- Selection admission.
- First visible window and initial interactive readiness.
- Source inspection and metadata extraction.
- Preview decoding, preparation and presentation.
- Review planning and validation.
- Processing, encoding and publication.
- Cancellation and cleanup.
- External subprocess counts and durations.
- Cache hits, misses and repeated source inspection.

Distinguish elapsed time, overlapping worker activity and
exclusive processing time. Do not sum overlapping stages
and misrepresent them as total elapsed time.

Reuse shared process management, workers, inspection,
preview, scheduling and publication infrastructure.

Tracing must be disabled by default and impose negligible
overhead when inactive.

Support readable terminal reports and structured output.
Consider optional Chrome Trace Event or compatible
Perfetto exports for detailed development investigations.

Acceptance:

- Trace actual operations rather than simulated timings.
- Identify the execution boundary responsible for a delay.
- Preserve application behavior and cancellation.
- Avoid leaking sensitive metadata or unnecessary paths.
- Support representative selections of 10,000 or more
  images where operation constraints permit.
- Do not introduce per-file tracing overhead that
  substantially distorts large-batch measurements.

### CLI-02: Protected image and media inspection

Priority: High.

Proposed interface:

    kim_all inspect -- FILE [FILE...]

Expose existing protected source inspection independently
of graphical application workflows.

Report supported information including:

- Detected content format and filename extension.
- Dimensions, orientation, bit depth and color information.
- Embedded metadata and available sidecar representations.
- Specialized HDR gain maps and auxiliary images.
- Motion Photo and Apple Live Photo associations.
- MPF, SEF and other recognized container structures.
- Video streams and relevant audio information.
- Source identity and inspection limitations.
- Operation-specific eligibility and preservation warnings.

Distinguish absent information from unsupported or
unqualified representations.

Reuse authoritative inspection and preservation services.
Do not create a competing format detector, metadata reader
or eligibility engine.

Inspection must preserve original content, size, SHA-256,
atime, mtime and ctime.

Support mixed selections, readable reports and JSON.
Avoid exposing precise GPS coordinates by default.

### CLI-03: Runtime capability discovery

Priority: High.

Proposed interfaces:

    kim_all capabilities
    kim_all capabilities --format jpeg
    kim_all capabilities --format avif
    kim_all capabilities --video
    kim_all capabilities --preservation

Expose authoritative installed runtime capabilities.

Include:

- Available image decoders and encoders.
- Supported input and output formats.
- Available video codecs and containers.
- Required and optional dependencies.
- Specialized native processing backends.
- Lossless transformation availability.
- Qualified HDR and auxiliary-content preservation.
- Unsupported or intentionally blocked representations.
- Features affected by unavailable dependencies.

Reuse Settings, installation diagnostics and existing
backend capability checks.

Do not equate an available encoder with qualified KIMng
processing or preservation support.

Avoid launching expensive capability probes repeatedly
when authoritative results can be safely reused.

### CLI-04: Read-only processing plans

Priority: High.

Proposed interface:

    kim_all plan ACTION [settings...] -- FILE [FILE...]

Expose operation-specific planning without processing
or publishing derivative files.

Use the same authoritative planners consumed by graphical
Review Changes workflows.

Report:

- Source eligibility and blocked items.
- Resolved settings and their provenance.
- Planned operations and output dimensions.
- Exact destination filenames and directories.
- Intra-batch and existing destination collisions.
- Preservation requirements and warnings.
- Resource constraints and estimates when supported.

Distinguish estimates from verified information.

Initial scope is derivative operations with established
review and planning contracts.

Do not expose metadata-writing or original-overwrite
functionality through this feature.

Do not create output files, mutate originals, silently
rename targets or bypass mandatory review requirements
for graphical workflows.

Planning must not create a separate execution policy.
Any future execution of serialized plans requires separate
approval and source identity revalidation.

### CLI-05: Version and installed build identification

Priority: Normal.

Proposed interface:

    kim_all --version

Report the installed KIMng version, source revision,
installed build fingerprint and relevant runtime identity.

Reuse the installed build manifest and shared diagnostic
infrastructure.

Distinguish installed source revision from a dirty working
tree or a manifest containing additional local changes.

Do not identify a modified installed build as an exact
clean Git revision without supporting evidence.

Version reporting must not require Qt, image-processing
dependencies or full installation integrity scans.

### CLI-06: Discoverable action inventory

Priority: Normal.

Proposed interface:

    kim_all actions

Report available public operations, descriptions,
entry points and supported invocation contracts.

Establish an authoritative operation registry only where
existing routing and documentation structures can be
consolidated without duplication.

Do not create another independent list of commands that
must be manually synchronized with dispatcher routing,
Dolphin service menus and documentation.

Retain existing public CLI operations unless explicitly
retired through an approved development assignment.

### CLI-07: Operation explanation and architecture discovery

Priority: Normal.

Proposed interface:

    kim_all explain ACTION

Describe the selected operation for users and developers.

Include its purpose, supported settings, input eligibility,
dependency requirements, preservation constraints,
review requirements and implementation ownership.

Where useful, identify:

- Native application entry point.
- Shared workflow and planning modules.
- Preview and inspection services.
- Processing backend.
- Publication and validation ownership.
- Relevant installed documentation.

Derive information from authoritative operation metadata
and existing documentation wherever possible.

Do not maintain a separate manually synchronized
architecture database.

### CLI-08: Installation doctor integration

Priority: Normal.

Proposed interface:

    kim_all doctor

Expose existing installation diagnostics directly from
the installed command-line frontend.

Reuse the established installer doctor and shared
diagnostic reporting infrastructure.

Include dependency status, runtime integrity, installed
build identification, service menu ownership and
duplicate-installation detection where supported.

The installed doctor interface must work without access
to the original source checkout.

Do not introduce automatic repairs, package installation,
configuration changes or privileged actions.

### CLI-09: Effective configuration reporting

Priority: Normal.

Proposed interfaces:

    kim_all config
    kim_all config show
    kim_all config explain KEY

Expose validated effective settings and their provenance.

Distinguish:

- Built-in defaults.
- Persisted configuration.
- Environment overrides.
- Explicit invocation settings where applicable.
- Invalid values and validation failures.

Reuse existing settings resolution, schema validation,
configuration reporting and environment override handling.

Initial scope is read-only. Configuration mutation,
reset and restoration through the CLI require separate
approval.

Do not disclose credentials or other sensitive
configuration values in default reports.

### CLI-10: Structured JSON output

Priority: Cross-cutting.

Proposed interfaces:

    kim_all --json actions
    kim_all --json capabilities
    kim_all --json inspect -- FILE
    kim_all --json plan ACTION [arguments...]

Provide machine-readable output across compatible
command-line reporting operations.

Design the structured reporting contract during initial
implementation rather than retrofitting unrelated
output formats afterward.

Requirements:

- Versioned schemas and documented field meanings.
- Stable action and status identifiers.
- Deterministic ordering where appropriate.
- Clear distinction between unavailable, unsupported,
  blocked and failed results.
- Structured warnings and diagnostic information.
- Documented exit statuses.
- JSON-only standard output in structured mode.
- Human-readable diagnostics separated from JSON output.
- Bounded memory use for large selections.
- Unicode-safe filenames and values.
- Privacy-conscious default reporting.

Structured output does not authorize a new processing,
inspection or configuration engine.

### CLI development sequencing

Complete currently approved stabilization and
infrastructure work before beginning this program.

Recommended implementation order:

1. Shared CLI reporting and structured-output contracts.
2. CLI-01 execution tracing.
3. CLI-02 protected inspection.
4. CLI-03 runtime capability discovery.
5. CLI-04 read-only processing plans.
6. CLI-05 through CLI-09, grouped where common
   infrastructure genuinely permits consolidation.

CLI-10 applies throughout development.

Read and reconcile current implementation before each
assignment. Existing compatible infrastructure must be
reused; superseded code must be removed rather than
retained as a competing implementation.

This backlog group authorizes recording the proposed
features, not immediate implementation, overlapping
development, commits or pushes.

## 13. Python Architecture and Runtime Consolidation

These assignments record the December 9 INFRA-03 audit and
subsequent targeted measurements.

The identifiers below apply to this architecture program, not
the historical architecture-quality inventory.

### ARCH-01: Bounded Crop preflight scheduling

Status: Implemented, qualified and accepted December 9, 2026.

CropPreflight reuses kim_process.ordered_inspections with the
existing three-worker limit. The superseded eager submission
loop and local executor management have been removed.

Preserves ordered results, source-specific recipe indices,
review numbering, collision detection, protected inspection
context, cancellation and exact approved output behavior.

The focused admission regression measured 64 outstanding
submissions before the change and three afterward.

The representative 10,000-task synthetic Crop preflight
measurement reduced peak traced Python allocations from
22.665 MiB to 5.958 MiB (73.7 percent), with scheduling
time increasing from 359.07 ms to 530.14 ms.

This is a resource-bound improvement, not an established
Crop rendering speedup. Retained review records remain
proportional to the selection size.

Three focused scheduling tests and five Crop publication
safety tests passed. Seven existing Crop UI correction test
failures reproduced against the unchanged baseline and
remain outside this assignment.

Native Dolphin acceptance completed on natacha.
Do not reopen as pending work.

### ARCH-02: Parallel Extension Check inspection

Status: Implemented, qualified and accepted December 9, 2026.

Reuses the existing ordered inspection scheduler with a
CPU-aware maximum of six workers.

Measured workload: 120 images, 10.327 seconds serial versus
1.997 seconds with parallel dialog construction and admission.

Equivalent inspection results, ordering, mismatch classification,
protected source preservation and cancellation qualified.

Native acceptance completed. Do not reopen as pending work.

### ARCH-03: Shared Crop execution and progress

Priority: High. Pending.

Compare CropExecution and CropProgress with RecipeWorker and
kim_job progress, cancellation and completion infrastructure.

Preserve exact reviewed outputs, metadata fallback, stop-on-error
behavior and operation-specific eligibility.

Consolidate compatible execution and presentation lifecycle
without importing unnecessary Recipe Runner UI.

Remove superseded implementations after successful qualification.

### ARCH-04: Asynchronous Rotate and Flip/Flop previews

Priority: High. Pending.

Current timer callbacks perform synchronous thumbnail decoding
and dimension inspection on the GUI thread.

Investigate GUI stalls, retained per-image previews, duplicate
inspection, cancellation and preview invalidation.

Reuse existing bounded Resize and Compression thumbnail
infrastructure where compatible.

Preserve qualified camera representations, orientation,
transformation settings and exact reviewed output plans.

Require responsive large-selection operation and native acceptance.

### ARCH-05: Startup imports and dependency reduction

Priority: High. Pending.

Fresh-interpreter import measurements identified the following
initial investigation targets:

- ARCH-05A: Location UI importing Settings, cumulative 66.843 ms.
- ARCH-05B: Metadata Editor importing Metadata Browser, 44.876 ms.
- ARCH-05C: Icon Core importing Recipe Image, 42.451 ms.
- ARCH-05D: Preview importing Image Encoding, 24.151 ms.

Cumulative import timings are not guaranteed recoverable savings.

Trace actual imported symbols, dependency ownership and deferred
first-use costs.

Reuse headless preferences and processing utilities where
appropriate. Measure startup and first interactive readiness
separately.

Do not introduce arbitrary deferred imports to conceal coupling.

### ARCH-06: Batched Extension Check inventory admission

Status: Implemented, qualified and accepted December 9, 2026.

A bounded result queue, incremental model-backed inventory and
Qt sorting/filtering proxy replace individual table-widget
row delivery.

Live progress, status filtering, search, contextual help,
readable columns and retained review navigation accepted.

The synthetic 10,000-record admission workload was qualified.
Native acceptance used 3,108 selected files.

Do not reopen as pending work.

### ARCH-07: Preview infrastructure responsibility separation

Priority: Medium-high. Investigation.

The structural audit recorded kim_preview.py at 5,801 lines,
with 42 importing modules and a 2,603-line qt_classes function.

Investigate ownership of source observations, headless plans,
publication validation, Qt presentation and preview scheduling.

Reuse kim_process, kim_destination, kim_image_encoding,
kim_image_cache and kim_review_ui where appropriate.

Do not split modules solely because of their length.

### ARCH-08: Shared review lifecycle consolidation

Priority: Medium-high. Investigation.

Compare Resize, Compression, Creation, Video, Frame and Crop
review lifecycles.

Consolidate compatible destination changes, scheduling,
inventory presentation, eligibility, approval and cancellation
behavior.

Preserve specialized settings, preview requirements and
mandatory exact-plan publication safety.

Do not create a universal review dialog.

### ARCH-09: Settings responsibility separation

Priority: Medium. Investigation.

Investigate the natural boundaries of the Settings dialog,
including backup and restoration, diagnostics, individual pages,
navigation, search and persistence coordination.

Inventory existing extracted modules before proposing changes.

Preserve accepted validation, keyboard accessibility,
configuration recovery and persistence behavior.

Module length alone does not justify a redesign.

### ARCH-10: Shared application startup diagnostics

Priority: Medium. Investigation.

Compare remaining Convert, Resize, Transform and Compression
startup helpers against kim_diagnostics.

Consolidate compatible dependency checks, translation setup,
error presentation and native application startup handling.

Retain exit statuses and cancellation distinctions.

Do not load Qt merely to diagnose unavailable Qt components.
Do not run full installation diagnostics during ordinary startup.

Qualify other exact duplicate helpers before consolidating them.

### ARCH-11: Verified obsolete implementation removal

Priority: Investigation.

Static reference analysis identified candidates in HDR JPEG,
Samsung SEF and Live Photo preservation code.

Reconcile with the active camera development campaign and
actual dynamic and static callers.

Remove only verified obsolete implementations and superseded
adapters.

Do not remove camera functions solely because a structural
audit found no references.

### ARCH-12: Foundational dependency boundaries

Priority: Medium-high. Investigation.

Investigate dependency direction between entry points, GUI
workflows, headless planning and processing, and shared
process, identity, settings and publication services.

No unconditional top-level internal import cycles were found
during INFRA-03.

Do not eliminate legitimate deferred dependencies merely to
simplify a static graph.

Coordinate with ARCH-05, ARCH-07 and ARCH-08.

### ARCH-13: Consistent logical directory alias preservation

Priority: High. Investigation.

Extension Check exposed a repeated failure to enable existing
logical-path preservation in shared planning and destination
controls.

Audit create-only workflows for consistent use of logical
source and target paths, physical collision keys, directory
identity snapshots and exact approved publication.

Reuse the existing shared infrastructure.

Qualify source and destination alias retargeting, collisions
through equivalent aliases and preservation of the directory
spelling selected by the user.

Do not broaden support for final-component source symlinks
or change global path policy without qualification.

### Architecture program sequencing

ARCH-01, ARCH-02 and ARCH-06 are accepted.

Recommended remaining investigation: measured ARCH-05
dependency investigations, subject to current assignment
scope and approval.

ARCH-03 and ARCH-04 require separate qualification and native
acceptance. Broader architecture work remains investigation-led.

A viewport-bounded thumbnail scheduler is not a performance
defect merely because it removes entries from the front of a
small pending list.

The CLI program remains separate. CLI-01 tracing should provide
permanent instrumentation for subsequent performance work.

### INFRA-02-QA: Acceptance toolkit reconciliation

Status: Implemented and focused-regression-qualified.

All 94 menu actions retain their acceptance identities and
operation semantics across the 44 migrated launcher contracts.

The acceptance toolkit reuses the shared 21-module launcher
authorization inventory and validates installed direct-launcher
hashes.

Native acceptance obligations for unrelated workflows and
camera preservation remain independent.

Backlog entries do not authorize unrelated implementation,
commits or pushes.

### UI-CONSISTENCY: Settings and Review Changes layout refinement

Status: Approved for implementation after the current checkpoint.

Observed during native Resize and Compression testing on December 9, 2026.

Scope:

- Reduce excessive vertical whitespace in Settings and Review Changes.
- Allocate additional window height to image inventories and comparison
  previews instead of distributing it into empty layout gaps.
- Use compact, consistent thumbnail sizes and inventory row heights.
- Improve adaptive filename column allocation while retaining readable
  dimension and status columns.
- Standardize the inventory column heading as Status, not State.
- Display No output in the planned filename column for blocked images;
  use a dash in the planned dimensions column.
- Use natural singular/plural wording in preservation disclosures.
- Present consequential preservation warnings using a distinct,
  appropriately sized native Breeze warning indicator.
- Standardize the primary review action as Apply Changes.
- Remove obsolete disabled overwrite controls consistently across
  create-only workflows, without enabling original replacement.
- Group Details by status and identical reason, retaining individual
  filenames and exact output paths.
- Keep Details closed by default.
- Ensure destination replanning preserves grouped details, warnings,
  eligibility counts and publication authority.

Engineering requirements:

- Inspect shared layout helpers and equivalent working dialogs first.
- Consolidate compatible consumers instead of adding per-dialog fixes.
- Preserve saved window geometry and column preferences.
- Keep source qualification and thumbnail processing asynchronous.
- Preserve mandatory review, source identity and publication safeguards.
- Review cancellation must return to configuration without losing
  settings, selection or destination.
- Cancelling configuration must terminate the action without publication.
- Do not reopen accepted preservation backend behavior unnecessarily.

Acceptance:

- Test Resize and Compression at normal and maximized window sizes.
- Enlarging a dialog increases useful inventory or preview space.
- Mixed Ready, Skipped and Blocked selections remain accurately reported.
- Identical details are grouped rather than repeated for every image.
- Repeated Back and Cancel navigation preserves configuration.
- Verify equivalent consumers of any modified shared layout helpers.
- Complete native Dolphin acceptance before marking this item accepted.

### Architecture investigation reconciliation: December 9, 2026

Committed-source investigation baseline:
d8a68148f1b1f7b72decd143f11159682e597883.

ARCH-01, ARCH-02 and ARCH-06 remain implemented, qualified
and accepted. Do not reopen these assignments.

#### ARCH-05A and ARCH-09: Configuration ownership

A focused Codex investigation stopped without editing.

Both kim_location_ui and kim_location_map import
kim_settings_dialog for configuration reading and persistence.

The existing kim_settings_file module provides literal settings
reading and selected preference resolution, but does not own
the complete defaults, validation, schema, unknown-key retention,
atomic persistence and Qt file-lock contracts.

A simple import substitution cannot preserve the existing
configuration authority.

Seven fresh-interpreter runs established:

- Median Location process time: 284.748 ms.
- Median Location import time: 229.617 ms.
- kim_settings_dialog imported in all seven runs.

These measurements do not establish native window startup time
or recoverable savings.

No implementation, after measurement or qualification occurred.

Coordinate ARCH-05A with ARCH-09 and the configuration portion
of ARCH-12.

Separate configuration policy and persistence from graphical
Settings presentation while reusing existing authoritative
configuration infrastructure.

Do not introduce competing defaults, validators, parsers,
preference resolvers or persistence engines.

#### ARCH-05B: Metadata presentation ownership

Metadata Editor imports substantial shared functionality from
Metadata Browser, including inspection and preview workers,
inspection caches, tag models, filtering, source identity
helpers, overview presentation, delegates and details dialogs.

The dependency cannot be eliminated by relocating a single
utility or deferring an import.

Investigate shared metadata inspection and presentation ownership
consumed by both applications.

Preserve duplicate tags, metadata group provenance, structured
values, language alternatives, sidecars, protected inspection,
draft changes and the Editor's read-only planning boundary.

Do not import one complete application merely to provide
foundational shared widgets and workers.

#### ARCH-05C: Icon and Recipe dependency ownership

Icon Generator imports the following from kim_recipe_image:

- inspect_open_path.
- inspect_image_fields.
- srgb_profile.
- run.
- magick_input.

It also imports component, directory_binding and
directory_identity from kim_recipe_core.

These dependencies provide protected inspection, source
normalization, format selection, color handling, diagnostics,
filename safety and publication directory identity.

inspect_image_fields already delegates image decoding to
kim_image_encoding.inspect_image_descriptor.

inspect_open_path also performs Recipe-specific metadata
projection and still-image eligibility decisions.

Do not migrate these operation policies wholesale into
generic image inspection services.

Investigate coordinated consolidation of protected source
normalization, inspection, color-profile resolution,
input-format selection and directory identity ownership.

Retain operation-specific eligibility in its appropriate
consumer.

Coordinate with ARCH-07 and ARCH-12.

#### ARCH-05D: Preview and Image Encoding dependency

kim_preview imports seven Image Encoding interfaces at
module scope, including format registry, format classification,
output coder resolution, conversion capability checks and
protected inspection.

These are legitimate dependencies for several planning
operations.

The concern is unnecessary dependency reachability for
consumers of unrelated Preview functionality.

Coordinate with ARCH-07 and ARCH-12 rather than relying on
indiscriminate deferred imports.

#### ARCH-03A: Common approved Recipe execution worker

Approved investigation subdivision of ARCH-03.

CropExecution and RecipeWorker independently establish
approved-plan checks, protected inspection context,
cancellation, progress signals, execution result collection
and exception handling around the same Recipe execution engine.

Investigate extraction or reuse of a common execution worker
without importing the complete Recipe Runner application
into standalone Crop.

Preserve operation policies explicitly:

- Crop metadata fallback.
- Crop stop-on-error behavior.
- Recipe overlay metadata policy.
- Automatic Watermark metadata fallback.
- Logo inspection context.
- Existing parameter and recipe snapshot behavior.
- Approved-plan authority.
- Exact source and destination identity.
- Cancellation and owned worker cleanup.

Remove the superseded execution loop only after equivalent
operation behavior is established.

Do not redesign Recipe or Crop presentation under ARCH-03A.

#### ARCH-03B: Shared Crop progress lifecycle

Approved investigation subdivision of ARCH-03.

After ARCH-03A qualification, compare CropProgress with:

- kim_job.create_job_progress_dialog.
- kim_job.BatchProgressController.
- kim_job.run_progress_worker.
- kim_job.present_batch_completion.

Reuse compatible shared progress and completion services.

Preserve meaningful stage reporting, result accounting,
stop-on-error semantics, cancellation and worker termination.

Remove the independent progress implementation after
successful migration and native acceptance.

#### ARCH-04: Current source confirmation

RotateBatchDialog.load_next and FlipBatchDialog.load_next
still use independent pending inventories and GUI-thread
callbacks for image thumbnail and dimension inspection.

The issue remains valid.

Preserve transformation policies and qualified camera
representations while migrating compatible preview work
to existing bounded asynchronous infrastructure.

Measure responsiveness, retained preview memory and
inspection reuse. Native acceptance remains mandatory.

#### ARCH-10: Startup diagnostics confirmation

Convert, Resize and Transform contain duplicate display
detection and error presentation helpers.

Convert and Transform contain identical external dependency
checks. Resize uses the same structure with a different
dependency inventory.

Compare these helpers against kim_diagnostics.

Preserve the distinction between errors reported before
Qt initialization and errors reported within a running
native application.

Do not replace parented native error presentation with
external dialogs indiscriminately.

Do not run full installation diagnostics during startup.

#### Revised implementation sequence

Recommended next contained implementation:

1. ARCH-03A common approved Recipe execution worker.
2. ARCH-03B shared Crop progress lifecycle.
3. ARCH-10 shared startup diagnostics.
4. ARCH-04 asynchronous transformation previews.
5. ARCH-13 logical directory alias consistency.
6. INFRA-04 remaining dispatcher cleanup.
7. CLI-01 execution tracing.

Larger ownership programs:

- ARCH-05A with ARCH-09 and configuration dependency boundaries.
- ARCH-05B shared metadata presentation.
- ARCH-05C shared image inspection and filesystem safety.
- ARCH-05D with ARCH-07 and preview dependency boundaries.
- ARCH-08 remaining review lifecycle consolidation.

ARCH-11 and ARCH-12 remain evidence-led cross-cutting
investigations.

The UI-CONSISTENCY assignment remains separate.

These findings refine the investigation boundaries.
They do not independently authorize implementation,
new modules, commits, pushes or unrelated refactoring.

The complete current local working tree remains authoritative.
Reconcile committed and uncommitted work before each assignment.

## 14. Python architecture investigation reconciliation

Investigation completed December 9, 2026, against revision
`cc878ee`. ARCH-01 was subsequently implemented and accepted
at revision `d8a6814`.

The AG-01 through AG-10 investigation provides supporting
evidence for existing backlog assignments and the additional
bounded candidates below. Investigation completion does not
constitute implementation or native acceptance.

Full investigation reports, benchmark scripts and evidence
are retained outside the production repository.

### Confirmed investigation baseline

- 104 production Python modules; 134,525 physical lines.
- 111,058 Python source lines excluding comments and blanks.
- 40 QThread subclasses.
- 27 of 42 kim_preview consumers import foundational helpers
  rather than preview or operation-planning functionality.
- 445 production lines identified as obsolete adapter
  candidates, subject to installer and test reconciliation.

Projected improvements and estimated line reductions are
not accepted performance results.

### PY-PATH-01: Correct logical path control-character validation

Priority: High. Approved implementation assignment.

Investigate and correct newline and carriage-return validation
in kim_preview.logical_absolute and
kim_destination.validate_shared_directory.

Distinguish actual control characters from legitimate literal
backslash sequences in filenames.

Reuse compatible existing validation primitives without changing
logical alias presentation, physical directory identity,
source qualification or publication safety.

Qualify both functions and their affected consumers.

Do not combine this correction with allocator optimization
or ARCH-13 logical directory alias work.

### I03: Destination allocation scalability qualification

Supplemental investigation evidence from AG-04.

The synthetic allocator benchmark measured:

- 100 colliding filenames: 65.25 ms.
- 1,000 colliding filenames: 5,634.68 ms.
- 2,000 colliding filenames: 22,350.05 ms.
- 10,000 unique filenames: 3,227.31 ms.

The reported cause is repeated numbering searches and repeated
physical directory identity resolution during collision probes.

After PY-PATH-01 acceptance, qualify a bounded-complexity
shared allocator improvement.

Preserve exact numbering, collision policies, existing files,
broken symlinks, physical aliases, mixed filename families,
plan ownership and late-collision protection.

Do not skip candidates based on stale filesystem observations.

Repeat the baseline benchmark against the implementation.
The projected 150-fold improvement is not an accepted result.

### PY-CACHE-01: Resize inspection and geometry cache redundancy

Priority: High. Investigation-qualified candidate.

AG-03 and AG-04 identified per-image JSON serialization in
cached_frame_inspection and cached_image_geometry.

Establish workspace and cross-process cache ownership before
removing disk persistence. Reuse authoritative in-memory
observations where compatible.

Explain the reported 2,000 cache files in the 5,000-item
benchmark before claiming eliminated filesystem operations.

Preserve identity invalidation, cancellation and exact plans.

Coordinate with ARCH-07.

### PY-CAP-01: Shared ImageMagick capability discovery

Priority: High. Investigation-qualified candidate.

AG-06 identified six format-probe call sites.

Inventory existing capability registries and their lifetimes.
Reuse a single authoritative capability observation where
compatible, without retaining stale backend capabilities.

Coordinate with CLI-03 and ARCH-05.

### PY-CAP-02: Shared FFmpeg encoder discovery

Priority: Normal. Investigation-qualified candidate.

AG-06 identified two encoder-probe call sites.
Consolidate compatible capability discovery after verifying
backend identity, encoder requirements and cache invalidation.

### PY-SORT-01: Natural filename sorting dependency

Priority: Normal. Investigation-qualified candidate.

Evaluate replacing the external GNU version-sort invocation
in kim_composition with an existing compatible Python helper.

Preserve exact composition order and filename sorting behavior.
Do not substitute an approximately equivalent numeric sort.

### PY-INSPECT-01: JPEG orientation observation reuse

Priority: High. Investigation-qualified candidate.

AG-06 measured 88.54 ms per ExifTool orientation invocation.

Inventory existing protected JPEG/TIFF/EXIF observations before
designing a fast path. Avoid introducing a competing parser.

Preserve orientation presence semantics, all eight orientation
values, byte orders, malformed metadata handling, camera
representations and protected source identity.

Coordinate with the specialized camera investigation before
authorizing implementation.

### PY-INSPECT-02: Convert metadata inspection efficiency

Priority: High. Investigation-qualified candidate.

AG-06 measured one ExifTool invocation per image during
Convert planning on synthetic PNG and JPEG selections.

Determine whether existing protected container observations
can authoritatively establish that metadata inspection is
unnecessary for particular files.

Uncertain, malformed or unsupported representations must
retain the existing inspection path.

Never weaken metadata-loss warnings or preservation decisions.

### PY-WORKER-01: Shared inspection and callable workers

Priority: Normal. Investigation-qualified candidate.

Compare ConversionInspectionPool and compatible QThread
wrappers with existing kim_process and kim_job infrastructure.

Preserve specialized result contracts, bounded admission,
context propagation, progress, cancellation and worker teardown.

Do not introduce a generic abstraction solely to reduce
line counts.

### PY-SAFETY-01: Protected inspection primitive adoption

Priority: Normal. Investigation-qualified candidate.

AG-02 identified a separate protected snapshot implementation
in kim_metadata_execution_plan and direct subprocess ownership
in kim_jpeg_lossless.

Qualify these independently against the existing shared
protected inspection and process services.

Metadata writing remains deferred. Camera changes require
coordination with the camera-preservation investigation.

### PY-VIDEO-01: Shared video launcher bootstrap

Priority: Normal. Investigation-qualified candidate.

AG-09 identified repeated video launcher argument handling,
application initialization and error presentation.

Coordinate with ARCH-10. Preserve every active launcher
contract, exit status and operation-specific validation.

### Existing assignment reconciliation

- ARCH-01: Accepted. Do not reopen.
- ARCH-02 and ARCH-06: Accepted. Do not reopen.
- ARCH-03: AG-07 supports shared Crop execution and progress.
  Preserve the accepted ARCH-01 preflight scheduler.
- ARCH-04: AG-07 supports cached asynchronous Rotate/Flip/Flop
  preview decoding with stale-result rejection.
- ARCH-05 and ARCH-10: Existing startup investigation ownership
  remains separate.
- ARCH-07: AG-03 identifies foundational-only consumers and
  dependency inversion through kim_preview. Consolidate into
  compatible existing foundational modules where possible.
- ARCH-08: AG-05 supports composable review infrastructure.
  Coordinate directly with UI-CONSISTENCY.
- ARCH-09: AG-08 identifies eight headless settings helpers.
  Coordinate with ARCH-05A before implementation.
- ARCH-11: AG-09 identifies three obsolete adapter candidates
  totaling 445 lines. Reconcile installer inventories,
  dynamic dispatch, documentation and historical tests before
  removal. Coordinate with the camera-specific investigation.
- ARCH-12: AG-08 identifies SVG, video and Settings dependency
  direction candidates. Qualify actual runtime implications.
- ARCH-13: Remains independent of PY-PATH-01.
- CREATE-05: AG-02 and AG-03 support shared image-cache adoption
  after confirming compatible preview identities and lifetimes.
- CREATE-06: AG-04 measured approximately 929 ms admission
  completion stalls, 2,434 ms sorting and 2,790 ms refresh
  operations at 10,000 items. Reuse the accepted ARCH-06
  model-backed pattern where compatible.
- UI-CONSISTENCY: Consolidate compatible review presentation,
  details, filtering, classification and destination lifecycle
  with ARCH-08. Do not introduce a universal review dialog.

### Additional Resize responsiveness investigation

AG-04 measured approximately 1,005 ms first-window latency
for Resize at 5,000 items, compared with 261 ms for Convert.

Investigate synchronous inventory construction separately
from decoding and execution. Reuse accepted model-backed or
batched admission infrastructure.

### Implementation and acceptance boundaries

Assignments are independently implemented, integrated,
qualified and accepted. Avoid simultaneous edits to shared
responsibilities.

Do not introduce competing schedulers, caches, validators
or publication infrastructure.

Do not weaken source protection, exact approved output
behavior, collision safety, metadata preservation or
mandatory Review Changes.

Do not split modules merely to reduce individual file sizes.

Metadata writing, overwrite-originals, GPU integration and
PDF-specific optimization remain outside this program.

Native development acceptance is performed on natacha only.

Investigation reports do not authorize unrelated changes.

#### ARCH-03A implementation qualification

Status: Implemented and focused-regression-qualified,
with documented pre-existing test failures.

Crop, Recipe Runner and Web Export share the approved
execution worker in kim_recipe_execution.py.

The superseded CropExecution loop was removed.
Recipe-specific and Crop-specific execution policies remain
explicit.

Existing test consumers were migrated without changing
their safety assertions.

The headless Recipe engine and accepted bounded Crop
preflight remain unchanged.

ARCH-03B progress lifecycle consolidation remains pending.

Automated qualification:

- Seven focused shared-worker tests passed.
- Six existing GUI publication-safety tests passed.
- Five existing headless publication-safety tests passed.
- 1 migrated Crop UI tests passed.
- 4 existing test failures were reproduced against
  unchanged source with matching assertion failure signatures.

Known existing failures:

- test_recipe_publication_safety.RecipePublicationGui.test_runner_blocks_all_duplicate_rows_before_apply
- test_recipe_ui_corrections.RealReviewUsabilityTests.test_crop_output_label_shows_complete_filename_and_executes_approved_name
- test_recipe_ui_corrections.RealReviewUsabilityTests.test_crop_review_accepts_new_shared_web_directory
- test_recipe_ui_corrections.RealReviewUsabilityTests.test_crop_preserves_directory_alias_destination

Existing failing assertions were not weakened or rewritten.
The duplicate-output test is a separate preflight-policy
discrepancy, outside shared execution worker consolidation.

Native ARCH-03A acceptance completed on natacha, December 9, 2026.

### Crop stabilization: Group 1 and ARCH-03B

ARCH-03A native acceptance completed on natacha on
December 9, 2026. Crop, Recipe Runner, Web Export and
cancellation were accepted before this assignment.

The previously proposed ARCH-03B implementation had not
been applied. Its progress lifecycle migration was combined
with Crop Group 1.

CROP-01, CROP-02 and CROP-06:

- Complete reviewed inventory retained.
- Eligible subset approved using original selection indices.
- Exact reviewed output names and destinations retained.
- Blocked inputs excluded from execution and reported separately.
- Expandable inventory uses available vertical space.
- Identical warnings and reasons grouped by affected images.
- Exact individual output paths remain available.
- Source filenames visible during inspection.

ARCH-03B:

- Independent CropProgress implementation removed.
- Existing shared progress controller and worker termination used.
- Shared completion reporting and preferences adopted.
- Execution-level errors and incomplete batches receive accurate
  completion headings through the shared reporting implementation.

The accepted RecipeWorker, Crop preflight scheduler, camera
qualification, headless Recipe processing engine and concurrent
path-control-character validation remain unchanged.

All 19 combined Crop qualification tests passed, including
real mixed-eligibility publication and original SHA-256,
size, atime, mtime and ctime preservation checks.

Existing shared-worker, progress, review UI, path validation,
Crop publication safety and bounded preflight regression
checks passed.

The new real-publication fixture initially specified the
obsolete Recipe schema 3. It now uses the authoritative
RECIPE_SCHEMA constant. No production change or weakened
test assertion was required to correct this fixture.

Native Group 1 and ARCH-03B acceptance remain outstanding.

Group 2 remains pending: incremental inspection and
original/planned comparison previews.

Group 3 remains pending: camera metadata eligibility and
preservation reconciliation.

Previously recorded legacy Crop UI failures warrant separate
fixture-schema reconciliation. Their existing assertions
remain unchanged.

### Crop stabilization: Integrated review qualification

Group 1 native mixed-selection Crop execution passed.

The integrated review implementation adds bounded
incremental observations, shared identity-validated
destination-only inspection reuse, inventory thumbnails,
selected-image original/planned comparisons and
palette-derived blocked-row italics and shading.

The comparison uses the approved pixel operation
arguments. Preview geometry cannot authorize publication.
Batch-wide output allocation must finish before Apply.

The original inventory expansion test initially failed
after introducing the comparison splitter. Its default
allocation was corrected without weakening the assertion.

Camera qualification result:

Camera correction failed qualification and was removed.

The existing strict RAW processing restriction remains.
IMG_2962.CR3 was identified as Canon EOS 90D but rejected
as unsupported for Recipe image processing.

IMG_2962-colors-001.jpg and IMG_2962-colors.jpg have no
recognized Make or Model fields and were explicitly
included in disposable JPEG qualification.

Outstanding separate defect: the Apple HEIC sample
iphone IMG_1382.HEIC passes Crop planning but failed
output format or dimensions verification with the
manual 80-percent crop fixture. Publication was blocked.
The verification safeguard has not been relaxed.

Focused automated qualification completed.
Native integrated review acceptance remains outstanding.

### Crop stabilization: Native acceptance, December 9, 2026

Integrated Crop review and presentation accepted on natacha.

Accepted behavior includes mixed-selection processing, incremental
inspection, destination-only inspection reuse, stable thumbnail rows,
original/planned comparisons, blocked-row styling, expandable review,
shared execution and progress, and destination selection exclusively
within Review Changes.

Outstanding camera defects remain separate:
- DJI and GoPro JPEG MakerNote diagnostics during metadata inspection
  and restoration.
- Pixel JPEG GainMap trailer diagnostics during metadata restoration.
- Apple HEIC orientation and output dimension discrepancy.

Native Canon EOS 90D JPEG derivative qualification passed.
CR3 remains unsupported for Crop.

Unqualified camera metadata experiments were removed.
Original-image protection and publication verification remain intact.
