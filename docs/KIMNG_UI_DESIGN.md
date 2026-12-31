# KIMng UI design

Version 1.4 | December 14, 2026

This is the sole authoritative KIMng user-interface and interaction
design standard.

Companion document: [KIMng Architecture](KIMNG_ARCHITECTURE.md).

MUST denotes a mandatory requirement. SHOULD denotes the default,
with justified exceptions. MAY denotes permitted behavior.

Requirements apply to compatible workflows. Existing specialized,
explicitly accepted behavior remains protected until deliberately
changed. A design requirement does not by itself authorize unrelated
implementation work.

The accepted Convert PDF pages to images workflow remains a reference
for compact settings, review, destination, progress and navigation.
It is not a requirement that every dialog use identical controls.

## UI01: Native KDE foundation

- UI01-001 MUST use KDE Plasma 6, Dolphin, Qt 6 and native PySide6
  widgets, with Breeze as the reference visual foundation.
- UI01-002 MUST honor the active system theme, palette, fonts,
  style metrics, scaling and accessibility.
- UI01-003 MUST prefer existing shared semantic icon mappings and
  QIcon.fromTheme. No competing icon library, custom action icon
  assets or independently styled application theme.
- UI01-004 MUST use text as well as color to communicate status.
- UI01-005 MAY use approved KIMng branding artwork.
- UI01-006 SHOULD use native file and directory dialogs, except
  where specialized image selection provides necessary functionality.

- UI01-007 MUST use native style and palette roles for
  normal, selected, focused, inactive and disabled states.
  Do not force an application-wide light or dark palette.
- UI01-008 MUST avoid custom item painting where native
  Qt delegates provide the required behavior.
- UI01-009 MUST derive text-dependent dimensions from
  effective font metrics, style metrics, content and
  available geometry rather than fixed pixel assumptions.
- UI01-010 MUST retain readable contrast across supported
  light and dark palettes, including alternate row colors
  and active or inactive selection.

## UI02: Titles, language and menus

- UI02-001 MUST use US English, sentence case, descriptive action
  names and no em dashes. Prefer image over photo where practical.
- UI02-002 MUST identify KIMng and the action in workflow titles.
  Use consistent separators and distinguish Settings, Review Changes,
  Progress and ordinary completion or inspection windows.
- UI02-003 MUST use User Guide for the application manual.
- UI02-004 MUST preserve approved menu labels, including:
  - Resize with custom settings…
  - Rotate by custom angle…
  - Compress using recommended settings
  - Compress using maximum compression
  - Compress with custom settings…
  - View GPS metadata
  - Edit GPS metadata
- UI02-005 SHOULD use ellipses for commands that request further
  input, without reopening settled menu wording unnecessarily.
- UI02-006 MUST preserve approved menu groupings. Conversion
  precedes compression. Respect KF6 nested-submenu limitations.
  PDF conversion and image extraction belong in Convert/Compress.
- UI02-007 MUST preserve correct service-menu MIME registration,
  mixed-selection handling and installed action mappings.

- UI02-008 MUST avoid redundant labels, duplicated
  explanations and unnecessary implementation terminology.
  Display information once in the most useful location.
- UI02-009 MUST NOT describe an ordinary custom destination
  as a shared folder merely because several outputs use it.
  The visible directory path identifies the destination.

## UI03: Layout and geometry

- UI03-001 MUST use native layouts, size policies and sensible
  spacing, rather than fixed widget positioning.
- UI03-002 SHOULD place source selection on the leading side,
  settings centrally and previews adjacent to the settings
  they describe, where useful.
- UI03-003 MUST keep navigation at the bottom and visible.
  Scroll the content rather than clipping primary buttons.
- UI03-004 MUST persist applicable window sizes and splitter
  states. Leave positioning to KDE and clamp saved dimensions
  to the current available screen geometry.
- UI03-005 SHOULD keep small batches compact while allowing
  larger reviews to expand and resize.
- UI03-006 SHOULD avoid excessive empty areas, unnecessary
  pages, nested dialogs and horizontal scrolling.
- UI03-007 MUST support readable filenames, useful column widths
  and user resizing of applicable table columns. Persist column
  widths when this materially improves the workflow.
- UI03-008 SHOULD prefer standard presets plus a Custom choice
  for numerical settings with established presets.

- UI03-009 MUST adapt table and tree column widths to
  available viewport space, content and active font metrics.
- UI03-010 MUST validate persisted column widths against
  the current viewport and display environment. Restoring
  widths must not conceal essential review information.
- UI03-011 MUST calculate row heights using actual effective
  fonts, available text width, wrapping and decoration size.
  Text must not overlap or be clipped by adjacent rows.
- UI03-012 MUST recalculate applicable layout measurements
  after font, style, scaling or viewport changes.
- UI03-013 MUST preserve user resizing where applicable.
  Prefer adaptive proportions and meaningful minimums over
  unconditional fixed-width restoration.
- UI03-014 MUST keep essential status and approval
  information visible at ordinary supported window sizes.
  Horizontal scrolling is not an acceptable default
  substitute for responsive layout.
- UI03-015 MUST keep primary controls and selected-entry
  diagnostics readable at larger system font sizes.

The accepted PDF resolution choices are 72, 96, 150, 200, 300
and 600 DPI, plus Custom.

## UI04: Buttons, roles and icons

- UI04-001 MUST place Back at the far left with a theme left-arrow
  icon. Show it only when a preceding workflow stage exists.
- UI04-002 MUST use Review or Review Changes to advance to
  review, and Apply or Apply Changes to authorize execution.
  Use the approved green check convention.
- UI04-003 MUST use Cancel with the approved red X convention.
  Cancel is not Back, Delete or Discard.
- UI04-004 MUST use appropriate QDialogButtonBox semantic roles
  and native KDE ordering. Connect actual workflow callbacks.
  AcceptRole and ApplyRole are not interchangeable.
- UI04-005 MUST disable unavailable actions, prevent duplicate
  execution and provide a discoverable reason for disabled actions.
- UI04-006 SHOULD use recognizable icons with text. Icon-only
  controls require meaningful accessible names and tooltips.
- UI04-007 MUST verify actual Breeze icon appearance in the
  designated native KDE acceptance environment.
  Do not install additional icon packages without approval.

Standard navigation:

    [Back]                        [Review / Apply] [Cancel]

Candidate theme mappings include go-previous, dialog-ok-apply,
dialog-cancel, document-open-folder, search, configure, list-add,
list-remove and edit-delete. These are semantic candidates,
not proof that every mapping is qualified in the active desktop.

Use kim_dialog_buttons.py for established icon presentation.
Use the applicable shared review/layout components for navigation.

## UI05: Selection and source identification

- UI05-001 MUST retain the actual selection and distinguish
  applicable, unsupported, skipped and blocked sources.
  Never silently omit files.
- UI05-002 SHOULD reuse existing selection and protected
  thumbnail infrastructure.
- UI05-003 MUST show readable filenames, provide full paths
  where necessary and distinguish duplicate basenames.
- UI05-004 MUST preserve selection on Back and invalidate
  plans when the selection changes.
- UI05-005 MUST enforce genuine cardinality constraints:
  Icons uses one image; Metadata Compare uses two images.
- UI05-006 MUST support large selections without treating
  ordinary batch sizes as exceptional conditions.

The implemented Resize inventory distinguishes Ready, Skipped
and Blocked sources. Metadata Compare retains its ordered source
inventory and usable responsive previews. PDF Album shows
inspection readiness and per-source blocking reasons before
composition review. Remaining mixed-state native qualification
is tracked separately.

## UI06: Settings and presets

- UI06-001 MUST route presets through their common workflow.
  Presets prefill settings and never bypass derivative review.
- UI06-002 SHOULD reuse applicable dimension, aspect ratio,
  resampling, quality, alignment, background, naming and
  metadata-policy controls.
- UI06-003 MUST show units, supported ranges and applicable
  operation-specific limitations.
- UI06-004 MUST preserve accepted format-specific settings,
  including Lanczos, bicubic and nearest resampling where
  supported. Do not equate unlike encoder quality scales.
- UI06-005 MUST validate settings and explain invalid fields
  inline where practical.

Direct Recipe Runner launches inherit the preferred destination
from Settings while preserving explicit review and cancellation.
The NA13 direct-launch cancellation correction is implemented;
native confirmation remains outstanding.

Ordinary settings layout:

1. Selected inputs and relevant source information.
2. Operation-specific controls.
3. Optional advanced controls.
4. Applicable preview.
5. Destination controls, where required.
6. Bottom navigation.

## UI07: Preview and initial responsiveness

- UI07-001 MUST keep preview geometry stable during loading,
  rerendering and error states.
- UI07-002 MUST reject stale results and cancel superseded
  work where feasible.
- UI07-003 MUST distinguish Original and Planned previews.
  Preserve specialized actual-size previews where accepted.
- UI07-004 MUST use protected reads and identity-aware caches.
  Do not rerender for filename or destination changes alone.
- UI07-005 MUST communicate loading and failure clearly.
  Never present stale previews as current.
- UI07-006 MUST preserve aspect ratio, transparency and
  specialized SVG, PSD, animation, PDF and video constraints.
- UI07-007 MUST display the first usable window before costly
  source inspection. Target one second where practical on
  a local filesystem.
- UI07-008 MUST keep expensive inspection, decoding and
  rendering off the GUI thread.
- UI07-009 MUST prioritize selected and visible images when
  scheduling thumbnail work.
- UI07-010 MUST keep thumbnail caches bounded and avoid
  loading every full-resolution image into memory.
- UI07-011 MUST keep navigation and cancellation responsive
  during inspection, preview generation and large table loading.

- UI07-012 MUST preserve stable window geometry, splitter
  allocations, input text, cursor position and scroll
  position during asynchronous updates where applicable.
- UI07-013 MUST update existing rows and controls rather
  than reconstructing otherwise valid presentation state.
- UI07-014 MUST avoid avoidable table width oscillation,
  focus changes, selection jumps and layout movement when
  background inspection completes.
- UI07-015 MUST not replace user-entered logical paths
  with canonical paths as an inspection side effect.

A representative preview is not proof of successful final encoding.
The architecture standard governs rendering and validation fidelity.

GPS workflows use the protected asynchronous image preview path,
including supported HEIC inputs. Metadata Compare keeps selected
previews responsive to inventory changes. PDF Pages and PDF Extract
render a selected output preview without publishing it. These
previews do not certify final output preservation or arbitrary
JPEG auxiliary-content handling. Qualified HDR-aware Resize
support exists; further preservation and fallback qualification
is governed by A04A.

## UI08: Destination

- UI08-001 MUST default independent derivatives to
  Beside each source, including mixed source directories.
- UI08-002 MUST place applicable destination controls near
  the bottom, above navigation, with deliberate spacing.
- UI08-003 MUST use an editable destination path field where
  applicable. A blank field means Beside each source.
- UI08-004 MUST provide Change Destination… using the native
  directory chooser, and display the exact selected directory.
- UI08-005 MUST update the reviewed plan when the destination
  changes. Old approval becomes invalid.
- UI08-006 MUST preserve specialized bundle semantics,
  including exact folder or archive name and relative inventory.

- UI08-007 MUST accept valid user-selected directory aliases,
  subject to the filesystem safety contract in A04B.
- UI08-008 MUST preserve the logical directory path typed,
  pasted or selected by the user. Do not replace it with
  its canonical filesystem resolution.
- UI08-009 MUST retain the approved logical destination in
  review tables, selected-entry details and completion reports.
  Canonical paths may appear in optional technical diagnostics
  when materially useful.
- UI08-010 MUST use the concise label
  Destination: Beside each source for the default mode,
  and Destination: for an explicitly selected directory.
  The editable field supplies the actual directory.
- UI08-011 MUST avoid resetting destination input text,
  cursor position, selection or focus when validation
  confirms the current value without a material change.
- UI08-012 MUST reserve sufficient layout space for
  applicable reset and destination selection controls
  without unnecessary movement during inspection.
- UI08-013 MUST place Beside each source immediately beside
  Change Destination. Keep it visible but disabled when files
  are already being created beside each source. Hide it only
  in workflows where this destination mode is unavailable.
  The reset action restores the blank destination field
  and invalidates the previous approved plan.

