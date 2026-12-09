# KIMng architecture

> **Backlog authority:** [KIMNG_BACKLOG.md](KIMNG_BACKLOG.md)
> is the single authoritative active development backlog.
> Historical queues, migration milestones and outstanding-work
> tables in this architecture document are retained as engineering
> history, not as current development instructions. Their status
> statements may have been superseded by subsequent implementation.
> Do not reopen completed features or schedule work from those
> historical tables without reconciliation against the current
> implementation and authoritative backlog.


Version 1.3 | December 3, 2026

This is the sole authoritative KIMng architecture, dependency,
processing, safety, performance and engineering standard.

Companion document: [KIMng UI Design](KIMNG_UI_DESIGN.md).

MUST denotes a mandatory requirement. SHOULD denotes a preferred
approach with justified exceptions. MAY denotes permitted behavior.

Implementation history belongs in Git and development records.
Practical developer instructions belong in DEVELOPMENT.md.
Do not create competing design specifications.

## A01: Source of truth and scope

- A01-001 MUST treat the complete local development working
  tree, including uncommitted work, as authoritative.
  Repository: https://github.com/codesterribly/kim6
  Branch: recovery/kim-all.
  Native acceptance uses an installed KDE Plasma 6 and Dolphin
  environment. Additional environments require explicit approval.
- A01-002 MUST inspect branch, status, checkpoint and overlapping
  changes before editing. Preserve uncommitted work and back
  up before risky operations. No casual reset, clean, pull,
  merge, rebase or branch change.
- A01-003 MUST work within the approved feature or defect scope.
  No unauthorized commits, pushes, issues, pull requests or
  private design publication. Stage only intended changes.
- A01-004 MUST distinguish proposed, implemented, automatically
  qualified, native-tested and explicitly accepted work.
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

| D17 | Python-first implementation with a thin Bash launcher |
| D18 | Headless processing services independent of Qt |
| D19 | Shared processing implementations for equivalent operations |
| D20 | Python standard library first; justified dependencies only |
| D21 | Incremental internal Python package organization |
| D22 | Remove superseded internal interfaces after caller verification |
| D23 | Performance and scalability requirements enforced throughout architectural development |
| D24 | Retain qualified native codecs and external processing tools |

## A02: Modularity and maintainability

### A02-S: Mandatory shared architecture requirements

- A02-S01 MUST begin every feature, defect correction and UI
  improvement with an examination of existing shared infrastructure
  and all affected consumers. Shared architecture is the starting
  point of implementation, not a subsequent cleanup exercise.

- A02-S02 MUST correct common defects at their shared implementation
  boundary. Do not introduce action-specific workarounds, duplicate
  helpers, parallel execution pathways or independent dialogs for
  behavior that belongs to existing shared infrastructure.

- A02-S03 MUST evaluate whether an improvement benefits other
  operations before implementation. Compatible consumers MUST
  receive the improvement through the shared implementation.

- A02-S04 MUST separate operation-specific policy from shared
  mechanics. Operations declare their eligibility requirements,
  configuration, transformations, composition geometry and
  rendering. Shared infrastructure owns compatible inventory,
  inspection, presentation, scheduling, destination handling,
  review, approval, cancellation and execution lifecycles.

- A02-S05 MUST reuse established native UI patterns and components.
  Equivalent controls, status filters, inventories, thumbnails,
  previews, progress reporting, destination controls and Review
  Changes workflows MUST behave consistently across operations.

- A02-S06 MUST preserve existing configuration contracts, preference
  inheritance, environment override precedence, explicit operation
  overrides, source identity protection, collision handling and
  publication authorization when consolidating implementations.
  Downstream consumers MUST NOT require compensating changes merely
  to preserve existing behavior.

- A02-S07 MUST remove superseded internal implementations after
  verifying their callers. Moving duplicated code into different
  files, introducing unnecessary wrappers or retaining competing
  implementations is not architectural consolidation.

- A02-S08 MUST justify any action-specific implementation by a
  demonstrable difference in requirements. Convenience, immediate
  implementation speed and historical separation are insufficient
  justification for duplicated behavior.

### A02-P: Mandatory large-inventory performance requirements

- A02-P01 MUST design image-selection workflows for inventories of
  at least 10,000 images, subject to genuine operation-specific
  output constraints. Large selections are a normal use case,
  not an exceptional condition.

- A02-P02 MUST prevent per-image inspection, progress and thumbnail
  notifications from triggering complete inventory traversals,
  filesystem revalidation, destination qualification, sorting,
  layout recalculation or diagnostic reconstruction.

- A02-P03 MUST use incremental state updates and counters wherever
  practical. Initial inventory admission MAY require O(n) work.
  Individual inspection and progress notifications SHOULD require
  O(1) work. Repeated full-inventory processing that produces O(n²)
  behavior is prohibited.

- A02-P04 MUST make thumbnail scheduling proportional to visible
  rows and a bounded adjacent buffer, not the complete inventory.
  Thumbnail cache limits restrict retained memory, not the number
  of images accessible through scrolling or navigation.

- A02-P05 MUST keep expensive filesystem enumeration, metadata
  extraction, image decoding, hashing and processing outside the
  GUI thread. Large widget or model updates MUST be bounded,
  incremental or otherwise demonstrably responsive.

- A02-P06 MUST avoid constructing expensive presentation data that
  is not currently required. Hidden diagnostic details, offscreen
  thumbnails and inactive previews SHOULD be generated on demand.

- A02-P07 MUST distinguish inventory membership changes from
  inspection progress, thumbnail completion, selection changes
  and presentation changes. Signals MUST NOT cause unrelated
  complete inventory processing.

- A02-P08 MUST keep cancellation and navigation responsive while
  background workers are active. Worker ownership, cancellation
  and cleanup protections MUST remain intact.

- A02-P09 MUST preserve mandatory source and destination
  revalidation at actual safety boundaries. Performance
  optimization MUST eliminate redundant checks, never required
  integrity checks.

- A02-P10 MUST inspect the complete signal, callback and worker
  lifecycle before modifying asynchronous inventory behavior.
  Evaluate aggregate work across the complete selection rather
  than the apparent cost of an individual callback.

- A02-P11 MUST consider scalability during architecture design
  and implementation. Performance defects introduced through
  consolidation MUST NOT be deferred to a later optimization
  campaign.

### A02-C: Shared creation workflow requirements

- A02-C01 MUST use compatible shared inventory, inspection,
  thumbnail scheduling, status filtering and Review Changes
  infrastructure across Contact Sheet, Album, Print PDF, Collage,
  HTML Gallery, TIFF Join, Animated Image and Slideshow.

- A02-C02 MUST present creation inventories using consistent
  Filename and State columns, native thumbnail placeholders,
  meaningful inspection and preview states, and status filtering
  with counts and accessible blocked-source explanations.

- A02-C03 MUST maintain composition order independently of
  display sorting and filtering. Presentation changes MUST NOT
  silently alter the output sequence.

- A02-C04 MUST exclude blocked sources from approved composition
  plans without unnecessarily blocking eligible sources.
  Operation-specific requirements determine whether the remaining
  eligible selection can produce a valid output.

- A02-C05 MUST explicitly disclose excluded sources and their
  reasons in Review Changes. The approved plan MUST contain only
  eligible, reviewed sources. No silent exclusion, substitution
  or modification of originals is permitted.

- A02-C06 MUST NOT require users to manually locate and remove
  blocked sources merely to process the remaining eligible
  selection. Blocked-source handling is part of the shared
  planning and approval lifecycle.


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

## A02A: Python-first implementation architecture

Approved December 3, 2026.

Correctness, source safety, Python standardization and
native UI excellence govern the architecture migration.
Major performance engineering follows consolidation.

### Implementation language and ownership

- A02A-001 MUST make Python the primary runtime
  implementation language.
- A02A-002 MUST reduce kim_all incrementally to a thin
  launcher and dispatcher, retaining the established
  installed command and necessary desktop integration.
- A02A-003 MUST place processing, planning, validation,
  resource ownership, batch execution, caching and
  publication in cohesive Python services.
- A02A-004 MUST NOT translate oversized Bash functions
  mechanically into equally oversized Python functions.
  Migration must improve responsibility boundaries.
- A02A-005 MUST preserve headless processing services
  independently of Qt, KDE and graphical-session state.
- A02A-006 MUST keep presentation, interaction and user
  authorization in appropriate workflow controllers.
- A02A-007 MUST reuse existing qualified processing
  implementations before introducing new implementations.
- A02A-008 MUST share equivalent processing behavior
  between ordinary actions and Recipes while preserving
  their distinct approval and publication contracts.
- A02A-009 SHOULD use Python standard-library facilities
  for routine filesystem, process, parsing, serialization,
  hashing, temporary-file and resource-management work.
- A02A-010 MUST justify additional dependencies through
  demonstrated correctness, capability, maintainability
  or performance benefits.
- A02A-011 MUST retain qualified native processing tools
  where they provide appropriate codec, metadata or
  container capabilities. Python orchestration does not
  require reimplementing mature native codecs.

### Interfaces and structured data

- A02A-012 SHOULD use explicit type annotations for new
  and substantially refactored public Python interfaces.
- A02A-013 SHOULD use appropriate structured objects for
  processing settings, source identities, approved plans,
  publication bindings and execution results.
- A02A-014 MUST avoid unnecessary serialization between
  components operating within the same Python process.
  Retain serialization where persistence, isolation or
  a genuine process boundary requires it.
- A02A-015 MUST expose intentional public interfaces
  for shared processing and filesystem safety primitives.
- A02A-016 MUST distinguish immutable computation reuse
  from live source and publication authorization.
- A02A-017 MUST permit headless execution and behavioral
  testing of processing services without permitting
  unauthorized bypass of mandatory Review Changes.
- A02A-018 SHOULD organize runtime modules incrementally
  into an internal Python package where this reduces
  coupling and simplifies imports, testing and installation.
  Packaging is not an independent rewrite campaign.

### Migration discipline

- A02A-019 MUST migrate complete vertical workflows,
  beginning with Compression.
- A02A-020 MUST extract shared components in response to
  demonstrated existing or imminent consumers.
- A02A-021 MUST favor cohesive interfaces that hide
  substantial implementation complexity from callers.
- A02A-022 MUST assess locality, dependency direction,
  information hiding and interface complexity when
  reviewing architectural changes.
- A02A-023 MUST apply the deletion test to proposed and
  existing abstractions. An abstraction must justify
  the complexity it introduces.
- A02A-024 MUST account for runtime, dynamic, test and
  installation callers before removing implementations.
- A02A-025 MUST remove superseded internal implementations
  and adapters after their callers have migrated.
  Do not retain compatibility layers without a demonstrated
  requirement.
- A02A-026 MUST preserve supported user-facing behavior,
  settings and entry points unless an explicit change
  has been approved.
- A02A-027 MUST keep unrelated feature development
  separate from architectural migration.
- A02A-028 MUST record actual implementation, qualification
  and acceptance status without conflating them.

### Canonical transformation terminology

Horizontal image mirroring is Flop. Vertical image
mirroring is Flip.

The established derivative labels are flopped_horizontal
and flipped_vertical.

Superseded horizontal Flip terminology, internal aliases
and compatibility translation branches do not require
backward compatibility. Verify and migrate all callers
before removal. Preserve transformation behavior and
the approved filename conventions.

Third-party codec terminology and format-defined names
must retain their technically correct meanings.

### Composition implementation ownership

The December 2026 composition consolidation introduces
`kim_composition.py` as the shared Python execution controller
for TIFF Join, PDF Album, Print PDF, Contact Sheet, modern and
legacy Collage, Web Gallery, GIF/APNG creation and MP4 Slideshow.

The controller owns ordered composition plans, protected input
preparation, private rendering workspaces, operation-specific
validation, exact destination authorization and publication.

Specialized renderers remain separate within the composition
implementation. Shared execution does not imply interchangeable
layout, frame, page, color or container validation contracts.

Creation dialogs return structured approved plans directly to
the controller. Superseded serialized dialog-to-dispatcher
handoffs and unused constructor parameters have been removed.

The Bash dispatcher retains invocation routing, applicable
CLI argument processing and remaining specialized orchestration.
Existing video processing has migrated to protected Python
workflows. Broader video editing and metadata features remain
separately deferred.

Implementation and focused qualification are established for
the consolidated composition architecture. Installed graphical
acceptance remains a separate requirement.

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



### Application boundaries and retired email integration

Dolphin owns selection. KIMng owns image processing.

Ordinary service-menu workflows do not provide an
independent source browser. Explicit folder input remains
available where the action supports it.

The Send via email workflow is retired. Resize, Convert
and Compress remain available for preparing files that
users attach through their preferred mail application.

Do not retain an email-specific compatibility shim.
Retirement does not authorize removal of previously
prepared attachments or other user files.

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
- A04-016 MUST distinguish cached inspection observations,
  preview artifacts, capability observations and exported
  read-only plans from execution and publication authorization.
  These observations may inform planning but must not
  independently authorize processing or publication.

  Reuse requires compatible source identity, observation
  scope, backend capabilities and valid cache lifetime.
  Execution must consume the explicitly approved operation
  plan and perform required safety-boundary revalidation.

  Exported CLI plans are reports, not executable approval
  tokens. Serialized-plan execution requires separate
  authorization and a qualified execution contract.

