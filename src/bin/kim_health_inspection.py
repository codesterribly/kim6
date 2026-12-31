"""Read-only Image Health inspection backend."""


import os


from pathlib import Path


import stat


from kim_annotations import identity, read_tags


from kim_translation import tr


from kim_health_properties import inspect_properties


from kim_image_encoding import RAW_INPUT_CODERS


from kim_health_formats import inspect_jxl_decoding


from kim_health_findings import metadata_warning_severity


FORMATS = {
    'JPEG': ('JPEG', ('jpg', 'jpeg', 'jpe', 'jfif')),
    'PNG': ('PNG', ('png', 'apng')),
    'WEBP': ('WebP', ('webp',)), 'Extended WEBP': ('WebP', ('webp',)),
    'AVIF': ('AVIF', ('avif',)),
    'HEIC': ('HEIC/HEIF', ('heic', 'heif')), 'HEIF': ('HEIC/HEIF', ('heif', 'heic')),
    'GIF': ('GIF', ('gif',)), 'TIFF': ('TIFF', ('tif', 'tiff')),
    'BMP': ('BMP', ('bmp', 'dib')), 'PSD': ('PSD', ('psd',)),
    'JP2': ('JPEG 2000', ('jp2',)), 'JPC': ('JPEG 2000 codestream', ('j2k', 'j2c', 'jpc')),
    'J2C': ('JPEG 2000 codestream', ('j2k', 'j2c', 'jpc')),
    'J2K': ('JPEG 2000 codestream', ('j2k', 'j2c', 'jpc')),
    'JXL': ('JPEG XL', ('jxl',)),
}


# Reuse the existing supported photographic RAW inventory.
# Recognition does not establish proprietary container integrity.
FORMATS.update({
    coder: (coder, (coder.lower(),))
    for coder in RAW_INPUT_CODERS
})

FORMATS["JPEG"] = (
    "JPEG", ("jpg", "jpeg", "jpe", "jfif", "jps")
)

FORMATS.update({
    "JXL Codestream": ("JPEG XL", ("jxl",)),
    "ICO": ("ICO", ("ico", "cur")),
    "CUR": ("CUR", ("cur", "ico")),
    "DDS": ("DDS", ("dds",)),
    "EXR": ("EXR", ("exr",)),
    "HDR": ("HDR", ("hdr",)),
    "XCF": ("XCF", ("xcf",)),
})


FORMAT_TAGS = ('FileType', 'MajorBrand', 'CompatibleBrands')

METADATA_VALIDATION_TAGS = (
    'validate',
    'warning',
    'error',
    'Orientation#',
    'Make',
    'Model',
    'ExifImageWidth#',
    'ExifImageHeight#',
    'GPS:all#',
    'XMP-exif:GPSLatitude#',
    'XMP-exif:GPSLongitude#',
    'XMP-exif:GPSAltitude#',
    'XMP-exif:GPSAltitudeRef#',
    'XMP-exif:GPSMapDatum',
    'DateTimeOriginal',
    'CreateDate',
    'ModifyDate',
    'OffsetTime',
    'OffsetTimeOriginal',
    'OffsetTimeDigitized',
    'SubSecTime',
    'SubSecTimeOriginal',
    'SubSecTimeDigitized',
    'XMP-xmp:Rating#',
    'XMP-xmp:Label',
    'XMP-xmpRights:Marked',
    'XMP-xmpRights:WebStatement',
)

COMBINED_TAGS = tuple(
    tag + '#' for tag in FORMAT_TAGS
) + METADATA_VALIDATION_TAGS


