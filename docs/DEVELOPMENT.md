
# KIMng Development Guide

KIMng is a KDE Plasma 6 Dolphin service-menu extension for image and video processing. The original collection of standalone Bash scripts has been consolidated into a single executable, `src/bin/kim_all`.

The original scripts are retained in the repository for historical reference. All current Dolphin menu actions use `kim_all`.

This document covers the project structure, development conventions, testing, and the behavior that should be preserved when modifying KIMng.

## Repository Structure

| Path | Purpose |
|---|---|
| `src/bin/kim_all` | Main executable containing image and video processing functions. |
| `src/kim_*.desktop.in` | 12 KDE Dolphin service-menu definitions containing 94 executable static actions and 5 desktop separator blocks (8 separator references). |
| `src/gallery/` | Legacy gallery templates. The newer Gallery Publishing workflow uses the dedicated story editor, publication renderer, and publisher modules. |
| `tests/run.py` | Test runner. |
| `tests/support.py`, `tests/adapter.py` | Shared test fixtures and helpers. |
| `tests/test_*.py` | Unit and integration tests. |
| `install.sh`, `uninstall.sh` | Installation and removal scripts. |
| `install_inventory.sh` | Shared authoritative runtime, menu and retirement inventory. |
| `tools/build_manual.py` | Build or verify generated HTML reference pages. |
| `tools/extract_messages.py` | Rebuild or verify the English gettext template. |
| `po/` | English gettext message template and localization infrastructure. |
| `docs/` | User documentation and HTML User Guide. |
| `docs/archive/upstream/` | Archived documentation from earlier versions. |

`README.md` provides the project overview, and `INSTALL.md` covers installation and removal.

The `docs/` directory contains additional references:

- `ACTIONS.md` - Complete Dolphin menu and action inventory.
- `commandconfig.md` - detailed descriptions of KIMng functionality, command-line options and configuration.
- `FORMATS.md` - Supported image and video formats.
- `RECIPES.md` - The Recipes submenu, editor, step definitions, preflight and derivative-only outputs.
- `index.html` - HTML User Guide with CSS styling (`work.css`).
- `reference/` - Generated HTML pages from the Markdown sources; never edit generated pages directly.

## Recipe Architecture

The Recipes subsystem extends KIMng's Dolphin photo workflows with ordered, versioned JSON definitions and a Qt editor and runner. Files in `src/bin/` include `kim_recipe_core.py`, `kim_recipe_image.py`, `kim_recipe_dialog.py`, `kim_recipe_run.py`, and `kim_recipe_menu.py`; the shipped definitions are kept under `src/recipes/`.

The Recipes submenu has two static entries, Run a recipe… and Recipe editor…; only user recipes assigned to Root get direct runtime-generated Dolphin shortcuts. Built-in, Root, named folders and Unfiled are selection groups in the Qt runner/editor. The run dialog validates each selected input before allowing execution. Steps can be disabled without removing them. PSD inputs that cannot produce a valid output format raise a preflight problem instead of selecting an encoder implicitly.

**Safety contract:** Recipes publish derivatives only, never overwrite selected source images, and must guard against output filename collisions. Costly source inspection and capability probes run in workers instead of blocking the Qt GUI thread. Stale preflight results must not revive invalidated plans; repair opens the editor using a completion signal rather than nesting another editor exec() loop. Standalone editor-to-run handoffs retain their existing modal dialog behavior and selected images. Cancellation or failed publication must never be presented as success.

See [RECIPES.md](RECIPES.md) for user-facing behavior and [ACTIONS.md](ACTIONS.md) for service-menu entry points.

## Metadata inspection and change planning

KIMng has separate metadata inspection, comparison,
planning, and operational GPS components.

`src/bin/kim_metadata_browser.py` provides read-only
browsing and two-image comparison, supported by
`kim_metadata_compare.py`, `kim_metadata_reader.py`,
and `kim_metadata_sources.py`.

Inspection preserves source provenance, duplicate tags,
structured values, XMP language representations, and
associated sidecars. The default display priority is
embedded XMP, XMP sidecar, IPTC-IIM, then EXIF.
Preferred representations and alternatives remain
distinguishable. Read-only inspection must preserve
image bytes and filesystem timestamps.

