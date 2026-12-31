# KIMng architecture

Version 1.7 | December 28, 2026

This document governs KIMng's architecture, engineering,
dependencies, processing, safety and performance.

Companion documents:

- [KIMng UI Design](KIMNG_UI_DESIGN.md): user interaction
  and presentation standards.
- [KIMng Development Backlog](KIMNG_BACKLOG.md): the sole
  active development queue.
- [Development Guide](DEVELOPMENT.md): practical development
  instructions and source navigation.

MUST denotes a mandatory requirement.
SHOULD denotes a preferred approach with justified exceptions.
MAY denotes permitted behavior.

Describe current ownership and permanent processing contracts.
Record historical implementations, measurements and acceptance
evidence in Git and development records, not in competing
architecture specifications or active development inventories.

An architectural requirement is not evidence that every
existing implementation already satisfies it. Inspect current
source before modifying any workflow.

Only the authoritative backlog records outstanding development
and qualification assignments.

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
| D25 | Prefer maximum preservation with reviewed ancillary losses over unnecessary derivative restrictions |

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
  Filename and Status columns, native thumbnail placeholders,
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

Correctness, source safety, Python-first implementation,
native UI quality and measured scalability govern development.

Consolidation must preserve existing performance and address
demonstrated scalability defects at the affected boundary.
Speculative tuning may wait until the implementation is stable;
known performance defects must not be introduced or deferred
merely because broader consolidation remains unfinished.

### Implementation language and ownership

- A02A-001 MUST make Python the primary runtime
  implementation language.
- A02A-002 MUST retain kim_all as a thin launcher and
  dispatcher, preserving the established installed command
  and necessary desktop integration. Further consolidation
  must address demonstrated remaining responsibilities or
  defects rather than arbitrary dispatcher line-count targets.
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

System dependency management is outside KIMng's authority.
The installer, uninstaller, Doctor, runtime actions and
diagnostic utilities MUST NOT install, upgrade, remove,
repair or otherwise modify system packages. They may detect
dependencies, report capability limitations and provide
distribution-specific commands for users to execute
independently. Interactive consent, environment overrides,
privileged execution and unattended operation MUST NOT
enable automatic system package management.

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

- A02A-019 MUST migrate remaining implementation responsibilities
  through complete, qualified vertical workflows. Preserve the
  accepted Compression reference migration and other completed
  workflow migrations; do not reopen them without new evidence.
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

`kim_composition.py` is the shared Python execution controller
for TIFF Join, PDF Album, Print PDF, Contact Sheet, modern and
legacy Collage, Web Gallery, GIF/APNG creation and MP4 Slideshow.

The controller owns ordered composition plans, protected input
preparation, private rendering workspaces, operation-specific
validation, exact destination authorization and publication.

Specialized renderers remain separate within the composition
implementation. Shared execution does not imply interchangeable
layout, frame, page, color or container validation contracts.

Creation dialogs return structured approved plans directly to
the controller.

The Bash dispatcher retains invocation routing, applicable
CLI argument processing and remaining specialized orchestration.
Existing video processing has migrated to protected Python
workflows. Broader video editing and metadata features remain
separately deferred.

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
- A03-004 MUST fulfill the requested operation and approved
  format-specific guarantees. Ancillary preservation follows
  A04A. Promised losslessness, required animation semantics,
  container validation and SVG isolation remain mandatory.
  Unqualified APNG processing remains unsupported.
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
  filename allocator in kim_destination.py. Logical destination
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

  Distinguish original inputs, associated source resources,
  disposable staged derivatives and published outputs.
  Original and associated-source inspection remains strictly
  non-mutating. Harmless access-time changes on explicitly
  identified private staged derivatives need not invalidate
  verification. Other identity and content protections remain
  mandatory. A filename or directory naming convention alone
  must not establish authorization to relax source protection.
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

  Staging must remain proportionate to the operation. Reuse
  established atomic publication infrastructure and the
  minimum necessary temporary resources. Additional copies,
  workspaces, isolation mechanisms or publication layers
  require a demonstrated correctness or resource benefit.
- A04-007 MUST preserve specialized archive/bundle validation,
  safe relative paths, symlink handling, output inventories
  and exact folder/ZIP destinations.
- A04-008 MUST preserve approved metadata, rights, color,
  format and encoded-data guarantees.

  Verification must be proportionate to the operation and
  its stated preservation contract. Do not impose an
  additional encoded-byte equality requirement where the
  approved contract requires decoded-image equivalence,
  exact metadata assignments and color-profile preservation.

  Decoded-image equivalence must not be represented as proof
  of encoded-byte, auxiliary-image, HDR, animation or
  proprietary-container preservation. Operations promising
  those properties require independent qualification.

  All derivative-producing operations follow A04A.
  Unsupported ancillary preservation alone is not grounds
  for blocking an otherwise safe derivative.
  Bind the approved processing method and disclosed losses
  to source identity, operation and output characteristics.
  Output MUST exclude discarded auxiliary payloads, stale
  references and invalidated credentials.
  Original integrity and verification of the approved
  output contract remain mandatory.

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
  operations as complete reviewed resource groups.
  Apple Live Photos have no standalone Dolphin action or paired
  publisher; only shared read-only recognition
  (`kim_live_photo.recognize_live_photo`) is retained for existing
  KIMng operations.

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

## A04A: Derivative preservation and auxiliary content

KIMng exists to perform useful image operations. Preservation
limitations must not unnecessarily prevent those operations.

Original-file integrity and correct fulfillment of the requested
operation are mandatory. Ancillary preservation is best effort,
with explicit disclosure and approval of unavoidable losses.

Preserve everything safely possible, disclose consequential
losses, execute exactly what was approved and protect originals.

This policy applies to all derivative-producing workflows,
including same-format transformations, conversion, compression,
metadata and GPS edits, Web Export, creation and Recipes.
It does not authorize new original-update capabilities.

- A04A-001 MUST inspect recognized auxiliary images, HDR gain maps,
  embedded video, EXIF previews, extended metadata, container
  references and signed credentials before approving a transformation
  that might invalidate them.
- A04A-002 MUST prefer retaining every safely supported component.
  Source format, camera manufacturer and filename suffix alone do
  not determine preservation compatibility.
- A04A-003 MUST plan each component independently where the format
  permits it. Inability to preserve one auxiliary component must
  not unnecessarily discard unrelated preservable components.
- A04A-004 MUST preserve complete pixel geometry. Never silently
  trim an image or gain map to satisfy MCU alignment.
- A04A-005 MUST record any approved fallback method and consequential
  loss in the frozen plan, revalidate the source at execution,
  and verify the final derivative before publication.
- A04A-006 MUST disclose removal of invalidated C2PA credentials
  from derivatives. Never represent invalid credentials as valid.
  Credential presence alone MUST NOT block safe derivative creation.
  The original source and its credentials remain unchanged.
- A04A-007 MUST rebuild and validate applicable MPF offsets,
  component lengths and structural metadata for retained components.
  Discarded components must not leave invalid or stale references.
- A04A-008 MUST verify the primary image, applicable auxiliary
  content, geometry, metadata and source identity under the
  preservation guarantees actually promised by the plan.
- A04A-009 MUST distinguish ready, partial and blocked preservation
  from execution success, failure and cancellation. These are
  different dimensions of status.
- A04A-010 MUST use a shared preservation classification across
  derivative-producing workflows:

  - Ready: the requested operation can proceed without consequential
    ancillary losses requiring disclosure.
  - Partial: the requested operation can proceed safely with specific
    disclosed ancillary losses or representation changes.
  - Blocked: safe execution, requested operation correctness or
    verification of the proposed result cannot be established.

  Ready and Partial entries are actionable. Blocked entries remain
  visible and excluded. Partial preservation is not execution failure.
- A04A-011 MUST apply equivalent preservation policy to same-format
  and cross-format derivatives. A safely decodable primary image
  must not be rejected solely because ancillary content cannot
  be retained.

  Qualified fallbacks may include omission of HDR gain maps,
  Motion Photo video, dependent images, embedded previews,
  proprietary camera metadata, invalidated Content Credentials
  and unsupported metadata representations.

  Preserve every independently supported component. Disclose
  the specific loss and expected result before approval.
  A reviewed SDR or still-image derivative is permitted when
  HDR or animation is not essential to the requested operation.
- A04A-012 MUST disclose consequential preservation losses in
  Review Changes. Ordinary approval of the reviewed Partial
  entry authorizes those specific losses without redundant
  confirmation dialogs.

  Warnings do not authorize corruption, inconsistent retained
  references, unsafe output or failed verification. Unexpected
  additional losses require renewed review before publication.
- A04A-013 MUST retain the existing atomic publication, collision,
  cancellation and original-integrity requirements for every
  preservation class.
- A04A-014 MUST prefer exact encoded-image preservation for
  metadata-only operations. Do not re-encode primary image data
  merely to simplify metadata processing.

  Preserve unrelated metadata, language alternatives, color
  information and auxiliary content wherever safely supported.
  Unavoidable ancillary losses may be reviewed and approved
  when the requested metadata assignments and primary image
  fidelity remain independently verifiable.

- A04A-015 MUST distinguish unsupported preservation from
  unsupported execution. Unknown or malformed auxiliary content
  may be omitted when the primary image can be safely isolated,
  decoded and processed, and the resulting derivative contains
  no invalid retained structures.

  Block when safe isolation, decoding, requested operation
  correctness or output verification cannot be established.

- A04A-016 MUST retain essential requested output semantics.
  Ancillary-loss approval cannot silently authorize a lossy
  substitute for promised losslessness, a still image for a
  requested animation, SDR for a requested HDR output or
  omission of a requested metadata assignment.

- A04A-017 MUST report actual preservation outcomes through
  shared completion reporting. Distinguish successful outputs
  with approved losses from blocked, failed, skipped, cancelled
  and unprocessed entries.

- A04A-018 MUST reuse shared preservation observations, format
  validators, review classifications and publication services.
  Do not introduce competing preservation policies or processing
  implementations for equivalent operations.

- A04A-019 MUST distinguish policy from implemented capability.
  Replace unnecessary restrictions with qualified fallback
  processing and explicit review disclosures. Do not simply
  suppress exceptions or remove existing safety checks.
  Outstanding implementation work belongs in the backlog.

### Existing qualified preservation implementations

Qualified preservation implementations:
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

Complete-preservation qualification boundaries:

These are existing implementation limitations, not permanent
prohibitions on otherwise valid derivatives. Apply A04A and
qualify safe partial-preservation alternatives.
- Multi-image Portrait / depth-map MPF containers (`> 2` MPF images).
- Stale/detached MPF or XMP headers whose offsets disagree with file
  boundaries (e.g., third-party edited JPEGs with stripped trailers).
- Non-standard camera debug trailers (e.g., `aecDebug`).
- Genuine multi-channel ISO 21496-1 vs scalar XMP conflicts.
- Gain-map aspect-ratio mismatches beyond one gain-map pixel of
  rounding.
- Custom-angle rotations on HDR / Samsung SEF / Motion Photo JPEGs.
- Unsupported or corrupt SEF structures and truncated MP4 boxes.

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
  sidecars and alternate representations during inspection.
  Derivative retention follows A04A; original sidecars and
  source metadata remain protected.
- A05-002 MUST default metadata reading priority to embedded
  XMP, XMP sidecar, IPTC-IIM, EXIF, subject to established
  configurable preferences.
- A05-003 MUST restrict Metadata Editor writing to qualified,
  explicitly reviewed metadata assignments published as new files.
  Original images and existing output files must not be overwritten.
- A05-004 MUST preserve explicit metadata representation,
  source and language targeting. Never silently retarget.
- A05-005 MUST distinguish Leave unchanged, Fill empty,
  Replace and Clear, including mixed, absent and empty values.
- A05-006 MUST keep IPTC/XMP synchronization off by default
  and never silently involve sidecars.
- A05-007 MUST require combined review, frozen source and
  destination identity, exact assignment verification and
  atomic create-only publication. Failed verification must
  prevent publication. RAW and sidecar writing require
  separate transaction and rollback qualification.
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
cannot decode the payload. Verify its preservation where retained;
any qualified omission from a derivative follows A04A.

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

Metadata Editor now executes qualified descriptive metadata
proposals through the shared metadata execution and publication
services. Inspection and drafting remain non-mutating. Only an
explicitly approved execution contract authorizes publication.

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

- A06-027 MUST bound outstanding submitted tasks as well as
  actively executing workers. A fixed worker count alone
  does not justify an unbounded executor submission queue.

- A06-028 MUST bound pending result delivery and GUI admission.
  Apply backpressure, incremental model updates and coalesced
  notifications where producers can outpace consumers.
  Choose bounds appropriate to the operation's result size,
  throughput and cancellation requirements.

- A06-029 MUST reject obsolete asynchronous results using
  stable entry identities, compatible source observations
  and request or generation identity. Workers must not
  update replaced inventories, closed dialogs, superseded
  settings or invalidated approval plans.

- A06-030 MUST stop new admission on cancellation, release
  blocked producers, terminate owned processing and complete
  worker cleanup before destroying dependent state.

  Reuse existing ordered inspection, bounded inventory
  admission, thumbnail scheduling and job lifecycle
  infrastructure. Operation-specific workers remain justified
  only where their actual processing contracts differ.

Performance measurements should distinguish:

1. Invocation to first visible window.
2. Selection preparation.
3. Source inspection and capability detection.
4. First usable review.
5. Visible thumbnail availability.
6. Sort/filter responsiveness.
7. Cancellation latency.
8. Rendering, encoding, validation and publication.

### Observation reuse boundaries

Reuse successful identity-qualified inspection observations
within their documented scope and lifetime.

Normalized or staged representations require independent
inspection when they differ materially from the previously
qualified representation.

Reuse does not eliminate required source validation,
capability checks, complete output decoding, ICC checks,
container verification or publication authorization.

Choose cache and process ownership based on actual consumers,
not speculative future reuse.

### Codec execution and verification reuse

- Prefer qualified compressed-domain operations and native
  codec facilities over unnecessary full-image rasterization.

- Reversible JPEG recompression into JPEG XL must establish
  exact reconstruction of the complete staged JPEG byte
  stream before claiming original JPEG preservation.
  Encoder success alone is insufficient.

- Direct recompression must independently establish supported
  output container properties, stored geometry, sample depth,
  channel semantics, orientation and required color behavior.

- If direct recompression cannot satisfy the operation's
  preservation contract, use the qualified primary-image
  raster path where permitted by the reviewed operation.
  Cancellation and source identity failures must never
  authorize fallback.

- Temporary codec inputs must use protected, identity-bound
  source access and bounded private staging. External codecs
  must not reopen original source paths when that would
  compromise protected inspection guarantees.

- Disposable intermediate image compression is a processing
  decision, not a user-facing output-quality decision.
  Avoid expensive intermediate compression unless measured
  storage, memory or resource constraints justify it.

- Lossless encoder effort may trade processing time against
  output size, but must not change decoded pixel fidelity.
  Lossy quality, sample depth, alpha handling and metadata
  policies must not be silently weakened for performance.

- Successful output verification may be reused within the
  individual execution lifecycle when bound to the exact
  verified output identity and compatible semantic contract.

- Reuse an already verified decoded representation for
  geometry, channel, sample-depth, pixel-equivalence and ICC
  checks where those observations are sufficient.

- A material change to staged output invalidates observations
  affected by that change. Metadata restoration, reencoding
  or replacement must receive the applicable renewed checks.

- Do not introduce global output-verification success caches,
  unbounded retained rasters or unchecked verification bypasses.

- Verification reuse does not replace source identity checks,
  reviewed destination validation or collision-safe publication.

- Qualify performance through the actual production execution
  path, including required preparation and verification.
  Isolated codec measurements establish opportunities but
  do not establish achieved application-level improvements.

- Record execution time, subprocess count, output size,
  preservation results and relevant processing-stage timing
  when assessing substantial codec optimizations.

