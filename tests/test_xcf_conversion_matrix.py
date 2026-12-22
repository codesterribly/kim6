import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import kim_xcf_source as xcf
import kim_image_encoding as encoding
from kim_process import source_token

FIXTURES = r"""
import array, os
import gi
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
from gi.repository import Gimp, Gegl, Gio

width, height = 17, 19
directory = os.environ["KIMNG_FIXTURES"]

for name, precision, transparent in (
    ("u8", Gimp.Precision.U8_NON_LINEAR, False),
    ("u16", Gimp.Precision.U16_NON_LINEAR, True),
    ("float", Gimp.Precision.FLOAT_LINEAR, True),
):
    image = Gimp.Image.new_with_precision(
        width, height, Gimp.ImageBaseType.RGB, precision
    )
    try:
        layer = Gimp.Layer.new(
            image, "Pixels", width, height,
            Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL
        )
        image.insert_layer(layer, None, 0)
        values = array.array("f")

        for y in range(height):
            for x in range(width):
                alpha = (0.0, 0.5, 1.0)[x % 3] if transparent else 1.0
                values.extend((
                    1.5 if name == "float" else 0.73,
                    0.27, 0.16, alpha
                ))

        buffer = layer.get_buffer()
        buffer.set(
            Gegl.Rectangle.new(0, 0, width, height),
            "RGBA float", values.tobytes()
        )
        buffer.flush()
        layer.update(0, 0, width, height)

        overlay = Gimp.Layer.new(
            image, "Transparent", width, height,
            Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL
        )
        image.insert_layer(overlay, None, 0)
        overlay.fill(Gimp.FillType.TRANSPARENT)

        if not Gimp.file_save(
            Gimp.RunMode.NONINTERACTIVE, image,
            Gio.File.new_for_path(os.path.join(directory, name + ".xcf"))
        ):
            raise RuntimeError("Could not save " + name)
    finally:
        image.delete()

print("KIMNG_MATRIX_FIXTURES_OK")
"""


def make_fixtures(root):
    gimp = xcf.gimp_executable()
    if not gimp:
        raise RuntimeError("GIMP 3 is unavailable")

    env = os.environ.copy()
    for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
        directory = root / key
        directory.mkdir()
        env[key] = str(directory)

    env["KIMNG_FIXTURES"] = str(root)
    result = subprocess.run([
        gimp, "--new-instance", "--no-interface", "--console-messages",
        "--batch-interpreter=python-fu-eval",
        "--batch=" + FIXTURES, "--quit",
    ], env=env, capture_output=True, timeout=180)

    if result.returncode or b"KIMNG_MATRIX_FIXTURES_OK" not in result.stdout:
        raise RuntimeError(result.stderr.decode(errors="replace")[-2000:])


def run_matrix():
    targets = sorted(encoding._CONVERT_SPECIALIZED_STILL_OUTPUTS)
    registry = encoding.magick_format_listing()[1]
    results = []

    with tempfile.TemporaryDirectory(prefix="kimng-xcf-matrix-") as temporary:
        root = Path(temporary)
        make_fixtures(root)

        for variant in ("u8", "u16", "float"):
            print("Rendering", variant, flush=True)
            source = root / (variant + ".xcf")
            original = xcf.identity(source.lstat())
            render_dir = root / (variant + "-render")
            render_dir.mkdir()

            png = Path(xcf.normalize(source, render_dir))
            raw = None
            if variant == "float":
                raw = Path(xcf.normalize(source, render_dir, float_output=True))

            def cached_normalize(path, directory, *, float_output=False):
                if Path(path) != source:
                    raise ValueError("Unexpected XCF source")
                if float_output:
                    if raw is None:
                        raise ValueError("Float composite not prepared")
                    return str(raw)
                return str(png)

            with patch.object(xcf, "normalize", side_effect=cached_normalize):
                for fmt in targets:
                    started = time.monotonic()
                    record = {"fixture": variant, "format": fmt}

                    if fmt == "jxl":
                        available = encoding.reference_jxl_available()
                    elif fmt == "exr":
                        available = encoding.exr_encoder_available()
                    else:
                        coder = encoding._explicit_convert_coder(fmt)
                        available = registry.supports(coder, "write")

                    if not available:
                        record.update(
                            status="unavailable",
                            detail="Encoder not advertised by installed backend"
                        )
                        results.append(record)
                        continue

                    directory = root / variant / fmt
                    directory.mkdir(parents=True)
                    output = directory / ("output." + fmt)

                    entry = {
                        "source": str(source),
                        "identity": source_token(source.lstat()),
                        "target": str(output),
                        "destination": {"entry": None},
                        "status": "change",
                        "publication": "create",
                        "xcf": True,
                        "psd": False,
                        "input_format": "XCF",
                        "preview_source": {
                            "format": "XCF",
                            "width": 17,
                            "height": 19,
                            "frames": 1,
                            "animated": False,
                        },
                    }
                    config = {"format": fmt}

                    try:
                        category = encoding.classify_conversion_entry(entry, config)
                        encoding.encode_reviewed_conversion_entry(
                            entry, output, config, category=category
                        )

                        if not output.is_file() or not output.stat().st_size:
                            raise ValueError("No output produced")

                        if xcf.identity(source.lstat()) != original:
                            raise ValueError("Source identity or timestamps changed")

                        record.update(status="pass", bytes=output.stat().st_size)

                    except Exception as exc:
                        record.update(status="fail", detail=str(exc)[-1200:])
                        print("FAIL", variant, fmt, str(exc)[-300:], flush=True)

                    record["seconds"] = round(time.monotonic() - started, 3)
                    results.append(record)
                    output.unlink(missing_ok=True)

    return results


class XCFMatrixTests(unittest.TestCase):
    @unittest.skipUnless(
        os.environ.get("KIMNG_TEST_XCF_MATRIX") == "1",
        "Full native matrix is opt-in"
    )
    def test_conversion_matrix(self):
        results = run_matrix()
        failures = [r for r in results if r["status"] == "fail"]
        self.assertFalse(failures, failures)


if __name__ == "__main__":
    results = run_matrix()
    report = Path(os.environ["KIMNG_XCF_REPORT"])
    report.write_text(json.dumps(results, indent=2) + "\n")

    for status in ("pass", "unavailable", "fail"):
        matches = [r for r in results if r["status"] == status]
        print(f"{status.upper()}: {len(matches)}")
        if status != "pass":
            for r in matches:
                print(" ", r["fixture"], r["format"], r.get("detail", ""))

    print("Report:", report)

    if any(r["status"] == "fail" for r in results):
        sys.exit(1)
    if any(r["status"] == "unavailable" for r in results):
        sys.exit(2)