- A04-017 MUST treat explicitly associated multi-resource
  operations, including Apple Live Photo pairs, as complete
  reviewed resource groups.

  Qualification and approval must identify every required
  resource, association, operation, exact output filename
  and destination. Ambiguous, incomplete or unsupported
  associations must not silently qualify.

  Before publishing any resource, stage and validate all
  required outputs wherever the operation contract permits.
  Verify resource identity, association consistency,
  preservation requirements and destination authorization.

  Define group-level collision, cancellation and failure
  behavior before implementing publication. Preserve
  previously published outputs under the established
  publication contract.

  Report incomplete groups explicitly. Independent
  per-resource atomic publication must not be described
  as an atomic multi-resource transaction.

  This requirement does not authorize new multi-resource
  processing capabilities or weaken existing fail-closed
  representation restrictions.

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
- A04A-011 MUST distinguish cross-format conversion and Web Export
  from same-format transformations. When Convert or Web Export creates
  a derivative of a decodable primary image (leaving the original
  untouched), recognized auxiliary representations (Ultra HDR gain
  maps, MPF auxiliary JPEGs, Motion Photo embedded video, Samsung SEF,
  or ISO BMFF linked/HDR items) produce specific Review Changes
  warnings rather than blocking primary-image conversion. Same-format
  transformations (Compress, Resize, Rotate, Flip/Flop) and metadata
  modifications retain their strict fail-closed preservation contracts.
  Actual animated image contracts (GIF, WebP, APNG) remain fail-closed.
- A04A-011 MUST retain explicit Review Changes approval for
  partial preservation and must never treat warnings as permission
  to ignore corruption, inconsistent references or unsafe output.
- A04A-012 MUST retain the existing atomic publication, collision,
  cancellation and original-integrity requirements for every
  preservation class.

Implemented production support and automated qualification as of
December 3, 2026:
- **Unified preservation engine (`kim_jpeg_gainmap.py`,
  `kim_samsung_sef.py`, `kim_jpeg_lossless.py`)**: Shared across
  Recipe lossless transforms and ordinary Rotate / Flip workflows
  (`kim_action_dialog.py`, `kim_preview.py`, `kim_all`). Auxiliary
  content is inspected before approval, the complete preservation
  plan is frozen during Review Changes, and execution binds to that
  exact plan with Ready, Partial and Blocked classifications and
  independent partial approval.
- **Pixel Ultra HDR JPEG**: Lossless primary and gain-map transforms,
  independent full-frame re-encoding fallback (quality 95, no MCU
  trimming), embedded EXIF thumbnail normalization and verification,
  attribute and child-element `Container:Directory` XMP, flexible
  2-image MPF layouts, ISO 21496-1-only / XMP-only / Dual ISO/XMP
  representations, ISO rational quantization tolerance, single-channel
  ISO-precedence XMP reconciliation with Partial disclosure, minimal
  gain-side `ExifVersion` and version-only `MPF` relocation, benign
  2-byte Pixel APP11 preservation, Extended XMP verification, and
  invalidated C2PA removal.
- **Samsung Galaxy S24 SEF HDR**: Verified SEF v107 directory and
  contiguous record preservation, APP4 camera metadata preservation,
  gain-side minimal MPF relocation, lossless (`flip_h`, `rotate_270`)
  and disclosed full-frame re-encoding (`rotate_90`, `rotate_180`,
  `flip_v`) primary/gain-map transforms, and full post-reconstruction
  verification.
- **Motion Photo compatibility**: Legacy `MicroVideoOffset`, modern
  `Container:Directory` Motion Photos (with or without HDR gain map),
  alternative component ordering (`Primary + MotionPhoto + GainMap`),
  declared `Item:Padding`, Extended XMP, exact MP4 byte retention
  (`SHA-256` and ISO BMFF box validation), and explicit Partial
  disclosure when still-image orientation changes while embedded
  video remains unchanged.

Qualified sample representations (temporary derivatives only; originals
untouched):
- Both real Samsung Galaxy S24 SEF v107 HDR originals (`20261202_153615.jpg`,
  `20261202_153617.jpg`) passed lossless (`flip_h`) and full-frame
  re-encoding (`rotate_90`) temporary-derivative qualification.
- Real Pixel HDR and Motion Photo samples passed temporary-derivative
  qualification across Ultra HDR XMP, Dual ISO/XMP (including `1/4096`
  rational quantization and child-element `Container:Directory`),
  minimal gain-side EXIF relocation, benign 2-byte APP11, and
  HDR + Motion Photo layouts.

Remaining blocked representations (fail closed):
- Multi-image Portrait / depth-map MPF containers (`> 2` MPF images).
- Stale/detached MPF or XMP headers whose offsets disagree with file
  boundaries (e.g., third-party edited JPEGs with stripped trailers).
- Non-standard camera debug trailers (e.g., `aecDebug`).
- Genuine multi-channel ISO 21496-1 vs scalar XMP conflicts.
- Gain-map aspect-ratio mismatches beyond one gain-map pixel of
  rounding.
- Custom-angle rotations on HDR / Samsung SEF / Motion Photo JPEGs.
- Unsupported or corrupt SEF structures and truncated MP4 boxes.

Native Dolphin acceptance still required:
- Installed KDE/Dolphin graphical acceptance for ordinary
  Rotate and Flip (Ready, Partial, Blocked, directory-alias create
  mode, overwrite mode, Samsung S24 SEF HDR, Pixel HDR, and Motion
  Photo derivatives) has NOT yet been performed. No unverified
  native acceptance is claimed by this document.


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

### Ordered composition publication

Composition plans bind every selected source, its physical
identity, protected access-time observation, deliberate order,
exact output path and destination snapshot.

The controller prepares verified private input copies before
calling specialized renderers. Filename-based image tools may
read these owned copies, not the selected originals.

Every source remains an authorization dependency throughout
rendering and publication. Source or destination changes
invalidate the composition rather than permitting an incomplete
or silently renamed result.

Completed file derivatives reuse the established reviewed
derivative publisher with composition-wide revalidation.
Directory compositions retain their specialized complete-directory
publication contract and no-replace destination protection.

Publication remains create-only. Cancellation and failed
validation remove only invocation-owned staging artifacts.

Graphical composition workflows require Review Changes.
Explicit headless composition CLI execution currently has a
distinct planning and execution route. Its review-policy
exception requires explicit final reconciliation; it must not
be presented as graphical review acceptance.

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

### Protected metadata inspection implementation

Metadata Reader, GPS and compatible image-processing consumers
reuse protected descriptor-opening infrastructure in
`kim_process.py`. Metadata Reader schedules bounded, ordered
inspections through the shared process helper; each ExifTool
input uses a protected descriptor and source revalidation.
Reviewed metadata and GPS writes use the shared staged
metadata executor and batch accounting in
`kim_metadata_execution.py`, with operation-specific planners
and preservation checks remaining in their respective workflows.
GPS inspection records an opaque MakerNotes digest when ExifTool
cannot decode the payload; publication must verify preservation.
The previously blocked GoPro reduction case has focused
inspection evidence, while full coordinate, pixel, profile and
unrelated-metadata preservation qualification remains pending.
HEIC source previews use the shared protected thumbnail path;
this does not imply general HEIC auxiliary-content preservation.

Compatible eight-field descriptor identities share common
implementation helpers. Other identity schemas remain distinct
where their safety, cache or observation contracts differ.

Metadata Browser and Editor retain their existing inspection
cache and worker ownership. Cache hits require applicable source
and associated-sidecar freshness validation.

The GPS proposal dialog can retain raw observations for its
current inspection session. Subsequent coordinate proposals
reuse those observations only after validating source identity,
sidecar identity and membership, and observation completeness.

Reuse never silently rebases a stale proposal or authorizes
writing. Ordinary Editor inspection caches do not unnecessarily
retain the proposal dialog's raw observation inventory.

The metadata Editor remains a change planner. This consolidation
does not authorize new metadata-writing capabilities.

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
- A06-012 MUST qualify compatible workflows at representative
  selection sizes of 1, 10, 100, 500, 1,000, 5,000 and
  10,000 images, subject to genuine operation constraints.
  Choose focused sizes for individual changes and complete
  the applicable scale matrix at performance or release
  qualification checkpoints.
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

### Qualified consolidation optimizations

Repeated GPS selection configuration parsing has been reduced
to one validated read of selected paths and output policy.

GPS proposal-scoped observation reuse reduced ExifTool
invocations from six to two in a three-proposal qualification.
The observed elapsed time changed from approximately 0.610
seconds to 0.196 seconds in that focused scenario. This is not
a general application-wide performance guarantee.

Slideshow and Animation reuse successful APNG inspections
within their current private rendering workspace when the
prepared path is identical to the inspected snapshot path.
Different normalized paths retain independent inspection.

Real rendering qualification established one APNG inspection
per ordinary PNG input instead of two. Wall-clock savings
from this particular optimization remain unmeasured.

Dependency checks at configuration and execution boundaries
remain independent. Full decoding, ICC inspection, generated
frame validation and final output verification remain mandatory.

### Performance campaign sequencing

- A06-018 MUST establish correctness and consolidate
  equivalent processing services before undertaking
  major system-wide performance optimization.
- A06-019 MUST preserve existing accepted optimizations
  throughout architectural migration.
- A06-020 MUST record representative performance
  observations and investigate substantial regressions
  during migration.
- A06-021 SHOULD defer speculative optimization,
  extensive tuning and alternative codec benchmarking
  until the affected shared implementation is stable.
- A06-022 SHOULD initially keep newly migrated batch
  processing sequential unless existing accepted
  behavior or a demonstrated requirement justifies
  concurrency.
- A06-023 MUST retain asynchronous UI workers where
  necessary for responsive interaction.
- A06-024 MUST introduce additional processing concurrency
  only with bounded resources, explicit ownership,
  cancellation, deterministic result association and
  measured benefit.
- A06-025 MUST prioritize optimization of shared services
  over repeated action-specific optimization.
- A06-026 MUST use appropriate comparative measurements
  during the final performance campaign, including
  latency, throughput, subprocess counts, memory,
  scratch-space consumption and cancellation latency.

The migration sequence is:

1. Correct processing and safety contracts.
2. Python-first architectural consolidation.
3. Native UI consistency and usability.
4. Functional and compatibility qualification.
5. System-wide performance engineering.
6. Final regression, documentation and release acceptance.

Correctness and UI responsiveness remain mandatory
throughout all stages. The sequence does not authorize
postponing known safety defects or introducing avoidable
performance regressions.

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
- A07-006 MUST apply equivalent engineering and scope
  discipline to Codex, OpenCode, Antigravity and other
  authorized development agents. Substantial assignments
  must inventory installed Matt Pocock skills, select
  relevant skills, load their instructions before editing,
  follow applicable workflows and report exactly which
  skills were used and why.

  Distinguish installed skills, automatically advertised
  skills and explicitly invokable skills. Absence from an
  advertised inventory does not establish unavailability.
  Explicitly attempt invocation of required skills through
  the supported mechanism when appropriate.

  Report actual invocation failures and unavailable
  capabilities. Do not claim skills were applied when
  their instructions were not obtained.

  Include scope, protected files, acceptance criteria,
  verification requirements and prohibition of unauthorized
  commits, pushes and unrelated changes.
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

### Historical implementation backlog (December 3, 2026)

This queue records approved development targets, not
authorization to implement multiple features together.
Changes remain separately scoped, verified and accepted.

### R7: Python-first vertical migration program

Status: Architecture direction approved. Migration and
qualification remain outstanding unless separately
verified and explicitly accepted.

Compression is the first complete reference migration.
Shared infrastructure is extracted when required by
that workflow and subsequently adopted by other actions.

| ID | Migration target |
|---|---|
| PY-01 | Complete Compression vertical migration |
| PY-02 | Shared source identity and protected inspection |
| PY-03 | Shared naming and destination allocation |
| PY-04 | Shared staging and atomic publication |
| PY-05 | Shared process ownership, progress and cancellation |
| PY-06 | Headless planning and approval boundaries |
| PY-07 | Resize |
| PY-08 | Convert |
| PY-09 | Rotate, Flip and Flop |
| PY-10 | Metadata and GPS processing |
| PY-11 | Rename and extension correction |
| PY-12 | Date processing and synchronization |
| PY-13 | Image composition and creation workflows |
| PY-14 | Retired: Resize and Send |
| PY-15 | Shared Recipe and ordinary processing services |
| PY-16 | Existing video orchestration; implemented and accepted in the native development environment |
| PY-17 | Remove superseded Bash implementations and adapters |
| PY-18 | Complete thin-launcher dispatcher architecture |

PY-02 through PY-06 are enabling work performed within
actual vertical migrations, not speculative infrastructure
projects that must all precede Compression.

Preserve the existing accepted Resize, Convert and
Compress planning and derivative publication
consolidation. Extend it rather than recreating it.

### Accepted transformation checkpoint (December 3, 2026)

Installed native acceptance has been reported for ordinary
Rotate, Flip and Flop workflows, including the following
UI and execution corrections:

- Corrected preserved-method dispatch for HDR rotation.
- Custom rotation angle initialized to 90 degrees.
- Concise transformation preview captions.
- Technical details collapsed by default in Review Changes.
- Higher-resolution selected-image comparison previews.
- Native row-aware review file-list sizing.

Installed testing exercised a mixed four-image Flop batch
containing two Samsung S24 HDR JPEGs, a Pixel Motion Photo
and a Pixel HDR JPEG. Both Samsung entries were classified
Ready; both Pixel entries were classified Partial.
The user reported successful operation and accepted the
tested workflow.