- Report real processing stages through the existing shared
  job infrastructure. Distinguish source validation, staging,
  encoding, reconstruction, decoding, verification and
  publication where applicable. Batch percentages must reflect
  actual completed work, not invented codec progress.

### Performance campaign sequencing

- A06-018 MUST establish correctness and identify shared
  ownership before optimizing. Address demonstrated performance
  and scalability defects during implementation of the affected
  workflow. Broader tuning may follow a stable implementation.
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
  throughout performance-sensitive development, including
  latency, throughput, subprocess counts, memory,
  scratch-space consumption and cancellation latency.
  Repeat applicable measurements at release checkpoints.

Each development assignment integrates correctness,
shared ownership, source safety, native UI behavior,
scalability and focused qualification.

Correctness takes precedence over optimization. This does
not authorize knowingly introducing quadratic processing,
unbounded resource usage or avoidable GUI stalls.

The authoritative backlog determines assignment sequencing.
Release qualification verifies the combined implementation.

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

  Keep development reports, backups, diagnostic evidence,
  benchmarks and agent artifacts under a designated audit
  directory outside the repository. Reuse assignment-specific
  directories and avoid unnecessary full repository copies.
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

- A08-001 MUST use the authoritative backlog as the sole
  development queue. Historical implementation records,
  migration identifiers and superseded proposals are not
  additional assignments.

- A08-002 MUST reconcile each finding against current
  committed source, the complete working tree, previous
  qualification and explicit user acceptance.

- A08-003 MUST identify the actual execution boundary,
  source location, affected consumers, observed behavior
  and applicable architectural requirement.

- A08-004 MUST distinguish confirmed defects, hypotheses,
  improvement candidates, deferred features and incomplete
  qualification.

- A08-005 MUST establish concrete duplication, correctness
  benefit or measured performance evidence before proposing
  architectural consolidation.

- A08-006 MUST account for source protection, preservation,
  resource constraints, publication safety and existing
  user-facing behavior when assessing alternatives.

- A08-007 MUST prioritize critical correctness and source
  safety defects over routine optimization.

- A08-008 MUST NOT use arbitrary module-length, dependency-count
  or total-line-count targets as independent justification
  for architectural changes.

- A08-009 MUST record actual qualification evidence and
  remove completed assignments from the active backlog.
  Historical measurements and implementation records belong
  in Git and development records.

- A08-010 MUST establish the specific risk addressed by a
  proposed safety mechanism, whether existing safeguards
  already address that risk, and whether the additional
  mechanism is proportionate to the operation.

  Prefer removing unnecessary restrictions, redundant
  processing and failed experimental complexity over
  introducing infrastructure to accommodate them.
  Do not weaken established safety guarantees without
  explicit approval.

- A08-011 MUST distinguish a demonstrated defect from a
  suspected cause. After an unsuccessful correction,
  reassess the evidence. Repeated failures require targeted
  measurement at the actual failing boundary before
  additional implementation.

  Remove unsuccessful experimental changes unless they
  provide independently established value. Avoid diagnostic
  tooling or environmental changes when a simpler
  application-level observation can establish the cause.

An audit finding does not authorize implementation.
Scope approval and focused qualification remain mandatory.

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
target and directory identity.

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

Video preservation planning MUST inspect and distinguish:

- Encoded pixel format and bit depth.
- Chroma subsampling.
- Color primaries, transfer characteristics and matrix coefficients.
- Full or limited color range.
- Recognized HDR, wide-gamut and log representations.
- Relevant mastering and content-light metadata.
- Codec and container compatibility.

Preserve the qualified source representation wherever the
selected operation promises preservation.

A deliberate conversion, including bit-depth reduction,
chroma conversion, HDR-to-SDR conversion or tone mapping,
requires an explicitly defined processing policy and
consequential disclosure before approval.

An available encoder or successful decode does not establish
color-fidelity qualification.

Do not silently force an incompatible pixel format, discard
HDR signaling, reinterpret log footage or substitute a
materially lower-fidelity representation.

Verify the actual encoded output representation against the
approved contract. Container metadata alone is insufficient
evidence that decoded image content has been preserved.

Unsupported or ambiguous representations remain blocked
when the required preservation or reviewed conversion cannot
be established.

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

The installer, Doctor, dependency reports and runtime
diagnostics MUST use consistent dependency classifications
and authorization policy.

KIMng MUST NOT manage system packages. Dependency installation
is performed independently by the user or system administrator.
The installer reports dependencies and may suggest distribution-
specific commands, but MUST NOT execute those commands or request
privilege escalation to install dependencies.

Doctor and ordinary runtime diagnostics are diagnostic.
They MUST NOT automatically install packages, modify
configuration, remove dependencies or attempt repairs.

Missing dependencies produce accurate, feature-specific
diagnostics. An unavailable dependency MUST NOT authorize
substitution of an unsafe backend.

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

- A12-011 MUST exercise the actual supported codec,
  inspection, execution and publication paths during
  qualification. Do not substitute an unsupported generic
  encoder or decoder for an established native backend.

- A12-012 MUST verify diagnostic prerequisites before
  requesting manual testing. Prefer reproducible automated
  qualification for backend defects. Manual acceptance
  must identify the exact inputs, operation, relevant
  settings and expected result.

- A12-013 MUST limit repeated acceptance testing to affected
  behavior and credible regression risks. Previously accepted
  workflows need not be manually retested merely because
  unrelated work has changed.

- A12-014 MUST qualify independent format capabilities
  independently. Failure to qualify one format must not
  unnecessarily delay working formats or prevent eligible
  images from proceeding through a mixed-format operation.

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

## A14: Current runtime ownership

This section describes current shared component responsibilities.
It does not establish a separate development queue.

### Native entry points and dispatcher

Dolphin owns ordinary source selection. Native Python
applications own operation argument qualification,
dependency checks, settings, inspection, review and execution.

kim_desktop_exec.DIRECT_MODULES provides the shared direct
launcher authorization inventory consumed by desktop menu
rendering, installation and acceptance tooling.

kim_all retains runtime initialization, supported command-line
routing, installed resource launchers and help. The menu renderer
generates and checks the Bash Python-launcher routes from
kim_cli._ACTION_SPECS. Desktop template rendering enforces that
inventory. Dispatch uses the generated Bash cases directly.

It does not own image processing, metadata processing,
progress dialogs, publication monitoring or per-image
processing orchestration.

Settings, About, License and User Guide retain their
installed entry routes.

Desktop MIME relevance does not establish actual format
eligibility. Native applications remain responsible for
protected selection qualification and meaningful diagnostics.

### Shared configuration and action defaults

kim_settings_file owns general-preference validation,
locked persistence and snapshot-checked atomic publication.
Benign location-unit and online-map preference updates merge
under the configuration lock, preserving unrelated settings
and unknown entries. Partial updates do not authorize changes
to output policy or other protected preferences.

`kim_settings_checkpoints.py` owns checkpoint storage, validation,
coordinated capture and multi-store save orchestration. Settings
retains draft management, widget reconciliation and error presentation.

kim_compress_core owns the shared Recommended and Maximum
compression preset definitions consumed by CLI parsing and
native settings. Convert/Compress dispatch regression coverage
binds desktop action identifiers, ordering and arguments.

Compression translation initialization reuses kim_translation
and its existing catalog cache.

### Shared processing and publication

kim_process owns protected source identity, descriptor access,
ordered inspection, cancellable subprocess execution,
bounded output capture, private staging and compatible
publication primitives.

kim_destination owns shared directory validation,
destination preferences, path-control validation,
numbered destination reservation and reviewed derivative
publication through publish_reviewed_derivative and
PostPublicationDurabilityError.

Reviewed publication retains late source, destination,
approval, staging, collision and durability checks while
reusing kim_process publication primitives.

kim_preview retains shared and operation-specific planning,
whole-plan validation, approval construction, inspection
reuse and review presentation. Foundational consumers use
the authoritative destination and processing owners directly
where their contracts permit.

Do not introduce reverse dependencies from foundational
publication services into preview or GUI planning.

kim_image_encoding owns compatible protected image inspection,
decoded-image record parsing, shared planned geometry, staged
encoding and output verification.

Ordinary image actions, previews and Recipe processing reuse
planned_geometry with operation-specific error handling and
eligibility. Shared still-image selection definitions remain
independent of Recipe-specific processing.

Operation-specific controllers supply explicit settings,
preservation requirements and approved publication plans.

Shared still-image verification checks the required actual
format, dimensions, frame count, complete decoding and
applicable color-profile guarantees.

Encoder availability alone does not authorize a source
representation, specialized format or preservation policy.

### Color profiles and specialized encoding

Preserve exact qualified ICC profiles where promised.

Corrective profile retention must reject invalid profiles,
incompatible decoded color models and substituted profiles.

Color-model compatibility alone is not proof of equivalent
color interpretation.

Photoshop normalization uses the qualified composite profile.
Do not assign an original CMYK profile to normalized RGB pixels.

BMP5 requires verification of the actual bitmap version.

Animated PNG and WebP require container-aware classification,
independent of reported decoded frame counts.

Specialized HEIC, JPEG, HDR, animation, SVG and multipage
representations retain their distinct processing contracts.

Explicit lossless TIFF recompression admits qualified single-page and
multipage TIFF derivatives through shared document execution. Reuse
the protected TIFF directory parser to qualify native page layouts;
verify the reviewed compression, exact decoded page signatures, page
order, native sample precision, orientation and per-page ICC before
publication. Reject subordinate images, ambiguous alpha and unqualified
sample representations. Automatic same-format conversion stays a no-op;
originals remain untouched. Other TIFF metadata is not guaranteed.

Single-page opaque 32-bit grayscale TIFF with normal orientation
supports unsigned integer, signed integer and floating-point samples
through optional libvips. Qualified output compression is uncompressed,
LZW or Deflate with automatic predictor selection.

The shared TIFF recompression path uses protected source snapshots,
cancellable subprocesses and bounded-memory SHA-256 verification of
decoded native samples. Native directory verification includes sample
format, geometry, orientation and exact embedded ICC bytes. Publication
continues through the existing reviewed create-only workflow.

The established unsigned 8/16-bit TIFF path remains unchanged.
Unqualified 32-bit layouts and compression combinations are refused
before execution.

### Stored geometry and displayed orientation

Image geometry observations must distinguish:

- Stored encoded sample dimensions.
- Container or EXIF orientation metadata.
- Displayed dimensions after orientation is applied.
- Whether a decoded intermediate retains orientation metadata
  or has already normalized its pixels.

Orientation values that exchange the horizontal and vertical
axes change displayed dimensions without necessarily changing
stored dimensions.

A decoder that correctly applies orientation must not be
rejected merely because its output dimensions differ from
the original stored sample dimensions.

Conversely, matching dimensions alone do not establish
correct orientation. Mirroring, rotation and normalization
semantics must also be verified where relevant.

Review, preview, conversion, output verification and subsequent
use of a generated image as an input must agree on the
geometry contract appropriate to each representation.

Avoid applying orientation twice to already normalized
raster representations.

Reference JPEG XL processing must distinguish reversible
JPEG reconstruction from pixel decoding. Exact reconstructed
JPEG bytes retain original stored geometry and orientation,
whereas a decoded PNG may contain orientation-normalized
pixels with exchanged dimensions.

### Layered document input and output boundaries

Support for reading an image document does not imply support
for generating, editing or rewriting its native document format.

Qualified layered document input may expose a rendered composite
to compatible image operations without preserving the editable
document structure in derivative outputs.

Reuse shared protected source inspection, normalization,
preview, review, encoding and publication infrastructure.

Composite preparation must establish trustworthy dimensions,
transparency, color interpretation and applicable sample depth.
Unsupported or ambiguous document representations must fail
closed rather than produce an unverified composite.

Review must disclose flattening and the loss of editable
structures where applicable, including layers, masks, text,
channels, document effects and other application-specific data.

PSD-specific restrictions remain in force. XCF input uses optional
GIMP 3 for native composite rendering. Shared conversion paths
handle raster outputs, with explicit precision and alpha handling.
Floating-point XCF to EXR uses a linear floating-point composite.
Other outputs retain their format-specific precision restrictions.

Native PSD, PSB and XCF generation and editable-document
modification remain outside the approved output scope.

Layered documents are accepted as rendered inputs for Convert,
supported creation workflows and previews. Resize, crop, rotate,
flip, compression and other pixel-editing actions require a raster
source. Recipes that change image pixels follow the same rule.
Qualification checks protected source signatures before processing.
Shared composite renderers remain available to supported consumers.

### SVG ownership

kim_svg supplies the shared protected static-SVG qualification,
isolated rendering and validated raster normalization service.

Convert uses this service without importing Icon Generator's
platform planning, icon packaging or publication models.

Icon Generator retains representation-specific geometry,
ICO/ICNS generation and bundle validation.

### Shared original-image and preview caches

kim_image_cache owns reusable bounded original-image caching.

Original-image identity is independent of encoder settings.
Use verified source identity and compatible representation
keys.

Smaller inventory thumbnails may derive from a compatible
qualified original-image representation.

Planned previews retain operation-specific settings and
geometry identity.

Encoded artifact caches retain their own verification,
manifest, digest, resource-bound and lifetime contracts.

An invalid display thumbnail may be regenerated. Artifact
integrity failure cannot authorize publication.

Cache ownership belongs to the invocation or another explicitly
qualified lifetime, not an individual transient dialog where
the same observation remains valid across navigation.

### Compression and Convert invocation lifecycle

Native settings remain owned by the invocation across
Review Changes and Back navigation.

Successful source inspection is reusable while the complete
source identity and required observation scope remain valid.

Compression admission retains qualified auxiliary-content fallback
observations across compatible settings and review navigation.
Empty fallback observations do not establish Partial preservation.
Actual warnings remain available independently of optional cache
limits.

Compression inventory presentation reuses table items, maintains
incremental status counts and avoids redundant visibility updates.
Reused rows must not retain stale identities, icons or styling.

Compression uses inventory-only Review Changes. It does not
generate Original and Planned comparison panels or encode
previews for review. The reviewed plan retains the exact
format-specific encoder settings and output destinations.

Final staging and publication retain independent
authorization and verification.

Convert retains its qualified inventory-only review.
Do not instantiate unused comparison widgets, workers
or private comparison workspaces.

Reusable comparison infrastructure may remain available
where an actual supported consumer requires it.

### Shared destination review lifecycle

kim_review_ui owns compatible destination controls,
destination edit invalidation, debounced submission,
review presentation, adaptive geometry and thumbnail
inventory helpers.

Destination changes invalidate approval immediately.

Replan destination mappings and collisions using the
authoritative operation planner without rereading unchanged,
successfully inspected sources unnecessarily.

Preserve valid rows, selection, thumbnails, comparison
results and private artifacts where their identities
and settings remain compatible.

A failed destination change cannot silently restore
Apply authority.

Retain specialized planning and exact publication guards
where operation contracts differ.

Set Dates and video frame and Contact Sheet reviews reuse
DestinationReviewLifecycle. Destination validity and asynchronous
preview readiness remain separate approval conditions.

Icon Generator reuses DestinationControls in configuration and
review while retaining its specialized asynchronous bundle planner
and protected publisher. Destination changes reuse compatible
prepared artwork. The exact reviewed folder or archive remains
part of the approved bundle plan.

### Shared progress and completion

kim_job supplies compatible native job progress,
BatchProgressController, owned worker lifecycle,
structured batch accounting and completion reporting.

Operation workers provide actual stages and outcomes.
Presentation must not determine publication success.

Cancellation is idempotent. Completion waits for owned
worker termination and required cleanup.

Preserve separate counts for successful, skipped,
blocked, failed, cancelled and unprocessed items.

Retain exact successful output paths for applicable
completion actions.

Completion notifications and dialogs follow the established
user preferences and actionable-result policy.

Progress percentages describe actual measurable work.
Opaque subprocess operations remain indeterminate.

### Recipe-backed Web Export

Web Export presets use shared Recipe settings, planning,
approved execution, metadata verification and publication.

