# KIMng development backlog

Last reconciled: December 7, 2026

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

### F01: Metadata Editor writing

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

Execute the existing batch metadata change plans.

Batch planning and controls already exist, including
Leave unchanged, Fill empty, Replace and Clear.

Remaining work is safe execution, validation, transaction
handling and accurate per-image result accounting.

Depends on F01.

### F03: RAW and XMP sidecar writing

Extend qualified metadata writing to supported RAW resources
and associated XMP sidecars.

Preserve explicit storage and language targeting.
Never silently retarget an assignment or modify unrelated
sidecars.

Qualify source protection, supported representations,
transaction handling and rollback.

Depends on F01.

### F04: Overwrite originals

Restore safe original replacement for image transformation
workflows where overwrite is currently disabled.

This does not mean rebuilding existing original-update
support for Rename, Dates or dedicated metadata actions.

Implement separately approved replacement authorization,
verified staging, source identity checks, transactional
replacement and failure handling.

Recipes remain derivative-only.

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

### F06: GIF canvas controls

Correct inherited clipping when selected images have
different dimensions.

Provide Fit, Fill and Preserve canvas behavior using
existing compatible animation infrastructure.

Preserve existing animated GIF inputs and avoid silently
flattening multiple frames.

Review must disclose intended canvas geometry and any
resizing or cropping.

Validate frame count, timing, loop behavior, canvas
boundaries and complete decoding.

This item also resolves D01. It is one development task,
not two independent projects.

## 2. Confirmed product defects

| ID | Defect | Required correction |
|---|---|---|
| D01 | GIF clipping with heterogeneous dimensions | Resolve through F06. |
| D03 | Graphical Collage CLI review bypass | Route graphical modern and legacy Collage invocations through mandatory Review Changes. |

Preserve already accepted behavior.

Collage shuffle ordering and frozen execution have received
focused qualification. Do not reopen shuffle implementation
unless a new defect is demonstrated.

D03 concerns graphical invocations. It does not authorize
changing the established noninteractive CLI policy.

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

Do not reopen native HEIC transformation, ordinary Samsung
HDR, qualified Pixel HDR or qualified Motion Photo support
as new foundational features.

Unsupported representations remain fail-closed until
individually qualified.

## 5. Shelved and deferred work

| Feature | Disposition |
|---|---|
| GPU worker integration | Shelved |
| CSV metadata import | Deferred |
| Broader video processing | Deferred |
| Video metadata editing | Deferred |
| Remaining video orchestration migration | Deferred |
| Dedicated color-management settings | Shelved |

These items must not be automatically moved into the
active development queue.

Previously declined dedicated storage protection settings,
separate preferred measurement-unit settings and separate
recipe/preset backup functionality are not active proposals.

## 6. Maintenance and release readiness

These are not new feature development.

- Perform installed KDE/Dolphin acceptance.
- Reconcile public documentation and the User Guide.
- Verify public installation and distribution.
- Address legacy test failures only when they expose a
  real runtime defect or obstruct meaningful development.

Existing deferred test maintenance:

- Historical Compression navigation presentation assertions.
- Six verified pre-existing Settings test failures.
- Remaining obsolete Bash-oriented test fixtures.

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

### Metadata and GPS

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

Only actual metadata writing and additional explicitly listed
processing capabilities remain under F01 through F05.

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

Outstanding GIF and Collage defects are explicitly listed
in sections 1 and 2. Do not infer additional feature work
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

1. Resolve GIF canvas handling.
2. Resolve graphical Collage review enforcement.
3. Implement Metadata Editor writing.
4. Extend metadata writing to batch operations and qualified
   RAW/XMP sidecar targets.
5. Restore safe overwrite-originals functionality.
6. Extend Apple Live Photo processing.
7. Address individually approved improvement and compatibility
   candidates.
8. Complete remaining release qualification and documentation.

The existing Metadata/GPS integration and Recipe implementations
are not prerequisite development projects because they already
exist.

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

### BC01: Remove obsolete conversion preview

Status: Pending.

Investigate and remove the obsolete conversion_preview_pair()
implementation in kim_compress_preview.py after verifying
all direct and indirect callers.

Preserve encode_staged_conversion() in kim_image_encoding.py.
The audit incorrectly classified this active encoder as dead.
Its existing JPEG XL and ordinary conversion callers must
remain intact.

Acceptance:

- No remaining references to the removed preview function.
- Active conversion encoding and verification remain intact.
- Focused Convert and Compress qualification.
- Actual net runtime reduction recorded.

Estimated runtime reduction: 159 lines.

### BC02: Consolidate GPS execution into Python

Status: Pending.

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

Status: Pending. Execute after BC02.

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

Status: Pending.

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

Status: Pending. Execute after BC04.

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

Status: Pending. Coordinate with Settings development.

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

### Implementation batches

1. BC01: Obsolete conversion preview removal.
2. BC02 followed by BC03: GPS Python execution and
   obsolete dispatcher/process interface cleanup.
3. BC04 followed by BC05: PDF inspection efficiency and
   shared execution/publication.
4. BC06: Dependency consolidation after coordination
   with Settings development.

Each assignment has a distinct qualification and
acceptance boundary. Do not begin a subsequent
assignment before the preceding assignment is accepted.

The corrected combined estimated runtime reduction is
approximately 720 to 810 lines. Estimates are not
implementation results or mandatory reduction quotas.

Record actual before/after runtime line counts,
functions removed, subprocess measurements where
applicable, qualification results and remaining risks.

Remove accepted items from the active backlog and
record completed scope in the existing completed
implementation sections.

## Remaining creation architecture follow-up

The accepted creation UI is documented in
`KIMNG_UI_DESIGN.md`. Do not treat accepted configuration
and review presentation as outstanding implementation.

Remaining architecture work, independent of UI acceptance:

- Reconcile specialized Animation and Slideshow review
  rendering with the shared renderer contract where useful.
  Preserve accepted playback behavior.
- Investigate large mixed-format batch performance,
  including native HEIC decoding and protected preview
  memory consumption.
- Include creation modules in the repository-wide
  runtime dead-code, duplication and dependency audit.

These are targeted engineering follow-ups. They are not
authorization to reopen accepted creation interfaces.