Earlier automated qualification remains applicable to the
specific supported HDR and Motion Photo representations.
Do not represent native Flop acceptance as exhaustive
qualification of every rotation, auxiliary container or
preservation combination.

Unsupported and corrupt representations remain fail-closed.
Further format expansion is separate compatibility work.

The next major architectural implementation is PY-01,
the complete Python-first Compression migration.

### PY-01: Compression reference migration

Status: Accepted on December 3, 2026. Implementation, focused
automated qualification, corrective engineering, dual-host installation
and native KDE/Dolphin user acceptance are complete (CMP-12).
Compression is the first accepted Python-first reference action.

Compression is temporarily restricted to create-only publication.
Overwrite originals remains visible but disabled. The controller,
planner and headless executor reject overwrite authorization.

Native acceptance confirmed ordinary JPEG processing, Motion Photo
blocking, mixed-format eligibility, accurate format identification,
compact blocked-selection settings and successful completion without
an additional results dialog.

Safe overwrite publication, auxiliary-content compression preservation,
inspection resource limits, large-batch performance and further shared
publication qualification remain separate deferred engineering work.

| ID | Deliverable |
|---|---|
| CMP-01 | Record existing behavioral and representative performance baselines |
| CMP-02 | Consolidate protected source inspection and identity |
| CMP-03 | Share compression settings and encoder option construction |
| CMP-04 | Implement headless approved-plan batch execution |
| CMP-05 | Reuse verified preview artifacts |
| CMP-06 | Adopt Python-owned staging and publication |
| CMP-07 | Integrate progress, cancellation and completion reporting |
| CMP-08 | Integrate existing settings and Review Changes interfaces |
| CMP-09 | Route Compression directly from Bash into Python |
| CMP-10 | Remove superseded Compression-specific shell processing |
| CMP-11 | Run focused correctness and comparative qualification |
| CMP-12 | Complete installed KDE/Dolphin acceptance |

Preserve JPEG, PNG, WebP and AVIF behavior, presets,
custom settings, Back navigation, destination changes,
approved source subsets, exact planned targets,
source-integrity guarantees and completion statistics.

Use existing CompressionOptions, ArtifactCache,
authoritative review plans and qualified publishers
where their contracts apply.

A missing preview artifact permits normal encoding.
An invalid artifact is not a cache miss and must not
silently permit processing.

The headless executor consumes the approved plan.
It does not allocate replacement filenames, change
settings or independently authorize publication.

Completion of this migration establishes the reference
architecture for subsequent ordinary actions.

### Historical integrated outstanding-work inventory

The following queue supplements the existing compatibility
campaigns and priorities below. Existing identifiers and
acceptance requirements remain authoritative.

| ID | Outstanding target |
|---|---|
| COR-01 | Samsung SEF HDR implemented; native Flop accepted; remaining rotation variants require targeted qualification |
| COR-02 | Qualified Pixel HDR layouts implemented; native workflow accepted; remaining unusual representations separate |
| COR-03 | Qualified Motion Photo layouts implemented; native Flop accepted; remaining layout expansion separate |
| COR-04 | Expanded gain-side metadata support implemented; remaining representations require targeted qualification |
| COR-05 | Native HEIC auxiliary-content preservation |
| COR-06 | Reliably linked Apple Live Photo handling |
| COR-07 | Lossless JPEG installer and acceptance reconciliation |
| COR-08 | PSD-derived JPEG content-format recognition investigation |
| COR-09 | Remaining filesystem and publication compatibility under FS-01 |
| COR-10 | Shared Ready, Partial and Blocked preservation classification |
| UI-01 | Convert large-batch spacing and scrolling defect, observed with 655 images |
| UI-02 | Large-selection responsiveness and readable presentation |
| UI-03 | Shared Review Changes navigation and approval behavior |
| UI-04 | Shared preview lifecycle and stale-result rejection |
| UI-05 | Shared native dialog layout and geometry behavior |
| UI-06 | Applicable window and splitter persistence |
| UI-07 | Concise blocked-item summaries and detailed diagnostics |
| UI-08 | Shared progress and completion presentation |
| UI-09 | Metadata Browser, Compare and Editor acceptance reconciliation |
| UI-10 | Shared GPS viewer and editor integration |
| UI-11 | Watermark workflow and UI improvements |
| UI-12 | Cross-environment native visual regression qualification |
| META-01 | Shared protected metadata inspection |
| META-02 | Metadata interface integration and acceptance reconciliation |
| META-03 | Browser View on map |
| META-04 | Editor View/Edit GPS and Add GPS location |
| META-05 | Combined metadata Review Changes |
| META-06 | Separately approved transactional metadata writing |
| META-07 | RAW and sidecar writing qualification |
| META-08 | Approved batch metadata writing |
| QA-01 | Reconcile outstanding R7 regression evidence |
| QA-02 | Complete FS-01 compatibility qualification |
| QA-03 | Complete UI-C graphical qualification |
| QA-04 | Verify installation inventory throughout migration |
| QA-05 | Clean installation and uninstallation qualification |
| QA-06 | Cross-workflow source-integrity regression |
| QA-07 | Collision and changed-source regression |
| QA-08 | Cancellation and partial-result regression |
| QA-09 | Documentation and User Guide reconciliation |
| QA-10 | Final installed release acceptance |

Reconcile the current implementation and acceptance
status of each item before scheduling work. An item
listed for reconciliation is not necessarily unimplemented.

### Historical system-wide performance inventory

Major optimization is deferred until the shared Python
architecture is sufficiently consolidated.

| ID | Performance target |
|---|---|
| PERF-01 | Repeatable per-action and shared-service baselines |
| PERF-02 | Interpreter and external process startup overhead |
| PERF-03 | Redundant ImageMagick and ExifTool invocations |
| PERF-04 | Qualified source inspection reuse |
| PERF-05 | Verified preview artifact reuse |
| PERF-06 | Bounded caches and invalidation |
| PERF-07 | Unnecessary image decoding |
| PERF-08 | Unnecessary copying and temporary files |
| PERF-09 | Bounded parallel execution |
| PERF-10 | Large-batch UI model and layout overhead |
| PERF-11 | Cancellation latency |
| PERF-12 | Peak memory and scratch-space consumption |
| PERF-13 | Qualified codec and native library alternatives |
| PERF-14 | Cross-version performance comparison |

Existing accepted optimizations remain protected.

Use representative single-image and large-batch
measurements during migration. Include the observed
655-image UI regression case where applicable.

### Historical architecture quality inventory

Apply these investigations within vertical migrations
and the final architecture qualification campaign.

| ID | Architectural target |
|---|---|
| ARCH-01 | Duplicated domain knowledge |
| ARCH-02 | Unnecessary module coupling |
| ARCH-03 | Explicit public interfaces |
| ARCH-04 | Headless processing boundaries |
| ARCH-05 | Deletion test and abstraction review |
| ARCH-06 | Unreachable and obsolete runtime code |
| ARCH-07 | Superseded compatibility interfaces |
| ARCH-08 | Dependency consolidation |
| ARCH-09 | Standard-library adoption |
| ARCH-10 | Unnecessary shell pipelines and utilities |
| ARCH-11 | Incremental internal Python package organization |
| ARCH-12 | Redundant tests without loss of behavioral coverage |
| ARCH-13 | Architecture and implementation reconciliation |
| ARCH-14 | Independent vertical migration review |

### Accepted and deferred scope

- Icon Generator acceptance and SVG conversion visual
  compatibility have been explicitly accepted. Do not
  reopen their original implementation milestones.
  Shared-component migrations still require applicable
  regression qualification.
- GPU worker integration is shelved.
- CSV metadata import remains deferred.
- Broader video processing and video metadata features
  remain deferred.
- Advanced Recipe schema and exchange improvements
  remain separate future work.
- Metadata writing requires its established separate
  implementation authorization.

The backlog records engineering targets. It does not
authorize overlapping implementations or unrelated work.

### Cross-cutting compatibility campaign

Approved December 2, 2026. These requirements apply to
subsequent implementation and architecture consolidation.
They do not constitute evidence that every existing workflow
already complies.

**FS-01: Filesystem alias compatibility**

- FS-01A: Recipe and Web Export directory alias support.
  Native Web Export verification and logical
  destination presentation accepted. Automated regression
  reconciliation and additional-environment qualification were open at this checkpoint.
- FS-01B: Shared destination validation and presentation.
  Web Export's logical path and concise destination label
  accepted in the native environment. Qualify remaining consumers before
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
  presentation exercised in the native environment; broader qualification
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
- Perform focused widget tests and actual native Dolphin
  acceptance incrementally, one workflow at a time.
- Preserve approved Recipe behavior as a regression baseline.

**Priority 2: Samsung Galaxy S24 SEF HDR compatibility**

Status: Implemented in shared preservation engine and ordinary
Rotate/Flip workflows; qualified on temporary derivatives of both
real S24 originals; native Dolphin acceptance pending.

- Both S24 originals have verified SEF v107 directories
  with six records per source (`20261202_153615.jpg`,
  `20261202_153617.jpg`).
- Lossless (`flip_h`, `rotate_270`) and full-frame re-encoding
  fallback (`rotate_90`, `rotate_180`, `flip_v`) with Partial
  disclosure are implemented and automatically qualified.
- Additional native Dolphin qualification was open at this checkpoint.

**Priority 3: Older Pixel HDR, dual ISO/XMP and Motion Photo compatibility**

Status: Implemented in shared preservation engine and ordinary
Rotate/Flip workflows; qualified on synthetic and real temporary
derivatives; native Dolphin acceptance pending.

- Flexible 2-image MPF layouts, attribute and child-element
  `Container:Directory` XMP, ISO 21496-1 rational quantization
  tolerance, single-channel ISO-precedence XMP reconciliation
  with Partial disclosure, minimal gain-side `ExifVersion`/`MPF`
  relocation, benign 2-byte APP11, Extended XMP, legacy
  `MicroVideoOffset`, modern Motion Photos, alternative ordering
  and declared `Item:Padding` are implemented.
- Multi-image Portrait/depth MPF, multi-channel ISO/XMP conflicts,
  detached/stale MPF headers, `aecDebug` trailers and aspect
  mismatches remain fail-closed Blocked.
- Additional native Dolphin qualification was open at this checkpoint.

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

### December 7, 2026: Consolidation qualification status

The C01 through C16 implementation campaign has completed
its planned structural migration and targeted optimization
work. This is an implementation checkpoint, not a release
or installed acceptance declaration.

Runtime accounting includes Python files under src/bin and
the kim_all dispatcher. The original baseline was 124,450
lines, the campaign peak was 125,286, and the C16 closing
inventory contains 124,898 lines. Net growth is 448 lines,
approximately 0.36 percent of the original baseline.

The dispatcher decreased from 7,101 to 4,590 lines.
New shared composition implementation accounts for much of
the corresponding Python growth.

| Area | Disposition |
|---|---|
| Composition controller migration | Implemented; focused qualification |
| Shared review and destination behavior | Implemented; focused qualification |
| Protected metadata and GPS infrastructure | Implemented; focused qualification |
| Settings preference consolidation | Implemented; differential qualification |
| Slideshow determinate encoding progress | Implemented; real encoder and offscreen Qt qualification |
| GIF/APNG/Slideshow inspection reuse | Implemented; real rendering qualification |
| Installed KDE/Dolphin behavior | Pending acceptance |
| Comprehensive regression campaign | Pending reconciliation |

### Remaining consolidation qualification debt

The following items are not waived by focused qualification.

| ID | Outstanding qualification or correction |
|---|---|
| C17-Q01 | Reconcile six baseline Settings integration failures and selective checkpoint restoration coverage |
| C17-Q02 | Reconcile two legacy Compression navigation and geometry assertions |
| C17-Q03 | Reconcile four legacy Slideshow test contracts, including dispatcher ordering, dependency failure and cancellation |
| C17-Q04 | Qualify Live Photo behavior after shared identity-helper adoption |
| C17-Q05 | Resolve or explicitly classify heterogeneous GIF frame geometry |
| C17-Q06 | Verify Collage shuffle invalidates approval and requires renewed review |
| C17-Q07 | Verify installed Gallery resources and self-contained publication |
| C17-Q08 | Reconcile headless composition CLI review-policy exceptions and graphical Collage routing |
| C17-Q09 | Qualify actual PSD-normalized input after same-path animation inspection reuse |
| C17-Q10 | Complete graphical cancellation and publication-failure qualification |
| C17-Q11 | Verify complete installation inventory, clean installation and uninstallation |
| C17-Q12 | Complete installed KDE/Dolphin testing and obtain explicit acceptance |
| C17-Q13 | Reconcile superseded Bash-specific test fixtures without weakening substantive assertions |

The six Settings failures reproduced identically before and
after Settings consolidation. This establishes baseline test
debt, not a comprehensive guarantee that Settings is free of
defects.

Legacy Slideshow adapter failures occurred before production
encoding. Independent real-tool rendering and publication
passed, but do not replace dispatcher-specific qualification.

Previously identified large-selection, preservation-format,
filesystem and metadata integration requirements remain
authoritative. This checkpoint does not close unrelated
backlog items or authorize deferred features.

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