Presets prefill settings. They do not bypass Review Changes.

Recipe-based intermediate processing retains its distinct
contracts. Final publication remains derivative-only.

### Recipe schema and resolved execution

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

### Shared image inspection contract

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

### Shared Recipe execution and standalone Crop

Crop, Recipe Runner and Web Export share the approved execution
worker in `kim_recipe_execution.py`. The headless
`kim_recipe_core.execute` engine remains the authoritative
Recipe processing and reviewed publication service.

The shared worker owns recipe and selection snapshots,
approved-plan enforcement, protected inspection context,
execution signals, result collection, interruption and
exception handling.

Standalone Crop explicitly selects its metadata fallback
and stop-on-error policy. Ordinary Recipe execution retains
its overlay metadata policy, automatic Watermark fallback
and logo inspection context.

Web Export imports the shared worker without loading the
complete Recipe Runner application.

Standalone Crop uses the shared progress controller,
completion reporting and worker termination infrastructure
in `kim_job.py`. Independent Crop execution and progress
implementations have been removed.

Crop Review Changes uses:

- Bounded background inspection with incremental observations.
- Complete selection inventories, including blocked inputs.
- Stable source indices and identity-validated inspection reuse.
- Destination-only replanning without unnecessary reinspection.
- Batch-wide filename numbering and collision qualification
  before Apply becomes available.
- Explicit approval of the eligible subset.
- Exact approved output filenames and destinations.
- Shared thumbnail scheduling and selected-image comparisons.
- Reviewed pixel arguments for original/planned crop geometry.
- Stale-preview rejection and bounded preview processing.
- Expandable inventory and comparison presentation.
- Consistent thumbnail row heights, blocked-row italics and
  palette-derived shading.
- Grouped diagnostics retaining affected source paths and
  exact reviewed output paths.

Standalone Crop destination selection belongs exclusively
to Review Changes. Preview generation cannot authorize
publication or replace output verification.

### Extension Check

Extension Check uses shared protected inspection and
ordered inspection scheduling with bounded concurrency.

Its model-backed inventory separates authoritative
inspection records from presentation sorting and filtering.

Result delivery and GUI admission are bounded.
Status counts are maintained incrementally.

Incomplete or cancelled inspection cannot authorize
publication.

Review contains all eligible mismatches independently
of the current inspector filter.

Correctly named derivative copies use existing reviewed-copy
execution, source identity verification, destination snapshots
and collision-safe publication.

No image re-encoding or original overwrite is introduced.

### Rename, dates and existing metadata actions

kim_rename owns Rename planning and review.

The date workflow uses kim_date_dialog, kim_date_tools
and kim_date_execution for settings, timezone semantics,
approved planning and execution.

Dedicated metadata actions use their established protected
metadata processing and reviewed publication services.

Explicit original-update authorization for dedicated actions
does not establish general overwrite-originals support.

Metadata Editor supports create-only embedded descriptive
metadata writing for qualified JPEG, PNG, TIFF, WebP, HEIC,
HEIF, AVIF, JPEG XL and JPEG 2000 still images.

Individual and batch proposals share the same sealed execution
contract, typed assignments, explicit representation and language
targets, combined review, protected inspection and atomic
publication services.

The verifier preserves unrelated embedded metadata and compares
reviewed scalar and list assignments without losing literal
numeric text. Preserve list order, duplicate values and
literal textual representations where the metadata contract
requires them. Serialization coercion must not turn numeric
text into a different metadata value.

XMP default-language edits must preserve other
language alternatives. Legacy IPTC writes remain subject to
container and character-encoding qualification.

JPEG, PNG and TIFF retain encoded-content preservation checks.
Additional qualified formats use decoded-image and ICC-profile
preservation together with exact metadata verification. JPEG XL
uses the existing reference decoder.

Reuse established native codec and protected inspection
services where the generic image backend lacks support.
Do not create competing decoding implementations solely
for metadata verification.

Distinguish legitimate container bookkeeping changes from
unauthorized changes to descriptive metadata or image
content. Structural exceptions must be specific to their
qualified meaning and supported by the remaining approved
preservation checks. Do not broadly discard unmatched
metadata or suppress verification failures.

This does not establish
encoded-byte, auxiliary-image, HDR or proprietary-container
preservation for every variant.

Metadata-only derivatives follow A04A. Inability to preserve
ancillary content alone must not prevent verified execution
of the requested metadata assignments. Prefer the qualified
path retaining the greatest image fidelity and unrelated metadata.

Private staged derivatives may tolerate access-time changes
during metadata extraction. This exception does not authorize
changes to their other identity attributes or relax protected
original-image inspection.

RAW writing, sidecar writing, IPTC/XMP synchronization and
original replacement are not enabled by this qualification.

### Desktop and installer ownership

tools/install_inventory.sh supplies the managed runtime
installation inventory.

tools/render_desktop_menus.py renders and validates the
static service-menu inventory before installed files
are replaced.

Static action identifiers and dynamic Recipe identities
remain stable independently of launcher implementation.

The installer and acceptance toolkit share the direct
launcher authorization inventory.

Dynamic Recipe shortcuts preserve user-owned Recipe
identity and explicit shortcut authorization.

Installation suppresses unnecessary intermediate KDE cache
refreshes. Interactive shortcut changes retain their
appropriate refresh behavior.

Batch compilation, ownership-verified obsolete-file cleanup
and manifest recording preserve unrelated files and user
configuration.

Installed build identity must distinguish committed source
from builds containing additional working-tree changes.

## A15: Creation and composition architecture

### Processing ownership

kim_composition owns compatible ordered composition
planning, protected preparation, rendering orchestration,
validation, cancellation and publication.

Creation workflows retain specialized configuration,
geometry, ordering, layout and output verification.

Graphical creation requires Review Changes. Explicit
headless invocation contracts remain separate and must
not create a graphical approval bypass.

### Inventory and source admission

OrderedImages and CreationInventory coordinate creation
selection, ordering, inspection and previews.

Initial and subsequent source admission occurs outside
the GUI thread with bounded batch delivery.

Compatible creation admission and source inspection workers share
acknowledged batch delivery. Producers wait for consumer acknowledgment
before submitting another batch. Cancellation releases waiting
producers, and obsolete workers cannot update replacement inventories.

Source deduplication uses physical source identity,
not destination-entry identity.

Subsequent admission revalidates relevant existing
identities. Duplicate-only additions do not require
full membership refresh.

Initial natural filename ordering reuses natural_text_key and
natural_path_key in kim_selection.py. Creation inventories and
composition execution share this ordering implementation without
launching an external sorting process.

Composition order remains independent of presentation
sorting and filtering.

Drag-and-drop reordering has one move owner. Native
cleanup must not remove already reordered sources.

Preserve source membership, inspection state and
thumbnail identity across valid reorder operations.

### Readiness, review and rendering

Reuse compatible shared readiness, destination validation,
eligibility and approval infrastructure.

Blocked sources remain visible and excluded from the
authorized actionable selection.

Operation-specific constraints determine whether the
eligible selection can produce a valid deliverable.

Collage layout, shuffle and rotation assignments are
frozen before approval. Destination edits cannot
regenerate those assignments.

Representative previews reuse compatible production
geometry and rendering services at bounded sizes.

Preview rendering is not publication authorization.
Fixed-pixel effects may differ proportionally at
reduced preview dimensions.

### Composition preview ownership

Use bounded asynchronous thumbnail and composition-preview
storage. Preserve qualified pixels across presentation-only
changes.

Request higher-resolution representations only where
needed. Keep existing qualified pixels visible during
replacement decoding.

Registered static composition renderers serve compatible
configuration and review presentation.

Animation and Slideshow retain specialized playback
requirements.

Gallery preview is a bounded representation of layout
and appearance, not execution of the final website.

Caption thumbnails participate in the existing shared
inventory thumbnail lifecycle.

The shared picker may reuse compatible identity-qualified
caller-owned thumbnails. Custom decoder requirements
retain isolated cache ownership.

### Composition progress

composition_stage and the shared job lifecycle report
actual measurable preparation, rendering and verification
progress.

Use determinate progress only when completed work and
its total are known.

Keep external opaque encoding operations indeterminate.
Encoding completion does not establish verified
publication.

### GIF and APNG creation

GIF and APNG share qualified canvas geometry:

- Fit: proportional scaling into the first oriented source
  canvas, with appropriate padding.
- Fill: proportional scaling and centered cropping to the
  first oriented source canvas.
- Preserve: padding to the largest required canvas without
  resizing source pixels.

GIF inspection uses logical canvas geometry rather than
optimized partial-frame descriptor dimensions.

GIF preparation produces indexed-color frames individually.
Container assembly is incremental rather than accumulating
the entire selection in one decoded pixel cache.

Preserve exact centisecond delays, zero-delay frames and
the established total-iteration loop convention.

Existing animated GIF inputs require disposal-aware decoding.
Temporary extracted frames remain source-scoped.

Validate geometry, frame count, delays, loops, container
structure and complete decoding before publication.

Resource limits belong to the qualified implementation.
Do not misrepresent implementation limits as format limits
or increase system-wide decoder limits to conceal unbounded
processing.

## A16: Video architecture

Video orchestration is implemented in Python using
shared protected processing and reviewed publication.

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

Remove Audio may create a separate silent derivative when
proprietary or timecode data streams cannot be faithfully
stream-copied by FFmpeg (for example DJI `djmd`, `dbgi`, and
`tmcd` tracks in MP4/MOV), provided the exact omissions are
disclosed outside the table before Apply and approved through
mandatory Review Changes. Execution independently validates
the approved omission indices against the source stream
inventory, maps `0` minus audio and only the individually
approved stream indices, and verifies zero audio streams plus
retained compatible streams (including attached pictures and
stream-copied primary video).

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

## A17: Camera preservation contracts

### Protected camera compatibility fixture library

The authoritative camera compatibility fixture library is
a protected, locally configured collection of representative
media resources. Its filesystem location is environment-specific.

This directory contains representative GoPro, Apple iPhone,
Samsung, Google Pixel, DJI and Canon EOS 90D media resources.

Native camera JPEG and associated RAW resources, where available,
provide distinct qualification inputs. RAW identification,
protected metadata inspection and preview support do not establish
authorization for RAW transformation or writing. Embedded JPEG
previews must not be represented as decoded full-resolution RAW
images.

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

### GoPro dependent-thumbnail GPS preservation

Qualified GoPro dependent-thumbnail MPF resources contain
a primary JPEG, dependent JPEG and proprietary application
metadata. They are not HDR gain-map representations.

The qualified metadata preservation path validates primary
encoded image content, exact dependent-image bytes,
MPF relationships, proprietary APP6, embedded EXIF
thumbnail content, opaque MakerNotes, decoded image
fingerprints, ICC profiles, approved GPS assignments and
unrelated metadata.

Regenerated thumbnail offsets require independent
verification of the referenced thumbnail content.

A qualified camera-specific MPF primary-length correction
may be applied to the private derivative where the
original reported length exceeds the actual JPEG boundary.

Do not modify original resources.

Shared helpers reside in kim_jpeg_gainmap,
kim_jpeg_webp_metadata and kim_metadata_execution.
GPS execution uses staged normalization through kim_location.

Other metadata writers require independent integration
and qualification.

Preserved opaque proprietary content is not certified
free of additional location information.

### Qualified Samsung descriptive SEF preservation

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

Crop's existing EXIF tag-copy mechanism can reconstruct GPS
rational values. Numerical GPS equivalence was accepted for these samples.
Subsequent qualification of Samsung SM-S901W descriptive SEF JPEGs
established exact GPS rational representation preservation during
qualified Rights edits, including latitude, longitude, altitude and
their reference values. The descriptive SEF trailer was preserved.

GPS Remove and Reduce intentionally change the applicable location
representation and remove qualified location-bearing SEF content.
Exact rational preservation during Rights edits does not establish
the same guarantee for every metadata operation.

Synthetic C2PA APP11 regression coverage verifies fail-closed handling
of unsupported descriptive SEF and credential combinations. Genuine
Samsung signed Content Credentials media and a compatible verifier
remain necessary for native credential qualification.

Qualified GoPro and DJI dependent-thumbnail MPF orthogonal transforms
re-admit previously rotated derivatives for subsequent orthogonal
operations. Approval and output checks still bind camera layout,
primary dimensions and the transformed dependent representation.

### Qualified dependent-thumbnail and still HDR JPEG resizing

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

Complete preservation of unknown auxiliary representations,
unsupported orientation changes, nonproportional geometry, malformed
MPF references, conflicting HDR parameters and unsupported Motion
Photo Resize requires further qualification. Apply A04A to permit
independently qualified derivatives with disclosed ancillary losses.
GoPro and DJI orthogonal transformations, custom rotation and Crop
require further proprietary metadata and embedded-preview
qualification.

## A18: CLI architecture

The optional command-line frontend consumes the same
authoritative inspection, configuration, capability,
planning and diagnostic services as native workflows.

Bash remains a thin launcher. Python owns CLI reporting
and orchestration.

Ordinary Dolphin invocation must not incur unnecessary
CLI imports, tracing or capability probes.

CLI inspection and planning retain protected read-only
source access. Exported plans are reports, not approval
tokens.

Structured output uses versioned schemas, stable action
and status identifiers, appropriate resource bounds and
documented exit statuses.

Keep machine-readable standard output separate from
diagnostic output.

Tracing is disabled by default. Distinguish wall-clock
time, exclusive processing time and overlapping worker
activity.

Version and installed build reporting reuse manifest
identity without requiring unrelated processing dependencies.

Capability reporting distinguishes backend availability
from qualified KIMng processing and preservation support.

Configuration reporting identifies authoritative defaults,
persisted settings, environment overrides, invocation
settings and validation failures.

Privacy-conscious defaults apply to metadata, location,
configuration and diagnostic reports.

Standalone Apple Live Photo actions and paired publication have
been removed; shared read-only recognition remains in
`kim_live_photo.py` for compatibility within existing workflows.

The authoritative backlog defines proposed CLI features
and implementation scope. This architecture does not
authorize new command execution, metadata writing,
original replacement or serialized-plan execution.

## Large-image WebP execution characteristics

Production measurements on an 8160 x 6120 JPEG XL source
established the following execution costs:

| Boundary | Seconds |
|---|---:|
| Reference decoding and PNG intermediate validation | 4.793 |
| ImageMagick WebP encoding | 15.121 |
| Final output validation | 0.869 |
| Complete conversion | 20.863 |

The derivative was byte-identical to the previous production
result. Original source bytes and filesystem timestamps
remained unchanged.

ImageMagick default WebP encoding matched explicit quality
75 byte-for-byte. Explicit quality 92 substantially increased
output size. Threaded encoding provided negligible benefit.

Native cwebp at quality 75 and method 4 produced identical
VP8 image payloads but different EXIF payloads. It reduced
peak process memory from approximately 669 MiB to 297 MiB,
without meaningful throughput improvement.

Retain the existing ImageMagick encoder and validation
contract. Do not introduce an alternative encoder solely
for this workload.

Independent ordinary still-image conversion now supports
resource-aware concurrent execution through the shared
reviewed image executor and ordered worker infrastructure.

The initial admitted formats are ordinary JPEG, PNG, WebP
and JPEG XL sources with qualified JPEG, PNG or WebP output.
Ordinary single-frame JPEG, PNG and WebP Resize also
uses this shared concurrency policy. Other execution
categories retain sequential processing.

The default policy requests up to four concurrent jobs,
subject to CPU, estimated decoded memory, scratch storage
and source observations. When concurrency is admitted,
compatible encoder subprocesses default to two internal
threads. Sequential execution retains established threading.

Optional decoder thread control is discovered through the
installed executable and cached by executable identity.
Unsupported optional controls retain established behavior.

The scheduler stops admitting work on cancellation, settles
already-admitted outcomes and preserves successfully published
outputs. All workers retain independent source validation,
private staging, output verification and exact reviewed
publication authority.

