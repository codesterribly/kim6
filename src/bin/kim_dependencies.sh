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
required|isolated-resvg|Isolated resvg|SVG renderer isolation
optional|qt-ico|Qt ICO image plugin|ICO decoding
optional|qt-icns|Qt ICNS image plugin|ICNS decoding
optional|qtwebenginewidgets|PySide6 QtWebEngineWidgets|Embedded User Guide
optional|pdftoppm|pdftoppm (Poppler)|PDF rendering
optional|jpegtran|jpegtran|Lossless JPEG transforms
optional|jpeg-xl|JPEG XL tools|JPEG XL encoding/decoding
optional|kbuildsycoca6|kbuildsycoca6|Dolphin menu refresh
KIMNG_DEPENDENCIES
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