`src/bin/kim_metadata_editor.py` is currently a read-only
metadata change planner. Individual and batch drafts
distinguish Leave unchanged, Fill empty, Replace, and Clear.
Proposals explicitly identify source representations and
languages instead of silently redirecting edits.

The Editor does not currently write metadata or sidecars.
It must preserve pending drafts when opening the shared
compact GPS field map or preparing a GPS proposal.
Browser and Editor field controls use `show_field_map()`
for View on map and can offer Edit GPS or Add GPS where
supported. These controls do not activate metadata writing.

Implementing metadata writing requires separate approval,
combined Review Changes, validation, transaction and
rollback protection, and safe RAW/sidecar handling.


### Operational GPS architecture

The standalone GPS implementation is separate from the
general read-only Metadata Editor.

- `kim_location.py` validates GPS input, performs protected
  metadata inspection, builds reviewed plans, stages
  metadata changes and validates resulting metadata.
- `kim_location_dialog.py` implements GPS viewing,
  location-source selection, per-image map proposals,
  optional advanced GPS fields and comparison review.
- `kim_location_map.py` provides shared map rendering,
  tile loading, coordinate projection, selection and
  navigation.
- `kim_location_ui.py` supplies shared GPS descriptions,
  measurement conversions, metadata presentation and
  operation-status helpers.
- `kim_all` dispatches the location operation, obtains the
  settings and reviewed plan, and controls publication.

The standalone map editor stores proposals in an
`image_drafts` mapping keyed by selected source path.
Each draft carries the proposed coordinates and optional
altitude, image direction and direction reference.

Existing recorded coordinates are inspection data, not
implicit proposed changes. Undrafted images must not
generate GPS write arguments or derivative publication
targets. Selecting an image must not reuse another image's
proposed coordinates.

Altitude is stored internally in metres, independently of
the displayed measurement units. Direction references
distinguish true north and magnetic north.

The dedicated comparison review presents Current and
Proposed locations, the action inventory, additional
metadata changes, and the exact planned destination.
Returning from review restores the settings proposals.

Map projection and inverse projection must agree for
positive and negative coordinates, including positions
near the antimeridian. Display maps reset to a local zoom
when the displayed coordinates change.

### GPS source integrity

GPS inspection opens a protected source descriptor using
`O_NOATIME`. ExifTool receives that descriptor through its
supported stdin interface. Reopening `/proc/self/fd`
can lose the protected open-file description and must not
be substituted for the verified stdin mechanism.

GPS staging makes a protected working copy and modifies
the staging file rather than passing the original source
to an ordinary metadata-writing operation.

Source-integrity tests compare SHA-256, file size,
`atime_ns`, `mtime_ns` and `ctime_ns`. They use disposable
fixtures outside the active repository directory but on
the same filesystem.

Do not restore timestamps to make a failed integrity test
pass. External file access must be distinguished from
reads performed by the application.

## Image publication and review

Image transformations, standalone Crop, Recipes, PDF
publication, and Gallery Publishing use their applicable
planning and publication paths.

Derivative-producing operations must protect selected
originals and present their exact planned filenames,
directories, source identities, warnings, and blocked
items before publication.

When execution is bound to an approved immutable plan,
late destination collisions must block output rather than
silently change the approved filename. Cancellation and
atomic publication protections must be preserved.

Gallery Publishing uses:

- `kim_gallery_chooser.py`
- `kim_photo_story_dialog.py`
- `kim_photo_story_preview.py`
  - Renders local preview pages for the Photo story editor; it is not a separate Dolphin action.
- `kim_story_publication.py`
- `kim_story_publish.py`
- `kim_gallery_viewer.py`

It supports image and narrative content, sections,
single-page and multiple-page HTML output, and local
folder or ZIP publication. Generated pages, images,
and viewer assets belong in the reviewed output inventory.

The older `gallery` command remains a separate legacy
dispatcher route.



### Gallery rendering and image viewer

The Photo story publication model records image quality
settings and separate display-image and thumbnail paths.

`kim_story_publication.py` resolves the requested image
quality, validates publication data and renders the static
website. Display-image quality is independent of thumbnail
quality.

The thumbnail derivatives are included in the planned
publication inventory. The HTML image grid references
the thumbnails, while the viewer references the larger
display images.