PDF Pages and PDF Extract use `kim_pdf_pages.py` for protected
PDF input, bounded Poppler execution, cancellation, directory
identity checks, private staging and collision-safe publication.
PDF Extract lists embedded images once per selected page range
and reuses the shared selection, destination and selected-output
preview controls. Review presents the selected logical directory
spelling, while planning and publication bind its canonical
target and directory identity. The NA14 alias presentation
correction is implemented but awaits native confirmation.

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

GIF and APNG creation are distinct supported composition
outputs. APNG creation validates frame geometry, timing, loop
settings, container structure and complete decoding.

APNG creation support does not authorize arbitrary APNG
transformations or flattening existing animated PNG sources
into ordinary still-image inputs.

Broader video metadata work remains separately deferred.

### Progress and process ownership

Reuse established job accounting, cancellation and owned
process-group termination.

`kim_process.py` supplies ordinary cancellable process
execution and bounded binary output capture. Owned-process
cleanup is shared across these capture strategies while
preserving their distinct output and timeout contracts.

Slideshow encoding reports actual FFmpeg media progress from
an invocation-owned private progress file through the existing
process polling interface. Progress is monotonic and reaches
100 percent only after successful encoding.

Container verification, complete decoding and publication
remain separate execution stages. Encoder completion alone
does not establish verified or published output.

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

The current runtime inventory requires ImageMagick 7 `magick`;
shared raster inspection invokes `magick identify`, without a
standalone `identify` executable requirement. Pandoc is a
maintainer HTML-manual generation tool, not a runtime action
dependency; installation can use the prebuilt manual without it.
The former selection-identity process interface is retired;
current admission uses the active Python planning contract.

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
- A12-008 MUST perform installed graphical acceptance in the
  designated local KDE Plasma 6 and Dolphin environment for
  runtime and UI changes. Additional testing environments
  require explicit approval.
- A12-009 MUST obtain explicit user acceptance before
  closing implementation milestones.
- A12-010 MUST distinguish component benchmarks from
  actual installed end-to-end behavior.

Standard live qualification:

1. Inspect the complete local working-tree Git status.
2. Verify the intended changes and preserve unrelated work.
3. Run bash install.sh from the authoritative working tree.
4. Run kbuildsycoca6 in the native acceptance environment.
5. Open Dolphin in that environment.
6. Test the actual affected installed workflow.
7. Obtain explicit user acceptance.

Do not synchronize, install or execute on additional
systems without explicit authorization.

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


### Superseded internal interface removal

Internal backwards compatibility is not a migration requirement.
Migrate runtime consumers and tests to authoritative interfaces,
then delete superseded adapters, aliases, serialized transports,
duplicate implementations and unreachable branches.

Tests preserve functional and safety contracts rather than obsolete
implementation details. A test-only consumer does not justify
retaining a superseded runtime interface.

Dead-code removal requires consumer inventory and focused
qualification. Accepted behavior and source-integrity guarantees
remain protected.

PY-01C removes the superseded Compression planning, review,
artifact staging and completion transports. Compression uses
native structured outcomes and canonical approved-plan identities.

Create-only publication remains mandatory until safe overwrite
publication is independently approved and qualified.


### PY-01C accepted consolidation checkpoint

Accepted December 3, 2026, following focused automated
qualification, installation in two local test environments, and
native KDE/Dolphin user acceptance.

Removed obsolete internal Compression planning, review,
completion and artifact staging interfaces. Removed legacy
settings serialization, compatibility aliases, unreachable
overwrite implementation and duplicated timestamp transport.
Preview and execution consume canonical structured identities.

Tests were migrated to authoritative interfaces, including
the actual production encoder callable. Obsolete interfaces
are not retained solely to satisfy historical tests.

Measured runtime footprint across the affected modules:

| Metric | Lines |
|---|---:|
| Before PY-01 | 25272 |
| Accepted PY-01 | 26195 |
| Accepted PY-01C | 25785 |
| Runtime lines removed by PY-01C | 410 |
| Remaining net growth since pre-PY-01 | 513 |

PY-01C recovered 44.42% of the original net
PY-01 runtime growth.

Accepted Compression behavior, protected source reads,
mandatory Review Changes, create-only publication,
destination selection, Back navigation and cancellation
remain protected.

### PY-01D: Compression infrastructure and performance

Status: Next approved engineering campaign.

Objectives:

- Eliminate redundant eligibility inspection while preserving
  identity verification at execution and publication boundaries.
- Reduce unnecessary ExifTool and ImageMagick subprocesses.
- Improve large-selection planning responsiveness.
- Consolidate source identity ownership.
- Identify reusable progress and cancellation infrastructure.
- Consolidate equivalent output verification and staging contracts.
- Remove remaining proven dead code and unnecessary dependencies.
- Measure subprocess counts, elapsed time, memory and runtime footprint.
- Preserve accepted native workflows and source-integrity guarantees.

Use measured before-and-after evidence. Do not claim performance
improvements solely from implementation changes.

Do not introduce speculative abstractions or retain superseded
internal interfaces for backwards compatibility.

Safe overwrite publication remains a separate deferred feature.


### PY-01D shared infrastructure ownership

Approved December 3, 2026.

Operation-specific controllers retain operation-specific names.
Reusable source inspection, identity, artifact caching, preview
orchestration, progress, cancellation, staging and publication
services use operation-neutral names and ownership.

Extract shared responsibilities into existing suitable infrastructure
where possible. Do not merely rename operation-specific modules or
introduce speculative framework abstractions.

Compression dispatches directly into its Python controller without
the obsolete Bash selection-filtering pass. Python remains the
authoritative selection-validation and PDF-exclusion boundary.

Initial JPEG inspection eliminates the redundant ExifTool subprocess
for content-identified JPEG sources. Protected identity verification,
full auxiliary-content classification and fail-closed behavior remain
mandatory.

In the development environment, the synthetic 100-image JPEG benchmark measured median
inspection time of 9.132 seconds before optimization and 0.478 seconds
after optimization, a 94.77 percent reduction across three rounds.
Inspection subprocesses decreased from 200 to 100.

The benchmark does not establish native dialog startup latency or
full-workflow performance. Native large-batch startup qualification
remains outstanding.

Shared source identity, artifact and preview infrastructure,
and batch execution ownership are the next consolidation targets.


### Compression invocation lifecycle

Interactive Compression presents Settings before expensive
filesystem validation and content inspection.

The selection worker owns protected source collection,
duplicate physical-file validation, PDF exclusion and
eligibility inspection. A fatal selection-validation error
must not authorize any output.

The Settings dialog and its inspection results remain owned by
the invocation across Review Changes and Back navigation.
Changing encoder settings does not require repeating source
content inspection.

Source identity validation remains mandatory before approval,
encoding and publication. Changed sources fail closed.

Native startup latency and Back navigation acceptance remain
pending.


### Demand-driven Compression preview lifecycle

Mandatory plan validation and optional visual preview rendering
are distinct responsibilities.

Every eligible source retains an authoritative identity and
planned output. Apply requires a valid complete plan with no
blocked entries or unresolved destination changes.

Visual previews are generated for the selected row rather than
requiring every image to be encoded before approval.

Stale preview requests are cancelled. Invocation-private cached
previews and retained encoded artifacts may be reused only
under matching source identities and encoder settings.

Final execution retains independent eligibility validation,
verified artifact staging, full output verification, collision
protection and atomic publication.

Artifact cache accounting uses a running byte total under
single-writer invocation ownership. The cache remains bounded.

Shared source identity helpers belong to kim_process rather
than an operation-specific artifact module.

JPEG auxiliary diagnostics distinguish recognized metadata and
trailer signatures from unidentified trailing data. Unknown
trailers remain blocked pending preservation qualification.

Native acceptance remains pending.


### Shared original-image cache

Original-image caching belongs to kim_image_cache, an
operation-neutral module independent of Compression settings,
destination selection and publication authorization.

The cache stores bounded QImage representations keyed by
source path and verified source identity. Protected reads,
identity checks and memory limits remain mandatory.

Settings and Review Changes share the invocation's original
cache. Smaller inventory thumbnails derive from the same
cached original representation used for visual comparison.

Planned Compression previews retain their operation-specific
encoder settings and verified artifact lifecycle.

The shared original-image cache is a candidate for adoption
by subsequent Resize, Convert and transformation migrations.
No compatibility implementation is retained.

Native acceptance remains pending.


### Compression startup qualification and KDE-001

Compression startup qualification on December 3, 2026:

| Environment | Selected images | Time to first Qt paint |
| --- | ---: | ---: |
| Secondary test environment, synthetic, offscreen | 500 | 0.3268 seconds |
| Secondary test environment, synthetic, offscreen | 1000 | 0.3671 seconds |
| Native Dolphin invocation | Approximately 884 | 0.3601 seconds from dispatcher entry |
| Direct native invocation | 1533 | 0.4391 seconds including process creation |

A minimal Dolphin service-menu diagnostic received 1533
selected files but exhibited substantial launch delay and
temporary Dolphin unresponsiveness without importing KIMng
or inspecting images.

Direct invocation of the installed Compression dispatcher
with the identical selection reached first paint in less
than half a second.

KDE-001: Large-selection Dolphin service-menu invocation latency.

Status: outstanding external integration investigation.
The exact upstream cause has not been established.

The user accepted separating this apparent KDE bottleneck
from Compression application initialization.

Do not impose arbitrary batch limits or introduce speculative
Compression optimizations to address this external delay.

Temporary startup diagnostics were removed during Campaign A.
The measured qualification evidence remains recorded above.


### Compression invocation cache ownership

The Compression controller owns one PreviewCache instance
within its private invocation workspace.

Review Changes sessions and selected-row workers borrow
that cache across Back navigation, destination changes
and subsequent review construction.

Artifact cache accounting remains attached to the same
invocation-owned instance. Final execution borrows that
artifact cache without reconstructing its inventory.

Final staging independently validates source identity,
artifact manifests, length, digest and output integrity.

Original-image caching coordinates concurrent requests for
identical source identities. Inventory thumbnail loading
defers active worker-owned decodes.

CompressionOptions provides format-specific encoding
identity. Complete preview and artifact key migration
remains outstanding until every consumer is migrated
and qualified together.

KDE-001 remains an outstanding external integration
investigation. Compression first-paint performance has
already been qualified independently.

Native acceptance of the consolidated implementation
remains pending.


### Format-specific Compression cache identity

Planned preview and retained artifact keys share a versioned
encoding identity based on the absolute source path, verified
source identity, actual inspected format and relevant encoder
settings.

Changes to another format's controls do not invalidate
matching planned previews or retained encoded artifacts.

Original-image representations remain independent of all
encoding settings.

Successful preview eligibility inspections are reused within
the private invocation when the complete source identity
matches. Failed or interrupted inspections are not accepted
as successful inspections.

Final execution retains independent eligibility inspection,
verified artifact staging, full staged-output verification
and collision-safe publication.

Artifact retention and staging require the verified coder
explicitly. Filename extension inference and obsolete
signature adapters are prohibited.

Invalid cached display thumbnails may be regenerated.
Artifact integrity failures remain fail-closed.

KDE-001 remains a separate outstanding integration issue.

Native acceptance remains pending.


### Verified Compression inspection lifecycle

Successful native Settings inspections are represented by
immutable VerifiedCompressionSource records bound to the
absolute source path and complete source identity.

The invocation-owned preview cache consumes those records
rather than repeating successful eligibility inspection.

Final execution may consume the same invocation-qualified
inspection records. When no qualified record is available,
it performs independent eligibility inspection.

A record is not publication authorization. Source identity,
approved plan, destination collision, staging, artifact
manifest, artifact digest and final encoded-output checks
remain mandatory.

Visual preview resource limits remain independent of
Compression eligibility.

Format-specific preview and artifact identities share the
same encoder-settings contract. Original-image cache
identity remains independent of encoder settings.

Existing shared publication primitives remain the
authoritative publication implementation. Further generic
artifact or job abstractions require a demonstrated second
operation consumer rather than speculative extraction.

Compression infrastructure consolidation is ready for
combined native acceptance after focused qualification.

KDE-001 remains a separate outstanding integration issue.

JPEG auxiliary-content qualification and transactional
overwrite support remain separate approved campaigns.


### Compression acceptance and PY-02 Convert migration

December 3, 2026: native Compression behavior accepted.

The Python-first Compression workflow establishes the
reference implementation for the ordinary image action
migration, including responsive source inspection,
invocation-owned caches, format-specific encoding identity,
demand-driven previews, retained settings, mandatory review,
cancellation and verified derivative publication.

The next ordinary image action migration is PY-02 Convert.

Convert supplies the second production consumer needed
to justify extracting operation-neutral infrastructure.

The migration must preserve accepted Compression behavior
while sharing appropriate inspection, inventory, preview,
artifact, review, navigation, progress and publication
components with Convert.

Conversion-specific format compatibility, metadata,
animation, transparency and color-management policies
remain operation-specific.

Obsolete internal orchestration and interfaces must be
removed after their consumers are migrated.

Additional JPEG auxiliary-content compatibility,
transactional overwrite support and broader performance
qualification remain deferred, not cancelled.

KDE-001 remains a separate upstream integration issue.

Do not initiate another standalone Compression
consolidation campaign before PY-02.


### PY-02 ordinary conversion encoding boundary

Ordinary Convert encoding is moving into the existing
headless image encoding module.

The staged conversion encoder does not select destination
filenames, approve plans or publish outputs.