Publication uses the existing atomic no-replace publisher,
with serialized publication within the concurrent batch.
Completed derivative outcomes are delivered to the
progress controller in completion order. Available worker
slots are replenished without waiting for slower preceding
inputs. The final execution report restores reviewed
selection order.

Read-only inspection consumers retain ordered delivery.
Both delivery modes reuse the same bounded scheduler,
cancellation context and owned-worker cleanup.

The following measurements were obtained through complete
reviewed production execution of five independently stored
8000 x 6250, 8-bit RGB synthetic JPEG XL sources to WebP.

| Batch workers | Encoder threads | Wall time (s) | Child CPU (s) | Peak threads | Aggregate RSS (GiB) |
|---:|---|---:|---:|---:|---:|
| 1 | Unrestricted | 72.986 | 83.163 | 19 | 0.711 |
| 2 | 2 | 44.924 | 77.265 | 10 | 1.386 |
| 2 | 4 | 44.840 | 78.584 | 14 | 1.383 |
| 4 | Unrestricted | 30.182 | 85.850 | 74 | 2.734 |
| 4 | 1 | 31.319 | 78.512 | 14 | 2.737 |
| 4 | 2 | 30.313 | 78.805 | 18 | 2.736 |
| 4 | 4 | 29.940 | 81.890 | 26 | 2.735 |

All 35 outputs were byte-identical across configurations.
Original hashes and filesystem attributes were preserved.
Exact reviewed targets and staging cleanup were verified.

The selected four-worker, two-thread policy reduced wall
time by approximately 58.5 percent versus sequential
execution. Relative to unrestricted four-worker execution,
peak process-tree thread count fell by approximately
75.7 percent and aggregate child CPU time by 8.2 percent,
with comparable elapsed time.

These are synthetic workload measurements, not universal
format performance guarantees. Resource estimates remain
conservative admission heuristics rather than hard codec
memory or scratch limits.

Real encoder cancellation, late destination collision
isolation, completed-publication retention and mixed ordinary
conversion have focused regression coverage.

Native acceptance, broader photographic workloads and
additional compatible derivative operations remain separate
qualification obligations.

Metadata-bearing JPEG XL inputs retain their qualified
PNG staging path until an equivalent preservation-safe
alternative is established.

### Ordinary Resize concurrent execution

Resize reuses identity-bound structured frame observations
from the existing protected frame-inspection cache.
Review retains numeric source and planned output dimensions
rather than reconstructing geometry from display strings.

The shared resource estimator accounts for the larger of
source and output pixel counts. Enlargement therefore
increases memory and scratch admission estimates.

Concurrency requires complete reviewed single-frame
observations and ordinary JPEG, PNG or WebP processing.
HDR gain-map resizing, standard JPEG fallback from
auxiliary-bearing sources, dependent camera previews,
descriptive Samsung SEF preservation and unqualified
multi-frame processing retain sequential execution.

Production execution continues to revalidate source
identity, inspect the source, enforce preservation
requirements, verify the encoded derivative and publish
only the exact reviewed target.

The following measurements used six independently stored
6000 x 4000 synthetic JPEG, PNG and WebP images.

| Geometry | Workers | Encoder threads | Execution (s) | Child CPU (s) | Peak aggregate RSS (GiB) |
|---|---:|---|---:|---:|---:|
| 50% | 1 | Unrestricted | 12.622 | 24.965 | 0.287 |
| 50% | 2 | 2 | 7.709 | 17.967 | 0.468 |
| 50% | 4 | 2 | 4.723 | 17.605 | 0.840 |
| 125% | 1 | Unrestricted | 55.615 | 84.476 | 0.617 |
| 125% | 2 | 2 | 40.491 | 71.249 | 1.095 |
| 125% | 4 | 2 | 23.690 | 71.246 | 2.005 |

Four concurrent workers reduced execution time by
62.58 percent for reduction and 57.40 percent for
enlargement. All 36 reviewed outputs were produced,
source attributes and hashes were preserved, and
private staging was removed.

JPEG and WebP outputs were byte-identical across the
tested configurations. PNG outputs differed only in
encoder-generated tIME and date:timestamp fields.
Repeated sequential controls reproduced these differences.
PNG compressed pixel data, decoded pixels and remaining
observed metadata were equivalent.

Regression comparisons preserve every other PNG chunk,
including its order and CRC validation. No production
metadata is removed to obtain deterministic test results.

Resource measurements are sampled process-tree RSS and
destination allocation, not enforced resource ceilings.
The default remains resource-aware, with sequential
fallback for incomplete or unsuitable observations.

### Consolidated Rotate, Flip and Flop architecture

All existing Dolphin menu entries and CLI routes (`rotate`,
`rotatewithexif`, and `flipflop`) converge on a single workflow
(`run_transform_workflow`), configuration dialog
(`TransformBatchDialog`), review dialog (`RotateReviewDialog`),
and plan contract (`operation: "transform"` with per-entry
`"action"`). Each entry carries its own action (`"90"`, `"270"`,
`"180"`, a custom angle string, `"EXIF"`, `"flip"`, or `"flop"`),
so mixed batches of rotations, reflections, and skips are planned,
reviewed, independently verified by `verify_reviewed_transform`
(including frozen preservation disclosures and source digests),
and executed through the same path.

Flip and Flop are distinct reflection operations (`-flip` and
`-flop`), not rotation angles. Per-operation filename affixes
and timestamp behavior (rotations and EXIF auto-orientation
preserve source timestamps) are derived from each entry's action.
All transformations remain create-only.

### Ordinary transformation concurrent execution

Orthogonal Rotate, Flip and Flop share the existing
resource-aware derivative executor used by Convert and Resize.
The transformation review retains identity-bound protected
frame observations for resource admission.

Qualified ordinary lossless JPEG and single-frame PNG/WebP
raster transformations may execute with up to four concurrent
workers and two encoder threads per worker.

Custom angles, EXIF auto-orientation, JPEG re-encoding,
specialized preservation paths, multi-frame images and
incomplete observations remain sequential.

Repeated sequential controls established that the existing
PNG transformation backend regenerates date:create and
date:modify. Transformation equivalence tests exclude these
fields in addition to tIME and date:timestamp. Resize retains
its stricter comparison. Production metadata is not modified
by these test rules.

Six synthetic 24MP mixed-format images were processed for
each operation and worker configuration.

| Operation | Workers | Execution (s) | Child CPU (s) | Speedup |
|---|---:|---:|---:|---:|
| 90 | 1 | 21.862 | 22.287 | 1.00x |
| 90 | 4 | 7.307 | 22.287 | 2.99x |
| 180 | 1 | 22.469 | 24.378 | 1.00x |
| 180 | 4 | 7.015 | 22.928 | 3.20x |
| 270 | 1 | 22.394 | 22.800 | 1.00x |
| 270 | 4 | 7.303 | 22.487 | 3.07x |
| flip | 1 | 22.660 | 24.593 | 1.00x |
| flip | 4 | 7.222 | 23.492 | 3.14x |
| flop | 1 | 22.372 | 24.468 | 1.00x |
| flop | 4 | 7.049 | 23.341 | 3.17x |

All 60 benchmark derivatives passed output equivalence,
source invariance and staging cleanup checks. Focused
regressions cover publication collision isolation and
cancellation after successful publication.

Native acceptance remains separate from automated qualification.

## Reviewed execution and inspection consolidation

Accepted December 2026.

### Approval validation

Reviewed derivative execution validates the approved plan once at the
execution boundary. The validated approval is recursively immutable and
execution receives its own private working representation. Controllers
must not repeat equivalent approval validation unnecessarily.

Metadata execution uses an indexed, sealed approval session rather than
revalidating the complete batch for every selected image. Source identity,
approved destinations, collision checks, independent output verification,
and publication protections remain mandatory.

### Invocation-scoped inspection reuse

Resize settings and review share a bounded in-memory frame inspection
cache. Cache entries are associated with verified source identities.
Reusing an inspection must not bypass identity validation, cancellation,
or protected source access.

The cache is limited to 10,000 entries and 100,000 frame records.
Invocation-scoped inspection reuse replaces the previous temporary
frame-inspection JSON cache.

Single-frame JPEG-to-WebP Convert planning reuses successful
source-only metadata and auxiliary-content disclosure observations
within the existing invocation cache across compatible quality changes.

Retained summaries are immutable, identity-bound and limited to
4,096 sources. Source replacement or incompatible observation scope
invalidates reuse. Operation-specific eligibility, settings,
warnings and approval are rebuilt for the current request.

Exact ICC extraction and specialized representations retain their
independently qualified inspection paths. Execution verification
must not be replaced with cached planning observations.

### Protected decoding

Qualified ordinary single-frame JPEG, PNG and WebP sources may use
header-based admission without an additional preliminary full decode.
Encoding failures and diagnostics remain fail-closed, and independently
decoded output verification remains mandatory.

Specialized, auxiliary-image, animated, HDR and otherwise unqualified
sources retain applicable inspection and verification requirements.
When complete ancillary preservation is unavailable, apply A04A.

Orientation observations should be reused across compatible encoding
and conversion stages rather than repeating equivalent inspection.

JPEG scan validation uses native byte searches to locate candidate
marker boundaries while retaining existing structural validation rules.

### Backend capabilities

Compatible ImageMagick and FFmpeg capability consumers share bounded,
identity-aware, single-flight capability inspection.

Successful capability observations, including qualified negative
observations, may be reused. Failed or incomplete probes are not
authoritative cached capabilities.

Executable identity and relevant environment changes invalidate
associated observations. In-place configuration or policy changes that
do not alter the observed executable identity or environment remain
a limitation of this cache.

### Compression execution

Convert owns WebP and JPEG XL mode validation in kim_image_encoding.
CompressionOptions and schema-4 Recipe image steps adapt quality and
effort through still_encoder_settings. Automatic WebP keeps the existing
quality-driven behavior, including lossless at 100. Explicit lossy 100
selects VP8. Existing Recipe conversions without a JPEG XL mode map
quality 100 to lossless and lower qualities to lossy. New Automatic JPEG XL
and both Compression presets use lossless effort 3. A final compression
step controls the single output encode. Reviewed settings are part of the
approved operation.

JPEG XL uses cjxl, djxl and jxlinfo. Compress qualifies normalized
8/16-bit stills and compares supported EXIF and XMP boxes before
publication. Reconstruction data and unsupported boxes block recompression.
Only an eligible original JPEG can use verified reconstruction. Recipe
pixel operations feed a private PNG to the reference encoder. Verification
uses decoded ICC bytes because metadata tools may omit codestream profiles.
WebP checks the encoded mode and qualified sample and ICC preservation,
before publication.

Ordinary qualified compression batches reuse the shared derivative
worker-budget and bounded scheduling infrastructure. Encoder thread
budgets remain bounded. Specialized or insufficiently qualified
sources retain conservative execution behavior.

Concurrency must preserve approved output paths, protected source
identity, private staging, collision-safe publication, cancellation,
and retention of successfully published outputs.

Qualified Pixel Ultra HDR and HDR Motion Photo JPEGs may proceed
through Compression as reviewed SDR JPEG derivatives when complete
auxiliary preservation is unavailable.

The fallback retains the complete primary-image geometry and
preserves independently supported EXIF, ICC, IPTC and descriptive
XMP through the existing shared JPEG metadata restoration path.

The reviewed Partial entry identifies applicable omissions of
HDR gain maps, embedded Motion Photo video, extended XMP camera
metadata and invalidated Content Credentials.

Compression and Resize bind required preservation disclosures
to their approved plans. Removed, substituted or inconsistent
warnings invalidate approval. Execution must not silently introduce
additional fallback losses.

Auxiliary XMP groups are removed using the established qualified
metadata restoration contract. Unrelated descriptive XMP is
retained. Metadata within removed auxiliary namespaces remains
subject to that disclosed limitation.

The final derivative must contain no stale auxiliary references,
unsupported retained auxiliary segments or trailing payload bytes.
Source identity, original bytes and filesystem attributes remain
protected. Unknown or malformed layouts remain fail-closed.

Qualified GoPro and DJI dependent-thumbnail compression paths remain
independent of the SDR fallback.

### Shared completion accounting

Compression uses the shared structured batch-result and completion
presentation infrastructure.

Every selected source belongs to exactly one outcome category:
succeeded, failed, excluded, collision-skipped, cancelled during
processing, or not processed.

Unreached cancellation tails are distinguished from processed skips
using actual execution evidence.

Compression size statistics describe successfully published outputs.
Incomplete measurements must be disclosed instead of presenting
misleading aggregate savings.

Completion preferences are shared across compatible workflows.
Operation-specific presentation must not introduce an independent
completion-notification policy.

## Descriptive JPEG preservation and verified publication

Descriptive metadata edits MUST preserve the encoded primary image,
decoded pixels, color profiles and independently preservable auxiliary
resources. Metadata-only publication MUST NOT re-encode the raster.

The descriptive JPEG inspector owns structural qualification for
supported progressive JPEGs, Extended XMP, Ultra HDR, Motion Photo,
qualified Samsung SEF and GoPro dependent-thumbnail containers.
Operation-specific qualification remains mandatory; recognition of a
container does not qualify every operation on that container.

Extended XMP packet relationships and unedited chunks MUST survive
descriptive edits. Auxiliary JPEG and video payloads MUST remain exact
where preservation is promised. MPF relocation MAY update verified
structural offsets and lengths without modifying auxiliary resources.

When an approved descriptive edit invalidates recognized primary C2PA
Content Credentials, the review MUST disclose their removal from the
derivative. The approved loss MUST be bound to the immutable execution
contract. Execution MUST reject preservation requirements that differ
from the approved contract.

Credential removal MUST be limited to the qualified packets. A private
credential-free reference MAY be used for subsequent metadata and
encoded-container verification. Unrelated metadata and auxiliary
resources remain subject to independent verification. The original
image MUST remain unchanged.

For structurally qualified GoPro descriptive edits, opaque MakerNotes
MAY be retained without interpretation. The specifically qualified
read diagnostics do not authorize MakerNote modification or arbitrary
suppression of ExifTool diagnostics. Exact EXIF preservation and
independent primary JPEG, dependent-thumbnail and proprietary APP6
verification remain required. Writer diagnostics remain strict.

Unknown, damaged or unsupported structures remain subject to
operation-specific qualification. Support for recognized primary
C2PA packets does not imply support for arbitrary JUMBF structures
or credential removal from every camera container.

## Private staging, inspection and bounded verification

Original-image inspection MUST retain strict identity protection,
including access time, and use the protected inspection interfaces.

Private staged inputs and outputs MAY tolerate access-time changes
caused by independent desktop readers when their staging directory
has been validated as an owned private directory. All other identity
attributes remain subject to verification. This exception MUST NOT
be applied to original-image inspection or used to excuse content
changes, inode replacement or changed modification/change times.

Verification MUST NOT restore original timestamps to conceal unsafe
inspection.

Decoded-image verification SHOULD reuse qualified native
fingerprinting where its supported-format, orientation, channel,
sample-depth and decoded-byte requirements are satisfied. Unsupported
or ambiguous cases MUST retain the independently qualified fallback.

Output ICC observations SHOULD be reused from the duplicate-aware
metadata verification inventory instead of requesting an additional
identical inspection. Independent image and encoded-container
verification MUST remain intact.

Destination allocation SHOULD reuse bounded directory and filename
family observations. Dense collisions MUST NOT cause repeated
quadratic candidate searches. Cached allocation observations never
replace final destination qualification, exact reviewed filenames
or collision-safe publication.

## Metadata removal and completion accounting

Metadata removal assignments MUST use the shared reviewed writer
through an explicitly qualified removal mode. Removal authorization
is operation-specific and limited to the approved removable fields.
Ordinary descriptive assignments MUST NOT inherit removal privileges.

Completion reports MUST derive counts, published paths, diagnostics
and retained results from actual execution outcomes. Planned output
paths MUST NOT be represented as successful publications.

Successful derivatives with approved ancillary losses remain
successful publications. Their completion diagnostics MUST identify
the losses that actually occurred.

