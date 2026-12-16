"""Read-only image property consistency diagnostics."""

import re

from kim_translation import tr


def inspect_properties(row, metadata):
    def result(status, message):
        return {"status": status, "message": message}

    geometry = re.fullmatch(
        r"([0-9]+) × ([0-9]+)",
        row.get("dimensions", ""),
    )

    if not geometry:
        return result(
            "limited",
            tr("A single image geometry could not be established."),
        )

    width, height = map(int, geometry.groups())

    if width <= 0 or height <= 0:
        return result(
            "failed",
            tr("Invalid image dimensions."),
        )

    properties = {
        "orientation": set(),
        "exifimagewidth": set(),
        "exifimageheight": set(),
    }

    warnings = []

    for key, value in metadata.items():
        groups = key.split(":")
        tag = groups[-1].casefold()

        if tag not in properties:
            continue

        if not any(
            group in ("IFD0", "ExifIFD")
            for group in groups
        ):
            continue

        values = value if isinstance(value, list) else [value]

        for item in values:
            try:
                number = int(item)
            except (ValueError, TypeError):
                warnings.append(
                    tr("Invalid primary EXIF property: ") + tag
                )
                continue

            properties[tag].add(number)

    orientations = properties["orientation"]

    if any(number not in range(1, 9) for number in orientations):
        warnings.append(tr("Invalid EXIF orientation."))

    if len(orientations) > 1:
        warnings.append(
            tr("Conflicting primary EXIF orientation values.")
        )

    primary_jpeg = (
        row.get("format") == "JPEG"
        and row.get("primary_only")
    )

    if primary_jpeg:
        for key, expected, message in (
            (
                "exifimagewidth",
                width,
                tr("EXIF width differs from primary JPEG width."),
            ),
            (
                "exifimageheight",
                height,
                tr("EXIF height differs from primary JPEG height."),
            ),
        ):
            if properties[key] and properties[key] != {expected}:
                warnings.append(message)

    thumbnail_findings = thumbnail_orientation_findings(metadata)

    if warnings or thumbnail_findings:
        findings = [
            {"severity": "warning", "message": message}
            for message in warnings
        ]

        findings.extend(thumbnail_findings)

        severity = (
            "warning"
            if any(
                item["severity"] == "warning"
                for item in findings
            )
            else "advisory"
        )

        observed = result(
            severity,
            "; ".join(item["message"] for item in findings),
        )

        observed["findings"] = findings
        return observed

    if primary_jpeg:
        return result(
            "passed",
            tr("Primary JPEG dimensions and available EXIF "
               "property declarations are consistent."),
        )

    if not any(properties.values()):
        return result(
            "passed",
            tr("Positive image geometry established. "
               "No primary EXIF property declarations returned."),
        )

    return result(
        "limited",
        tr("Available EXIF orientation checked. "
           "Format-specific dimension comparison is not qualified."),
    )


def inspect_metadata_consistency(metadata):
    """Interpret qualified GPS and timestamp declarations.

    Distinct capture, creation and modification dates are not
    assumed to describe the same event.
    """
    from kim_location import summarize, instant

    findings = []

    def add(message, severity="warning"):
        findings.append({
            "severity": severity,
            "message": str(message),
        })

    gps = {}

    for key, value in metadata.items():
        parts = key.split(":")
        tag = parts[-1]

        if not tag.startswith("GPS"):
            continue

        # Do not feed calculated Composite tags back into
        # the stored-coordinate validator.
        if any(
            group in ("Composite", "MakerNotes")
            for group in parts[:-1]
        ):
            continue

        if any(
            group in ("GPS", "XMP-exif")
            for group in parts[:-1]
        ):
            gps[key] = value

    if gps:
        observed = summarize(gps)

        for issue in observed.get("issues", []):
            add(tr("GPS consistency: ") + issue)

    capture_tags = {
        "DateTimeOriginal",
        "CreateDate",
        "ModifyDate",
    }

    families = {
        "DateTimeOriginal": (
            "SubSecTimeOriginal",
            "OffsetTimeOriginal",
        ),
        "CreateDate": (
            "SubSecTimeDigitized",
            "OffsetTimeDigitized",
        ),
        "ModifyDate": (
            "SubSecTime",
            "OffsetTime",
        ),
    }

    for key, value in metadata.items():
        parts = key.split(":")
        tag = parts[-1]

        if tag not in capture_tags:
            continue

        groups = parts[:-1]

        if not any(
            group in (
                "ExifIFD", "IFD0",
                "XMP-exif", "XMP-xmp",
                "XMP-photoshop",
            )
            for group in groups
        ):
            continue

        values = value if isinstance(value, list) else [value]

        for item in values:
            if item is None or item == "":
                continue

            text = str(item).strip()

            # XMP permits reduced-precision dates. Do not
            # classify these as malformed full timestamps.
            if any(
                group.startswith("XMP-")
                for group in groups
            ) and re.fullmatch(
                r"[0-9]{4}(?:[-:][0-9]{2}(?:[-:][0-9]{2})?)?",
                text,
            ):
                continue

            try:
                # UTC is used only as a neutral validation
                # context for a timezone-less local clock.
                # No UTC capture instant is inferred.
                instant(text, zone="UTC")

            except ValueError as exc:
                add(
                    tr("Date consistency: ")
                    + key + ": " + str(exc)
                )

    return list({
        (item["severity"], item["message"]): item
        for item in findings
    }.values())


