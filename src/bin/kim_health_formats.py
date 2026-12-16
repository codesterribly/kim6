
"""Protected image health checks for additional image formats."""

import os
import re
import subprocess

from pathlib import Path

from kim_translation import tr
from kim_process import (
    ProcessCancelled,
    check_source,
    checkpoint,
    open_inspection_fd,
    source_token,
)

MAX_CONTAINER = 32 * 1024**2
MAX_JXL_SOURCE = 128 * 1024**2
MAX_JXL_PIXELS = 100_000_000


def protected_container(path, expected):
    path = Path(path)
    check_source(path, expected)

    fd = open_inspection_fd(path)

    try:
        info = os.fstat(fd)

        if source_token(info) != expected:
            raise OSError("Source changed before inspection")

        if info.st_size > MAX_CONTAINER:
            raise ValueError(
                "Container exceeds the buffered inspection limit"
            )

        data = bytearray()

        while len(data) < info.st_size:
            checkpoint()

            block = os.pread(
                fd,
                min(
                    1024**2,
                    info.st_size - len(data),
                ),
                len(data),
            )

            if not block:
                raise OSError("Incomplete container read")

            data.extend(block)

        if source_token(os.fstat(fd)) != expected:
            raise OSError("Source changed during inspection")

    finally:
        os.close(fd)

    check_source(path, expected)
    return bytes(data)


def inspect_extended_structure(path, expected, fmt, *, details=None):
    path = Path(path)

    try:
        checkpoint()

        if fmt == "TIFF":
            from kim_tiff_verify import recompression_pages

            recompression_pages(path, expected)

            message = tr(
                "Qualified TIFF directories and image "
                "payload references passed."
            )

        elif fmt == "GIF":
            from kim_gif_metadata import reconstruct

            data = protected_container(path, expected)

            if details is None:
                reconstruct(data)
            else:
                timing = {}

                try:
                    reconstruct(data, observations=timing)
                except ValueError:
                    # Timing qualification must not weaken or
                    # invalidate ordinary GIF structure inspection.
                    reconstruct(data)
                else:
                    details["gif_timing"] = timing

            message = tr(
                "Qualified GIF blocks, extensions and "
                "trailer boundaries passed."
            )

        elif fmt in ("HEIC", "HEIF", "HEIC/HEIF", "AVIF"):
            from kim_isobmff_verify import inspect

            inspect(
                protected_container(path, expected),
                "AVIF" if fmt == "AVIF" else "HEIC",
            )

            message = tr(
                "Qualified ISO-BMFF container and image "
                "payload references passed."
            )

        else:
            return "partial", tr(
                "Complete structural inspection is not qualified."
            )

        check_source(path, expected)
        checkpoint()

        return "structural", message

    except ProcessCancelled:
        raise

    except (OSError, ValueError, RuntimeError) as exc:
        check_source(path, expected)

        return "partial", (
            tr("Container representation not fully qualified: ")
            + str(exc)[:1000]
        )


def inspect_jxl_decoding(row):
    """Reuse the qualified still-image JPEG XL reference decoder."""

    from kim_image_encoding import inspect_protected_image

    row = row.copy()

    def finish(status, message):
        row["decode_status"] = status
        row["decode_findings"] = str(message)[:1000]
        return row

    path = Path(row["path"])

    try:
        checkpoint()

        info = path.lstat()
        expected = source_token(info)

        if info.st_size > MAX_JXL_SOURCE:
            return finish(
                "limited",
                tr("JPEG XL source exceeds the decoding inspection limit."),
            )

        dimensions = re.fullmatch(
            r"([0-9]+) × ([0-9]+)",
            row.get("dimensions", ""),
        )

        if not dimensions:
            return finish(
                "limited",
                tr("Qualified JPEG XL geometry is unavailable."),
            )

        width, height = map(int, dimensions.groups())

        if (
            width <= 0 or height <= 0
            or width * height > MAX_JXL_PIXELS
        ):
            return finish(
                "limited",
                tr("JPEG XL image exceeds the pixel inspection limit."),
            )

        records = inspect_protected_image(
            path,
            expected,
            full_decode=True,
            timeout=75,
        )

        check_source(path, expected)

        if records != (("JXL", width, height),):
            return finish(
                "failed",
                tr("JPEG XL decoded geometry differs from its header."),
            )

        row["frames"] = "1"

        return finish(
            "passed",
            tr("JPEG XL reference decoding and decoded raster "
               "verification passed."),
        )

    except ProcessCancelled:
        raise

    except subprocess.TimeoutExpired:
        return finish(
            "limited",
            tr("JPEG XL decoding exceeded its inspection time limit."),
        )

    except (OSError, ValueError, RuntimeError) as exc:
        message = str(exc)

        # Reference decoder explicitly established truncation.
        # Other rejections may concern unsupported representations.
        if "input file is truncated" in message.casefold():
            return finish(
                "failed",
                tr("JPEG XL decoder detected truncated image data. ")
                + message,
            )

        return finish(
            "limited",
            tr("JPEG XL decoding could not be qualified: ")
            + message,
        )