### GPS metadata preservation for auxiliary JPEG containers

GPS editing and GPS-only removal share auxiliary-aware JPEG preservation
verification. Qualified JPEG derivatives must retain encoded primary image
content, decoded pixels, ICC profiles and exact auxiliary payload bytes,
including HDR gain maps and Motion Photo video.

Extended XMP reference changes require independent validation of the primary
reference, chunk identifiers, bounds, complete assembly and checksum.
EXIF thumbnail relocation requires verification of the retained thumbnail.
MPF relocation uses the existing shared relocation implementation and
validated component boundaries rather than trusting rewritten offsets.

When GPS editing invalidates recognized C2PA Content Credentials, removal
from a derivative must be disclosed during review and authorized by the
approved plan. Credential removal is performed on a private reference.
Original-file credential removal is not authorized by this workflow.

Unrelated metadata changes and unsupported or ambiguous container structures
remain fail-closed. Publication must preserve the reviewed destination and
leave the original unchanged for create-only operations.

Applicable GPS derivative review entries retain shared preservation
classifications and source-specific warnings. GPS approval digests
bind both fields alongside operation-specific reviewed changes.

Review classification must agree with its disclosures. Disclosure
mutation, removal or substitution must invalidate the corresponding
approved plan. Existing GPS source, destination, structural and
publication verification remains mandatory.

Classification does not authorize retaining precise location data
that the requested privacy operation requires removing. Qualified Samsung descriptive SEF MCCData removal is supported
during GPS Reduce. GPS compatibility remains representation-specific. Outstanding
camera-specific qualification belongs in the development backlog.

### Video representation preservation and shared previews

Video conversion discovers encoder pixel-format capabilities through
the shared backend-identity-aware capability cache.

Encoder selection is source-specific. AV1 prefers SVT where the source
pixel format is supported and selects AOM where necessary to retain
higher sample depth or chroma resolution. Unsupported representations
and incompatible custom encoder settings are explicitly blocked.

The reviewed representation is bound to encoding and independently
verified before publication. Known color signaling is explicitly
requested and checked. Qualified signaling exceptions require disclosure.
Generated HDR qualification covers MP4 and Matroska representations,
including stream-level and frame-level color signaling, left and
top-left chroma location, mastering display metadata and content light
level metadata. Qualified H.264 and H.265 paths preserve the tested
mastering rational representations. SVT-AV1 uses its applicable
fixed-point mastering representation; its quantization must not be
described as exact rational preservation. Tested content light levels
remain exact.

Genuine DJI 10-bit HEVC BT.709 footage has been qualified for the tested
H.264, H.265 and AV1 conversion paths. Genuine camera HDR10/PQ, HLG and
DJI D-Log M qualification remain outstanding.

Planning rejects AV1 in MOV with the supported backend. Video Convert
review identifies omitted auxiliary stream kinds and tags where
available. Ordinary Video Convert retains supported audio streams.

Faithful remuxing of the tested DJI proprietary telemetry and
timecode tracks remains unsupported by the qualified FFmpeg backend.

Remove Audio creates a silent derivative after mandatory review
explicitly discloses unsupported auxiliary stream omissions outside
the review table. Primary video is stream-copied without re-encoding.
Execution independently validates exact approved omission indices,
excludes only audio and those approved indices, and independently
verifies zero audio streams, retained compatible streams, applicable
video preservation properties and the exact reviewed publication
target. Original media remains unchanged, and ordinary Video Convert
retains supported audio streams.

Shared video settings reuse existing protected video inspection,
contact sheet sampling, interruptible preview tasks and visible-row
thumbnail scheduling.

Selected-video previews use bounded, chronological frame samples.
Preview generation is demand-driven and independently cancellable.
Preview frames do not authorize publication or establish encoded
color fidelity.

### Shared video preview lifecycle and preservation qualification

Ordinary video settings and specialized frame extraction
reuse the shared searchable inventory, protected frame
sampling and bounded preview infrastructure.

Both ordinary video and specialized contact observations
are consumed without redundant FFprobe inspection.

Selected-video contact sheets interrupt background
thumbnail work and wait asynchronously for worker
retirement. Inventory icons retain thumbnail-sized
representations rather than full preview frames.

The dedicated video contact sheet designer retains its
specialized sampling controls and composed-output preview.
Appearance-only changes reuse existing decoded frames.

Permanent video regression coverage includes source-specific
encoder selection, exact pixel-format preservation,
known color signaling, cancellation and reviewed publication.

Generated fixtures establish actual PQ, HLG, BT.2020,
BT.709, full-range and 10-bit chroma preservation through
real downscaling.

For FFmpeg 8.1.2 qualification, synthetic fixture generation
must explicitly bind color properties to frames using
setparams. Encoder options alone did not establish
transfer and primary signaling.

Synthetic HDR mastering observations establish exact
sampled H.264 and H.265 metadata preservation and
representation-precision differences for SVT-AV1.
This does not establish universal HDR metadata preservation.

### Batch-scoped metadata verification transport

Complete duplicate-aware source and output ICC observations
are retained from the existing metadata verification inventories.
Specialized profile reads remain independent where their
observation contracts differ.

Reviewed metadata execution MAY reuse one lazy, read-only
ExifTool process for compatible private-stage inventories.

Persistent requests MUST be restricted to the established
complete verification inventory and the currently authorized,
execution-owned private staging directory.

Original-source inspection MUST retain protected no-atime
stdin access. Arbitrary metadata commands, metadata writes
and incompatible inspection requests MUST NOT enter the
persistent verification transport.

Each request MUST establish independent response framing,
exit status, diagnostics, source identity and bounded output.
Timeouts, cancellation and incomplete responses MUST terminate
and reap the affected process. A failed transport MUST NOT
authorize publication.

The reader lifecycle belongs to the execution batch, not the
GUI application or a global process pool.

Approved Editor execution MUST retain independent complete
source and sidecar verification before private staging and
at final publication. Repeating an identical verification
at adjacent boundaries is unnecessary where no intervening
operation requires separate authorization.

Destination identity, exact filenames and atomic no-replace
publication remain independently enforced.

## Image Health inspection

Image Health uses protected, identity-bound source inspection and
the shared ordered inspection scheduler. Complete inspection uses
the existing resource-policy worker limit, capped at six workers.

Independent diagnostic results distinguish successful checks,
absent representations, non-applicable checks, limited coverage,
warnings, validator failures and established damage.

Raster decoding does not establish complete proprietary-container
integrity. RAW inspection uses existing decoder capabilities and
does not introduce proprietary RAW parsers. Still-image JPEG XL
conversion restrictions remain intact for animated and HDR/PQ inputs.

GIF timing observations reuse the existing block parser and protected
container data. Zero-delay frames receive a playback-compatibility
warning. Unsupported timing representations remain limited.

Selective rechecking invalidates observations for selected sources.
Other observations may be reused only while source identities match.
External sidecars are inspected independently.

Extension correction uses mandatory reviewed derivative publication.
Only qualified target suffixes are eligible. Original source content
is preserved. Reports use exclusive creation and never replace
existing files.

## Image Health inspection and shared infrastructure

Image Health implements F06 through the existing Dolphin
selection and dispatch infrastructure. The former extension
inspection workflow is incorporated into Image Health rather
than maintained as a competing application.

### Inspection boundaries

- Format recognition, extension suitability, decoder eligibility
  and derivative encoding capability are distinct contracts.
- Structural validity does not establish complete pixel decoding.
- Unsupported and partially inspected representations are
  distinguished from demonstrated image damage.
- Metadata, color profiles, embedded previews, animation structure,
  sidecars and auxiliary representations are inspected using
  qualified validators appropriate to their formats.
- Diagnostic interpretation preserves observed evidence and
  severity. Manufacturer identity alone must not suppress warnings.
- Inspection does not authorize automatic repair or content changes.

### Protected source access

Source admission and subsequent inspection use the existing
protected-read and source-identity contracts in `kim_process`
and `kim_annotations`.

Read-only inspection preserves source bytes, size, access time,
modification time and change time. Unsafe or changed sources
must not be treated as successfully qualified.

`kim_annotations.read_tag_response()` provides the shared
protected ExifTool response contract, including duplicate tag
groups, process diagnostics, expected source identity and
post-read verification.

When structural identification and metadata validation are both
requested, Image Health combines compatible requests into one
ExifTool invocation. Numeric format evidence is requested without
globally changing metadata-validation interpretation.

Ambiguous or unsuccessful combined responses retain the
independent inspection fallback. Cancellation is propagated
rather than converted into a successful observation.

The combined response is temporary inspection state, not
persistent cache content or retained table evidence.

### Ownership

- `kim_extensions_dialog.py`: Image Health orchestration,
  inventory presentation, selection, review and reporting.
- `kim_health_inspection.py`: protected inspection and
  operation-specific qualification.
- `kim_health_formats.py`: format recognition and
  compatible extension and structural contracts.
- `kim_health_findings.py`: diagnostic classification,
  grouping, interpretation and collection aggregation.
- `kim_health_properties.py`: technical and metadata
  property interpretation.
- `kim_health_sidecars.py`: sidecar inspection and findings.
- `kim_health_cache.py`: optional persistent qualified
  structural and decoding observations.

These modules are not independent inspection frameworks.
Compatible services remain owned by their existing shared
implementations.

### Observation reuse and scalability

Inspection uses bounded background work and incremental
result admission. Diagnostic inventories and classifications
are reused rather than reconstructed for every presentation
consumer.

Collection aggregation consumes existing diagnostic counts
and avoids export-only diagnostic message construction.
Report generation retains the full qualified evidence.

Preview rendering uses the existing shared image canvas and
thumbnail infrastructure. Inspection does not retain complete
decoded image collections for presentation.

Persistent Image Health caching is optional and disabled by
default. Reuse requires matching source identity, validator
identity and inspection selection.

Persistent observations exclude descriptive metadata and raw
ExifTool responses. Failed or unqualified observations are not
published as successful reusable inspection results.

Privately deserialized persistent observations may be reused
directly. Shared in-memory observations retain copy isolation.

Cache maintenance uses coordinated inspection and maintenance
locks. Active inspection prevents incompatible cleanup.
Maintenance is restricted to recognized cache-owned files.

Fresh inspection bypasses observation lookup while retaining
source qualification and eligible cache publication.

Shared implementation reuse must continue to be justified by
compatible semantics. Do not merge format recognition,
decoder eligibility and extension-correction inventories
merely because their entries overlap.

## Image Statistics

Image Statistics implements F07 through the existing metadata launcher.

`kim_statistics.py` owns protected statistical observations,
collection aggregation, geographic analysis, shooting sessions,
GPX statistics, storage accounting and portable reports.

`kim_statistics_dialog.py` owns native presentation, background
analysis orchestration, linked image selection and contextual
workflow navigation.

The implementation reuses:

- Selective protected metadata extraction in `kim_metadata_reader.py`.
- Metadata source preference resolution in `kim_metadata_sources.py`.
- Image Health format recognition and protected signature qualification.
- GPS validation, capture timestamp qualification and GPX parsing in
  `kim_location.py`.
- Shared asynchronous selected-image preview infrastructure.
- Shared KDE button styling and validated geometry restoration.
- Destination-local staging and atomic no-replace publication.
- Existing Metadata Browser, GPS Browser, date, conversion, resize,
  compression, GPS editing and Image Health launch contracts.

Directory-scoped sidecar indexing avoids repeated directory traversal
during collection inspection. Numeric extraction and completed-input
progress callbacks are optional shared reader capabilities.

Statistical observations retain source and sidecar identities.
Missing, ambiguous or unsupported values are not manufactured.
Component sample depth, palette resolution and total pixel depth
remain distinct. Protected DDS signature recognition does not imply
successful metadata extraction, structural validation or decoding.

Storage aggregation distinguishes image counts from successfully
measured file sizes. Numerical storage sorting uses underlying
measurements, not formatted display strings.

Date grouping supports year, month and day. Exposure distributions
support exact observations and defined numerical ranges. Grouping
never changes stored image metadata.

Offsetless camera timestamps are not represented as UTC. Sessions
based on recorded clocks are estimates and may combine different
physical cameras of the same make and model.

GPX statistics sum distances between qualified recorded fixes without
bridging segment boundaries or invalid points.

Qt proxy sorting and filtering retain authoritative source identities.
Statistical group membership stays associated with its displayed row
when storage statistics are sorted.

Image Statistics is read-only. Contextual actions enter existing
operation-specific admission, configuration, review and execution
workflows. Metadata editing is reached through Metadata Browser.
Refresh explicitly reinspects the original selection.

Image Journey Map reuses compatible statistical observations and
geographic analysis rather than maintaining an independent inspection
pipeline.

## Image Journey Map

F08 extends the shared protected collection inspection infrastructure
introduced by Image Statistics.

### Ownership and reuse

- `kim_collection_ui.py` owns shared collection qualification,
  inspection workers, inspection progress, model-backed inventories
  and cancellable preparation.
- `kim_statistics.py` owns qualified observations, metadata source
  precedence, chronological analysis, geographic qualification and
  distance calculations.
- `kim_journey.py` owns geographic collection indexing, filtering,
  chronological connections, viewport clustering, GPX preparation,
  capture matching and bounded elevation aggregation.
- `kim_journey_map.py` extends the existing GPS map canvas and tile
  infrastructure rather than maintaining a separate map provider,
  network client or tile cache.
- `kim_journey_widgets.py` owns the capture timeline and elevation
  presentation widgets.
- `kim_journey_dialog.py` coordinates the collection workspace and
  transfers existing observations to compatible applications.
- `kim_journey_publication.py` owns explicit geographic disclosure
  policies, qualified public datasets and create-only geographic
  export plans.
- `kim_journey_html.py` owns shared geographic HTML presentation,
  image links, publication adapters and geographic source validation.
- `kim_journey_export_dialog.py` provides shared geographic
  configuration and geographic export review.

### Publication boundaries

Geographic export supports KML, KMZ, GPX and GeoJSON using existing
private staging and atomic no-replace publication primitives. The
review binds a canonical output and the export checks the saved
observations again after synchronizing the stage.

Journey reports and Photo Story reuse the existing StoryDocument,
protected derivative preparation, StoryReviewDialog and verified
website publication pipeline.

Image Gallery retains its existing composition engine, animation
preservation, browser-compatible derivative selection and directory
publication. Its geographic content uses the same public dataset
and HTML presentation as Photo Story.

Public geographic values are separated from private source and
sidecar identities. Existing publication validators reject stale
geographic observations. Geographic publication is explicitly
configured, with no implicit authorization from prior inspection.

Reduced coordinate precision suppresses altitude disclosure and
does not permit an exact recorded GPX track to defeat the reduction
policy. Coordinate rounding is not an anonymity guarantee.

Recorded GPX segments remain separate. Image-location connections
are not represented as recorded travel tracks.

Offline published maps use version-pinned Natural Earth 5.1.2
public-domain 1:110m country geometry. The managed resource is
shared by all geographic website renderers. No third-party map
tiles or external JavaScript libraries are required.
The basemap provides country-level context, not street-level detail.

Website publication uses the shared batch completion handler.
Successful directory outputs resolve to the published directory;
archive and other file outputs resolve to their containing directory.
After Report, notification, sound and output-opening preferences
remain owned by the shared completion infrastructure.

### Scaling and verification

Collection inspection does not decode every image. Existing
observations are reusable when their identities remain current.

Native map rendering uses indexed point admission, viewport
clustering, cached route projection and bounded elevation geometry.
Geographic image captions use indexed lookup instead of repeated
collection scans. Review uses a model-backed inventory.

Qualification includes 10,000 geographic caption lookups, a
10,000-record geographic review inventory, large recorded tracks,
protected source identities, create-only publication, cross-page
navigation and Gallery GIF frame preservation.

Automated qualification does not substitute for native KDE and
Dolphin acceptance.

### Geographic thumbnail presentation

