# KIMng architecture

Version 1.2 | December 3, 2026

This is the sole authoritative KIMng architecture, dependency,
processing, safety, performance and engineering standard.

Companion document: [KIMng UI Design](KIMNG_UI_DESIGN.md).

MUST denotes a mandatory requirement. SHOULD denotes a preferred
approach with justified exceptions. MAY denotes permitted behavior.

Implementation history belongs in Git and development records.
Practical developer instructions belong in DEVELOPMENT.md.
Do not create competing design specifications.

## A01: Source of truth and scope

- A01-001 MUST treat natacha, /home/coolian/tmp/kim6, including
  uncommitted work, as the authoritative working tree.
  Repository: https://github.com/codesterribly/kim6
  Branch: recovery/kim-all.
  Homebase is the installed KDE/Dolphin acceptance host.
- A01-002 MUST inspect branch, status, checkpoint and overlapping
  changes before editing. Preserve uncommitted work and back
  up before risky operations. No casual reset, clean, pull,
  merge, rebase or branch change.
- A01-003 MUST work within the approved feature or defect scope.
  No unauthorized commits, pushes, issues, pull requests or
  private design publication. Stage only intended changes.
- A01-004 MUST distinguish proposed, implemented, automatically
  qualified, homebase-tested and explicitly accepted work.
- A01-005 MUST use Git history for historical design versions,
  not retained competing specifications or compatibility stubs.

## Architectural decisions

| ID | Direction |
|---|---|
| D01 | Incremental migration with clear rollback boundaries |
| D02 | Composable shared components, not a universal monolith |
| D03 | Common workflows with preset defaults |
| D04 | Shared Review Changes with specialized plan models |
| D05 | Shared preview orchestration with specialized renderers |
| D06 | Neutral shared SVG qualification and rendering boundary |
| D07 | Recipes reuse ordinary processing services |
| D08 | Incremental extraction of dispatcher responsibilities |
| D09 | Shared safety primitives and specialized publishers |
| D10 | Consolidate dependency definitions where justified |
| D11 | Focused active-development checks; defer unrelated test reconciliation |
| D12 | Require caller and installation evidence before removing code |
| D13 | Separate logical paths from physical filesystem identity |
| D14 | Native, environment-adaptive UI presentation |
| D15 | Stable presentation during asynchronous inspection |
| D16 | Cross-environment compatibility qualification |

## A02: Modularity and maintainability

- A02-001 MUST prefer existing infrastructure and dependencies.
  No new framework solely to reduce line count.
- A02-002 MUST establish concrete duplication or architectural
  benefit before consolidation.
- A02-003 SHOULD use cohesive components, explicit small
  interfaces, composition and clear lifecycle ownership.
- A02-004 MUST preserve specialized models, encoders and
  publishers where their contracts differ.
- A02-005 MUST document justified exceptions and migration
  boundaries. Account for all callers before removing code.
- A02-006 MUST avoid circular dependencies, deeply nested
  inheritance and generic modules dominated by action flags.

- A02-007 MUST consolidate compatible filesystem path
  resolution, identity binding, collision detection and
  publication authorization into shared safety primitives.
  Preserve specialized publishers where their contracts differ.
- A02-008 MUST consolidate compatible native UI behavior,
  including destination controls, table sizing, property
  presentation, selection styling and asynchronous updates.
  Avoid repeated action-specific fixes.
- A02-009 MUST preserve separate logical and physical
  filesystem representations wherever a workflow requires both.
  Presentation paths must not substitute for verified identities.

## A03: Workflow and processing contracts

- A03-001 MUST trace applicable workflow stages:
  menu, dispatcher, selection, settings, planning, review,
  execution, validation, publication and completion.
- A03-002 MUST separate review from execution. Plans contain
  source identities, operation parameters, exact output paths
  and warnings. Presets never bypass mandatory review.
- A03-003 MUST invalidate approval after material changes.
  Execution consumes the approved plan rather than recreating
  filenames, destinations or settings.
- A03-004 MUST preserve format-specific guarantees, including
  GIF animation, APNG fail-closed, promised lossless JPEG,
  metadata retention, container validation and SVG isolation.
- A03-005 MUST preserve ordered derivative-only Recipe
  execution, explicit rights settings and intermediate
  semantics. Reuse processing services, not whole dialogs
  or final publishers for intermediate steps.
- A03-006 MUST distinguish read-only inspection, independent
  derivatives, explicitly authorized in-place operations,
  transactional operations and composed publications.