def combined_format_observation(path, expected):
    """Return qualified format evidence and temporary validation data."""
    import subprocess

    from kim_annotations import read_tag_response
    from kim_process import ProcessCancelled

    try:
        record, stamp, process = read_tag_response(
            path,
            COMBINED_TAGS,
            groups="-G1:4",
            timeout=60,
            expected=expected,
        )

        # A combined failure must not substitute for the
        # independently qualified format-only response.
        if process.returncode:
            return None

        format_data = {}

        for group, tag in (
            ("File", "FileType"),
            ("QuickTime", "MajorBrand"),
            ("QuickTime", "CompatibleBrands"),
        ):
            matches = [
                key for key in record
                if key.split(":")[0] == group
                and key.split(":")[-1] == tag
            ]

            if len(matches) > 1:
                return None

            if matches:
                format_data[group + ":" + tag] = (
                    record[matches[0]]
                )

        if not format_data.get("File:FileType"):
            return None

        for key in tuple(record):
            if key.rsplit(":", 1)[-1] in FORMAT_TAGS:
                del record[key]

        return format_data, stamp, (record, stamp, process)

    except ProcessCancelled:
        raise

    except (
        OSError, ValueError, RuntimeError,
        subprocess.TimeoutExpired,
    ):
        return None


def inspect_file(path, *, validate_metadata=False):
    from kim_process import ProcessCancelled

    suffix = Path(path).suffix.lstrip('.').lower()
    row = dict(path=path, format='', extension=suffix, suggested='', status='', stamp='')
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode): raise ValueError(tr('Select a regular file without a symlink'))
        stamp = ':'.join(map(str, identity(info)))
        combined = (
            combined_format_observation(path, identity(info))
            if validate_metadata else None
        )

        if combined is None:
            data, inspected, rc = read_tags(
                path, FORMAT_TAGS, numeric=True
            )
        else:
            data, inspected, response = combined
            rc = 0
            row["_metadata_response"] = response
        if stamp != ':'.join(map(str, inspected)): raise ValueError(tr('Source changed during inspection'))
        kind = data.get('File:FileType', '')
        brands = {str(data.get('QuickTime:MajorBrand', ''))}
        compatible = data.get('QuickTime:CompatibleBrands', [])
        brands.update(compatible if isinstance(compatible, list) else str(compatible).split())
        if kind in ('HEIF', 'HEIC') and brands.intersection(('avif', 'avis')): kind = 'AVIF'
        from kim_health_formats import qualify_content_alias
        from kim_process import source_token

        kind = qualify_content_alias(
            Path(path), source_token(info),
            kind, brands, suffix,
        )

        recognized = FORMATS.get(kind)
        # Generic HEIF brands establish the container, but not its codec. Do
        # not recommend HEVC suffixes for an ambiguous AV1/generic container.
        if kind == 'HEIF' and not brands.intersection(('heic', 'heix', 'hevc', 'hevx')):
            recognized = None
        error = str(data.get('ExifTool:Error', ''))
        if rc and not kind and error and 'Unknown file type' not in error and 'File is empty' not in error:
            raise ValueError(error)
        if recognized:
            row['format'], extensions = recognized
            row['suggested'] = extensions[0] if suffix not in extensions else suffix
            row['status'] = tr('Correct') if suffix in extensions else tr('Extension mismatch')
            row['stamp'] = stamp
            row['mismatch'] = suffix not in extensions
        elif rc and not kind:
            # ExifTool uses an error for unrecognized content too. That is an
            # unknown format, not proof that an image is damaged.
            row['status'] = tr('Unknown or unsupported format')
        else:
            row['format'] = str(kind)
            row['status'] = tr('Unknown or unsupported format')
    except ProcessCancelled:
        raise
    except Exception as exc:
        row['status'] = tr('Inspection failure')
        row['detail'] = str(exc)
    return row


