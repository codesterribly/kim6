#!/usr/bin/env bash
# Shared installer and runtime dependency checks.

kimng_dependency_inventory() {
  cat <<'KIMNG_DEPENDENCIES'
required|magick|ImageMagick 7|Image inspection and processing
required|exiftool|ExifTool|Metadata
required|kdialog|KDialog|KDE dialogs
required|qdbus|qdbus|Desktop integration
required|ffmpeg|FFmpeg|Video processing
required|ffprobe|FFprobe|Video inspection
required|python3|Python 3|Application runtime
required|qtwidgets|PySide6 QtWidgets|Graphical dialogs
required|qtnetwork|PySide6 QtLocation / QtNetwork|Maps and networking
required|xdg-open|xdg-open|Open files
required|tinycss2|tinycss2|SVG stylesheet parsing
required|resvg|resvg|SVG rendering
required|bwrap|Bubblewrap|SVG sandboxing
required|prlimit|prlimit|Process resource limits
optional|isolated-resvg|Isolated resvg|SVG renderer isolation
optional|qt-ico|Qt ICO image plugin|ICO decoding
optional|qt-icns|Qt ICNS image plugin|ICNS decoding
optional|qtwebenginewidgets|PySide6 QtWebEngineWidgets|Embedded User Guide
optional|pdftoppm|pdftoppm (Poppler)|PDF rendering
optional|jpegtran|jpegtran|Lossless JPEG transforms
optional|jpeg-xl|JPEG XL tools|JPEG XL encoding/decoding
optional|vips|libvips tools|32-bit TIFF recompression
optional|gimp-xcf|GIMP 3|XCF rendering
optional|kbuildsycoca6|kbuildsycoca6|Dolphin menu refresh
KIMNG_DEPENDENCIES
}

kimng_dependency_description() {
  case "$1" in
    magick) echo "Inspects, converts, resizes and validates raster images." ;;
    exiftool) echo "Reads and writes supported image metadata." ;;
    kdialog) echo "Displays KDE selection dialogs and notifications." ;;
    qdbus) echo "Communicates with desktop services through D-Bus." ;;
    ffmpeg) echo "Encodes and processes supported video formats." ;;
    ffprobe) echo "Inspects video streams and media properties." ;;
    python3) echo "Runs KIMng processing, planning and interface code." ;;
    qtwidgets) echo "Provides graphical dialogs and review windows." ;;
    qtnetwork) echo "Provides networking and map components for GPS tools." ;;
    xdg-open) echo "Opens files in their associated desktop applications." ;;
    tinycss2) echo "Parses SVG stylesheets during protected inspection." ;;
    resvg) echo "Rasterizes supported SVG artwork." ;;
    bwrap) echo "Isolates SVG rendering from the host environment." ;;
    prlimit) echo "Applies resource limits to protected processes." ;;
    isolated-resvg) echo "Checks that the isolated SVG renderer can run." ;;
    qt-ico) echo "Enables Qt decoding of Windows icon files." ;;
    qt-icns) echo "Enables Qt decoding of macOS icon files." ;;
    qtwebenginewidgets) echo "Displays the embedded HTML User Guide." ;;
    pdftoppm) echo "Renders PDF pages as images using Poppler." ;;
    jpegtran) echo "Provides lossless JPEG rotation and flipping." ;;
    jpeg-xl) echo "Provides reference JPEG XL encoding and decoding tools." ;;
    vips) echo "Provides native sample-preserving recompression of qualified 32-bit TIFF images." ;;
    gimp-xcf) echo "Provides native GIMP 3 rendering for XCF preparation." ;;
    kbuildsycoca6) echo "Refreshes KDE's service cache for Dolphin menus." ;;
    *) echo "See the dependency function column for its purpose." ;;
  esac
}

kimng_print_dependency_details() {
  local group tool label purpose previous=''
  printf '\nDEPENDENCY DETAILS\n'
  printf '%s\n' '----------------------------------------------------------------'

  while IFS='|' read -r group tool label purpose; do
    if [ "$group" != "$previous" ]; then
      printf '\n%s\n' "${group^^}"
      previous="$group"
    fi
    printf '  %s\n    %s\n' "$label" "$(kimng_dependency_description "$tool")"
  done < <(kimng_dependency_inventory)
}