Ordinary default presentation:

    Destination: Beside each source
    [blank editable path field]    [Change Destination…] [Beside each source (disabled)]

Ordinary explicit destination presentation:

    Destination:
    [/home/user/images]             [Change Destination…] [Beside each source]

The displayed path may be a valid symbolic directory alias.
Its physical identity is verified internally. PDF Pages and PDF
Extract now retain that logical spelling in review while binding
a canonical publication target and directory identity. The NA14
presentation correction is implemented; native confirmation is
still outstanding.

Do not replace an established editable field with an
unnecessarily restrictive label.

Composed publications produce one document, animation,
video, folder or other combined output. Their destination
controls therefore use an explicit output directory rather
than the independent-derivative Beside each source reset.

The composition review reuses compatible DestinationControls
with a read-only selected directory field and native directory
chooser. Changing that directory requires a newly validated
composition plan.

Icon Generator uses the shared read-only destination controls
and native directory chooser, including Beside each source.
Configuration does not repeat the destination in a separate
output-path display. Review Changes additionally identifies the
exact planned folder or ZIP archive in a read-only field.

Icon Generator presents the logical alias in Review and keeps the
approved canonical destination for publication. Completion uses the
alias while it still resolves to the published output and otherwise
shows the canonical output. Native logical-alias picker qualification
was accepted on December 31, 2026.

## UI09: Names and collision presentation

- UI09-001 MUST display exact planned names, extensions and
  output directories.
- UI09-002 MUST distinguish existing-file and intra-batch
  conflicts and show affected items and reasons.
- UI09-003 SHOULD automatically allocate a deterministic
  available numbered filename during planning for independent
  create-only derivatives where the operation supports it.
  Display the exact resulting filename before approval.
  A collision arising after approval MUST block publication
  or require renewed approval; never silently rename.
- UI09-004 MUST NOT silently rename or redirect a target
  after approval.
- UI09-005 MUST protect originals and require established
  explicit authorization for applicable overwrite workflows.
- UI09-006 MUST provide two Settings output-policy radio choices:
  Create new files and Overwrite originals.
  Lock output policy MUST be an independent checkbox.
  Compatible workflows initialize from the saved default and
  permit overrides only while unlocked. A locked policy does
  not bypass Review Changes or overwrite confirmation.
  Create-only workflows remain create-only.

## UI10: Review Changes

- UI10-001 MUST present mandatory Review Changes for all
  derivative-producing workflows, including presets and Recipes.
- UI10-002 MUST show the source, proposed operation, exact
  output, destination, applicable original/planned preview,
  warnings and skipped or blocked entries.
- UI10-003 MUST use Original / Planned for equivalent image
  columns and Current / Proposed for renaming or relevant
  metadata changes. Preserve specialized PDF terminology:
  Input, Pages, Output, Destination, Action, Status.
- UI10-004 MUST retain specialized review models where
  operation semantics differ, including bundle inventories,
  PDF pages and metadata proposals.
- UI10-005 MUST enable Apply only after authoritative planning
  and required validation are complete. Optional visual previews
  must not prevent otherwise qualified execution.
- UI10-006 MUST bind execution to the exact approved plan.
  Material input changes invalidate approval.
- UI10-007 MUST display the exact folder or ZIP name and
  output inventory for Icons and applicable bundle publishers.
- UI10-008 MUST show concise counts of selected sources,
  Ready and Partial outputs, skipped items and blocked items.
  Distinguish preservation warnings from excluded entries.
  Distinguish source counts from output counts.
- UI10-009 MUST show readable selected-entry details and
  applicable diagnostic reasons. Use real line breaks.
  Avoid generic boilerplate and fabricated estimates.
- UI10-010 MUST enable sorting of compatible data-oriented
  columns, including source, planned output, destination,
  action and status. Use numeric sorting for numeric values.
- UI10-011 MUST associate selected details, previews,
  diagnostics and background results with stable entry
  identities, not mutable display row positions.
- UI10-012 MUST provide status filtering for large review
  inventories, including Ready, Partial, Skipped and Blocked
  where those states are applicable.
- UI10-013 MUST ensure sorting and filtering change only
  presentation, never execution order, selection authorization
  or approved source-to-output mappings.
- UI10-014 MUST permit approval of both Ready and Partial
  entries in independent derivative-producing batches.
  Apply the architecture A04A preservation policy without
  weakening operation-specific safety requirements.
- UI10-015 MUST disclose the exact number and identity of
  excluded blocked and skipped items, including reasons.
  Apply must remain disabled if no actionable entries remain.
- UI10-016 MUST NOT permit partial approval to bypass
  interdependent, transactional or composed-operation
  guarantees. These require specialized assessment.

Sequence editors are not ordinary sortable inventories.
Recipe steps, slideshow sequences, album pages and collage
arrangements retain deliberate user-defined ordering.

Blocked items must remain inspectable after filtering.
Sorting must never cause the wrong preview or warning
to be displayed for a selected image.

- UI10-017 MUST keep the standard Apply Changes button label.
  Actionable counts belong in the review summary.
- UI10-018 MUST omit irrelevant zero-count warning, skipped
  and blocked categories from review summaries.
- UI10-019 MUST disclose independent batch exclusions concisely.
  When exclusions exist, explain that Ready and Partial images
  will be processed and Blocked images will not.
  Retain individual reasons and status filtering.

- UI10-020 MUST keep the status of every reviewed entry
  immediately discoverable without horizontal scrolling
  at ordinary supported window sizes.
- UI10-021 MUST show an actionable reason for a selected
  blocked entry in visible, readable diagnostic details.
  A tooltip alone is insufficient.
- UI10-022 MUST distinguish an output that will not be
  produced from an unknown or still-inspecting output.
  Do not silently imply a planned destination for a
  blocked entry.
- UI10-023 MUST keep long filenames, paths and diagnostics
  available in full through selectable details or appropriate
  expansion. Do not force permanent oversized columns.
- UI10-024 MUST preserve approved logical paths throughout
  the review while verifying physical identities internally.
- UI10-025 MUST preserve selected-entry identity, focus,
  scroll position and meaningful column proportions during
  progressive inspection where practicable.


### Resize and Compress visual consistency

- Resize and Compress settings present protected image
  thumbnails alongside their operation-specific properties.
- Resize Review Changes presents Original and Planned
  dimensions, exact output names, status, and side-by-side
  image previews for the selected row.
- Resize previews are bounded visual approximations.
  The reviewed dimensions remain authoritative, and final
  processing uses the selected ImageMagick resampling method.
- Compatible visual comparisons reuse the established image
  canvas and protected thumbnail infrastructure.
- Superseded preview requests must not replace the current
  selected-image preview. Owned workers must finish before
  their containing dialogs are destroyed.
- Preview decoding limitations must produce readable
  unavailable messages rather than indefinite loading states.
- Ordinary cancellation must not generate a preview-failure
  dialog.
- Existing Ready, Skipped and Blocked accounting, destination
  controls and mandatory approval behavior remain intact.

Destination submission must not restore approval merely
because the selected directory is unchanged. Explicit
revalidation must detect changed sources and newly occupied
reviewed output paths.

Back returns retained configuration and draft information,
not publication authority. Compression distinguishes its
returned draft plan from its explicitly approved execution
plan.

Composed publications preserve the complete ordered input
inventory and exact approved combined output. A destination
change or other material plan change requires fresh approval.

## UI10A: Preservation classifications

These classifications apply to each planned derivative independently.
They are not execution outcomes or file-type classifications.

Architecture A04A governs preservation policy across all derivative
operations. Prefer preservation, disclose unavoidable losses and
block only when safe execution or correct output cannot be established.

The same policy applies to same-format and cross-format derivatives,
including metadata editing and metadata removal.

- UI10A-001 MUST classify a reviewed derivative as **Ready**,
  **Partial** or **Blocked**.
- UI10A-002 **Ready** means the requested operation can produce a
  verified derivative without an additional known preservation loss.
  It does not mean the derivative is byte-identical to the source.
- UI10A-003 **Partial** means the derivative remains valid and
  actionable, but a known preservation limitation requires a
  disclosed omission, re-encoding, invalidated signature removal,
  or comparable consequence beyond the requested transformation.
- UI10A-004 **Blocked** means the requested derivative cannot
  currently be produced and verified safely under an approved plan.
- UI10A-005 MUST permit Ready and Partial entries to proceed through
  the same mandatory Review Changes authorization. Approval includes
  authorization of the specifically disclosed ancillary losses.
  No redundant confirmation dialog is required for those losses.
  Partial does not bypass validation, source protection or
  publication guards.
- UI10A-006 MUST show the affected component and expected
  consequence for every Partial entry. Multiple applicable losses
  must all be represented. Use concise user-facing language.

  Examples:

  - Motion Photo video will not be retained.
  - HDR gain map will not be retained; the result will be SDR.
  - Content Credentials will be removed from the new image.
  - Unsupported camera metadata will not be retained.

  Explain that the original remains unchanged. Avoid repetitive
  safety notices for every image in a batch.
- UI10A-007 MUST summarize Ready, Partial and Blocked counts
  independently. Do not count Partial entries as Ready.
- UI10A-008 MUST provide filtering by the three classifications
  in applicable review inventories. Filtering must not alter
  execution authorization or frozen source/output bindings.
- UI10A-009 MUST retain blocked-entry reasons and permit inspection
  of their source and proposed operation.
- UI10A-010 SHOULD consolidate identical batch warnings while
  retaining source-specific traceability in technical details.
- UI10A-011 MUST distinguish preservation warnings from ordinary
  progress and informational messages. Only substantive known
  preservation losses make an otherwise valid entry Partial.
- UI10A-012 MUST NOT silently drop unsupported auxiliary content.
  When a qualified fallback exists, classify the entry as Partial
  with specific disclosure rather than blocking unnecessarily.
  Unsupported ancillary preservation alone is not a reason to
  exclude an otherwise safely processable image.
- UI10A-013 MUST not reclassify an invalid derivative as Partial
  merely because the user would accept losing content.

- UI10A-014 MUST avoid duplicating preservation warnings across
  property tables and technical details. Consequential losses must
  remain discoverable before Apply without requiring the user to
  expand technical diagnostics.
- UI10A-015 MUST use Ready, Partial and Blocked as the user-facing classifications.

The Review Changes execution count includes both Ready and Partial
entries. Blocked entries remain excluded under the existing
independent-partial-approval rules. Existing accepted specialized
workflows retain their publication contracts.

- UI10A-016 MUST display the actual known image capture date,
  not a metadata tag name or source-priority description.
  Missing dates must not be invented.
- UI10A-017 MUST label the image's AI metadata summary "AI".
  When no recognized fields are present, display
  "No recognized fields detected" without generic provenance
  disclaimers.
- UI10A-018 MUST restore the invoking Review Changes controls
  when a Recipe Editor closes, including through its window
  close button. Preserve unsaved-draft protection and any
  valid reviewed plan when the recipe is unchanged.

- UI10A-019 MUST show separate capture date and capture time
  values when those values are known. The time-only row must
  not repeat the capture date.
- UI10A-020 MUST omit indeterminate future file-modification
  timestamps from planned metadata properties when the only
  available value is the eventual export time.
- UI10A-021 MUST visually distinguish absent or unset
  metadata values, including italic treatment. Subdued
  coloring is permitted only where contrast remains readable.
  Explicit removals and preservation losses retain normal
  readable emphasis.
- UI10A-022 MUST provide the established Cancel control in
  the Recipe Editor when launched from Review Changes.
  Back remains at the left; Cancel uses the standard
  cancel styling at the right.
- UI10A-023 MUST preserve the unsaved-change guard and
  restore the invoking Review Changes controls after
  Back, Cancel or a permitted window close.

- UI10A-024 MUST render absent and unset metadata
  values in the actual grouped RecipePreviewTree using
  italic text and readable theme-aware contrast.
  Styling an unrelated flat table does not satisfy
  this requirement.
- UI10A-026 MUST distinguish approved ancillary losses from
  unexpected execution-time losses. A material additional loss
  invalidates approval for the affected output and requires
  renewed review before publication.

