
# Install KIMng

KIMng adds image, recipe, and video service-menu actions to KDE Dolphin. This version is a substantial rewrite of the original project and is designed for KDE Plasma 6.

## Install through Dolphin

Dolphin can install service menus from its online catalog. Open **Settings → Configure Dolphin → Services**, then choose **Download New Services** and search for KIMng. The existing catalog listing may still use the former KIM6 name.

The KIMng rewrite may not yet be available through that catalog. The KDE Store may still offer an earlier version; check the release information if you specifically want this rewrite.

## Optional embedded User Guide support

KIMng includes an illustrated HTML User Guide in the
**Settings/About > User Guide** tab. Rendering that guide
inside the application requires the Python binding
`PySide6.QtWebEngineWidgets`, not just the Qt WebEngine runtime
libraries.

On Ubuntu or Debian, install the binding with:

```bash
sudo apt install python3-pyside6.qtwebenginewidgets
```

Verify that the same system Python interpreter used by KIMng can
import it:

```bash
python3 -c 'from PySide6.QtWebEngineWidgets import QWebEngineView; print("WebEngine available")'
```

The installer reports this dependency separately from required
image-processing tools. It does not automatically install system
packages. Without the binding, KIMng can still operate and its guide
can be opened in an external browser, but the embedded tab uses a
limited Markdown fallback.

The installed HTML guide and its local images must remain together
under the KIMng runtime `docs/` directory. Qt WebEngine uses those
local files to display the guide offline.

## Install this rewrite manually

KIMng requires KDE Plasma 6 and Dolphin.

To install from a source checkout, you need Python 3 and PySide6 Qt Widgets (and Git if cloning the source). KIMng currently ships with an English interface. Older translation catalogs have been retired, and translated catalogs are not required for installation. The installer checks the required processing tools before installing.

KIMng uses several common tools to process images and videos:

- **ImageMagick 7:** Image resizing, compression, conversion, galleries, and other image operations.
- **ExifTool:** Metadata management, photo dates, and copyright information.
- **FFmpeg and ffprobe:** Video conversion, audio extraction, animations, and slideshows.
- **KDialog and qdbus:** Dialogs, progress reporting, and interaction with KDE.

Some image formats and video codecs require additional system support. See [Formats and codecs](docs/FORMATS.md). A declared extension is not proof that the installed encoder or delegate can process a file. APNG has operation-specific processing paths and restrictions. Resize and Web Export refuse animated APNG to prevent silent frame loss. Backend availability does not imply that every APNG workflow is enabled in the graphical interface.