- A03-007 MUST bind partial-batch approval to an explicit
  authorized actionable subset. Preserve excluded entry
  identities, reasons and accounting.
- A03-008 MUST NOT implement partial approval by ignoring
  verifier errors. Shared, transactional or composed-operation
  constraints remain mandatory.
- A03-009 MUST ensure presentation sorting cannot alter
  execution order or approved mappings.


### Shared Resize, Convert and Compress implementation

- Compatible independent-image derivatives use the shared
  filename allocator in kim_preview.py. Logical destination
  paths remain distinct from physical collision identities.
- Resize uses the shared allocation contract for initial
  destination planning and subsequent destination changes.
- Resize review and execution consume the same classified
  approved inventory. Unchanged images are skipped without
  generating unnecessary derivatives.
- Compression uses one authoritative JSON plan containing
  inspected source identities, exact destinations, encoding
  settings and publication authorization. Presentation records
  are derived from this plan, not maintained independently.
- Applying a compression review authorizes the existing plan
  rather than reconstructing source identities or output names.
- Create-only Resize, Convert and Compress publication uses
  the shared directory-bound derivative publisher.
- Explicit overwrite retains its separately authorized
  replacement contract.
- Reusable compression preview artifacts remain private
  processing optimizations, not publication authorization.
- Preview availability does not replace authoritative geometry,
  source identity, destination or publication validation.

## A04: Source safety and publication

- A04-001 MUST protect original images by default. Explicit
  overwrite requires an established, separate authorization
  contract and exact target semantics.
- A04-002 MUST preserve read-only SHA-256, size, atime, mtime
  and ctime. Use verified O_NOATIME and protected stdin.
  Reopening /proc/self/fd can alter access times.
  Never restore timestamps to conceal unsafe reads.
- A04-003 MUST verify source identity and replacement risks
  using appropriate device, inode, size, mtime and ctime
  observations and protected handles. Restored mtime does
  not authorize a changed source.
- A04-004 MUST detect disk and intra-batch collisions,
  protect selected sources from output aliasing and
  revalidate authorization before publication.
- A04-005 MUST never silently rename a reviewed output.
  Late collisions block publication or require renewed review.
- A04-006 MUST privately stage complete outputs, validate them
  and publish using appropriate verified atomic primitives.
- A04-007 MUST preserve specialized archive/bundle validation,
  safe relative paths, symlink handling, output inventories
  and exact folder/ZIP destinations.
- A04-008 MUST preserve approved metadata, rights, color,
  format and encoded-data guarantees.
- A04-009 MUST distinguish successful per-output atomicity
  from whole-batch transactional guarantees. Do not claim
  crash durability or complete rollback without evidence.
- A04-010 MUST use completed-file no-replace publication for
  create-only derivatives. Direct O_CREAT/O_EXCL writes to
  final visible paths are not a substitute for atomic
  visibility of a completed output.
- A04-011 MUST fail closed when the target filesystem cannot
  provide the required publication primitive. No insecure
  copy, overwrite or partially visible fallback.
- A04-012 MUST stop scheduling work on cancellation, terminate
  only owned child processes and wait for them before removing
  their staging artifacts.
- A04-013 MUST preserve previously published outputs and
  accurately report partial success, failure and cancellation.
- A04-014 MUST distinguish invocation-owned staging from
  unrelated filesystem content. Do not delete unrelated
  files, directories or desktop processes.
- A04-015 MUST retain independent publication authorization
  even when earlier immutable planning observations are reused.

Verified atomic primitives may include same-filesystem
no-replace rename or hard-link publication of a completed
staged file. Explicit overwrite uses its separately
authorized atomic replacement contract.

Do not remove final safety checks merely to improve speed.

## A04A: Auxiliary content and preservation planning

- A04A-001 MUST inspect recognized auxiliary images, HDR gain maps,
  embedded video, EXIF previews, extended metadata, container
  references and signed credentials before approving a transformation
  that might invalidate them.
- A04A-002 MUST prefer retaining every safely supported component.
  Source format, camera manufacturer and filename suffix alone do
  not determine preservation compatibility.
- A04A-003 MUST plan each component independently where the format
  permits it. A primary JPEG may remain coefficient-lossless while
  an auxiliary gain map requires disclosed re-encoding.
- A04A-004 MUST preserve complete pixel geometry. Never silently
  trim an image or gain map to satisfy MCU alignment.
- A04A-005 MUST record any approved fallback method and consequential
  loss in the frozen plan, revalidate the source at execution,
  and verify the final derivative before publication.
