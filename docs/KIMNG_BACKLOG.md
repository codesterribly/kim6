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

No further general architecture-cleanup campaign is currently
scheduled.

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