The native Journey Map extends InventoryThumbnailScheduler with a
bounded non-table candidate provider. Its table and map markers
share one protected thumbnail reader, worker lifecycle and
256-entry thumbnail cache.

Map preview preparation initially admits up to 24 visible clusters
and three representative images per cluster. Other visible groups
retain compact markers. Collection refresh invalidates the cache;
marker selection and inventory filtering retain decoded thumbnails.

Published maps reuse existing prepared Story and Gallery thumbnail
assets. No additional image encoding or duplicate thumbnail files
are required.

The shared offline map renderer provides SVG geography, progressive
screen-space clustering, zoom, pan, keyboard navigation and
expandable location galleries. A sorted geographic index constrains
viewport admission. At most 72 thumbnail instances are admitted to
active map markers. Static location galleries remain available
without JavaScript.

Active marker geometry is bounded. The complete static location
inventory remains proportional to collection size.

## Execution performance diagnostics

- Runtime performance diagnostics MUST use the shared
  `kim_trace` recorder. Do not introduce competing
  operation-specific profiling frameworks.
- Tracing MUST be disabled by default. The saved
  `KIM_EXECUTION_TRACE` preference is overridden by
  `KIMNG_TRACE=0` or `KIMNG_TRACE=1`. Activation is fixed
  for each Python process.
- The existing Settings reader MUST provide activation
  without importing Qt. Disabled tracing MUST avoid
  importing the recorder or installing Qt event observers.
- Shared subprocess ownership, persistent metadata requests,
  inspection tasks and qualified cache counters SHOULD
  contribute measurements through existing boundaries.
- Detailed timeline events MUST remain bounded independently
  of aggregate counts. Reports MUST NOT contain source paths,
  filenames, private metadata, command arguments or widget text.
- Distinguish inclusive operation durations, subprocess
  cumulative time and elapsed wall-clock time. Concurrent
  durations MUST NOT be presented as exclusive elapsed time.
- Stage notification intervals MAY include idle time and
  MUST be identified as observations rather than exact
  exclusive processing durations.
- GUI measurements begin at the shared Python activation
  boundary. Qt show and paint events measure application
  lifecycle delivery, not compositor presentation or
  complete Dolphin dispatch latency.
- Report generation MUST preserve processing and publication
  safety. Reports are private, local and generated on normal
  exit. Interrupted reports are not treated as completed.
- Report retention MUST operate only on recognized completed
  reports and verified file ownership and types. Incomplete
  and unrecognized content MUST remain untouched.

## Concurrent Recipe execution

- Independent qualified still-image Recipes SHOULD reuse
  the shared derivative resource admission, encoder thread
  context and bounded execution scheduler.
- Preserve the ordered operations within each individual
  reviewed Recipe. Concurrency applies between independent
  images, never between dependent steps of an image.
- Specialized or unqualified preservation paths, destination
  creation and stop-on-error workflows remain sequential
  until independently qualified.
- Shared destination descriptor ownership and publication
  MUST be synchronized. Existing identity, destination and
  collision checks remain mandatory.
- Cancellation MUST settle started execution outcomes and
  preserve accurate reporting of already published outputs.
- Selection indices identify reviewed images. Completion
  counts drive overall progress. Final results retain
  reviewed selection order, while completion notifications
  MAY arrive in completion order.
- Resource admission is conservative estimation, not an
  enforced codec memory ceiling.

## Recipe raster and encoder reuse

- Recipe execution SHOULD eliminate redundant intermediate
  raster files when equivalent encoder output has been
  independently qualified.
- The qualified direct JPEG-to-WebP pathway is restricted
  to opaque 8-bit sRGB JPEG inputs, automatic orientation,
  lossy WebP encoding and explicit metadata removal.
- Other raster transformations and unqualified source
  representations retain their existing preparation paths.
- Preserve reviewed geometry, encoding settings, ICC
  retention, metadata operations and publication safeguards.
- Opaque sample verification MAY derive the expected alpha
  plane from qualified source characteristics and reviewed
  geometry. Actual encoded output remains independently
  decoded and verified.
- Parallel execution MUST reuse shared resource admission
  and bounded scheduling. Do not introduce another
  Recipe-specific execution pool.
- Encoder configuration changes require independently
  qualified output equivalence and meaningful measured
  performance improvement.

## Shared observation and collection infrastructure

- Conversion inspection SHOULD reuse the shared bounded
  inspection scheduler. Destination allocation and approval
  remain separate from source observations.
- Resource admission MAY use independently qualified
  operation-specific CPU allowances and worker ceilings.
  Existing memory and scratch-space safeguards remain mandatory.
- Ordinary JPEG-to-WebP conversion supports up to eight
  workers, subject to resource admission. Other workflows
  retain their established concurrency limits.
- Collection applications SHOULD reuse the shared analysis
  worker startup, completion and cancellation lifecycle.
- Image caches that already maintain authoritative byte
  accounting SHOULD update that accounting incrementally
  instead of repeatedly measuring the entire cache.
- Recipe planning MAY reuse exact embedded ICC observations
  through its existing bounded, identity-validated observation
  scope. Staged and final output verification remain independent.

## Metadata compliance profiles

- Compliance auditing MUST remain read-only.
- Reuse protected MetadataReader observations and preserve
  qualified metadata representation and language provenance.
- File-size observations MUST use the reader's complete
  authoritative source identity.
- Evaluate explicit rules without merging conflicting values
  or inventing writable metadata targets.
- Failed or incomplete inspection MUST NOT establish compliance.
- Bound raw metadata inspection batches and support cancellation.
- Distinguish incomplete audits from completed audits.
- Audit results MUST NOT authorize metadata writing.

### Shared compliance diagnostic recognition

Metadata Reader owns recognition of qualified auxiliary
metadata diagnostics. Image Health, Recipes and compliance
audits apply their own operation-specific policies to those
diagnostics. Recognition MUST NOT automatically suppress
write errors, authorize metadata loss or prove privacy
compliance.

Compliance auditing reuses Metadata Compare value
serialization and existing metadata language normalization.
CSV reporting shares spreadsheet-safe value formatting.
Audit report publication remains staged and create-only.

## Unified metadata profiles

A metadata profile describes a named collection of fields
and optional values. Operations consume profiles independently.

Supported operation contracts include Check, Check absence,
Add missing, Add or replace, Remove, Keep only, and Wipe
and replace. Writing operations require independent
qualification and mandatory Review Changes.

Existing copyright and privacy profiles MUST migrate without
loss of values, selected fields, additional field inventory
or existing operation defaults.

Profile selection for inspection MUST NOT silently change
the default copyright or privacy operation.

Reuse existing metadata field catalogs, source and language
semantics, Settings persistence, validation, recovery,
Metadata Reader and Metadata Editor.

A profile field without a specific value MUST NOT implicitly
authorize clearing or replacing an existing value.

Category-wide inspection MUST establish qualified coverage
before claiming presence, absence or compliance.

Rendering-critical and structural image data remain protected
regardless of the selected metadata removal operation.

### Operation-independent metadata profiles

Metadata profiles are named collections of explicitly selected metadata
fields with optional values. The single `KIM_METADATA_PROFILES` document
stores custom collections. Built-in collections use the same field model
and are not duplicated in persistent Settings.

Profiles contain no active-profile preference, operation mode, audit
requirement, removal strategy, or action-specific default. Consumers
select a profile and determine how its fields are interpreted. Metadata
compliance compiles the selected collection into the existing read-only
audit engine. Metadata writing must use the established qualification,
review, execution, verification and derivative publication infrastructure.

Built-in collections are explicit starter selections, not guarantees
of exhaustive privacy or format-specific metadata coverage.

### Shared read-only information presentation

kim_ui owns MetricTile and the shared information_panel,
information_caption, information_value and information_summary helpers.

Metadata inspection, geographic inspection, statistics, health checks,
review and completion interfaces reuse these presentation components.
They receive existing application values and must not initiate metadata
reads, inspections, processing, publication or additional background work.

Keep domain-specific interpretation, interaction, validation and
operation authorization in the existing owning modules. Dense tables
and technical reports retain their established models and renderers.
Headless consumers import presentation dependencies only when required.

## Shared profile inspection and geographic presentation

Metadata profiles contain field selectors and optional values.
Consumers determine the operation. Image Health and Metadata
Compliance share protected, bounded profile evaluation.

Image Health profile checks are explicitly selected. Ordinary
health scans remain independent of delivery requirements.
Profile-dependent results must not enter the generic health cache.
Incomplete coverage remains distinguishable from confirmed failure.

GPS reduction uses the planner's geographic cell calculation for
both coordinate generalization and map presentation. Rendering
must not change the approved coordinates, target identities or
publication plan. Unknown or unsupported location stores remain
blocking when their safe removal cannot be established.

## Desktop portability boundaries

Shared Qt presentation uses existing PySide6 infrastructure.
Platform-specific integration belongs at explicit boundaries.

Desktop launchers, service menus, installer integration, protected
source access and operating-system capabilities require independent
qualification on each supported platform.

Prefer Qt desktop services, standard paths, settings and native
dialogs where they satisfy the operation's contract.

Do not substitute ordinary file reads for protected inspection
when a platform lacks an equivalent source-preservation guarantee.
Unsupported safety capabilities must remain explicit.

Retain operation-specific publication, identity validation,
transaction handling and cancellation contracts independently
of the platform's presentation layer.

New UI helpers require demonstrated reuse. Extend the existing
owner and remove superseded implementations when consolidating.

## GPS reduction and profile editing

Create-only GPS reduction retains the complete reviewed inventory while
excluding blocked images from execution. The original inventory digest is
validated before deriving the executable subset. Output aliases, source
identity, destination collisions and publication verification remain enforced.
Excluded images are reported separately from execution failures.

Reduction settings lead to the existing Current/Proposed GPS review.
GoPro color inspection reuses qualified opaque-MakerNotes handling, with
structural, pixel and color preservation checks retained.

Profile editing opens the central Settings dialog at Metadata / Profiles.
The separate read-only profile viewer has been removed. Consumers refresh
saved profile definitions on return without replacing pending image drafts.
Resource lookup reuses the existing development and runtime roots.

Batch profile values reuse existing Editor drafts, target permissions,
review and publication. Unqualified descriptive selectors retain their
representation policy. Qualified exact-source selectors use the shared
metadata execution contract and operation-specific writer qualification.
Fields without values do not authorize assignments or clearing.

## Exact EXIF assignments and profile transfer

- Profile import/export uses the unified profile document and shared
  create-only JSON export publisher. Imports remain pending until Settings
  is saved. Conflicting imported names require explicit renaming.
- Exact `IFD0:Artist`, `IFD0:Copyright`, `IFD0:ImageDescription`
and `IFD0:Software` assignments share the qualified exact-EXIF tag
inventory, Editor drafts, immutable execution contract, mandatory
review, protected staging and publication.
Qualification covers ASCII scalar values in JPEG images.
- Missing exact targets require explicit creation consent. Common
descriptive values remain separate from exact EXIF assignments.
- Clearing exact targets preserves required directory structures
and untargeted metadata. Automatic backend cleanup must not remove
unapproved metadata.
- Batch profile creation reuses central Settings. Responsive layouts
  rearrange existing controls without replacing drafts.

### Preview reuse and background processing

Dialogs showing derived previews should reuse completed previews across
selection changes and between settings and review within the same invocation.
Cache keys must include source identity and settings that affect the result.
Bound caches by memory and entry count, and invalidate changed sources.

Use the shared review scheduling and bounded cache infrastructure where
compatible. Keep decoding off the GUI thread. Limit concurrent work, cancel
obsolete requests, and discard stale results. Recompose cached frames when
only presentation settings change. Production output must retain its
approved settings and full resolution.

Verify reuse with real workers across dialog instances. A mocked cache
insertion alone does not establish live preview performance.

### Review and bounded PDF processing

Compatible reviews share destination invalidation and replanning through
DestinationReviewLifecycle. Operation owners retain approval, source
verification and publication.

Album and Print render PDF pages in bounded batches. Contact Sheets
render pages independently. Multipage assembly uses bounded Poppler
merges and verifies the resulting pages individually. Multipage
assembly requires pdfunite and pdfseparate.

Print layout labels follow the existing measurement preference while
retaining the same layout identifiers and page geometry.

## Shared processing and inspection contracts

Qualified Samsung GPS Reduce removes the explicitly reviewed
MCC_Data record from a version-107, 143-byte descriptive SEF
trailer, producing a verified 112-byte trailer retaining
Image_UTC_Data and Camera_Capture_Mode_Info. GPS Apply preserves
the exact qualified input trailer, including reduced derivatives.
Source access-time protection remains mandatory.

Contact Sheet execution reuses compatible geometry observations
from byte-verified staging copies. Independent output verification
remains mandatory.

Compression admission validates sources incrementally. Resize
geometry planning reuses bounded shared inspection concurrency
and synchronized memoization.

Headless video probing, protected commands and source stamps
belong to kim_video_process. Compatible video operations reuse
these services without pulling in unrelated presentation code.

Execution diagnostics measure shared lifecycle boundaries through opt-in,
bounded and privacy-conscious tracing. Distinguish application
paint, usable preview and actionable review, and distinguish
elapsed, cumulative and inclusive measurements.

### PAM representation qualification

PAM conversion uses shared protected source qualification and
output validation.

Qualified representations are grayscale and sRGB, with or without
alpha, using 8-bit or 16-bit samples. Unsupported color models,
precision and source representations fail closed.

Review records the expected tuple type, channel count and sample
precision. Execution independently requalifies the source and
rejects a changed or missing approved representation contract.

The shared PAM validator checks bounded P7 headers, unique required
fields, dimensions, tuple type, channel count, maximum sample value
and exact raster length. Inspection uses protected source access
and verifies source identity.

Native JPEG XL reference decoding reuses the same PAM validator
with independently supplied representation expectations.

Profiled grayscale-plus-alpha conversion is qualified for PNG,
LZW TIFF and lossless JPEG XL at both 8-bit and 16-bit precision.
Convert reviewed publication and Recipe execution preserve exact
decoded samples, native grayscale-plus-alpha channel representation,
sample precision and embedded grayscale ICC profile bytes.

Qualification covers twelve workflow and representation combinations
with independent output verification and original-file integrity checks.
WebP, AVIF and HEIC remain outside this qualified scope.

PAM does not preserve embedded metadata or ICC profiles. Review
discloses these limitations before publication.

## Current integrated infrastructure

- **Headless planning validation**: `src/bin/kim_plan_validation.py` owns reviewed-plan guards, validation types, and shared classification checks without importing Qt or preview modules, allowing `kim_metadata_execution.py`, `kim_date_execution.py`, and `kim_compress_core.py` to remain headless and registered in `tools/install_inventory.sh`.
- **Shared identity-bound source observations**: `src/bin/kim_image_encoding.py` caches identity-bound header observations with exact no-newline multiframe record delimiters while keeping forced `full_decode=True`, diagnostics, operand, warning-policy, and environment bypasses intact.
- **Original and derived-thumbnail cache ownership**: `src/bin/kim_image_cache.py` keys derived thumbnails by logical path, five-field source identity, and requested width/height inside a single shared byte budget, evicting derived thumbnails before decoded originals while keeping original eviction telemetry distinct.
- **Model-backed Resize Settings inventory**: Resize uses a fixed
  source-order model, with per-row header updates and a geometry
  snapshot from the planning worker. It shares bounded thumbnail
  presentation and scheduling with Compression. The model is
  presentation-only. Progress repaints coalesce within the event loop
  while row observations update immediately. Resize Review Changes still builds and approves
  the independent publication plan.