The current Convert dispatcher retains its existing
specialized format handling, metadata and ICC validation,
animation validation, destination guards and publication.

The headless encoding boundary is intended for subsequent
shared demand-driven preview consumption. Preview rendering
must not independently reconstruct encoder policies.

Full Python-first Convert orchestration and shared preview
artifact retention remain outstanding until the specialized
conversion paths are migrated and qualified.


### PY-02 accepted Convert checkpoint

December 3, 2026.

Accepted changes:

- Shared Compress and Convert Settings inventory.
- Protected progressive source inspection.
- Visible-row thumbnail loading and original-image caching.
- Inline, initially collapsed inspection details.
- Last-selected conversion output format preference.
- Shared contextual JPEG help controls.
- Improved Convert Review Changes inventory layout.
- Consolidated conversion warnings.
- Ordinary cancellation returns directly to Dolphin.
- Ordinary staged conversion encoding boundary in Python.

Remaining implementation:

- Shared demand-driven Original and Planned previews.
- Shared verified encoded-artifact retention and reuse.
- Invocation-owned Convert settings and inspection state.
- In-process Back navigation.
- Python-first conversion execution and progress.
- Migration of specialized conversion policies.
- Removal of superseded internal shell orchestration.

Preserve the accepted Compress implementation.

The remaining migration should use existing shared
publication primitives and establish operation-neutral
infrastructure only where both operations consume it.


### PY-02 protected encoding and comparison storage

The ordinary staged conversion encoder supports explicitly
identity-bound descriptor reads, caller-provided resource
limits, timeout and private temporary-directory settings.

Protected encoding never falls back to reopening the
source filename.

The comparison cache separates operation-specific inspection,
encoding and optional artifact retention from common original
thumbnail lookup, comparison rendering, cache accounting and
private scratch storage.

Compression remains the qualified consumer of that storage
boundary until Convert's comparison controller is integrated.

Display previews are not authorization to publish.
Conversion-specific ICC, metadata, frame, destination and
publication validation remain mandatory.

Specialized conversion paths are not replaced by an ordinary
still-image preview encoder.


### PY-02 Convert comparison integration

The Convert comparison implementation shares the existing
comparison cache rendering and storage boundary. The accepted
Convert review is inventory-only and does not construct or
execute the comparison component.

The Convert review planner supplies inspected source
format, dimensions and animation characteristics.

Ordinary single-frame planned previews use the existing
protected staged conversion encoder with explicit resource
limits and source identity checks.

The selected reviewed entry is resolved through its
existing table entry role. Selection changes invalidate
obsolete worker results. Comparison storage and workers
are invocation-private and cleaned up on review closure.

Preview availability is independent of conversion approval.
Specialized and unqualified preview paths report explicit
unavailability rather than fabricate a result.

Conversion artifacts are not yet retained for final
publication. The existing conversion validation and
publication paths remain authoritative.


### PY-02 retained custom Convert workflow

Historical migration checkpoint. References below to shell-based
Convert execution describe the implementation at the time of
this checkpoint. The former shell Convert controller has since
been retired. Current Convert execution uses the direct Python
controller and shared verified encoding infrastructure.

Custom Convert Settings and mandatory Review Changes
share a single Python-controlled invocation.

Back retains the actual Settings instance, image inventory,
completed inspection results and user-selected controls.

Successful source observations from Review Changes remain
bound to the existing conversion inspection cache keys.
Destination allocation and approval validation still run
for each newly constructed review.

Changed source identities trigger renewed inspection.
Approved conversion execution retains the existing
publication guard and specialized format-validation paths.

Preset Convert retains mandatory Review Changes.

The legacy recursive Settings reconstruction is removed
from custom Convert orchestration. The remaining shell
execution implementation is not replaced by this milestone.

Convert remains inventory-only. The shared comparison,
protected encoding and cache architecture is preserved.


### PY-02 verified ordinary conversion execution

The ordinary conversion encoder has a headless verified
execution boundary for single-frame JPEG, PNG and BMP.

The boundary uses protected source descriptors, source
identity checks, explicit encoding parameters, full
encoded-image decoding, format and dimension verification,
frame-count checks and applicable ICC retention checks.

Animated PNG is excluded from ordinary still-image handling.

The caller retains ownership of staging, approval guards
and publication.

The existing independent shell validation remains during
migration qualification. Specialized conversion paths
remain unchanged.

This milestone does not introduce pre-approval encoding,
restore the hidden comparison panel or modify Compression.

The final Python-first controller migration must consume
the same verified operation in-process and remove duplicate
shell validation only after establishing equivalent
production behavior.


### Convert destination-only replanning

Convert retains existing review inventory rows, thumbnail
references and successfully qualified source inspection
observations when the destination changes.

Convert and Web Export consume the same progressive
review inventory reuse mechanism.

Successful encoder registry observations are retained
within the unchanged conversion inspection context.

Destination allocation and collision checks are repeated
without rereading unchanged, successfully inspected sources.

Changed source identities require renewed inspection.
Destination edits invalidate approval immediately.



### Shared destination review lifecycle

Convert, Compress and Web Export consume the common
DestinationReviewLifecycle in kim_review_ui.py. Compatible
Resize, extension-correction and composition review controls
reuse the applicable shared destination infrastructure.

Rotate, Flip and Flop retain their specialized review
reconstruction and plan verification while sharing compatible
destination selection and transformation review helpers.

The lifecycle owns destination edit invalidation,
debounced submission, validated-directory dispatch,
safe duplicate-submission handling and timer shutdown.

An explicit submission of the current directory can require
fresh source and destination validation. A rejected synchronous
submission retains the last adopted destination, invalidates
approval and permits a retry. Failed validation must not
silently restore Apply authority.

DestinationControls retains native directory selection
and shared-directory validation.

Convert and Web Export retain their existing progressive
inventory reuse and operation-specific inspection caches.

Compression retains its existing reviewed-plan,
inspection, preview and encoded-artifact caches.

Compression replans destination changes in the existing
review instance, retaining valid source observations,
comparison results and encoded artifacts.

Source validation, collision checks, eligibility and
final approval remain mandatory.


### Shared destination lifecycle: retained Compression review

Compression no longer closes Review Changes and returns
an intermediate directory-change outcome when its output
destination changes.

The retained Compression review invokes its existing
authoritative planner through an in-process callback.
Existing source eligibility, identity verification,
destination allocation and publication policies remain
authoritative.

Destination-only replanning retains the current review,
table items, selected row, thumbnails, comparison canvases,
measured encoded sizes and artifact cache.

Preview results are retained only for unchanged source
identities and eligibility.

Convert, Compress and Web Export consume the shared
destination editing and approval invalidation lifecycle.

All three retain their review dialog across destination
changes. Operation-specific planning and encoding remain
separate.

No pre-approval encoding is introduced in Convert.
The accepted inventory-only Convert presentation and
underlying comparison architecture remain unchanged.


### Shared ordinary-action inventory presentation

Convert and Web Export consume the same progressive
inventory presentation in PreviewView.

Their column configuration, resizing policies and initial
dialog dimensions are shared.

Operation-specific recipe information and conversion
impact details remain extensions of the common review.

The existing shared destination lifecycle and retained
inspection caches remain unchanged.


### Shared ordinary-action reporting policy

Historical migration checkpoint. References below to shell-based
Convert execution describe the implementation at the time of
this checkpoint. The former shell Convert controller has since
been retired. Current Convert execution uses the direct Python
controller and shared verified encoding infrastructure.

The actionable-result policy in kim_job.py separates
complete batch accounting from the decision to display
a result dialog.

Web Export and Compression consume this common policy.

Ordinary success, ordinary cancellation, previously
reviewed exclusions and unprocessed items do not
independently trigger a completion dialog.

Actual failures, execution errors and publication
warnings retain actionable result reporting.

Existing successful derivatives remain published when
a subsequent operation is cancelled.

Convert retains equivalent error-only completion behavior
in its current shell execution controller. Migration to
the shared Python reporting policy remains outstanding.

The obsolete publish_reviewed_conversion compatibility
wrapper has been removed. Tests and production callers
use publish_reviewed_derivative directly.


### Shared adaptive image review geometry

The remember_image_review_size helper in kim_review_ui.py
provides initial content-aware geometry and persisted
window dimensions for Convert, Compress and Web Export.

These consumers no longer supply independent fixed
default pixel dimensions.

Other review workflows retain their existing geometry
contracts until independently migrated.


### Consolidation campaign: execution primitives

The native cancellable job progress widget is owned by
kim_job.py. Compression, Web Export and Recipe execution
consume this existing widget through its common factory.

Cancellation requests are idempotent. Dialog completion
waits for worker termination.

The common protected image encoder in kim_image_encoding.py
owns protected descriptor opening, source identity checks,
encoder invocation and post-encoding source verification.

Convert and Compression supply their own encoding parameters
and preservation policies to this common primitive.

Common still-image verification performs full staged-image
decoding and checks format, dimensions and frame count.
Compression retains exact coder requirements. Convert
permits its established format-class aliases.

Convert no longer constructs an unused hidden comparison
widget or private comparison workspace. The existing
comparison implementation, workers and cache infrastructure
remain available.

The existing Convert shell execution path, specialized
format policies, and Recipe-specific execution orchestration
remain pending subsequent consolidation.


### Consolidation campaign: destination reservation

The common reserve_numbered_destination primitive in
kim_destination.py owns occupied-candidate detection,
physical-key reservation and cancellation checkpoints.

Convert and Compression consume this primitive through
their existing create-only derivative allocator.

Web Export and Recipe execution consume the same primitive
through their reviewed-output allocator.

Operation-specific naming, directory binding, supported
missing-directory semantics and output approval records
remain with their respective planners.

Existing overwrite, rename and sequential naming semantics
remain separate from ordinary create-only allocation.

All publication continues to use the exact approved target.
Late collisions never authorize silent renumbering.

Recipe source identity observations use the common
kim_process.source_token representation.

Destination restoration reuses the authoritative replan
callback instead of maintaining a separate planning path.


The private Convert resume transport has been removed.
Back navigation retains the existing Python Settings
instance rather than restarting the shell dispatcher.


### Consolidation campaign: consumer and interface cleanup

Icon Generator, Recipe execution, Compression and Web Export
consume the common native job progress factory.

All remaining consumers of the removed Recipe-specific
progress widget have migrated to the shared implementation.

Recipe and Icon Generator source identity checks consume
kim_process.source_token directly. The redundant Recipe
identity wrapper has been removed.

The obsolete private Convert resume argument and its
generic dialog restoration implementation have been removed.

Verified ordinary conversion inspection reuses the common
protected process invocation primitive for header inspection
and ICC extraction.

Operation-specific encoding policies, publication guards
and specialized conversion validation remain authoritative.

Convert remains inventory-only. Its existing comparison
implementation is preserved without runtime allocation.


### Consolidation campaign: qualified Python Convert execution

Historical migration checkpoint. References below to shell-based
Convert execution describe the implementation at the time of
this checkpoint. The former shell Convert controller has since
been retired. Current Convert execution uses the direct Python
controller and shared verified encoding infrastructure.

Reviewed single-frame JPEG, PNG and BMP conversion batches
can execute directly through the approved Python plan.

The Python executor uses the approved source identities,
qualified review observations, common protected encoding,
full staged-output verification and existing reviewed
derivative publisher.

Destination-local staging is private and cleaned after
each operation.

Ordinary execution no longer requires the shell's
per-image inspection and encoder interpreter startup
for admitted batches.

The common job progress worker lifecycle owns startup,
cancellation, completion and orderly worker termination.
Compression and qualified ordinary Convert consume it.

Specialized and mixed unqualified batches retain their
existing execution path. Admission refusal occurs before
publication. A Python execution failure or cancellation
never restarts the same batch through the shell executor.

The shell implementation remains necessary for those
unmigrated specialized and non-reviewed execution paths.

No conversion comparison rendering is introduced.


### Qualified Python Convert execution: acceptance correction

Native acceptance exposed ICC-retention failures in the
new ordinary conversion executor.

The corrected Python batch executor is enabled for
qualified ordinary reviewed conversions.

The shared encoder retains the exact source ICC profile
in private staging when the encoder does not retain it
automatically. Profile equality and full decoding of the
final staged output remain mandatory.

The shared progress widget uses font-relative minimum
geometry. The candidate Python executor uses the compact
image-count and processing-stage presentation and the
existing structured batch-result dialog.

Native acceptance of the corrected executor remains pending.


### Shared execution progress and accounting

Historical migration checkpoint. References below to shell-based
Convert execution describe the implementation at the time of
this checkpoint. The former shell Convert controller has since
been retired. Current Convert execution uses the direct Python
controller and shared verified encoding infrastructure.

Compression, Web Export and qualified Python-first Convert
consume the common native progress widget, JobStatus
representation, structured rendering method and
run_progress_worker lifecycle in kim_job.py.

Operation-specific workers provide processing stages and
execution results. Shared presentation does not determine
publication success.

Other progress consumers retain their operation-specific
presentation where appropriate.

The accepted Python Convert execution route, protected
encoding, ICC retention, staging and publication safeguards
are unchanged.

Specialized Convert execution retains its existing controller
pending migration.


### Common batch progress and result accounting

Qualified ordinary Convert, Compression and Web Export
consume BatchProgressController in kim_job.py.

The controller owns JobStatus updates, common progress
rendering, cancellation presentation and worker lifecycle.

