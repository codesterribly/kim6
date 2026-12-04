# KIMng development guide

The authoritative design requirements are:

- [KIMng UI Design](KIMNG_UI_DESIGN.md)
- [KIMng Architecture](KIMNG_ARCHITECTURE.md)

This guide provides practical repository navigation and
development commands. It does not define additional policy.

## Repository structure

| Path | Purpose |
|---|---|
| src/bin/kim_all | Main Dolphin action dispatcher |
| src/bin/kim_action_dialog.py | Shared action settings |
| src/bin/kim_review_ui.py | Shared review controls |
| src/bin/kim_preview.py | Generic planning, review and guards |
| src/bin/kim_photo_selection.py | Image selection and thumbnails |
| src/bin/kim_dialog_buttons.py | Shared button presentation |
| src/bin/kim_process.py | Shared process and inspection helpers |
| src/bin/kim_job.py | Job progress and accounting |
| src/bin/kim_job_process.py | Monitored external processes |
| src/bin/kim_image_encoding.py | Shared encoder definitions |
| src/bin/kim_recipe_*.py | Recipe library, planning and execution |
| src/bin/kim_metadata_*.py | Metadata inspection and proposals |
| src/bin/kim_location*.py | GPS workflows and maps |
| src/bin/kim_icon*.py | Icon generation and SVG processing |
| src/bin/kim_story*.py | Gallery and photo story publication |
| src/bin/kim_video*.py | Video workflows |
| src/recipes/ | Built-in recipe definitions |
| src/kim_*.desktop.in | Dolphin service-menu templates |
| tools/install_inventory.sh | Shared installation ownership inventory |
| install.sh | Installer |
| uninstall.sh | Uninstaller |
| tests/ | Automated verification |
| tools/ | Development and documentation utilities |
| po/ | Translation infrastructure |
| docs/reference/ | Generated HTML references |
| docs/images/ | User Guide image assets |

Use the actual source and runtime inventory when investigating
a particular action. This table is a navigation aid, not
an exhaustive module inventory.


### Shared derivative workflow

Resize, Convert and Compress share compatible destination allocation
and create-only publication infrastructure in kim_preview.py.

Resize uses classified approval inventories. Compression derives its
review presentation and execution inventory from one authoritative
JSON plan. The headless compression artifact implementation remains
in kim_compress_artifact.py; its cache is not publication authorization.

Resize visual comparisons reuse the protected thumbnail infrastructure
in kim_photo_selection.py. Visual preview approximations remain
separate from authoritative output geometry and processing.

## Development checkpoint

The development repository is on natacha:

    cd "$HOME/tmp/kim6"
    git status --short --branch
    git log -1 --oneline
    git diff --check

The development branch is recovery/kim-all.

Read the canonical architecture standard before modifying
processing, publication, dependencies or installation.

Read the canonical UI design before changing dialogs,
menus, navigation or preview behavior.

## Static checks

For applicable changed shell files:

    bash -n src/bin/kim_all
    bash -n install.sh
    bash -n uninstall.sh

For changed Python files, run an appropriate syntax check.

Use ShellCheck where available.

    git diff --check

## Focused automated tests

The test framework uses Python unittest and tests/run.py.

Example:

    python3 -B tests/run.py --pattern test_resize.py

Run the applicable focused test module or individual test.

For Qt checks in an isolated headless environment:

    export QT_QPA_PLATFORM=offscreen
    export PYTHONPATH="$PWD/src/bin:$PWD/tests"

The complete regression suite is available through:

    python3 -B tests/run.py

Run it at designated stabilization and release checkpoints.

Installer ownership and inventory checks are available through:

    python3 -B tests/test_installation_inventory.py -v

Test adapters and shared fixtures are located in tests/support.py
and tests/adapter.py.

## Installed KDE/Dolphin testing

Use the acceptance procedure in KIMNG_ARCHITECTURE.md.

Typical complete working-tree deployment from natacha:

    rsync -a --delete --exclude='.git/' \
        "$HOME/tmp/kim6/" \
        coolian@homebase:/home/coolian/tmp/kim6/

    ssh coolian@homebase \
        'cd /home/coolian/tmp/kim6 && bash install.sh && kbuildsycoca6'

Launch the graphical test environment from natacha:

    homebase-dolphin

Do not perform an unsolicited commit or push.

## Menus and action references

Dolphin service-menu templates use the selected file placeholder
and an explicit option separator:

    python3 kim_compress.py --recommended -- %F

Inspect the actual templates and dispatch implementation when
changing an action. See:

- [Action inventory](ACTIONS.md)
- [Command configuration](commandconfig.md)
- [Supported formats](FORMATS.md)
- [Recipes](RECIPES.md)

## Documentation

User-facing documentation is maintained in its appropriate
Markdown source.

Generated HTML reference pages must be regenerated using
the repository's documentation builder, not edited directly.

Inspect the supported builder options:

    python3 tools/build_manual.py --help

User Guide screenshot assets belong in docs/images/screenshots/.

For installation details, see [INSTALL.md](../INSTALL.md).

## Translations and contributions

Translation sources are maintained under po/.

Inspect the supported extraction options:

    python3 tools/extract_messages.py --help

Preserve existing author notices and GPL license headers.

Bug reports should identify the action, source format,
settings, reproduction steps, actual result, expected result
and relevant diagnostic output.

Development reports should identify changed files, qualification,
known limitations and acceptance status.

### Gallery browser verification

Run the gallery regression and browser verification runner from the repository root:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 tests/run_gallery_verification.py
```