kimng_probe_dependency() {
    found=''

    case "$tool" in
      magick)
        local version=''
        if command -v magick >/dev/null 2>&1 &&
           version="$(magick -version 2>/dev/null)" &&
           [[ "$version" == "Version: ImageMagick 7."* ]] &&
           magick identify -version >/dev/null 2>&1; then
          found="$(command -v magick)"
        fi
        ;;
      qdbus)
        found="$(type -P qdbus 2>/dev/null || true)"
        [ -n "$found" ] ||
          found="$(type -P qdbus6 2>/dev/null || true)"
        if [ -z "$found" ] && [ -x /usr/lib/qt6/bin/qdbus ]; then
          found=/usr/lib/qt6/bin/qdbus
        fi
        ;;
      qtwidgets)
        if python3 -c 'from PySide6.QtWidgets import QApplication, QDialog' \
          >/dev/null 2>&1; then
          found=available
        fi
        ;;
      qtwebenginewidgets)
        if python3 -c 'from PySide6.QtWebEngineWidgets import QWebEngineView' \
          >/dev/null 2>&1; then
          found=available
        fi
        ;;
      qtnetwork)
        if python3 -B "$KIMNG_DEPENDENCY_BIN/kim_location_map.py" --check \
          >/dev/null 2>&1; then
          found=available
        fi
        ;;
      tinycss2)
        if python3 -B -c 'import tinycss2' >/dev/null 2>&1; then found=available; fi
        ;;
      gimp-xcf)
        local executable version
        for executable in gimp-console gimp; do
          if command -v "$executable" >/dev/null 2>&1 &&
             version="$(timeout 10 "$executable" --version 2>/dev/null)" &&
             [[ "$version" =~ version[[:space:]]3\. ]]; then
            found="$(command -v "$executable")"
            break
          fi
        done
        ;;
      jpeg-xl)
        if command -v cjxl >/dev/null 2>&1 &&
           command -v djxl >/dev/null 2>&1 &&
           python3 -B - >/dev/null 2>&1 <<'KIMNG_JXL_PROBE'
import os
import subprocess
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory(
    prefix="kimng-jxl-check-"
) as folder:
    root = Path(folder)
    original = root / "input.ppm"
    encoded = root / "output.jxl"
    decoded = root / "decoded.ppm"

    original.write_bytes(
        b"P6\n2 2\n255\n"
        + bytes((
            255, 0, 0,
            0, 255, 0,
            0, 0, 255,
            255, 255, 255,
        ))
    )

    environment = dict(os.environ)

    def run(arguments):
        subprocess.run(
            arguments,
            check=True,
            timeout=20,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    run([
        "cjxl",
        str(original),
        str(encoded),
        "-d", "0",
        "--num_threads=1",
    ])

    with encoded.open("rb") as stream:
        signature = stream.read(12)

    assert (
        signature.startswith(bytes.fromhex("ff0a"))
        or signature == bytes.fromhex(
            "0000000c4a584c200d0a870a"
        )
    ), "Invalid JPEG XL signature"

    run([
        "djxl",
        str(encoded),
        str(decoded),
        "--num_threads=1",
    ])

    assert decoded.stat().st_size > 0
    assert decoded.read_bytes().startswith(b"P6")
KIMNG_JXL_PROBE
        then
          found=available
        fi
        ;;
      qt-ico|qt-icns)
        if python3 -B -c '
import sys
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImageReader
app = QCoreApplication([])
raise SystemExit(sys.argv[1].encode("ascii") not in QImageReader.supportedImageFormats())
' "${tool#qt-}" >/dev/null 2>&1; then found=available; fi
        ;;
      resvg|bwrap|prlimit)
        if [ -x "/usr/bin/$tool" ]; then found="/usr/bin/$tool"; fi
        ;;
      isolated-resvg)
        if [ -x /usr/bin/resvg ] && [ -x /usr/bin/bwrap ] && [ -x /usr/bin/prlimit ]; then
          if isolation_error="$(python3 -B "$KIMNG_DEPENDENCY_BIN/kim_svg.py" --check-isolation 2>&1)"; then
            found=available
          else
            isolation_error="${isolation_error:-Namespace probe failed without a diagnostic}"
          fi
        fi
        ;;
      *)
        found="$(command -v "$tool" 2>/dev/null || true)"
        ;;
    esac
}


if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  set -euo pipefail

  KIMNG_DEPENDENCY_BIN="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"

  while IFS='|' read -r group tool label purpose; do
    [[ -n "$tool" ]] || continue

    found=''
    isolation_error=''

    kimng_probe_dependency

    status=Unavailable
    [[ -z "$found" ]] || status=Available

    printf '%s|%s|%s|%s|%s\n' \
      "$group" "$tool" "$label" "$purpose" "$status"

  done < <(kimng_dependency_inventory)
fi