Operation-specific workers remain responsible for execution,
staging, validation and publication. Typed operation results
are translated only at the presentation boundary.

Convert and Web Export consume the common build_batch_result
function. Their separate structured result implementations
have been removed.

Compression retains its additional measured-size statistics.

The ordinary success and cancellation reporting policy
remains unchanged. Actual failures and durability warnings
remain visible through structured diagnostic results.


### Common protected image observations

kim_image_encoding.py owns strict decoded-image records,
identity-bound header inspection and exact protected
ICC extraction.

The verified ordinary Convert encoder consumes these
common observations instead of maintaining a private
header parser and protected subprocess implementation.

The Python batch admission boundary and verified encoder
consume the same explicit qualified-format contract.

Encoder availability alone does not establish format
qualification. Additional formats must preserve their
required image, container, color and metadata semantics.

JPEG 2000, animated formats, SVG, PSD and PDF retain their
existing specialized requirements until those contracts
are migrated and verified.

The accepted ordinary Python executor remains enabled.
No additional format is admitted by this extraction alone.


### Expanded ordinary still-image execution

Historical migration checkpoint. References below to shell-based
Convert execution describe the implementation at the time of
this checkpoint. The former shell Convert controller has since
been retired. Current Convert execution uses the direct Python
controller and shared verified encoding infrastructure.

The Python ordinary conversion contract includes JPEG,
PNG, BMP, TIFF and WebP single-frame images.

Source and final-output container checks reject animated
PNG and WebP independently of decoded frame counts.

New TIFF and WebP destinations require exact automatic
ICC retention. No corrective source-profile assignment
is performed for those destination formats.

Compression invokes the common encoded-still-image verifier
directly. The redundant local verification wrapper and its
obsolete test seam have been removed.

Unreachable Convert comparison-controller wiring may be
removed where its inactivity is established. The reusable
comparison widget, worker, conversion render implementation
and shared render cache remain intact.

Native qualification of the expanded execution coverage
remains required. Existing specialized execution paths
remain active for unqualified formats and batches.


### Expanded Python Convert source adapters

Historical migration checkpoint. References below to shell-based
Convert execution describe the implementation at the time of
this checkpoint. The former shell Convert controller has since
been retired. Current Convert execution uses the direct Python
controller and shared verified encoding infrastructure.

Reviewed create-only still-image conversion consumes the
existing qualified SVG renderer and Photoshop normalization
adapter directly through encode_reviewed_still_entry.

Mixed selections of supported single-frame raster images,
SVG and PSD can share one Python execution controller.

The ordinary raster contract additionally includes AVIF,
JPEG XL and JP2. JPEG 2000 lossless and lossy options use
the existing shared encoding definitions.

Exact ICC preservation remains mandatory for profile-bearing
outputs. Photoshop uses the normalized composite profile
rather than assigning an original CMYK profile to RGB pixels.

WebP still-image execution consumes the strict container
animation signature validator.

Private output staging uses a controlled filename independent
of the exact reviewed publication filename.

The remaining shell Convert controller collects ordinary
progress diagnostics for one structured result dialog.

Animated images, multipage documents, HEIC sequences,
specialized PDF output and other unqualified format contracts
remain outside this expanded execution boundary.

Expanded coverage requires native acceptance. This migration
does not establish full format qualification merely through
successful installation.


### Common ICC and decoded-image validation

The ordinary Python Convert executor uses one exact ICC
verification and controlled retention implementation.

TIFF, WebP, AVIF and JPEG XL require automatic exact profile
retention. Corrective retention for JPEG, PNG and JP2 rejects
invalid ICC headers, incompatible decoded color models and
substituted profiles.

Color-model compatibility is a necessary safeguard, not
complete proof of equivalent color interpretation.

The Convert planner and protected execution inspector share
strict decoded-image record parsing. The planner retains its
already opened protected source descriptor.

No additional container formats are admitted by this cleanup.


### Still-image execution transport retirement

Reviewed ordinary Convert batches use the common Python
controller and verified encoder without an independent
per-image verified-convert command-line bridge.

The redundant shell identity subprocess and verified-convert
transport have been removed.

The former shell Convert controller and its staged-convert
bridge have since been retired. Convert now executes through
the direct Python controller (`kim_convert.py`) and the
verified Python encoder infrastructure (`kim_image_encoding.py`).

Single-frame output capability is distinguished from
qualified source-container handling.

HEIC and GIF output are admitted for supported still-image
sources, subject to full decoding, dimensions and exact
ICC retention where applicable. HEIC input and animated
GIF source handling remain separately qualified.

BMP5 uses the established encoder definition and requires
verification of the actual version 5 bitmap header.

No unreviewed overwrite capability is introduced into
the Python executor.

The expanded execution contracts require native acceptance.
Animation and multipage execution retirement remains
outstanding.


### Cross-action infrastructure consolidation

The shared strict decoded-image parser is consumed by
Convert planning, protected inspection and the common
still-image output verifier used by Convert and Compression.

Synchronous progress worker consumers use the shared
worker lifecycle where their existing execution semantics
are equivalent.

Asynchronous controllers retain their operation-specific
lifecycle until their parent coordination can be migrated.

Compatibility no-op calls are removed only from confirmed
common progress dialog consumers. Genuine Qt progress
dialog interfaces are unaffected.

Exact duplicate imports may be removed without changing
the module's runtime interface.

Preview and artifact caches retain their respective source
identity, render settings, validation and eviction contracts.


### Shared inventory discovery and cache eviction

Settings inventories, Compression Review and the progressive
Convert/Web Export review consume visible_inventory_rows
from kim_review_ui.py.

Each consumer retains its existing thumbnail buffer, priority,
worker coordination, source identity policy and stale-result
protection.

Convert Settings consumes the common protected image inspector.
Compression Settings consumes the common source identity token
and uses descriptor-backed ExifTool format inspection.

OriginalImageCache and the two Icon Generator preview cache
levels share bounded insertion and eviction mechanics.
Their respective keys, source qualification, representations,
memory limits and synchronization remain independent.

Recipe execution retains its asynchronous controller and uses
the common setBatchStatus progress presentation.

No comparison rendering or publication capability is removed.


### Execution qualification checkpoint

The generated still-image matrix completed 56 of 63
attempted conversions successfully in the native development environment.

All seven failed attempts targeted JPEG XL. Independent
generation of a JPEG XL fixture also failed on that host.

No source integrity failures were observed. BMP5, lossless
JP2, lossy JP2 and stale-source rejection passed.

These results qualify the tested unprofiled raster fixtures,
not every possible image, ICC profile, auxiliary image,
animation or source adapter.

Graphical batch progress is owned by the GUI thread through
a QObject controller. Headless encoding does not import Qt
solely to obtain batch progress infrastructure.

Native Dolphin acceptance and specialized adapter
qualification remain necessary.

### Shared raster and publication boundaries

Convert uses the qualified SVG service directly.
Ordinary SVG conversion no longer imports Icon Generator's
planning, platform inventory, packaging or rendering models.

The SVG service owns protected SVG source access, isolated
render execution and validated RGBA PNG normalization.
Icon Generator retains its platform-specific geometry,
container generation and publication responsibilities.

Convert, Compression and Web Export use shared processing
and reviewed-publication infrastructure. The headless
processing module owns private destination-local staging,
filename validation and collision-safe file publication.
Recipe-specific exception compatibility remains in Recipe
adapters rather than ordinary derivative publication.

The shared SVG service is implemented in `kim_svg.py`.
The installer and runtime inventory use the canonical module name.
Obsolete runtime modules are removed during installation.
No compatibility module or alternate import path is retained.


### Recipe schema contract

All individual Recipes use schema 4, including built-in
definitions, saved User Recipes, resolved presets, reviewed
snapshots and execution inputs.

Authored validation permits declared parameters, bindings and
conditional operations. Resolution produces a schema-4 snapshot
with concrete operation values. Resolved validation rejects
unresolved authored constructs before planning or publication.

Schema 3 is unsupported. No legacy schema conversion or runtime
compatibility path is provided.

The Recipe library container retains its independent schema.

Standalone Recipe-backed reviews may open the exact active
Recipe in the shared Recipe Editor as an editable User copy.
Returning an edited Recipe requires explicit substitution and
a new Review Changes plan. Editing never authorizes publication.


### ARCH-15 desktop and installer consolidation

KIMng maintains twelve static service-menu templates grouped by
Dolphin submenu family. Icon Generator belongs to Create/Publish.
Static action identifiers use ordered three-digit numeric prefixes.
Dynamic Recipe shortcuts preserve saved Recipe identity and appear
before the static Recipe controls.

Desktop MIME declarations express broad relevance. Application
controllers retain responsibility for actual format eligibility,
source protection, review and publication authorization.

Installation inventory resides in `tools/install_inventory.sh`.
The installation-only `tools/render_desktop_menus.py` validates and
renders the complete static menu inventory in one invocation, before
installed files are replaced. Literal executable escaping remains
shared with the runtime Recipe menu implementation.

Compression and Recipes use direct Python entry points. Superseded
dispatcher routes are removed. Actions still requiring dispatcher
orchestration retain that orchestration.

Recipe shortcut synchronization suppresses its independent KDE
cache refresh during installation. Interactive shortcut changes
retain automatic refresh.

Installed Python helper compilation is batched. Managed obsolete
menus are removed using ownership validation; unrelated files and
user Recipes remain untouched.

**Status: Implemented, qualified and accepted on December 4, 2026.**

Isolated installation, reinstallation, obsolete managed menu cleanup,
and uninstallation passed. The installed inventory contains twelve
service menus, 135 runtime files, and 85 Python helpers.

Native Dolphin acceptance in the native development environment is complete, including menu
organization, icons, direct Compression and Recipe entry points,
Icon Generator integration, dynamic Recipe shortcuts, and the
Recipe Editor context-menu shortcut toggle.

The acceptance inventory contains 94 actions. Historical regression
reconciliation remains a separate maintenance activity. No full
regression campaign was repeated for ARCH-15.


### DEV-A Rename and date workflow migration

The implementation candidate moves Rename planning and approval into
`kim_rename.py` and executes the reviewed filename plan through the same
Python service as Extension Correction. The date controller in
`kim_date_dialog.py` passes the reviewed plan directly to the headless
executor in `kim_date_execution.py`. Unified Set Dates retains its existing
Qt settings, reference, destination and review flow. Date presets resolve
through `kim_date_tools.py` and reuse the shared review, identity, staging,
process cancellation and derivative publisher.

The public `kim_all` routes keep thin Python dispatch entries for command
invocations and the existing Dolphin mixed-PDF selection filter.
Service-menu identifiers, order and MIME declarations are unchanged.
The former Bash Rename and date execution bodies and private on-disk plan
handoffs are removed. The location workflow retains its shared source
selection helper. This candidate requires subsequent native qualification
before the installed architecture status is updated.


### DEV-D existing metadata actions

The committed Python implementation routes Strip Metadata and Set
creator/copyright/usage through the in-process metadata workflow.
The existing review planners freeze
the removal mode or field assignments, source and destination. Date writes
reuse protected copying, stage verification and publication. The original-file
replacement operation and derivative no-replace publisher remain separate.

The specialized PNG, JPEG, WebP and GIF metadata engines retain their existing
format responsibilities. Dedicated GPS writing keeps its current workflow.
The Metadata Editor continues to produce read-only proposals. The public shell
entry points preserve mixed-PDF selection behavior and the existing Dolphin
templates. Native qualification is pending.

## Consolidated reviewed image execution

Convert (`kim_convert.py`), Resize (`kim_resize.py`), and
Rotate/Flip/Flop (`kim_transform.py`) use direct Python
controllers rather than retired Bash execution routes.
Metadata (`kim_metadata_workflow.py`), Rename (`kim_rename.py`),
and Dates (`kim_date_dialog.py`) also run through direct Python
controllers, and all approved desktop controller routes are
validated by both `tools/render_desktop_menus.py` and
`tools/install_inventory.sh`.

Controllers share image selection normalization and PDF
filtering through `kim_selection.py`. All reviewed image
transformation workflows require mandatory Review Changes,
exact reviewed destinations and filenames, and a shared
approval and destination lifecycle. Approved derivative plans
are consumed by the shared image execution infrastructure
(`kim_image_encoding.py`).

Image execution requires an independent execution request
containing the selected sources, operation, create-only
publication policy, and accepted operation configuration.
Destination, filename, and transformation selections are
verified against the reviewed plan before execution.

Rotate and Flip/Flop additionally capture the selected
per-image actions and preservation methods. Their reviewed
output names and destinations are bound before execution.

Compression (`kim_compress.py`, `kim_compress_core.py`,
`kim_compress_review.py`) retains its staged-artifact execution
path and create-only publication boundary. Shared review and
selection infrastructure is reused where the operation
contracts permit it.

Image transformation publication (Convert, Resize, Rotate,
Flip/Flop, and Compression) is strictly create-only and never
overwrites selected originals. Original-modification authority
remains separate and explicitly authorized for Rename
(`kim_rename.py`), metadata (`kim_metadata_workflow.py` and
`kim_metadata_execution.py`), and date (`kim_date_dialog.py`
and `kim_date_execution.py`) workflows when the user
explicitly selects and confirms an original update.