def inspect_jpeg_preview(data):
    """Qualify the EXIF IFD1 JPEG thumbnail, not arbitrary previews."""
    import kim_jpeg_gainmap as jpeg
    from kim_jpeg_webp_metadata import exif_jpeg_thumbnail
    from kim_process import ProcessCancelled

    try:
        thumbnail = exif_jpeg_thumbnail(data)

        if thumbnail is None:
            return health_result(
                "absent", tr("No EXIF JPEG thumbnail.")
            )

        jpeg.header(thumbnail)

        return health_result(
            "passed",
            tr("EXIF thumbnail reference and JPEG boundaries passed."),
        )

    except ProcessCancelled:
        raise
    except (ValueError, OSError, RuntimeError) as exc:
        return health_result(
            "limited",
            tr("EXIF thumbnail could not be qualified: ") + str(exc),
        )


def inspect_jpeg_component(row, key):
    if row.get("stamp") and row.get("format") != "JPEG":
        return health_result(
            "not_applicable",
            tr("This inspection covers primary JPEG containers."),
        )

    result = row.get("jpeg_checks", {}).get(key)

    if result is not None:
        return result

    return health_result(
        "limited",
        tr("This auxiliary check is not qualified for the source representation."),
    )


def inspect_embedded_previews(row):
    return inspect_jpeg_component(row, "previews")


def inspect_hdr_health(row):
    return inspect_jpeg_component(row, "hdr")


def inspect_motion_health(row):
    return inspect_jpeg_component(row, "motion")


def inspect_animation_health(row):
    """Report qualified frame decoding separately from timing coverage."""
    fmt = row.get("format")

    if fmt in (
        "BMP", "ICO", "CUR", "DDS", "EXR", "HDR",
        "PSD", "XCF", "JPEG 2000",
        "JPEG 2000 codestream",
    ):
        return health_result(
            "not_applicable",
            tr("This representation is not treated as animation."),
        )


    if fmt == "TIFF" or fmt in RAW_INPUT_CODERS:
        return health_result(
            "not_applicable",
            tr("This representation is not treated as animation."),
        )

    count = row.get("frames", "")
    animated = bool(row.get("animated"))

    if fmt in ("PNG", "WebP") and animated:
        timing = row.get("animation_timing")

        if not timing:
            return health_result(
                "limited",
                tr("Animation detected. Timing declarations "
                   "could not be qualified."),
            )

        issues = timing.get("issues", [])

        if issues:
            limited = all(
                "exceeds inspection limit" in issue
                for issue in issues
            )

            return health_result(
                "limited" if limited else "warning",
                "; ".join(issues) + " " + tr(
                    "Complete animation decoding remains unqualified."
                ),
            )

        delays = timing.get("delays", [])

        if not delays or any(delay is None for delay in delays):
            return health_result(
                "limited",
                tr("Complete animation timing inventory is unavailable."),
            )

        plays = timing.get("plays")

        repeat = (
            tr("No repeat declaration.")
            if plays is None
            else tr("Infinite looping.")
            if plays == 0
            else tr("Declared play count: {count}.").format(
                count=plays
            )
        )

        message = tr(
            "{frames} animation frames observed. "
            "Declared frame delays total {seconds:.3f} seconds."
        ).format(
            frames=timing["frames"],
            seconds=sum(delays),
        ) + " " + repeat

        message += " " + tr(
            "Timing declarations inspected; complete animation "
            "frame decoding remains unqualified."
        )

        if any(delay == 0 for delay in delays):
            return health_result(
                "warning",
                message + " " + tr(
                    "Zero-delay frames may play differently "
                    "in different viewers."
                ),
            )

        return health_result("limited", message)

    if fmt in ("PNG", "WebP") and row.get("structural_checked"):
        return health_result(
            "absent",
            tr("No animation markers in the qualified container."),
        )

    if fmt == "JPEG" and row.get("stamp"):
        return health_result(
            "absent",
            tr("JPEG animation is not applicable; Motion Photo content is checked separately."),
        )

    if fmt == "GIF" and count == "1":
        return health_result(
            "absent",
            tr("One GIF frame observed."),
        )

    if fmt == "GIF" and row.get("decode_status") == "passed":
        timing = row.get("gif_timing")

        if timing is not None:
            if str(timing["frames"]) != count:
                return health_result(
                    "failed",
                    tr("GIF timing inventory differs from decoded frame count."),
                )

            delays = timing["delays"]

            if all(delay is not None for delay in delays):
                duration = sum(delays) / 100

                repeats = timing["repeats"]

                loop_message = (
                    tr("No explicit repeat declaration.")
                    if repeats is None
                    else tr("Infinite looping.")
                    if repeats == 0
                    else tr("Declared repetitions: {count}.").format(
                        count=repeats
                    )
                )

                message = tr(
                    "{count} GIF frames decoded. "
                    "Declared frame delays total {seconds:.2f} seconds."
                ).format(
                    count=count,
                    seconds=duration,
                ) + " " + loop_message

                if any(delay == 0 for delay in delays):
                    return health_result(
                        "warning",
                        message + " " + tr(
                            "Zero-delay frames may play differently "
                            "in different viewers."
                        ),
                    )

                return health_result("passed", message)

        return health_result(
            "limited",
            tr("All {count} GIF frames decoded. Complete timing "
               "declarations could not be qualified.").format(count=count),
        )

    return health_result(
        "limited",
        tr("Animation validation is not qualified for this representation."),
    )