`kim_gallery_viewer.py` provides the self-contained
browser viewer, including image navigation, zoom,
panning, touch input and keyboard controls.

The preview and final publication should use consistent
layout and asset references. Generated folder and ZIP
publications must contain the complete set of referenced
assets and preserve relative links.

## Dolphin Service Menus

KIMng uses 12 KDE service-menu definitions in `src/`, representing eight image-related and four video-related submenu categories. These menus call the `kim_all` executable with an action name, optional arguments, and the files selected in Dolphin.

For example:

```sh
kim_all compress --recommended -- %F
```

The `%F` placeholder supplies the selected file paths. The `--` separator marks the end of command options so filenames beginning with a hyphen are handled correctly.

The service-menu definitions use KDE's `Type=Service`, `X-KDE-ServiceTypes=KonqPopupMenu/Plugin`, `X-KDE-Protocol=file`, and `X-KDE-Submenu` entries.

When modifying menu actions:

- Preserve existing action IDs and command arguments unless intentionally changing their behavior.
- Use Bash arrays to handle filenames containing spaces or special characters.
- Keep MIME type restrictions appropriate for the selected action.
- Update the action reference and translations when menu labels or arguments change.

The installer replaces the `kim_all` command in each menu with the absolute path to the installed executable.

The dispatcher's command-line help is maintained in `src/bin/kim_all` and should remain consistent with the documented options.

See [ACTIONS.md](ACTIONS.md) for the complete menu definitions and [commandconfig.md](commandconfig.md) for command-line arguments.

## Embedded User Guide rendering

`src/bin/kim_manual_viewer.py` provides the shared manual-viewing
implementation used by the standalone User Guide and the Settings
dialog. `src/bin/kim_settings_dialog.py` embeds the installed
`docs/index.html` using `PySide6.QtWebEngineWidgets.QWebEngineView`.

Preserve shared navigation behavior, local documentation paths,
fragment links and browser fallbacks when modifying either entry point.
The binding is optional for general KIMng operation but required for
the full HTML guide inside Settings/About.

For Ubuntu or Debian, the package is
`python3-pyside6.qtwebenginewidgets`. The Qt WebEngine runtime
libraries alone do not provide the Python import. `install.sh`
checks `from PySide6.QtWebEngineWidgets import QWebEngineView`
and reports the missing optional dependency.

The guide opens from a local file URL, so installed CSS, illustrations,
and reference pages must retain their relative paths. The application
keeps an external-browser action and a limited Markdown fallback.

When modifying this tab, keep the status label hidden during successful
HTML rendering and give the WebEngine widget the available vertical
space. Restore a status message only for fallback or missing-file
conditions. Do not disable HTML rendering merely because the process
has SSH environment variables.

### Service-menu executable permissions

KIMng installs its Dolphin service-menu `.desktop` files with
permissions `0755`. Dolphin requires these files to be authorized
for execution in the supported KDE environment. Changing them to
`0644` causes authorization failures.

`install.sh` and dynamic recipe-menu generation must preserve
the installed permissions. Do not confuse executable KDE service
menus with ordinary nonexecutable desktop data files.

## Runtime Dependencies and Format Support

KIMng uses Bash and common command-line utilities, along with:

- **ImageMagick 7:** Image processing, format conversion, galleries, and related operations.
- **ExifTool:** Metadata, timestamps, and copyright information.
- **FFmpeg and ffprobe:** Video processing and media inspection.
- **KDialog and qdbus:** KDE dialogs, progress reporting, and cancellation.

Specific operations may also require optional image encoders, format delegates, ICC profiles, `xdg-open`, email clients, or `setsid`. Installation from source uses the Python-based desktop-template renderer in `install.sh`; `intltool-merge` is not required.

KIMng checks for required tools and probes optional format support where appropriate. An image extension alone does not guarantee that the installed ImageMagick build can read or write that format.

Missing encoders or unsupported formats should produce an error rather than silently substituting another format.

See [FORMATS.md](FORMATS.md) for details about supported formats and dependencies.

## Configuration

The user-facing entry point is **Actions → KIMng - Settings/About → Settings** in Dolphin. `src/bin/kim_settings_dialog.py` validates and atomically writes preferences to `${XDG_CONFIG_HOME:-$HOME/.config}/kimng/settings.conf`.

