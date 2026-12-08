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

Preserve already accepted behavior.

Collage shuffle ordering and frozen execution have received
focused qualification. Do not reopen shuffle implementation
unless a new defect is demonstrated.

D03 graphical Collage review enforcement is implemented and
qualified. Preserve the established noninteractive CLI policy.

### D04: GoPro GPS derivative preservation verification

Status: Confirmed runtime defect; production correction outstanding.

The December 8, 2026 C03 real-fixture qualification admitted the
previously blocked GoPro JPEG and constructed the approved GPS
precision-reduction plan.

Production staging produced the approved coordinates and retained
the opaque MakerNotes digest, decoded image fingerprint and ICC
profile. Publication was refused.

Two independent verification problems were identified:

1. ExifTool regenerated the IFD1 ThumbnailOffset from 3769 to 3716.
   The unrelated-metadata verifier treated that structural offset
   change as a preservation failure.
2. Direct encoded-data verification rejected trailing bytes after
   JPEG EOI. Production publication did not reach this check
   because the earlier metadata verification had already failed.

The original SHA-256, size, atime, mtime, ctime and filesystem
identity remained unchanged. Collision refusal and private staging
cleanup passed. No derivative was published.

Required correction:

- Distinguish regenerated structural offsets from meaningful
  metadata changes without weakening preservation guarantees.
- Identify the exact trailing JPEG content and preserve or reject
  it according to its qualified container semantics.
- Do not simply ignore trailing bytes or suppress validation.
- Reuse the existing GPS and shared metadata execution backend.
- Rerun the real fixture and verify approved coordinates, encoded
  image preservation, opaque MakerNotes, thumbnail content,
  ICC profiles, unrelated metadata and source attributes.
- Preserve late-collision refusal and staging cleanup.

Opaque MakerNotes internal semantics remain unknown. Do not
declare opaque retained content location-free.

The portable regression and 23-test GPS source-integrity suite
passed. This does not establish real-fixture publication success.

Evidence: natacha audit directory
/home/coolian/audits/kimng-C03-20261208 and its progress record.

Production correction requires separate scope approval.

### Native stabilization: December 7, 2026

The previous native correction batch has been implemented
and checkpointed. Subsequent natacha testing confirmed
the principal workflow corrections.

Accepted or functioning in native testing:

- NA01: Full-resolution HEIC previews in GPS workflows.
- NA02: GPS reduction of previously blocked GoPro images.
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

#### NA11: GPS workflow action button colors

Status: Implemented; native confirmation outstanding.

Use the established shared workflow button styling for
Review Changes, Apply Changes and Cancel.

The correction enables workflow_colors in the existing
GPS dialog consumers. No separate icon implementation
was introduced.

Acceptance:

- Enabled Review and Apply actions use the green checkmark.
- Cancel uses the established red X.
- Existing action behavior and Back navigation remain intact.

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

- Confirm NA11 through NA14 in installed KDE/Dolphin.
- Complete real GoPro GPS derivative publication qualification
  after resolving the separately recorded D04 preservation defects.
  The portable MakerNotes regression and ordinary GPS integrity
  checks pass, but the real fixture has not published successfully.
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

Do not reopen native HEIC transformation, ordinary Samsung
HDR, qualified Pixel HDR or qualified Motion Photo support
as new foundational features.

Unsupported representations remain fail-closed until
individually qualified.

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

### BC02: Consolidate GPS execution into Python

Status: Implemented and native GPS workflows functioning. Complete GoPro preservation qualification remains under the stabilization acceptance obligations.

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
- Previously blocked GoPro metadata inspection now succeeds
  and retains the expected opaque MakerNotes digest.
- Modified Python compilation, Bash syntax and diff checks
  passed before the stabilization checkpoint.

The stabilization batch includes new functionality and
documentation as well as consolidation. Do not claim that
the complete checkpoint achieved a net runtime reduction
without measuring the relevant implementation boundaries.

Remaining consolidation maintenance:

#### BC-Q01: Duplicate-source admission test coverage

Restore meaningful coverage of duplicate-source admission
in tests/test_functional_audit.py.

The obsolete selection identity interface was removed.
The replacement test must exercise the active admission
contract rather than merely comparing equivalent identities.

Preserve or strengthen the original behavioral assertion
without restoring an obsolete internal compatibility API.

#### BC-Q02: Test adapter fault-injection precedence

Inspect tests/adapter.py and ensure that the logical identify
format-list handling does not bypass explicitly configured
fault-injection responses.

Complete the migration of affected active test consumers
to magick identify where required.

Do not launch an unrelated historical test-repair campaign.

#### BC-Q03: Documentation reconciliation

Reconcile KIMNG_ARCHITECTURE.md, KIMNG_UI_DESIGN.md and
applicable public documentation with actual consolidated
execution, preview, destination and dependency ownership.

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
| CREATE-03 | Scalable PDF processing | Required |
| CREATE-05 | Preview and image preparation reuse | Partial |
| CREATE-06 | Measured GUI stalls and remaining redundant processing | Partial |





### CREATE-03: Scalable PDF processing

Status: Required.

Verified constraints:

- kim_composition.py:788 enforces a 200-image Album limit.
- kim_album_dialog.py:254 retains the matching UI limit.
- kim_composition.py:1036 invokes montage for Album/Print.
- kim_composition.py:1484-1487 assembles all Contact Sheet
  page files in one ImageMagick invocation.
- kim_composition.py:820-842 performs complete document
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
- Support large inventories, including 10,000 or more
  images where measured resource constraints permit.

Acceptance:

- Demonstrated memory and subprocess bounds.
- Responsive cancellation and staging cleanup.
- Complete document validation without header-only
  substitution.
- Correct publication and no source changes.
- Representative large-document qualification.
- Existing PDF layout behavior retained.

This is not the already implemented PDF Pages/PDF Extract
process-consolidation work under BC04 and BC05.



### CREATE-05: Preview and image preparation reuse

Status: Partially implemented.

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

1. CREATE-06: isolate and eliminate measured GUI inventory stalls.
2. CREATE-03: bounded PDF composition and assembly.
3. CREATE-05: consolidate individually demonstrated compatible
   rendering and preparation work.

Coordinate overlapping cleanup within those assignments.
Do not implement the same consolidation twice.

I03 remains the general investigation category for performance
issues outside these verified creation paths.

The separate D04 GPS publication defect remains outside this
creation scope.

Outstanding NA11 through NA14 installed acceptance obligations
remain valid until individually confirmed.

Do not initiate another broad automated qualification campaign
solely to repair historical test infrastructure.

These entries do not authorize a system-wide optimization
campaign, wholesale UI redesign, unrelated development,
commits or pushes.