def admitted_source(row, message):
    """Requalify the current source against its inspection observation."""
    from kim_process import checkpoint, source_token

    checkpoint()
    path = Path(row["path"])
    info = path.lstat()

    if ":".join(map(str, identity(info))) != row.get("stamp"):
        raise ValueError(message)

    return path, info, source_token(info)


import re as _re

_QUALIFIED_JPEG_SOS_WARNING = _re.compile(
    r"^identify:\s+Invalid SOS parameters for sequential JPEG\s+"
    r"`[^`']*'\s+@\s+warning/jpeg\.c/JPEGWarningHandler/\d+\.$"
)


def _sanitize_decoder_diagnostic(diagnostic, source_name):
    """Replace ImageMagick temporary stream paths with the source filename."""
    if not diagnostic or not source_name:
        return diagnostic
    return _re.sub(
        r"`[^`']*/magick-[A-Za-z0-9_.-]+'",
        f"`{source_name}'",
        diagnostic,
    )


def _is_recoverable_decoder_warning(raw_diagnostic, fmt="JPEG"):
    """Return True only when every unsanitized line is a qualified warning.

    Classify the complete, unsanitized stderr before any truncation or
    filename substitution so source filenames cannot influence severity
    and fatal lines past the display limit cannot be hidden.
    """
    if fmt != "JPEG":
        return False
    lines = [line.strip() for line in raw_diagnostic.splitlines() if line.strip()]
    if not lines:
        return False
    return all(_QUALIFIED_JPEG_SOS_WARNING.match(line) for line in lines)