- A04A-006 MUST remove invalidated C2PA credentials from a
  derivative only under explicit disclosure. The original source
  and its credentials remain unchanged.
- A04A-007 MUST rebuild and validate applicable MPF offsets,
  component lengths and supported HDR metadata after transformation.
  Unqualified structures remain blocked until safely supported.
- A04A-008 MUST verify the primary image, applicable auxiliary
  content, geometry, metadata and source identity under the
  preservation guarantees actually promised by the plan.
- A04A-009 MUST distinguish ready, partial and blocked preservation
  from execution success, failure and cancellation. These are
  different dimensions of status.
- A04A-010 MUST use a shared classification contract across
  derivative-producing workflows, not incompatible definitions
  implemented independently by dialogs.
- A04A-011 MUST retain explicit Review Changes approval for
  partial preservation and must never treat warnings as permission
  to ignore corruption, inconsistent references or unsafe output.
- A04A-012 MUST retain the existing atomic publication, collision,
  cancellation and original-integrity requirements for every
  preservation class.

Implemented and verified as of December 2, 2026:
the Pixel Ultra HDR JPEG path supports lossless primary JPEG
transformations, qualified gain-map transformations, a disclosed
gain-map JPEG re-encoding fallback for incompatible MCU alignment,
embedded EXIF thumbnail normalization, supported Extended XMP,
HDR container reconstruction and invalidated C2PA removal.
Sixteen focused HDR tests passed, and four real Pixel HDR images
passed temporary-output qualification. Homebase installation and
native Recipe planning have been exercised. Native acceptance of
the fourth file's published derivative remains to be confirmed.

Outstanding compatibility work includes Motion Photo container/video
retention, additional gain-side metadata relocation, dual ISO/XMP
compatibility reconciliation and broader format coverage. No
unverified feature is designated complete by this document.


Presentation clarification, December 2, 2026: the user-facing preservation classes are Ready, Partial and Blocked. Existing numbered filename allocation occurs before approval. Approved output paths remain immutable during execution.

## A04B: Logical paths, directory aliases and physical identity

This section applies to source inspection, destination
selection, planning, approval, execution and publication
across all compatible KIMng workflows.

- A04B-001 MUST support legitimate existing symbolic links
  to directories selected or traversed by the user, including
  direct, nested and relative directory aliases.
- A04B-002 MUST support ordinary local, mounted, removable
  and network filesystems wherever the operation's required
  access, identity and publication capabilities are available.
  A mount point or directory alias is not itself a reason
  to reject an otherwise valid operation.
- A04B-003 MUST preserve the logical source and destination
  paths supplied or selected by the user. Canonical filesystem
  paths are internal implementation details and must not
  unnecessarily replace logical paths in presentation.
- A04B-004 MUST separate logical paths, physical resolution
  and approved filesystem identities. Approval records must
  contain sufficient information to verify the destination
  independently of its displayed spelling.
- A04B-005 MUST identify physical directory equivalence using
  appropriate filesystem identities, not path-string equality.
  Different aliases to the same directory must participate
  in the same collision and reservation contract.
- A04B-006 MUST bind approved destinations to verified
  physical directory identities. Revalidate source and
  destination authorization at execution and publication.
- A04B-007 MUST detect material changes to an approved
  directory mapping, including alias redirection, directory
  replacement and newly introduced unsafe path components.
  Changed mappings require renewed review.
- A04B-008 MUST use identity-verified directory descriptors
  and applicable atomic publication primitives. Never weaken
  source or publication safety merely to permit aliases.
- A04B-009 MUST distinguish existing user-selected directory
  aliases from generated directories, private staging areas,
  internal caches, archive entries and application-owned files.
  Unexpected links in application-controlled locations remain
  subject to strict no-follow, ownership and identity checks.
- A04B-010 MUST reject broken or circular aliases, non-directory
  destinations, inaccessible directories and unavailable
  required filesystem capabilities with descriptive errors.
- A04B-011 MUST retain existing final-component source-file
  symlink restrictions unless separately reviewed and approved.
  Supporting directory aliases does not authorize symbolic
  links to individual source files.
- A04B-012 MUST retain final output collision protections,
  including occupied symbolic links, dangling links, hard
  links, directories and other non-regular entries.
- A04B-013 MUST preserve exact reviewed logical output paths
  in completion reports. The physical destination must
  remain consistent with the approved binding.