**Output policy:** In Dolphin, open **Actions → KIMng - Settings/About → Settings** to choose whether supported actions automatically create separate files or prompt you to choose. Overwriting or modifying originals still requires explicit approval and a second warning. Image transformation workflows (Convert, Resize, Rotate, Flip/Flop, and Compression) always publish separate reviewed copies without overwriting selected originals, while supported Rename, metadata, date, GPS, and video actions retain explicitly authorized original modification. Other derived-only actions keep sources intact. Advanced environment overrides are described in [Configuration and Defaults](docs/commandconfig.md#configuration-and-defaults).

Download or clone the KIMng source code, then open a terminal in the project directory and run:

```sh
./install.sh
```

If you downloaded a source archive, extract it first and run the installer from the extracted folder.

The installer adds KIMng's program files and service-menu definitions to your user installation directory. By default this is `${XDG_DATA_HOME:-$HOME/.local/share}/kio/servicemenus`, with application files under its `kimng` subdirectory. Restart Dolphin, then right-click an image or video to see the KIMng actions available for that file type.

The `kim_all` program is installed with the menus and does not need to be added to your shell's `PATH`.


## Meet the crew

Installing software does not have to be entirely humorless.

KIMng's interactive terminal commands feature a familiar crew of
Star Trek-inspired ANSI characters.

### Captain Picard

Makes it so. Installs, updates, and verifies KIMng.

    ./install.sh

![Captain Picard: original KIMng terminal artwork](docs/images/crew-picard.png)

### Doctor Crusher

Checks your installation's vital signs. No unnecessary surgery.

    ./install.sh --doctor

![Doctor Crusher: original KIMng terminal artwork](docs/images/crew-crusher.png)

### Lieutenant Worf

Klingons don't ask for help. Fortunately, you can.

    ./install.sh --help

![Lieutenant Worf: original KIMng terminal artwork](docs/images/crew-worf.png)

### Lieutenant Commander Data

Removes KIMng with android precision while preserving your personal data.

    ./uninstall.sh

![Lieutenant Commander Data: original KIMng terminal artwork](docs/images/crew-data.png)


The artwork is presentation only. The installer, diagnostic checks,
and uninstaller retain their normal safety checks and exit statuses.

Prefer a less theatrical installation?

    NO_COLOR=1 ./install.sh

Redirected output is also suitable for ordinary terminal logs.
No starship required.

## Dependency packages by distribution

**System package management:** KIMng never installs, upgrades,
removes, or repairs system packages. The installer and Doctor
detect dependencies and report unavailable capabilities.
Distribution-specific package commands are recommendations
for the user to execute separately. This applies equally to
interactive, unattended, privileged, and ordinary user
installations.


The dependency report runs on the machine executing `install.sh`.
Its hostname and operating system identify where any suggested
installation command applies. Suggested packages appear after
the dependency table **only when a dependency is missing**.
KIMng does not install system packages automatically.

The following table describes the package mappings for Ubuntu,
Fedora, and Arch used by the installer. Package availability
may depend on the distribution release and enabled repositories.

| Component | Ubuntu (apt) | Fedora (dnf) | Arch (pacman) |
|---|---|---|---|
| ImageMagick (`magick` and `identify`) | `imagemagick-7.q16` | `ImageMagick` | `imagemagick` |
| ExifTool | `libimage-exiftool-perl` | `perl-Image-ExifTool` | `perl-image-exiftool` |
| KDialog | `kdialog` | `kdialog` | `kdialog` |
| QtDBus | `qdbus-qt6` | `qt6-qttools` | `qt6-tools` |
| FFmpeg and FFprobe | `ffmpeg` | `ffmpeg` | `ffmpeg` |
| Poppler PDF rendering (optional) | `poppler-utils` | `poppler-utils` | `poppler` |
| Python | `python3` | `python3` | `python` |
| PySide6 Widgets | `python3-pyside6.qtwidgets` | `python3-pyside6` | `pyside6` |
| PySide6 Network | `python3-pyside6.qtnetwork` | `python3-pyside6` | `pyside6` |
| PySide6 WebEngine (optional) | `python3-pyside6.qtwebenginewidgets` | `python3-pyside6` + `qt6-qtwebengine` | `pyside6` + `qt6-webengine` |
| xdg-open | `xdg-utils` | `xdg-utils` | `xdg-utils` |
| Pandoc (optional) | `pandoc` | `pandoc` | `pandoc` |
| KDE service cache (optional) | `libkf6service-bin` | `kf6-kservice` | `kservice` |

### Icon generator dependencies

Run `./install.sh --check-dependencies` for a read-only capability report. For full icon generation, use the packages for your distribution and run the report as the Dolphin user. Releases and enabled repositories determine which packages are available.

| Capability | Debian / Ubuntu (apt) | Fedora (dnf) | Arch (pacman) |
|---|---|---|---|
| SVG CSS qualification | `python3-tinycss2` | `python3-tinycss2` | `python-tinycss2` |
| Isolated SVG rendering (required) | `resvg`, `bubblewrap`, `util-linux` | `resvg`, `bubblewrap`, `util-linux` | `resvg`, `bubblewrap`, `util-linux` |
| Qt ICO | `libqt6gui6` | `qt6-qtbase-gui` | `qt6-base` |
| Qt ICNS | `qt6-image-formats-plugins` | `qt6-qtimageformats` | `qt6-imageformats` |

The report attempts to create the same Bubblewrap namespace used by the renderer. All SVG image processing uses resvg. SVG processing is blocked if renderer isolation is unavailable.

The optional Qt WebEngine Python binding enables the full
illustrated HTML User Guide within KIMng. The standalone guide
uses an HTML viewer and offers an external-browser fallback
when WebEngine is unavailable.

Installed KDE service-menu `.desktop` files intentionally
have mode `0755`. Do not change them to `0644`, which can
produce Dolphin execution-authorization errors.

After installation, open **Settings/About → Settings…** in Dolphin to configure KIMng's output preferences.

[View KIMng Settings](docs/images/screenshots/10-settings-menu.png)

## What `install.sh` does

The installer prepares KIMng for Dolphin, checks the installation
environment, and verifies the installed components. It does not install
system packages, change KDE settings, or modify your images and videos.

### Dependency checks

The installer detects the Linux distribution and package manager, then
reports installed and missing dependencies. It recognizes APT, DNF, and Pacman and suggests appropriate package installation commands
when dependencies are missing. Package availability may vary by distribution.

Python 3 with PySide6 Qt Widgets and QtNetwork map support is mandatory for
installation. The installer runs `python3 src/bin/kim_location_map.py --check` and stops if the map dependency check fails. ImageMagick's `magick` and `identify` executables are checked separately. Missing image-processing or video tools are reported as
warnings rather than automatically installed. Individual KIMng actions
check for the tools they need when invoked.

Optional tools include Poppler for PDF source operations, Pandoc for generating HTML documentation, and `kbuildsycoca6` for refreshing KDE's service cache. PDF page rendering requires `pdfinfo` and `pdftoppm`; embedded-image extraction requires `pdfimages`. The installer reports the Poppler rendering probe separately from action-specific capability checks.

### Filesystem and source validation

Before installing application files, `install.sh`:

- Checks that the destination service-menu directory is usable and not
  a symbolic link.
- Identifies existing KIMng program files and service menus before
  replacing them.
- Rejects unsafe symbolic links, conflicting service-menu files, and
  unrecognized runtime directories.
- Checks the source checkout for required executables, graphical dialog
  helpers, resources, documentation, and menu templates.
- Protects unrelated files from replacement.

A conflict or missing mandatory source file stops installation rather
than proceeding with an unsafe or incomplete installation.

### Installing KIMng components

The installer places the unified `kim_all` dispatcher and its supporting
files in a `kimng` directory beneath the selected service-menu directory.

The installed components include:

- The image and video command dispatcher.
- A verified inventory of runtime files, including program modules, resources and offline documentation.
- Python controller, dialog, processing, and application helper modules, as enumerated in `tools/install_inventory.sh`.
- Metadata processing and format-verification helpers.
- Gallery generation resources.
- 12 Dolphin service-menu definitions, including the Recipes submenu.
- The English source interface (no translated language catalogs currently ship).
- The offline HTML User Guide, illustrations, stylesheet, and reference pages.

The installer renders the English values of the menu templates using its own Python renderer (without an `intltool-merge` dependency) and replaces their command references with the absolute paths to the installed dispatcher and approved Python controllers. No manual shell `PATH` changes are needed.

### Safe file replacement

New and changed files are written to a temporary file beside their
destination and then moved into place. Files with matching content and
permissions are left untouched.

This prevents an interrupted copy from leaving an individual destination
file partially written and avoids unnecessarily replacing unchanged files.

Installation is not a whole-tree transaction. An interruption can leave
different installed files at different revision levels. Rerunning
`./install.sh` completes or repairs the installation.

The installer updates recognized program and menu files when their
contents or permissions differ from the intended installation. Save any
personal modifications to managed files before upgrading.

### Post-installation verification

After copying files, the installer:

- Confirms that all 12 installed Dolphin menus exist, carry KIMng's
  identification marker, and reference the installed dispatcher or approved Python controllers.
- Confirms that all required installed Python modules are present,
  are not symbolic links, and have valid Python syntax.
- Refreshes the KDE service cache with `kbuildsycoca6` when available.
- Prints verified menu and helper counts, installation paths,
  and a completion summary. Use `--verbose` to list individual
  installed files and verified helpers.

Successful installation confirms that the installed components are
present and structurally valid. It does not guarantee that every optional
media encoder or format delegate is available, or that Dolphin is free
of KDE menu-display problems.

For development and verification procedures, see the
[Development Guide](docs/DEVELOPMENT.md).


To check the installed program without opening Dolphin:

```sh
"${XDG_DATA_HOME:-$HOME/.local/share}/kio/servicemenus/kimng/bin/kim_all" --help
```

If the menus do not appear, restart Dolphin and verify that KIMng was installed in a service-menu directory recognized by KDE.

**KDE Frameworks 6.29 issue:** Frameworks 6.29 introduced a regression that prevented some Dolphin service submenus from appearing. This was fixed in Frameworks 6.30. If you are using the affected version, update KDE Frameworks when a fixed package is available for your distribution.

KIMng retains its normal submenu structure; you do not need to modify the service-menu files to work around this issue.

## Preview installation changes

Run the installer in dry-run mode to see what an installation or update
would change:

    ./install.sh --dry-run

The installation plan reports new, updated and unchanged runtime files
and service menus, together with retired managed files and other planned
installation activities.

For individual file classifications:

    ./install.sh --dry-run --verbose

Dry run does not install application files, create the installation
directory, regenerate the User Guide or refresh the KDE service cache.

## Check installation health

Doctor mode examines an existing KIMng installation:

    ./install.sh --doctor

For additional diagnostic details:

    ./install.sh --doctor --verbose

Doctor mode checks the installed build manifest, managed runtime files,
file permissions, Python syntax, Dolphin menu ownership, dependencies,
settings readability and Recipe configuration.

The installed build manifest records the source revision, installation
time, runtime inventory, file checksums, sizes and permissions. It helps
identify missing, changed or damaged installed files.

Doctor mode reports errors and warnings without automatically repairing
or reinstalling anything. Warnings alone do not cause a failing exit
status. A healthy report does not guarantee that every possible image
format or graphical workflow will operate successfully.

When reporting an installation problem, include the diagnostic output:

    NO_COLOR=1 ./install.sh --doctor --verbose

Review the report for personal filesystem paths before posting it
publicly.

## Upgrade or reinstall

Use the newer source checkout and run `./install.sh` again. Installation is performed one file at a time. If it is interrupted, run the installer again to finish.

KIMng uses incremental installation. Missing files are installed,
changed managed files are updated, and identical files are preserved.
Explicitly retired managed files are removed from verified KIMng
installations. Unrelated files are left alone.

Save personal modifications to managed program or menu files before
upgrading. Installation updates are per-file rather than a whole-tree
transaction; rerun the installer after an interruption.

## Uninstall

From the source directory, run:

```sh
./uninstall.sh
```

The uninstaller removes verified KIMng service menus, managed runtime
files, recognized generated Python bytecode and installation records
when the managed runtime is empty.

Your settings, saved Recipes, personal files, unrelated service menus
and system dependency packages are preserved.

Preview removal without changing your installation:

    ./uninstall.sh --dry-run
    ./uninstall.sh --dry-run --verbose

Use `--prefix DIR` to select a custom installation directory,
`--verbose` for individual file details, or `--no_message` to suppress
normal output while retaining safety diagnostics.

Both installation and removal commands provide detailed help:

    ./install.sh --help
    ./uninstall.sh --help

Repeated uninstallation is harmless. If unknown runtime content remains,
the uninstaller preserves it and reports that managed cleanup has
completed.

Restart Dolphin if removed menus remain visible.

## Advanced installation locations

To choose a service-menu folder explicitly, use `--prefix`:

```sh
./install.sh --prefix "$HOME/.local/share/kio/servicemenus"
```

For a system-wide installation, first check which service-menu directories KDE recognizes:

```sh
qtpaths6 --locate-dirs GenericDataLocation kio/servicemenus
```

Choose a system-wide directory from the output, then install with administrator privileges. For example, if your system uses `/usr/share/kio/servicemenus`:

```sh
sudo ./install.sh --prefix /usr/share/kio/servicemenus
```

To uninstall a system-wide installation, use the same directory:

```sh
sudo ./uninstall.sh --prefix /usr/share/kio/servicemenus
```

The installer creates the chosen folder if needed. It does not install system packages, change KDE settings, or modify your images and videos.

## Installation and Removal Troubleshooting

Start by checking the existing installation:

    ./install.sh --doctor

Use `--check-dependencies` when you only want to inspect required and
optional software dependencies. Use `--dry-run` to preview an update.

These diagnostic commands do not perform an installation or repair.

### Dolphin does not show an action

First verify that all 12 KIMng service-menu files were installed to a KDE service-menu directory and that the installed menu files contain the expected installed `kim_all` or Python controller commands. Confirm that the action’s MIME filter matches the selected local file. KDE may require a logout/login or menu-cache refresh. KDE Frameworks 6.29 can prevent Dolphin service submenus from appearing. KIMng keeps its normal submenu structure rather than modifying the menu files to work around this issue. Installation can be verified without relying on submenu display; see the installation instructions above.

### Installation or removal reports a conflict
The installer identifies existing KIMng installations using its ownership
marker and recognized program files. It also accepts an empty runtime
directory left by an interrupted installation. An owned runtime with a
missing dispatcher can be repaired by rerunning the installer. An
unfamiliar dispatcher, unsafe symbolic link or unrecognized runtime
directory still blocks installation. Unrelated files are protected.

Installation and removal operate one file at a time, not as a single
transaction. If installation is interrupted, rerun `./install.sh`.
There is no automatic rollback.

Upgrades update missing or changed managed KIMng program and menu files. Save any customizations
before upgrading. Unknown files are preserved and may prevent their
containing directory from being removed. The message `unknown runtime content preserved` indicates that the uninstaller retained content outside its managed inventory. Do not delete that content merely to make the directory disappear. A recognized owned runtime can be reinstalled while retaining those unrelated files.

For development and verification procedures, see the
[Development Guide](docs/DEVELOPMENT.md).

## Offline User Guide and documentation updates

The installed User Guide includes a dedicated Recipes reference describing the Recipes submenu, editor, preview, and protected output behavior.

KIMng installs a complete offline User Guide, including its stylesheet,
illustrations, and HTML reference pages. The User Guide is available through
the User Guide action in Dolphin.

When Python 3 and Pandoc are installed, running `./install.sh` from a
writable, non-root development checkout automatically regenerates the
HTML references from the project's Markdown documentation.

For root installations or checkouts where the reference directory is
not writable, the installer verifies the generated HTML rather than
modifying the source files, provided both tools are available. If the
generated pages are outdated, installation stops.

The prebuilt User Guide can be viewed in a web browser without Python
or Pandoc. Python 3 remains a mandatory KIMng runtime dependency.
If Pandoc is unavailable during installation, KIMng uses the prebuilt
HTML pages supplied with the repository.

Contributors should commit regenerated HTML reference pages alongside
their Markdown changes. The illustrated landing page is maintained
separately and is not automatically generated.

## Detailed installer output

The installer and uninstaller normally display a compact summary.
Use `--verbose` to list individual installed or removed runtime files.

    bash install.sh --verbose
    bash uninstall.sh --verbose

Interactive terminals display colored statuses, installation progress
and Star Trek-inspired ANSI artwork. Redirected output uses plain text.

Set `NO_COLOR=1` to disable terminal colors, artwork and interactive
progress indicators.

    NO_COLOR=1 bash install.sh

Presentation options do not change installation destinations, dependency
requirements, ownership checks, overwrite protections or removal behavior.

### Optional AVIF and HEIC controls

Automatic Convert encoding uses the existing ImageMagick delegates.
Custom lossy encoding also requires libheif’s `heif-enc` with the
AOM encoder for AVIF or x265 for HEIC. Inspect availability with
`heif-enc --list-encoders`. The custom path accepts opaque still
images with supported RGB profiles or unprofiled grayscale.
Custom AVIF also supports qualified 8-bit transparent sources with
8-bit output and exact decoded alpha preservation. Custom HEIC
transparency and higher-depth AVIF transparency remain unqualified.
Portable embedded EXIF capture, GPS and XMP descriptive metadata
are retained and verified, with normalized image geometry. Native
IPTC-IIM, proprietary camera fields and unqualified metadata may be
omitted. Linked images and HDR require separate qualification.

Use `--heif-quality` (1 to 100), `--heif-depth` (8, 10 or 12) and
`--heif-speed` (AVIF 0 to 9, HEIC ultrafast, fast, medium, slow or
veryslow) with Convert. Higher AV1 speed values encode faster.
Specifying any option selects custom mode. Defaults are quality 85,
10-bit samples and speed 6 for AVIF or medium for HEIC.

### Optional JPEG XL tools

KIMng supports JPEG XL through its reference codec integration.
The relevant utilities are `cjxl` for encoding, `djxl` for decoding,
and `jxlinfo` for image inspection.

JPEG XL tools are optional for general KIMng installation, but the
reference JPEG XL processing path requires all three utilities.

Install the appropriate package using your distribution's
normal package manager:

| Distribution | Installation command |
| --- | --- |
| Ubuntu / Debian / Linux Mint | `sudo apt install libjxl-tools` |
| Fedora | `sudo dnf install libjxl-utils` |
| Arch / Manjaro | `sudo pacman -S libjxl` |

The installer verifies that both utilities can encode and
decode a small JPEG XL image. Missing or nonfunctional tools
are reported as an optional dependency, not an installation
failure.

No compiler, development headers, custom repository or
ImageMagick rebuild is required.

KIMng includes the reference codec integration for supported JPEG XL
conversion workflows. The installer tests basic encoding and decoding
with `cjxl` and `djxl`; the runtime additionally requires `jxlinfo`.

Individual images and conversion requests remain subject to
operation-specific format, metadata, color, and output validation.

### Optional XCF rendering

GIMP 3 is an optional dependency for XCF conversion. The dependency
report checks for GIMP 3 using `gimp-console` or `gimp`. GIMP 2 does
not satisfy this check. KIMng does not install GIMP automatically.

When GIMP 3 is available, Convert can render the visible XCF composite
to supported raster formats. The original XCF remains unchanged.
Raster outputs do not retain editable layers, masks or text.
GIMP determines which XCF versions it can open, and KIMng applies
resource and output validation. See [Supported formats](docs/FORMATS.md)
for precision, transparency and color limitations.

### Optional dependency recommendations

The installer checks optional capabilities independently
of the required dependency inventory.

When optional components are missing, the captain presents
their purpose, known distribution package names and a
consolidated installation command.

The recommendation uses the existing Earl Grey ANSI artwork
in interactive color terminals. Redirected and monochrome
output remains readable without artwork or color.

Package suggestions are selected according to the detected
distribution. Unmapped packages are identified without
inventing package names.

Missing optional dependencies do not prevent installation.
When all optional capabilities are available, the
recommendation is omitted.

Run `bash install.sh --check-dependencies` to check
dependency availability without installing packages.