def inspect_decoding(row):
    """Inspect supported complete raster decoding independently."""
    import subprocess

    from kim_process import (
        ProcessCancelled,
        check_source,
        checkpoint,
    )
    from kim_image_encoding import (
        inspect_image_source,
        parse_decoded_image_records,
    )

    row = row.copy()

    def finish(status, message):
        row["decode_status"] = status
        row["decode_findings"] = message
        return row

    if row.get("integrity") in (
        "damaged", "empty", "unknown", "failure"
    ):
        return finish(
            "limited",
            tr("Decoding not attempted because preliminary "
               "inspection did not qualify the source."),
        )

    fmt = row.get("format")

    native = fmt in RAW_INPUT_CODERS or fmt in (
        "HEIC", "HEIF", "HEIC/HEIF", "AVIF"
    )

    jxl = fmt in ("JXL", "JPEG XL")

    if native or jxl:
        try:
            admitted_source(
                row, tr("Source changed since preliminary inspection.")
            )
        except (OSError, ValueError) as exc:
            return finish("failure", str(exc))

        if native:
            from kim_health_formats import inspect_native_decoding
            return inspect_native_decoding(row)

        return inspect_jxl_decoding(row)

    supported = {
        name: name.upper()
        for name in (
            'JPEG', 'PNG', 'WebP', 'GIF', 'TIFF',
            'BMP', 'ICO', 'CUR', 'DDS', 'EXR',
            'HDR', 'PSD', 'XCF',
        )
    }
    supported.update({
        'JPEG 2000': 'JP2',
        'JPEG 2000 codestream': 'J2K',
    })

    if fmt not in supported:
        return finish(
            "limited",
            tr("Complete decoding is not qualified for this format."),
        )

    if fmt == "PNG" and row.get("animated"):
        return finish(
            "limited",
            tr("Complete APNG frame decoding is not qualified."),
        )

    if fmt == "WebP" and row.get("animated"):
        return finish(
            "limited",
            tr("Complete animated WebP decoding is not qualified."),
        )

    try:
        path, _, expected = admitted_source(
            row, tr("Source changed since preliminary inspection.")
        )

        result = inspect_image_source(
            path,
            expected,
            fields="%m|%w|%h\\n",
            full_decode=True,
            operand=supported[fmt] + ":-",
            limits=(
                "-limit", "thread", "1",
                "-limit", "memory", "128MiB",
                "-limit", "map", "128MiB",
                "-limit", "disk", "512MiB",
                "-limit", "list-length", "1024",
                "-limit", "width", "32768",
                "-limit", "height", "32768",
            ),
            timeout=75,
            regard_warnings=True,
        )

        check_source(path, expected)
        checkpoint()

        warning_diagnostic = ""

        if result.returncode or result.stderr:
            raw_diagnostic = result.stderr.decode(
                "utf-8", errors="replace"
            ).strip()
            # Classify the complete, unsanitized diagnostic before truncating
            # or substituting the temporary path with the source filename.
            is_recoverable = (
                result.returncode in (0, 1)
                and bool(result.stdout.strip())
                and _is_recoverable_decoder_warning(raw_diagnostic, fmt)
            )
            lower = raw_diagnostic.lower()
            diagnostic = _sanitize_decoder_diagnostic(
                raw_diagnostic, path.name
            )[:1000]

            if not diagnostic:
                diagnostic = tr(
                    "Decoder returned an unsuccessful result."
                )

            if any(term in lower for term in (
                "resource limit",
                "cache resources exhausted",
                "memory allocation",
                "memory exhausted",
                "disk limit",
                "width or height exceeds",
                "list length",
                "time limit",
                "not authorized",
                "security policy",
                "no decode delegate",
            )):
                return finish("limited", diagnostic)

            if is_recoverable:
                warning_diagnostic = diagnostic
            else:
                # Decoder rejection is a separate observation.
                # Do not call every rejection confirmed corruption.
                return finish("failed", diagnostic)

        try:
            records = parse_decoded_image_records(result.stdout)
        except (OSError, ValueError, RuntimeError) as exc:
            return finish(
                "failed",
                warning_diagnostic or str(exc),
            )

        if not records:
            return finish(
                "failed",
                warning_diagnostic
                or tr("Decoder returned no image records."),
            )

        if any(
            coder != supported[fmt]
            for coder, _, _ in records
        ):
            aliases = {
                "BMP": {"BMP", "BMP2", "BMP3"},
                "ICO": {"ICO", "CUR"},
                "CUR": {"CUR", "ICO"},
                "JPEG 2000 codestream": {"J2K", "J2C", "JPC"},
            }

            allowed = aliases.get(fmt, {supported[fmt]})

            if any(
                coder not in allowed
                for coder, _, _ in records
            ):
                return finish(
                    "limited",
                    tr("Decoder format differs from the detected format."),
                )

        if row.get("frames") and (
            len(records) != int(row["frames"])
        ):
            return finish(
                "failed",
                warning_diagnostic
                or tr("Decoded frame count differs from the "
                      "preliminary frame inventory."),
            )

        row["frames"] = str(len(records))

        if not row.get("dimensions"):
            _, width, height = records[0]
            row["dimensions"] = f"{width} × {height}"

        if warning_diagnostic:
            return finish("warning", warning_diagnostic)

        if fmt == "JPEG" and not row.get("primary_only"):
            return finish(
                "passed",
                tr("Primary JPEG raster decoded successfully. "
                   "Auxiliary content is reported separately."),
            )

        return finish(
            "passed",
            tr("Complete decoding passed for {count} "
               "image frame(s).").format(count=len(records)),
        )

    except ProcessCancelled:
        raise

    except subprocess.TimeoutExpired:
        return finish(
            "limited",
            tr("Decoding exceeded the inspection time limit."),
        )

    except (OSError, ValueError, RuntimeError) as exc:
        return finish("failure", str(exc)[:1000])