- UI10A-027 MUST preserve actionable Partial entries in settings
  inventories, format tabs, review filters and execution counts.
  Do not style them as disabled or excluded.

- UI10A-028 MUST use shared warnings and classifications rather
  than independent operation-specific definitions.

- UI10A-025 MUST distinguish Blocked images in the
  source inventory using explicit status and appropriate
  italic or subdued styling while keeping them selectable,
  readable and inspectable. Native selection contrast takes
  precedence over subdued foreground coloring.
  Ready, Partial and normal execution statuses retain
  their standard appearance.

### Accepted unavailable and blocked presentation (December 2, 2026)

The Recipe Review Changes implementation was visually accepted
using KDE Plasma 6 and Breeze on December 2, 2026.
The following behavior is the common standard for KIMng.

- UI-PRES-001 MUST distinguish absent, unset, unavailable
  and inapplicable property values using italic text.
  Subdued foreground colors MAY be used when readable in
  the applicable palette and selection state.
  Property labels remain normally styled.
- UI-PRES-002 MUST distinguish these values from explicit
  removals, changes, conflicts, warnings and errors. Those
  meaningful conditions retain normal readable emphasis.
- UI-PRES-003 MUST distinguish Blocked source-list entries
  with explicit status and readable italic or subdued styling.
  Where Skipped means an excluded, non-actionable source,
  the same appearance SHOULD be used. Selected rows must
  retain native readable selection contrast.
- UI-PRES-004 MUST keep Blocked and Skipped entries enabled,
  selectable, inspectable, sortable and filterable.
  Text status and accessible explanations remain mandatory.
- UI-PRES-005 MUST retain ordinary text for Ready and Partial
  entries. Partial preservation warnings remain available
  through Review Changes details.
- UI-PRES-006 MUST update presentation when inspection,
  validation or planning changes an entry's status.
- UI-PRES-007 MUST use theme-aware, readable contrast.
  Native selected-text and selection-background roles take
  precedence over custom subdued foreground colors.
  Disabled-widget styling is not a substitute for clearly
  representing an informational absence.
- UI-PRES-008 MUST apply these rules to the actual displayed
  widget, including grouped trees, tables, source lists,
  metadata field editors and specialized review controls.
  Tests of an unused or alternate widget do not qualify.
- UI-PRES-009 MUST provide targeted Qt tests and installed
  KDE/Dolphin visual acceptance for each migrated dialog.
- UI-PRES-010 MUST implement the common policy through shared
  styling helpers where feasible, retaining the current
  accepted Recipe presentation and avoiding duplicated
  per-dialog color and font calculations.

- UI-PRES-011 MUST NOT apply a fixed grey color or arbitrary
  foreground/background blend that becomes unreadable in
  dark, light, active-selection or inactive-selection states.
- UI-PRES-012 MUST qualify the effective painting and
  sizing behavior of the displayed widget using the
  active style, item font and actual viewport.
- UI-PRES-013 SHOULD prefer native delegate painting
  with semantic font and palette treatment over custom
  text rendering.

Initial accepted scope: Recipe Review Changes, including
grouped property values and Blocked source entries.

Pending migration: Metadata Browser, Metadata Editor,
GPS viewing/editing, Resize/Crop/Rotate/Flip, Convert/Compress,
Icon Generator, Web Export/Gallery, Watermark,
Rename/Set Dates/Organize Metadata, and other image review
interfaces that display blocked entries or unavailable values.

This is a presentation standard only. It does not change
processing eligibility, publication plans, metadata values,
or source-integrity protection.

## UI11: Navigation and state

- UI11-001 MUST preserve settings, selection and unsaved
  drafts on Back and authorized subworkflow return.
- UI11-002 MUST distinguish Back, Cancel, Apply and Close.
  Preserve the accepted Crop Cancel-to-settings exception.
- UI11-003 MUST ensure Enter, Escape and window close cannot
  bypass approval or silently discard consequential edits.
- UI11-004 SHOULD reuse existing review windows rather than
  accumulate unnecessary nested modal dialogs.
- UI11-005 MUST preserve metadata drafts across GPS viewing
  and proposal preparation. Returning a proposal does not
  authorize writing.

## UI12: Progress and cancellation

- UI12-001 MUST display meaningful progress during lengthy
  inspection and execution, including action or recipe name,
  current item, total and operation stage.
- UI12-002 MUST keep cancellation responsive and distinguish
  cancellation requested from cancellation completed.
- UI12-003 MUST prevent repeated Apply while running and
  report already published outputs accurately.
- UI12-004 MUST report relevant succeeded, failed, skipped,
  cancelled and remaining counts.
- UI12-005 MUST distinguish sources, pages, frames and
  outputs when one input produces multiple results.
- UI12-006 MUST reuse existing progress infrastructure where
  applicable, including established KDialog/D-Bus discovery
  and job accounting.
- UI12-007 MUST close owned progress windows after success,
  failure or cancellation, including initialization errors.
- UI12-008 MUST report progress service failures truthfully.
  A missing service does not establish that the user clicked
  Cancel or that processing succeeded.

Composition execution reuses the native job progress dialog
and common worker lifecycle.

Slideshow frame preparation identifies the current image and
total. During FFmpeg encoding, the progress bar reports actual
encoded media position as determinate percentage progress.

After successful encoding, the progress presentation returns
to indeterminate operation for container verification, full
decode verification and publication. Encoding completion must
not be presented as overall job completion.

Progress callbacks update widgets through the GUI thread.
Cancellation continues to use the established owned-process
termination and worker completion lifecycle.

## UI13: Completion and errors

- UI13-001 MUST report actual failures, skips, partial success
  and relevant output locations.
- UI13-002 MUST return ordinary successful file operations
  to Dolphin without redundant completion popups.
- UI13-003 MAY retain an interactive completed window where
  specifically accepted or where another action is useful,
  such as the Icon Generator's continuing workflow.
- UI13-004 MUST reserve modal interruption for meaningful
  blocking failures, confirmation or necessary acknowledgement.
- UI13-005 MUST identify the affected source or output and
  provide actionable diagnostic information.
- UI13-006 MUST distinguish warnings from errors and never
  conceal failures under the silent-success convention.

- UI13-007 MUST distinguish deliberate cancellation from
  processing failure. Use informational presentation when
  the user cancelled and no processing failures occurred.
- UI13-008 MUST distinguish completed skips, review exclusions,
  cancelled active work and inputs never processed.
- UI13-009 MUST present compact outcome counts by default.
  Long filename lists and diagnostic text belong in optional
  expandable, selectable, copyable details with word wrapping.
- UI13-010 MUST preserve action-specific completion titles
  and avoid error icons for successful deliberate cancellation.

- UI13-011 MUST preserve the approved logical output path
  in success, failure and diagnostic reporting.
  Do not unnecessarily expose canonical mount paths.
- UI13-012 MUST show concise, actionable failure reasons
  without duplicating information already available in
  the selected-entry or completion details.

- UI13-013 MUST include actual approved preservation losses in
  shared completion reporting and copied reports. A successfully
  published Partial derivative is a success, not a failure.

- UI13-014 MUST distinguish approved losses from unexpected
  verification failures. Respect completion preferences without
  suppressing actionable execution failures.

- UI13-015 MUST keep small output inventories compact and give
  useful expandable lists and diagnostics the available surplus
  space. Do not inflate gaps between summary sections.

## UI14: Persistence

- UI14-001 MUST persist appropriate non-sensitive preferences,
  geometry and splitter state using existing infrastructure.
- UI14-002 MUST reset destructive authorization and sensitive
  transient state at new invocation.
- UI14-003 MUST distinguish session state from persistent
  preferences. Back does not authorize permanent storage
  of sensitive data.

Settings serialization, category defaults and selective
restoration reuse compatible widget-value handling while
preserving category-specific behavior, profile serialization,
hidden values and location-unit semantics.

Shared preference handling must not bypass validation,
dirty-state tracking, concurrent modification protection,
checkpoint handling or storage failure reporting.

The consolidation has focused equivalence qualification.
Outstanding baseline integration assertions and installed
Settings acceptance remain separate verification requirements.

## UI15: Metadata and specialized safety presentation

- UI15-001 MUST present the actual safety contract defined
  by KIMNG_ARCHITECTURE.md.
- UI15-002 MUST preserve explicit metadata source, language
  and sidecar targets. Qualified embedded descriptive changes
  require combined Review Changes and create-only publication.
  Unsupported writing targets must remain read-only with an
  immediately visible explanation near the affected editing
  controls. Do not rely exclusively on tooltips, disabled
  controls or secondary image information to communicate
  why an operation is unavailable.
- UI15-003 MUST preserve source provenance, rights controls,
  alternate representations and operation-specific warnings.
- UI15-004 MUST keep GPS proposals separate from actual
  writes and retain independent per-image location drafts.
- UI15-005 MUST respect map-loading preferences, privacy
  controls and system/metric unit settings.

Shared GPS action button styling (NA11) and Metadata Compare's
Details selection behavior (NA12) are implemented but still
await native confirmation.

Metadata Editor review presents current and proposed values,
explicit representation targets, preservation warnings,
blocked operations and the exact output path.

The proposed-changes tree receives available additional vertical
space when the window expands. Current and Proposed values
remain readable. Preserve manual splitter adjustment and
keep destination controls and primary buttons accessible.

Blocked operations must identify the specific reason and,
where applicable, the corrective action. Distinguish the
operation causing an image to be blocked from other valid
operations prevented from publishing with that image. Beside each source is the default destination.
Changing the destination updates the reviewed publication plan.

Successful operations clear only their completed drafts.
Failed and excluded operations retain their pending drafts.
Cancellation and navigation back from review must not
silently discard unsaved proposals.

Completion reporting uses the shared result dialog with
output-location actions and compact summary layout at normal
and expanded window sizes.

Keep headings, explanatory text, counts and action buttons
at their natural compact sizes. Allocate surplus vertical
space to useful scrollable output lists or expanded technical
details rather than gaps between summary labels.

Error reports should identify the affected resource, failing
operation or attribute, and expected versus observed values
where practical. Keep technical evidence available through
selectable and copyable details without overwhelming the
ordinary completion summary.

Metadata menu order is View metadata, Edit metadata,
Compare metadata, followed by the remaining existing actions.

Related menu actions should follow their natural user workflow,
not the chronology in which they were implemented. Keep menu
action ordering and numbered identifiers consistent.

## UI16: Dialog archetypes

| Type | Main regions |
|---|---|
| Settings | Selection, controls, preview, validation, navigation |
| Review | Summary, exact plan, details, destination, navigation |
| Inspection | Selection, search, details, authorized follow-on actions |
| Structured editor | Tree/list, editor, optional preview, save/review controls |
| Visual editor | Canvas/map, settings, preview and navigation |
| Bundle publisher | Settings, inventory, exact output, preview, review |
| Progress | Stage, source, counts, cancellation, actual outcome |
| Preferences | Logical categories and appropriate standard buttons |
| Simple utility | Minimal content and semantic navigation |

UI16-001 MUST justify departures based on actual workflow
requirements rather than forcing every dialog into a universal
implementation.

## UI17: Accessibility

- UI17-001 MUST support keyboard traversal, visible focus,
  label association, accessible names and readable contrast.
- UI17-002 MUST avoid color-only status and tooltip-only
  essential information.
- UI17-003 SHOULD use sensible default focus, native keyboard
  behavior and readable full paths.
- UI17-004 SHOULD use QLabel buddies and explicit mnemonics
  where appropriate. Avoid duplicate accessible names.
- UI17-005 MUST provide selectable diagnostic details and
  useful tooltips for truncated table values.

## UI18: Shared component ownership

- UI18-001 MUST inspect existing components before creating
  new widgets or dialogs.
- UI18-002 MUST reuse compatible navigation, selection,
  destination, review and preview infrastructure.
- UI18-003 MUST avoid universal monolithic dialogs, deep
  inheritance and unnecessary action-specific conditionals
  within generic components.
- UI18-004 MUST preserve specialized renderers, models and
  interaction requirements.
- UI18-005 MUST extend shared table behavior and thumbnail
  scheduling to compatible dialogs incrementally, rather
  than repeatedly creating individual fixes.

Primary existing component locations include:

- kim_dialog_buttons.py
- kim_review_ui.py
- kim_photo_selection.py
- kim_preview.py
- kim_action_dialog.py
- kim_image_ops_dialog.py
- kim_job.py

## UI18A: Python-backed workflow architecture

Approved December 3, 2026.

Native KDE UI excellence is a primary engineering
requirement alongside correctness and Python-first
architectural consolidation.

- UI18A-001 MUST separate Qt presentation and user
  interaction from headless image processing.
- UI18A-002 MUST consume shared Python processing
  services rather than implementing equivalent
  processing independently in individual dialogs.
- UI18A-003 MUST prefer reusable native components
  for equivalent settings, selection, preview,
  destination, review, progress and completion behavior.
- UI18A-004 MUST preserve specialized workflow models
  where their interaction or safety contracts differ.
  Do not introduce a universal action dialog.
- UI18A-005 MUST preserve accepted UI behavior during
  backend migrations unless an identified defect or
  explicitly approved improvement requires a change.
- UI18A-006 MUST retain user input, selected images,
  applicable settings and navigation state across Back
  and destination replanning.
- UI18A-007 MUST use structured workflow outcomes
  within Python where components share a process.
  Avoid unnecessary numeric return-code protocols
  and temporary-file communication.
- UI18A-008 MUST keep processing ownership and
  cancellation independent of presentation widgets.
- UI18A-009 MUST share progress infrastructure while
  retaining meaningful action-specific stage labels
  and completion information.
- UI18A-010 MUST prevent cancellation, dialog closure
  and stale asynchronous results from causing
  unauthorized publication or unsafe resource cleanup.
- UI18A-011 MUST keep essential controls, status
  information and navigation readable and accessible
  for large image selections.
- UI18A-012 MUST qualify large-batch presentation,
  including the observed 655-image Convert case.
- UI18A-013 MUST preserve native KDE style, palette,
  typography, semantic button roles, icon mappings,
  geometry and accessibility during standardization.
- UI18A-014 MUST justify departures from established
  UI conventions with a genuine workflow requirement.
- UI18A-015 MUST keep appropriate UI work asynchronous
  throughout architectural migration. The later
  performance campaign does not defer responsiveness.
- UI18A-016 MUST obtain actual installed KDE/Dolphin
  acceptance. Headless or offscreen testing alone
  does not establish graphical acceptance.

- UI18A-017 MUST keep settings-preview captions concise.
  Display the selected operation and a concise Blocked
  indicator where applicable. Do not display technical
  processing-method descriptions beneath previews.
  Retain consequential disclosures, preservation methods
  and technical explanations in Review Changes details.

- UI18A-018 MUST initialize Review Changes technical
  details in the collapsed state, including reviews
  containing Partial, Blocked or failed entries.
- UI18A-019 MUST NOT automatically expand technical
  details in response to inspection, selection changes,
  warnings or validation failures.
- UI18A-020 MUST preserve manual details expansion
  choices during the current review session.
- UI18A-021 MUST prioritize the file list, previews
  and navigation over technical details. Expanded
  details must not make the primary file inventory
  inaccessible.
- UI18A-022 MUST retain concise visible status summaries
  and consequential approval safeguards independently
  of the technical details panel.

- UI18A-023 MUST load review previews at resolutions
  appropriate to their actual display canvas. Small
  settings thumbnails must not be enlarged into blurry
  Review Changes previews.
- UI18A-024 MUST load larger previews on demand for the
  selected image, retain bounded resources and reject
  superseded results.
- UI18A-025 MUST derive file-list heights from actual
  native header, row, font and style metrics. Compact
  selections must remain readable across environments,
  while larger selections provide usable scrolling.

- UI18A-026 MUST bound heavy row widgets and thumbnail work
  to visible inventory regions. Incremental construction
  of thousands of permanent per-row widgets is not
  virtualization. Reuse native model/view infrastructure
  for large compatible inventories.

- UI18A-027 MUST retain pending inspection work when an
  individual action changes. Reject obsolete results using
  source identity and per-request generation, including
  repeated A-B-A setting changes.

### Compression reference workflow

Custom compression offers Automatic, Lossless and Lossy for WebP and
JPEG XL. WebP keeps quality for Automatic and Lossy (1–100). JPEG XL
shows effort (1–9, default 3) for explicit modes and quality (1–99)
for Lossy. Both presets keep JPEG XL lossless at effort 3. Review
discloses the selected encoding for each qualified format.

The Recipe editor and parameter dialogs use the same mode terminology.
Custom compression can share quality across formats. A transformed
JPEG XL output is described as a raster. Only eligible direct JPEG
inputs offer a reconstruction attempt. Unsupported combinations must
be resolved before applying the reviewed operations.

Compression is the first complete Python-first
vertical migration.

Retain the existing accepted settings, presets,
Review Changes presentation, destination controls,
navigation and completion behavior.

The target workflow consists of:

1. Thin dispatcher entry point.
2. Python workflow controller.
3. Existing native compression settings interface.
4. Authoritative headless planning.
5. Mandatory Review Changes.
6. Headless execution of the approved plan.
7. Native progress and cancellation presentation.
8. Accurate completion reporting.

Preset selection does not authorize processing.
Back returns to editable settings. Material changes
invalidate affected approval. Destination changes
preserve qualified inspection results where valid.
Cancel does not authorize publication.

The workflow controller coordinates these stages
without owning codec implementation details.

The Python-first Compression workflow (`kim_compress.py`,
`kim_compress_core.py`, in-process `kim_compress_review.py`,
`kim_compress_preview.py`, and `kim_action_dialog.py`) is implemented,
hardened through the independent review corrective pass (R01–R13), and
automatically qualified via focused offscreen and dispatcher tests as of
December 3, 2026. Per the PY01-R01 owner decision, Compression is
temporarily restricted to create-only publication: `Create new files` is
always selected, `Overwrite originals` remains visible but disabled with the
tooltip `"Temporarily unavailable pending safe overwrite publication support."`,
and safe overwrite publication is deferred as a separate architectural
backlog item requiring explicit approval and qualification. Compression
settings inspection shares `check_compression_eligibility()` so unsupported
Motion Photo, HDR, Samsung SEF, APNG, and malformed sources appeared as
`Blocked` before Review Changes while eligible images in a mixed batch remain
usable; ordinary successful completion and ordinary cancellation close the
progress window and return directly to Dolphin without a completion dialog
(displaying a result dialog only when actionable failures or publication
durability warnings require user attention). Dual-host installation and
native KDE/Dolphin user acceptance completed on December 3, 2026.
Compression is an accepted architectural reference.

The historical eligibility restrictions above are not permanent
preservation policy. Their implementation must be reconciled
with architecture A04A and UI10A.

### UI migration acceptance

Each vertical migration must qualify:

- Existing settings and navigation behavior.
- Stable preview geometry and asynchronous state.
- Exact approved destinations and output filenames.
- Readable settings and selected-entry properties.
- Visible approval, cancellation and error controls.
- Concise status summaries and accessible details.
- Small and large image selections.
- Applicable palette, font, scaling and geometry cases.
- Actual installed Dolphin integration.

Adoption of shared components must not regress
specialized workflows that have already been accepted.

## UI19: Recipe-specific interaction

- UI19-001 MUST maintain prominent, readable Built-ins and
  User navigation roots with appropriate folder hierarchy.
- UI19-002 MUST share recipe discovery between editor and
  runner, including case-insensitive multi-token AND search
  over names, complete descriptions and ancestor folder paths.
- UI19-003 MUST support descriptions of up to 255 Unicode
  code points, with appropriate validation and a live counter.
  Search the complete description, not its visible excerpt.
- UI19-004 MUST protect shipped recipe definitions. Personal
  copies and authorized local description overrides remain
  distinct from packaged operations.
- UI19-005 MUST preserve dirty drafts and the active recipe
  during search, filtering and keyboard focus movement.
  Deliberate recipe activation follows Save/Discard/Cancel.
- UI19-006 MUST retain readable resizable editor regions,
  ordered steps, parameters and a collapsible preview
  or equivalent usable constrained-width layout.
- UI19-007 MUST distinguish organizational folders from
  Dolphin shortcut publication.
- UI19-008 MUST show import/export grouping, destinations,
  conflicts and relevant warnings without executing recipes.
- UI19-009 MUST protect recipes when deleting folders.
  Show descendant counts, require confirmation and move
  affected recipes to Unfiled rather than deleting them.
- UI19-010 MUST preserve selected image queues, recipe
  preflight, destination settings, repair paths and mandatory
  review when switching between editor and runner.

### Composition presentation implementation

Album, Print PDF, Contact Sheet, TIFF Join, Collage, Web Gallery,
GIF/APNG creation and Slideshow use the shared Python composition
controller with their existing specialized configuration dialogs.

Their graphical review returns structured approved composition
plans, retaining deliberate ordering, exact combined-output
names and destinations.

Compatible creation reviews reuse shared destination controls.
The controller owns execution, staging and publication; the
configuration and review dialogs do not independently publish.

Focused offscreen qualification and real rendering checks do
not establish installed graphical acceptance.

## UI20: Acceptance

Verify affected requirements in the designated native KDE
and Dolphin acceptance environment. Additional systems
require explicit authorization.

Check titles, native widgets, icon appearance, button ordering,
keyboard behavior, theme readability, window sizing, selection,
preview stability, sorting, filtering, destination mapping,
warnings, progress and cancellation as applicable.

For scalable workflows, verify selections of 1, 10, 100,
500, 1,000 and 10,000 images where operation constraints permit,
including mixed Ready, Partial and Blocked inputs.

Headless Qt tests do not establish graphical acceptance.
Only explicit user acceptance closes an implementation milestone.

### Cross-environment qualification

The development and acceptance environments must not be
treated as visually equivalent merely because both run Qt 6.

The December 2, 2026 investigation observed materially
different native row heights and palette behavior between
a native Wayland/Breeze Dark desktop and a
forwarded X11/Fusion environment.

- UI20-001 MUST verify affected widgets in the designated
  native KDE and installed Dolphin environment.
  Additional environments require explicit approval.
  Forwarded X11 testing remains useful but does not
  establish native Breeze rendering equivalence.
- UI20-002 MUST exercise applicable light and dark palettes
  and available Breeze, Oxygen and Fusion styles without
  forcing those styles in the installed application.
- UI20-003 MUST qualify text-dependent layout at normal
  and enlarged font sizes, including 9, 10, 12 and 16 pt
  reference cases where available.
- UI20-004 MUST qualify applicable display scaling,
  including 100%, 125%, 150% and 200% reference cases
  where supported by the test environment.
- UI20-005 MUST verify constrained, default, restored,
  resized and maximized dialog geometry.
- UI20-006 MUST inspect selected and unselected rows,
  alternate backgrounds, wrapped text, missing values,
  blocked diagnostics and native focus presentation.
- UI20-007 MUST verify destination input stability,
  logical path preservation and correct physical
  publication through directory aliases.
- UI20-008 MUST record actual tested configurations.
  An untested matrix entry must not be represented
  as verified.
- UI20-009 MUST distinguish functional acceptance,
  visual acceptance and publication safety qualification.
  Passing one does not imply the others.

Automated tests should assert semantic layout behavior,
readability constraints, stable state and valid geometry
rather than requiring identical pixel dimensions across
different Qt versions, fonts or styles.

Use real displayed widgets for qualification. A native
reference widget can help isolate a defect, but it cannot
establish correctness of the application widget itself.

## External references

- KDE Human Interface Guidelines: https://develop.kde.org/hig/
- Qt QDialogButtonBox: https://doc.qt.io/qt-6/qdialogbuttonbox.html
- Qt QSplitter: https://doc.qt.io/qt-6/qsplitter.html
- Qt geometry restoration: https://doc.qt.io/qt-6/restoring-geometry.html

These references inform the design. They do not override
explicitly accepted KIMng-specific interaction conventions.

## Recipe-backed Web Export review

Web Export uses the shared progressive Review Changes table. Optional Recipe details describe the resolved steps. Adaptive column sizing skips hidden columns so visible filename columns expand sensibly while keeping **Status** at the far right, and full output paths remain accessible via tooltips. Column widths, splitter proportions, and window geometry persist. Destination changes preserve completed inspections and existing rows where source identities remain valid. Apply is disabled until the current plan is ready. Cancellation uses the shared batch-result dialog. Planned-image previews remain tracked on the backlog.