- A04B-014 MUST distinguish path equivalence from source
  identity. Different aliases to the same source must not
  bypass duplicate-selection or original-protection rules.
- A04B-015 MUST avoid filesystem modifications during
  inspection and validation. Directory resolution must not
  create missing directories or alter original-image integrity.

### Directory trust boundaries

| Location | Required treatment |
|---|---|
| Existing user-selected source directory | Permit valid directory aliases |
| Existing user-selected destination directory | Permit valid directory aliases |
| Existing mounted filesystem | Qualify required capabilities |
| Generated output subdirectory | Bind parent and validate each generated component |
| Private staging directory | Strict ownership, identity and no-follow checks |
| Application-owned cache or temporary file | Strict ownership and identity checks |
| Existing final output entry | Enforce approved collision and replacement policy |
| Generated archive member | Enforce safe relative paths and archive inventory |

A logical path and its canonical resolution may be different
without representing different user intentions. The purpose of
physical resolution is safe identity verification, not path
presentation normalization.

Do not remove O_NOFOLLOW indiscriminately. Any traversal
permitting existing directory aliases must verify the opened
directory identities against the approved binding before
using those descriptors for publication.

## A05: Metadata and GPS boundaries

- A05-001 MUST preserve duplicate tags, group provenance,
  structured values, XMP language variants, associated
  sidecars and alternate representations.
- A05-002 MUST default metadata reading priority to embedded
  XMP, XMP sidecar, IPTC-IIM, EXIF, subject to established
  configurable preferences.
- A05-003 MUST keep Metadata Editor a read-only change planner
  until actual writing receives separate authorization.
- A05-004 MUST preserve explicit metadata representation,
  source and language targeting. Never silently retarget.
- A05-005 MUST distinguish Leave unchanged, Fill empty,
  Replace and Clear, including mixed, absent and empty values.
- A05-006 MUST keep IPTC/XMP synchronization off by default
  and never silently involve sidecars.
- A05-007 MUST require combined review, transaction and
  rollback protection, safe RAW/sidecar handling and
  validation before enabling metadata writing.
- A05-008 MUST reuse existing GPS viewer, map, planner and
  safe writer. Preserve unsaved drafts and return proposals
  without premature writes.
- A05-009 MUST preserve GPX handling, privacy controls,
  map-loading preferences and applicable measurement units.
- A05-010 MUST keep GPS drafts independent. Existing
  coordinates are inspection data, not implicit proposals.
- A05-011 MUST preserve internal altitude units and direction
  reference semantics, including true and magnetic north.
- A05-012 MUST preserve coordinate projection and inverse
  projection correctness, including antimeridian cases.
- A05-013 MUST qualify metadata privacy claims across
  applicable namespaces, container fields and sidecars.
  Preserve rendering-related color information as required.

CSV import and broader video metadata editing remain separately
deferred unless explicitly authorized.

## A06: Performance, scalability and concurrency

- A06-001 MUST keep expensive work off the GUI thread.
  Workers require explicit ownership, cancellation and
  stale-generation rejection.
- A06-002 MUST define cache identity, lifetime, bounds and
  invalidation. Do not reuse unsafe or incompatible
  observations. Preserve PSD-specific restrictions.
- A06-003 SHOULD avoid unnecessary subprocesses, repeated
  parsing, reencoding and intermediate files.
- A06-004 MUST qualify renderer/encoder equivalence before
  substitution. Preserve fidelity, isolation, format
  limitations and specialized output container semantics.
- A06-005 MUST avoid quadratic selection identity comparison.
  Prefer linear-time indexing by device and inode.
- A06-006 SHOULD batch protected source inspection instead
  of launching one interpreter per selected file.
- A06-007 MUST minimize synchronous preparation before the
  first window appears. Target initial appearance within
  one second where practical on a local filesystem.
- A06-008 MUST prioritize visible and selected thumbnails,
  bound memory and concurrency, and cancel superseded work.
- A06-009 MUST use stable entry identities to associate
  asynchronous data and presentation rows.
- A06-010 MUST distinguish immutable computation reuse from
  live source, dependency and publication authorization.
- A06-011 MUST preserve exact accepted output characteristics
  when optimizing. Compare bytes, pixels, metadata or other
  appropriate equivalence evidence.
- A06-012 MUST qualify compatible workflows at selection
  sizes of 1, 10, 100, 500 and 1,000 images.
- A06-013 MUST distinguish measured wall-clock improvements
  from static work counts and extrapolated savings.