def health_result(status, message):
    """A named inspection result independent of aggregate UI status."""
    return {
        "status": status,
        "message": str(message)[:4000],
    }


def inspect_color_profile(row):
    """Validate supported embedded ICC profile structure."""
    from kim_process import (
        ProcessCancelled,
        check_source,
        checkpoint,
    )
    from kim_image_encoding import (
        inspect_protected_icc,
        _validate_icc_profile_header,
    )

    if row.get("integrity") in (
        "empty", "damaged", "unknown", "failure"
    ):
        return health_result(
            "limited",
            tr("Source did not qualify for profile inspection."),
        )

    try:
        path, _, expected = admitted_source(
            row, tr("Source changed since inspection.")
        )

        profile = inspect_protected_icc(
            path, expected, timeout=75
        )

        check_source(path, expected)
        checkpoint()

        # None means extraction was uncertain, not that no
        # embedded profile exists.
        if profile is None:
            return health_result(
                "limited",
                tr("Exact ICC extraction could not be established. "
                   "The profile may be malformed or unsupported."),
            )

        if not profile:
            return health_result(
                "absent",
                tr("No embedded ICC profile reported by the qualified extractor."),
            )

        color_space = _validate_icc_profile_header(profile)

        if color_space is None or len(profile) < 132:
            return health_result(
                "failed",
                tr("Invalid ICC header or profile size."),
            )

        count = int.from_bytes(profile[128:132], "big")

        if count > (len(profile) - 132) // 12:
            return health_result(
                "failed",
                tr("ICC tag directory exceeds profile boundaries."),
            )

        table_end = 132 + count * 12

        for i in range(count):
            if i % 128 == 0:
                checkpoint()

            start = 132 + i * 12

            offset = int.from_bytes(
                profile[start+4:start+8], "big"
            )
            length = int.from_bytes(
                profile[start+8:start+12], "big"
            )

            if (
                offset < table_end
                or offset % 4
                or length < 8
                or offset + length > len(profile)
            ):
                return health_result(
                    "failed",
                    tr("ICC tag payload exceeds valid profile boundaries."),
                )

        # QColorSpace tests whether the existing Qt color-management
        # implementation can interpret the qualified profile.
        from PySide6.QtGui import QColorSpace

        space = QColorSpace.fromIccProfile(profile)

        if not space.isValid():
            return health_result(
                "limited",
                tr("ICC boundaries passed, but the profile is not "
                   "supported by Qt color management."),
            )

        return health_result(
            "passed",
            tr("ICC header, tag boundaries and color-space "
               "interpretation passed. {size:,} bytes; {space}.").format(
                size=len(profile),
                space=color_space.decode(
                    "ascii", errors="replace"
                ).strip(),
            ),
        )

    except ProcessCancelled:
        raise

    except (OSError, ValueError, RuntimeError) as exc:
        message = str(exc)

        if row.get("format") == "JPEG XL" and (
            "Animated JPEG XL is not qualified" in message
            or "JPEG XL color encoding requires additional qualification"
                in message
        ):
            return health_result(
                "limited",
                tr("ICC extraction is not qualified for this JPEG XL representation."),
            )

        if (
            row.get("format") == "DDS"
            and "Unknown file type" in message
        ):
            return health_result(
                "limited",
                tr("The metadata extractor does not recognize this DDS representation."),
            )

        return health_result("failure", exc)