- **Model-backed Compression Settings inventory**: `src/bin/kim_action_dialog.py` and `src/bin/kim_preview.py` back the Compression Settings inventory with Qt model roles, native row hiding and sorting, preserved hidden selections, and stale worker-delivery rejection.
- **Bounded acknowledged worker delivery**: `AcknowledgedBatchWorker` in `src/bin/kim_review_ui.py` delivers ordered batches capped at 16 items with at most one outstanding batch awaiting `acknowledge_batch()` and cancellation checks during wait intervals; `ImageSourceInspector` in `src/bin/kim_create_dialog.py` owns thread cancellation, `finished`, `wait`, and destruction.
- **Execution tracing milestones and dialog lifetime**: `src/bin/kim_trace.py` and `src/bin/kim_trace_qt.py` record `gui.first_review_actionable` (via `set_review_actionable` / `QEvent.Type.EnabledChange`), `gui.first_preview_ready`, and `QMainWindow` lifetime (flushed on `aboutToQuit`). Point milestones are excluded from work-phase duration totals; `review_timing` separates elapsed time to actionable review from active preparation and dialog dwell; early startup-only failure reports remain preserved.
- **Automated acceptance qualification**: `qa/native_acceptance_harness.py` reuses `qa/acceptance.py`, `kim_process.open_inspection_fd`, and `kim_trace.completed_reports` with explicit qualification tiers (`source_desktop_contract`, `automated_backend`, `native_dolphin_manual`), `O_NOATIME` identity + hash + timestamp preservation checks, real reviewed composition cancellation/no-publication verification, deliberate failure detectors, and marker-gated cleanup.

## Integrated processing and publication refinements

### Composition processing

`kim_composition_planning.py` owns compatible headless composition
settings, validation and geometry planning. Composition dialogs reuse
these contracts without importing rendering and publication services
solely for planning.

`kim_annotations.py` supports batched annotation rendering in an
isolated helper process. Contact Sheet and Album reuse compatible
metadata observations and batch annotation requests. Qt font rendering
remains isolated from worker threads, and cancellation retains owned
process and temporary-resource cleanup.

### Source observations and inventory presentation

Compatible header observation projections reuse identity-bound
inspection results. Lossless JPEG processing avoids redundant EXIF
operations where qualified observations establish that they are
unnecessary. Independent decoding and output verification remain
mandatory.

Samsung descriptive SEF transformation plans derive preservation
classification from their actual disclosure warnings. Full-frame
re-encoding retains its explicit warning and independent validation.

### Planning and preview boundaries

Metadata execution planning reuses the shared TargetIdentity type.
Source advisories reuse the protected source-token contract, including
its hard-link eligibility check.

Preview planning remains in kim_preview.py. Qt preview widgets,
review presentation and preview worker classes live in
kim_preview_ui.py, initialized lazily through the existing preview
entry point. Both modules can be imported without loading Qt.

SVG qualification and Icon Generator planning defer Qt imports
until rendering requires them. Compatible source observation
projections reuse previously qualified stronger header observations;
weaker inspections do not populate the stronger observation cache.

### Image Health and shared inventory workers

Image Health classification and eligibility live in the headless
`kim_health_policy.py`. The inventory model and proxy in
`kim_health_model.py` cache presentation values and prepare filter
predicates outside per-cell evaluation. `kim_health_scan.py` owns scan
cancellation, protected observations and the bounded result queue.
The dialog consumes that queue and owns presentation, recheck, exports
and correction review. Inventory updates preserve eligibility, status
and source identity. Scan workers and metadata-profile checks use
the same six-field identity representation expected by Image Health
row stamps. Path-based identity functions and incompatible stat
representations must not be substituted.

Acknowledged batch delivery supports explicit cancellation and wakes
workers waiting for batch acknowledgement. Destination review
lifecycle handling invalidates failed replanning state and disconnects
closed consumers. Crop keeps Apply disabled after destination validation
fails and requires successful revalidation before restoring approval.

### Reviewed publication

Resize, Compression and Conversion execution independently bind
reviewed source-to-output targets, in addition to validating the
approved target and preservation digests. Changed filenames and
destinations require renewed review. Review presentation is not
execution authority.

Shared reviewed derivative publication performs final revalidation
after blocking staging synchronization and before atomic publication.
This qualification does not establish equivalent coverage for every
direct completed-file publication caller.

GPS Reduce rejects explicitly invalid GPS fixes. Valid zero
coordinates must not be treated as missing solely because their
numeric values are zero. DJI capture-native valid-fix qualification
remains outstanding. Qualified DJI dependent-thumbnail MPF JPEG GPS
removal permits the specific MakerNote offset advisory only with
independent relocation and staged-output verification. The approved
DJI location fields may be removed while unrelated metadata and
dependent image content remain protected.

The qualified MakerNote exception is limited to the independently
verified relocation of the applicable offset word. It does not
authorize general MakerNote warning suppression. Disposable DJI
Mimo JPEG qualification verifies removal of applicable EXIF GPS and
DJI XMP location fields while retaining unrelated DJI XMP fields
and the dependent thumbnail. Capture-native valid-fix Reduce
qualification remains separate.

### Configuration persistence

Settings parsing preserves Unicode characters that are not physical
configuration line separators. Qualified partial location preference
updates preserve unrelated stored values. Runtime schema checks and
headless locale fallback are shared through the existing settings
services.

The CLI derives reported defaults and validation from the headless
settings service and rejects unsupported or ambiguous saved schemas.
Settings, Metadata Browser and Metadata Editor use the same locked
field-level write transaction for shared metadata preferences,
including Overview. A private QSettings file contains staged edits
until publication so a failed synchronization cannot queue live
updates. General and metadata writes remain separate commit points.
Checkpoint capture coordinates compatible writers, and Settings
reports a partial save when only one store publishes. The Privacy field
catalog, filter and picker live in `kim_settings_privacy.py`. The
Settings dialog owns unsaved drafts, validation and saving.

### Acceptance qualification

The acceptance harness distinguishes automated backend, offscreen Qt,
desktop contract and native Dolphin manual qualification. Interactive
Rotate, Resize, Recommended Compress, WebP Convert and Contact Sheet
Apply and Cancel checks exercise reviewed execution and publication.
The derivative and Creation checks resolve rendered desktop arguments
against a private runtime layout, observe asynchronous inventory and
approval readiness, and verify the exact output and source snapshots.
The real Image Health scan exercises completed inventory delivery.

Album and Print publication tests drive the actual Qt dialogs and
mandatory review, retaining page geometry, image ordering and
rendered-content assertions. Resize cancellation coverage exercises
review rejection, preparation cancellation and bounded execution
cancellation. PAM regression coverage uses the qualified source
inspection and conversion command contracts.

The integrated acceptance harness covers 26 automated checks.
Native Dolphin menu construction, KIO argument expansion, compositor
presentation and native destination-picker behavior remain separate
qualification boundaries. Archived tracing evidence does not replace
current-build native milestone confirmation.

Camera regression fixtures must be obtained through protected
inspection and tested using disposable copies. Tests must not alter
original camera fixture timestamps or restore timestamps to conceal
unsafe reads.

Automated qualification does not replace native Dolphin acceptance.
Remaining interactive publication coverage and historical test
maintenance are tracked in the development backlog. Native acceptance
covers the current Resize, Compression, Conversion, Crop, Rotation,
Image Health, Settings and Icon Generator changes. The Image Health
regression suite also exercises complete real-image scanning and
model population, rather than relying solely on isolated helper tests. Recipe, PDF Pages and Extract, geographic
exports, and Statistics all revalidate their
applicable approval checks after stage and destination synchronization
at the completed-file publisher.

### Shared review and configuration consolidation

Shared adaptive review column sizing bounds compact-cell inspection
to 256 rows and retains minimum widths for standard status labels.
Compatible conversion, metadata, date and PDF reviews reuse shared
column configuration and persistence.

Grouped review diagnostics retain exact affected-item counts and
distinct reasons while bounding displayed source examples to 100
per group by default. This presentation limit does not change
inventory membership, eligibility or approved publication plans.

Resize and Compression consolidate summary aggregation into single
inventory passes. Resize refreshes authoritative eligibility counts
after destination replanning.

PDF Pages and PDF Extract reuse shared destination lifecycle
synchronization. Failed destination validation invalidates Apply;
restoration and asynchronous replanning retain their distinct
approval states.

The shared inventory thumbnail scheduler retains visible and
buffered item references plus active work rather than retaining
every encountered row. Pending work uses a deque. Rows are rebound
when they return to the viewport.

Validated scalar configuration reads reuse the existing settings
parser, schema validation and setting normalization without
normalizing unrelated setting values. Location units and online
map preferences use this path. Multi-store save coordination uses
the shared configuration controller, preserving independent publication
boundaries and partial-save recovery.

Reviewed publication enforcement continues to require independent
expected targets. Historical publication and cancellation fixtures
supply explicit expected paths rather than deriving authority from
the plan under test.

## Integrated collection analysis

Image Statistics, Image Health and Image Journey are complementary
collection-analysis tools with independent Dolphin entry points.

Statistics describes collection contents, equipment, storage and
photographic activity. Health evaluates integrity, compatibility,
metadata consistency and inspection coverage. Journey explores
geographic and chronological relationships.

The tools provide compatible selected-image navigation and reuse
shared collection infrastructure. Specialized inspection policies
and operation-specific eligibility remain independently owned.

### Shared collection infrastructure

`kim_collection_ui.py` provides shared inventory models, distribution
models, percentage-bar presentation, collection launching and progress
rate calculations.

Large cross-tool selections between Image Statistics, Image Health,
Image Journey and compatible selected-image tools use the shared
zero-Qt transport in `kim_selection.py` (`prepare_selection_arguments`,
`expand_selection_arguments`, `write_selection_file`,
`read_selection_file`, `remove_selection_file`). When direct `argv`
operands would exceed safe process argument limits, `launch_collection_application`
passes exact ordered paths through a private (`0700`/`0600`)
NUL-delimited `KIMNGSEL1` file (`--selection-file`), validated without
following symlinks and removed upon consumption or launch failure, with
stale abandoned transport cleanup. Target Python entry points expand
`--selection-file` into literal operands after `--` before applying
existing source qualification. Statistics-to-Journey launches continue to reuse the in-process
`JourneyWindow` path with existing observations.

`Observation` in `kim_statistics.py` binds source and sidecar
identities (`_source_identity`), observed adjacent XMP sidecar paths
and metadata source priority (`priority`). `Observation.is_current()`
and `partition_reusable_observations()` validate identity, added,
modified or removed XMP sidecars (indexed once per unique parent
directory), error-free status and priority compatibility off the GUI
thread using `lstat` and directory reads without opening image files.
Image Journey reuses only valid observations and re-inspects stale or
missing subsets.

Observation reuse boundaries are intentionally strict:
- Metadata-only `Observation` records from Statistics/Journey MUST NOT
  satisfy Image Health structural integrity or decoding checks.
- Persistent `HealthCache` records (`kim_health_cache.py`,
  `SCHEMA_VERSION = 2`) retain only structural/decoding observations
  bound to `source_token`, `validator_fingerprint` and check selection,
  and still require live protected `open_inspection_fd` source admission
  plus live sidecar checks when `"sidecars"` is requested.
- Health cache records are not reused for Statistics/Journey scalar
  metadata fields.

Inventory sorting uses source-model row permutations rather than
repeated Python comparison callbacks through the Qt proxy model.
Persistent indexes and image identities are remapped when rows move.
Distribution sorting preserves numeric values and exact group membership.

A 10,000-row synthetic production-model benchmark on the development
workstation measured approximately 11 ms for the Statistics inventory
and 13 ms for the Journey inventory, compared with approximately
859 ms for the previous cold proxy sort. These measurements cover
sorting, not complete collection inspection or application startup.

### Protected inspection and progressive delivery

#### Metadata Browser background inspection

Selected-image inspection retains immediate single-image admission.
Idle background overview inspection uses batches of up to eight
images through the shared bounded inspection scheduler and its
completion-order metadata delivery interface.

Navigation interrupts obsolete background work. Existing generation
checks, source and sidecar identity validation, cache budgets and
full metadata request behavior remain applicable.

Incremental nearest-first traversal visits each candidate once
during uninterrupted inspection. Selection changes, inventory
replacement, refresh and interrupted batches reset traversal
priority as necessary.

Native qualification using 167 images measured inspection wall
time decreasing from 16.138 to 2.859 seconds (5.64x faster,
82.3 percent reduction), with 167 ExifTool invocations in both runs.
First-preview milestones were 427 and 462 ms respectively.
Navigation, background inspection and All Tags received native
acceptance on December 31, 2026.

Production traversal qualification covered 100, 1,000 and 10,000
entries with first, middle and last selection positions, establishing
exact nearest-first ordering, complete coverage and linear candidate
visits. This does not constitute native 10,000-image GUI qualification.


#### Native execution qualification

Native Wayland tracing of six workflows measured first-window paint
between 287 and 395 ms after Python activation. Resize and Rotate
review-actionable milestones and Metadata Browser first-preview
milestones were successfully recorded. Metadata Browser first preview
was 427 ms; GPS first preview was 527 ms.

These measurements do not establish Dolphin pre-dispatch latency,
compositor presentation latency or native 10,000-image responsiveness.

#### DJI Osmo Action 6 GPS qualification

Available capture-native AC006/OsmoAction6 JPEG fixtures carry zero
coordinates with GPSStatus='V' and XMP-drone-dji:GpsStatus='Invalid'
and are correctly blocked.

Coarse-coordinate Reduce on the valid-nonzero derivative matched
approved coordinates within 1e-10 degrees while preserving MPF,
MakerNoteDJI and ProductName. Capture-native JPEGs containing valid
nonzero GPS fixes remain necessary for final qualification.

#### GPS protected inspection qualification

The original genuine 10,000-image report-planning qualification
measured 191.054 seconds, 52.3 images/s, first result at 0.523 seconds,
3.84 MiB cache usage against a 64 MiB budget, 98.1 MiB peak Python RSS,
0.069 seconds cancellation latency and no lingering ExifTool workers.

GPS-only inspection admits the exact structured Canon autofocus
MakerNotes advisory on successful ExifTool execution. The advisory
remains visible. Complete inspection and unrelated diagnostic
refusals remain restrictive.

Following native acceptance of this correction, protected inspection
of the same 10,000 images completed in 160.859 seconds, recovering
4,143 previously refused images, including 827 geotagged images.
Inspection errors decreased from 4,174 to 31. Source identity and
timestamps were preserved for every inspected image.

The latter measurement covers inspection and classification rather
than complete report planning and is not a direct throughput
comparison with the original qualification.

In the subsequent 10,152-image inventory classification, all
observed inspection errors were reproduced and classified with zero
source identity or timestamp changes:

- **Metadata Browser (1 error):** A genuine zero-byte empty file
  (`Error: File is empty`, ExifTool
  exit 1). Metadata Browser surfaced the remaining 36 files' `rc=0`
  ExifTool warnings as non-fatal `record.warnings`.
- **GPS Viewer (37 errors, 0 summarize errors):** 1 genuine zero-byte
  empty file, 9 structural
  IFD/MakerNotes warning files (`ExifIFD parsing aborted` [1],
  `InteropIFD pointer ...; Bad IFD1 directory` [1],
  `Bad IFD1 directory` [1, the only rejected file containing GPS
  coordinates],
  `Possibly incorrect maker notes offsets; Possibly corrupted
  MoreInfo data` [1], multi-warning Canon MakerNotes +
  `MicrosoftPhoto` URI [1], and `Adjusted MakerNotes base by N` [4]),
  and 27 non-GPS backend/auxiliary warning files with `rc=0`, empty
  `stderr`, and no GPS coordinates (`Fixed incorrect URI for
  xmlns:MicrosoftPhoto` [8 + 1 `[x2]`], `Invalid EXIF text encoding
  for UserComment` [7], `Non-standard header for APP1 XMP segment`
  [7], and `IPTCDigest is not current. XMP may be out of sync` [4]).

No KIMng inspection implementation defect was found. Both workflows
preserve their intentional contracts: Metadata Browser attaches
`rc=0` warnings to `record.warnings`, while GPS Viewer remains
fail-closed on unrecognized warnings.


Collection metadata inspection retains protected source access,
identity verification and sidecar association. Completion-order
processing permits completed observations to become available without
waiting for earlier, slower inputs.