- A06-014 SHOULD target demonstrated bottlenecks rather than
  repeatedly optimizing already fast or accepted components
  without evidence of meaningful benefit.

- A06-015 MUST distinguish asynchronous inspection state
  from the user's active input and presentation state.
  A completed inspection must not unnecessarily rewrite
  destination fields, reset selections, move focus or
  reconstruct otherwise valid widgets.
- A06-016 MUST minimize avoidable layout recalculation,
  table reconstruction, column resizing and scroll-position
  changes during incremental inspection.
- A06-017 MUST reuse qualified inspection results after
  presentation-only changes. Material source, destination
  or operation changes must still invalidate affected
  publication authorization.

Performance measurements should distinguish:

1. Invocation to first visible window.
2. Selection preparation.
3. Source inspection and capability detection.
4. First usable review.
5. Visible thumbnail availability.
6. Sort/filter responsiveness.
7. Cancellation latency.
8. Rendering, encoding, validation and publication.

## A07: Development and infrastructure

- A07-001 MUST account for menu templates, generated menus,
  shell and dynamic dispatch, runtime inventory, installer,
  uninstaller, settings, translations, CI, tests and docs.
- A07-002 MUST keep active-development verification focused.
  Record unrelated failures briefly and defer reconciliation
  until stabilization unless a critical safety failure or
  actual regression requires immediate intervention.
- A07-003 MUST inspect applicable tests before editing.
  Never weaken safety assertions to obtain passing results.
- A07-004 MUST use complete copy-paste Bash heredocs for
  operational instructions unless otherwise requested.
- A07-005 MUST preserve the user's control of scope,
  acceptance, commits and pushes.
- A07-006 MUST include in substantial Codex prompts:
  inventory installed Matt Pocock skills, select relevant
  skills, read before editing, follow applicable workflows,
  and report exactly which skills were used and why.
  Include scope, protected files, acceptance criteria,
  verification and prohibition of unauthorized commits/pushes.
  Apply equivalent scope discipline to other development agents.
- A07-007 MUST NOT perform overlapping edits in the same
  working tree or overload shared inference hardware.
- A07-008 SHOULD use deterministic inventories for mechanical
  evidence. External agents are optional and require
  appropriate scope and user authorization.
- A07-009 MUST maintain these two canonical design documents
  rather than creating new design documents per feature.

- A07-010 MUST qualify changed GUI components against the
  active Qt style, palette, font metrics, display scaling
  and available geometry rather than assuming a single
  development desktop configuration.
- A07-011 MUST distinguish headless Qt tests, forwarded
  graphical sessions and native KDE desktop testing.
  These environments provide different evidence.
- A07-012 MUST verify changed filesystem workflows using
  both ordinary directories and legitimate directory aliases.
  Include nested aliases, mixed source directories, physical
  destination collisions and redirection after approval.
- A07-013 MUST preserve existing source-integrity and
  publication safety assertions throughout compatibility
  migration. Presentation improvements never authorize
  weaker processing or filesystem safety guarantees.
- A07-014 MUST record relevant environment details when
  diagnosing compatibility defects, including Qt/PySide6
  versions, platform backend, active style, palette, font,
  scaling and applicable filesystem characteristics.
- A07-015 MUST qualify shared-component migrations
  incrementally. Record actual callers, affected workflows,
  regression evidence and installed acceptance before
  declaring a shared behavior universally implemented.

## A08: Audits and prioritization

### Current implementation backlog (December 2, 2026)

This queue records approved development targets, not
authorization to implement multiple features together.
Changes remain separately scoped, verified and accepted.

### Cross-cutting compatibility campaign

Approved December 2, 2026. These requirements apply to
subsequent implementation and architecture consolidation.
They do not constitute evidence that every existing workflow
already complies.

**FS-01: Filesystem alias compatibility**

- FS-01A: Recipe and Web Export directory alias support.
  Native natacha Web Export verification and logical
  destination presentation accepted. Automated regression
  reconciliation and homebase qualification remain open.
- FS-01B: Shared destination validation and presentation.
  Web Export's logical path and concise destination label
  accepted on natacha. Qualify remaining consumers before
  declaring shared migration complete.
- FS-01C: Audit and migrate dispatcher destination handling,
  particularly Convert and Compress.
- FS-01D: Qualify Icon Generator, Photo Story, Gallery
  and applicable archive publication.
- FS-01E: Qualify Metadata Browser, Metadata Editor,
  GPS and remaining source-inspection workflows.