SCALAR_XMP_FIELDS = {
    ("XMP-xmp", "Rating"): (
        "{http://ns.adobe.com/xap/1.0/}Rating"
    ),
    ("XMP-xmp", "Label"): (
        "{http://ns.adobe.com/xap/1.0/}Label"
    ),
    ("XMP-xmpRights", "Marked"): (
        "{http://ns.adobe.com/xap/1.0/rights/}Marked"
    ),
    ("XMP-xmpRights", "WebStatement"): (
        "{http://ns.adobe.com/xap/1.0/rights/}WebStatement"
    ),
}


def normalize_scalar_xmp(name, value):
    """Normalize only scalar fields with established semantics."""
    if not isinstance(value, (str, int, bool)):
        return None

    text = str(value).strip()

    if name.endswith("}Rating"):
        try:
            return str(int(text))
        except ValueError:
            return None

    if name.endswith("}Marked"):
        if text.casefold() in ("true", "1"):
            return "true"

        if text.casefold() in ("false", "0"):
            return "false"

        return None

    return text


def embedded_scalar_xmp(metadata):
    """Retain unambiguous embedded XMP values by namespace."""
    observed = {}

    for key, value in metadata.items():
        parts = key.split(":")

        for (group, tag), name in SCALAR_XMP_FIELDS.items():
            if group not in parts[:-1] or parts[-1] != tag:
                continue

            values = value if isinstance(value, list) else [value]

            for item in values:
                normalized = normalize_scalar_xmp(name, item)

                if normalized is not None:
                    observed.setdefault(name, set()).add(normalized)

    return {
        name: next(iter(values))
        for name, values in observed.items()
        if len(values) == 1
    }


def thumbnail_orientation_findings(metadata):
    """Validate orientation declarations, not thumbnail pixels."""
    primary = set()
    thumbnail = set()
    findings = []

    for key, value in metadata.items():
        parts = key.split(":")

        if parts[-1].casefold() != "orientation":
            continue

        if "IFD0" in parts[:-1]:
            target = primary
        elif "IFD1" in parts[:-1]:
            target = thumbnail
        else:
            continue

        values = value if isinstance(value, list) else [value]

        for item in values:
            try:
                orientation = int(item)
            except (ValueError, TypeError):
                orientation = 0

            if orientation not in range(1, 9):
                if target is thumbnail:
                    findings.append({
                        "severity": "warning",
                        "message": tr(
                            "Invalid embedded thumbnail orientation declaration."
                        ),
                    })
            else:
                target.add(orientation)

    if len(thumbnail) > 1:
        findings.append({
            "severity": "warning",
            "message": tr(
                "Conflicting thumbnail orientation declarations."
            ),
        })

    if (
        len(primary) == 1
        and len(thumbnail) == 1
        and primary != thumbnail
    ):
        findings.append({
            "severity": "advisory",
            "message": tr(
                "Primary image and embedded thumbnail have different "
                "orientation declarations. The thumbnail may have "
                "been independently rotated."
            ),
        })

    return findings