Metadata transactions retain protected source inspection,
duplicate-aware observations, targeted assignment
verification, encoded-content checks, and publication
safety. Narrow IPTC structural handling permits explicitly
authorized IPTC creation to introduce its application record
version. Calculated versus embedded metadata digests remain
distinct: ExifTool's calculated current IPTC digest is not an
independently authored metadata field. Observation instance
numbering is distinct from actual duplicate assignment targets.

Focused qualification has exercised ordinary and selected
specialized image conversion, Resize, individual Rotate and
Flip/Flop, JPEG and PNG Compression, original and derivative
Rename, file modification dates, capture dates, Rights,
and complete and selective metadata removal.

Interactive Dolphin acceptance, mixed transformation
selection, large-batch behavior, exhaustive regression
qualification, and formats outside the focused qualification
cases require separate verification.

## Shared image inspection contract

General raster image inspection is centralized in
`kim_image_encoding.py`. Ordinary image observations must not
introduce independent ImageMagick identify implementations.

The shared implementation provides:

- Protected descriptor inspection with mandatory `O_NOATIME`.
- Source identity validation before and after path-based inspection.
- Shared format, geometry, frame inventory and orientation observations.
- Explicit property requests for color space, bit depth, animation
  timing and pixel fingerprints.
- Bounded process-local reuse of compatible header observations.
- Independent full decoding where required for verification.
- Explicit decoder operands and resource limits when necessary.

Resize, Convert, Compress, Rotate, Flip, Flop, composition workflows,
Recipes, Watermark, Icon Generator, PDF raster inspection and metadata
pixel fingerprinting share this decoder boundary.

Header observations never replace full pixel verification,
operation-specific eligibility or reviewed publication authority.

Specialized JPEG coefficient inspection, auxiliary-content preservation,
native HEIC processing, reference JPEG XL decoding, SVG validation,
PSD normalization, metadata provenance and bounded native thumbnail
decoding remain distinct responsibilities.

Resize retains its invocation-local identity-bound cache across
existing process boundaries. Other compatible observations are
reused within the current process. Universal cross-process
observation reuse is not implemented.

Resize Review Changes performs cancellable preparation inside the
review dialog. Apply remains disabled until authoritative review
preparation is complete. Cancelled preparation cannot return
an approvable result.

## Accepted creation architecture checkpoint

Accepted in the native development environment, December 7, 2026.

The creation workflows share Python-first composition planning,
execution and publication infrastructure through
`src/bin/kim_composition.py`.

### Ownership and processing boundaries

- `kim_create_dialog.py`: shared ordered image inventory,
  creation configuration lifecycle, preview scheduling,
  caption infrastructure, and creation Review Changes.
- `kim_album_dialog.py`: PDF album configuration and
  specialized page-layout rendering.
- `kim_contactsheet_dialog.py`: contact sheet configuration
  and specialized page-layout rendering.
- `kim_collage_dialog.py`: collage configuration and
  specialized composition rendering.
- `kim_gallery_chooser.py`: lightweight selection of HTML
  Gallery or Photo Story, with bounded decorative artwork.
- `kim_composition.py`: reviewed composition plans,
  protected staging, execution and safe publication.
- `kim_photo_selection.py`: shared protected thumbnail
  decoding and asynchronous thumbnail worker.
- `kim_image_encoding.py`: protected image inspection,
  common decoder observations and encoded-image validation.
- `kim_preview.py`: source and destination identity,
  preview support and shared publication primitives.
- `kim_destination.py`: destination validation, preference
  resolution and numbered-destination reservation policy.
- `kim_review_ui.py`: shared destination controls, review
  lifecycle and compatible review presentation infrastructure.
- `kim_process.py` and `kim_job.py`: process ownership,
  cancellation and structured execution progress.
- `kim_dialog_buttons.py`: shared workflow button styling.

Operation-specific rendering algorithms remain specialized.
They must reuse common source inspection, decoding,
selection, planning and publication infrastructure wherever
their operation contracts permit.

### Composition safety

Creation operations produce derivatives and do not modify
selected originals.

Review Changes binds the selected sources, operation settings,
output filename and destination before execution.

Logical user-facing paths remain distinct from physical
identity and publication validation. Directory aliases do not
bypass duplicate-source, source-identity or destination checks.

Protected source reads, private staging, source revalidation
and collision-safe publication remain mandatory.

Late collisions must not silently alter an approved output
filename. Cancellation must terminate owned work and clean
private staging artifacts.

### Shared creation previews

Creation previews use the existing protected asynchronous
thumbnail decoder. Visible image inventories receive thumbnail
priority over optional higher-resolution preview work.

Static composition renderers can consume bounded incremental
preview batches. Collage preview coverage is not restricted
to the initial visible image inventory.

Retained composition pixels are bounded by an eight-million-
pixel-class budget (8 * 1024 * 1024 pixels). This is a cache
pixel budget, not a complete process-memory guarantee.

Existing qualified pixels survive ordinary configuration
changes, reordering and transitions into and out of review.

Higher-resolution pixels are requested selectively when
the existing qualified resolution is insufficient. Older
qualified pixels remain visible while replacement pixels
are obtained.

Registered static composition renderers are reused for
configuration and review at their respective display sizes.

Animation and Slideshow retain specialized playback
presentation and may use the existing review snapshot
fallback. Their rendering paths are not claimed to be
fully consolidated.

### Gallery and caption infrastructure

HTML Gallery provides separate preview and caption-editing
tabs. Both receive the available lower-right pane.

Gallery preview uses a bounded, scrollable viewport rather
than allocating a raster for the entire output website.

The Gallery preview represents layout and appearance; it
does not execute or render the final website in a browser.

Caption thumbnails reuse the ordered-image thumbnail cache
and worker. Caption-table visibility participates in the
shared thumbnail request lifecycle.

The Gallery/Photo Story chooser defers normal selection
processing until the user's choice. Decorative artwork uses
at most two small asynchronously decoded selected images,
preferring JPEG sources when available.

The chooser does not introduce another decoder or permanent
cross-process image cache.

### Progress and retirement of obsolete interfaces

Creation renderers report numeric progress when actual
completed work and total work are known. Opaque external
operations retain indeterminate progress rather than
manufacturing completion percentages.

Retired vertical-dialog sizing methods and redundant
creation preview failure state have been removed.

Historical tests do not justify retaining obsolete runtime
interfaces. Tests must follow the current supported contracts.

### Qualification boundaries

Native creation UI acceptance was performed in the native development environment.

Focused qualification exercised real asynchronous JPEG/PNG
decoding, selective resolution upgrades, cache reuse,
bounded preview inventories, source hashes and timestamps,
worker shutdown and numeric progress transport.

Simulated inventory qualification covered 655 composition
sources. It was not a real 655-image decoding benchmark.

This checkpoint does not establish exhaustive mixed-format
performance, universal renderer consolidation, complete
repository dead-code removal, or additional-environment acceptance.

The authoritative outstanding-work inventory is
`docs/KIMNG_BACKLOG.md`.

## Accepted creation integration: December 8, 2026

This section records the implemented creation integration and
native stabilization checkpoint. Existing architecture requirements
remain authoritative; no additional framework is introduced.

### Dispatcher and processing ownership

The creation actions use Python-owned argument handling, source
qualification, configuration, review, execution and publication.

The shared Bash dispatcher remains a thin entry point for Album,
Collage, Contact Sheet, Print PDF, TIFF Join, Image Gallery,
animated GIF/APNG and MP4 Slideshow.

Superseded substantive Bash Collage and Slideshow processing
routes have been removed.

Headless and graphical invocations retain their respective
approved execution contracts. Graphical modern and legacy Collage
invocations require Review Changes.

### Shared creation inventory

InventoryAdmissionWorker performs initial and subsequent filesystem
admission outside the GUI thread.

Admission uses bounded batches with one outstanding unacknowledged
batch. Cancellation interrupts worker processing and prevents late
admission after the owning dialog has stopped.

Source deduplication uses the source filesystem device and inode,
not destination-entry identity. Existing source identities are
rechecked for subsequent admission so replaced files and retargeted
aliases do not leave stale deduplication keys.

Duplicate-only admission avoids unnecessary membership refresh.
Inspection, thumbnail generation and preview ownership remain
with the existing shared creation inventory.

CreationInventory owns composition order independently of
presentation sorting and filtering.

Custom drag initiation and drop handling have one move owner.
Qt's default post-move source-row cleanup must not remove rows
already reordered by the inventory.

Reordering retains source membership, inspection results,
thumbnail identity and the approved composition order.

Native drag-and-drop correction accepted December 8, 2026.

### Readiness and review

Collage and Album consume the established shared creation
readiness, destination validation and approval infrastructure.

Operation-specific validation remains with the consuming action.
Blocked sources remain visible but excluded from execution.

Legacy Collage freezes eligible source order and rotation
assignments before review. Destination changes must not regenerate
those assignments.

Legacy Collage representative previews reuse the actual production
renderer with reduced tile dimensions, bounded preview geometry,
protected source staging and cancellable processing.

Preview rendering does not publish a derivative. Fixed-pixel
effects can differ proportionally at reduced preview dimensions.

Full-source staging remains part of the preview implementation;
its aggregate I/O cost has not been qualified at large scale.

### Thumbnail and picker ownership

The shared image picker retains a bounded cache of up to 192
qualified thumbnails for repeated openings by the same caller.

Compatible creation thumbnails seed that cache. Custom thumbnail
readers retain isolated cache ownership.

Previously cached pixels must be identity-qualified before display
in a new picker view. Changed source identities invalidate cached
pixels; directory navigation does not discard otherwise valid
cached thumbnails.

Picker cache retention and filename caption presentation received
native acceptance December 8, 2026.

### Composition progress

Existing composition_stage() and the shared job progress lifecycle
report completed/total work for measurable processing stages.

Coverage includes TIFF frame inspection, PDF source inspection,
Contact Sheet geometry planning, Image Gallery image rendering,
Slideshow preparation and GIF/APNG source inspection.

APNG frame preparation reports actual progress. GIF/APNG encoding
and verification present explicit stages and available frame
counts. Opaque encoder operations remain indeterminate rather
than presenting invented percentages.

Legacy Collage preparation and representative preview rendering
use cancellable shared progress controls.

Progress callbacks accept both structured percentages and
message-only indeterminate notifications.

### Shared review presentation

Read-only filenames and destination values remain selectable and
copyable but do not use editable input-field presentation.

The shared DestinationControls widget sizes read-only path fields
to their displayed values, subject to available space, and places
Change Destination adjacent to the path.

Destination changes refresh path geometry even when existing
signal-blocking behavior is required.

Editable destination controls retain their established layout.
Destination validation, logical path presentation, source identity
checks, reviewed target verification and publication contracts
remain unchanged.

### Qualification and remaining constraints

Native corrections N01 through N06 were accepted in the native development environment on
December 8, 2026:

- N01: shared creation drag-and-drop membership preservation.
- N02: image picker thumbnail cache retention.
- N03: bounded multiline filename caption presentation.
- N04: meaningful GIF/APNG progress reporting.
- N05: selectable read-only review field presentation.
- N06: compact shared destination layout.

Earlier focused qualification passed 25 Gallery/Collage tests,
eight Slideshow tests and 23 GPS source-integrity tests. These
results are not a fresh comprehensive run against every
subsequent native UI correction.

Legacy graphical Collage approval and cancellation during
preparation, preview and review passed focused Qt qualification.

Physical source identity deduplication passed focused checks for
initial admission, subsequent admission, hard links, aliases,
retargeted aliases and source attribute preservation.

An admission-only measurement before the final deduplication
correction admitted 5,000 initial and 5,000 additional images.
Dispatch returned in less than one millisecond, but GUI event-loop
gaps reached approximately 334 and 612 milliseconds respectively.

The duplicate-only measurement exposed a source-identity defect
that has since been corrected. Repeat large-scale measurements
remain outstanding.

These measurements exclude actual image decoding and thumbnail
generation. They do not establish complete 10,000-image workflow
qualification.

Bounded PDF assembly, further demonstrated rendering reuse and
measured large-inventory GUI stalls remain active development
work under the authoritative backlog.

Historical Qt smoke-test incompatibilities remain qualification
debt. They are not justification for another standalone broad
test-maintenance campaign.

## December 8, 2026: GoPro metadata preservation and bounded GIF assembly

### Qualified GoPro GPS preservation

D04 production publication and native acceptance completed
December 8, 2026.

The qualified GoPro camera representation contains a primary JPEG,
dependent MPF large-thumbnail JPEG and proprietary APP6 payload.
It is not an HDR gain-map representation.

The existing JPEG marker scanner and MPF parser provide structural
inspection. The GoPro-specific parsing policy does not extend
HDR transformation eligibility.

The preservation path validates primary encoded image content,
secondary JPEG boundaries and exact bytes, proprietary APP6,
retained MPF attributes and dependencies, embedded EXIF thumbnail
content, opaque MakerNotes, decoded image fingerprints, ICC
profiles, approved GPS assignments and unrelated metadata.

Regenerated EXIF thumbnail offsets are accepted only after
independent validation of identical addressed thumbnail content.

The observed camera-generated MPF primary length exceeds the
actual JPEG EOI boundary. The private derivative receives a
corrected primary length before verification and publication.
The original is not modified.

Shared helpers reside in kim_jpeg_gainmap.py,
kim_jpeg_webp_metadata.py and kim_metadata_execution.py.
GPS execution invokes staged normalization in kim_location.py.

Other metadata writers must explicitly integrate normalization
where applicable. Shared helpers alone do not qualify every
metadata write path.