- FS-01F: Run cross-workflow filesystem regression and
  installed acceptance tests.

**UI-C: Environment-adaptive native presentation**

- UI-C01: Recipe property tree and table sizing, readable
  values, native colors and complete output fields.
  Implementation requires regression and installed
  acceptance reconciliation.
- UI-C02: Shared Review Changes adaptive columns and
  visible blocking diagnostics. Web Export's revised
  presentation exercised on natacha; broader qualification
  remains open.
- UI-C03: Image action settings and review dialogs.
- UI-C04: Metadata Browser, Compare, Editor and GPS.
- UI-C05: Icon Generator, Gallery, Photo Story and other
  composed-publication interfaces.
- UI-C06: Cross-environment graphical qualification.

Integrate these migrations into the existing R7
architecture consolidation. Avoid simultaneous overlapping
edits or a universal replacement of specialized dialogs.

**Priority 1: Shared unavailable/blocked UI presentation**

Status: Approved; pending migration outside Recipe Review Changes.

- Inventory the actual widgets and presentation models in
  Metadata Browser, Metadata Editor and GPS viewers/editors.
- Extract the accepted subdued/italic policy into reusable
  Qt/Breeze helpers without altering stored values or state.
  Native palette contrast and readable selected rows take
  precedence over a particular grey foreground color.
- Migrate source inventories with Blocked/Skipped entries
  while retaining selection, inspection and accessibility.
- Migrate unset, absent and unavailable field values.
- Extend to Resize/Crop/Rotate/Flip, Convert/Compress,
  Icon Generator, Web Export/Gallery, Watermark,
  Rename/Set Dates/Organize Metadata and other applicable
  review dialogs.
- Perform focused widget tests and actual homebase Dolphin
  acceptance incrementally, one workflow at a time.
- Preserve approved Recipe behavior as a regression baseline.

**Priority 2: Samsung Galaxy S24 SEF HDR compatibility**

Status: Read-only SEF reader implemented and installed;
HDR transformation and derivative publication pending.

- Both S24 originals have verified SEF v107 directories
  with six records per source.
- Qualify the embedded HDR gain-map representation.
- Implement full-frame transform fallback where lossless
  MCU geometry is incompatible, with Partial disclosure.
- Rebuild and verify compatible auxiliary metadata and
  component references. Never silently discard the SEF
  gain map or crop pixels.
- Test both real images using temporary derivatives,
  then obtain native Dolphin acceptance.

**Priority 3: Older Pixel HDR and dual ISO/XMP compatibility**

Status: Pending.

- Reconcile older JPEG auxiliary layouts and missing
  or nonstandard metadata structures.
- Respect ISO gain-map representation precedence where
  defined, while validating conflicting metadata and
  image geometry.
- Preserve existing qualified Pixel HDR and Motion Photo
  behavior and fail closed on unverified layouts.

**Priority 4: Native HEIC and iPhone Live Photo handling**

Status: Pending.

- Reuse existing working HEIC decoding/conversion support.
- Implement container-aware HEIC rotation and inspection
  without requiring a JPEG intermediate where avoidable.
- Preserve supported color, metadata and auxiliary items.
- Recognize separately paired Live Photo MOV resources
  only when reliably identified and linked.
- Apply the same Ready/Partial/Blocked review and
  original-integrity requirements.

Samsung, iPhone and Pixel remain first-class image inputs.
Manufacturer names do not replace format and component
validation. These priorities do not authorize unrelated
refactoring, commits or pushes.


Audit findings should identify checkpoint, source file,
symbol, caller, observed behavior, affected requirement,
existing evidence, preservation constraints, risk, effort
and confidence.

Distinguish verified findings, hypotheses and unknowns.

Trace the relevant action families. A finding is not
authorization to fix it. Critical source or publication
safety defects override routine prioritization.

Avoid arbitrary code deletion, line-count or dependency-count
targets.

## A09: Recipe library and exchange architecture

- A09-001 MUST preserve stable recipe and folder identities,
  ordered operations, enabled state, parameters, naming,
  destination and rights semantics.
- A09-002 MUST keep packaged built-ins distinct from personal
  recipes and user-owned description overrides.
- A09-003 MUST validate descriptions consistently, including
  the 255 Unicode code point limit after newline
  normalization. Reject unsafe control characters and
  deceptive bidirectional controls.
- A09-004 MUST display description text as plain text and
  index the entire valid description and ancestor path.
- A09-005 MUST validate hierarchy references, sibling name
  uniqueness, cycles and documented resource bounds.