### Compression blocked-selection layout

Compression settings distinguish image-format identification from
processing eligibility. A positively identified JPEG remains labeled
JPEG when an unsupported processing representation prevents
compression. Ancillary preservation limitations alone follow
the actionable Partial policy in UI10A.

Blocked images do not contribute to available compression format tabs.

When no selected images are eligible, hide the format tabs, encoder
settings and preset introduction. Compact the dialog to its visible
summary, image inventory and buttons. Keep Review Changes disabled.

Use concise eligibility counts. Retain detailed per-image blocking
reasons in the image inventory tooltips.

Mixed selections retain settings for eligible formats and visibly
identify blocked images.

Native layout acceptance completed on December 3, 2026.


### PY-01 native acceptance checkpoint

Accepted December 3, 2026.

Compression is an accepted Python-first architectural and native
workflow reference. Dual-host deployment and native acceptance
are complete.

Accepted behavior includes:

- Mandatory Review Changes for eligible images.
- Create-only publication with Overwrite originals disabled.
- Content-based Motion Photo and HDR eligibility restrictions,
  as qualified at this historical checkpoint. Architecture A04A
  now governs replacement of unnecessary preservation blockers.
- Mixed selections with usable eligible images.
- Accurate format identification for blocked images.
- Compact settings when no selected images are eligible.
- No additional dialog after ordinary successful completion.
- Actionable failure and publication durability diagnostics.

This acceptance supersedes earlier pending PY-01 implementation,
installation and native acceptance status statements in this
document. It does not supersede unrelated pending UI work.

Safe overwrite publication remains deferred.


### PY-01C native acceptance

Accepted December 3, 2026.

Removal of obsolete Compression interfaces and serialized
transports preserves the previously accepted native workflow.

Settings, format tabs, eligibility classification, image
previews, Review Changes, Back navigation, destination
changes, create-only publication and cancellation retain
their accepted behavior.

Overwrite originals remains disabled pending independently
approved safe overwrite publication infrastructure.

No additional completion dialog appears after ordinary
successful Compression.


### Large-selection inspection and review progress

Approved December 3, 2026.

Large selections should present the initial native dialog promptly
and perform expensive inspection visibly.

Use a determinate progress bar when the total work count is known.
The activity caption describes the operation; the progress bar
displays the completed and total counts. Do not duplicate the counts.

Update individual inspection rows as results become available.
Use compact rows while thumbnails are unavailable.

Load thumbnails for visible rows and a small surrounding buffer.
Additional thumbnails are loaded when the user scrolls. Do not
eagerly decode the entire selection solely for table presentation.

Avoid repeated content-based column sizing during progressive
large-table updates.

Preserve Review Changes and Apply authorization gates.
Cancellation remains available during inspection and review.
Native large-batch acceptance remains pending.


### Compression large-batch navigation

Back returns to the existing settings state, including format
tab selection, encoder controls, inventory, scroll position
and completed inspection results.

Shorter format settings pages do not reserve space for
unrelated controls. The image inventory absorbs available
vertical space.

Blocked selections expose aggregate inspection reasons and
individual source diagnostics through Show details.

Native acceptance remains pending.


### Demand-driven visual previews

Visual comparison previews are generated for the currently
selected inventory row. Plan readiness is independent of
whether an optional visual preview has been generated.

Show details expands a bounded, scrollable inline panel.
It never opens an additional informational dialog.
Details remain collapsed by default and selectable.

Keep the primary eligibility summary concise. Omit zero
exception counts and place technical preservation information
inside the details panel.

Native acceptance remains pending.


### Original thumbnails in Review Changes

Review Changes includes a source thumbnail beside the original
filename in the existing Original column. No additional image
column is required.

Original thumbnails are reused from the invocation cache.
Additional visible rows load on demand.

Selecting a row displays its cached original and generates
the planned comparison on demand. Revisiting a row reuses
valid cached results.

Mandatory plan validation remains independent of optional
visual preview completion.

Native acceptance remains pending.


### Shared ordinary-action Settings inventory

Compress and Convert use the same native Settings inventory
construction, thumbnail dimensions, visible-row loading,
bounded original-image caching and inline inspection
diagnostics.

Operation-specific controls remain above the inventory.
The inventory receives the available expandable vertical
space. Single-image selector and large Settings preview
implementations are retired from Convert.

Convert Settings inspection does not authorize a particular
source and target format combination. Specialized format
compatibility, metadata impacts and output verification
remain the responsibility of the mandatory conversion
review and execution policies.

Convert and Compress use the same ordinary completion and
cancellation convention: return directly to Dolphin unless
an actionable failure requires a report.


### Convert Settings consistency

Convert uses the shared ordinary-action image inventory.
The source inspection summary remains visible above
inline details. JPEG options use the same contextual
help controls as Compression.

The last accepted output-format preference is retained
when its encoder remains available.

Review Changes remains mandatory.


### Contextual help and Convert review density

Contextual checkbox help appears immediately beside
the associated checkbox label, not at the opposite
edge of the dialog.

Convert Review Changes prioritizes Original and Planned
filenames, Action and Status in the visible inventory.

Exact source and planned destination paths remain available
in inline details. Destination controls continue to define
and display the reviewed publication policy.

Identical conversion warnings are consolidated into
batch-level counts. Individual errors, skipped states and
unique warnings remain accessible for the selected image.

Details remain collapsed until explicitly requested.
Progressive inspection must not expand them automatically.


### Convert Original and Planned comparison

Convert Review Changes provides side-by-side Original and
Planned canvases using the same image canvas implementation
as Compression.

Planned previews are generated on demand for the selected
review entry. Unavailable previews do not prevent an
otherwise eligible conversion.

Measured planned preview size is advisory until the final
conversion and its output validation complete.


### Convert inventory-only presentation

Convert Review Changes prioritizes the image inventory,
planned filenames, conversion actions, eligibility,
warnings and destination controls.

The Original and Planned comparison panel is not displayed
in Convert or Compress. No comparison toggle is provided.

Hidden comparison panels do not initiate preview encoding.

This is a presentation decision, not an architectural
rollback. Shared encoding, preview caching, comparison
components and worker infrastructure are retained.

Compression also uses inventory-only review.


### Convert Back navigation

Back from Convert Review Changes returns to the existing
Settings instance with its current controls, completed
inspection results and thumbnail inventory retained.

Changed source identities require renewed inspection.

Convert does not display an Original and Planned
comparison panel or comparison toggle.


### Shared Convert and Web Export inventory presentation

Convert and Web Export share their progressive review
inventory presentation, including initial window dimensions,
stretching filename columns, compact Action and Status columns,
hidden row numbers and pixel-based vertical scrolling.

Destination controls remain beneath the inventory.
The redundant Destination column is not displayed.

Web Export retains its recipe summary and recipe details.

Create-only headings do not repeat the publication policy
when the same information is already established elsewhere.

Window geometry remains independently persisted for each
operation.


### Ordinary Web Export completion

Successful Web Export execution returns directly to Dolphin.

Ordinary cancellation closes progress and returns directly
to Dolphin. Previously published outputs remain intact.

Reviewed exclusions and skipped images do not independently
trigger a second result dialog.

Actual failures, execution errors and publication warnings
retain actionable diagnostic reporting.


### Adaptive ordinary image review geometry

Convert, Compress and Web Export use a common adaptive
initial window sizing policy.

The initial dimensions derive from native font metrics,
visible inventory columns, thumbnail dimensions, widget
minimum sizes, layout margins and available screen geometry.

Long filenames do not independently determine window width.
Exact filenames and paths remain accessible through the
existing review details and tooltips.

User-adjusted window dimensions persist independently for
each action. Window placement remains controlled by KDE.

Fixed historical default sizes are not carried into the
initial adaptive geometry preferences.

Compression and Convert use inventory-only review.


### Shared ordinary-image execution progress

Convert, Compress and Web Export use a common native
progress presentation.

The primary label shows the current image count and filename.
Separate labels show the source directory and processing stage.

The percentage bar represents completed execution outcomes.

Five compact accounting fields show Succeeded, Failed,
Cancelled, Skipped and Remaining.

Remaining includes the current item until its outcome is
recorded. Reviewed exclusions are not scheduled items.

Cancellation is idempotent. Progress remains visible until
the worker terminates and cleanup completes.

Ordinary success and cancellation do not generate result
popups. Actual failures and publication warnings retain
actionable diagnostic reporting.

Initial geometry follows native font and layout requirements.

### Selection and destination ownership

Ordinary Dolphin service-menu actions MUST consume the
selection supplied by Dolphin. They MUST NOT provide an
independent source-file or source-folder browser.

Output destination changes MUST retain the selected
source inventory and invalidate the previous approval.

Reuse shared destination, review, table, preview,
progress and completion components. Keep filenames
readable and bind presentation rows to source identities.

### Consolidated Python-first workflow presentation

Convert (`kim_convert.py`), Resize (`kim_resize.py`),
Rotate/Flip/Flop (`kim_transform.py`), Compression
(`kim_compress.py`), Metadata (`kim_metadata_workflow.py`),
Rename (`kim_rename.py`), and Dates (`kim_date_dialog.py`)
launch through direct Python controllers and share image
selection handling (`kim_selection.py`).

Every image workflow presents mandatory Review Changes with
exact reviewed destinations and filenames and a shared
approval and destination lifecycle. Changing a destination
retains the selected inventory and invalidates prior approval.

Convert, Resize, Rotate, Flip/Flop, and Compression use
create-only image derivative publication and bind an
independent execution request before execution. All existing
Dolphin menu entries for Rotate, EXIF auto-rotation, Custom
rotation, Flip vertically, and Flop horizontally remain intact
and open the shared `TransformBatchDialog` with the requested
action preselected. The dialog exposes `90° CCW`, `90° CW`,
`180°`, `Custom`, `EXIF`, `Flip Vertically`, `Flop Horizontally`,
and `Skip` for both Apply to all (prompting once for Custom)
and per-image mixed batches, along with Original and Planned
previews and shared destination controls (`Change Destination…`
adjacent to `Beside each source`, disabled when already
selected). Rotate, Flip and Flop group rotation, mirroring
and automatic or skipped actions consistently in bulk and per-image
controls. The inventory gives Original and Planned columns available
horizontal space while retaining readable action controls and a compact
Status column. This layout was accepted on December 28, 2026.
Compression uses inventory-only review with encoding settings and
size statistics.

Explicitly authorized original-modification workflows remain
available and distinct for Rename, metadata (`stripmeta` and
`copyright`), and date (`capturedate`, `timeshift`, and
`datesync`) operations, requiring explicit user selection and
separate confirmation before modifying originals.

Metadata reviews and execution preserve duplicate-aware
observations, narrow IPTC structural handling, and the
distinction between calculated and embedded metadata digests.

Focused operation qualification does not establish native
Dolphin acceptance or exhaustive regression qualification,
which remain separate verification activities.

## Accepted creation workflow presentation

Accepted in native KDE testing, December 7, 2026.

### Configuration

Creation configuration uses a horizontal arrangement:

- Left: ordered source images, thumbnails, source readiness,
  ordering controls and selection count.
- Right: operation-specific settings and representative
  output preview.
- Bottom: shared Review Changes and Cancel actions.

Source lists expand vertically rather than retaining
obsolete fixed-height vertical-dialog arrangements.

Creation operations that explicitly support assembling
an ordered image collection retain their Add images,
Remove selected and reorder controls.

Ordinary transformation actions retain their existing
Dolphin-selection-only contract.

### Review Changes

Creation Review Changes uses the shared ordered inventory
on the left and the operation summary and output preview
on the right.

Filename, destination, source-safety notice and action
buttons occupy the full-width lower area.

The user-facing destination retains its logical path
spelling. Physical validation remains an implementation
responsibility, not a reason to expose canonicalized paths
in the interface.

Review Changes uses the green check icon and an ellipsis:
`Review Changes…`.

Apply Changes uses the green check without an ellipsis.
Cancel uses the red cancellation icon. Back remains
separate from Apply and Cancel.