`kimng_load_user_settings()` in `src/bin/kim_all` reads supported `KEY=value` data without executing the file. Persisted settings include `KIM_POLICY`, `KIM_NAME_AFFIX_POSITION`, 21 allowlisted `KIM_AFFIX_*` labels, three web-export quality values (default 95), and three copyright fields. Labels are validated as 1–32 ASCII filename-safe characters. `affixed_filename()` resolves configured labels centrally, including compound GPS/AI and timestamped video frame names. The Output Filenames Settings tab provides editable labels, previews and Restore Defaults. User-chosen output names and Rename Images are unaffected. Explicit environment variables take precedence. `KIM_WEB_FORMAT` and `KIM_WEB_COLOR_MODE` are environment-only, not saved by Settings.

The saved location preferences include `KIM_LOCATION_UNITS` and `KIM_LOCATION_ONLINE_MAPS`. These are normal Settings preferences rather than shell-environment overrides. The Metadata tab uses `QSettings("KIMng", "MetadataTools")` for metadata-source priority and display preferences, separately from `settings.conf`.

`KIM_POLICY` accepts `create` or `prompt`. `choose_output_mode()` implements the Create/Overwrite choice and the second overwrite warning. `confirm_inplace_overwrite()` handles operations that require original-file modification. No setting silently authorizes replacement. See [Configuration and Defaults](commandconfig.md#configuration-and-defaults).

## File Safety and Error Handling

KIMng processes files that may be irreplaceable. Changes to image and video actions must preserve the following behavior:

1. **File paths:** Treat selected filenames as untrusted input. Use Bash arrays and `--` separators. Check symbolic links and file aliases where appropriate. Spaces and Unicode are supported; filenames containing carriage returns or line feeds are rejected by operations that cannot safely process them.

2. **Temporary files:** Never write generated output directly to an original or final destination. Use `tmp_for_target()` to create temporary output on the destination filesystem, and validate the result before moving it into place.

3. **Publishing results:** `commit_tmp_to_target()` handles creating or overwriting output files. Create mode refuses to replace occupied paths, including symlinks. Overwriting must be explicitly authorized and use the supported atomic replacement mechanism rather than copying or truncating the destination.

4. **Atomic replacement:** On supported local filesystems, completed files are moved into place atomically. This prevents users from seeing partially written output, but it does not guarantee durability after a system crash or protect against changes made by other programs.

5. **Cleanup:** Remove only temporary files, directories, and child processes created by the current operation. Failed operations must preserve existing destination files and selected sources.

6. **Cancellation:** Use `progress_cancelled()` to detect cancellation. Missing, failed, or malformed D-Bus responses must be handled safely. Check cancellation before publishing results and before continuing with later files in a batch.

7. **Output validation:** Check that generated files contain valid results, not merely that a command returned successfully. Depending on the operation, this includes verifying format, dimensions, image frames, PDF pages, video streams, timestamps, color profiles, or metadata.

8. **Metadata and timestamps:** Preserve each action's documented behavior. Rotation preserves the original modification time; other transformations and metadata operations have their own rules. Do not apply metadata or timestamp restoration indiscriminately.

See [File Publication and Cancellation](#file-publication-and-cancellation) below for the implementation details and limitations.

## Shared Helper Functions

Several functions in `src/bin/kim_all` provide common behavior across multiple actions.

### File selection

`collect_valid_files()` validates regular-file selections for actions using line-based file lists.

Publication, date, and rename operations perform additional checks involving canonical paths, file identity, and symbolic links.

### Temporary files and publication

`tmp_for_target()` creates a temporary staging directory beside the intended destination and returns a path for generated output.

`register_stage_dir()` and `cleanup_stages()` track temporary directories created by the current operation.

`commit_tmp_to_target()` moves validated output into place using the selected create or authorized overwrite policy.

`commit_tmp_to_target()` is used for publishing validated outputs. `atomic_overwrite_file()` is also defined in the dispatcher; current actions use `tmp_for_target()` and `commit_tmp_to_target()`.

### Progress and cancellation

The following functions manage KDialog progress reporting:

- `progress_open()`
- `progress_label()`
- `progress_value()`
- `progress_cancelled()`
- `progress_close()`

They manage the dialog's D-Bus service and object-path references.

### Video processing

Video helpers inspect files using `ffprobe`, execute FFmpeg operations, monitor progress, and manage cancellation.

Process cleanup is restricted to child processes started by the current KIMng operation.

These shared functions affect multiple actions. Changes should be tested against the operations that depend on them.

## Action Behavior

Different KIMng actions have different file-handling requirements.

### Image transformations

Resizing, compression, and conversion generate and validate output before publishing it. Most support creating new files or explicitly authorized overwriting.

Rotation and EXIF auto-orientation support Create or explicitly authorized Overwrite where applicable. Horizontal and vertical Flip always publish separate reviewed copies and never replace selected originals.

### Metadata and dates

Metadata operations use ExifTool where appropriate, alongside native PNG, JPEG/WebP and GIF metadata engines and TIFF/ISOBMFF verification helpers. Result checks preserve image pixels, color profiles, permissions, and modification times where supported. Selective GPS removal targets recognized coordinate tags. Selective AI removal targets recognized IPTC AI prompt and system tags and removes `DigitalSourceType` only for recognized AI classifications. Neither selective mode guarantees removal of all related information; unrecognized generator-specific fields and signed C2PA / Content Credentials may remain.

Date synchronization supports separate operations for filesystem timestamps and embedded image metadata. Before a direct original-file mtime update, the selected source's link count, device and inode are checked to detect unexpected path replacement. The create-copy path must not explicitly restore atime on the selected original. Camera-time shifting changes wall-clock date tags, not timezone interpretation; subsecond and timezone-offset metadata follow the documented per-action contract.

### Web export

Web export always creates separate output files. By default, it uses ICC-managed conversion to sRGB for web compatibility. It refuses animated APNG rather than allowing an ImageMagick decoder to flatten the animation silently; nonanimated PNG remains supported. Conversion retains a dedicated APNG/FFmpeg backend path with frame and timing checks. Backend paths must not be confused with unconditionally enabled interactive support.

### Video processing

Video utilities create separate outputs. Video transcoding can replace an existing file only when authorized.

Slideshow generation always creates a separate output file.

### Renaming

Rename operations use filesystem move or copy behavior. They check the complete batch for naming conflicts before making changes and avoid unintentionally replacing existing files.

Renaming does not use the same publication mechanism as image transformations.

### Special image formats

Not every image is a single-frame RGB image. Animated images, multipage documents, RAW formats, layered files, vector graphics, PDFs, and HDR images may require different processing or may be unsupported by particular actions.

Format-specific validation is important when modifying conversion and transformation functions. In particular, ImageMagick can identify some animated APNG inputs as a single PNG frame. Conversion has a dedicated APNG/FFmpeg backend path, while Resize and Web Export must refuse animated APNG rather than relying on a misleading one-frame decoder result. Preserve any existing animation/ICC checks unless a targeted regression demonstrates they need changing.

## Adding or Modifying Actions

Most KIMng functionality is implemented as action functions in `src/bin/kim_all`. Dolphin invokes these functions through the service-menu definitions in `src/`.

When adding or changing an action:

1. Identify the relevant function and its command-line arguments.
2. Check the supported input formats, output naming, and existing file-handling behavior.
3. Reuse the existing helpers for file validation, temporary files, progress reporting, and cancellation.
4. Add or update tests for the intended behavior, including error handling and preservation of existing files.
5. Update the corresponding service-menu definition, translations, CLI help, and documentation when necessary.

Test changes against temporary files rather than personal images or videos.

See [ACTIONS.md](ACTIONS.md) for the menu-action inventory and [commandconfig.md](commandconfig.md) for dispatcher arguments.

## Testing

For required tools and installation instructions, see [INSTALL.md](../INSTALL.md). Tests requiring optional image formats or video codecs may be skipped when those capabilities are unavailable.

KIMng uses Python's `unittest` framework, with a custom test runner in `tests/run.py`.

Regression coverage includes processing functions, file preservation, error handling, cancellation, installation, output authorization, and source/destination aliases. Overwrite tests simulate both dialog confirmations using the isolated `Workspace`. The APNG validation cases use animated fixtures when FFmpeg is available.

Run an individual test module while developing:

```sh
python3 -B tests/run.py --pattern test_resize.py
```

Run the full test suite:

```sh
python3 -B tests/run.py
```

Tests use temporary directories and generated media files. Some tests run ImageMagick, ExifTool, or FFmpeg directly, while others use controlled command adapters to simulate failures.

Before submitting changes, check Bash syntax and run ShellCheck:

```sh
bash -n src/bin/kim_all install.sh uninstall.sh
shellcheck --exclude=SC2015 src/bin/kim_all install.sh uninstall.sh
git --no-pager diff --check
```

Installer tests should use temporary installation directories and isolated HOME/XDG settings rather than modifying the active Dolphin installation.

The installation inventory is shared by the installer and uninstaller. Adding a runtime dependency, Python module, menu template or offline documentation asset requires an inventory review. Run the independent inventory tests with:

    python3 -B tests/test_installation_inventory.py -v

These tests check packaging completeness, destination uniqueness, file modes, internal Python imports and retired-file exclusions. The installation lifecycle tests additionally exercise upgrades, interruption recovery, unsafe symlinks, unrelated-file preservation and repeated installation and removal.

KDE service menus use `Type=Service`, which may not be handled correctly by generic desktop-entry validators. Use the project's KDE-specific menu tests for structural validation.

Automated menu tests verify definitions and command arguments, but actual menu display and interaction should also be tested in Dolphin.


### Focused GPS regression tests

Run the relevant GPS tests from the repository root.

    export QT_QPA_PLATFORM=offscreen
    export PYTHONPATH="$PWD/src/bin:$PWD/tests"

    python3 -m unittest -v test_gps_source_io
    python3 -m unittest -v test_gps_ui_corrections
    python3 -m unittest -v test_metadata_gps_field_actions
    python3 -m unittest -v test_metadata_gps_formats
    python3 -m unittest -v test_acceptance_toolkit

Coverage includes independent map drafts, untouched
sources, optional altitude and direction, coordinate
projection, map zoom behavior, protected metadata
inspection, reviewed destinations, cancellation and
metadata publication.

Offscreen Qt tests do not replace live testing in Dolphin.

### GitHub fast CI

The fast workflow in `.github/workflows/ci.yaml` runs
Bash syntax checks, ShellCheck, Python syntax checks,
Dolphin UI and acceptance contracts, and selected critical
overwrite and APNG regressions.

A successful fast CI run does not indicate that every
optional-format, graphical, source-integrity or integration
test has run. Use the relevant focused tests during
development and the complete regression suite for release
verification.

## Installation and Release Testing

The installation scripts support user, system-wide, and custom installation directories.

The installer copies the KIMng executable, supporting resources, and Dolphin service menus. Running it again updates an existing installation.

The uninstaller removes recognized KIMng-owned files and leaves unrelated files in place.

Installation updates are performed one file at a time. An interrupted installation can be completed by running `install.sh` again.

Before preparing a release:

1. Run the complete test suite and static checks.
2. Verify all 12 Dolphin service-menu definitions, 94 executable static actions, and 5 separator blocks against the current source.
3. Test installation, upgrading, and uninstallation using temporary directories.
4. Test the menus in Dolphin on a supported KDE Plasma system.
5. Review the installation instructions and user documentation.

See [INSTALL.md](../INSTALL.md) for installation options.

## Contributions and Translations

Contributions should include a description of the change, relevant tests, and enough information to reproduce any bugs being fixed.

Changes to file-processing operations should explain how existing source and destination files are preserved, particularly when error handling or overwriting is involved.

Preserve historical author notices and GPL license headers.

Translations are maintained in `po/` using the Python extraction tool and GNU gettext utilities (`xgettext`, `msgcat`, and `msgfmt`). When changing menu labels or other translated text, update the relevant translation sources and keep message identifiers consistent.

For the project's origins and earlier contributors, see [Project history](../README.md#project-history). More detailed upstream material remains in the source repository under `docs/archive/upstream/` and is not bundled with the offline User Guide.

## File Publication and Cancellation

### Staging and publication

Generated media is first written to invocation-owned staging on the destination filesystem. The action checks the producer result and validates the staged artifact before publication. Create-new publication uses a no-clobber operation. Authorized replacement uses atomic replacement on supported local Linux filesystems. A failed rename is not followed by a destructive copy-over fallback.

This provides atomic visibility for supported local filesystem operations; it is not a promise of crash durability. Directory-entry and file contents are not necessarily forced to stable storage. KIMng’s cooperative locking does not protect against every unrelated external writer. A non-cooperating program can still race with an operation or alter a target after it is published.

Destination symlinks and ambiguous source/destination aliases are rejected where following them could change the object being processed. Safely resolved symlinked parent directories are allowed. Hard-linked selected files are rejected for in-place operations where modifying their shared inode could alter another name. Derived publication rejects source aliases. The current Gallery Publishing workflow creates a new directory or ZIP archive and does not recursively replace an occupied destination. Its publication snapshot includes the complete page and asset inventory, including multiple-page section output and unassigned content; approved paths are binding. Gallery chooser, editor, rendering, publishing, and browser verification are implemented in `kim_gallery_chooser.py`, `kim_photo_story_dialog.py`, `kim_story_publication.py`, `kim_story_publish.py`, and the gallery-specific tests. The `kim_all gallery` command opens the classic Image gallery creator directly and is also invoked by the Image gallery choice in the Dolphin `gallery-choose` workflow.

Cleanup removes only staging files, directories and child processes owned by the current invocation. A producer failure, invalid result, cancellation or publication failure must not delete a pre-existing destination. Earlier completed batch results remain in place if a later item fails. Error and summary dialogs identify failed items rather than claiming a rejected output succeeded.

### Cancellation and process ownership

KDialog progress calls use the shared service/object reference parser. An explicit `wasCancelled=true` stops work. Explicit false permits work to continue. If the progress service disappears, the action treats that as an interruption and stops without claiming that disappearance proves the user clicked Cancel. A failed ownership query, failed method call while the service remains, or malformed reply is an error and also stops publication safely.

Actions check for interruption before starting items and immediately before publishing staged output. Video producers run as invocation-owned FFmpeg processes; cancellation terminates only the owned producer, with bounded graceful termination and a forced stop if needed. Previously published batch outputs are retained.

A KDE service-menu action accepts local files. Remote URL workflows are not silently treated as local pathnames; menu definitions restrict applicable selections to files. Newlines and certain ImageMagick filename metacharacters are rejected in actions whose current path or command syntax cannot represent them unambiguously. Spaces and Unicode are supported through quoted argument arrays and the selected-file argument boundary. Leading dashes are passed after `--` where the action supports that contract.

## Reporting a Bug

Include the KIMng version or commit, distribution/KDE and tool versions, exact action/options, a small synthetic or safely redacted sample when possible, expected and actual behavior, and the reported error. State whether the failure is repeatable. Never attach private images or videos without permission.

## Installer Safety and Recovery

The installer uses the KIMng ownership marker, recognized dispatcher and service-menu ownership checks to distinguish managed content from unrelated files. A valid owned runtime with a missing dispatcher can be repaired. An unfamiliar dispatcher or unsafe symlink must still be refused. It refuses unrelated files with conflicting menu names and symlinked runtime or menu paths. Listed files are installed using temporary sibling files rather than broad filename globs. Unknown runtime files are preserved and prevent removal of their parent directory. Interrupted installations can be recovered by rerunning the installer.

Installation is not a whole-tree transaction. There is no digest manifest, customization recovery copy, or automatic rollback. If interrupted, files already replaced stay replaced; rerunning the installer completes the remaining files. A hard kill or power loss can leave a hidden temporary sibling, which the installer does not glob-delete. Content at a known KIMng path is replaced on upgrade and removed on uninstall, so copy out any edits first. Each individual replacement uses a temporary sibling file, but the runtime and menus can temporarily contain files from different releases. Uninstall is likewise rerunnable but not transactional.

## Local Smoke Test

Test web export with a synthetic JPEG rather than a personal image. Run from the repository root:

```sh
work=$(mktemp -d)
mkdir -- "$work/output"

magick -size 640x480 xc:gray80 "$work/input.jpg"

KIM_POLICY=create ./src/bin/kim_all webexport \
  --output-dir "$work/output" \
  --size 600x600 \
  --quality 75 \
  -- "$work/input.jpg"

find "$work/output" -maxdepth 1 -type f -print
```

Check the output before removing the temporary directory. The original synthetic image is not overwritten. This test requires ImageMagick and the normal KIMng runtime dependencies.

See [Command and Configuration Reference](commandconfig.md) for additional options.

## Documentation screenshot assets

Application screenshot assets are stored in `docs/images/screenshots/`.
The illustrated documentation contains 23 screenshots of Dolphin menus and application dialogs.
Replace these with approved, individually anonymized screenshots
during release preparation.

The User Guide places these images alongside the relevant
workflow instructions.

Screenshots must accurately depict KDE Plasma/Dolphin and KIMng.
Preserve actual application controls, image previews, and maps.
Remove identifying usernames, hostnames, personal paths, and
identifying filenames before publication.

Do not replace real image or map content with generic placeholders,
and do not combine individual dialogs into screenshot montages.

Preserve approved screenshots without recompression or resizing.
Use descriptive alt text, task-oriented captions, and links to
the full-resolution images.

The generated HTML reference pages are built from Markdown sources.
Regenerate them after documentation changes.

## Building the offline HTML User Guide

Markdown is the authoritative documentation source. The illustrated
landing page is maintained in `docs/index.html`, and the reference
pages under `docs/reference/` are generated from Markdown.

Pandoc is required to build the reference pages, but is not required
for users viewing the installed User Guide.

During a normal non-root installation from a writable checkout,
`./install.sh` automatically regenerates the HTML reference pages when
Python 3 and Pandoc are available. This happens before the files are
installed, so a separate documentation build command is not normally
necessary.

If both tools are available but the installer is running as root or the
reference directory is not writable, the installer checks the generated
pages without modifying the checkout. Stale pages cause installation
to stop with an error.

If Python 3 or Pandoc is unavailable, installation uses the generated
HTML already included in the repository. Release builds must therefore
include current generated pages.

The landing page (`docs/index.html`) is intentionally maintained by hand.
Automatic regeneration covers the Markdown-derived reference pages, not
the landing page's examples, illustrations, or layout.


After editing Markdown, run:

    python3 tools/build_manual.py

Check that the generated reference pages are up to date:

    python3 tools/build_manual.py --check

Run the documentation tests:

    python3 -B tests/run.py --pattern test_documentation.py

Commit generated HTML alongside its Markdown source changes.
Do not edit `docs/reference/` directly.

The landing page, stylesheet and illustrations are maintained
separately. Their content and presentation must be reviewed when
corresponding user-facing functionality changes.

## Deferred Enhancements

The following improvements are deferred. They are not implemented in the current development checkout.

### Format-aware Dolphin menu filtering

Investigate hiding redundant or inapplicable conversion actions according to the selected image format. For example, **Convert to JPEG** would normally be unnecessary when only JPEG images are selected.

The design must account for KDE service-menu MIME filtering, mixed-format batch selections, and situations where same-format re-encoding remains useful. Runtime format and encoder validation must remain in place regardless of menu visibility.

### Translation infrastructure and localization

KIMng currently ships with English source strings only. The seven
obsolete translation catalogs were retired after the English interface
and Dolphin service menus changed substantially.

The gettext infrastructure remains available for future localization.
The current `po/kimng.pot` template was rebuilt from the active unified
dispatcher, active Python source files, and all active Dolphin menu
templates. Archived scripts and historical documents were excluded.

To regenerate the template after additional English UI changes, run:

```sh
python3 -B tools/extract_messages.py
python3 -B tools/extract_messages.py --check
```

The extractor requires GNU `xgettext`, `msgcat`, and `msgfmt`. It reads
`gettext` calls in `src/bin/kim_all`, explicitly marked Python messages
(`tr`, `_`, `N_`, `gettext`, and `ngettext`), and `_Name` / `_X-KDE-Submenu`
values in all 12 desktop templates. It merges and validates a fresh template,
so removed messages do not linger. Source references are relative to the
repository, including desktop references. Temporary extraction files stay
outside the checkout. The header date defaults to the last Git commit time;
set `SOURCE_DATE_EPOCH` to use a different reproducible timestamp.
The runtime gettext domain and template basename are both `kimng`.

Future language catalogs can be created from this template.
Do not reuse the retired catalogs as translations for the
current application.

Not every Python dialog string currently has a translation marker.
Full graphical-interface localization remains future work.
English source strings are used as the fallback without overriding
the user's system locale settings.

File-safety warnings, destructive-operation confirmations,
placeholders, filenames, and command terminology require
particular care when new translations are prepared.