- A09-006 MUST separate Dolphin menu shortcut authorization
  from organizational folder membership. Import must not
  automatically install or activate shortcuts.
- A09-007 MUST commit validated library changes atomically.
  Failed validation or cancellation leaves the existing
  library intact.
- A09-008 MUST protect recipes when deleting organizational
  folders. Do not cascade-delete their definitions.
- A09-009 MUST use bounded, versioned, declarative JSON for
  recipe exchange. Reject unsupported operations, unsafe
  executable hooks, path traversal and malformed structures.
- A09-010 MUST assign fresh local identities to imported
  recipes and explicitly disclose import conflicts.
- A09-011 MUST NOT overwrite installed recipes through
  import or silently activate unsafe destinations.
- A09-012 MUST keep local absolute paths and private
  environment-specific settings out of portable exports
  unless explicitly authorized. Disclose sanitization.
- A09-013 MUST distinguish library organization from output
  destination and distinguish import approval from image
  execution approval.
- A09-014 MUST preserve effective visible descriptions in
  portable exports without exposing internal override state.
- A09-015 MUST keep recipe execution derivative-only.
  Review all intended outputs and reject unapproved extra
  output, late collisions or unauthorized replanning.
- A09-016 MUST validate parameter bindings, conditional
  activation, advanced settings, remembered answers and
  safe nested output components.
- A09-017 MUST preserve existing user data during any
  separately approved schema migration. Use protected
  backups and validated atomic saves.

Current recipe catalog, user operations and usage examples
belong in RECIPES.md. The runtime validators define the exact
supported schema. Historical proposed schema and catalog
documents are not authoritative.

## A10: Specialized processing contracts

### SVG and icon generation

Use the existing shared static SVG qualification and rendering
boundary. Reject unsupported active content and unsafe external
resources. Preserve approved isolation, rendering fidelity and
bounded resource behavior.

Icon publication must validate exact requested representations,
ICO/ICNS inventories, PNG payloads and bundle contents.
Reuse qualified reviewed renders only when tied to the
same approved plan and protected source identity.

### PDF and composed publications

Distinguish source documents, pages and generated outputs.
Validate all reviewed output mappings, document structure
and applicable page inventory.

Album, collage, contact sheet and slideshow composition
retain intentional sequence and layout semantics.
Partial approval must not invalidate a composed deliverable.

### Galleries and photo stories

Preserve complete reviewed folder/ZIP inventories and safe
relative asset references.

Display-image quality is independent of thumbnail quality.
Preview and publication use consistent layout and asset
semantics. Keep generated viewers self-contained where
required and avoid unapproved network services.

### Video and animation

Preserve accepted frame counts, timing, orientation, audio
streams, codec/container requirements and validation.
Unsupported animation must not silently become a still image.

Broader video metadata work remains separately deferred.

### Progress and process ownership

Reuse established job accounting, cancellation and owned
process-group termination.

Support qualified qdbus and qdbus6 discovery where applicable.
Malformed or unavailable progress replies fail safely.
Do not terminate unrelated KDialog or desktop processes.

## A11: Dependency policy

This section is the sole governing dependency policy.

### DEP01 through DEP12

| ID | Requirement |
|---|---|
| DEP01 | New dependencies require explicit user approval before addition or installation. |
| DEP02 | Prefer Python standard library where behavior is safely equivalent. |
| DEP03 | Prefer existing PySide6, Qt and Breeze over additional GUI frameworks or icon libraries. |
| DEP04 | Reuse existing qualified processing backends where practical. |
| DEP05 | Justify overlapping dependencies and investigate consolidation. |
| DEP06 | Distinguish mandatory runtime, optional, build/docs, test and transitive dependencies. |
| DEP07 | Missing optional capabilities must not break unrelated actions; unsupported operations fail closed. |
| DEP08 | Never silently install software; explain purpose, alternatives and footprint. |
| DEP09 | Consolidate repeated capability definitions and detection where justified. |
| DEP10 | Removal requires demonstrated preservation of functionality, fidelity, safety and performance. |
| DEP11 | Avoid unnecessary subprocesses when existing in-process functionality is safely equivalent. |
| DEP12 | Assess maintenance, distribution availability, licensing, security, footprint and runtime overhead. |

### DEP13 through DEP16

- DEP13 MUST keep detection side-effect free where feasible.
  Reuse capability results for appropriate lifetimes,
  invalidate after environment changes and distinguish
  executable availability from qualified functionality.