### Operation-specific previews

- PDF Album: representative page layout with selected
  image arrangement and caption configuration.
- Contact Sheet: representative first-page layout with
  separate, non-overlapping explanatory text.
- Print PDF: responsive representative print-page layout.
- Multi-page TIFF: selection-driven source preview,
  source position, filename and available dimensions.
  Source position must not be misrepresented as final
  TIFF page numbering for multi-frame inputs.
- Collage: progressively populated composition preview
  with bounded decoding and reuse across review.
- Animated image and Slideshow: specialized sequence
  and playback previews.
- HTML Gallery: scrollable representative layout with
  title, author, columns, appearance and captions.

HTML Gallery uses separate Gallery preview and Edit
captions tabs. Caption editing shows thumbnails beside
source filenames using the existing qualified image cache.

Gallery Review Changes provides its own scroll position
and invokes the shared Gallery renderer.

The Gallery/Photo Story chooser displays lightweight
personalized artwork asynchronously without requiring
a complete preliminary image inspection.

### Responsiveness

Already available qualified preview pixels should remain
visible while optional quality upgrades are obtained.

Opening Review Changes must not unconditionally discard
a completed configuration preview inventory.

Preview work is bounded, cancellable and subordinate to
source integrity and visible inventory responsiveness.

Known rendering work uses determinate progress. Unknown
external work remains indeterminate.

Do not reopen accepted presentation solely to pursue
cosmetic uniformity. Remaining architectural work is
tracked in `docs/KIMNG_BACKLOG.md`.

## Accepted creation stabilization: December 8, 2026

The following shared creation and review presentation corrections
were accepted in installed native KDE testing.

### Ordered image inventories

Dragging one or more selected images changes composition order
without removing images from the inventory.

Move up and Move down remain available under the existing
composition-order rules.

Presentation sorting and filtering do not silently redefine
composition order. Reordering is unavailable while an incompatible
sort, filter or admission operation is active.

The shared inventory retains inspection states and valid preview
pixels during reorder operations.

### Add images picker

Repeated opening of Add images retains compatible cached
thumbnails for the same caller.

Previously inspected and cached images should not needlessly
return to a loading state when unchanged.

Thumbnail storage remains bounded and source identities must
be checked before reusing cached pixels.

Filename captions fit inside their thumbnail cells, including
long filenames without whitespace.

Captions may occupy multiple lines. Use measured elision when
the complete filename cannot fit. The full path remains available
through the existing tooltip.

Do not increase caption width beyond the actual tile or permit
horizontal clipping.

### Creation progress

Use the existing shared native job progress dialog.

Report actual completed/total work during measurable inspection,
preparation and rendering stages.

Include the current source or frame count where useful.
Distinguish preparation, encoding and final verification.

Opaque encoder stages remain indeterminate. Never invent
percentages merely to animate the progress bar.

GIF/APNG progress presentation was accepted December 8, 2026.

### Legacy Collage review

Graphical legacy Collage invocations use mandatory Review Changes.

The representative montage preserves approved source order,
rotation assignments, tile arrangement, overlap, border,
background and shadow settings.

Representative previews use reduced tile dimensions and may
differ in proportional fixed-pixel effects. Do not claim an
exact full-resolution output preview.

Preview preparation is cancellable and never publishes output.

### Read-only review values

Display fixed review filenames and destinations as clearly
read-only, selectable values rather than editable-looking boxes.

Retain text selection, copying and complete path tooltips.

Allocate review table columns according to their content and
purpose. Reserve sufficient width for meaningful filenames,
paths, current and proposed values, and actionable warnings.
Short status labels should not consume disproportionate space.

Use sensible initial widths, responsive resizing and complete
value tooltips or selectable details for unavoidable clipping.
Do not require users to repeatedly resize columns to inspect
ordinary reviewed operations.

For read-only destinations:

- Place Change Destination immediately beside the displayed path.
- Allocate path width according to its displayed text, subject
  to available horizontal space.
- Expand and contract the path field when the destination changes.
- Leave unused horizontal space after the button.
- Preserve the existing destination heading.
- Preserve Beside each source behavior and its blank path.
- Keep the button available for long or horizontally clipped paths.

Editable destination fields retain their established appearance
and interaction.

Do not alter review validation, filename approval, destination
selection or publication semantics as part of presentation work.

Back, Apply Changes and Cancel retain their established positions,
icons and behavior.

Use shared workflow button styling for semantic roles and
colors. Local dialogs must not override the centrally assigned
Review, Apply or Cancel icons with generic standard icons.
Preserve native dialog roles, enabled-state behavior and
keyboard interaction.

The read-only field appearance and compact destination placement
were accepted December 8, 2026.

### Terminology

Use Image Gallery for the existing gallery creation action.

## December 8, 2026: Accepted GPS and animation presentation corrections

### GPS workflows

NA11 is accepted. GPS Review and Apply actions use shared green
checkmarks; Cancel uses the established red X.

D04 GoPro GPS publication is accepted. Camera-specific
preservation verification remains in the backend, with the
existing review and destination contracts retained.

### Animated image canvas controls

D01, D05 and F06 are accepted.

GIF and APNG expose the same Canvas control:

- Fit entire image.
- Fill canvas (center crop).
- Preserve original pixels (pad).

The representative preview follows the selected canvas geometry.
Existing multi-frame sources retain their preview availability
notice; representative previews do not reproduce every internal
source frame.

The configuration summary reports actual frame count, canvas
dimensions, duration and source readiness.

Review Changes discloses canvas mode, dimensions, actual frame
count, timing and loops alongside the existing ordered inventory,
preview and approved destination.

GIF progress identifies the current frame during preparation
and incremental assembly. Final verification is a distinct
execution stage.

Invalid canvas dimensions disable review with specific feedback.
Existing APNG limits and source eligibility remain in force.

No separate GIF dialog, competing review lifecycle or new
destination-selection implementation was introduced.

## Shared video derivative dialogs

Audio extraction, audio removal, animated GIF creation and
video conversion share the common Settings and Review Changes
navigation. Extended warnings, errors, diagnostic messages, and
technical explanations must never appear inside review table
columns. `Status` is always the rightmost column and `Action`
describes the operation concisely. Consequential stream-omission
warnings are displayed in a separate word-wrapped panel outside
the table in both Settings and Review Changes before Apply,
while exact omitted stream identifiers and stream-copy details
belong in the collapsible `Details` panel. Long filenames and
paths elide in the table with full values available via tooltips
and `Details`.

Video conversion presets populate editable settings rather
than bypassing graphical review. Review identifies exact
output paths, operation parameters, blocked entries and
applicable stream-omission warnings.

Single-output filenames can be edited in Settings.
Individual batch filenames can be edited and reset in
Review Changes. Custom names survive destination changes
and Back navigation, subject to validation.

Source information uses readable media durations and
orientation-aware dimensions. Settings and review sizes
are persisted.

Encoding progress is determinate where FFmpeg reports a
meaningful timeline position. Validation and publication
do not falsely claim completed encoding or publication
percentages. Overall batch accounting advances on terminal
item results.

Specialized frame and Contact Sheet dialogs retain their
sampling and preview requirements. Their shared destination
review lifecycle invalidates Apply when destination input changes.
Preview completion must not independently restore approval
while destination validation remains outstanding.

Frame extraction review gives source and output filename columns
available horizontal space. Time or frame selection, output size,
format and status use compact columns.

Show per-row destination directories only when reviewed outputs
have different destinations. Shared destination controls remain
at the bottom. Exact source and output paths remain accessible
through expandable details and applicable filename disclosures.

Do not repeat full paths in the default review presentation.
Keep the frame-timestamp accuracy disclosure visible.
Status remains the rightmost inventory column.

Original-video replacement is not offered.

## Samsung descriptive SEF operation qualification

Qualified descriptive Samsung SEF JPEGs may participate in
Resize, Compression, orthogonal transformation, custom-angle
rotation and JPEG Crop workflows.

The existing Review Changes and create-only publication contracts
remain authoritative. Lossless JPEG transformations must not be
presented as equivalent to full-frame re-encoding.

Unknown or unsupported auxiliary representations follow A04A.
Qualified partial-preservation derivatives remain actionable
with appropriate Review Changes disclosures.

Backend qualification does not constitute native KDE/Dolphin
acceptance of the installed dialogs.

## December 9, 2026: Accepted Extension Check

The accepted Check extensions inspector supports large selections
with asynchronous discovery, bounded parallel content inspection
and incremental model-backed presentation.

The progress display identifies inspected and total file counts,
extension mismatches and percentage completion.

Directory discovery has an indeterminate progress state until
the candidate inventory is known. Files excluded from displayed
image results remain accounted for in inspection progress.

The inspector provides:

- Filename and source-path search.
- Status filtering with live category counts.
- Interactive column sorting during and after inspection.
- Filename, Detected format, Current suffix, Suggested suffix
  and Status columns.
- Middle-elided filenames with complete source-path tooltips.
- Style-aware header sizing and space for sorting indicators.
- Adaptive filename-column width.
- Contextual help using the existing shared help infrastructure.
- Persisted dialog geometry.

Review remains unavailable until inspection completes safely.

Review Changes includes all actionable mismatches, independently
of the current search or status filter.

The review uses Current, Proposed, Source directory and Status
columns, an actionable correction count, and explicit disclosure
that originals will be kept.

Beside each source remains the default destination. The shared
destination controls display an empty path for that choice.

Preserve logical directory aliases in the source directory and
destination display. Physical filesystem identities remain
authoritative for safety.

When the correct suffix already precedes the incorrect suffix,
remove the redundant suffix rather than append it again.
Collision numbering remains subject to reviewed planning.

Back and Cancel from Review Changes return to the completed
inspector, preserving its inventory and presentation state.

Only Apply Changes authorizes execution of the reviewed plan.

Accepted with a 3,108-file native Dolphin selection.

## Compression review and shared completion presentation

Accepted December 2026.

Compression settings retain the complete selected inventory.
The All tab counts every selected image. Encoder-specific tabs count
only eligible images of the corresponding format.

Encoder tabs are derived from the authoritative eligibility results.
They must not be rebuilt unnecessarily when encoder settings change.

Compression Review Changes retains excluded images as inspectable
non-executable records, including their inspection reasons.
Previously excluded images must not prevent eligible images from
proceeding. Newly invalid approval conditions remain blocking.

Back navigation and destination changes preserve inventory accounting.

Actionable Partial Compression entries retain thumbnails and the
same review and Apply availability as Ready entries. Summary counts
distinguish Ready, Partial and excluded images independently.

Qualified SDR fallback warnings identify the affected ancillary
components before approval. Successful Partial derivatives are
reported as successful outputs, not failures.

The review inventory absorbs available vertical space. Show details
retains its natural compact height, and collapsed disclosures consume
no unnecessary space. Compress has no comparison canvases or
preview encoding. Preserve persisted geometry.

Compression uses the shared completion dialog, including:

- Structured outcome counts.
- Operation-specific size statistics and settings.
- Exact successfully published output paths.
- Shared destination actions.
- Expandable diagnostics.
- Copy Report with complete structured report text.
- Shared completion preferences, notifications and sound.

Copy Report respects the destination-visibility preference.
Successful completion does not require redundant explanatory text.
Output filenames should remain individually readable without arbitrary
mid-filename wrapping.

Remaining presentation refinements are tracked in the backlog.

## Metadata preservation disclosures and completion presentation

- Metadata Review MUST distinguish executable derivatives with
  disclosed ancillary losses from blocked operations. Partial is an
  actionable preservation status, not a publication failure.
- Recognized C2PA credential removal MUST be disclosed before Apply.
  Review uses prospective wording; successful completion uses
  past-tense wording describing the actual removal.
- Approved ancillary losses MUST NOT require a second redundant
  confirmation after the shared mandatory review.
- Completion counts MUST reflect actual publication outcomes.
  Successful derivatives with preservation warnings remain successful.
- Completion details and Copy Report MUST retain specific warnings,
  failures, successful output paths and retained-result information.
  Each report section MUST appear once within its respective report.
- Retained-result summaries MUST use correct singular and plural
  wording.
- Metadata Review MUST allocate additional vertical space primarily
  to its changes tree. Technical disclosures MUST remain independently
  expandable without displacing the primary review inventory.