The shared inspection scheduler supports bounded worker admission,
cancellation and operation-specific concurrency ceilings. Collection
metadata and Health inspection can use up to 16 workers where
available CPU resources permit. Other consumers retain their
established concurrency policies.

Statistics and Journey use progressive observation snapshots with
bounded partial-result delivery. Final results are delivered
independently of provisional updates.

Health uses its existing bounded result queue and GUI drain lifecycle
to update inventory and analytical presentation. Analytical refresh
intervals adapt to collection size and presentation cost.

Provisional analytical results describe the inspected subset represented
by the current snapshot. Final reconciliation replaces provisional
results with completed inspection results. Cancellation must not
misrepresent partial inspection as complete coverage.

### Health analytical workspace

Health provides an ordered Overview and selectable distributions for:

- Camera manufacturer and camera model.
- Image format.
- Directory, when inspected images span multiple parent directories.
- Recurring semantic findings.
- Inspection coverage.
- Processing performance.

Distribution membership identifies the affected images. Counts describe
affected images rather than repeated diagnostic messages. Categories
can overlap, and limited individual checks are distinct from the
overall Not fully checked classification.

Processing-time distributions distinguish summed worker processing
time from elapsed wall-clock time.

Recorded software metadata remains available to reporting and
analytical infrastructure, but is not exposed as a dedicated
navigation category.

Health analytics reuse existing inspection results. Changing analytical
views does not require reopening source images or invoking additional
metadata inspection.

### Reporting and correction boundaries

`kim_health_findings.py` owns semantic finding aggregation, collection
summaries and report serialization. The Health dialog retains report
destination selection, exclusive file creation and error presentation.

`kim_health_correction.py` owns extension-correction planning and review
orchestration. Corrections retain source identity checks, destination
reservations, exact reviewed targets and mandatory approval.

Analytical filtering does not authorize correction or publication.

### Configuration ownership

`kim_settings_checkpoints.py` owns checkpoint storage, validation,
coordinated capture and multi-store save orchestration. Independent
publication boundaries permit recovery after partial save failures.

Execution tracing participates in selective Diagnostics checkpoints
and Reset All. Environment overrides retain precedence. Trace reports
and captured diagnostic data are not configuration checkpoint contents.

`kim_settings_pages.py` owns construction of the informational Settings
pages. The Settings dialog retains draft management, widget
reconciliation and user-facing error presentation.

### Remaining integration boundaries

Cross-tool observation reuse requires verified source identity,
compatible inspection coverage and compatible observation semantics.
Missing or incompatible observations require additional inspection.
Metadata inspection alone does not establish structural integrity or
successful decoding.

Lightweight collection analysis must not automatically trigger full
integrity validation.

General cross-tool observation reuse and large-selection transport
remain separate qualification work. Collection tools should support
10,000 or more images where operation constraints permit.

The development backlog records outstanding implementation and
qualification work, not completed assignments.

## Shared review, inspection and preview contracts

### Recipe-backed Web Export

Web Export uses the existing recipe planner, reviewed recipe approval
and execution infrastructure. Presets supply initial settings and never
authorize publication directly.

The Settings stage retains the recipe summary, recipe editing,
destination selection, image inventory and Original/Planned comparison.
The final Review Changes stage uses the shared image review interface
rather than the metadata-only frozen confirmation dialog.

The transition reuses available source identities, inspection
observations, original-image caches and bounded planned-preview cache
entries. Review construction and approval validation remain mandatory.
A changed recipe, source identity or preview-size tier may require
additional work.

Recipe-backed planned previews execute the approved recipe pipeline in
private temporary storage. Preview execution does not publish outputs
or modify original images. Encoded format, dimensions and size are
verified before the planned preview is presented.

Preview scheduling permits at most one active worker per preview
controller, uses generation-based stale-result rejection and retains
a bounded four-entry cache. Original thumbnails may be displayed while
planned encoding continues. Destination-only changes can reuse
compatible preview results; output-affecting recipe changes cannot.

Preview artifacts are not publication authorization. Final execution
uses the approved recipe, source identities and exact reviewed output
targets through the existing recipe execution and publication path.

### Specialized destination revalidation

Specialized review callers must not treat an unchanged destination
string as proof that a previous approval remains valid. Destination
re-submission and recovery must preserve source qualification,
collision checks and reviewed target binding.

Video Frames, Video Conversion, Crop, Set Dates and Story publication
use their existing planning and review infrastructure for destination
revalidation. Cancellation and destination changes must not silently
restore an invalid Apply state.

Automated REVIEW-01 publication safety qualification
(`tests/test_specialized_review_safety.py`, alongside the existing
video and story regression suites) covers Video Frames, Video
Conversion and Story publication (folder and ZIP) for:

- Source modification and source replacement (inode change) after
  review, caught by `verify_entry` / `check_source` (video) and
  `validate_prepared` / per-image identity checks (Story).
- Destination disappearance and non-writable permission failures,
  caught fail-closed before creating staging or target entries.
- Late output collisions introduced after review, refused without
  overwriting or silently renaming via `publish_completed_file` and
  `rename_no_replace`.
- Cancellation before and during execution, failure after partial
  staging, and private staging cleanup (`private_stage_workspace` and
  `_cleanup_publication_stage`).
- `Back`, `Cancel`, and `Apply` contracts in `frame_review`,
  `video_review`, and `StoryReviewDialog`.

Native visual/interactive Video Conversion acceptance remains tracked
separately in the backlog.

### GPS report capacity and observation ownership

Read-only GPS reporting has a separate admission ceiling of 25,000
entries. Executable GPS editing retains its existing 1,000-entry limit.

Progressive GPS presentation uses indexed source lookup rather than
repeated linear scans. Progress reporting is throttled while preserving
initial and final states. Retained metadata observations contribute
to the aggregate 64 MiB metadata budget across inspection batches.

Synthetic 10,000-entry qualification is complete. Genuine large
Dolphin selections, queued presentation work, memory behavior and
native Wayland responsiveness remain separate qualification obligations.

### Image Health decoder diagnostics

Decoder warnings are classified using complete diagnostic output
before display sanitization or truncation.

The specifically qualified sequential-JPEG SOS warning may be reported
as a diagnostic warning when the expected decode evidence is present.
Unknown, mixed, fatal, incomplete or resource-related diagnostics
must not be silently downgraded to successful decoding.

Protected source inspection and existing integrity checks remain
mandatory. Warning classification does not authorize rewriting or
repairing original images.

### Video frame timestamp planning

Single-frame extraction maintains an independent timestamp for each
video. Timestamp controls are bounded by the selected video's known
duration, with millisecond precision and an exclusive duration boundary.

Batch timestamp assignment validates the entire selection before
changing any per-video value. A timestamp valid for one video is not
necessarily valid for every selected video.

The timestamp range is a planning constraint, not proof that a
decodable frame exists at every permitted instant. Extraction and
publication remain subject to backend validation and the approved plan.

### Compressed SVG source qualification

Icon Generator accepts SVGZ through the shared SVG qualification
boundary. Compressed and decompressed inputs are bounded to 32 MiB.
Malformed, truncated, concatenated and trailing gzip data are refused.
Decompressed artwork remains subject to existing XML security checks
and isolated rendering. Source identity and reviewed publication
requirements remain unchanged.

Native SVGZ acceptance: December 31, 2026.

### Shared full-stat inspection identity

Read-only ten-field source identity snapshots `(st_dev, st_ino,
st_mode, st_nlink, st_uid, st_gid, st_size, st_atime_ns, st_mtime_ns,
st_ctime_ns)` are owned by `kim_process.full_stat_identity`.
`kim_metadata_reader` (`_source_identity` alias) and `kim_xcf_source`
(`identity` alias) reuse this shared helper directly rather than
maintaining duplicate implementations. Reviewed plan serialization
retains `kim_process.stat_identity` (eight-field list).

### Dolphin/KIO pre-dispatch and Wayland startup boundary (KDE-001)

Native measurements on KDE Plasma `6.7.5`, Dolphin `26.08.1`,
`kbuildsycoca6 6.29.0`, Wayland (`wayland-0`), Python `3.14.8`,
and PySide6 `6.11.2` (`ARG_MAX = 2,097,152` bytes):

- Installed KIMng service menus (`~/.local/share/kio/servicemenus/`):
  12 `.desktop` files, 97 `Exec=` actions, 24,538 bytes total
  (`0.287 ms` disk parse). All 12 invoke `python3` directly,
  bypassing `kim_all` Bash dispatch.
- Direct `python3` spawn to Python entry (`Exec=` path):
  `16.069 ms` (1 file), `17.110 ms` (100), `18.905 ms` (1,000),
  `42.992 ms` (10,000 files; 640,000 bytes, `30.52%` of `ARG_MAX`).
- Thin Bash dispatcher (`kim_all` CLI path):
  `0.014–0.018 ms` internal Bash dispatch time; total spawn to
  Python entry `18.056 ms` (1 file) to `67.263 ms` (10,000 files;
  ~24.3 ms extra kernel `execve` `argv` copy cost).
- Client-side native Wayland Qt probe: `PySide6` import `84.274 ms`,
  `QApplication` init `60.390 ms`, `w.show()` to `QEvent::Show`
  `1.916 ms`, and to `QEvent::Paint` `4.058 ms`. These Qt events
  measure client delivery only, not KWin compositor frame presentation.

The measured KIMng-owned launch components showed no significant
dispatch bottleneck. These independent probes did not directly
measure Dolphin context-menu construction, KIO argument expansion,
or compositor presentation. They do not establish the cause of any
remaining pre-dispatch latency. No KIMng dispatch modification was
justified by the measurements.

### Large-inventory viewport scheduling and qualification

Metadata Browser schedules thumbnail decoding for visible inventory rows
rather than sweeping the complete inventory. Two bounded thumbnail workers
serve the viewport, with selected and comparison previews retaining priority.
Unrelated background metadata results do not refresh the active presentation.
Supplied inspection stamps avoid redundant default stamp calculations.

Native qualification on 2026-12-31 processed the same 10,152-image inventory
through all four production application entry points:

| Workflow | Duration (s) | Images/s | Reported peak RSS (MiB) | Final RSS (MiB) |
| --- | ---: | ---: | ---: | ---: |
| Metadata Browser | 538.099 | 18.87 | 244.0 | 220.8 |
| GPS Viewer | 137.741 | 73.70 | 342.6 | 342.5 |
| Image Statistics | 102.347 | 99.19 | 263.0 | 265.0 |
| Image Journey | 100.502 | 101.01 | 279.1 | 281.2 |

All four workflows completed their inventories and exited successfully.
Metadata Browser reported one inspection error and GPS Viewer reported 37.
The qualification harness did not count individual Statistics or Journey
inspection errors.

The comparable 60-second Browser benchmark improved throughput from
10.95 to 19.07 images/s, reduced reported peak application RSS from
1,044 to 228 MiB, and reduced P95 GUI timer delay from 19.33 to 5.20 ms.
Native observation confirmed that inventory flickering was resolved.
Seventeen focused Browser regression tests passed.

Trace application identifiers distinguish metadata Browser, Compare,
Editor, Statistics and Journey launcher modes using an allowlisted mapping.
Twenty-seven trace regression tests and seven subtests passed.

These measurements cover application memory and Qt event-loop
responsiveness, not aggregate subprocess memory or compositor presentation.

### Metadata removal verification and inspection reuse

Metadata removal verification explicitly requests flattened ExifTool
fields. Structured extraction can suppress individually requested
members of IPTC Extension location records, producing a false-negative
removal result. The shared embedded metadata reader therefore retains
structured extraction by default and supports explicit flattened
extraction for removal verification. Flattened requests do not use the
structured persistent-reader path. Protected stdin inspection, source
identity checks, duplicate-field handling and diagnostic rejection
remain in force.

Recipe parallel inspection workers reuse compatible admission header
observations through their private inspection caches. Existing identity
validation and detached cache results remain authoritative. This avoids
repeating compatible header inspection without sharing mutable worker
cache state or copying the entire inventory into each worker.

Execution tracing maintains interval-union accounting independently of
the bounded detailed event list. Reports disclose interval-accounting
capacity exhaustion and incomplete timing calculations rather than
presenting truncated interval totals as complete measurements.

### Structured metadata removal and verification

Selective metadata removal must preserve unrelated metadata,
including descriptive location information, structured XMP values,
independent ratings, duplicate observations and group provenance.

GPS removal planning uses flattened ExifTool observations for
explicit coordinate fields. Structured inspection remains the
default for general metadata reading. Ambiguous repeated fields
that cannot be represented safely by the removal planner are
rejected rather than silently collapsed.

Metadata scope verification projects authorized coordinate
removals from structured IPTC XMP location and rating records.
Empty structures may disappear when their final authorized
coordinate is removed. Unrelated structured values must remain
unchanged. Removal of the final XMP packet may also remove its
associated toolkit marker.

A narrowly qualified rating identity normalization accounts for
ExifTool copy-number changes following removal of a structured
rating region. It requires a single independent rating observation
before and after removal, with an unchanged value. This is not a
general relaxation of duplicate-tag or group identity verification.

The metadata-action regression suite exercises the current Python
review and execution paths, including interactive date adjustment,
no-op rejection, original publication failure, failure after
private-stage preparation and rejection of incorrect staged
timestamps. Test-only completion presenters prevent modal
completion dialogs from obstructing unattended regression runs.

Qualification: 32 metadata-action tests and 3 subtests passed.
The related structured metadata and selective-removal qualification
passed 61 tests and 30 subtests. Native Dolphin acceptance of AI
metadata removal, GPS removal and interactive date adjustment was
completed on December 31, 2026.

Remaining legacy interactive-driver maintenance and broader
regression qualification are tracked separately in the backlog.

## Regression infrastructure and acceptance qualification

December 31, 2026: Assignments 71-78 consolidated regression
maintenance and qualification of existing workflows.

### Interactive regression drivers

The shared test infrastructure uses owned Qt timers, bounded readiness
polling, explicit diagnostics and timer teardown. Compression and Resize
review drivers use the shared interactive test infrastructure.
Isolated workspaces include the installed built-in Recipe definitions.

Affix, Rename and derived-output policy regression expectations follow
the current Python execution paths. Test adapters recognize the
read-only inspection and staged verification operations used by these
workflows.

Assignment qualification reported 76 Affix cases, 61 Rename cases,
two derived-policy cases, seven policy-refusal cases, 11 Date Sync
cases and 32 Metadata Actions cases passing. The final three Affix
cases were rerun separately after their adapter correction.

### Fault injection and publication safety

Metadata fault injection targets the actual Python execution boundaries
rather than obsolete ExifTool output arguments or D-Bus progress hooks.
Six metadata fault tests verify explicit injection evidence, source
preservation, publication safety and stage cleanup.

Interactive date adjustment tests inspect the visible before and after
values for DateTimeOriginal, CreateDate and ModifyDate before approval,
then verify derivative creation and source preservation.

Video Conversion regression coverage includes late destination
collisions and cancellation after staging. The strengthened tests
verify canonical source stat identity, the intended failure boundary,
destination preservation and owned-stage cleanup.

### Shared UI accessibility and geometry

Shared review tables provide default accessible names while preserving
specialized caller names. Destination controls and native review
buttons provide accessible descriptions. Metadata Editor pin controls
and Recipe condition removal expose accessible names.

Ordinary native behavior of the affected controls was accepted.
Native keyboard focus traversal and assistive-technology qualification
are not established by Qt property assertions alone.

Metadata Review responsive-layout tests use the widget minimum-height
contract while retaining growth and splitter assertions. Completion
layout tests settle geometry before measurement. Offscreen qualification
passed; outstanding native geometry qualification remains in the backlog.

### Geographic publication

Journey publication was qualified in actual Chrome offline mode.
Embedded basemap rendering, geographic markers, relative thumbnail
loading, desktop and mobile layouts, privacy redaction and local
resource loading were verified without external network requests,
failed resource requests or JavaScript exceptions.

The existing geographic publication and map browser suites passed
22 tests. No production changes were required.