- DEP14 MUST provide feature-specific unavailable reasons.
  Do not silently substitute materially lower-fidelity or
  less safe implementations.
- DEP15 SHOULD use an authoritative capability definition
  where practical. Do not build elaborate registries
  solely to eliminate a few repeated strings.
- DEP16 MUST NOT introduce network services, remote
  rendering or telemetry dependencies without separate
  approval. Preserve existing map-loading/privacy controls.

### Inventory requirements

Inventory the exact checkpoint using installer, uninstaller,
runtime inventory, Settings, imports, dynamic loading, shell
commands, subprocesses, CI, tests and documentation.

Record for each dependency:

- Package, executable, library or module identity.
- Distribution package mapping and version constraints.
- Mandatory, optional, development or transitive classification.
- Actual callers and affected actions.
- Exact supplied capabilities.
- Capability and availability detection.
- Static invocation sites and measured execution frequency.
- Alternatives and equivalence gaps.
- Provisioning, maintenance, licensing, security and footprint.
- Recommendation and required verification.

Candidate technologies requiring inventory evidence include
PySide6/Qt, KDE/Breeze, ImageMagick, ExifTool, FFmpeg/ffprobe,
JPEG lossless tools, PDF utilities, SVG renderers, tinycss2,
bubblewrap and prlimit.

Candidate names are not a verified mandatory dependency list.

### Addition approval

Before adding a dependency, establish the requirement,
existing alternatives and inadequacies, availability,
classification, transitive footprint, license/security,
install/uninstall changes, fallback and tests.

Obtain explicit approval before installing software or
changing dependency definitions.

### Removal and consolidation

Prove caller and installation coverage, identify potentially
lost capabilities, qualify replacements, compare meaningful
performance and fidelity, and preserve safety and failure
semantics.

Verify clean installation and missing optional capabilities
where relevant.

Do not remove unrelated system packages.

### Protected capabilities

ExifTool replacement requires evidence for protected reads,
duplicate tags, provenance, languages and structured values.

SVG backend changes require static subset qualification,
resource restrictions, CSS support, isolation, heavy-artwork
performance and rendering fidelity.

JPEG, animation and container validation substitutions must
preserve promised losslessness and strict format guarantees.

UI changes must not introduce unnecessary widget or icon
dependencies.

## A12: Installation and verification

- A12-001 MUST preserve explicit installer/uninstaller
  ownership, shared runtime inventory and unrelated files.
- A12-002 MUST verify new runtime modules and menu changes
  are installed correctly.
- A12-003 MUST use disposable fixtures and focused checks
  during active development.
- A12-004 MUST stop for source corruption, unauthorized
  writes, incorrect output or broken publication safeguards.
- A12-005 MUST distinguish verified pre-existing failures
  from actual regressions without unnecessary investigations.
- A12-006 MUST use appropriate syntax checks and git diff
  --check for changed files.
- A12-007 MUST run broader regression qualification at
  designated stabilization and release checkpoints.
- A12-008 MUST perform installed graphical acceptance on
  homebase for runtime and UI changes.
- A12-009 MUST obtain explicit user acceptance before
  closing implementation milestones.
- A12-010 MUST distinguish component benchmarks from
  actual installed end-to-end behavior.

Standard live qualification:

1. Check complete natacha Git status.
2. Synchronize the complete working tree, including
   uncommitted changes, normally excluding only .git/.
3. Run bash install.sh on homebase.
4. Run kbuildsycoca6.
5. Launch homebase-dolphin from natacha.
6. Test the actual affected workflow in KDE/Dolphin.
7. Obtain acceptance.

Documentation-only changes do not require unrelated
graphical runtime testing.

## A13: Documentation ownership

KIMNG_UI_DESIGN.md governs user interaction.

KIMNG_ARCHITECTURE.md governs processing, engineering,
dependencies, performance and safety.

DEVELOPMENT.md provides practical development instructions
and source navigation. It must not establish competing policy.

Implementation history is recorded in Git and development records.

User-facing manuals, format references, action inventories
and recipe instructions serve different audiences and
remain separate.

Update the canonical document when a design decision changes.
Remove superseded design documents rather than retaining
historical copies, aliases or compatibility stubs.

## Recipe-backed Web Export

Web Export presets invoke the Recipe launcher directly. The former Bash action and dedicated review implementation are retired. Preset settings resolve through shared Recipe and Settings infrastructure. Planning, exact approved publication paths, metadata verification and batch reporting use the shared processing infrastructure.