- Shared completion dialogs SHOULD remain compact for small output
  sets and use bounded, scrollable output presentation for large sets.
- Excluded images SHOULD retain meaningful original previews where
  available. A blocked or excluded image MUST NOT display a misleading
  planned derivative preview.

### GPS review space allocation

GPS Review Changes uses a vertical splitter between the image list and
the side-by-side Current and Proposed maps. Small selections receive a
compact image list. Larger selections receive approximately 40 percent
of the available splitter space for the image list, with the remainder
allocated to the maps.

Users can adjust the vertical divider to inspect larger selections without
unnecessary scrolling. Additional changes, output filename, destination
and review action controls remain outside the splitter.

Required C2PA Content Credentials removal is disclosed before Apply Changes,
with explicit confirmation that the original remains unchanged.

GPS settings, review headings, inventory rows, status filters and
summary presentation must use consistent preservation classifications.
Partial entries remain actionable and independently counted.
Unchanged and blocked entries must not inflate the actionable counts.

Review details retain source-specific preservation disclosures.
Classification and warning information remains associated with the
exact approved GPS plan.

### Shared video source inventory and contact sheet previews

Shared video settings display a searchable source inventory with
thumbnails and operation readiness alongside a selected-video
contact sheet.

The contact sheet displays six chronological timestamped frames.
Individual frames can be enlarged. Technical source information
includes dimensions, codec, pixel format, duration, frame rate,
audio streams and available color characteristics.

Inventory and preview panels are resizable, with persisted splitter
positions. Preview generation is asynchronous and bounded.

HDR and logarithmic footage previews are identified as display
approximations rather than authoritative color representations.

Video conversion review identifies the selected encoder and
planned pixel format. Review columns retain readable widths,
with horizontal scrolling when necessary.

Progress dialogs accommodate visible batch accounting labels
and action buttons without clipping.

### Specialized video inventory and frame selection

Extract Video Frame uses the shared video inventory
and six-frame chronological preview.

Selecting a preview frame populates the selected video's
extraction timestamp. Manual entry and explicit Apply to all
remain available.

Individual timestamps are retained independently without
creating a separate editor widget for every selected video.

Automatic thumbnail extraction retains midpoint sampling
and its existing launch behavior.

Create Video Contact Sheet uses the shared searchable
inventory alongside its configurable composed-output preview.

Appearance changes reuse compatible sampled frames.
Sampling changes request new frames.

All specialized workflows retain mandatory Review Changes,
exact approved outputs and protected create-only publication.


## Image Health presentation

The Image Health inspector provides automatic complete inspection,
individual inspection modes and custom check combinations.

The progress bar is visible during inspection and hidden when the
worker finishes. Completed inspection retains elapsed time, throughput
and summary counters.

Problems and warnings exclude unsupported and incompletely inspected
representations. Not fully checked remains a separate filter.

Multiple rows may be selected for rechecking. Eligible extension
corrections can be individually included or excluded through the
result context menu. Review Changes remains mandatory.

Report exports use the kimng-imagehealth filename stem, with CSV,
JSON and HTML extensions. Existing reports are preserved and filename
collisions receive an alternative filename suggestion.

## Image Health

Image Health extends the former filename-extension inspection
workflow into a unified image integrity and diagnostic workflow.

### Inventory and findings

- Preserve incremental results and responsive cancellation.
- Keep damaged, unsupported, incomplete and uninspected
  representations distinguishable.
- An incorrect filename extension does not establish corruption.
- Use "No problems detected" for the clean status.
- Present inspection limitations separately from the primary
  status label.
- Keep detailed evidence available without overwhelming the
  primary image inventory.
- Retain severity distinctions between failures, warnings,
  advisories and incomplete coverage.
- Group equivalent findings without merging unrelated evidence.

### Selection and integration

Metadata Browser supports launching Image Health for eligible
selected images through "Check image health...".

Image Health provides access to technical details and compatible
Metadata Browser workflows.

Preview presentation uses the shared image canvas and thumbnail
infrastructure, with bounded preview generation.

### Collection and reporting

Collection summaries support grouping by directory, format,
camera make and camera model.

Display readable storage sizes while retaining numeric sorting.
Distinguish unavailable observations from actual zero values.

Exported reports retain the applicable diagnostic evidence.
Collection summaries avoid unnecessary export-only formatting.

### Cache controls

Persistent Image Health caching is disabled by default and
controlled through the existing Settings infrastructure.

Distinguish disabled caching from an enabled cache with zero
hits. Cache maintenance must not interfere with active
inspection.

Fresh inspection must remain available.

### Corrections

Filename-extension corrections remain subject to qualification
and review. They change the filename, not image content.

Inspection, warnings and unsupported representations do not
authorize automatic repair, deletion or replacement.

User-visible fingerprinting and archive verification are
outside the implemented F06 scope.

## Image Statistics

The Image Statistics application provides read-only collection analysis
from Dolphin and Metadata Browser.

Initial inspection displays a dedicated progress page with the current
stage, completed-input accounting and elapsed time. The analytical
workspace becomes visible when results are available.

The application uses native Qt widgets, categorized navigation,
aligned collection metrics, grouped overview summaries and interactive
statistical distributions. Overview values link to their image subsets.

Equipment, exposure, technical properties, capture dates, shooting
sessions, geographic coverage, GPX tracks and inspection diagnostics
have dedicated views. Standalone shooting intervals are not presented.

Capture dates support year, month and day grouping. Exposure values
support exact-value and range distributions. Storage by format supports
numerically correct sorting of all columns.

The selected statistical group identifies its image subset. The linked
inventory supports filename, camera, date and directory searching,
sortable columns, visible counts and explicit image selection.

Shared asynchronous previews display the selected image, concise
technical information and collapsible inspection diagnostics.
Short distributions release unnecessary space to the inventory
and preview. Single-directory selections omit the redundant directory
column while retaining accessible full paths.

Metadata Browser and GPS Browser actions appear beneath the inventory
and in its context menu. Specialized actions appear only where
relevant, using direct native buttons rather than single-item menus.
Metadata editing remains accessible through Metadata Browser.

HTML and JSON report export requires an explicit destination and
confirmation that image paths and location metadata will be included.
Existing files must never be overwritten.

Inspection, session recalculation, GPX processing and report publication
run outside the GUI thread. Closing the application cancels outstanding
analysis and preview work before native thread destruction.

Refresh statistics explicitly reinspects the original selection.
Window dimensions are validated against available screen geometry.
Applicable splitter proportions are retained. Close and Cancel use
the established red X presentation with native semantic button roles.

The final F07 interface was accepted in native Dolphin on natacha
on December 15, 2026.


## Image Journey Map

The Image Journey Map follows the established GPS Browser workspace:
image inventory on the left, selected image and information in the
middle, and geographic map on the right.

The collection overview reports mapped images, missing or unavailable
coordinates, locations outside map coverage, inspection failures and
excluded inputs. Unqualified positions are not plotted as valid
locations.

Camera, date, geographic area and location-state filters constrain
the collection. Marker selection links the map to the inventory.
Image selection, capture timeline and map highlighting retain exact
image membership.

Clicking a mapped image centers and zooms the map. Selecting an
unmapped image does not assign a position or move the map to an
invented location. Show all locations restores the collection
overview.

Chronological connections, recorded GPX tracks and camera direction
indicators are distinct presentation options. Capture matching uses
qualified UTC timestamps and the existing GPX interpolation rules.
Elevation presentation preserves recorded segment boundaries and
missing elevation values.

The geographic publication actions are:

- Export geographic data…
- Create journey report…
- Create Photo Story…

Geographic exports require explicit disclosure settings, an exact
destination and Review Changes before Apply. The complete reviewed
geographic inventory remains inspectable through a model-backed
table.

Journey reports reuse the existing gallery publication review.
Photo Story and Image Gallery expose Geographic content… controls
without automatically disclosing previously inspected metadata.

Published geographic content can include location plots, capture
timelines, daily itineraries, location captions, recorded track
statistics and elevation profiles. Multi-page publications link
geographic entries to their corresponding image pages.

Published maps operate offline using Natural Earth country geometry.
They provide geographic context rather than detailed street maps. Source filenames and
other sensitive metadata are controlled separately from image
derivative preparation.


### Geographic map presentation refinements

Native and published maps offer Image previews, Numbered locations
and Simple markers. Image previews use representative thumbnail
stacks with counts indicating group membership.

Native marker selection narrows the image inventory. Double-clicking
a marker zooms toward its location. Show all locations restores the
collection extent.

Published markers open location galleries or grouped location
inventories. Zooming changes geographic grouping and marker
membership. The map provides zoom controls, keyboard navigation,
panning and Show all locations.

Publication configuration groups report details, map and
presentation, privacy and information, and destination. Website
folders use Output directory; archives and geographic export files
use Output file.

The primary review action is Review Changes…. User-facing geographic
terminology favors direct labels such as Place names, Elevation,
GPX track and All displayed images.

## F08 geographic presentation checkpoint

Image Journey Map provides three map marker styles: Image previews,
Numbered locations and Simple markers. The native marker preference
is persistent. Preview stacks represent image groups without
replacing exact membership.

The native map supports linked inventory selection, image previews,
capture navigation and double-click zoom. Show all locations restores
the geographic extent.

Published geographic maps provide offline country-level context,
interactive navigation and expandable location galleries.
They reuse published thumbnails and retain accessible image links.

Publication configuration separates report details, map and
presentation, privacy and information, and destination.
Website folders use Output directory; archives and geographic
export files use Output file.

Use direct terminology such as Place names, Elevation, GPX track,
Approximate locations and Review Changes.

Geographic presentation preferences never independently authorize
disclosure of private coordinates, filenames, dates or GPX tracks.

Successful website publication follows the shared After Report and
completion preferences. Opening a published directory uses the
existing file-manager behavior.


## Performance diagnostics

- Performance diagnostics belong under System information
  in Settings.
- Execution tracing is opt-in. Explain that saved changes
  apply to newly opened KIMng operations.
- Provide direct access to the latest completed report and
  its containing directory.
- Explicit confirmation is required before clearing
  completed reports. Do not remove unrelated files or
  incomplete reports.
- Diagnostic reports MUST distinguish observed intervals,
  cumulative operation time and elapsed time. Do not imply
  that concurrent operations execute sequentially.
- Report contents MUST exclude private image and widget data.
  Diagnostics MUST NOT require changes to processing settings,
  source images, reviewed plans or publication destinations.

## Concurrent execution progress

- Concurrent derivative execution MUST distinguish active
  images from completed images.
- Display the number of actively processing images rather
  than presenting the most recently admitted image as the
  sole current operation.
- Overall progress MUST advance from terminal result counts,
  not reviewed selection indices or worker admission order.
- Sequential execution retains individual image and source
  directory presentation.
- Concurrent completion order MUST NOT change the association
  between an image and its final status.
- Cancellation MUST preserve accurate accounting of published,
  cancelled, failed and unscheduled images.

## Collection analysis layout

- Image Statistics MUST provide a useful minimum preview
  width while retaining adjustable horizontal splitters.
- Switching from compact statistics to longer analysis
  content SHOULD restore sufficient analysis-panel space.
- Loaded GPX statistics MUST be readily visible without
  requiring manual splitter adjustment on first display.
- Persist subsequent user-adjusted splitter geometry.

## Shared visual components and GPS Browser

- Prefer a deliberate visual hierarchy over undifferentiated
  forms and administrative tables.
- Reuse the shared MetricTile component for prominent
  photographic and geographic values where appropriate.
- Metric tiles MUST honor the active Qt palette and fonts.
  Align values with their headings and associated icons.
- Group related controls together with consistent dimensions
  and spacing. Avoid stretching unrelated actions across
  the entire available panel.
- GPS Browser inspection utilities occupy the left column;
  location editing and privacy commands occupy the right.
- GPS privacy uses a native command menu with independently
  enabled Reduce GPS accuracy and Remove GPS metadata actions.
- Preserve contextual Add/Edit GPS location behavior and
  mandatory Review Changes.
- Omit redundant panel headings, zero-count categories and
  unnecessary navigation instructions.