Preserved opaque MakerNotes and GoPro APP6 content are not
certified free of additional location information.

### Incremental GIF rendering

D01, D05 and F06 were implemented together and accepted in the native development environment December 8, 2026.

The previous GIF renderer accumulated decoded pixel caches
across all selected images in one ImageMagick invocation.
Output verification also required aggregate decoding.

The replacement prepares indexed-color frames individually
and assembles complete logical-canvas frames incrementally
through the existing GIF container module.

Exact centisecond delays, zero-delay frames and the established
total-iteration loop convention remain supported.

Existing animated GIF inputs use disposal-aware FFmpeg decoding.
Temporary extracted frames are scoped to one source.
Other multi-frame inputs retain bounded ImageMagick preparation.

GIF and APNG share canvas geometry and preparation options:

- Fit: first oriented source canvas, proportional scaling
  and transparent padding.
- Fill: first oriented source canvas, proportional scaling
  and centered cropping.
- Preserve: largest required canvas, padding without resizing.

GIF inspection uses the logical canvas rather than optimized
partial-frame descriptor dimensions.

The provisional GIF resource bound is 8192 pixels per dimension
and 32 million pixels per canvas. Other multi-frame preparation
uses a separate decoded-pixel budget. These are implementation
limits, not GIF format limits.

Output verification checks exact geometry, frame count, delay
and loops, followed by complete FFmpeg decoding before
publication.

No system-wide ImageMagick limits were increased. FFmpeg was
already installed in the native development environment and is explicitly required by
GIF creation.

Representative qualification covered 70-frame assembly,
finite and infinite loops, zero delay, transparency,
multi-frame sources, production canvas modes and retained APNG
rendering. Reused prepared frames in the initial qualification
do not constitute a full-resolution performance benchmark.

The accepted implementation retains shared composition
progress, cancellation, review and publication ownership.
Native acceptance is recorded for the primary test environment only.

## Protected camera compatibility fixture library

Established December 8, 2026.

The authoritative camera compatibility fixture library is
a protected, locally configured collection of representative
media resources. Its filesystem location is environment-specific.

This directory contains representative GoPro, Apple iPhone,
Samsung, Google Pixel and DJI images and video resources.

The entire directory is strictly read-only for development,
testing, diagnostics and qualification purposes.

Mandatory rules:

- Never modify, overwrite, rename, move or delete fixtures.
- Never create output, sidecar, cache, temporary or diagnostic
  files inside the fixture directory.
- Never change fixture permissions, ownership or timestamps.
- Preserve directory membership and original filenames.
- Use protected no-atime source inspection when reading
  original fixtures.
- Use protected source copying into separate private
  workspaces for transformation and destructive tests.
- Verify original content and filesystem integrity.
- Never restore timestamps to conceal an unsafe inspection.
- Do not include fixture files in Git, installation packages
  or public release artifacts without explicit authorization.

These restrictions apply equally to images, RAW resources,
videos, sidecars and any subsequently added fixtures.

Ordinary native Dolphin testing of publication workflows
must use disposable copies outside this directory.

Camera compatibility qualification must distinguish genuine
camera originals from mobile-application exports and other
previously processed derivatives.

A successful decode does not independently establish safe
metadata, auxiliary-content or color-profile preservation.

## Shared video derivative architecture

Existing video orchestration is implemented in Python and
has received native KDE/Dolphin acceptance in the native development environment.

`kim_video_process.py` provides protected FFmpeg input and
shared encoding progress. `kim_video_workflow.py` owns
source admission, bounded inspection, reviewed execution,
private staging, publication, cancellation and batch
completion reporting.

`kim_video_workflow_ui.py` provides common settings, review
and workflow navigation for audio extraction, audio removal,
animated GIF creation and video conversion. These operations
share the same settings/review/execution lifecycle rather
than maintaining independent orchestration loops.

Frame extraction, thumbnails and Contact Sheets use their
specialized sampling and preview interfaces and share
the common reviewed execution and batch lifecycle.
Slideshow encoding uses the common FFmpeg progress
implementation through the composition workflow.

All existing video derivative actions preserve originals.
A reviewed destination and filename are authoritative.
An occupied approved target blocks publication rather than
triggering silent renumbering or replacement.

Encoding completion is distinct from output validation and
publication. Current-item progress and batch accounting
communicate these separate boundaries.

Broader video metadata writing, additional editing features,
hardware acceleration and unsupported camera preservation
capabilities require separate qualification and approval.

### Dispatcher runtime sanitation

The Bash dispatcher contains runtime initialization, dependency
diagnostics, specialized argument adapters, installed resource
launchers, command help and routing.

Python owns operation settings, protected inspection, review,
processing, cancellation, validation and publication.

Legacy Bash progress dialogs, publication process monitoring,
stage registries, filename-affix validation and saved-preference
parsing are no longer dispatcher responsibilities.

Extension checking uses its native Python entry point.
It does not initialize the former Bash advisory workspace,
publication or D-Bus progress lifecycle.

The native metadata launcher performs action dependency
qualification and reports component import or startup failures.
Intentional cancellation is not reported as an application-opening
failure.

Command help documents active dispatcher routes. Operations using
dedicated Python entry points are documented separately.

## Qualified Samsung descriptive SEF preservation

Qualified descriptive Samsung SEF is distinct from Samsung HDR
gain-map containers and Motion Photo representations.

The qualified descriptive representation contains a primary JPEG
followed by a version-107 SEF directory with exactly three supported
capture records: Image_UTC_Data, MCC_Data and
Camera_Capture_Mode_Info.

Resize, Compression, orthogonal transforms, EXIF orientation
correction, custom-angle rotation and JPEG Crop support this
qualified representation.

The descriptive trailer must be retained byte-for-byte. Unknown
records, malformed directories and additional unqualified
auxiliary representations must not be admitted as descriptive SEF.

Orthogonal transformations retain the existing lossless JPEG
eligibility rules. Where MCU alignment prevents a complete
lossless transformation, reviewed full-frame JPEG re-encoding
preserves the descriptive trailer without cropping edge pixels.

Custom-angle rotation and JPEG Crop use re-encoding. Existing
embedded thumbnails are regenerated to represent the resulting
image. Crop uses the shared Recipe image execution and publication
path.

Explicit metadata removal and non-JPEG conversion retain their
existing metadata policies. Descriptive SEF preservation does
not imply preservation support for every Samsung container.

Real-camera backend qualification covered six Samsung JPEGs,
including landscape and EXIF-oriented portrait sources.
All 36 orthogonal transformation cases passed. Positive and
negative fractional custom-angle rotation passed. Six reviewed
JPEG Crop derivatives passed independent verification.

Crop's existing EXIF tag-copy mechanism can reconstruct GPS
rational values. Numerical GPS equivalence was accepted for
these samples; exact rational representation preservation
remains a separate shared metadata concern.

Original camera fixtures were not modified. Qualification used
verified disposable source copies.

Native installed acceptance remains separate from backend
qualification.

Remaining consolidation concerns include repeated JPEG inspection,
shared thumbnail regeneration, auxiliary-classification ownership
and explicit signed Content Credentials handling.

## Qualified dependent-thumbnail and still HDR JPEG resizing

JPEG Resize uses protected source inspection to distinguish ordinary
JPEG, qualified descriptive Samsung SEF, dependent-thumbnail MPF,
and supported still Ultra HDR representations. Ordinary JPEG and
descriptive-SEF qualification reuse the protected bytes and primary
marker inventory rather than reopening the source.

Qualified GoPro and DJI dependent-thumbnail MPF images support
Compression and proportional Resize. Reconstruction preserves the
dependent JPEG and proprietary application metadata. Proportional
Resize corrects qualified primary EXIF image dimensions without
relocating the embedded thumbnail allocation. The MPF index and
container boundaries are reconstructed and independently verified.

Qualified still Ultra HDR JPEG images support proportional Resize of
both the primary JPEG and the gain map. The gain-map sampling density,
HDR parameters, color profile and qualified application metadata are
preserved. Both JPEG resources are re-encoded at quality 95 using
the selected Resize filter. Primary EXIF dimension fields are
corrected; the original embedded EXIF thumbnail is retained when
orientation and composition are unchanged.

Review Changes discloses invalidation and removal of recognized C2PA
Content Credentials. HDR Resize authorization is bound to the
reviewed source digest, representation, primary and gain-map
dimensions, geometry, filter and C2PA removal decision. Execution
independently derives the requested primary dimensions using the
existing ImageMagick geometry planner before accepting the reviewed
authorization.

Unknown auxiliary representations, unsupported orientation changes,
nonproportional geometry, malformed MPF references, conflicting HDR
parameters and unsupported Motion Photo Resize remain blocked.
GoPro and DJI orthogonal transformations, custom rotation and Crop
require further proprietary metadata and embedded-preview
qualification.

Backend qualification used disposable camera copies, including four
GoPro/DJI images and three Pixel still HDR images. The real HDR
reconstruction campaign produced six verified derivatives at 50%
and 20% Resize. Mixed reviewed publication also verified Samsung,
GoPro, DJI and Pixel derivatives together, while excluding an
unsupported Motion Photo. Native installed acceptance is a separate
gate.

## December 9, 2026: Native entry points and Extension Check

### INFRA-01 and INFRA-02

Dolphin service menus use native Python entry points for image,
metadata, video, creation, PDF and location workflows.

The shared kim_desktop_exec.DIRECT_MODULES inventory authorizes
the 21 direct Python entry modules. The renderer, installer and
acceptance toolkit reuse that authorization inventory.

The 94 existing menu actions retain their identities.
Forty-four launch contracts migrated during this checkpoint.

Settings, About, License and User Guide retain Bash entry routes.
The remaining dispatcher provides command-line routing, resource
launching, initialization and help.

The dispatcher is a thin routing layer, not an image-processing
or publication engine.

Native applications perform action-specific argument qualification
and dependency checks. Selection qualification no longer requires
the former independent Python-to-Bash NUL transport.

Shared startup diagnostics report missing dependencies and
application startup failures without running a full installation
doctor on every invocation.

Native installation acceptance remains action-specific.

### ARCH-02 and ARCH-06: Accepted Extension Check architecture

Extension Check uses the existing protected content inspection
and ordered inspection scheduler.

Inspection concurrency is CPU-aware and capped at six workers.
Inventory discovery occurs outside the GUI thread before
determinate progress begins.

The worker admits bounded inspection tasks and delivers ordered
results through a queue holding at most 256 waiting records.
The GUI admits up to 128 records per timer callback.

The authoritative inspection inventory is independent of sorting
and filtering. A QAbstractTableModel and QSortFilterProxyModel
provide incremental admission and native presentation without
rebuilding an item-based table for every result.

Progress and status counters are maintained incrementally.
Incomplete or cancelled inspection cannot authorize publication.

The review includes all eligible extension mismatches regardless
of the current inspector filter.

Corrected filenames remove a redundant existing correct suffix
immediately before the incorrect suffix.

Logical source and destination aliases are preserved through
existing shared path-validation services. Physical target keys
retain collision detection across equivalent directory aliases.

Publication uses the existing reviewed-copy executor, source
identity validation, destination snapshots and collision-safe
publication. No image re-encoding or original overwrite is
introduced.

### Qualification evidence

The original optimization inspected 120 disposable images in
1.997 seconds, including dialog construction and admission,
compared with 10.327 seconds for serial inspection.

This is a measured 5.17x improvement for that workload,
not a universal throughput claim.

A synthetic 10,000-record inventory passed bounded queue,
ordering and admission qualification. Cancellation during
active inspection and queue backpressure was qualified.

Protected inspection preserved source identity, content,
size and timestamps.

The subsequent model-backed UI, filename correction and logical
directory alias handling were accepted natively in the native development environment on
December 9, 2026 using a 3,108-file selection.

### Acceptance toolkit

Acceptance classification preserves the existing operation
identities, fixtures, arguments and source-safety expectations
independently of launcher module names.

All 94 acceptance cases were compared against the committed
baseline. Only launcher commands and launcher identities changed.

The isolated installation checker validates hashes of all direct
Python launcher modules, not only the Recipe launcher.

### Remaining shared infrastructure concern

Audit create-only workflows for consistent logical source and
destination path preservation, physical directory identity
validation and collision reservation.

Do not introduce competing path abstractions or globally alter
alias policy without qualifying every affected consumer.

### ARCH-03A: Shared approved Recipe execution worker

Crop, Recipe Runner and Web Export use the same
kim_recipe_execution.RecipeWorker lifecycle.

The headless kim_recipe_core.execute engine remains the
authoritative processing and reviewed publication service.

The shared worker owns recipe and selection snapshots,
approved-plan enforcement, protected inspection context,
execution signals, result collection, interruption and
exception handling.

Standalone Crop explicitly selects its metadata fallback
and stop-on-error policy.

Ordinary Recipe execution retains its overlay metadata
policy, automatic Watermark fallback and logo inspection
context.

Web Export imports the shared worker directly, without
loading the complete Recipe Runner application.

The unused Recipe Editor worker import was removed.

Existing Crop preflight, processing and publication
implementations remain unchanged. Existing progress
presentation is retained for separate ARCH-03B work.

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

Native ARCH-03A acceptance completed in the native development environment, December 9, 2026.

### Crop stabilization: Group 1 and ARCH-03B

ARCH-03A native acceptance completed in the native development environment on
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

Integrated Crop review and presentation accepted in the native development environment.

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