def inspect_metadata_health(row):
    """Interpret protected ExifTool validation without writing metadata."""
    response = row.pop("_metadata_response", None)
    import subprocess

    from kim_process import (
        ProcessCancelled,
        checkpoint,
        check_source,
    )

    if row.get("integrity") in (
        "empty", "damaged", "unknown", "failure"
    ):
        return health_result(
            "limited",
            tr("Source did not qualify for metadata validation."),
        )

    try:
        path, info, expected = admitted_source(
            row, tr("Source changed since inspection.")
        )

        from kim_annotations import read_tag_response

        if response is None or response[1] != identity(info):
            response = read_tag_response(
                path,
                METADATA_VALIDATION_TAGS,
                groups="-G1:4",
                timeout=60,
                expected=identity(info),
            )

        record, _, result = response

        check_source(path, expected)
        checkpoint()

        camera = {}

        for tag, field in (
            ("Make", "make"),
            ("Model", "model"),
        ):
            values = set()

            for key, value in record.items():
                parts = key.split(":")

                if parts[-1] != tag:
                    continue

                if not any(
                    group in ("IFD0", "ExifIFD")
                    for group in parts[:-1]
                ):
                    continue

                observed = (
                    value if isinstance(value, list)
                    else [value]
                )

                for item in observed:
                    if isinstance(item, str) and item.strip():
                        values.add(item.strip())

            camera[field] = (
                next(iter(values)) if len(values) == 1
                else ""
            )

        row["camera"] = camera

        software = set()

        for key, value in record.items():
            parts = key.split(":")

            if not (
                (
                    parts[-1] == "Software"
                    and "IFD0" in parts[:-1]
                )
                or (
                    parts[-1] == "CreatorTool"
                    and "XMP-xmp" in parts[:-1]
                )
            ):
                continue

            values = value if isinstance(value, list) else [value]

            software.update(
                item.strip()
                for item in values
                if isinstance(item, str) and item.strip()
            )

        row["software"] = tuple(
            sorted(software, key=lambda item: (item.casefold(), item))
        )

        row["property_result"] = inspect_properties(
            row, record
        )

        from kim_health_properties import (
            inspect_metadata_consistency,
            embedded_scalar_xmp,
        )

        consistency = inspect_metadata_consistency(record)

        row["embedded_scalar_xmp"] = (
            embedded_scalar_xmp(record)
        )

        warnings = []
        errors = []
        validation = []

        for key, value in record.items():
            tag = key.rsplit(":", 1)[-1].casefold()
            values = value if isinstance(value, list) else [value]

            if tag == "warning":
                warnings.extend(map(str, values))
            elif tag == "error":
                errors.extend(map(str, values))
            elif tag == "validate":
                validation.extend(map(str, values))

        diagnostics = list(dict.fromkeys(
            errors + warnings
        ))

        if errors:
            if (
                row.get("format") == "DDS"
                and not warnings
                and all(
                    message.strip().casefold() == "unknown file type"
                    for message in errors
                )
            ):
                message = tr(
                    "The metadata validator does not recognize "
                    "this DDS representation."
                )

                row["property_result"] = health_result(
                    "limited",
                    tr("Embedded property declarations could not be inspected."),
                )

                return health_result("limited", message)

            return health_result(
                "failed",
                chr(10).join(diagnostics),
            )

        if warnings or consistency:
            findings = [
                {
                    "severity": metadata_warning_severity(message),
                    "message": message,
                }
                for message in diagnostics
            ]

            findings.extend(consistency)

            findings = list({
                (item["severity"], item["message"]): item
                for item in findings
            }.values())

            diagnostics = list(dict.fromkeys(
                item["message"] for item in findings
            ))

            severity = (
                "warning"
                if any(
                    item["severity"] == "warning"
                    for item in findings
                )
                else "advisory"
            )

            result = health_result(
                severity,
                chr(10).join(diagnostics),
            )

            result["findings"] = findings
            return result

        if result.returncode:
            return health_result(
                "failure",
                result.stderr.decode(
                    "utf-8", errors="replace"
                ).strip() or tr(
                    "Metadata validator returned an unsuccessful result."
                ),
            )

        if validation and all(
            item.casefold() == "ok"
            for item in validation
        ):
            return health_result(
                "passed",
                tr("ExifTool reported no metadata validation issues."),
            )

        return health_result(
            "limited",
            tr("Metadata was inspected, but complete validation "
               "was not established.")
            + (
                " " + "; ".join(validation)
                if validation else ""
            ),
        )

    except ProcessCancelled:
        raise

    except subprocess.TimeoutExpired:
        return health_result(
            "limited",
            tr("Metadata validation exceeded its time limit."),
        )

    except (OSError, ValueError, RuntimeError) as exc:
        return health_result("failure", exc)