- Keep complete recorded metadata accessible through Details.
- Map attribution MUST remain visible, readable and linked
  to the applicable copyright information.

## Metadata compliance presentation

- Launch compliance auditing from Metadata Browser.
- Reuse shared metric tiles for concise result accounting.
- Distinguish passed, failed, missing, conflicting and
  uninspectable results.
- Provide per-image findings and explicit result filtering.
- Export reports with profile identity and audit completeness.
- Keep correction proposals separate from read-only auditing.

### Metadata profile management

Settings > Metadata > Profiles is the single metadata profile manager.
The manager exposes a named profile, a metadata field and optional value
table, and profile and field editing controls. Built-in collections may
be duplicated for customization.

Operation choices belong in the consuming action dialog. The metadata
compliance dialog selects a profile independently of the audit operation.
Settings does not select a globally active profile or configure destructive
metadata behavior.

### Shared read-only information presentation

Use the Metadata Browser Overview as the visual reference for
read-only information surfaces.

- Give actual values greater visual emphasis than field names.
- Use the active Qt palette, alternate-base surfaces, subtle midlight
  borders, six-pixel corner radii and consistent internal spacing.
- Use the shared MetricTile for prominent metrics and counts.
- Preserve selectable text, keyboard navigation and accessible labels.
- Preserve existing functional status colors and diagnostic links.
- Use responsive layouts appropriate to the available width.
- Keep dense tables, technical metadata, long diagnostic reports and
  editable controls in their established native representations.
- Avoid repeated headings, nested decorative cards and unnecessary
  information buttons.

## Native desktop presentation and reusable inspection controls

- Use existing PySide6 widgets, platform styles, palette roles,
  fonts, native layouts and standard dialog roles.
- Reuse shared information captions, values, metric tiles and
  filter controls before introducing another presentation helper.
- Align metric values with heading text. Icons occupy a separate
  column and must not displace the value independently.
- Keep ordinary data selectable. Use explicit native actions for
  filtering instead of formatting values as hyperlinks.
- Size controls for their contents. Available window width should
  benefit inventories, previews, maps and information displays.
- Use concise status categories. Preserve complete technical
  reasons in inspectors and diagnostic disclosures.
- Respect the active measurement preference. Geographic grid
  choices describe approximate cell width using the word across.
- Represent geographic reduction with the actual grid cell.
  Do not imply a guaranteed anonymity radius.
- Reuse saved geometry and splitter infrastructure. Keep settings
  independent between workflows with different layouts.
- Distinguish saved inspection checks from reusable metadata
  field collections. Profile evaluation requires explicit selection.
- Keep shared widgets independent of KDE-specific installation
  paths and window-manager behavior. Provide appropriate Qt
  fallbacks when desktop theme icons are unavailable.

## Native desktop implementation policy

Use the active desktop's Qt widget rendering, layout metrics,
palette, fonts, focus indicators and dialog button ordering.

Before adding presentation code, inspect the existing owners:

- kim_ui.py for information presentation, typography, validation
  and metric tiles.
- kim_dialog_buttons.py for standard actions and workflow icons.
- kim_review_ui.py for geometry, splitters, table controls,
  destinations and review behavior.
- kim_photo_selection.py for shared image inventories and previews.

Use information_heading for application headings and emphasized
controls. Use information_caption for secondary guidance.
Use information_warning for readable inline validation.
Keep meaningful warning text visible without relying on color.

Avoid fixed text heights, pixel font overrides, manual button
ordering and duplicated application stylesheets.

Artwork, document previews, geographic overlays and published
content retain their content-specific presentation. Their
application controls follow the active desktop.

Preserve explicit workflow signal connections, review gates,
source qualification and publication safeguards during UI changes.

Test native dialogs at ordinary and enlarged desktop font sizes.
Verify keyboard navigation, light and dark palettes, narrow
windows and restored splitter positions.

## GPS precision controls and profile editing checkpoint

- Group GPS precision controls directly above the map using native Qt
  layouts. Explain approximate grid-cell width and retain “across” in the
  selected measurement system.
- Routine geographic loading messages must not resize the map viewport.
  Retain actionable failures, Retry and disabled-map guidance.
- GPS review initially selects a ready image when available. Blocked images
  show no output and unchanged locations rather than implying GPS removal.
  Back returns to settings without publishing.
- Place Edit selected images beneath the Editor image selection. Keep the
  action visible and disable it when the selection is insufficient.
- Edit profile opens the selected collection in central Settings. Built-in
  collections use the existing copy-profile flow. Do not add a competing
  profile editor or read-only viewer.

## Batch metadata profile checkpoint

- Place New profile beside Edit profile. Both use central Settings.
- Keep profile and operation selectors compact.
- Keep field text boxes visible. Leave unchanged excludes a field;
  Fill empty or Replace enables its input.
- Use one field column at normal dialog width and two when sufficient
  width is available. Preserve values and operations while resizing.
- Show exact EXIF Artist separately from common Creator fields.
- Avoid separate per-field Details dialogs in the batch form.

## Accepted interaction corrections

- Flip Vertically mirrors top to bottom. Flop Horizontally mirrors
  left to right. Use these labels in bulk and per-image controls.
- Transformation inventories must keep action controls readable at
  normal window sizes without clipping.
- Compress Review Changes emphasizes the file inventory, exact
  destinations, encoding settings, and size statistics.
- Recipe validation errors appear inline with actionable guidance.
  Edit Recipe uses the shared colored action icons.
- Privacy inspection is read-only. Remove All Metadata and GPS
  operations use existing qualified workflows. Numeric rectangle
  entry is not a supported privacy interface.
- The public CLI retains its existing help. The separate explain
  command and config explain are not supported.


## December 27, 2026: Accepted responsive review behavior

- Video Contact Sheet connects preview readiness before requesting
  cached or newly generated previews. Valid cached previews must
  enable Apply Changes. Pending or invalid previews must not
  authorize execution.
- Compression reports progress incrementally and supports
  cancellation before inspecting unvisited sources.
- Parallel Resize inspection preserves inventory order, dimensions,
  eligibility and preservation disclosures.
- Samsung GPS Reduce displays Partial for authorized MCCData
  removal. GPS Apply retains the qualified input trailer.
- First paint, usable preview and actionable review are distinct
  responsiveness milestones.


### Preservation disclosures for video and dependent thumbnails

Video Convert review identifies omitted auxiliary stream kinds and
recognizable container tags, including attached pictures. Ordinary
Video Convert retains supported audio streams.

Remove Audio supports creating a silent derivative with explicitly
reviewed auxiliary stream omissions. Settings and Review Changes
display concise omission warnings in a separate word-wrapped panel
outside the table, keep `Status` rightmost with concise `Action`
labels, and list exact omitted stream identifiers, retained attached
pictures, and primary video stream-copy behavior in `Details`.
Apply authorizes the exact reviewed derivative and approved omissions.
Completion must not claim full preservation when auxiliary streams
were omitted.

Unsupported codec and container combinations stay blocked in review. Qualified orthogonal transformations of dependent-thumbnail
MPF files retain the existing preservation classification and display
the accompanying preservation disclosure.

### Shared review presentation and destination recovery

Compatible review tables reuse adaptive column sizing and persisted
column widths. Status remains compact and rightmost. Filename and
destination columns receive available space where applicable.

Large grouped Details sections retain exact counts and distinct
reasons, display bounded source examples and disclose the number
of additional affected items.

Destination changes refresh Resize summary counts and invalidate
stale approval. Restoring a valid destination restores Apply only
when the current reviewed plan is valid and ready.

PDF Pages, PDF Extract and video review retain the selected
destination across navigation and recover correctly from failed
destination validation.

Visible-row thumbnail scheduling remains bounded. Scrolling back
to previously visited rows rebinds their thumbnail requests.

Video omission warnings remain outside review tables. Shared warning
aggregation distinguishes copied video from re-encoded video.

Native acceptance on December 30, 2026 covered Resize destination
recovery and execution, conversion review geometry and thumbnail
scrolling, PDF Pages and PDF Extract destination recovery, and GPS
unit preference persistence.

## Integrated collection-analysis presentation

Image Statistics, Image Health and Image Journey retain independent
Dolphin entry points and consistent interactions wherever their
responsibilities overlap.

### Cross-tool navigation

Use compatible inventory buttons and context-menu actions to launch
related collection tools with selected images.

Never silently substitute the entire collection for an empty
selection. Preserve existing Metadata Browser and map actions.

### Progressive presentation

Present available inspection results while background work continues.
Keep read-only filtering, sorting, selection and previews responsive.

Use consistent elapsed-time, throughput and estimated-completion
presentation. Distinguish inspected, admitted and excluded images
where applicable.

Provisional analysis identifies the subset represented by the current
snapshot. Completed inspection replaces provisional presentation.
Cancelled inspection must remain distinguishable from complete results.

Preserve active analytical groups, filters, sorting and preview
continuity as results arrive. Bound refresh frequency and pending
result delivery. Avoid unnecessary preview requests.

### Health analytical workspace

Use persistent left-hand navigation, an analytical distribution above
the image inventory, and specialized image findings and preview
details below it.

Overview presents collection totals first, followed by frequent
semantic findings ranked by affected-image count. Overview retains
its authored ordering rather than interactive alphabetical sorting.

Equipment contains Camera manufacturer and Camera model.

Collection contains Image format and conditional Directory navigation.
Directory is shown only when the inspected collection spans multiple
parent directories.

Inspection contains Recurring findings, Inspection coverage and
Processing performance.

Do not provide dedicated Recorded software or Camera and software
navigation.

### Analytical tables

Use the shared distribution model and native percentage-bar delegate.
Display the percentage inside its bar, without a redundant adjacent
percentage column.

Right-align numeric values and sort using underlying numeric values
rather than formatted strings.

Size descriptive columns to accommodate their contents. Preserve wider
user adjustments during progressive updates. Allow the analytical
area and navigation pane to be resized and persist their geometry.

Selecting an analytical group filters the inventory to its exact
image membership. Clear collection filter removes that restriction.
Changing analytical views clears the previous analytical selection.

Distinguish affected-image counts from repeated findings and overlapping
categories. Explain limited individual inspection coverage separately
from the overall Not fully checked status.

Preserve specialized Health findings, severity, correction eligibility
and mandatory correction review. Do not authorize corrections from
incomplete inspection.

## Web Export, video timestamps and collection presentation

### Web Export dialog sequence

Web Export follows the mandatory two-stage derivative workflow:

1. Settings: existing recipe summary, Edit Recipe, image inventory,
   Original/Planned comparison and destination controls.
2. Review Changes: shared image review presentation, exact output
   inventory, Original/Planned comparison, destination controls,
   warnings, status and final approval buttons.

The Settings action is Review Changes. The final review action is
Apply Changes. Recipe editing belongs to Settings, not final approval.

Back, Cancel and ordinary window closure in the final review return
to Settings without publishing outputs. Cancel in Settings exits the
workflow. Destination changes must be reflected in the reviewed plan.

Do not substitute a bare confirmation table or a bespoke encoder
configuration dialog for the established image review interface.

The comparison and inventory use a responsive vertical splitter.
Preserve usable preview and inventory space, readable image labels
and persisted geometry. Planned preview labels disclose verified
dimensions, format and encoded size where available.

### Extract Video Frame

Present timestamps using HH:MM:SS with fractional seconds when
necessary. Internal numeric values must not dictate the visible
timestamp format.

Each selected video retains its own timestamp and duration-specific
range. Preview frame selection updates the corresponding timestamp.
The duration boundary is exclusive.

Hide Apply to all for a single video. For multiple videos, enable
Apply to all only when the selected timestamp is valid for the entire
selection. Validate the entire selection before assigning the value.

Review Changes remains mandatory before frame extraction.

### Image Statistics Overview

Overview labels, values and associated filter buttons use consistent
vertical alignment and row spacing. Wrapped values must remain
readable, and empty categories must not disappear solely because
they have no associated members.

### Image Health and GPS presentation

Distinguish qualified decoder warnings from failed decoding and
damaged images. Keep detailed diagnostics available without
overstating the severity of a known warning.

Read-only GPS Viewer admission is independent of executable editing
limits. Large inventories must retain responsive selection,
progressive presentation and cancellation.