def inspect_native_raster(row, *, full_decode):
    """Inspect supported RAW and HEIF raster data using existing decoders."""
    from kim_image_encoding import (
        RAW_INPUT_CODERS,
        inspect_image_source,
    )

    path = Path(row["path"])
    fmt = row.get("format")

    # Keep resource consumption bounded for large collections.
    limits = (
        "-limit", "thread", "1",
        "-limit", "memory", "256MiB",
        "-limit", "map", "256MiB",
        "-limit", "disk", "1024MiB",
        "-limit", "list-length", "1024",
        "-limit", "width", "32768",
        "-limit", "height", "32768",
    )

    try:
        checkpoint()

        info = path.lstat()
        expected = source_token(info)

        if info.st_size > 256 * 1024**2:
            return (
                "limited",
                tr("Source exceeds the 256 MiB native inspection limit."),
                (),
            )

        result = inspect_image_source(
            path,
            expected,
            fields="%m|%w|%h\\n",
            full_decode=full_decode,
            limits=limits,
            timeout=90,
            regard_warnings=True,
        )

        check_source(path, expected)

        diagnostic = result.stderr.decode(
            "utf-8", errors="replace"
        ).strip()[:1000]

        if result.returncode:
            # Decoder unavailability, unsupported camera variants
            # and resource limits must not be called corruption.
            lowered = diagnostic.casefold()

            unsupported = (
                "no decode delegate",
                "unsupported",
                "not supported",
                "not authorized",
                "resource limit",
                "cache resources exhausted",
                "memory allocation",
                "unable to extend cache",
            )

            status = (
                "limited"
                if fmt in RAW_INPUT_CODERS
                or any(word in lowered for word in unsupported)
                else "failed"
            )

            return (
                status,
                diagnostic or tr("Native decoder rejected the image."),
                (),
            )

        records = []

        for line in result.stdout.decode("ascii").splitlines():
            fields = line.split("|")

            if len(fields) != 3:
                raise ValueError("Invalid native decoder observation")

            coder, width, height = fields
            width, height = int(width), int(height)

            if not (
                0 < width <= 32768
                and 0 < height <= 32768
            ):
                raise ValueError("Invalid decoded dimensions")

            allowed = (
                RAW_INPUT_CODERS
                if fmt in RAW_INPUT_CODERS
                else {"HEIC", "HEIF", "AVIF"}
            )

            if coder not in allowed:
                raise ValueError(
                    "Native decoder returned an unexpected representation"
                )

            records.append((coder, width, height))

            if len(records) > 1024:
                raise ValueError("Excessive frame count")

        if not records:
            raise ValueError("Native decoder returned no image records")

        checkpoint()

        return (
            "passed",
            tr("Native image decoding passed.")
            if full_decode
            else tr("Native image headers read successfully."),
            tuple(records),
        )

    except ProcessCancelled:
        raise

    except subprocess.TimeoutExpired:
        return (
            "limited",
            tr("Native inspection exceeded its time limit."),
            (),
        )

    except (OSError, ValueError, RuntimeError) as exc:
        return "limited", str(exc)[:1000], ()




def inspect_native_decoding(row):
    """Record bounded native raster decoding independently of structure."""
    from kim_image_encoding import RAW_INPUT_CODERS

    row = row.copy()

    status, message, records = inspect_native_raster(
        row, full_decode=True
    )

    if status == "passed":
        row["frames"] = str(len(records))

        if row.get("format") in RAW_INPUT_CODERS:
            message = tr(
                "Existing LibRaw backend decoded the image raster. "
                "Complete proprietary RAW structure validation "
                "is not provided."
            )
        else:
            message = tr(
                "Native HEIF/AVIF raster decoding passed "
                "for {count} image record(s)."
            ).format(count=len(records))

    row["decode_status"] = status
    row["decode_findings"] = message

    return row


def qualify_content_alias(path, expected, kind, brands, suffix):
    """Recognize established signatures without trusting suffixes."""
    from kim_process import open_inspection_fd, source_token

    if kind in ("MP4", "HEIF", "HEIC", "AVIF"):
        if brands.intersection({"avif", "avis"}):
            return "AVIF"

    if (
        kind == "ICO"
        or suffix in ("ico", "cur", "dds")
    ):
        check_source(path, expected)
        fd = open_inspection_fd(path)

        try:
            if source_token(os.fstat(fd)) != expected:
                raise OSError("Source changed before recognition")

            header = os.pread(fd, 128, 0)

            if source_token(os.fstat(fd)) != expected:
                raise OSError("Source changed during recognition")

        finally:
            os.close(fd)

        check_source(path, expected)

        if (
            len(header) >= 6
            and header[:2] == bytes(2)
            and int.from_bytes(header[4:6], "little") > 0
        ):
            kind_value = int.from_bytes(header[2:4], "little")

            if kind_value == 1:
                return "ICO"

            if kind_value == 2:
                return "CUR"

        if (
            len(header) >= 128
            and header[:4] == b"DDS "
            and int.from_bytes(header[4:8], "little") == 124
            and int.from_bytes(header[76:80], "little") == 32
        ):
            return "DDS"

    return kind