def inspect_properties_health(row):
    return row.get("property_result") or health_result(
        "limited",
        tr("Required metadata observations are unavailable."),
    )


def named_health_checks(row):
    """Project authoritative observations into named diagnostic records."""
    structural = row.get("integrity", "unchecked")

    extension = (
        "failure" if row.get("extension_detail")
        else "warning" if row.get("mismatch")
        else "passed" if row.get("stamp")
        else "limited"
    )

    checks = {
        "extensions": health_result(
            extension,
            row.get("extension_detail")
            or (
                tr("Expected suffix: .") + row["suggested"]
                if row.get("mismatch")
                else tr("Filename extension matches detected format.")
                if row.get("stamp")
                else tr("Image format could not be established.")
            ),
        ),
        "integrity": health_result(
            {
                "structural": "passed",
                "partial": "limited",
                "damaged": "failed",
                "empty": "failed",
                "unknown": "limited",
                "failure": "failure",
                "unchecked": "unchecked",
            }.get(structural, "limited"),
            row.get("integrity_findings", ""),
        ),
        "decoding": health_result(
            {
                "passed": "passed",
                "warning": "warning",
                "failed": "failed",
                "limited": "limited",
                "failure": "failure",
                "unchecked": "unchecked",
            }.get(row.get("decode_status"), "unchecked"),
            row.get("decode_findings", ""),
        ),
    }

    checks.update(row.get("additional_checks", {}))

    return checks


def health_coverage_limited(checks):
    return any(
        result["status"] in ("limited", "unchecked")
        for result in checks.values()
    )


def project_image_health(row, selected, *, checks=None):
    if checks is None:
        checks = named_health_checks(row)

    statuses = {
        key: checks.get(key, {}).get("status", "unchecked")
        for key in selected
    }

    values = set(statuses.values())

    if row.get("integrity") in ("empty", "damaged"):
        return row["integrity"]

    if row.get("integrity") == "failure":
        return "failure"

    if row.get("integrity") == "unknown":
        return "unknown"

    if statuses.get("decoding") == "failed":
        return "decode_failed"

    if "failed" in values:
        return "diagnostic_failed"

    if "failure" in values:
        return "failure"

    if statuses.get("extensions") == "warning":
        return "mismatch"

    if "warning" in values:
        return "diagnostic_warning"

    if "advisory" in values:
        return "diagnostic_advisory"

    if values == {"not_applicable"}:
        return "not_applicable"

    if not values or values & {"limited", "unchecked"}:
        # Successful raster decoding provides meaningful evidence
        # of image health, but does not prove complete validation.
        if statuses.get("decoding") == "passed":
            return "limited_healthy"

        return "partial"

    return "structural"
